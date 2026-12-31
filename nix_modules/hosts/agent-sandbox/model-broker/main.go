// model-broker adds the Radius API key to the model requests of the workers,
// so that they can use the models and cannot read the key.
package main

import (
	"context"
	"errors"
	"flag"
	"fmt"
	"io"
	"log"
	"net"
	"net/http"
	"net/netip"
	"net/url"
	"os"
	"os/signal"
	"strconv"
	"strings"
	"syscall"
	"time"
)

const maxKeyFile = 4 << 10

type config struct {
	listen   string
	upstream string
	proxy    *url.URL
	key      string
}

func main() {
	// net/http writes some messages to the default logger. They can quote
	// text from a peer.
	log.SetOutput(fixedLine{log.New(os.Stderr, "", log.LstdFlags)})

	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGTERM, os.Interrupt)
	defer stop()
	if err := run(ctx, os.Args[1:], os.Stderr); err != nil {
		fmt.Fprintln(os.Stderr, "model-broker:", err)
		os.Exit(1)
	}
}

func run(ctx context.Context, args []string, stderr io.Writer) error {
	c, err := parseConfig(args, stderr)
	if err != nil {
		return err
	}
	l, err := net.Listen("tcp", c.listen)
	if err != nil {
		return err
	}
	logger := log.New(stderr, "", log.LstdFlags)
	b := newBroker(c.upstream, c.key, newTransport(c.proxy), defaultLimits, logger)
	return serve(ctx, b.server(), l, b.limits.grace)
}

func parseConfig(args []string, stderr io.Writer) (config, error) {
	var c config
	fs := flag.NewFlagSet("model-broker", flag.ContinueOnError)
	fs.SetOutput(stderr)
	listen := fs.String("listen", "127.0.0.1:940", "loopback IP and port to listen on")
	upstream := fs.String("upstream", "", "model service, as https://host")
	proxy := fs.String("proxy", "", "CONNECT proxy, as http://host:port (empty: direct)")
	keyFile := fs.String("key-file", "", "file that holds the API key")
	if err := fs.Parse(args); err != nil {
		return c, err
	}
	if fs.NArg() > 0 {
		return c, errors.New("arguments without a flag are not allowed")
	}
	var err error
	if err = checkListen(*listen); err != nil {
		return c, err
	}
	c.listen = *listen
	if c.upstream, err = checkUpstream(*upstream); err != nil {
		return c, err
	}
	if c.proxy, err = parseProxy(*proxy); err != nil {
		return c, err
	}
	c.key, err = readKey(*keyFile)
	return c, err
}

func checkListen(addr string) error {
	bad := errors.New("-listen must be a loopback IP and a port")
	host, port, err := net.SplitHostPort(addr)
	if err != nil {
		return bad
	}
	ip, err := netip.ParseAddr(host)
	if err != nil || !ip.IsLoopback() || ip.Zone() != "" {
		return bad
	}
	if _, err := strconv.ParseUint(port, 10, 16); err != nil {
		return bad
	}
	return nil
}

// bareURL accepts only "scheme://host" or "scheme://host:port".
func bareURL(s, scheme string) (*url.URL, bool) {
	u, err := url.Parse(s)
	if err != nil || u.Hostname() == "" || strings.HasSuffix(u.Host, ":") || s != scheme+"://"+u.Host {
		return nil, false
	}
	return u, true
}

func checkUpstream(s string) (string, error) {
	if _, ok := bareURL(s, "https"); !ok {
		return "", errors.New("-upstream must be https://host")
	}
	return s, nil
}

func parseProxy(s string) (*url.URL, error) {
	if s == "" {
		return nil, nil
	}
	u, ok := bareURL(s, "http")
	if !ok || u.Port() == "" {
		return nil, errors.New("-proxy must be http://host:port")
	}
	return u, nil
}

// readKey must not put the file content in an error.
func readKey(path string) (string, error) {
	f, err := os.Open(path)
	if err != nil {
		// Leave out the path: a user can give the key there by mistake.
		var pe *os.PathError
		if errors.As(err, &pe) {
			err = pe.Err
		}
		return "", fmt.Errorf("cannot open the key file: %w", err)
	}
	defer f.Close()
	data, err := io.ReadAll(io.LimitReader(f, maxKeyFile+1))
	if err != nil {
		return "", errors.New("cannot read the key file")
	}
	if len(data) > maxKeyFile {
		return "", errors.New("the key file is larger than 4 KiB")
	}
	key := strings.TrimSuffix(string(data), "\n")
	if key == "" {
		return "", errors.New("the key file is empty")
	}
	for i := 0; i < len(key); i++ {
		if key[i] <= ' ' || key[i] > '~' {
			return "", errors.New("the key has a space, control or non-ASCII byte")
		}
	}
	return key, nil
}

// serve runs until ctx ends. Then running requests get the grace time.
func serve(ctx context.Context, srv *http.Server, l net.Listener, grace time.Duration) error {
	failed := make(chan error, 1)
	go func() { failed <- srv.Serve(l) }()
	select {
	case err := <-failed:
		return err
	case <-ctx.Done():
	}
	stopCtx, cancel := context.WithTimeout(context.Background(), grace)
	defer cancel()
	if err := srv.Shutdown(stopCtx); err != nil {
		return srv.Close()
	}
	return nil
}

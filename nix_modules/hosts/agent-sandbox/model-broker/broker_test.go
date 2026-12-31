package main

import (
	"bufio"
	"bytes"
	"context"
	"crypto/tls"
	"crypto/x509"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

const testKey = "false-key-false-key"

// keyPart is a part of testKey: no log and no answer may have it.
const keyPart = "false-key"

type safeBuffer struct {
	mu  sync.Mutex
	buf bytes.Buffer
}

func (s *safeBuffer) Write(p []byte) (int, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.buf.Write(p)
}

func (s *safeBuffer) String() string {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.buf.String()
}

var defaultLog safeBuffer

func TestMain(m *testing.M) {
	log.SetOutput(&defaultLog)
	code := m.Run()
	if strings.Contains(defaultLog.String(), keyPart) {
		fmt.Println("FAIL: the key is in the default log")
		code = 1
	}
	os.Exit(code)
}

type harness struct {
	t        *testing.T
	b        *broker
	front    *httptest.Server
	upstream *httptest.Server
	log      safeBuffer
	answers  safeBuffer
}

func newHarness(t *testing.T, upstream http.HandlerFunc, change ...func(*limits)) *harness {
	t.Helper()
	h := &harness{t: t}
	h.upstream = httptest.NewUnstartedServer(upstream)
	h.upstream.EnableHTTP2 = true
	h.upstream.Config.ErrorLog = log.New(io.Discard, "", 0)
	h.upstream.StartTLS()
	t.Cleanup(h.upstream.Close)

	pool := x509.NewCertPool()
	pool.AddCert(h.upstream.Certificate())
	tr := newTransport(nil)
	tr.TLSClientConfig.RootCAs = pool
	t.Cleanup(tr.CloseIdleConnections)
	h.start(h.upstream.URL, tr, change...)
	return h
}

func (h *harness) start(upstream string, rt http.RoundTripper, change ...func(*limits)) {
	l := defaultLimits
	for _, f := range change {
		f(&l)
	}
	h.b = newBroker(upstream, testKey, rt, l, log.New(&h.log, "", 0))
	h.front = httptest.NewUnstartedServer(nil)
	h.front.Config = h.b.server()
	h.front.Start()
	h.t.Cleanup(func() {
		h.front.Close()
		if s := h.log.String(); strings.Contains(s, keyPart) {
			h.t.Error("the key is in the log")
		}
		if s := h.answers.String(); strings.Contains(s, keyPart) {
			h.t.Error("the key is in an answer")
		}
	})
}

type answer struct {
	status int
	header http.Header
	body   string
	err    error // the body did not end cleanly
}

func (h *harness) record(res *http.Response) answer {
	body, err := io.ReadAll(res.Body)
	res.Body.Close()
	fmt.Fprintln(&h.answers, res.Status, res.Header, res.Trailer, string(body))
	return answer{res.StatusCode, res.Header, string(body), err}
}

func (h *harness) open(ctx context.Context, body io.Reader) (*http.Response, error) {
	req, err := http.NewRequestWithContext(ctx, "POST", h.front.URL+"/v1/messages", body)
	if err != nil {
		return nil, err
	}
	return h.front.Client().Do(req)
}

func (h *harness) post(body string) answer {
	h.t.Helper()
	res, err := h.open(h.t.Context(), strings.NewReader(body))
	if err != nil {
		h.t.Error(err)
		return answer{}
	}
	return h.record(res)
}

func (h *harness) dial() net.Conn {
	h.t.Helper()
	c, err := net.Dial("tcp", h.front.Listener.Addr().String())
	if err != nil {
		h.t.Fatal(err)
	}
	c.SetDeadline(time.Now().Add(10 * time.Second))
	h.t.Cleanup(func() { c.Close() })
	return c
}

// raw sends the bytes as they are and reads one final answer.
func (h *harness) raw(request string) answer {
	h.t.Helper()
	c := h.dial()
	go io.WriteString(c, request)
	r := bufio.NewReader(c)
	for {
		res, err := http.ReadResponse(r, nil)
		if err != nil {
			h.t.Fatal(err)
		}
		if res.StatusCode != http.StatusContinue {
			return h.record(res)
		}
	}
}

// waitLog waits for the log line, which comes after the answer.
func (h *harness) waitLog(want string) {
	h.t.Helper()
	eventually(h.t, func() bool { return strings.Contains(h.log.String(), want) })
}

func eventually(t *testing.T, ok func() bool) {
	t.Helper()
	for end := time.Now().Add(5 * time.Second); !ok(); time.Sleep(2 * time.Millisecond) {
		if time.Now().After(end) {
			t.Fatal("condition did not become true")
		}
	}
}

func wait(t *testing.T, ch <-chan struct{}, what string) {
	t.Helper()
	select {
	case <-ch:
	case <-time.After(5 * time.Second):
		t.Fatal("timeout: " + what)
	}
}

func checkError(t *testing.T, a answer, status int, message string) {
	t.Helper()
	var e struct{ Error struct{ Message string } }
	if a.status != status {
		t.Errorf("status %d, want %d", a.status, status)
	}
	if err := json.Unmarshal([]byte(a.body), &e); err != nil || e.Error.Message == "" {
		t.Errorf("body is not an error object: %q", a.body)
	}
	if message != "" && e.Error.Message != message {
		t.Errorf("message %q, want %q", e.Error.Message, message)
	}
}

func okUpstream(w http.ResponseWriter, r *http.Request) {
	io.Copy(io.Discard, r.Body)
	io.WriteString(w, "ok")
}

func part(w http.ResponseWriter, s string) {
	io.WriteString(w, s)
	w.(http.Flusher).Flush()
}

func readPart(t *testing.T, r io.Reader, want string) {
	t.Helper()
	got := make([]byte, len(want))
	if _, err := io.ReadFull(r, got); err != nil || string(got) != want {
		t.Fatalf("part %q, %v; want %q", got, err, want)
	}
}

// Item 1: start.

func TestListenAddress(t *testing.T) {
	for _, a := range []string{"127.0.0.1:940", "127.5.6.7:0", "[::1]:940"} {
		if err := checkListen(a); err != nil {
			t.Errorf("%s refused: %v", a, err)
		}
	}
	for _, a := range []string{"", ":940", "0.0.0.0:940", "[::]:940", "localhost:940", "10.0.0.1:940",
		"127.0.0.1", "127.0.0.1:", "127.0.0.1:http", "127.0.0.1:70000", "[::1%lo]:1"} {
		if checkListen(a) == nil {
			t.Errorf("%q accepted", a)
		}
	}
}

func TestUpstreamAndProxyForm(t *testing.T) {
	for _, s := range []string{"https://radius.pi.dev", "https://radius.pi.dev:8443"} {
		if _, err := checkUpstream(s); err != nil {
			t.Errorf("%s refused", s)
		}
	}
	for _, s := range []string{"", "radius.pi.dev", "http://radius.pi.dev", "https://", "https://:443",
		"https://h/", "https://h/v1", "https://u@h", "https://u:p@h", "https://h?", "https://h?a=1",
		"https://h#", "https://h#f", "https://h:", "https:h", "HTTPS://h"} {
		if _, err := checkUpstream(s); err == nil {
			t.Errorf("%q accepted", s)
		}
	}
	if u, err := parseProxy(""); u != nil || err != nil {
		t.Error("empty proxy must mean direct")
	}
	if u, err := parseProxy("http://127.0.0.1:3131"); err != nil || u.Host != "127.0.0.1:3131" {
		t.Error("proxy refused", err)
	}
	for _, s := range []string{"127.0.0.1:3131", "http://h", "https://h:1", "http://u:p@h:1", "http://h:1/", "socks5://h:1"} {
		if _, err := parseProxy(s); err == nil {
			t.Errorf("proxy %q accepted", s)
		}
	}
}

func keyFile(t *testing.T, content string) string {
	t.Helper()
	p := filepath.Join(t.TempDir(), "key")
	if err := os.WriteFile(p, []byte(content), 0o600); err != nil {
		t.Fatal(err)
	}
	return p
}

func TestReadKey(t *testing.T) {
	long := strings.Repeat("k", maxKeyFile-1)
	for content, want := range map[string]string{testKey: testKey, testKey + "\n": testKey, long + "\n": long} {
		if got, err := readKey(keyFile(t, content)); err != nil || got != want {
			t.Errorf("good key refused: %v", err)
		}
	}
	for name, content := range map[string]string{
		"empty": "", "only newline": "\n", "two newlines": testKey + "\n\n", "CRLF": testKey + "\r\n",
		"space": testKey + " x", "leading space": " " + testKey, "tab": testKey + "\t", "NUL": testKey + "\x00",
		"DEL": testKey + "\x7f", "non-ASCII": testKey + "é", "two lines": testKey + "\n" + testKey,
		"too large": testKey + strings.Repeat("k", maxKeyFile),
	} {
		got, err := readKey(keyFile(t, content))
		if err == nil || got != "" {
			t.Errorf("%s accepted", name)
		} else if strings.Contains(err.Error(), keyPart) {
			t.Errorf("%s: the error has the key", name)
		}
	}
	// The key given as the path by mistake.
	if _, err := readKey(testKey); err == nil || strings.Contains(err.Error(), keyPart) {
		t.Error("missing file: want an error without the path")
	}
}

func TestRunRefusesBadFlags(t *testing.T) {
	good := keyFile(t, testKey)
	for _, args := range [][]string{
		{"-listen", "0.0.0.0:0", "-upstream", "https://h", "-key-file", good},
		{"-upstream", "http://h", "-key-file", good},
		{"-upstream", "https://h", "-proxy", "h:1", "-key-file", good},
		{"-upstream", "https://h", "-key-file", keyFile(t, testKey+" ")},
		{"-upstream", "https://h"},
		{"-upstream", "https://h", "-key-file", good, "extra"},
		{"-insecure"},
	} {
		var out safeBuffer
		ctx, cancel := context.WithTimeout(t.Context(), time.Second)
		err := run(ctx, args, &out)
		cancel()
		if err == nil {
			t.Errorf("%q accepted", args)
		} else if strings.Contains(err.Error()+out.String(), keyPart) {
			t.Error("the key is in an error")
		}
	}
	c, err := parseConfig([]string{"-upstream", "https://radius.pi.dev", "-key-file", good}, io.Discard)
	if err != nil || c.listen != "127.0.0.1:940" || c.proxy != nil || c.key != testKey {
		t.Error("defaults are wrong", err)
	}
}

// Item 2: targets and methods.

func TestTargets(t *testing.T) {
	var hits atomic.Int32
	var seen sync.Map
	h := newHarness(t, func(w http.ResponseWriter, r *http.Request) {
		hits.Add(1)
		seen.Store(r.RequestURI, true)
	})
	send := func(line, extra string) answer {
		return h.raw(line + "\r\nHost: x\r\n" + extra + "Content-Length: 0\r\n\r\n")
	}
	for _, c := range []struct {
		line, extra string
		status      int
	}{
		{"POST /v1/messages?x=1 HTTP/1.1", "", 404},
		{"POST /v1/messages? HTTP/1.1", "", 404},
		{"POST /v1/%6Dessages HTTP/1.1", "", 404},
		{"POST /v1%2Fmessages HTTP/1.1", "", 404},
		{"POST http://127.0.0.1/v1/messages HTTP/1.1", "", 404},
		{"POST //v1/messages HTTP/1.1", "", 404},
		{"POST /v1//messages HTTP/1.1", "", 404},
		{"POST /v1/messages/ HTTP/1.1", "", 404},
		{"POST /v1/./messages HTTP/1.1", "", 404},
		{"POST /v1/models HTTP/1.1", "", 404},
		{"OPTIONS * HTTP/1.1", "", 404},
		{"GET /v1/messages HTTP/1.1", "", 405},
		{"PUT /v1/image HTTP/1.1", "", 405},
		{"OPTIONS /v1/decision HTTP/1.1", "", 405},
		{"CONNECT radius.pi.dev:443 HTTP/1.1", "", 405},
		{"CONNECT /v1/messages HTTP/1.1", "", 405},
		{"POST /v1/messages HTTP/1.1", "Connection: Upgrade\r\nUpgrade: websocket\r\n", 400},
		{"POST /v1/messages HTTP/1.0", "", 505},
	} {
		if a := send(c.line, c.extra); a.status != c.status {
			t.Errorf("%s: status %d, want %d", c.line, a.status, c.status)
		} else {
			checkError(t, a, c.status, "")
		}
	}
	if n := hits.Load(); n != 0 {
		t.Fatalf("%d refused requests reached the upstream", n)
	}
	for p := range paths {
		if a := send("POST "+p+" HTTP/1.1", ""); a.status != 200 {
			t.Errorf("%s: status %d", p, a.status)
		}
		if _, ok := seen.Load(p); !ok {
			t.Errorf("%s did not arrive", p)
		}
	}
}

// Item 3: request headers.

func TestRequestHeaders(t *testing.T) {
	type got struct {
		header, trailer http.Header
		host, body      string
	}
	ch := make(chan got, 1)
	h := newHarness(t, func(w http.ResponseWriter, r *http.Request) {
		body, _ := io.ReadAll(r.Body)
		ch <- got{r.Header.Clone(), r.Trailer.Clone(), r.Host, string(body)}
	})
	h.raw("POST /v1/messages HTTP/1.1\r\nHost: evil.example\r\n" +
		"Accept: text/event-stream\r\nContent-Type: application/json\r\nUser-Agent: agent/1\r\n" +
		"Authorization: Bearer dummy\r\nProxy-Authorization: Basic x\r\nCookie: a=b\r\nX-Api-Key: dummy\r\n" +
		"X-Forwarded-For: 1.2.3.4\r\nAccept-Encoding: br\r\nExpect: 100-continue\r\n" +
		"Transfer-Encoding: chunked\r\nTrailer: X-Extra\r\n\r\n2\r\n{}\r\n0\r\nX-Extra: 1\r\n\r\n")
	g := <-ch
	allowed := []string{"Accept", "Authorization", "Content-Length", "Content-Type", "User-Agent"}
	for name := range g.header {
		if !slices.Contains(allowed, name) {
			t.Errorf("header %s arrived", name)
		}
	}
	for name, want := range map[string]string{
		"Authorization": "Bearer " + testKey, "Accept": "text/event-stream",
		"Content-Type": "application/json", "User-Agent": "agent/1",
	} {
		if v := g.header.Values(name); len(v) != 1 || v[0] != want {
			t.Errorf("header %s is wrong", name)
		}
	}
	if g.host != strings.TrimPrefix(h.upstream.URL, "https://") || len(g.trailer) != 0 || g.body != "{}" {
		t.Errorf("host %q, trailer %v, body %q", g.host, g.trailer, g.body)
	}

	h.raw("POST /v1/messages HTTP/1.1\r\nHost: x\r\nContent-Length: 0\r\n\r\n")
	if g := <-ch; len(g.header.Values("User-Agent")) != 0 {
		t.Error("the broker added a User-Agent")
	}
}

// Item 4: redirects and refused login.

func TestRedirectNotFollowed(t *testing.T) {
	var hits, status atomic.Int32
	h := newHarness(t, func(w http.ResponseWriter, r *http.Request) {
		hits.Add(1)
		w.Header().Set("Location", "/v1/image")
		w.WriteHeader(int(status.Load()))
	})
	for _, s := range []int32{301, 302, 303, 304, 307, 308} {
		status.Store(s)
		hits.Store(0)
		a := h.post("{}")
		checkError(t, a, 502, "the model service sent a redirect")
		if a.header.Get("Location") != "" || hits.Load() != 1 {
			t.Errorf("%d: followed or passed on", s)
		}
	}
}

func TestLoginRefusedHidesBody(t *testing.T) {
	var status atomic.Int32
	h := newHarness(t, func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("X-Request-Id", r.Header.Get("Authorization"))
		w.WriteHeader(int(status.Load()))
		io.WriteString(w, "bad key "+r.Header.Get("Authorization"))
	})
	for _, s := range []int32{401, 403, 407} {
		status.Store(s)
		checkError(t, h.post("{}"), 502, "the broker login was refused; tell the user")
	}
}

func TestOtherStatusPassesThrough(t *testing.T) {
	var status atomic.Int32
	h := newHarness(t, func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(int(status.Load()))
		io.WriteString(w, `{"from":"upstream"}`)
	})
	for _, s := range []int{200, 201, 400, 404, 413, 429, 500, 529} {
		status.Store(int32(s))
		if a := h.post("{}"); a.status != s || a.body != `{"from":"upstream"}` || a.err != nil {
			t.Errorf("%d: got %d %q %v", s, a.status, a.body, a.err)
		}
	}
}

// Item 5: response headers.

func TestResponseHeaders(t *testing.T) {
	var untyped atomic.Bool
	h := newHarness(t, func(w http.ResponseWriter, r *http.Request) {
		if untyped.Load() {
			w.Header()["Content-Type"] = nil
		} else {
			w.Header().Set("Content-Type", "application/json")
		}
		for k, v := range map[string]string{"Cache-Control": "no-store", "Retry-After": "7", "X-Request-Id": "r1",
			"Set-Cookie": "a=b", "X-Secret": "s", "Server": "up", "Www-Authenticate": "x", "Trailer": "X-Tail"} {
			w.Header().Set(k, v)
		}
		part(w, "<html>")
		w.Header().Set("X-Tail", "tail")
	})
	res, err := h.open(t.Context(), strings.NewReader("{}"))
	if err != nil {
		t.Fatal(err)
	}
	a := h.record(res)
	allowed := []string{"Content-Type", "Cache-Control", "Retry-After", "X-Request-Id", "Date"}
	for name := range a.header {
		if !slices.Contains(allowed, name) {
			t.Errorf("header %s passed", name)
		}
	}
	for _, name := range allowed[:4] {
		if a.header.Get(name) == "" {
			t.Errorf("header %s is missing", name)
		}
	}
	if len(res.Trailer) != 0 || a.body != "<html>" {
		t.Errorf("trailer %v, body %q", res.Trailer, a.body)
	}
	untyped.Store(true)
	if a := h.post("{}"); a.header.Get("Content-Type") != "" {
		t.Error("the broker guessed a Content-Type")
	}
}

// Item 6: stream and disconnect.

func TestStreamsPartByPart(t *testing.T) {
	next := make(chan struct{})
	h := newHarness(t, func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "text/event-stream")
		w.(http.Flusher).Flush()
		<-next
		part(w, "data: 1\n\n")
		<-next
		part(w, "data: 2\n\n")
	})
	// The headers arrive before the first part.
	ctx, cancel := context.WithTimeout(t.Context(), 5*time.Second)
	defer cancel()
	res, err := h.open(ctx, strings.NewReader("{}"))
	if err != nil {
		t.Fatal(err)
	}
	defer res.Body.Close()
	next <- struct{}{}
	readPart(t, res.Body, "data: 1\n\n")
	next <- struct{}{}
	readPart(t, res.Body, "data: 2\n\n")
}

func TestCallerDisconnectCancelsUpstream(t *testing.T) {
	for name, sendHeaders := range map[string]bool{"before headers": false, "in the stream": true} {
		t.Run(name, func(t *testing.T) {
			arrived, canceled := make(chan struct{}), make(chan struct{})
			h := newHarness(t, func(w http.ResponseWriter, r *http.Request) {
				io.Copy(io.Discard, r.Body)
				if sendHeaders {
					part(w, "a")
				}
				close(arrived)
				<-r.Context().Done()
				close(canceled)
			})
			ctx, cancel := context.WithCancel(t.Context())
			defer cancel()
			done := make(chan struct{})
			go func() {
				defer close(done)
				if res, err := h.open(ctx, strings.NewReader("{}")); err == nil {
					io.Copy(io.Discard, res.Body)
					res.Body.Close()
				}
			}()
			wait(t, arrived, "upstream")
			cancel()
			wait(t, canceled, "upstream cancel")
			wait(t, done, "caller")
			h.waitLog("reason=caller_gone")
		})
	}
}

// Item 7: limits.

func TestDefaultLimits(t *testing.T) {
	want := limits{32 << 20, 16, 64 << 10, 10 * time.Second, time.Minute, 2 * time.Minute,
		10 * time.Minute, 2 * time.Minute, 10 * time.Second}
	if defaultLimits != want {
		t.Errorf("%+v", defaultLimits)
	}
	s := newBroker("", "", nil, defaultLimits, log.Default()).server()
	if s.ReadTimeout != 0 || s.WriteTimeout != 0 || s.ReadHeaderTimeout != 10*time.Second {
		t.Error("server timeouts are wrong: no total time limit is allowed")
	}
}

func TestBodyLimit(t *testing.T) {
	var hits atomic.Int32
	h := newHarness(t, func(w http.ResponseWriter, r *http.Request) {
		hits.Add(1)
		n, _ := io.Copy(io.Discard, r.Body)
		fmt.Fprint(w, n)
	}, func(l *limits) { l.body = 1024 })
	if a := h.post(strings.Repeat("a", 1024)); a.body != "1024" {
		t.Error("a body at the limit was refused", a.status)
	}
	checkError(t, h.post(strings.Repeat("a", 1025)), 413, "")
	// No Content-Length: the limit counts while it reads.
	res, err := h.open(t.Context(), io.MultiReader(strings.NewReader(strings.Repeat("a", 2000))))
	if err != nil {
		t.Fatal(err)
	}
	checkError(t, h.record(res), 413, "")
	if hits.Load() != 1 {
		t.Error("a large body reached the upstream")
	}
}

func TestBadBody(t *testing.T) {
	h := newHarness(t, okUpstream)
	a := h.raw("POST /v1/messages HTTP/1.1\r\nHost: x\r\nTransfer-Encoding: chunked\r\n\r\nzz\r\n")
	checkError(t, a, 400, "cannot read the request body")
}

func TestSlots(t *testing.T) {
	release := make(chan struct{})
	var running atomic.Int32
	h := newHarness(t, func(w http.ResponseWriter, r *http.Request) {
		running.Add(1)
		<-release
	}, func(l *limits) { l.slots = 2 })
	var wg sync.WaitGroup
	for range 2 {
		wg.Go(func() { h.post("{}") })
	}
	eventually(t, func() bool { return running.Load() == 2 })
	// The body never comes: the answer must not wait for it.
	a := h.raw("POST /v1/messages HTTP/1.1\r\nHost: x\r\nContent-Length: 1000000\r\n\r\n")
	checkError(t, a, 503, "")
	if a.header.Get("Retry-After") == "" {
		t.Error("no Retry-After")
	}
	close(release)
	wg.Wait()
}

func TestSlotReturnsAfterEachEnd(t *testing.T) {
	var mode atomic.Value
	mode.Store("ok")
	h := newHarness(t, func(w http.ResponseWriter, r *http.Request) {
		m := mode.Load().(string)
		io.Copy(io.Discard, r.Body)
		switch m {
		case "ok":
			io.WriteString(w, "ok")
		case "400", "401", "302":
			var s int
			fmt.Sscan(m, &s)
			w.WriteHeader(s)
		case "drop":
			panic(http.ErrAbortHandler)
		case "break":
			part(w, "a")
			panic(http.ErrAbortHandler)
		case "silent":
			<-r.Context().Done()
		case "stall", "gone":
			part(w, "a")
			<-r.Context().Done()
		}
	}, func(l *limits) {
		l.slots, l.body, l.bodyRead, l.silence = 1, 100, 100*time.Millisecond, 200*time.Millisecond
	})

	free := func(after string) {
		t.Helper()
		eventually(t, func() bool { return len(h.b.slots) == 0 })
		mode.Store("ok")
		if a := h.post("{}"); a.status != 200 {
			t.Fatalf("after %s: status %d", after, a.status)
		}
		eventually(t, func() bool { return len(h.b.slots) == 0 })
	}
	for _, m := range []string{"ok", "400", "401", "302", "drop", "break", "silent", "stall"} {
		mode.Store(m)
		h.post("{}")
		free(m)
	}
	mode.Store("gone")
	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	res, err := h.open(ctx, strings.NewReader("{}"))
	if err != nil {
		t.Fatal(err)
	}
	readPart(t, res.Body, "a")
	cancel()
	free("caller gone")

	h.post(strings.Repeat("a", 101))
	free("large body")
	h.raw("POST /v1/messages HTTP/1.1\r\nHost: x\r\nTransfer-Encoding: chunked\r\n\r\nzz\r\n")
	free("bad body")
	h.raw("POST /v1/messages HTTP/1.1\r\nHost: x\r\nContent-Length: 10\r\n\r\n12")
	free("slow body")
}

func TestHeaderReadTime(t *testing.T) {
	h := newHarness(t, okUpstream, func(l *limits) { l.headerRead = 100 * time.Millisecond })
	c := h.dial()
	io.WriteString(c, "POST /v1/messages HTTP/1.1\r\nHost: x\r\n")
	if _, err := io.ReadAll(c); err != nil {
		t.Error("the connection stayed open:", err)
	}
}

func TestHeaderSize(t *testing.T) {
	h := newHarness(t, okUpstream)
	send := func(n int) int {
		return h.raw("POST /v1/messages HTTP/1.1\r\nHost: x\r\nContent-Length: 0\r\nX-Big: " +
			strings.Repeat("a", n) + "\r\n\r\n").status
	}
	if s := send(60 << 10); s != 200 {
		t.Error("60 KiB:", s)
	}
	if s := send(65 << 10); s != 431 {
		t.Error("65 KiB:", s)
	}
}

func TestSlowBody(t *testing.T) {
	h := newHarness(t, okUpstream, func(l *limits) { l.bodyRead = 100 * time.Millisecond })
	a := h.raw("POST /v1/messages HTTP/1.1\r\nHost: x\r\nContent-Length: 10\r\n\r\n12")
	checkError(t, a, 408, "")
}

func TestStreamOutlivesBodyReadLimit(t *testing.T) {
	const limit = 100 * time.Millisecond
	h := newHarness(t, func(w http.ResponseWriter, r *http.Request) {
		io.Copy(io.Discard, r.Body)
		part(w, "a")
		select {
		case <-time.After(4 * limit):
			part(w, "b")
		case <-r.Context().Done():
		}
	}, func(l *limits) { l.bodyRead = limit })
	for name, body := range map[string]io.Reader{
		"empty":   nil,
		"sized":   strings.NewReader("{}"),
		"chunked": io.MultiReader(strings.NewReader("{}")),
	} {
		res, err := h.open(t.Context(), body)
		if err != nil {
			t.Fatal(name, err)
		}
		if a := h.record(res); a.body != "ab" || a.err != nil {
			t.Errorf("%s: %q %v", name, a.body, a.err)
		}
	}
}

func TestNoTotalTimeLimit(t *testing.T) {
	h := newHarness(t, func(w http.ResponseWriter, r *http.Request) {
		for range 8 {
			time.Sleep(60 * time.Millisecond)
			part(w, "a")
		}
	}, func(l *limits) {
		l.silence, l.write, l.bodyRead = 300*time.Millisecond, 300*time.Millisecond, 300*time.Millisecond
	})
	if a := h.post("{}"); a.body != "aaaaaaaa" || a.err != nil {
		t.Errorf("%q %v", a.body, a.err)
	}
}

func TestSilentUpstream(t *testing.T) {
	var sendPart atomic.Bool
	h := newHarness(t, func(w http.ResponseWriter, r *http.Request) {
		io.Copy(io.Discard, r.Body)
		if sendPart.Load() {
			part(w, "a")
		}
		<-r.Context().Done()
	}, func(l *limits) { l.silence = 100 * time.Millisecond })
	checkError(t, h.post("{}"), 504, "the model service did not answer in time")
	sendPart.Store(true)
	if a := h.post("{}"); a.body != "a" || a.err == nil {
		t.Errorf("want a broken stream, got %q %v", a.body, a.err)
	}
	h.waitLog("status=200 in=2 out=1")
	h.waitLog("reason=upstream_silent")
}

func TestCallerThatDoesNotRead(t *testing.T) {
	canceled := make(chan struct{})
	h := newHarness(t, func(w http.ResponseWriter, r *http.Request) {
		defer close(canceled)
		buf := make([]byte, 64<<10)
		for r.Context().Err() == nil {
			if _, err := w.Write(buf); err != nil {
				return
			}
		}
	}, func(l *limits) { l.write = 200 * time.Millisecond })
	c := h.dial()
	io.WriteString(c, "POST /v1/messages HTTP/1.1\r\nHost: x\r\nContent-Length: 0\r\n\r\n")
	wait(t, canceled, "upstream cancel")
	h.waitLog("reason=caller_slow")
}

// Item 8: broken upstream stream.

func TestBrokenUpstreamStream(t *testing.T) {
	for _, http2 := range []bool{true, false} {
		h := newHarness(t, func(w http.ResponseWriter, r *http.Request) {
			part(w, fmt.Sprint(r.ProtoMajor))
			panic(http.ErrAbortHandler)
		})
		want := "2"
		if !http2 {
			h.b.rt.(*http.Transport).ForceAttemptHTTP2 = false
			want = "1"
		}
		if a := h.post("{}"); a.status != 200 || a.body != want || a.err == nil {
			t.Errorf("http2=%v: want a broken stream, got %d %q %v", http2, a.status, a.body, a.err)
		}
		h.waitLog("reason=upstream_error")
	}
}

// Item 9: errors of the broker.

type failing struct{}

func (failing) RoundTrip(r *http.Request) (*http.Response, error) {
	return nil, errors.New("dial internal-canary: " + r.Header.Get("Authorization"))
}

func TestTransportErrorTextIsHidden(t *testing.T) {
	h := &harness{t: t}
	h.start("https://upstream.invalid", failing{})
	a := h.post("{}")
	checkError(t, a, 502, "cannot reach the model service")
	h.waitLog("reason=upstream_error")
	if strings.Contains(a.body+h.log.String(), "canary") {
		t.Error("the transport text is visible")
	}
}

// Item 10: log.

func TestLog(t *testing.T) {
	h := newHarness(t, okUpstream)
	h.post("body-canary")
	h.waitLog("method=POST path=/v1/messages status=200 in=11 out=2 dur=")
	h.waitLog("reason=ok")
	h.raw("CANARY /canary?canary HTTP/1.1\r\nHost: canary\r\nX-Canary: canary\r\n\r\n")
	h.waitLog("method=other path=other status=404 in=0")
	// Requests that net/http refuses itself.
	h.raw("POST /canary canary\r\n\r\n")
	h.raw("POST /v1/messages HTTP/1.1\r\nHost: x\r\nTransfer-Encoding: canary\r\n\r\n")
	h.front.Config.ErrorLog.Printf("canary")
	h.waitLog("net/http reported an error (text left out)")
	if s := h.log.String(); strings.Contains(strings.ToLower(s), "canary") {
		t.Error("caller text is in the log:", s)
	}
}

// Item 11: TLS and transport.

func TestTransportSettings(t *testing.T) {
	tr := newTransport(nil)
	c := tr.TLSClientConfig
	if c.MinVersion != tls.VersionTLS12 || c.InsecureSkipVerify || !tr.DisableCompression || tr.Proxy != nil {
		t.Error("transport settings are wrong")
	}
}

func TestHTTP2ToUpstream(t *testing.T) {
	h := newHarness(t, func(w http.ResponseWriter, r *http.Request) { fmt.Fprint(w, r.ProtoMajor) })
	if a := h.post("{}"); a.body != "2" {
		t.Error("protocol", a.body)
	}
}

func TestBadTLSIsRefused(t *testing.T) {
	up := httptest.NewUnstartedServer(http.HandlerFunc(okUpstream))
	up.Config.ErrorLog = log.New(io.Discard, "", 0)
	up.TLS = &tls.Config{MinVersion: tls.VersionTLS10, MaxVersion: tls.VersionTLS11}
	up.StartTLS()
	defer up.Close()
	pool := x509.NewCertPool()
	pool.AddCert(up.Certificate())
	old := newTransport(nil)
	old.TLSClientConfig.RootCAs = pool

	untrusted := httptest.NewUnstartedServer(http.HandlerFunc(okUpstream))
	untrusted.Config.ErrorLog = up.Config.ErrorLog
	untrusted.StartTLS()
	defer untrusted.Close()

	for name, c := range map[string]struct {
		url string
		tr  *http.Transport
	}{"TLS 1.1": {up.URL, old}, "unknown certificate": {untrusted.URL, newTransport(nil)}} {
		t.Run(name, func(t *testing.T) {
			h := &harness{t: t}
			h.start(c.url, c.tr)
			checkError(t, h.post("{}"), 502, "cannot reach the model service")
		})
	}
}

// falseProxy refuses each request and reports its head.
func falseProxy(t *testing.T) (string, <-chan *http.Request) {
	l, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { l.Close() })
	got := make(chan *http.Request, 10)
	go func() {
		for {
			c, err := l.Accept()
			if err != nil {
				return
			}
			c.SetDeadline(time.Now().Add(5 * time.Second))
			if r, err := http.ReadRequest(bufio.NewReader(c)); err == nil {
				got <- r
			}
			io.WriteString(c, "HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
			c.Close()
		}
	}()
	return "http://" + l.Addr().String(), got
}

func TestProxyFlag(t *testing.T) {
	addr, got := falseProxy(t)
	proxy, err := parseProxy(addr)
	if err != nil {
		t.Fatal(err)
	}
	h := &harness{t: t}
	h.start("https://upstream.invalid", newTransport(proxy))
	checkError(t, h.post("{}"), 502, "cannot reach the model service")
	select {
	case r := <-got:
		if r.Method != "CONNECT" || r.RequestURI != "upstream.invalid:443" {
			t.Error("proxy got", r.Method, r.RequestURI)
		}
		if r.Header.Get("Authorization") != "" {
			t.Error("the key went to the proxy")
		}
	default:
		t.Error("the proxy got nothing")
	}
}

func TestProxyEnvironmentIgnored(t *testing.T) {
	addr, got := falseProxy(t)
	for _, name := range []string{"HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "ALL_PROXY"} {
		t.Setenv(name, addr)
	}
	h := &harness{t: t}
	h.start("https://upstream.invalid", newTransport(nil))
	checkError(t, h.post("{}"), 502, "")
	if len(got) != 0 {
		t.Error("the environment proxy was used")
	}
}

// Item 12: shutdown.

func TestShutdown(t *testing.T) {
	for name, finishes := range map[string]bool{"request ends in time": true, "request is too long": false} {
		t.Run(name, func(t *testing.T) {
			release := make(chan struct{})
			h := newHarness(t, func(w http.ResponseWriter, r *http.Request) {
				part(w, "a")
				select {
				case <-release:
					part(w, "b")
				case <-r.Context().Done():
				}
			})
			l, err := net.Listen("tcp", "127.0.0.1:0")
			if err != nil {
				t.Fatal(err)
			}
			grace := 5 * time.Second
			if !finishes {
				grace = 100 * time.Millisecond
			}
			ctx, stop := context.WithCancel(t.Context())
			defer stop()
			done := make(chan error, 1)
			go func() { done <- serve(ctx, h.b.server(), l, grace) }()

			res, err := http.Post("http://"+l.Addr().String()+"/v1/messages", "application/json", nil)
			if err != nil {
				t.Fatal(err)
			}
			readPart(t, res.Body, "a")
			stop()
			eventually(t, func() bool {
				c, err := net.Dial("tcp", l.Addr().String())
				if err == nil {
					c.Close()
				}
				return err != nil
			})
			if finishes {
				close(release)
			}
			a := h.record(res)
			if finishes && (a.body != "b" || a.err != nil) || !finishes && a.err == nil {
				t.Errorf("%q %v", a.body, a.err)
			}
			select {
			case err := <-done:
				if err != nil {
					t.Error(err)
				}
			case <-time.After(5 * time.Second):
				t.Fatal("serve did not end")
			}
		})
	}
}

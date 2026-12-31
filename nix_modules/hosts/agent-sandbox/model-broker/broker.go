package main

import (
	"bytes"
	"context"
	"crypto/tls"
	"errors"
	"io"
	"log"
	"net"
	"net/http"
	"net/url"
	"os"
	"strconv"
	"time"
)

type limits struct {
	body       int64
	slots      int
	header     int
	headerRead time.Duration
	bodyRead   time.Duration
	write      time.Duration // for each write to the caller
	silence    time.Duration // upstream sends nothing
	idle       time.Duration // connection of a caller between requests
	grace      time.Duration // running requests at shutdown
}

var defaultLimits = limits{
	body:       32 << 20,
	slots:      16,
	header:     64 << 10,
	headerRead: 10 * time.Second,
	bodyRead:   time.Minute,
	write:      2 * time.Minute,
	silence:    10 * time.Minute,
	idle:       2 * time.Minute,
	grace:      10 * time.Second,
}

var paths = map[string]bool{
	"/v1/messages": true,
	"/v1/decision": true,
	"/v1/image":    true,
}

var (
	requestHeaders  = []string{"Accept", "Content-Type", "User-Agent"}
	responseHeaders = []string{"Content-Type", "Cache-Control", "Retry-After", "X-Request-Id"}
)

var errSilent = errors.New("upstream silent")

type broker struct {
	upstream string
	key      string
	rt       http.RoundTripper
	limits   limits
	slots    chan struct{}
	log      *log.Logger
}

func newBroker(upstream, key string, rt http.RoundTripper, l limits, logger *log.Logger) *broker {
	return &broker{upstream, key, rt, l, make(chan struct{}, l.slots), logger}
}

// newTransport never reads the proxy variables of the environment.
func newTransport(proxy *url.URL) *http.Transport {
	t := &http.Transport{
		DialContext:         (&net.Dialer{Timeout: 30 * time.Second}).DialContext,
		TLSClientConfig:     &tls.Config{MinVersion: tls.VersionTLS12},
		TLSHandshakeTimeout: 10 * time.Second,
		ForceAttemptHTTP2:   true,
		DisableCompression:  true,
		IdleConnTimeout:     90 * time.Second,
	}
	if proxy != nil {
		t.Proxy = http.ProxyURL(proxy)
	}
	return t
}

func (b *broker) server() *http.Server {
	return &http.Server{
		Handler:           b,
		ReadHeaderTimeout: b.limits.headerRead,
		IdleTimeout:       b.limits.idle,
		// net/http reads 4 KiB more than this value.
		MaxHeaderBytes:               b.limits.header - 4<<10,
		DisableGeneralOptionsHandler: true,
		ErrorLog:                     log.New(fixedLine{b.log}, "", 0),
	}
}

// fixedLine replaces each message, because it can quote text from a peer.
type fixedLine struct{ log *log.Logger }

func (f fixedLine) Write(p []byte) (int, error) {
	f.log.Print("net/http reported an error (text left out)")
	return len(p), nil
}

// exchange is the state of one request.
type exchange struct {
	w      http.ResponseWriter
	rc     *http.ResponseController
	limit  time.Duration
	status int
	in     int
	out    int
	reason string
}

func (x *exchange) armWrite() {
	x.rc.SetWriteDeadline(time.Now().Add(x.limit))
}

func (x *exchange) write(p []byte) error {
	x.armWrite()
	n, err := x.w.Write(p)
	x.out += n
	return err
}

// fail sends an error of the broker. msg must be a fixed text.
func (x *exchange) fail(status int, reason, msg string) {
	x.status, x.reason = status, reason
	x.w.Header().Set("Content-Type", "application/json")
	x.w.WriteHeader(status)
	x.write([]byte(`{"error":{"message":` + strconv.Quote(msg) + "}}\n"))
}

func (b *broker) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	start := time.Now()
	x := &exchange{w: w, rc: http.NewResponseController(w), limit: b.limits.write, reason: "ok"}

	// Method and target are text of the caller. Log only known values.
	method, path := "other", "other"
	switch r.Method {
	case "GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "CONNECT", "TRACE":
		method = r.Method
	}
	if paths[r.RequestURI] {
		path = r.RequestURI
	}
	defer func() {
		b.log.Printf("method=%s path=%s status=%d in=%d out=%d dur=%s reason=%s",
			method, path, x.status, x.in, x.out, time.Since(start).Round(time.Millisecond), x.reason)
	}()

	// The read limit also covers the body that net/http drains after a
	// refusal.
	x.rc.SetReadDeadline(start.Add(b.limits.bodyRead))
	x.armWrite()

	switch {
	case r.Method == http.MethodConnect:
		x.fail(http.StatusMethodNotAllowed, "method", "CONNECT is not allowed")
		return
	case path == "other":
		x.fail(http.StatusNotFound, "target", "unknown path")
		return
	case r.Method != http.MethodPost:
		w.Header().Set("Allow", http.MethodPost)
		x.fail(http.StatusMethodNotAllowed, "method", "only POST is allowed")
		return
	case len(r.Header.Values("Upgrade")) > 0:
		x.fail(http.StatusBadRequest, "upgrade", "Upgrade is not allowed")
		return
	case !r.ProtoAtLeast(1, 1):
		// HTTP/1.0 has no chunks, so a broken stream would look complete.
		x.fail(http.StatusHTTPVersionNotSupported, "version", "HTTP/1.1 is necessary")
		return
	}

	select {
	case b.slots <- struct{}{}:
		defer func() { <-b.slots }()
	default:
		w.Header().Set("Retry-After", "1")
		x.fail(http.StatusServiceUnavailable, "busy", "too many requests at the same time")
		return
	}

	body, ok := b.readBody(x, r)
	if !ok {
		return
	}
	b.forward(x, r, body)
}

func (b *broker) readBody(x *exchange, r *http.Request) ([]byte, bool) {
	tooLarge := func() {
		x.fail(http.StatusRequestEntityTooLarge, "body_too_large", "the request body is too large")
	}
	if r.ContentLength > b.limits.body {
		tooLarge()
		return nil, false
	}
	body, err := io.ReadAll(http.MaxBytesReader(x.w, r.Body, b.limits.body))
	x.in = len(body)
	if err != nil {
		x.w.Header().Set("Connection", "close")
		var tooMany *http.MaxBytesError
		switch {
		case errors.As(err, &tooMany):
			tooLarge()
		case errors.Is(err, os.ErrDeadlineExceeded):
			x.fail(http.StatusRequestTimeout, "body_timeout", "the request body came too slowly")
		default:
			x.fail(http.StatusBadRequest, "body_read", "cannot read the request body")
		}
		return nil, false
	}
	// A read deadline that stays set cancels the request context when it
	// ends, and with it a long answer.
	x.rc.SetReadDeadline(time.Time{})
	return body, true
}

func (b *broker) forward(x *exchange, r *http.Request, body []byte) {
	ctx, cancel := context.WithCancelCause(r.Context())
	defer cancel(nil)
	silent := time.AfterFunc(b.limits.silence, func() { cancel(errSilent) })
	defer silent.Stop()

	// cause says why the upstream side stopped.
	cause := func() string {
		switch {
		case context.Cause(ctx) == errSilent:
			return "upstream_silent"
		case r.Context().Err() != nil:
			return "caller_gone"
		}
		return "upstream_error"
	}

	req, err := http.NewRequestWithContext(ctx, http.MethodPost, b.upstream+r.RequestURI, bytes.NewReader(body))
	if err != nil {
		x.fail(http.StatusBadGateway, "upstream_error", "cannot make the request to the model service")
		return
	}
	for _, name := range requestHeaders {
		if v := r.Header.Values(name); len(v) > 0 {
			req.Header[name] = v
		}
	}
	if _, ok := req.Header["User-Agent"]; !ok {
		req.Header.Set("User-Agent", "") // stops the default of Go
	}
	req.Header.Set("Authorization", "Bearer "+b.key)

	// RoundTrip does not follow redirects.
	res, err := b.rt.RoundTrip(req)
	if err != nil {
		switch reason := cause(); reason {
		case "upstream_silent":
			x.fail(http.StatusGatewayTimeout, reason, "the model service did not answer in time")
		case "caller_gone":
			x.status, x.reason = 499, reason
			panic(http.ErrAbortHandler)
		default:
			x.fail(http.StatusBadGateway, reason, "cannot reach the model service")
		}
		return
	}
	defer res.Body.Close()

	switch s := res.StatusCode; {
	case s == http.StatusUnauthorized || s == http.StatusForbidden || s == http.StatusProxyAuthRequired:
		// The body can contain a part of the key.
		x.fail(http.StatusBadGateway, "login_refused", "the broker login was refused; tell the user")
		return
	case s >= 300 && s < 400:
		x.fail(http.StatusBadGateway, "redirect", "the model service sent a redirect")
		return
	case s < 200:
		x.fail(http.StatusBadGateway, "upstream_error", "the model service sent a bad status")
		return
	}

	h := x.w.Header()
	h["Content-Type"] = nil // stops net/http from guessing a type
	for _, name := range responseHeaders {
		if v := res.Header.Values(name); len(v) > 0 {
			h[name] = v
		}
	}
	x.status = res.StatusCode
	x.armWrite()
	x.w.WriteHeader(res.StatusCode)

	// From here, an error must break the connection. A normal return would
	// look like a complete answer.
	abort := func(reason string) {
		x.reason = reason
		panic(http.ErrAbortHandler)
	}
	flush := func() {
		x.armWrite()
		if err := x.rc.Flush(); err != nil {
			abort(callerReason(err))
		}
	}
	flush()
	buf := make([]byte, 32<<10)
	for {
		// The time to write to the caller is not silence of the upstream.
		silent.Reset(b.limits.silence)
		n, err := res.Body.Read(buf)
		silent.Stop()
		if n > 0 {
			if werr := x.write(buf[:n]); werr != nil {
				abort(callerReason(werr))
			}
			flush()
		}
		if err == io.EOF {
			break
		}
		if err != nil {
			abort(cause())
		}
	}
	x.armWrite() // for the end of the body, after the return
}

func callerReason(err error) string {
	if errors.Is(err, os.ErrDeadlineExceeded) {
		return "caller_slow"
	}
	return "caller_gone"
}

// Package api implements the HTTP API and static file serving.
package api

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"html"
	"log/slog"
	"math"
	"net"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"time"

	"github.com/spherex-time-machine/server/internal/db"
	"github.com/spherex-time-machine/server/internal/fieldid"
	"github.com/spherex-time-machine/server/internal/jobs"
	"github.com/spherex-time-machine/server/internal/ratelimit"
	"github.com/spherex-time-machine/server/internal/resolve"
)

type Server struct {
	DB         *db.DB
	Runner     *jobs.Runner
	Resolver   *resolve.Resolver
	FieldsDir  string
	WebDir     string
	CacheDir   string
	Python     string
	RepoRoot   string
	CORSOrigin string
	TrustProxy bool
	MaxQueue   int
	// Builds disabled = demo/precomputed-only mode (no on-demand jobs).
	BuildsEnabled bool

	buildLimit    *ratelimit.Limiter
	voteLimit     *ratelimit.Limiter
	spectrumLimit *ratelimit.Limiter
	resolveLimit  *ratelimit.Limiter
}

func (s *Server) Handler() http.Handler {
	s.buildLimit = ratelimit.New(2, 5)
	s.voteLimit = ratelimit.New(60, 30)
	s.spectrumLimit = ratelimit.New(20, 10)
	s.resolveLimit = ratelimit.New(30, 10)
	if s.MaxQueue == 0 {
		s.MaxQueue = 20
	}

	mux := http.NewServeMux()
	mux.HandleFunc("GET /api/health", s.health)
	mux.HandleFunc("GET /api/resolve", s.resolve)
	mux.HandleFunc("GET /api/field", s.field)
	mux.HandleFunc("GET /api/jobs/{id}", s.job)
	mux.HandleFunc("GET /api/field/{id}/candidates", s.fieldCandidates)
	mux.HandleFunc("GET /api/spectrum", s.spectrum)
	mux.HandleFunc("GET /api/featured", s.featured)
	mux.HandleFunc("POST /api/vote", s.vote)
	mux.HandleFunc("GET /api/candidates/top", s.topCandidates)
	mux.HandleFunc("GET /api/game/next", s.gameNext)
	mux.Handle("GET /fields/", http.StripPrefix("/fields/", s.fieldFiles()))
	mux.Handle("GET /", s.webFiles())
	return s.middleware(mux)
}

// ---------------------------------------------------------------- middleware

func (s *Server) middleware(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		start := time.Now()
		h := w.Header()
		h.Set("X-Content-Type-Options", "nosniff")
		h.Set("Referrer-Policy", "strict-origin-when-cross-origin")
		h.Set("X-Frame-Options", "SAMEORIGIN")
		if s.CORSOrigin != "" && r.Header.Get("Origin") == s.CORSOrigin {
			h.Set("Access-Control-Allow-Origin", s.CORSOrigin)
			h.Set("Access-Control-Allow-Credentials", "true")
			h.Set("Vary", "Origin")
			if r.Method == http.MethodOptions {
				h.Set("Access-Control-Allow-Methods", "GET, POST")
				h.Set("Access-Control-Allow-Headers", "Content-Type")
				w.WriteHeader(http.StatusNoContent)
				return
			}
		}
		rw := &statusWriter{ResponseWriter: w, status: 200}
		next.ServeHTTP(rw, r)
		if strings.HasPrefix(r.URL.Path, "/api/") {
			slog.Info("http", "method", r.Method, "path", r.URL.Path, "status", rw.status, "ms", time.Since(start).Milliseconds())
		}
	})
}

type statusWriter struct {
	http.ResponseWriter
	status int
}

func (w *statusWriter) WriteHeader(code int) {
	w.status = code
	w.ResponseWriter.WriteHeader(code)
}

func (s *Server) clientIP(r *http.Request) string {
	if s.TrustProxy {
		if xf := r.Header.Get("X-Forwarded-For"); xf != "" {
			return strings.TrimSpace(strings.Split(xf, ",")[0])
		}
	}
	host, _, err := net.SplitHostPort(r.RemoteAddr)
	if err != nil {
		return r.RemoteAddr
	}
	return host
}

// ---------------------------------------------------------------- helpers

func writeJSON(w http.ResponseWriter, status int, v any) {
	w.Header().Set("Content-Type", "application/json")
	w.Header().Set("Cache-Control", "no-store")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(v)
}

func writeErr(w http.ResponseWriter, status int, msg string) {
	writeJSON(w, status, map[string]string{"error": msg})
}

// ParseCoords validates ra/dec/size query parameters.
func ParseCoords(q map[string][]string, needSize bool) (ra, dec, size float64, err error) {
	get := func(k string) string {
		if v := q[k]; len(v) > 0 {
			return v[0]
		}
		return ""
	}
	ra, err = strconv.ParseFloat(get("ra"), 64)
	if err != nil || math.IsNaN(ra) || math.IsInf(ra, 0) || ra < 0 || ra >= 360 {
		return 0, 0, 0, errors.New("ra must be a number in [0, 360)")
	}
	dec, err = strconv.ParseFloat(get("dec"), 64)
	if err != nil || math.IsNaN(dec) || dec < -90 || dec > 90 {
		return 0, 0, 0, errors.New("dec must be a number in [-90, 90]")
	}
	size = 10
	if v := get("size"); v != "" {
		size, err = strconv.ParseFloat(v, 64)
		if err != nil || math.IsNaN(size) || size < fieldid.MinSize || size > fieldid.MaxSize {
			return 0, 0, 0, fmt.Errorf("size must be %.0f-%.0f arcmin", fieldid.MinSize, fieldid.MaxSize)
		}
	} else if needSize {
		return 0, 0, 0, errors.New("size required")
	}
	return ra, dec, size, nil
}

func randomID(n int) string {
	b := make([]byte, n)
	_, _ = rand.Read(b)
	return hex.EncodeToString(b)
}

func (s *Server) manifestPath(id string) string {
	return filepath.Join(s.FieldsDir, id, "manifest.json")
}

func fileExists(p string) bool {
	st, err := os.Stat(p)
	return err == nil && !st.IsDir()
}

// ---------------------------------------------------------------- handlers

func (s *Server) health(w http.ResponseWriter, r *http.Request) {
	q, err := s.DB.QueueLength(r.Context())
	status := "ok"
	if err != nil {
		status = "db-error"
	}
	writeJSON(w, http.StatusOK, map[string]any{"status": status, "queue": q, "builds_enabled": s.BuildsEnabled, "time": time.Now().UTC()})
}

func (s *Server) resolve(w http.ResponseWriter, r *http.Request) {
	name := strings.TrimSpace(r.URL.Query().Get("name"))
	if name == "" || len(name) > 80 {
		writeErr(w, http.StatusBadRequest, "name must be 1-80 characters")
		return
	}
	if !s.resolveLimit.Allow(s.clientIP(r)) {
		writeErr(w, http.StatusTooManyRequests, "too many lookups, slow down")
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 25*time.Second)
	defer cancel()
	res, err := s.Resolver.Resolve(ctx, name)
	if errors.Is(err, resolve.ErrNotFound) {
		writeErr(w, http.StatusNotFound, "Could not find \""+name+"\". Try a catalogue name (M42, NGC 1333, Barnard's Star) or coordinates.")
		return
	}
	if err != nil {
		writeErr(w, http.StatusBadGateway, "name resolver unavailable")
		return
	}
	writeJSON(w, http.StatusOK, res)
}

func (s *Server) field(w http.ResponseWriter, r *http.Request) {
	ra, dec, size, err := ParseCoords(r.URL.Query(), false)
	if err != nil {
		writeErr(w, http.StatusBadRequest, err.Error())
		return
	}
	id := fieldid.ID(ra, dec, size)
	if fileExists(s.manifestPath(id)) {
		writeJSON(w, http.StatusOK, map[string]any{"status": "ready", "field_id": id, "manifest": "/fields/" + id + "/manifest.json"})
		return
	}
	ctx := r.Context()
	if j, err := s.DB.ActiveJobForField(ctx, id); err == nil && j != nil {
		writeJSON(w, http.StatusAccepted, map[string]any{"status": j.Status, "field_id": id, "job": j})
		return
	}
	if !s.BuildsEnabled {
		writeErr(w, http.StatusServiceUnavailable, "This deployment only serves precomputed fields. Pick a featured field or run the tool locally to build new ones.")
		return
	}
	if !s.buildLimit.Allow(s.clientIP(r)) {
		writeErr(w, http.StatusTooManyRequests, "Too many new fields requested from your address - please wait a minute.")
		return
	}
	if n, err := s.DB.QueueLength(ctx); err == nil && n >= s.MaxQueue {
		writeErr(w, http.StatusServiceUnavailable, "The build queue is full right now. Try a featured field, or come back in a few minutes.")
		return
	}
	j := &db.Job{ID: "j" + randomID(8), FieldID: id, RA: ra, Dec: dec, Size: fieldid.ClampSize(size)}
	if err := s.DB.CreateJob(ctx, j); err != nil {
		writeErr(w, http.StatusInternalServerError, "could not queue job")
		return
	}
	s.Runner.Wake()
	writeJSON(w, http.StatusAccepted, map[string]any{"status": "queued", "field_id": id, "job": j})
}

func (s *Server) job(w http.ResponseWriter, r *http.Request) {
	id := r.PathValue("id")
	if len(id) > 40 {
		writeErr(w, http.StatusBadRequest, "bad job id")
		return
	}
	j, err := s.DB.GetJob(r.Context(), id)
	if err != nil {
		writeErr(w, http.StatusInternalServerError, "db error")
		return
	}
	if j == nil {
		writeErr(w, http.StatusNotFound, "no such job")
		return
	}
	writeJSON(w, http.StatusOK, j)
}

func (s *Server) fieldCandidates(w http.ResponseWriter, r *http.Request) {
	id := r.PathValue("id")
	if !fieldid.Valid(id) {
		writeErr(w, http.StatusBadRequest, "bad field id")
		return
	}
	raw, err := os.ReadFile(filepath.Join(s.FieldsDir, id, "candidates.json"))
	if err != nil {
		writeErr(w, http.StatusNotFound, "field not built")
		return
	}
	var cands []map[string]any
	if err := json.Unmarshal(raw, &cands); err != nil {
		writeErr(w, http.StatusInternalServerError, "bad candidates file")
		return
	}
	tallies, err := s.DB.Tallies(r.Context(), id, false, 0)
	if err == nil {
		byID := map[string]db.Tally{}
		for _, t := range tallies {
			byID[t.CandidateID] = t
		}
		for _, c := range cands {
			if t, ok := byID[id+":"+fmt.Sprint(c["id"])]; ok {
				c["votes"] = t.Votes
				c["agreement"] = t.Agreement
			}
		}
	}
	writeJSON(w, http.StatusOK, cands)
}

var safeFloat = regexp.MustCompile(`^-?\d{1,3}(\.\d{1,8})?$`)

func (s *Server) spectrum(w http.ResponseWriter, r *http.Request) {
	q := r.URL.Query()
	id := q.Get("field")
	if !fieldid.Valid(id) || !fileExists(s.manifestPath(id)) {
		writeErr(w, http.StatusBadRequest, "unknown field")
		return
	}
	ra, dec, _, err := ParseCoords(q, false)
	if err != nil {
		writeErr(w, http.StatusBadRequest, err.Error())
		return
	}
	// Round to ~0.4" so nearby clicks share a cache entry.
	raS, decS := strconv.FormatFloat(ra, 'f', 4, 64), strconv.FormatFloat(dec, 'f', 4, 64)
	if !safeFloat.MatchString(raS) || !safeFloat.MatchString(decS) {
		writeErr(w, http.StatusBadRequest, "bad coordinates")
		return
	}
	cacheFile := filepath.Join(s.CacheDir, "spectra", id, raS+"_"+decS+".json")
	if b, err := os.ReadFile(cacheFile); err == nil {
		w.Header().Set("Content-Type", "application/json")
		w.Header().Set("Cache-Control", "public, max-age=86400")
		_, _ = w.Write(b)
		return
	}
	if !s.spectrumLimit.Allow(s.clientIP(r)) {
		writeErr(w, http.StatusTooManyRequests, "too many spectrum requests")
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 90*time.Second)
	defer cancel()
	cmd := exec.CommandContext(ctx, s.Python, "-m", "pipeline", "spectrum", "--field", id, "--ra", raS, "--dec", decS, "--out", s.FieldsDir)
	cmd.Dir = s.RepoRoot
	out, err := cmd.Output()
	if err != nil {
		slog.Warn("spectrum failed", "err", err)
		writeErr(w, http.StatusUnprocessableEntity, "could not extract a spectrum here (outside the field or data missing)")
		return
	}
	lines := strings.Split(strings.TrimSpace(string(out)), "\n")
	body := []byte(lines[len(lines)-1])
	if !json.Valid(body) {
		writeErr(w, http.StatusInternalServerError, "bad spectrum output")
		return
	}
	_ = os.MkdirAll(filepath.Dir(cacheFile), 0o755)
	_ = os.WriteFile(cacheFile, body, 0o644)
	w.Header().Set("Content-Type", "application/json")
	_, _ = w.Write(body)
}

func (s *Server) featured(w http.ResponseWriter, r *http.Request) {
	var featured []map[string]any
	if b, err := os.ReadFile(filepath.Join(s.FieldsDir, "featured.json")); err == nil {
		_ = json.Unmarshal(b, &featured)
	}
	if featured == nil {
		featured = []map[string]any{}
	}
	// "New this week": most recently built fields (featured or user-requested).
	type recent struct {
		FieldID string  `json:"field_id"`
		Name    string  `json:"name"`
		RA      float64 `json:"ra"`
		Dec     float64 `json:"dec"`
		BuiltAt string  `json:"built_at"`
	}
	var rec []recent
	entries, _ := os.ReadDir(s.FieldsDir)
	cutoff := time.Now().Add(-7 * 24 * time.Hour)
	for _, e := range entries {
		if !e.IsDir() || !fieldid.Valid(e.Name()) {
			continue
		}
		b, err := os.ReadFile(filepath.Join(s.FieldsDir, e.Name(), "manifest.json"))
		if err != nil {
			continue
		}
		var m struct {
			Name    string  `json:"name"`
			RA      float64 `json:"ra"`
			Dec     float64 `json:"dec"`
			BuiltAt string  `json:"built_at"`
		}
		if json.Unmarshal(b, &m) != nil {
			continue
		}
		if t, err := time.Parse(time.RFC3339, m.BuiltAt); err == nil && t.After(cutoff) {
			rec = append(rec, recent{e.Name(), m.Name, m.RA, m.Dec, m.BuiltAt})
		}
	}
	sort.Slice(rec, func(i, j int) bool { return rec[i].BuiltAt > rec[j].BuiltAt })
	if len(rec) > 8 {
		rec = rec[:8]
	}
	w.Header().Set("Cache-Control", "public, max-age=60")
	writeJSON(w, http.StatusOK, map[string]any{"featured": featured, "recent": rec})
}

const sessionCookie = "stm_sid"

func (s *Server) session(w http.ResponseWriter, r *http.Request) string {
	if c, err := r.Cookie(sessionCookie); err == nil && len(c.Value) == 32 {
		if _, err := hex.DecodeString(c.Value); err == nil {
			return c.Value
		}
	}
	id := randomID(16)
	http.SetCookie(w, &http.Cookie{
		Name: sessionCookie, Value: id, Path: "/", MaxAge: 365 * 24 * 3600,
		HttpOnly: true, SameSite: http.SameSiteLaxMode, Secure: r.TLS != nil,
	})
	return id
}

var nicknameRe = regexp.MustCompile(`^[\p{L}\p{N} _.\-]{0,24}$`)

func (s *Server) vote(w http.ResponseWriter, r *http.Request) {
	if !s.voteLimit.Allow(s.clientIP(r)) {
		writeErr(w, http.StatusTooManyRequests, "too many votes, slow down")
		return
	}
	var body struct {
		CandidateID string `json:"candidate_id"`
		Answer      string `json:"answer"`
		Nickname    string `json:"nickname"`
	}
	if err := json.NewDecoder(http.MaxBytesReader(w, r.Body, 4096)).Decode(&body); err != nil {
		writeErr(w, http.StatusBadRequest, "invalid JSON")
		return
	}
	switch body.Answer {
	case "moved", "static", "artifact", "unsure":
	default:
		writeErr(w, http.StatusBadRequest, "answer must be moved|static|artifact|unsure")
		return
	}
	body.Nickname = strings.TrimSpace(body.Nickname)
	if !nicknameRe.MatchString(body.Nickname) {
		writeErr(w, http.StatusBadRequest, "nickname: up to 24 letters, digits, spaces, . _ -")
		return
	}
	if len(body.CandidateID) > 40 {
		writeErr(w, http.StatusBadRequest, "bad candidate id")
		return
	}
	label, ok, err := s.DB.CandidateExists(r.Context(), body.CandidateID)
	if err != nil {
		writeErr(w, http.StatusInternalServerError, "db error")
		return
	}
	if !ok {
		writeErr(w, http.StatusNotFound, "no such candidate")
		return
	}
	sid := s.session(w, r)
	if err := s.DB.EnsureSession(r.Context(), sid); err != nil {
		writeErr(w, http.StatusInternalServerError, "db error")
		return
	}
	if err := s.DB.RecordVote(r.Context(), body.CandidateID, sid, body.Answer, body.Nickname, label); err != nil {
		writeErr(w, http.StatusInternalServerError, "db error")
		return
	}
	resp := map[string]any{"ok": true}
	if strings.HasPrefix(label, "test-") {
		// Reveal the answer for known-answer items: instant feedback teaches players.
		resp["test"] = true
		resp["correct_answer"] = strings.TrimPrefix(label, "test-")
	}
	writeJSON(w, http.StatusOK, resp)
}

func (s *Server) topCandidates(w http.ResponseWriter, r *http.Request) {
	limit := 50
	if v, err := strconv.Atoi(r.URL.Query().Get("limit")); err == nil && v > 0 && v <= 200 {
		limit = v
	}
	t, err := s.DB.Tallies(r.Context(), "", true, limit)
	if err != nil {
		writeErr(w, http.StatusInternalServerError, "db error")
		return
	}
	out := make([]map[string]any, 0, len(t))
	for _, x := range t {
		var data map[string]any
		_ = json.Unmarshal([]byte(x.Data), &data)
		out = append(out, map[string]any{
			"candidate_id": x.CandidateID, "field_id": x.FieldID, "score": x.Score, "votes": x.Votes,
			"agreement": x.Agreement, "voters": x.TotalVoters, "first_spotter": x.FirstSpot, "candidate": data,
		})
	}
	writeJSON(w, http.StatusOK, out)
}

// gameNext serves a random item: ~1 in 4 is a known-answer test item.
func (s *Server) gameNext(w http.ResponseWriter, r *http.Request) {
	sid := s.session(w, r)
	ctx := r.Context()
	var c *db.Candidate
	var err error
	b := make([]byte, 1)
	_, _ = rand.Read(b)
	if b[0] < 64 {
		c, err = s.DB.RandomCandidate(ctx, "test-%", sid)
	}
	if c == nil && err == nil {
		c, err = s.DB.RandomCandidate(ctx, "unknown", sid)
	}
	if c == nil && err == nil {
		c, err = s.DB.RandomCandidate(ctx, "%", sid)
	}
	if err != nil {
		writeErr(w, http.StatusInternalServerError, "db error")
		return
	}
	if c == nil {
		writeErr(w, http.StatusNotFound, "You've seen everything! Come back after new fields are added.")
		return
	}
	var data map[string]any
	_ = json.Unmarshal([]byte(c.Data), &data)
	// Never leak whether an item is a test, or its label, to the client.
	delete(data, "label")
	writeJSON(w, http.StatusOK, map[string]any{"candidate_id": c.ID, "field_id": c.FieldID, "item": data})
}

// ---------------------------------------------------------------- static files

func (s *Server) fieldFiles() http.Handler {
	fs := http.FileServer(http.Dir(s.FieldsDir))
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		p := strings.TrimPrefix(r.URL.Path, "/")
		first := strings.SplitN(p, "/", 2)[0]
		if p != "featured.json" && !fieldid.Valid(first) {
			http.NotFound(w, r)
			return
		}
		if strings.Contains(p, "..") || strings.HasPrefix(filepath.Base(p), ".") {
			http.NotFound(w, r)
			return
		}
		switch {
		case strings.HasSuffix(p, ".json"):
			w.Header().Set("Cache-Control", "public, max-age=300")
		default:
			// Products only change when a field is force-rebuilt.
			w.Header().Set("Cache-Control", "public, max-age=86400")
		}
		fs.ServeHTTP(w, r)
	})
}

func (s *Server) webFiles() http.Handler {
	fs := http.FileServer(http.Dir(s.WebDir))
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/field" {
			if id := r.URL.Query().Get("id"); fieldid.Valid(id) && s.serveFieldPage(w, id) {
				return
			}
		}
		p := filepath.Clean("/" + r.URL.Path)
		full := filepath.Join(s.WebDir, p)
		if st, err := os.Stat(full); err != nil || (st.IsDir() && !fileExists(filepath.Join(full, "index.html"))) {
			// SPA fallback: unknown paths get index.html (client-side routing).
			r.URL.Path = "/"
		}
		w.Header().Set("Cache-Control", "no-cache")
		fs.ServeHTTP(w, r)
	})
}

// serveFieldPage serves index.html with per-field Open Graph tags so shared
// links show the field's name and preview image.
func (s *Server) serveFieldPage(w http.ResponseWriter, id string) bool {
	page, err := os.ReadFile(filepath.Join(s.WebDir, "index.html"))
	if err != nil {
		return false
	}
	raw, err := os.ReadFile(s.manifestPath(id))
	if err != nil {
		return false
	}
	var m struct {
		Name    string `json:"name"`
		Caption string `json:"caption"`
	}
	if json.Unmarshal(raw, &m) != nil {
		return false
	}
	title := html.EscapeString(m.Name + " · SPHEREx Sky Time Machine")
	desc := html.EscapeString(m.Caption)
	if desc == "" {
		desc = "Watch this patch of sky change between NASA SPHEREx visits."
	}
	out := string(page)
	out = strings.Replace(out, `<meta property="og:title" content="SPHEREx Sky Time Machine">`, `<meta property="og:title" content="`+title+`">`, 1)
	out = strings.Replace(out, `<meta property="og:image" content="/img/og.png">`, `<meta property="og:image" content="/fields/`+id+`/preview.png">`, 1)
	out = strings.Replace(out, `<meta property="og:description" content="Watch the infrared sky change between NASA SPHEREx visits - and help find things that moved.">`,
		`<meta property="og:description" content="`+desc+`">`, 1)
	w.Header().Set("Content-Type", "text/html; charset=utf-8")
	w.Header().Set("Cache-Control", "no-cache")
	_, _ = w.Write([]byte(out))
	return true
}

// ImportCandidates loads a field's candidates (+ known-answer test items for the
// game) into the database. Called after every successful build and at startup.
func (s *Server) ImportCandidates(ctx context.Context, fieldID string) error {
	dir := filepath.Join(s.FieldsDir, fieldID)
	raw, err := os.ReadFile(filepath.Join(dir, "candidates.json"))
	if err != nil {
		return err
	}
	var cands []map[string]any
	if err := json.Unmarshal(raw, &cands); err != nil {
		return err
	}
	var rows []db.Candidate
	for _, c := range cands {
		label := "unknown"
		if l, ok := c["label"].(map[string]any); ok && l["status"] == "known" {
			label = "known"
		}
		score, _ := c["score"].(float64)
		c["field_id"] = fieldID
		b, _ := json.Marshal(c)
		rows = append(rows, db.Candidate{ID: fieldID + ":" + fmt.Sprint(c["id"]), FieldID: fieldID, Data: string(b), Score: score, Label: label})
	}
	// Known-answer items: detected known asteroids moved; bright catalogue stars didn't.
	if kb, err := os.ReadFile(filepath.Join(dir, "known_objects.json")); err == nil {
		var known struct {
			Single []map[string]any `json:"single_detections"`
		}
		if json.Unmarshal(kb, &known) == nil {
			for i, k := range known.Single {
				if i >= 10 {
					break
				}
				item := map[string]any{"type": "fast", "field_id": fieldID, "positions": []any{k}, "test": true}
				b, _ := json.Marshal(item)
				rows = append(rows, db.Candidate{ID: fmt.Sprintf("%s:tm%02d", fieldID, i), FieldID: fieldID, Data: string(b), Score: 0, Label: "test-moved"})
			}
		}
	}
	for _, c := range cands {
		if l, ok := c["label"].(map[string]any); ok && l["status"] == "known" && c["type"] == "fast" {
			b, _ := json.Marshal(map[string]any{"type": "fast", "field_id": fieldID, "positions": c["positions"], "test": true})
			rows = append(rows, db.Candidate{ID: fmt.Sprintf("%s:tk%v", fieldID, c["id"]), FieldID: fieldID, Data: string(b), Label: "test-moved"})
		}
	}
	if sb, err := os.ReadFile(filepath.Join(dir, "spectra.json")); err == nil {
		var sp struct {
			Sources []struct {
				ID        string  `json:"id"`
				RA        float64 `json:"ra"`
				Dec       float64 `json:"dec"`
				Candidate bool    `json:"candidate"`
			} `json:"sources"`
		}
		if json.Unmarshal(sb, &sp) == nil {
			n := 0
			for _, src := range sp.Sources {
				if src.Candidate || n >= 8 {
					continue
				}
				n++
				b, _ := json.Marshal(map[string]any{"type": "slow", "field_id": fieldID, "test": true,
					"positions": []any{map[string]any{"ra": src.RA, "dec": src.Dec}}})
				rows = append(rows, db.Candidate{ID: fmt.Sprintf("%s:ts%s", fieldID, src.ID), FieldID: fieldID, Data: string(b), Label: "test-static"})
			}
		}
	}
	return s.DB.UpsertCandidates(ctx, fieldID, rows)
}

// ImportAll imports candidates of every built field (startup).
func (s *Server) ImportAll(ctx context.Context) {
	entries, _ := os.ReadDir(s.FieldsDir)
	for _, e := range entries {
		if e.IsDir() && fieldid.Valid(e.Name()) && fileExists(s.manifestPath(e.Name())) {
			if err := s.ImportCandidates(ctx, e.Name()); err != nil {
				slog.Warn("import candidates", "field", e.Name(), "err", err)
			}
		}
	}
}

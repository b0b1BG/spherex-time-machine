package api

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/spherex-time-machine/server/internal/db"
	"github.com/spherex-time-machine/server/internal/fieldid"
	"github.com/spherex-time-machine/server/internal/jobs"
	"github.com/spherex-time-machine/server/internal/resolve"
)

func newTestServer(t *testing.T) (*Server, http.Handler) {
	t.Helper()
	dir := t.TempDir()
	d, err := db.Open(filepath.Join(dir, "t.db"))
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { d.Close() })
	fields := filepath.Join(dir, "fields")
	web := filepath.Join(dir, "web")
	_ = os.MkdirAll(fields, 0o755)
	_ = os.MkdirAll(web, 0o755)
	_ = os.WriteFile(filepath.Join(web, "index.html"), []byte("<html>app</html>"), 0o644)
	s := &Server{
		DB: d, Runner: &jobs.Runner{DB: d}, Resolver: resolve.New(),
		FieldsDir: fields, WebDir: web, CacheDir: filepath.Join(dir, "cache"),
		BuildsEnabled: true,
	}
	return s, s.Handler()
}

func do(h http.Handler, method, target, body string) *httptest.ResponseRecorder {
	var r *http.Request
	if body != "" {
		r = httptest.NewRequest(method, target, strings.NewReader(body))
		r.Header.Set("Content-Type", "application/json")
	} else {
		r = httptest.NewRequest(method, target, nil)
	}
	w := httptest.NewRecorder()
	h.ServeHTTP(w, r)
	return w
}

func TestHealth(t *testing.T) {
	_, h := newTestServer(t)
	w := do(h, "GET", "/api/health", "")
	if w.Code != 200 || !strings.Contains(w.Body.String(), `"status":"ok"`) {
		t.Fatalf("health: %d %s", w.Code, w.Body)
	}
}

func TestParseCoordsValidation(t *testing.T) {
	bad := []string{
		"ra=-1&dec=0", "ra=360&dec=0", "ra=abc&dec=0", "ra=10&dec=91", "ra=10&dec=-90.5",
		"ra=10&dec=0&size=1", "ra=10&dec=0&size=31", "ra=NaN&dec=0", "ra=10&dec=0&size=NaN", "dec=0",
	}
	for _, q := range bad {
		v, _ := url.ParseQuery(q)
		if _, _, _, err := ParseCoords(v, false); err == nil {
			t.Errorf("%s: expected error", q)
		}
	}
	v, _ := url.ParseQuery("ra=56.75&dec=24.12&size=10")
	if ra, dec, size, err := ParseCoords(v, false); err != nil || ra != 56.75 || dec != 24.12 || size != 10 {
		t.Fatalf("good coords rejected: %v", err)
	}
}

func TestFieldQueuesOnceAndDedupes(t *testing.T) {
	_, h := newTestServer(t)
	w1 := do(h, "GET", "/api/field?ra=10&dec=20&size=5", "")
	if w1.Code != http.StatusAccepted {
		t.Fatalf("want 202, got %d %s", w1.Code, w1.Body)
	}
	var r1, r2 map[string]any
	_ = json.Unmarshal(w1.Body.Bytes(), &r1)
	w2 := do(h, "GET", "/api/field?ra=10&dec=20&size=5", "")
	_ = json.Unmarshal(w2.Body.Bytes(), &r2)
	j1 := r1["job"].(map[string]any)["id"]
	j2 := r2["job"].(map[string]any)["id"]
	if j1 != j2 {
		t.Fatalf("same field should reuse the job: %v vs %v", j1, j2)
	}
	w3 := do(h, "GET", "/api/jobs/"+j1.(string), "")
	if w3.Code != 200 || !strings.Contains(w3.Body.String(), `"status":"queued"`) {
		t.Fatalf("job status: %d %s", w3.Code, w3.Body)
	}
}

func TestFieldReadyWhenManifestExists(t *testing.T) {
	s, h := newTestServer(t)
	id := fieldid.ID(56.75, 24.12, 10)
	_ = os.MkdirAll(filepath.Join(s.FieldsDir, id), 0o755)
	_ = os.WriteFile(filepath.Join(s.FieldsDir, id, "manifest.json"), []byte(`{"id":"x"}`), 0o644)
	w := do(h, "GET", "/api/field?ra=56.75&dec=24.12&size=10", "")
	if w.Code != 200 || !strings.Contains(w.Body.String(), id) {
		t.Fatalf("got %d %s", w.Code, w.Body)
	}
	w = do(h, "GET", "/fields/"+id+"/manifest.json", "")
	if w.Code != 200 {
		t.Fatalf("static manifest: %d", w.Code)
	}
}

func TestFieldFilesRejectTraversal(t *testing.T) {
	_, h := newTestServer(t)
	for _, p := range []string{"/fields/../t.db", "/fields/notanid/manifest.json", "/fields/f0123456789ab/../../t.db"} {
		if w := do(h, "GET", p, ""); w.Code == 200 {
			t.Errorf("%s served", p)
		}
	}
}

func TestBuildsDisabled(t *testing.T) {
	s, _ := newTestServer(t)
	s.BuildsEnabled = false
	h := s.Handler()
	if w := do(h, "GET", "/api/field?ra=1&dec=1", ""); w.Code != http.StatusServiceUnavailable {
		t.Fatalf("want 503, got %d", w.Code)
	}
}

func TestVoteFlow(t *testing.T) {
	s, h := newTestServer(t)
	ctx := context.Background()
	if err := s.DB.UpsertCandidates(ctx, "f0123456789ab", []db.Candidate{
		{ID: "f0123456789ab:c001", FieldID: "f0123456789ab", Data: `{"id":"c001"}`, Score: 0.8, Label: "unknown"},
		{ID: "f0123456789ab:tm00", FieldID: "f0123456789ab", Data: `{}`, Label: "test-moved"},
	}); err != nil {
		t.Fatal(err)
	}
	if w := do(h, "POST", "/api/vote", `{"candidate_id":"f0123456789ab:c001","answer":"maybe"}`); w.Code != 400 {
		t.Fatalf("bad answer accepted: %d", w.Code)
	}
	if w := do(h, "POST", "/api/vote", `{"candidate_id":"nope","answer":"moved"}`); w.Code != 404 {
		t.Fatalf("unknown candidate: %d", w.Code)
	}
	if w := do(h, "POST", "/api/vote", `{"candidate_id":"f0123456789ab:c001","answer":"moved","nickname":"<script>"}`); w.Code != 400 {
		t.Fatalf("bad nickname accepted: %d", w.Code)
	}
	w := do(h, "POST", "/api/vote", `{"candidate_id":"f0123456789ab:c001","answer":"moved","nickname":"Ada"}`)
	if w.Code != 200 {
		t.Fatalf("vote: %d %s", w.Code, w.Body)
	}
	w = do(h, "POST", "/api/vote", `{"candidate_id":"f0123456789ab:tm00","answer":"static"}`)
	if !strings.Contains(w.Body.String(), `"correct_answer":"moved"`) {
		t.Fatalf("test feedback missing: %s", w.Body)
	}
	w = do(h, "GET", "/api/candidates/top", "")
	if w.Code != 200 || !strings.Contains(w.Body.String(), `"first_spotter":"Ada"`) || strings.Contains(w.Body.String(), "tm00") {
		t.Fatalf("top: %s", w.Body)
	}
}

func TestSPAFallback(t *testing.T) {
	_, h := newTestServer(t)
	w := do(h, "GET", "/field/whatever", "")
	if w.Code != 200 || !strings.Contains(w.Body.String(), "app") {
		t.Fatalf("spa fallback: %d %s", w.Code, w.Body)
	}
}

func TestJobArgsNoShell(t *testing.T) {
	args := jobs.Args(&db.Job{RA: 1.5, Dec: -2.25, Size: 10}, "/tmp/f")
	want := []string{"-m", "pipeline", "build-field", "--ra", "1.500000", "--dec", "-2.250000", "--size", "10.00", "--out", "/tmp/f", "--json-progress"}
	if strings.Join(args, " ") != strings.Join(want, " ") {
		t.Fatalf("args = %v", args)
	}
}

func TestFieldPageOpenGraph(t *testing.T) {
	s, h := newTestServer(t)
	_ = os.WriteFile(filepath.Join(s.WebDir, "index.html"), []byte(`<meta property="og:title" content="SPHEREx Sky Time Machine"><meta property="og:image" content="/img/og.png">`), 0o644)
	id := "f0123456789ab"
	_ = os.MkdirAll(filepath.Join(s.FieldsDir, id), 0o755)
	_ = os.WriteFile(filepath.Join(s.FieldsDir, id, "manifest.json"), []byte(`{"name":"Orion <b>","caption":"x"}`), 0o644)
	w := do(h, "GET", "/field?id="+id, "")
	body := w.Body.String()
	if !strings.Contains(body, "/fields/"+id+"/preview.png") || !strings.Contains(body, "Orion &lt;b&gt;") {
		t.Fatalf("og tags not injected/escaped: %s", body)
	}
}

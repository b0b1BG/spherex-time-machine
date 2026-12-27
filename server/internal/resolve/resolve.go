// Package resolve turns object names into coordinates.
//
// Stars, galaxies, nebulae: CDS Sesame (SIMBAD/NED/VizieR).
// Asteroids and comets:     JPL Horizons (geocentric position *now*).
package resolve

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"time"
)

type Result struct {
	Name    string  `json:"name"`
	RA      float64 `json:"ra"`
	Dec     float64 `json:"dec"`
	Source  string  `json:"source"`
	Moving  bool    `json:"moving"`
	Note    string  `json:"note,omitempty"`
	Matched string  `json:"matched,omitempty"`
}

var ErrNotFound = errors.New("object not found")

type Resolver struct {
	HTTP       *http.Client
	SesameURL  string
	HorizonURL string

	mu    sync.Mutex
	cache map[string]cached
}

type cached struct {
	r   *Result
	err error
	at  time.Time
}

func New() *Resolver {
	return &Resolver{
		HTTP:       &http.Client{Timeout: 20 * time.Second},
		SesameURL:  "https://cds.unistra.fr/cgi-bin/nph-sesame/-oI/SNV",
		HorizonURL: "https://ssd.jpl.nasa.gov/api/horizons.api",
		cache:      map[string]cached{},
	}
}

// Resolve tries Sesame first, then Horizons. Results are cached in memory
// (fixed objects for a day, moving objects for an hour).
func (r *Resolver) Resolve(ctx context.Context, name string) (*Result, error) {
	key := strings.ToLower(strings.TrimSpace(name))
	r.mu.Lock()
	if c, ok := r.cache[key]; ok {
		ttl := 24 * time.Hour
		if c.r != nil && c.r.Moving || c.err != nil {
			ttl = time.Hour
		}
		if time.Since(c.at) < ttl {
			r.mu.Unlock()
			return c.r, c.err
		}
	}
	r.mu.Unlock()

	res, err := r.sesame(ctx, name)
	if errors.Is(err, ErrNotFound) {
		res, err = r.horizons(ctx, name)
	}
	if err == nil || errors.Is(err, ErrNotFound) {
		r.mu.Lock()
		r.cache[key] = cached{res, err, time.Now()}
		r.mu.Unlock()
	}
	return res, err
}

var sesameJ = regexp.MustCompile(`(?m)^%J\s+([-+0-9.]+)\s+([-+0-9.]+)`)
var sesameName = regexp.MustCompile(`(?m)^%I\.0\s+(.+)$`)

func (r *Resolver) get(ctx context.Context, u string) (string, error) {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, u, nil)
	if err != nil {
		return "", err
	}
	req.Header.Set("User-Agent", "spherex-time-machine/0.1")
	resp, err := r.HTTP.Do(req)
	if err != nil {
		return "", err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return "", fmt.Errorf("upstream status %d", resp.StatusCode)
	}
	b, err := io.ReadAll(io.LimitReader(resp.Body, 1<<20))
	return string(b), err
}

func (r *Resolver) sesame(ctx context.Context, name string) (*Result, error) {
	body, err := r.get(ctx, r.SesameURL+"?"+url.QueryEscape(name))
	if err != nil {
		return nil, err
	}
	return parseSesame(name, body)
}

func parseSesame(name, body string) (*Result, error) {
	m := sesameJ.FindStringSubmatch(body)
	if m == nil {
		return nil, ErrNotFound
	}
	ra, err1 := strconv.ParseFloat(m[1], 64)
	dec, err2 := strconv.ParseFloat(m[2], 64)
	if err1 != nil || err2 != nil {
		return nil, ErrNotFound
	}
	res := &Result{Name: name, RA: ra, Dec: dec, Source: "CDS Sesame"}
	if n := sesameName.FindStringSubmatch(body); n != nil {
		res.Matched = strings.TrimSpace(n[1])
	}
	return res, nil
}

var soe = regexp.MustCompile(`(?s)\$\$SOE(.*?)\$\$EOE`)

func (r *Resolver) horizons(ctx context.Context, name string) (*Result, error) {
	now := time.Now().UTC()
	q := url.Values{}
	q.Set("format", "json")
	cmd := name
	if strings.Contains(name, "/") { // comets: pick the current apparition
		cmd = "DES=" + strings.SplitN(name, " (", 2)[0] + ";CAP;NOFRAG"
	} else if _, err := strconv.Atoi(strings.TrimSpace(name)); err == nil {
		cmd = strings.TrimSpace(name) + ";"
	}
	q.Set("COMMAND", "'"+cmd+"'")
	q.Set("OBJ_DATA", "NO")
	q.Set("MAKE_EPHEM", "YES")
	q.Set("EPHEM_TYPE", "OBSERVER")
	q.Set("CENTER", "'500@399'")
	q.Set("QUANTITIES", "'1'")
	q.Set("ANG_FORMAT", "DEG")
	q.Set("CSV_FORMAT", "YES")
	q.Set("START_TIME", "'"+now.Format("2006-01-02 15:04")+"'")
	q.Set("STOP_TIME", "'"+now.Add(time.Hour).Format("2006-01-02 15:04")+"'")
	q.Set("STEP_SIZE", "'1h'")
	body, err := r.get(ctx, r.HorizonURL+"?"+q.Encode())
	if err != nil {
		return nil, err
	}
	var payload struct {
		Result string `json:"result"`
		Error  string `json:"error"`
	}
	if err := json.Unmarshal([]byte(body), &payload); err != nil {
		return nil, err
	}
	return parseHorizons(name, payload.Result)
}

func parseHorizons(name, result string) (*Result, error) {
	m := soe.FindStringSubmatch(result)
	if m == nil {
		return nil, ErrNotFound
	}
	for _, line := range strings.Split(strings.TrimSpace(m[1]), "\n") {
		cols := strings.Split(line, ",")
		if len(cols) < 5 {
			continue
		}
		ra, err1 := strconv.ParseFloat(strings.TrimSpace(cols[3]), 64)
		dec, err2 := strconv.ParseFloat(strings.TrimSpace(cols[4]), 64)
		if err1 == nil && err2 == nil {
			return &Result{
				Name: name, RA: ra, Dec: dec, Source: "JPL Horizons", Moving: true,
				Note: "Position today. SPHEREx saw this object elsewhere on other dates - try Follow mode on a featured comet field.",
			}, nil
		}
	}
	return nil, ErrNotFound
}

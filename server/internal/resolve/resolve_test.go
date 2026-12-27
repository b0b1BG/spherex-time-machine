package resolve

import (
	"context"
	"net/http"
	"net/http/httptest"
	"testing"
)

const sesameBody = `# M45	#Q123
#=Sc=Simbad (CDS, via client/server):    1    6ms
%@ 1234
%I.0 Cl Melotte 22
%J 56.7500 +24.1167 = 03:47:00.0 +24:07:00
`

const horizonsBody = `{"result":"header\n$$SOE\n 2026-Oct-07 19:00, , ,   12.34567,  -5.43210,\n$$EOE\n"}`

func TestParseSesame(t *testing.T) {
	r, err := parseSesame("M45", sesameBody)
	if err != nil {
		t.Fatal(err)
	}
	if r.RA != 56.75 || r.Dec != 24.1167 || r.Matched != "Cl Melotte 22" {
		t.Fatalf("got %+v", r)
	}
	if _, err := parseSesame("x", "#nothing"); err != ErrNotFound {
		t.Fatalf("want ErrNotFound, got %v", err)
	}
}

func TestResolveFallsBackToHorizons(t *testing.T) {
	ses := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Write([]byte("# nothing found\n"))
	}))
	defer ses.Close()
	hor := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Write([]byte(horizonsBody))
	}))
	defer hor.Close()
	rs := New()
	rs.SesameURL, rs.HorizonURL = ses.URL, hor.URL
	r, err := rs.Resolve(context.Background(), "Ceres")
	if err != nil {
		t.Fatal(err)
	}
	if !r.Moving || r.RA != 12.34567 || r.Dec != -5.4321 {
		t.Fatalf("got %+v", r)
	}
}

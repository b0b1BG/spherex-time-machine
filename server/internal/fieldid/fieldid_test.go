package fieldid

import "testing"

// Expected values produced by: python -c "from pipeline.field import field_id; print(field_id(...))"
func TestIDMatchesPython(t *testing.T) {
	t.Setenv("STM_COLLECTIONS", "spherex_qr2,spherex_qr3")
	cases := []struct {
		ra, dec, size float64
		want          string
	}{
		{56.75, 24.12, 10, "f25be71d25b07"},
		{359.99999, -89.5, 31, "ffcd667beafa0"},
		{0.123456, 1.00005, 2.25, "f3316ccbd8868"},
		{-10, 5, 7.75, "fb32b302274c2"},
	}
	for _, c := range cases {
		if got := ID(c.ra, c.dec, c.size); got != c.want {
			t.Errorf("ID(%v,%v,%v) = %s, want %s", c.ra, c.dec, c.size, got, c.want)
		}
	}
}

func TestValid(t *testing.T) {
	if !Valid(ID(10, 10, 10)) {
		t.Fatal("generated id not valid")
	}
	for _, bad := range []string{"", "f123", "../etc/passwd", "fZZZZZZZZZZZZ", "g0123456789ab"} {
		if Valid(bad) {
			t.Errorf("Valid(%q) = true", bad)
		}
	}
}

func TestClamp(t *testing.T) {
	if ClampSize(0.5) != MinSize || ClampSize(100) != MaxSize || ClampSize(12) != 12 {
		t.Fatal("clamp")
	}
}

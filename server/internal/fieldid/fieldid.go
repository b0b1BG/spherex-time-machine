package fieldid

import (
	"crypto/sha1"
	"encoding/hex"
	"fmt"
	"math"
	"os"
	"sort"
	"strings"
)

const (
	MinSize = 2.0
	MaxSize = 30.0
)

func ClampSize(s float64) float64 { return math.Min(math.Max(s, MinSize), MaxSize) }

func Collections() []string {
	raw := os.Getenv("STM_COLLECTIONS")
	if raw == "" {
		raw = "spherex_qr2,spherex_qr3"
	}
	var out []string
	for _, c := range strings.Split(raw, ",") {
		if c = strings.TrimSpace(c); c != "" {
			out = append(out, c)
		}
	}
	sort.Strings(out)
	return out
}

func pyMod(a, b float64) float64 {
	m := math.Mod(a, b)
	if m < 0 {
		m += b
	}
	return m
}

func ID(ra, dec, size float64) string {
	s := math.RoundToEven(ClampSize(size)*2) / 2
	key := fmt.Sprintf("%.4f,%.4f,%.1f,%s", pyMod(ra, 360), dec, s, strings.Join(Collections(), ","))
	h := sha1.Sum([]byte(key))
	return "f" + hex.EncodeToString(h[:])[:12]
}

func Valid(s string) bool {
	if len(s) != 13 || s[0] != 'f' {
		return false
	}
	for _, c := range s[1:] {
		if !(c >= '0' && c <= '9' || c >= 'a' && c <= 'f') {
			return false
		}
	}
	return true
}

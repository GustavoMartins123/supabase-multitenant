package ipkey

import (
	"net"
	"net/http"
	"net/http/httptest"
	"testing"
)

func TestCanonicalKeysAndCIDR(t *testing.T) {
	v4, ok := Parse("203.0.113.10:443")
	if !ok {
		t.Fatal("expected valid ipv4")
	}
	mapped, ok := Parse("[::ffff:203.0.113.10]:80")
	if !ok {
		t.Fatal("expected valid mapped ipv4")
	}
	if v4 != mapped {
		t.Fatalf("expected mapped IPv4 to equal IPv4 key: %v vs %v", v4, mapped)
	}
	if v4.String() != "203.0.113.10" {
		t.Fatalf("unexpected string: %s", v4.String())
	}

	if _, err := ParseCIDR("0.0.0.0/0", false); err == nil {
		t.Fatal("expected /0 rejected")
	}
	if _, err := ParseCIDR("::ffff:10.0.0.0/104", true); err == nil {
		t.Fatal("expected mapped proxy cidr rejected")
	}
	n, err := ParseCIDR("::ffff:10.0.0.5/128", false)
	if err != nil {
		t.Fatal(err)
	}
	if n.String() != "10.0.0.5/32" {
		t.Fatalf("expected canonical 10.0.0.5/32, got %s", n.String())
	}

	v6, _ := Parse("2001:db8:abcd:0012::99")
	p64 := CanonicalBanNetwork(v6, 64)
	if p64.String() != "2001:db8:abcd:12::/64" {
		t.Fatalf("expected /64 prefix, got %s", p64.String())
	}
}

func TestResolveClientIP(t *testing.T) {
	_, net10, _ := net.ParseCIDR("10.0.0.0/8")
	trusted := []*net.IPNet{net10}

	req := httptest.NewRequest(http.MethodGet, "http://example.test/", nil)
	req.RemoteAddr = "10.0.0.1:1234"
	req.Header.Add("X-Forwarded-For", "198.51.100.1, 203.0.113.5")
	req.Header.Add("X-Forwarded-For", "10.0.0.2, 10.0.0.3")
	ip, trustedOnly, ok := ResolveClientIP(req, trusted)
	if !ok || trustedOnly || ip.String() != "203.0.113.5" {
		t.Fatalf("unexpected resolved client: ip=%s trustedOnly=%v ok=%v", ip, trustedOnly, ok)
	}
}

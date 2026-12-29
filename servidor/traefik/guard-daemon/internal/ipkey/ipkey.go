package ipkey

import (
	"errors"
	"fmt"
	"net"
	"net/http"
	"strings"
)

type Key [16]byte

func FromIP(ip net.IP) (Key, bool) {
	var k Key
	if ip == nil {
		return k, false
	}
	if v4 := ip.To4(); v4 != nil {
		copy(k[:], v4.To16())
		return k, true
	}
	v16 := ip.To16()
	if v16 == nil {
		return k, false
	}
	copy(k[:], v16)
	return k, true
}

func Parse(raw string) (Key, bool) {
	raw = strings.TrimSpace(raw)
	if raw == "" {
		return Key{}, false
	}
	host := raw
	if h, _, err := net.SplitHostPort(raw); err == nil {
		host = h
	}
	host = strings.Trim(host, "[]")
	return FromIP(net.ParseIP(host))
}

func (k Key) IsIPv4() bool {
	return net.IP(k[:]).To4() != nil
}

func (k Key) IP() net.IP {
	ip := make(net.IP, 16)
	copy(ip, k[:])
	if v4 := ip.To4(); v4 != nil {
		out := make(net.IP, 4)
		copy(out, v4)
		return out
	}
	return ip
}

func (k Key) String() string {
	return k.IP().String()
}

func (k Key) Shard(mask uint32) int {
	var hash uint32 = 2166136261
	for i := range len(k) {
		hash ^= uint32(k[i])
		hash *= 16777619
	}
	return int(hash & mask)
}

func CanonicalCIDR(n *net.IPNet) *net.IPNet {
	if n == nil {
		return nil
	}
	ones, bits := n.Mask.Size()
	if bits == 128 && n.IP.To4() != nil && ones >= 96 {
		v4 := n.IP.To4()
		mask := net.CIDRMask(ones-96, 32)
		return &net.IPNet{IP: v4.Mask(mask), Mask: mask}
	}
	if bits == 32 {
		v4 := n.IP.To4()
		if v4 == nil {
			v4 = n.IP
		}
		mask := net.CIDRMask(ones, 32)
		return &net.IPNet{IP: v4.Mask(mask), Mask: mask}
	}
	v16 := n.IP.To16()
	mask := net.CIDRMask(ones, 128)
	return &net.IPNet{IP: v16.Mask(mask), Mask: mask}
}

func IsExactHost(n *net.IPNet) (Key, bool) {
	if n == nil {
		return Key{}, false
	}
	cn := CanonicalCIDR(n)
	ones, bits := cn.Mask.Size()
	if (bits == 32 && ones == 32) || (bits == 128 && ones == 128) {
		return FromIP(cn.IP)
	}
	return Key{}, false
}

func CanonicalCIDRString(n *net.IPNet) string {
	cn := CanonicalCIDR(n)
	if cn == nil {
		return ""
	}
	return cn.String()
}

func ParseCIDR(raw string, strictProxy bool) (*net.IPNet, error) {
	raw = strings.TrimSpace(raw)
	if raw == "" {
		return nil, errors.New("empty cidr")
	}
	if !strings.Contains(raw, "/") {
		ip := net.ParseIP(strings.Trim(raw, "[]"))
		if ip == nil {
			return nil, fmt.Errorf("invalid ip: %s", raw)
		}
		if v4 := ip.To4(); v4 != nil {
			raw = v4.String() + "/32"
		} else {
			raw = ip.To16().String() + "/128"
		}
	}
	addr, network, err := net.ParseCIDR(raw)
	if err != nil {
		return nil, err
	}
	ones, bits := network.Mask.Size()
	if ones == 0 {
		return nil, errors.New("unrestricted /0 cidr denied")
	}
	if strictProxy && bits == 128 && addr.To4() != nil {
		return nil, errors.New("use ipv4 notation for mapped cidr")
	}
	return CanonicalCIDR(network), nil
}

func CanonicalBanNetwork(k Key, ipv6BanPrefix int) *net.IPNet {
	if k.IsIPv4() {
		return &net.IPNet{IP: k.IP(), Mask: net.CIDRMask(32, 32)}
	}
	prefix := ipv6BanPrefix
	if prefix <= 0 || prefix > 128 {
		prefix = 128
	}
	ip := k.IP()
	mask := net.CIDRMask(prefix, 128)
	return &net.IPNet{IP: ip.Mask(mask), Mask: mask}
}

func ContainsIP(nets []*net.IPNet, ip net.IP) bool {
	if ip == nil {
		return false
	}
	if v4 := ip.To4(); v4 != nil {
		ip = v4
	}
	for _, n := range nets {
		if n.Contains(ip) {
			return true
		}
	}
	return false
}

func NetworksOverlap(a, b *net.IPNet) bool {
	ca := CanonicalCIDR(a)
	cb := CanonicalCIDR(b)
	if ca == nil || cb == nil {
		return false
	}
	_, abits := ca.Mask.Size()
	_, bbits := cb.Mask.Size()
	if abits != bbits {
		return false
	}
	return ca.Contains(cb.IP) || cb.Contains(ca.IP)
}

func ResolveClientIP(r *http.Request, trusted []*net.IPNet) (Key, bool, bool) {
	peer, ok := Parse(r.RemoteAddr)
	if !ok {
		return Key{}, false, false
	}
	if !ContainsIP(trusted, peer.IP()) {
		return peer, false, true
	}
	headers := r.Header.Values("X-Forwarded-For")
	for h := len(headers) - 1; h >= 0; h-- {
		parts := strings.Split(headers[h], ",")
		for i := len(parts) - 1; i >= 0; i-- {
			token := strings.TrimSpace(parts[i])
			if token == "" {
				continue
			}
			hop, hopOK := Parse(token)
			if !hopOK {
				return Key{}, false, false
			}
			if !ContainsIP(trusted, hop.IP()) {
				return hop, false, true
			}
		}
	}
	return peer, true, true
}

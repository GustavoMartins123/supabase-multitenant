package supabaseguard

import (
	"errors"
	"fmt"
	"net"
	"net/http"
	"strings"
)

type ipKey [16]byte

func keyFromIP(ip net.IP) (ipKey, bool) {
	var k ipKey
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

func parseIPKey(raw string) (ipKey, bool) {
	raw = strings.TrimSpace(raw)
	if raw == "" {
		return ipKey{}, false
	}
	host := raw
	if h, _, err := net.SplitHostPort(raw); err == nil {
		host = h
	}
	host = strings.Trim(host, "[]")
	return keyFromIP(net.ParseIP(host))
}

func (k ipKey) isIPv4() bool {
	return net.IP(k[:]).To4() != nil
}

func (k ipKey) toIP() net.IP {
	ip := make(net.IP, 16)
	copy(ip, k[:])
	if v4 := ip.To4(); v4 != nil {
		out := make(net.IP, 4)
		copy(out, v4)
		return out
	}
	return ip
}

func (k ipKey) String() string {
	return k.toIP().String()
}

func (k ipKey) shard(mask uint32) int {
	var hash uint32 = 2166136261
	for i := 0; i < len(k); i++ {
		hash ^= uint32(k[i])
		hash *= 16777619
	}
	return int(hash & mask)
}

func canonicalCIDR(n *net.IPNet) *net.IPNet {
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

func exactHostKey(n *net.IPNet) (ipKey, bool) {
	cn := canonicalCIDR(n)
	if cn == nil {
		return ipKey{}, false
	}
	ones, bits := cn.Mask.Size()
	if (bits == 32 && ones == 32) || (bits == 128 && ones == 128) {
		return keyFromIP(cn.IP)
	}
	return ipKey{}, false
}

func canonicalBanNet(k ipKey, ipv6BanPrefix int) *net.IPNet {
	if k.isIPv4() {
		return &net.IPNet{IP: k.toIP(), Mask: net.CIDRMask(32, 32)}
	}
	prefix := ipv6BanPrefix
	if prefix <= 0 || prefix > 128 {
		prefix = 128
	}
	mask := net.CIDRMask(prefix, 128)
	return &net.IPNet{IP: k.toIP().Mask(mask), Mask: mask}
}

func parseCIDRs(values []string, strictProxy bool) ([]*net.IPNet, error) {
	result := make([]*net.IPNet, 0, len(values))
	for i := 0; i < len(values); i++ {
		raw := strings.TrimSpace(values[i])
		if raw == "" {
			continue
		}
		if !strings.Contains(raw, "/") {
			ip := net.ParseIP(strings.Trim(raw, "[]"))
			if ip == nil {
				return nil, fmt.Errorf("IP invalido: %s", raw)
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
		if strictProxy {
			if ones == 0 {
				return nil, errors.New("proxy cidr irrestrito recusado")
			}
			if bits == 128 && addr.To4() != nil {
				return nil, errors.New("use notacao IPv4 para proxy cidr mapeado")
			}
		}
		result = append(result, canonicalCIDR(network))
	}
	return result, nil
}

func parseSingleCIDR(raw string) (*net.IPNet, error) {
	list, err := parseCIDRs([]string{raw}, false)
	if err != nil {
		return nil, err
	}
	if len(list) != 1 {
		return nil, errors.New("cidr vazio")
	}
	return list[0], nil
}

func containsIP(networks []*net.IPNet, ip net.IP) bool {
	if ip == nil {
		return false
	}
	if v4 := ip.To4(); v4 != nil {
		ip = v4
	}
	for i := 0; i < len(networks); i++ {
		if networks[i].Contains(ip) {
			return true
		}
	}
	return false
}

func resolveClientIP(r *http.Request, trusted []*net.IPNet) (ipKey, bool, bool) {
	peer, ok := parseIPKey(r.RemoteAddr)
	if !ok {
		return ipKey{}, false, false
	}
	if !containsIP(trusted, peer.toIP()) {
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
			hop, hopOK := parseIPKey(token)
			if !hopOK {
				return ipKey{}, true, false
			}
			if !containsIP(trusted, hop.toIP()) {
				return hop, false, true
			}
		}
	}
	return peer, true, false
}

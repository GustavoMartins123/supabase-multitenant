package store

import (
	"os"
	"strconv"
	"strings"
)

func readCgroupMemory() (used uint64, limit uint64, ok bool) {
	if u, l, found := readCgroupPair("/sys/fs/cgroup/memory.current", "/sys/fs/cgroup/memory.max"); found {
		return u, l, true
	}
	if u, l, found := readCgroupPair("/sys/fs/cgroup/memory/memory.usage_in_bytes", "/sys/fs/cgroup/memory/memory.limit_in_bytes"); found {
		if l >= (1 << 60) {
			return 0, 0, false
		}
		return u, l, true
	}
	return 0, 0, false
}

func readCgroupPair(currentPath, maxPath string) (uint64, uint64, bool) {
	maxRaw, err := os.ReadFile(maxPath)
	if err != nil {
		return 0, 0, false
	}
	maxStr := strings.TrimSpace(string(maxRaw))
	if maxStr == "" || maxStr == "max" {
		return 0, 0, false
	}
	limit, err := strconv.ParseUint(maxStr, 10, 64)
	if err != nil || limit == 0 {
		return 0, 0, false
	}
	curRaw, err := os.ReadFile(currentPath)
	if err != nil {
		return 0, 0, false
	}
	used, err := strconv.ParseUint(strings.TrimSpace(string(curRaw)), 10, 64)
	if err != nil {
		return 0, 0, false
	}
	return used, limit, true
}

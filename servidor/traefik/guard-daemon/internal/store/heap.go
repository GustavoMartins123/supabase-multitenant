package store

import "container/heap"

type expiryItem struct {
	key       string
	expiresAt int64
	version   uint64
	index     int
}

type expiryHeap []*expiryItem

func (h expiryHeap) Len() int           { return len(h) }
func (h expiryHeap) Less(i, j int) bool { return h[i].expiresAt < h[j].expiresAt }
func (h expiryHeap) Swap(i, j int) {
	h[i], h[j] = h[j], h[i]
	h[i].index = i
	h[j].index = j
}

func (h *expiryHeap) Push(x any) {
	item := x.(*expiryItem)
	item.index = len(*h)
	*h = append(*h, item)
}

func (h *expiryHeap) Pop() any {
	old := *h
	n := len(old)
	item := old[n-1]
	old[n-1] = nil
	item.index = -1
	*h = old[:n-1]
	return item
}

func (h *expiryHeap) pushEntry(key string, expiresAt int64, version uint64) {
	heap.Push(h, &expiryItem{key: key, expiresAt: expiresAt, version: version})
}

func (h *expiryHeap) peek() *expiryItem {
	if len(*h) == 0 {
		return nil
	}
	return (*h)[0]
}

func (h *expiryHeap) popEntry() *expiryItem {
	if len(*h) == 0 {
		return nil
	}
	return heap.Pop(h).(*expiryItem)
}

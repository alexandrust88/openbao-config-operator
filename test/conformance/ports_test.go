//go:build conformance

package conformance

import (
	"errors"
	"testing"
)

func TestManagerPortsRejectPreviouslyAllocatedPort(t *testing.T) {
	allocator := confPortAllocator{allocated: make(map[int]bool)}
	candidates := []int{34867, 34867, 34868}
	next := func() (int, error) {
		port := candidates[0]
		candidates = candidates[1:]
		return port, nil
	}
	for _, want := range []int{34867, 34868} {
		got, err := allocator.reserve(next)
		if err != nil || got != want {
			t.Fatalf("reserve: port %d, error %v; want %d", got, err, want)
		}
	}
}

func TestManagerPortAllocationFailsClosed(t *testing.T) {
	allocator := confPortAllocator{allocated: map[int]bool{34867: true}}
	if _, err := allocator.reserve(func() (int, error) { return 34867, nil }); err == nil {
		t.Fatal("reused a port after exhausting candidates")
	}
	want := errors.New("listen failed")
	if _, err := allocator.reserve(func() (int, error) { return 0, want }); !errors.Is(err, want) {
		t.Fatalf("got %v, want listener error", err)
	}
}

package node

import (
	"bytes"
	"errors"
	"testing"
	"time"
)

// TestBudgetOvershootUnit: listings that each hold a byte and then grow,
// in age order, by the limit less one. The oldest goes over, the next
// waits for it, so what is held stays within the limit and that one
// growth.
func TestBudgetOvershootUnit(t *testing.T) {
	for _, k := range []int{4, 16} {
		const L = 1000
		b := newBudget(L)
		halt := func() error { return nil }
		hs := make([]*holding, k)
		for i := range hs {
			hs[i] = &holding{what: "listing"}
			if err := b.take(hs[i], 1, halt); err != nil {
				t.Fatal(err)
			}
		}
		granted := 0
		for _, h := range hs {
			done := make(chan error, 1)
			go func() { done <- b.take(h, L-1, halt) }()
			select {
			case err := <-done:
				if err != nil {
					t.Fatal(err)
				}
				granted++
				continue
			case <-time.After(200 * time.Millisecond):
			}
			break
		}
		b.mu.Lock()
		used := b.used
		b.mu.Unlock()
		b.close()
		if granted != 1 || used > 2*L {
			t.Errorf("%d listings: %d growths granted, %d held with limit %d", k, granted, used, L)
		}
	}
}

func TestReadToEndIncrementalBudgetAndLimit(t *testing.T) {
	const limit = int64(6 << 20)
	run := func(size int64) (data []byte, reserved int64, calls int, err error) {
		b := newBudget(limit)
		defer b.close()
		h := &holding{what: "readToEnd"}
		reserve := func(n int64) error {
			calls++
			reserved += n
			return b.take(h, n, func() error { return nil })
		}
		payload := make([]byte, size)
		data, err = readToEnd(bytes.NewReader(payload), limit, reserve)
		return data, reserved, calls, err
	}

	// Empty stream reserves only the initial 8 KiB chunk, never the full limit.
	data, reserved, calls, err := run(0)
	if err != nil || len(data) != 0 || reserved != 8192 || calls != 1 {
		t.Fatalf("empty: data=%d reserved=%d calls=%d err=%v", len(data), reserved, calls, err)
	}

	// 4 MiB stream under 6 MiB limit succeeds without failing a premature >6 MiB reserve.
	data, reserved, calls, err = run(4 << 20)
	if err != nil || len(data) != 4<<20 || reserved > limit || calls < 2 {
		t.Fatalf("4MiB: data=%d reserved=%d calls=%d err=%v", len(data), reserved, calls, err)
	}

	// Exact 6 MiB stream succeeds at limit without overshooting budget.
	data, reserved, _, err = run(limit)
	if err != nil || int64(len(data)) != limit || reserved != limit {
		t.Fatalf("6MiB: data=%d reserved=%d err=%v", len(data), reserved, err)
	}

	// Over-limit stream returns *tooLargeError (ERR_FS_FILE_TOO_LARGE), never budget EACCES.
	_, reserved, _, err = run(limit + 1)
	var tl *tooLargeError
	if !errors.As(err, &tl) || reserved != limit {
		t.Fatalf("over-limit: reserved=%d err=%T (%v)", reserved, err, err)
	}
}

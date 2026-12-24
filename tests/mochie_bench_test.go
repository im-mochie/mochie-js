package tests

import (
	"context"
	"encoding/json"
	"fmt"
	"runtime"
	"slices"
	"testing"
	"time"

	"github.com/MoeForge/moejs"
	"github.com/stretchr/testify/require"
)

// TestMochieWorkloadComparison runs a sanitized batch of 1,000 AI plugin
// routing requests through:
//  1. Direct Go baseline
//  2. mochie-js string-only hook (docs/mochie-js.md#local pattern)
//  3. mochie-js full object read-only pass-through (Priority #1 fixed path)
//
// It asserts 100% semantic parity across all 1,000 requests and logs P50/P95/P99
// latency, heap delta, and allocs/op metrics.
func TestMochieWorkloadComparison(t *testing.T) {
	const batchSize = 1000
	type reqItem struct {
		model string
		id    int64
		raw   json.RawMessage
	}
	requests := make([]reqItem, batchSize)
	for i := range batchSize {
		model := "other"
		if i%3 == 0 {
			model = "chat"
		} else if i%5 == 0 {
			model = "reasoning"
		}
		requests[i] = reqItem{
			model: model,
			id:    int64(9007199254740993) + int64(i),
			raw:   json.RawMessage(fmt.Sprintf(`{"ok":true,"tenant":"t-%d","tokens":%d}`, i%17, 100+i)),
		}
	}

	directGo := func(in reqItem) string {
		m := in.model
		if m == "chat" {
			m = "chat-v2"
		}
		doc := map[string]any{
			"model": m,
			"id":    in.id,
			"tags":  []string(nil),
			"extra": in.raw,
		}
		b, err := json.Marshal(doc)
		require.NoError(t, err)
		return string(b)
	}

	mod, err := moejs.Compile("route.js", `
export function selectModel(model) {
  return model === "chat" ? "chat-v2" : model;
}
export function routeObj(x) {
  if (x.model === "chat") {
    return { model: "chat-v2", unchanged: false };
  }
  return x;
}
export function readOnlyPass(x) {
  if (x.model === "chat" || x.model === "reasoning" || x.model === "other") {
    return x;
  }
  return x;
}
export function spin() { while (true) {} }
`)
	require.NoError(t, err)
	selHook, err := mod.Hook("selectModel")
	require.NoError(t, err)
	passHook, err := mod.Hook("readOnlyPass")
	require.NoError(t, err)
	spinHook, err := mod.Hook("spin")
	require.NoError(t, err)

	rt := moejs.NewRuntime(moejs.Options{MemoryLimit: 16 << 20, MaxOutputBytes: 64 << 10, MaxToGoNodes: 256})
	require.NoError(t, rt.Load(mod))

	measure := func(name string, fn func(reqItem) string, want []string) []string {
		// Warmup.
		for i := range 50 {
			_ = fn(requests[i])
		}
		runtime.GC()
		var mBefore, mAfter runtime.MemStats
		runtime.ReadMemStats(&mBefore)
		lat := make([]time.Duration, batchSize)
		outs := make([]string, batchSize)
		for i, req := range requests {
			t0 := time.Now()
			outs[i] = fn(req)
			lat[i] = time.Since(t0)
			if want != nil {
				require.Equal(t, want[i], outs[i], "%s mismatch at %d", name, i)
			}
		}
		runtime.ReadMemStats(&mAfter)
		slices.Sort(lat)
		p50 := lat[batchSize*50/100]
		p95 := lat[batchSize*95/100]
		p99 := lat[batchSize*99/100]
		allocBytes := mAfter.TotalAlloc - mBefore.TotalAlloc
		allocObjs := mAfter.Mallocs - mBefore.Mallocs
		t.Logf("WORKLOAD %-20s n=%d p50=%v p95=%v p99=%v allocs/op=%.1f bytes/op=%.1f heapInUse=%dKiB",
			name, batchSize, p50, p95, p99,
			float64(allocObjs)/float64(batchSize),
			float64(allocBytes)/float64(batchSize),
			mAfter.HeapInuse/1024,
		)
		return outs
	}

	baseline := measure("direct-go", directGo, nil)

	measure("js-string-hook", func(in reqItem) string {
		doc := map[string]any{
			"model": in.model,
			"id":    in.id,
			"tags":  []string(nil),
			"extra": in.raw,
		}
		out, err := rt.Call(selHook, moejs.String(in.model))
		require.NoError(t, err)
		v, err := rt.ToGo(out)
		require.NoError(t, err)
		rt.ReleaseCallData()
		doc["model"] = v.(string)
		b, err := json.Marshal(doc)
		require.NoError(t, err)
		return string(b)
	}, baseline)

	// Read-only pass-through parity (checks id, nil tags, and RawMessage preservation).
	wantPass := make([]string, batchSize)
	for i, req := range requests {
		doc := map[string]any{
			"model": req.model,
			"id":    req.id,
			"tags":  []string(nil),
			"extra": req.raw,
		}
		b, err := json.Marshal(doc)
		require.NoError(t, err)
		wantPass[i] = string(b)
	}
	measure("js-readonly-object", func(in reqItem) string {
		doc := map[string]any{
			"model": in.model,
			"id":    in.id,
			"tags":  []string(nil),
			"extra": in.raw,
		}
		arg, err := rt.FromGo(doc)
		require.NoError(t, err)
		out, err := rt.Call(passHook, arg)
		require.NoError(t, err)
		v, err := rt.ToGo(out)
		require.NoError(t, err)
		rt.ReleaseCallData()
		b, err := json.Marshal(v)
		require.NoError(t, err)
		return string(b)
	}, wantPass)

	// Measure cancel-to-healthy recovery latency.
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Millisecond)
	tCancel := time.Now()
	_ = rt.RunContext(ctx, func(rt *moejs.Runtime) error {
		_, err := rt.Call(spinHook)
		return err
	})
	cancel()
	tReset := time.Now()
	rt.ResetAfterCancel()
	out, err := rt.Call(selHook, moejs.String("chat"))
	require.NoError(t, err)
	v, err := rt.ToGo(out)
	require.NoError(t, err)
	require.Equal(t, "chat-v2", v)
	recovery := time.Since(tReset)
	totalCancel := time.Since(tCancel)
	t.Logf("CANCEL_RECOVERY cancel_total=%v reset_and_next_call=%v", totalCancel, recovery)
	rt.ReleaseCallData()
}

func BenchmarkMochiePluginCompare(b *testing.B) {
	raw := json.RawMessage(`{"ok":true,"tenant":"t-1","tokens":512}`)
	mod, err := moejs.Compile("route.js", `
export function selectModel(model) {
  return model === "chat" ? "chat-v2" : model;
}
export function readOnlyPass(x) {
  if (x.model === "chat") return x;
  return x;
}
`)
	if err != nil {
		b.Fatal(err)
	}
	selHook, _ := mod.Hook("selectModel")
	passHook, _ := mod.Hook("readOnlyPass")
	rt := moejs.NewRuntime(moejs.Options{})
	if err := rt.Load(mod); err != nil {
		b.Fatal(err)
	}

	b.Run("DirectGo", func(b *testing.B) {
		b.ReportAllocs()
		for b.Loop() {
			doc := map[string]any{"model": "chat-v2", "id": int64(9007199254740993), "tags": []string(nil), "extra": raw}
			_, err := json.Marshal(doc)
			if err != nil {
				b.Fatal(err)
			}
		}
	})

	b.Run("JSStringHook", func(b *testing.B) {
		b.ReportAllocs()
		for b.Loop() {
			doc := map[string]any{"model": "chat", "id": int64(9007199254740993), "tags": []string(nil), "extra": raw}
			out, err := rt.Call(selHook, moejs.String("chat"))
			if err != nil {
				b.Fatal(err)
			}
			v, err := rt.ToGo(out)
			if err != nil {
				b.Fatal(err)
			}
			rt.ReleaseCallData()
			doc["model"] = v.(string)
			_, err = json.Marshal(doc)
			if err != nil {
				b.Fatal(err)
			}
		}
	})

	b.Run("JSReadOnlyObject", func(b *testing.B) {
		b.ReportAllocs()
		for b.Loop() {
			doc := map[string]any{"model": "chat", "id": int64(9007199254740993), "tags": []string(nil), "extra": raw}
			arg, err := rt.FromGo(doc)
			if err != nil {
				b.Fatal(err)
			}
			out, err := rt.Call(passHook, arg)
			if err != nil {
				b.Fatal(err)
			}
			v, err := rt.ToGo(out)
			if err != nil {
				b.Fatal(err)
			}
			rt.ReleaseCallData()
			_, err = json.Marshal(v)
			if err != nil {
				b.Fatal(err)
			}
		}
	})
}

//go:build ignore

// Real-target differential replay adapter for mochie-js Round-2 BUD1 (host_budgets).
// Replays frozen verification/host_budgets/vectors.json through the public
// moejs Runtime AppendJSON/AppendJSONWith/ToGo/FromGo APIs.
package main

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"os"
	"path/filepath"
	"strings"

	"github.com/MoeForge/moejs"
)

type vecInput struct {
	Case      string `json:"case"`
	Op        string `json:"op"`
	Prefix    string `json:"prefix"`
	ValueKind string `json:"valueKind"`
	MaxBytes  int64  `json:"maxBytes"`
	Strict    bool   `json:"strict"`
	QueuedJob bool   `json:"queuedJob"`
	SpareCap  bool   `json:"spareCap"`
	Source    string `json:"source"`
	Shape     string `json:"shape"`
	MaxNodes  int    `json:"maxNodes"`
}

type vecExpected struct {
	Outcome    string `json:"outcome"`
	Output     string `json:"output"`
	AddedBytes int    `json:"addedBytes"`
	Nodes      int    `json:"nodes"`
	LimitErr   bool   `json:"limitErr"`
}

type observed struct {
	Outcome  string `json:"outcome"`
	Output   string `json:"output,omitempty"`
	LimitErr bool   `json:"limitErr"`
}

type caseResult struct {
	Case     string   `json:"case"`
	OK       bool     `json:"ok"`
	Diffs    []string `json:"diffs,omitempty"`
	Observed observed `json:"observed"`
	Expected observed `json:"expected"`
}

type replayReport struct {
	Schema  string       `json:"schema"`
	SHA256  string       `json:"sha256"`
	Total   int          `json:"total"`
	Passed  int          `json:"passed"`
	Failed  int          `json:"failed"`
	Results []caseResult `json:"results"`
}

type namedKVMap map[string]string
type twoFieldStruct struct {
	A string
	B int
}
type hiddenPayload struct {
	Body string
}
type embeddedEnvelope struct {
	hiddenPayload
}

const helperJS = `
export function pair(x) { return [x, x]; }
export function makeFn() { return function() {}; }
export function makeSym() { return Symbol("s"); }
export function makeToJSONUndef() { return { toJSON() { return undefined; } }; }
export function makeToJSONUndefQueued() {
  return {
    toJSON() {
      queueMicrotask(() => {});
      return undefined;
    }
  };
}
export function makeDictKV() {
  const o = { a: "b", drop: 1 };
  delete o.drop;
  return o;
}
export function makeSharedArr() {
  const s = [1, 2];
  return [s, s];
}
export function makeCyclicMap() {
  const m = { ok: true };
  m.self = m;
  return m;
}
export function makeZh() { return "中"; }
export function makeQuote() { return "\""; }
`

func must(err error) {
	if err != nil {
		panic(err)
	}
}

func makeValue(rt *moejs.Runtime, mod *moejs.Module, vk string, queued bool) moejs.Value {
	call := func(name string) moejs.Value {
		h, err := mod.Hook(name)
		must(err)
		v, err := rt.Call(h)
		must(err)
		return v
	}
	switch vk {
	case "null":
		return moejs.Null()
	case "undefined":
		return moejs.Undefined()
	case "fn":
		return call("makeFn")
	case "symbol":
		return call("makeSym")
	case "toJSON_undefined":
		if queued {
			return call("makeToJSONUndefQueued")
		}
		return call("makeToJSONUndef")
	case "int_123":
		return moejs.Int(123)
	case "utf8_zh":
		return call("makeZh")
	case "escaped_quote":
		return call("makeQuote")
	default:
		panic("unknown valueKind: " + vk)
	}
}

func makeNodeValue(rt *moejs.Runtime, mod *moejs.Module, source string) moejs.Value {
	call := func(name string) moejs.Value {
		h, err := mod.Hook(name)
		must(err)
		v, err := rt.Call(h)
		must(err)
		return v
	}
	switch source {
	case "go_any_two_arrays":
		v, err := rt.FromGo([]any{[]any{}, []any{}})
		must(err)
		return v
	case "js_two_arrays":
		v, err := rt.ParseJSONString(`[[],[]]`)
		must(err)
		return v
	case "js_obj_kv":
		v, err := rt.ParseJSONString(`{"a":"b"}`)
		must(err)
		return v
	case "js_dict_obj_kv":
		return call("makeDictKV")
	case "go_dyn_map_kv":
		v, err := rt.FromGo(map[string]any{"a": "b"})
		must(err)
		return v
	case "go_str_map_kv":
		v, err := rt.FromGo(map[string]string{"a": "b"})
		must(err)
		return v
	case "go_named_map_kv":
		v, err := rt.FromGo(namedKVMap{"a": "b"})
		must(err)
		return v
	case "go_empty_arr":
		v, err := rt.FromGo([]any{})
		must(err)
		return v
	case "go_empty_obj":
		v, err := rt.FromGo(map[string]any{})
		must(err)
		return v
	case "js_empty_arr":
		v, err := rt.ParseJSONString(`[]`)
		must(err)
		return v
	case "js_empty_obj":
		v, err := rt.ParseJSONString(`{}`)
		must(err)
		return v
	case "go_two_strings":
		v, err := rt.FromGo([]any{"", ""})
		must(err)
		return v
	case "go_map_empty_children":
		v, err := rt.FromGo(map[string]any{"a": []any{}, "b": map[string]any{}})
		must(err)
		return v
	case "go_struct_two_fields":
		v, err := rt.FromGo(twoFieldStruct{A: "x", B: 1})
		must(err)
		return v
	case "go_nested_struct_two_fields":
		v, err := rt.FromGo(map[string]any{"s": twoFieldStruct{A: "x", B: 1}})
		must(err)
		return v
	case "go_nested_named_map_kv":
		v, err := rt.FromGo(map[string]any{"m": namedKVMap{"a": "b"}})
		must(err)
		return v
	case "go_nested_ptr_struct":
		v, err := rt.FromGo(map[string]any{"p": &twoFieldStruct{A: "x", B: 1}})
		must(err)
		return v
	case "go_nested_int_slice":
		v, err := rt.FromGo(map[string]any{"n": []int{10, 20}})
		must(err)
		return v
	case "go_nested_str_array":
		v, err := rt.FromGo(map[string]any{"a": [2]string{"x", "y"}})
		must(err)
		return v
	case "go_nested_embedded_struct":
		v, err := rt.FromGo(map[string]any{"e": embeddedEnvelope{hiddenPayload{Body: "ok"}}})
		must(err)
		return v
	case "js_shared_host_map":
		h, err := mod.Hook("pair")
		must(err)
		x, err := rt.FromGo(map[string]any{"a": "b"})
		must(err)
		v, err := rt.Call(h, x)
		must(err)
		return v
	case "go_typed_list_two":
		v, err := rt.FromGo(map[string][]string{"a": {"x", "y"}})
		must(err)
		return v
	case "go_typed_list_nil":
		v, err := rt.FromGo(map[string][]string{"a": nil})
		must(err)
		return v
	case "js_shared_arr":
		return call("makeSharedArr")
	case "go_shared_arr":
		s := []any{1, 2}
		v, err := rt.FromGo([]any{s, s})
		must(err)
		return v
	case "js_cyclic_map":
		return call("makeCyclicMap")
	case "go_cyclic_map":
		m := map[string]any{"ok": true}
		m["self"] = m
		v, err := rt.FromGo(m)
		must(err)
		return v
	case "go_cyclic_slice":
		s := make([]any, 1)
		s[0] = s
		v, err := rt.FromGo(s)
		must(err)
		return v
	default:
		panic("unknown source: " + source)
	}
}

func main() {
	vecPath := flag.String("vectors", filepath.Join("verification", "host_budgets", "vectors.json"), "path to vectors.json")
	shaPath := flag.String("sha256", filepath.Join("verification", "host_budgets", "vectors.json.sha256"), "path to vectors.json.sha256")
	jsonOut := flag.String("json-out", "", "optional JSON report output path")
	flag.Parse()

	rawVec, err := os.ReadFile(*vecPath)
	must(err)
	rawSum, err := os.ReadFile(*shaPath)
	must(err)
	wantHash := strings.Fields(string(rawSum))[0]
	gotSum := sha256.Sum256(rawVec)
	if hex.EncodeToString(gotSum[:]) != wantHash {
		fmt.Fprintf(os.Stderr, "SHA256 mismatch for %s\n", *vecPath)
		os.Exit(2)
	}

	var rows [][]json.RawMessage
	must(json.Unmarshal(rawVec, &rows))
	mod, err := moejs.Compile("budget_helpers.js", helperJS)
	must(err)

	results := make([]caseResult, 0, len(rows))
	passed := 0
	for _, row := range rows {
		var in vecInput
		var exp vecExpected
		must(json.Unmarshal(row[0], &in))
		must(json.Unmarshal(row[1], &exp))

		var obs observed
		var want observed
		var diffs []string
		if in.Op == "APPEND_JSON" {
			rt := moejs.NewRuntime(moejs.Options{MaxOutputBytes: in.MaxBytes})
			must(rt.Load(mod))
			v := makeValue(rt, mod, in.ValueKind, in.QueuedJob)
			var dst []byte
			if in.SpareCap {
				dst = make([]byte, len(in.Prefix), len(in.Prefix)+64)
				copy(dst, in.Prefix)
			} else {
				dst = []byte(in.Prefix)
			}
			var out []byte
			var aerr error
			if in.Strict {
				out, aerr = rt.AppendJSONWith(dst, v, moejs.JSONOptions{Strict: true})
			} else {
				out, aerr = rt.AppendJSON(dst, v)
			}
			var lossErr *moejs.LossyJSONError
			outcome := "OK_WRITE"
			limitErr := errors.Is(aerr, moejs.ErrOutputLimit)
			if errors.As(aerr, &lossErr) {
				outcome = "ERR_LOSSY_STRICT"
			} else if limitErr {
				outcome = "ERR_OUTPUT_LIMIT"
			} else if aerr != nil {
				outcome = "UNEXPECTED_ERR:" + aerr.Error()
			}
			obs = observed{Outcome: outcome, Output: string(out), LimitErr: limitErr}
			want = observed{Outcome: exp.Outcome, Output: exp.Output, LimitErr: exp.LimitErr}
			if obs.Outcome != want.Outcome {
				diffs = append(diffs, fmt.Sprintf("outcome=%s want %s", obs.Outcome, want.Outcome))
			}
			if obs.Output != want.Output {
				diffs = append(diffs, fmt.Sprintf("output=%q want %q", obs.Output, want.Output))
			}
			if obs.LimitErr != want.LimitErr {
				diffs = append(diffs, fmt.Sprintf("limitErr=%v want %v", obs.LimitErr, want.LimitErr))
			}
		} else {
			rt := moejs.NewRuntime(moejs.Options{MaxToGoNodes: in.MaxNodes})
			must(rt.Load(mod))
			v := makeNodeValue(rt, mod, in.Source)
			_, terr := rt.ToGo(v)
			limitErr := errors.Is(terr, moejs.ErrOutputLimit)
			outcome := "ALLOW"
			if limitErr {
				outcome = "ERR_OUTPUT_LIMIT"
			} else if terr != nil {
				outcome = "UNEXPECTED_ERR:" + terr.Error()
			}
			obs = observed{Outcome: outcome, LimitErr: limitErr}
			want = observed{Outcome: exp.Outcome, LimitErr: exp.LimitErr}
			if obs.Outcome != want.Outcome {
				diffs = append(diffs, fmt.Sprintf("outcome=%s want %s", obs.Outcome, want.Outcome))
			}
			if obs.LimitErr != want.LimitErr {
				diffs = append(diffs, fmt.Sprintf("limitErr=%v want %v", obs.LimitErr, want.LimitErr))
			}
			rt.ReleaseCallData()
		}
		ok := len(diffs) == 0
		if ok {
			passed++
		}
		results = append(results, caseResult{Case: in.Case, OK: ok, Diffs: diffs, Observed: obs, Expected: want})
	}

	rep := replayReport{
		Schema:  "mochie-js.host_budgets.v1.replay",
		SHA256:  wantHash,
		Total:   len(rows),
		Passed:  passed,
		Failed:  len(rows) - passed,
		Results: results,
	}
	if *jsonOut != "" {
		b, err := json.MarshalIndent(rep, "", "  ")
		must(err)
		must(os.WriteFile(*jsonOut, append(b, '\n'), 0o644))
	}
	for _, cr := range results {
		if !cr.OK {
			fmt.Printf("FAIL %s: %s\n", cr.Case, strings.Join(cr.Diffs, "; "))
		}
	}
	fmt.Printf("SUMMARY total=%d passed=%d failed=%d sha256=%s\n", rep.Total, rep.Passed, rep.Failed, rep.SHA256)
	if rep.Failed > 0 {
		os.Exit(1)
	}
}

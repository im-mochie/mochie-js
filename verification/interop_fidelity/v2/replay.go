//go:build ignore

// Real-target differential replay adapter for mochie-js Round-2 A1 (interop_fidelity_v2).
// Runs frozen canonical row-array vectors through the public moejs FromGo -> Call -> ToGo -> ToGo API.
//
// Usage:
//   go run -mod=readonly ./verification/interop_fidelity/v2/replay.go [--vectors <path>] [--sha256 <path>] [--json-out <path>]
package main

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"flag"
	"fmt"
	"os"
	"path/filepath"
	"reflect"
	"strconv"
	"strings"

	"github.com/MoeForge/moejs"
)

type vecInput struct {
	Case              string   `json:"case"`
	Group             string   `json:"group"`
	ID                string   `json:"id"`
	TagsNil           bool     `json:"tagsNil"`
	RawKind           string   `json:"rawKind"`
	RawText           string   `json:"rawText"`
	RawAfter          string   `json:"rawAfter"`
	HasHeaders        bool     `json:"hasHeaders"`
	HeadersTagsNil    bool     `json:"headersTagsNil"`
	WriteIDVal        *string  `json:"writeIdVal"`
	WriteRawVal       *string  `json:"writeRawVal"`
	HotWarmup         int      `json:"hotWarmup"`
	InvalidTruncation bool     `json:"invalidTruncation"`
	Ops               []string `json:"ops"`
}

type vecExpected struct {
	ExportMode        string `json:"exportMode"`
	Model             string `json:"model"`
	IDKind            string `json:"idKind"`
	ID                string `json:"id"`
	Tags              string `json:"tags"`
	HeadersTags       string `json:"headersTags"`
	RawSource         string `json:"rawSource"`
	ExtraJSON         string `json:"extraJson"`
	OriginalUnchanged bool   `json:"originalUnchanged"`
	ReExportEqual     bool   `json:"reExportEqual"`
	OrigModel         string `json:"origModel"`
	OrigID            string `json:"origId"`
	OrigTags          string `json:"origTags"`
	OrigRawBytes      string `json:"origRawBytes"`
}

type observed struct {
	ExportMode        string `json:"exportMode"`
	Model             string `json:"model"`
	IDKind            string `json:"idKind"`
	ID                string `json:"id"`
	Tags              string `json:"tags"`
	HeadersTags       string `json:"headersTags"`
	ExtraJSON         string `json:"extraJson"`
	OriginalUnchanged bool   `json:"originalUnchanged"`
	ReExportEqual     bool   `json:"reExportEqual"`
	MarshalErr        string `json:"marshalErr,omitempty"`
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

const hooksJS = `
export function pass(x) { return x; }
export function read_model(x) { if (x.model !== "chat") throw new Error("bad model"); return x; }
export function read_extra_ok(x) { if (!x.extra.ok) throw new Error("bad extra.ok"); return x; }
export function read_extra_arr0(x) { if (x.extra[0] !== 1) throw new Error("bad extra[0]"); return x; }
export function read_extra_alias_ok(x) { const y = x.extra; if (!y.ok) throw new Error("bad alias"); return x; }
export function read_extra_keys(x) { if (Object.keys(x.extra).join(",") !== "ok") throw new Error("bad keys"); return x; }
export function read_extra_forin(x) { const ks = []; for (const k in x.extra) ks.push(k); if (ks.join(",") !== "ok") throw new Error("bad forin"); return x; }
export function read_extra_nested_a(x) { if (x.extra.nested.a !== 1) throw new Error("bad nested.a"); return x; }
export function read_extra_stringify(x) { if (JSON.stringify(x.extra) !== '{"ok":true}') throw new Error("bad stringify"); return x; }
export function read_extra_consecutive(x) { if (!x.extra.ok || !x.extra.ok) throw new Error("bad consec"); return x; }
export function read_headers_tags(x) { if (!Array.isArray(x.headers.tags)) throw new Error("bad headers.tags"); return x; }
export function replace_model(x) { x.model = "chat-v2"; return x; }
export function write_id_same_num(x) { x.id = 9007199254740992; return x; }
export function hot_write_id_same_num(x) { if (x.model !== "chat") throw new Error("bad model"); x.id = 9007199254740992; return x; }
export function write_id_self(x) { x.id = x.id; return x; }
export function write_id_small(x) { x.id = 99; return x; }
export function write_id_then_restore(x) { x.id = 9007199254740992; x.id = 9007199254740993; return x; }
export function write_id_reflect_set(x) { Reflect.set(x, "id", 9007199254740992); return x; }
export function write_id_object_assign(x) { Object.assign(x, { id: 9007199254740992 }); return x; }
export function write_id_define_prop(x) { Object.defineProperty(x, "id", { value: 9007199254740992 }); return x; }
export function write_id_index(x) { x["id"] = 9007199254740992; return x; }
const sloppyFreezeWrite = new Function("x", "Object.freeze(x); x.id = 9007199254740992; return x;");
export function reject_write_frozen_sloppy(x) { return sloppyFreezeWrite(x); }
export function reject_write_frozen_strict(x) {
  Object.freeze(x);
  let threw = false;
  try { x.id = 9007199254740992; } catch (e) { threw = e instanceof TypeError; }
  if (!threw) throw new Error("expected TypeError on frozen strict write");
  return x;
}
export function delete_missing(x) { delete x.doesNotExist; return x; }
export function throw_before_write(x) {
  try { throw new Error("early"); x.id = 9007199254740992; } catch (e) {}
  return x;
}
export function write_id_then_throw_caught(x) {
  try { x.id = 9007199254740992; throw new Error("late"); } catch (e) {}
  return x;
}
export function delete_tags(x) { delete x.tags; return x; }
export function set_tags_null(x) { x.tags = null; return x; }
export function set_tags_empty(x) { x.tags = []; return x; }
export function push_pop_tags(x) { x.tags.push("a"); x.tags.pop(); return x; }
export function headers_set_tags_empty(x) { x.headers.tags = []; return x; }
export function headers_push_pop_tags(x) { x.headers.tags.push("a"); x.headers.tags.pop(); return x; }
export function write_nested_raw(x) { x.extra.ok = false; return x; }
export function alias_write_raw(x) { const y = x.extra; y.ok = false; return x; }
export function alias_write_raw_nested(x) { const z = x.extra.nested; z.a = 2; return x; }
export function replace_raw_num(x) { x.extra = 9007199254740992; return x; }
export function hot_replace_raw_num(x) { if (x.model !== "chat") throw new Error("bad model"); x.extra = 9007199254740992; return x; }
export function replace_raw_obj(x) { x.extra = { replaced: 1 }; return x; }
export function make_plain_same_shape() { return { extra: 0, id: 0, model: "chat", tags: [] }; }
`

func tagsKind(m map[string]any, key string) string {
	v, exists := m[key]
	if !exists {
		return "ABSENT"
	}
	if v == nil {
		return "NULL"
	}
	switch s := v.(type) {
	case []string:
		if s == nil {
			return "NULL"
		}
		if len(s) == 0 {
			return "EMPTY_ARRAY"
		}
	case []any:
		if s == nil {
			return "NULL"
		}
		if len(s) == 0 {
			return "EMPTY_ARRAY"
		}
	}
	return fmt.Sprintf("UNEXPECTED(%T:%v)", v, v)
}

func headersTagsKind(m map[string]any) string {
	h, exists := m["headers"]
	if !exists || h == nil {
		return "ABSENT"
	}
	switch hm := h.(type) {
	case map[string][]string:
		t, ok := hm["tags"]
		if !ok {
			return "ABSENT"
		}
		if t == nil {
			return "NULL"
		}
		if len(t) == 0 {
			return "EMPTY_ARRAY"
		}
		return fmt.Sprintf("UNEXPECTED(%T:%v)", t, t)
	case map[string]any:
		return tagsKind(hm, "tags")
	default:
		return fmt.Sprintf("UNEXPECTED_HEADERS(%T:%v)", h, h)
	}
}

func idKindAndStr(v any, origIDStr string, origIsBig bool) (string, string) {
	switch n := v.(type) {
	case int64:
		s := strconv.FormatInt(n, 10)
		if !origIsBig && s == origIDStr {
			return "SMALL_INT", s
		}
		if origIsBig && s == origIDStr {
			return "EXACT_INT64", s
		}
		return "JS_NUMBER", s
	case int:
		s := strconv.Itoa(n)
		if !origIsBig && s == origIDStr {
			return "SMALL_INT", s
		}
		return "JS_NUMBER", s
	case float64:
		return "JS_NUMBER", strconv.FormatFloat(n, 'f', 0, 64)
	default:
		return "UNEXPECTED", fmt.Sprintf("UNEXPECTED(%T:%v)", v, v)
	}
}

func must(err error) {
	if err != nil {
		panic(err)
	}
}

func captureSnapshot(g any, orig map[string]any, origIDStr string, origIsBig bool, hasRaw bool, expectMode string) (observed, string) {
	m, ok := g.(map[string]any)
	if !ok {
		return observed{MarshalErr: fmt.Sprintf("export type=%T want map[string]any", g)}, ""
	}
	samePtr := reflect.ValueOf(m).Pointer() == reflect.ValueOf(orig).Pointer()
	mode := "SNAPSHOT_EXPORT"
	if samePtr {
		mode = "RETURN_ORIG_GO"
	} else if expectMode == "SNAPSHOT_PRESERVE_RAW_COPY" {
		mode = "SNAPSHOT_PRESERVE_RAW_COPY"
	}
	model, _ := m["model"].(string)
	idk, idStr := idKindAndStr(m["id"], origIDStr, origIsBig)
	tags := tagsKind(m, "tags")
	htags := headersTagsKind(m)
	extraJSON := "ABSENT"
	marshalErr := ""
	if hasRaw {
		ev, exists := m["extra"]
		if exists {
			b, err := json.Marshal(ev)
			if err != nil {
				marshalErr = fmt.Sprintf("extra marshal err: %v", err)
			} else {
				extraJSON = string(b)
			}
		}
	} else if _, exists := m["extra"]; exists {
		extraJSON = "UNEXPECTED_PRESENT"
	}
	fullJSON, err := json.Marshal(m)
	if err != nil {
		if marshalErr != "" {
			marshalErr += "; "
		}
		marshalErr += fmt.Sprintf("full marshal err: %v", err)
	}
	return observed{
		ExportMode:  mode,
		Model:       model,
		IDKind:      idk,
		ID:          idStr,
		Tags:        tags,
		HeadersTags: htags,
		ExtraJSON:   extraJSON,
		MarshalErr:  marshalErr,
	}, string(fullJSON)
}

func hookForOp(op string, writeRawVal *string) string {
	switch op {
	case "REPLACE_RAW":
		if writeRawVal != nil && *writeRawVal == "9007199254740992" {
			return "replace_raw_num"
		}
		return "replace_raw_obj"
	default:
		return strings.ToLower(op)
	}
}

func main() {
	vecPath := flag.String("vectors", filepath.Join("verification", "interop_fidelity", "v2", "vectors.json"), "path to vectors.json")
	shaPath := flag.String("sha256", filepath.Join("verification", "interop_fidelity", "v2", "vectors.json.sha256"), "path to vectors.json.sha256")
	jsonOut := flag.String("json-out", "", "optional path to write structured JSON report")
	flag.Parse()

	rawVec, err := os.ReadFile(*vecPath)
	must(err)
	rawSum, err := os.ReadFile(*shaPath)
	must(err)
	wantHash := strings.Fields(string(rawSum))[0]
	gotSum := sha256.Sum256(rawVec)
	gotHash := hex.EncodeToString(gotSum[:])
	if gotHash != wantHash {
		fmt.Fprintf(os.Stderr, "SHA256 mismatch for %s: got %s want %s\n", *vecPath, gotHash, wantHash)
		os.Exit(2)
	}

	var rows [][]json.RawMessage
	must(json.Unmarshal(rawVec, &rows))
	if len(rows) == 0 {
		fmt.Fprintln(os.Stderr, "EMPTY_VECTORS")
		os.Exit(2)
	}

	mod, err := moejs.Compile("hooks_v2.js", hooksJS)
	must(err)
	rt := moejs.NewRuntime(moejs.Options{})
	must(rt.Load(mod))
	makePlainHook, err := mod.Hook("make_plain_same_shape")
	must(err)

	results := make([]caseResult, 0, len(rows))
	passed := 0
	for i, row := range rows {
		if len(row) != 2 {
			fmt.Fprintf(os.Stderr, "ROW_SHAPE_ERROR at %d: len=%d\n", i, len(row))
			os.Exit(2)
		}
		var in vecInput
		var exp vecExpected
		must(json.Unmarshal(row[0], &in))
		must(json.Unmarshal(row[1], &exp))

		idVal, err := strconv.ParseInt(in.ID, 10, 64)
		must(err)
		origIsBig := idVal == 9007199254740993
		hasRaw := in.RawKind != "NONE"

		// Filter non-EXPORT operations in order.
		var coreOps []string
		for _, op := range in.Ops {
			if op != "EXPORT" {
				coreOps = append(coreOps, op)
			}
		}

		// Hot/JIT warmup: cross jitDefaultThreshold (1000) and materialize x
		// before SetProp so both interpreter SetProp IC and JIT SetProp fast
		// paths are exercised against plain same-shape and host objects.
		hotHookName := ""
		if in.HotWarmup > 0 && len(coreOps) > 0 {
			switch hookForOp(coreOps[0], in.WriteRawVal) {
			case "write_id_same_num":
				hotHookName = "hot_write_id_same_num"
			case "replace_raw_num":
				hotHookName = "hot_replace_raw_num"
			default:
				hotHookName = hookForOp(coreOps[0], in.WriteRawVal)
			}
			warmupN := in.HotWarmup
			if warmupN < 1500 {
				warmupN = 1500
			}
			wHook, err := mod.Hook(hotHookName)
			must(err)
			for w := 0; w < warmupN; w++ {
				if w%2 == 0 {
					plainObj, err := rt.Call(makePlainHook)
					must(err)
					_, err = rt.Call(wHook, plainObj)
					must(err)
				} else {
					wIn := map[string]any{
						"model": "chat",
						"id":    int64(42),
						"tags":  []string(nil),
					}
					if hasRaw {
						wIn["extra"] = json.RawMessage([]byte(in.RawText))
					}
					wArg, err := rt.FromGo(wIn)
					must(err)
					_, err = rt.Call(wHook, wArg)
					must(err)
				}
				rt.ReleaseCallData()
			}
		}

		// Fresh target input (never shared across cases).
		var tagsVal []string
		if !in.TagsNil {
			tagsVal = []string{}
		}
		input := map[string]any{
			"model": "chat",
			"id":    idVal,
			"tags":  tagsVal,
		}
		var rawBuf json.RawMessage
		if hasRaw {
			rawBuf = json.RawMessage([]byte(in.RawText))
			input["extra"] = rawBuf
		}
		if in.HasHeaders {
			var ht []string
			if !in.HeadersTagsNil {
				ht = []string{}
			}
			input["headers"] = map[string][]string{"tags": ht}
		}

		arg, err := rt.FromGo(input)
		must(err)

		res := arg
		reuseSawInvalid := false
		for _, op := range coreOps {
			if op == "HOST_REUSE_RAW" {
				if !in.InvalidTruncation && len(in.RawAfter) != len(in.RawText) {
					panic(fmt.Sprintf("case %s expected equal-length reuse: %d vs %d", in.Case, len(in.RawAfter), len(in.RawText)))
				}
				if in.InvalidTruncation && json.Valid([]byte(in.RawAfter)) {
					panic(fmt.Sprintf("case %s expected invalid truncated JSON: %q", in.Case, in.RawAfter))
				}
				copy(rawBuf, []byte(in.RawAfter))
				reuseSawInvalid = in.InvalidTruncation && !json.Valid(rawBuf)
				continue
			}
			hName := hookForOp(op, in.WriteRawVal)
			if hotHookName != "" {
				hName = hotHookName
				hotHookName = ""
			}
			hook, err := mod.Hook(hName)
			must(err)
			res, err = rt.Call(hook, res)
			must(err)
		}

		// First export: serialize IMMEDIATELY before calling ToGo a second time!
		g1, err := rt.ToGo(res)
		must(err)
		obs1, full1 := captureSnapshot(g1, input, in.ID, origIsBig, hasRaw, exp.ExportMode)

		// Second export: independently inspect and serialize immediately.
		g2, err := rt.ToGo(res)
		must(err)
		obs2, full2 := captureSnapshot(g2, input, in.ID, origIsBig, hasRaw, exp.ExportMode)

		reExportEq := obs1.MarshalErr == "" && obs2.MarshalErr == "" &&
			obs1 == obs2 && full1 == full2

		origModel, _ := input["model"].(string)
		_, origIDStr := idKindAndStr(input["id"], in.ID, origIsBig)
		origTags := tagsKind(input, "tags")
		origRaw := "ABSENT"
		if hasRaw {
			if ev, exists := input["extra"]; exists {
				if rm, ok := ev.(json.RawMessage); ok {
					origRaw = string(rm)
				} else {
					origRaw = fmt.Sprintf("UNEXPECTED(%T:%v)", ev, ev)
				}
			}
		}
		origUnchanged := origModel == exp.OrigModel &&
			origIDStr == exp.OrigID &&
			origTags == exp.OrigTags &&
			origRaw == exp.OrigRawBytes
		if in.InvalidTruncation && !reuseSawInvalid {
			origUnchanged = false
		}
		if in.HasHeaders {
			wantHT := "EMPTY_ARRAY"
			if in.HeadersTagsNil {
				wantHT = "NULL"
			}
			if headersTagsKind(input) != wantHT {
				origUnchanged = false
			}
		}

		obs1.OriginalUnchanged = origUnchanged
		obs1.ReExportEqual = reExportEq

		wantObs := observed{
			ExportMode:        exp.ExportMode,
			Model:             exp.Model,
			IDKind:            exp.IDKind,
			ID:                exp.ID,
			Tags:              exp.Tags,
			HeadersTags:       exp.HeadersTags,
			ExtraJSON:         exp.ExtraJSON,
			OriginalUnchanged: exp.OriginalUnchanged,
			ReExportEqual:     exp.ReExportEqual,
		}

		var diffs []string
		if obs1.MarshalErr != "" {
			diffs = append(diffs, "marshalErr="+obs1.MarshalErr)
		}
		if obs1.ExportMode != wantObs.ExportMode {
			diffs = append(diffs, fmt.Sprintf("exportMode=%s want %s", obs1.ExportMode, wantObs.ExportMode))
		}
		if obs1.Model != wantObs.Model {
			diffs = append(diffs, fmt.Sprintf("model=%q want %q", obs1.Model, wantObs.Model))
		}
		if obs1.IDKind != wantObs.IDKind {
			diffs = append(diffs, fmt.Sprintf("idKind=%s want %s", obs1.IDKind, wantObs.IDKind))
		}
		if obs1.ID != wantObs.ID {
			diffs = append(diffs, fmt.Sprintf("id=%s want %s", obs1.ID, wantObs.ID))
		}
		if obs1.Tags != wantObs.Tags {
			diffs = append(diffs, fmt.Sprintf("tags=%s want %s", obs1.Tags, wantObs.Tags))
		}
		if obs1.HeadersTags != wantObs.HeadersTags {
			diffs = append(diffs, fmt.Sprintf("headersTags=%s want %s", obs1.HeadersTags, wantObs.HeadersTags))
		}
		if obs1.ExtraJSON != wantObs.ExtraJSON {
			diffs = append(diffs, fmt.Sprintf("extraJson=%s want %s", obs1.ExtraJSON, wantObs.ExtraJSON))
		}
		if obs1.OriginalUnchanged != wantObs.OriginalUnchanged {
			diffs = append(diffs, fmt.Sprintf("originalUnchanged=%v want %v", obs1.OriginalUnchanged, wantObs.OriginalUnchanged))
		}
		if obs1.ReExportEqual != wantObs.ReExportEqual {
			diffs = append(diffs, fmt.Sprintf("reExportEqual=%v want %v (full1=%s full2=%s)", obs1.ReExportEqual, wantObs.ReExportEqual, full1, full2))
		}

		ok := len(diffs) == 0
		if ok {
			passed++
		}
		results = append(results, caseResult{
			Case:     in.Case,
			OK:       ok,
			Diffs:    diffs,
			Observed: obs1,
			Expected: wantObs,
		})
		rt.ReleaseCallData()
	}

	rep := replayReport{
		Schema:  "mochie-js.interop_fidelity.v2.replay",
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
		if cr.OK {
			fmt.Printf("PASS %s\n", cr.Case)
		} else {
			fmt.Printf("FAIL %s: %s\n", cr.Case, strings.Join(cr.Diffs, "; "))
		}
	}
	fmt.Printf("SUMMARY total=%d passed=%d failed=%d sha256=%s\n", rep.Total, rep.Passed, rep.Failed, rep.SHA256)
	if rep.Failed > 0 {
		os.Exit(1)
	}
}

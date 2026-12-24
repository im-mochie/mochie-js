//go:build ignore

// Real-target differential replay adapter for mochie-js Priority #1 (A1).
// Runs frozen verification/interop_fidelity/vectors.json through the public
// moejs FromGo -> Call -> ToGo API and verifies exact fidelity against the
// independent Python oracle.
//
// Run from repository root:
//   go run ./verification/interop_fidelity/replay.go
package main

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"reflect"
	"strings"

	"github.com/MoeForge/moejs"
)

type vectorFile struct {
	Schema  string   `json:"schema"`
	Count   int      `json:"count"`
	Vectors []vector `json:"vectors"`
}

type vector struct {
	Input    vectorInput    `json:"input"`
	Expected vectorExpected `json:"expected"`
}

type vectorInput struct {
	Name             string `json:"name"`
	ID               int64  `json:"id"`
	HasRaw           bool   `json:"has_raw"`
	RawText          string `json:"raw_text"`
	RawAfter         string `json:"raw_after"`
	OrigTagsNilSlice bool   `json:"orig_tags_nil_slice"`
	Op               string `json:"op"`
	WriteIDVal       int64  `json:"write_id_val"`
}

type vectorExpected struct {
	ExportMode        string  `json:"export_mode"`
	Model             string  `json:"model"`
	ID                string  `json:"id"`
	Tags              string  `json:"tags"`
	ExtraJSON         *string `json:"extra_json"`
	ReExportIdentical bool    `json:"re_export_identical"`
	OrigMapModel      string  `json:"orig_map_model"`
	OrigMapID         string  `json:"orig_map_id"`
	OrigMapTags       string  `json:"orig_map_tags"`
	JSReadsCopiedRaw  *bool   `json:"js_reads_copied_raw"`
}

const hooksJS = `
export function pass(x) { return x; }
export function read(x) {
  if (x.model !== "chat") throw new Error("unexpected model");
  return x;
}
export function replace_model(x) {
  x.model = "chat-v2";
  return x;
}
export function delete_tags(x) {
  delete x.tags;
  return x;
}
export function set_tags_null(x) {
  x.tags = null;
  return x;
}
export function set_tags_empty(x) {
  x.tags = [];
  return x;
}
export function write_nested_raw(x) {
  x.extra.ok = false;
  return x;
}
export function replace_raw(x) {
  x.extra = { replaced: 1 };
  return x;
}
export function write_id(x) {
  x.id = 99;
  return x;
}
export function read_model_only(x) {
  if (x.model !== "chat") throw new Error("unexpected model");
  return x;
}
export function read_extra_ok(x) {
  return x.extra.ok;
}
`

func tagsKind(m map[string]any) string {
	v, exists := m["tags"]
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

func formatID(v any) string {
	switch n := v.(type) {
	case int64:
		return fmt.Sprintf("%d", n)
	case int:
		return fmt.Sprintf("%d", n)
	case float64:
		return fmt.Sprintf("%.0f", n)
	default:
		return fmt.Sprintf("UNEXPECTED(%T:%v)", v, v)
	}
}

func compactJSON(v any) (string, error) {
	b, err := json.Marshal(v)
	if err != nil {
		return "", err
	}
	return string(b), nil
}

func must(err error) {
	if err != nil {
		panic(err)
	}
}

func main() {
	dir := filepath.Join("verification", "interop_fidelity")
	rawVec, err := os.ReadFile(filepath.Join(dir, "vectors.json"))
	must(err)
	sumBytes, err := os.ReadFile(filepath.Join(dir, "vectors.json.sha256"))
	must(err)
	wantHash := strings.Fields(string(sumBytes))[0]
	gotSum := sha256.Sum256(rawVec)
	if hex.EncodeToString(gotSum[:]) != wantHash {
		fmt.Fprintf(os.Stderr, "SHA256 mismatch for vectors.json: got %s want %s\n", hex.EncodeToString(gotSum[:]), wantHash)
		os.Exit(2)
	}

	var vf vectorFile
	must(json.Unmarshal(rawVec, &vf))

	mod, err := moejs.Compile("hooks.js", hooksJS)
	must(err)
	rt := moejs.NewRuntime(moejs.Options{})
	must(rt.Load(mod))

	failures := 0
	for _, vec := range vf.Vectors {
		in := vec.Input
		var tagsVal []string
		if !in.OrigTagsNilSlice {
			tagsVal = []string{}
		}
		input := map[string]any{
			"model": "chat",
			"id":    in.ID,
			"tags":  tagsVal,
		}
		var rawBuf json.RawMessage
		if in.HasRaw {
			rawBuf = json.RawMessage([]byte(in.RawText))
			input["extra"] = rawBuf
		}
		// Freeze reference values before calling JS.
		origModel := "chat"
		origID := fmt.Sprintf("%d", in.ID)
		origTags := tagsKind(input)

		arg, err := rt.FromGo(input)
		must(err)

		hookName := in.Op
		if in.Op == "reuse_raw_buffer" {
			hookName = "read_model_only"
		}
		hook, err := mod.Hook(hookName)
		must(err)
		res, err := rt.Call(hook, arg)
		must(err)

		var jsSawCopied *bool
		if in.Op == "reuse_raw_buffer" {
			copy(rawBuf, []byte(in.RawAfter))
			readExtra, err := mod.Hook("read_extra_ok")
			must(err)
			// Read from a separate materialized copy? No: read res.extra.ok AFTER host mutated rawBuf!
			// Wait: first test ToGo BEFORE reading res.extra.ok so rawText stays unread!
			g1, err := rt.ToGo(res)
			must(err)
			g2, err := rt.ToGo(res)
			must(err)
			extraOKVal, err := rt.Call(readExtra, res)
			must(err)
			extraOK, err := rt.ToGo(extraOKVal)
			must(err)
			okBool := extraOK == true
			jsSawCopied = &okBool
			// Validate g1 and g2 and jsSawCopied directly.
			if errs := checkExport(vec, g1, g2, input, origModel, origID, origTags, jsSawCopied); len(errs) > 0 {
				failures++
				fmt.Printf("FAIL %s: %s\n", in.Name, strings.Join(errs, "; "))
			} else {
				fmt.Printf("PASS %s\n", in.Name)
			}
			rt.ReleaseCallData()
			continue
		}

		g1, err := rt.ToGo(res)
		must(err)
		g2, err := rt.ToGo(res)
		must(err)
		if errs := checkExport(vec, g1, g2, input, origModel, origID, origTags, jsSawCopied); len(errs) > 0 {
			failures++
			fmt.Printf("FAIL %s: %s\n", in.Name, strings.Join(errs, "; "))
		} else {
			fmt.Printf("PASS %s\n", in.Name)
		}
		rt.ReleaseCallData()
	}

	fmt.Printf("SUMMARY total=%d passed=%d failed=%d sha256=%s\n", len(vf.Vectors), len(vf.Vectors)-failures, failures, wantHash)
	if failures > 0 {
		os.Exit(1)
	}
}

func checkExport(vec vector, g1, g2 any, orig map[string]any, origModel, origID, origTags string, jsSawCopied *bool) []string {
	var errs []string
	exp := vec.Expected
	m1, ok := g1.(map[string]any)
	if !ok {
		return []string{fmt.Sprintf("export1 type=%T want map[string]any", g1)}
	}
	m2, ok := g2.(map[string]any)
	if !ok {
		return []string{fmt.Sprintf("export2 type=%T want map[string]any", g2)}
	}
	samePointer := reflect.ValueOf(m1).Pointer() == reflect.ValueOf(orig).Pointer()
	if exp.ExportMode == "RETURN_ORIG_GO" && !samePointer {
		errs = append(errs, "mode=SNAPSHOT want RETURN_ORIG_GO")
	}
	if exp.ExportMode != "RETURN_ORIG_GO" && samePointer {
		errs = append(errs, fmt.Sprintf("mode=RETURN_ORIG_GO want %s", exp.ExportMode))
	}
	if gotModel, _ := m1["model"].(string); gotModel != exp.Model {
		errs = append(errs, fmt.Sprintf("model=%q want %q", gotModel, exp.Model))
	}
	if gotID := formatID(m1["id"]); gotID != exp.ID {
		errs = append(errs, fmt.Sprintf("id=%s want %s", gotID, exp.ID))
	}
	if gotTags := tagsKind(m1); gotTags != exp.Tags {
		errs = append(errs, fmt.Sprintf("tags=%s want %s", gotTags, exp.Tags))
	}
	if exp.ExtraJSON != nil {
		gotExtra, err := compactJSON(m1["extra"])
		if err != nil {
			errs = append(errs, fmt.Sprintf("extra marshal err: %v", err))
		} else if gotExtra != *exp.ExtraJSON {
			errs = append(errs, fmt.Sprintf("extra=%s want %s", gotExtra, *exp.ExtraJSON))
		}
	} else if _, exists := m1["extra"]; exists {
		errs = append(errs, "extra unexpectedly present")
	}
	if exp.ReExportIdentical {
		j1, _ := json.Marshal(m1)
		j2, _ := json.Marshal(m2)
		if string(j1) != string(j2) || tagsKind(m1) != tagsKind(m2) {
			errs = append(errs, fmt.Sprintf("re-export mismatch: %s vs %s", j1, j2))
		}
	}
	if orig["model"] != origModel || formatID(orig["id"]) != origID || tagsKind(orig) != origTags {
		errs = append(errs, "original Go map mutated")
	}
	if exp.JSReadsCopiedRaw != nil {
		if jsSawCopied == nil || *jsSawCopied != *exp.JSReadsCopiedRaw {
			errs = append(errs, fmt.Sprintf("jsSawCopied=%v want %v", jsSawCopied, *exp.JSReadsCopiedRaw))
		}
	}
	return errs
}

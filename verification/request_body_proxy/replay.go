//go:build ignore

// Real-target differential replay adapter for mochie-js Round-2 F1 (request_body_proxy).
// Replays all 96 frozen vectors in verification/request_body_proxy/vectors.json
// through the real moejs + eventloop + webapi Request / ReadableStream runtime.
package main

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"flag"
	"fmt"
	"os"
	"path/filepath"
	"strings"

	"github.com/MoeForge/moejs"
	"github.com/MoeForge/moejs/eventloop"
	"github.com/MoeForge/moejs/webapi"
)

type proxySpec struct {
	Case          string `json:"case"`
	Kind          string `json:"kind"`
	SrcState      int    `json:"srcState"`
	HasBuf        int    `json:"hasBuf"`
	ReadCalled    int    `json:"readCalled"`
	CancelReq     int    `json:"cancelReq"`
	CancelRejects int    `json:"cancelRejects"`
	SrcHasSrc     int    `json:"srcHasSrc"`
	ProxyBytesIn  int    `json:"proxyBytesIn"`
}

type proxyExpected struct {
	ProxyState      int `json:"proxyState"`
	SrcLocked       int `json:"srcLocked"`
	Delivered       int `json:"delivered"`
	ErrorPreserved  int `json:"errorPreserved"`
	CancelForwarded int `json:"cancelForwarded"`
	HasSrc          int `json:"hasSrc"`
	BytesOut        int `json:"bytesOut"`
}

type requestSpec struct {
	Case              string `json:"case"`
	Kind              string `json:"kind"`
	InputIsReq        int    `json:"inputIsReq"`
	InputBodyKind     int    `json:"inputBodyKind"`
	InputMode         int    `json:"inputMode"`
	InputKeepalive    int    `json:"inputKeepalive"`
	HasInit           int    `json:"hasInit"`
	InitMethod        int    `json:"initMethod"`
	InitMode          int    `json:"initMode"`
	InitKeepalive     int    `json:"initKeepalive"`
	InitDuplexPresent int    `json:"initDuplexPresent"`
	InitBody          int    `json:"initBody"`
}

type requestExpected struct {
	Outcome     string `json:"outcome"`
	OldBodyUsed bool   `json:"oldBodyUsed"`
	DuplexReads int    `json:"duplexReads"`
}

type caseResult struct {
	Case     string         `json:"case"`
	Kind     string         `json:"kind"`
	OK       bool           `json:"ok"`
	Diffs    []string       `json:"diffs,omitempty"`
	Observed map[string]any `json:"observed"`
	Expected map[string]any `json:"expected"`
}

type replayReport struct {
	Schema  string       `json:"schema"`
	SHA256  string       `json:"sha256"`
	Total   int          `json:"total"`
	Passed  int          `json:"passed"`
	Failed  int          `json:"failed"`
	Results []caseResult `json:"results"`
}

const replayJS = `
async function runProxyCase(spec) {
  let ctrl;
  let cancelCount = 0;
  const s = new ReadableStream({
    type: spec.srcHasSrc ? "bytes" : undefined,
    start(c) { ctrl = c; },
    cancel() {
      cancelCount++;
      if (spec.cancelRejects === 1) {
        return Promise.reject("cancel boom");
      }
    }
  });
  if (spec.hasBuf === 1) {
    ctrl.enqueue(new Uint8Array([65, 66]));
  }
  const preTerminal = spec.case.startsWith("pre_") || spec.case === "cancel_closed_ok" || spec.case === "cancel_errored_reject";
  if (preTerminal) {
    if (spec.srcState === 1) {
      ctrl.close();
    } else if (spec.srcState === 2) {
      ctrl.error("source failed");
    }
  }
  const req1 = new Request("https://example.org/submit", { method: "POST", body: s, duplex: "half" });
  const req2 = new Request(req1);
  const p = req2.body;
  if (!preTerminal) {
    if (spec.srcState === 1) {
      ctrl.close();
    } else if (spec.srcState === 2) {
      ctrl.error("source failed");
    }
  }

  let bytesOut = 0;
  try {
    const byobReader = p.getReader({ mode: "byob" });
    byobReader.releaseLock();
    bytesOut = 1;
  } catch (_) {
    bytesOut = 0;
  }

  let proxyState = 0;
  let delivered = 0;
  let errMsg = "";
  let firstCancelCount = 0;
  let cancelForwarded = 0;

  if (spec.cancelReq >= 1) {
    let cancelRejected = false;
    await p.cancel("why").catch(e => {
      cancelRejected = true;
      errMsg = String(e);
    });
    firstCancelCount = cancelCount;
    if (spec.cancelReq === 1) {
      cancelForwarded = firstCancelCount > 0 ? 1 : 0;
    } else {
      await p.cancel("dup").catch(e => {
        cancelRejected = true;
        if (!errMsg) errMsg = String(e);
      });
      cancelForwarded = (cancelCount - firstCancelCount) > 0 ? 1 : 0;
      if (spec.srcState === 0 && firstCancelCount !== 1) {
        throw new Error("expected first cancel to forward once, got " + firstCancelCount);
      }
    }
    const r = p.getReader();
    r.closed.then(
      () => { if (proxyState === 0) proxyState = cancelRejected ? 2 : 1; },
      e => { proxyState = 2; if (!errMsg) errMsg = String(e); }
    );
    await new Promise(resolve => setImmediate(resolve));
    if (cancelRejected) {
      proxyState = 2;
    }
  } else {
    const r = p.getReader();
    r.closed.then(() => { proxyState = 1; }, e => { proxyState = 2; errMsg = String(e); });
    if (spec.readCalled === 1) {
      try {
        const res = await r.read();
        if (!res.done && res.value && res.value.length === 2 && res.value[0] === 65 && res.value[1] === 66) {
          delivered = 1;
        }
      } catch (e) {
        proxyState = 2;
        errMsg = String(e);
      }
    }
    await new Promise(resolve => setImmediate(resolve));
  }

  const errorPreserved = (proxyState === 2 && (errMsg.includes("cancel boom") || errMsg.includes("source failed"))) ? 1 : 0;
  return {
    proxyState,
    srcLocked: s.locked ? 1 : 0,
    delivered,
    errorPreserved,
    cancelForwarded,
    hasSrc: spec.srcHasSrc,
    bytesOut,
  };
}

async function runRequestCase(spec) {
  const url = "https://example.org/submit";
  const inModeNames = ["cors", "no-cors", "same-origin"];
  const initMethodNames = [undefined, "GET", "HEAD", "PUT", "POST"];
  const initModeNames = [undefined, "cors", "no-cors", "same-origin"];
  const initKaVals = [undefined, false, true];

  let inputArg = url;
  if (spec.inputIsReq === 1) {
    const mode = inModeNames[spec.inputMode];
    const keepalive = spec.inputKeepalive === 1;
    if (spec.inputBodyKind === 0) {
      inputArg = new Request(url, { method: "GET", mode, keepalive });
    } else if (spec.inputBodyKind === 1) {
      inputArg = new Request(url, { method: "POST", body: "abc", mode, keepalive });
    } else if (spec.inputBodyKind === 2) {
      inputArg = new Request(url, { method: "POST", body: "abc", mode, keepalive });
      void inputArg.body;
    } else if (spec.inputBodyKind === 3) {
      const s = new ReadableStream({ start(c) { c.enqueue(new Uint8Array([65, 66])); c.close(); } });
      inputArg = new Request(url, { method: "POST", body: s, duplex: "half", mode, keepalive });
    } else if (spec.inputBodyKind === 4) {
      inputArg = new Request(url, { method: "POST", body: "abc", mode, keepalive });
      await inputArg.text();
    } else if (spec.inputBodyKind === 5) {
      const s = new ReadableStream({ start(c) { c.enqueue(new Uint8Array([65, 66])); c.close(); } });
      inputArg = new Request(url, { method: "POST", body: s, duplex: "half", mode, keepalive });
      await inputArg.text();
    }
  }

  let duplexReads = 0;
  let initArg = undefined;
  if (spec.hasInit === 1) {
    initArg = {};
    if (spec.initMethod !== 0) initArg.method = initMethodNames[spec.initMethod];
    if (spec.initMode !== 0) initArg.mode = initModeNames[spec.initMode];
    if (spec.initKeepalive !== 0) initArg.keepalive = initKaVals[spec.initKeepalive];
    Object.defineProperty(initArg, "duplex", {
      enumerable: true,
      configurable: true,
      get() {
        duplexReads++;
        if (spec.initDuplexPresent === 1) return "half";
        if (spec.initDuplexPresent === 2) return "full";
        return undefined;
      }
    });
    if (spec.initBody === 1) initArg.body = null;
    else if (spec.initBody === 2) initArg.body = "";
    else if (spec.initBody === 3) initArg.body = "new";
    else if (spec.initBody === 4) initArg.body = new ReadableStream();
  }

  let outcome = "ok";
  try {
    if (spec.hasInit === 1) {
      new Request(inputArg, initArg);
    } else {
      new Request(inputArg);
    }
  } catch (e) {
    outcome = e.name || String(e);
  }
  return {
    outcome,
    oldBodyUsed: spec.inputIsReq === 1 ? Boolean(inputArg.bodyUsed) : false,
    duplexReads,
  };
}

globalThis.runAllVectors = async function(rawJSON) {
  const rows = JSON.parse(rawJSON);
  const out = [];
  for (const [inp] of rows) {
    if (inp.kind === "proxy") {
      out.push(await runProxyCase(inp));
    } else if (inp.kind === "request") {
      out.push(await runRequestCase(inp));
    } else {
      throw new Error("unknown kind: " + inp.kind);
    }
  }
  return JSON.stringify(out);
};
`

func runAll(rawVectors []byte) ([]json.RawMessage, error) {
	rt := moejs.NewRuntime(moejs.Options{})
	loop, err := eventloop.New(rt, eventloop.Options{})
	if err != nil {
		return nil, err
	}
	api, err := webapi.Install(loop, webapi.Options{})
	if err != nil {
		return nil, err
	}
	defer api.Close()

	var observedJSON string
	var scriptErr string
	if err := rt.SetGlobal("recordResult", moejs.NativeFunc(func(_ *moejs.Realm, _ moejs.Value, args []moejs.Value) (moejs.Value, error) {
		observedJSON = moejs.Arg(args, 0).String()
		return moejs.Undefined(), nil
	})); err != nil {
		return nil, err
	}
	if err := rt.SetGlobal("recordError", moejs.NativeFunc(func(_ *moejs.Realm, _ moejs.Value, args []moejs.Value) (moejs.Value, error) {
		scriptErr = moejs.Arg(args, 0).String()
		return moejs.Undefined(), nil
	})); err != nil {
		return nil, err
	}
	if err := rt.SetGlobal("vectorsPayload", string(rawVectors)); err != nil {
		return nil, err
	}

	s, err := moejs.CompileScript("replay.js", replayJS+"\nglobalThis.runAllVectors(globalThis.vectorsPayload).then(recordResult, e => recordError(String(e)));")
	if err != nil {
		return nil, err
	}
	if err := loop.Run(func(rt *moejs.Runtime) error {
		_, rerr := rt.RunScript(s)
		return rerr
	}); err != nil {
		return nil, err
	}
	if scriptErr != "" {
		return nil, fmt.Errorf("replay script error: %s", scriptErr)
	}
	var out []json.RawMessage
	if err := json.Unmarshal([]byte(observedJSON), &out); err != nil {
		return nil, fmt.Errorf("decode replay output: %w (raw=%q)", err, observedJSON)
	}
	return out, nil
}

func compareProxy(exp proxyExpected, obs proxyExpected) []string {
	var diffs []string
	if obs.ProxyState != exp.ProxyState {
		diffs = append(diffs, fmt.Sprintf("proxyState: got %d want %d", obs.ProxyState, exp.ProxyState))
	}
	if obs.SrcLocked != exp.SrcLocked {
		diffs = append(diffs, fmt.Sprintf("srcLocked: got %d want %d", obs.SrcLocked, exp.SrcLocked))
	}
	if obs.Delivered != exp.Delivered {
		diffs = append(diffs, fmt.Sprintf("delivered: got %d want %d", obs.Delivered, exp.Delivered))
	}
	if obs.ErrorPreserved != exp.ErrorPreserved {
		diffs = append(diffs, fmt.Sprintf("errorPreserved: got %d want %d", obs.ErrorPreserved, exp.ErrorPreserved))
	}
	if obs.CancelForwarded != exp.CancelForwarded {
		diffs = append(diffs, fmt.Sprintf("cancelForwarded: got %d want %d", obs.CancelForwarded, exp.CancelForwarded))
	}
	if obs.HasSrc != exp.HasSrc {
		diffs = append(diffs, fmt.Sprintf("hasSrc: got %d want %d", obs.HasSrc, exp.HasSrc))
	}
	if obs.BytesOut != exp.BytesOut {
		diffs = append(diffs, fmt.Sprintf("bytesOut: got %d want %d", obs.BytesOut, exp.BytesOut))
	}
	return diffs
}

func compareRequest(exp requestExpected, obs requestExpected) []string {
	var diffs []string
	if obs.Outcome != exp.Outcome {
		diffs = append(diffs, fmt.Sprintf("outcome: got %q want %q", obs.Outcome, exp.Outcome))
	}
	if obs.OldBodyUsed != exp.OldBodyUsed {
		diffs = append(diffs, fmt.Sprintf("oldBodyUsed: got %v want %v", obs.OldBodyUsed, exp.OldBodyUsed))
	}
	if obs.DuplexReads != exp.DuplexReads {
		diffs = append(diffs, fmt.Sprintf("duplexReads: got %d want %d", obs.DuplexReads, exp.DuplexReads))
	}
	return diffs
}

func toMap(v any) map[string]any {
	b, _ := json.Marshal(v)
	var m map[string]any
	_ = json.Unmarshal(b, &m)
	return m
}

func main() {
	vecPath := flag.String("vectors", filepath.Join("verification", "request_body_proxy", "vectors.json"), "path to vectors.json")
	shaPath := flag.String("sha256", filepath.Join("verification", "request_body_proxy", "vectors.json.sha256"), "path to vectors.json.sha256")
	flag.Parse()

	rawVec, err := os.ReadFile(*vecPath)
	if err != nil {
		fmt.Fprintf(os.Stderr, "read vectors: %v\n", err)
		os.Exit(2)
	}
	sumBytes := sha256.Sum256(rawVec)
	gotSHA := hex.EncodeToString(sumBytes[:])
	wantSHARaw, err := os.ReadFile(*shaPath)
	if err != nil {
		fmt.Fprintf(os.Stderr, "read sha256: %v\n", err)
		os.Exit(2)
	}
	wantSHA := strings.Fields(string(wantSHARaw))[0]
	if gotSHA != wantSHA {
		fmt.Fprintf(os.Stderr, "vectors sha256 mismatch: got %s want %s\n", gotSHA, wantSHA)
		os.Exit(2)
	}

	var rows [][]json.RawMessage
	if err := json.Unmarshal(rawVec, &rows); err != nil {
		fmt.Fprintf(os.Stderr, "parse vectors: %v\n", err)
		os.Exit(2)
	}
	observedRows, err := runAll(rawVec)
	if err != nil {
		fmt.Fprintf(os.Stderr, "run replay: %v\n", err)
		os.Exit(2)
	}
	if len(observedRows) != len(rows) {
		fmt.Fprintf(os.Stderr, "result count mismatch: got %d want %d\n", len(observedRows), len(rows))
		os.Exit(2)
	}

	rep := replayReport{
		Schema: "mochie-js.request_body_proxy.v1.replay",
		SHA256: gotSHA,
		Total:  len(rows),
	}
	for i, row := range rows {
		if len(row) != 2 {
			fmt.Fprintf(os.Stderr, "row %d malformed\n", i)
			os.Exit(2)
		}
		var header struct {
			Case string `json:"case"`
			Kind string `json:"kind"`
		}
		if err := json.Unmarshal(row[0], &header); err != nil {
			fmt.Fprintf(os.Stderr, "row %d header: %v\n", i, err)
			os.Exit(2)
		}
		var diffs []string
		var obsMap, expMap map[string]any
		switch header.Kind {
		case "proxy":
			var exp, obs proxyExpected
			if err := json.Unmarshal(row[1], &exp); err != nil {
				fmt.Fprintf(os.Stderr, "row %d expected: %v\n", i, err)
				os.Exit(2)
			}
			if err := json.Unmarshal(observedRows[i], &obs); err != nil {
				fmt.Fprintf(os.Stderr, "row %d observed: %v\n", i, err)
				os.Exit(2)
			}
			diffs = compareProxy(exp, obs)
			obsMap = toMap(obs)
			expMap = toMap(exp)
		case "request":
			var exp, obs requestExpected
			if err := json.Unmarshal(row[1], &exp); err != nil {
				fmt.Fprintf(os.Stderr, "row %d expected: %v\n", i, err)
				os.Exit(2)
			}
			if err := json.Unmarshal(observedRows[i], &obs); err != nil {
				fmt.Fprintf(os.Stderr, "row %d observed: %v\n", i, err)
				os.Exit(2)
			}
			diffs = compareRequest(exp, obs)
			obsMap = toMap(obs)
			expMap = toMap(exp)
		default:
			fmt.Fprintf(os.Stderr, "row %d unknown kind %q\n", i, header.Kind)
			os.Exit(2)
		}
		ok := len(diffs) == 0
		if ok {
			rep.Passed++
		} else {
			rep.Failed++
		}
		rep.Results = append(rep.Results, caseResult{
			Case:     header.Case,
			Kind:     header.Kind,
			OK:       ok,
			Diffs:    diffs,
			Observed: obsMap,
			Expected: expMap,
		})
	}
	enc := json.NewEncoder(os.Stdout)
	enc.SetIndent("", "  ")
	_ = enc.Encode(rep)
	if rep.Failed > 0 {
		os.Exit(1)
	}
}

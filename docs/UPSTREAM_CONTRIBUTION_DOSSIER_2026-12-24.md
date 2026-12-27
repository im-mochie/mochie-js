# Upstream Contribution Dossier — `MoeForge/moejs`

- **Date:** 2026-12-24
- **Task:** `#3049` (`mochie-js`)
- **Upstream `main`:** `ec0de6b` (`v0.2.0-alpha.6`, 2026-12-22 — *0 upstream commits ahead of fork base*)
- **Local `main`:** `6ea50379d2990858b7fd57d608a8c23e4ef5f76e` (18 commits, 99 files, `+11,432 / -176`)
- **Open upstream PRs checked (2026-12-24):** `#26`–`#30` (zero overlap with any candidate below)
- **Open upstream issues checked (2026-12-24):** `#39` (`FinalizationRegistry`), `#40` (prebuilt binaries) — zero overlap
- **Gate status:** Read-only dossier only. **Zero GitHub PRs opened, zero `git push`.**

> **Verification snapshot on `6ea50379` (Apple M2 Ultra, `go1.27.4 darwin/arm64`, Node `v24.18.0`):**
> `probes/check.py` **37/37 PASS** (default & `-tags=moejs_jit`), `probes/twice.go` **9/9 PASS**, Rattle/AnTT formal proofs + frozen vector replays + source mutants passing across `interop_fidelity/v2` (`61/61`, `14/14` mutants), `request_body_proxy` (`96` vectors, `10/10` mutants), and `host_budgets` (`140` vectors, `10/10` mutants).

---

## 1. Executive Summary — Ranked Upstream PR Candidates

Ordered strictly by **maintainer acceptance likelihood × standalone value × minimal blast radius** (per `CONTRIBUTING.md`: *"Keep a pull request to one change, with tests"*):

| Rank | PR Candidate | Type | Public API Change? | Prod Code Delta (est.) | Acceptance Odds | Core Spec / Bug Class |
| ---: | --- | --- | --- | ---: | --- | --- |
| **1** | **`fix(engine): preserve -0 sign in jsonNumberValue`** | Bug fix | No | 3 LOC (`engine/hostconv.go`) | **Very High** | ECMA-262 `Number` / `Object.is(-0, -0)` parity for `json.Number` |
| **2** | **`fix(engine): use pinned UCD Cased / Case_Ignorable for Final_Sigma`** | Bug fix | No | ~23 LOC (`engine/builtin_string.go`, `internal/regexpsyntax/unicode.go`) | **Very High** | ECMA-262 `String.prototype.toLowerCase` SpecialCasing `Final_Sigma` |
| **3** | **`fix(node): align Buffer/Uint8Array utf16le/ucs2 search on 2-byte boundaries`** | Bug fix | No | ~37 LOC (`node/buffer.go`) | **Very High** | Node.js v24.18.0 `Buffer.prototype.{indexOf,lastIndexOf,includes}` |
| **4** | **`fix(node): match Darwin EPERM/ENOTSUP on dir unlink & copyFile (Plan 9 safe)`** | Bug fix | No | ~9 LOC (`node/fs_ops.go`, `node/fsys.go`, `node/errno_*.go`) | **High** | Node.js v24.18.0 Darwin `fs.unlink`/`fs.copyFile` errno parity |
| **5** | **`fix(webapi): transfer byte-stream chunk ArrayBuffers on enqueue`** | Bug fix | Small helper (`Realm.TransferView`) | ~75 LOC (`engine/builtin_arraybuffer.go`, `webapi/readable.go`) | **High** | WHATWG Streams `ReadableByteStreamControllerEnqueue` transfer step |
| **6** | **`fix(webapi): proxy Request stream closure/unlock & validate duplex/mode/keepalive`** | Bug fix | No | ~75 LOC (`webapi/body.go`) | **High** | WHATWG Fetch `new Request` + Streams proxy-stream & 48-case matrix |
| **7** | **`feat: add MaxOutputBytes, MaxToGoNodes, ErrOutputLimit & ResetAfterCancel`** | Feature + DoS hardening | Yes (`Options`, `ErrOutputLimit`, `Runtime.ResetAfterCancel`) | ~520 LOC (`moejs.go`, `runtime.go`, `engine/{realm,builtin_json,string_json,stringify_host,proxy,hostconv}.go`) | **Medium–High** | Host DoS safety (pre-alloc byte cap, key bytes, uniform node count) |
| **8** | **`fix(engine): preserve read-only Go map/slice/RawMessage identity across writes & JIT`** | Correctness + JIT | No (behavior tightening) | ~500 LOC (`engine/{hostlazy,hostraw,object,object_unsafe,array,builtin_array,interp_*,jit_*,sloppy}.go`) | **Medium** *(needs `plugin_ab.sh`)* | Zero-copy Go↔JS fidelity (`int64`, `nil` slice, verbatim `RawMessage`, `jcNatPlainArray`) |

*Note on PR #7 & #8 coupling:* Keep PR #1 (`-0`) completely separate from PR #7's `engine/hostconv.go` budget walk. Submit PR #7 **before** PR #8 or rebase PR #8 cleanly so each diff stays single-topic and easy to review.

---

## 2. Detailed Evidence Per PR Candidate

### PR 1 — Preserve `-0` Sign When Converting `json.Number` (`-0`, `-0.0`, `-0e0`)
- **Files (cherry-pick cleanly):** `engine/hostconv.go` (`jsonNumberValue`, `+3` lines), `tests/lang_compat_test.go` (`TestJSONNumberNegativeZeroParity` subset).
- **Root cause on `ec0de6b`:** `strconv.ParseInt("-0", 10, 64)` returns `i = 0, err = nil`, so `jsonNumberValue` returns `Int64Value(0)` (`+0`), losing the negative sign bit that `ParseJSONString("-0")` preserves.
- **Reproducer (fails on `ec0de6b`, passes on `6ea50379`):**
  ```go
  d := json.NewDecoder(strings.NewReader("-0"))
  d.UseNumber()
  var x any
  _ = d.Decode(&x)
  v, _ := rt.FromGo(x)
  // Object.is(v, -0): ec0de6b => false, 6ea50379 => true (also "-0.0", "-0e0")
  ```
- **Spec:** ECMA-262 §25.5.1 `JSON.parse` / IEEE-754 signed zero + `Object.is`.
- **Check:** `gofmt -l . && go vet ./... && GOWORK=off go test -race -count=1 ./tests -run TestJSONNumberNegativeZeroParity`
- **Maintainer notes:** Zero hot-path cost; only executes when `i == 0` in `jsonNumberValue`.

---

### PR 2 — Exact UCD `Cased` / `Case_Ignorable` for `Final_Sigma`
- **Files:** `internal/regexpsyntax/unicode.go` (`+4` lines exporting `BinaryPropertySet`), `engine/builtin_string.go` (`+19 / -9` lines reusing `sync.OnceValue` sets), `tests/lang_compat_test.go` (`TestFinalSigmaBMPScan`).
- **Root cause on `ec0de6b`:** `engine/builtin_string.go` approximated `isCased` via `unicode.IsUpper||IsLower||IsTitle` and hand-coded `isCaseIgnorable`, drifting from ECMA-262's pinned Unicode property tables already compiled into `internal/regexpsyntax`.
- **Reproducer (fails on `ec0de6b`, passes on `6ea50379`):**
  Full BMP scan (`0x0000..0xFFFF`) checking every `\p{Case_Ignorable}` and `\p{Cased}` code point against `("ΑΣ" + x + "Α").toLowerCase()[1] === "σ"` and `(x + "Σ").toLowerCase().endsWith("ς")`. `6ea50379` outputs exact `[0,[],0,[]]`.
- **Spec:** ECMA-262 §22.1.3.28 (`String.prototype.toLowerCase`) & Unicode SpecialCasing `Final_Sigma` (Table 67 `Cased` / `Case_Ignorable`).
- **Check:** `GOWORK=off go test -race -count=1 ./tests -run TestFinalSigmaBMPScan && GOWORK=off go test -count=1 ./engine -run TestString`
- **Maintainer notes:** Check `CONTRIBUTING.md`: run `bench/test262` string subset + `plugin_ab.sh` if maintainer asks (negligible cold init via `sync.OnceValue`; zero extra Unicode tables added).

---

### PR 3 — Node `Buffer` / `Uint8Array` UTF-16LE & UCS-2 Search Alignment
- **Files:** `node/buffer.go` (`+37 / -6`), `node/buffer_utf16_test.go` (`+213`).
- **Root cause on `ec0de6b`:** `bufferIndexOf` only parsed `encoding` when `val.IsString()`, ignoring `"utf16le"`/`"ucs2"` for `Buffer`/`Uint8Array` needles, and used unaligned byte search (`bytes.Index` / `bytes.LastIndex`), producing cross-code-unit false hits.
- **Reproducer (`probes/buffer-encoding.js`, compared directly vs. Node `v24.18.0`):**
  ```js
  const hay = Buffer.from("A一", "utf16le"); // [0x41, 0x00, 0x00, 0x4e]
  const n = Buffer.from([0, 0]);
  [hay.indexOf(n, 0, "utf16le"), hay.lastIndexOf(n, undefined, "utf16le"), hay.includes(n, 0, "utf16le")]
  // Node v24.18.0 & 6ea50379: [-1, -1, false]  (unencoded raw bytes: [1, 1, true])
  // Uint8Array([0, 0]) + "utf16le" and Buffer([0, 0]) + "ucs2": [-1, -1, false]
  // Aligned [0, 78] + "utf16le": [2, 2, true]
  ```
- **Spec:** Node.js `Buffer.prototype.indexOf` / `lastIndexOf` / `includes` (verified case-by-case against Node `v24.18.0`).
- **Check:** `GOWORK=off go test -race -count=1 ./node -run TestBufferUTF16`
- **Maintainer notes:** Also verify raw-byte (omitted encoding) regression stays `[1, 1, true]`, and double-check odd offsets/lengths in `node/buffer_utf16_test.go`.

---

### PR 4 — Darwin `node:fs` `unlink`/`copyFile` Errno Parity (Plan 9 Safe)
- **Files:** `node/errno_sys.go` (`+1`), `node/errno_plan9.go` (`+2 / -1`), `node/fs_ops.go` (`+4 / -2`), `node/fsys.go` (`+3`), `node/fs_diff_test.go` (`+278 / -3`).
- **Root cause on `ec0de6b`:** On macOS (`darwin`), `unlink` on a directory returned `EISDIR` instead of `EPERM`, and `copyFile` with a directory source returned `EISDIR` instead of `ENOTSUP`. Also introduces `eNOTSUP` in `errno_sys.go` / `errno_plan9.go` so `GOOS=plan9` builds cleanly (avoiding bare `syscall.ENOTSUP`, which Plan 9 lacks).
- **Evidence:** Direct differential match against Node `v24.18.0` on macOS (`darwin/arm64`) plus Plan 9 compile check (`GOOS=plan9 go build ./node`).
- **Spec:** Node.js v24.18.0 Darwin `libuv` errno semantics (`unlink(2)` -> `EPERM`, `copyfile(3)` -> `ENOTSUP`).
- **Check:** `GOWORK=off go test -count=1 ./node -run TestNodeDiff && GOOS=plan9 GOWORK=off go build ./node`
- **Maintainer notes:** Trim any macOS-local symlink fixture assumptions in `node/fs_diff_test.go` if upstream CI runs Linux-only; keep glob symlink containment policy strictly documented as intentional sandbox behavior.

---

### PR 5 — Web Streams Byte-Stream `ArrayBuffer` Transfer on Enqueue
- **Files:** `engine/builtin_arraybuffer.go` (`+55`, `Realm.TransferView`), `webapi/readable.go` (`+24 / -2`, `transferByteChunk`), `engine/host_arraybuffer_test.go` (`+46`), plus the byte-stream subset of `webapi/streams_fetch_regression_test.go`.
- **Root cause on `ec0de6b`:** `ReadableByteStreamController.enqueue(view)` only checked `viewBytes(v)` without detaching/transferring the backing `ArrayBuffer`. Mutating the producer's view after enqueue corrupted the queued chunk read by the consumer (`XB` instead of `AB`).
- **Reproducer (fails on `ec0de6b`, passes on `6ea50379`):**
  ```js
  const src = new Uint8Array([65, 66]); // "AB"
  const rs = new ReadableStream({ type: "bytes", start(c) { c.enqueue(src); src[0] = 88; c.close(); } });
  const { value } = await rs.getReader().read();
  // ec0de6b: [88, 66] ("XB"); 6ea50379: [65, 66] ("AB") and src.byteLength === 0
  ```
  Also covers `Uint16Array`, `Float32Array`, `DataView`, non-zero `byteOffset`, zero-length `TypeError`, `SharedArrayBuffer` refusal, detached/OOB views, and `externallyAccounted` buffers (copying before detach) + `detachKey` refusal.
- **Spec:** WHATWG Streams Standard — `ReadableByteStreamControllerEnqueue` (Transfer step).
- **Check:** `GOWORK=off go test -race -count=1 ./engine -run TestTransferView && GOWORK=off go test -race -count=1 ./webapi -run TestByteStream`
- **Maintainer notes:** Cleanly respects upstream's PR `#22` (`detachKey` & `externallyAccounted`)!

---

### PR 6 — Fetch `new Request` Proxy-Stream Closure, Lock Release & `duplex`/`mode`/`keepalive` Matrix
- **Files:** `webapi/body.go` (`+68 / -8`, `transferBody` + upfront validation), `webapi/streams_fetch_regression_test.go` (Request/duplex/48-matrix subset).
- **Root cause on `ec0de6b`:**
  1. `new Request(oldReq)` marked `oldReq.body = {used: true}` without locking/disturbing an exposed `ReadableStream`, letting saved references steal the new request's body.
  2. Pulling without an identity-transform pipe left `newReq.body.getReader().closed` hanging pending forever and left `oldReq.body` locked on empty close/error.
  3. Missing validation for `cache: "only-if-cached"` with `mode !== "same-origin"`, missing `init.duplex` on stream replacement, `mode: "no-cors"` with stream body, `keepalive: true` with stream body, and GET/HEAD with inherited body.
- **Reproducer (fails on `ec0de6b`, passes on `6ea50379`):**
  - Empty stream `a`: `new Request(a)` -> listen to `newReq.body.getReader().closed` (without calling `read()`), call `ctrl.close()` or `ctrl.error(err)` -> resolves/rejects cleanly next microtask and unlocks `a`.
  - `new Request(oldWithDuplex, { body: newStream })` without `init.duplex` -> throws `TypeError`, leaving `oldWithDuplex.bodyUsed === false`.
  - 48-case `(3 source states × 4 methods × 4 body args)` matrix passes; `cancel()` forwards once to source stream and propagates rejections.
- **Spec:** WHATWG Fetch (`new Request` constructor, BodyInit extract) & Streams (`create a proxy`, `pipeTo`).
- **Check:** `GOWORK=off go test -race -count=1 ./webapi -run TestRequestBody`
- **Maintainer notes:** Zero new public APIs; reuses existing internal `e.newTransform` and `e.pipe`.

---

### PR 7 — Host Output Byte / Node Budgets, `ErrOutputLimit` & `ResetAfterCancel`
- **Files:** `moejs.go` (`+4`), `runtime.go` (`+32 / -3`), `engine/realm.go` (`+46`), `engine/builtin_json.go` (`+28`), `engine/string_json.go` (`+17 / -2`), `engine/stringify_host.go` (`+6`), `engine/proxy.go` (`+5 / -1`), `engine/hostconv.go` (budget walk only — exclude `-0` PR 1 lines), `tests/host_budget_test.go` (`+623`).
- **Root cause / gap on `ec0de6b`:** No pre-allocation byte cap on `AppendJSON` / `ToGo`, no node-count cap on `ToGo` (allowing quadratic/cyclic DoS amplification), no `undefined`→`null` fallback byte charge (writing `"p:null"` at `MaxOutputBytes=3`), inconsistent node counts between Go `[[],[]]`, `map[string]string`, `map[string]any`, reflection structs, unexported embedded structs, and JS-shared host nodes (`[x, x]`), and no documented `ResetAfterCancel()` helper.
- **Key hard guarantees (verified in `6ea50379`):**
  - `MaxOutputBytes=3` with `undefined` returns `"p:"` + `ErrOutputLimit` (not `"p:null"`).
  - `MaxToGoNodes=1` rejects `[[],[]]` (3 nodes: root + 2 empty arrays) across both Go and JS paths.
  - `{"a":"b"}` consistently counts 2 nodes across dynamic map, string map, named map, and JS object.
  - Pre-checks output bytes before flattening/decoding strings (`quote`, `quoteLazy`, `quoteRope`, `quoteGo`, `proxyToGo` key bytes).
  - Unexported anonymous embedded structs' promoted fields are charged (preventing hidden payload bypass).
  - Zero limits (`0`) preserve exact existing behavior.
- **Check:** `GOWORK=off go test -race -count=1 ./tests -run TestHostBudgets`
- **Maintainer notes:** Per `CONTRIBUTING.md`, include a `docs/guide.md` update describing `MaxOutputBytes`, `MaxToGoNodes`, `ErrOutputLimit`, and that `ResetAfterCancel()` preserves module-level globals (distinct from a fresh `Runtime`), plus clarify `ToGo` bytes are an estimate while `AppendJSON` counts exact UTF-8 output bytes. Include `plugin_ab.sh` numbers showing zero regression when limits are `0`.

---

### PR 8 — Read-Only Go↔JS Interop Fidelity (`int64`, `nil` Slices, Verbatim `RawMessage`, JIT Fast-Path Guards)
- **Files:** `engine/hostlazy.go`, `engine/hostlazy_unsafe.go`, `engine/hostraw.go`, `engine/object.go`, `engine/object_unsafe.go`, `engine/array.go`, `engine/builtin_array.go`, `engine/interp_cold.go`, `engine/interp_ops.go`, `engine/interp_run.go`, `engine/interp_run_regcheck.go`, `engine/jit_natives_array.go`, `engine/jit_ops_elems.go`, `engine/jit_ops_props.go`, `engine/jit_prof.go`, `engine/jit_prof_regcheck.go`, `engine/jit_step.go`, `engine/jit_step_regcheck.go`, `engine/sloppy.go`, `engine/hostlazy_test.go`, `tests/host_roundtrip_test.go`, `tests/rawjson_test.go`.
- **Root cause on `ec0de6b`:**
  1. Reading a nested `json.RawMessage` property (`x.extra.ok`) cleared the placeholder flag, causing `ToGo(x)` to snapshot the parent — silently corrupting `int64(9007199254740993)` → `float64(9007199254740992)` and `[]string(nil)` → `[]`.
  2. Comparing only final JS `Number` values failed to detect explicit same-number writes (`x.id = 9007199254740992`) or equal-length `RawMessage` host buffer reuse (`9007199254740992` → `9007199254740993`).
  3. Typed nil slices (`map[string][]string{"tags": nil}`) merged with JS `[]` on export.
  4. Fast paths — interpreter IC, `jit_ops_props.go` (`jitSetProp`, `jitSetPropLight`, `jitStoreSlotLight`, `jitAppendSlotLight`), `jit_ops_elems.go`, `jit_natives_array.go` (`jcNatPlainArray` missing `flagHostNode` and `7<<hostKindShift` check!), `sloppy.go` (`setPropSlow`, `setPropPolyMiss`), `Object.Push`, `Array.prototype.fill` (`fillableArray`), `createDataProp` — bypassed dirty tracking on tracked host nodes.
  5. Empty nested `RawMessage` containers (`{}`, `[]`) lost mutation tracking once materialized.
- **Reproducer (all 9 interop cases in `probes/check.py` fail on `ec0de6b` — V1 15/25 — and pass 100% on `6ea50379` — V1 25/25, V2 61/61):**
  ```go
  input := map[string]any{
      "model": "chat", "id": int64(9007199254740993),
      "tags": []string(nil), "extra": json.RawMessage(`{"ok":true}`),
  }
  // JS: if (!x.extra.ok) throw Error(); return x;
  // ec0de6b: id becomes 9007199254740992, tags becomes []
  // 6ea50379: id stays int64(9007199254740993), tags encodes as null, original unchanged
  ```
- **Check:** `GOWORK=off go test -race -count=1 ./tests -run 'TestHostRoundTrip|TestRawJSON' && GOWORK=off go test -race -count=1 ./engine -run 'TestRealmSizeClass|TestHostLazy' && GOWORK=off MOEJS_JIT=1 go test -tags=moejs_jit -count=1 ./tests -run TestHostRoundTrip`
- **Maintainer notes (important!):** Because this touches `interp_run.go` and `jit_*.go`, `CONTRIBUTING.md` **requires** `bench/scripts/plugin_ab.sh` before/after numbers (amd64/arm64, default & JIT) proving the single `flagHostNode` bit check does not regress plugin workloads. Also consider carving out the 2-line **`jcNatPlainArray` + `sloppy.go` / `jitSetProp`** note if maintainers prefer reviewing `flagHostNode` design separately from the `rawState` snapshot table. Note: `TestRealmSizeClass` already passes.

---

## 3. Keep Downstream — Do **NOT** Upstream

| Path | Reason |
| --- | --- |
| `.legion/verification.yaml` | Internal Verification Gate config |
| `verification/interop_fidelity/**`, `verification/request_body_proxy/**`, `verification/host_budgets/**` | Rattle/AnTT proof harnesses, internal `proof_receipt.json`, Python oracles & frozen vectors |
| `tests/mochie_bench_test.go` | Downstream Mochie workload benchmark |
| `README.md`, `README.zh_CN.md` | Downstream fork naming, attribution, and local pilot setup |
| `docs/HANDOFF.md`, `docs/mochie-js.md`, `docs/ROUND-2-HANDOFF.md`, `docs/mochie-js-review-2f375b6.md`, `docs/UPSTREAM_CONTRIBUTION_DOSSIER_2026-12-24.md` | Internal Mochie pilot/handoff/audit documentation |

---

## 4. Recommended Submission Sequence & Clean Branch Strategy

Wait for Caesar's explicit approval before pushing any branch or opening any PR on GitHub.

### Wave 1 — Instant-Accept Pure Bug Fixes (zero API change, zero perf risk)
1. Branch `up/01-json-neg-zero` off `ec0de6b` → cherry-pick `jsonNumberValue` 3 lines + `TestJSONNumberNegativeZeroParity`
2. Branch `up/02-final-sigma-ucd` off `ec0de6b` → `internal/regexpsyntax/unicode.go` + `engine/builtin_string.go` + `TestFinalSigmaBMPScan`
3. Branch `up/03-buffer-utf16le` off `ec0de6b` → `node/buffer.go` + `node/buffer_utf16_test.go`
4. Branch `up/04-darwin-fs-errnos` off `ec0de6b` → `node/errno_*.go` + `node/fs_ops.go` + `node/fsys.go` + cleaned `node/fs_diff_test.go`

### Wave 2 — Web Platform Spec Fixes (high value, minimal surface)
5. Branch `up/05-bytestream-transfer` off `ec0de6b` → `engine/builtin_arraybuffer.go` + `webapi/readable.go` + tests
6. Branch `up/06-fetch-request-proxy` off `ec0de6b` (or after #5) → `webapi/body.go` + Request/duplex/48-matrix tests

### Wave 3 — Host API & Engine Fidelity (discuss design briefly in issue / attach `plugin_ab.sh`!)
7. Branch `up/07-host-budgets` → open short issue or PR with `docs/guide.md` + `plugin_ab.sh` baseline (`MaxOutputBytes`, `MaxToGoNodes`, `ErrOutputLimit`, `ResetAfterCancel`)
8. Branch `up/08-go-interop-fidelity` → rebase onto #7 (or `ec0de6b` standalone) + attach `plugin_ab.sh` before/after benchmark + explicit read-only vs. write-dirty semantics summary

### Pre-Submission Checklist per Branch
- [ ] Zero Mochie naming, zero `.legion/`, zero `verification/`, zero internal paths.
- [ ] `gofmt -l .`, `go vet ./...`, `GOWORK=off go test -race ./...` (plus `-tags=moejs_jit` for PR 8).
- [ ] `GOOS=plan9 go build ./node` for PR 4; `CGO_ENABLED=0 go build -tags purego ./...` for all PRs.
- [ ] PR 7 includes `docs/guide.md`; PR 2/7/8 include `bench/scripts/plugin_ab.sh` numbers (and `bench/test262` check for PR 2/5/6).
- [ ] Attribution/license intact (`Apache-2.0`).
- [ ] Confirm one known follow-up P2 is clearly disclosed in PR 8 (`RawMessage > maxStringLength` loses Go identity — exports snapshot, zero data loss) and PR 6 (4 inherited-flag oracle cases stayed downstream; Go tests cover POST override).

# F1 Verification Atlas: Request Body & Proxy Stream Contract

Status: `PROVED` (Rattle/AnTT formal proof executed on `ssh:linux_avx2`: 11 `#[total]` functions, 46 postconditions, 0 escapes, 11/11 negative controls killed with `ANTT_PROOF_FAILURE`, strict `oracle.py --binary` cross-check passed on 96 vectors including 48-case inheritance matrix, `vectors_sha256=0a9acbc3cca06667333befef249395ca7cb857aaa4939f8d1b65d8e1807b2dd6`).

## Scope

Strictly F1 (`webapi/body.go`, `webapi/streams_fetch_regression_test.go`, `verification/request_body_proxy/`).
No changes to `engine/`, `node/`, or `verification/interop_fidelity/`.

## Proxy Stream State Machine (`transferBody`)

When `new Request(input, init)` inherits a non-null `input.body` whose `ReadableStream` has already been exposed (`old`), it creates an internal identity `TransformStream` (`tr := e.newTransform(nil, transformer{})`), wires `tr.ctrl.cancel` to `e.cancelStream(old, reason)`, and pipes `old` into `tr.writable` via `e.pipe(old, tr.writable, pipeOptions{})` with `e.markHandled(p)`.

### Discrete State Model

| Field | Domain | Meaning |
|---|---|---|
| `src_state` | `readable \| closed \| errored` | State of `old` |
| `src_locked` | `bool` | Whether internal pipe reader holds a lock on `old` |
| `src_disturbed` | `bool` | Always `true` once transferred |
| `buf` | `list[bytes]` | Chunks pulled from `old` awaiting downstream `read()` (held by `tr.writable` backpressure) |
| `proxy_state` | `readable \| closed \| errored` | State of `tr.readable` |
| `proxy_error` | `str \| None` | Stored rejection reason (preserved verbatim) |
| `cancel_count` | `int` | Times `old`'s underlying `cancel(reason)` ran (invariant: `<= 1`) |
| `cancel_reason` | `str \| None` | Reason forwarded to `old` |
| `cleanup_done` | `bool` | Whether `old`'s async cancel cleanup promise settled before `proxy.cancel()` returned |
| `delivered` | `list[bytes]` | Chunks delivered to downstream reader (each chunk delivered at most once) |
| `has_src` | `bool` | Preserved from `old` body (`true` for reconstructible bytes/string, `false` for user `ReadableStream`) |
| `proxy_bytes` | `bool` | Always `false` (default proxy stream, matching Fetch `ReadableStreamCreateProxy`) |

### Transitions

```mermaid
stateDiagram-v2
    [*] --> Piping : transferBody(old)
    Piping --> SourceClosed : src_close (buf empty)
    Piping --> Buffering : src_enqueue(chunk)
    Buffering --> SourceClosed : src_close (buf non-empty)
    Buffering --> Buffering : proxy_read (deliver head)
    Buffering --> Piping : proxy_read (buf drained)
    Piping --> SourceErrored : src_error(reason)
    Piping --> Canceling : proxy_cancel(reason)
    Buffering --> Canceling : proxy_cancel(reason)
    SourceClosed --> FinalizedClosed : closeWritable -> finalize (unlock old)
    SourceErrored --> FinalizedErrored : abortWritable(reason) -> finalize (unlock old)
    Canceling --> FinalizedCanceled : cancelStream(old, reason) once -> cleanup_done -> finalize (unlock old)
```

### Invariants

1. **F01 (Empty close without read):** `src_state == closed` with `buf == []` reaches `proxy_state == closed` and `src_locked == false` by the next event loop tick even if downstream never calls `read()`.
2. **F02 (Empty error without read):** `src_state == errored(reason)` with `buf == []` reaches `proxy_state == errored(reason)` (exact reason preserved) and `src_locked == false` by the next event loop tick even if downstream never calls `read()`.
3. **F03 (Read to done & buffered data):** Reading buffered chunks to `done` delivers each chunk exactly once in order, closes `proxy`, and unlocks `old`. Buffered data held while downstream has not called `read()` is never dropped.
4. **Cancel forwarding:** Downstream `cancel(reason)` forwards `reason` to `old` at most once, waits for `old`'s cleanup promise (propagating rejection), unlocks `old`, and produces zero unhandled rejections.
5. **Ownership & source classification:** `old` stays attached to `input`, is locked and disturbed while the pipe runs (saved refs cannot steal reads). `has_src` is copied verbatim from `input.body.hasSrc` (not forced to `true`), and `proxy.ctrl.bytes` is `false` (not copied from byte stream sources).

## Request Constructor Validation (`newRequest`)

| ID | Case | Expected |
|---|---|---|
| F04 | `new Request(oldWithDuplex, { body: newStream })` (missing `init.duplex`) | `TypeError`; `old.bodyUsed == false`; `init.duplex` read once |
| F05 | `new Request(old, { body: newStream, duplex: "half", mode: "no-cors" })` | `TypeError`; `old.bodyUsed == false` |
| F06 | `new Request(old, { body: newStream, duplex: "half", keepalive: true })` | `TypeError`; `old.bodyUsed == false` |
| Inherit no-cors | `new Request(oldStreamNoSrc, { mode: "no-cors" })` (even after 1 proxy hop) | `TypeError`; `old.bodyUsed == false` |
| Inherit bytes + no-cors | `new Request(oldBytesWithStream, { mode: "no-cors" })` (`hasSrc == true`) | Succeeds; body readable |
| Valid replacement | `new Request(old, { body: newStream, duplex: "half" })` | Succeeds; reads `newStream`; `old.bodyUsed == false`; `init.duplex` getter called once |
| Inherit empty / no init | `new Request(oldStream)` and `new Request(oldStream, {})` | Succeeds without `init.duplex`; transfers via proxy |
| 48-case matrix | `{empty, fresh, used} x {GET, HEAD, PUT, POST} x {absent, null, emptyString, replacement}` | Exact match with Node 24 (`ok`/text/`bodyUsed` or `TypeError`/`bodyUsed`) |

## Reverse Mutations (`mutants.py`)

Each mutant removes exactly one production guard in an isolated temporary copy (`webapi/body.go`) and must make its designated witness test compile and fail:

1. `m01_no_pipe_pull_only` — replaces `e.newTransform` + `e.pipe` with pull-only proxy -> kills `TestRequestBodyProxyClosureAndUnlock` (`F01`, `F02`, `F03`)
2. `m02_drop_cancel_forward` — omits `tr.ctrl.cancel` forwarding -> kills `TestRequestBodyTransferCancelPropagation`
3. `m03_ignore_has_init_duplex` — checks `rq.duplex == ""` instead of `!hasInitDuplex` -> kills `TestRequestBodyDuplexAndModeValidation` (`F04`)
4. `m04_allow_no_cors_new_stream` — disables `rq.mode == "no-cors"` check on new stream -> kills `TestRequestBodyDuplexAndModeValidation` (`F05`)
5. `m05_allow_keepalive_new_stream` — disables `rq.keepalive` check on new stream -> kills `TestRequestBodyDuplexAndModeValidation` (`F06`)
6. `m06_allow_inherit_no_cors_stream` — disables `rq.mode == "no-cors"` check on inherited null-source stream -> kills `TestRequestBodyDuplexAndModeValidation`
7. `m07_force_has_src_true` — hardcodes `hasSrc: true` in `transferBody` -> kills `TestRequestBodyProxyClosureAndUnlock`
8. `m08_copy_bytes_flag` — copies `tr.readable.ctrl.bytes = old.ctrl.bytes` -> kills `TestRequestBodyProxyClosureAndUnlock` (`tee()` chunk identity)
9. `m09_double_read_duplex` — calls `strMember("duplex")` twice -> kills `TestRequestBodyDuplexAndModeValidation` (single-read getter check)
10. `m10_drop_error_reason` — passes `preventAbort: true` to `e.pipe` -> kills `TestRequestBodyProxyClosureAndUnlock` (`F02` error propagation)

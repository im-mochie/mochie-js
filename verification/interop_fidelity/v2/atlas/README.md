# mochie-js Interop Fidelity V2 — Visual Atlas

Model: `verification/interop_fidelity/v2/rattle/interop_fidelity_v2/src/main.rt`
Independent Oracle: `verification/interop_fidelity/v2/oracle.py`
Real-Target Replay: `verification/interop_fidelity/v2/replay.go`
Spec Version: `interop-v2.1`

## 1. State Machine (Read / Expand / Write / Host Buffer Reuse)

```mermaid
stateDiagram-v2
    [*] --> UnexpandedClean
    UnexpandedClean --> ExpandedUnwritten: read x.extra.ok / x.extra[0] / keys / for-in (State 3)
    UnexpandedClean --> UnexpandedClean: rejected write / delete missing key
    UnexpandedClean --> UnexpandedReused: host overwrites RawMessage bytes
    UnexpandedClean --> Dirty: explicit write (incl. same JS Number / x.id = x.id / typed map write)
    ExpandedUnwritten --> ExpandedUnwritten: repeated read / alias read
    ExpandedUnwritten --> ExpandedReused: host overwrites RawMessage bytes
    ExpandedUnwritten --> Dirty: explicit write / alias write / nested write
    UnexpandedReused --> Dirty: JS write after reuse
    ExpandedReused --> Dirty: JS write after reuse
    Dirty --> Dirty: write then restore / reuse after write
```

- **State 3 (`ExpandedUnwritten`)**: `expand_state=1, dirty=0, raw_buf_state=0` -> **MUST** yield `RETURN_ORIG_GO`, preserving exact `int64` (`9007199254740993`), `[]string(nil)` (`null`), and untouched `json.RawMessage`.
- **Rejected Writes / Missing Delete**: frozen strict/sloppy assignment, non-configurable delete, `delete x.doesNotExist`, throw before write -> stay `dirty=0`.
- **Explicit Writes**: `x.id = 9007199254740992`, `x.id = x.id`, `x.extra = 9007199254740992`, `Reflect.set`, `Object.assign`, `Object.defineProperty`, `x["id"] = ...`, `x.headers.tags = []`, `x.headers.tags.push("a"); x.headers.tags.pop()`, alias writes (`const y = x.extra; y.ok = false`), and deep nested raw writes (`const z = x.extra.nested; z.a = 2`) -> permanently transition to `dirty=1`.

## 2. Export Decision Matrix

| Condition | `exportMode` | `idKind` (big int64) | `tags` (orig nil) | `headers.tags` (orig nil) | `rawSource` |
| --- | --- | --- | --- | --- | --- |
| Unexpanded, clean, orig raw bytes (`C0`) | `RETURN_ORIG_GO` | `EXACT_INT64` | `NULL` | `NULL` | `ORIG_HOST_RAW` |
| **Expanded, clean, orig raw bytes (State 3, `I01`)** | `RETURN_ORIG_GO` | `EXACT_INT64` | `NULL` | `NULL` | `ORIG_HOST_RAW` |
| Explicit write (incl. same JS Number `I02`/`I03`) | `SNAPSHOT_EXPORT` | `JS_NUMBER` | per `tags_op` | per `headers_tags_op` | `JS_NEW_VALUE` if raw written, else `MATERIALIZED_COPY` |
| Host buffer reused, no write (`I04`, eq-len valid) | `SNAPSHOT_PRESERVE_RAW_COPY` | `JS_NUMBER` | `EMPTY_ARRAY` | `NULL` | `MATERIALIZED_COPY` |
| Host buffer reused + JS write (either order) | `SNAPSHOT_EXPORT` | `JS_NUMBER` | `EMPTY_ARRAY` | `NULL` | `JS_NEW_VALUE` |
| Typed `map[string][]string` untouched vs `= []` / `push+pop` (`I05`) | per parent dirty | per parent | per parent | `NULL` (untouched) / `EMPTY_ARRAY` (written) | per raw |
| Rejected write / `delete` missing key | `RETURN_ORIG_GO` | `EXACT_INT64` | `NULL` | `NULL` | `ORIG_HOST_RAW` |

## 3. Before / After Key Operations (Baseline `3756d4f` vs Fixed A1)

| Case | Action | Baseline `3756d4f` | Fixed Contract |
| --- | --- | --- | --- |
| `I01` | `if (!x.extra.ok) throw Error(); return x` | `id=9007199254740992`, `tags=[]` | `id=9007199254740993` (`int64`), `tags=null`, `same_map=true` |
| `I02` | `x.id = 9007199254740992; return x` (cold & hot/JIT) | `id=9007199254740993` | `id=9007199254740992`, orig map unchanged |
| `I03` | `extra="9007199254740993"; x.extra = 9007199254740992` | `extra=9007199254740993` | `extra=9007199254740992`, orig bytes unchanged |
| `I04` | `extra="9007199254740992"; read model; reuse -> "9007199254740993"` | `extra=9007199254740993` | `extra=9007199254740992` (copied at convert) |
| `I05` | `headers=map[string][]string{"tags":nil}; x.headers.tags=[]` | `headers.tags=null` | `headers.tags=[]`, untouched control stays `null` |
| `C0` | `if (x.model !== "chat") throw Error(); return x` | PASS | PASS (`same_map=true`, exact `int64`, `null`) |

## 4. Unreachable State Combinations

| Combination | Reason |
| --- | --- |
| `raw=False, reused=1` | Cannot reuse a host `json.RawMessage` buffer when the input has no `RawMessage` field. |
| `expand=1, raw=False` | Expansion tracks `json.RawMessage` container materialization. |

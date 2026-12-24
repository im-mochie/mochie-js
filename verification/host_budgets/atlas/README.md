# mochie-js Host Budgets (BUD1) — Visual Atlas

Model: `verification/host_budgets/rattle/host_budgets/src/main.rt`
Independent Oracle: `verification/host_budgets/oracle.py`
Real-Target Replay: `verification/host_budgets/replay.go`
Spec Version: `host-budgets-v1.0`

## 1. Budget Decision Flow

```mermaid
flowchart TD
    A["AppendJSON(dst, v)"] --> B{"strict && !ok?"}
    B -- yes --> L["Return dst, *LossyJSONError"]
    B -- no --> C{"!ok (undefined/fn/symbol/toJSON->undef)?"}
    C -- yes --> D["addedBytes = 4 ('null')"]
    C -- no --> E["addedBytes = len(newly emitted UTF-8 bytes)"]
    D --> F{"maxBytes > 0 && addedBytes > maxBytes?"}
    E --> F
    F -- yes --> G["Return dst unchanged, RangeError(ErrOutputLimit)"]
    F -- no --> H["Return append(dst, bytes), nil"]
```

## 2. Uniform ToGo Node Counting Table

- **Root value:** `1` node (charged once in `Realm.toGo`).
- **Each exported value position:** `1` node (including empty containers `{}`, `[]`, `nil`, scalars, strings, functions, symbols, and repeated/cyclic refs).
- **Map keys:** `0` nodes (estimated UTF-8 bytes only via `chargeBytes`).
- **Visited containers / pointers:** `1` node for the referencing slot, NO recursion into children.
- **Limit `0`:** unlimited. Positive limits are strictly monotonic (`N-1` fails, `N` and `N+1` succeed).

| Structure | Source Paths | Total Nodes | `max=N-1` | `max=N` | `max=N+1` |
| --- | --- | ---: | --- | --- | --- |
| `[]` / `{}` | Go & JS | 1 | — | ALLOW | ALLOW |
| `{"a":"b"}` | JS plain, JS dict, `map[string]any`, `map[string]string`, named map | 2 | ERR | ALLOW | ALLOW |
| `[[],[]]` | Go `[]any{[]any{},[]any{}}`, JS `[[],[]]` | 3 | ERR | ALLOW | ALLOW |
| `["",""]` | Go & JS | 3 | ERR | ALLOW | ALLOW |
| `{"a":[],"b":{}}` | Go dynamic map | 3 | ERR | ALLOW | ALLOW |
| `struct{A,B}` | Go exported struct | 3 | ERR | ALLOW | ALLOW |
| `{"s":struct{A,B}}` | Nested reflected struct | 4 | ERR | ALLOW | ALLOW |
| `{"m":namedMap{"a":"b"}}` | Nested reflected named map | 3 | ERR | ALLOW | ALLOW |
| `{"p":&struct{A,B}}` | Nested reflected struct pointer | 4 | ERR | ALLOW | ALLOW |
| `{"n":[10,20]}` | Nested reflected `[]int` | 4 | ERR | ALLOW | ALLOW |
| `{"a":["x","y"]}` | Nested reflected `[2]string` | 4 | ERR | ALLOW | ALLOW |
| `{"e":Envelope{hiddenPayload{Body:"ok"}}}` | Nested unexported embedded struct | 3 | ERR | ALLOW | ALLOW |
| `[x, x]` (`x=FromGo({"a":"b"})`) | Shared host node inside JS array | 4 | ERR | ALLOW | ALLOW |
| `map[string][]string{"a":{"x","y"}}` | Go typed list | 4 | ERR | ALLOW | ALLOW |
| `map[string][]string{"a":nil}` | Go typed nil list | 2 | ERR | ALLOW | ALLOW |
| `[s, s]` (`s=[1,2]`) | Go & JS shared array | 5 | ERR | ALLOW | ALLOW |
| `m={ok:true}; m.self=m` | Go & JS cyclic map | 3 | ERR | ALLOW | ALLOW |
| `s=[s]` | Go cyclic slice | 2 | ERR | ALLOW | ALLOW |

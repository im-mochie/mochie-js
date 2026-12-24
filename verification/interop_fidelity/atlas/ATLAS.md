# Interop Fidelity Atlas (`mochie-js` Priority #1 / A1)

## Loop Map

```text
Go input map {model, id, tags, extra?}
  --> FromGo (host placeholder)
  --> JS Hook: pass | read | replace_model | delete_tags | set_tags_null | set_tags_empty | write_nested_raw | replace_raw | write_id | reuse_raw_buffer
  --> ToGo (hostUnchanged check)
       |-- unchanged (incl. unread RawMessage copy matching host bytes & nil-slice tag) -> RETURN_ORIG_GO
       |-- host mutated RawMessage buffer after copy                                     -> SNAPSHOT_PRESERVE_RAW_COPY
       `-- real JS write / delete / nested write / replacement                           -> SNAPSHOT_EXPORT
  --> ToGo (second export / re-export): must match first export identically
```

## Escalation Matrix

| Condition | Mode | `tags` JSON | `id` (if `9007199254740993`) | `extra` source |
| --- | --- | --- | --- | --- |
| No JS writes, `RawMessage` absent or unread & matching | `RETURN_ORIG_GO` | original (`null` for nil slice, `[]` for empty) | `9007199254740993` | original |
| Host mutated `RawMessage` bytes after materialization | `SNAPSHOT_PRESERVE_RAW_COPY` | `[]` | `9007199254740992` | immutable copy |
| `delete x.tags` | `SNAPSHOT_EXPORT` | absent | `9007199254740992` | JS/copy |
| `x.tags = null` | `SNAPSHOT_EXPORT` | `null` | `9007199254740992` | JS/copy |
| `x.tags = []` | `SNAPSHOT_EXPORT` | `[]` | `9007199254740992` | JS/copy |
| `x.model = "chat-v2"` | `SNAPSHOT_EXPORT` | `[]` | `9007199254740992` | JS/copy |
| `x.extra.ok = false` | `SNAPSHOT_EXPORT` | `[]` | `9007199254740992` | JS state |

## Counterexample Storyboards

### Shortest Failing Baseline Sequence (`ec0de6b`)
1. Construct `input := map[string]any{"model": "chat", "id": int64(9007199254740993), "tags": []string(nil), "extra": json.RawMessage("{\"ok\":true}")}`.
2. Run JS hook `read(x)`: reads `x.model`, returns `x`.
3. Materialization expands `input`; `extra` becomes a `rawText` placeholder.
4. `ToGo(x)` calls `hostUnchanged` -> `hostValueMatches(v, json.RawMessage)` falls through to `scalarFromGo`, returning `false`.
5. Baseline falls back to JS snapshot export: `tags` flips from `null` to `[]` (even for `id=42`), and `id=9007199254740993` rounds to `9007199254740992`.

### Empty-Array vs Nil-Slice Contrast
1. Construct `input` with `tags: []string(nil)`.
2. Run JS hook `x.tags = []; return x;`.
3. Without nil-slice provenance (`hostSliceNil`), `hostContainerMatches` treats the brand-new `[]` as matching `[]string(nil)` and falsely returns `input` with `tags: null`.
4. With `hostSliceNil` set solely on materialized `nil` slices and cleared on `setArrayLen`, `x.tags = []` exports `[]` while untouched `tags` preserves `null`.

### Host Buffer Reuse Contrast
1. Construct `input` with mutable `extra := json.RawMessage("{\"ok\":true}")`.
2. Read `x.model` (materializes `input` and copies `extra` into immutable `rawText`).
3. Host overwrites `extra` bytes in place with `{"ok":false}`.
4. `hostValueMatches` compares `rawBytes(t)` against `extra`, sees mismatch, and falls back to `SNAPSHOT_PRESERVE_RAW_COPY`, exporting the immutable copy `{"ok":true}` rather than the mutated host buffer.

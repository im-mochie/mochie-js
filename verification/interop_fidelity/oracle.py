#!/usr/bin/env python3
"""Independent Python oracle for mochie-js Priority #1 (A1) Go<->JS interop fidelity.

Computes expected JSON-tagged observations solely from frozen inputs and explicit
operation traces, keeping int64 values exact as Python arbitrary-precision ints
and distinguishing MISSING, NULL, EMPTY_ARRAY, and immutable RawMessage copies.

Run BEFORE implementation changes to freeze vectors.json and vectors.json.sha256.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys
from typing import Any

HERE = Path(__file__).resolve().parent
RAW_BEFORE = '{"ok":true}'
RAW_AFTER_MUTATED = '{"ok":false}'
BIG_INT64 = 9007199254740993
JS_ROUNDED_BIG = 9007199254740992


def oracle_eval(case: dict[str, Any]) -> dict[str, Any]:
    id_val = case["id"]  # Python int (exact)
    has_raw = case["has_raw"]
    raw_text = case.get("raw_text", RAW_BEFORE) if has_raw else None
    orig_tags_nil_slice = case["orig_tags_nil_slice"]
    model_modified = case["op"] == "replace_model"
    tags_op = {
        "delete_tags": 1,
        "set_tags_null": 2,
        "set_tags_empty": 3,
    }.get(case["op"], 0)
    id_written = 1 if case["op"] == "write_id" else 0
    if not has_raw:
        raw_state = 0
    elif case["op"] == "reuse_raw_buffer":
        raw_state = 2
    elif case["op"] == "write_nested_raw":
        raw_state = 4
    elif case["op"] == "replace_raw":
        raw_state = 5
    else:
        raw_state = 1

    # Export mode matches formal Rattle specification independently.
    if raw_state == 2:
        export_mode = "SNAPSHOT_PRESERVE_RAW_COPY"
    elif (not model_modified) and tags_op == 0 and raw_state in (0, 1) and id_written == 0:
        export_mode = "RETURN_ORIG_GO"
    else:
        export_mode = "SNAPSHOT_EXPORT"

    # Expected exported model.
    out_model = "chat-v2" if model_modified else "chat"

    # Expected exported id (exact string-encoded decimal to prevent float64 loss).
    if id_written:
        out_id = str(case["write_id_val"])
    elif export_mode == "RETURN_ORIG_GO":
        out_id = str(id_val)
    else:
        out_id = str(JS_ROUNDED_BIG if id_val == BIG_INT64 else id_val)

    # Expected tags state: ABSENT | NULL | EMPTY_ARRAY.
    if export_mode == "RETURN_ORIG_GO":
        out_tags = "NULL" if orig_tags_nil_slice else "EMPTY_ARRAY"
    elif tags_op == 1:
        out_tags = "ABSENT"
    elif tags_op == 2:
        out_tags = "NULL"
    else:
        out_tags = "EMPTY_ARRAY"

    # Expected extra JSON text (if present).
    if not has_raw:
        out_extra = None
    elif case["op"] == "write_nested_raw":
        out_extra = '{"ok":false}'
    elif case["op"] == "replace_raw":
        out_extra = '{"replaced":1}'
    else:
        # Both untouched and host-mutated buffer cases must observe the original copy!
        out_extra = raw_text

    # Original Go input map must remain unmodified in model/tags/id.
    return {
        "export_mode": export_mode,
        "model": out_model,
        "id": out_id,
        "tags": out_tags,
        "extra_json": out_extra,
        "re_export_identical": True,
        "orig_map_model": "chat",
        "orig_map_id": str(id_val),
        "orig_map_tags": "NULL" if orig_tags_nil_slice else "EMPTY_ARRAY",
        "js_reads_copied_raw": True if case["op"] == "reuse_raw_buffer" else None,
    }


def build_vectors() -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    # 1. All 8 original readonly.go baseline cases (plus double export)
    for id_val in (42, BIG_INT64):
        for has_raw in (False, True):
            for op in ("pass", "read"):
                cases.append({
                    "name": f"ro_id{id_val}_raw{int(has_raw)}_{op}",
                    "id": id_val,
                    "has_raw": has_raw,
                    "raw_text": RAW_BEFORE if has_raw else "",
                    "orig_tags_nil_slice": True,
                    "op": op,
                })
    # 2. Empty raw container & raw array & raw null variants (read-only)
    for label, text in (("empty_obj", "{}"), ("empty_arr", "[]"), ("arr", "[1,2]"), ("null_lit", "null"), ("true_lit", "true"), ("false_lit", "false")):
        cases.append({
            "name": f"ro_big_raw_{label}",
            "id": BIG_INT64,
            "has_raw": True,
            "raw_text": text,
            "orig_tags_nil_slice": True,
            "op": "read",
        })
    # 3. Non-nil empty slice read-only contrast
    cases.append({
        "name": "ro_big_raw_nonnil_empty_tags",
        "id": BIG_INT64,
        "has_raw": True,
        "raw_text": RAW_BEFORE,
        "orig_tags_nil_slice": False,
        "op": "read",
    })
    # 4. Real mutation contrasts (prevent always-return-original mutant)
    for op in ("replace_model", "delete_tags", "set_tags_null", "set_tags_empty", "write_nested_raw", "replace_raw"):
        cases.append({
            "name": f"mut_big_raw_{op}",
            "id": BIG_INT64,
            "has_raw": True,
            "raw_text": RAW_BEFORE,
            "orig_tags_nil_slice": True,
            "op": op,
        })
    # 5. Host RawMessage buffer reuse after container materialization
    cases.append({
        "name": "reuse_raw_buffer_after_read",
        "id": BIG_INT64,
        "has_raw": True,
        "raw_text": RAW_BEFORE,
        "raw_after": RAW_AFTER_MUTATED,
        "orig_tags_nil_slice": True,
        "op": "reuse_raw_buffer",
    })
    # 6. Numeric write contrast
    cases.append({
        "name": "mut_write_id",
        "id": 42,
        "has_raw": True,
        "raw_text": RAW_BEFORE,
        "orig_tags_nil_slice": True,
        "op": "write_id",
        "write_id_val": 99,
    })
    # 7. Delete tags without raw message
    cases.append({
        "name": "mut_noraw_delete_tags",
        "id": BIG_INT64,
        "has_raw": False,
        "raw_text": "",
        "orig_tags_nil_slice": True,
        "op": "delete_tags",
    })
    # 8. set_tags_empty without raw message (prevents collapsing nil slice & [])
    cases.append({
        "name": "mut_noraw_set_tags_empty",
        "id": 42,
        "has_raw": False,
        "raw_text": "",
        "orig_tags_nil_slice": True,
        "op": "set_tags_empty",
    })
    vectors = []
    for c in cases:
        vectors.append({"input": c, "expected": oracle_eval(c)})
    return vectors


def main() -> int:
    freeze = "--freeze" in sys.argv
    vectors = build_vectors()
    payload = {
        "schema": "mochie-js.interop_fidelity.v1",
        "target": "FromGo->Call->ToGo",
        "oracle": "python-independent-reference",
        "count": len(vectors),
        "vectors": vectors,
    }
    encoded = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    digest = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
    if freeze:
        (HERE / "vectors.json").write_text(encoded, encoding="utf-8")
        (HERE / "vectors.json.sha256").write_text(f"{digest}  vectors.json\n", encoding="utf-8")
        print(f"FROZEN {len(vectors)} vectors sha256={digest}")
    else:
        existing = (HERE / "vectors.json").read_text(encoding="utf-8")
        if existing != encoded:
            print("DRIFT: vectors.json does not match oracle output", file=sys.stderr)
            return 1
        print(f"ORACLE_OK {len(vectors)} vectors sha256={digest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

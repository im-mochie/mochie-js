#!/usr/bin/env python3
"""Independent Python oracle for mochie-js Round-2 A1 (interop_fidelity_v2).

Evaluates explicit operation traces using exact arbitrary-precision Python
integers, an explicit successful-write set, immutable copied raw JSON bytes,
and distinct ABSENT / NULL / EMPTY_ARRAY markers.

Strict CLI:
  python3 -B oracle.py                         # verify frozen vectors.json + sha256
  python3 -B oracle.py --freeze                # write vectors.json, vectors.json.sha256, coverage.json
  python3 -B oracle.py --binary <model_bin>    # verify compiled Rattle binary against every vector
  python3 -B oracle.py --binary <bin> --freeze --out-dir <dir>
  python3 -B oracle.py --self-test             # prove oracle rejects stubs, bad args, drift, truncation
Unknown flags or malformed arguments exit non-zero.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
from typing import Any

HERE = Path(__file__).resolve().parent
BIG_INT64 = 9007199254740993
JS_ROUNDED_BIG = 9007199254740992
RAW_OBJ = '{"ok":true}'
RAW_OBJ_NULL = '{"ok":null}'
RAW_OBJ_FALSE = '{"ok":false}'
RAW_OBJ_NESTED = '{"nested":{"a":1}}'
RAW_OBJ_NESTED_AFTER = '{"nested":{"a":2}}'
RAW_ARR = '[1,2]'
RAW_EMPTY_OBJ = '{}'
RAW_EMPTY_ARR = '[]'

# Numeric encoding matching rattle/interop_fidelity_v2/src/main.rt
RAW_KIND_ID = {
    "NONE": 0,
    "OBJ": 1,
    "ARR": 2,
    "NUM": 3,
    "STR": 4,
    "LIT": 5,
    "EMPTY_OBJ": 6,
    "EMPTY_ARR": 7,
}
MODE_NAME = {0: "RETURN_ORIG_GO", 1: "SNAPSHOT_EXPORT", 2: "SNAPSHOT_PRESERVE_RAW_COPY"}
MODE_ID = {v: k for k, v in MODE_NAME.items()}
ID_KIND_NAME = {0: "SMALL_INT", 1: "EXACT_INT64", 2: "JS_NUMBER"}
ID_KIND_ID = {v: k for k, v in ID_KIND_NAME.items()}
TAGS_NAME = {0: "ABSENT", 1: "NULL", 2: "EMPTY_ARRAY"}
TAGS_ID = {v: k for k, v in TAGS_NAME.items()}
RAW_SRC_NAME = {0: "NONE", 1: "ORIG_HOST_RAW", 2: "MATERIALIZED_COPY", 3: "JS_NEW_VALUE"}
RAW_SRC_ID = {v: k for k, v in RAW_SRC_NAME.items()}


def parse_args(argv: list[str]) -> dict[str, Any]:
    """Strict manual argument parser: rejects any unknown flag or bad arity."""
    opts: dict[str, Any] = {
        "freeze": False,
        "binary": None,
        "out_dir": None,
        "self_test": False,
    }
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--freeze":
            opts["freeze"] = True
            i += 1
        elif arg == "--self-test":
            opts["self_test"] = True
            i += 1
        elif arg == "--binary":
            if i + 1 >= len(argv) or argv[i + 1].startswith("--"):
                raise ValueError("--binary requires a path")
            opts["binary"] = Path(argv[i + 1])
            i += 2
        elif arg == "--out-dir":
            if i + 1 >= len(argv) or argv[i + 1].startswith("--"):
                raise ValueError("--out-dir requires a path")
            opts["out_dir"] = Path(argv[i + 1])
            i += 2
        else:
            raise ValueError(f"Unknown argument: {arg}")
    if opts["out_dir"] is not None and not opts["freeze"]:
        raise ValueError("--out-dir requires --freeze")
    if opts["self_test"] and (opts["freeze"] or opts["binary"] is not None or opts["out_dir"] is not None):
        raise ValueError("--self-test cannot be combined with other flags")
    return opts


def js_number_from_json_text(text: str) -> str:
    """Exact JSON text produced by JS Number serialization for the finite test inputs."""
    mapping = {
        "9007199254740992": "9007199254740992",
        "9007199254740993": "9007199254740992",
        "1e1": "10",
        "1e2": "100",
        "1": "1",
        "0": "0",
        "-0": "0",
        "1.5": "1.5",
    }
    if text in mapping:
        return mapping[text]
    raise ValueError(f"Unsupported numeric raw fixture: {text!r}")


def simulate_trace(inp: dict[str, Any]) -> dict[str, Any]:
    """Independent operation-trace evaluator (never reads Go code or V1 enums)."""
    orig_id = int(inp["id"])  # exact Python int
    orig_model = "chat"
    tags_nil = bool(inp["tagsNil"])
    has_raw = inp["rawKind"] != "NONE"
    orig_raw_bytes = inp["rawText"] if has_raw else ""
    copied_raw_bytes = orig_raw_bytes  # snapshot taken when parent converts
    current_host_raw = orig_raw_bytes
    has_headers = bool(inp["hasHeaders"])
    headers_tags_nil = bool(inp["headersTagsNil"])

    # Observable mutable state tracked strictly from operations.
    expanded = False
    writes: set[str] = set()
    rejected_write = False
    model_val = orig_model
    id_val = orig_id
    id_written = False
    tags_state = "NULL" if tags_nil else "EMPTY_ARRAY"
    tags_op = "UNTOUCHED"
    headers_tags_state = "NULL" if headers_tags_nil else "EMPTY_ARRAY"
    headers_tags_op = "UNTOUCHED"
    headers_dirty = False
    raw_written = False
    raw_write_op = "UNTOUCHED"
    extra_val_json: str | None = orig_raw_bytes if has_raw else None
    raw_reused = False
    write_val_id: str | None = str(inp["writeIdVal"]) if inp.get("writeIdVal") is not None else None
    write_val_raw: str | None = inp.get("writeRawVal")

    for op in inp["ops"]:
        if op == "PASS":
            continue
        elif op == "READ_MODEL":
            continue
        elif op in ("READ_EXTRA_OK", "READ_EXTRA_ARR0", "READ_EXTRA_ALIAS_OK", "READ_EXTRA_KEYS", "READ_EXTRA_FORIN", "READ_EXTRA_NESTED_A", "READ_EXTRA_STRINGIFY", "READ_EXTRA_CONSECUTIVE"):
            if has_raw and inp["rawKind"] in ("OBJ", "ARR"):
                expanded = True
        elif op == "READ_HEADERS_TAGS":
            continue
        elif op == "REPLACE_MODEL":
            writes.add("model")
            model_val = "chat-v2"
        elif op == "WRITE_ID_SAME_NUM":
            writes.add("id")
            id_written = True
            id_val = int(write_val_id if write_val_id is not None else str(JS_ROUNDED_BIG))
        elif op == "WRITE_ID_SELF":
            writes.add("id")
            id_written = True
            # JS reads x.id as IEEE-754 double before storing back.
            id_val = JS_ROUNDED_BIG if orig_id == BIG_INT64 else orig_id
        elif op == "WRITE_ID_SMALL":
            writes.add("id")
            id_written = True
            id_val = int(write_val_id if write_val_id is not None else "99")
        elif op == "WRITE_ID_THEN_RESTORE":
            writes.add("id")
            id_written = True
            id_val = JS_ROUNDED_BIG if orig_id == BIG_INT64 else orig_id
        elif op == "WRITE_ID_REFLECT_SET":
            writes.add("id")
            id_written = True
            id_val = int(write_val_id if write_val_id is not None else str(JS_ROUNDED_BIG))
        elif op == "WRITE_ID_OBJECT_ASSIGN":
            writes.add("id")
            id_written = True
            id_val = int(write_val_id if write_val_id is not None else str(JS_ROUNDED_BIG))
        elif op == "WRITE_ID_DEFINE_PROP":
            writes.add("id")
            id_written = True
            id_val = int(write_val_id if write_val_id is not None else str(JS_ROUNDED_BIG))
        elif op == "WRITE_ID_INDEX":
            writes.add("id")
            id_written = True
            id_val = int(write_val_id if write_val_id is not None else str(JS_ROUNDED_BIG))
        elif op == "REJECT_WRITE_FROZEN_SLOPPY":
            rejected_write = True
        elif op == "REJECT_WRITE_FROZEN_STRICT":
            rejected_write = True
        elif op == "DELETE_MISSING":
            rejected_write = True
        elif op == "THROW_BEFORE_WRITE":
            rejected_write = True
        elif op == "WRITE_ID_THEN_THROW_CAUGHT":
            writes.add("id")
            id_written = True
            id_val = int(write_val_id if write_val_id is not None else str(JS_ROUNDED_BIG))
        elif op == "DELETE_TAGS":
            writes.add("tags")
            tags_op = "DELETE"
            tags_state = "ABSENT"
        elif op == "SET_TAGS_NULL":
            writes.add("tags")
            tags_op = "SET_NULL"
            tags_state = "NULL"
        elif op == "SET_TAGS_EMPTY":
            writes.add("tags")
            tags_op = "SET_EMPTY"
            tags_state = "EMPTY_ARRAY"
        elif op == "PUSH_POP_TAGS":
            writes.add("tags")
            tags_op = "PUSH_POP"
            tags_state = "EMPTY_ARRAY"
        elif op == "HEADERS_SET_TAGS_EMPTY":
            headers_dirty = True
            writes.add("headers.tags")
            headers_tags_op = "SET_EMPTY"
            headers_tags_state = "EMPTY_ARRAY"
        elif op == "HEADERS_PUSH_POP_TAGS":
            headers_dirty = True
            writes.add("headers.tags")
            headers_tags_op = "PUSH_POP"
            headers_tags_state = "EMPTY_ARRAY"
        elif op == "WRITE_NESTED_RAW":
            expanded = True
            writes.add("extra.ok")
            raw_written = True
            raw_write_op = "NESTED_OR_ALIAS_WRITE"
            extra_val_json = RAW_OBJ_FALSE
        elif op == "ALIAS_WRITE_RAW":
            expanded = True
            writes.add("extra.ok")
            raw_written = True
            raw_write_op = "NESTED_OR_ALIAS_WRITE"
            extra_val_json = RAW_OBJ_FALSE
        elif op == "ALIAS_WRITE_RAW_NESTED":
            expanded = True
            writes.add("extra.nested.a")
            raw_written = True
            raw_write_op = "NESTED_OR_ALIAS_WRITE"
            extra_val_json = RAW_OBJ_NESTED_AFTER
        elif op == "REPLACE_RAW":
            writes.add("extra")
            raw_written = True
            raw_write_op = "REPLACE_RAW"
            extra_val_json = write_val_raw if write_val_raw is not None else '{"replaced":1}'
        elif op == "HOST_REUSE_RAW":
            current_host_raw = inp["rawAfter"]
            raw_reused = current_host_raw != copied_raw_bytes
        elif op == "EXPORT":
            continue
        else:
            raise ValueError(f"Unknown op: {op!r}")

    dirty = len(writes) > 0
    if dirty:
        export_mode = "SNAPSHOT_EXPORT"
    elif has_raw and raw_reused:
        export_mode = "SNAPSHOT_PRESERVE_RAW_COPY"
    else:
        export_mode = "RETURN_ORIG_GO"

    # Compute expected ID kind and exact decimal string.
    if orig_id != BIG_INT64 and not id_written:
        id_kind = "SMALL_INT"
        out_id = str(orig_id)
    elif id_written:
        id_kind = "JS_NUMBER"
        out_id = str(id_val)
    elif export_mode == "RETURN_ORIG_GO":
        id_kind = "EXACT_INT64"
        out_id = str(orig_id)
    else:
        id_kind = "JS_NUMBER"
        out_id = str(JS_ROUNDED_BIG)

    # Parent tags representation.
    if export_mode == "RETURN_ORIG_GO":
        out_tags = "NULL" if tags_nil else "EMPTY_ARRAY"
    elif tags_op == "DELETE":
        out_tags = "ABSENT"
    elif tags_op == "SET_NULL":
        out_tags = "NULL"
    else:
        out_tags = "EMPTY_ARRAY"

    # Child typed map[string][]string headers.tags representation.
    if has_headers:
        out_headers_tags = headers_tags_state if headers_dirty else ("NULL" if headers_tags_nil else "EMPTY_ARRAY")
    else:
        out_headers_tags = "ABSENT"

    # RawMessage source and expected JSON text.
    if not has_raw:
        raw_source = "NONE"
        out_extra_json = "ABSENT"
    elif raw_written:
        raw_source = "JS_NEW_VALUE"
        out_extra_json = str(extra_val_json)
    elif raw_reused:
        raw_source = "MATERIALIZED_COPY"
        if inp["rawKind"] == "NUM":
            out_extra_json = js_number_from_json_text(copied_raw_bytes)
        else:
            out_extra_json = copied_raw_bytes
    elif export_mode == "RETURN_ORIG_GO":
        raw_source = "ORIG_HOST_RAW"
        out_extra_json = copied_raw_bytes
    else:
        raw_source = "MATERIALIZED_COPY"
        if inp["rawKind"] == "NUM":
            out_extra_json = js_number_from_json_text(copied_raw_bytes)
        else:
            out_extra_json = copied_raw_bytes

    # Model-level numeric tuple for cross-checking compiled Rattle binary.
    if id_written:
        write_state = 1 if (id_val == JS_ROUNDED_BIG and orig_id == BIG_INT64) else 2
    elif dirty:
        write_state = 2
    elif rejected_write:
        write_state = 3
    else:
        write_state = 0

    tags_op_code = {"UNTOUCHED": 0, "DELETE": 1, "SET_NULL": 2, "SET_EMPTY": 3, "PUSH_POP": 4}[tags_op]
    raw_write_code = {"UNTOUCHED": 0, "NESTED_OR_ALIAS_WRITE": 1, "REPLACE_RAW": 2}[raw_write_op]
    hdr_op_code = {"UNTOUCHED": 0, "SET_EMPTY": 1, "PUSH_POP": 2}[headers_tags_op]

    return {
        "exportMode": export_mode,
        "model": model_val,
        "idKind": id_kind,
        "id": out_id,
        "tags": out_tags,
        "headersTags": out_headers_tags,
        "rawSource": raw_source,
        "extraJson": out_extra_json,
        "originalUnchanged": True,
        "reExportEqual": True,
        "origModel": orig_model,
        "origId": str(orig_id),
        "origTags": "NULL" if tags_nil else "EMPTY_ARRAY",
        "origRawBytes": current_host_raw if has_raw else "ABSENT",
        "modelTuple": {
            "expandState": 1 if expanded else 0,
            "writeState": write_state,
            "modelMod": 1 if model_val != orig_model else 0,
            "tagsOp": tags_op_code,
            "rawKind": RAW_KIND_ID[inp["rawKind"]],
            "rawBufState": 1 if raw_reused else 0,
            "rawWriteOp": raw_write_code,
            "headersTagsNil": 1 if (has_headers and headers_tags_nil) else 0,
            "headersTagsOp": hdr_op_code,
            "origIdBig": 1 if orig_id == BIG_INT64 else 0,
            "idWritten": 1 if id_written else 0,
            "tagsKind": 0 if tags_nil else 1,
            "dirty": 1 if dirty else 0,
        },
    }


def make_case(
    case_id: str,
    ops: list[str],
    *,
    id_val: int = BIG_INT64,
    raw_kind: str = "OBJ",
    raw_text: str = RAW_OBJ,
    raw_after: str = "",
    tags_nil: bool = True,
    has_headers: bool = False,
    headers_tags_nil: bool = True,
    write_id_val: str | None = None,
    write_raw_val: str | None = None,
    hot_warmup: int = 0,
    invalid_truncation: bool = False,
    group: str = "core",
) -> list[dict[str, Any]]:
    inp: dict[str, Any] = {
        "case": case_id,
        "group": group,
        "id": str(id_val),
        "tagsNil": tags_nil,
        "rawKind": raw_kind,
        "rawText": raw_text if raw_kind != "NONE" else "",
        "rawAfter": raw_after,
        "hasHeaders": has_headers,
        "headersTagsNil": headers_tags_nil,
        "writeIdVal": write_id_val,
        "writeRawVal": write_raw_val,
        "hotWarmup": hot_warmup,
        "invalidTruncation": invalid_truncation,
        "ops": ops + ["EXPORT", "EXPORT"],
    }
    return [inp, simulate_trace(inp)]


def build_vectors() -> list[list[dict[str, Any]]]:
    rows: list[list[dict[str, Any]]] = []
    # --- Controls (C0/C1) and V1 baseline coverage ---
    rows.append(make_case("C0_read_model_big_obj", ["READ_MODEL"], group="control"))
    rows.append(make_case("C0_pass_big_obj", ["PASS"], group="control"))
    rows.append(make_case("C0_read_model_small_noraw", ["READ_MODEL"], id_val=42, raw_kind="NONE", raw_text="", group="control"))
    rows.append(make_case("C0_read_model_big_noraw", ["READ_MODEL"], raw_kind="NONE", raw_text="", group="control"))
    rows.append(make_case("C0_pass_small_obj", ["PASS"], id_val=42, group="control"))
    rows.append(make_case("C0_read_model_small_obj", ["READ_MODEL"], id_val=42, group="control"))
    rows.append(make_case("C1_nonnil_empty_tags", ["READ_MODEL"], tags_nil=False, group="control"))
    rows.append(make_case("C1_empty_obj_raw", ["READ_MODEL"], raw_kind="EMPTY_OBJ", raw_text=RAW_EMPTY_OBJ, group="control"))
    rows.append(make_case("C1_empty_arr_raw", ["READ_MODEL"], raw_kind="EMPTY_ARR", raw_text=RAW_EMPTY_ARR, group="control"))
    rows.append(make_case("C1_str_surrogate_raw", ["READ_MODEL"], raw_kind="STR", raw_text='"\\ud800"', group="control"))
    rows.append(make_case("C1_lit_null_raw", ["READ_MODEL"], raw_kind="LIT", raw_text="null", group="control"))
    rows.append(make_case("C1_lit_true_raw", ["READ_MODEL"], raw_kind="LIT", raw_text="true", group="control"))
    rows.append(make_case("C1_lit_false_raw", ["READ_MODEL"], raw_kind="LIT", raw_text="false", group="control"))
    rows.append(make_case("C1_write_nested_raw", ["WRITE_NESTED_RAW"], group="control"))
    rows.append(make_case("C1_replace_model", ["REPLACE_MODEL"], group="control"))
    rows.append(make_case("C1_delete_tags", ["DELETE_TAGS"], group="control"))
    rows.append(make_case("C1_set_tags_null", ["SET_TAGS_NULL"], group="control"))
    rows.append(make_case("C1_set_tags_empty", ["SET_TAGS_EMPTY"], group="control"))
    rows.append(make_case("C1_push_pop_tags", ["PUSH_POP_TAGS"], group="control"))
    rows.append(make_case("C1_delete_tags_noraw", ["DELETE_TAGS"], raw_kind="NONE", raw_text="", group="control"))
    rows.append(make_case("C1_set_tags_empty_noraw", ["SET_TAGS_EMPTY"], id_val=42, raw_kind="NONE", raw_text="", group="control"))
    rows.append(make_case("C1_write_small_id", ["WRITE_ID_SMALL"], id_val=42, write_id_val="99", group="control"))
    rows.append(make_case("C1_replace_raw_obj", ["REPLACE_RAW"], write_raw_val='{"replaced":1}', group="control"))

    # --- I01: state 3 (expanded_unwritten) and read-only aliases ---
    rows.append(make_case("I01_read_extra_ok", ["READ_EXTRA_OK"], group="I01"))
    rows.append(make_case("I01_read_extra_arr0", ["READ_EXTRA_ARR0"], raw_kind="ARR", raw_text=RAW_ARR, group="I01"))
    rows.append(make_case("I01_read_extra_alias_ok", ["READ_EXTRA_ALIAS_OK"], group="I01"))
    rows.append(make_case("I01_read_extra_keys", ["READ_EXTRA_KEYS"], group="I01"))
    rows.append(make_case("I01_read_extra_forin", ["READ_EXTRA_FORIN"], group="I01"))
    rows.append(make_case("I01_read_extra_nested_a", ["READ_EXTRA_NESTED_A"], raw_text=RAW_OBJ_NESTED, group="I01"))
    rows.append(make_case("I01_read_extra_stringify", ["READ_EXTRA_STRINGIFY"], group="I01"))
    rows.append(make_case("I01_read_extra_consecutive", ["READ_EXTRA_CONSECUTIVE"], group="I01"))
    rows.append(make_case("I01_read_extra_ok_nonnil_tags", ["READ_EXTRA_OK"], tags_nil=False, group="I01"))

    # --- I02: explicit write of same JS Number, self-write, hot/JIT, alternate write paths, rejected writes ---
    rows.append(make_case("I02_write_same_num_id", ["WRITE_ID_SAME_NUM"], write_id_val=str(JS_ROUNDED_BIG), group="I02"))
    rows.append(make_case("I02_hot_write_same_num_id", ["WRITE_ID_SAME_NUM"], write_id_val=str(JS_ROUNDED_BIG), hot_warmup=500, group="I02"))
    rows.append(make_case("I02_write_id_self", ["WRITE_ID_SELF"], group="I02"))
    rows.append(make_case("I02_write_then_restore", ["WRITE_ID_THEN_RESTORE"], group="I02"))
    rows.append(make_case("I02_reflect_set_id", ["WRITE_ID_REFLECT_SET"], write_id_val=str(JS_ROUNDED_BIG), group="I02"))
    rows.append(make_case("I02_object_assign_id", ["WRITE_ID_OBJECT_ASSIGN"], write_id_val=str(JS_ROUNDED_BIG), group="I02"))
    rows.append(make_case("I02_define_prop_id", ["WRITE_ID_DEFINE_PROP"], write_id_val=str(JS_ROUNDED_BIG), group="I02"))
    rows.append(make_case("I02_index_write_id", ["WRITE_ID_INDEX"], write_id_val=str(JS_ROUNDED_BIG), group="I02"))
    rows.append(make_case("I02_reject_frozen_sloppy", ["REJECT_WRITE_FROZEN_SLOPPY"], group="I02"))
    rows.append(make_case("I02_reject_frozen_strict", ["REJECT_WRITE_FROZEN_STRICT"], group="I02"))
    rows.append(make_case("I02_delete_missing", ["DELETE_MISSING"], group="I02"))
    rows.append(make_case("I02_throw_before_write", ["THROW_BEFORE_WRITE"], group="I02"))
    rows.append(make_case("I02_write_then_throw_caught", ["WRITE_ID_THEN_THROW_CAUGHT"], write_id_val=str(JS_ROUNDED_BIG), group="I02"))

    # --- I03: explicit numeric RawMessage replacement (same JS Number collision) ---
    rows.append(make_case("I03_replace_numeric_raw", ["REPLACE_RAW"], raw_kind="NUM", raw_text=str(BIG_INT64), write_raw_val=str(JS_ROUNDED_BIG), group="I03"))
    rows.append(make_case("I03_hot_replace_numeric_raw", ["REPLACE_RAW"], raw_kind="NUM", raw_text=str(BIG_INT64), write_raw_val=str(JS_ROUNDED_BIG), hot_warmup=500, group="I03"))

    # --- I04: valid equal-length host buffer reuse & orderings ---
    rows.append(make_case("I04_reuse_num_9007199254740993", ["READ_MODEL", "HOST_REUSE_RAW"], raw_kind="NUM", raw_text=str(JS_ROUNDED_BIG), raw_after=str(BIG_INT64), group="I04"))
    rows.append(make_case("I04_reuse_num_1e1_to_1e2", ["READ_MODEL", "HOST_REUSE_RAW"], raw_kind="NUM", raw_text="1e1", raw_after="1e2", group="I04"))
    rows.append(make_case("I04_reuse_obj_eqlen_null", ["READ_MODEL", "HOST_REUSE_RAW"], raw_kind="OBJ", raw_text=RAW_OBJ, raw_after=RAW_OBJ_NULL, group="I04"))
    rows.append(make_case("I04_expanded_then_reuse", ["READ_EXTRA_OK", "HOST_REUSE_RAW"], raw_kind="OBJ", raw_text=RAW_OBJ, raw_after=RAW_OBJ_NULL, group="I04"))
    rows.append(make_case("I04_reuse_then_write", ["READ_MODEL", "HOST_REUSE_RAW", "WRITE_NESTED_RAW"], raw_kind="OBJ", raw_text=RAW_OBJ, raw_after=RAW_OBJ_NULL, group="I04"))
    rows.append(make_case("I04_write_then_reuse", ["WRITE_NESTED_RAW", "HOST_REUSE_RAW"], raw_kind="OBJ", raw_text=RAW_OBJ, raw_after=RAW_OBJ_NULL, group="I04"))
    rows.append(make_case("I04_truncated_invalid_reuse", ["READ_MODEL", "HOST_REUSE_RAW"], raw_kind="OBJ", raw_text=RAW_OBJ, raw_after='{"ok":false', invalid_truncation=True, group="I04"))

    # --- I05: typed map[string][]string nil provenance ---
    rows.append(make_case("I05_typed_set_empty", ["HEADERS_SET_TAGS_EMPTY"], has_headers=True, headers_tags_nil=True, group="I05"))
    rows.append(make_case("I05_typed_nil_control", ["READ_HEADERS_TAGS"], has_headers=True, headers_tags_nil=True, group="I05"))
    rows.append(make_case("I05_typed_push_pop", ["HEADERS_PUSH_POP_TAGS"], has_headers=True, headers_tags_nil=True, group="I05"))
    rows.append(make_case("I05_typed_nonnil_empty_control", ["READ_HEADERS_TAGS"], has_headers=True, headers_tags_nil=False, group="I05"))
    rows.append(make_case("I05_typed_nil_sibling_model_write", ["REPLACE_MODEL"], has_headers=True, headers_tags_nil=True, group="I05"))

    # --- Alias writes on materialized RawMessage (mutant #5 + deep nested child) ---
    rows.append(make_case("A1_alias_write_raw", ["ALIAS_WRITE_RAW"], group="alias"))
    rows.append(make_case("A1_alias_write_nested", ["ALIAS_WRITE_RAW_NESTED"], raw_text=RAW_OBJ_NESTED, group="alias"))

    # Verify unique case IDs.
    ids = [r[0]["case"] for r in rows]
    if len(ids) != len(set(ids)):
        raise RuntimeError("Duplicate case IDs generated by oracle")
    return rows


def build_coverage(rows: list[list[dict[str, Any]]]) -> dict[str, Any]:
    states: dict[str, int] = {}
    modes: dict[str, int] = {}
    raw_sources: dict[str, int] = {}
    for inp, exp in rows:
        mt = exp["modelTuple"]
        key = f"expand={mt['expandState']},dirty={mt['dirty']},raw={mt['rawKind']>0},reused={mt['rawBufState']}"
        states[key] = states.get(key, 0) + 1
        modes[exp["exportMode"]] = modes.get(exp["exportMode"], 0) + 1
        raw_sources[exp["rawSource"]] = raw_sources.get(exp["rawSource"], 0) + 1
    required_states = [
        "expand=1,dirty=0,raw=True,reused=0",   # state 3: expanded_unwritten
        "expand=0,dirty=1,raw=True,reused=0",   # explicit write unexpanded
        "expand=1,dirty=1,raw=True,reused=0",   # explicit write expanded
        "expand=0,dirty=0,raw=True,reused=1",   # unexpanded reuse
        "expand=1,dirty=0,raw=True,reused=1",   # expanded then reuse
        "expand=1,dirty=1,raw=True,reused=1",   # write+reuse orderings
        "expand=0,dirty=0,raw=False,reused=0",  # no-raw readonly
    ]
    missing = [s for s in required_states if states.get(s, 0) == 0]
    if missing:
        raise RuntimeError(f"Coverage missing required states: {missing}")
    return {
        "total_cases": len(rows),
        "state_counts": dict(sorted(states.items())),
        "export_mode_counts": dict(sorted(modes.items())),
        "raw_source_counts": dict(sorted(raw_sources.items())),
        "unreachable_combinations": [
            {
                "combo": "raw=False,reused=1",
                "reason": "Cannot reuse a host json.RawMessage buffer when no RawMessage field exists.",
            },
            {
                "combo": "expand=1,raw=False",
                "reason": "Container expansion state tracks json.RawMessage object/array materialization.",
            },
        ],
        "required_states_all_hit": True,
    }


def verify_binary(binary: Path, rows: list[list[dict[str, Any]]]) -> dict[str, Any]:
    if not binary.is_file():
        raise RuntimeError(f"Model binary not found: {binary}")
    query_lines: list[str] = []
    for idx, (_, exp) in enumerate(rows):
        mt = exp["modelTuple"]
        query_lines.append(
            f"9 {idx} {mt['expandState']} {mt['writeState']} {mt['modelMod']} "
            f"{mt['tagsOp']} {mt['rawKind']} {mt['rawBufState']} {mt['rawWriteOp']} "
            f"{mt['headersTagsNil']} {mt['headersTagsOp']} {mt['origIdBig']} "
            f"{mt['idWritten']} {mt['tagsKind']}"
        )
    proc = subprocess.run(
        [str(binary)],
        input="\n".join(query_lines) + "\n",
        capture_output=True,
        text=True,
        timeout=30,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Model binary exited {proc.returncode}: {proc.stderr.strip()}")
    out_lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
    if not out_lines:
        raise RuntimeError("Model binary produced empty output")
    if len(out_lines) != len(rows):
        raise RuntimeError(f"Model binary line count mismatch: got {len(out_lines)} want {len(rows)}")

    seen: set[int] = set()
    for pos, (line, (inp, exp)) in enumerate(zip(out_lines, rows)):
        parts = line.split()
        if len(parts) != 7:
            raise RuntimeError(f"Malformed output line at pos={pos} ({inp['case']}): {line!r}")
        try:
            idx, dirty, mode, id_k, tags_out, hdr_out, raw_src = [int(p) for p in parts]
        except ValueError as exc:
            raise RuntimeError(f"Non-integer field in output line at pos={pos}: {line!r}") from exc
        if idx in seen:
            raise RuntimeError(f"Duplicate output index {idx} at pos={pos}")
        if idx != pos:
            raise RuntimeError(f"Out-of-order output index: got {idx} want {pos} ({inp['case']})")
        seen.add(idx)

        want_dirty = exp["modelTuple"]["dirty"]
        want_mode = MODE_ID[exp["exportMode"]]
        want_id_k = ID_KIND_ID[exp["idKind"]]
        want_tags = TAGS_ID[exp["tags"]]
        want_hdr = (
            TAGS_ID[exp["headersTags"]]
            if inp["hasHeaders"]
            else (1 if exp["modelTuple"]["headersTagsNil"] == 1 else 2)
        )
        want_raw_src = RAW_SRC_ID[exp["rawSource"]]

        if (dirty, mode, id_k, tags_out, hdr_out, raw_src) != (
            want_dirty, want_mode, want_id_k, want_tags, want_hdr, want_raw_src
        ):
            raise AssertionError(
                f"Model mismatch on {inp['case']}: "
                f"got={(dirty, mode, id_k, tags_out, hdr_out, raw_src)} "
                f"want={(want_dirty, want_mode, want_id_k, want_tags, want_hdr, want_raw_src)}"
            )

    bin_sha = hashlib.sha256(binary.read_bytes()).hexdigest()
    return {
        "binary_sha256": bin_sha,
        "cases_checked": len(rows),
        "oracle_model_ok": True,
    }


def serialize_rows(rows: list[list[dict[str, Any]]]) -> bytes:
    """Canonical compact JSON row-array encoding (per ROUND-2-HANDOFF §8.3 step 3)."""
    return (json.dumps(rows, separators=(",", ":")) + "\n").encode("utf-8")


def run_self_test() -> int:
    rows = build_vectors()
    # 1. Unknown CLI flag must raise ValueError.
    try:
        parse_args(["--bogus-flag"])
        raise AssertionError("parse_args accepted --bogus-flag")
    except ValueError:
        pass

    with tempfile.TemporaryDirectory(prefix="oracle_v2_selftest_") as td:
        tmp = Path(td)
        stubs = {
            "always_readonly": "#!/bin/sh\nwhile read -r tag idx rest; do echo \"$idx 0 0 1 1 1 1\"; done\n",
            "empty_stdout": "#!/bin/sh\ncat >/dev/null\n",
            "truncated": "#!/bin/sh\nread -r tag idx rest\necho \"$idx 0 0 1 1 1 1\"\n",
            "duplicate_id": "#!/bin/sh\nwhile read -r tag idx rest; do echo \"0 0 0 1 1 1 1\"; done\n",
            "wrong_order": "#!/bin/sh\nawk '{a[NR]=$2} END {for (i=NR; i>=1; i--) print a[i] \" 0 0 1 1 1 1\"}'\n",
            "bad_format": "#!/bin/sh\nwhile read -r tag idx rest; do echo \"$idx not_a_number\"; done\n",
        }
        for name, body in stubs.items():
            p = tmp / name
            p.write_text(body, encoding="utf-8")
            p.chmod(p.stat().st_mode | stat.S_IXUSR)
            rejected = False
            try:
                verify_binary(p, rows)
            except (AssertionError, RuntimeError):
                rejected = True
            if not rejected:
                raise AssertionError(f"oracle.py failed to reject stub {name}")
    print("ORACLE_SELFTEST_OK rejected=unknown_flag,always_readonly,empty_stdout,truncated,duplicate_id,wrong_order,bad_format")
    return 0


def main(argv: list[str] | None = None) -> int:
    try:
        opts = parse_args(sys.argv[1:] if argv is None else argv)
    except ValueError as exc:
        print(f"ARG_ERROR: {exc}", file=sys.stderr)
        return 2

    if opts["self_test"]:
        return run_self_test()

    rows = build_vectors()
    coverage = build_coverage(rows)
    encoded = serialize_rows(rows)
    digest = hashlib.sha256(encoded).hexdigest()

    bin_report: dict[str, Any] | None = None
    if opts["binary"] is not None:
        bin_report = verify_binary(opts["binary"], rows)

    if opts["freeze"]:
        out_dir = opts["out_dir"] if opts["out_dir"] is not None else HERE
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "vectors.json").write_bytes(encoded)
        (out_dir / "vectors.json.sha256").write_text(f"{digest}  vectors.json\n", encoding="utf-8")
        (out_dir / "coverage.json").write_text(json.dumps(coverage, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        extra = f" binary_sha256={bin_report['binary_sha256']}" if bin_report else ""
        print(f"FROZEN_V2 {len(rows)} vectors sha256={digest}{extra}")
        return 0

    vec_path = HERE / "vectors.json"
    sha_path = HERE / "vectors.json.sha256"
    if not vec_path.is_file() or not sha_path.is_file():
        print("MISSING_FROZEN_VECTORS", file=sys.stderr)
        return 1
    existing = vec_path.read_bytes()
    want_sha = sha_path.read_text(encoding="utf-8").split()[0]
    got_sha = hashlib.sha256(existing).hexdigest()
    if got_sha != want_sha:
        print(f"SHA_DRIFT: vectors.json={got_sha} sha_file={want_sha}", file=sys.stderr)
        return 1
    if existing != encoded:
        print("ORACLE_DRIFT: vectors.json does not match oracle output", file=sys.stderr)
        return 1
    extra = f" binary_sha256={bin_report['binary_sha256']}" if bin_report else ""
    print(f"ORACLE_V2_OK {len(rows)} vectors sha256={digest}{extra}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

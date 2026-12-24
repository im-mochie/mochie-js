#!/usr/bin/env python3
"""Independent Python oracle for mochie-js Round-2 BUD1 (host_budgets).

Computes expected AppendJSON byte-limit outcomes and ToGo node counts strictly
from the specification counting table (root=1, each value slot=1, empty
containers=1, keys=0 nodes / UTF-8 bytes only, shared/cyclic refs=1 node with
no re-expansion, limit 0=unlimited, N-1/N/N+1 monotonicity).
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
from typing import Any

HERE = Path(__file__).resolve().parent

KIND_ID = {
    "SCALAR": 0,
    "EMPTY_CONTAINER": 1,
    "MAP_OR_STRUCT": 2,
    "ARRAY_OR_SLICE": 3,
}
APPEND_OUTCOME = {0: "OK_WRITE", 1: "ERR_OUTPUT_LIMIT", 2: "ERR_LOSSY_STRICT"}
LIMIT_OUTCOME = {0: "ALLOW", 1: "ERR_OUTPUT_LIMIT"}


def parse_args(argv: list[str]) -> dict[str, Any]:
    opts: dict[str, Any] = {"freeze": False, "binary": None, "out_dir": None, "self_test": False}
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--freeze":
            opts["freeze"] = True
            i += 1
        elif a == "--self-test":
            opts["self_test"] = True
            i += 1
        elif a == "--binary":
            if i + 1 >= len(argv) or argv[i + 1].startswith("--"):
                raise ValueError("--binary requires a path")
            opts["binary"] = Path(argv[i + 1])
            i += 2
        elif a == "--out-dir":
            if i + 1 >= len(argv) or argv[i + 1].startswith("--"):
                raise ValueError("--out-dir requires a path")
            opts["out_dir"] = Path(argv[i + 1])
            i += 2
        else:
            raise ValueError(f"Unknown argument: {a}")
    if opts["out_dir"] is not None and not opts["freeze"]:
        raise ValueError("--out-dir requires --freeze")
    if opts["self_test"] and (opts["freeze"] or opts["binary"] is not None or opts["out_dir"] is not None):
        raise ValueError("--self-test cannot be combined with other flags")
    return opts


def count_graph_nodes(shape: str) -> tuple[int, int, int, int]:
    """Return (kind_id, direct_children, descendant_nodes, total_nodes) independently."""
    table = {
        "scalar_int": (0, 0, 0),
        "empty_arr": (1, 0, 0),
        "empty_obj": (1, 0, 0),
        "two_empty_arrays": (3, 2, 2),      # root(1) + [](1) + [](1) = 3
        "two_empty_strings": (3, 2, 2),     # root(1) + ""(1) + ""(1) = 3
        "map_one_kv": (2, 1, 1),            # root(1) + "b"(1) = 2 (key "a" = 0 nodes!)
        "map_two_kv": (2, 2, 2),            # root(1) + 1(1) + 2(1) = 3
        "map_empty_children": (2, 2, 2),    # root(1) + [](1) + {}(1) = 3
        "shared_two_elem_arr": (3, 2, 4),   # root(1) + [1,2](3) + seen_ref(1) = 5
        "cyclic_map_one_bool": (2, 2, 2),   # root(1) + true(1) + self_ref(1) = 3
        "cyclic_slice_self": (3, 1, 1),     # root(1) + self_ref(1) = 2
        "struct_two_fields": (2, 2, 2),     # root(1) + f1(1) + f2(1) = 3
        "typed_list_two_items": (2, 1, 3),  # root(1) + slice(1) + "x"(1) + "y"(1) = 4
        "typed_list_nil": (2, 1, 1),        # root(1) + nil(1) = 2
    }
    if shape not in table:
        raise ValueError(f"Unknown shape: {shape!r}")
    k, cc, cn = table[shape]
    return k, cc, cn, 1 + cn


def eval_append(inp: dict[str, Any]) -> dict[str, Any]:
    prefix = inp["prefix"]
    val_kind = inp["valueKind"]
    max_b = int(inp["maxBytes"])
    strict = bool(inp["strict"])
    # Exact UTF-8 bytes emitted by the serialized value itself (prefix never counted).
    emitted_map = {
        "null": (True, "null"),
        "undefined": (False, "null"),
        "fn": (False, "null"),
        "symbol": (False, "null"),
        "toJSON_undefined": (False, "null"),
        "int_123": (True, "123"),
        "utf8_zh": (True, '"中"'),       # 5 UTF-8 bytes: '"' + 3 + '"'
        "escaped_quote": (True, '"\\""'), # 4 UTF-8 bytes: '"' + '\' + '"' + '"'
    }
    ok, text = emitted_map[val_kind]
    added_bytes = len(text.encode("utf-8"))
    if strict and not ok:
        outcome = "ERR_LOSSY_STRICT"
        out_str = prefix
    elif max_b > 0 and added_bytes > max_b:
        outcome = "ERR_OUTPUT_LIMIT"
        out_str = prefix
    else:
        outcome = "OK_WRITE"
        out_str = prefix + text
    return {
        "outcome": outcome,
        "output": out_str,
        "addedBytes": added_bytes,
        "limitErr": outcome == "ERR_OUTPUT_LIMIT",
        "modelQuery": f"1 {{idx}} {max_b} {1 if ok else 0} {added_bytes} {1 if strict else 0}",
        "modelWant": f"{{idx}} {0 if outcome == 'OK_WRITE' else (1 if outcome == 'ERR_OUTPUT_LIMIT' else 2)}",
    }


def eval_node(inp: dict[str, Any]) -> dict[str, Any]:
    max_n = int(inp["maxNodes"])
    shape = inp["shape"]
    k, cc, cn, total = count_graph_nodes(shape)
    limit_err = max_n > 0 and total > max_n
    return {
        "outcome": "ERR_OUTPUT_LIMIT" if limit_err else "ALLOW",
        "nodes": total,
        "limitErr": limit_err,
        "modelQuery": f"2 {{idx}} {max_n} {k} {cc} {cn} 0",
        "modelWant": f"{{idx}} {total} {1 if limit_err else 0}",
    }


def build_vectors() -> list[list[dict[str, Any]]]:
    rows: list[list[dict[str, Any]]] = []

    def add_append(cid: str, prefix: str, value_kind: str, max_b: int, strict: bool = False, queued_job: bool = False, spare_cap: bool = False) -> None:
        inp = {
            "case": cid,
            "op": "APPEND_JSON",
            "prefix": prefix,
            "valueKind": value_kind,
            "maxBytes": max_b,
            "strict": strict,
            "queuedJob": queued_job,
            "spareCap": spare_cap,
        }
        rows.append([inp, eval_append(inp)])

    def add_node(cid: str, source: str, shape: str, max_n: int) -> None:
        inp = {
            "case": cid,
            "op": "TO_GO_NODES",
            "source": source,
            "shape": shape,
            "maxNodes": max_n,
        }
        rows.append([inp, eval_node(inp)])

    # B01: null, undefined, fn, symbol, toJSON->undefined at max=0, 3, 4, 5
    for vk in ("null", "undefined", "fn", "symbol", "toJSON_undefined"):
        for mb in (0, 3, 4, 5):
            add_append(f"B01_{vk}_max{mb}", "p:", vk, mb)
    add_append("B01_int123_max3", "p:", "int_123", 3)
    add_append("B01_int123_max2", "p:", "int_123", 2)
    add_append("B01_utf8_zh_max4", "p:", "utf8_zh", 4)
    add_append("B01_utf8_zh_max5", "p:", "utf8_zh", 5)
    add_append("B01_escaped_quote_max3", "p:", "escaped_quote", 3)
    add_append("B01_escaped_quote_max4", "p:", "escaped_quote", 4)
    add_append("B01_undefined_strict_max3", "p:", "undefined", 3, strict=True)
    add_append("B01_toJSON_undef_queued_max3", "p:", "toJSON_undefined", 3, queued_job=True)
    add_append("B01_toJSON_undef_queued_max4", "p:", "toJSON_undefined", 4, queued_job=True)
    add_append("B01_undefined_spare_cap_max3", "p:", "undefined", 3, spare_cap=True)

    # B02: [[],[]] = 3 nodes across Go and JS (N-1=2, N=3, N+1=4, plus 1 and 0)
    for src in ("go_any_two_arrays", "js_two_arrays"):
        for mn in (0, 1, 2, 3, 4):
            add_node(f"B02_{src}_max{mn}", src, "two_empty_arrays", mn)

    # B03: {"a":"b"} = 2 nodes consistently across JS, dynamic map, typed map, named map, dict obj
    for src in ("js_obj_kv", "js_dict_obj_kv", "go_dyn_map_kv", "go_str_map_kv", "go_named_map_kv"):
        for mn in (0, 1, 2, 3):
            add_node(f"B03_{src}_max{mn}", src, "map_one_kv", mn)

    # Additional value shapes (N-1, N, N+1, 0): empty containers, strings, struct, typed list, shared, cyclic
    for src, shape, n in (
        ("go_empty_arr", "empty_arr", 1),
        ("go_empty_obj", "empty_obj", 1),
        ("js_empty_arr", "empty_arr", 1),
        ("js_empty_obj", "empty_obj", 1),
        ("go_two_strings", "two_empty_strings", 3),
        ("go_map_empty_children", "map_empty_children", 3),
        ("go_struct_two_fields", "struct_two_fields", 3),
        ("go_typed_list_two", "typed_list_two_items", 4),
        ("go_typed_list_nil", "typed_list_nil", 2),
        ("js_shared_arr", "shared_two_elem_arr", 5),
        ("go_shared_arr", "shared_two_elem_arr", 5),
        ("js_cyclic_map", "cyclic_map_one_bool", 3),
        ("go_cyclic_map", "cyclic_map_one_bool", 3),
        ("go_cyclic_slice", "cyclic_slice_self", 2),
    ):
        for mn in (0, max(1, n - 1), n, n + 1):
            cid = f"S_{src}_max{mn}"
            if any(r[0]["case"] == cid for r in rows):
                continue
            add_node(cid, src, shape, mn)

    ids = [r[0]["case"] for r in rows]
    if len(ids) != len(set(ids)):
        raise RuntimeError("Duplicate case IDs")
    return rows


def verify_binary(binary: Path, rows: list[list[dict[str, Any]]]) -> dict[str, Any]:
    if not binary.is_file():
        raise RuntimeError(f"Model binary not found: {binary}")
    queries = [exp["modelQuery"].format(idx=i) for i, (_, exp) in enumerate(rows)]
    # Also exercise cycle_step (tag 3) and entry_bytes (tag 4).
    extra_start = len(queries)
    extra = [
        (f"3 {extra_start} 1 100", f"{extra_start} 0"),
        (f"3 {extra_start + 1} 0 0", f"{extra_start + 1} 1"),
        (f"3 {extra_start + 2} 0 5", f"{extra_start + 2} 2"),
        (f"4 {extra_start + 3} 10 8", f"{extra_start + 3} 18"),
    ]
    all_q = queries + [q for q, _ in extra]
    wants = [exp["modelWant"].format(idx=i) for i, (_, exp) in enumerate(rows)] + [w for _, w in extra]

    proc = subprocess.run([str(binary)], input="\n".join(all_q) + "\n", capture_output=True, text=True, timeout=30)
    if proc.returncode != 0:
        raise RuntimeError(f"Model binary exited {proc.returncode}: {proc.stderr.strip()}")
    out_lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
    if not out_lines:
        raise RuntimeError("Model binary produced empty output")
    if len(out_lines) != len(wants):
        raise RuntimeError(f"Line count mismatch: got {len(out_lines)} want {len(wants)}")
    for pos, (got, want) in enumerate(zip(out_lines, wants)):
        if got != want:
            label = rows[pos][0]["case"] if pos < len(rows) else f"extra_{pos}"
            raise AssertionError(f"Model mismatch on {label}: got={got!r} want={want!r}")
    return {"binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(), "cases_checked": len(wants)}


def serialize_rows(rows: list[list[dict[str, Any]]]) -> bytes:
    return (json.dumps(rows, separators=(",", ":")) + "\n").encode("utf-8")


def run_self_test() -> int:
    rows = build_vectors()
    try:
        parse_args(["--unknown"])
        raise AssertionError("accepted --unknown")
    except ValueError:
        pass
    with tempfile.TemporaryDirectory(prefix="budget_oracle_st_") as td:
        for name, body in {
            "always_allow": "#!/bin/sh\nwhile read -r tag idx rest; do echo \"$idx 0\"; done\n",
            "empty": "#!/bin/sh\ncat >/dev/null\n",
            "truncated": "#!/bin/sh\nread -r tag idx rest\necho \"$idx 0\"\n",
        }.items():
            p = Path(td) / name
            p.write_text(body, encoding="utf-8")
            p.chmod(p.stat().st_mode | stat.S_IXUSR)
            rejected = False
            try:
                verify_binary(p, rows)
            except (AssertionError, RuntimeError):
                rejected = True
            assert rejected, f"failed to reject {name}"
    print("BUDGET_ORACLE_SELFTEST_OK rejected=unknown_flag,always_allow,empty,truncated")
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
    encoded = serialize_rows(rows)
    digest = hashlib.sha256(encoded).hexdigest()
    bin_rep = verify_binary(opts["binary"], rows) if opts["binary"] is not None else None
    if opts["freeze"]:
        out_dir = opts["out_dir"] if opts["out_dir"] is not None else HERE
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "vectors.json").write_bytes(encoded)
        (out_dir / "vectors.json.sha256").write_text(f"{digest}  vectors.json\n", encoding="utf-8")
        extra = f" binary_sha256={bin_rep['binary_sha256']}" if bin_rep else ""
        print(f"FROZEN_BUDGETS {len(rows)} vectors sha256={digest}{extra}")
        return 0
    vec_p = HERE / "vectors.json"
    sha_p = HERE / "vectors.json.sha256"
    if not vec_p.is_file() or not sha_p.is_file():
        print("MISSING_FROZEN_VECTORS", file=sys.stderr)
        return 1
    existing = vec_p.read_bytes()
    if hashlib.sha256(existing).hexdigest() != sha_p.read_text(encoding="utf-8").split()[0]:
        print("SHA_DRIFT", file=sys.stderr)
        return 1
    if existing != encoded:
        print("ORACLE_DRIFT", file=sys.stderr)
        return 1
    print(f"ORACLE_BUDGETS_OK {len(rows)} vectors sha256={digest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

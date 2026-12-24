#!/usr/bin/env python3
"""Run Rattle/AnTT formal proof, negative controls, and strict oracle comparison for host_budgets."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Any

HERE = Path(__file__).resolve().parent
CRATE = "host_budgets"
ESCAPE_RE = re.compile(
    r"(^|[^A-Za-z0-9_])(admit|admitted|sorry|axiom|postulate|unproved|unchecked|assume|partial|unsafe|extern|proved)([^A-Za-z0-9_]|$)",
    re.IGNORECASE,
)

NEGATIVE_CONTROLS = [
    {
        "id": "nc01_skip_fallback_null_bytes",
        "fn": "append_json_check",
        "old": "        if (max_bytes > 0) & (max_bytes < 4) {\n            1",
        "new": "        if (max_bytes > 0) & (max_bytes < 0) {\n            1",
    },
    {
        "id": "nc02_skip_empty_container_node",
        "fn": "value_node_count",
        "old": "    } else if (kind == 0) | (kind == 1) {\n        1",
        "new": "    } else if (kind == 0) | (kind == 1) {\n        kind",
    },
    {
        "id": "nc03_double_count_map_keys",
        "fn": "value_node_count",
        "old": "    } else {\n        1 + child_nodes\n    }",
        "new": "    } else {\n        1 + child_nodes + child_count\n    }",
    },
    {
        "id": "nc04_reexpand_shared_value",
        "fn": "value_node_count",
        "old": "    if already_seen == 1 {\n        1\n    } else if (kind == 0) | (kind == 1) {",
        "new": "    if already_seen == 1 {\n        1 + child_nodes\n    } else if (kind == 0) | (kind == 1) {",
    },
    {
        "id": "nc05_zero_limit_rejects",
        "fn": "check_limit",
        "old": "    if (max_limit > 0) & (used > max_limit) {",
        "new": "    if (max_limit == 0) | (used > max_limit) {",
    },
    {
        "id": "nc06_cycle_ignores_seen",
        "fn": "cycle_step",
        "old": "    if already_seen == 1 {\n        0",
        "new": "    if already_seen == 99 {\n        0",
    },
]


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_no_escapes(rattle_dir: Path) -> dict[str, str]:
    hashes: dict[str, str] = {}
    for rel in ("BUILD.bazel", "src/main.rt", "proofs/Lib.antt"):
        p = rattle_dir / rel
        txt = p.read_text(encoding="utf-8")
        m = ESCAPE_RE.search(txt)
        if m:
            raise RuntimeError(f"Forbidden proof escape token '{m.group(2)}' in {p}")
        hashes[rel] = sha256_file(p)
    return hashes


def bazel_prove(rattle_root: Path, src_dir: Path, crate: str) -> tuple[bool, str, Path | None]:
    pkg = Path(tempfile.mkdtemp(dir=rattle_root, prefix=f"mochie_{crate}_"))
    try:
        (pkg / "src").mkdir()
        (pkg / "proofs").mkdir()
        shutil.copy2(src_dir / "BUILD.bazel", pkg / "BUILD.bazel")
        shutil.copy2(src_dir / "src/main.rt", pkg / "src/main.rt")
        shutil.copy2(src_dir / "proofs/Lib.antt", pkg / "proofs/Lib.antt")
        cmd = ["bazel", "build", "--jobs=4", f"//{pkg.name}:{crate}"]
        try:
            proc = subprocess.run(cmd, cwd=rattle_root, capture_output=True, text=True, timeout=300)
        except subprocess.TimeoutExpired as exc:
            return False, f"INCONCLUSIVE_TIMEOUT: {exc}", None
        except FileNotFoundError as exc:
            return False, f"INCONCLUSIVE_TOOL_MISSING: {exc}", None
        out = (proc.stdout or "") + "\n" + (proc.stderr or "")
        if proc.returncode != 0:
            return False, out, None
        built = rattle_root / "bazel-bin" / pkg.name / crate
        if not built.is_file():
            return False, f"INCONCLUSIVE_MISSING_BINARY: {built}\n{out}", None
        dst = Path(tempfile.mkdtemp(prefix=f"bin_{crate}_")) / crate
        shutil.copy2(built, dst)
        dst.chmod(0o755)
        return True, out, dst
    finally:
        shutil.rmtree(pkg, ignore_errors=True)


def classify_antt_failure(fn_name: str, output: str) -> tuple[str, str]:
    if output.startswith("INCONCLUSIVE_"):
        return "INCONCLUSIVE", output.splitlines()[0]
    fn_marker = f"`{fn_name}`"
    for ln in output.splitlines():
        if fn_marker in ln and "doesn't prove" in ln:
            return "ANTT_PROOF_FAILURE", ln.strip()
    return "INCONCLUSIVE", (output.splitlines()[-1].strip() if output.strip() else "empty compiler output")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rattle-root", required=True)
    ap.add_argument("--out-dir", required=True)
    args = ap.parse_args()

    out_dir = Path(args.out_dir).expanduser().resolve()
    if out_dir.exists():
        print(f"REFUSING_OVERWRITE: {out_dir}", file=sys.stderr)
        return 2
    rattle_root = Path(args.rattle_root).expanduser().resolve()
    rattle_dir = HERE / "rattle" / CRATE
    hashes = check_no_escapes(rattle_dir)
    txt = (rattle_dir / "src/main.rt").read_text(encoding="utf-8")
    funcs = sum(1 for ln in txt.splitlines() if ln.strip() == "#[total]")
    ensures = sum(1 for ln in txt.splitlines() if ln.lstrip().startswith("ensures "))

    ok, out, model_bin = bazel_prove(rattle_root, rattle_dir, CRATE)
    if not ok or model_bin is None:
        print(f"PROOF_FAILED:\n{out}", file=sys.stderr)
        return 1
    print(f"PROVED {CRATE}: {funcs} functions, {ensures} postconditions, 0 escapes", flush=True)

    try:
        nc_results: list[dict[str, Any]] = []
        for nc in NEGATIVE_CONTROLS:
            if txt.count(nc["old"]) != 1:
                raise RuntimeError(f"NC {nc['id']} did not match uniquely")
            with tempfile.TemporaryDirectory(prefix=f"nc_{nc['id']}_") as td:
                tmp_dir = Path(td) / CRATE
                shutil.copytree(rattle_dir, tmp_dir)
                (tmp_dir / "src/main.rt").write_text(txt.replace(nc["old"], nc["new"], 1), encoding="utf-8")
                nc_ok, nc_out, nc_bin = bazel_prove(rattle_root, tmp_dir, CRATE)
                if nc_bin is not None:
                    shutil.rmtree(nc_bin.parent, ignore_errors=True)
                if nc_ok:
                    raise RuntimeError(f"NEGATIVE CONTROL SURVIVED: {nc['id']}")
                kind, diag = classify_antt_failure(nc["fn"], nc_out)
                if kind != "ANTT_PROOF_FAILURE":
                    raise RuntimeError(f"INCONCLUSIVE NC {nc['id']}: {kind}: {diag}\n{nc_out[-800:]}")
                nc_results.append({"id": nc["id"], "fn": nc["fn"], "failure_kind": kind, "diagnostic": diag, "killed": True})
                print(f"  NC {nc['id']}: KILLED ({diag})", flush=True)

        oracle_py = HERE / "oracle.py"
        st = subprocess.run([sys.executable, "-B", str(oracle_py), "--self-test"], capture_output=True, text=True, timeout=30)
        if st.returncode != 0:
            raise RuntimeError(f"oracle --self-test failed: {st.stdout}\n{st.stderr}")
        print(st.stdout.strip(), flush=True)

        out_dir.mkdir(parents=True, exist_ok=False)
        fr = subprocess.run(
            [sys.executable, "-B", str(oracle_py), "--binary", str(model_bin), "--freeze", "--out-dir", str(out_dir)],
            capture_output=True, text=True, timeout=60,
        )
        if fr.returncode != 0:
            raise RuntimeError(f"oracle --binary --freeze failed: {fr.stdout}\n{fr.stderr}")
        print(fr.stdout.strip(), flush=True)

        vec_sha = (out_dir / "vectors.json.sha256").read_text(encoding="utf-8").split()[0]
        receipt = {
            "schema": "mochie-js.host_budgets.v1.proof",
            "status": "PROVED",
            "target": "mochie-js/host_budgets",
            "crate": CRATE,
            "total_functions": funcs,
            "postconditions": ensures,
            "escapes": 0,
            "hashes": hashes,
            "oracle_sha256": sha256_file(oracle_py),
            "vectors_sha256": vec_sha,
            "model_binary_sha256": sha256_file(model_bin),
            "negative_controls": nc_results,
            "all_negative_controls_killed": True,
            "oracle_model_ok": True,
            "oracle_selftest_ok": True,
        }
        (out_dir / "proof_receipt.json").write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(f"WROTE_PROOF_RECEIPT {out_dir / 'proof_receipt.json'}", flush=True)
    finally:
        shutil.rmtree(model_bin.parent, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

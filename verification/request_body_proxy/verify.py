#!/usr/bin/env python3
"""Fail-closed verifier for mochie-js Round-2 F1 (request_body_proxy)."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
SPEC_VERSION = "request-body-proxy-v1.0"

EXPECTED_HASH_KEYS = {"BUILD.bazel", "proofs/Lib.antt", "src/main.rt"}
EXPECTED_TEST_NAMES = (
    "TestByteStreamTransferOwnership",
    "TestRequestBodyTransferAndMatrix",
    "TestRequestBodyTransferCancelPropagation",
    "TestRequestBodyProxyClosureAndUnlock",
    "TestRequestBodyDuplexAndModeValidation",
)
EXPECTED_MUTANT_IDS = {
    "m01_no_pipe_pull_only",
    "m02_drop_cancel_forward",
    "m03_ignore_has_init_duplex",
    "m04_allow_no_cors_new_stream",
    "m05_allow_keepalive_new_stream",
    "m06_allow_inherit_no_cors_stream",
    "m07_force_has_src_true",
    "m08_copy_bytes_flag",
    "m09_double_read_duplex",
    "m10_drop_error_reason",
}


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_frozen_design(d: Path) -> dict[str, Any]:
    receipt = json.loads((d / "proof_receipt.json").read_text(encoding="utf-8"))
    if receipt.get("status") != "PROVED" or receipt.get("escapes") != 0:
        raise RuntimeError(f"DESIGN_NOT_PROVED: {receipt.get('status')!r}")
    ncs = receipt.get("negative_controls")
    if not isinstance(ncs, list) or len(ncs) < 11 or not receipt.get("all_negative_controls_killed"):
        raise RuntimeError("NEGATIVE_CONTROLS_INCOMPLETE")
    for nc in ncs:
        if not nc.get("killed") or nc.get("failure_kind") != "ANTT_PROOF_FAILURE":
            raise RuntimeError(f"INVALID_NC: {nc!r}")
    hashes = receipt.get("hashes")
    if not isinstance(hashes, dict) or set(hashes.keys()) != EXPECTED_HASH_KEYS:
        raise RuntimeError(f"INVALID_RECEIPT_HASH_KEYS: {sorted((hashes or {}).keys())}")
    rattle_dir = d / "rattle" / "request_body_proxy"
    for rel, want in hashes.items():
        if sha256_file(rattle_dir / rel) != want:
            raise RuntimeError(f"DESIGN_DRIFT: {rel}")
    if sha256_file(d / "oracle.py") != receipt.get("oracle_sha256"):
        raise RuntimeError("DESIGN_DRIFT: oracle.py")
    vec_sha = sha256_file(d / "vectors.json")
    sha_txt = (d / "vectors.json.sha256").read_text(encoding="utf-8").split()[0]
    if vec_sha != sha_txt or vec_sha != receipt.get("vectors_sha256"):
        raise RuntimeError("VECTORS_SHA_MISMATCH")
    rows = json.loads((d / "vectors.json").read_text(encoding="utf-8"))
    if len(rows) != 96:
        raise RuntimeError(f"UNEXPECTED_VECTOR_COUNT: {len(rows)}")
    want_ids = [r[0]["case"] for r in rows]
    if len(set(want_ids)) != 96:
        raise RuntimeError("DUPLICATE_VECTOR_CASE_IDS")

    op = subprocess.run([sys.executable, "-B", str(d / "oracle.py")], capture_output=True, text=True, timeout=30)
    if op.returncode != 0 or '"ORACLE_OK"' not in op.stdout:
        raise RuntimeError(f"ORACLE_FAILED: {op.stdout}\n{op.stderr}")
    st = subprocess.run([sys.executable, "-B", str(d / "oracle.py"), "--self-test"], capture_output=True, text=True, timeout=30)
    if st.returncode != 0 or '"SELFTEST_OK"' not in st.stdout:
        raise RuntimeError(f"ORACLE_SELFTEST_FAILED: {st.stdout}\n{st.stderr}")

    sys.path.insert(0, str(d))
    try:
        import oracle as oracle_mod  # noqa: PLC0415
        _, oracle_rows, _ = oracle_mod.build_vectors()
    finally:
        if str(d) in sys.path:
            sys.path.remove(str(d))
    if oracle_rows != rows:
        raise RuntimeError("ORACLE_VECTOR_MISMATCH")

    return {
        "vectors_sha256": vec_sha,
        "design_vectors": len(rows),
        "want_ids": set(want_ids),
        "oracle": json.loads(op.stdout.strip().splitlines()[-1]),
        "oracle_selftest": json.loads(st.stdout.strip().splitlines()[-1]),
    }


def run_replay(target_repo: Path, d: Path, want_ids: set[str]) -> dict[str, Any]:
    rp = subprocess.run(
        [
            "go",
            "run",
            str(d / "replay.go"),
            "--vectors",
            str(d / "vectors.json"),
            "--sha256",
            str(d / "vectors.json.sha256"),
        ],
        cwd=target_repo,
        env={**os.environ, "GOWORK": "off"},
        capture_output=True,
        text=True,
        timeout=120,
    )
    if rp.returncode != 0:
        raise RuntimeError(f"REPLAY_FAILED:\n{rp.stdout}\n{rp.stderr}")
    rep = json.loads(rp.stdout)
    results = rep.get("results") or []
    got_ids = {r.get("case") for r in results}
    if (
        rep.get("schema") != "mochie-js.request_body_proxy.v1.replay"
        or rep.get("total") != len(want_ids)
        or rep.get("passed") != len(want_ids)
        or rep.get("failed") != 0
        or got_ids != want_ids
        or not all(r.get("ok") is True for r in results)
    ):
        raise RuntimeError(f"REPLAY_MISMATCH: total={rep.get('total')} passed={rep.get('passed')} failed={rep.get('failed')}")
    return {"total": rep["total"], "passed": rep["passed"], "failed": rep["failed"], "sha256": rep["sha256"]}


def main() -> int:
    target_repo = Path(os.environ.get("LEGION_TARGET_REPO", str(REPO))).resolve()
    d = target_repo / "verification" / "request_body_proxy"
    try:
        design = check_frozen_design(d)
        replay = run_replay(target_repo, d, design["want_ids"])

        gt = subprocess.run(
            ["go", "test", "-v", "-count=1", "./webapi", "-run", "^(TestByteStream|TestRequestBody)"],
            cwd=target_repo,
            env={**os.environ, "GOWORK": "off"},
            capture_output=True,
            text=True,
            timeout=120,
        )
        if gt.returncode != 0:
            raise RuntimeError(f"GO_TEST_FAILED:\n{gt.stdout}\n{gt.stderr}")
        missing_tests = [name for name in EXPECTED_TEST_NAMES if f"--- PASS: {name}" not in gt.stdout]
        if missing_tests:
            raise RuntimeError(f"MISSING_F1_TESTS: {missing_tests}")

        mut_proc = subprocess.run(
            [sys.executable, "-B", str(d / "mutants.py")],
            cwd=target_repo,
            env={**os.environ, "GOWORK": "off"},
            capture_output=True,
            text=True,
            timeout=800,
        )
        if mut_proc.returncode != 0:
            raise RuntimeError(f"MUTANTS_FAILED:\n{mut_proc.stdout}\n{mut_proc.stderr}")
        mut = json.loads(mut_proc.stdout)
        killed_ids = {r.get("id") for r in (mut.get("results") or []) if r.get("status") == "KILLED"}
        if (
            mut.get("status") != "OK"
            or mut.get("total") != len(EXPECTED_MUTANT_IDS)
            or mut.get("killed") != len(EXPECTED_MUTANT_IDS)
            or mut.get("survived") != 0
            or mut.get("invalid") != 0
            or killed_ids != EXPECTED_MUTANT_IDS
        ):
            raise RuntimeError(f"MUTANTS_INCOMPLETE: {mut}")

        out = {
            "schema": "mochie-js.request_body_proxy.v1.verify",
            "spec_version": SPEC_VERSION,
            "status": "PASS",
            "vectors_sha256": design["vectors_sha256"],
            "design_vectors": design["design_vectors"],
            "replay": replay,
            "oracle": design["oracle"],
            "oracle_selftest": design["oracle_selftest"],
            "go_tests": list(EXPECTED_TEST_NAMES),
            "mutants": mut,
        }
        print(json.dumps(out, indent=2, sort_keys=True))
        return 0
    except Exception as exc:
        print(json.dumps({"schema": "mochie-js.request_body_proxy.v1.verify", "status": "FAIL", "error": str(exc)}, indent=2))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

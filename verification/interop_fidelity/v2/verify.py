#!/usr/bin/env python3
"""Fail-closed verifier for mochie-js Round-2 A1 (interop_fidelity_v2).

Checks:
  1. Optional LEGION_TARGET_REPO / LEGION_TARGET_SHA / LEGION_VERIFIER_SHA bindings.
  2. Integrity of frozen proof_receipt.json (status=PROVED, escapes=0, all negative
     controls ANTT_PROOF_FAILURE, exact hashes of rattle/ sources and oracle.py).
  3. Independent oracle.py recomputation matches frozen vectors.json + vectors.json.sha256.
  4. Coverage completeness (coverage.json required_states_all_hit=true).
  5. V1 (verification/interop_fidelity/) oracle + real Go replay remain 25/25 intact.
  6. V2 real Go replay (default AND -tags=moejs_jit with MOEJS_JIT=1) passes with
     0 divergence across all 61 vectors, exact case ID set match, and exact types.
  7. Live source-mutant kill against mutants.json in disposable temp copies:
       - non-empty manifest, unique IDs, unique source match
       - build failure, timeout, crash, missing row, wrong witness, or wrong diff_field
         are classified separately and BLOCK pass!
       - requires survived == 0, invalid == 0, unrun == 0, killed_ids == manifest_ids.

Self-test mode:
  python3 -B verification/interop_fidelity/v2/verify.py --self-test
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from typing import Any

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
SPEC_VERSION = "interop-v2.1"
V1_EXPECTED_SHA256 = "6b5f0b6fc514b03bc2554726b0c6658b91d0678087ecd2d6248422d580a15035"


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_env_bindings(target_repo: Path) -> dict[str, str]:
    env_repo = os.environ.get("LEGION_TARGET_REPO")
    if env_repo and Path(env_repo).resolve() != target_repo.resolve():
        raise RuntimeError(f"LEGION_TARGET_REPO mismatch: env={env_repo} actual={target_repo}")
    head = subprocess.check_output(["git", "-C", str(target_repo), "rev-parse", "HEAD"], text=True).strip()
    env_sha = os.environ.get("LEGION_TARGET_SHA")
    if env_sha and env_sha != head:
        raise RuntimeError(f"LEGION_TARGET_SHA mismatch: env={env_sha} actual={head}")
    env_vsha = os.environ.get("LEGION_VERIFIER_SHA")
    if env_vsha and env_vsha != head:
        raise RuntimeError(f"LEGION_VERIFIER_SHA mismatch: env={env_vsha} actual={head}")
    return {"target_sha": head, "verifier_sha": env_vsha or head}


def check_frozen_design(v2_dir: Path) -> dict[str, Any]:
    receipt_p = v2_dir / "proof_receipt.json"
    if not receipt_p.is_file():
        raise RuntimeError("MISSING_PROOF_RECEIPT")
    receipt = json.loads(receipt_p.read_text(encoding="utf-8"))
    if receipt.get("status") != "PROVED":
        raise RuntimeError(f"DESIGN_NOT_PROVED: status={receipt.get('status')!r}")
    if receipt.get("escapes") != 0:
        raise RuntimeError(f"PROOF_ESCAPES_NONZERO: {receipt.get('escapes')!r}")
    if not receipt.get("all_negative_controls_killed"):
        raise RuntimeError("NEGATIVE_CONTROLS_INCOMPLETE")
    ncs = receipt.get("negative_controls") or []
    if not ncs:
        raise RuntimeError("EMPTY_NEGATIVE_CONTROLS")
    for nc in ncs:
        if not nc.get("killed") or nc.get("failure_kind") != "ANTT_PROOF_FAILURE":
            raise RuntimeError(f"INVALID_NEGATIVE_CONTROL: {nc!r}")
    if not receipt.get("oracle_model_ok") or not receipt.get("oracle_selftest_ok"):
        raise RuntimeError("ORACLE_RECEIPT_INCOMPLETE")

    rattle_dir = v2_dir / "rattle" / "interop_fidelity_v2"
    want_hashes = receipt.get("hashes") or {}
    if set(want_hashes.keys()) != {"BUILD.bazel", "src/main.rt", "proofs/Lib.antt"}:
        raise RuntimeError(f"UNEXPECTED_RATTLE_HASH_KEYS: {sorted(want_hashes.keys())}")
    for rel, want in want_hashes.items():
        got = sha256_file(rattle_dir / rel)
        if got != want:
            raise RuntimeError(f"DESIGN_DRIFT: {rel} got={got} want={want}")

    oracle_p = v2_dir / "oracle.py"
    if sha256_file(oracle_p) != receipt.get("oracle_sha256"):
        raise RuntimeError("DESIGN_DRIFT: oracle.py hash mismatch against proof_receipt.json")

    vec_p = v2_dir / "vectors.json"
    sha_p = v2_dir / "vectors.json.sha256"
    if not vec_p.is_file() or not sha_p.is_file():
        raise RuntimeError("MISSING_FROZEN_VECTORS")
    vec_sha = sha256_file(vec_p)
    sha_file_val = sha_p.read_text(encoding="utf-8").split()[0]
    if vec_sha != sha_file_val or vec_sha != receipt.get("vectors_sha256"):
        raise RuntimeError(
            f"VECTORS_SHA_MISMATCH: file={vec_sha} sha_file={sha_file_val} receipt={receipt.get('vectors_sha256')}"
        )

    cov_p = v2_dir / "coverage.json"
    if not cov_p.is_file():
        raise RuntimeError("MISSING_COVERAGE")
    cov = json.loads(cov_p.read_text(encoding="utf-8"))
    if not cov.get("required_states_all_hit"):
        raise RuntimeError("COVERAGE_INCOMPLETE")

    # Re-run independent Python oracle check (read-only).
    op = subprocess.run([sys.executable, "-B", str(oracle_p)], capture_output=True, text=True, timeout=30)
    if op.returncode != 0 or "ORACLE_V2_OK" not in op.stdout:
        raise RuntimeError(f"ORACLE_CHECK_FAILED: {op.stdout}\n{op.stderr}")

    return {"receipt": receipt, "vectors_sha256": vec_sha, "coverage": cov}


def check_v1_preserved(repo: Path) -> dict[str, Any]:
    v1_dir = repo / "verification" / "interop_fidelity"
    v1_sha = (v1_dir / "vectors.json.sha256").read_text(encoding="utf-8").split()[0]
    if v1_sha != V1_EXPECTED_SHA256 or sha256_file(v1_dir / "vectors.json") != V1_EXPECTED_SHA256:
        raise RuntimeError("V1_VECTORS_DRIFT")
    o = subprocess.run(
        [sys.executable, "-B", str(v1_dir / "oracle.py")],
        cwd=repo,
        capture_output=True,
        text=True,
        timeout=30,
    )
    if o.returncode != 0 or "ORACLE_OK 25" not in o.stdout:
        raise RuntimeError(f"V1_ORACLE_FAILED: {o.stdout}\n{o.stderr}")
    r = subprocess.run(
        ["go", "run", "-mod=readonly", "./verification/interop_fidelity/replay.go"],
        cwd=repo,
        env={**os.environ, "GOWORK": "off"},
        capture_output=True,
        text=True,
        timeout=180,
    )
    if r.returncode != 0 or "SUMMARY total=25 passed=25 failed=0" not in r.stdout:
        raise RuntimeError(f"V1_REPLAY_FAILED: {r.stdout}\n{r.stderr}")
    return {"v1_sha256": v1_sha, "v1_passed": 25}


def run_go_replay(
    repo: Path,
    vec_path: Path,
    sha_path: Path,
    *,
    jit: bool = False,
    timeout_sec: int = 180,
) -> tuple[str, dict[str, Any] | None, str]:
    """Return (status, parsed_json_report_or_None, detail).

    status in {'PASS', 'DIFF', 'BUILD_ERROR', 'TIMEOUT', 'CRASH', 'INVALID_OUTPUT'}.
    """
    with tempfile.TemporaryDirectory(prefix="v2_replay_out_") as td:
        out_json = Path(td) / "report.json"
        cmd = ["go", "run", "-mod=readonly"]
        env = {**os.environ, "GOWORK": "off"}
        if jit:
            cmd.append("-tags=moejs_jit")
            env["MOEJS_JIT"] = "1"
            env["MOEJS_JIT_THRESHOLD"] = "0"
        cmd.extend([
            "./verification/interop_fidelity/v2/replay.go",
            "--vectors", str(vec_path),
            "--sha256", str(sha_path),
            "--json-out", str(out_json),
        ])
        try:
            proc = subprocess.run(cmd, cwd=repo, env=env, capture_output=True, text=True, timeout=timeout_sec)
        except subprocess.TimeoutExpired:
            return "TIMEOUT", None, f"timed out after {timeout_sec}s"
        combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
        if not out_json.is_file():
            if "cannot load" in combined or "undefined:" in combined or "syntax error" in combined or "build failed" in combined.lower() or "compile" in combined.lower():
                return "BUILD_ERROR", None, combined[-1000:]
            return "CRASH", None, combined[-1000:]
        try:
            rep = json.loads(out_json.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            return "INVALID_OUTPUT", None, f"invalid JSON: {exc}"
        if proc.returncode == 0 and rep.get("failed") == 0:
            return "PASS", rep, ""
        if proc.returncode == 1 and rep.get("failed", 0) > 0:
            return "DIFF", rep, ""
        return "CRASH", rep, combined[-1000:]


def validate_manifest(mutants: Any) -> list[dict[str, Any]]:
    if not isinstance(mutants, list) or len(mutants) == 0:
        raise RuntimeError("EMPTY_OR_INVALID_MUTANT_MANIFEST")
    seen_ids: set[str] = set()
    required = {"id", "witness_case", "diff_field"}
    for m in mutants:
        if not isinstance(m, dict) or not required.issubset(m.keys()):
            raise RuntimeError(f"MALFORMED_MUTANT_ENTRY: {m!r}")
        if "edits" in m:
            edits = m["edits"]
            if not isinstance(edits, list) or not edits:
                raise RuntimeError(f"MALFORMED_MUTANT_EDITS: {m!r}")
            for ed in edits:
                if not isinstance(ed, dict) or not {"file", "old", "new"}.issubset(ed.keys()):
                    raise RuntimeError(f"MALFORMED_MUTANT_EDIT: {ed!r}")
        elif not {"file", "old", "new"}.issubset(m.keys()):
            raise RuntimeError(f"MALFORMED_MUTANT_ENTRY: {m!r}")
        mid = m["id"]
        if not isinstance(mid, str) or not mid:
            raise RuntimeError(f"INVALID_MUTANT_ID: {m!r}")
        if mid in seen_ids:
            raise RuntimeError(f"DUPLICATE_MUTANT_ID: {mid}")
        seen_ids.add(mid)
    return mutants


def evaluate_mutant_result(
    m: dict[str, Any],
    status: str,
    rep: dict[str, Any] | None,
    want_case_ids: set[str],
    detail: str = "",
) -> dict[str, Any]:
    mid = m["id"]
    witness = m["witness_case"]
    diff_field = m["diff_field"]
    if status != "DIFF" or rep is None:
        outcome = "SURVIVED" if status == "PASS" else "INVALID"
        return {
            "id": mid,
            "file": m["file"],
            "witness_case": witness,
            "diff_field": diff_field,
            "outcome": outcome,
            "replay_status": status,
            "detail": detail[:400],
        }
    results = rep.get("results") or []
    got_ids = {r.get("case") for r in results}
    if got_ids != want_case_ids:
        return {
            "id": mid,
            "file": m["file"],
            "witness_case": witness,
            "diff_field": diff_field,
            "outcome": "INVALID",
            "replay_status": "MISSING_OR_EXTRA_ROWS",
            "detail": f"missing={sorted(want_case_ids - got_ids)} extra={sorted(got_ids - want_case_ids)}",
        }
    hit = next((r for r in results if r.get("case") == witness), None)
    if hit is None or hit.get("ok"):
        return {
            "id": mid,
            "file": m["file"],
            "witness_case": witness,
            "diff_field": diff_field,
            "outcome": "SURVIVED",
            "replay_status": "WITNESS_PASSED",
            "detail": f"witness {witness} did not fail",
        }
    obs = hit.get("observed") or {}
    exp = hit.get("expected") or {}
    if diff_field not in obs or diff_field not in exp or obs[diff_field] == exp[diff_field]:
        return {
            "id": mid,
            "file": m["file"],
            "witness_case": witness,
            "diff_field": diff_field,
            "outcome": "INVALID",
            "replay_status": "WRONG_DIFF_FIELD",
            "detail": f"field {diff_field} matched ({obs.get(diff_field)!r}); diffs={hit.get('diffs')}",
        }
    return {
        "id": mid,
        "file": m["file"],
        "witness_case": witness,
        "diff_field": diff_field,
        "outcome": "KILLED",
        "replay_status": "DIFF",
        "observed": obs[diff_field],
        "expected": exp[diff_field],
        "failing_cases": rep.get("failed", 0),
    }


def run_mutants(repo: Path, v2_dir: Path, want_case_ids: set[str]) -> dict[str, Any]:
    manifest_p = v2_dir / "mutants.json"
    if not manifest_p.is_file():
        raise RuntimeError("MISSING_MUTANT_MANIFEST")
    raw = json.loads(manifest_p.read_text(encoding="utf-8"))
    mutants = validate_manifest(raw.get("mutants") if isinstance(raw, dict) else raw)
    vec_p = v2_dir / "vectors.json"
    sha_p = v2_dir / "vectors.json.sha256"

    results: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="mochie_v2_mut_") as td:
        tmp_root = Path(td)
        for m in mutants:
            edits = m.get("edits") or [{"file": m["file"], "old": m["old"], "new": m["new"]}]
            bad_status = None
            bad_file = edits[0]["file"]
            loaded: list[tuple[str, str, str, str]] = []
            for ed in edits:
                src_file = repo / ed["file"]
                if not src_file.is_file():
                    bad_status = "MISSING_FILE"
                    bad_file = ed["file"]
                    break
                orig_txt = src_file.read_text(encoding="utf-8")
                cnt = orig_txt.count(ed["old"])
                if cnt != 1:
                    bad_status = f"NON_UNIQUE_MATCH({cnt})"
                    bad_file = ed["file"]
                    break
                loaded.append((ed["file"], orig_txt, ed["old"], ed["new"]))
            if bad_status is not None:
                results.append({
                    "id": m["id"],
                    "file": bad_file,
                    "outcome": "INVALID",
                    "replay_status": bad_status,
                })
                continue
            work = tmp_root / m["id"]
            shutil.copytree(repo, work, ignore=shutil.ignore_patterns(".git", ".wt", "bench"))
            for rel, _, old_s, new_s in loaded:
                cur_txt = (work / rel).read_text(encoding="utf-8")
                (work / rel).write_text(cur_txt.replace(old_s, new_s, 1), encoding="utf-8")
            st, rep, detail = run_go_replay(work, vec_p, sha_p, jit=bool(m.get("jit", False)))
            ev = evaluate_mutant_result(m, st, rep, want_case_ids, detail)
            results.append(ev)
            shutil.rmtree(work, ignore_errors=True)

    killed = [r["id"] for r in results if r["outcome"] == "KILLED"]
    survived = [r["id"] for r in results if r["outcome"] == "SURVIVED"]
    invalid = [r["id"] for r in results if r["outcome"] == "INVALID"]
    manifest_ids = [m["id"] for m in mutants]
    unrun = sorted(set(manifest_ids) - set(r["id"] for r in results))
    all_ok = (len(survived) == 0 and len(invalid) == 0 and len(unrun) == 0 and set(killed) == set(manifest_ids))
    return {
        "total": len(manifest_ids),
        "killed_count": len(killed),
        "survived": survived,
        "invalid": invalid,
        "unrun": unrun,
        "all_killed": all_ok,
        "results": results,
    }


def run_self_test() -> int:
    # 1. Empty manifest rejected.
    for bad in ([], [{"id": "a", "file": "f", "old": "x", "new": "y", "witness_case": "w", "diff_field": "id"},
                     {"id": "a", "file": "f", "old": "x", "new": "y", "witness_case": "w", "diff_field": "id"}]):
        rejected = False
        try:
            validate_manifest(bad)
        except RuntimeError:
            rejected = True
        assert rejected, f"validate_manifest failed to reject {bad!r}"

    m = {"id": "m1", "file": "engine/x.go", "old": "a", "new": "b", "witness_case": "W", "diff_field": "id"}
    want = {"W", "C"}
    # 2. Build error -> INVALID (not KILLED!)
    assert evaluate_mutant_result(m, "BUILD_ERROR", None, want, "syntax error")["outcome"] == "INVALID"
    # 3. Crash / timeout -> INVALID (not KILLED!)
    assert evaluate_mutant_result(m, "TIMEOUT", None, want)["outcome"] == "INVALID"
    assert evaluate_mutant_result(m, "CRASH", None, want)["outcome"] == "INVALID"
    # 4. Baseline PASS -> SURVIVED
    assert evaluate_mutant_result(m, "PASS", {"failed": 0, "results": []}, want)["outcome"] == "SURVIVED"
    # 5. Missing row -> INVALID
    assert evaluate_mutant_result(m, "DIFF", {"failed": 1, "results": [{"case": "W", "ok": False, "observed": {"id": "1"}, "expected": {"id": "2"}}]}, want)["outcome"] == "INVALID"
    # 6. Wrong witness failing -> SURVIVED
    assert evaluate_mutant_result(m, "DIFF", {"failed": 1, "results": [
        {"case": "W", "ok": True, "observed": {"id": "2"}, "expected": {"id": "2"}},
        {"case": "C", "ok": False, "observed": {"id": "1"}, "expected": {"id": "2"}},
    ]}, want)["outcome"] == "SURVIVED"
    # 7. Witness failed on wrong diff_field -> INVALID
    assert evaluate_mutant_result(m, "DIFF", {"failed": 1, "results": [
        {"case": "W", "ok": False, "observed": {"id": "2", "tags": "EMPTY_ARRAY"}, "expected": {"id": "2", "tags": "NULL"}},
        {"case": "C", "ok": True, "observed": {"id": "2"}, "expected": {"id": "2"}},
    ]}, want)["outcome"] == "INVALID"
    # 8. Proper witness + proper diff_field + complete rows -> KILLED
    assert evaluate_mutant_result(m, "DIFF", {"failed": 1, "results": [
        {"case": "W", "ok": False, "observed": {"id": "1"}, "expected": {"id": "2"}},
        {"case": "C", "ok": True, "observed": {"id": "2"}, "expected": {"id": "2"}},
    ]}, want)["outcome"] == "KILLED"
    print("VERIFY_SELFTEST_OK rejected=empty_manifest,duplicate_id,build_error,timeout,crash,missing_row,wrong_witness,wrong_diff_field")
    return 0


def main() -> int:
    if "--self-test" in sys.argv[1:]:
        return run_self_test()
    if any(a for a in sys.argv[1:]):
        print(f"ARG_ERROR: unknown arguments: {sys.argv[1:]}", file=sys.stderr)
        return 2

    target_repo = Path(os.environ.get("LEGION_TARGET_REPO", str(REPO))).resolve()
    v2_dir = target_repo / "verification" / "interop_fidelity" / "v2"
    try:
        bindings = check_env_bindings(target_repo)
        design = check_frozen_design(v2_dir)
        v1 = check_v1_preserved(target_repo)

        rows = json.loads((v2_dir / "vectors.json").read_text(encoding="utf-8"))
        want_case_ids = {r[0]["case"] for r in rows}

        vec_p = v2_dir / "vectors.json"
        sha_p = v2_dir / "vectors.json.sha256"

        st_def, rep_def, detail_def = run_go_replay(target_repo, vec_p, sha_p, jit=False)
        if st_def != "PASS" or rep_def is None or {r["case"] for r in rep_def.get("results", [])} != want_case_ids:
            raise RuntimeError(f"V2_REPLAY_DEFAULT_FAILED: status={st_def} detail={detail_def}")

        st_jit, rep_jit, detail_jit = run_go_replay(target_repo, vec_p, sha_p, jit=True)
        if st_jit != "PASS" or rep_jit is None or {r["case"] for r in rep_jit.get("results", [])} != want_case_ids:
            raise RuntimeError(f"V2_REPLAY_JIT_FAILED: status={st_jit} detail={detail_jit}")

        mut = run_mutants(target_repo, v2_dir, want_case_ids)
        summary = {
            "schema": "mochie-js.interop_fidelity.v2.verify",
            "spec_version": SPEC_VERSION,
            "status": "PASS" if mut["all_killed"] else "FAIL",
            "bindings": bindings,
            "vectors_sha256": design["vectors_sha256"],
            "design_status": design["receipt"]["status"],
            "v1": v1,
            "replay_default": {"total": rep_def["total"], "passed": rep_def["passed"], "failed": rep_def["failed"]},
            "replay_jit": {"total": rep_jit["total"], "passed": rep_jit["passed"], "failed": rep_jit["failed"]},
            "case_ids": sorted(want_case_ids),
            "mutants": mut,
        }
        print(json.dumps(summary, indent=2, sort_keys=True))
        return 0 if mut["all_killed"] else 1
    except Exception as exc:
        print(json.dumps({
            "schema": "mochie-js.interop_fidelity.v2.verify",
            "spec_version": SPEC_VERSION,
            "status": "FAIL",
            "error": str(exc),
        }, indent=2, sort_keys=True))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

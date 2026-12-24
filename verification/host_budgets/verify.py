#!/usr/bin/env python3
"""Fail-closed verifier for mochie-js Round-2 BUD1 (host_budgets)."""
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
REPO = HERE.parents[1]
SPEC_VERSION = "host-budgets-v1.0"


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_frozen_design(d: Path) -> str:
    receipt = json.loads((d / "proof_receipt.json").read_text(encoding="utf-8"))
    if receipt.get("status") != "PROVED" or receipt.get("escapes") != 0:
        raise RuntimeError(f"DESIGN_NOT_PROVED: {receipt.get('status')!r}")
    if not receipt.get("all_negative_controls_killed"):
        raise RuntimeError("NEGATIVE_CONTROLS_INCOMPLETE")
    for nc in receipt.get("negative_controls") or []:
        if not nc.get("killed") or nc.get("failure_kind") != "ANTT_PROOF_FAILURE":
            raise RuntimeError(f"INVALID_NC: {nc!r}")
    rattle_dir = d / "rattle" / "host_budgets"
    for rel, want in (receipt.get("hashes") or {}).items():
        if sha256_file(rattle_dir / rel) != want:
            raise RuntimeError(f"DESIGN_DRIFT: {rel}")
    if sha256_file(d / "oracle.py") != receipt.get("oracle_sha256"):
        raise RuntimeError("DESIGN_DRIFT: oracle.py")
    vec_sha = sha256_file(d / "vectors.json")
    sha_txt = (d / "vectors.json.sha256").read_text(encoding="utf-8").split()[0]
    if vec_sha != sha_txt or vec_sha != receipt.get("vectors_sha256"):
        raise RuntimeError("VECTORS_SHA_MISMATCH")
    op = subprocess.run([sys.executable, "-B", str(d / "oracle.py")], capture_output=True, text=True, timeout=30)
    if op.returncode != 0 or "ORACLE_BUDGETS_OK" not in op.stdout:
        raise RuntimeError(f"ORACLE_FAILED: {op.stdout}\n{op.stderr}")
    return vec_sha


def run_replay(repo: Path, vec_p: Path, sha_p: Path) -> tuple[str, dict[str, Any] | None, str]:
    with tempfile.TemporaryDirectory(prefix="bud1_rep_") as td:
        out_json = Path(td) / "rep.json"
        cmd = [
            "go", "run", "-mod=readonly",
            "./verification/host_budgets/replay.go",
            "--vectors", str(vec_p),
            "--sha256", str(sha_p),
            "--json-out", str(out_json),
        ]
        try:
            proc = subprocess.run(cmd, cwd=repo, env={**os.environ, "GOWORK": "off"}, capture_output=True, text=True, timeout=180)
        except subprocess.TimeoutExpired:
            return "TIMEOUT", None, "timeout"
        combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
        if not out_json.is_file():
            if any(tok in combined for tok in ("undefined:", "syntax error", "build failed", "cannot load")):
                return "BUILD_ERROR", None, combined[-800:]
            return "CRASH", None, combined[-800:]
        rep = json.loads(out_json.read_text(encoding="utf-8"))
        if proc.returncode == 0 and rep.get("failed") == 0:
            return "PASS", rep, ""
        if proc.returncode == 1 and rep.get("failed", 0) > 0:
            return "DIFF", rep, ""
        return "CRASH", rep, combined[-800:]


def run_mutants(repo: Path, d: Path, want_ids: set[str]) -> dict[str, Any]:
    raw = json.loads((d / "mutants.json").read_text(encoding="utf-8"))
    mutants = raw.get("mutants") if isinstance(raw, dict) else raw
    if not mutants:
        raise RuntimeError("EMPTY_MUTANTS")
    seen: set[str] = set()
    vec_p, sha_p = d / "vectors.json", d / "vectors.json.sha256"
    results: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="bud1_mut_") as td:
        for m in mutants:
            mid = m["id"]
            if mid in seen:
                raise RuntimeError(f"DUPLICATE_MUTANT: {mid}")
            seen.add(mid)
            src = repo / m["file"]
            txt = src.read_text(encoding="utf-8")
            if txt.count(m["old"]) != 1:
                results.append({"id": mid, "outcome": "INVALID", "replay_status": "NON_UNIQUE_MATCH"})
                continue
            work = Path(td) / mid
            shutil.copytree(repo, work, ignore=shutil.ignore_patterns(".git", ".wt", "bench"))
            (work / m["file"]).write_text(txt.replace(m["old"], m["new"], 1), encoding="utf-8")
            st, rep, detail = run_replay(work, vec_p, sha_p)
            if st != "DIFF" or rep is None:
                results.append({"id": mid, "outcome": "SURVIVED" if st == "PASS" else "INVALID", "replay_status": st, "detail": detail[:300]})
            else:
                res_list = rep.get("results") or []
                got_ids = {r["case"] for r in res_list}
                hit = next((r for r in res_list if r["case"] == m["witness_case"]), None)
                if got_ids != want_ids:
                    results.append({"id": mid, "outcome": "INVALID", "replay_status": "ROW_MISMATCH"})
                elif hit is None or hit.get("ok"):
                    results.append({"id": mid, "outcome": "SURVIVED", "replay_status": "WITNESS_PASSED"})
                else:
                    df = m["diff_field"]
                    obs, exp = hit["observed"], hit["expected"]
                    if df not in obs or obs[df] == exp[df]:
                        results.append({"id": mid, "outcome": "INVALID", "replay_status": "WRONG_DIFF_FIELD"})
                    else:
                        results.append({
                            "id": mid,
                            "outcome": "KILLED",
                            "witness_case": m["witness_case"],
                            "diff_field": df,
                            "observed": obs[df],
                            "expected": exp[df],
                            "failing_cases": rep["failed"],
                        })
            shutil.rmtree(work, ignore_errors=True)
    killed = [r["id"] for r in results if r["outcome"] == "KILLED"]
    survived = [r["id"] for r in results if r["outcome"] == "SURVIVED"]
    invalid = [r["id"] for r in results if r["outcome"] == "INVALID"]
    return {
        "total": len(mutants),
        "killed_count": len(killed),
        "survived": survived,
        "invalid": invalid,
        "all_killed": (not survived and not invalid and set(killed) == seen),
        "results": results,
    }


def main() -> int:
    target_repo = Path(os.environ.get("LEGION_TARGET_REPO", str(REPO))).resolve()
    d = target_repo / "verification" / "host_budgets"
    try:
        vec_sha = check_frozen_design(d)
        rows = json.loads((d / "vectors.json").read_text(encoding="utf-8"))
        want_ids = {r[0]["case"] for r in rows}
        st, rep, detail = run_replay(target_repo, d / "vectors.json", d / "vectors.json.sha256")
        if st != "PASS" or rep is None or {r["case"] for r in rep.get("results", [])} != want_ids:
            raise RuntimeError(f"REPLAY_FAILED: status={st} detail={detail}")
        gt = subprocess.run(
            ["go", "test", "-count=1", "./tests", "-run", "^TestHostBudgetsAndCancelIsolation$"],
            cwd=target_repo,
            env={**os.environ, "GOWORK": "off"},
            capture_output=True,
            text=True,
            timeout=180,
        )
        if gt.returncode != 0:
            raise RuntimeError(f"GO_TEST_FAILED:\n{gt.stdout}\n{gt.stderr}")
        mut = run_mutants(target_repo, d, want_ids)
        out = {
            "schema": "mochie-js.host_budgets.v1.verify",
            "spec_version": SPEC_VERSION,
            "status": "PASS" if mut["all_killed"] else "FAIL",
            "vectors_sha256": vec_sha,
            "replay": {"total": rep["total"], "passed": rep["passed"], "failed": rep["failed"]},
            "mutants": mut,
        }
        print(json.dumps(out, indent=2, sort_keys=True))
        return 0 if mut["all_killed"] else 1
    except Exception as exc:
        print(json.dumps({"schema": "mochie-js.host_budgets.v1.verify", "status": "FAIL", "error": str(exc)}, indent=2))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

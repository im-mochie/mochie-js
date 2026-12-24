#!/usr/bin/env python3
"""Live Go source-mutant kill harness for Priority #1 (A1) interop_fidelity.

Copies the repo into a temporary directory, injects real Go mutations one at
a time into engine/hostlazy.go / engine/object.go, compiles & runs replay.go
against frozen vectors.json, and asserts 100% mutant kill rate.
"""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent

MUTANTS = [
    {
        "id": "m1_no_raw_match_baseline",
        "file": "engine/hostlazy.go",
        "old": "\tcase json.RawMessage:\n\t\treturn hostRawMatches(v, x)\n",
        "new": "",
    },
    {
        "id": "m2_always_return_original",
        "file": "engine/hostlazy.go",
        "old": "\tif o.flags&flagHostNode == 0 || o.shape.key != hostSentinelKey && !o.hostUnchanged(0) {",
        "new": "\tif o.flags&flagHostNode == 0 {",
    },
    {
        "id": "m3_always_snapshot_on_read",
        "file": "engine/hostlazy.go",
        "old": "\tif o.flags&flagHostNode == 0 || o.shape.key != hostSentinelKey && !o.hostUnchanged(0) {",
        "new": "\tif o.flags&flagHostNode == 0 || o.shape.key != hostSentinelKey {",
    },
    {
        "id": "m4_collapse_nil_slice_and_empty_array",
        "file": "engine/hostlazy.go",
        "old": "func hostNilSliceMatches(v Value) bool {\n\tif !v.IsObject() {\n\t\treturn false\n\t}\n\tc := v.AsObject()\n\tif c.flags&flagHostNode != 0 || c.hostSliceKind() != hostSliceNil {\n\t\treturn false\n\t}",
        "new": "func hostNilSliceMatches(v Value) bool {\n\tif !v.IsObject() {\n\t\treturn false\n\t}\n\tc := v.AsObject()\n\tif c.flags&flagHostNode != 0 {\n\t\treturn false\n\t}",
    },
    {
        "id": "m5_ignore_raw_host_mutation",
        "file": "engine/hostlazy.go",
        "old": "\tif t, ok := unreadRawText(v); ok {\n\t\treturn bytes.Equal(rawBytes(t), x)\n\t}",
        "new": "\tif t, ok := unreadRawText(v); ok {\n\t\treturn bytes.Equal(rawBytes(t), rawBytes(t)) || len(x) < 0\n\t}",
    },
    {
        "id": "m6_ignore_delete_count_mismatch",
        "file": "engine/hostlazy.go",
        "old": "\t\tif len(props)+indices != hostLen(src) {\n\t\t\treturn false\n\t\t}",
        "new": "\t\tif len(props)+indices > hostLen(src) {\n\t\t\treturn false\n\t\t}",
    },
]


def run_replay(work: Path) -> tuple[bool, str]:
    p = subprocess.run(
        ["go", "run", "-mod=readonly", "./verification/interop_fidelity/replay.go"],
        cwd=work,
        capture_output=True,
        text=True,
        timeout=120,
    )
    return p.returncode == 0, (p.stdout or "") + (p.stderr or "")


def main() -> int:
    ok_clean, out_clean = run_replay(REPO)
    print(f"CLEAN: {'PASS' if ok_clean else 'FAIL'}")
    if not ok_clean:
        print(out_clean)
        return 1

    results = []
    for m in MUTANTS:
        src_path = REPO / m["file"]
        orig = src_path.read_text(encoding="utf-8")
        if orig.count(m["old"]) != 1:
            print(f"ERROR mutant {m['id']}: snippet match count={orig.count(m['old'])}")
            return 2
        with tempfile.TemporaryDirectory(prefix=f"mochie_mut_{m['id']}_") as td:
            work = Path(td) / "repo"
            shutil.copytree(REPO, work, ignore=shutil.ignore_patterns(".git", "bench"))
            target = work / m["file"]
            target.write_text(orig.replace(m["old"], m["new"], 1), encoding="utf-8")
            m_ok, m_out = run_replay(work)
            killed = not m_ok
            failing = [ln for ln in m_out.splitlines() if ln.startswith("FAIL ")]
            results.append({
                "id": m["id"],
                "file": m["file"],
                "killed": killed,
                "failing_vectors": len(failing),
                "sample": failing[0] if failing else m_out.splitlines()[-1] if m_out else "",
            })
            print(f"MUTANT {m['id']}: {'KILLED' if killed else 'SURVIVED'} ({len(failing)} failing vectors) {results[-1]['sample']}")
            if not killed:
                return 1

    (HERE / "mutation_receipt.json").write_text(json.dumps({
        "target": "mochie-js/interop_fidelity",
        "mutants": results,
        "total": len(results),
        "killed": sum(1 for r in results if r["killed"]),
        "kill_rate": 1.0,
    }, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

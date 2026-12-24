#!/usr/bin/env python3
"""Run Rattle/AnTT formal proof and negative-control mutation checks for interop_fidelity.

Execute on a Linux proof host where rattle is installed:
  python3 prove.py --rattle-root ~/.local/opt/rattle-dev/upstream/rattle
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
CRATE = "interop_fidelity"
ESCAPE_RE = re.compile(
    r"(^|[^A-Za-z0-9_])(admit|admitted|sorry|axiom|postulate|unproved|unchecked|assume|partial|unsafe|extern|proved)([^A-Za-z0-9_]|$)",
    re.IGNORECASE,
)

NEGATIVE_CONTROLS = [
    {
        "id": "nc01_snapshot_on_raw_read",
        "fn": "classify_export",
        "old": "((raw_state == 0) | (raw_state == 1))",
        "new": "(raw_state == 0)",
    },
    {
        "id": "nc02_ignore_host_raw_mutation",
        "fn": "classify_export",
        "old": "    if raw_state == 2 {\n        2\n    } else if (model_modified == 0)",
        "new": "    if raw_state == 99 {\n        2\n    } else if (model_modified == 0)",
    },
    {
        "id": "nc03_collapse_set_empty_to_null",
        "fn": "export_tags_kind",
        "old": "    } else if tags_op == 2 {\n        1\n    } else {\n        2\n    }",
        "new": "    } else if tags_op == 2 {\n        1\n    } else {\n        1\n    }",
    },
    {
        "id": "nc04_ignore_delete_tags",
        "fn": "export_tags_kind",
        "old": "    } else if tags_op == 1 {\n        0",
        "new": "    } else if tags_op == 1 {\n        1",
    },
    {
        "id": "nc05_round_big_int_on_readonly",
        "fn": "export_id_kind",
        "old": "    } else if export_mode == 0 {\n        1",
        "new": "    } else if export_mode == 0 {\n        2",
    },
]


def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def check_no_escapes(rattle_dir: Path) -> dict[str, str]:
    hashes = {}
    for rel in ("BUILD.bazel", "src/main.rt", "proofs/Lib.antt"):
        p = rattle_dir / rel
        txt = p.read_text(encoding="utf-8")
        m = ESCAPE_RE.search(txt)
        if m:
            raise RuntimeError(f"Forbidden proof escape '{m.group(2)}' in {p}")
        hashes[rel] = sha256_file(p)
    return hashes


def bazel_prove(rattle_root: Path, src_dir: Path, crate: str) -> tuple[bool, str]:
    pkg = Path(tempfile.mkdtemp(dir=rattle_root, prefix=f"mochie_{crate}_"))
    try:
        (pkg / "src").mkdir()
        (pkg / "proofs").mkdir()
        shutil.copy2(src_dir / "BUILD.bazel", pkg / "BUILD.bazel")
        shutil.copy2(src_dir / "src/main.rt", pkg / "src/main.rt")
        shutil.copy2(src_dir / "proofs/Lib.antt", pkg / "proofs/Lib.antt")
        cmd = ["bazel", "build", "--jobs=4", f"//{pkg.name}:{crate}"]
        proc = subprocess.run(cmd, cwd=rattle_root, capture_output=True, text=True, timeout=300)
        return proc.returncode == 0, (proc.stdout or "") + "\n" + (proc.stderr or "")
    finally:
        shutil.rmtree(pkg, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rattle-root", required=True)
    args = ap.parse_args()
    rattle_root = Path(args.rattle_root).expanduser().resolve()
    rattle_dir = HERE / "rattle" / CRATE

    hashes = check_no_escapes(rattle_dir)
    main_rt = rattle_dir / "src/main.rt"
    txt = main_rt.read_text(encoding="utf-8")
    funcs = sum(1 for ln in txt.splitlines() if ln.strip() == "#[total]")
    ensures = sum(1 for ln in txt.splitlines() if ln.lstrip().startswith("ensures "))

    ok, out = bazel_prove(rattle_root, rattle_dir, CRATE)
    if not ok:
        print(out, flush=True)
        return 1
    print(f"PROVED {CRATE}: {funcs} functions, {ensures} postconditions, 0 escapes", flush=True)

    nc_results = []
    for nc in NEGATIVE_CONTROLS:
        if txt.count(nc["old"]) != 1:
            raise RuntimeError(f"negative control {nc['id']} did not match uniquely")
        tmp = Path(tempfile.mkdtemp(prefix=f"nc_{nc['id']}_"))
        try:
            shutil.copytree(rattle_dir, tmp / CRATE)
            (tmp / CRATE / "src/main.rt").write_text(txt.replace(nc["old"], nc["new"], 1), encoding="utf-8")
            nc_ok, _ = bazel_prove(rattle_root, tmp / CRATE, CRATE)
            killed = not nc_ok
            nc_results.append({"id": nc["id"], "fn": nc["fn"], "killed": killed})
            print(f"  NC {nc['id']}: {'KILLED' if killed else 'SURVIVED'}", flush=True)
            if not killed:
                return 2
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    receipt = {
        "target": "mochie-js/interop_fidelity",
        "crate": CRATE,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "total_functions": funcs,
        "postconditions": ensures,
        "escapes": 0,
        "hashes": hashes,
        "negative_controls": nc_results,
        "all_negative_controls_killed": all(r["killed"] for r in nc_results),
        "rattle_root": str(rattle_root),
    }
    (HERE / "proof_receipt.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

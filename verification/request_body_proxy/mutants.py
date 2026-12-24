#!/usr/bin/env python3
"""Real source reverse-mutation checks for F1 (webapi/body.go).

Copies the checkout into an isolated temp directory, verifies baseline tests
pass, then applies one single-guard mutation at a time and checks that the
designated witness test compiles and fails (not a build error or crash).
"""
from pathlib import Path
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
TARGET = "webapi/body.go"
BASE_CMD = ["go", "test", "-count=1", "./webapi", "-run", "TestByteStream|TestRequestBody"]

MUTANTS = [
    {
        "id": "m01_no_pipe_pull_only",
        "witness": "TestRequestBodyProxyClosureAndUnlock",
        "old": """\t\ttr := e.newTransform(nil, transformer{})
\t\t// Forward downstream cancel directly to the source stream so callers
\t\t// await cleanup and observe cancel rejections; TransformStream's
\t\t// finish promise ensures the source cancel runs at most once.
\t\ttr.ctrl.cancel = func(reason engine.Value) (engine.Value, error) {
\t\t\treturn e.cancelStream(old, reason)
\t\t}
\t\tp, err := e.pipe(old, tr.writable, pipeOptions{})
\t\tif err != nil {
\t\t\treturn body{}, err
\t\t}
\t\te.markHandled(p)
\t\treturn body{stream: tr.readable, ctype: inputReq.body.ctype, hasSrc: inputReq.body.hasSrc}, nil""",
        "new": """\t\trd, err := e.acquireReader(old, false)
\t\tif err != nil {
\t\t\treturn body{}, err
\t\t}
\t\told.disturbed = true
\t\tproxy := e.newReadable(0, func(c *rsController) error {
\t\t\treturn e.read(rd, readRequest{
\t\t\t\tonChunk: func(v engine.Value) error {
\t\t\t\t\tif err := c.enqueue(v); err != nil {
\t\t\t\t\t\treturn err
\t\t\t\t\t}
\t\t\t\t\treturn c.pulled()
\t\t\t\t},
\t\t\t\tonClose: func() error { return c.close() },
\t\t\t\tonError: func(reason engine.Value) error { return c.errorWith(reason) },
\t\t\t})
\t\t}, func(reason engine.Value) (engine.Value, error) {
\t\t\treturn e.cancelStream(old, reason)
\t\t})
\t\treturn body{stream: proxy, ctype: inputReq.body.ctype, hasSrc: inputReq.body.hasSrc}, nil""",
    },
    {
        "id": "m02_drop_cancel_forward",
        "witness": "TestRequestBodyTransferCancelPropagation",
        "old": """\t\ttr.ctrl.cancel = func(reason engine.Value) (engine.Value, error) {
\t\t\treturn e.cancelStream(old, reason)
\t\t}""",
        "new": """\t\t_ = tr.ctrl.cancel""",
    },
    {
        "id": "m03_ignore_has_init_duplex",
        "witness": "TestRequestBodyDuplexAndModeValidation",
        "old": "\t\t\tif !hasInitDuplex {",
        "new": "\t\t\tif rq.duplex == \"\" {",
    },
    {
        "id": "m04_allow_no_cors_new_stream",
        "witness": "TestRequestBodyDuplexAndModeValidation",
        "old": """\t\t\tif rq.mode == "no-cors" {
\t\t\t\treturn nil, r.TypeError("Request with mode 'no-cors' cannot have a ReadableStream body.")
\t\t\t}""",
        "new": """\t\t\tif false && rq.mode == "no-cors" {
\t\t\t\treturn nil, r.TypeError("Request with mode 'no-cors' cannot have a ReadableStream body.")
\t\t\t}""",
    },
    {
        "id": "m05_allow_keepalive_new_stream",
        "witness": "TestRequestBodyDuplexAndModeValidation",
        "old": """\t\t\tif rq.keepalive {
\t\t\t\treturn nil, r.TypeError("Request with keepalive cannot have a ReadableStream body.")
\t\t\t}""",
        "new": """\t\t\tif false && rq.keepalive {
\t\t\t\treturn nil, r.TypeError("Request with keepalive cannot have a ReadableStream body.")
\t\t\t}""",
    },
    {
        "id": "m06_allow_inherit_no_cors_stream",
        "witness": "TestRequestBodyDuplexAndModeValidation",
        "old": """\t\tif rq.mode == "no-cors" && inputReq.body.stream != nil && !inputReq.body.hasSrc {
\t\t\treturn nil, r.TypeError("Request with mode 'no-cors' cannot have a ReadableStream body.")
\t\t}""",
        "new": """\t\tif false && rq.mode == "no-cors" && inputReq.body.stream != nil && !inputReq.body.hasSrc {
\t\t\treturn nil, r.TypeError("Request with mode 'no-cors' cannot have a ReadableStream body.")
\t\t}""",
    },
    {
        "id": "m07_force_has_src_true",
        "witness": "TestRequestBodyProxyClosureAndUnlock",
        "old": "\t\treturn body{stream: tr.readable, ctype: inputReq.body.ctype, hasSrc: inputReq.body.hasSrc}, nil",
        "new": "\t\treturn body{stream: tr.readable, ctype: inputReq.body.ctype, hasSrc: true}, nil",
    },
    {
        "id": "m08_copy_bytes_flag",
        "witness": "TestRequestBodyProxyClosureAndUnlock",
        "old": "\t\treturn body{stream: tr.readable, ctype: inputReq.body.ctype, hasSrc: inputReq.body.hasSrc}, nil",
        "new": "\t\ttr.readable.ctrl.bytes = old.ctrl.bytes\n\t\treturn body{stream: tr.readable, ctype: inputReq.body.ctype, hasSrc: inputReq.body.hasSrc}, nil",
    },
    {
        "id": "m09_double_read_duplex",
        "witness": "TestRequestBodyDuplexAndModeValidation",
        "old": "\tinitDuplex, hasInitDuplex, err := strMember(\"duplex\")",
        "new": "\t_, _, _ = strMember(\"duplex\")\n\tinitDuplex, hasInitDuplex, err := strMember(\"duplex\")",
    },
    {
        "id": "m10_drop_error_reason",
        "witness": "TestRequestBodyProxyClosureAndUnlock",
        "old": """\t\tp, err := e.pipe(old, tr.writable, pipeOptions{})""",
        "new": """\t\tp, err := e.pipe(old, tr.writable, pipeOptions{preventAbort: true})""",
    },
]


def run_go(cwd: Path, test_name: str | None = None) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["GOWORK"] = "off"
    cmd = ["go", "test", "-trimpath", "-count=1", "./webapi", "-run", test_name if test_name else "TestByteStream|TestRequestBody"]
    return subprocess.run(cmd, cwd=cwd, env=env, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)


def copy_repo(dst: Path) -> None:
    shutil.copytree(ROOT, dst, ignore=shutil.ignore_patterns(".git", ".wt"))


def main() -> int:
    ids = [m["id"] for m in MUTANTS]
    assert len(ids) == len(set(ids)), "duplicate mutant IDs"
    with tempfile.TemporaryDirectory(prefix="mochie-f1-mutants-") as tmp:
        work = Path(tmp) / "repo"
        copy_repo(work)
        orig_file = work / TARGET
        orig_src = orig_file.read_text()

        base = run_go(work)
        if base.returncode != 0:
            print(json.dumps({"status": "BASELINE_FAILED", "output": base.stdout[-2000:]}, indent=2))
            return 1

        results = []
        killed = survived = invalid = 0
        for m in MUTANTS:
            count = orig_src.count(m["old"])
            if count != 1:
                invalid += 1
                results.append({"id": m["id"], "status": "INVALID_SITE", "count": count})
                continue
            orig_file.write_text(orig_src.replace(m["old"], m["new"], 1))
            try:
                proc = run_go(work, f"^{m['witness']}$")
            finally:
                orig_file.write_text(orig_src)
            out = proc.stdout
            if "build failed" in out or "[build failed]" in out or "cannot use" in out:
                invalid += 1
                results.append({"id": m["id"], "status": "BUILD_FAILED", "output": out[-500:]})
            elif "panic:" in out or "fatal error:" in out:
                invalid += 1
                results.append({"id": m["id"], "status": "CRASHED", "output": out[-500:]})
            elif proc.returncode != 0 and f"--- FAIL: {m['witness']}" in out:
                killed += 1
                results.append({"id": m["id"], "status": "KILLED", "witness": m["witness"]})
            elif proc.returncode == 0:
                survived += 1
                results.append({"id": m["id"], "status": "SURVIVED", "witness": m["witness"]})
            else:
                invalid += 1
                results.append({"id": m["id"], "status": "UNEXPECTED_ERROR", "rc": proc.returncode, "output": out[-500:]})

        summary = {
            "status": "OK" if killed == len(MUTANTS) and survived == 0 and invalid == 0 else "FAIL",
            "total": len(MUTANTS),
            "killed": killed,
            "survived": survived,
            "invalid": invalid,
            "results": results,
        }
        print(json.dumps(summary, indent=2))
        return 0 if summary["status"] == "OK" else 1


if __name__ == "__main__":
    sys.exit(main())

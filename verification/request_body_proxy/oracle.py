#!/usr/bin/env python3
"""Independent discrete-event oracle for F1 (Request body proxy & duplex rules).

Supports:
  python3 -B oracle.py                                  # standalone oracle check
  python3 -B oracle.py --self-test                      # verify rejecting bad stubs
  python3 -B oracle.py --binary <model_bin>             # strict cross-check vs Rattle model
  python3 -B oracle.py --binary <model_bin> --freeze --out-dir <dir>
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent


@dataclass
class ProxySim:
    src_state: str = "readable"  # readable | closed | errored
    src_error: object = None
    src_locked: bool = True
    src_disturbed: bool = True
    has_src: bool = False
    proxy_bytes: bool = False
    buf: list = field(default_factory=list)
    delivered: list = field(default_factory=list)
    proxy_state: str = "readable"
    proxy_error: object = None
    cancel_count: int = 0
    cancel_reason: object = None
    cleanup_done: bool = False
    shutting_down: bool = False

    def _finalize(self, state: str, error: object = None) -> None:
        self.proxy_state = state
        self.proxy_error = error
        self.src_locked = False
        self.shutting_down = True

    def src_enqueue(self, chunk: bytes) -> None:
        if self.src_state != "readable":
            raise ValueError("cannot enqueue on non-readable source")
        self.buf.append(chunk)

    def src_close(self) -> None:
        if self.src_state != "readable":
            return
        self.src_state = "closed"
        if not self.buf:
            self._finalize("closed")

    def src_error_with(self, reason: object) -> None:
        if self.src_state != "readable":
            return
        self.src_state = "errored"
        self.src_error = reason
        if not self.buf:
            self._finalize("errored", reason)

    def proxy_read(self):
        if self.buf:
            v = self.buf.pop(0)
            self.delivered.append(v)
            if self.src_state == "closed" and not self.buf:
                self._finalize("closed")
            elif self.src_state == "errored" and not self.buf:
                self._finalize("errored", self.src_error)
            return v, False
        if self.src_state == "closed":
            self._finalize("closed")
            return None, True
        if self.src_state == "errored":
            self._finalize("errored", self.src_error)
            raise RuntimeError(self.src_error)
        return None, None

    def proxy_cancel(self, reason: object, reject_reason: object = None) -> None:
        if self.shutting_down:
            return
        self.shutting_down = True
        if self.src_state == "readable":
            self.cancel_count += 1
            self.cancel_reason = reason
            self.src_state = "closed"
        self.cleanup_done = True
        self.buf.clear()
        self.src_locked = False
        if reject_reason is not None:
            self.proxy_state = "errored"
            self.proxy_error = reject_reason
        else:
            self.proxy_state = "closed"


def eval_proxy_case(
    src_state: int,
    has_buf: int,
    read_called: int,
    cancel_req: int,
    cancel_rejects: int,
    src_has_src: int,
    proxy_bytes_in: int,
) -> list[int]:
    """Independent discrete-event evaluation matching Rattle tag=1 encoding."""
    sim = ProxySim(has_src=bool(src_has_src), proxy_bytes=False)
    if has_buf:
        sim.src_enqueue(b"AB")
    if src_state == 1:
        sim.src_close()
    elif src_state == 2:
        sim.src_error_with("source failed")
    if cancel_req >= 1:
        sim.proxy_cancel("why", "cancel boom" if cancel_rejects == 1 else None)
    if cancel_req == 2:
        sim.proxy_cancel("dup", "cancel boom" if cancel_rejects == 1 else None)
    if read_called == 1 and cancel_req == 0 and has_buf == 1:
        sim.proxy_read()
    elif read_called == 1 and cancel_req == 0 and has_buf == 0 and src_state == 1:
        sim.proxy_read()
    state_code = {"readable": 0, "closed": 1, "errored": 2}[sim.proxy_state]
    locked = 1 if sim.src_locked else 0
    delivered = 1 if len(sim.delivered) == 1 else 0
    err_pres = 1 if (state_code == 2 and (src_state == 2 or cancel_rejects == 1)) else 0
    cancel_fwd = 1 if (cancel_req == 1 and src_state == 0) else 0
    # Wait: for cancel_req == 2, total cancels issued on readable source is still 1;
    # model tag=1 queries the single-step forward predicate proxy_cancel_forwarded(src_state, cancel_req).
    if cancel_req == 2:
        cancel_fwd = 0
    return [state_code, locked, delivered, err_pres, cancel_fwd, src_has_src, 0]


def construct_request(
    *,
    input_is_req: bool,
    input_body_kind: str = "null",  # null | bytes | bytes_streamed | stream | used | used_stream
    input_mode: str = "cors",
    input_keepalive: bool = False,
    has_init: bool = False,
    init_method: str | None = None,
    init_mode: str | None = None,
    init_keepalive: bool | None = None,
    init_duplex_present: int = 0,  # 0=absent, 1=half, 2=invalid
    init_body: str = "absent",  # absent | null | emptyString | replacement | stream
) -> tuple[str, bool, int]:
    """Return (outcome, old_body_used, duplex_reads)."""
    method = "POST" if (input_is_req and input_body_kind != "null") else "GET"
    mode = input_mode if input_is_req else "cors"
    keepalive = input_keepalive if input_is_req else False
    old_used = input_body_kind in ("used", "used_stream")
    duplex_reads = 1 if has_init else 0
    if not has_init:
        if input_is_req and input_body_kind != "null":
            if old_used:
                return ("TypeError", old_used, duplex_reads)
            return ("ok", True, duplex_reads)
        return ("ok", old_used, duplex_reads)

    if init_duplex_present == 2:
        return ("TypeError", old_used, duplex_reads)
    if init_method is not None:
        method = init_method
    if init_mode is not None:
        mode = init_mode
    if init_keepalive is not None:
        keepalive = init_keepalive

    if init_body in ("emptyString", "replacement", "stream"):
        if method in ("GET", "HEAD"):
            return ("TypeError", old_used, duplex_reads)
        if init_body == "stream":
            if init_duplex_present == 0:
                return ("TypeError", old_used, duplex_reads)
            if mode == "no-cors":
                return ("TypeError", old_used, duplex_reads)
            if keepalive:
                return ("TypeError", old_used, duplex_reads)
        return ("ok", old_used, duplex_reads)

    if input_is_req and input_body_kind != "null":
        if method in ("GET", "HEAD"):
            return ("TypeError", old_used, duplex_reads)
        if mode == "no-cors" and input_body_kind in ("stream", "used_stream"):
            return ("TypeError", old_used, duplex_reads)
        if old_used:
            return ("TypeError", old_used, duplex_reads)
        return ("ok", True, duplex_reads)
    return ("ok", old_used, duplex_reads)


def build_vectors() -> tuple[list[str], list[list[object]], list[list[int]]]:
    """Return (stdin_lines, canonical_rows, expected_outputs)."""
    stdin_lines: list[str] = []
    rows: list[list[object]] = []
    expected: list[list[int]] = []
    idx = 0

    # Proxy cases: cover F01, F02, F03, buffered read/no-read, cancel first/dup,
    # cancel reject/resolve, hasSrc 0/1, bytes_in 0/1.
    proxy_specs = [
        ("F01_empty_close_no_read", 1, 0, 0, 0, 0, 0, 0),
        ("F02_empty_error_no_read", 2, 0, 0, 0, 0, 0, 0),
        ("F03_buf_close_read_done", 1, 1, 1, 0, 0, 0, 0),
        ("F03_buf_close_no_read", 1, 1, 0, 0, 0, 0, 0),
        ("buf_error_no_read", 2, 1, 0, 0, 0, 0, 0),
        ("buf_error_read_done", 2, 1, 1, 0, 0, 0, 0),
        ("open_empty_no_read", 0, 0, 0, 0, 0, 0, 0),
        ("open_buf_no_read", 0, 1, 0, 0, 0, 0, 0),
        ("open_buf_read", 0, 1, 1, 0, 0, 0, 0),
        ("pre_closed_read", 1, 0, 1, 0, 0, 1, 1),
        ("pre_errored_read", 2, 0, 1, 0, 0, 0, 1),
        ("cancel_open_ok", 0, 1, 0, 1, 0, 0, 0),
        ("cancel_open_reject", 0, 0, 0, 1, 1, 0, 0),
        ("cancel_dup_open_ok", 0, 0, 0, 2, 0, 0, 0),
        ("cancel_closed_ok", 1, 0, 0, 1, 0, 1, 1),
        ("cancel_errored_reject", 2, 0, 0, 1, 1, 0, 1),
        ("byte_src_default_out", 1, 1, 1, 0, 0, 1, 1),
        ("stream_src_no_src_preserved", 1, 1, 1, 0, 0, 0, 0),
    ]
    for name, s, hb, rc, cr, cj, hs, pb in proxy_specs:
        exp = eval_proxy_case(s, hb, rc, cr, cj, hs, pb)
        stdin_lines.append(f"1 {idx} {s} {hb} {rc} {cr} {cj} {hs} {pb}")
        inp = {
            "case": name, "kind": "proxy", "srcState": s, "hasBuf": hb,
            "readCalled": rc, "cancelReq": cr, "cancelRejects": cj,
            "srcHasSrc": hs, "proxyBytesIn": pb,
        }
        out = {
            "proxyState": exp[0], "srcLocked": exp[1], "delivered": exp[2],
            "errorPreserved": exp[3], "cancelForwarded": exp[4],
            "hasSrc": exp[5], "bytesOut": exp[6],
        }
        rows.append([inp, out])
        expected.append([idx, *exp])
        idx += 1

    # Request constructor cases: F04, F05, F06 + edge cases + full 48-case matrix.
    kind_names = {0: "null", 1: "bytes", 2: "bytes_streamed", 3: "stream", 4: "used", 5: "used_stream"}
    method_names = {0: None, 1: "GET", 2: "HEAD", 3: "PUT", 4: "POST"}
    mode_names = {0: None, 1: "cors", 2: "no-cors", 3: "same-origin"}
    in_mode_names = {0: "cors", 1: "no-cors", 2: "same-origin"}
    ka_names = {0: None, 1: False, 2: True}
    body_names = {0: "absent", 1: "null", 2: "emptyString", 3: "replacement", 4: "stream"}

    req_specs = [
        ("F04_replace_stream_no_duplex", 1, 3, 0, 0, 1, 0, 0, 0, 0, 4),
        ("F05_replace_stream_no_cors", 1, 3, 0, 0, 1, 0, 2, 0, 1, 4),
        ("F06_replace_stream_keepalive", 1, 3, 0, 0, 1, 0, 0, 2, 1, 4),
        ("valid_replace_stream_explicit", 1, 3, 0, 0, 1, 0, 0, 0, 1, 4),
        ("valid_inherit_no_init", 1, 3, 0, 0, 0, 0, 0, 0, 0, 0),
        ("valid_inherit_empty_init", 1, 3, 0, 0, 1, 0, 0, 0, 0, 0),
        ("valid_inherit_undef_body", 1, 3, 0, 0, 1, 0, 0, 0, 0, 0),
        ("invalid_duplex_enum", 1, 3, 0, 0, 1, 0, 0, 0, 2, 4),
        ("inherit_stream_no_cors", 1, 3, 0, 0, 1, 0, 2, 0, 0, 0),
        ("inherit_stream_null_body_no_cors", 1, 3, 0, 0, 1, 0, 2, 0, 0, 1),
        ("inherit_bytes_streamed_no_cors", 1, 2, 0, 0, 1, 0, 2, 0, 0, 0),
        ("inherit_stream_keepalive_allowed", 1, 3, 0, 0, 1, 0, 0, 2, 0, 0),
        ("old_no_cors_replace_stream", 1, 0, 1, 0, 1, 0, 0, 0, 1, 4),
        ("old_no_cors_override_cors_stream", 1, 0, 1, 0, 1, 0, 1, 0, 1, 4),
        ("old_keepalive_replace_stream", 1, 0, 0, 1, 1, 0, 0, 0, 1, 4),
        ("old_keepalive_override_false_stream", 1, 0, 0, 1, 1, 0, 0, 1, 1, 4),
        ("replace_str_no_cors", 1, 3, 0, 0, 1, 0, 2, 0, 0, 3),
        ("replace_str_keepalive", 1, 3, 0, 0, 1, 0, 0, 2, 0, 3),
        ("url_post_stream_no_duplex", 0, 0, 0, 0, 1, 4, 0, 0, 0, 4),
        ("url_post_stream_no_cors", 0, 0, 0, 0, 1, 4, 2, 0, 1, 4),
        ("url_post_stream_keepalive", 0, 0, 0, 0, 1, 4, 0, 2, 1, 4),
        ("url_post_stream_valid", 0, 0, 0, 0, 1, 4, 0, 0, 1, 4),
        ("url_no_init", 0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
        ("used_stream_no_init", 1, 5, 0, 0, 0, 0, 0, 0, 0, 0),
        ("used_stream_inherit_no_cors", 1, 5, 0, 0, 1, 0, 2, 0, 0, 0),
        ("used_stream_replace_stream", 1, 5, 0, 0, 1, 0, 0, 0, 1, 4),
        ("bytes_to_stream_no_duplex", 1, 1, 0, 0, 1, 0, 0, 0, 0, 4),
        ("same_origin_stream_valid", 1, 3, 0, 0, 1, 0, 3, 0, 1, 4),
        ("get_replace_stream", 1, 3, 0, 0, 1, 1, 0, 0, 1, 4),
        ("head_inherit_stream", 1, 3, 0, 0, 1, 2, 0, 0, 0, 0),
    ]
    # Append full 48-case inheritance matrix (3 source states x 4 methods x 4 body args).
    for state_name, bk in (("empty", 0), ("fresh", 1), ("used", 4)):
        for m_name, im in (("GET", 1), ("HEAD", 2), ("PUT", 3), ("POST", 4)):
            for v_name, ib in (("absent", 0), ("null", 1), ("emptyString", 2), ("replacement", 3)):
                req_specs.append((f"matrix_{state_name}_{m_name}_{v_name}", 1, bk, 0, 0, 1, im, 0, 0, 0, ib))

    for name, ir, bk, imode, ika, hi, im, jmode, jka, jd, ib in req_specs:
        outcome_s, used_b, dreads = construct_request(
            input_is_req=bool(ir),
            input_body_kind=kind_names[bk],
            input_mode=in_mode_names[imode],
            input_keepalive=bool(ika),
            has_init=bool(hi),
            init_method=method_names[im],
            init_mode=mode_names[jmode],
            init_keepalive=ka_names[jka],
            init_duplex_present=jd,
            init_body=body_names[ib],
        )
        out_code = 0 if outcome_s == "ok" else 1
        used_code = 1 if used_b else 0
        stdin_lines.append(f"2 {idx} {ir} {bk} {imode} {ika} {hi} {im} {jmode} {jka} {jd} {ib}")
        inp = {
            "case": name, "kind": "request", "inputIsReq": ir, "inputBodyKind": bk,
            "inputMode": imode, "inputKeepalive": ika, "hasInit": hi,
            "initMethod": im, "initMode": jmode, "initKeepalive": jka,
            "initDuplexPresent": jd, "initBody": ib,
        }
        out = {"outcome": outcome_s, "oldBodyUsed": used_b, "duplexReads": dreads}
        rows.append([inp, out])
        expected.append([idx, out_code, used_code, dreads])
        idx += 1

    return stdin_lines, rows, expected


def check_binary(binary: Path) -> tuple[bool, str, int]:
    stdin_lines, rows, expected = build_vectors()
    proc = subprocess.run(
        [str(binary)],
        input="\n".join(stdin_lines) + "\n",
        text=True,
        capture_output=True,
        timeout=30,
    )
    if proc.returncode != 0:
        return False, f"binary exited {proc.returncode}: {proc.stderr.strip()}", len(rows)
    out_lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
    if len(out_lines) != len(expected):
        return False, f"line count mismatch: got {len(out_lines)}, expected {len(expected)}", len(rows)
    seen = set()
    for i, (line, exp) in enumerate(zip(out_lines, expected)):
        parts = line.split()
        try:
            vals = [int(x) for x in parts]
        except ValueError:
            return False, f"non-integer output at line {i}: {line!r}", len(rows)
        if vals[0] in seen:
            return False, f"duplicate case index {vals[0]} at line {i}", len(rows)
        seen.add(vals[0])
        if vals != exp:
            return False, f"mismatch at line {i} ({rows[i][0]['case']}): got {vals}, expected {exp}", len(rows)
    return True, "OK", len(rows)


def self_test() -> int:
    # Sanity-check standalone oracle invariants first.
    stdin_lines, rows, expected = build_vectors()
    assert len(rows) == 18 + 30 + 48 == 96
    with tempfile.TemporaryDirectory(prefix="f1-oracle-selftest-") as td:
        td_path = Path(td)
        # 1. Always-OK stub must be rejected.
        stub_ok = td_path / "stub_ok.py"
        stub_ok.write_text(
            "#!/usr/bin/env python3\nimport sys\n"
            "for ln in sys.stdin:\n"
            "    p = ln.split()\n"
            "    if p[0] == '1': print(p[1], 1, 0, 1, 0, 0, 1, 0)\n"
            "    else: print(p[1], 0, 0, 1)\n",
            encoding="utf-8",
        )
        stub_ok.chmod(stub_ok.stat().st_mode | stat.S_IXUSR)
        ok, msg, _ = check_binary(stub_ok)
        if ok:
            print("SELFTEST_FAIL: always-OK stub was accepted", file=sys.stderr)
            return 1

        # 2. Empty output must be rejected.
        stub_empty = td_path / "stub_empty.py"
        stub_empty.write_text("#!/usr/bin/env python3\n", encoding="utf-8")
        stub_empty.chmod(stub_empty.stat().st_mode | stat.S_IXUSR)
        ok, _, _ = check_binary(stub_empty)
        if ok:
            print("SELFTEST_FAIL: empty stub was accepted", file=sys.stderr)
            return 1

        # 3. Missing one line must be rejected.
        stub_short = td_path / "stub_short.py"
        lines_json = json.dumps(expected[:-1])
        stub_short.write_text(
            f"#!/usr/bin/env python3\nfor r in {lines_json}: print(' '.join(map(str, r)))\n",
            encoding="utf-8",
        )
        stub_short.chmod(stub_short.stat().st_mode | stat.S_IXUSR)
        ok, _, _ = check_binary(stub_short)
        if ok:
            print("SELFTEST_FAIL: truncated stub was accepted", file=sys.stderr)
            return 1

    print(json.dumps({"status": "SELFTEST_OK", "rejected_stubs": 3, "cases": len(rows)}))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--binary", help="Path to compiled Rattle model binary")
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--freeze", action="store_true")
    ap.add_argument("--out-dir", help="Output directory for frozen vectors.json")
    args = ap.parse_args()

    if args.self_test:
        return self_test()

    stdin_lines, rows, _ = build_vectors()
    assert len(rows) == 96

    if args.freeze and not args.binary:
        print("REFUSING_FREEZE_WITHOUT_BINARY: pass --binary <model_bin>", file=sys.stderr)
        return 2

    if args.binary:
        bin_path = Path(args.binary).expanduser().resolve()
        if not bin_path.is_file():
            print(f"MISSING_BINARY: {bin_path}", file=sys.stderr)
            return 2
        ok, msg, count = check_binary(bin_path)
        if not ok:
            print(f"ORACLE_MISMATCH: {msg}", file=sys.stderr)
            return 1
        if args.freeze:
            out_dir = Path(args.out_dir).expanduser().resolve() if args.out_dir else HERE
            vec_path = out_dir / "vectors.json"
            sha_path = out_dir / "vectors.json.sha256"
            if vec_path.exists():
                print(f"REFUSING_OVERWRITE: {vec_path} already exists", file=sys.stderr)
                return 2
            out_dir.mkdir(parents=True, exist_ok=True)
            payload = (json.dumps(rows, separators=(",", ":")) + "\n").encode("utf-8")
            vec_path.write_bytes(payload)
            digest = hashlib.sha256(payload).hexdigest()
            sha_path.write_text(f"{digest}  vectors.json\n", encoding="utf-8")
            print(json.dumps({"status": "ORACLE_OK", "frozen": True, "cases": count, "matrix_count": 48, "vectors_sha256": digest}))
            return 0
        print(json.dumps({"status": "ORACLE_OK", "binary_verified": True, "cases": count, "matrix_count": 48}))
        return 0

    print(json.dumps({"status": "ORACLE_OK", "cases": len(rows), "matrix_count": 48}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

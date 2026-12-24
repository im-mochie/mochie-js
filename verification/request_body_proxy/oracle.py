#!/usr/bin/env python3
"""Independent discrete-event oracle for F1 (Request body proxy & duplex rules).

Does not import or call the Go implementation. Computes expected outcomes
directly from Fetch Request / Streams proxy semantics for F01-F06, buffered
delivery, cancel forwarding, source classification, and the 48-case matrix.
"""
from dataclasses import dataclass, field
import json
import sys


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


def construct_request(
    *,
    input_is_req: bool,
    input_body_kind: str = "null",  # null | bytes | bytes_streamed | stream | used
    input_mode: str = "cors",
    input_keepalive: bool = False,
    input_duplex: str = "",
    has_init: bool = False,
    init_method: str | None = None,
    init_mode: str | None = None,
    init_keepalive: bool | None = None,
    init_duplex_present: bool = False,
    init_duplex: str | None = None,
    init_body: str = "absent",  # absent | null | emptyString | replacement | stream
) -> tuple[str, bool]:
    """Return (outcome, old_body_used). Outcome is 'ok' or 'TypeError'."""
    method = "POST" if (input_is_req and input_body_kind != "null") else "GET"
    mode = input_mode if input_is_req else "cors"
    keepalive = input_keepalive if input_is_req else False
    old_used = input_body_kind == "used"
    if not has_init:
        if input_is_req and input_body_kind != "null":
            if old_used:
                return ("TypeError", old_used)
            return ("ok", True)
        return ("ok", old_used)

    if init_duplex_present:
        if init_duplex != "half":
            return ("TypeError", old_used)
    if init_method is not None:
        method = init_method
    if init_mode is not None:
        mode = init_mode
    if init_keepalive is not None:
        keepalive = init_keepalive

    if init_body in ("emptyString", "replacement", "stream"):
        if method in ("GET", "HEAD"):
            return ("TypeError", old_used)
        if init_body == "stream":
            if not init_duplex_present:
                return ("TypeError", old_used)
            if mode == "no-cors":
                return ("TypeError", old_used)
            if keepalive:
                return ("TypeError", old_used)
        return ("ok", old_used)

    if input_is_req and input_body_kind != "null":
        if method in ("GET", "HEAD"):
            return ("TypeError", old_used)
        if mode == "no-cors" and input_body_kind == "stream":
            return ("TypeError", old_used)
        if old_used:
            return ("TypeError", old_used)
        return ("ok", True)
    return ("ok", old_used)


def run_oracle() -> dict:
    # F01: empty close without read
    s1 = ProxySim()
    s1.src_close()
    assert (s1.proxy_state, s1.src_locked, s1.delivered) == ("closed", False, [])

    # F02: empty error without read (reason preserved)
    s2 = ProxySim()
    s2.src_error_with("source failed")
    assert (s2.proxy_state, s2.proxy_error, s2.src_locked) == ("errored", "source failed", False)

    # F03: buffered chunk not dropped before read; unlocks on done
    s3 = ProxySim()
    s3.src_enqueue(b"AB")
    s3.src_close()
    assert s3.src_locked is True and s3.proxy_state == "readable"
    assert s3.proxy_read() == (b"AB", False)
    assert (s3.proxy_state, s3.src_locked, s3.delivered) == ("closed", False, [b"AB"])

    # Buffered error waits for buffered chunk (matches Node 24 / pipeTo waitWrites)
    s3e = ProxySim()
    s3e.src_enqueue(b"A")
    s3e.src_error_with("boom")
    assert s3e.src_locked is True and s3e.proxy_state == "readable"

    # Cancel forwarded once, cleanup completes, unlocks old
    s4 = ProxySim()
    s4.src_enqueue(b"A")
    s4.proxy_cancel("why")
    s4.proxy_cancel("second")
    assert (s4.cancel_count, s4.cancel_reason, s4.cleanup_done, s4.src_locked) == (1, "why", True, False)

    # F04, F05, F06 & valid replacement
    assert construct_request(
        input_is_req=True, input_body_kind="stream", input_duplex="half",
        has_init=True, init_body="stream",
    ) == ("TypeError", False)  # F04
    assert construct_request(
        input_is_req=True, input_body_kind="stream", input_duplex="half",
        has_init=True, init_body="stream", init_duplex_present=True, init_duplex="half",
        init_mode="no-cors",
    ) == ("TypeError", False)  # F05
    assert construct_request(
        input_is_req=True, input_body_kind="stream", input_duplex="half",
        has_init=True, init_body="stream", init_duplex_present=True, init_duplex="half",
        init_keepalive=True,
    ) == ("TypeError", False)  # F06
    assert construct_request(
        input_is_req=True, input_body_kind="stream", input_duplex="half",
        has_init=True, init_body="stream", init_duplex_present=True, init_duplex="half",
    ) == ("ok", False)
    assert construct_request(
        input_is_req=True, input_body_kind="stream", input_duplex="half",
        has_init=False,
    ) == ("ok", True)
    assert construct_request(
        input_is_req=True, input_body_kind="stream", input_duplex="half",
        has_init=True, init_mode="no-cors",
    ) == ("TypeError", False)
    assert construct_request(
        input_is_req=True, input_body_kind="bytes_streamed",
        has_init=True, init_mode="no-cors",
    ) == ("ok", True)

    # 48-case inheritance matrix
    matrix = {}
    for state in ("empty", "fresh", "used"):
        kind = "null" if state == "empty" else ("bytes" if state == "fresh" else "used")
        for method in ("GET", "HEAD", "PUT", "POST"):
            for variant in ("absent", "null", "emptyString", "replacement"):
                matrix[f"{state}/{method}/{variant}"] = list(construct_request(
                    input_is_req=True, input_body_kind=kind,
                    has_init=True, init_method=method, init_body=variant,
                ))
    assert len(matrix) == 48
    return {"status": "ORACLE_OK", "cases": 6 + 5 + 48, "matrix_count": len(matrix)}


if __name__ == "__main__":
    print(json.dumps(run_oracle()))
    sys.exit(0)

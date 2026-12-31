"""awprove CLI: run a proof live, or pin it as a self-testing gate.

    awprove run   proofs/app-operational.yaml         # drive + judge, exit 0/1/2
    awprove pin   proofs/app-operational.yaml [--out DIR]
    awprove check proofs/app-operational.yaml         # offline: proof is well-formed
                                                       # AND every assertion can fail
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from .fixtures import UnsynthesizableProofError, break_assertion, passing_observation
from .pin import gate_name, synthesize_gate
from .runner import _resolve_verify, http_vision, judge, run
from .spec import ProofError, load_proof


def _cmd_run(args) -> int:
    proof = load_proof(args.proof)
    hdrs: dict[str, str] = {}
    for kv in (args.header or []):
        if "=" not in kv:
            raise ProofError(f"--header must be KEY=VALUE, got {kv!r}")
        k, v = kv.split("=", 1)
        if not k.strip():
            raise ProofError(f"--header key must not be empty, got {kv!r}")
        hdrs[k.strip()] = v.strip()
    vision = None
    if args.vision_url:
        env = dict(os.environ)
        vision = http_vision(args.vision_url, verify=_resolve_verify(env), headers=hdrs or None)
    report = run(
        proof, browser_url=args.browser_url,
        screenshot_dir=args.screenshots, headers=hdrs or None, vision=vision,
    )
    print(report.to_json() if args.json else report.summarize())
    return report.exit_code()


def _cmd_pin(args) -> int:
    proof = load_proof(args.proof)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    ppath = Path(args.proof).resolve()
    src = synthesize_gate(proof, ppath, proof_rel=str(ppath))
    dest = out_dir / gate_name(proof)
    dest.write_text(src, encoding="utf-8", newline="\n")
    print(f"pinned {proof.name!r} -> {dest}")
    print("  register it: add a gate_lanes.yaml entry (lane: fleet-live) and run")
    print(f"  its --self-test in CI. Prove it now: python {dest} --self-test")
    return 0


def _check_proof_file(path: Path) -> tuple[bool, str]:
    proof = load_proof(path)
    try:
        good = passing_observation(proof)
    except UnsynthesizableProofError as exc:
        return False, f"CHECK FAIL: {proof.name}: {exc}"
    if not judge(proof, good).passed:
        return False, f"CHECK FAIL: {proof.name}: the fabricated passing page did not pass"
    for a in proof.assertions:
        rep = judge(proof, break_assertion(good, a))
        if rep.passed or not any((not r.ok) and r.id == a.id for r in rep.results):
            return False, f"CHECK FAIL: {proof.name}: assertion {a.id!r} cannot be shown to fail"
    return True, f"CHECK OK: {proof.name}: {len(proof.assertions)} assertion(s), each can fail"


def _cmd_check(args) -> int:
    """Offline: the proof loads, and every assertion provably can fail. No browser."""
    ok, msg = _check_proof_file(Path(args.proof))
    print(msg)
    return 0 if ok else 1


def _cmd_self_test(_args=None) -> int:
    """Offline self-test over every shipped proof YAML."""
    proofs_dir = Path(__file__).resolve().parent / "proofs"
    shipped = sorted(proofs_dir.glob("*.yaml"))
    if not shipped:
        print("SELF-TEST FAIL: no shipped proofs found")
        return 1
    all_ok = True
    for p in shipped:
        ok, msg = _check_proof_file(p)
        print(f"  {'PASS' if ok else 'FAIL'}  {msg}")
        all_ok = all_ok and ok
    print("SELF-TEST: awprove ok" if all_ok else "SELF-TEST: awprove failed")
    return 0 if all_ok else 1


def main(argv=None) -> int:
    # GENERATED doctor intercept (gen_aw_doctor.py) -- do not edit
    _dv = locals().get("argv")
    if (_dv if _dv is not None else __import__("sys").argv[1:])[:1] == ["doctor"]:
        from ._doctor import report
        return report()
    # GENERATED repo-state intercept (gen_aw_doctor.py) -- do not edit
    try:
        from awgit import state as _aw_state
    except Exception:
        _aw_state = None
    if _aw_state is not None:
        _sv = locals().get("argv")
        if _aw_state.cli_banner(_sv if _sv is not None else __import__("sys").argv[1:]):
            return 0
    ap = argparse.ArgumentParser(prog="awprove", description=__doc__)
    ap.add_argument(
        "--self-test",
        action="store_true",
        help="prove every shipped proof can pass and fail offline",
    )
    sub = ap.add_subparsers(dest="cmd")

    r = sub.add_parser("run", help="drive the journey and judge the render")
    r.add_argument("proof")
    r.add_argument("--json", action="store_true")
    r.add_argument("--browser-url", default=None)
    r.add_argument("--screenshots", default=None, help="dir for evidence screenshots")
    r.add_argument("--header", action="append",
                   help="k=v caller header for the browser service (e.g. X-User-Id=david); repeatable")
    r.add_argument("--vision-url", default=os.getenv("AWPROVE_VISION_URL") or None,
                   help="AitherVision-shaped endpoint (POST image+prompt) that answers a "
                   "proof's vision assertions; default $AWPROVE_VISION_URL")
    r.set_defaults(fn=_cmd_run)

    p = sub.add_parser("pin", help="emit a self-testing gate that pins this proof")
    p.add_argument("proof")
    p.add_argument("--out", default=".", help="directory to write the gate into")
    p.set_defaults(fn=_cmd_pin)

    c = sub.add_parser("check", help="offline: proof is well-formed and every assertion can fail")
    c.add_argument("proof")
    c.set_defaults(fn=_cmd_check)

    st = sub.add_parser("self-test", help="offline: verify every shipped proof can fail")
    st.set_defaults(fn=_cmd_self_test)

    args = ap.parse_args(argv)
    if args.self_test:
        return _cmd_self_test(args)
    if not args.cmd:
        ap.print_help()
        return 2
    try:
        return args.fn(args)
    except ProofError as exc:
        sys.stderr.write(f"awprove: {exc}\n")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

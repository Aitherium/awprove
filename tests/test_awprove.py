"""awprove engine tests — the self-testing discipline applied to the engine itself.

The load-bearing suite is `test_every_shipped_proof_can_fail`: for every proof this
package ships, it fabricates a passing page (verdict must be PASS) and, per assertion,
a page that breaks exactly that assertion (verdict must flip to FAIL naming it). That
is the same guarantee every GENERATED gate makes — proven here against the real proofs
so `awprove pin` can never emit a gate that cannot go red.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from awprove import (
    Observation,
    break_assertion,
    evaluate,
    judge,
    load_proof,
    passing_observation,
    synthesize_gate,
)
from awprove.spec import Assertion, Proof, ProofError

PROOFS_DIR = Path(__file__).resolve().parents[1] / "awprove" / "proofs"
SHIPPED = sorted(PROOFS_DIR.glob("*.yaml"))


def test_there_are_shipped_proofs():
    assert SHIPPED, "no proofs shipped — the example must exist for the self-test to bite"


@pytest.mark.parametrize("path", SHIPPED, ids=lambda p: p.name)
def test_every_shipped_proof_can_fail(path):
    proof = load_proof(path)
    good = passing_observation(proof)
    assert judge(proof, good).passed, f"{proof.name}: fabricated passing page did not pass"
    for a in proof.assertions:
        rep = judge(proof, break_assertion(good, a))
        assert not rep.passed, f"{proof.name}: breaking {a.id} did not fail the verdict"
        assert any((not r.ok) and r.id == a.id for r in rep.results), (
            f"{proof.name}: breaking {a.id} failed a DIFFERENT assertion"
        )


# ---- assertion predicates ---------------------------------------------------

def test_dom_present_and_absent():
    a = Assertion.from_dict({"id": "x", "dom_present": "Start", "dom_absent": "Sign in"})
    assert evaluate(a, Observation(text="Home Start Menu")).ok
    assert not evaluate(a, Observation(text="Sign in")).ok
    assert not evaluate(a, Observation(text="no dock here")).ok  # missing dom_present


def test_eval_true_missing_result_is_a_failure_not_a_pass():
    a = Assertion.from_dict({"id": "e", "eval_true": "window.x === 1"})
    assert not evaluate(a, Observation()).ok  # never evaluated -> FAIL
    assert evaluate(a, Observation(eval_results={"window.x === 1": True})).ok
    assert not evaluate(a, Observation(eval_results={"window.x === 1": False})).ok


def test_network_ok_uses_the_last_status():
    a = Assertion.from_dict({"id": "n", "network_ok": "/api/chat"})
    obs = Observation(network=[{"url": "/api/chat", "status": 500}, {"url": "/api/chat", "status": 200}])
    assert evaluate(a, obs).ok
    obs2 = Observation(network=[{"url": "/api/chat", "status": 401}])
    assert not evaluate(a, obs2).ok
    assert not evaluate(a, Observation()).ok  # no call seen -> FAIL


def test_url_matches_regex():
    a = Assertion.from_dict({"id": "u", "url_matches": r"app\.example\.com"})
    assert evaluate(a, Observation(url="https://app.example.com/x")).ok
    assert not evaluate(a, Observation(url="https://other.example.net/x")).ok


# ---- spec validation --------------------------------------------------------

def test_assertion_with_no_predicate_is_rejected():
    with pytest.raises(ProofError):
        Assertion.from_dict({"id": "empty", "describe": "checks nothing"})


def test_proof_with_no_assertions_is_rejected():
    with pytest.raises(ProofError):
        Proof.from_dict({"name": "n", "base": "https://x.test", "assert": []})


def test_proof_base_must_be_http():
    with pytest.raises(ProofError):
        Proof.from_dict({"name": "n", "base": "ftp://x", "assert": [{"id": "a", "dom_present": "z"}]})


def test_bad_regex_is_rejected_on_load():
    with pytest.raises(ProofError):
        Assertion.from_dict({"id": "a", "dom_present": "(", "regex": True})


# ---- pin synthesis ----------------------------------------------------------

def test_synthesized_gate_is_valid_python_and_carries_the_contract():
    proof = load_proof(PROOFS_DIR / "example-anon.yaml")
    src = synthesize_gate(proof, PROOFS_DIR / "example-anon.yaml")
    ast.parse(src)  # compiles
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("error")  # an invalid escape in the emitted source is a bug
        compile(src, "<synthesized-gate>", "exec")
    assert "--self-test" in src
    assert "def _self_test" in src
    assert "passing_observation" in src and "break_assertion" in src
    # DEAD is exit 2, never a pass.
    assert "sys.exit(2)" in src or "return 2" in src


def test_offline_judge_is_pure_no_browser_import_needed():
    # judge() must work with only an Observation — the whole self-test rests on this.
    proof = load_proof(PROOFS_DIR / "example-anon.yaml")
    rep = judge(proof, passing_observation(proof))
    assert rep.passed and rep.ran and rep.reachable


# ---- runner TLS + headers (the two defects the live run surfaced) -----------

def test_tls_verification_is_secure_by_default():
    from awprove.runner import _resolve_verify
    # default: verify. A standalone brick that talks to arbitrary services must not
    # silently disable TLS verification (the fleet's #4 security pattern).
    assert _resolve_verify({}) is True
    # explicit CA bundle (the fleet's internal CA chain) is honoured.
    assert _resolve_verify({"AWPROVE_BROWSER_CA": "/etc/ca-chain.pem"}) == "/etc/ca-chain.pem"
    # opting OUT is explicit, never the default.
    assert _resolve_verify({"AWPROVE_BROWSER_INSECURE": "1"}) is False
    assert _resolve_verify({"AWPROVE_BROWSER_INSECURE": "no"}) is True


def test_runner_has_no_unverified_tls_default():
    # Belt and braces: the source carries no hardcoded disable of TLS verification.
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "awprove" / "runner.py").read_text(encoding="utf-8")
    assert "verify=" + "False" not in src, "runner must not hardcode disabled TLS verification"


def test_consent_key_default_and_overrides():
    from awprove.spec import local_storage_seeds, resolve_storage_state
    p_default = Proof.from_dict({
        "name": "d", "base": "https://app.example.test",
        "assert": [{"id": "a", "dom_present": "ok"}],
    })
    seeds = local_storage_seeds(p_default, {"AWPROVE_AUTH_TOKEN": "tok"})
    assert any(s["name"] == "aither_consent" for s in seeds)
    # Proof YAML override
    p_yaml = Proof.from_dict({
        "name": "y", "base": "https://app.example.test",
        "session": {"consent_key": "custom-consent"},
        "assert": [{"id": "a", "dom_present": "ok"}],
    })
    assert any(s["name"] == "custom-consent" for s in local_storage_seeds(p_yaml, {"AWPROVE_AUTH_TOKEN": "tok"}))
    # Env override takes precedence
    st = resolve_storage_state(p_yaml, {"AWPROVE_AUTH_TOKEN": "tok", "AWPROVE_CONSENT_KEY": "env-consent"})
    ls_names = [x["name"] for x in st["origins"][0]["localStorage"]]
    assert "env-consent" in ls_names

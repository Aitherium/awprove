"""Hardening, regex fixture, DEAD mid-journey, CLI, and awprism handoff tests for awprove."""

from __future__ import annotations

import httpx
import pytest
from awprove import (
    Observation,
    Proof,
    ProofError,
    break_assertion,
    judge,
    passing_observation,
    run,
    synthesize_gate,
)
from awprove.cli import main as cli_main
from awprove.report import ProofReport


def test_spec_rejects_duplicate_ids_bad_types_and_negative_settle():
    with pytest.raises(ProofError, match="duplicate assertion id"):
        Proof.from_dict(
            {
                "name": "dup",
                "base": "https://app.example.test",
                "assert": [
                    {"id": "a", "dom_present": "hello"},
                    {"id": "a", "dom_absent": "error"},
                ],
            }
        )
    with pytest.raises(ProofError, match="settle_ms"):
        Proof.from_dict(
            {
                "name": "neg",
                "base": "https://app.example.test",
                "settle_ms": -5,
                "assert": [{"id": "a", "dom_present": "ok"}],
            }
        )
    with pytest.raises(ProofError, match="mapping"):
        Proof.from_dict(
            {
                "name": "bad-step",
                "base": "https://app.example.test",
                "steps": ["not-a-dict"],
                "assert": [{"id": "a", "dom_present": "ok"}],
            }
        )
    p = Proof.from_dict(
        {
            "name": "!!!",
            "base": "https://app.example.test",
            "assert": [{"id": "a", "dom_present": "ok"}],
        }
    )
    assert p.slug == "proof"


def test_observation_status_for_handles_malformed_entries():
    obs = Observation(
        network=[
            "not-a-dict",  # type: ignore[list-item]
            {"url": "/api/ok", "status": "bad"},
            {"url": "/api/none", "status": None},
            {"url": "/api/bool", "status": True},
            {"url": "/api/good", "status": 200},
        ]
    )
    assert obs.status_for("/api/ok") is None
    assert obs.status_for("/api/none") is None
    assert obs.status_for("/api/bool") is None
    assert obs.status_for("/api/good") == 200


def test_regex_dom_present_and_dom_absent_pass_and_break_cleanly():
    proof = Proof.from_dict(
        {
            "name": "regex proof",
            "base": "https://app.example.test",
            "assert": [
                {"id": "count", "dom_present": r"Items:\s+\d+", "regex": True},
                {"id": "no-err", "dom_absent": r"Error\s+\d+", "regex": True},
            ],
        }
    )
    good = passing_observation(proof)
    assert judge(proof, good).passed is True
    for a in proof.assertions:
        rep = judge(proof, break_assertion(good, a))
        assert rep.passed is False
        assert any((not r.ok) and r.id == a.id for r in rep.results)


def test_mid_journey_browser_failure_returns_dead_exit_2_not_traceback(monkeypatch):
    class _CrashMidJourney(httpx.BaseTransport):
        def handle_request(self, request: httpx.Request) -> httpx.Response:
            path = request.url.path
            if path == "/session/open":
                return httpx.Response(200, json={"session_id": "s/1"})
            if path.endswith("/act"):
                return httpx.Response(500, text="browser tab crashed")
            if path.endswith("/close"):
                return httpx.Response(200, json={"ok": True})
            return httpx.Response(404)

    real_client = httpx.Client

    def _patched_client(*args, **kwargs):
        kwargs["transport"] = _CrashMidJourney()
        return real_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "Client", _patched_client)

    proof = Proof.from_dict(
        {
            "name": "mid-crash",
            "base": "https://app.example.test",
            "steps": [{"act": "click", "selector": "#go"}],
            "settle_ms": 0,
            "assert": [{"id": "ok", "dom_present": "Loaded"}],
        }
    )
    rep = run(proof, browser_url="http://browser.test", env={"AWPROVE_BROWSER_URL": "http://browser.test"})
    assert rep.dead is True
    assert rep.exit_code() == 2
    assert "mid-journey" in rep.dead_reason


def test_synthesized_gate_has_no_monorepo_path_and_report_to_prism_symptom():
    proof = Proof.from_dict(
        {
            "name": "login",
            "base": "https://app.example.test",
            "assert": [{"id": "desk", "dom_present": "Desktop"}],
        }
    )
    src = synthesize_gate(proof, "login.yaml")
    assert "AitherOS/packages" not in src
    assert "pip install awprove" in src

    rep = judge(proof, Observation(url="https://app.example.test/lock", text="Sign in"))
    assert rep.exit_code() == 1
    symptom = rep.to_prism_symptom()
    assert "awprove FAIL on login" in symptom
    assert "desk" in symptom

    dead = ProofReport(
        name="login",
        base="https://app.example.test",
        ran=False,
        reachable=False,
        dead_reason="refused",
    )
    assert "awprove DEAD" in dead.to_prism_symptom()


def test_cli_self_test_and_malformed_header_refusal(tmp_path, capsys):
    assert cli_main(["--self-test"]) == 0
    assert "SELF-TEST: awprove ok" in capsys.readouterr().out

    pf = tmp_path / "p.yaml"
    pf.write_text(
        "name: t\nbase: https://app.example.test\nassert:\n  - id: a\n    dom_present: hi\n",
        encoding="utf-8",
    )
    rc = cli_main(["run", str(pf), "--header", "malformed-no-equals"])
    assert rc == 2
    assert "KEY=VALUE" in capsys.readouterr().err

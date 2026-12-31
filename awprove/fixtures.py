"""Fabricate a page that PASSES a proof and pages that each BREAK one assertion.

This is what makes an awprove gate self-testable. A generated gate's `--self-test`
does not need a browser: it asks this module for a synthetic Observation that
satisfies the proof, confirms the verdict is PASS, then for each assertion asks for
a variant that breaks exactly that assertion and confirms the verdict flips to FAIL
naming that assertion. If any of those flips does not happen, the gate cannot detect
that failure — and a gate that cannot go red is not a gate.
"""

from __future__ import annotations

import copy
import re

from .observation import Observation
from .spec import Assertion, Proof


class UnsynthesizableProofError(ValueError):
    """The proof's predicates contradict each other, so no single passing page
    exists (e.g. one assertion requires text that another forbids). Loud, never a
    silent 'self-test skipped'."""


def _literal_of(pattern: str) -> str:
    """A best-effort literal that a regex would match — strip anchors and the
    common metacharacters. Good enough for the path/host patterns proofs use;
    verified against the real regex before it is trusted."""
    lit = re.sub(r"[\\^$.*+?()\[\]{}|]", "", pattern)
    return lit or "x"


def _sample_for_regex(pattern: str) -> str | None:
    """Synthesize a short string matching common proof regex patterns, or None."""
    # Try simple expansions for \d, \s, \w, alternations (first branch), and stripped metachars.
    candidates: list[str] = [pattern]
    branch = pattern.split("|", 1)[0]
    for raw in (pattern, branch):
        expanded = raw.replace(r"\d", "0").replace(r"\s", " ").replace(r"\w", "a")
        expanded = re.sub(r"\\(.)", r"\1", expanded)
        cleaned = re.sub(r"[\^$*+?()\[\]{}]", "", expanded)
        candidates.extend([expanded, cleaned])
    candidates.append(_literal_of(pattern))
    for cand in candidates:
        if cand and re.search(pattern, cand):
            return cand
    return None


def passing_observation(proof: Proof) -> Observation:
    """One synthetic page on which every assertion in the proof holds."""
    present: list[str] = []
    for a in proof.assertions:
        if not a.dom_present:
            continue
        if a.regex:
            sample = _sample_for_regex(a.dom_present)
            if sample is None:
                raise UnsynthesizableProofError(
                    f"cannot synthesize text matching /{a.dom_present}/ for {a.id!r}"
                )
            present.append(sample)
        else:
            present.append(a.dom_present)
    text = " | ".join(present) + " | awprove-fixture-filler"
    for a in proof.assertions:
        if a.dom_absent:
            hit = re.search(a.dom_absent, text) if a.regex else (a.dom_absent in text)
            if hit:
                raise UnsynthesizableProofError(
                    f"assertion {a.id!r} forbids text {a.dom_absent!r} that another "
                    "assertion requires — the proof contradicts itself"
                )

    url = proof.base.rstrip("/")
    for a in proof.assertions:
        if a.url_matches and not re.search(a.url_matches, url):
            lit = _sample_for_regex(a.url_matches) or _literal_of(a.url_matches)
            candidate = f"{proof.base.rstrip('/')}/{lit.lstrip('/')}"
            if re.search(a.url_matches, candidate):
                url = candidate
            else:
                raise UnsynthesizableProofError(
                    f"cannot synthesize a url matching /{a.url_matches}/ for {a.id!r}"
                )

    eval_results = {a.eval_true: True for a in proof.assertions if a.eval_true}
    vision_results = {
        a.vision_question: a.vision_expect
        for a in proof.assertions if a.vision_question
    }
    network = [
        {"url": f"{proof.base.rstrip('/')}/{a.network_ok.lstrip('/')}", "status": 200}
        for a in proof.assertions if a.network_ok
    ]
    return Observation(
        url=url, title=f"{proof.name} (fixture)", text=text,
        eval_results=eval_results, vision_results=vision_results, network=network,
    )


def break_assertion(base: Observation, assertion: Assertion) -> Observation:
    """A copy of `base` mutated so exactly `assertion` fails. Breaks the assertion's
    first predicate — one failing predicate is enough to make the assertion fail, and
    the gate self-test only needs to prove the verdict can flip."""
    obs = copy.deepcopy(base)
    a = assertion
    if a.dom_present:
        if a.regex:
            obs.text = re.sub(a.dom_present, "", obs.text)
        else:
            obs.text = obs.text.replace(a.dom_present, "")
    elif a.dom_absent:
        if a.regex:
            sample = _sample_for_regex(a.dom_absent) or a.dom_absent
            obs.text = obs.text + " " + sample
        else:
            obs.text = obs.text + " " + a.dom_absent
    elif a.eval_true:
        obs.eval_results[a.eval_true] = False
    elif a.network_ok:
        obs.network = [
            {**c, "status": 503} if a.network_ok in str(c.get("url", "")) else c
            for c in obs.network
        ]
    elif a.vision_question:
        obs.vision_results[a.vision_question] = "no" if a.vision_expect != "no" else "yes"
    elif a.url_matches:
        obs.url = "about:blank"
        if re.search(a.url_matches, obs.url):
            obs.url = ""
    return obs

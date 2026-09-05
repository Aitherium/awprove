"""Evaluate one assertion against one Observation. Pure functions, no browser.

This module is the load-bearing seam of the whole product. Because an assertion is a
pure function of an Observation, the exact predicate that gates production can be run
against a FABRICATED Observation — a "good" one and a "broken" one — with no browser,
no network and no flake. That is what makes an awprove gate self-testable: the engine
can prove it goes red on a broken page without ever rendering one.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .observation import Observation
from .spec import Assertion


@dataclass
class AssertionResult:
    id: str
    ok: bool
    describe: str
    detail: str


def _contains(haystack: str, needle: str, is_regex: bool) -> bool:
    if is_regex:
        return re.search(needle, haystack) is not None
    return needle in haystack


def evaluate(assertion: Assertion, obs: Observation) -> AssertionResult:
    """Every supplied predicate must hold. The FIRST failing one names the reason,
    so a red gate says 'the lock screen text was present' rather than just 'failed'."""

    a = assertion
    fails: list[str] = []

    if a.dom_present and not _contains(obs.text, a.dom_present, a.regex):
        fails.append(f"expected text {a.dom_present!r} was NOT on the page")
    if a.dom_absent and _contains(obs.text, a.dom_absent, a.regex):
        fails.append(f"text {a.dom_absent!r} that must be absent WAS on the page")
    if a.url_matches and not re.search(a.url_matches, obs.url):
        fails.append(f"final url {obs.url!r} did not match /{a.url_matches}/")
    if a.eval_true:
        # The runner records the JS result under the expression text. A missing
        # result is a FAILURE, never a pass: an unevaluated probe proves nothing.
        if a.eval_true not in obs.eval_results:
            fails.append(f"eval {a.eval_true!r} was never evaluated (no result)")
        elif not obs.eval_results[a.eval_true]:
            fails.append(f"eval {a.eval_true!r} was falsey ({obs.eval_results[a.eval_true]!r})")
    if a.vision_question:
        ans = obs.vision_results.get(a.vision_question, "").strip().lower()
        if not ans:
            fails.append(f"vision question was never asked: {a.vision_question!r}")
        elif not ans.startswith(a.vision_expect):
            fails.append(
                f"vision answered {ans!r}, expected it to start with {a.vision_expect!r}"
            )
    if a.network_ok:
        status = obs.status_for(a.network_ok)
        if status is None:
            fails.append(f"no network call to {a.network_ok!r} was seen")
        elif status >= 400:
            fails.append(f"call to {a.network_ok!r} returned {status}")

    ok = not fails
    detail = "held" if ok else "; ".join(fails)
    return AssertionResult(id=a.id, ok=ok, describe=a.describe, detail=detail)


def evaluate_all(assertions: list[Assertion], obs: Observation) -> list[AssertionResult]:
    return [evaluate(a, obs) for a in assertions]

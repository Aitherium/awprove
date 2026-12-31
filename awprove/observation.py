"""What a real user's page actually looked like at a moment in a journey.

An Observation is the ONE thing every assertion is evaluated against, and it is a
plain data record with no browser attached. That separation is the whole design:
the runner produces an Observation by driving a live surface, but an assertion is a
*pure function* of an Observation, so the exact check that gates production can be
exercised offline against a fabricated Observation — which is how this engine proves
it can fail without a browser (the `--self-test` discipline, applied to the tool that
generates the tests).
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Observation:
    """A snapshot of the rendered page a real user would be looking at.

    `text` is the visible innerText (what the human reads), NOT the raw DOM — an
    HTTP 200 that renders "Sign in" to a signed-in user is a failure only
    visible here, never in the status code.
    """

    url: str = ""
    title: str = ""
    text: str = ""
    # Results the runner recorded live for the assertion's own probes, keyed by the
    # probe's source string. Offline fixtures provide these directly so a `eval_true`
    # or `vision` assertion is still deterministically checkable without a browser.
    eval_results: dict[str, object] = field(default_factory=dict)
    vision_results: dict[str, str] = field(default_factory=dict)
    # Network calls the page made during the step, as {url, status} — lets an
    # assertion fail on "the panel fetched /api/chat and got 401" even when the page
    # renders fine.
    network: list[dict] = field(default_factory=list)

    def status_for(self, url_substr: str) -> int | None:
        """The status of the last network call whose URL contains `url_substr`."""
        hit = None
        for call in self.network:
            if isinstance(call, dict) and url_substr in str(call.get("url", "")):
                hit = call
        if (
            not hit
            or "status" not in hit
            or hit["status"] is None
            or isinstance(hit["status"], bool)
        ):
            return None
        try:
            return int(hit["status"])
        except (TypeError, ValueError):
            return None

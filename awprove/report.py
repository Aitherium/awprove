"""The verdict of a proof run: PASS/FAIL per assertion, with the before/after evidence."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field

from .assertions import AssertionResult


@dataclass
class ProofReport:
    name: str
    base: str
    ran: bool                       # did the journey execute at all
    reachable: bool                 # was the browser service reachable
    results: list[AssertionResult] = field(default_factory=list)
    screenshots: list[str] = field(default_factory=list)
    dead_reason: str = ""           # set when the run could not judge (DEAD)
    observed_url: str = ""

    @property
    def passed(self) -> bool:
        return self.ran and bool(self.results) and all(r.ok for r in self.results)

    @property
    def dead(self) -> bool:
        """Could not judge: the browser was unreachable or the journey never ran.
        DEAD is exit 2, never a pass — 'I could not look' is not 'nothing is wrong'."""
        return not self.ran or not self.reachable

    def exit_code(self) -> int:
        if self.dead:
            return 2
        return 0 if self.passed else 1

    def summarize(self) -> str:
        if self.dead:
            return f"DEAD {self.name}: {self.dead_reason or 'could not judge'}"
        lines = [
            f"{'PASS' if self.passed else 'FAIL'} {self.name} ({self.base})",
        ]
        for r in self.results:
            mark = "ok  " if r.ok else "FAIL"
            lines.append(f"  [{mark}] {r.id}: {r.describe or r.detail}")
            if not r.ok:
                lines.append(f"         -> {r.detail}")
        if self.screenshots:
            lines.append(f"  screenshots: {', '.join(self.screenshots)}")
        return "\n".join(lines)

    def to_prism_symptom(self) -> str:
        """Format a failed or dead proof report as a symptom string for awprism."""
        if self.dead:
            reason = self.dead_reason or "browser unreachable"
            return f"awprove DEAD on {self.name} ({self.base}): {reason}"
        failed = [f"{r.id}: {r.detail}" for r in self.results if not r.ok]
        if not failed:
            return f"awprove PASS on {self.name} ({self.observed_url or self.base})"
        where = self.observed_url or self.base
        return f"awprove FAIL on {self.name} ({where}): " + "; ".join(failed)

    def to_json(self) -> str:
        d = asdict(self)
        d["passed"] = self.passed
        d["dead"] = self.dead
        d["exit_code"] = self.exit_code()
        return json.dumps(d, indent=2)

"""awprove — Aither World Prove.

Drive a page as the real user, check what actually rendered, and get a test that
goes red if it ever stops being true.

The loop this session ran by hand, generalized: a *proof* is a journey (acts on a
real browser) plus the truths that must hold on the rendered page — the failures an
HTTP 200 hides, like a lock screen shown to a signed-in user or an empty knowledge
base. `run` drives any AitherBrowser-shaped service and judges the result; `pin`
emits a self-testing gate so the truth can't silently regress.
"""

from __future__ import annotations

from .assertions import AssertionResult, evaluate, evaluate_all
from .fixtures import break_assertion, passing_observation
from .observation import Observation
from .pin import gate_name, synthesize_gate
from .report import ProofReport
from .runner import judge, run
from .spec import Assertion, Proof, ProofError, Step, load_proof

__version__ = "0.1.0"

__all__ = [
    "Assertion", "AssertionResult", "Observation", "Proof", "ProofError",
    "ProofReport", "Step", "break_assertion", "evaluate", "evaluate_all",
    "gate_name", "judge", "load_proof", "passing_observation", "run",
    "synthesize_gate", "__version__",
]

"""The proof spec: a journey a real user takes, and the truths that must hold at the end.

A proof is declarative on purpose. The thing being productized is not "a script that
checks a-tenant" — it is the LOOP: drive a surface as the real user, verify what actually
rendered, and pin each truth so it goes red if it ever stops being true. A proof file
is that loop written down once, so a person adds a new one without touching the engine.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


class ProofError(ValueError):
    """A proof file is malformed. Loud on load, never a silent skip."""


def _int_field(d: dict[str, Any], key: str, default: int, *, min_val: int | None = None) -> int:
    raw = d.get(key, default)
    if raw is None or raw == "":
        val = default
    elif isinstance(raw, bool):
        raise ProofError(f"{key} must be an integer, got {raw!r}")
    else:
        try:
            val = int(raw)
        except (TypeError, ValueError) as exc:
            raise ProofError(f"{key} must be an integer, got {raw!r}") from exc
    if min_val is not None and val < min_val:
        raise ProofError(f"{key} must be >= {min_val}, got {val}")
    return val


@dataclass
class Step:
    """One act in the journey, mirroring AitherBrowser's SESSION_ACTIONS so a proof
    reads like the thing a human would do: goto, click, fill, press, wait, eval."""

    act: str
    selector: str = ""
    text: str = ""
    value: str = ""
    x: int = 0
    y: int = 0
    timeout_ms: int = 15000

    _ALLOWED = {
        "goto", "click", "click_xy", "fill", "press", "select",
        "wait", "scroll", "eval",
    }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Step":
        if not isinstance(d, dict):
            raise ProofError(f"each step must be a mapping, got {type(d).__name__}")
        act = str(d.get("act", "")).strip().lower()
        if act not in cls._ALLOWED:
            raise ProofError(
                f"step act {act!r} is not one of {sorted(cls._ALLOWED)}"
            )
        t_key = "timeout_ms" if "timeout_ms" in d else "timeout"
        return cls(
            act=act,
            selector=str(d.get("selector", "")),
            text=str(d.get("text", "")),
            value=str(d.get("value", "")),
            x=_int_field(d, "x", 0),
            y=_int_field(d, "y", 0),
            timeout_ms=_int_field(d, t_key, 15000, min_val=0),
        )


@dataclass
class Assertion:
    """One truth that must hold on the rendered page. Every field is optional and
    ALL supplied ones must hold — an assertion with no predicate is a proof that
    proves nothing and is rejected on load."""

    id: str
    describe: str = ""
    dom_present: str = ""       # visible text that MUST appear
    dom_absent: str = ""        # visible text that must NOT appear
    url_matches: str = ""       # regex the final url must match
    eval_true: str = ""         # JS expression whose result must be truthy (live)
    vision_question: str = ""   # a yes/no question for a VLM about the screenshot
    vision_expect: str = "yes"  # the answer that means PASS (default "yes")
    regex: bool = False         # treat dom_present/dom_absent as regex, not substring
    network_ok: str = ""        # a URL substring whose last status must be < 400

    _PREDICATE_FIELDS = (
        "dom_present", "dom_absent", "url_matches",
        "eval_true", "vision_question", "network_ok",
    )

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Assertion":
        if not isinstance(d, dict):
            raise ProofError(f"each assertion must be a mapping, got {type(d).__name__}")
        aid = str(d.get("id", "")).strip()
        if not aid:
            raise ProofError("every assertion needs an id")
        a = cls(
            id=aid,
            describe=str(d.get("describe", "")),
            dom_present=str(d.get("dom_present", "")),
            dom_absent=str(d.get("dom_absent", "")),
            url_matches=str(d.get("url_matches", "")),
            eval_true=str(d.get("eval_true", "")),
            vision_question=str(d.get("vision_question", "")),
            vision_expect=str(d.get("vision_expect", "yes")).strip().lower(),
            regex=bool(d.get("regex", False)),
            network_ok=str(d.get("network_ok", "")),
        )
        if not any(getattr(a, f) for f in cls._PREDICATE_FIELDS):
            raise ProofError(
                f"assertion {aid!r} has no predicate — an assertion that checks "
                "nothing passes on everything (the silent-no-op class)"
            )
        if a.regex:
            for f in ("dom_present", "dom_absent"):
                pat = getattr(a, f)
                if pat:
                    try:
                        re.compile(pat)
                    except re.error as exc:
                        raise ProofError(
                            f"assertion {aid!r} {f} is not a valid regex: {exc}"
                        ) from exc
        if a.url_matches:
            try:
                re.compile(a.url_matches)
            except re.error as exc:
                raise ProofError(
                    f"assertion {aid!r} url_matches is not a valid regex: {exc}"
                ) from exc
        return a


@dataclass
class Proof:
    """A named journey plus the truths that must hold at the end of it."""

    name: str
    base: str
    steps: list[Step] = field(default_factory=list)
    assertions: list[Assertion] = field(default_factory=list)
    # How the browser gets the user's session. Either a storage_state dict, or the
    # three truthful-session seeds (cookie + user + consent) resolved from env.
    seed_cookie_env: str = "AWPROVE_AUTH_TOKEN"
    seed_user_env: str = "AWPROVE_AUTH_USER"
    cookie_domain: str = ""     # e.g. .aitherium.com — where the auth cookie is set
    settle_ms: int = 8000       # wait after the last step before observing
    engine: str = ""            # AitherBrowser engine hint (chromium/obscura/gpu)
    consent_key: str = "aither_consent"  # localStorage key for the consent seed
    consent_version: str = "1.0"  # the app's CONSENT_VERSION; a stale one is stripped on load
    # Opt-in: a same-origin endpoint that answers 200 only for a signed-in caller. When
    # set, the runner fetches it IN the page after seeding; anything but 200 means the
    # seeds did not produce a real session, and the run is DEAD (could not judge), never
    # FAIL. Off by default: an app whose auth API lives on another origin (app ->
    # app-api) answers its static shell's 404 on the page origin, so a default probe
    # would turn every run of such a proof into DEAD.
    verify_path: str = ""

    @property
    def slug(self) -> str:
        """A filename-safe id used for the generated gate and screenshots."""
        return re.sub(r"[^a-z0-9]+", "_", self.name.lower()).strip("_") or "proof"

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Proof":
        if not isinstance(d, dict):
            raise ProofError(f"proof must be a mapping, got {type(d).__name__}")
        name = str(d.get("name", "")).strip()
        base = str(d.get("base", "")).strip()
        if not name:
            raise ProofError("a proof needs a name")
        if not re.match(r"^https?://", base):
            raise ProofError(f"proof {name!r} base must be an http(s) url, got {base!r}")
        raw_steps = d.get("steps") or []
        if not isinstance(raw_steps, list):
            raise ProofError(f"proof {name!r} steps must be a list")
        steps = [Step.from_dict(s) for s in raw_steps]
        raw_asserts = d.get("assert") or d.get("assertions") or []
        if not isinstance(raw_asserts, list):
            raise ProofError(f"proof {name!r} assertions must be a list")
        assertions = [Assertion.from_dict(a) for a in raw_asserts]
        if not assertions:
            raise ProofError(
                f"proof {name!r} has no assertions — a journey that asserts nothing "
                "is a screenshot, not a proof"
            )
        seen_ids: set[str] = set()
        for a in assertions:
            if a.id in seen_ids:
                raise ProofError(f"proof {name!r} has duplicate assertion id {a.id!r}")
            seen_ids.add(a.id)
        sess = d.get("session") or {}
        if not isinstance(sess, dict):
            raise ProofError(f"proof {name!r} session must be a mapping")
        return cls(
            name=name,
            base=base,
            steps=steps,
            assertions=assertions,
            seed_cookie_env=str(sess.get("cookie_env", "AWPROVE_AUTH_TOKEN")),
            seed_user_env=str(sess.get("user_env", "AWPROVE_AUTH_USER")),
            cookie_domain=str(sess.get("cookie_domain", "")),
            settle_ms=_int_field(d, "settle_ms", 8000, min_val=0),
            engine=str(d.get("engine", "")),
            consent_key=str(sess.get("consent_key", "aither_consent") or "aither_consent"),
            consent_version=str(sess.get("consent_version", "1.0") or "1.0"),
            verify_path=_verify_path(sess),
        )


def _verify_path(sess: dict[str, Any]) -> str:
    """`session.verify_path`: opt-in; unset/`none`/`off`/`false` means no probe."""
    raw = sess.get("verify_path", "")
    if raw is None or raw is False:
        return ""
    val = str(raw).strip()
    if val.lower() in {"", "none", "off", "false"}:
        return ""
    # The probe carries the seeded bearer, so the path must stay on the page's origin.
    # A protocol-relative `//host/x` starts with "/" yet leaves it, and the browser's
    # URL parser reaches that shape from more spellings than the raw string shows: it
    # drops tab/CR/LF anywhere (`/\t/host/x`) and reads `\` as `/` (`/\host/x`). So no
    # control character or space is accepted at all, and the `//` test runs on the
    # value normalised the way a browser would normalise it.
    if _CONTROL_OR_SPACE.search(val):
        raise ProofError(
            f"session.verify_path must not contain control characters or spaces, got {val!r}")
    as_browser = val.replace("\\", "/")
    if not as_browser.startswith("/") or as_browser.startswith("//"):
        raise ProofError(f"session.verify_path must be a same-origin path, got {val!r}")
    return val


#: ASCII C0 controls, space and DEL: the URL parser strips or rewrites these.
_CONTROL_OR_SPACE = re.compile(r"[\x00-\x20\x7f]")


def load_proof(path: str | Path) -> Proof:
    p = Path(path)
    if not p.exists():
        raise ProofError(f"proof file not found: {p}")
    try:
        raw = yaml.safe_load(p.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ProofError(f"proof {p} is not valid YAML: {exc}") from exc
    if not isinstance(raw, dict):
        raise ProofError(f"proof {p} must be a mapping at the top level")
    return Proof.from_dict(raw)


def resolve_storage_state(proof: Proof, env: dict[str, str] | None = None) -> dict | None:
    """Build a Playwright storage_state from the truthful-session seeds in env.

    Returns None when no token is set (an anonymous public proof needs no session).
    Never reads or logs the token value beyond placing it in the cookie jar.
    """
    env = env if env is not None else dict(os.environ)
    token = env.get(proof.seed_cookie_env, "").strip()
    if not token:
        return None
    from urllib.parse import urlparse

    host = urlparse(proof.base).hostname or ""
    domain = proof.cookie_domain or host
    origins = []
    user = env.get(proof.seed_user_env, "").strip()
    ls = [{"name": "aither_auth_token", "value": token}]
    if user:
        ls.append({"name": "aither_auth_user", "value": user})
    # Consent is the third truthful-session seed. It MUST be a COMPLETE record: the OS
    # shell removes a consent record it considers malformed (measured 2026-09-04 — a
    # `{version,accepted}`-only seed was stripped from localStorage on load while the
    # auth seeds survived), which drops getConsent() to null and leaves a verified user
    # stuck on the lock screen because the desktop-skip is consent-gated. Match the
    # ConsentRecord shape (version, accepted, timestamp, userAgent, source).
    import json as _json

    consent_key = (
        env.get("AWPROVE_CONSENT_KEY", "").strip()
        or getattr(proof, "consent_key", "aither_consent")
        or "aither_consent"
    )
    consent_version = getattr(proof, "consent_version", "1.0") or "1.0"
    consent_record = {
        "version": consent_version,
        "accepted": True,
        "timestamp": "2026-01-01T00:00:00.000Z",
        "userAgent": "awprove",
        "source": "awprove-seed",
    }
    ls.append({"name": consent_key, "value": _json.dumps(consent_record)})
    origins.append({"origin": proof.base.rstrip("/"), "localStorage": ls})
    return {
        "cookies": [{
            "name": "aither_auth_token",
            "value": token,
            "domain": domain,
            "path": "/",
            "sameSite": "None",
            "secure": True,
        }],
        "origins": origins,
    }


def local_storage_seeds(proof: Proof, env: dict[str, str] | None = None) -> list[dict]:
    """The localStorage items a real signed-in session carries, as [{name, value}].

    AitherBrowser's session_open applies storage_state COOKIES only — it ignores the
    `origins`/localStorage half (measured 2026-09-04). The app rebuilds the auth
    localStorage from the cookie, but the consent record is a USER ACTION it never sets
    itself, so a seeded session lands on the consent-gated lock screen. The runner
    therefore injects these via eval + reload after opening the session.
    """
    env = env if env is not None else dict(os.environ)
    token = env.get(proof.seed_cookie_env, "").strip()
    if not token:
        return []
    import json as _json

    consent_key = (
        env.get("AWPROVE_CONSENT_KEY", "").strip()
        or getattr(proof, "consent_key", "aither_consent")
        or "aither_consent"
    )
    version = getattr(proof, "consent_version", "1.0") or "1.0"
    consent = _json.dumps({
        "version": version, "accepted": True,
        "timestamp": "2026-01-01T00:00:00.000Z",
        "userAgent": "awprove", "source": "awprove-seed",
    })
    seeds = [{"name": consent_key, "value": consent}]
    user = env.get(proof.seed_user_env, "").strip()
    if user:
        seeds.append({"name": "aither_auth_user", "value": user})
    seeds.append({"name": "aither_auth_token", "value": token})
    return seeds

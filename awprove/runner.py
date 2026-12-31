"""Drive a live surface as the real user, then judge what actually rendered.

Two halves, deliberately split:

* `judge(proof, observation)` is PURE — it maps a proof and an Observation to a
  verdict. Nothing here touches a network. This is the exact logic an awprove gate
  runs, and it is what the offline `--self-test` exercises against a fabricated
  broken page.

* `run(proof, ...)` is the live half — it opens an authenticated session on any
  AitherBrowser-shaped service, walks the journey's steps, records what the page
  became (text, url, JS probes, network), and hands that Observation to `judge`.

`run` speaks HTTP to a browser SERVICE it does not contain (the awrelay pattern: a
small client to a browser-shaped server, not a lift of AitherBrowser). It therefore
imports nothing from the monorepo and pip-installs on a stranger's machine.
"""

from __future__ import annotations

import os

from .assertions import evaluate_all
from .observation import Observation
from .report import ProofReport
from .spec import Proof, local_storage_seeds, resolve_storage_state

# Default to https: an AitherBrowser-shaped service serves TLS, and a plain-http default
# is what produced the RemoteDisconnected gap the live run surfaced. Secure by default
# (verify=True); a fleet caller sets AWPROVE_BROWSER_CA, a self-signed dev box sets
# AWPROVE_BROWSER_INSECURE, and a plain-http local service is named explicitly.
DEFAULT_BROWSER_URL = os.getenv("AWPROVE_BROWSER_URL", "https://127.0.0.1:8132")


def _resolve_verify(env: dict[str, str]):
    """TLS verification for the browser service — SECURE BY DEFAULT.

    A standalone brick cannot import the fleet's internal-CA helper, so it takes the
    CA the caller names instead of silently trusting nothing:

    * ``AWPROVE_BROWSER_CA=<path>``  -> verify against that CA bundle. On an internal
      fleet this is the internal CA chain (``ca-chain.pem``) — the right answer against a
      private internal TLS service, and the platform rule (never disable TLS
      verification; trust the internal CA) satisfied.
    * ``AWPROVE_BROWSER_INSECURE=1`` -> opt OUT explicitly, for a quick probe against a
      self-signed dev service. A stated decision, never the default.
    * otherwise                      -> verify=True.
    """
    ca = env.get("AWPROVE_BROWSER_CA", "").strip()
    if ca:
        return ca
    if env.get("AWPROVE_BROWSER_INSECURE", "").strip().lower() in {"1", "true", "yes"}:
        return False
    return True


def judge(proof: Proof, obs: Observation) -> ProofReport:
    """The pure verdict: does every assertion hold on this observation?"""
    results = evaluate_all(proof.assertions, obs)
    return ProofReport(
        name=proof.name,
        base=proof.base,
        ran=True,
        reachable=True,
        results=results,
        observed_url=obs.url,
    )


def _post(client, url, **kw):
    r = client.post(url, **kw)
    r.raise_for_status()
    return r.json()


def session_probe_js(verify_path: str) -> str:
    """In-page JS that fetches `verify_path` as the seeded user and returns its status.

    Sends the auth cookie (credentials: include) AND the seeded bearer read back from
    localStorage, so the probe asks exactly what the app will ask. The token is read
    in-page, never re-embedded in the script. Any exception resolves to status 0.
    """
    import json as _json

    return (
        "(async()=>{try{const t=localStorage.getItem('aither_auth_token');"
        f"const r=await fetch({_json.dumps(verify_path)},"
        "{credentials:'include',headers:t?{Authorization:'Bearer '+t}:{}});"
        "return r.status}catch(e){return 0}})()"
    )


def _status_of(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def http_vision(
    url: str,
    verify=True,
    headers: dict[str, str] | None = None,
    timeout: float = 150.0,
):
    """A vision callable over an AitherVision-shaped HTTP endpoint (awvision/pilot_look).

    POSTs ``{"image": <b64>, "prompt": <question>, "question": <question>}`` and returns
    the first non-empty ``answer``/``description``/``analysis``/``text`` field. A bare
    service url (no path) is taken to mean its ``/analyze`` route. Raises on transport
    errors or an empty answer so the runner reports DEAD, never a silent pass.
    """
    from urllib.parse import urlparse

    target = url.strip()
    if urlparse(target).path in ("", "/"):
        target = target.rstrip("/") + "/analyze"

    def _ask(screenshot_b64: str, question: str) -> str:
        import httpx

        with httpx.Client(timeout=timeout, verify=verify, headers=headers or {}) as c:
            data = _post(c, target, json={
                "image": screenshot_b64, "prompt": question, "question": question,
            })
        if isinstance(data, dict):
            for key in ("answer", "description", "analysis", "text"):
                val = data.get(key)
                if isinstance(val, str) and val.strip():
                    return val.strip()
        raise RuntimeError(f"vision endpoint {target} returned no answer")

    return _ask


def awvision_callable(**kwargs):
    """Optional lazy adapter using an installed `awvision` VisionClient
    for screenshot assertions.
    """
    def _ask(screenshot_b64: str, question: str) -> str:
        import base64
        import tempfile
        from pathlib import Path

        try:
            import awvision
        except ImportError as exc:
            raise RuntimeError("awvision is not installed (pip install awvision)") from exc

        raw = base64.b64decode(screenshot_b64)
        with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as fh:
            fh.write(raw)
            tmp_path = Path(fh.name)
        try:
            client = awvision.VisionClient(**kwargs)
            res = client.ask(str(tmp_path), question)
            ans = (
                res.get("answer") or res.get("text") or res.get("description")
                if isinstance(res, dict)
                else str(res)
            )
            if not ans or not str(ans).strip():
                raise RuntimeError("awvision returned an empty answer")
            return str(ans).strip()
        finally:
            tmp_path.unlink(missing_ok=True)

    return _ask


def run(
    proof: Proof,
    browser_url: str | None = None,
    env: dict[str, str] | None = None,
    screenshot_dir: str | None = None,
    vision=None,
    timeout: float = 90.0,
    headers: dict[str, str] | None = None,
) -> ProofReport:
    """Execute the journey against a live browser service and judge the result.

    `headers` (merged over the JSON in ``AWPROVE_BROWSER_HEADERS``) is caller identity
    for the browser service: driving an AUTHENTICATED session — one with a
    storage_state — needs an identified caller (AitherBrowser's `_require_identified`),
    so the fleet's browser wants an ``X-User-Id`` header. An anonymous session needs
    none.

    `vision` is an optional callable (screenshot_base64, question) -> answer_str, so
    a vision assertion works when awvision/pilot_look is wired and is reported DEAD
    (never silently passed) when a proof needs one and none is configured.
    """
    import base64
    import json as _json
    from pathlib import Path
    from urllib.parse import quote

    import httpx

    env = env if env is not None else dict(os.environ)
    resolved_url = browser_url or env.get("AWPROVE_BROWSER_URL") or DEFAULT_BROWSER_URL
    browser_url = resolved_url.rstrip("/")
    verify = _resolve_verify(env)

    hdrs: dict[str, str] = {}
    raw = env.get("AWPROVE_BROWSER_HEADERS", "").strip()
    if raw:
        try:
            parsed_hdrs = _json.loads(raw)
            if isinstance(parsed_hdrs, dict):
                hdrs.update({str(k): str(v) for k, v in parsed_hdrs.items()})
        except ValueError:
            pass
    if headers:
        hdrs.update(headers)

    needs_vision = any(a.vision_question for a in proof.assertions)
    if needs_vision and vision is None:
        vision_url = env.get("AWPROVE_VISION_URL", "").strip()
        if vision_url:
            vision = http_vision(vision_url, verify=verify, headers=hdrs)
    if needs_vision and vision is None:
        return ProofReport(
            name=proof.name, base=proof.base, ran=False, reachable=True,
            dead_reason="proof has a vision assertion but no vision endpoint is "
            "configured (pass vision=... or set AWPROVE_VISION_URL)",
        )

    storage_state = resolve_storage_state(proof, env)
    sid = None
    sid_q = ""
    try:
        with httpx.Client(timeout=timeout, verify=verify, headers=hdrs) as client:
            try:
                opened = _post(
                    client, f"{browser_url}/session/open",
                    json={
                        "url": proof.base,
                        "engine": proof.engine or None,
                        "storage_state": storage_state,
                    },
                )
            except (httpx.HTTPError, OSError, ValueError) as exc:
                hint = ""
                if browser_url.startswith("http://") and (
                    "disconnect" in str(exc).lower() or "without sending" in str(exc).lower()
                ):
                    # A TLS listener closes a plain-HTTP socket with no HTTP reply — the
                    # RemoteDisconnected signature. The fleet's AitherBrowser serves https.
                    hint = " (the service may be TLS-only — try an https:// browser url)"
                return ProofReport(
                    name=proof.name, base=proof.base, ran=False, reachable=False,
                    dead_reason=f"browser service unreachable at {browser_url}: {exc}{hint}",
                )
            if not isinstance(opened, dict):
                return ProofReport(
                    name=proof.name, base=proof.base, ran=False, reachable=False,
                    dead_reason=f"browser returned non-object open reply: {type(opened).__name__}",
                )
            sid = opened.get("session_id") or opened.get("sid") or opened.get("id")
            if not sid:
                return ProofReport(
                    name=proof.name, base=proof.base, ran=False, reachable=False,
                    dead_reason=f"browser did not return a session id: {opened!r}",
                )
            sid_q = quote(str(sid), safe="")

            # Inject localStorage the app expects but the browser service does not seed.
            # AitherBrowser applies storage_state COOKIES only, so a real session's
            # localStorage (notably the consent record, a user action the app never sets
            # from a cookie) must be written here: land on the origin, setItem each seed,
            # then reload so the app reads them on a fresh mount.
            seeds = local_storage_seeds(proof, env)
            if seeds:
                try:
                    _post(client, f"{browser_url}/session/{sid_q}/act",
                          json={"action": "goto", "value": proof.base, "timeout_ms": 25000})
                    setter = ";".join(
                        f"localStorage.setItem({_json.dumps(s['name'])},{_json.dumps(s['value'])})"
                        for s in seeds
                    )
                    _post(client, f"{browser_url}/session/{sid_q}/act",
                          json={"action": "eval", "value": setter})
                except (httpx.HTTPError, OSError, ValueError) as exc:
                    return ProofReport(
                        name=proof.name, base=proof.base, ran=False, reachable=True,
                        dead_reason=f"browser failed while seeding session: {exc}",
                    )

                # Seeded-session fidelity: seeds are only a claim. Ask the app, from
                # inside the session, whether it sees a signed-in user. Anything but 200
                # means the journey would run anonymous, and judging that page would
                # report the product broken when the SESSION is — so it is DEAD.
                if proof.verify_path:
                    try:
                        probe = _post(
                            client, f"{browser_url}/session/{sid_q}/act",
                            json={"action": "eval",
                                  "value": session_probe_js(proof.verify_path)},
                        )
                        status = _status_of((probe if isinstance(probe, dict) else {}).get("value"))
                    except (httpx.HTTPError, OSError, ValueError) as exc:
                        status, why = 0, f"probe error: {exc}"
                    else:
                        why = f"{proof.verify_path} answered {status or 'nothing'}"
                    if status != 200:
                        return ProofReport(
                            name=proof.name, base=proof.base, ran=False, reachable=True,
                            dead_reason=f"seeded session not verified ({why})",
                        )

            # Walk the journey — any browser transport/protocol failure mid-journey
            # is DEAD (could not judge), never an unhandled traceback (exit 1).
            try:
                for step in proof.steps:
                    body = {
                        "action": step.act, "selector": step.selector,
                        "text": step.text, "value": step.value,
                        "x": step.x, "y": step.y, "timeout_ms": step.timeout_ms,
                    }
                    _post(client, f"{browser_url}/session/{sid_q}/act", json=body)
                if proof.settle_ms:
                    _post(
                        client, f"{browser_url}/session/{sid_q}/act",
                        json={"action": "wait", "timeout_ms": proof.settle_ms},
                    )

                # Record the page the user is now looking at.
                observed = _post(client, f"{browser_url}/session/{sid_q}/observe", json={})
                if not isinstance(observed, dict):
                    return ProofReport(
                        name=proof.name, base=proof.base, ran=False, reachable=True,
                        dead_reason=(
                            "browser returned non-object observe reply: "
                            f"{type(observed).__name__}"
                        ),
                    )
            except (httpx.HTTPError, OSError, ValueError) as exc:
                return ProofReport(
                    name=proof.name, base=proof.base, ran=False, reachable=True,
                    dead_reason=f"browser failed mid-journey: {exc}",
                )

            net = []
            try:
                net = client.get(f"{browser_url}/session/{sid_q}/network").json()
                if isinstance(net, dict):
                    net = net.get("network") or net.get("responses") or []
            except (httpx.HTTPError, OSError, ValueError):
                net = []

            obs = Observation(
                url=str(observed.get("url", "") or ""),
                title=str(observed.get("title", "") or ""),
                text=str(observed.get("text", "") or ""),
                network=net if isinstance(net, list) else [],
            )

            # Live JS probes for eval_true assertions.
            for a in proof.assertions:
                if a.eval_true:
                    try:
                        res = _post(
                            client, f"{browser_url}/session/{sid_q}/act",
                            json={"action": "eval", "value": a.eval_true},
                        )
                    except (httpx.HTTPError, OSError, ValueError) as exc:
                        return ProofReport(
                            name=proof.name, base=proof.base, ran=False, reachable=True,
                            dead_reason=f"browser eval probe failed for {a.id!r}: {exc}",
                        )
                    obs.eval_results[a.eval_true] = (
                        res.get("value") if isinstance(res, dict) else None
                    )

            # Vision probes.
            if needs_vision:
                shot = observed.get("screenshot_base64", "")
                if not shot:
                    return ProofReport(
                        name=proof.name, base=proof.base, ran=False, reachable=True,
                        dead_reason="vision assertion needs a screenshot and the browser "
                        "returned none",
                    )
                for a in proof.assertions:
                    if a.vision_question:
                        try:
                            obs.vision_results[a.vision_question] = vision(
                                shot, a.vision_question)
                        except Exception as exc:  # noqa: BLE001 — a dead eye is DEAD, not FAIL
                            return ProofReport(
                                name=proof.name, base=proof.base, ran=False,
                                reachable=True,
                                dead_reason=f"vision endpoint failed: {exc}",
                            )

            report = judge(proof, obs)

            # Persist the evidence screenshot.
            if screenshot_dir and observed.get("screenshot_base64"):
                Path(screenshot_dir).mkdir(parents=True, exist_ok=True)
                out = Path(screenshot_dir) / f"{proof.slug}.jpeg"
                out.write_bytes(base64.b64decode(observed["screenshot_base64"]))
                report.screenshots.append(str(out))
            return report
        # end with
    finally:
        if sid_q:
            try:
                with httpx.Client(timeout=15.0, verify=verify, headers=hdrs) as c:
                    c.post(f"{browser_url}/session/{sid_q}/close")
            except Exception:  # noqa: BLE001 — best-effort cleanup, never masks the verdict
                pass

# awprove

**Drive a page as the real user, check what actually rendered, and get a test that
goes red if it ever stops being true.**

Every failure that enrages a user answers HTTP 200: a lock screen shown to someone
already signed in, an empty knowledge base, a chat panel that says "backend
unavailable". A route probe, a healthcheck and a unit suite all pass while the product
is unusable — because none of them looks at what the page *became*. And the one-off
script that finally catches it gets thrown away, so the same class regresses a week
later with nothing watching.

awprove is that loop, written down: a **proof** is a browser journey plus the truths
that must hold on the rendered page, and `awprove pin` turns a proof into a
self-testing gate so the truth can't silently regress.

## The loop

```
drive  ->  awprove opens an authenticated session on any AitherBrowser-shaped
           service and walks the journey's steps (goto/click/fill/press/eval)
see    ->  it records what the page became: visible text, url, JS probes, network
check  ->  every assertion is judged against that — dom_present / dom_absent /
           url_matches / eval_true / network_ok / a VLM question about the screenshot
pin    ->  `awprove pin` emits check_awprove_<name>.py, a gate with a --self-test
           that fabricates a passing page and, per assertion, a page that breaks
           exactly that assertion, and proves the verdict flips. No browser needed.
```

## Install

```bash
pip install awprove          # or, in the monorepo: pip install -e AitherOS/packages/awprove
```

## Use

```bash
# offline: the proof is well-formed AND every assertion provably can fail
awprove check proofs/example-anon.yaml

# live: drive the journey and judge the render (exit 0 pass / 1 fail / 2 could-not-judge)
awprove run proofs/example-anon.yaml --browser-url https://127.0.0.1:8132

# pin it: emit a self-testing gate that fails if the truth stops being true
awprove pin proofs/example-anon.yaml --out .
python check_awprove_example_anon.py --self-test
```

A proof is a small YAML file — see [`awprove/proofs/example-anon.yaml`](awprove/proofs/example-anon.yaml):

```yaml
name: example-anon
base: https://example.com
steps:
  - act: goto
    value: /
assert:
  - id: the_page_renders_its_own_heading
    describe: the visible page is the one we asked for, not an error shell
    dom_present: "Example Domain"
    dom_absent: "This page ran into an error"
```

For a signed-in journey, add a `session:` block naming the env vars that hold the
auth token and user profile; awprove seeds the three truthful-session items (auth
cookie, user localStorage, consent) so a signed-in user is a signed-in user, not the
logged-out shell.

Seeds are only a claim. Set `session.verify_path` (e.g. `/api/auth/me`) and, after
seeding, awprove asks the app from inside the session whether it sees a signed-in
user: it fetches that same-origin path with the seeded cookie and bearer. Anything but
a 200 makes the run DEAD (exit 2, "seeded session not verified"), never FAIL, because
judging an anonymous page would blame the product for a broken session. The probe is
off by default: the path must be served by the page's own origin, and an app whose
auth API lives on another origin (app -> app-api) would answer its static shell's
404. Absolute URLs, protocol-relative `//host` paths (also spelled `/\host`), and any
path holding a control character or space (a browser drops a tab or newline, so
`/<tab>/host` is `//host`) are refused.

A `vision_question` assertion needs an eye: pass `--vision-url` (or set
`AWPROVE_VISION_URL`) to an endpoint that takes `{"image", "prompt"}` and answers
with `answer`/`description`/`text`. With none configured, or when it fails, the run
is DEAD rather than silently passed.

## Why it's a client, not a service

awprove drives any **AitherBrowser-shaped** browser service over HTTP and imports
nothing from the platform, so it pip-installs and runs on a stranger's machine. The
browser engine (the fleet's AitherBrowser, or a local Obscura) is the organ; awprove
is the loop. Same move as `awrelay` (a relay client, not the relay service).

## Design note: why the engine can self-test

An assertion is a **pure function of an Observation** (`awprove.assertions.evaluate`).
That is the whole trick: the exact predicate that gates production runs against a
*fabricated* Observation — a good one and a broken one — with no browser, no network
and no flake. So every generated gate carries a real `--self-test`, and the engine
itself is gated by `check_awprove_engine.py` (AWP001/AWP002).

Apache-2.0.

# Changelog

## [0.1.0] - 2026-11-26

### Added

- Declarative user-journey proof engine (`awprove.spec`, `awprove.runner`, `awprove.assertions`, `awprove.report`) with offline `--self-test` verification and configurable consent key override (`session.consent_key` / `AWPROVE_CONSENT_KEY`).
- CLI entrypoint (`awprove`) and built-artifact moat boundary verification (`scripts/check_moat_boundary.py`).

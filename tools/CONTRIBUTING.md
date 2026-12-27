# Contributing

Thanks for helping! The basics:

1. `make setup`, then `make test` and `make lint` must pass.
2. Python: ruff-clean, type hints, tests in `pipeline/tests/` for anything that doesn't need the network.
3. Go: `gofmt`, `go vet`, handler tests with `httptest`. Keep dependencies minimal (currently just the SQLite driver).
4. JS: plain ES modules, no build step, no frameworks. Every colour scheme must stay colour-blind-safe
   (Okabe–Ito / blue–orange), and every interaction must work from the keyboard.
5. Never commit data (`data/`, `*.fits`), secrets or `.env`.
6. Be polite to upstream services: keep IRSA fetches ≤ 4 parallel, Horizons sequential, and cache every answer.

Scientific changes (thresholds, matching, calibration) should include before/after numbers on the demo fields
(candidate counts, difference-map RMS) in the PR description.

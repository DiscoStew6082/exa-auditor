# exa-auditor

Two small tools against the Exa Public API v2 (`https://api.exa.ai`):

1. **Linter** — scans a codebase for deprecated/removed Exa API usage and flags each hit with `file:line` and the documented replacement. The rule source of truth is `rules/deprecations.yaml`, transcribed from https://exa.ai/docs/reference/deprecations (2026-11-27).
2. **Conformance harness** — one script that calls the live current endpoints (`/search` in `auto` and `lite` modes, `/contents` with urls, `/answer` with `stream: true` and with `outputSchema`), plus one removed-parameter case expected to return HTTP 400, and writes raw request/response records to `results/`.

The README also carries a KB-style section: one entry per observed error code with a minimal reproduction and the fix.

Auth: `EXA_API_KEY` from the environment, never printed or committed.

Current live endpoints (v2): `POST /search`, `POST /contents` (max 100 urls/ids, `ids` or `urls` not both), `POST /answer` (models: `exa`, `exa-pro`, `exa-research`, `exa-fast`; SSE streaming; JSON Schema `outputSchema`). `/findSimilar` still responds but is deprecated — do not use it in new code.
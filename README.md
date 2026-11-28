# exa-auditor

Two small tools against the Exa Public API v2 (`https://api.exa.ai`):

1. **Linter** — scans a codebase for deprecated/removed Exa API usage and flags each hit with `file:line` and the documented replacement. The rule source is `rules/deprecations.yaml`, adapted from https://exa.ai/docs/reference/deprecations (2026-11-27): 15 selected rule families; the page also documents retired `/research/*` endpoints (HTTP 410), not covered here.
2. **Conformance harness** — one script that calls the live current endpoints (`/search` in `auto` and `lite` modes, `/contents` with urls, `/answer` with `stream: true` and with `outputSchema`), plus one removed-parameter case expected to return HTTP 400, and writes raw request/response records to `results/`.

Current live endpoints (v2): `POST /search`, `POST /contents` (max 100 urls/ids, `ids` or `urls` not both), `POST /answer` (models: `exa`, `exa-pro`, `exa-research`, `exa-fast`; SSE streaming; JSON Schema `outputSchema`). `/findSimilar` still responds but is deprecated — do not use it in new code.

## Usage

Run from the repository root with Python 3.14. The linter needs PyYAML; the harness uses only the standard library.

```sh
uv run --no-project --python 3.14 --with pyyaml python3 -m exa_auditor lint fixtures
# With EXA_API_KEY already set in the environment:
uv run --no-project --python 3.14 python3 -m exa_auditor harness
```

Replace `fixtures` with the directory to scan. The linter reports one finding per matching rule per line in `.py`, `.js`, and `.ts` files. It matches text, not syntax, so comments and unrelated uses of the same names may also be reported.

## Scope and limitations

The linter is a text-pattern scanner, not an AST parser, so a clean result means "no flagged patterns found", not "fully conforms to the current API". Known false negatives: deprecated parameters nested under a `contents` object written as separate object keys, camelCase-flattened names such as `highlightsNumSentences`, response-field paths broken across code (the rules match the documented `results[].score` spelling), and `subpageTarget`, which is only deprecated on `/search` but valid on `/contents`, so the rule cannot be scoped by endpoint. A conformance claim needs the live harness, not the linter alone.

Server-side aliasing is a second blind spot that no scanner over the wrapper code can close: Exa's hosted MCP layer maps flattened parameter names to deprecated REST parameters (`subpages` → `contents.subpages`, `contextMaxCharacters` → `contents.context` on `/search`). In a 2026 audit these were caught only by cross-checking Exa's public MCP server source against the deprecation docs, not by this linter; they were removed from the audited wrapper manually.

`fixtures/production-schema.ts` is a reduced, adapted reproduction of the deprecated parameters that a 2026 audit found in a real production tool schema, with their deprecation-era descriptions preserved. It is not a complete copy of that schema and does not cover every parameter Exa has deprecated. `tests/check_fixtures.py` asserts the linter flags each marked line — same file, line, order, rule, and fix text — and stays silent on the modern equivalents.

The harness sends six live requests without retries or redirects. It exits nonzero if any case fails its expected status or response check; the intentional HTTP 400 counts as a pass. Each run replaces the six local `results/*.json` records, including the response body on HTTP errors and the SSE body as received. Authentication headers are not recorded, and `results/` is ignored by Git.

## Error KB

### 400 `INVALID_REQUEST_BODY`: removed `tweet` category

With normal authentication, send `POST https://api.exa.ai/search` with this JSON body:

```json
{"query":"Python programming language official website","numResults":1,"type":"auto","category":"tweet"}
```

Observed response: `Invalid request body | The "tweet" category is no longer supported.`

**Fix:** Omit `category`. The harness's matching `auto` request without it returned HTTP 200.
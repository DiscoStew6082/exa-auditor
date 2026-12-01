# exa-auditor

Two small tools against the Exa Public API v2 (`https://api.exa.ai`):

1. **Linter** — scans a codebase for deprecated/removed Exa API usage and flags each hit with `file:line` and the documented replacement. The rule source is `rules/deprecations.yaml`, adapted from https://exa.ai/docs/reference/deprecations (2026-11-27): 15 selected rule families; the page also documents retired `/research/*` endpoints (HTTP 410), not covered here.
2. **Conformance harness** — nine live cases covering Search, Contents, Answer, and Agent runs, including two intentional HTTP 400 responses. Writes local evidence to `results/`.

Search, Contents, and Answer endpoints (v2): `POST /search`, `POST /contents` (max 100 urls/ids, `ids` or `urls` not both), `POST /answer` (models: `exa`, `exa-pro`, `exa-research`, `exa-fast`; SSE streaming; JSON Schema `outputSchema`). `/findSimilar` still responds but is deprecated — do not use it in new code.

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

## Live conformance cases

| Case | Request and pass condition |
| --- | --- |
| `search-auto` | `POST /search` with `type: auto`; HTTP 200 and nonempty results, each with a truthy `url` field. |
| `search-lite` | `POST /search` with `type: lite`; HTTP 200 and nonempty results, each with a truthy `url` field. |
| `contents-urls` | `POST /contents` with `urls`; HTTP 200 and nonempty results, each with a truthy `url` field. |
| `answer-stream` | `POST /answer` with `stream: true`; HTTP 200 and `text/event-stream` with at least one event carrying a nonempty string field, no `ERROR`-tagged event, and `[DONE]`. |
| `answer-schema` | `POST /answer` with `outputSchema`; HTTP 200 and an answer object containing only a nonempty `capital` string. |
| `search-removed-category` | `POST /search` with `category: tweet`; HTTP 400 with the removal diagnostic. |
| `agent-invalid-effort` | `POST /agent/runs` with an invalid `effort`; HTTP 400 whose body names the `effort` field as invalid. |
| `agent-run-lifecycle` | Scan for leftover harness-signature runs (report-only), create one run with `effort: minimal` and `budget.maxCostDollars: 1`, poll it, then delete it. See the Agent lifecycle proof below. |
| `agent-cancel-path` | Scan for leftover harness-signature runs (report-only), create one run, cancel it immediately, require a 2xx cancellation acknowledgment and a cancellation terminal state, then delete it. |

The harness does not retry or follow redirects. It exits nonzero on failure; both intentional HTTP 400 responses count as passes when their checks match. A successful harness run writes nine `results/*.json` records. Response bodies are stored parsed and re-serialized after redaction of the API key, including decoded values; raw response text is never retained (a JSON body can encode key characters as unicode escapes that a plain text replacement cannot see). Authentication headers are not recorded, and `results/` is ignored by Git. Each agent case starts by listing the account's agent runs and REPORTING any run whose query and effort exactly match the harness's own signature; it never deletes them automatically. The API exposes no ownership metadata, so an automated delete could remove a run created by a human or a concurrent execution on the same account. The scan paginates with the cursor while the API returns one and records `complete: false` with a note when it cannot finish, instead of silently claiming coverage. Cleaning up a stranded run from an interrupted execution is a deliberate manual step: find its id in the `orphan_scan` report and `DELETE /agent/runs/{id}` yourself after confirming from `status` and `createdAt` that it is yours.

### Agent lifecycle proof

The primary path requires a poll that returned HTTP 200 for this run's id, a `completed` terminal state, numeric cost or usage evidence (a legitimate zero counts; a bare key with `null` does not), and a 2xx DELETE. A `completed` run without cost evidence fails outright: it cannot be cancelled, so the fallback must not rescue it. On a polling timeout or a non-completed terminal state, the fallback cancels the run, polls again, and passes only when the cancellation acknowledgment was 2xx and the run reached a cancellation terminal state (`cancelled`, `canceled`, or `stopped`) — a `completed`, `failed`, or `error` state after a cancel request means cancellation lost the race and fails the case. A failed or unacknowledged DELETE fails the case in both paths, and cleanup is attempted in a `finally` block even when polling raises.

On 2026-12-01, against this hardened harness, all nine cases passed live. Agent creation returned HTTP 200 with a flat run object. All three lifecycle polls returned HTTP 200 for the created run's id: `running`, `running`, then `completed`. The terminal response reported `usage.searches: 3` and `costDollars.total: 0.012` USD. DELETE returned HTTP 200 with `deleted: true`; a separate verification GET returned HTTP 404 `RUN_NOT_FOUND`. That GET is not part of the harness. Both agent cases' orphan scans reported `complete: true` with no leftovers. The cancellation branch is exercised directly by `agent-cancel-path` on every run: cancel returned HTTP 200, the poll confirmed `cancelled` with `stopReason: cancelled`, and the cancelled run also recorded `costDollars.total: 0.012` USD.

## Error KB

### 400 `INVALID_REQUEST_BODY`: removed `tweet` category

With normal authentication, send `POST https://api.exa.ai/search` with this JSON body:

```json
{"query":"Python programming language official website","numResults":1,"type":"auto","category":"tweet"}
```

Observed response: `Invalid request body | The "tweet" category is no longer supported.`

**Fix:** Omit `category`. The harness's matching `auto` request without it returned HTTP 200.

### 400 `INVALID_REQUEST`: Agent run schema rejection

`POST /agent/runs` with `effort: "bogus-not-an-effort-tier"` returned HTTP 400 `INVALID_REQUEST`: `Request body does not match Agent run schema.` The detail reported `invalid_value` at `["effort"]` and listed `minimal`, `low`, `base`, `medium`, `high`, `xhigh`, `ultra`, and `auto` as valid options. Use a supported effort; the lifecycle case uses `minimal`.

An earlier request with `budget.maxCostDollars: 0.10` returned the same status, code, and message. Its detail reported `too_small` at `["budget", "maxCostDollars"]`, minimum `1` (inclusive), with `Too small: expected number to be >=1`. Set the cap to at least `1`. The minimum is a floor on the cap, not a fee; the observed lifecycle run cost $0.012. The immediate-cancellation run was also not free: it reached `cancelled` after three searches and recorded the same $0.012.

### 402 vs. 429: payment vs. throttling

Per [Exa's error codes](https://exa.ai/docs/admin/error-codes), HTTP 402 indicates exhausted credits or budget; a missing API key can also trigger `X402_PAYMENT_REQUIRED`. Check credentials and available credits or budget rather than retrying unchanged. HTTP 429 indicates a rate or concurrency limit; respect `Retry-After` when present. Neither status was reproduced in this verification.
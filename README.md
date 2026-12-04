# exa-auditor

Two tools for the Exa Public API v2 (`https://api.exa.ai`):

- **Linter:** reports deprecated or removed usage as `file:line` with a suggested replacement. [The rule table](rules/deprecations.yaml) covers 15 selected families, adapted from [Exa's deprecation reference](https://exa.ai/docs/reference/deprecations) on 2026-11-27. It does not cover the retired `/research/*` endpoints.
- **Conformance harness:** runs nine live cases for Search, Contents, Answer, and Agent runs, then writes local evidence to `results/`.

## Usage

Run from the repository root. This example uses Python 3.14. The linter needs PyYAML; the harness uses only the standard library.

```sh
uv run --no-project --python 3.14 --with pyyaml python3 -m exa_auditor lint fixtures
```

Replace `fixtures` with the directory to scan. The linter reports one finding per matching rule per line in `.py`, `.js`, and `.ts` files.

**Live run: use only an account you are authorized to test and incur charges on.** Set `EXA_API_KEY` in your environment before running the harness. Do not put the key in source, command arguments, or shared logs. The Agent lifecycle and cancellation cases each create one run with `effort: minimal` and `budget.maxCostDollars: 1`, then attempt to delete that run. The budget is a cap requested from Exa, not a fee or proof of what Exa will bill. Even immediate cancellation can incur charges. Read [Orphan cleanup](#orphan-cleanup) before running.

```sh
uv run --no-project --python 3.14 python3 -m exa_auditor harness
```

## Scope and limitations

The linter matches text, not syntax. It can flag comments and unrelated code, and miss nested keys on separate lines, flattened names such as `highlightsNumSentences`, or response paths split across lines. It flags `subpageTarget` without endpoint context: it is deprecated on `/search`, but the same name on `/contents` can be a false positive. A clean scan only means no flagged patterns were found. Live cases provide sampled evidence, not full API conformance.

Local scanning cannot see a hosted wrapper's server-side alias translation. Check the hosted mapping against the deprecation reference before assuming a flattened parameter is safe. [The production-schema fixture](fixtures/production-schema.ts) is a reduced, adapted reproduction of parameters found in a 2026 production audit, with their deprecation-era descriptions preserved. [The fixture checker](tests/check_fixtures.py) compares the marked findings by file basename, line, order, rule, and fix text and checks for unexpected findings.

## Live conformance cases

The harness samples result URLs from `POST /search` (`auto` and `lite`) and `POST /contents` (`urls`), and tests SSE streaming and JSON Schema `outputSchema` on `POST /answer`. Do not use deprecated `/findSimilar` in new code. Two deliberate HTTP 400 cases check for diagnostics about the removed `tweet` category and an unsupported Agent `effort`. See [the harness source](exa_auditor/harness.py) for exact requests and pass conditions.

No redirects are followed and requests are not automatically retried. Agent polling issues repeated GETs by design. An expected 400 passes only if its diagnostic matches; any failed case makes the command exit nonzero. A successful run writes nine JSON records.

Keep `results/` private. It is ignored by Git, not protected from disclosure. The harness omits request authentication headers from evidence. Standard case bodies and Agent create and terminal poll bodies use bounded, parsed and scrubbed evidence or omit it. Agent cancel and delete records can retain text excerpts after literal key replacement. Redaction is not comprehensive; do not publish the raw records.

### Orphan cleanup

Before each Agent case, a **report-only** scan looks for the harness's exact query and effort on the account. It never deletes matches. The scan follows cursors for up to ten pages and marks handled list errors, invalid JSON, unrecognized response formats, and a cursor still present at the limit as `complete: false` with a note. A transport exception fails the case. An empty scan does not prove account-wide absence.

To clean up after an interrupted run, find its ID in `orphan_scan`. Compare the reported `status` and creation time (from `createdAt`) with your execution records. The listing does not establish ownership; those fields and a matching signature are clues, not proof. Never delete by signature alone. Manually send `DELETE /agent/runs/{id}` only after independently confirming it belongs to your interrupted run and that you are authorized to delete it. If in doubt, leave it untouched.

### Agent lifecycle proof

The completion path requires an HTTP 200 poll for the same run ID, a `completed` state, and numeric cost or usage evidence. Zero counts; null and booleans do not. A completed run without that evidence fails outright. On timeout or a non-completed terminal state, the lifecycle case falls back to cancellation. Like the immediate-cancel case, it requires a 2xx cancel response and a subsequent poll confirming cancellation. That proves cancellation, not successful completion.

Once the harness has a run ID, it attempts DELETE in a `finally` block, even if polling or cancellation fails. A missing or non-2xx acknowledgment fails the case. A 2xx is an acknowledgment, not an independent check that the run is gone.

The recorded 2026-12-01 live run passed all nine cases, with Agent completion and cancellation confirmed in their respective cases. A separate GET after lifecycle cleanup returned 404; that verification GET is not part of the harness.

## Error KB

### 400 `INVALID_REQUEST_BODY`: removed `tweet` category

Omit `category` from the Search request. The harness checks for the removal diagnostic, not a specific provider error code.

### 400 `INVALID_REQUEST`: Agent run schema rejection

For an invalid `effort`, choose a supported value; the lifecycle case uses `minimal`. The historical probe also observed a minimum of $1 for `budget.maxCostDollars`. That is a floor on the requested cap, not a fee. Both Agent runs in the dated verification recorded a charge, including the cancelled run.

### 402 vs. 429: payment vs. throttling

See [Exa's error codes](https://exa.ai/docs/admin/error-codes). For a payment error, check credentials, credits, and budget before retrying unchanged. For throttling, follow the provider's retry guidance and honor `Retry-After` when present. The harness does not implement backoff and the dated verification did not reproduce either response.

## License

[MIT](LICENSE).

import http.client
import json
import os
import re
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


API = "https://api.exa.ai"
REDACTED = "[REDACTED]"
SEARCH = {"query": "Python programming language official website", "numResults": 1}
QUESTION = "What is the capital of France? Answer in one word."
# Agent run spend guard: lowest effort tier plus an explicit budget cap. The
# API enforces budget.maxCostDollars >= 1 (verified live 2026-12-01: 0.10 is
# rejected with 400 too_small), so 1.0 is the floor, not a choice. The agent
# cases create one run each, wait for a terminal state, and delete it. No
# retries anywhere in this harness.
AGENT_EFFORT = "minimal"
AGENT_BUDGET_USD = 1.0
AGENT_POLL_TIMEOUT_S = 120
AGENT_CANCEL_TIMEOUT_S = 60
AGENT_TERMINAL = {"completed", "stopped", "cancelled", "canceled", "failed", "error"}
# Terminal states that prove a cancellation took effect. A run that reaches
# completed/failed/error after a cancel request means cancellation lost the
# race (or never applied); that must not pass the cancel oracle.
AGENT_CANCELLED = {"cancelled", "canceled", "stopped"}
CASES = (
    ("search-auto", "/search", {**SEARCH, "type": "auto"}, 200),
    ("search-lite", "/search", {**SEARCH, "type": "lite"}, 200),
    ("contents-urls", "/contents", {"urls": ["https://www.python.org/"],
                                     "text": {"maxCharacters": 300}}, 200),
    ("answer-stream", "/answer", {**SEARCH, "query": QUESTION, "stream": True}, 200),
    ("answer-schema", "/answer", {"query": QUESTION, "outputSchema": {
        "type": "object", "properties": {"capital": {"type": "string"}},
        "required": ["capital"], "additionalProperties": False,
    }}, 200),
    ("search-removed-category", "/search", {**SEARCH, "type": "auto", "category": "tweet"}, 400),
    ("agent-invalid-effort", "/agent/runs",
     {"query": QUESTION, "effort": "bogus-not-an-effort-tier"}, 400),
)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def scrub(value, secret):
    """Recursive redaction of the API key from parsed JSON values."""
    if isinstance(value, str):
        return value.replace(secret, REDACTED)
    if isinstance(value, dict):
        return {key: scrub(item, secret) for key, item in value.items()}
    if isinstance(value, list):
        return [scrub(item, secret) for item in value]
    return value


def stored_body(body, secret, limit=8000):
    """Parsed-and-scrubbed body for records. Raw response text is never
    retained: JSON can encode key characters as unicode escapes that a plain
    text replace cannot see, so a parseable body is re-serialized from its
    scrubbed parse and an unparseable one is reduced to a length marker."""
    try:
        data = json.loads(body)
    except ValueError:
        return f"<unparsed body: {len(body)} bytes>"
    return json.dumps(scrub(data, secret), ensure_ascii=False)[:limit]


def stored_sse_body(body, secret, limit=8000):
    """Scrubbed copy of an SSE stream: every parseable data line is
    re-serialized from its scrubbed parse; anything else is dropped to a
    length marker. No raw line is ever retained."""
    lines = []
    for line in body.splitlines():
        if not line.startswith("data:"):
            continue
        payload = line[5:].strip()
        if payload == "[DONE]":
            lines.append("data: [DONE]")
            continue
        try:
            lines.append("data: " + json.dumps(scrub(json.loads(payload), secret),
                                               ensure_ascii=False))
        except ValueError:
            continue
    return "\n".join(lines)[:limit]


def safe_state(state):
    """Printable state token: only a short lowercase token is printed or
    stored as a state, so an echoed secret can never ride along."""
    if isinstance(state, str) and re.fullmatch(r"[a-z_]{1,30}", state):
        return state
    return "<unrecognized>"


def matches_case(case, status, content_type, body):
    name, _, _, expected = case
    if status != expected:
        return False
    if name == "answer-stream":
        if content_type != "text/event-stream":
            return False
        events, completed = [], False
        for line in body.splitlines():
            if not line.startswith("data:"):
                continue
            payload = line[5:].strip()
            if payload == "[DONE]":
                completed = True
                continue
            if not payload:
                continue
            try:
                event = json.loads(payload)
            except ValueError:
                return False
            if isinstance(event, dict) and event.get("tag") == "ERROR":
                return False
            events.append(event)
        if not events or not completed:
            return False
        return any(
            isinstance(event, dict)
            and any(isinstance(value, str) and value.strip() for value in event.values())
            for event in events
        )
    try:
        data = json.loads(body)
    except ValueError:
        return False
    if not isinstance(data, dict):
        return False
    if expected == 400:
        text = json.dumps(data).lower()
        if name == "agent-invalid-effort":
            # The rejection must name the effort field itself, not just be
            # any 400 INVALID_REQUEST.
            return "effort" in text and ("invalid" in text or "unsupported" in text)
        return "tweet" in text and "no longer supported" in text
    if name == "answer-schema":
        answer = data.get("answer")
        return (isinstance(answer, dict) and answer.keys() == {"capital"}
                and isinstance(answer["capital"], str) and bool(answer["capital"]))
    results = data.get("results")
    return (isinstance(results, list) and bool(results)
            and all(isinstance(item, dict) and item.get("url") for item in results))


def run_case(opener, case, secret, output):
    name, endpoint, payload, expected = case
    url = API + endpoint
    body = json.dumps(payload)
    headers = {"Content-Type": "application/json",
               "Accept": "text/event-stream" if name == "answer-stream" else "application/json"}
    request = Request(url, data=body.encode(), headers={**headers, "x-api-key": secret}, method="POST")
    record = {"request": {"method": "POST", "url": url, "headers": headers, "body": body},
              "expected_status": expected, "response": None}
    passed = False
    status = None
    try:
        try:
            response = opener.open(request, timeout=15)
        except HTTPError as error:
            response = error
        with response:
            status = response.code
            reply = record["response"] = {"status": status, "headers": [
                (key, value.replace(secret, REDACTED)) for key, value in response.headers.items()
                if key.lower() not in {"x-api-key", "authorization", "proxy-authorization"}
            ], "body": ""}
            try:
                raw_body = response.read().decode("utf-8", errors="replace")
            except http.client.IncompleteRead as error:
                raw_body = error.partial.decode("utf-8", errors="replace")
                raise
            if name == "answer-stream":
                reply["body"] = stored_sse_body(raw_body, secret)
            else:
                reply["body"] = stored_body(raw_body, secret)
            passed = matches_case(case, status, response.headers.get_content_type(), raw_body)
    except (URLError, OSError, http.client.HTTPException) as error:
        record["transport_error"] = type(error).__name__
        if isinstance(error, URLError):
            record["transport_cause"] = type(error.reason).__name__
    record["passed"] = passed
    output.write_text(json.dumps(record, ensure_ascii=False).replace(secret, REDACTED) + "\n",
                      encoding="utf-8")
    print(f"{name}: {'PASS' if passed else 'FAIL'} "
          f"({'HTTP ' + str(status) if status is not None else 'no HTTP response'}, expected {expected})",
          flush=True)
    return passed


def call_api(opener, secret, method, path, payload=None, accept="application/json",
             timeout=30):
    """One API call. Returns (status, body_text). Raises on transport errors."""
    url = API + path
    body = json.dumps(payload) if payload is not None else None
    headers = {"Content-Type": "application/json", "Accept": accept}
    request = Request(url, data=body.encode() if body else None,
                      headers={**headers, "x-api-key": secret}, method=method)
    try:
        response = opener.open(request, timeout=timeout)
    except HTTPError as error:
        response = error
    with response:
        raw = response.read().decode("utf-8", errors="replace")
    return response.code, raw.replace(secret, REDACTED)


def run_view(data):
    """(run_id, state, query, effort) from a run payload, handling both a flat
    run object and a {"run": {...}} envelope. Query and effort may sit at the
    top level or under a nested 'request' object."""
    if not isinstance(data, dict):
        return None, None, None, None
    run = data.get("run") if isinstance(data.get("run"), dict) else data
    if not isinstance(run, dict):
        return None, None, None, None
    request = run.get("request")
    if not isinstance(request, dict):
        request = {}
    state = run.get("status")
    state = state.lower() if isinstance(state, str) else None
    return (run.get("id"), state,
            run.get("query", request.get("query")),
            run.get("effort", request.get("effort")))


def numeric_value_present(node):
    if isinstance(node, bool):
        return False
    if isinstance(node, (int, float)):
        return True
    if isinstance(node, dict):
        return any(numeric_value_present(value) for value in node.values())
    if isinstance(node, list):
        return any(numeric_value_present(value) for value in node)
    return False


def has_cost_evidence(data):
    """True when a run-level costDollars or usage mapping carries at least one
    numeric value. A legitimate zero counts; a key holding null or a string
    does not."""
    if not isinstance(data, dict):
        return False

    def scan(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if key in ("costDollars", "usage") and isinstance(value, dict):
                    if numeric_value_present(value):
                        return True
                if scan(value):
                    return True
            return False
        if isinstance(node, list):
            return any(scan(item) for item in node)
        return False

    return scan(data)


def scan_leftover_runs(opener, secret, record):
    """List agent runs matching this harness's exact signature (same question
    text and effort, at the top level or under 'request') and REPORT them.
    Never deletes: the API exposes no ownership metadata, so an automated
    delete could remove a run created by a human or a concurrent execution.
    Stranded-run cleanup is a deliberate manual step (see README). Paginates
    with the cursor while the API returns one; flags the scan incomplete on
    any error instead of claiming coverage."""
    entry = {"complete": True, "pages": 0, "leftovers": [], "note": None}
    record["orphan_scan"] = entry
    cursor = None
    for _ in range(10):
        path = "/agent/runs?limit=50" + (f"&cursor={cursor}" if cursor else "")
        status, body = call_api(opener, secret, "GET", path)
        if status != 200:
            entry["complete"] = False
            entry["note"] = f"list returned HTTP {status}"
            return
        try:
            data = json.loads(body)
        except ValueError:
            entry["complete"] = False
            entry["note"] = "list body was not JSON"
            return
        items = None
        if isinstance(data, dict):
            for key in ("data", "runs"):
                if isinstance(data.get(key), list):
                    items = data[key]
                    break
        elif isinstance(data, list):
            items = data
        if items is None:
            entry["complete"] = False
            entry["note"] = "unrecognized list envelope"
            return
        entry["pages"] += 1
        for item in items:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            _, _, query, effort = run_view(item)
            if query == QUESTION and effort == AGENT_EFFORT:
                entry["leftovers"].append({"id": item["id"], "status": item.get("status"),
                                           "created_at": item.get("createdAt")})
        next_cursor = data.get("nextCursor") if isinstance(data, dict) else None
        if not next_cursor:
            return
        cursor = next_cursor
    entry["complete"] = False
    entry["note"] = "pagination did not terminate within 10 pages"


def create_agent_run(opener, secret, record):
    """One create call. Returns (run_id, http_status)."""
    status, body = call_api(opener, secret, "POST", "/agent/runs",
                            {"query": QUESTION, "effort": AGENT_EFFORT,
                             "budget": {"maxCostDollars": AGENT_BUDGET_USD}})
    record["create"] = {"status": status, "body": stored_body(body, secret, limit=4000)}
    try:
        created = json.loads(body)
    except ValueError:
        created = None
    run_id, _, _, _ = run_view(created)
    return run_id, status


def poll_agent_run(opener, secret, run_id, record, timeout_s):
    """Poll GET /agent/runs/{id} until a terminal state or the deadline. A
    terminal state only counts when the response is HTTP 200 and carries this
    run's id; anything else is recorded and polled again. Returns
    (terminal_state, final_record_or_None)."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        poll_status, poll_body = call_api(opener, secret, "GET",
                                          f"/agent/runs/{run_id}")
        try:
            poll_data = json.loads(poll_body)
        except ValueError:
            poll_data = None
        entry = {"http_status": poll_status}
        if not isinstance(poll_data, dict):
            entry["malformed"] = True
            record["polls"].append(entry)
            print("  poll: malformed response", flush=True)
            time.sleep(5)
            continue
        got_id, state, _, _ = run_view(poll_data)
        entry["state"] = safe_state(state) if state else None
        entry["run_id_matches"] = got_id == run_id
        record["polls"].append(entry)
        print(f"  poll {safe_state(state)} (HTTP {poll_status})", flush=True)
        if poll_status == 200 and got_id == run_id and state in AGENT_TERMINAL:
            return state, {"http_status": poll_status,
                           "body": stored_body(poll_body, secret),
                           "cost_evidence": has_cost_evidence(poll_data)}
        time.sleep(5)
    return None, None


def cancel_agent_run(opener, secret, run_id, record):
    cancel_status, cancel_body = call_api(opener, secret, "POST",
                                          f"/agent/runs/{run_id}/cancel")
    record["cancel"] = {"status": cancel_status, "body": cancel_body[:600]}
    return 200 <= cancel_status < 300


def run_agent_case(opener, secret, record_path, name, cancel_immediately):
    """One agent case: report-only leftover scan, create (capped budget),
    then either poll-to-completed with cost evidence (lifecycle) or cancel
    immediately and confirm the cancellation (cancel-path). Cleanup is in a
    finally block: once a run id exists, the DELETE is attempted exactly once
    even when polling or cancellation fails, and the record is always
    written. A failed delete fails the case."""
    record = {"case": name,
              "spend_guard": {"effort": AGENT_EFFORT,
                              "budget_max_cost_dollars": AGENT_BUDGET_USD},
              "orphan_scan": None, "create": None, "cancel": None, "polls": [],
              "final": None, "cancel_final": None, "delete": None,
              "error": None, "passed": False}
    run_id = None
    delete_status = None
    passed = False
    detail = "not-run"
    try:
        scan_leftover_runs(opener, secret, record)
        if record["orphan_scan"]["leftovers"]:
            print(f"orphan scan: {len(record['orphan_scan']['leftovers'])} matching "
                  f"leftover run(s) reported (manual cleanup; see README)", flush=True)
        run_id, status = create_agent_run(opener, secret, record)
        if status not in (200, 201) or not run_id:
            detail = f"create-failed(HTTP {status})"
            record_path.parent.mkdir(parents=True, exist_ok=True)
            return False
        if cancel_immediately:
            cancel_ok = cancel_agent_run(opener, secret, run_id, record)
            terminal_state, final = poll_agent_run(opener, secret, run_id, record,
                                                   AGENT_CANCEL_TIMEOUT_S)
            record["final"] = final
            confirmed = terminal_state in AGENT_CANCELLED
            passed = cancel_ok and confirmed
            detail = (f"cancelled-confirmed({terminal_state})" if passed else
                      f"cancellation-unconfirmed(state={terminal_state or 'timeout'}, "
                      f"cancel_ack={cancel_ok})")
        else:
            terminal_state, final = poll_agent_run(opener, secret, run_id, record,
                                                   AGENT_POLL_TIMEOUT_S)
            record["final"] = final
            if terminal_state == "completed":
                # Primary path: verified lifecycle completion needs cost
                # evidence. A completed run without it fails outright; it
                # cannot be cancelled, so the fallback below must not apply.
                passed = final is not None and final["cost_evidence"]
                detail = ("completed+cost-evidence" if passed
                          else "completed-without-cost-evidence")
            else:
                # Timeout, or a terminal state without cost proof: cancel and
                # require the cancellation to be confirmed. A run that already
                # reached completed/failed/error may refuse the cancel; that
                # fails the case honestly.
                cancel_ok = cancel_agent_run(opener, secret, run_id, record)
                cancel_state, cancel_final = poll_agent_run(opener, secret, run_id,
                                                            record,
                                                            AGENT_CANCEL_TIMEOUT_S)
                record["cancel_final"] = cancel_final
                confirmed = cancel_state in AGENT_CANCELLED
                passed = cancel_ok and confirmed
                detail = (f"cancelled-after-timeout({cancel_state})" if passed else
                          f"lifecycle-unproven(state={terminal_state or 'timeout'}, "
                          f"cancel_ack={cancel_ok})")
    except (URLError, OSError, http.client.HTTPException) as exc:
        record["error"] = f"{type(exc).__name__}".replace(secret, REDACTED)
        passed = False
        detail = "transport-error"
    finally:
        if run_id is not None:
            try:
                delete_status, delete_body = call_api(opener, secret, "DELETE",
                                                      f"/agent/runs/{run_id}")
                record["delete"] = {"status": delete_status,
                                    "body": delete_body[:600]}
            except (URLError, OSError, http.client.HTTPException) as exc:
                record["delete"] = {"error": type(exc).__name__}
                delete_status = None
            if delete_status is None or not 200 <= delete_status < 300:
                passed = False
                detail += "+delete-unconfirmed"
        record["passed"] = passed
        record_path.parent.mkdir(parents=True, exist_ok=True)
        record_path.write_text(
            json.dumps(record, ensure_ascii=False).replace(secret, REDACTED) + "\n",
            encoding="utf-8")
        outcome = "PASS" if passed else "FAIL"
        print(f"{name}: {outcome} ({detail}, "
              f"delete HTTP {delete_status if delete_status is not None else 'n/a'})",
              flush=True)
    return passed


def harness():
    secret = os.environ.get("EXA_API_KEY")
    if not secret or not secret.isascii() or any(not 33 <= ord(char) <= 126 for char in secret):
        print("Set EXA_API_KEY to a valid Exa key in the environment.")
        return 1
    results = Path("results")
    results.mkdir(exist_ok=True)
    opener = build_opener(ProxyHandler({}), NoRedirect())
    outcomes = [run_case(opener, case, secret, results / f"{case[0]}.json") for case in CASES]
    outcomes.append(run_agent_case(opener, secret, results / "agent-run-lifecycle.json",
                                   "agent-run-lifecycle", cancel_immediately=False))
    outcomes.append(run_agent_case(opener, secret, results / "agent-cancel-path.json",
                                   "agent-cancel-path", cancel_immediately=True))
    print(f"{sum(outcomes)}/{len(outcomes)} cases passed; records: {results}/")
    return 0 if all(outcomes) else 1
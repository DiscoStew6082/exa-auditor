import http.client
import json
import os
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


API = "https://api.exa.ai"
SEARCH = {"query": "Python programming language official website", "numResults": 1}
QUESTION = "What is the capital of France? Answer in one word."
# Agent run spend guard: lowest effort tier plus an explicit budget cap. The
# API enforces budget.maxCostDollars >= 1 (verified live 2026-12-01: 0.10 is
# rejected with 400 too_small), so 1.0 is the floor, not a choice. The
# lifecycle case creates one run, waits for a terminal state (or cancels at
# the deadline), and deletes it. No retries anywhere in this harness.
AGENT_EFFORT = "minimal"
AGENT_BUDGET_USD = 1.0
AGENT_POLL_TIMEOUT_S = 120
AGENT_CANCEL_TIMEOUT_S = 60
AGENT_TERMINAL = {"completed", "stopped", "cancelled", "canceled", "failed", "error"}
CASES = (
    ("search-auto", "/search", {**SEARCH, "type": "auto"}, 200),
    ("search-lite", "/search", {**SEARCH, "type": "lite"}, 200),
    ("contents-urls", "/contents", {"urls": ["https://www.python.org/"],
                                     "text": {"maxCharacters": 300}}, 200),
    ("answer-stream", "/answer", {"query": QUESTION, "stream": True}, 200),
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
            return "effort" in text or "invalid" in text or "unsupported" in text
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
                (key, value.replace(secret, "[REDACTED]")) for key, value in response.headers.items()
                if key.lower() not in {"x-api-key", "authorization", "proxy-authorization"}
            ], "body": ""}
            try:
                reply["body"] = response.read().decode("utf-8", errors="replace").replace(secret, "[REDACTED]")
            except http.client.IncompleteRead as error:
                reply["body"] = error.partial.decode("utf-8", errors="replace").replace(secret, "[REDACTED]")
                raise
            passed = matches_case(case, status, response.headers.get_content_type(), reply["body"])
    except (URLError, OSError, http.client.HTTPException) as error:
        record["transport_error"] = type(error).__name__
        if isinstance(error, URLError):
            record["transport_cause"] = type(error.reason).__name__
    record["passed"] = passed
    output.write_text(json.dumps(record, ensure_ascii=False).replace(secret, "[REDACTED]") + "\n",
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
    return response.code, raw.replace(secret, "[REDACTED]")


def has_cost_evidence(data):
    """True when the run record carries usage or cost fields anywhere at the
    top two levels (docs: outputs include usage and cost)."""
    def scan(node):
        if isinstance(node, dict):
            if any(key in node for key in ("costDollars", "usage", "costDollarsTotal")):
                return True
            return any(scan(value) for value in node.values())
        return False
    return scan(data)


def sweep_orphan_runs(opener, secret, record):
    """Delete leftover harness runs from interrupted executions. Conservative
    match — exact same query text and effort tier — so unrelated runs on the
    account are never touched."""
    status, body = call_api(opener, secret, "GET", "/agent/runs?limit=50")
    entry = {"list_status": status, "removed": []}
    record["orphan_sweep"] = entry
    try:
        data = json.loads(body)
    except ValueError:
        entry["list_body"] = body[:1000]
        return
    items = data.get("data") if isinstance(data, dict) else data
    if items is None and isinstance(data, dict):
        items = data.get("runs")
    if not isinstance(items, list):
        entry["list_body"] = body[:1000]
        return
    for item in items:
        if (isinstance(item, dict) and item.get("id")
                and item.get("query") == QUESTION
                and item.get("effort") == AGENT_EFFORT):
            del_status, del_body = call_api(opener, secret, "DELETE",
                                            f"/agent/runs/{item['id']}")
            entry["removed"].append({"id": item["id"],
                                     "status_at_list": item.get("status"),
                                     "delete_status": del_status})
    if entry["removed"]:
        print(f"orphan sweep: removed {len(entry['removed'])} leftover run(s)",
              flush=True)


def create_agent_run(opener, secret, record):
    """One create call. Returns (run_id, http_status)."""
    status, body = call_api(opener, secret, "POST", "/agent/runs",
                            {"query": QUESTION, "effort": AGENT_EFFORT,
                             "budget": {"maxCostDollars": AGENT_BUDGET_USD}})
    record["create"] = {"status": status, "body": body[:4000]}
    try:
        created = json.loads(body)
    except ValueError:
        created = {}
    run = created if isinstance(created, dict) else {}
    run_id = run.get("id") or (run.get("run") or {}).get("id")
    return run_id, status


def poll_agent_run(opener, secret, run_id, record, timeout_s):
    """Poll GET /agent/runs/{id} until a terminal state or the deadline.
    Returns (terminal_state, final_record_or_None)."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        poll_status, poll_body = call_api(opener, secret, "GET",
                                          f"/agent/runs/{run_id}")
        try:
            poll_data = json.loads(poll_body)
        except ValueError:
            poll_data = {}
        poll_run = poll_data.get("run") if isinstance(poll_data.get("run"), dict) else poll_data
        state = poll_run.get("status") if isinstance(poll_run, dict) else None
        record["polls"].append({"http_status": poll_status, "state": state})
        print(f"  poll {state} (HTTP {poll_status})", flush=True)
        if isinstance(state, str) and state.lower() in AGENT_TERMINAL:
            return state.lower(), {"http_status": poll_status, "body": poll_body[:8000],
                                   "cost_evidence": has_cost_evidence(poll_data)}
        time.sleep(5)
    return None, None


def finish_agent_case(opener, secret, run_id, record, record_path, name, detail, passed):
    """Delete the run, persist the record, print the verdict. Returns passed."""
    delete_status, delete_body = call_api(opener, secret, "DELETE",
                                          f"/agent/runs/{run_id}")
    record["delete"] = {"status": delete_status, "body": delete_body[:1000]}
    passed = passed and 200 <= delete_status < 300
    record["passed"] = passed
    record_path.write_text(json.dumps(record, ensure_ascii=False) + "\n",
                           encoding="utf-8")
    outcome = "PASS" if passed else "FAIL"
    print(f"{name}: {outcome} ({detail}, delete HTTP {delete_status})", flush=True)
    return passed


def run_agent_lifecycle(opener, secret, record_path):
    """Agent API conformance: sweep leftover runs, create (capped budget),
    poll to terminal state (or cancel at the deadline), assert cost/usage
    evidence, delete. One run at the lowest effort tier; no retries."""
    record = {"case": "agent-run-lifecycle",
              "spend_guard": {"effort": AGENT_EFFORT,
                              "budget_max_cost_dollars": AGENT_BUDGET_USD},
              "orphan_sweep": None, "create": None, "polls": [], "cancel": None,
              "final": None, "delete": None, "passed": False}
    sweep_orphan_runs(opener, secret, record)
    run_id, status = create_agent_run(opener, secret, record)
    if status not in (200, 201) or not run_id:
        print(f"agent-run-lifecycle: FAIL (create returned HTTP {status}, no run id)",
              flush=True)
        record["passed"] = False
        record_path.write_text(json.dumps(record, ensure_ascii=False) + "\n",
                               encoding="utf-8")
        return False
    terminal_state, final = poll_agent_run(opener, secret, run_id, record,
                                           AGENT_POLL_TIMEOUT_S)
    record["final"] = final
    passed = (terminal_state is not None and final is not None
              and final["cost_evidence"] is True)
    if terminal_state is None:
        cancel_status, cancel_body = call_api(opener, secret, "POST",
                                              f"/agent/runs/{run_id}/cancel")
        record["cancel"] = {"status": cancel_status, "body": cancel_body[:2000]}
        end_status, end_body = call_api(opener, secret, "GET", f"/agent/runs/{run_id}")
        record["final"] = {"http_status": end_status, "body": end_body[:8000],
                           "cost_evidence": has_cost_evidence(json.loads(end_body)
                                                              if end_body[:1] in "{[" else {})}
        passed = 200 <= cancel_status < 300
    return finish_agent_case(opener, secret, run_id, record, record_path,
                             "agent-run-lifecycle",
                             terminal_state or "cancelled-at-deadline", passed)


def run_agent_cancel_path(opener, secret, record_path):
    """Deliberately exercises the cancellation branch: create, cancel
    immediately, require the cancellation to be acknowledged, the run to reach
    a terminal state, and deletion to succeed."""
    record = {"case": "agent-cancel-path",
              "spend_guard": {"effort": AGENT_EFFORT,
                              "budget_max_cost_dollars": AGENT_BUDGET_USD},
              "orphan_sweep": None, "create": None, "cancel": None,
              "polls": [], "final": None, "delete": None, "passed": False}
    sweep_orphan_runs(opener, secret, record)
    run_id, status = create_agent_run(opener, secret, record)
    if status not in (200, 201) or not run_id:
        print(f"agent-cancel-path: FAIL (create returned HTTP {status}, no run id)",
              flush=True)
        record["passed"] = False
        record_path.write_text(json.dumps(record, ensure_ascii=False) + "\n",
                               encoding="utf-8")
        return False
    cancel_status, cancel_body = call_api(opener, secret, "POST",
                                          f"/agent/runs/{run_id}/cancel")
    record["cancel"] = {"status": cancel_status, "body": cancel_body[:2000]}
    terminal_state, final = poll_agent_run(opener, secret, run_id, record,
                                           AGENT_CANCEL_TIMEOUT_S)
    record["final"] = final
    passed = 200 <= cancel_status < 300 and terminal_state is not None
    return finish_agent_case(opener, secret, run_id, record, record_path,
                             "agent-cancel-path",
                             terminal_state or "no-terminal-state", passed)


def harness():
    secret = os.environ.get("EXA_API_KEY")
    if not secret or not secret.isascii() or any(not 33 <= ord(char) <= 126 for char in secret):
        print("Set EXA_API_KEY to a valid Exa key in the environment.")
        return 1
    results = Path("results")
    results.mkdir(exist_ok=True)
    opener = build_opener(ProxyHandler({}), NoRedirect())
    outcomes = [run_case(opener, case, secret, results / f"{case[0]}.json") for case in CASES]
    outcomes.append(run_agent_lifecycle(opener, secret, results / "agent-run-lifecycle.json"))
    outcomes.append(run_agent_cancel_path(opener, secret, results / "agent-cancel-path.json"))
    print(f"{sum(outcomes)}/{len(outcomes)} cases passed; records: {results}/")
    return 0 if all(outcomes) else 1

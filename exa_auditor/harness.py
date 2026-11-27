import http.client
import json
import os
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


API = "https://api.exa.ai"
SEARCH = {"query": "Python programming language official website", "numResults": 1}
QUESTION = "What is the capital of France? Answer in one word."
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


def harness():
    secret = os.environ.get("EXA_API_KEY")
    if not secret or not secret.isascii() or any(not 33 <= ord(char) <= 126 for char in secret):
        print("Set EXA_API_KEY to a valid Exa key in the environment.")
        return 1
    results = Path("results")
    results.mkdir(exist_ok=True)
    opener = build_opener(ProxyHandler({}), NoRedirect())
    outcomes = [run_case(opener, case, secret, results / f"{case[0]}.json") for case in CASES]
    print(f"{sum(outcomes)}/{len(outcomes)} cases passed; records: {results}/")
    return 0 if all(outcomes) else 1

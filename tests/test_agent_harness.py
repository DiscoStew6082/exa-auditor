"""Offline regression tests for the Exa agent harness paths.

No network and no spend: harness.call_api is patched with a fake transport
that returns canned responses and records every (method, path) call. Covers
the hardening from the 2026-12-01 adversarial review: report-only orphan
scan, strict terminal-state oracles (HTTP 200 + matching run id + meaningful
cost), finally-guaranteed cleanup, redaction of unicode-escaped key echoes,
the tightened effort matcher, and list-envelope robustness.
"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import exa_auditor.harness as harness

SECRET = "sekrit-test-key-123"


class FakeTransport:
    """Stands in for call_api: replays canned (status, body) responses."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, opener, secret, method, path, payload=None,
                 accept="application/json", timeout=30):
        self.calls.append((method, path))
        if not self.responses:
            raise AssertionError(f"unexpected extra call: {method} {path}")
        return self.responses.pop(0)


def run_agent_case(name, transport, cancel_immediately, poll_timeout=0,
                   cancel_timeout=30):
    with tempfile.TemporaryDirectory() as tmp:
        record_path = Path(tmp) / f"{name}.json"
        with mock.patch.object(harness, "call_api", transport), \
                mock.patch.object(harness.time, "sleep", lambda _s: None), \
                mock.patch.object(harness, "AGENT_POLL_TIMEOUT_S", poll_timeout), \
                mock.patch.object(harness, "AGENT_CANCEL_TIMEOUT_S", cancel_timeout):
            passed = harness.run_agent_case(object(), SECRET, record_path, name,
                                            cancel_immediately)
            record = json.loads(record_path.read_text(encoding="utf-8"))
    return passed, record, transport.calls


def completed_body(run_id="run-1", cost=0.012, note=None):
    body = {"id": run_id, "status": "completed",
            "costDollars": {"total": cost}, "usage": {"searches": 3}}
    if note is not None:
        body["note"] = note
    return body


class OrphanScanTests(unittest.TestCase):
    def test_reports_matches_and_never_deletes(self):
        items = [
            {"id": "left-1", "status": "completed", "query": harness.QUESTION,
             "effort": "minimal"},
            {"id": "other-1", "status": "completed", "query": "unrelated",
             "effort": "minimal"},
            {"id": "left-2", "status": "running",
             "request": {"query": harness.QUESTION, "effort": "minimal"}},
            {"id": "other-2", "status": "completed", "query": harness.QUESTION,
             "effort": "fast"},
        ]
        transport = FakeTransport([(200, json.dumps({"data": items}))])
        record = {}
        with mock.patch.object(harness, "call_api", transport):
            harness.scan_leftover_runs(object(), SECRET, record)
        scan = record["orphan_scan"]
        self.assertTrue(scan["complete"])
        self.assertEqual([item["id"] for item in scan["leftovers"]],
                         ["left-1", "left-2"])
        self.assertTrue(all(method == "GET" for method, _ in transport.calls))

    def test_reports_masked_envelope_via_runs_key(self):
        items = [{"id": "left-1", "status": "completed",
                  "query": harness.QUESTION, "effort": "minimal"}]
        transport = FakeTransport([(200, json.dumps({"data": "not-a-list",
                                                     "runs": items}))])
        record = {}
        with mock.patch.object(harness, "call_api", transport):
            harness.scan_leftover_runs(object(), SECRET, record)
        self.assertEqual([item["id"] for item in record["orphan_scan"]["leftovers"]],
                         ["left-1"])

    def test_pagination_follows_cursor(self):
        page1 = {"data": [{"id": "left-1", "status": "completed",
                           "query": harness.QUESTION, "effort": "minimal"}],
                 "nextCursor": "c2"}
        page2 = {"data": [{"id": "left-2", "status": "completed",
                           "query": harness.QUESTION, "effort": "minimal"}]}
        transport = FakeTransport([(200, json.dumps(page1)),
                                   (200, json.dumps(page2))])
        record = {}
        with mock.patch.object(harness, "call_api", transport):
            harness.scan_leftover_runs(object(), SECRET, record)
        self.assertEqual(transport.calls[1][1].count("cursor=c2"), 1)
        self.assertEqual([item["id"] for item in record["orphan_scan"]["leftovers"]],
                         ["left-1", "left-2"])

    def test_list_error_is_incomplete_not_silent(self):
        transport = FakeTransport([(500, "server error")])
        record = {}
        with mock.patch.object(harness, "call_api", transport):
            harness.scan_leftover_runs(object(), SECRET, record)
        scan = record["orphan_scan"]
        self.assertFalse(scan["complete"])
        self.assertEqual(scan["note"], "list returned HTTP 500")
        self.assertEqual(scan["leftovers"], [])

    def test_unrecognized_envelope_is_incomplete(self):
        transport = FakeTransport([(200, json.dumps({"data": {"oops": 1}}))])
        record = {}
        with mock.patch.object(harness, "call_api", transport):
            harness.scan_leftover_runs(object(), SECRET, record)
        self.assertFalse(record["orphan_scan"]["complete"])


class LifecycleTests(unittest.TestCase):
    def test_happy_path_passes_with_cost_evidence(self):
        transport = FakeTransport([
            (200, json.dumps({"data": []})),
            (200, json.dumps({"id": "run-1", "status": "running",
                              "query": harness.QUESTION, "effort": "minimal"})),
            (200, json.dumps(completed_body())),
            (200, json.dumps({"deleted": True})),
        ])
        passed, record, calls = run_agent_case("agent-run-lifecycle", transport,
                                               cancel_immediately=False,
                                               poll_timeout=5)
        self.assertTrue(passed)
        self.assertTrue(record["final"]["cost_evidence"])
        self.assertEqual(calls[-1], ("DELETE", "/agent/runs/run-1"))

    def test_zero_cost_is_legitimate_evidence(self):
        transport = FakeTransport([
            (200, json.dumps({"data": []})),
            (200, json.dumps({"id": "run-1", "status": "running"})),
            (200, json.dumps(completed_body(cost=0))),
            (200, json.dumps({"deleted": True})),
        ])
        passed, record, _ = run_agent_case("agent-run-lifecycle", transport,
                                           cancel_immediately=False, poll_timeout=5)
        self.assertTrue(passed)
        self.assertTrue(record["final"]["cost_evidence"])

    def test_cost_key_without_numeric_value_fails(self):
        transport = FakeTransport([
            (200, json.dumps({"data": []})),
            (200, json.dumps({"id": "run-1", "status": "running"})),
            (200, json.dumps({"id": "run-1", "status": "completed",
                              "costDollars": {"total": None}})),
            (200, json.dumps({})),
            (200, json.dumps({"id": "run-1", "status": "cancelled"})),
            (200, json.dumps({"deleted": True})),
        ])
        passed, record, _ = run_agent_case("agent-run-lifecycle", transport,
                                           cancel_immediately=False, poll_timeout=5)
        self.assertFalse(passed)
        self.assertFalse(record["final"]["cost_evidence"])
        # A completed run cannot be cancelled: the fallback must not fire.
        self.assertIsNone(record["cancel"])

    def test_wrong_run_id_is_not_terminal(self):
        transport = FakeTransport([
            (200, json.dumps({"data": []})),
            (200, json.dumps({"id": "run-1", "status": "running"})),
            (200, json.dumps(completed_body(run_id="someone-elses-run"))),
            (200, json.dumps(completed_body())),
            (200, json.dumps({"deleted": True})),
        ])
        passed, record, _ = run_agent_case("agent-run-lifecycle", transport,
                                           cancel_immediately=False, poll_timeout=5)
        self.assertTrue(passed)
        self.assertFalse(record["polls"][0]["run_id_matches"])

    def test_malformed_poll_body_does_not_crash(self):
        transport = FakeTransport([
            (200, json.dumps({"data": []})),
            (200, json.dumps({"id": "run-1", "status": "running"})),
            (200, "null"),
            (200, json.dumps(completed_body())),
            (200, json.dumps({"deleted": True})),
        ])
        passed, record, _ = run_agent_case("agent-run-lifecycle", transport,
                                           cancel_immediately=False, poll_timeout=5)
        self.assertTrue(passed)
        self.assertTrue(record["polls"][0].get("malformed"))

    def test_failed_delete_fails_the_case(self):
        transport = FakeTransport([
            (200, json.dumps({"data": []})),
            (200, json.dumps({"id": "run-1", "status": "running"})),
            (200, json.dumps(completed_body())),
            (500, "boom"),
        ])
        passed, record, _ = run_agent_case("agent-run-lifecycle", transport,
                                           cancel_immediately=False, poll_timeout=5)
        self.assertFalse(passed)
        self.assertEqual(record["delete"]["status"], 500)

    def test_transport_error_still_attempts_cleanup_and_writes_record(self):
        class ExplodingTransport(FakeTransport):
            def __call__(self, opener, secret, method, path, payload=None,
                         accept="application/json", timeout=30):
                self.calls.append((method, path))
                if method == "GET" and "runs/run-1" in path:
                    raise OSError("connection reset")
                if not self.responses:
                    raise AssertionError("unexpected extra call")
                return self.responses.pop(0)

        transport = ExplodingTransport([
            (200, json.dumps({"data": []})),
            (200, json.dumps({"id": "run-1", "status": "running"})),
            (200, json.dumps({"deleted": True})),
        ])
        passed, record, calls = run_agent_case("agent-run-lifecycle", transport,
                                               cancel_immediately=False,
                                               poll_timeout=5)
        self.assertFalse(passed)
        self.assertEqual(record["error"], "OSError")
        self.assertEqual(calls[-1], ("DELETE", "/agent/runs/run-1"))
        self.assertEqual(record["delete"]["status"], 200)


class CancelPathTests(unittest.TestCase):
    def test_confirmed_cancellation_passes(self):
        transport = FakeTransport([
            (200, json.dumps({"data": []})),
            (200, json.dumps({"id": "run-1", "status": "running"})),
            (200, json.dumps({})),
            (200, json.dumps({"id": "run-1", "status": "cancelled",
                              "stopReason": "cancelled",
                              "costDollars": {"total": 0.012}})),
            (200, json.dumps({"deleted": True})),
        ])
        passed, record, _ = run_agent_case("agent-cancel-path", transport,
                                           cancel_immediately=True,
                                           cancel_timeout=5)
        self.assertTrue(passed)
        self.assertEqual(record["cancel"]["status"], 200)

    def test_completed_run_after_cancel_ack_fails(self):
        transport = FakeTransport([
            (200, json.dumps({"data": []})),
            (200, json.dumps({"id": "run-1", "status": "running"})),
            (200, json.dumps({})),
            (200, json.dumps(completed_body())),
            (200, json.dumps({"deleted": True})),
        ])
        passed, record, _ = run_agent_case("agent-cancel-path", transport,
                                           cancel_immediately=True,
                                           cancel_timeout=5)
        self.assertFalse(passed)

    def test_cancel_race_lost_4xx_fails(self):
        transport = FakeTransport([
            (200, json.dumps({"data": []})),
            (200, json.dumps({"id": "run-1", "status": "running"})),
            (409, json.dumps({"error": "run already completed"})),
            (200, json.dumps(completed_body())),
            (200, json.dumps({"deleted": True})),
        ])
        passed, record, _ = run_agent_case("agent-cancel-path", transport,
                                           cancel_immediately=True,
                                           cancel_timeout=5)
        self.assertFalse(passed)
        self.assertEqual(record["cancel"]["status"], 409)

    def test_lifecycle_timeout_cancels_and_requires_confirmation(self):
        transport = FakeTransport([
            (200, json.dumps({"data": []})),
            (200, json.dumps({"id": "run-1", "status": "running"})),
            (200, json.dumps({})),
            (200, json.dumps({"id": "run-1", "status": "cancelled"})),
            (200, json.dumps({"deleted": True})),
        ])
        passed, record, calls = run_agent_case("agent-run-lifecycle", transport,
                                               cancel_immediately=False,
                                               poll_timeout=0, cancel_timeout=5)
        self.assertTrue(passed)
        self.assertEqual([call[0] for call in calls],
                         ["GET", "POST", "POST", "GET", "DELETE"])


class RedactionTests(unittest.TestCase):
    def test_unicode_escaped_secret_echo_is_scrubbed(self):
        # The raw body carries the key as JSON unicode escapes, which a plain
        # text replace cannot see; the scrub must catch the decoded value.
        escaped = "".join(f"\\u{ord(char):04x}" for char in SECRET)
        raw_poll = ('{"id": "run-1", "status": "completed", '
                    '"costDollars": {"total": 0}, "note": "%s"}' % escaped)
        transport = FakeTransport([
            (200, json.dumps({"data": []})),
            (200, json.dumps({"id": "run-1", "status": "running"})),
            (200, raw_poll),
            (200, json.dumps({"deleted": True})),
        ])
        with tempfile.TemporaryDirectory() as tmp:
            record_path = Path(tmp) / "agent-run-lifecycle.json"
            with mock.patch.object(harness, "call_api", transport), \
                    mock.patch.object(harness.time, "sleep", lambda _s: None), \
                    mock.patch.object(harness, "AGENT_POLL_TIMEOUT_S", 5), \
                    mock.patch.object(harness, "AGENT_CANCEL_TIMEOUT_S", 5):
                harness.run_agent_case(object(), SECRET, record_path,
                                       "agent-run-lifecycle", False)
            written = record_path.read_text(encoding="utf-8")
        self.assertNotIn(SECRET, written)
        self.assertIn("[REDACTED]", written)


class MatcherTests(unittest.TestCase):
    def case(self, name):
        return next(case for case in harness.CASES if case[0] == name)

    def test_invalid_effort_requires_effort_evidence(self):
        case = self.case("agent-invalid-effort")
        generic = json.dumps({"statusCode": 400,
                              "error": {"type": "INVALID_REQUEST"}})
        specific = json.dumps({"statusCode": 400,
                               "error": {"type": "invalid_value",
                                         "at": ["effort"],
                                         "valid": ["minimal", "fast"]}})
        self.assertFalse(harness.matches_case(case, 400, "application/json", generic))
        self.assertTrue(harness.matches_case(case, 400, "application/json", specific))

    def test_search_400_needs_tweet_and_no_longer_supported(self):
        case = self.case("search-removed-category")
        self.assertFalse(harness.matches_case(
            case, 400, "application/json", json.dumps({"error": "invalid request"})))
        self.assertTrue(harness.matches_case(
            case, 400, "application/json",
            json.dumps({"error": "category tweet is no longer supported"})))


if __name__ == "__main__":
    unittest.main()
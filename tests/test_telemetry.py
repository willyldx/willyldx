from __future__ import annotations

import contextlib
import io
import json
import os
import re
import tempfile
import unittest
import urllib.error
from email.message import Message
from pathlib import Path
from unittest import mock

from support import NOW, account, raw, year  # puts scripts/ on the import path

# isort: split
import generate_profile
import telemetry
from telemetry import TelemetryError, aggregate, fetch, language_shares, streaks


def history(dates: list[str], total: int | None = None, cursor: str | None = None) -> dict:
    return {
        "defaultBranchRef": {
            "target": {
                "history": {
                    "totalCount": len(dates) if total is None else total,
                    "pageInfo": {"hasNextPage": cursor is not None, "endCursor": cursor},
                    "nodes": [{"committedDate": d} for d in dates],
                }
            }
        }
    }


class FakeGitHub:
    """Answers by token: `good` sees everything, `public` only the public query."""

    def __init__(self, login: str = "willyldx", history_error: TelemetryError | None = None) -> None:
        self.login, self.history_error, self.calls = login, history_error, []

    def __call__(self, token: str, query: str, variables: dict | None = None) -> dict:
        self.calls.append(token)
        if token == "outage":
            raise TelemetryError("HTTP 502")
        if query == telemetry.PUBLIC_QUERY and token in ("good", "public"):
            return {"user": account([1, 2, 3])}
        if token != "good":
            raise TelemetryError("HTTP 401", refused=True)
        if query == telemetry.VIEWER_QUERY:
            return {"viewer": {**account([4, 5, 6]), "login": self.login}}
        if query == telemetry.HISTORY_QUERY:
            first = {"id": "LEAK_A", **history(["2026-12-31T10:00:00Z"] * 2, total=4, cursor="c1")}
            return {"viewer": {"repositories": {"nodes": [first, {"id": "LEAK_B", "defaultBranchRef": None}, None]}}}
        assert query == telemetry.HISTORY_PAGE_QUERY and variables
        if self.history_error:
            raise self.history_error
        return {"node": history(["2026-12-31T11:00:00Z"], cursor="c2" if variables["cursor"] == "c1" else None)}


class Fetching(unittest.TestCase):
    def fetch(self, github: FakeGitHub, metrics: str, public: str) -> tuple[dict, str]:
        log = io.StringIO()
        with mock.patch.object(telemetry, "graphql", github), contextlib.redirect_stderr(log):
            return fetch("willyldx", metrics, public, NOW), log.getvalue()

    def test_reads_every_page_of_commit_dates(self) -> None:
        result, log = self.fetch(FakeGitHub(), "good", "public")
        self.assertEqual((result["source"], result["commits"], len(result["commit_dates"])), ("viewer", 4, 4))
        self.assertEqual(log, "")

    def test_refused_metrics_token_falls_back_to_public_data_with_a_warning(self) -> None:
        github = FakeGitHub()
        result, log = self.fetch(github, "expired", "public")
        self.assertEqual(result["source"], "public")
        self.assertEqual(github.calls, ["expired", "public"])
        self.assertTrue(log.startswith("::warning "))

    def test_missing_metrics_token_uses_public_data(self) -> None:
        self.assertEqual(self.fetch(FakeGitHub(), "", "public")[0]["source"], "public")

    def test_token_of_another_account_is_not_drawn(self) -> None:
        self.assertEqual(self.fetch(FakeGitHub(login="github-actions[bot]"), "good", "public")[0]["source"], "public")

    def test_refused_history_only_leaves_the_hours_out(self) -> None:
        refusal = TelemetryError("GraphQL FORBIDDEN", refused=True)
        result, log = self.fetch(FakeGitHub(history_error=refusal), "good", "public")
        self.assertEqual((result["source"], result["commit_dates"]), ("viewer", []))
        self.assertTrue(log.startswith("::warning "))

    def test_an_outage_never_degrades_the_drawing(self) -> None:
        for github, metrics, public in (
            (FakeGitHub(), "outage", "public"),
            (FakeGitHub(history_error=TelemetryError("HTTP 502")), "good", "public"),
            (FakeGitHub(), "", "outage"),
            (FakeGitHub(), "expired", "expired-too"),
            (FakeGitHub(), "expired", ""),
        ):
            with self.subTest(metrics=metrics, public=public), self.assertRaises(TelemetryError):
                self.fetch(github, metrics, public)


class Requests(unittest.TestCase):
    def attempt(self, *replies: object) -> tuple[object, int]:
        """Feed replies to urlopen in order; return the outcome and the calls made."""
        with mock.patch("urllib.request.urlopen", side_effect=list(replies)) as urlopen, mock.patch("time.sleep"):
            try:
                return telemetry.graphql("token", "query"), urlopen.call_count
            except TelemetryError as error:
                return error, urlopen.call_count

    def http(self, code: int, **headers: str) -> urllib.error.HTTPError:
        message = Message()
        for key, value in headers.items():
            message[key.replace("_", "-")] = value
        error = urllib.error.HTTPError("https://api", code, "", message, io.BytesIO())
        self.addCleanup(error.close)
        return error

    def json(self, **payload: object) -> io.BytesIO:
        return io.BytesIO(json.dumps(payload).encode())

    def test_outages_are_retried(self) -> None:
        self.assertEqual(self.attempt(self.http(502), TimeoutError(), self.json(data={"ok": 1})), ({"ok": 1}, 3))
        error, calls = self.attempt(self.http(502), self.http(502), self.http(502))
        self.assertEqual((str(error), error.refused, calls), ("HTTP 502", False, 3))

    def test_refusals_are_not_retried(self) -> None:
        for reply in (self.http(401), self.http(403), self.json(errors=[{"type": "FORBIDDEN"}])):
            error, calls = self.attempt(reply)
            self.assertEqual((error.refused, calls), (True, 1))

    def test_throttling_is_an_outage(self) -> None:
        for make in (
            lambda: self.http(403, Retry_After="60"),
            lambda: self.http(403, X_RateLimit_Remaining="0"),
            lambda: self.json(errors=[{"type": "RATE_LIMITED"}]),
        ):
            error, calls = self.attempt(make(), make(), make())
            self.assertEqual((error.refused, calls), (False, 3))


class Privacy(unittest.TestCase):
    QUERIES = (telemetry.VIEWER_QUERY, telemetry.PUBLIC_QUERY, telemetry.HISTORY_QUERY, telemetry.HISTORY_PAGE_QUERY)

    def test_queries_never_ask_for_private_names(self) -> None:
        banned = r"\b(nameWithOwner|owner|organizations?|url|resourcePath|description|message\w*|oid|abbreviatedOid|refs?|email)\b"
        for query in self.QUERIES:
            self.assertIsNone(re.search(banned, query), query)
            # The only name ever requested is the name of a programming language.
            self.assertEqual(len(re.findall(r"\bname\b", query)), query.count("edges { size node { name } }"))

    def test_errors_never_quote_the_api(self) -> None:
        def refuse(*_: object, **__: object) -> None:
            raise urllib.error.HTTPError("https://api", 403, "LEAK_ORG", Message(), None)

        def quote(*_: object, **__: object) -> io.BytesIO:
            return io.BytesIO(json.dumps({"errors": [{"type": "ODD", "message": "LEAK_ORG/LEAK_REPO"}]}).encode())

        for reply, expected in ((refuse, "HTTP 403"), (quote, "GraphQL ODD")):
            patched = mock.patch("urllib.request.urlopen", reply)
            with patched, mock.patch("time.sleep"), self.assertRaises(TelemetryError) as caught:
                telemetry.graphql("token", "query")
            self.assertEqual(str(caught.exception), expected)
            self.assertTrue(caught.exception.__suppress_context__ or caught.exception.__context__ is None)

    def test_command_writes_and_logs_aggregates_only(self) -> None:
        out, err = io.StringIO(), io.StringIO()
        env = {"METRICS_TOKEN": "LEAK_TOKEN", "GITHUB_TOKEN": ""}
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, env):
            fetched = mock.patch.object(generate_profile, "fetch", return_value=raw())
            with fetched, contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                self.assertEqual(generate_profile.main(["--out-dir", folder]), 0)
            written = {path.name: path.read_text(encoding="utf-8") for path in Path(folder).iterdir()}
        self.assertEqual(len(written), 9)
        for text in (out.getvalue(), err.getvalue(), *written.values()):
            self.assertNotIn("LEAK", text)

    def test_command_draws_nothing_when_github_is_down(self) -> None:
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {"METRICS_TOKEN": "x"}):
            down = mock.patch.object(generate_profile, "fetch", side_effect=TelemetryError("HTTP 503"))
            with down, contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(generate_profile.main(["--out-dir", folder]), 1)
            self.assertEqual(os.listdir(folder), [])


class Aggregation(unittest.TestCase):
    def test_streaks(self) -> None:
        for days, expected in (
            ((), (0, 0)),
            ((0, 0), (0, 0)),
            ((1, 1, 0, 1), (1, 2)),
            ((1, 0, 1, 1, 0), (2, 2)),  # a quiet today does not end the run
            ((1, 1, 0, 0), (0, 2)),
            ((1, 1, 1), (3, 3)),
        ):
            self.assertEqual(streaks(days), expected, days)

    def test_streak_start_points_at_its_first_day(self) -> None:
        for days, start in (([0, 1, 1], 1), ([0, 1, 1, 0], 1), ([1, 0, 0], 3)):
            self.assertEqual(aggregate(raw(days), "willyldx", 1, NOW).streak_start, start)

    def test_totals_follow_the_calendar(self) -> None:
        stats = aggregate(raw(), "willyldx", 1, NOW)
        self.assertEqual(stats.contributions, sum(year()))
        self.assertEqual(sum(m.total for m in stats.months), stats.contributions)
        self.assertEqual(sum(m.length for m in stats.months), len(stats.days))
        self.assertEqual(stats.last_week, sum(year()[-7:]))
        self.assertEqual((stats.commits, stats.pull_requests), (420, 18))

    def test_hours_use_the_requested_offset(self) -> None:
        stats = aggregate(raw(), "willyldx", 1, NOW)
        self.assertEqual((stats.hours[22], stats.hours[0], sum(stats.hours)), (2, 1, 3))
        self.assertEqual(stats.busiest_hour, 22)

    def test_language_shares_sum_to_one_hundred(self) -> None:
        shares = aggregate(raw(), "willyldx", 1, NOW).languages
        self.assertAlmostEqual(sum(l.share for l in shares), 100.0, places=6)
        self.assertEqual(shares[-1].name, "Other")
        self.assertFalse({"CSS", "HTML"} & {l.name for l in shares})
        thirds = language_shares([{"languages": {"edges": [{"size": 1, "node": {"name": n}} for n in "ABC"]}}])
        self.assertAlmostEqual(sum(l.share for l in thirds), 100.0, places=6)

    def test_empty_account(self) -> None:
        empty = {"source": "public", "account": {"login": "willyldx"}, "commits": 0, "commit_dates": []}
        stats = aggregate(empty, "willyldx", 1, NOW)
        self.assertEqual((stats.contributions, stats.current_streak, stats.languages), (0, 0, ()))
        self.assertEqual(len(stats.days), 365)
        self.assertIsNone(stats.busiest_hour)


if __name__ == "__main__":
    unittest.main()

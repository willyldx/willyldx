from __future__ import annotations

import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import generate_profile as gp  # noqa: E402


def _make_fixture(now_utc: datetime) -> dict:
    # Build 40 consecutive days ending yesterday (today == 0 to verify grace rule).
    tz = timezone(timedelta(hours=1))
    today_local = now_utc.astimezone(tz).date()
    days = []
    for offset in range(364, -1, -1):
        d = today_local - timedelta(days=offset)
        count = 4 if 1 <= offset <= 5 else (2 if 20 <= offset <= 32 else 0)
        days.append({"date": d.isoformat(), "contributionCount": count})
    weeks = [{"contributionDays": days[i : i + 7]} for i in range(0, len(days), 7)]

    return {
        "source": "viewer",
        "repo_commit_total": 420,
        "commit_timestamps": [
            (now_utc - timedelta(days=1)).replace(hour=7, minute=0).strftime("%Y-%m-%dT%H:%M:%SZ"),
            (now_utc - timedelta(days=1)).replace(hour=13, minute=0).strftime("%Y-%m-%dT%H:%M:%SZ"),
            (now_utc - timedelta(days=2)).replace(hour=14, minute=0).strftime("%Y-%m-%dT%H:%M:%SZ"),
            (now_utc - timedelta(days=3)).replace(hour=23, minute=30).strftime("%Y-%m-%dT%H:%M:%SZ"),
            (now_utc - timedelta(days=4)).replace(hour=2, minute=0).strftime("%Y-%m-%dT%H:%M:%SZ"),
        ],
        "account": {
            "id": "MDQ6VXNlcjE=",
            "login": "willyldx",
            "name": "WLY",
            "contributionsCollection": {
                "totalCommitContributions": 150,
                "totalPullRequestContributions": 18,
                "totalPullRequestReviewContributions": 0,
                "totalIssueContributions": 2,
                "contributionCalendar": {
                    "totalContributions": 170,
                    "weeks": weeks,
                },
            },
            "repositories": {
                "totalCount": 12,
                "nodes": [
                    {
                        "id": "R_1",
                        "name": "SECRET_PRIVATE_REPO_NAME",
                        "isPrivate": True,
                        "languages": {
                            "edges": [
                                {"size": 4000, "node": {"name": "TypeScript", "color": "#3178c6"}},
                                {"size": 3000, "node": {"name": "Go", "color": "#00add8"}},
                                {"size": 1500, "node": {"name": "Python", "color": "#3572a5"}},
                                {"size": 1200, "node": {"name": "CSS", "color": "#563d7c"}},
                                {"size": 900, "node": {"name": "HTML", "color": "#e34c26"}},
                                {"size": 500, "node": {"name": "Rust", "color": "#dea584"}},
                                {"size": 400, "node": {"name": "Java", "color": "#b07219"}},
                                {"size": 300, "node": {"name": "Kotlin", "color": "#a97bff"}},
                                {"size": 200, "node": {"name": "Shell", "color": "#89e051"}},
                                {"size": 100, "node": {"name": "Dart", "color": "#00b4ab"}},
                            ]
                        },
                    },
                    {
                        "id": "R_2",
                        "name": "SECRET_ORG_NAME",
                        "isPrivate": True,
                        "languages": {"edges": []},
                    },
                ],
            },
        },
    }


class TestGenerateProfile(unittest.TestCase):
    def test_compute_stats_streaks_languages_and_cadence(self) -> None:
        now_utc = datetime(2027, 1, 1, 20, 0, tzinfo=timezone.utc)
        stats = gp.compute_stats(_make_fixture(now_utc), login="willyldx", tz_offset_hours=1, now_utc=now_utc)

        self.assertEqual(stats["total_commits_12m"], 420)
        self.assertEqual(stats["active_repos"], 12)
        self.assertEqual(stats["current_streak"], 5)
        self.assertEqual(stats["longest_streak"], 13)
        self.assertEqual(stats["active_days"], 18)
        self.assertEqual(len(stats["weekly_26"]), 26)

        # Non-core markup/config languages must be excluded and totals normalized to 100.0%.
        lang_names = [l["name"] for l in stats["languages"]]
        self.assertNotIn("CSS", lang_names)
        self.assertNotIn("HTML", lang_names)
        self.assertIn("Other", lang_names)
        self.assertAlmostEqual(sum(l["pct"] for l in stats["languages"]), 100.0, places=1)

        # UTC+1 hour mapping: 07Z->08(M), 13Z->14(A), 14Z->15(A), 23:30Z->00:30(N), 02Z->03(N).
        buckets = {c["label"]: c["count"] for c in stats["cadence"]}
        self.assertEqual(buckets, {"Morning": 1, "Afternoon": 2, "Evening": 0, "Night": 2})
        self.assertEqual(sum(c["pct"] for c in stats["cadence"]), 100)

    def test_zero_data_fallback(self) -> None:
        now_utc = datetime(2027, 1, 1, 12, 0, tzinfo=timezone.utc)
        raw = {
            "source": "public",
            "repo_commit_total": 0,
            "commit_timestamps": [],
            "account": {
                "login": "willyldx",
                "name": "",
                "contributionsCollection": {"contributionCalendar": {"totalContributions": 0, "weeks": []}},
                "repositories": {"totalCount": 0, "nodes": []},
            },
        }
        stats = gp.compute_stats(raw, login="willyldx", tz_offset_hours=1, now_utc=now_utc)
        self.assertEqual(stats["display_name"], "WLY")
        self.assertEqual(stats["current_streak"], 0)
        self.assertEqual(stats["cadence_tag"], "SYNCED VIA CALENDAR")
        self.assertEqual(len(stats["weekly_26"]), 26)
        self.assertFalse(stats["cadence_has_data"])

    def test_svgs_valid_safe_and_privacy_clean(self) -> None:
        now_utc = datetime(2027, 1, 1, 20, 0, tzinfo=timezone.utc)
        stats = gp.compute_stats(_make_fixture(now_utc), login="willyldx", tz_offset_hours=1, now_utc=now_utc)

        with tempfile.TemporaryDirectory() as tmp:
            paths = gp.write_all_svgs(stats, Path(tmp))
            self.assertEqual(len(paths), 6)
            for svg_path in paths:
                text = svg_path.read_text(encoding="utf-8")
                root = ET.fromstring(text)
                self.assertTrue(root.tag.endswith("svg"))
                lowered = text.lower()
                self.assertNotIn("<script", lowered)
                self.assertNotIn("@import", lowered)
                self.assertNotIn("foreignobject", lowered)
                self.assertNotIn("http://", lowered.replace("http://www.w3.org/2000/svg", ""))
                self.assertNotIn("\u2014", text)
                self.assertNotIn("SECRET_PRIVATE_REPO_NAME", text)
                self.assertNotIn("SECRET_ORG_NAME", text)


    def test_stack_chips_fit_within_boundary(self) -> None:
        for cat, items in gp.STACK_ROWS:
            cursor = 162
            for label in items:
                cursor += gp._chip_width(label) + 8
            right_edge = cursor - 8
            self.assertLessEqual(right_edge, 856, f"Row {cat} overflows right edge: {right_edge}px")


if __name__ == "__main__":
    unittest.main()

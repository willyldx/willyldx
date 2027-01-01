"""Shared fixtures. Every private-looking string starts with LEAK."""

from __future__ import annotations

import sys
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

NOW = datetime(2027, 1, 1, 20, 0, tzinfo=UTC)
LANGUAGES = {
    "TypeScript": 4000, "Go": 3000, "Python": 1500, "CSS": 1200, "HTML": 900, "Rust": 500,
    "Java": 400, "Kotlin": 300, "Shell": 200, "Dart": 100,
}  # fmt: skip


def year(count: int = 370) -> list[int]:
    """A busy, uneven year that ends in a tall peak."""
    return [
        0 if i % 11 in (3, 4) else (i * 7) % 19 + (i // 40) * 2 + (150 if i == count - 2 else 0) for i in range(count)
    ]


def account(days: Sequence[int], languages: dict[str, int] | None = None, **totals: int) -> dict[str, Any]:
    last = date(2027, 1, 1)
    entries = [
        {"date": (last - timedelta(days=len(days) - 1 - i)).isoformat(), "contributionCount": c}
        for i, c in enumerate(days)
    ]
    edges = [{"size": s, "node": {"name": n}} for n, s in (LANGUAGES if languages is None else languages).items()]
    return {
        "id": "LEAK_ACCOUNT_ID",
        "login": "willyldx",
        "contributionsCollection": {
            "totalCommitContributions": totals.get("commits", 150),
            "totalPullRequestContributions": totals.get("pull_requests", 18),
            "contributionCalendar": {
                "totalContributions": sum(days),
                "weeks": [{"contributionDays": entries[i : i + 7]} for i in range(0, len(entries), 7)],
            },
        },
        "repositories": {
            "nodes": [
                {
                    "id": "LEAK_REPO_ID",
                    "name": "LEAK_REPO",
                    "owner": {"login": "LEAK_ORG"},
                    "languages": {"edges": edges},
                },
                {"id": "LEAK_REPO_ID_2", "languages": None},
                None,
            ]
        },
    }


def raw(
    days: Sequence[int] | None = None,
    languages: dict[str, int] | None = None,
    commit_dates: Sequence[str] = ("2026-12-31T21:10:00Z", "2026-12-31T21:50:00Z", "2026-12-30T23:30:00Z"),
    commits: int = 420,
    **totals: int,
) -> dict[str, Any]:
    return {
        "source": "viewer",
        "account": account(year() if days is None else days, languages, **totals),
        "commits": commits,
        "commit_dates": list(commit_dates),
    }

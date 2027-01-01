"""Fetch and aggregate GitHub activity.

Privacy contract: the queries never ask for a repository name, owner, URL,
branch name or commit message. Repository node ids are used only to page
through commit dates and never leave this module. Errors are reported by type
and HTTP status alone, because API messages can quote a repository.
"""

from __future__ import annotations

import http.client
import json
import statistics
import sys
import time
import urllib.error
import urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone
from typing import Any

GRAPHQL_ENDPOINT = "https://api.github.com/graphql"
MAX_HISTORY_PAGES = 40
RETRY_PAUSES = (2, 6)  # seconds
NAMED_LANGUAGES = 6

MARKUP_AND_CONFIG = frozenset(
    {
        "HTML", "CSS", "SCSS", "Sass", "Less", "Makefile", "Dockerfile", "Nix",
        "Procfile", "MDX", "Rich Text Format", "Batchfile", "TeX",
    }
)  # fmt: skip

_ACCOUNT_FIELDS = """
    login
    contributionsCollection {
      totalCommitContributions
      totalPullRequestContributions
      contributionCalendar {
        totalContributions
        weeks { contributionDays { date contributionCount } }
      }
    }
    repositories(first: 100, %s, isFork: false, orderBy: {field: PUSHED_AT, direction: DESC}) {
      nodes {
        languages(first: 20, orderBy: {field: SIZE, direction: DESC}) {
          edges { size node { name } }
        }
      }
    }
"""

VIEWER_QUERY = (
    "query { viewer { id " + _ACCOUNT_FIELDS % "ownerAffiliations: [OWNER, COLLABORATOR, ORGANIZATION_MEMBER]" + "} }"
)

PUBLIC_QUERY = (
    "query ($login: String!) { user(login: $login) { "
    + _ACCOUNT_FIELDS % "ownerAffiliations: [OWNER], privacy: PUBLIC"
    + "} }"
)

HISTORY_QUERY = """
query ($authorId: ID!, $since: GitTimestamp!) {
  viewer {
    repositories(
      first: 50
      ownerAffiliations: [OWNER, COLLABORATOR, ORGANIZATION_MEMBER]
      isFork: false
      orderBy: {field: PUSHED_AT, direction: DESC}
    ) {
      nodes {
        id
        defaultBranchRef {
          target {
            ... on Commit {
              history(first: 100, author: {id: $authorId}, since: $since) {
                totalCount
                pageInfo { hasNextPage endCursor }
                nodes { committedDate }
              }
            }
          }
        }
      }
    }
  }
}
"""

HISTORY_PAGE_QUERY = """
query ($repoId: ID!, $authorId: ID!, $since: GitTimestamp!, $cursor: String!) {
  node(id: $repoId) {
    ... on Repository {
      defaultBranchRef {
        target {
          ... on Commit {
            history(first: 100, after: $cursor, author: {id: $authorId}, since: $since) {
              pageInfo { hasNextPage endCursor }
              nodes { committedDate }
            }
          }
        }
      }
    }
  }
}
"""


class TelemetryError(RuntimeError):
    """A request failed. The message is always safe to print in public logs.

    `refused` tells a token without access, which public data can stand in for,
    from an outage, which must stop the run so the last drawing stays online.
    """

    def __init__(self, message: str, refused: bool = False) -> None:
        super().__init__(message)
        self.refused = refused


def _request(token: str, query: str, variables: dict[str, Any] | None) -> dict[str, Any]:
    request = urllib.request.Request(
        GRAPHQL_ENDPOINT,
        data=json.dumps({"query": query, "variables": variables or {}}).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "profile-telemetry",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=45) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        # GitHub also answers 403 when it throttles a valid token.
        throttled = bool(
            error.headers and (error.headers.get("Retry-After") or error.headers.get("X-RateLimit-Remaining") == "0")
        )
        raise TelemetryError(f"HTTP {error.code}", refused=error.code in (401, 403) and not throttled) from None
    except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException) as error:
        raise TelemetryError(type(error).__name__) from None
    except ValueError:
        raise TelemetryError("unreadable response") from None
    if payload.get("errors") or not payload.get("data"):
        kinds = {str(e.get("type") or "ERROR") for e in payload.get("errors") or [{}]}
        raise TelemetryError(
            "GraphQL " + ", ".join(sorted(kinds)), refused=kinds <= {"FORBIDDEN", "INSUFFICIENT_SCOPES"}
        )
    return payload["data"]


def graphql(token: str, query: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
    """Run a query, retrying outages but never a refusal."""
    for pause in RETRY_PAUSES:
        try:
            return _request(token, query, variables)
        except TelemetryError as error:
            if error.refused:
                raise
        time.sleep(pause)
    return _request(token, query, variables)


def _history_of(repository: dict[str, Any] | None) -> dict[str, Any]:
    branch = (repository or {}).get("defaultBranchRef") or {}
    return (branch.get("target") or {}).get("history") or {}


def _commit_dates(history: dict[str, Any]) -> list[str]:
    return [n["committedDate"] for n in history.get("nodes") or [] if n and n.get("committedDate")]


def fetch_commit_dates(token: str, author_id: str, since: str) -> tuple[int, list[str]]:
    """Return the number of commits on default branches and their timestamps."""
    data = graphql(token, HISTORY_QUERY, {"authorId": author_id, "since": since})
    repositories = [r for r in data["viewer"]["repositories"]["nodes"] if r]
    total = sum(int(_history_of(r).get("totalCount") or 0) for r in repositories)

    def remaining_pages(repository: dict[str, Any]) -> list[str]:
        history, dates = _history_of(repository), []
        for _ in range(MAX_HISTORY_PAGES):
            page = history.get("pageInfo") or {}
            if not page.get("hasNextPage"):
                break
            variables = {
                "repoId": repository["id"],
                "authorId": author_id,
                "since": since,
                "cursor": page["endCursor"],
            }
            history = _history_of(graphql(token, HISTORY_PAGE_QUERY, variables).get("node"))
            dates += _commit_dates(history)
        return dates

    dates = [d for r in repositories for d in _commit_dates(_history_of(r))]
    with ThreadPoolExecutor(max_workers=4) as pool:
        for more in pool.map(remaining_pages, repositories):
            dates += more
    return total, dates


def _warn(message: str) -> None:
    """Shown as an annotation on the workflow run, and as plain text elsewhere."""
    print(f"::warning title=Profile data::{message}", file=sys.stderr)


def fetch(login: str, metrics_token: str, public_token: str, now: datetime) -> dict[str, Any]:
    """Fetch private-inclusive aggregates, or public ones if the token may not read them.

    An outage raises instead: drawing partial data would replace good numbers
    with wrong ones.
    """
    if metrics_token:
        try:
            viewer = graphql(metrics_token, VIEWER_QUERY)["viewer"]
            if str(viewer["login"]).lower() != login.lower():
                raise TelemetryError("token belongs to another account", refused=True)
        except TelemetryError as error:
            if not error.refused:
                raise
            _warn(f"METRICS_TOKEN was refused ({error}); drawing public data only")
        else:
            commits, dates = 0, []
            try:
                since = (now - timedelta(days=365)).strftime("%Y-%m-%dT%H:%M:%SZ")
                commits, dates = fetch_commit_dates(metrics_token, viewer["id"], since)
            except TelemetryError as error:
                if not error.refused:
                    raise
                _warn(f"METRICS_TOKEN may not read commit dates ({error}); hours are left out")
            return {"source": "viewer", "account": viewer, "commits": commits, "commit_dates": dates}

    if not public_token:
        raise TelemetryError("no usable token", refused=True)
    user = graphql(public_token, PUBLIC_QUERY, {"login": login})["user"]
    if not user:
        raise TelemetryError("profile not found")
    return {"source": "public", "account": user, "commits": 0, "commit_dates": []}


@dataclass(frozen=True)
class Month:
    label: str
    start: int
    length: int
    total: int


@dataclass(frozen=True)
class Language:
    name: str
    share: float


@dataclass(frozen=True)
class Stats:
    login: str
    source: str
    drawn_at: str
    utc_offset: str
    first_day: date
    days: tuple[int, ...]
    months: tuple[Month, ...]
    contributions: int
    commits: int
    pull_requests: int
    active_days: int
    current_streak: int
    longest_streak: int
    last_week: int
    typical_week: int
    hours: tuple[int, ...]
    languages: tuple[Language, ...]

    @property
    def busiest_hour(self) -> int | None:
        return self.hours.index(max(self.hours)) if any(self.hours) else None

    @property
    def streak_start(self) -> int:
        """Index of the first day of the current streak (len(days) if there is none)."""
        if not self.current_streak:
            return len(self.days)
        end = len(self.days) - (0 if self.days[-1] else 1)
        return end - self.current_streak


def streaks(days: tuple[int, ...]) -> tuple[int, int]:
    """Return (current, longest). A quiet today does not break the current streak."""
    longest = run = 0
    for count in days:
        run = run + 1 if count else 0
        longest = max(longest, run)
    closed = days[:-1] if days and not days[-1] else days
    current = 0
    for count in reversed(closed):
        if not count:
            break
        current += 1
    return current, longest


def language_shares(repositories: list[dict[str, Any] | None]) -> tuple[Language, ...]:
    """Share of source bytes per language, largest first, rounded to sum to 100.0."""
    sizes: dict[str, int] = defaultdict(int)
    for repository in repositories:
        for edge in ((repository or {}).get("languages") or {}).get("edges") or []:
            name = ((edge or {}).get("node") or {}).get("name")
            size = int((edge or {}).get("size") or 0)
            if name and size > 0 and name not in MARKUP_AND_CONFIG:
                sizes[name] += size
    total = sum(sizes.values())
    if not total:
        return ()
    ranked = sorted(sizes.items(), key=lambda item: (-item[1], item[0]))
    rest = sum(size for _, size in ranked[NAMED_LANGUAGES:])
    entries = ranked[:NAMED_LANGUAGES] + ([("Other", rest)] if rest else [])
    tenths = [size * 1000 // total for _, size in entries]
    by_remainder = sorted(range(len(entries)), key=lambda i: -(entries[i][1] * 1000 % total))
    for i in by_remainder[: 1000 - sum(tenths)]:
        tenths[i] += 1
    return tuple(Language(name, t / 10) for (name, _), t in zip(entries, tenths) if t)


def aggregate(raw: dict[str, Any], login: str, utc_offset_hours: int, now: datetime) -> Stats:
    zone = timezone(timedelta(hours=utc_offset_hours))
    account = raw["account"]
    collection = account.get("contributionsCollection") or {}
    calendar = collection.get("contributionCalendar") or {}

    counted = {
        date.fromisoformat(day["date"]): int(day.get("contributionCount") or 0)
        for week in calendar.get("weeks") or []
        for day in week.get("contributionDays") or []
    }
    last_day = max(counted) if counted else now.astimezone(zone).date()
    first_day = min(counted) if counted else last_day - timedelta(days=364)
    span = (last_day - first_day).days + 1
    days = tuple(counted.get(first_day + timedelta(days=i), 0) for i in range(span))

    months: list[Month] = []
    for i, count in enumerate(days):
        label = (first_day + timedelta(days=i)).strftime("%b")
        if months and months[-1].label == label and i - months[-1].start < 31:
            previous = months.pop()
            months.append(Month(label, previous.start, previous.length + 1, previous.total + count))
        else:
            months.append(Month(label, i, 1, count))

    weeks = [sum(days[end - 7 : end]) for end in range(len(days), 6, -7)]
    current, longest = streaks(days)

    hours = [0] * 24
    for stamp in raw.get("commit_dates") or []:
        hours[datetime.fromisoformat(stamp).astimezone(zone).hour] += 1

    return Stats(
        login=login,
        source=raw["source"],
        drawn_at=now.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC"),
        utc_offset=f"UTC{utc_offset_hours:+d}",
        first_day=first_day,
        days=days,
        months=tuple(months),
        contributions=int(calendar.get("totalContributions") or sum(days)),
        commits=max(int(collection.get("totalCommitContributions") or 0), int(raw.get("commits") or 0)),
        pull_requests=int(collection.get("totalPullRequestContributions") or 0),
        active_days=sum(1 for count in days if count),
        current_streak=current,
        longest_streak=longest,
        last_week=weeks[0] if weeks else 0,
        typical_week=round(statistics.median(weeks)) if weeks else 0,
        hours=tuple(hours),
        languages=language_shares((account.get("repositories") or {}).get("nodes") or []),
    )

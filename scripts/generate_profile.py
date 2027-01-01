#!/usr/bin/env python3
"""Generate self-contained animated SVG telemetry cards for a GitHub profile.

Privacy guarantee: GraphQL queries never request private repository names,
organization names, branch names, or commit messages. Only aggregate counts,
language byte totals, and commit timestamps are processed in memory.
"""

from __future__ import annotations

import argparse
import html
import json
import os
import sys
import urllib.error
import urllib.request
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

GRAPHQL_ENDPOINT = "https://api.github.com/graphql"
SVG_WIDTH = 880

NON_CORE_LANGUAGES = frozenset(
    {
        "HTML",
        "CSS",
        "SCSS",
        "Sass",
        "Less",
        "Makefile",
        "Dockerfile",
        "Nix",
        "Procfile",
        "MDX",
        "Rich Text Format",
        "Batchfile",
        "TeX",
    }
)

THEMES: dict[str, dict[str, str]] = {
    "dark": {
        "card": "#0d1117",
        "surface": "#161b22",
        "surface_alt": "#131922",
        "border": "#30363d",
        "hairline": "#21262d",
        "ink1": "#f0f6fc",
        "ink2": "#9da7b3",
        "ink3": "#8b949e",
        "accent": "#10b981",
        "accent_mid": "#059669",
        "accent_low": "#047857",
        "accent_soft": "#064e3b",
        "accent2": "#f59e0b",
        "muted_bar": "#475569",
        "track": "#1b222c",
        "chip_bg": "#161b22",
        "chip_border": "#30363d",
        "dot_ring": "#064e3b",
    },
    "light": {
        "card": "#ffffff",
        "surface": "#f6f8fa",
        "surface_alt": "#f0f3f6",
        "border": "#d0d7de",
        "hairline": "#e5e9ee",
        "ink1": "#1f2328",
        "ink2": "#4d5660",
        "ink3": "#57606a",
        "accent": "#059669",
        "accent_mid": "#10b981",
        "accent_low": "#6ee7b7",
        "accent_soft": "#d1fae5",
        "accent2": "#d97706",
        "muted_bar": "#94a3b8",
        "track": "#eaeef2",
        "chip_bg": "#f6f8fa",
        "chip_border": "#d0d7de",
        "dot_ring": "#a7f3d0",
    },
}

LANG_COLORS: dict[str, tuple[str, str]] = {
    "TypeScript": ("#3b82f6", "#2563eb"),
    "Python": ("#eab308", "#ca8a04"),
    "Go": ("#06b6d4", "#0891b2"),
    "Java": ("#f97316", "#ea580c"),
    "JavaScript": ("#facc15", "#b45309"),
    "Kotlin": ("#a855f7", "#7e22ce"),
    "Rust": ("#fb923c", "#c2410c"),
    "PLpgSQL": ("#38bdf8", "#0284c7"),
    "SQL": ("#38bdf8", "#0284c7"),
    "Shell": ("#10b981", "#059669"),
    "PHP": ("#818cf8", "#4f46e5"),
    "Svelte": ("#ff3e00", "#e03600"),
    "Dart": ("#2dd4bf", "#0d9488"),
    "C#": ("#22c55e", "#16a34a"),
    "C++": ("#f472b6", "#db2777"),
    "C": ("#94a3b8", "#475569"),
    "Elixir": ("#c084fc", "#7e22ce"),
    "Swift": ("#fb7185", "#e11d48"),
    "Other": ("#64748b", "#64748b"),
}

STACK_ROWS: list[tuple[str, list[str]]] = [
    ("LANGUAGES", ["Go", "TypeScript", "Python", "Rust", "Java", "Kotlin", "PLpgSQL", "Bash"]),
    ("WEB & UI", ["Next.js", "Svelte 5", "React", "Tailwind CSS", "Playwright", "Flutter", "Tauri"]),
    ("DATA & AI", ["PostgreSQL", "Redis", "Qdrant", "SQLite", "FastAPI", "LLM Agents", "gVisor"]),
    ("INFRA & OPS", ["Docker", "Linux / Systemd", "Nginx", "GitHub Actions", "OCI ARM64", "Prometheus", "Git"]),
]

VIEWER_SUMMARY_QUERY = """
query {
  viewer {
    id
    login
    name
    contributionsCollection {
      totalCommitContributions
      totalPullRequestContributions
      totalPullRequestReviewContributions
      totalIssueContributions
      contributionCalendar {
        totalContributions
        weeks {
          contributionDays {
            date
            contributionCount
          }
        }
      }
    }
    repositories(
      first: 100
      ownerAffiliations: [OWNER, COLLABORATOR, ORGANIZATION_MEMBER]
      isFork: false
      orderBy: {field: PUSHED_AT, direction: DESC}
    ) {
      totalCount
      nodes {
        id
        isPrivate
        pushedAt
        languages(first: 10, orderBy: {field: SIZE, direction: DESC}) {
          edges {
            size
            node {
              name
              color
            }
          }
        }
      }
    }
  }
}
"""

VIEWER_HISTORY_QUERY = """
query ($authorId: ID!, $since: GitTimestamp!) {
  viewer {
    repositories(
      first: 30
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
                pageInfo {
                  hasNextPage
                  endCursor
                }
                nodes {
                  committedDate
                }
              }
            }
          }
        }
      }
    }
  }
}
"""

REPO_HISTORY_PAGE_QUERY = """
query ($repoId: ID!, $authorId: ID!, $since: GitTimestamp!, $cursor: String!) {
  node(id: $repoId) {
    ... on Repository {
      defaultBranchRef {
        target {
          ... on Commit {
            history(first: 100, after: $cursor, author: {id: $authorId}, since: $since) {
              pageInfo {
                hasNextPage
                endCursor
              }
              nodes {
                committedDate
              }
            }
          }
        }
      }
    }
  }
}
"""

PUBLIC_FALLBACK_QUERY = """
query ($login: String!) {
  user(login: $login) {
    login
    name
    contributionsCollection {
      totalCommitContributions
      totalPullRequestContributions
      totalPullRequestReviewContributions
      totalIssueContributions
      contributionCalendar {
        totalContributions
        weeks {
          contributionDays {
            date
            contributionCount
          }
        }
      }
    }
    repositories(
      first: 100
      ownerAffiliations: [OWNER]
      privacy: PUBLIC
      isFork: false
      orderBy: {field: PUSHED_AT, direction: DESC}
    ) {
      totalCount
      nodes {
        id
        isPrivate
        pushedAt
        languages(first: 10, orderBy: {field: SIZE, direction: DESC}) {
          edges {
            size
            node {
              name
              color
            }
          }
        }
      }
    }
  }
}
"""


def graphql_request(token: str, query: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {"query": query}
    if variables:
        payload["variables"] = variables
    req = urllib.request.Request(
        GRAPHQL_ENDPOINT,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "willyldx-profile-telemetry/1.0",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if data.get("errors"):
        messages = "; ".join(str(err.get("message", "GraphQL error")) for err in data["errors"])
        raise RuntimeError(messages)
    if "data" not in data or data["data"] is None:
        raise RuntimeError("GraphQL response missing data payload")
    return data["data"]


def fetch_metrics(token: str, login: str, max_extra_pages: int = 4) -> dict[str, Any]:
    since_dt = datetime.now(timezone.utc) - timedelta(days=365)
    since_iso = since_dt.strftime("%Y-%m-%dT%H:%M:%SZ")

    try:
        summary_data = graphql_request(token, VIEWER_SUMMARY_QUERY)
        viewer = summary_data["viewer"]
        author_id = viewer["id"]
        repo_commit_total = 0
        commit_timestamps: list[str] = []

        history_data = graphql_request(
            token,
            VIEWER_HISTORY_QUERY,
            {"authorId": author_id, "since": since_iso},
        )
        nodes = (history_data.get("viewer") or {}).get("repositories", {}).get("nodes") or []
        for repo in nodes:
            if not repo:
                continue
            repo_id = repo.get("id")
            ref = repo.get("defaultBranchRef") or {}
            target = ref.get("target") or {}
            hist = target.get("history")
            if not hist:
                continue
            total_count = int(hist.get("totalCount") or 0)
            repo_commit_total += total_count
            for cnode in hist.get("nodes") or []:
                ts = (cnode or {}).get("committedDate")
                if ts:
                    commit_timestamps.append(ts)

            page_info = hist.get("pageInfo") or {}
            has_next = bool(page_info.get("hasNextPage"))
            cursor = page_info.get("endCursor")
            pages = 0
            while has_next and cursor and repo_id and total_count > 100 and pages < max_extra_pages:
                pages += 1
                try:
                    page_data = graphql_request(
                        token,
                        REPO_HISTORY_PAGE_QUERY,
                        {
                            "repoId": repo_id,
                            "authorId": author_id,
                            "since": since_iso,
                            "cursor": cursor,
                        },
                    )
                    p_ref = ((page_data.get("node") or {}).get("defaultBranchRef")) or {}
                    p_hist = ((p_ref.get("target") or {}).get("history")) or {}
                    for cnode in p_hist.get("nodes") or []:
                        ts = (cnode or {}).get("committedDate")
                        if ts:
                            commit_timestamps.append(ts)
                    p_info = p_hist.get("pageInfo") or {}
                    has_next = bool(p_info.get("hasNextPage"))
                    cursor = p_info.get("endCursor")
                except (urllib.error.URLError, RuntimeError, TimeoutError, ValueError) as exc:
                    print(f"Warning: pagination skipped for one repository node ({type(exc).__name__})", file=sys.stderr)
                    break

        return {
            "source": "viewer",
            "account": viewer,
            "repo_commit_total": repo_commit_total,
            "commit_timestamps": commit_timestamps,
        }
    except (urllib.error.URLError, RuntimeError, TimeoutError, KeyError, ValueError) as exc:
        print(f"Info: viewer query unavailable ({type(exc).__name__}), falling back to public profile query", file=sys.stderr)
        pub_data = graphql_request(token, PUBLIC_FALLBACK_QUERY, {"login": login})
        user = pub_data.get("user")
        if not user:
            raise RuntimeError(f"Public GraphQL profile not found for login '{login}'") from exc
        return {
            "source": "public",
            "account": user,
            "repo_commit_total": 0,
            "commit_timestamps": [],
        }


def _lang_color(name: str, theme: str) -> str:
    dark_col, light_col = LANG_COLORS.get(name, LANG_COLORS["Other"])
    return dark_col if theme == "dark" else light_col


def compute_stats(
    raw: dict[str, Any],
    login: str,
    tz_offset_hours: int = 1,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    now_dt = now_utc or datetime.now(timezone.utc)
    if now_dt.tzinfo is None:
        now_dt = now_dt.replace(tzinfo=timezone.utc)
    tz = timezone(timedelta(hours=tz_offset_hours))
    now_local = now_dt.astimezone(tz)
    today_local = now_local.date()

    account = raw["account"]
    cc = account.get("contributionsCollection") or {}
    cal = cc.get("contributionCalendar") or {}

    cc_commits = int(cc.get("totalCommitContributions") or 0)
    total_prs = int(cc.get("totalPullRequestContributions") or 0)
    total_reviews = int(cc.get("totalPullRequestReviewContributions") or 0)
    total_issues = int(cc.get("totalIssueContributions") or 0)
    repo_commit_total = int(raw.get("repo_commit_total") or 0)
    total_commits_12m = max(cc_commits, repo_commit_total)

    repos_obj = account.get("repositories") or {}
    active_repos = int(repos_obj.get("totalCount") or 0)
    repo_nodes = repos_obj.get("nodes") or []

    # Build 365-day daily counts merging contribution calendar and commit history dates.
    start_date = today_local - timedelta(days=364)
    daily_counts: dict[str, int] = {
        (start_date + timedelta(days=i)).isoformat(): 0 for i in range(365)
    }

    for week in cal.get("weeks") or []:
        for day in week.get("contributionDays") or []:
            d_str = day.get("date")
            cnt = int(day.get("contributionCount") or 0)
            if d_str in daily_counts:
                daily_counts[d_str] = max(daily_counts[d_str], cnt)

    repo_daily: dict[str, int] = defaultdict(int)
    hour_counts = {"Morning": 0, "Afternoon": 0, "Evening": 0, "Night": 0}
    for ts in raw.get("commit_timestamps") or []:
        try:
            dt = datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(tz)
        except ValueError:
            continue
        d_str = dt.date().isoformat()
        repo_daily[d_str] += 1
        h = dt.hour
        if 6 <= h < 12:
            hour_counts["Morning"] += 1
        elif 12 <= h < 18:
            hour_counts["Afternoon"] += 1
        elif 18 <= h < 24:
            hour_counts["Evening"] += 1
        else:
            hour_counts["Night"] += 1

    for d_str, cnt in repo_daily.items():
        if d_str in daily_counts:
            daily_counts[d_str] = max(daily_counts[d_str], cnt)

    ordered_dates = [start_date + timedelta(days=i) for i in range(365)]
    ordered_counts = [daily_counts[d.isoformat()] for d in ordered_dates]
    active_days = sum(1 for c in ordered_counts if c > 0)

    longest_streak = 0
    running = 0
    for c in ordered_counts:
        if c > 0:
            running += 1
            if running > longest_streak:
                longest_streak = running
        else:
            running = 0

    current_streak = 0
    idx = len(ordered_counts) - 1
    if idx >= 0 and ordered_counts[idx] == 0:
        idx -= 1
    while idx >= 0 and ordered_counts[idx] > 0:
        current_streak += 1
        idx -= 1

    # Last 26 7-day buckets ending on today_local.
    window_182 = ordered_counts[-182:]
    if len(window_182) < 182:
        window_182 = ([0] * (182 - len(window_182))) + window_182
    weekly_26 = [sum(window_182[i * 7 : (i + 1) * 7]) for i in range(26)]
    peak_week = max(weekly_26) if weekly_26 else 0

    # Aggregate programming language bytes across sampled non-fork repositories.
    lang_bytes: dict[str, int] = defaultdict(int)
    for repo in repo_nodes:
        if not repo:
            continue
        edges = ((repo.get("languages") or {}).get("edges")) or []
        for edge in edges:
            node = (edge or {}).get("node") or {}
            name = node.get("name")
            size = int((edge or {}).get("size") or 0)
            if not name or size <= 0 or name in NON_CORE_LANGUAGES:
                continue
            lang_bytes[name] += size

    total_lang_bytes = sum(lang_bytes.values())
    languages: list[dict[str, Any]] = []
    if total_lang_bytes > 0:
        sorted_langs = sorted(lang_bytes.items(), key=lambda kv: (-kv[1], kv[0]))
        top_six = sorted_langs[:6]
        other_bytes = sum(sz for _, sz in sorted_langs[6:])
        entries = list(top_six)
        if other_bytes > 0:
            entries.append(("Other", other_bytes))

        # Round to 1 decimal place and adjust the largest slice so total equals 100.0%.
        pcts = [round((sz * 100.0) / total_lang_bytes, 1) for _, sz in entries]
        diff = round(100.0 - sum(pcts), 1)
        if pcts and abs(diff) > 0:
            pcts[0] = round(pcts[0] + diff, 1)

        for (name, sz), pct in zip(entries, pcts):
            languages.append({"name": name, "bytes": sz, "pct": pct})
    else:
        languages.append({"name": "Other", "bytes": 0, "pct": 0.0})

    # Coding cadence buckets.
    total_ts = sum(hour_counts.values())
    cadence_meta = [
        ("Morning", "06-12"),
        ("Afternoon", "12-18"),
        ("Evening", "18-24"),
        ("Night", "00-06"),
    ]
    cadence: list[dict[str, Any]] = []
    if total_ts > 0:
        raw_pcts = [(hour_counts[k] * 100.0) / total_ts for k, _ in cadence_meta]
        int_pcts = [int(round(p)) for p in raw_pcts]
        if sum(int_pcts) != 100:
            max_i = max(range(len(raw_pcts)), key=lambda i: raw_pcts[i])
            int_pcts[max_i] += 100 - sum(int_pcts)
        for (label, span), pct in zip(cadence_meta, int_pcts):
            cadence.append(
                {
                    "label": label,
                    "span": span,
                    "count": hour_counts[label],
                    "pct": max(0, pct),
                }
            )
        ranked = sorted(cadence, key=lambda item: (-item["count"], item["span"]))
        cadence_tag = f"{ranked[0]['label'].upper()} / {ranked[1]['label'].upper()}"
    else:
        for label, span in cadence_meta:
            cadence.append({"label": label, "span": span, "count": 0, "pct": 0})
        cadence_tag = "SYNCED VIA CALENDAR"

    tz_label = f"UTC{tz_offset_hours:+d}"
    display_name = (account.get("name") or "").strip() or "WLY"

    return {
        "login": login,
        "display_name": display_name,
        "source": raw.get("source", "viewer"),
        "tz_label": tz_label,
        "synced_utc": now_dt.strftime("%Y-%m-%d %H:%M UTC"),
        "total_commits_12m": total_commits_12m,
        "total_prs_12m": total_prs,
        "total_reviews_12m": total_reviews,
        "total_issues_12m": total_issues,
        "active_repos": active_repos,
        "active_days": active_days,
        "current_streak": current_streak,
        "longest_streak": longest_streak,
        "weekly_26": weekly_26,
        "peak_week": peak_week,
        "languages": languages,
        "cadence": cadence,
        "cadence_has_data": total_ts > 0,
        "cadence_tag": cadence_tag,
    }


def _esc(text: str) -> str:
    return html.escape(text, quote=True)


def _font_sans() -> str:
    return "-apple-system,BlinkMacSystemFont,'Segoe UI','Noto Sans',Helvetica,Arial,sans-serif"


def _font_mono() -> str:
    return "ui-monospace,SFMono-Regular,'SF Mono',Menlo,Consolas,'Liberation Mono',monospace"


def render_hero_svg(stats: dict[str, Any], theme: str) -> str:
    t = THEMES[theme]
    h = 256
    sans = _font_sans()
    mono = _font_mono()

    login_upper = _esc(stats["login"].upper())
    login_handle = _esc(f"@{stats['login']}")
    display_name = _esc(stats["display_name"])
    tz_label = _esc(stats["tz_label"])
    synced_utc = _esc(stats["synced_utc"])

    commits_fmt = f"{stats['total_commits_12m']:,}"
    repos_fmt = f"{stats['active_repos']:,}"
    active_days_fmt = f"{stats['active_days']}"
    streak_fmt = f"{stats['current_streak']}d"
    peak_streak_fmt = f"PEAK {stats['longest_streak']}d"
    commits_sub = f"{stats['total_prs_12m']} PRs" if stats["total_prs_12m"] > 0 else "ROLLING 365D"
    repos_sub = "NON-FORK ACTIVE"
    active_sub = f"{round((stats['active_days'] / 365.0) * 100)}% OF YEAR"

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{SVG_WIDTH}" height="{h}" viewBox="0 0 {SVG_WIDTH} {h}" role="img" aria-label="Profile telemetry hero for {display_name}">
  <title>{display_name} ({login_handle}) - Systems Telemetry</title>
  <defs>
    <clipPath id="hero-clip-{theme}">
      <rect x="0.5" y="0.5" width="{SVG_WIDTH - 1}" height="{h - 1}" rx="12"/>
    </clipPath>
    <linearGradient id="scan-grad-{theme}" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="{t['accent']}" stop-opacity="0"/>
      <stop offset="50%" stop-color="{t['accent']}" stop-opacity="0.95"/>
      <stop offset="100%" stop-color="{t['accent']}" stop-opacity="0"/>
    </linearGradient>
    <linearGradient id="hero-tint-{theme}" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="{t['accent']}" stop-opacity="0.06"/>
      <stop offset="45%" stop-color="{t['accent']}" stop-opacity="0"/>
    </linearGradient>
  </defs>
  <style>
    .sans {{ font-family: {sans}; }}
    .kpi {{ font-family: {sans}; font-variant-numeric: tabular-nums; }}
    .mono {{ font-family: {mono}; font-variant-numeric: tabular-nums; }}
    .pulse {{ animation: pulse 2.4s ease-in-out infinite; transform-box: fill-box; transform-origin: center; }}
    .ring {{ animation: ring 2.4s ease-out infinite; transform-box: fill-box; transform-origin: center; }}
    .blink {{ animation: blink 1.1s steps(1, end) infinite; }}
    .sweep {{ animation: sweep 5.8s ease-in-out infinite; }}
    .kpi-live {{ animation: kpiGlow 3.2s ease-in-out infinite; }}
    @keyframes pulse {{
      0%, 100% {{ opacity: 1; transform: scale(1); }}
      50% {{ opacity: 0.65; transform: scale(0.9); }}
    }}
    @keyframes ring {{
      0% {{ opacity: 0.6; transform: scale(1); }}
      100% {{ opacity: 0; transform: scale(2.6); }}
    }}
    @keyframes blink {{
      0%, 55% {{ opacity: 1; }}
      56%, 100% {{ opacity: 0; }}
    }}
    @keyframes sweep {{
      0% {{ transform: translateX(-260px); opacity: 0; }}
      15% {{ opacity: 1; }}
      85% {{ opacity: 1; }}
      100% {{ transform: translateX(880px); opacity: 0; }}
    }}
    @keyframes kpiGlow {{
      0%, 100% {{ opacity: 1; }}
      50% {{ opacity: 0.78; }}
    }}
    @media (prefers-reduced-motion: reduce) {{
      .pulse, .ring, .blink, .sweep, .kpi-live {{
        animation: none !important;
        opacity: 1 !important;
        transform: none !important;
      }}
    }}
  </style>

  <g clip-path="url(#hero-clip-{theme})">
    <rect x="0.5" y="0.5" width="{SVG_WIDTH - 1}" height="{h - 1}" rx="12" fill="{t['card']}"/>
    <rect x="0.5" y="0.5" width="548" height="{h - 1}" fill="url(#hero-tint-{theme})"/>

    <!-- Top accent scanline -->
    <rect x="0" y="0" width="{SVG_WIDTH}" height="2" fill="{t['hairline']}"/>
    <rect class="sweep" x="0" y="0" width="240" height="2" fill="url(#scan-grad-{theme})"/>

    <!-- Main vertical divider (62% / 38% asymmetric split) -->
    <line x1="548" y1="24" x2="548" y2="{h - 24}" stroke="{t['hairline']}" stroke-width="1"/>

    <!-- Right KPI crosshairs -->
    <line x1="572" y1="128" x2="852" y2="128" stroke="{t['hairline']}" stroke-width="1"/>
    <line x1="712" y1="30" x2="712" y2="{h - 30}" stroke="{t['hairline']}" stroke-width="1"/>

    <!-- Left status bar -->
    <g>
      <circle class="ring" cx="35" cy="36" r="4" fill="none" stroke="{t['accent']}" stroke-width="1.2"/>
      <circle class="pulse" cx="35" cy="36" r="3.5" fill="{t['accent']}"/>
      <text x="48" y="40" class="mono" font-size="11" font-weight="600" letter-spacing="0.06em" fill="{t['accent']}">SYS.PROFILE // {login_upper}</text>
      <text x="520" y="40" class="mono" font-size="10" text-anchor="end" fill="{t['ink3']}">{tz_label}  |  {synced_utc}</text>
    </g>

    <!-- Display identity -->
    <g>
      <text x="28" y="98" class="sans" font-size="38" font-weight="700" letter-spacing="-0.03em" fill="{t['ink1']}">{display_name}</text>
      <text x="124" y="96" class="mono" font-size="14" font-weight="500" fill="{t['ink3']}">{login_handle}</text>
      <text x="28" y="130" class="sans" font-size="15" font-weight="600" fill="{t['ink1']}">Senior Product Engineer &amp; Systems Builder</text>
      <text x="28" y="153" class="sans" font-size="13.5" fill="{t['ink2']}">Fintech ledgers, autonomous AI sandboxes, web apps &amp; self-hosted Linux infra.</text>
    </g>

    <!-- Inset terminal bar -->
    <g>
      <rect x="28" y="184" width="492" height="40" rx="6" fill="{t['surface']}" stroke="{t['border']}" stroke-width="1"/>
      <text x="44" y="208.5" class="mono" font-size="11.5" font-weight="600" fill="{t['accent']}">$</text>
      <text x="58" y="208.5" class="mono" font-size="11.5" font-weight="500" fill="{t['ink1']}">focus --active</text>
      <line x1="166" y1="196" x2="166" y2="212" stroke="{t['border']}" stroke-width="1"/>
      <text x="180" y="208.5" class="mono" font-size="11" fill="{t['ink2']}">backends · ai-agents · payments · ci-infra</text>
      <rect class="blink" x="466" y="198" width="7" height="13" rx="1" fill="{t['accent']}"/>
    </g>

    <!-- Right 2x2 KPI Telemetry Grid -->
    <g>
      <!-- Top-left: 12M Commits -->
      <text x="576" y="54" class="mono" font-size="10" font-weight="600" letter-spacing="0.08em" fill="{t['ink3']}">12M COMMITS</text>
      <text x="576" y="92" class="kpi" font-size="30" font-weight="700" letter-spacing="-0.03em" fill="{t['ink1']}">{commits_fmt}</text>
      <text x="576" y="112" class="mono" font-size="10" font-weight="500" fill="{t['accent']}">{commits_sub}</text>

      <!-- Top-right: Repositories -->
      <text x="732" y="54" class="mono" font-size="10" font-weight="600" letter-spacing="0.08em" fill="{t['ink3']}">REPOSITORIES</text>
      <text x="732" y="92" class="kpi" font-size="30" font-weight="700" letter-spacing="-0.03em" fill="{t['ink1']}">{repos_fmt}</text>
      <text x="732" y="112" class="mono" font-size="10" fill="{t['ink3']}">{repos_sub}</text>
    </g>

    <g>
      <!-- Bottom-left: Active Days -->
      <text x="576" y="156" class="mono" font-size="10" font-weight="600" letter-spacing="0.08em" fill="{t['ink3']}">ACTIVE DAYS</text>
      <text x="576" y="194" class="kpi" font-size="30" font-weight="700" letter-spacing="-0.03em" fill="{t['ink1']}">{active_days_fmt}<tspan class="mono" font-size="13" font-weight="500" fill="{t['ink3']}"> /365</tspan></text>
      <text x="576" y="214" class="mono" font-size="10" fill="{t['ink3']}">{active_sub}</text>

      <!-- Bottom-right: Streak -->
      <text x="732" y="156" class="mono" font-size="10" font-weight="600" letter-spacing="0.08em" fill="{t['ink3']}">STREAK</text>
      <text x="732" y="194" class="kpi kpi-live" font-size="30" font-weight="700" letter-spacing="-0.03em" fill="{t['accent']}">{streak_fmt}</text>
      <text x="732" y="214" class="mono" font-size="10" fill="{t['ink3']}">{peak_streak_fmt}</text>
    </g>
  </g>

  <rect x="0.5" y="0.5" width="{SVG_WIDTH - 1}" height="{h - 1}" rx="12" fill="none" stroke="{t['border']}" stroke-width="1"/>
</svg>
"""


def render_telemetry_svg(stats: dict[str, Any], theme: str) -> str:
    t = THEMES[theme]
    h = 310
    sans = _font_sans()
    mono = _font_mono()

    # Left panel: stacked ribbon + 7 language rows.
    ribbon_x = 28
    ribbon_y = 54
    ribbon_w = 392
    ribbon_h = 10

    langs = stats["languages"]
    total_pct = sum(item["pct"] for item in langs) or 100.0
    ribbon_rects: list[str] = []
    cursor_x = float(ribbon_x)
    for idx, item in enumerate(langs):
        seg_w = (item["pct"] / total_pct) * ribbon_w
        if idx == len(langs) - 1:
            seg_w = (ribbon_x + ribbon_w) - cursor_x
        if seg_w <= 0.4:
            continue
        col = _lang_color(item["name"], theme)
        ribbon_rects.append(
            f'<rect x="{cursor_x:.2f}" y="{ribbon_y}" width="{seg_w:.2f}" height="{ribbon_h}" fill="{col}"/>'
        )
        cursor_x += seg_w

    if not ribbon_rects:
        ribbon_rects.append(
            f'<rect x="{ribbon_x}" y="{ribbon_y}" width="{ribbon_w}" height="{ribbon_h}" fill="{t["track"]}"/>'
        )

    max_lang_pct = max((item["pct"] for item in langs), default=1.0) or 1.0
    lang_rows_svg: list[str] = []
    bar_x = 136
    bar_w = 228
    row_start_y = 92
    row_step = 28
    for idx, item in enumerate(langs[:7]):
        y = row_start_y + idx * row_step
        col = _lang_color(item["name"], theme)
        name = _esc(item["name"])
        pct = item["pct"]
        fill_w = max(4.0, (pct / max_lang_pct) * bar_w) if pct > 0 else 0.0
        delay = idx * 0.06
        lang_rows_svg.append(
            f'<g>'
            f'<circle cx="34" cy="{y - 4}" r="4" fill="{col}"/>'
            f'<text x="48" y="{y}" class="sans" font-size="12.5" font-weight="500" fill="{t["ink1"]}">{name}</text>'
            f'<rect x="{bar_x}" y="{y - 8}" width="{bar_w}" height="7" rx="3.5" fill="{t["track"]}"/>'
            f'<rect class="bar-breathe" style="animation-delay:{idx * 0.25:.2f}s" x="{bar_x}" y="{y - 8}" width="{fill_w:.2f}" height="7" rx="3.5" fill="{col}"/>'
            f'<text x="420" y="{y}" class="mono" font-size="11.5" font-weight="500" text-anchor="end" fill="{t["ink2"]}">{pct:.1f}%</text>'
            f'</g>'
        )

    # Right top panel: 26-week commit velocity histogram.
    weekly = stats["weekly_26"]
    peak_week = max(stats["peak_week"], 1)
    chart_x = 468
    chart_bottom = 136
    chart_max_h = 74
    bar_count = 26
    gap = 4.0
    chart_w = 384.0
    col_w = (chart_w - gap * (bar_count - 1)) / bar_count
    last_nonzero = max((i for i, v in enumerate(weekly) if v > 0), default=-1)
    peak_idx = weekly.index(max(weekly)) if weekly and max(weekly) > 0 else -1
    separate_peak = peak_idx >= 0 and peak_idx != last_nonzero

    vel_bars_svg: list[str] = []
    for i, val in enumerate(weekly):
        bx = chart_x + i * (col_w + gap)
        if val > 0:
            bh = max(5.0, (val / peak_week) * chart_max_h)
        else:
            bh = 2.0
        by = chart_bottom - bh
        if i == last_nonzero:
            fill = t["accent"]
            extra_cls = " latest-pulse"
        elif separate_peak and i == peak_idx:
            fill = t["accent2"]
            extra_cls = ""
        elif val > 0:
            ratio = val / peak_week
            fill = t["accent_mid"] if ratio >= 0.45 else t["accent_low"]
            extra_cls = ""
        else:
            fill = t["track"]
            extra_cls = ""
        delay = i * 0.015
        vel_bars_svg.append(
            f'<rect class="{extra_cls.strip()}" '
            f'x="{bx:.2f}" y="{by:.2f}" width="{col_w:.2f}" height="{bh:.2f}" rx="2" fill="{fill}">'
            f'<title>Week -{26 - i}: {val} contributions</title></rect>'
        )

    if separate_peak:
        legend_svg = (
            f'<rect x="646" y="146" width="8" height="8" rx="1.5" fill="{t["accent2"]}"/>'
            f'<text x="659" y="154" class="mono" font-size="9.5" fill="{t["ink3"]}">peak</text>'
            f'<rect x="702" y="146" width="8" height="8" rx="1.5" fill="{t["accent"]}"/>'
            f'<text x="715" y="154" class="mono" font-size="9.5" fill="{t["ink3"]}">latest</text>'
        )
    else:
        legend_svg = (
            f'<rect x="668" y="146" width="8" height="8" rx="1.5" fill="{t["accent"]}"/>'
            f'<text x="681" y="154" class="mono" font-size="9.5" fill="{t["ink3"]}">peak / latest</text>'
        )

    # Right bottom panel: coding cadence in local timezone.
    cadence = stats["cadence"]
    max_cad_pct = max((item["pct"] for item in cadence), default=1) or 1
    ranked_labels = [
        item["label"] for item in sorted(cadence, key=lambda it: (-it["count"], it["span"]))
    ]
    top_label = ranked_labels[0] if ranked_labels and stats["cadence_has_data"] else ""
    runner_label = ranked_labels[1] if len(ranked_labels) > 1 and stats["cadence_has_data"] else ""

    cad_rows_svg: list[str] = []
    cad_start_y = 222
    cad_step = 21
    cad_bar_x = 594
    cad_bar_w = 210
    for idx, item in enumerate(cadence):
        y = cad_start_y + idx * cad_step
        lbl = item["label"]
        span = item["span"]
        pct = item["pct"]
        fill_w = max(4.0, (pct / max_cad_pct) * cad_bar_w) if pct > 0 else 0.0
        if lbl == top_label:
            fill = t["accent"]
            pct_col = t["accent"]
        elif lbl == runner_label:
            fill = t["accent2"]
            pct_col = t["ink1"]
        else:
            fill = t["muted_bar"] if pct > 0 else t["track"]
            pct_col = t["ink2"]
        delay = 0.05 + idx * 0.04
        cad_rows_svg.append(
            f'<g>'
            f'<text x="468" y="{y}" class="sans" font-size="11.5" font-weight="500" fill="{t["ink1"]}">{_esc(lbl)}</text>'
            f'<text x="538" y="{y}" class="mono" font-size="10" fill="{t["ink3"]}">{_esc(span)}</text>'
            f'<rect x="{cad_bar_x}" y="{y - 7}" width="{cad_bar_w}" height="6" rx="3" fill="{t["track"]}"/>'
            f'<rect class="bar-breathe" style="animation-delay:{idx * 0.35:.2f}s" x="{cad_bar_x}" y="{y - 7}" width="{fill_w:.2f}" height="6" rx="3" fill="{fill}"/>'
            f'<text x="852" y="{y}" class="mono" font-size="11" font-weight="600" text-anchor="end" fill="{pct_col}">{pct}%</text>'
            f'</g>'
        )

    tz_label = _esc(stats["tz_label"])
    cadence_tag = _esc(stats["cadence_tag"])
    peak_week_label = _esc(f"PEAK {stats['peak_week']}/WK")

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{SVG_WIDTH}" height="{h}" viewBox="0 0 {SVG_WIDTH} {h}" role="img" aria-label="Coding telemetry for {_esc(stats['login'])}">
  <title>Telemetry: Languages, Velocity and Cadence</title>
  <defs>
    <clipPath id="ribbon-clip-{theme}">
      <rect x="{ribbon_x}" y="{ribbon_y}" width="{ribbon_w}" height="{ribbon_h}" rx="5"/>
    </clipPath>
    <linearGradient id="ribbon-sheen-{theme}" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="#ffffff" stop-opacity="0"/>
      <stop offset="50%" stop-color="#ffffff" stop-opacity="0.28"/>
      <stop offset="100%" stop-color="#ffffff" stop-opacity="0"/>
    </linearGradient>
  </defs>
  <style>
    .sans {{ font-family: {sans}; }}
    .mono {{ font-family: {mono}; font-variant-numeric: tabular-nums; }}
    .sheen {{
      animation: ribbonSweep 4.8s ease-in-out infinite;
    }}
    .latest-pulse {{
      animation: barPulse 2.4s ease-in-out infinite;
    }}
    .bar-breathe {{
      animation: barBreathe 3.4s ease-in-out infinite;
    }}
    @keyframes ribbonSweep {{
      0% {{ transform: translateX(-160px); opacity: 0; }}
      15% {{ opacity: 1; }}
      85% {{ opacity: 1; }}
      100% {{ transform: translateX(420px); opacity: 0; }}
    }}
    @keyframes barPulse {{
      0%, 100% {{ opacity: 1; }}
      50% {{ opacity: 0.68; }}
    }}
    @keyframes barBreathe {{
      0%, 100% {{ opacity: 1; }}
      50% {{ opacity: 0.84; }}
    }}
    @media (prefers-reduced-motion: reduce) {{
      .sheen, .latest-pulse, .bar-breathe {{
        animation: none !important;
        opacity: 1 !important;
        transform: none !important;
      }}
      .sheen {{ opacity: 0 !important; }}
    }}
  </style>

  <rect x="0.5" y="0.5" width="{SVG_WIDTH - 1}" height="{h - 1}" rx="12" fill="{t['card']}" stroke="{t['border']}" stroke-width="1"/>
  <line x1="444" y1="24" x2="444" y2="{h - 24}" stroke="{t['hairline']}" stroke-width="1"/>
  <line x1="468" y1="170" x2="852" y2="170" stroke="{t['hairline']}" stroke-width="1"/>

  <!-- Left Panel: Languages -->
  <text x="28" y="36" class="mono" font-size="10.5" font-weight="600" letter-spacing="0.08em" fill="{t['ink3']}">LIVE LANGUAGE DISTRIBUTION</text>
  <text x="420" y="36" class="mono" font-size="10" text-anchor="end" fill="{t['ink3']}">BY SOURCE BYTES</text>

  <rect x="{ribbon_x}" y="{ribbon_y}" width="{ribbon_w}" height="{ribbon_h}" rx="5" fill="{t['track']}"/>
  <g clip-path="url(#ribbon-clip-{theme})">
    {''.join(ribbon_rects)}
    <rect class="sheen" x="{ribbon_x}" y="{ribbon_y}" width="140" height="{ribbon_h}" fill="url(#ribbon-sheen-{theme})"/>
  </g>

  {''.join(lang_rows_svg)}

  <!-- Right Top: 26-Week Velocity -->
  <text x="468" y="36" class="mono" font-size="10.5" font-weight="600" letter-spacing="0.08em" fill="{t['ink3']}">26-WEEK COMMIT VELOCITY</text>
  <text x="852" y="36" class="mono" font-size="10" font-weight="600" text-anchor="end" fill="{t['accent']}">{peak_week_label}</text>

  <line x1="468" y1="136.5" x2="852" y2="136.5" stroke="{t['hairline']}" stroke-width="1"/>
  {''.join(vel_bars_svg)}

  <text x="468" y="154" class="mono" font-size="10" fill="{t['ink3']}">26w ago</text>
  {legend_svg}
  <text x="852" y="154" class="mono" font-size="10" text-anchor="end" fill="{t['ink3']}">now</text>

  <!-- Right Bottom: Coding Cadence -->
  <text x="468" y="196" class="mono" font-size="10.5" font-weight="600" letter-spacing="0.08em" fill="{t['ink3']}">CODING CADENCE ({tz_label})</text>
  <text x="852" y="196" class="mono" font-size="10" font-weight="600" text-anchor="end" fill="{t['accent']}">{cadence_tag}</text>

  {''.join(cad_rows_svg)}
</svg>
"""


def _chip_width(label: str) -> int:
    return max(48, round(len(label) * 7.4 + 22))


def render_stack_svg(theme: str) -> str:
    t = THEMES[theme]
    h = 256
    sans = _font_sans()
    mono = _font_mono()

    row_top = 60
    row_h = 46
    chip_h = 26
    chip_gap = 8
    chip_start_x = 162

    rows_svg: list[str] = []
    for r_idx, (cat_label, items) in enumerate(STACK_ROWS):
        y_center = row_top + r_idx * row_h + row_h / 2
        if r_idx > 0:
            line_y = row_top + r_idx * row_h
            rows_svg.append(
                f'<line x1="28" y1="{line_y}" x2="852" y2="{line_y}" stroke="{t["hairline"]}" stroke-width="1"/>'
            )

        cursor_x = chip_start_x
        chips_xml: list[str] = []
        for label in items:
            w = _chip_width(label)
            if cursor_x + w > 856:
                raise ValueError(f"Stack chip '{label}' exceeds 856px boundary ({cursor_x + w}px)")
            cy = y_center - chip_h / 2
            chips_xml.append(
                f'<rect x="{cursor_x}" y="{cy:.1f}" width="{w}" height="{chip_h}" rx="5" '
                f'fill="{t["chip_bg"]}" stroke="{t["chip_border"]}" stroke-width="1"/>'
                f'<text x="{cursor_x + w / 2:.1f}" y="{y_center + 4:.1f}" class="mono" '
                f'font-size="11.5" font-weight="500" text-anchor="middle" fill="{t["ink1"]}">{_esc(label)}</text>'
            )
            cursor_x += w + chip_gap

        delay = r_idx * 0.08
        rows_svg.append(
            f'<g>'
            f'<rect x="28" y="{y_center - 5:.1f}" width="2" height="11" rx="1" fill="{t["accent"]}" opacity="0.8"/>'
            f'<text x="38" y="{y_center + 3.5:.1f}" class="mono" font-size="10.5" font-weight="600" letter-spacing="0.08em" fill="{t["ink3"]}">{_esc(cat_label)}</text>'
            f'{"".join(chips_xml)}'
            f'</g>'
        )

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{SVG_WIDTH}" height="{h}" viewBox="0 0 {SVG_WIDTH} {h}" role="img" aria-label="Languages, frameworks and systems arsenal">
  <title>Production Toolchain and Systems Arsenal</title>
  <style>
    .sans {{ font-family: {sans}; }}
    .mono {{ font-family: {mono}; font-variant-numeric: tabular-nums; }}
    .bar-tick {{ animation: tickPulse 3.6s ease-in-out infinite; }}
    @keyframes tickPulse {{
      0%, 100% {{ opacity: 0.9; }}
      50% {{ opacity: 0.45; }}
    }}
    @media (prefers-reduced-motion: reduce) {{
      .bar-tick {{ animation: none !important; opacity: 0.9 !important; }}
    }}
  </style>

  <rect x="0.5" y="0.5" width="{SVG_WIDTH - 1}" height="{h - 1}" rx="12" fill="{t['card']}" stroke="{t['border']}" stroke-width="1"/>
  <text x="28" y="36" class="mono" font-size="10.5" font-weight="600" letter-spacing="0.08em" fill="{t['ink3']}">LANGUAGES, FRAMEWORKS &amp; SYSTEMS ARSENAL</text>
  <rect class="bar-tick" x="719" y="29" width="5" height="5" rx="2.5" fill="{t['accent']}"/>
  <text x="852" y="36" class="mono" font-size="10" font-weight="600" text-anchor="end" fill="{t['accent']}">PRODUCTION TOOLCHAIN</text>
  <line x1="28" y1="54" x2="852" y2="54" stroke="{t['hairline']}" stroke-width="1"/>

  {''.join(rows_svg)}
</svg>
"""


def write_all_svgs(stats: dict[str, Any], out_dir: Path) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for theme in ("dark", "light"):
        files = {
            f"hero-{theme}.svg": render_hero_svg(stats, theme),
            f"telemetry-{theme}.svg": render_telemetry_svg(stats, theme),
            f"stack-{theme}.svg": render_stack_svg(theme),
        }
        for filename, content in files.items():
            dest = out_dir / filename
            dest.write_text(content, encoding="utf-8")
            written.append(dest)
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate animated GitHub profile SVGs.")
    parser.add_argument("--out-dir", default="dist", help="Output directory for SVG files")
    parser.add_argument("--login", default=os.environ.get("PROFILE_LOGIN", "willyldx"))
    parser.add_argument(
        "--tz-offset",
        type=int,
        default=int(os.environ.get("TIMEZONE_OFFSET_HOURS", "1")),
        help="Timezone offset hours from UTC for cadence bucketing",
    )
    parser.add_argument("--fixture", help="Optional path to a raw JSON fixture for offline runs")
    args = parser.parse_args(argv)

    if args.fixture:
        raw = json.loads(Path(args.fixture).read_text(encoding="utf-8"))
    else:
        token = os.environ.get("GITHUB_TOKEN", "").strip()
        if not token:
            print("Error: GITHUB_TOKEN environment variable is required", file=sys.stderr)
            return 1
        raw = fetch_metrics(token=token, login=args.login)

    stats = compute_stats(raw=raw, login=args.login, tz_offset_hours=args.tz_offset)
    written = write_all_svgs(stats, Path(args.out_dir))
    top_lang_summary = ", ".join(f"{l['name']} {l['pct']:.1f}%" for l in stats["languages"][:5])
    print(
        f"Generated {len(written)} SVGs | source={stats['source']} "
        f"| commits_12m={stats['total_commits_12m']} | repos={stats['active_repos']} "
        f"| active_days={stats['active_days']} | streak={stats['current_streak']}d "
        f"(peak {stats['longest_streak']}d) | peak_week={stats['peak_week']} "
        f"| cadence={stats['cadence_tag']} | langs=[{top_lang_summary}]"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

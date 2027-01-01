#!/usr/bin/env python3
"""Draw the GitHub profile from live, aggregate-only activity data."""

from __future__ import annotations

import argparse
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

from plates import compose
from telemetry import Stats, TelemetryError, aggregate, fetch


def summary(stats: Stats, files: int) -> str:
    """One log line. Workflow logs are public, so it holds totals only."""
    return (
        f"Drew {files} SVGs | source={stats.source} | contributions={stats.contributions} "
        f"| commits={stats.commits} | pull_requests={stats.pull_requests} | active_days={stats.active_days} "
        f"| streak={stats.current_streak} (longest {stats.longest_streak}) | last_week={stats.last_week} "
        f"| hours={'yes' if stats.busiest_hour is not None else 'no'} | languages={len(stats.languages)}"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, default=Path("dist"))
    parser.add_argument("--login", default=os.environ.get("PROFILE_LOGIN", "willyldx"))
    parser.add_argument("--utc-offset", type=int, default=int(os.environ.get("TIMEZONE_OFFSET_HOURS", "1")))
    args = parser.parse_args(argv)

    metrics_token = os.environ.get("METRICS_TOKEN", "").strip()
    public_token = os.environ.get("GITHUB_TOKEN", "").strip()
    if not metrics_token and not public_token:
        print("Set METRICS_TOKEN or GITHUB_TOKEN", file=sys.stderr)
        return 2

    now = datetime.now(UTC)
    try:
        raw = fetch(args.login, metrics_token, public_token, now)
    except TelemetryError as error:
        print(f"GitHub data unavailable ({error}); nothing was drawn, the last drawing stays online", file=sys.stderr)
        return 1

    stats = aggregate(raw, args.login, args.utc_offset, now)
    files = compose(stats)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    for name, markup in files.items():
        (args.out_dir / name).write_text(markup, encoding="utf-8")
    print(summary(stats, len(files)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

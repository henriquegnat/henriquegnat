#!/usr/bin/env python3
"""Generate a theme-matched GitHub Activity Graph SVG using the GitHub GraphQL API."""

from __future__ import annotations

import datetime as dt
import html
import json
import math
import os
import subprocess
import urllib.request
from pathlib import Path

MONTHS_PT_EN = [
    "",
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
]


def get_token() -> str:
    token = os.environ.get("GH_PAT") or os.environ.get("GITHUB_TOKEN") or ""
    if token.strip():
        return token.strip()
    try:
        res = subprocess.run(
            ["gh", "auth", "token"],
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        )
        return res.stdout.strip()
    except Exception:
        return ""


def fetch_contributions(username: str, token: str) -> tuple[int, list[dict]]:
    if not token:
        raise RuntimeError("Missing GITHUB_TOKEN / GH_PAT to query GitHub GraphQL API.")

    query = """
    query($login: String!) {
      user(login: $login) {
        contributionsCollection {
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
      }
    }
    """
    payload = json.dumps({"query": query, "variables": {"login": username}}).encode("utf-8")
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=payload,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": f"{username}-activity-graph-generator",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    if "errors" in data:
        raise RuntimeError(f"GraphQL error: {data['errors']}")

    calendar = data["data"]["user"]["contributionsCollection"]["contributionCalendar"]
    total_year = int(calendar["totalContributions"])
    days: list[dict] = []
    for week in calendar["weeks"]:
        for day in week["contributionDays"]:
            days.append(
                {
                    "date": day["date"],
                    "count": int(day["contributionCount"]),
                }
            )
    days.sort(key=lambda d: d["date"])
    return total_year, days


def monotone_cubic_path(points: list[tuple[float, float]]) -> str:
    """Build a smooth SVG cubic Bezier path with Fritsch-Carlson monotone tangents (no negative overshoot)."""
    n = len(points)
    if n == 0:
        return ""
    if n == 1:
        return f"M {points[0][0]:.2f},{points[0][1]:.2f}"

    xs = [p[0] for p in points]
    ys = [p[1] for p in points]

    dxs = [xs[i + 1] - xs[i] for i in range(n - 1)]
    dys = [ys[i + 1] - ys[i] for i in range(n - 1)]
    slopes = [dys[i] / dxs[i] if dxs[i] != 0 else 0.0 for i in range(n - 1)]

    tangents = [0.0] * n
    tangents[0] = slopes[0]
    tangents[-1] = slopes[-1]
    for i in range(1, n - 1):
        if slopes[i - 1] * slopes[i] <= 0:
            tangents[i] = 0.0
        else:
            tangents[i] = (slopes[i - 1] + slopes[i]) / 2.0

    for i in range(n - 1):
        if slopes[i] == 0.0:
            tangents[i] = 0.0
            tangents[i + 1] = 0.0
        else:
            alpha = tangents[i] / slopes[i]
            beta = tangents[i + 1] / slopes[i]
            hypot = math.hypot(alpha, beta)
            if hypot > 3.0:
                tau = 3.0 / hypot
                tangents[i] = tau * alpha * slopes[i]
                tangents[i + 1] = tau * beta * slopes[i]

    cmds = [f"M {xs[0]:.2f},{ys[0]:.2f}"]
    for i in range(n - 1):
        dx = dxs[i] / 3.0
        c1x = xs[i] + dx
        c1y = ys[i] + tangents[i] * dx
        c2x = xs[i + 1] - dx
        c2y = ys[i + 1] - tangents[i + 1] * dx
        cmds.append(
            f"C {c1x:.2f},{c1y:.2f} {c2x:.2f},{c2y:.2f} {xs[i + 1]:.2f},{ys[i + 1]:.2f}"
        )
    return " ".join(cmds)


def nice_y_axis(max_val: int) -> tuple[int, int]:
    """Return (y_max, step) with clean integer ticks and headroom above peak labels."""
    target = max_val + 1
    if target <= 4:
        return 4, 1
    if target <= 8:
        return math.ceil(target / 2) * 2, 2
    if target <= 15:
        return math.ceil(target / 3) * 3, 3
    if target <= 25:
        return math.ceil(target / 5) * 5, 5
    step = math.ceil(target / 5 / 5) * 5
    return math.ceil(target / step) * step, step


def format_short_date(iso_date: str) -> str:
    y, m, d = (int(part) for part in iso_date.split("-"))
    return f"{MONTHS_PT_EN[m]} {d:02d}"


def render_svg(username: str, total_year: int, recent_days: list[dict]) -> str:
    width = 1200
    height = 370
    pad_left = 74
    pad_right = 46
    pad_top = 92
    pad_bottom = 58
    plot_w = width - pad_left - pad_right
    plot_h = height - pad_top - pad_bottom

    counts = [d["count"] for d in recent_days]
    total_recent = sum(counts)
    max_count = max(counts) if counts else 0
    y_max, y_step = nice_y_axis(max_count)

    n = len(recent_days)
    points: list[tuple[float, float]] = []
    for idx, day in enumerate(recent_days):
        x = pad_left + (idx / max(n - 1, 1)) * plot_w
        y = pad_top + plot_h - (day["count"] / y_max) * plot_h
        points.append((x, y))

    line_path = monotone_cubic_path(points)
    baseline_y = pad_top + plot_h
    area_path = (
        f"{line_path} L {points[-1][0]:.2f},{baseline_y:.2f} "
        f"L {points[0][0]:.2f},{baseline_y:.2f} Z"
    )

    # Horizontal grid lines & Y labels
    y_grid_elems: list[str] = []
    tick = 0
    while tick <= y_max:
        y = pad_top + plot_h - (tick / y_max) * plot_h
        opacity = "0.22" if tick == 0 else "0.10"
        dash = "" if tick == 0 else ' stroke-dasharray="4 6"'
        y_grid_elems.append(
            f'    <line x1="{pad_left}" y1="{y:.2f}" x2="{width - pad_right}" y2="{y:.2f}" '
            f'stroke="#38BDF8" stroke-opacity="{opacity}" stroke-width="1"{dash}/>'
        )
        y_grid_elems.append(
            f'    <text x="{pad_left - 14}" y="{y + 4:.2f}" text-anchor="end" '
            f'fill="#94A3B8" font-size="12" font-weight="500">{tick}</text>'
        )
        tick += y_step

    # Vertical subtle guide lines & X labels (every 3 days + always include last day)
    x_label_indices = list(range(0, n, 3))
    if (n - 1) not in x_label_indices:
        if x_label_indices and (n - 1 - x_label_indices[-1]) < 2:
            x_label_indices[-1] = n - 1
        else:
            x_label_indices.append(n - 1)

    x_axis_elems: list[str] = []
    for idx in x_label_indices:
        x, _ = points[idx]
        label = format_short_date(recent_days[idx]["date"])
        x_axis_elems.append(
            f'    <line x1="{x:.2f}" y1="{pad_top}" x2="{x:.2f}" y2="{baseline_y:.2f}" '
            f'stroke="#38BDF8" stroke-opacity="0.05" stroke-width="1"/>'
        )
        x_axis_elems.append(
            f'    <text x="{x:.2f}" y="{baseline_y + 26:.2f}" text-anchor="middle" '
            f'fill="#94A3B8" font-size="12" font-weight="500">{html.escape(label)}</text>'
        )

    # Data points and non-zero badges
    point_elems: list[str] = []
    for idx, ((x, y), day) in enumerate(zip(points, recent_days)):
        cnt = day["count"]
        title_txt = f"{day['date']}: {cnt} contribution{'s' if cnt != 1 else ''}"
        if cnt > 0:
            point_elems.append(
                f'    <g>'
                f'<title>{html.escape(title_txt)}</title>'
                f'<circle cx="{x:.2f}" cy="{y:.2f}" r="6.5" fill="#38BDF8" fill-opacity="0.22"/>'
                f'<circle cx="{x:.2f}" cy="{y:.2f}" r="4" fill="#FFFFFF" stroke="#38BDF8" stroke-width="2"/>'
                f'<text x="{x:.2f}" y="{y - 11:.2f}" text-anchor="middle" fill="#BAE6FD" font-size="11" font-weight="600">{cnt}</text>'
                f"</g>"
            )
        else:
            point_elems.append(
                f'    <g>'
                f'<title>{html.escape(title_txt)}</title>'
                f'<circle cx="{x:.2f}" cy="{y:.2f}" r="2.8" fill="#1E293B" stroke="#38BDF8" stroke-opacity="0.65" stroke-width="1.5"/>'
                f"</g>"
            )

    date_range_str = f"{format_short_date(recent_days[0]['date'])} – {format_short_date(recent_days[-1]['date'])}"

    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}" role="img" aria-label="GitHub Activity Graph for {html.escape(username)}">
  <defs>
    <linearGradient id="cardBg" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#0B1120"/>
      <stop offset="65%" stop-color="#0F172A"/>
      <stop offset="100%" stop-color="#172554" stop-opacity="0.65"/>
    </linearGradient>
    <linearGradient id="areaGrad" x1="0%" y1="0%" x2="0%" y2="100%">
      <stop offset="0%" stop-color="#38BDF8" stop-opacity="0.42"/>
      <stop offset="55%" stop-color="#2563EB" stop-opacity="0.18"/>
      <stop offset="100%" stop-color="#0B1120" stop-opacity="0.0"/>
    </linearGradient>
    <linearGradient id="lineGrad" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="#2563EB"/>
      <stop offset="50%" stop-color="#38BDF8"/>
      <stop offset="100%" stop-color="#60A5FA"/>
    </linearGradient>
    <filter id="glow" x="-10%" y="-20%" width="120%" height="140%">
      <feGaussianBlur stdDeviation="3" result="blur"/>
      <feMerge>
        <feMergeNode in="blur"/>
        <feMergeNode in="SourceGraphic"/>
      </feMerge>
    </filter>
  </defs>

  <g font-family="'Segoe UI', system-ui, -apple-system, sans-serif">
    <!-- Card background -->
    <rect x="0.5" y="0.5" width="{width - 1}" height="{height - 1}" rx="16" fill="url(#cardBg)" stroke="#1E293B" stroke-width="1"/>

    <!-- Header -->
    <text x="{pad_left}" y="40" fill="#F8FAFC" font-size="20" font-weight="700" letter-spacing="0.2">
      Contribution Activity Graph
    </text>
    <text x="{pad_left}" y="62" fill="#94A3B8" font-size="13" font-weight="400">
      @{html.escape(username)}  •  Last {n} days ({html.escape(date_range_str)})
    </text>

    <!-- Summary Badges -->
    <g transform="translate({width - pad_right - 330}, 22)">
      <rect x="0" y="0" width="156" height="42" rx="10" fill="#0F172A" stroke="#1E293B" stroke-width="1"/>
      <text x="78" y="17" text-anchor="middle" fill="#94A3B8" font-size="11" font-weight="500">LAST {n} DAYS</text>
      <text x="78" y="34" text-anchor="middle" fill="#38BDF8" font-size="15" font-weight="700">{total_recent} contributions</text>

      <rect x="168" y="0" width="162" height="42" rx="10" fill="#0F172A" stroke="#1E293B" stroke-width="1"/>
      <text x="249" y="17" text-anchor="middle" fill="#94A3B8" font-size="11" font-weight="500">LAST YEAR</text>
      <text x="249" y="34" text-anchor="middle" fill="#BAE6FD" font-size="15" font-weight="700">{total_year} contributions</text>
    </g>

    <!-- Grid & Y-Axis -->
{chr(10).join(y_grid_elems)}

    <!-- X-Axis -->
{chr(10).join(x_axis_elems)}

    <!-- Area & Smooth Curve -->
    <path d="{area_path}" fill="url(#areaGrad)"/>
    <path d="{line_path}" fill="none" stroke="url(#lineGrad)" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" filter="url(#glow)"/>

    <!-- Data Points -->
{chr(10).join(point_elems)}
  </g>
</svg>
"""


def main() -> None:
    username = os.environ.get("GITHUB_USERNAME", "henriquegnat").strip() or "henriquegnat"
    days_window = int(os.environ.get("ACTIVITY_DAYS", "31"))
    repo_root = Path(__file__).resolve().parents[2]
    output_path = repo_root / "assets" / "activity-graph.svg"

    token = get_token()
    total_year, all_days = fetch_contributions(username, token)
    if not all_days:
        raise RuntimeError("No contribution days returned by GitHub API.")

    recent_days = all_days[-days_window:]
    svg_content = render_svg(username, total_year, recent_days)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(svg_content, encoding="utf-8", newline="\n")
    print(
        f"Generated {output_path} for @{username} "
        f"({sum(d['count'] for d in recent_days)} in last {len(recent_days)} days, {total_year} last year)."
    )


if __name__ == "__main__":
    main()

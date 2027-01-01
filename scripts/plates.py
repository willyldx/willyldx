"""Compose the three plates of the profile: name, year, craft.

One bundle of lines runs through all of them. It spells the name, loops into a
24 hour dial, becomes the baseline of the year and fans out into languages.
Each plate has a wide layout (dark and light files) and a compact one for
phones, which follows the reader's colour scheme from inside the SVG.
"""

from __future__ import annotations

import html
import json
import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from linework import Bundle, Vertex, centre_line, glyph, num, polyline, rail, rosette, shortened, smoothstep, wave_for
from telemetry import Month, Stats

ROLE = "Senior Product Engineer & Systems Builder"
FOCUS = (
    "Payment ledgers, AI agents and the sandboxes they run in,",
    "web and desktop apps, self-hosted Linux on ARM64.",
)
FOCUS_COMPACT = (
    "Payment ledgers, AI agents and the",
    "sandboxes they run in, web and desktop",
    "apps, self-hosted Linux on ARM64.",
)
TOOLS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Languages", ("Go", "TypeScript", "Python", "Rust", "Java", "Kotlin", "PLpgSQL", "Bash")),
    ("Interfaces", ("Next.js", "Svelte 5", "React", "Tailwind CSS", "Playwright", "Flutter", "Tauri")),
    ("Data and agents", ("PostgreSQL", "Redis", "Qdrant", "SQLite", "FastAPI", "LLM agents", "gVisor")),
    ("Infrastructure", ("Docker", "Linux, systemd", "Nginx", "GitHub Actions", "OCI ARM64", "Prometheus", "Git")),
)

ICONS: dict[str, dict] = json.loads(Path(__file__).with_name("icons.json").read_text(encoding="utf-8"))["icons"]

PALETTES = {
    "dark": {"paper": "#0d1117", "ink": "#f0f6fc", "soft": "#9da7b3", "tone": "#7d8fa1", "hot": "#ff6b3d"},
    "light": {"paper": "#ffffff", "ink": "#1f2328", "soft": "#57606a", "tone": "#75879a", "hot": "#cf3d1a"},
}
SANS = "-apple-system,BlinkMacSystemFont,'Segoe UI','Noto Sans',Helvetica,Arial,sans-serif"

LOOP_SECONDS = 14
HAND_SECONDS = 24
UPDATES_PER_SECOND = 30  # enough for slow lines, and half the repaint work of 60
HOT_RAIL = 4
WIDE, COMPACT = 880.0, 360.0
README_COLUMN = 846.0  # CSS width GitHub gives a profile README from 1280 px up
RAILS = {WIDE: Bundle(6, 5.0, 2.6), COMPACT: Bundle(6, 3.4, 1.8)}

# Advance widths in 1/1000 em, rounded up from common system sans faces.
_NARROW, _WIDE_CHARS = frozenset("iljtfrI.,:;'!|()[] "), frozenset("mwMWG@%&OQ")


def text_width(text: str, size: float, bold: bool = False) -> float:
    """Upper estimate of a rendered width, used for placement and bounds checks."""
    units = 0
    for char in text:
        if char in _NARROW:
            units += 360
        elif char in _WIDE_CHARS:
            units += 920
        elif char.isupper():
            units += 700
        else:
            units += 590
    return units / 1000 * size * (1.15 if bold else 1.0)


@dataclass(frozen=True)
class Box:
    label: str
    left: float
    top: float
    right: float
    bottom: float

    def overlaps(self, other: Box) -> bool:
        return (
            self.left < other.right and other.left < self.right and self.top < other.bottom and other.top < self.bottom
        )


@dataclass
class Plate:
    """An SVG under construction.

    Text runs record the box they occupy in `boxes`, and drawn parts that text
    must stay clear of are listed in `solids`, so layouts can be tested.
    """

    name: str
    title: str
    summary: str
    width: float
    height: float = 0.0
    defs: list[str] = field(default_factory=list)
    body: list[str] = field(default_factory=list)
    boxes: list[Box] = field(default_factory=list)
    solids: list[Box] = field(default_factory=list)

    def add(self, markup: str) -> None:
        self.body.append(markup)

    def text(
        self, x: float, y: float, content: str, size: float, ink: str = "ink", bold: bool = False, anchor: str = "start"
    ) -> Box:
        w = text_width(content, size, bold)
        left = {"start": x, "middle": x - w / 2, "end": x - w}[anchor]
        box = Box(content, left, y - size * 0.8, left + w, y + size * 0.24)
        self.boxes.append(box)
        classes = f"{ink}{' b' if bold else ''}"
        place = "" if anchor == "start" else f' text-anchor="{anchor}"'
        self.add(
            f'<text x="{num(x)}" y="{num(y)}" font-size="{num(size)}" class="{classes}"{place}>'
            f"{html.escape(content)}</text>"
        )
        return box

    def lines(self, paths: Sequence[str], css: str, weight: float) -> None:
        if any(paths):
            self.add(f'<path class="{css}" stroke-width="{num(weight)}" d="{"".join(paths)}"/>')

    def strokes(self, strokes: Sequence[Sequence[Vertex]], bundle: Bundle, hot: int | None = None) -> None:
        """Paint centre lines as rails; each stroke first clears the paper below it.

        The cleared area stops 1px short of the rails, or its soft edge would
        show as a hairline where a stroke continues another one.
        """
        gap = bundle.pitch - bundle.weight
        for stroke in strokes:
            self.lines([centre_line(shortened(stroke, 1.0))], "s-paper", bundle.width + 2 * gap)
            cold = [rail(stroke, o) for i, o in enumerate(bundle.offsets) if i != hot]
            self.lines(cold, "s-ink", bundle.weight)
            if hot is not None:
                self.lines([rail(stroke, bundle.offsets[hot])], "s-hot", bundle.weight)

    @property
    def outer_height(self) -> float:
        """Height of the file.

        Stacked images show a faint line between them when a zoom level puts
        their edge inside a device pixel. Wide plates are therefore a multiple
        of 4 CSS px tall at the README width, which is whole at 125, 150, 175%.
        """
        if self.width != WIDE:
            return math.ceil(self.height)
        scale = README_COLUMN / WIDE
        return math.ceil(self.height * scale / 4) * 4 / scale

    def render(self, theme: str) -> str:
        """Serialise for `dark`, `light` or `auto` (follows the reader's scheme)."""

        def variables(palette: dict[str, str]) -> str:
            return ";".join(f"--{key}:{value}" for key, value in palette.items())

        base = PALETTES["light" if theme == "auto" else theme]
        css = [f"svg{{{variables(base)}}}"]
        if theme == "auto":
            css.append(f"@media (prefers-color-scheme:dark){{svg{{{variables(PALETTES['dark'])}}}}}")
        css.append(
            f"text{{font-family:{SANS};font-variant-numeric:tabular-nums}}.b{{font-weight:600}}path{{fill:none}}.mark{{fill:var(--soft)}}"
        )
        css += [f".{key}{{fill:var(--{key})}}.s-{key}{{stroke:var(--{key})}}" for key in base]
        css.append(
            f".run{{animation:run {LOOP_SECONDS}s steps({LOOP_SECONDS * UPDATES_PER_SECOND}) infinite}}"
            "@keyframes run{from{stroke-dashoffset:var(--from)}to{stroke-dashoffset:var(--to)}}"
            f".hand{{animation:turn {HAND_SECONDS}s steps({HAND_SECONDS * UPDATES_PER_SECOND}) infinite}}"
            "@keyframes turn{to{transform:rotate(360deg)}}"
            "@media (prefers-reduced-motion:reduce){.run,.sweep{display:none}.hand{animation:none}}"
        )
        w, h = num(self.width), num(self.outer_height)
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" '
            f'overflow="visible" role="img" aria-labelledby="t d"><title id="t">{html.escape(self.title)}</title>'
            f'<desc id="d">{html.escape(self.summary)}</desc><style>{"".join(css)}</style>'
            f"{'<defs>' + ''.join(self.defs) + '</defs>' if self.defs else ''}"
            f'<rect class="paper" x="-2" y="-2" width="{num(self.width + 4)}" height="{num(self.outer_height + 4)}"/>'
            f"{''.join(self.body)}</svg>\n"
        )


def traffic(plate: Plate, paths: Sequence[str], length: float, before: float, total: float, weight: float) -> None:
    """Short hot dashes that travel along `paths`, one per path, staggered.

    `before` is the distance already covered on earlier paths of the same route
    and `total` the length of the whole route, so a dash can leave one path and
    enter the next without a jump.
    """
    dash = 46.0
    for i, path in enumerate(paths):
        start = -i * LOOP_SECONDS / len(paths)
        plate.add(
            f'<path class="run s-hot" stroke-width="{num(weight)}" pathLength="{num(length)}" '
            f'stroke-dasharray="{num(dash)} {num(total * 2)}" '
            f'style="--from:{num(before + dash)}px;--to:{num(before - total)}px;animation-delay:{num(start)}s" d="{path}"/>'
        )


def spelled(value: int) -> str:
    return f"{value:,}"


def plural(value: int, one: str, many: str) -> str:
    return f"{spelled(value)} {one if value == 1 else many}"


# --- Plate 1: name ---------------------------------------------------------


def name_plate(stats: Stats, width: float) -> Plate:
    wide = width == WIDE
    bundle = RAILS[width]
    half = bundle.width / 2
    plate = Plate(
        "name",
        "WLY, Senior Product Engineer and Systems Builder",
        "The letters W L Y drawn with six parallel lines. The foot of the L runs on and loops into a 24 hour dial.",
        width,
    )
    if wide:
        top, base, arm, l_x, y_x, y_w = 20.0, 262.0, 84.0, 232.0, 282.0, 92.0
        ring, cx, turn, rail_x, plate.height = 121.0, 690.0, 34.0, 862.0, 402.0
    else:
        top, base, arm, l_x, y_x, y_w = 10.0, 136.0, 40.0, 116.0, 142.0, 42.0
        ring, cx, turn, rail_x, plate.height = 57.0, 276.0, 22.0, 348.0, 318.0

    # W, with the second cup tucked behind the first.
    plate.strokes(glyph("W", half, top, arm * 2, base - top, arm / 2), bundle, HOT_RAIL)

    # L: stem, foot, one full turn of the dial, then out to the right and down.
    cy = base - ring
    lead = [(l_x, top), (l_x, base, turn + half), (cx, base)]
    leave = [(cx, base), (rail_x, base, turn), (rail_x, base + 400)]
    rising, falling = [], []
    for o in bundle.offsets:
        r = ring + o
        rising.append(f"{rail(lead, o)}A{num(r)} {num(r)} 0 0 0 {num(cx)} {num(cy - r)}")
        # Start a hair before the top so the two halves of the ring overlap.
        arc = f"M{num(cx + 1)} {num(cy - r)}H{num(cx)}A{num(r)} {num(r)} 0 0 0 {num(cx)} {num(base + o)}"
        falling.append(f"{arc}L{rail(leave, o).split('L', 1)[1]}")
    clear = bundle.width + 2 * (bundle.pitch - bundle.weight)
    # Centre line lengths of both halves, so traffic crosses from one to the other.
    first = (base - top) + (cx - l_x) - (turn + half) * (2 - math.pi / 2) + math.pi * ring
    second = math.pi * ring + (rail_x - cx) + 400 - turn * (2 - math.pi / 2)
    visible = first + second - (base + 400 - plate.height)
    for paths, before, length in ((falling, first, second), (rising, 0.0, first)):
        if paths is rising:
            plate.lines(
                [f"{centre_line(lead)}A{num(ring)} {num(ring)} 0 0 0 {num(cx)} {num(cy - ring)}"], "s-paper", clear
            )
        plate.lines([p for i, p in enumerate(paths) if i != HOT_RAIL], "s-ink", bundle.weight)
        plate.lines([paths[HOT_RAIL]], "s-hot", bundle.weight)
        traffic(plate, [paths[0], paths[2], paths[5]], length, before, visible + 120, bundle.weight)

    plate.strokes(
        glyph("Y", y_x, top, y_w, base - half - (bundle.pitch - bundle.weight) * 1.6 - top, y_w / 2 - 2),
        bundle,
        HOT_RAIL,
    )

    plate.solids += [
        Box("letters", 0, top, y_x + y_w + half, base + half),
        Box("foot", l_x, base - half, rail_x, base + half),
        Box("right rail", rail_x - half, base, rail_x + half, plate.height),
    ]

    dial(plate, stats, cx, cy, ring - half)

    if wide:
        plate.text(0, 330, ROLE, 24, bold=True)
        for i, line in enumerate(FOCUS):
            plate.text(0, 358 + i * 22, line, 15, "soft")
        if stats.busiest_hour is not None:
            plate.text(cx, 316, f"Commits by hour, {stats.utc_offset}", 13, "soft", anchor="middle")
            plate.text(cx, 335, f"busiest at {stats.busiest_hour:02d}:00", 13, anchor="middle")
    else:
        plate.text(0, 186, "Senior Product Engineer", 20, bold=True)
        plate.text(0, 211, "& Systems Builder", 20, bold=True)
        for i, line in enumerate(FOCUS_COMPACT):
            plate.text(0, 238 + i * 19, line, 14, "soft")
        if stats.busiest_hour is not None:
            plate.text(
                0, 301, f"Dial: commits by hour, {stats.utc_offset}, busiest at {stats.busiest_hour:02d}:00", 12, "soft"
            )
    return plate


def dial(plate: Plate, stats: Stats, cx: float, cy: float, inside: float) -> None:
    """24 hour clock face: midnight on top, the outline shows commits per hour."""
    wide = plate.width == WIDE
    size = 12.0 if wide else 9.0
    reach = inside - (24 if wide else 7)
    floor = reach * 0.3
    plate.lines(rosette(cx, cy, floor, reach, stats.hours, 10 if wide else 7), "s-tone", 0.9 if wide else 0.6)
    if stats.busiest_hour is None:
        return
    if wide:
        for hour, dx, dy in ((0, 0, -1), (6, 1, 0), (12, 0, 1), (18, -1, 0)):
            r = inside - 13
            plate.text(cx + dx * r, cy + dy * r + size * 0.35, f"{hour:02d}", size, "soft", anchor="middle")
    angle = stats.busiest_hour / 24 * 360
    plate.add(
        f'<g transform="translate({num(cx)} {num(cy)}) rotate({num(angle)})"><path class="hand s-hot" '
        f'stroke-width="{2 if wide else 1.4}" d="M0 {num(-floor)}V{num(-reach)}"/></g>'
    )


# --- Plate 2: year ---------------------------------------------------------


def marks_per_stroke(peak: int, room: float, finest: float) -> int:
    """Contributions per mark: the smallest round step whose marks stay distinct."""
    for step in (1, 2, 5, 10, 20, 50, 100):
        if room / max(1.0, peak / step) >= finest:
            return step
    return 200


def day_strokes(days: Sequence[int], x0: float, pitch: float, base: float, step: int, size: float) -> str:
    """One vertical stroke per day, `size` px long for every mark."""
    return "".join(
        f"M{num(x0 + (i + 0.5) * pitch)} {num(base)}v{num(-math.ceil(count / step) * size)}"
        for i, count in enumerate(days)
        if count
    )


def comb(days: Sequence[int], x0: float, pitch: float, base: float, step: int, size: float) -> str:
    """Horizontal cuts that turn the strokes of the chart into separate marks.

    Cutting solid strokes looks the same as dashing them and costs a browser a
    fraction of the work on every animation frame. A cut spans neighbouring
    days only, because paper painted over bare paper leaves a faint tint.
    """
    marks = [math.ceil(count / step) for count in days]
    cuts: list[str] = []
    for level in range(1, max(marks, default=0) + 1):
        y = num(base - (level - 0.16) * size)
        reached = [i for i, m in enumerate(marks) if m >= level]
        start = previous = reached[0]
        for i in [*reached[1:], len(days) + 9]:
            if i - previous > 4:
                cuts.append(f"M{num(x0 + start * pitch)} {y}H{num(x0 + (previous + 1) * pitch)}")
                start = i
            previous = i
    return "".join(cuts)


def clear_height(
    days: Sequence[int], x0: float, pitch: float, left: float, right: float, size: float, step: int
) -> float:
    """Height of the tallest day drawn between two x positions."""
    low = max(0, int((left - x0) / pitch) - 1)
    high = max(low, int((right - x0) / pitch) + 2)
    return max((math.ceil(d / step) * size for d in days[low:high]), default=0.0)


def year_facts(stats: Stats) -> list[tuple[str, str]]:
    streak = f"{plural(stats.current_streak, 'day', 'days')} in a row"
    if not stats.current_streak:
        streak, streak_note = f"{plural(stats.longest_streak, 'day', 'days')} in a row", "longest run"
    elif stats.current_streak == stats.longest_streak:
        streak_note = "longest run, still going"
    else:
        streak_note = f"still going, longest is {stats.longest_streak}"
    # Without a private-aware token only public commits are counted: say so.
    commit = "commit" if stats.source == "viewer" else "public commit"
    return [
        (streak, streak_note),
        (plural(stats.active_days, "active day", "active days"), f"out of the last {len(stats.days)}"),
        (plural(stats.last_week, "contribution", "contributions"), f"this week, usually {spelled(stats.typical_week)}"),
        (
            plural(stats.commits, commit, f"{commit}s"),
            f"and {plural(stats.pull_requests, 'pull request', 'pull requests')}",
        ),
    ]


def number_width(value: str, w: float, bundle: Bundle) -> float:
    gap = bundle.pitch * 1.9
    return sum((0.0 if char in "1," else w) + bundle.width + gap for char in value) - gap


def rail_number(plate: Plate, value: str, x: float, y: float, w: float, h: float, r: float, bundle: Bundle) -> None:
    """Write a number with rails, its left edge at x."""
    half = bundle.width / 2
    cursor = x + half
    for char in value:
        cell = 0.0 if char in "1," else w
        plate.strokes(glyph(char, cursor, y + half, cell, h - 2 * half, r), bundle)
        cursor += cell + bundle.width + (bundle.pitch * 1.9)


def year_plate(stats: Stats, width: float) -> Plate:
    wide = width == WIDE
    bundle = RAILS[width]
    half = bundle.width / 2
    step_note = "one mark each"
    plate = Plate(
        "year",
        f"{spelled(stats.contributions)} contributions in the last 12 months",
        "; ".join(f"{a} {b}" for a, b in year_facts(stats))
        + ". By month: "
        + ", ".join(f"{m.label} {spelled(m.total)}" for m in stats.months)
        + ".",
        width,
    )
    left_rail, right_rail, turn = (18.0, 862.0, 34.0) if wide else (12.0, 348.0, 22.0)
    x0, x1 = left_rail + half + 20, right_rail - half - 12
    pitch = (x1 - x0) / len(stats.days)
    room, finest = (218.0, 0.9) if wide else (150.0, 0.6)
    peak = max(stats.days, default=0)
    step = marks_per_stroke(peak, room, finest)
    size = min(room / max(1, math.ceil(peak / step)), 6.0)
    if step > 1:
        step_note = f"{step} per mark"

    # Figures first: their size decides how far the chart can slide up beside them.
    facts = year_facts(stats)
    number, digits = (Bundle(4, 4.2, 2.4), (36.0, 88.0, 15.0)) if wide else (Bundle(4, 3.6, 2.0), (30.0, 72.0, 12.0))
    value = spelled(stats.contributions)
    strong_size, note_size, line = (15, 15, 24) if wide else (14, 13, 22)
    top = 14.0
    value_end = number_width(value, digits[0], number)
    caption = f"contributions in 12 months, {step_note}"
    facts_x = value_end + 30 if wide else 0.0
    facts_y = top + 15 if wide else top + digits[1] + 54
    notes_x = facts_x + max(text_width(strong, strong_size, True) for strong, _ in facts) + 12
    block_right = max(notes_x + max(text_width(note, note_size) for _, note in facts), text_width(caption, 15))
    block_bottom = max(top + digits[1] + 30, facts_y + line * (len(facts) - 1) + 6)

    under_block = clear_height(stats.days, x0, pitch, 0, block_right, size, step)
    chart_top = max(top, block_bottom + 14 - (room - under_block))
    axis = chart_top + room + 6
    base = axis + half + 6

    route = [(right_rail, -40), (right_rail, base, turn), (left_rail, base, turn), (left_rail, base + 400)]
    label_y = base + half + (21 if wide else 18)
    plate.height = label_y + (30 if wide else 16)
    paths = [rail(route, o) for o in bundle.offsets]
    plate.lines([p for i, p in enumerate(paths) if i != HOT_RAIL], "s-ink", bundle.weight)
    plate.lines([paths[HOT_RAIL]], "s-hot", bundle.weight)
    corner = turn * (2 - math.pi / 2)
    length = 40 + base + (right_rail - left_rail) + 400 - 2 * corner
    total = length - 400 + (plate.height - base) + 120
    traffic(plate, [paths[5], paths[2], paths[0]], length, 0, total, bundle.weight)

    weight = pitch * (0.66 if wide else 0.9)
    split = stats.streak_start
    plate.lines([day_strokes(stats.days[:split], x0, pitch, axis, step, size)], "s-tone", weight)
    plate.lines([day_strokes(stats.days[split:], x0 + split * pitch, pitch, axis, step, size)], "s-hot", weight)
    everything = day_strokes(stats.days, x0, pitch, axis, step, size)
    sweep(plate, everything, weight, x0, x1, total, 40 + base - corner + right_rail)
    if size * 0.32 >= 0.25:
        plate.lines([comb(stats.days, x0, pitch, axis, step, size)], "s-paper", size * 0.32)
    month_labels(plate, stats.months, x0, pitch, label_y, wide)

    rail_number(plate, value, 0, top, *digits, number)
    plate.boxes.append(Box("number", 0, top, value_end, top + digits[1] + 6))
    plate.text(0, top + digits[1] + 24, caption, 15 if wide else 14, "soft")
    for i, (strong, note) in enumerate(facts):
        y = facts_y + i * line
        plate.text(facts_x, y, strong, strong_size, "hot" if i == 0 and stats.current_streak else "ink", bold=True)
        plate.text(notes_x, y, note, note_size, "soft")
    plate.solids += [
        Box("right rail", right_rail - half, 0, right_rail + half, base),
        Box("baseline", left_rail, base - half, right_rail, base + half),
        Box("left rail", left_rail - half, base, left_rail + half, plate.height),
    ] + [
        Box("day", x0 + i * pitch, axis - math.ceil(count / step) * size, x0 + (i + 1) * pitch, axis)
        for i, count in enumerate(stats.days)
        if count
    ]
    return plate


def sweep(plate: Plate, days: str, weight: float, x0: float, x1: float, total: float, origin: float) -> None:
    """Light the days right above the first dash while it travels the baseline.

    The dash reaches the horizontal position x after `origin - x` px of a route
    of `total` px, which gives the key times of the moving gradient.
    """
    reach = 26.0

    def moment(x: float) -> float:
        return (origin - x) / total

    start, stop = moment(x1), moment(x0)
    times = f"0;{start:.4f};{stop:.4f};1"
    stops = [x1 + 40, x1 + 40, x0 - 40, x0 - 40]
    low = ";".join(num(s - reach) for s in stops)
    high = ";".join(num(s + reach) for s in stops)
    timing = f'dur="{LOOP_SECONDS}s" repeatCount="indefinite" keyTimes="{times}"'
    plate.defs.append(
        f'<linearGradient id="g" gradientUnits="userSpaceOnUse" y1="0" y2="0" x1="{num(x1 + 40 - reach)}" x2="{num(x1 + 40 + reach)}">'
        '<stop offset="0" style="stop-color:var(--ink);stop-opacity:0"/><stop offset=".5" style="stop-color:var(--ink)"/>'
        '<stop offset="1" style="stop-color:var(--ink);stop-opacity:0"/>'
        f'<animate attributeName="x1" values="{low}" {timing}/><animate attributeName="x2" values="{high}" {timing}/>'
        "</linearGradient>"
    )
    plate.add(f'<path class="sweep" stroke="url(#g)" stroke-width="{num(weight)}" d="{days}"/>')


def month_labels(plate: Plate, months: Sequence[Month], x0: float, pitch: float, y: float, wide: bool) -> None:
    """Name and total under each month that is wide enough to carry them."""
    for month in months:
        x = x0 + month.start * pitch
        if wide:
            if month.length * pitch >= text_width(month.label, 13) + 6:
                plate.text(x, y, month.label, 13, "soft")
                plate.text(x, y + 17, spelled(month.total), 13)
        elif month.length * pitch >= text_width(month.label[0], 12) + 2:
            plate.text(x, y, month.label[0], 12, "soft")


# --- Plate 3: craft --------------------------------------------------------


def spread_labels(
    wanted: Sequence[float], widths: Sequence[float], left: float, right: float, gap: float
) -> list[float]:
    """Keep labels near their wanted x, in order, without overlap, inside [left, right]."""
    placed: list[float] = []
    cursor = left
    for x, w in zip(wanted, widths):
        cursor = max(cursor, x)
        placed.append(cursor)
        cursor += w + gap
    limit = right
    for i in range(len(placed) - 1, -1, -1):
        placed[i] = min(placed[i], limit - widths[i])
        limit = placed[i] - gap
    return placed


def tool(plate: Plate, x: float, y: float, name: str, size: float) -> None:
    """One entry of the tool index: a monochrome mark and the name."""
    icon = ICONS[name]
    side = size - 1
    plate.add(
        f'<path class="mark" transform="translate({num(x)} {num(y - size * 0.82)}) scale({side / icon["box"]:.4f})" '
        f'd="{icon["path"]}"/>'
    )
    plate.text(x + size * 1.55, y, name, size)


def craft_plate(stats: Stats, width: float) -> Plate:
    wide = width == WIDE
    bundle = RAILS[width]
    plate = Plate(
        "craft",
        "Languages and tools",
        (
            "Share of source bytes: " + ", ".join(f"{l.name} {l.share:g}%" for l in stats.languages) + ". "
            if stats.languages
            else ""
        )
        + " ".join(f"{group}: {', '.join(names)}." for group, names in TOOLS),
        width,
    )
    rail_x, turn = (18.0, 34.0) if wide else (12.0, 22.0)
    fan = 2.5 if wide else 2.3
    centre = 74.0 if wide else 50.0
    start = rail_x + turn
    region = start + (70 if wide else 34)
    lanes = [o * fan for o in bundle.offsets]

    edges = [region]
    for language in stats.languages:
        edges.append(edges[-1] + (width - region) * language.share / 100)
    scale = 1.0 if wide else 0.62

    paths = []
    for i, offset in enumerate(bundle.offsets):
        head = rail([(rail_x, -40), (rail_x, centre, turn), (start + 1, centre)], offset)
        points = [
            (x, offset + (lanes[i] - offset) * smoothstep(start, region, x))
            for x in (start + 1 + (region - start - 1) * k / 12 for k in range(1, 13))
        ]
        for language, a, b in zip(stats.languages, edges, edges[1:]):
            wave = wave_for(language.name)
            samples = wave.samples(b - a, scale)
            settle = wave.settle(b - a, scale)
            for k in range(1, samples + 1):
                along = (b - a) * k / samples
                lift = wave.displace(along, b - a, lanes[i], i, scale) - lanes[i]
                lift *= smoothstep(0, settle, along) * (1 - smoothstep(b - a - settle, b - a, along))
                points.append((a + along, lanes[i] + lift))
        points.append((width + 2, lanes[i]))
        points = [(x, centre + y) for x, y in points]
        paths.append(head + polyline(points).replace("M", "L", 1))
    plate.lines([p for i, p in enumerate(paths) if i != HOT_RAIL], "s-ink", bundle.weight)
    plate.lines([paths[HOT_RAIL]], "s-hot", bundle.weight)
    length = 40 + centre + width
    traffic(plate, [paths[0], paths[2], paths[5]], length, 0, length + 60, bundle.weight)

    floor = centre + lanes[-1] + (14 if wide else 9)
    if wide:
        y = floor + 30
        widths = [max(text_width(l.name, 15, True), text_width(f"{l.share:.1f}%", 15)) for l in stats.languages]
        for language, x in zip(stats.languages, spread_labels(edges, widths, region, width, 10)):
            plate.text(x, y, language.name, 15, bold=True)
            plate.text(x, y + 20, f"{language.share:.1f}%", 15, "soft")
        y += 72
        column, gap = width / 4, 25
        for c, (group, names) in enumerate(TOOLS):
            plate.text(c * column, y, group, 15, "soft")
            for r, name in enumerate(names):
                tool(plate, c * column, y + 30 + r * gap, name, 17)
        bottom = y + 30 + 7 * gap
        plate.text(width, bottom, f"Drawn {stats.drawn_at}", 13, "soft", anchor="end")
        plate.height = bottom + 8
    else:
        y = floor + 24
        rows = math.ceil(len(stats.languages) / 2)
        for i, language in enumerate(stats.languages):
            x, row = (i // rows) * 184, y + (i % rows) * 21
            fit = min(1.0, 104 / text_width(language.name, 14, True))
            plate.text(x, row, language.name, 14 * fit, bold=True)
            plate.text(x + 150, row, f"{language.share:.1f}%", 14, "soft", anchor="end")
        y += rows * 21 + 22
        for c, (group, names) in enumerate(TOOLS):
            x, top = (c % 2) * 184, y + (c // 2) * 216
            plate.text(x, top, group, 13, "soft")
            for r, name in enumerate(names):
                tool(plate, x, top + 24 + r * 22, name, 15)
        plate.text(0, y + 2 * 216 - 12, f"Drawn {stats.drawn_at}", 12, "soft")
        plate.height = y + 2 * 216
    return plate


def compose(stats: Stats) -> dict[str, str]:
    """Return every SVG of the profile as {file name: markup}."""
    files: dict[str, str] = {}
    for make in (name_plate, year_plate, craft_plate):
        plate = make(stats, WIDE)
        for theme in ("dark", "light"):
            files[f"{plate.name}-{theme}.svg"] = plate.render(theme)
        files[f"{plate.name}-compact.svg"] = make(stats, COMPACT).render("auto")
    return files

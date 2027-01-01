"""Line geometry shared by every plate: parallel rails, rail lettering, waves.

The profile is drawn with one primitive, a bundle of evenly spaced lines that
follows a centre path. Corners are concentric arcs, so the spacing between
lines never changes. Coordinates use the SVG axis (y grows downwards).
"""

from __future__ import annotations

import math
import zlib
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

# A vertex is (x, y) for an end point or (x, y, radius) for a rounded corner.
Vertex = Sequence[float]


def num(value: float) -> str:
    """Format a coordinate with at most two decimals and no trailing zeros."""
    text = f"{value:.2f}".rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


@dataclass(frozen=True)
class Bundle:
    """A set of parallel lines: how many, how far apart, how thick."""

    count: int
    pitch: float
    weight: float

    @property
    def offsets(self) -> list[float]:
        middle = (self.count - 1) / 2
        return [(i - middle) * self.pitch for i in range(self.count)]

    @property
    def width(self) -> float:
        return (self.count - 1) * self.pitch + self.weight


def rail(vertices: Sequence[Vertex], offset: float) -> str:
    """Return the path data of one line running `offset` px to the right of travel."""
    if len(vertices) < 2:
        raise ValueError("a rail needs at least two vertices")

    def direction(a: Vertex, b: Vertex) -> tuple[float, float]:
        length = math.hypot(b[0] - a[0], b[1] - a[1])
        if length == 0:
            raise ValueError("consecutive vertices must differ")
        return (b[0] - a[0]) / length, (b[1] - a[1]) / length

    def shifted(x: float, y: float, d: tuple[float, float]) -> str:
        return f"{num(x - d[1] * offset)} {num(y + d[0] * offset)}"

    first = direction(vertices[0], vertices[1])
    parts = [f"M{shifted(vertices[0][0], vertices[0][1], first)}"]
    for previous, corner, following in zip(vertices, vertices[1:], vertices[2:]):
        d_in, d_out = direction(previous, corner), direction(corner, following)
        cross = d_in[0] * d_out[1] - d_in[1] * d_out[0]
        dot = d_in[0] * d_out[0] + d_in[1] * d_out[1]
        radius = corner[2]
        tangent = radius * math.tan(math.acos(max(-1.0, min(1.0, dot))) / 2)
        start = (corner[0] - d_in[0] * tangent, corner[1] - d_in[1] * tangent)
        end = (corner[0] + d_out[0] * tangent, corner[1] + d_out[1] * tangent)
        arc = radius - offset if cross > 0 else radius + offset
        if arc <= 0:
            raise ValueError("corner radius is smaller than the bundle half width")
        sweep = 1 if cross > 0 else 0
        parts.append(f"L{shifted(*start, d_in)}A{num(arc)} {num(arc)} 0 0 {sweep} {shifted(*end, d_out)}")
    last = direction(vertices[-2], vertices[-1])
    parts.append(f"L{shifted(vertices[-1][0], vertices[-1][1], last)}")
    return "".join(parts)


def centre_line(vertices: Sequence[Vertex]) -> str:
    return rail(vertices, 0.0)


def shortened(vertices: Sequence[Vertex], by: float) -> list[Vertex]:
    """The same centre line with `by` px taken off both ends."""

    def moved(end: Vertex, towards: Vertex) -> Vertex:
        length = math.hypot(towards[0] - end[0], towards[1] - end[1])
        return (end[0] + (towards[0] - end[0]) * by / length, end[1] + (towards[1] - end[1]) * by / length)

    return [moved(vertices[0], vertices[1]), *vertices[1:-1], moved(vertices[-1], vertices[-2])]


def glyph(char: str, x: float, y: float, w: float, h: float, r: float) -> list[list[Vertex]]:
    """Centre lines of one character, in painting order (later strokes sit on top).

    `x, y` is the top left of the centre line box, `w, h` its size and `r` the
    corner radius. Strokes that meet are ordered so the knockout of the later
    one trims the earlier one cleanly.
    """
    right, middle, bottom, half = x + w, y + h / 2, y + h, x + w / 2
    table: dict[str, list[list[Vertex]]] = {
        "0": [[(half, y), (right, y, r), (right, bottom, r), (x, bottom, r), (x, y, r), (half + 1, y)]],
        "1": [[(x, y), (x, bottom)]],
        "2": [[(x, y), (right, y, r), (right, middle, r), (x, middle, r), (x, bottom, r), (right, bottom)]],
        "3": [
            [(x + w * 0.2, middle), (right, middle)],
            [(x, y), (right, y, r), (right, bottom, r), (x, bottom)],
        ],
        "4": [[(x, y), (x, middle, r), (right, middle)], [(right, y), (right, bottom)]],
        "5": [[(right, y), (x, y, r), (x, middle, r), (right, middle, r), (right, bottom, r), (x, bottom)]],
        "6": [
            [(x, middle), (right, middle, r), (right, bottom, r), (half - 1, bottom)],
            [(right, y), (x, y, r), (x, bottom, r), (half, bottom)],
        ],
        "7": [[(x, y), (right, y, r), (right, bottom)]],
        # Two loops, the upper one tucked behind the lower: a bar inside one tall
        # loop reads as a zero.
        "8": [
            [(half, y), (right, y, r), (right, middle, r), (x, middle, r), (x, y, r), (half + 1, y)],
            [
                (half, bottom),
                (x, bottom, r),
                (x, middle, r),
                (right, middle, r),
                (right, bottom, r),
                (half - 1, bottom),
            ],
        ],
        "9": [
            [(right, middle), (x, middle, r), (x, y, r), (half + 1, y)],
            [(x, bottom), (right, bottom, r), (right, y, r), (half, y)],
        ],
        ",": [[(x, bottom - h * 0.06), (x, bottom + h * 0.16)]],
        "W": [
            [(half, y), (half, bottom, r), (right, bottom, r), (right, y)],
            [(x, y), (x, bottom, r), (half, bottom, r), (half, y)],
        ],
        "Y": [
            [(half, y + h * 0.5), (half, bottom)],
            [(x, y), (x, y + h * 0.5, r), (right, y + h * 0.5, r), (right, y)],
        ],
    }
    if char not in table:
        raise ValueError(f"no rail glyph for {char!r}")
    return table[char]


@dataclass(frozen=True)
class Wave:
    """An engraving pattern: how the lines move while they cross one language."""

    kind: str
    period: float = 40.0
    depth: float = 0.0

    def count(self, span: float, scale: float) -> int:
        """Whole waves in the span, which lets every pattern start and end at rest."""
        return max(1, round(span / (self.period * scale)))

    def samples(self, span: float, scale: float) -> int:
        """Points needed to draw the span; a multiple of 4 per wave keeps the crests."""
        return 1 if self.kind == "plain" else 24 * self.count(span, scale)

    def settle(self, span: float, scale: float) -> float:
        """Distance over which the pattern fades in and out at both ends."""
        return min(22.0, span / self.count(span, scale) / 2)

    def displace(self, along: float, span: float, spread: float, line: int, scale: float) -> float:
        """Distance from the centre of the band, `along` px into a stretch of `span` px."""
        angle = math.tau * self.count(span, scale) * along / span
        depth = self.depth * scale
        if self.kind == "braid":
            return spread + depth * math.sin(angle) * (1 if line % 2 else -1)
        if self.kind == "sway":
            return spread + depth * math.sin(angle)
        if self.kind == "roll":
            return spread + depth * math.sin(angle - line * math.pi / 3)
        if self.kind == "zigzag":
            return spread + depth * (2 / math.pi) * math.asin(math.sin(angle))
        if self.kind == "teeth":
            return spread + depth * math.tanh(4.5 * math.sin(angle))
        if self.kind == "beads":
            return spread * (1 - 0.3 * (1 - math.cos(angle)))
        if self.kind == "plain":
            return spread
        raise ValueError(f"unknown wave {self.kind!r}")


# Each language keeps its own pattern whatever its rank is.
WAVES: dict[str, Wave] = {
    "TypeScript": Wave("braid", 44, 9),
    "Python": Wave("sway", 56, 12),
    "Go": Wave("roll", 88, 9),
    "Java": Wave("sway", 14, 7),
    "JavaScript": Wave("zigzag", 19, 8),
    "Kotlin": Wave("braid", 24, 7),
    "Rust": Wave("teeth", 24, 5),
    "Shell": Wave("zigzag", 11, 4),
    "PLpgSQL": Wave("beads", 30),
    "Svelte": Wave("roll", 30, 6),
    "Dart": Wave("braid", 70, 11),
    "Other": Wave("plain"),
}
SPARE_WAVES = (Wave("sway", 30, 6), Wave("beads", 22), Wave("teeth", 40, 4), Wave("roll", 50, 8), Wave("zigzag", 30, 9))


def wave_for(language: str) -> Wave:
    if language in WAVES:
        return WAVES[language]
    return SPARE_WAVES[zlib.crc32(language.encode("utf-8")) % len(SPARE_WAVES)]


def smoothstep(edge0: float, edge1: float, x: float) -> float:
    if edge1 <= edge0:
        return 1.0 if x >= edge1 else 0.0
    t = max(0.0, min(1.0, (x - edge0) / (edge1 - edge0)))
    return t * t * (3 - 2 * t)


def polyline(points: Iterable[tuple[float, float]]) -> str:
    coords = [f"{num(x)} {num(y)}" for x, y in points]
    return "M" + "L".join(coords)


def rosette(cx: float, cy: float, floor: float, reach: float, values: Sequence[float], strands: int) -> list[str]:
    """Interlaced guilloche that plots `values` around a clock face.

    Zero sits on the circle of radius `floor` and the largest value touches
    `reach`. Value 0 points up and the order is clockwise. The strands weave
    between the zero circle and the outline, so the band carries the shape.
    """
    count, steps = len(values), 14
    peak = max(values, default=0)
    levels = [v / peak if peak else 0.7 for v in values]
    paths = []
    for strand in range(strands):
        shift = math.tau * strand / strands
        points = []
        for step in range(count * steps):
            position = step / steps
            left = int(position)
            blend = smoothstep(0, 1, position - left)
            level = levels[left] * (1 - blend) + levels[(left + 1) % count] * blend
            weave = 0.5 + 0.5 * math.cos(math.tau * position / 2 + shift)
            angle = math.tau * position / count - math.pi / 2
            radius = floor + (reach - floor) * level * weave
            points.append((cx + radius * math.cos(angle), cy + radius * math.sin(angle)))
        paths.append(polyline(points) + "Z")
    return paths

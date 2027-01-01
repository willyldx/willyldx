from __future__ import annotations

import re
import unittest
import xml.etree.ElementTree as ET

from support import NOW, ROOT, raw, year  # puts scripts/ on the import path

# isort: split
import plates
from linework import Bundle, glyph, rail, shortened, wave_for
from plates import COMPACT, ICONS, PALETTES, TOOLS, WIDE, compose, craft_plate, name_plate, year_plate
from telemetry import aggregate

SVG = "{http://www.w3.org/2000/svg}"
MAKERS = (name_plate, year_plate, craft_plate)


def stats_for(**changes):
    return aggregate(raw(**changes), "willyldx", 1, NOW)


def shapes() -> dict[str, object]:
    """Data the page must survive without anyone looking at it."""
    busy = year()
    cases = {
        "usual": stats_for(),
        "empty": stats_for(days=[0] * 370, languages={}, commit_dates=(), commits=0, pull_requests=0),
        "first day": stats_for(days=[0] * 369 + [1], languages={"Go": 5}, commits=1, pull_requests=1),
        "broken streak": stats_for(days=busy[:-3] + [0, 0, 0]),
        "flat": stats_for(days=[12] * 371),
        "huge": stats_for(days=[(i * 37) % 400 + 90 for i in range(370)], commits=98765, pull_requests=4321),
        "extreme day": stats_for(days=[3] * 200 + [2600] + [3] * 169),
        "no hours": stats_for(commit_dates=()),
        "public data": aggregate({**raw(commit_dates=(), commits=0), "source": "public"}, "willyldx", 1, NOW),
        "unknown languages": stats_for(
            languages={"Jupyter Notebook": 9, "Objective-C++": 8, "Common Lisp": 7, "WebAssembly": 1}
        ),
        "one tiny language": stats_for(languages={"Go": 99999, "Rust": 1}),
        "leading tail": stats_for(languages={f"Language{i}": 10 for i in range(20)}),
    }
    for shift in range(0, 370, 37):  # the peak travels across the whole year
        cases[f"peak moved {shift} days"] = stats_for(days=busy[shift:] + busy[:shift])
    return cases


class Layout(unittest.TestCase):
    def test_text_stays_inside_apart_and_clear_of_the_drawing(self) -> None:
        for case, stats in shapes().items():
            for make in MAKERS:
                for width in (WIDE, COMPACT):
                    plate = make(stats, width)
                    with self.subTest(case=case, plate=plate.name, width=width):
                        for i, box in enumerate(plate.boxes):
                            inside = box.left >= -0.01 and box.right <= width + 0.01
                            self.assertTrue(inside and box.top >= 0 and box.bottom <= plate.height, box)
                            for other in plate.boxes[i + 1 :]:
                                self.assertFalse(box.overlaps(other), (box, other))
                            for solid in plate.solids:
                                self.assertFalse(box.overlaps(solid), (box, solid))

    def test_days_stay_on_the_plate(self) -> None:
        for case, stats in shapes().items():
            for width in (WIDE, COMPACT):
                plate = year_plate(stats, width)
                tops = [s.top for s in plate.solids if s.label == "day"]
                self.assertGreaterEqual(min(tops, default=0), 0, case)

    def test_the_bundle_joins_from_plate_to_plate(self) -> None:
        for width in (WIDE, COMPACT):
            name, chart, craft = (make(stats_for(), width) for make in MAKERS)
            sides = [{s.label: (s.left, s.right) for s in p.solids} for p in (name, chart)]
            self.assertEqual(sides[0]["right rail"], sides[1]["right rail"])
            left = sides[1]["left rail"]
            bundle = plates.RAILS[width]
            starts = [float(x) for x in re.findall(r'd="M([\d.]+) -40', "".join(craft.body))]
            self.assertAlmostEqual(min(starts) - bundle.weight / 2, left[0], places=1)
            self.assertAlmostEqual(max(starts) + bundle.weight / 2, left[1], places=1)

    def test_public_data_is_labelled(self) -> None:
        self.assertEqual(plates.year_facts(shapes()["public data"])[3][0], "150 public commits")
        self.assertEqual(plates.year_facts(stats_for())[3][0], "420 commits")

    def test_wide_plates_end_on_whole_pixels_in_the_readme(self) -> None:
        for make in MAKERS:
            plate = make(stats_for(), WIDE)
            in_readme = plate.outer_height * plates.README_COLUMN / WIDE
            self.assertAlmostEqual(in_readme / 4, round(in_readme / 4), places=6)
            self.assertGreaterEqual(plate.outer_height, plate.height)

    def test_one_mark_per_contribution(self) -> None:
        stats = stats_for()
        size, step = 2.0, 1
        drawn = plates.day_strokes(stats.days, 0, 2, 300, step, size)
        self.assertEqual(round(sum(float(v) for v in re.findall(r"v-([\d.]+)", drawn)) / size), stats.contributions)
        self.assertTrue("one mark each" in year_plate(stats, WIDE).render("dark"))
        self.assertTrue("20 per mark" in year_plate(shapes()["extreme day"], WIDE).render("dark"))


class Markup(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.sets = {case: compose(stats) for case, stats in shapes().items()}

    def each(self):
        for case, files in self.sets.items():
            for name, text in files.items():
                with self.subTest(case=case, file=name):
                    yield name, text

    def test_files(self) -> None:
        expected = {f"{p}-{v}.svg" for p in ("name", "year", "craft") for v in ("dark", "light", "compact")}
        for files in self.sets.values():
            self.assertEqual(set(files), expected)

    def test_self_contained_and_safe(self) -> None:
        allowed = {
            "svg",
            "title",
            "desc",
            "style",
            "defs",
            "linearGradient",
            "stop",
            "animate",
            "rect",
            "path",
            "text",
            "g",
        }
        for _, text in self.each():
            root = ET.fromstring(text)
            self.assertLessEqual({e.tag.replace(SVG, "") for e in root.iter()}, allowed)
            rest = text.replace('xmlns="http://www.w3.org/2000/svg"', "")
            self.assertIsNone(
                re.search(r"https?:|//|@import|@font-face|href|javascript|data:|\son\w+=|<!", rest, re.IGNORECASE)
            )
            self.assertLessEqual(set(re.findall(r"url\(([^)]*)\)", text)), {"#g"})
            self.assertNotIn("\u2014", text)
            self.assertNotIn("nan", text.lower().replace("finance", ""))
            self.assertLess(len(text), 150_000)

    def test_content_is_visible_at_the_first_frame(self) -> None:
        for _, text in self.each():
            style = ET.fromstring(text).find(f"{SVG}style").text
            self.assertNotIn("opacity", style)
            self.assertIn(
                "@media (prefers-reduced-motion:reduce){.run,.sweep{display:none}.hand{animation:none}}", style
            )
            for element in ET.fromstring(text).iter(f"{SVG}text"):
                self.assertEqual(set(element.attrib) - {"x", "y", "font-size", "class", "text-anchor"}, set())
                self.assertFalse({"run", "sweep", "hand"} & set(element.get("class").split()))

    def test_themes(self) -> None:
        for name, text in self.each():
            if name.endswith("compact.svg"):
                self.assertIn(PALETTES["light"]["paper"], text)
                self.assertIn("@media (prefers-color-scheme:dark){svg{--paper:#0d1117", text)
            else:
                theme = "dark" if "dark" in name else "light"
                self.assertIn(f"svg{{--paper:{PALETTES[theme]['paper']}", text)
                self.assertNotIn("prefers-color-scheme", text)

    def test_text_contrast(self) -> None:
        def luminance(color: str) -> float:
            channels = [int(color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
            linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
            return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]

        for theme, palette in PALETTES.items():
            for ink, least in (("ink", 7), ("soft", 4.5), ("hot", 4.5), ("tone", 3)):
                a, b = sorted((luminance(palette[ink]), luminance(palette["paper"])), reverse=True)
                self.assertGreaterEqual((a + 0.05) / (b + 0.05), least, (theme, ink))


class Lines(unittest.TestCase):
    def test_rails_keep_their_distance_in_corners(self) -> None:
        corner = [(0, 0), (100, 0, 30), (100, 100)]
        self.assertEqual(rail(corner, 0), "M0 0L70 0A30 30 0 0 1 100 30L100 100")
        self.assertEqual(rail(corner, 10), "M0 10L70 10A20 20 0 0 1 90 30L90 100")
        self.assertEqual(rail(corner, -10), "M0 -10L70 -10A40 40 0 0 1 110 30L110 100")
        with self.assertRaises(ValueError):
            rail(corner, 30)

    def test_every_digit_can_be_drawn(self) -> None:
        for char in "0123456789,WY":
            for stroke in glyph(char, 0, 0, 36, 80, 15):
                for offset in Bundle(4, 4.2, 2.4).offsets:
                    self.assertTrue(rail(stroke, offset).startswith("M"))
        with self.assertRaises(ValueError):
            glyph("?", 0, 0, 36, 80, 15)

    def test_no_digit_contains_the_outline_of_another(self) -> None:
        # An 8 drawn as a zero with a bar inside was read as a zero.
        def outlines(char: str) -> list[frozenset]:
            return [frozenset(v[:2] for v in stroke if len(v) == 3) for stroke in glyph(char, 0, 0, 36, 80, 15)]

        zero = outlines("0")[0]
        for char in "123456789":
            self.assertNotIn(zero, outlines(char), char)

    def test_cleared_paper_stops_short_of_the_rails(self) -> None:
        self.assertEqual(shortened([(0, 0), (100, 0, 30), (100, 100)], 1), [(1, 0), (100, 0, 30), (100, 99)])

    def test_waves_start_and_end_at_rest(self) -> None:
        for language in ("TypeScript", "Python", "Java", "JavaScript", "Rust", "PLpgSQL", "Other", "Brainfuck"):
            wave = wave_for(language)
            if wave.kind != "roll":
                for along in (0, 120):
                    self.assertAlmostEqual(wave.displace(along, 120, 12.5, 1, 1.0), 12.5)


class Repository(unittest.TestCase):
    def read(self, path: str) -> str:
        return (ROOT / path).read_text(encoding="utf-8")

    def test_every_tool_has_a_licensed_icon(self) -> None:
        self.assertEqual(set(ICONS), {name for _, names in TOOLS for name in names})
        for icon in ICONS.values():
            self.assertRegex(icon["path"], r"^[MmLlHhVvCcSsQqTtAaZz\d.,\s+e-]+$")
            self.assertIn(icon["source"], ("simple-icons", "phosphor"))

    def test_readme_points_at_generated_files(self) -> None:
        readme = self.read("README.md")
        linked = set(re.findall(r"willyldx/willyldx/output/([\w-]+\.svg)", readme))
        self.assertEqual(linked, set(compose(stats_for())))
        for picture in re.findall(r"<picture>.*?</picture>", readme, re.DOTALL):
            # GitHub rewrites themed sources when a reader forces a theme and drops
            # their width condition, so the width rule must come first and unthemed.
            media = re.findall(r'<source media="([^"]+)"', picture)
            self.assertEqual(len(media), 3)
            self.assertNotIn("prefers-color-scheme", media[0])
            self.assertEqual(media[1:], ["(prefers-color-scheme: dark)", "(prefers-color-scheme: light)"])
            self.assertRegex(picture, r'<img [^>]*alt="[^"]{20,}"')

    def test_metrics_token_reaches_our_script_only(self) -> None:
        steps = self.read(".github/workflows/update-profile.yml").split("      - name: ")[1:]
        holders = [step for step in steps if "secrets.METRICS_TOKEN" in step]
        self.assertEqual(len(holders), 1)
        self.assertNotIn("uses:", holders[0])
        self.assertIn("run: python3 scripts/generate_profile.py", holders[0])
        for action in re.findall(r"uses: (\S+)", "".join(steps)):
            self.assertTrue(action.startswith("actions/"), action)

    def test_no_em_dashes(self) -> None:
        for path in [
            ROOT / "README.md",
            *ROOT.glob("scripts/*"),
            *ROOT.glob("tests/*.py"),
            *ROOT.glob(".github/**/*.yml"),
        ]:
            if path.is_file():
                self.assertNotIn("\u2014", path.read_text(encoding="utf-8"), path)


if __name__ == "__main__":
    unittest.main()

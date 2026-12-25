"""Original, generated-in-memory glyphs. No external font or drawing needed."""
import json
from math import cos, radians, sin, tan
from random import Random
from unittest import TestCase

import ezdxf
from ezdxf.enums import TextEntityAlignment as Align
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.boundsPen import BoundsPen
from fontTools.pens.pointInsidePen import PointInsidePen
from fontTools.pens.transformPen import TransformPen
from fontTools.pens.ttGlyphPen import TTGlyphPen

from saturncad.ink_bounds import inspect_ink


def fixture_face():
    """One cap = 1000. Test nonzero fill, negative bearing and off-curve controls."""
    def rect(x0, y0, x1, y1):
        return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]

    square = rect(0, 0, 1000, 1000)
    inside = rect(200, 200, 800, 800)
    outlines = {
        "A": [square], "x": [rect(0, 0, 900, 500)], "p": [rect(0, -200, 500, 600)],
        "I": [rect(400, 0, 600, 1000)], "g": [rect(-90, -400, 800, 600)],
        "O": [square, inside[::-1]], "B": [square, inside],
        "H": [rect(0, 0, 500, 1000), rect(500, 0, 1000, 1000)],
        "T": [[(0, 0), (1000, 0), (0, 1000)]],
        "工": [rect(0, 0, 1000, 140), rect(410, 140, 590, 960), rect(0, 960, 1000, 1100)],
        "Q": [], "Z": [], " ": [], "\u0301": [rect(0, 600, 300, 850)],
    }
    fb = FontBuilder(1000, isTTF=True)
    cmap = {ord(c): "u%04x" % ord(c) for c in outlines}
    fb.setupGlyphOrder([".notdef", *cmap.values()])
    fb.setupCharacterMap(cmap)
    glyphs = {".notdef": TTGlyphPen(None).glyph()}
    for char, contours in outlines.items():
        pen = TTGlyphPen(None)
        for points in contours:
            pen.moveTo(points[0])
            for point in points[1:]:
                pen.lineTo(point)
            pen.closePath()
        if char == "Q":
            pen.moveTo((0, 0))
            pen.qCurveTo((500, 2000), (1000, 0))
            pen.closePath()
        glyphs[cmap[ord(char)]] = pen.glyph()
    fb.setupGlyf(glyphs)
    fb.setupHorizontalMetrics({n: (500 if n == cmap[32] else 1000, getattr(g, "xMin", 0))
                               for n, g in glyphs.items()})
    fb.setupHorizontalHeader(ascent=1100, descent=-400)
    return fb.font


def drawing():
    doc = ezdxf.new("R2018")
    doc.styles.new("S", dxfattribs={"font": "Fixture.ttf"})
    return doc


def label(layout, text="A", pos=(0, 0), height=10., angle=0., **kw):
    return layout.add_text(text, dxfattribs={"style": "S", "insert": pos,
                           "height": height, "rotation": angle} | kw)


def multiline(layout, text, **kw):
    return layout.add_mtext(text, dxfattribs={"style": "S", "char_height": 10, "insert": (0, 0)} | kw)


def review(doc, font, **kw):
    return inspect_ink(doc, faces={"fixture.TTF": font}, **kw)


def turn(x, y, angle):
    c, s = cos(radians(angle)), sin(radians(angle))
    return x*c-y*s, y*c+x*s


class Ink(TestCase):
    def setUp(self):
        self.doc = drawing()
        self.m = self.doc.modelspace()
        self.font = fixture_face()

    def inspect(self, **kw):
        result = review(self.doc, self.font, **kw)
        json.dumps(result, allow_nan=False)
        self.assertFalse(result["unverified"], result["unverified"][:2])
        self.assertFalse(result["truncated"])
        return result

    def assert_box(self, observed, expected):
        self.assertEqual(len(observed), 4)
        for a, b in zip(observed, expected):
            self.assertAlmostEqual(a, b, places=8)

    def test_real_quadratic_extrema_and_bearing_after_transform(self):
        gs, cmap = self.font.getGlyphSet(), self.font.getBestCmap()
        expected = []
        for j, (char, angle, w, shear) in enumerate((
                ("Q", 0, 1, 0), ("Q", -29, 1.4, 13), ("Q", 61, .5, -19),
                ("g", 90, 1, 0), ("g", 148, 2, 18), ("工", 320, 1, 0))):
            pos = (j*100, 14)
            label(self.m, char, pos, 10, angle, width=w, oblique=shear)
            scale = .01
            transform = (*turn(w*scale, 0, angle), *turn(scale*tan(radians(shear)), scale, angle), *pos)
            pen = BoundsPen(gs)
            gs[cmap[ord(char)]].draw(TransformPen(pen, transform))
            expected.append(pen.bounds)
        result = self.inspect()
        self.assertEqual(len(result["entities"]), 6)
        self.assert_box(result["entities"][0]["outline_bounds"], (0, 14, 10, 24))
        for e, box in zip(result["entities"], expected):
            self.assert_box(e["outline_bounds"], box)

    def test_text_alignment_stretch_and_reflections(self):
        for j, (alignment, expected) in enumerate((
                (Align.MIDDLE_CENTER, (-5, -5, 5, 5)),
                (Align.MIDDLE, (-5, -2.5, 5, 7.5)),
                (Align.TOP_RIGHT, (-10, -10, 0, 0)),
                (Align.BOTTOM_LEFT, (0, 2, 10, 12)),
                (Align.FIT, (-10, 0, 0, 20)), (Align.ALIGNED, (-20, 0, 0, 20)))):
            with self.subTest(align=alignment.name):
                e = label(self.m)
                e.set_placement((0, 0), (0, 20), align=alignment)
                self.assert_box(self.inspect()["entities"][j]["outline_bounds"], expected)
        label(self.m, text_generation_flag=2)
        label(self.m, text_generation_flag=4)
        label(self.m, text_generation_flag=6, angle=90)
        result = self.inspect()["entities"]
        for e, expected in zip(result[-3:], [(-10, 0, 0, 10), (0, -10, 10, 0), (0, -10, 10, 0)]):
            self.assert_box(e["outline_bounds"], expected)

    def test_mtext_paragraphs_direction_precedence_and_alignment(self):
        multiline(self.m, r"A\PAA", width=100, rotation=15, text_direction=(0, 1, 0),
                  line_spacing_factor=1.2, attachment_point=2)
        multiline(self.m, "A", insert=(100, 0), attachment_point=5)
        multiline(self.m, "AA", insert=(200, 0), width=40, attachment_point=9)
        a, b, c = self.inspect()["entities"]
        self.assertEqual(a["lines"], 2)
        self.assert_box(a["outline_bounds"], (0, -10, 30, 10))
        self.assert_box(b["outline_bounds"], (95, -2.5, 105, 7.5))
        self.assert_box(c["outline_bounds"], (180, 2, 200, 12))

    def test_mtext_rotated_second_line_index(self):
        multiline(self.m, r"I\PA", rotation=33, line_spacing_factor=1.2)
        label(self.m, pos=turn(2, -28, 33), height=1, angle=33)
        pair, = self.inspect()["pairs"]
        self.assertEqual(pair["witness"]["indices"], [2, 0])

    def test_mtext_pair_with_different_attachment_and_rotation(self):
        multiline(self.m, "O", rotation=41, width=55, insert=turn(0, 10, 41))
        probe = multiline(self.m, "A", rotation=-12, char_height=1,
                          attachment_point=5, insert=turn(5, 5, 41))
        pair, = self.inspect()["pairs"]
        self.assertTrue(pair["glyph_bounds_overlap"])
        self.assertEqual(pair["ink_state"], "separate_ink")
        probe.dxf.insert = turn(1, 5, 41)
        pair, = self.inspect()["pairs"]
        self.assertEqual(pair["ink_state"], "overlap_witness")
        self.assertEqual(pair["witness"]["indices"], [0, 0])

    def test_cell_and_aggregate_and_glyph_bounds_are_distinct(self):
        multiline(self.m, "I", width=100, insert=(0, 10))
        label(self.m, pos=(60, 3), height=2)
        label(self.m, "A   A", (200, 0))
        label(self.m, pos=(216, 3), height=2)
        label(self.m, "T", (300, 0))
        label(self.m, pos=(308, 8), height=1)
        pairs = self.inspect()["pairs"]
        self.assertEqual(len(pairs), 3)
        for p, state, outline, glyph in zip(pairs,
                ("separate_bounds", "separate_glyph_bounds", "separate_ink"),
                (False, True, True), (False, False, True)):
            self.assertTrue(p["cell_overlap"])
            self.assertEqual(p["outline_bounds_overlap"], outline)
            self.assertEqual(p["glyph_bounds_overlap"], glyph)
            self.assertEqual(p["ink_state"], state)
            self.assertNotIn("witness", p)

    def test_counter_vs_nested_filled_contours_with_rotation(self):
        for i, char in enumerate("OB"):
            a, b = turn(4, 4, 39)
            label(self.m, char, (i*60, 0), angle=39)
            label(self.m, "A", (i*60+a, b), 2, 39)
        result = self.inspect()
        pairs = result["pairs"]
        self.assertEqual([p["ink_state"] for p in pairs], ["overlap_witness", "separate_ink"])
        self.assertTrue(all(p["glyph_bounds_overlap"] for p in pairs))
        self.assertEqual(result["counts"]["overlap_witnesses"], 1)

    def test_witness_outside_cell_and_signed_bearing(self):
        label(self.m, "g")
        label(self.m, pos=(-.8, -3.4), height=.6)
        pair, = self.inspect()["pairs"]
        self.assertFalse(pair["cell_overlap"])
        self.assertEqual(pair["ink_state"], "overlap_witness")

    def test_touch_and_sub_tolerance_never_confirmed(self):
        label(self.m)
        probe = label(self.m, pos=(10, 0))
        self.assertEqual(self.inspect()["pairs"][0]["ink_state"], "uncertain")
        probe.dxf.insert = (9.98, 0)
        self.assertEqual(self.inspect(tolerance=.02)["pairs"][0]["ink_state"], "uncertain")
        self.assertEqual(self.inspect(tolerance=.001)["pairs"][0]["ink_state"], "overlap_witness")

    def test_shared_edge_inside_one_glyph_does_not_hide_ink(self):
        label(self.m, "H")
        label(self.m)
        pair, = self.inspect()["pairs"]
        self.assertEqual(pair["ink_state"], "overlap_witness")
        self.assertGreater(abs(pair["witness"]["xy"][0]-5), pair["witness"]["clearance"])

    def test_parallel_long_lines_use_local_glyph_index(self):
        n = 768
        for delta in (0, 11.5):
            label(self.m, "工"*n, pos=turn(0, delta, 32), angle=32)
        r = self.inspect()
        pair, = r["pairs"]
        self.assertTrue(pair["cell_overlap"])
        self.assertTrue(pair["glyph_bounds_overlap"])
        self.assertEqual(pair["ink_state"], "separate_ink")
        self.assertGreaterEqual(r["counts"]["contour_checks"], n)
        self.assertLessEqual(r["counts"]["glyph_candidates"], 3*n)

    def test_long_rotated_label_checks_only_the_last_character(self):
        n = 2048
        label(self.m, "工"*n, angle=31)
        label(self.m, pos=turn(10*(n-1)+2, 10.2, 31), height=.4, angle=31)
        result = self.inspect()
        pair, = result["pairs"]
        self.assertEqual(pair["witness"]["indices"], [n-1, 0])
        self.assertFalse(pair["cell_overlap"])
        self.assertLessEqual(result["counts"]["glyph_candidates"], 2)
        self.assertLessEqual(result["counts"]["outline_loads"], 5)

    def test_reproducible_and_read_only_separate_layouts(self):
        label(self.m, "工Q")
        sheet = self.doc.layouts.new("Drawing")
        a = multiline(sheet, "QQ")
        b = label(sheet, "A", (0, -10))
        def snapshot():
            return [(e.dxfattribs(), e.dxf.text) for e in [*self.m, a, b]], (
                self.doc.styles.get("S").dxfattribs(), len(self.doc.entitydb))
        before = snapshot()
        self.assertEqual(self.inspect()["counts"]["texts"], 1)
        report = self.inspect(layout="Drawing")
        self.assertEqual(report, self.inspect(layout="Drawing"))
        self.assertEqual(report["counts"]["overlap_witnesses"], 1)
        self.assertEqual(snapshot(), before)
        self.assertFalse(report["drawing_accepted"])
        self.assertTrue(report["review_required"])
        self.assertFalse(report["automatic_substitution"])
        self.assertEqual(report["entities"][0]["font_source"], "caller_supplied")

    def test_rotated_witnesses_against_independent_nonzero_pen(self):
        gs, cmap = self.font.getGlyphSet(), self.font.getBestCmap()
        rng = Random(39074)
        stats = {"certificates": 0, "sampled": 0, "separate": 0}
        for i in range(72):
            d = drawing()
            placements = [(rng.choice("OQT"), 0, 0, 10, rng.uniform(-90, 90)),
                          (rng.choice("AQTO"), rng.uniform(-6, 6), rng.uniform(-6, 6),
                           rng.uniform(1, 12), rng.uniform(-160, 160))]
            for c, x, y, h, a in placements:
                label(d.modelspace(), c, (x, y), h, a)

            def shared(x, y):
                for c, ox, oy, h, a in placements:
                    u, v = turn(x-ox, y-oy, -a)
                    pen = PointInsidePen(gs, (u*1000/h, v*1000/h), evenOdd=False)
                    gs[cmap[ord(c)]].draw(pen)
                    if not pen.getResult():
                        return False
                return True

            result = review(d, self.font)
            self.assertEqual(result["counts"]["measured"], 2)
            pair = result["pairs"][0] if result["pairs"] else {}
            if "witness" in pair:
                stats["certificates"] += 1
                x, y = pair["witness"]["xy"]
                margin = pair["witness"]["clearance"] * .8
                for u in (-margin, 0, margin):
                    for v in (-margin, 0, margin):
                        self.assertTrue(shared(x+u, y+v), (i, pair))
            elif pair.get("ink_state") != "uncertain":
                stats["separate"] += 1
            # A sampled positive is evidence. Absence of a sample proves nothing.
            if any(shared(x+.37, y+.29) for x in range(-10, 11, 2) for y in range(-10, 11, 2)):
                self.assertIn(pair.get("ink_state"), ("overlap_witness", "uncertain"), (i, pair))
                stats["sampled"] += 1
        self.assertGreater(min(stats.values()), 10)
        print("deterministic differential", stats)

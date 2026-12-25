"""Replay only synthetic TEXT/MTEXT pairs with verified system TrueType faces."""
from math import cos, radians, sin, tan
from pathlib import Path
from random import Random
from unittest import SkipTest, TestCase

import ezdxf
from ezdxf.fonts import fonts
from ezdxf.fonts.ttfonts import TTFontRenderer
from ezdxf.math import Matrix44
from fontTools.pens.boundsPen import BoundsPen
from fontTools.pens.pointInsidePen import PointInsidePen
from fontTools.pens.recordingPen import RecordingPen
from fontTools.pens.basePen import decomposeQuadraticSegment
from fontTools.ttLib import TTFont

from saturncad import draft_layout, dxf


def system_face(name):
    manager = fonts.font_manager
    if not manager.has_font(name):
        raise SkipTest(f"Requires exact installed {name}")
    p = manager._font_cache[name].file_path
    if (p.parent != Path("C:/Windows/Fonts") or p.name.casefold() != name.casefold()
            or p.resolve() != p):
        raise SkipTest("This fixture requires an exact system face")
    return TTFont(p, lazy=True)


def font_metrics(font):
    gs, cmap = font.getGlyphSet(), font.getBestCmap()

    def bounds(c):
        pen = BoundsPen(gs)
        gs[cmap[ord(c)]].draw(pen)
        return pen.bounds

    baseline = bounds("x")[1]
    cap = bounds("A")[3] - baseline

    def inside(c, x, y, height):
        pen = PointInsidePen(gs, (x*cap/height, y*cap/height+baseline), evenOdd=False)
        gs[cmap[ord(c)]].draw(pen)
        return bool(pen.getResult())

    return cap, inside


def rotated(x, y, angle):
    c, s = cos(radians(angle)), sin(radians(angle))
    return c*x-s*y, s*x+c*y


def check_counter(font):
    """The entire probe box is in a hole, not just its center sample."""
    cap, inside = font_metrics(font)
    gs, cmap = font.getGlyphSet(), font.getBestCmap()
    pen = BoundsPen(gs)
    gs[cmap[ord("I")]].draw(pen)
    x0, y0, x1, y1 = pen.bounds
    pen = BoundsPen(gs)
    gs[cmap[ord("x")]].draw(pen)
    base = pen.bounds[1]
    # Both letters rotate together. Work in unrotated font coordinates of O.
    x0, x1 = (5*cap/10 + x/5 for x in (x0, x1))
    y0, y1 = (base + 4*cap/10 + (y-base)/5 for y in (y0, y1))
    assert not inside("O", (x0+x1)*5/cap, (y0+y1-2*base)*5/cap, 10)

    def outside(*points):
        x, y = zip(*points)
        # Each Bezier is contained in its control hull.
        assert min(x) > x1 or max(x) < x0 or min(y) > y1 or max(y) < y0

    recording = RecordingPen()
    gs[cmap[ord("O")]].draw(recording)
    for op, points in recording.value:
        if op == "moveTo":
            start = current = points[0]
        elif op == "qCurveTo":
            for control, end in decomposeQuadraticSegment(points):
                outside(current, control, end)
                current = end
        elif op in ("lineTo", "closePath"):
            end = start if op == "closePath" else points[0]
            outside(current, end)
            current = end
        else:
            raise AssertionError("Unexpected counter contour")


def pair(name, label, x, y, height, angle=0, mtext=False):
    doc = ezdxf.new("R2018")
    doc.styles.new("Exact", dxfattribs={"font": name})
    m = doc.modelspace()
    attrs = {"style": "Exact", "rotation": angle}
    if mtext:
        a = m.add_mtext(label, dxfattribs=attrs | {"char_height": 10, "width": 110,
                                                   "insert": rotated(0, 10, angle)})
    else:
        a = m.add_text(label, dxfattribs=attrs | {"height": 10})
    b = m.add_text("I", dxfattribs=attrs | {"height": height, "insert": rotated(x, y, angle)})
    if mtext:
        old = draft_layout.overlaps(draft_layout.bounds([a]), draft_layout.bounds([b]), .001)
    else:
        old = bool(dxf.text_collisions({"a": a, "b": b}, .001))
    return doc, old


def counterexamples():
    with system_face("arial.ttf") as font:
        _, inside = font_metrics(font)
        for label, x, y, h, angle, px, py in (
                ("g", 3., -3.8, .95, 23, 3.16625, -2.8975),
                ("Á", 5.25, 10.9, .9, -31, 5.4075, 11.575)):
            assert inside(label, px, py, 10) and inside("I", px-x, py-y, h)
            yield label, *pair("arial.ttf", label, x, y, h, angle), True
        check_counter(font)
        assert not any(inside("O", 5+i/20, 4+j/20, 10) for i in range(17) for j in range(41))
        yield "counter", *pair("arial.ttf", "O", 5, 4, 2, 37), False
        yield "MTEXT unused width", *pair("arial.ttf", "I", 40, 3, 2, 0, True), False
    with system_face("Deng.ttf") as font:
        cap, inside = font_metrics(font)
        advance = font["hmtx"][font.getBestCmap()[ord("工")]][0] * 10 / cap
        assert inside("字", 7, 10.7, 10) and inside("I", .18, .5, 1)
        yield "CJK tail", *pair("Deng.ttf", "工"*128 + "字", 128*advance+6.82, 10.2, 1, 27), True


class Baseline(TestCase):
    def test_observed_baseline_and_review_are_separate(self):
        from saturncad.ink_bounds import inspect_ink
        for name, doc, old, expected in counterexamples():
            with self.subTest(case=name):
                result = inspect_ink(doc)
                self.assertFalse(result["unverified"])
                self.assertEqual(result["counts"]["measured"], 2)
                self.assertFalse(result["truncated"])
                self.assertEqual(result["counts"]["overlap_witnesses"], int(expected))
                self.assertEqual(result["counts"]["uncertain_pairs"], 0)
                if expected:
                    hit, = result["pairs"]
                    # Deng's x baseline is nonzero. The normalized nominal
                    # cells actually overlap, unlike the legacy quadrilaterals.
                    self.assertEqual(hit["cell_overlap"], name == "CJK tail")
                    self.assertTrue(hit["glyph_bounds_overlap"])
                    self.check_witness(doc, hit["witness"])
                elif name == "counter":
                    self.assertEqual(result["pairs"][0]["ink_state"], "separate_ink")
                else:
                    self.assertEqual(result["pairs"][0]["ink_state"], "separate_bounds")
                print(f"{name}: legacy={old} expected={expected} review={result['counts']['overlap_witnesses']}")

    def check_witness(self, doc, witness):
        with system_face(doc.styles.get("Exact").dxf.font) as font:
            cap, inside = font_metrics(font)
            cmap = font.getBestCmap()
            for entity, index in zip(doc.modelspace(), witness["indices"]):
                d = entity.dxf
                self.assertEqual(index, len(d.text)-1)
                prefix = sum(font["hmtx"][cmap[ord(c)]][0] for c in d.text[:index])
                x, y = witness["xy"]
                u, v = rotated(x-d.insert.x, y-d.insert.y, -d.rotation)
                self.assertTrue(inside(d.text[index], u-prefix*d.height/cap, v, d.height))

    def test_rotated_bounds_against_ezdxf_precise_paths(self):
        from saturncad.ink_bounds import inspect_ink
        for name, text in (("arial.ttf", "gÁ O"), ("Deng.ttf", "工"*128+"字")):
            with self.subTest(font=name), system_face(name) as f:
                doc = ezdxf.new("R2018")
                doc.styles.new("Exact", dxfattribs={"font": name})
                engine = TTFontRenderer(f)
                expected = []
                for i, angle in enumerate((-36, 0, 57, 90)):
                    x, y = 2000*i, 20
                    doc.modelspace().add_text(text, dxfattribs={
                        "style": "Exact", "height": 7, "width": .81,
                        "rotation": angle, "insert": (x, y)})
                    transform = Matrix44.z_rotate(radians(angle)) @ Matrix44.translate(x, y, 0)
                    paths = engine.get_text_glyph_paths(text, 7, .81)
                    box = ezdxf.path.bbox((p.to_path().transform(transform) for p in paths), fast=False)
                    expected.append((box.extmin.x, box.extmin.y, box.extmax.x, box.extmax.y))
                r = inspect_ink(doc)
                self.assertEqual(r["counts"]["measured"], len(expected))
                for b, e in zip(expected, r["entities"]):
                    for ref, value in zip(b, e["outline_bounds"]):
                        self.assertAlmostEqual(ref, value, places=7)

    def test_actual_curved_and_composite_glyphs_independent_ink_check(self):
        from saturncad.ink_bounds import inspect_ink
        rng = Random(773)
        for font_name, choices in (("arial.ttf", "gÁOBpWSja"), ("Deng.ttf", "工字图纸汉中")):
            with self.subTest(font=font_name), system_face(font_name) as f:
                doc = ezdxf.new("R2018")
                doc.styles.new("Exact", dxfattribs={"font": font_name})
                _, inside = font_metrics(f)
                groups = []
                for i in range(32):
                    group = []
                    for j in range(2):
                        h = rng.uniform(7, 11)
                        angle, width, slant = rng.uniform(-65, 65), rng.uniform(.7, 1.4), rng.uniform(-15, 15)
                        x = i*150+j*rng.uniform(-10, 10)
                        y = j*rng.uniform(-7, 7)
                        group.append(doc.modelspace().add_text(rng.choice(choices), dxfattribs={
                            "style": "Exact", "height": h, "width": width, "oblique": slant,
                            "rotation": angle, "insert": (x, y)}))
                    groups.append(group)
                result = inspect_ink(doc)
                self.assertFalse(result["unverified"])
                self.assertFalse(result["truncated"])
                lookup = {tuple(p["handles"]): p for p in result["pairs"]}
                sampled = confirmed = 0
                for group in groups:
                    def both(x, y):
                        for e in group:
                            d = e.dxf
                            u, v = rotated(x-d.insert.x, y-d.insert.y, -d.rotation)
                            raw = (u-v*tan(radians(d.oblique)))/d.width
                            if not inside(d.text, raw, v, d.height):
                                return False
                        return True

                    pair = lookup.get(tuple(e.dxf.handle for e in group), {})
                    if "witness" in pair:
                        self.assertTrue(both(*pair["witness"]["xy"]))
                        confirmed += 1
                    x = group[0].dxf.insert.x
                    if any(both(x+u+.21, v+.38) for u in range(-10, 15, 2) for v in range(-8, 15, 2)):
                        self.assertIn(pair.get("ink_state"), ("overlap_witness", "uncertain"))
                        sampled += 1
                self.assertGreater(confirmed, 4)
                self.assertGreater(sampled, 2)
                print(font_name, "random pairs", len(groups), "witnesses", confirmed,
                      "sampled", sampled, "uncertain", result["counts"]["uncertain_pairs"])

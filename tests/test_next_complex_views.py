"""Independent, in-memory DXF readback cases for complex view witnesses."""
import io
import json
import math
import random
import unittest

import ezdxf
from ezdxf.lldxf import const
from ezdxf.math import Vec2

from saturncad.detail_views import inspect_views
from saturncad.detail_views_dxf import model_shape
from saturncad.detail_views_geometry import Region


def drawing(units=4):
    doc = ezdxf.new("R2018", units=units)
    page = doc.layouts.new("SavedDetail")
    page.page_setup((400, 300), margins=(0, 0, 0, 0))
    return doc


def reopen(doc):
    f = io.StringIO()
    doc.write(f)
    f.seek(0)
    return ezdxf.read(f)


def rect(x, y, w, h):
    return [(x-w/2, y-h/2), (x+w/2, y-h/2), (x+w/2, y+h/2), (x-w/2, y+h/2)]


def hatch(doc, *rings):
    e = doc.modelspace().add_hatch()
    for i, ring in enumerate(rings):
        e.paths.add_polyline_path(ring, is_closed=True, flags=int(i == 0))
    return e


def vp(doc, target=(0, 0), size=(80, 80), twist=0, clip=None, factor=1.):
    page = doc.layouts.get("SavedDetail")
    center = (200, 150)
    dcs = Vec2(target).rotate_deg(twist)
    v = page.add_viewport(center, size, dcs, size[1]/factor,
                          dxfattribs={"flags": const.VSF_LOCK_ZOOM, "view_twist_angle": twist})
    if clip is not None:
        if clip == "disk":
            boundary = page.add_circle(center, min(size)/2)
        else:
            boundary = page.add_lwpolyline([Vec2(center)+Vec2(p) for p in clip], close=True)
        v.dxf.flags |= const.VSF_NON_RECTANGULAR_CLIPPING
        v.dxf.clipping_boundary_handle = boundary.dxf.handle
    return v


class ComplexViews(unittest.TestCase):
    def review(self, doc, entity, *views, **opts):
        ref = dict(handle=entity.dxf.handle, required_in=[v.dxf.handle for v in views])
        result = inspect_views(reopen(doc), witnesses=[ref], **opts)
        self.assertEqual(json.loads(json.dumps(result, allow_nan=False)), result)
        self.assertFalse(result["plot_verified"])
        self.assertTrue(result["requires_review"])
        return result

    def states(self, doc, entity, views, want, **opts):
        r = self.review(doc, entity, *views, **opts)
        states = {v["viewport"]: v["state"] for v in r["links"]}
        self.assertEqual([states.get(v.dxf.handle) for v in views], want, r["findings"][:3])
        return r

    def test_three_rings_hole_clip_and_required_detail(self):
        doc = drawing()
        e = hatch(doc, rect(0, 0, 100, 80), rect(-20, 0, 20, 20), rect(20, 0, 20, 20)[::-1])
        views = [vp(doc, size=(120, 100)), vp(doc, (-20, 0), (8, 8)),
                 vp(doc, (20, 0), (8, 8), 37, "disk"), vp(doc, (-10, 0), (8, 8)),
                 vp(doc, (16, 0), (12, 8))]
        r = self.states(doc, e, views, ["inside", "outside", "outside", "partial", "unknown"])
        w = r["witnesses"][0]
        self.assertEqual(w["ring_point_counts"], [5, 5, 5])
        self.assertEqual(w["kind"], "hatch_boundary")
        self.assertEqual(w["coverage"], "inside")
        self.assertEqual(r["summary"]["required_views"], dict(met=1, failed=3, unknown=1))
        self.assertEqual(w["required_views"], r["summary"]["required_views"])

    def test_disjoint_loops_no_virtual_segment_or_interior_witness(self):
        for rev in (True, False):
            doc = drawing()
            rings = [rect(-20, 0, 10, 10), rect(20, 0, 10, 10)]
            if rev:
                rings = [r[::-1] for r in rings[::-1]]
            e = hatch(doc, *rings)
            e.paths[1].path_type_flags |= 1
            # A flattened vertex list invents an edge between the first
            # vertices of the two loops, exactly through this clip.
            mid = (Vec2(rings[0][0])+Vec2(rings[1][0]))/2
            views = [vp(doc, mid, (4, 4)), vp(doc, (20, 0), (20, 20)),
                     vp(doc, (-20, 0), (3, 3))]
            self.states(doc, e, views, ["outside", "partial", "outside"])
            auto = inspect_views(reopen(doc))
            self.assertEqual(len(auto["links"]), 1)
            self.assertEqual(auto["links"][0]["viewport"], views[1].dxf.handle)

    def test_nested_reordered_rings_and_hatch_style_selection(self):
        for style, count, want in ((0, 3, "partial"), (2, 1, "outside")):
            doc = drawing()
            e = hatch(doc, rect(0, 0, 60, 60), rect(0, 0, 4, 4), rect(0, 0, 30, 30))
            e.dxf.hatch_style = style
            r = self.states(doc, e, [vp(doc, (2, 0), (2, 2))], [want])
            self.assertEqual(len(r["witnesses"][0]["ring_point_counts"]), count)

    def test_native_and_bulged_rings_never_replace_the_arc_with_a_chord(self):
        for kind in ("cw", "ccw", "positive", "negative"):
            doc = drawing()
            e = hatch(doc, rect(0, 0, 80, 80))
            if kind in ("cw", "ccw"):
                path = e.paths.add_edge_path(flags=0)
                path.add_arc((0, 0), 20, 37, 397, ccw=kind == "ccw")
            else:
                s = 1 if kind == "positive" else -1
                e.paths.add_polyline_path([(-20, 0, s), (20, 0, s)], is_closed=True, flags=0)
            views = [vp(doc, (0, 0), (4, 4)), vp(doc, (0, 20), (4, 4), 23, "disk"),
                     vp(doc, (0, 22), (4, 4)), vp(doc, size=(120, 120))]
            self.states(doc, e, views, ["outside", "partial", "unknown", "inside"])

    def test_native_arc_line_ring_and_rotated_polygon_clip(self):
        doc = drawing()
        e = hatch(doc)
        p = e.paths.add_edge_path(flags=1)
        p.add_arc((0, 0), 20, 0, 180)
        p.add_line((-20, 0), (20, 0))
        clip = [(-3, -3), (3, -3), (0, 3)]
        views = [vp(doc, (0, 20), (10, 10), 31, clip),
                 vp(doc, (0, 10), (10, 10), 31, clip), vp(doc, size=(60, 60))]
        self.states(doc, e, views, ["partial", "outside", "inside"])

    def test_circular_hatch_exact_radial_interval_under_similarity(self):
        rng = random.Random(917351)
        seen = set()
        for cw in (False, True):
            doc = drawing()
            h = hatch(doc)
            h.paths.add_edge_path().add_arc((0,0), 20, 19, 379, ccw=not cw)
            shape, _ = model_shape(reopen(doc).entitydb[h.dxf.handle], 1., .01)
            for scale in (.1, 1., 25.4):
                for _ in range(24):
                    angle = rng.uniform(-math.pi, math.pi)
                    offset = Vec2(73.25, 111.5)
                    projected = shape.transform(lambda p: offset+p.rotate(angle)*scale, scale)
                    radius = 20*scale
                    dist = rng.uniform(.05, 2.5)*radius
                    # The radial interval of a complete rim against a disk
                    # is [|d-R|,d+R]. No curve polygonization in this oracle.
                    lo, hi = abs(dist-radius), dist+radius
                    for q in (lo*.5, (lo+hi)/2, hi+1, hi):
                        if q < .1 or lo < .05:
                            continue
                        center = offset + Vec2.from_angle(rng.uniform(0, math.tau), dist)
                        clip = Region([center], q)
                        expected = ("inside" if q > hi+.01 else "outside" if q < lo-.01
                                    else "partial" if lo+.01 < q < hi-.01 else "boundary")
                        self.assertEqual(clip.classify(projected, .01), expected,
                                         (scale, angle, dist, q))
                        seen.add(expected)
        self.assertEqual(seen, {"inside", "outside", "partial", "boundary"})

    def test_linear_hatch_exact_tolerance_clip_is_not_a_crossing(self):
        doc = drawing()
        e = hatch(doc, rect(0, 0, 80, 40))
        views = [vp(doc, (0, 24+offset), (10, 10), 0, "disk")
                 for offset in (.875, .75, 1.25)]
        self.states(doc, e, views, ["unknown", "partial", "outside"], tolerance_mm=.125)

    def test_invalid_hatch_is_unknown_even_when_its_box_fits(self):
        for case in ("bow", "cross", "touch", "repeat", "open", "gap", "ellipse", "edge_limit"):
            with self.subTest(case=case):
                doc = drawing()
                if case == "bow":
                    e = hatch(doc, [(-2,-2), (2,2), (-2,2), (2,-2)])
                elif case in ("cross", "touch"):
                    e = hatch(doc, rect(0, 0, 20, 20), rect(10 if case == "cross" else 8, 0, 4, 4))
                elif case == "repeat":
                    e = hatch(doc, [(0,0), (5,0), (2,0), (2,2), (0,2)])
                elif case == "open":
                    e = hatch(doc)
                    e.paths.add_polyline_path(rect(0, 0, 5, 5), is_closed=False)
                elif case == "gap":
                    e = hatch(doc)
                    p = e.paths.add_edge_path()
                    p.add_arc((0, 0), 5, 0, 180)
                    p.add_line((-5, 0), (5, .0001))
                elif case == "ellipse":
                    e = hatch(doc)
                    e.paths.add_edge_path().add_ellipse((0,0), (5,0), .8)
                else:
                    e = hatch(doc, [(i/100, i % 2) for i in range(513)])
                r = self.review(doc, e, vp(doc))
                self.assertTrue(r["witnesses"][0]["unresolved"])
                self.assertEqual(r["summary"]["required_views"]["unknown"], 1)
                self.assertFalse(r["links"])

    def test_spatial_masks_and_clip_budget(self):
        doc = drawing()
        e = hatch(doc, rect(0, 0, 60, 60), rect(0, 0, 20, 20))
        v = vp(doc)
        doc.layouts.get("SavedDetail").add_wipeout(rect(200, 150, 5, 5))
        self.states(doc, e, [v], ["inside"])
        r = self.review(doc, e, v, max_work=10)
        self.assertIn("work_limit", r["summary"]["by_code"])
        self.assertLessEqual(r["summary"]["work_used"], 10)
        self.assertFalse(r["links"])
        self.assertEqual(r["summary"]["required_views"]["failed"], 0)

    def test_cubic_bezier_uses_true_range_not_handles_or_chord(self):
        doc = drawing()
        e = doc.modelspace().add_open_spline([(-10,0), (-10,20), (10,20), (10,0)])
        # y = 60 t(1-t), maximum 15. No point on the curve lies at (0,0).
        views = [vp(doc, (0, 7), (24, 18)), vp(doc, (0, 0), (2, 2)),
                 vp(doc, (0, 15), (2, 2), 17, "disk"), vp(doc, (0, 20), (2, 2)),
                 vp(doc, (0, 16), (2, 2))]
        r = self.states(doc, e, views, ["inside", "outside", "partial", "outside", "unknown"])
        w = r["witnesses"][0]
        self.assertEqual(w["range_proof"], "clamped_spline_hulls")
        self.assertNotIn([-10., 20.], w["model_points_mm"])
        self.assertEqual(w["model_bounds_mm"], [-10., 0., 10., 20.])

    def test_fit_interpolation_overshoot_and_inch_conversion(self):
        for units, scale in ((4, 1.), (1, 25.4)):
            doc = drawing(units)
            e = doc.modelspace().add_spline([(0,0), (1,2), (3,2), (4,0)])
            peak = e.construction_tool().point(.5)
            self.assertGreater(peak.y, 2.2)
            # Physical viewport height is fixed, factor converts model units to paper.
            views = [vp(doc, (2, 1), (5, 2.2)), vp(doc, (2, peak.y), (.1, .1)),
                     vp(doc, (2, 1), (10, 10), 32)]
            r = self.states(doc, e, views, ["partial", "partial", "inside"])
            w = r["witnesses"][0]
            self.assertAlmostEqual(w["model_bounds_mm"][2], 4*scale)
            self.assertGreaterEqual(w["model_bounds_mm"][3], peak.y*scale)
            self.assertEqual(w["range_proof"], "ezdxf_cubic_fit_hulls")
            self.assertIn("spline_fit_reconstructed", r["summary"]["by_code"])

    def test_ellipse_rim_wrapped_parameters_and_twist(self):
        doc = drawing()
        e = doc.modelspace().add_ellipse((0,0), (20,0), .5)
        views = [vp(doc, (0,0), (8,8)), vp(doc, (20,0), (3,3), 41, "disk"),
                 vp(doc, (0,0), (60,60), 73), vp(doc, (0,11), (4,2))]
        r = self.states(doc, e, views, ["outside", "partial", "inside", "unknown"])
        self.assertEqual(r["witnesses"][0]["range_proof"], "rational_ellipse")
        doc = drawing()
        e = doc.modelspace().add_ellipse((0,0), (20,0), .5, 1.5*math.pi, .5*math.pi)
        self.states(doc, e, [vp(doc, (-20,0), (4,4)), vp(doc, (20,0), (4,4))],
                    ["outside", "partial"])

    def test_arc_and_bulge_local_clip_between_extrema(self):
        doc = drawing()
        m = doc.modelspace()
        entities = [m.add_arc((0,0), 20, 0, 180),
                    m.add_lwpolyline([(-20,0,-1), (20,0,0)], format="xyb")]
        x = math.sqrt(200)
        views = [vp(doc, (x,x), (2,2), 19), vp(doc, (0,0), (2,2)),
                 vp(doc, (x,x+5), (2,2), 0, "disk")]
        for e in entities:
            self.states(doc, e, views, ["partial", "outside", "outside"])

    def test_unsupported_entities_remain_in_denominator(self):
        doc = drawing()
        vp(doc)
        m = doc.modelspace()
        m.add_ellipse((0,0), (4,2), .5)
        m.add_spline([(0,0), (1,1,3), (2,2), (3,1)])
        m.add_spline([(i, i%2) for i in range(65)])
        m.add_rational_spline([(0,0), (1,1), (2,2), (3,0)], [1, .5, .5, 1])
        doc.blocks.new("detail")
        m.add_blockref("detail", (0,0))
        r = inspect_views(reopen(doc))
        self.assertEqual(r["summary"]["by_coverage"], {"unknown":5})
        self.assertEqual(sum(r["summary"]["excluded"].values()), 5)
        self.assertEqual(r["status"], "incomplete")
        self.assertFalse(r["links"])

    def test_expensive_fit_and_clip_stop_without_failing_a_requirement(self):
        doc = drawing()
        fit = doc.modelspace().add_spline([(i, i % 2) for i in range(20)])
        ring = hatch(doc)
        ring.paths.add_edge_path().add_arc((0,0), 20, 13, 373)
        v = vp(doc, size=(40,40), clip="disk")
        for carrier in (fit, ring):
            r = self.review(doc, carrier, v, max_work=45)
            self.assertIn("work_limit", r["summary"]["by_code"])
            self.assertLessEqual(r["summary"]["work_used"], 45)
            self.assertFalse(r["links"])
            self.assertEqual(r["summary"]["required_views"]["failed"], 0)

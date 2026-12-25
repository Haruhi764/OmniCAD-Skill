"""Saved-DXF fixtures for view projection, visibility and detail links."""
from pathlib import Path
import json
from tempfile import TemporaryDirectory
import unittest

import ezdxf
from ezdxf.lldxf import const
from ezdxf.math import Vec2

from saturncad import intent
from saturncad.detail_views import inspect_views


ROOT = Path(__file__).resolve().parents[1]


def drawing(units=4):
    return ezdxf.new("R2018", units=units)


def sheet(doc, name="Sheet", size=(200, 150), **options):
    layout = doc.layouts.new(name)
    layout.page_setup(size, margins=options.pop("margins", (0, 0, 0, 0)), **options)
    return layout


def view(layout, center=(100, 75), size=(80, 40), target=(0, 0), height=40, flags=16384, **attrs):
    return layout.add_viewport(center, size, target, height, dxfattribs={"flags": flags, **attrs})


def clip(v, boundary):
    v.dxf.flags |= const.VSF_NON_RECTANGULAR_CLIPPING
    v.dxf.clipping_boundary_handle = boundary.dxf.handle


def witness(name, xy, *vps, **kw):
    return dict(id=name, point_mm=list(xy), required_in=[v.dxf.handle for v in vps], **kw)


def by_id(report):
    return {item["id"]: item for item in report["witnesses"]}


def links(report):
    return {(item["witness"], item["viewport"]): item for item in report["links"]}


def codes(report):
    return set(report["summary"]["by_code"])


class Readback(unittest.TestCase):
    def setUp(self):
        root = ROOT / ".local" / "evidence" / "views"
        root.mkdir(parents=True, exist_ok=True)
        tmp = TemporaryDirectory(dir=root)
        self.addCleanup(tmp.cleanup)
        self.filename = Path(tmp.name) / "views.dxf"

    def reopen(self, doc):
        doc.saveas(self.filename)
        return ezdxf.readfile(self.filename)

    def check(self, doc, **opts):
        report = inspect_views(self.reopen(doc), **opts)
        self.assertEqual(report, json.loads(json.dumps(report, allow_nan=False)))
        self.assertTrue(report["requires_review"])
        self.assertFalse(report["plot_verified"])
        return report


class Projection(Readback):
    def test_twist_target_and_display_center_are_distinct(self):
        doc = drawing()
        v = view(sheet(doc), target=(3, 4), height=80, view_target_point=(10, 20, 0),
                 view_twist_angle=90)
        handle = v.dxf.handle
        pts = [witness("center", (14, 17), v), witness("offset", (14, 27), v)]
        reloaded = self.reopen(doc)
        before = intent.snapshot(reloaded)
        r = inspect_views(reloaded, witnesses=pts)
        self.assertEqual(r["status"], "no_findings")
        self.assertEqual(before, intent.snapshot(reloaded))
        actual = r["viewports"][0]
        self.assertEqual(actual["scale_denominator"], 2)
        self.assertEqual(actual["twist_deg"], 90)
        for key, desired in (("center", [100, 75]), ("offset", [95, 75])):
            point = links(r)[key, handle]["paper_points_mm"][0]
            self.assertLess(Vec2(point).distance(Vec2(desired)), .000001)
        self.assertEqual(r["summary"]["viewports"], 1)  # excludes paperspace control viewport

    def test_arbitrary_twist_roundtrip_against_ezdxf_matrix(self):
        doc = drawing()
        v = view(sheet(doc), center=(84, 35), target=(8, -1), height=25,
                 view_target_point=(-15, 20, 0), view_twist_angle=-37)
        points = [(-10, 22), (-12, 18), (-6, 17)]
        d = self.reopen(doc)
        vp = d.entitydb[v.dxf.handle]
        mapped = inspect_views(d, witnesses=[witness(str(i), p, vp) for i, p in enumerate(points)])
        for i, p in enumerate(points):
            saved = vp.get_transformation_matrix().transform(p)
            result = links(mapped)[str(i), v.dxf.handle]
            self.assertLess(Vec2(saved).distance(Vec2(result["paper_points_mm"][0])), 1e-8)

    def test_model_and_paper_units_custom_plot_scale_margins_origin(self):
        doc = drawing(units=6)
        page = sheet(doc, size=(12, 9), units="inch", scale=(1, 2),
                     margins=(.25, .25, .25, .5), offset=(.25, .5))
        v = view(page, center=(8, 6), size=(6, 4), height=5.08)
        p = doc.modelspace().add_point((1, -.5))
        r = self.check(doc, expected_scales={v.dxf.handle: 100})
        self.assertEqual(r["status"], "no_findings", r["findings"])
        info, = r["viewports"]
        self.assertAlmostEqual(info["scale_denominator"], 100)
        self.assertAlmostEqual(r["layouts"][-1]["paper_mm_per_unit"], 12.7)
        point = links(r)[p.dxf.handle, v.dxf.handle]["paper_points_mm"][0]
        self.assertAlmostEqual(point[0], 8 * 12.7 + .75 * 25.4 + 10)
        self.assertAlmostEqual(point[1], 6 * 12.7 + .75 * 25.4 - 5)

    def test_inch_model_and_unitless_override(self):
        doc = drawing(units=1)
        v = view(sheet(doc), height=40)
        doc.modelspace().add_point((1, 0))
        a = self.check(doc)
        self.assertAlmostEqual(a["viewports"][0]["scale_denominator"], 25.4)
        self.assertAlmostEqual(a["links"][0]["paper_points_mm"][0][0], 101.)
        doc.units = 0
        r = self.check(doc, expected_scales={v.dxf.handle: 25.4})
        self.assertEqual(r["status"], "incomplete")
        self.assertIn("unknown_units", codes(r))
        self.assertFalse(r["links"])
        b = self.check(doc, mm_per_unit=25.4)
        self.assertEqual(a["links"], b["links"])

    def test_unsupported_plot_rotation_fit_and_scale_disagreement(self):
        for case in ("rotation", "fit", "standard", "window"):
            with self.subTest(case=case):
                doc = drawing()
                page = sheet(doc)
                view(page)
                if case == "rotation":
                    page.dxf.plot_rotation = 1
                elif case == "window":
                    page.dxf.plot_type = 4
                else:
                    page.use_standard_scale(True)
                    page.dxf.standard_scale_type = 0 if case == "fit" else 20
                r = self.check(doc, witnesses=[witness("p", (0, 0))])
                self.assertEqual(r["status"], "incomplete")
                self.assertEqual(by_id(r)["p"]["coverage"], "unknown")
                self.assertFalse(r["links"])

    def test_printable_margin_and_actual_media_have_separate_findings(self):
        doc = drawing()
        page = sheet(doc, margins=(5, 5, 5, 5))
        v = view(page, center=(38, 65))
        r = self.check(doc)
        self.assertEqual(codes(r), {"viewport_outside_printable_area"})
        self.assertEqual(r["status"], "review")
        v.dxf.center = (25, 65)
        r = self.check(doc, witnesses=[witness("p", (-38, 0), v)])
        self.assertEqual(r["status"], "errors")
        self.assertIn("viewport_outside_sheet", codes(r))
        self.assertEqual(r["links"][0]["state"], "off_sheet")


class MasksAndLinks(Readback):
    def test_border_layer_is_not_the_content_mask_and_frozen_layers_are_per_view(self):
        doc = drawing()
        border = doc.layers.new("VIEW-FRAME", dxfattribs={"plot": 0})
        border.off()
        doc.layers.new("Parts")
        m = doc.modelspace()
        c = m.add_circle((2, 4), 1, dxfattribs={"layer": "Parts"})
        a = view(sheet(doc, "Plan"), layer="VIEW-FRAME")
        b = view(sheet(doc, "Detail"), height=20, layer="VIEW-FRAME")
        b.freeze("Parts")
        refs = [{"handle": c.dxf.handle, "required_in": [a.dxf.handle, b.dxf.handle]}]
        r = self.check(doc, witnesses=refs)
        self.assertEqual(by_id(r)[c.dxf.handle]["coverage"], "inside")
        self.assertEqual(links(r)[c.dxf.handle, a.dxf.handle]["state"], "inside")
        masked = links(r)[c.dxf.handle, b.dxf.handle]
        self.assertEqual(masked["state"], "masked")
        self.assertEqual(masked["reasons"], ["viewport_frozen"])
        self.assertIn("required_witness_not_covered", codes(r))
        self.assertNotIn("duplicate_detail_candidate", codes(r))

    def test_global_freeze_off_nonplot_invisibility_and_unknown_layer(self):
        doc = drawing()
        view(sheet(doc))
        doc.layers.new("OFF").off()
        doc.layers.new("ICE").freeze()
        doc.layers.new("NO", dxfattribs={"plot": 0})
        m = doc.modelspace()
        for name in ("OFF", "ICE", "NO", "UNDEFINED"):
            m.add_point((0, 0), dxfattribs={"layer": name})
        m.add_point((0, 0), dxfattribs={"invisible": 1})
        r = self.check(doc)
        self.assertEqual(r["summary"]["by_coverage"], {"masked": 4, "unknown": 1})
        self.assertCountEqual([x["reasons"][0] for x in r["links"]],
                              ["layer_off", "layer_frozen", "nonplot_layer", "entity_invisible", "unknown_layer"])

    def test_multiple_viewports_separate_scales_and_two_sheets(self):
        doc = drawing()
        page = sheet(doc, "Details")
        a = view(page, (48, 65), height=80)
        b = view(page, (148, 65), height=20)
        c = view(sheet(doc, "Overview"), height=320)
        r = self.check(doc, witnesses=[witness("key", (5, 5), a, b, c)],
                       expected_scales={a.dxf.handle: 2, b.dxf.handle: .5, c.dxf.handle: 8})
        self.assertEqual(r["status"], "no_findings")
        self.assertEqual(r["summary"]["multiple_views"], 1)
        self.assertEqual({x["layout"] for x in r["links"]}, {"Details", "Overview"})
        self.assertEqual(links(r)["key", b.dxf.handle]["paper_points_mm"], [[158, 75]])

    def test_off_unavailable_unknown_and_lock_policy(self):
        doc = drawing()
        page = sheet(doc)
        a = view(page, flags=0)
        b = view(page, flags=16384 | const.VSF_TURN_VIEWPORT_OFF)
        c = view(page)
        c.dxf.status = 0
        d = view(page)
        d.dxf.status = -1
        r = self.check(doc, witnesses=[witness("p", (0, 0), a, b, c, d)])
        self.assertEqual(r["summary"]["by_state"], {"active": 1, "off": 2, "unknown": 1})
        self.assertEqual(r["summary"]["by_code"]["required_view_unavailable"], 3)
        self.assertEqual(next(f for f in r["findings"] if f["code"] == "unlocked_viewport")["severity"],
                         "review")
        strict = self.check(doc, require_locked=True)
        self.assertEqual(next(f for f in strict["findings"] if f["code"] == "unlocked_viewport")["severity"],
                         "error")

    def test_perspective_sloping_and_depth_clips_never_prove_absence(self):
        for attrs in ({"flags": 16385}, {"flags": 16386}, {"flags": 16388},
                      {"view_direction_vector": (1, 0, 1)}, {"view_direction_vector": (0, 0, -1)}):
            with self.subTest(attrs=attrs):
                doc = drawing()
                v = view(sheet(doc), **attrs)
                r = self.check(doc, witnesses=[witness("p", (500, 0), v)])
                self.assertEqual(r["status"], "incomplete")
                self.assertEqual(by_id(r)["p"]["coverage"], "unknown")
                self.assertNotIn("required_witness_not_covered", codes(r))


class ExactClipping(Readback):
    def test_triangle_rejects_false_rectangle_hit_and_crossing_line(self):
        doc = drawing()
        page = sheet(doc)
        v = view(page, size=(100, 80), height=80)
        clip(v, page.add_lwpolyline([(55, 40), (100, 110), (145, 40)], close=True))
        inside = witness("in", (0, 0), v)
        outside = witness("out", (38, 24), v)
        tangent = witness("edge", (0, 35), v)
        e = doc.modelspace().add_line((-70, 0), (70, 0))
        r = self.check(doc, witnesses=[inside, outside, tangent,
                                       dict(handle=e.dxf.handle, required_in=[v.dxf.handle])])
        self.assertEqual(r["viewports"][0]["clip"], "convex_polygon")
        self.assertEqual([l["state"] for l in r["links"]], ["inside", "outside", "unknown", "partial"])
        self.assertEqual(r["summary"]["by_code"]["required_witness_not_covered"], 2)
        self.assertEqual(r["summary"]["by_code"]["required_coverage_unknown"], 1)

    def test_circle_clip_exact_rims_and_nonintersecting_bbox(self):
        doc = drawing()
        page = sheet(doc)
        v = view(page)
        clip(v, page.add_circle((100, 75), 16))
        m = doc.modelspace()
        circles = [m.add_circle(p, radius) for p, radius in
                   [((0, 0), 4), ((0, 0), 30), ((16, 0), 3), ((0, 0), 16), ((14, 14), 2)]]
        segment = m.add_line((-25, 0), (25, 0))
        short = m.add_line((11, 14), (14, 11))
        r = self.check(doc, witnesses=[dict(handle=e.dxf.handle, required_in=[v.dxf.handle])
                                       for e in circles + [segment, short]])
        self.assertEqual([x["state"] for x in r["links"]],
                         ["inside", "outside", "partial", "unknown", "outside", "partial", "outside"])
        self.assertEqual(r["viewports"][0]["model_clip_radius_mm"], 16)

    def test_rectangular_clip_rim_enclosing_view_is_not_visible(self):
        doc = drawing()
        page = sheet(doc)
        v = view(page)
        m = doc.modelspace()
        circles = [m.add_circle((0, 0), radius) for radius in (10, 21, 60)]
        r = self.check(doc, witnesses=[dict(handle=e.dxf.handle, required_in=[v.dxf.handle])
                                       for e in circles])
        self.assertEqual([x["state"] for x in r["links"]], ["inside", "partial", "outside"])

    def test_clip_missing_foreign_open_crossing_and_bulged_do_not_fallback(self):
        for kind in ("missing", "foreign", "open", "crossed", "arc", "exceeds", "flag"):
            with self.subTest(kind=kind):
                doc = drawing()
                layout = sheet(doc)
                v = view(layout)
                pts = [(88, 64), (112, 64), (112, 86), (88, 86)]
                if kind == "crossed":
                    pts[1], pts[2] = pts[2], pts[1]
                if kind == "exceeds":
                    pts[0] = (2, 2)
                other = sheet(doc, "Wrong") if kind == "foreign" else layout
                outline = other.add_lwpolyline(pts, close=kind != "open")
                if kind == "arc":
                    outline[0] = (88, 64, 0, 0, 1)
                clip(v, outline)
                if kind == "missing":
                    v.dxf.clipping_boundary_handle = "FFFF"
                if kind == "flag":
                    v.dxf.flags = 16384
                r = self.check(doc, witnesses=[witness("p", (0, 0), v)])
                self.assertEqual(r["viewports"][0]["state"], "unknown")
                self.assertFalse(r["links"])
                self.assertEqual(by_id(r)["p"]["coverage"], "unknown")
                if kind in ("missing", "foreign"):
                    self.assertIn("missing_or_foreign_clip_boundary", codes(r))
                else:
                    self.assertEqual(r["status"], "incomplete")

    def test_curved_entities_extrema_do_not_collapse_to_chords(self):
        doc = drawing()
        page = sheet(doc)
        v = view(page)
        m = doc.modelspace()
        arc = m.add_arc((0, 0), 30, 0, 180)
        bulge = m.add_lwpolyline([(-30, 0, 1), (30, 0, 0)], format="xyb")
        small = m.add_arc((0, 0), 10, 300, 15)
        closed = m.add_lwpolyline([(0, 0), (50, 1), (0, 5)], close=True)
        refs = [{"handle": e.dxf.handle, "required_in": [v.dxf.handle]} for e in (arc, bulge, small, closed)]
        r = self.check(doc, witnesses=refs)
        self.assertEqual([x["state"] for x in r["links"]], ["partial", "partial", "inside", "partial"])

    def test_dimension_checks_witnesses_not_annotation_or_line_between_points(self):
        doc = drawing()
        v = view(sheet(doc))
        m = doc.modelspace()
        g = m.add_linear_dim((0, 100), (-10, 0), (10, 0))
        g.render()
        other = m.add_linear_dim((0, 0), (-80, 0), (80, 0))
        other.render()
        r = self.check(doc, witnesses=[dict(handle=x.dimension.dxf.handle, required_in=[v.dxf.handle])
                                       for x in (g, other)])
        self.assertEqual([x["state"] for x in r["links"]], ["inside", "outside"])
        self.assertEqual(r["witnesses"][0]["kind"], "dimension_witnesses")

    def test_nonplanar_and_unsupported_entities_remain_unknown(self):
        doc = drawing()
        view(sheet(doc))
        m = doc.modelspace()
        m.add_point((0, 0, 3))
        m.add_circle((0, 0), 1, dxfattribs={"extrusion": (1, 0, 0)})
        m.add_ellipse((0, 0), (1, 2), .6)
        m.add_lwpolyline([(0, 0), (1, 1)], dxfattribs={"const_width": 3})
        block = doc.blocks.new("recursive")
        block.add_blockref("recursive", (0, 0))
        m.add_blockref("recursive", (0, 0))
        r = self.check(doc)
        self.assertEqual(r["status"], "incomplete")
        self.assertEqual(r["summary"]["by_coverage"], {"unknown": 5})
        self.assertFalse(r["links"])


class DetailReview(Readback):
    def test_wipeout_requires_print_order_and_mask_visibility(self):
        for case in ("normal", "hidden", "order", "partial"):
            with self.subTest(case=case):
                doc = drawing()
                page = sheet(doc)
                v = view(page)
                if case == "order":
                    page.dxf.plot_layout_flags &= ~page.DRAW_VIEWPORTS_FIRST
                overlay = page.add_wipeout([(95, 70), (105, 70), (105, 80), (95, 80)])
                if case == "hidden":
                    overlay.dxf.invisible = 1
                item = witness("p", (0, 0), v)
                if case == "partial":
                    segment = doc.modelspace().add_line((-12, 0), (12, 0))
                    item = dict(handle=segment.dxf.handle, required_in=[v.dxf.handle])
                r = self.check(doc, witnesses=[item])
                expected = {"normal": "occluded", "hidden": "inside",
                            "order": "unknown", "partial": "unknown"}[case]
                self.assertEqual(r["links"][0]["state"], expected)
                if case == "normal":
                    self.assertIn("required_witness_not_covered", codes(r))
                    self.assertEqual(r["links"][0]["reasons"], [overlay.dxf.handle])
                else:
                    self.assertNotIn("required_witness_not_covered", codes(r))

    def test_overlap_distinct_from_duplicate_and_from_touching_edges(self):
        doc = drawing()
        page = sheet(doc)
        view(page, (50, 75))
        view(page, (130, 75), target=(22, 0))  # only a shared border
        view(sheet(doc, "Copy"), (125, 65))
        r = self.check(doc)
        self.assertEqual(codes(r), {"duplicate_detail_candidate"})
        self.assertEqual(r["summary"]["by_code"]["duplicate_detail_candidate"], 1)
        view(page, (80, 75), target=(190, 0))
        r = self.check(doc)
        self.assertEqual(r["summary"]["by_code"]["viewport_overlap"], 2)
        self.assertEqual(r["status"], "review")

    def test_disjoint_clip_disks_in_overlapping_rectangles(self):
        doc = drawing()
        page = sheet(doc)
        for x in (80, 120):
            v = view(page, (x, 75))
            clip(v, page.add_circle((x, 75), 15))
        r = self.check(doc)
        self.assertNotIn("viewport_overlap", codes(r))
        self.assertIn("duplicate_detail_candidate", codes(r))

    def test_implicit_caption_only_review_but_bound_label_and_scale_are_checked(self):
        doc = drawing()
        page = sheet(doc)
        v = view(page, height=20)
        label = page.add_text("DETAIL A   3 : 2", dxfattribs={"insert": (100, 46)})
        h = v.dxf.handle
        r = self.check(doc)
        self.assertEqual(r["status"], "review")
        self.assertEqual(codes(r), {"scale_label_mismatch"})
        r = self.check(doc, scale_labels={h: label.dxf.handle}, expected_scales={h: 1.})
        self.assertEqual(r["status"], "errors")
        self.assertEqual(codes(r), {"scale_label_mismatch", "scale_mismatch"})
        label.dxf.text = "DETAIL A   2 : 1"
        r = self.check(doc, scale_labels={h: label.dxf.handle}, expected_scales={h: .5})
        self.assertEqual(r["status"], "no_findings")
        label.dxf.text = "1:2 / 1:3"
        r = self.check(doc, scale_labels={h: label.dxf.handle})
        self.assertEqual(r["status"], "incomplete")
        self.assertIn("scale_label_unresolved", codes(r))


class ConservativeCoverage(Readback):
    def test_model_wipeout_cannot_prove_plot_order_and_obeys_vp_freeze(self):
        doc = drawing()
        doc.layers.new("MASK")
        first = view(sheet(doc, "First"))
        second = view(sheet(doc, "Second"))
        second.freeze("MASK")
        wipe = doc.modelspace().add_wipeout([(-2, -2), (2, -2), (2, 2), (-2, 2)])
        wipe.dxf.layer = "MASK"
        r = self.check(doc, witnesses=[witness("p", (0, 0), first, second)])
        uncertain = links(r)["p", first.dxf.handle]
        self.assertEqual(uncertain["state"], "unknown")
        self.assertIn("possible_model_occlusion", uncertain["reasons"])
        self.assertEqual(links(r)["p", second.dxf.handle]["state"], "inside")
        self.assertEqual(r["status"], "incomplete")

    def test_solid_hatch_overlap_is_local_and_not_definite_opaque_cover(self):
        doc = drawing()
        page = sheet(doc)
        v = view(page)
        hatch = page.add_hatch()
        hatch.paths.add_polyline_path([(96, 70), (104, 70), (104, 80), (96, 80)], is_closed=True)
        r = self.check(doc, witnesses=[witness("under", (0, 0), v), witness("clear", (12, 0), v)])
        self.assertEqual([e["state"] for e in r["links"]], ["unknown", "inside"])
        self.assertIn("possible_paper_occlusion", r["links"][0]["reasons"])
        self.assertEqual(r["status"], "incomplete")

    def test_visibility_is_unknown_for_ambiguous_paper_mask(self):
        doc = drawing()
        page = sheet(doc)
        v = view(page)
        hatch = page.add_hatch()
        hatch.paths.add_polyline_path([(95, 65), (105, 65), (105, 85), (95, 85)], is_closed=True)
        hatch.paths.add_polyline_path([(99, 70), (101, 70), (101, 80), (99, 80)], is_closed=True)
        r = self.check(doc, witnesses=[witness("maybe", (0, 0), v)])
        self.assertEqual(r["links"][0]["state"], "unknown")
        self.assertIn("unresolved_paper_overlays", codes(r))

    def test_oblique_arc_box_cannot_prove_partial_coverage(self):
        doc = drawing()
        page = sheet(doc)
        v = view(page, size=(40, 40), view_twist_angle=45)
        e = doc.modelspace().add_arc((0, 0), 18, 0, 90)
        r = self.check(doc, witnesses=[dict(handle=e.dxf.handle, required_in=[v.dxf.handle])])
        self.assertEqual(r["links"][0]["state"], "unknown")
        self.assertNotIn("required_witness_not_covered", codes(r))

    def test_handle_scope_and_missing_required_ids(self):
        doc = drawing()
        page = sheet(doc)
        v = view(page)
        entity = page.add_point((0, 0))
        r = self.check(doc, witnesses=[entity.dxf.handle, "FFFF",
                                      dict(id="a", point_mm=[0, 0], required_in=["ABCDEF"])],
                       expected_scales={"ABCDEF": 1})
        self.assertEqual(r["summary"]["by_code"]["missing_model_entity"], 2)
        self.assertIn("missing_viewport", codes(r))
        self.assertIn("required_view_unavailable", codes(r))
        self.assertEqual(links(r)["a", v.dxf.handle]["state"], "inside")

    def test_unassigned_offsheet_model_entity_is_only_a_review(self):
        doc = drawing()
        view(sheet(doc))
        doc.modelspace().add_line((700, 300), (800, 400))
        r = self.check(doc)
        self.assertEqual(r["summary"]["by_coverage"], {"uncovered": 1})
        self.assertEqual(r["status"], "review")
        self.assertNotIn("error", r["summary"]["by_severity"])

    def test_limit_and_input_contract(self):
        doc = drawing()
        page = sheet(doc)
        a = view(page)
        b = view(page)
        doc.modelspace().add_point((0, 0))
        d = self.reopen(doc)
        r = inspect_views(d, max_work=3)
        self.assertEqual(r["status"], "incomplete")
        self.assertIn("work_limit", codes(r))
        self.assertLessEqual(r["summary"]["work_used"], 3)
        self.assertEqual({v["handle"] for v in r["viewports"]}, {a.dxf.handle, b.dxf.handle})
        bad = [dict(mm_per_unit=0), dict(max_links=-1), dict(max_work=True), dict(expected_scales={"2": -1}),
               dict(tolerance_mm=float("nan")), dict(witnesses="2"), dict(witnesses=[{"point_mm": [1, 2]}]),
               dict(witnesses=[witness("p", (1, 2)), witness("p", (2, 1))]),
               dict(witnesses=[{"handle": "FF", "layer": "0"}]),
               dict(witnesses=[witness("p", (2, float("inf")))]),
               dict(require_locked="false"), dict(scale_labels={"2": None})]
        for opts in bad:
            with self.subTest(options=opts), self.assertRaises(ValueError):
                inspect_views(d, **opts)

    def test_sparse_many_to_many_graph_does_not_generate_all_pairs(self):
        doc = drawing()
        page = sheet(doc, size=(500, 500))
        m = doc.modelspace()
        for x in range(18):
            for y in range(18):
                center = (15 + x * 25, 15 + y * 25)
                view(page, center=center, size=(20, 20), target=center, height=20)
                m.add_point(center)
        r = self.check(doc, max_links=12, max_work=5000)
        self.assertEqual(r["status"], "no_findings", r["findings"][:2])
        self.assertEqual(r["summary"]["by_coverage"], {"inside": 324})
        self.assertEqual(r["summary"]["links"], 324)
        self.assertEqual(r["summary"]["links_omitted"], 312)
        self.assertEqual(r["summary"]["witnesses_omitted"], 312)
        self.assertEqual(len(r["links"]), 12)
        self.assertLess(r["summary"]["work_used"], 5000)


    def test_nonpositive_height_and_frozen_viewport_layer_are_distinct(self):
        doc = drawing()
        page = sheet(doc)
        doc.layers.new("FROZEN-VP").freeze()
        view(page, layer="FROZEN-VP")
        bad = view(page)
        bad.dxf.view_height = -25
        r = self.check(doc, witnesses=[witness("p", (0, 0))])
        self.assertIn("nonpositive_view_extent", codes(r))
        self.assertIn("frozen_viewport_layer", codes(r))
        self.assertEqual(by_id(r)["p"]["coverage"], "unknown")
        self.assertFalse(r["links"])

    def test_arc_enclosure_only_is_not_off_sheet_evidence(self):
        doc = drawing()
        page = sheet(doc)
        v = view(page, center=(90, 130), size=(80, 80), view_twist_angle=45, height=80)
        # The rotated upper corner of the arc box is outside the page, but the
        # 18 mm arc itself cannot cross a sheet edge 20 mm above its centre.
        arc = doc.modelspace().add_arc((0, 0), 18, 0, 90)
        r = self.check(doc, witnesses=[dict(handle=arc.dxf.handle, required_in=[v.dxf.handle])])
        self.assertIn("viewport_outside_sheet", codes(r))
        self.assertIn("required_coverage_unknown", codes(r))
        self.assertEqual(r["links"][0]["state"], "unknown")
        self.assertNotIn("required_witness_not_covered", codes(r))

    def test_single_straight_hatch_boundary_and_anchor_only_are_identified(self):
        doc = drawing()
        view(sheet(doc))
        m = doc.modelspace()
        e = m.add_hatch()
        e.paths.add_polyline_path([(1, 1), (10, 1), (10, 10), (1, 10)], is_closed=True)
        text = m.add_text("ANCHOR ONLY", dxfattribs={"insert": (39, 2)})
        r = self.check(doc)
        self.assertEqual(by_id(r)[e.dxf.handle]["kind"], "hatch_boundary")
        self.assertEqual(by_id(r)[text.dxf.handle]["kind"], "text_anchor")
        self.assertEqual(by_id(r)[text.dxf.handle]["model_points_mm"], [[39, 2]])


    def test_a_visible_overview_never_satisfies_required_detail_views(self):
        doc = drawing()
        a = view(sheet(doc, "Overview"))
        b = view(sheet(doc, "Detail"), target=(100, 0))
        c = view(sheet(doc, "Unknown"), flags=16385)
        r = self.check(doc, witnesses=[witness("shared", (0, 0), a, b, c)])
        self.assertEqual(r["summary"]["by_coverage"], {"inside": 1})
        self.assertEqual(r["summary"]["required_views"], {"met": 1, "failed": 1, "unknown": 1})
        self.assertEqual(by_id(r)["shared"]["required_views"], {"met": 1, "failed": 1, "unknown": 1})
        self.assertEqual(r["status"], "errors")

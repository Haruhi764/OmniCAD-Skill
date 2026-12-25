"""Independent physical checks for the proposed single-sheet layouts."""
from copy import deepcopy
from io import StringIO
import json
import math
from unittest import TestCase
from unittest.mock import patch

from ezdxf import bbox, read

from saturncad import dxf, manifest, records, sheet_choice
from saturncad.sheet_choice import propose_sheets
from test_v13 import FONT


def entity(kind, key="body", layer="P", **fields):
    return {"id": key, "type": kind, "layer": layer, "source": "synthetic", **fields}


def line(x, y=0):
    return entity("line", start=[0, 0], end=[x, y])


def outline(width, height, x=0, y=0):
    return entity("polyline", closed=True,
                  points=[[x, y], [x+width, y], [x+width, y+height], [x, y+height]])


def dim(key, start, end, base):
    return entity("linear_dimension", key, "D", start=[start, 0], end=[end, 0],
                  base=[start, base], expected=end-start)


def job(*entities, **options):
    return {"version": 2, "units": "mm", "drawing_id": "SC-01", "title": "Clearance", "font": FONT,
            "layers": {"P": {"weight": 35}, "D": {"weight": 18}}, "entities": list(entities),
            "requirements": [{"id": "r", "source": "synthetic", "statement": "Fit the full view",
                              "scope": "required", "entities": [e["id"] for e in entities]}],
            **options}


def choose(work, **options):
    kwargs = dict(papers=["A3"], orientations=["landscape"], scales=[1])
    return propose_sheets(work, **(kwargs | options))


class PhysicalSheet(TestCase):
    def test_published_media_independent_dimensions_and_origin(self):
        sizes = {"ISO": {"A0": (1189, 841), "A1": (841, 594), "A2": (594, 420),
                         "A3": (420, 297), "A4": (297, 210)},
                 "ANSI": {"A": (279.4, 215.9), "B": (431.8, 279.4), "C": (558.8, 431.8),
                          "D": (863.6, 558.8), "E": (1117.6, 863.6), "F": (1016, 711.2)},
                 "ARCH": {"A": (304.8, 228.6), "B": (457.2, 304.8), "C": (609.6, 457.2),
                          "D": (914.4, 609.6), "E": (1219.2, 914.4), "E1": (1066.8, 762),
                          "E2": (965.2, 660.4), "E3": (990.6, 685.8)}}
        for family, table in sizes.items():
            for code, wh in table.items():
                with self.subTest(family=family, code=code):
                    result = choose(job(line(20)), papers=[f"{family} {code}"])
                    candidate, = result["candidates"]
                    self.assertEqual(candidate["sheet"]["size_mm"], list(wh))
                    self.assertEqual(candidate["source_units"], "mm" if family == "ISO" else "in")
                    self.assertEqual(result["scale_source"], "requested")
                    self.assertIn("support.hp.com", result["sources"][result["paper_source"]])

    def test_model_paper_and_dimension_display_units_are_independent(self):
        for unit, length in [("mm", 457.2), ("cm", 45.72), ("m", .4572), ("in", 18), ("ft", 1.5)]:
            for paper in ("mm", "in"):
                with self.subTest(unit=unit, paper=paper):
                    original = job(line(length), dim("d", 0, length, -length/4),
                                   units=unit, display_units="ft", required_formats=["pdf"])
                    before = deepcopy(original)
                    result = choose(original, papers=["ANSI B"], scales=[12], paper_units=paper)
                    self.assertEqual(original, before)
                    self.assertEqual(result["state"], "review_required")
                    row, = result["candidates"]
                    self.assertFalse(result["drawing_accepted"])
                    self.assertTrue(row["review_required"])
                    self.assertAlmostEqual(row["geometry_size_mm"][0], 38.1)
                    self.assertAlmostEqual(row["min_model_text_on_paper_mm"], 2.5)
                    self.assertEqual(row["native_dimension_count"], 1)
                    self.assertAlmostEqual(row["dimension_samples"][0]["value"], length)
                    self.assertAlmostEqual(row["dimension_samples"][0]["cached_display"], 1.5)
                    self.assertEqual(row["dimension_samples"][0]["display_units"], "ft")
                    self.assertEqual(row["sheet"]["size_mm"], [431.8, 279.4])
                    self.assertAlmostEqual(row["viewport_custom_scale"],
                                           38.1/length/(25.4 if paper == "in" else 1))
                    full = {**original, "sheet": row["sheet"]}
                    doc = dxf.build(full)
                    layout = doc.layouts.get("SATURNCAD_SHEET")
                    vp, = [e for e in layout.query("VIEWPORT") if e.dxf.id != 1]
                    mm = 25.4 if layout.dxf.plot_paper_units == 0 else 1
                    self.assertAlmostEqual(vp.dxf.height*mm/vp.dxf.view_height*length, 38.1)
                    self.assertAlmostEqual(vp.dxf.width*mm, 382.8)
                    self.assertTrue(records.clean(dxf.audit(doc, full)))
                    json.dumps(result, allow_nan=False)

    def test_nonzero_origin_and_actual_title_row_gaps(self):
        work = job(outline(220, 120, 10000, -3100))
        row, = choose(work)["candidates"]
        self.assertEqual(row["sheet"]["view_center"], [10110, -3040])
        self.assertEqual(row["viewport_bounds_mm"], [32, 59, 403, 280])
        self.assertEqual(row["title_block"]["bounds_mm"], [250, 10, 410, 48])
        self.assertEqual(row["title_block"]["viewport_gap_mm"], 11)
        self.assertTrue(all(r["cell_min_clearance_mm"] > 0 for r in row["title_block"]["rows"]))
        for actual, expected in zip(row["clearance_mm"], [75.325, 50.325, 75.325, 50.325]):
            self.assertAlmostEqual(actual, expected)
        for actual, expected in zip(row["paper_whitespace_mm"], [24.825, 9.825, 9.825, 9.825]):
            self.assertAlmostEqual(actual, expected)

    def test_title_is_measured_and_not_disabled_to_force_a_fit(self):
        work = job(outline(200, 150))
        result = choose(work, papers=["A4"])
        self.assertFalse(result["candidates"])
        self.assertIn("insufficient_clearance", result["rejection_counts"])
        work["sheet"] = {"include_title_block": False}
        row, = choose(work, papers=["A4"])["candidates"]
        self.assertEqual(row["viewport_size_mm"], [248, 176])
        self.assertIsNone(row["title_block"])
        too_long = choose(job(line(50), title="W"*90))
        self.assertFalse(too_long["candidates"])
        self.assertGreater(too_long["rejection_examples"]["title_overflow"]["overrun_mm"], 100)
        row, = choose(job(line(50), sheet={"include_frame": False}))["candidates"]
        self.assertIsNotNone(row["title_block"])
        self.assertGreater(row["paper_whitespace_mm"][0], 100)

    def test_width_and_stroke_leave_insufficient_space(self):
        # A4: 297 - 25 - 10 - 2*7 = 248. A 238 mm line fits only if stroke width is lost.
        result = choose(job(line(238)), papers=["A4"])
        self.assertEqual(result["state"], "no_fit")
        problem = result["rejection_examples"]["insufficient_clearance"]
        self.assertAlmostEqual(problem["shortfall_mm"], .175)
        row, = choose(job(line(237)), papers=["A4"])["candidates"]
        self.assertAlmostEqual(row["min_clearance_mm"], 5.325)

    def test_orientations_change_the_paper_only(self):
        for w, h, expected in [(150, 300, "portrait"), (300, 150, "landscape")]:
            work = job(outline(w, h))
            result = propose_sheets(work, papers=["A3"], scales=[1])
            row, = result["candidates"]
            self.assertEqual(row["orientation"], expected)
            self.assertEqual(row["geometry_size_mm"], [w, h])
            self.assertEqual(row["sheet"]["view_center"], [w/2, h/2])
        result = choose(job(line(30)), papers=["A4"], orientations=["portrait"])
        issue = result["rejection_examples"]["sheet_below_manifest_minimum"]
        self.assertEqual(issue["deficit_mm"], [5, 0])
        work = job(line(30), sheet={"left_margin": 20})
        row, = choose(work, papers=["A4"], orientations=["portrait"])["candidates"]
        self.assertEqual(row["sheet"]["size_mm"], [210, 297])

    def test_arc_bulge_and_rotated_text_influence_bounds(self):
        arc = entity("polyline", points=[[0, 0, 1], [160, 0]])
        row, = choose(job(arc))["candidates"]
        self.assertAlmostEqual(row["geometry_size_mm"][1], 80)
        self.assertAlmostEqual(row["sheet"]["view_center"][1], -40)
        label = entity("text", "label", insert=[50, 60], height=6, rotation=90, text="VERTICAL")
        work = job(line(120), label)
        row, = choose(work)["candidates"]
        doc = dxf.build({**work, "sheet": row["sheet"]})
        expected = bbox.extents(doc.modelspace())
        self.assertGreater(row["model_bounds"][3], 85)
        self.assertAlmostEqual(row["model_bounds"][3], expected.extmax.y)
        self.assertEqual(row["geometry_size_mm"], [120, 0])


class SearchTests(TestCase):
    def test_same_scale_fallback_after_a_failed_small_sheet_readback(self):
        build = dxf.build
        def faulty_small_sheet(trial):
            doc = build(trial)
            if trial["sheet"]["size_mm"] == [297, 210]:
                layout = doc.layouts.get(dxf.LAYOUT)
                view, = [e for e in layout.query("VIEWPORT") if e.dxf.id != 1]
                view.dxf.view_height *= 2
            return doc
        with patch.object(dxf, "build", side_effect=faulty_small_sheet):
            report = choose(job(line(90)), papers=["A3", "A4"], scales=[1, 2], limit=1)
        row, = report["candidates"]
        self.assertEqual((row["paper"], row["scale_denominator"]), ("ISO A3", 1))
        self.assertEqual(report["search"]["readbacks"], 2)

    def test_serialized_imperial_viewport_and_native_cache_survive_reload(self):
        work = job(line(18), dim("d", 0, 18, -4), units="in", display_units="in",
                   drafting={"profile": "civil", "dimension_layer": "D"})
        work["entities"][1].update(dimlunit="architectural", dimdec=3)
        report = choose(work, scales=[12], papers="ANSI B")
        row, = report["candidates"]
        trial = {**work, "sheet": row["sheet"]}
        output = StringIO()
        dxf.build(trial).write(output)
        output.seek(0)
        restored = read(output)
        self.assertTrue(records.clean(dxf.audit(restored, trial)))
        dimension, = restored.modelspace().query("DIMENSION")
        self.assertAlmostEqual(dimension.get_measurement(), 18)
        view, = [v for v in restored.layouts.get(dxf.LAYOUT).query("VIEWPORT") if v.dxf.id != 1]
        self.assertAlmostEqual(view.dxf.height / view.dxf.view_height, 1/12)
        self.assertAlmostEqual(row["min_model_text_on_paper_mm"], 3)

    def test_radius_annotations_are_remeasured_per_scale(self):
        radial = entity("radius_dimension", "radius", "D", center=[0, 0], radius=20,
                        angle=0, expected=20)
        work = job(entity("circle", center=[0, 0], radius=20), radial)
        first, second = choose(work, scales=[1, 2])["candidates"]
        self.assertEqual(first["geometry_size_mm"], [40, 40])
        self.assertEqual(second["geometry_size_mm"], [20, 20])
        self.assertGreater(second["model_bounds"][2], first["model_bounds"][2])
        self.assertAlmostEqual(first["min_model_text_on_paper_mm"], second["min_model_text_on_paper_mm"])

    def test_requested_reduction_must_be_printable_in_project_title(self):
        result = choose(job(line(20)), scales=[1/3])
        self.assertFalse(result["candidates"])
        self.assertIn("scale_rounded_in_title", result["rejection_counts"])
        row, = choose(job(line(20), sheet={"include_title_block": False}), scales=[.5])["candidates"]
        self.assertEqual(row["geometry_size_mm"], [40, 0])

    def test_all_default_combinations_are_bounded_and_output_is_strict_json(self):
        work = job(*[entity("line", f"p{i}", start=[i, 0], end=[i, 100]) for i in range(1000)])
        result = propose_sheets(work)
        self.assertEqual(result["search"]["model_builds"], 1)
        self.assertEqual(result["search"]["paper_orientations"], 38)
        self.assertLessEqual(result["search"]["combinations"], 38*24)
        self.assertEqual(result["search"]["readbacks"], 5)
        self.assertEqual(len(result["candidates"]), 5)
        json.dumps(result, allow_nan=False)

    def test_changed_scale_requires_new_dimensions_and_collision_check(self):
        # Two different spans with labels 7 model mm apart. The glyph heights
        # stay 2.5 paper mm while the rescaled model-space graphics grow.
        for profile in (None, {"profile": "mechanical", "paper": "A3", "dimension_layer": "D"}):
            work = job(dim("inner", 8, 92, 10), dim("outer", 0, 100, 17))
            if profile:
                work["drafting"] = profile
            before = deepcopy(work)
            result = choose(work, scales=[1, 2, 4])
            self.assertEqual([r["scale_denominator"] for r in result["candidates"]], [1, 2])
            self.assertEqual(result["search"]["model_builds"], 3)
            self.assertEqual(work, before)
            conflict = result["rejection_examples"]["audit_conflict"]
            self.assertIn("annotation_overlap", conflict["checks"])
            self.assertEqual(set(conflict["layout_conflicts"][0]["ids"]), {"inner", "outer"})
            self.assertEqual(conflict["scale_denominator"], 4)
            self.assertGreater(result["candidates"][1]["model_bounds"][3],
                               result["candidates"][0]["model_bounds"][3])
            for row in result["candidates"]:
                self.assertEqual(row["native_dimension_count"], 2)
                self.assertAlmostEqual(row["min_model_text_on_paper_mm"], 2.5)
                self.assertEqual([d["value"] for d in row["dimension_samples"]], [84, 100])

    def test_wrong_dimension_value_and_small_fixed_height_text_are_rejected(self):
        wrong = dim("length", 0, 50, 12)
        wrong["expected"] = 55
        failed = choose(job(line(50), wrong))
        self.assertEqual(failed["state"], "no_fit")
        self.assertEqual(failed["rejection_examples"]["audit_conflict"]["entity_ids"], ["length"])
        label = entity("text", "label", insert=[0, 30], height=3, text="A")
        result = choose(job(line(50), label), scales=[1, 2])
        self.assertEqual([r["scale_denominator"] for r in result["candidates"]], [1])
        self.assertAlmostEqual(result["rejection_examples"]["text_too_small"]["measured_mm"], 1.5)

    def test_readback_rejects_injected_inch_scale_fault(self):
        build = dxf.build
        def wrong_scale(trial):
            doc = build(trial)
            layout = doc.layouts.get(dxf.LAYOUT)
            view, = [e for e in layout.query("VIEWPORT") if e.dxf.id != 1]
            view.dxf.view_height *= 25.4
            return doc
        with patch.object(dxf, "build", side_effect=wrong_scale):
            result = choose(job(line(18), units="in"), papers=["ANSI B"], scales=[12])
        self.assertFalse(result["candidates"])
        self.assertAlmostEqual(result["rejection_examples"]["viewport_scale_mismatch"]["measured"], 304.8)

    def test_small_paper_tradeoff_and_determinism(self):
        work = job(outline(340, 190))
        frozen = deepcopy(work)
        args = dict(families=["ISO"], scales=[1, 2, 5], limit=3)
        first = propose_sheets(work, **args)
        self.assertEqual(first, propose_sheets(work, **args))
        self.assertEqual(frozen, work)
        a, b, c = first["candidates"]
        self.assertEqual((a["paper"], a["scale_denominator"]), ("ISO A3", 1))
        self.assertEqual((b["paper"], b["scale_denominator"]), ("ISO A4", 2))
        self.assertEqual(b["reason"], "smaller_sheet")
        self.assertAlmostEqual(b["area_saved_vs_first_mm2"], 420*297-297*210)
        self.assertEqual([a["rank"], b["rank"], c["rank"]], [1, 2, 3])
        self.assertEqual(first["search"]["model_builds"], 1)
        self.assertEqual(first["search"]["readbacks"], 3)
        self.assertFalse(first["search"]["budget_exhausted"])

    def test_project_scales_and_source_examples_have_different_meanings(self):
        result = propose_sheets(job(outline(2200, 1000)), papers=["A3"], limit=2)
        self.assertEqual(result["scale_source"], "project_preset")
        row = result["candidates"][0]
        self.assertEqual(row["scale_denominator"], 10)
        self.assertEqual(row["scale_example"], "metric_examples")
        result = propose_sheets(job(line(150), units="in"), papers=["ANSI B"],
                                orientations=["landscape"], limit=1)
        row, = result["candidates"]
        self.assertEqual(row["scale_denominator"], 12)
        self.assertEqual(row["scale_example"], "us_examples")
        self.assertIn("nebraska.edu", result["sources"][row["scale_example"]])
        direct = choose(job(line(80)), scales=[3.25])
        self.assertEqual(direct["scale_source"], "requested")
        self.assertNotIn("scale_example", direct["candidates"][0])

    def test_locks_and_reproduction_never_change_source(self):
        work = job(line(350), sheet={"scale_denominator": 1})
        old = deepcopy(work)
        self.assertFalse(propose_sheets(work, papers=["A4"])["candidates"])
        result = propose_sheets(work, families=["ISO"])
        self.assertEqual(result["scale_source"], "manifest")
        self.assertTrue(result["candidates"])
        self.assertTrue(all(r["scale_denominator"] == 1 for r in result["candidates"]))
        self.assertEqual(work, old)
        with self.assertRaises(ValueError):
            propose_sheets(work, scales=[2])
        full = {**work, "sheet": result["candidates"][0]["sheet"]}
        with patch.object(dxf, "build", side_effect=AssertionError("Should not generate alternatives")):
            for source, mode in [(full, "design"), (work, "replica"), (work, "reproduction"),
                                 ({**work, "replica": True}, "design")]:
                result = propose_sheets(source, mode=mode)
                self.assertEqual(result["state"], "not_applicable")
                self.assertEqual(result["candidates"], [])
                self.assertFalse(result["drawing_accepted"])

    def test_explicit_center_orientation_and_omnigb_declaration_are_honored(self):
        work = job(line(90), sheet={"size_mm": [297, 420], "view_center": [0, 0]},
                   drafting={"profile": "civil", "paper": "A3"})
        result = propose_sheets(work, scales=[1, 2])
        self.assertEqual(len(result["candidates"]), 2)
        first, second = result["candidates"]
        self.assertEqual(first["orientation"], "portrait")
        self.assertEqual(first["sheet"]["view_center"], [0, 0])
        self.assertEqual(first["sheet"]["size_mm"], [297, 420])
        self.assertNotEqual(first["clearance_mm"][0], first["clearance_mm"][2])
        first["sheet"]["view_center"][0] = -2
        self.assertEqual(second["sheet"]["view_center"], [0, 0])
        self.assertEqual(work["sheet"]["view_center"], [0, 0])
        self.assertEqual(propose_sheets(work, families=["ANSI"])["reason"], "paper_constraints_conflict")
        work["sheet"]["view_center"] = [-2000, 0]
        self.assertFalse(propose_sheets(work, scales=[1, 2])["candidates"])

    def test_mislabelled_units_unknown_options_and_budgets(self):
        work = job(line(80))
        for option in ({"families": []}, {"families": ["A4"]}, {"papers": ["ARCH Z"]},
                       {"paper_units": "ft"}, {"scales": [0]}, {"scales": [True]},
                       {"scales": [math.inf]}, {"scales": [math.nan]}, {"scales": list(range(1, 26))},
                       {"orientations": ["rotate_model"]}, {"limit": 11}, {"limit": True},
                       {"clearance_mm": -1}, {"min_text_mm": 0}):
            with self.subTest(option=option), self.assertRaises(ValueError):
                propose_sheets(work, **option)
        for source in (job(), job(line(1), sheet={"size": [17, 11]}),
                       job(line(1), sheet={"scale_denominator": False}), job(line(1), units="cm3"),
                       job(line(20), version=1, sheet={"paper_units": "in"}),
                       job(*([line(2)]*2001)), job(*([dim("d", 0, 10, -2)]*81))):
            with self.assertRaises(ValueError):
                propose_sheets(source)
        result = propose_sheets(job(line(1), sheet={"paper_units": "in", "size_mm": [17, 11]}))
        self.assertEqual(result["reason"], "paper_constraints_conflict")

    def test_budget_exhaustion_is_distinct_from_no_fit(self):
        work = job(line(10), title="W"*80)
        with patch.object(sheet_choice, "_MAX_TRIALS", 2):
            report = propose_sheets(work, families=["ISO"], scales=[1])
        self.assertEqual(report["state"], "search_limit")
        self.assertEqual(report["search"]["readbacks"], 2)
        self.assertTrue(report["search"]["budget_exhausted"])
        self.assertFalse(report["candidates"])
        self.assertEqual(report["rejection_counts"]["title_overflow"], 2)

    def test_unsupported_and_unmeasurable_inputs_have_no_candidate(self):
        runout = entity("runout", insert=[0, 0], value=.05, datum="A")
        result = choose(job(runout))
        self.assertIn("unsupported_tolerance_frame", result["rejection_counts"])
        self.assertFalse(result["candidates"])
        missing = choose(job(line(50), font="no-font-789456.TTF"))
        self.assertIn("unmeasurable_title_font", missing["rejection_counts"])
        self.assertFalse(missing["candidates"])

    def test_empty_sheet_is_completed_only_on_new_valid_manifest(self):
        work = job(line(30), version=1, sheet={}, required_formats=["dxf", "pdf"])
        row, = choose(work, papers=["ANSI A"])["candidates"]
        self.assertEqual(row["sheet"]["paper_units"], "mm")
        self.assertEqual(work["sheet"], {})
        manifest.validate({**work, "sheet": row["sheet"]})

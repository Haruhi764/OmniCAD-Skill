"""Synthetic print counterexamples. No external drawings or CAD application."""
import json
import math
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from pypdf import PdfWriter
from pypdf.generic import (ArrayObject, DecodedStreamObject, DictionaryObject,
                           FloatObject, NameObject as N, NumberObject, RectangleObject)

from saturncad import paper, pdfquality, reference_pdf as ref


IDENT = (1, 0, 0, 1, 0, 0)
MM_PT = 25.4 / 72
EVIDENCE = Path(".local/evidence/paper")
POPPLER = shutil.which("pdftoppm")


def stream(data):
    obj = DecodedStreamObject()
    obj.set_data(data)
    return obj


def make_pdf(path, *specs):
    writer = PdfWriter()
    for spec in specs:
        media = spec.get("media", (0, 0, 200, 150))
        page = writer.add_blank_page(200, 150)
        page.mediabox = RectangleObject(media)
        if "crop" in spec:
            page.cropbox = RectangleObject(spec["crop"])
        page[N("/Rotate")] = NumberObject(spec.get("rotation", 0))
        unit = FloatObject(spec.get("unit", 1))
        page[N("/UserUnit")] = writer._add_object(unit) if spec.get("indirect") else unit
        resources = DictionaryObject()
        if spec.get("font"):
            font = DictionaryObject({N("/Type"): N("/Font"), N("/Subtype"): N("/Type1"),
                                     N("/BaseFont"): N("/Helvetica")})
            resources[N("/Font")] = DictionaryObject({N("/F"): font})
        if spec.get("transparent"):
            resources[N("/ExtGState")] = DictionaryObject({
                N("/Ghost"): DictionaryObject({N("/CA"): NumberObject(0), N("/ca"): NumberObject(0)})})
        if "form" in spec:
            data, bounds, matrix = spec["form"]
            form = stream(data)
            form[N("/Subtype")] = N("/Form")
            form[N("/BBox")] = RectangleObject(bounds)
            form[N("/Matrix")] = ArrayObject([FloatObject(n) for n in matrix])
            resources[N("/XObject")] = DictionaryObject({N("/X"): writer._add_object(form)})
        page[N("/Resources")] = resources
        page[N("/Contents")] = writer._add_object(stream(spec.get("ops", b"")))
    writer.write(path)
    return path


class SheetTests(TestCase):
    def setUp(self):
        EVIDENCE.mkdir(parents=True, exist_ok=True)
        folder = TemporaryDirectory(dir=EVIDENCE)
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def pdf(self, *specs, name="sheet"):
        return make_pdf(self.root / (name + ".pdf"), *specs)

    def test_size_is_not_rounded_before_comparison(self):
        # The true error is +0.50002 mm. RC4 rounds the actual width to 254.5000.
        path = self.pdf({"media": (0, 0, 254.50002 / MM_PT, 360)})
        self.assertFalse(paper.check_pdf(path, {"sheet": {"size_mm": [254, 127]}})["paper_and_crop_ok"])

    def test_invalid_sizes_tolerances_and_bad_pages_do_not_pass(self):
        path = self.pdf({"media": (0, 0, 720, 360)})
        for dims, tol in [([], .5), ([254], .5), ([254, 127, 8], .5),
                          ([254, 127], math.inf), ([254, 127], True), ([254, 127], -.1)]:
            with self.subTest(dims=dims, tol=tol), self.assertRaises(ValueError):
                paper.check_pdf(path, {"sheet": {"size_mm": dims}}, tol)
        for spec in ({"rotation": 45}, {"unit": 0}, {"crop": (210, 0, 240, 80)},
                     {"media": (0, 0, 200, 0)}):
            with self.subTest(spec=spec), self.assertRaises(ValueError):
                pdfquality.strict_reader(self.pdf(spec).read_bytes())
        with self.assertRaises(ValueError):
            pdfquality.strict_reader(self.pdf().read_bytes())

    def test_rotated_ansi_inch_and_model_units(self):
        path = self.pdf({"media": (15, -8, 411, 604), "unit": 2, "rotation": -90, "indirect": True})
        job = {"units": "ft", "sheet": {"paper_units": "in", "size_mm": [431.8, 279.4]}}
        result = paper.check_pdf(path, job)
        self.assertTrue(result["paper_and_crop_ok"])
        self.assertTrue(result["visual_review_needed"])
        self.assertEqual(result["expected_mm"], [431.8, 279.4])
        self.assertEqual(result["pages"][0]["size_paper_units"], [17, 11])
        self.assertEqual(ref.extract(path)["page_size_pt"], (1224, 792))
        job["sheet"]["size_mm"] = [17, 11]
        self.assertFalse(paper.check_pdf(path, job)["paper_and_crop_ok"])

    def test_multiple_pages_all_measured_no_single_sheet_pass(self):
        path = self.pdf({"media": (0, 0, 720, 360)}, {"media": (0, 0, 360, 720), "rotation": 90})
        result = paper.check_pdf(path, {"sheet": {"size_mm": [254, 127]}})
        self.assertEqual([p["size_mm"] for p in result["pages"]], [[254, 127]] * 2)
        self.assertFalse(result["paper_and_crop_ok"])
        self.assertEqual(ref.extract(path, 1)["page_size_pt"], (720, 360))
        for n in (True, -1, 2, .5):
            with self.subTest(n=n), self.assertRaises(ValueError):
                ref.extract(path, n)

    def test_crop_intersection_changes_origin_and_clips_line(self):
        for angle, points in [(0, ((0, 20), (100, 20))), (90, ((20, 100), (20, 0))),
                              (180, ((100, 60), (0, 60))), (270, ((60, 0), (60, 100)))]:
            path = self.pdf({"media": (10, -5, 160, 100), "crop": (-10, 0, 60, 40),
                             "rotation": angle, "unit": 2, "ops": b"-20 10 m 100 10 l S 0 55 m 10 60 l S"})
            data = ref.extract(path)
            with self.subTest(angle=angle):
                self.assertEqual(data["paths"], [("line", points)])
                self.assertEqual(data["page_size_pt"], (80, 100) if angle % 180 else (100, 80))
                self.assertEqual(data["crop_box_pt"], (-20, 0, 120, 80))

    def test_clip_applies_after_paint_and_is_restored_by_Q(self):
        data = ref.extract(self.pdf({"ops": b"q 5 6 10 10 re W* S 0 10 m 20 10 l S "
                                            b"0 20 m 20 20 l S Q 0 20 m 20 20 l S"}))
        self.assertEqual(data["paths"][4:], [("line", ((5, 10), (15, 10))),
                                             ("line", ((0, 20), (20, 20)))])
        self.assertEqual(data["paint_profile"]["path_records_by_operator"], {"S": 7})
        self.assertIn("W*", data["unsupported"])

    def test_sheared_form_bbox_and_parent_restore(self):
        form = (b"-20 4 m 40 4 l S 0 30 m 20 30 l S", (0, 0, 12, 10), (1, 0, .5, 1, 5, 5))
        path = self.pdf({"form": form, "ops": b"q 2 0 0 2 30 40 cm /X Do Q 0 100 m 30 100 l S"})
        result = ref.extract(path)
        self.assertEqual(result["paths"], [("line", ((44, 58), (68, 58))),
                                           ("line", ((0, 100), (30, 100)))])
        self.assertIn("form_bbox_clip", result["unsupported"])

    def test_curves_clipped_without_control_polygon_false_positives(self):
        # The curve enters y>=3 at t=1/4 and exits at t=3/4, actual peak y=4.
        path = self.pdf({"crop": (0, 3, 60, 20),
                         "ops": b"0 0 m 4 5.333333333 8 5.333333333 12 0 c S "
                                b"0 0 m 4 3.5 8 3.5 12 0 c S"})
        curves = ref.extract(path)["paths"]
        self.assertEqual(len(curves), 1)
        self.assertEqual(curves[0][0], "curve")
        for p, q in zip(curves[0][1], [(3, 0), (5, 4/3), (7, 4/3), (9, 0)]):
            self.assertAlmostEqual(math.dist(p, q), 0, places=6)

    def test_hidden_text_and_degenerate_fill_are_not_visible_geometry(self):
        path = self.pdf({"font": True, "ops": b"BT /F 10 Tf 10 20 Td (Visible) Tj 3 Tr (Hidden) Tj ET "
                                              b"BT 7 Tr /F 10 Tf 30 10 Td (ClipOnly) Tj ET "
                                              b"10 10 m 30 10 l f"})
        result = ref.extract(path)
        self.assertEqual(result["text"], [("Visible", (10, 20))])
        self.assertFalse(result["paths"])
        self.assertEqual(result["paint_profile"]["text_show_by_render_mode"],
                         {"paint_capable": 1, "nonpainting": 2})

    def test_malformed_graphics_are_not_evidence(self):
        for data in (b"1 0 cm", b"0 0 m 1 2 3 4 c S", b"0 0 m 1 2 v S", b"9 Tr",
                     b"0 0 m 3 4 l W", b"1 2 l S", b"Q", b"q", b"/F Tf", b"gs", b"form_clip"):
            with self.subTest(data=data), self.assertRaises(ValueError):
                ref.extract(self.pdf({"ops": data}))

    def test_catalog_repair_stays_narrow_and_keeps_physical_page(self):
        writer = PdfWriter()
        page = writer.add_blank_page(600, 400)
        page[N("/UserUnit")] = NumberObject(2)
        page[N("/Rotate")] = NumberObject(90)
        writer.root_object[N("/PageMode")] = N("/UseOC")
        writer.root_object[N("/PageModX")] = N("/UseThumbs")
        raw = self.root / "raw.pdf"
        fixed = self.root / "fixed.pdf"
        writer.write(raw)
        data = raw.read_bytes().replace(b"/PageModX", b"/PageMode")
        raw.write_bytes(data)
        self.assertEqual(pdfquality.repair_plot(raw, fixed),
                         {"state": "repaired", "kept": "/UseOC", "removed": "/UseThumbs"})
        self.assertEqual(raw.read_bytes(), data)
        self.assertEqual(len(fixed.read_bytes()), len(data))
        self.assertEqual(ref.extract(fixed)["page_size_pt"], (800, 1200))
        self.assertEqual(pdfquality.repair_plot(fixed, raw), {"state": "unchanged"})
        raw.write_bytes(data + b"\n% /ByteRange\n")
        with self.assertRaises(ValueError):
            pdfquality.repair_plot(raw, self.root/"no.pdf")
        self.assertFalse((self.root/"no.pdf").exists())

    def test_detail_overlay_contains_true_curve_midway_between_legacy_samples(self):
        from PIL import Image, ImageOps
        t = 1/32
        x, y = 100*t*t*(3-2*t), 300*t*(1-t)
        region = (x-.02, y-.02, x+.02, y+.02)
        curve = ("curve", ((0., 0.), (0., 100.), (100., 100.), (100., 0.)))
        path = self.root/"detail.png"
        ref.overlay_png([curve], [], IDENT, path, region)
        with Image.open(path) as image:
            centre = image.crop((695, 695, 705, 705))
            self.assertIsNotNone(ImageOps.invert(centre).getbbox())
        with self.assertRaises(FileExistsError):
            ref.overlay_png([curve], [], IDENT, path)

    def test_existing_pdf_compare_selects_visible_pages_and_stays_review_only(self):
        from saturncad import cli
        first = self.pdf({}, {"crop": (10, 10, 160, 140), "ops": b"5 15 m 50 15 l S"}, name="before")
        second = self.pdf({"ops": b"0 5 m 40 5 l S 20 20 m 40 40 l S"}, {}, name="after")
        pts = [[0, 0], [100, 0], [0, 100]]
        controls = self.root/"points.json"
        controls.write_text(json.dumps({"reference": pts, "generated": pts, "tolerance_pt": .05,
                                        "regions": [{"id": "detail", "role": "geometry",
                                                     "bounds_pt": [15, 15, 45, 45]}]}), encoding="utf-8")
        out = self.root/"evidence"
        args = cli.parser().parse_args(["pdf-compare", str(first), str(second), str(controls), str(out),
                                        "--reference-page", "2", "--generated-page", "1",
                                        "--crop", "15", "15", "45", "45"])
        result, code = cli.run(args)
        self.assertEqual(code, 2)
        self.assertFalse(result["drawing_accepted"])
        self.assertEqual(result["paint_profile"]["reference"]["page"], 2)
        self.assertEqual(result["geometry"]["matched"], 1)
        self.assertEqual(result["regions"][0]["geometry"]["extra_intersecting"], 1)
        saved = json.loads((out/"differences.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["paper_measurements"]["max_matched_line_length_delta_mm"], 0)
        self.assertTrue(saved["review_required"])
        for name in ("overlay.png", "detail.png"):
            self.assertTrue((out/name).read_bytes().startswith(b"\x89PNG"))

    def test_multi_entry_cubic_and_reversed_shorthands(self):
        # y(t) = 100(t-.2)(t-.5)(t-.8), x(t) = 30t. Two positive intervals.
        source = self.pdf({"ops": b"0 -8 m 10 14 20 -14 30 8 c S 1 2 m 3 4 5 6 v S 7 8 m 9 10 11 12 y S"})
        paths = ref.extract(source)["paths"]
        self.assertEqual(len(paths), 4)
        for (_, curve), (a, b) in zip(paths, [(6, 15), (24, 30)]):
            self.assertAlmostEqual(curve[0][0], a)
            self.assertAlmostEqual(curve[-1][0], b)
        self.assertEqual(paths[2][1], ((1, 2), (1, 2), (3, 4), (5, 6)))
        self.assertEqual(paths[3][1], ((7, 8), (9, 10), (11, 12), (11, 12)))

    def test_fill_closure_and_hidden_text_counts_remain_separate(self):
        result = ref.extract(self.pdf({"ops": b"0 0 m 6 0 l 0 6 l 2 2 m 3 2 l 2 3 l f* "
                                              b"10 10 m 18 10 l 18 18 l S"}))
        self.assertEqual(len(result["paths"]), 8)
        self.assertEqual(result["paint_profile"]["path_records_by_operator"], {"f*": 6, "S": 2})
        self.assertIn(("line", ((0, 6), (0, 0))), result["paths"])
        self.assertIn(("line", ((2, 3), (2, 2))), result["paths"])
        self.assertNotIn(("line", ((18, 18), (10, 10))), result["paths"])
        image = self.pdf({"ops": b"q BI /W 1 /H 1 /CS /G /BPC 8 ID \x00 EI Q"})
        self.assertEqual(ref.extract(image)["classification"], "scanned")

    def test_form_text_uses_parent_transform_once_and_skips_zero_alpha(self):
        path = self.pdf({"font": True, "transparent": True, "rotation": 90, "unit": 2,
                         "form": (b"BT /F 9 Tf 1 0 0 1 4 7 Tm 2 Ts (X) Tj ET", (0, 0, 20, 20),
                                  (2, 0, 0, 1, 3, 5)),
                         "ops": b"q /Ghost gs 6 6 5 9 re B BT /F 10 Tf 2 3 Td (Hidden) Tj ET Q "
                                b"q 1 0 0 1 20 30 cm /X Do Q /X Do "
                                b"BT /F 10 Tf 10 10 Td [(A) 5 (B)] TJ ET"})
        data = ref.extract(path)
        self.assertEqual(data["text"], [("X", (88, 338)), ("X", (28, 378)), ("AB", (20, 380))])
        self.assertFalse(data["paths"])
        self.assertIn("gs", data["unsupported"])

    def test_form_clip_does_not_leak_or_consume_outer_q(self):
        form = (b"Q q", (0, 0, 20, 20), IDENT)
        with self.assertRaises(ValueError):
            ref.extract(self.pdf({"form": form, "ops": b"q /X Do Q"}))

    def test_concave_clip_is_flagged_and_empty_clip_is_not_a_pass(self):
        result = ref.extract(self.pdf({"ops": b"1 2 m 10 2 l 3 3 l 10 20 l 1 20 l W n 0 4 m 20 4 l S"}))
        self.assertIn("unresolved_clip", result["unsupported"])
        empty = ref.extract(self.pdf({"ops": b"q 0 0 m 2 2 l W n 0 1 m 1 1 l S Q"}))
        self.assertEqual(empty["paths"], [])
        self.assertEqual(empty["classification"], "unknown")

    def test_issue_10_printed_line_across_model_and_paper_units(self):
        page = {"media": (0, 0, 396, 612), "unit": 2, "rotation": 90,
                "ops": b"q 0 1 -1 0 340 36 cm 0 0 m 54 0 l S Q"}
        source = self.pdf(page, name="inch")
        evidence = ref.extract(source)
        self.assertEqual(evidence["paths"], [("line", ((72, 112), (180, 112)))])
        for units, length in [("in", 18), ("ft", 1.5), ("mm", 457.2), ("cm", 45.72), ("m", .4572)]:
            for paper_units in ("mm", "in"):
                job = {"units": units, "display_units": "ft",
                       "sheet": {"paper_units": paper_units, "size_mm": [431.8, 279.4],
                                 "scale_denominator": 12, "include_title_block": False}}
                report = paper.measure_line(evidence, 0, job, length, .001)
                self.assertTrue(report["within_tolerance"])
                self.assertAlmostEqual(report["visible_length_mm"], 38.1)
                self.assertAlmostEqual(report["expected_mm"], 38.1)
                self.assertFalse(report["drawing_accepted"])
                self.assertTrue(paper.check_pdf(source, job)["paper_and_crop_ok"])
        # Same paper, same anchors after fitting, but the physical member is 25.4x too small.
        wrong = self.pdf({"media": (0, 0, 1224, 792), "ops": b"72 112 m 76.251968504 112 l S"}, name="wrong")
        altered = ref.extract(wrong)
        self.assertTrue(paper.check_pdf(wrong, job)["paper_and_crop_ok"])
        self.assertFalse(paper.measure_line(altered, 0, job, length, .001)["within_tolerance"])
        controls = [(72, 112), (326, 112), (72, 366)]
        matrix, residual = ref.register(controls, [(72, 112), (82, 112), (72, 122)], 1e-6)
        diff = ref.differences(evidence, altered, matrix, 1e-6)
        self.assertLess(residual, 1e-8)
        self.assertEqual(diff["geometry"]["matched"], 1)
        self.assertAlmostEqual(diff["paper_measurements"]["max_matched_line_length_delta_mm"], 36.6)
        self.assertTrue(diff["paper_measurements"]["review_required"])

    def test_clip_cannot_hide_a_truncated_measurement(self):
        source = self.pdf({"crop": (10, 0, 130, 90), "ops": b"50 40 m 158 40 l S 0 20 m 20 30 60 30 100 20 c S"})
        job = {"units": "in", "sheet": {"scale_denominator": 12}}
        evidence = ref.extract(source)
        self.assertFalse(paper.measure_line(evidence, 0, job, 18, .01)["within_tolerance"])
        self.assertEqual(evidence["paint_profile"]["clipping"], {"clipped": 2})
        for idx in (-1, 1, True, 10):
            with self.subTest(index=idx), self.assertRaises(ValueError):
                paper.measure_line(evidence, idx, job, 18, .01)

    @skipUnless(POPPLER, "Poppler optional")
    def test_identical_raw_commands_different_units_are_different_prints(self):
        from saturncad import oqa
        first = self.pdf({}, {"unit": 1}, name="a")
        second = self.pdf({}, {"unit": 2}, name="b")
        self.assertFalse(oqa.verify_print(first, second))
        self.assertTrue(oqa.verify_print(second, second))

    @skipUnless(POPPLER, "Poppler optional")
    def test_preview_physical_pixels_and_line_span(self):
        from PIL import Image, ImageOps
        page = {"media": (0, 0, 620, 404), "crop": (5, 4, 617, 400), "unit": 2,
                "ops": b"0 J 1 w 23 22 m 77 22 l S"}
        src = self.pdf(page)
        out = self.root / "image.png"
        paper.preview(src, out, dpi=144, box="crop")
        with Image.open(out) as img:
            self.assertEqual(img.size, (2448, 1584))
            x0, y0, x1, y1 = ImageOps.invert(img.convert("RGB")).getbbox()
            self.assertEqual((x0, y0, x1, y1), (72, 1510, 288, 1514))
            self.assertAlmostEqual((x1 - x0) * 25.4 / 144, 38.1)
        with self.assertRaises(FileExistsError):
            paper.preview(src, out)

    @skipUnless(POPPLER, "Poppler optional")
    def test_reprint_scans_every_page_including_crop_and_media(self):
        from saturncad import oqa
        crop = {"crop": (50, 20, 160, 120)}
        first = self.pdf({}, crop, {}, name="first")
        second = self.pdf({}, {**crop, "ops": b"5 40 m 35 75 l S"}, {"ops": b"68 50 m 117 70 l S"},
                          name="second")
        result = paper.compare_reprints(first, second)
        self.assertFalse(result["consistent"])
        self.assertFalse(result["drawing_accepted"])
        self.assertEqual([p["consistent"] for p in result["pages"]], [True, False, False])
        self.assertTrue(result["pages"][1]["crop_pixels_equal"])
        self.assertFalse(result["pages"][1]["media_pixels_equal"])
        # The old OQA integration must continue to detect edits outside the visible crop.
        only_margin = self.pdf({}, {**crop, "ops": b"5 40 m 35 75 l S"}, {}, name="margin")
        self.assertFalse(oqa.verify_print(first, only_margin))
        fewer = self.pdf({}, crop, name="fewer")
        self.assertFalse(paper.compare_reprints(first, fewer)["consistent"])

    @skipUnless(POPPLER, "Poppler optional")
    def test_identical_pixels_do_not_erase_crop_shift_or_subpixel_paper_drift(self):
        original = {"crop": (10, 10, 180, 140)}
        first = self.pdf(original, name="base")
        for changed in ({"crop": (11, 10, 181, 140)}, {**original, "media": (0, 0, 200.01, 150)}):
            with self.subTest(changed=changed):
                second = self.pdf(changed, name="changed")
                result = paper.compare_reprints(first, second)
                self.assertFalse(result["consistent"])
                self.assertGreater(result["pages"][0]["max_box_delta_pt"], 0)
        scaled = self.pdf({"media": (0, 0, 100, 75), "crop": (5, 5, 90, 70), "unit": 2}, name="scaled")
        self.assertTrue(paper.compare_reprints(first, scaled)["consistent"])

    @skipUnless(POPPLER, "Poppler optional")
    def test_bounded_preview_rejects_unsafe_sizes_before_invoking_renderer(self):
        pdf = self.pdf({"media": (0, 0, 20000, 20000)})
        with patch("saturncad.paper.subprocess.run") as run:
            for region in (None, (0, 0, 6000, 5000), (0, 0, 1.5, 2), (50000, 1, 2, 2), (1, 1, 2)):
                with self.subTest(region=region), self.assertRaises(ValueError):
                    paper.preview(pdf, self.root / "no.png", region=region)
            run.assert_not_called()


class ComparisonTests(TestCase):
    def test_region_requires_intersection_with_path_instead_of_bbox(self):
        geometry = [("line", ((0, 0), (100, 100))), ("curve", ((0, 0), (0, 100), (100, 100), (100, 0)))]
        graph = ref.differences({"paths": geometry, "text": []}, {"paths": [], "text": []}, IDENT, .01)
        def count(box):
            region = {"id": "r", "role": "geometry", "bounds_pt": box}
            return ref.regional_evidence(graph, [region])[0]["geometry"]["missing_intersecting"]
        self.assertEqual(count([40, 80, 60, 90]), 0)
        self.assertEqual(count([49, 75, 51, 76]), 1)
        self.assertEqual(count([49, 49, 51, 76]), 2)

    def test_bad_registration_and_matching_inputs_raise_value_error(self):
        pts = [(0, 0), (10, 0), (0, 10)]
        data = {"paths": [("line", ((1, 1), (3, 4)))], "text": []}
        for tol in (0, True, -1, math.nan, math.inf):
            with self.subTest(tol=tol), self.assertRaises(ValueError):
                ref.register(pts, pts, tol)
            with self.subTest(tol=tol), self.assertRaises(ValueError):
                ref.differences(data, data, IDENT, tol)
        for bad in ([*pts[:2], (1e200, 1e200)], [*pts[:2], (False, 2)], [*pts[:2], None],
                    [*pts[:2], (10**400, 2)]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                ref.register(bad, bad, .1)
        with self.assertRaises(ValueError):
            ref.differences(data, data, (0, 0, 0, 0, 0, 0), .1)

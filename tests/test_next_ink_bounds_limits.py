"""Safety, partial coverage, resource bounds and a DXF stream round trip."""
from io import StringIO
import json
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import ezdxf
from ezdxf.fonts import fonts
from fontTools.ttLib import TTFont

from saturncad.ink_bounds import inspect_ink
from test_next_ink_bounds import drawing, fixture_face, label, multiline, review


class Coverage(TestCase):
    def setUp(self):
        self.d, self.f = drawing(), fixture_face()
        self.m = self.d.modelspace()

    def inspect(self, **kw):
        r = review(self.d, self.f, **kw)
        json.dumps(r, allow_nan=False)
        self.assertFalse(r["drawing_accepted"])
        self.assertTrue(r["review_required"])
        return r

    def font_label(self, name, **kw):
        key = f"Style{len(self.d.styles)}"
        self.d.styles.new(key, dxfattribs={"font": name, **kw})
        return label(self.m, style=key)

    def reasons(self):
        return [e["reason"] for e in self.inspect()["unverified"]]

    def test_missing_font_glyph_and_blank_outline_no_replacement(self):
        label(self.m, "A缺字字")
        label(self.m, "Z")
        label(self.m, "A\u0301")
        label(self.m, "A\u200d")
        self.font_label("NotAnInstalledFace.ttf")
        label(self.m, style="NoSuchStyle")
        self.font_label("")
        with patch.object(fonts.font_manager, "has_font", return_value=False), \
                patch("saturncad.ink_bounds_fonts.TTFont.__init__", side_effect=AssertionError):
            result = self.inspect()
        self.assertEqual(result["counts"]["measured"], 0)
        self.assertEqual(result["counts"]["unverified"], 7)
        self.assertEqual([u["reason"] for u in result["unverified"]], [
            "missing_glyphs", "missing_outline", "shaping_required", "control_or_direction_character",
            "font_missing", "missing_text_style", "font_not_declared"])
        self.assertEqual(result["unverified"][0]["codepoints"], ["U+5B57", "U+7F3A"])
        self.assertEqual(result["unverified"][0]["missing_count"], 2)
        self.assertFalse(result["pairs"])

    def test_missing_metric_notdef_unsupported_outline(self):
        label(self.m)
        cmap = self.f.getBestCmap()
        previous = cmap.pop(ord("p"))
        self.assertEqual(self.reasons(), ["missing_metric_glyph"])
        cmap[ord("p")] = previous
        cmap[ord("O")] = ".notdef"
        label(self.m, "O")
        self.assertEqual(self.reasons(), ["missing_glyphs"])
        self.f["fvar"] = object()
        self.assertEqual(self.reasons(), ["unsupported_font_outline"]*2)

    def test_block_paths_and_non_ttf_before_cache_or_filesystem(self):
        for name in ("../fixture.ttf", r"X:\fake\fixture.ttf", r"\\mock\share\fixture.ttf",
                     "fixture.ttf:bad", "simplex.shx", "named.ttc", "abc.otf"):
            self.font_label(name)
        with patch.object(fonts.font_manager, "has_font", side_effect=AssertionError), \
                patch.object(Path, "resolve", side_effect=AssertionError):
            result = self.inspect()
        self.assertEqual([e["reason"] for e in result["unverified"]],
                         ["external_font_path_blocked"]*4 + ["unsupported_font_type",
                          "collection_face_unspecified", "unsupported_font_type"])
        self.assertNotIn("mock", json.dumps(result))

    def test_cache_alias_and_outside_origin_never_opened(self):
        self.font_label("alias.ttf")
        self.font_label("elsewhere.ttf")
        fake = {"alias.ttf": SimpleNamespace(file_path=Path("other.ttf")),
                "elsewhere.ttf": SimpleNamespace(file_path=Path("forbidden/elsewhere.ttf"))}
        with patch.object(fonts.font_manager, "_font_cache", fake), \
                patch.object(Path, "resolve", side_effect=AssertionError), \
                patch.object(Path, "stat", side_effect=AssertionError):
            self.assertEqual(self.reasons(), ["substitution_blocked", "font_origin_not_allowed"])

    def test_system_file_budget_rejects_before_open(self):
        from saturncad.ink_bounds_fonts import Fonts, Unverified
        f = Fonts(None, {}, lambda cost: None)
        f.charge_system_bytes(30 << 20)
        with self.assertRaises(Unverified) as ctx:
            f.charge_system_bytes(19 << 20)
        self.assertEqual(ctx.exception.reason, "font_size_limit")
        self.assertEqual(f.system_bytes, 30 << 20)

    def test_unsupported_styles_and_face_limit(self):
        self.font_label("Fixture.ttf", width=2)
        self.font_label("Fixture.ttf", flags=4)
        self.font_label("Fixture.ttf", bigfont="x.shx")
        self.font_label("Fixture.ttf", oblique=2)
        self.d.styles.get("S").set_extended_font_data("Fake", bold=True)
        label(self.m)
        self.assertEqual(self.reasons(), ["unresolved_style_transform_or_face", "unsupported_text_style",
                         "unsupported_text_style", "unresolved_style_transform_or_face",
                         "unresolved_style_transform_or_face"])
        names = [f"{i}.ttf" for i in range(5)]
        for n in names:
            self.font_label(n)
        with patch.object(fonts.font_manager, "has_font", side_effect=AssertionError):
            r = inspect_ink(self.d, faces={name: self.f for name in names[:4]})
        self.assertEqual(r["unverified"][-1]["reason"], "face_limit")
        self.assertEqual(r["counts"]["measured"], 4)

    def test_unsupported_formats_geometry_and_lack_of_precision(self):
        for t in (r"{\H2;A}", r"\FChange;A", r"\S1/2;"):
            multiline(self.m, t)
        multiline(self.m, "AA", width=15)
        multiline(self.m, "A", bg_fill=1)
        multiline(self.m, "A", text_direction=(1, 0, 1))
        label(self.m, "%%uA")
        label(self.m, "%<field>%")
        label(self.m, r"\U+0041")
        label(self.m, "A\ufffd")
        label(self.m, extrusion=(0, 0, -1))
        label(self.m, pos=(1, 2, 3))
        label(self.m, thickness=3)
        label(self.m, angle=float("nan"))
        label(self.m, pos=(1e18, 0))
        label(self.m, layer="Absent")
        self.assertEqual(self.reasons(), ["inline_mtext_format"]*3 + [
            "wrap_required", "columns_background_or_flow", "invalid_text_direction",
            "field_or_decoration", "field_or_decoration", "unresolved_text_encoding",
            "replacement_character", "non_planar_text", "non_planar_text", "non_planar_text",
            "nonfinite_transform",
            "insufficient_coordinate_precision", "missing_layer"])
        wrap = self.inspect()["unverified"][3]
        self.assertEqual((wrap["width"], wrap["line_advance"]), (15, 20))

    def test_skipped_and_out_of_scope_are_accounted_for(self):
        self.d.layers.new("A").off()
        self.d.layers.new("B").freeze()
        self.d.layers.new("C").dxf.plot = 0
        for layer in ("A", "B", "C", "Defpoints"):
            label(self.m, layer=layer)
        label(self.m, invisible=1)
        label(self.m, " ")
        multiline(self.m, r" \P ")
        block = self.d.blocks.new("Block")
        label(block)
        self.m.add_blockref("Block", (0, 0))
        self.m.add_linear_dim(base=(0, 10), p1=(0, 0), p2=(10, 0))
        label(self.m)
        r = self.inspect()
        self.assertEqual(r["counts"]["measured"], 1)
        self.assertEqual(r["skipped"], {"hidden_or_nonplot": 5, "no_ink": 2})
        self.assertEqual(r["out_of_scope"], {"INSERT": 1, "DIMENSION": 1})
        self.assertEqual(r["unverified"], [])
        self.assertEqual(r["pairs"], [])

    def test_round_trip_read_only_in_memory_dxf(self):
        label(self.m, "工", angle=90)
        multiline(self.m, "A", insert=(0, 0), text_direction=(0, 1, 0), attachment_point=1)
        stream = StringIO()
        self.d.write(stream)
        stream.seek(0)
        read = ezdxf.read(stream)
        from ezdxf.lldxf.tagwriter import TagCollector
        def snapshot():
            return [list(TagCollector.dxftags(e)) for e in
                    [*read.modelspace(), read.styles.get("S"), read.layers.get("0")]]
        old = snapshot()
        r = review(read, self.f)
        self.assertEqual(r["counts"]["measured"], 2)
        self.assertEqual(snapshot(), old)
        self.assertEqual(r["counts"]["overlap_witnesses"], 0)

    def test_limits_validate_before_work(self):
        for kw in ({"layout": "Absent"}, {"max_pairs": 0}, {"max_pairs": True},
                   {"max_texts": 20001}, {"max_work": -1}, {"max_chars": 200001},
                   {"max_details": 5001}, {"tolerance": -1}, {"tolerance": float("nan")},
                   {"tolerance": float("inf")}, {"faces": {"a.ttf": "a.ttf"}},
                   {"faces": {"../fixture.ttf": self.f}},
                   {"faces": {"A.ttf": self.f, "a.ttf": self.f}},
                   {"faces": {str(i)+".ttf": self.f for i in range(5)}}):
            with self.subTest(option=list(kw)[0]), self.assertRaises(ValueError):
                inspect_ink(self.d, **kw)
        foreign = TTFont()
        foreign.reader = SimpleNamespace(file=object())
        with self.assertRaises(ValueError):
            inspect_ink(self.d, faces={"Foreign.ttf": foreign})

    def test_text_character_and_outline_budgets_mark_incomplete(self):
        label(self.m, "A")
        label(self.m, "A"*1000)
        for key, value in (("max_texts", 1), ("max_chars", 1000), ("max_work", 1)):
            r = self.inspect(**{key: value})
            self.assertTrue(r["truncated"])
            self.assertEqual(r["limits_hit"], [key])
            self.assertLessEqual(r["counts"]["measured"], 1)
            self.assertLessEqual(r["counts"]["work"], 1 if key == "max_work" else 100)
            self.assertFalse(r["pairs"])

    def test_dense_inputs_bounded_and_interrupted_pair_reported(self):
        for _ in range(120):
            label(self.m)
        r = self.inspect(max_pairs=17, max_details=2)
        self.assertEqual(r["counts"]["overlap_witnesses"], 17)
        self.assertEqual(r["counts"]["entity_candidates"], 17)
        self.assertEqual(r["limits_hit"], ["max_pairs"])
        self.assertEqual(r["counts"]["pairs_omitted"], 15)
        self.assertTrue(r["details_truncated"])
        r = self.inspect(max_work=19)
        self.assertEqual(r["limits_hit"], ["max_work"])
        self.assertEqual(len(r["interrupted_pair"]), 2)
        self.assertLessEqual(r["counts"]["work"], 19)
        self.assertEqual(r["counts"]["uncertain_pairs"], 1)

    def test_limited_details_prefer_witness_over_cell_only(self):
        multiline(self.m, "A", width=50, insert=(0, 10))
        label(self.m, pos=(20, 0))
        label(self.m, pos=(100, 0))
        label(self.m, pos=(101, 0))
        r = self.inspect(max_details=1)
        self.assertFalse(r["truncated"])
        self.assertTrue(r["details_truncated"])
        self.assertEqual(r["counts"]["pairs_omitted"], 1)
        self.assertEqual(r["pairs"][0]["ink_state"], "overlap_witness")

    def test_sparse_grid_does_no_glyph_pair_work(self):
        for i in range(2000):
            label(self.m, "工", (30*(i%20), 30*(i//20)), angle=17)
        r = self.inspect()
        self.assertEqual(r["counts"]["measured"], 2000)
        self.assertEqual(r["counts"]["entity_candidates"], 0)
        self.assertEqual(r["counts"]["glyph_candidates"], 0)
        self.assertEqual(r["counts"]["contour_checks"], 0)
        self.assertLessEqual(r["counts"]["outline_loads"], 4)
        self.assertFalse(r["truncated"])

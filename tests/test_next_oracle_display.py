"""Independent display audit. All damage is spliced into transient byte strings."""
from collections import Counter
from copy import deepcopy
from hashlib import sha256
import json
import math
from pathlib import Path
import unittest

from scripts import verify_display_oracle as oracle


def inputs():
    result = {}
    for name in oracle.SHEETS:
        folder = "redraw-inch" if name == "I-01" else "redraw-sheets"
        job = json.loads(oracle.read_input(folder, name+".json").decode("utf-8-sig"))
        result[name] = job, oracle.read_input(folder, name+".dxf")
    return result


def splice(blob, target, field, replacement, nth=0):
    """Locate a native ID, table entry or anonymous primitive in the original
    ASCII pairs. Retain every byte outside the selected value or override."""
    lines = blob.splitlines(keepends=True)
    pairs = [(int(lines[i]), lines[i+1].strip()) for i in range(0, len(lines), 2)]
    starts = [i for i, (code, _) in enumerate(pairs) if code == 0]
    block = None
    for i, j in zip(starts, starts[1:]):
        row = pairs[i:j]
        kind = row[0][1].decode()
        if kind == "BLOCK":
            block = next(v.decode() for c, v in row if c == 2)
        elif kind == "ENDBLK":
            block = None
        if isinstance(target, str):
            match = (1001, b"OMNICAD") in row and (1000, target.encode()) in row
        elif target == ("VIEWPORT",):
            match = kind == "VIEWPORT" and (69, b"1") not in row
        elif target[0].startswith("*"):
            match = (block, kind) == target
        else:
            match = kind == target[0] and (2, target[1].encode()) in row
        if not match:
            continue
        if isinstance(field, tuple):
            # DSTYLE key/value, where deleting the override exposes inheritance.
            pos = i + row.index((1070, str(field[0]).encode())) + 1
            if replacement is None:
                del lines[2*pos-2:2*pos+2]
                return b"".join(lines)
        else:
            pos = i + [n for n, (c, v) in enumerate(row) if c == field][nth]
        v = lines[2*pos+1]
        changed = str(replacement).encode("utf8") + v[len(v.rstrip(b"\r\n")):]
        if v.strip() == changed.strip():
            raise AssertionError(f"inactive fault {target} {field}")
        lines[2*pos+1] = changed
        return b"".join(lines)
    raise AssertionError(f"record not found {target}")


def faults(samples):
    """Yield name, sheet, manifest, in-memory DXF and required diagnostic."""
    cases = [
        ("override_above", "M-01", "face.pitch", (77,), 1, "dimtad"),
        ("override_lost", "M-01", "face.pitch", (77,), None, "dimtad"),
        ("ambiguous_dimtad", "M-01", "face.pitch", (77,), "0\n1070\n77\n1070\n1", "dimension_structure"),
        ("wrong_factor", "M-01", "face.pitch", (144,), 25.4, "dimension_format"),
        ("inherited_vertical_shift", "M-01", ("DIMSTYLE", "Standard"), 145, 1, "native_placement"),
        ("inherited_fit", "A-03", ("DIMSTYLE", "Standard"), 289, 0, "native_placement"),
        ("view_target", "M-01", ("VIEWPORT",), 17, 500, "viewport"),
        ("literal_override", "M-01", "face.pitch", 1, "198", "native_text_override"),
        ("false_stored_value", "M-01", "face.pitch", 1, "<>\n 42\n199.0", "stored_measurement"),
        ("lost_subclass", "M-01", "face.pitch", 100, "UnknownClass", "native_subclass"),
        ("wrong_axis", "M-01", "face.pitch", 50, 90, "dimension_axis"),
        ("floating_end", "M-01", "face.pitch", 23, 203.01, "unsupported_witness"),
        ("snap_to_missing_apex", "M-01", "face.pitch", 24, 186, "unsupported_witness"),
        ("reversed_bulge", "M-01", "face.envelope", 42, -1.0898831606495272, "unsupported_witness"),
        ("wrong_block", "M-01", "face.pitch", 2, "*D2", "dimension_blocks"),
        ("stale_numeral", "M-01", ("*D1", "MTEXT"), 1, "199", "cache_value"),
        ("cache_offset", "M-01", ("*D1", "MTEXT"), 20, 223.95, "cache_anchor"),
        ("cache_height", "M-01", ("*D1", "MTEXT"), 40, 1, "cache_style"),
        ("cache_writing_direction", "M-01", ("*D1", "MTEXT"), 71, "5\n 72\n3", "cache_anchor"),
        ("moved_arrow", "M-01", ("*D1", "INSERT"), 10, 93.1, "arrow_placement"),
        ("detached_line", "M-01", ("*D1", "LINE"), 10, 92.9, "extension_strokes"),
        ("false_definition_point", "M-01", ("*D1", "POINT"), 10, 92.9, "definition_points"),
        ("font_swapped", "M-01", ("STYLE", "OMNICAD_TEXT"), 3, "substitute.ttf", "font_reference"),
        ("hidden_layer", "M-01", ("LAYER", "DIM"), 62, -7, "cache_visibility"),
        ("diameter_code_lost", "M-02", ("*D1", "MTEXT"), 1, "960", "cache_characters"),
        ("dimpost_lost", "M-02", "plate.outside", (3,), "<>", "dimpost"),
        ("homoglyph", "M-02", "schedule.value0", 1, "294 × Ø25", "characters"),
        ("ascii_x", "A-03", ("*D1", "MTEXT"), 1, "2 x 12 × 150 = 3600", "cache_characters"),
        ("aligned_anchor", "A-01", "title.text4", 11, 48151, "text_position"),
        ("doubled_id", "A-01", "title.text4", 1000, "title.text5", "incomplete_check"),
        ("inch_number", "I-01", ("*D1", "MTEXT"), 1, "10'-5\"", "cache_value"),
        ("inch_zero_removed", "I-01", ("*D2", "MTEXT"), 1, "6'", "cache_characters"),
        ("inch_mode", "I-01", "face-width", (277,), 2, "dimension_format"),
        ("inch_zero_policy", "I-01", "face-height", (78,), 1, "dimension_format"),
        ("summary_direction", "I-01", "summary", 71, "1\n 72\n3", "mtext_layout"),
        ("paragraph_lost", "I-01", "summary", 1, "12 BANKS  /  20 PORTS EACH 240 PORTS   |   6 IN. PITCH",
         "characters"),
        ("bank_label", "I-01", "bankIN00", 304, "IN 02", "bank_reference"),
        ("port_radius", "I-01", "port00-00", 40, 1.6, "bank_reference"),
    ]
    for name, sheet, target, code, value, expected in cases:
        job, blob = samples[sheet]
        yield name, sheet, job, splice(blob, target, code, value), expected

    job, blob = samples["I-01"]
    yield "bank_tip", "I-01", job, splice(blob, "bankIN00", 10, 33.01, 2), "leader_witness"
    yield "leader_type", "I-01", job, splice(blob, "bankOUT03", 170, 1, 1), "leader_style"
    changed = deepcopy(job)
    wrong = "FRONT ELEVATION     1 : 10     ANSI B"
    next(e for e in changed["entities"] if e["id"] == "view")["text"] = wrong
    yield "joint_false_scale", "I-01", changed, splice(blob, "view", 1, wrong), "engineering_claim"
    job, blob = samples["M-01"]
    changed = splice(splice(blob, "face.pitch", 21, 224), ("*D1", "MTEXT"), 20, 224)
    yield "anchors_move_together", "M-01", job, changed, "inline_gap"
    # Projected horizontal length still 198 and both anchors untouched.
    changed = splice(splice(blob, "face.pitch", 13, 94), "face.pitch", 14, 292)
    yield "translate_witness_pair", "M-01", job, changed, "witness_identity"
    job, blob = samples["A-03"]
    changed = splice(splice(blob, "section.slab", 11, 7885), ("*D2", "MTEXT"), 10, 7885)
    yield "short_label_on_unbroken_stroke", "A-03", job, changed, "unsplit_clearance"
    job, blob = samples["M-03"]
    changed = deepcopy(job)
    changed["drafting"]["required_dimensions"].pop()
    yield "incomplete_dimension_list", "M-03", changed, blob, "required_dimensions"
    changed = deepcopy(job)
    next(e for e in changed["entities"] if e["id"] == "plan.width.1")["expected"] = 37
    yield "nominal_only", "M-03", changed, blob, "nominal"
    changed = deepcopy(job)
    ids = changed["drafting"]["chains"][0]["dimensions"]
    ids[0], ids[1] = ids[1], ids[0]
    yield "chain_order_same_sum", "M-03", changed, blob, "chain_order"
    job, blob = samples["C-02"]
    changed = deepcopy(job)
    changed["drafting"]["chains"][0]["total"] = "plan.length"
    yield "wrong_total_same_value", "C-02", changed, blob, "chain_total"
    # Manifest and printed schedule agree with each other but contradict actual holes.
    job, blob = samples["M-02"]
    changed = deepcopy(job)
    next(e for e in changed["entities"] if e["id"] == "schedule.value0")["text"] = "295 × Φ25"
    yield "joint_false_schedule", "M-02", changed, splice(blob, "schedule.value0", 1, "295 × Φ25"), "engineering_claim"
    job, blob = samples["A-03"]
    changed = deepcopy(job)
    next(e for e in changed["entities"] if e["id"] == "section.floor")["display"] = "2 × 13 × 150 = <>"
    wrong = splice(blob, "section.floor", (3,), "2 × 13 × 150 = <>")
    wrong = splice(wrong, ("*D1", "MTEXT"), 1, "2 × 13 × 150 = 3600")
    yield "joint_false_formula", "A-03", changed, wrong, "engineering_claim"


def challenge(samples):
    rows = []
    for name, sheet, job, blob, expected in faults(samples):
        result = oracle.verify(job, blob)
        rows.append({"name": name, "sheet": sheet, "expected": expected,
                     "manifest_changed": job != samples[sheet][0],
                     "dxf_changed": blob != samples[sheet][1], "sha256": sha256(blob).hexdigest(),
                     "errors": result["errors"], "release_ready": result["release_ready"]})
    return rows


class LocalMath(unittest.TestCase):
    def test_full_architectural_tokens(self):
        self.assertEqual(oracle.label_value("10'-6\"", "<>", True), 126)
        self.assertEqual(oracle.label_value("6'-0\"", "<>", True), 72)
        for wrong in ("10'-12\"", "126", "10'-6", "10′-6″", "10'-6\"xx", "6'"):
            with self.assertRaises(ValueError):
                oracle.label_value(wrong, "<>", True)

    def test_template_not_last_number(self):
        self.assertEqual(oracle.label_value("%%c960", "%%c<>", False), 960)
        for wrong in ("Ø960", "960", "%%c960.01", "%%c９６０", "%%c960\\P"):
            with self.assertRaises(ValueError):
                oracle.label_value(wrong, "%%c<>", False)

    def test_signed_arc_and_segment_interior(self):
        upper = ("LWPOLYLINE", [(-2, 0, -1), (2, 0, 0)])
        self.assertEqual(oracle.contact((0, 2), upper), "bulge")
        self.assertIsNone(oracle.contact((0, -2), upper))
        self.assertIsNone(oracle.contact((0, 0), upper))
        self.assertIsNone(oracle.contact((11, 0), ("LINE", [(0, 0), (10, 0)])))
        self.assertEqual(oracle.contact((5, 0), ("LINE", [(0, 0), (10, 0)])), "segment")

    def test_rejects_ambiguous_input(self):
        for value in (True, "nan", "inf"):
            with self.assertRaises(ValueError):
                oracle.number(value)
        with self.assertRaises(ValueError):
            oracle.Tags([(77, "0"), (77, "1")]).one(77)
        with self.assertRaises(ValueError):
            oracle.unique([("id", 1), ("id", 2)])
        with self.assertRaises(ValueError):
            list(oracle.records(b"  0\nLINE\n"))


class RedrawPairs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not any((Path(".local/evidence") / d).exists() for d in ("redraw-sheets", "redraw-inch")):
            raise unittest.SkipTest("No redraw packages available. Actual display audit not run.")
        cls.samples = inputs()
        cls.batch = oracle.audit_batch()
        cls.sheets = {s["sheet"]: s for s in cls.batch["sheets"]}

    @classmethod
    def tearDownClass(cls):
        if cls.samples != inputs():
            raise AssertionError("The source data changed")

    def test_inventory_and_pending_reviews(self):
        totals = self.batch["totals"]
        self.assertEqual(len(self.sheets), 13)
        for name, row in self.sheets.items():
            self.assertFalse(row["errors"], (name, row["errors"][:3]))
            self.assertTrue(row["requires_review"])
            self.assertFalse(row["release_ready"])
            self.assertTrue(all(r["declared"] == r["found"] and r["visual_review_pending"]
                                for r in row["requirements"]))
        self.assertEqual((totals["model_entities"], totals["requirements"]), (3308, 40))
        self.assertEqual(totals["label_types"], {"TEXT": 234, "MTEXT": 1, "MULTILEADER": 24})
        self.assertEqual(totals["raw_runs"], 390)
        self.assertEqual(totals["engineering_tokens"], {"Φ": 12, "×": 8, "%%c": 1, "\\P": 1, "'": 2, '"': 2})

    def test_literal_character_coverage(self):
        fonts = self.batch["raw_characters_by_font"]
        cn, en = fonts["Deng.ttf"], fonts["Arial.ttf"]
        self.assertEqual((len(cn), len(en), len(cn.keys() | en.keys())), (212, 39, 231))
        self.assertEqual(cn["U+03A6"], {"char": "Φ", "count": 12})
        self.assertEqual(cn["U+00D7"], {"char": "×", "count": 8})
        self.assertEqual(en["U+005C"], {"char": "\\", "count": 1})
        self.assertEqual(sum(t["count"] for t in cn.values() if "\u4e00" <= t["char"] <= "\u9fff"), 466)
        self.assertEqual(sum(t["count"] for chars in fonts.values() for t in chars.values()),
                         self.batch["totals"]["raw_codepoints"])

    def test_real_dimensions_and_stroke_layout(self):
        totals = self.batch["totals"]
        self.assertEqual((totals["dimensions"], totals["inline"], totals["offset"]), (131, 126, 5))
        offsets = set()
        for name, row in self.sheets.items():
            for key, dim in row["dimensions"].items():
                self.assertEqual((dim["dimtad_table"], dim["dimtad_effective"], dim["dimtad_override"]), (1, 0, True))
                self.assertEqual(dim["text_anchor"], dim["cached_anchor"])
                self.assertAlmostEqual(dim["measured"], dim["display_value"])
                self.assertAlmostEqual(dim["measured"], dim["nominal"])
                if len(dim["line_segments"]) == 1:
                    offsets.add((name, key))
                    self.assertAlmostEqual(abs(dim["offset_paper_mm"]), 3.575)
                    self.assertLess(dim["fit_margin_proxy_mm"], 0)
                else:
                    self.assertAlmostEqual(dim["offset_paper_mm"], 0)
                    self.assertAlmostEqual(dim["gap_paper_mm"], dim["height_paper_mm"]*len(dim["cache"]))
        self.assertEqual(offsets, {("A-03", "section.slab"), ("C-02", "side.truss_height"),
                                  ("C-02", "plan.width"), ("S-01", "front.thickness"),
                                  ("W-01", "section.bays.3")})

    def test_contacts_and_true_projection(self):
        self.assertEqual(self.batch["totals"]["contact_counts"], {"1": 194, "2": 68})
        pitch = self.sheets["M-01"]["dimensions"]["face.pitch"]
        a, b = pitch["witnesses"]
        self.assertEqual(pitch["measured"], 198)
        self.assertGreater(math.dist(a["point"], b["point"]), 198)
        self.assertEqual(a["contacts"], [["face.envelope", "bulge"]])
        self.assertEqual(b["contacts"], [["face.envelope", "segment"]])
        # Independently reconstruct the upper tangent height above the right
        # centre from the radius difference and centre spacing.
        self.assertAlmostEqual(b["point"][1], 151 + 35/math.sqrt(1-((52-35)/198)**2))
        self.assertEqual(self.sheets["M-02"]["dimensions"]["plate.outside"]["cache"], "%%c960")

    def test_actual_schedule_and_chains(self):
        self.assertEqual(self.batch["totals"]["chains"], 19)
        self.assertEqual(self.batch["totals"]["chains_with_total"], 13)
        self.assertEqual(self.sheets["M-03"]["chains"]["plan.width"]["display"], 652)
        self.assertEqual(self.sheets["C-02"]["chains"]["side.bays"]["span"], 168000)
        self.assertEqual(self.sheets["A-03"]["engineering"]["stair_equations"]["observed"],
                         [(12, 150, 11, 300)] * 2)
        self.assertEqual(self.sheets["M-02"]["engineering"]["schedule.value0"]["observed"], [294, 25])
        self.assertEqual(self.sheets["M-02"]["engineering"]["schedule.value2"]["observed"], [24, 22])

    def test_inches_and_tip_residuals(self):
        row = self.sheets["I-01"]
        self.assertEqual(row["dimensions"]["face-width"]["cache"], "10'-6\"")
        self.assertEqual(row["dimensions"]["face-height"]["cache"], "6'-0\"")
        self.assertAlmostEqual(row["dimensions"]["face-width"]["mm"], 3200.4)
        self.assertEqual(row["engineering"]["port_grid"]["observed"], [12, 20, 240, 6])
        errors = [v for r in row["labels"].values() for v in r.get("tip_rim_delta_in", [])]
        self.assertEqual(len(errors), 32)
        self.assertEqual(sum(abs(x) > 1e-7 for x in errors), 16)
        self.assertAlmostEqual(max(errors), math.hypot(.99, .99)-1.4)

    def test_parent_and_ineffective_insert_negative_controls(self):
        job, raw = self.samples["M-01"]
        changed = splice(raw, ("DIMSTYLE", "Standard"), 77, 2)
        result = oracle.verify(job, changed)
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["dimensions"]["face.pitch"]["dimtad_effective"], 0)
        job, raw = self.samples["A-01"]
        self.assertEqual(oracle.verify(job, splice(raw, "title.text4", 10, 48151))["errors"], [])

    def test_measurement_follows_actual_dxf_not_the_nominal_or_cache(self):
        job, raw = self.samples["M-01"]
        rotated = oracle.verify(job, splice(raw, "face.pitch", 50, 90))
        pitch = rotated["dimensions"]["face.pitch"]
        self.assertAlmostEqual(pitch["measured"], abs(203-186.12972234093593))
        self.assertEqual(pitch["nominal"], 198)
        self.assertEqual(pitch["display_value"], 198)
        self.assertTrue({"dimension_axis", "nominal", "cache_value"} <= {e["code"] for e in rotated["errors"]})

    def test_byte_and_manifest_faults(self):
        rows = challenge(self.samples)
        self.assertEqual(len(rows), 50)
        for row in rows:
            with self.subTest(name=row["name"]):
                diagnostics = Counter(error["code"] for error in row["errors"])
                self.assertIn(row["expected"], diagnostics, row["errors"][:3])
                self.assertFalse(row["release_ready"])
                self.assertTrue(row["manifest_changed"] or row["dxf_changed"])
                if row["name"].startswith("joint_false"):
                    self.assertEqual(set(diagnostics), {"engineering_claim"})


if __name__ == "__main__":
    unittest.main()

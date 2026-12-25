"""Read back generated drawings before inspecting physical datum constraints."""
import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import ezdxf
from ezdxf.math import Vec2

from saturncad import dimensions, dxf, intent, mechanical, omnigb
from saturncad.datum import inspect_datums


ROOT = Path(__file__).resolve().parents[1]


def group(points, angle=0, name="front", datum="A"):
    return dict(id=name, datum=datum, points_mm=points, angle_deg=angle, dimensions=[])


def spec(*groups):
    return dict(approved=True, source="synthetic reviewed dimensions R1", groups=list(groups))


def add(doc, g, a, b, *, role="driving", value=None, label=None, scale=1, angle=None,
        shift=(0, 0), reverse=False, style=None, aligned=False, text="<>"):
    m = doc.modelspace()
    p, q = (Vec2(g["points_mm"][key]) for key in (a, b))
    if value is None:
        value = abs((q - p).dot(Vec2.from_deg_angle(g["angle_deg"])))
    u, v = (p + Vec2(shift)) / scale, (q + Vec2(shift)) / scale
    if reverse:
        u, v = v, u
    if aligned:
        dim = m.add_aligned_dim(u, v, distance=5 / scale, text=text, override=style)
        dim.dimension.dxf.dimtype = 33
    else:
        theta = g["angle_deg"] if angle is None else angle
        dim = m.add_linear_dim(u + Vec2.from_deg_angle(theta + 90, 5 / scale),
                               u, v, angle=theta, text=text, override=style)
    dim.render()
    h = dim.dimension.dxf.handle
    g["dimensions"].append({"id": label or a + b, "handle": h, "role": role, "from": a,
                             "to": b, "value_mm": value})
    return dim.dimension


def chain():
    doc = ezdxf.new("R2018", units=4)
    g = group({"A": [0, 0], "B": [10, 0], "C": [25, 0]})
    add(doc, g, "A", "B")
    add(doc, g, "B", "C")
    add(doc, g, "A", "C", role="reference")
    return doc, g


def codes(r):
    return set(r["summary"]["by_code"])


class Readback(TestCase):
    def setUp(self):
        root = ROOT / ".local" / "evidence" / "datum"
        root.mkdir(exist_ok=True, parents=True)
        tmp = TemporaryDirectory(dir=root)
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name) / "fixture.dxf"

    def reopen(self, doc):
        doc.saveas(self.file)
        return ezdxf.readfile(self.file)

    def check(self, doc, *groups, **opts):
        req = spec(*groups) if groups else None
        initial = copy.deepcopy(req)
        r = inspect_datums(self.reopen(doc), tolerance_mm=.01, requirements=req, **opts)
        self.assertEqual(req, initial)
        self.assertEqual(r, json.loads(json.dumps(r, allow_nan=False)))
        self.assertTrue(r["requires_review"])
        self.assertFalse(r["approval_verified"])
        self.assertEqual(r["status"], r["summary"]["status"])
        return r


class ApprovedDimensions(Readback):
    def test_normal_reference_total_reuses_omnigb_and_is_not_driving(self):
        doc, g = chain()
        g["dimensions"].reverse()
        with patch.object(omnigb, "chain_issues", wraps=omnigb.chain_issues) as existing:
            result = self.check(doc, g)
        existing.assert_called_once_with([(0., 10., 10.), (10., 25., 15.)], (0., 25., 25.), .01)
        self.assertEqual(result["status"], "no_findings")
        self.assertEqual(result["summary"]["matched"], 3)
        self.assertEqual(result["groups"][0]["measured_cycles"], 1)
        self.assertFalse(result["findings"])

    def test_whole_chain_translation_escapes_relative_closure(self):
        doc, g = chain()
        for dim in doc.modelspace().query("DIMENSION"):
            for key in ("defpoint2", "defpoint3"):
                dim.dxf.set(key, dim.dxf.get(key) + (0, 2, 0))
        self.assertEqual(omnigb.chain_issues([(0, 10, 10), (10, 25, 15)], (0, 25, 25), .01), [])
        result = self.check(doc, g)
        self.assertEqual(result["summary"]["by_code"], {"witness_drift": 3})
        self.assertEqual(result["status"], "errors")
        self.assertEqual(result["findings"][0]["errors_mm"], [2, 2])

    def test_station_split_below_individual_drift_limit(self):
        doc, g = chain()
        first, second, _ = doc.modelspace().query("DIMENSION")
        first.dxf.defpoint3 = (10, .007)
        second.dxf.defpoint2 = (10, -.007)
        result = self.check(doc, g)
        self.assertEqual(codes(result), {"witness_disagreement"})
        self.assertAlmostEqual(result["findings"][0]["distance_mm"], .014)

    def test_central_witness_cannot_hide_a_split_in_a_common_datum(self):
        doc = ezdxf.new(units=4)
        g = group({k: [i * 10, 0] for i, k in enumerate("ABCD")})
        for k, shift in zip("BCD", (0, -.009, .009)):
            dim = add(doc, g, "A", k)
            dim.dxf.defpoint2 = (0, shift)
        r = self.check(doc, g)
        self.assertEqual(codes(r), {"witness_disagreement"})
        self.assertAlmostEqual(r["findings"][0]["distance_mm"], .018)
        self.assertEqual(r["findings"][0]["station"], "A")

    def test_same_length_wrong_axis_and_reversed_direction(self):
        doc = ezdxf.new(units=4)
        g = group({"A": [3, 7], "B": [13, 17]})
        add(doc, g, "A", "B", angle=90)
        result = self.check(doc, g)
        self.assertEqual(codes(result), {"direction_mismatch"})
        self.assertEqual(result["checks"][0]["measured_mm"], 10.)
        g["angle_deg"] = -90
        self.assertEqual(self.check(doc, g)["status"], "no_findings")

    def test_disjoint_datums_rotated_aligned_and_reversed_witnesses(self):
        doc = ezdxf.new(units=4)
        groups = []
        for i, angle in enumerate((0, 90, 33, 0)):
            origin = Vec2(-37, 45 * i)
            axis = Vec2.from_deg_angle(angle)
            g = group({k: list(origin + axis * d) for k, d in zip("ABC", (0, 10, 31))},
                      angle=angle, name=f"view{i}", datum="B")
            add(doc, g, "B", "A", reverse=True, aligned=i == 2)
            add(doc, g, "B", "C", reverse=True, aligned=i == 2)
            add(doc, g, "C", "A", role="reference", reverse=True, aligned=i == 2)
            groups.append(g)
        result = self.check(doc, *groups)
        self.assertEqual(result["status"], "no_findings", result["findings"][:2])
        self.assertEqual(result["summary"]["ordered_chains"], 4)
        self.assertIn("aligned", {c["kind"] for c in result["checks"]})

    def test_missing_required_optional_and_explicit_required_reference(self):
        doc, g = chain()
        m = doc.modelspace()
        first, _, total = m.query("DIMENSION")
        m.delete_entity(total)
        result = self.check(doc, g)
        self.assertEqual(result["status"], "no_findings")
        self.assertEqual(result["summary"]["optional_absent"], 1)
        g["dimensions"][2]["required"] = True
        m.delete_entity(first)
        m.add_line((0, 0), (10, 0))
        result = self.check(doc, g)
        self.assertEqual(result["summary"]["missing_required"], 2)
        self.assertEqual(result["summary"]["by_code"]["missing_required_dimension"], 2)
        self.assertEqual(result["status"], "errors")

    def test_redundant_reference_and_overconstrained_driving(self):
        doc, g = chain()
        add(doc, g, "C", "A", role="reference")
        result = self.check(doc, g)
        self.assertEqual(codes(result), {"redundant_reference"})
        g["dimensions"][2]["role"] = "driving"
        result = self.check(doc, g)
        self.assertEqual(codes(result), {"redundant_reference", "redundant_driving"})
        self.assertEqual(result["status"], "review")

    def test_unbacked_reference_cannot_connect_a_datum_or_replace_a_driver(self):
        doc, g = chain()
        g["dimensions"][1]["role"] = "reference"
        g["datum"] = "C"
        result = self.check(doc, g)
        self.assertEqual(codes(result), {"datum_disconnected", "reference_without_driving_path"})
        self.assertEqual(result["groups"][0]["requirement_cycles"], 0)
        del g["datum"]
        self.assertIn("datum_unspecified", codes(self.check(doc, g)))

    def test_wrong_entity_duplicate_claim_and_saturncad_id_on_inherited_fixture(self):
        recipe = json.loads((ROOT / "examples" / "flange-b.json").read_text(encoding="utf8"))
        doc = dxf.build(mechanical.compile_recipe(recipe))
        tagged = dxf.indexed(doc.modelspace())
        g = group({"A": [-80, 0], "B": [80, 0]})
        edge = {"id": "diameter-base", "from": "A", "to": "B", "role": "driving", "value_mm": 160}
        g["dimensions"].append(edge)
        result = self.check(doc, g)
        self.assertEqual(result["summary"]["matched"], 1)
        self.assertEqual(result["checks"][0]["handle"], tagged["diameter-base"].dxf.handle)
        self.assertNotIn("error", result["summary"]["by_severity"])
        g["dimensions"].append(dict(edge, id="extra", handle=tagged["diameter-base"].dxf.handle))
        self.assertIn("reused_dimension", codes(self.check(doc, g)))
        g["dimensions"][1]["handle"] = tagged["plan-base"].dxf.handle
        self.assertIn("incompatible_dimension", codes(self.check(doc, g)))

    def test_missing_id_never_substitutes_an_equal_geometric_copy(self):
        doc, g = chain()
        g["dimensions"][0].pop("handle")
        result = self.check(doc, g)
        self.assertEqual(result["summary"]["missing_required"], 1)
        self.assertEqual(result["summary"]["unassigned"], 1)
        self.assertIn("missing_required_dimension", codes(result))


class PhysicalAndFormat(Readback):
    def test_native_measurement_independent_of_decimal_display_factor(self):
        for code, scale, factor in [(1, 25.4, 25.4), (2, 304.8, 12), (4, 1, 1 / 25.4),
                                    (5, 10, 10), (6, 1000, 1000)]:
            with self.subTest(code=code):
                doc = ezdxf.new(units=code)
                g = group({"A": [0, 0], "B": [38.1, 0]})
                add(doc, g, "A", "B", scale=scale, style={"dimlfac": factor, "dimdec": 2})
                r = self.check(doc, g)
                self.assertEqual(r["status"], "no_findings", r["findings"])
                self.assertAlmostEqual(r["checks"][0]["measured_mm"], 38.1)
                self.assertEqual(r["units"]["mm_per_unit"], scale)

    def test_inherited_architectural_and_fractional_rendering(self):
        for unit, value in (("architectural", 18.), ("fractional", 11.5)):
            with self.subTest(unit=unit):
                doc = ezdxf.new(units=1)
                job = {"version": 2, "units": "in", "display_units": "in",
                       "sheet": {"scale_denominator": 12, "paper_units": "in"}}
                data = dict(type="linear_dimension", start=[0, 0], end=[value, 0],
                            base=[0, 2], dimlunit=unit, dimdec=3)
                entity = dimensions.draw(doc.modelspace(), data, {}, job, "Standard")
                g = group({"A": [0, 0], "B": [value * 25.4, 0]})
                g["dimensions"].append({"id": "width", "from": "A", "to": "B", "role": "driving",
                                         "handle": entity.dxf.handle, "value_mm": value * 25.4})
                r = self.check(doc, g)
                self.assertEqual(r["status"], "no_findings", r["findings"])
                self.assertEqual(r["checks"][0]["display"], "consistent")

    def test_coarse_label_must_not_enlarge_physical_tolerance(self):
        doc = ezdxf.new(units=4)
        g = group({"A": [0, 0], "B": [10, 0]})
        dim = add(doc, g, "A", "B", style={"dimdec": 0})
        dim.dxf.defpoint3 = (10.2, 0)
        r = self.check(doc, g)
        self.assertEqual(codes(r), {"witness_drift", "physical_value_mismatch"})
        self.assertEqual(r["checks"][0]["display"], "consistent")
        self.assertAlmostEqual(r["checks"][0]["measured_mm"], 10.2)

    def test_stale_cache_is_detected_even_inside_physical_tolerance(self):
        doc = ezdxf.new(units=4)
        g = group({"A": [0, 0], "B": [10, 0]})
        dim = add(doc, g, "A", "B", style={"dimdec": 4})
        dim.dxf.defpoint3 = (10.004, 0)
        r = self.check(doc, g)
        self.assertEqual(codes(r), {"display_mismatch"})
        self.assertAlmostEqual(r["findings"][0]["expected_display"], 10.004)
        self.assertEqual(r["findings"][0]["cached_display"], 10.)

    def test_literal_override_and_unreadable_cache_require_review(self):
        doc = ezdxf.new(units=4)
        g = group({"A": [0, 0], "B": [10, 0]})
        add(doc, g, "A", "B", text="NOTE")
        r = self.check(doc, g)
        self.assertEqual(codes(r), {"dimension_text_override", "display_unverified"})
        self.assertEqual(r["status"], "review")

    def test_unitless_does_not_guess_and_can_be_explicitly_resolved(self):
        doc, g = chain()
        doc.units = 0
        r = self.check(doc, g)
        self.assertEqual(r["status"], "incomplete")
        self.assertEqual(codes(r), {"unknown_units"})
        r = self.check(doc, g, mm_per_unit=1)
        self.assertEqual(r["status"], "no_findings")
        self.assertEqual(r["units"]["source"], "override")


class InferredOnly(Readback):
    def test_absent_untrusted_approval_and_no_mutation(self):
        doc, g = chain()
        doc = self.reopen(doc)
        before = intent.snapshot(doc)
        supplied = dict(spec(g), approved=False)
        supplied["groups"][0]["dimensions"][0]["value_mm"] = 12345
        for req in (None, supplied, {}):
            r = inspect_datums(doc, tolerance_mm=.01, requirements=req)
            self.assertEqual(r["status"], "review")
            self.assertEqual(r["summary"]["mode"], "inferred")
            self.assertEqual(r["summary"]["matched"], 0)
            self.assertIn("reference_total_candidate", codes(r))
            self.assertIn("datum_and_necessity_unknown", codes(r))
            self.assertNotIn("physical_value_mismatch", codes(r))
        self.assertEqual(before, intent.snapshot(doc))

    def test_baseline_candidate_and_separate_views_directions(self):
        doc = ezdxf.new(units=4)
        for y in (0, 25):
            g = group({"A": [0, y], "B": [20, y], "C": [50, y]})
            add(doc, g, "A", "B")
            add(doc, g, "A", "C", reverse=True)
        g = group({"A": [0, 0], "B": [0, 30]}, angle=90)
        add(doc, g, "A", "B")
        r = self.check(doc)
        self.assertEqual(r["summary"]["groups"], 3)
        self.assertEqual(r["summary"]["datum_candidates"], 2)
        self.assertCountEqual([x["datum_candidate_mm"] for x in r["groups"]], [[0, 0], [0, 25], None])
        self.assertEqual(r["status"], "review")

    def test_unassigned_reference_cannot_silently_pass_or_join_another_view(self):
        doc, g = chain()
        total = g["dimensions"].pop()
        other = group({"A": [0, 5], "C": [25, 5]})
        add(doc, other, "A", "C")
        r = self.check(doc, g)
        self.assertEqual(r["status"], "review")
        self.assertEqual(r["summary"]["unassigned"], 2)
        refs = [f for f in r["findings"] if f["code"] == "unassigned_reference_candidate"]
        self.assertEqual([f["handle"] for f in refs], [total["handle"]])

    def test_duplicate_span_unknown_role_and_empty_document(self):
        doc, g = chain()
        add(doc, g, "B", "A")
        r = self.check(doc)
        self.assertIn("duplicate_span_candidate", codes(r))
        self.assertNotIn("error", r["summary"]["by_severity"])
        r = self.check(ezdxf.new(units=4))
        self.assertIn("no_usable_linear_dimensions", codes(r))
        self.assertEqual(r["status"], "review")

    def test_nonplanar_and_radial_dimensions_are_not_linear(self):
        doc, g = chain()
        m = doc.modelspace()
        first = m.query("DIMENSION").first
        first.dxf.defpoint2 = (0, 0, 2)
        m.add_radius_dim((0, 0), radius=4, angle=0).render()
        r = self.check(doc, g)
        self.assertEqual(r["summary"]["excluded_types"], {"radius": 1})
        self.assertIn("unusable_dimension", codes(r))
        self.assertIn("incompatible_dimension", codes(r))
        self.assertEqual(r["summary"]["matched"], 2)


def long_chain(count, *, nominal_step=10.):
    """Shared, constant rendered label to isolate chain cost from rendering."""
    doc = ezdxf.new("R2018", units=4)
    m = doc.modelspace()
    block = doc.blocks.new("*D300")
    block.add_text("10")
    g = group({str(i): [10 * i, 0] for i in range(count + 1)}, datum="0")
    for i in range(count):
        a = i * 10
        attrs = dict(geometry=block.name, dimtype=32, defpoint=(a, 3),
                     defpoint2=(a, 0), defpoint3=(a + 10, 0))
        d = m.new_entity("DIMENSION", dxfattribs=attrs)
        g["dimensions"].append({"id": f"d{i}", "from": str(i), "to": str(i + 1),
                                 "role": "driving", "value_mm": nominal_step, "handle": d.dxf.handle})
    add(doc, g, "0", str(count), role="reference", label="overall")
    return doc, g


class NetworksAndLimits(Readback):
    def test_opposite_subtolerance_offsets_cannot_hide_a_path_mismatch(self):
        doc = ezdxf.new(units=4)
        g = group({k: [10 * i, 0] for i, k in enumerate("ABCD")})
        for a, b in ("AB", "BC", "CD"):
            dim = add(doc, g, a, b, value=10.003, style={"dimdec": 0})
            dim.dxf.defpoint3 = dim.dxf.defpoint3 + (-.003, 0, 0)
        r = self.check(doc, g)
        self.assertEqual(codes(r), {"measurement_path_mismatch"})
        self.assertAlmostEqual(r["findings"][0]["drift_mm"], .018)

    def test_long_nominal_loop_conflict_while_each_native_span_and_total_match(self):
        doc, g = long_chain(1500, nominal_step=10.00001)
        g["dimensions"].reverse()
        r = self.check(doc, g)
        self.assertEqual(r["summary"]["matched"], 1501)
        self.assertEqual(codes(r), {"requirement_chain_conflict", "requirement_path_drift"})
        issue = next(f for f in r["findings"] if f["code"] == "requirement_chain_conflict")
        self.assertAlmostEqual(issue["delta_mm"], -.015, places=7)
        self.assertEqual(issue["dimension"], "overall")
        self.assertEqual(r["summary"]["checks_omitted"], 1245)
        self.assertEqual(r["summary"]["ordered_chains"], 1)
        self.assertEqual(r["status"], "errors")
        self.assertLess(len(json.dumps(r["summary"])), 1024)

    def test_measured_and_nominal_conflict_are_independent_on_a_branch(self):
        doc = ezdxf.new(units=4)
        g = group({k: [i * 10, 0] for i, k in enumerate("ABCDE")})
        for a, b in ("AB", "BC", "CD", "BE"):
            dim = add(doc, g, a, b, style={"dimdec": 0})
            if b != "E":
                dim.dxf.defpoint3 = dim.dxf.defpoint3 + (.004, 0, 0)
        add(doc, g, "D", "A", role="reference")
        r = self.check(doc, g)
        self.assertEqual(r["summary"]["ordered_chains"], 0)
        self.assertEqual(codes(r), {"measured_chain_conflict", "measured_path_drift"})
        issue = next(f for f in r["findings"] if f["code"] == "measured_chain_conflict")
        self.assertAlmostEqual(issue["delta_mm"], -.012, places=7)

    def test_open_path_accumulates_residual_without_declared_total(self):
        doc, g = long_chain(20, nominal_step=9.999)
        last = g["dimensions"].pop()
        doc.modelspace().delete_entity(doc.entitydb[last["handle"]])
        r = self.check(doc, g)
        self.assertEqual(codes(r), {"requirement_path_drift"})
        self.assertAlmostEqual(r["findings"][0]["drift_mm"], .02)

    def test_sample_limits_preserve_late_errors_and_counts(self):
        doc, g = long_chain(350)
        for e in doc.modelspace().query("DIMENSION"):
            e.dxf.text = "manual"
        g["dimensions"][-1].update(required=True, handle="FFFFF")
        r = self.check(doc, g)
        self.assertEqual(len(r["findings"]), 256)
        self.assertEqual(r["summary"]["findings_dropped"], r["summary"]["findings"] - 256)
        self.assertEqual(r["summary"]["by_code"]["dimension_text_override"], 351)
        self.assertEqual(r["findings"][0]["code"], "missing_required_dimension")
        self.assertEqual(r["status"], "errors")

    def test_schema_fails_closed_and_tolerance_does_not_accept_booleans(self):
        doc, g = chain()
        doc = self.reopen(doc)
        e = g["dimensions"][0]
        invalid = [dict(spec(g), approved="true"), dict(spec(g), source="  "),
                   dict(spec(g), tolerance=99), spec(g, g), spec(dict(g, datum="X")),
                   spec(dict(g, angle_deg=float("nan"))), spec(dict(g, points_mm={"A": [1]})),
                   spec(dict(g, dimensions=[])), spec(dict(g, dimensions=[e, e]))]
        for change in ({"value_mm": float("inf")}, {"required": False}, {"role": "maybe"},
                       {"to": "A"}, {"handle": "not-a-handle"}, {"value_mm": True}):
            invalid.append(spec(dict(g, dimensions=[dict(e, **change)])))
        for i, req in enumerate(invalid):
            with self.subTest(i=i), self.assertRaises(ValueError):
                inspect_datums(doc, tolerance_mm=.01, requirements=req)
        for value in (0, -2, True, "1", float("nan"), float("inf")):
            with self.subTest(value=value), self.assertRaises(ValueError):
                inspect_datums(doc, tolerance_mm=value)
            with self.subTest(value=value), self.assertRaises(ValueError):
                inspect_datums(doc, tolerance_mm=.01, mm_per_unit=value)

    def test_duplicate_xdata_is_coverage_gap_not_a_missing_approved_measurement(self):
        doc, g = chain()
        doc.appids.new(dxf.APPID)
        for dim in doc.modelspace().query("DIMENSION"):
            dim.set_xdata(dxf.APPID, [(1000, "AB")])
        g["dimensions"][0].pop("handle")
        r = self.check(doc, g)
        self.assertIn("ambiguous_saturncad_ids", codes(r))
        self.assertNotIn("missing_required_dimension", codes(r))
        self.assertEqual(r["status"], "incomplete")

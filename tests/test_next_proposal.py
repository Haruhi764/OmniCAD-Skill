"""Synthetic, offline proposal tests. No fixtures from an installed CAD system."""
from copy import deepcopy
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf
from ezdxf.fonts import fonts

from saturncad import dimensions, draft_layout, dxf, records, units
from saturncad.dimension_proposal import ProposalError, propose, verify_readback


ROOT = Path(__file__).resolve().parents[1] / ".local/evidence/proposal"


def circle(key, x, y=0, radius=4):
    return dict(id=key, type="circle", layer="PART", source="fixture", center=[x, y], radius=radius)


def line(key, start, end):
    return dict(id=key, type="line", layer="PART", source="fixture", start=start, end=end)


def old_dimension(key="prior", a=-60, b=-20, y=-30):
    return dict(id=key, type="linear_dimension", layer="DIM", source="fixture", angle=0,
                start=[a, y], end=[b, y], base=[a, y + 11], expected=abs(b - a))


def job(*entities):
    font = next((f for f in ("Arial.ttf", "DejaVuSans.ttf", "LiberationSans-Regular.ttf")
                 if fonts.font_manager.has_font(f)), "Arial.ttf")
    specs = list(entities) or [circle("left", 0), circle("right", 60)]
    return dict(version=2, units="mm", title="Proposal", drawing_id="PROP-1", font=font,
                layers={"PART": {"weight": 35}, "DIM": {"weight": 18}}, entities=specs,
                sheet={"size_mm": [420, 297], "scale_denominator": 1, "view_center": [30, 0]},
                drafting={"profile": "mechanical", "paper": "A3", "dimension_layer": "DIM"},
                requirements=[dict(id="R1", scope="required", source="Engineer",
                                   statement="Keep part", entities=[e["id"] for e in specs])])


def request(key="pitch", a="left", b="right", *, first="center", last="center",
            direction="horizontal", value=60, resolution=.01):
    return {"id": key, "intent": "复核已确认特征之间的间距", "direction": direction,
            "from": {"entity": a, "feature": first}, "to": {"entity": b, "feature": last},
            "nominal_mm": value, "resolution_mm": resolution}


def bundle(src, *rows):
    return {"version": 1, "drawing_id": src["drawing_id"], "source": "工程师要求 A-1",
            "manifest_sha256": records.specification_digest(src), "dimensions": list(rows) or [request()]}


class ProposalTests(unittest.TestCase):
    def setUp(self):
        ROOT.mkdir(parents=True, exist_ok=True)
        scratch = TemporaryDirectory(dir=ROOT)
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)

    def run_proposal(self, src, *rows):
        return propose(src, bundle(src, *rows), scratch=self.root)

    def reject(self, code, src, req, **kw):
        before = deepcopy(src)
        existing = set(self.root.iterdir())
        with self.assertRaises(ProposalError) as result:
            propose(src, req, scratch=self.root, **kw)
        self.assertEqual(result.exception.code, code, msg=str(result.exception))
        self.assertFalse({"candidate", "manifest", "changes", "dimensions"} & result.exception.details.keys())
        self.assertEqual(src, before)
        self.assertEqual(set(self.root.iterdir()), existing)
        return result.exception.details

    def test_holes_repeatable_copy_native_and_pending_review(self):
        src = job()
        req = bundle(src)
        before = deepcopy((src, req))
        candidate, evidence = propose(src, req, scratch=self.root)
        self.assertEqual((candidate, evidence), self.run_proposal(src))
        self.assertEqual((src, req), before)
        self.assertEqual(candidate["entities"][:-1], src["entities"])
        self.assertEqual(candidate["requirements"][:-1], src["requirements"])
        self.assertEqual(candidate["drafting"]["style"], {"dimexo": 4.625})
        self.assertEqual(evidence["dimensions"][0]["initial_base"], [0., 11.])
        self.assertEqual(evidence["layout"]["targets"], ["pitch"])
        self.assertTrue(evidence["layout"]["balance_chains"])
        self.assertEqual(evidence["output_manifest_sha256"], records.specification_digest(candidate))
        self.assertTrue(evidence["requires_review"])
        for key in ("approval_verified", "native_association_verified", "release_ready"):
            self.assertIs(evidence[key], False)
        path = self.root / "actual.dxf"
        dxf.save_new(dxf.build(candidate), path)
        doc = ezdxf.readfile(path)
        native = dxf.indexed(doc.modelspace())["pitch"]
        self.assertEqual((len(doc.modelspace()), native.dxftype(), native.dimtype), (3, "DIMENSION", 0))
        self.assertEqual((native.dxf.angle, native.dxf.layer), (0, "DIM"))
        self.assertEqual(tuple(native.dxf.defpoint2), (0., 0., 0.))
        self.assertEqual(tuple(native.dxf.defpoint3), (60., 0., 0.))
        self.assertEqual(native.get_measurement(), 60)
        self.assertEqual(dimensions.cached_linear_measurement(native), 60)
        trace = records.trace(candidate, dxf.audit(doc, candidate), {"dxf": records.digest(path)})
        self.assertTrue(trace["checks_clear"])
        self.assertFalse(trace["candidate_ready"])
        self.assertEqual(trace["blocking_requirements"], ["proposal:pitch"])
        self.assertEqual(trace["requirements"][-1]["state"], "review_needed")
        self.assertEqual(candidate["requirements"][-1]["proposal_sha256"], evidence["requests_sha256"])
        evidence["dimensions"][0]["base"][1] += 100
        self.assertEqual(candidate["entities"][-1]["base"], [0., 11.])
        candidate["entities"][0]["center"][0] = 42
        evidence["dimensions"][0]["witnesses"][0]["entity"] = "other"
        self.assertEqual((src, req), before)

    def test_naive_offset_fails_real_draft_and_audit(self):
        src = job()
        src["entities"].append(old_dimension("gap", 0, 60, 0))
        src["drafting"]["layout"] = {"dimensions": ["gap"], "max_lanes": 3}
        doc = dxf.build(src)
        _, report = draft_layout.plan(src, doc, balance_chains=True)
        self.assertEqual(report["unplaced"][0]["reason"], "no_clear_dimension_lane")
        errors = [f for f in dxf.audit(doc, src)["drafting"]["findings"] if f["severity"] == "A"]
        self.assertEqual([e["check"] for e in errors], ["dimension_extension_collision"] * 2)

    def test_non_horizontal_endpoints_and_native_aligned(self):
        for a, b in (([0, 0], [60, 20]), ([60, 20], [0, 0])):
            src = job(line("edge", a, b))
            req = request("true", "edge", "edge", first="start", last="end",
                          direction="aligned", value=63.25)
            candidate, proof = self.run_proposal(src, req)
            spec = candidate["entities"][-1]
            self.assertEqual(spec["type"], "aligned_dimension")
            self.assertNotIn("angle", spec)
            self.assertNotIn("display", spec)
            self.assertAlmostEqual(spec["expected"], math.hypot(60, 20))
            row = proof["dimensions"][0]
            self.assertEqual(row["native_dimtype"], 1)
            self.assertEqual(row["printed_mm"], 63.25)
            self.assertEqual([r["point"] for r in row["witnesses"]], [a, b])

    def test_global_search_changes_only_new_bases(self):
        src = job(circle("left", 0), circle("right", 60, 20), old_dimension())
        src["drafting"].update(style={"dimexo": 4.625}, layout={"dimensions": ["prior"], "max_lanes": 6})
        with patch.object(draft_layout, "plan", wraps=draft_layout.plan) as planner:
            output, proof = self.run_proposal(src, request(), request("rise", direction="vertical", value=20))
        planner.assert_called_once()
        self.assertIs(planner.call_args.kwargs["balance_chains"], True)
        self.assertEqual(planner.call_args.args[0]["drafting"]["layout"],
                         {"dimensions": ["pitch", "rise"], "leaders": [], "max_lanes": 6})
        self.assertEqual(src["drafting"], output["drafting"])
        self.assertEqual(src["entities"], output["entities"][:-2])
        self.assertEqual(output["entities"][-1]["angle"], 90)
        self.assertTrue(proof["layout"]["search"]["complete"])
        self.assertGreater(proof["layout"]["search"]["alternative_renders"], 0)
        self.assertTrue(any(c["initial_base"] != c["base"] for c in proof["dimensions"]))

    def test_mixed_features_obstacle_and_unknown_font(self):
        src = job(circle("left", 0), line("right", [60, 0], [60, -8]),
                  line("obstacle", [25, 8], [35, 15]))
        row = request(last="start")
        candidate, proof = self.run_proposal(src, row)
        self.assertEqual(candidate["entities"][:-1], src["entities"])
        self.assertEqual(proof["dimensions"][0]["initial_base"], [0., 11.])
        self.assertNotEqual(proof["dimensions"][0]["base"], [0., 11.])
        self.assertEqual(proof["dimensions"][0]["witnesses"][1]["feature"], "start")
        src["font"] = "SaturnCAD-unavailable-font-for-proposal.ttf"
        details = self.reject("layout_infeasible", src, bundle(src, row))
        self.assertIn("annotation_font_unverified", details["reasons"])

    def test_scaling_and_decimal_display(self):
        for model in ("mm", "cm", "m", "in", "ft"):
            with self.subTest(model=model):
                src = job()
                scale = units.MM[model]
                src.update(units=model, display_units="mm")
                for c in src["entities"]:
                    c["radius"] /= scale
                    c["center"][0] /= scale
                src["sheet"].update(view_center=[30 / scale, 0], scale_denominator=2)
                output, proof = self.run_proposal(src)
                self.assertAlmostEqual(output["entities"][-1]["expected"] * scale, 60.)
                self.assertAlmostEqual(proof["dimensions"][0]["initial_base"][1] * scale, 18.)
                self.assertAlmostEqual(proof["dimexo_after_paper_mm"], 2.625)
                self.assertEqual(proof["dimensions"][0]["printed_mm"], 60.)
        src = job()
        src["display_units"] = "in"
        output, proof = self.run_proposal(src)
        self.assertEqual(output["entities"][-1]["dimdec"], 4)
        self.assertAlmostEqual(proof["dimensions"][0]["printed_mm"], 60., delta=.005)

    def test_explicit_layer_and_preserved_style_when_clear(self):
        src = job()
        del src["drafting"]["dimension_layer"]
        self.reject("dimension_layer", src, bundle(src))
        src["sheet"]["scale_denominator"] = 10
        output, proof = propose(src, bundle(src) | {"layer": "DIM"}, scratch=self.root)
        self.assertEqual(output["drafting"], src["drafting"])
        self.assertEqual(proof["dimexo_after_paper_mm"], .625)
        self.assertEqual(output["entities"][-1]["base"], [0., 74.])

    def test_strict_envelope_and_fields(self):
        src = job()
        data = bundle(src)
        for code, extra in [
            ("request_version", {"version": True}), ("target_mismatch", {"drawing_id": "other"}),
            ("target_mismatch", {"manifest_sha256": "0"*64}), ("dimension_layer", {"layer": "BAD"}),
            ("dimension_layer", {"layer": "PART"}), ("source_binding", {"input_sha256": "0"*64}),
            ("request_text", {"source": ""}), ("request_fields", {"approved": True}),
            ("request_count", {"dimensions": []}), ("request_count", {"dimensions": [request()] * 17}),
        ]:
            with self.subTest(code=code):
                self.reject(code, src, data | extra)
        for field in ("id", "intent", "direction", "nominal_mm", "from", "to", "resolution_mm"):
            row = request()
            del row[field]
            self.reject("request_fields", src, bundle(src, row))
        for code, extra in [
            ("request_text", {"intent": "  "}), ("direction", {"direction": "auto"}),
            ("id_conflict", {"id": "LEFT"}), ("request_fields", {"base": [0, 3]}),
            ("request_fields", {"text": "55"}), ("number", {"nominal_mm": True}),
            ("number", {"nominal_mm": math.nan}), ("number", {"resolution_mm": math.inf}),
            ("number", {"resolution_mm": 0}), ("number", {"resolution_mm": "1"}),
            ("request_fields", {"from": {"entity": "left", "feature": "center", "x": 0}}),
            ("feature", {"from": {"entity": "left", "feature": "nearest"}}),
        ]:
            with self.subTest(code=code):
                self.reject(code, src, bundle(src, request() | extra))
        stale = deepcopy(src)
        stale["entities"][0]["radius"] += .000001
        self.reject("target_mismatch", stale, data)

    def test_strict_json_file_no_duplicate_keys_and_bounded(self):
        src = job()
        path = self.root / "requests.json"
        contents = json.dumps(bundle(src))
        path.write_text(contents.replace('"nominal_mm":', '"nominal_mm": 7, "nominal_mm":'), encoding="utf8")
        self.reject("duplicate_json_key", src, path)
        path.write_text(" " * 65536 + contents, encoding="utf8")
        self.reject("request_budget", src, path)

    def test_wrong_witness_geometry_and_value(self):
        src = job()
        for code, row in [
            ("witness_type", request(a="not-found")), ("witness_type", request(first="start")),
            ("coincident_witnesses", request(a="right")), ("unresolved_span", request(direction="vertical")),
            ("nominal_conflict", request(value=60.006)), ("nominal_conflict", request(value=60.02, resolution=1)),
            ("display_precision", request(resolution=1e-9)), ("unresolved_span", request(resolution=150)),
        ]:
            with self.subTest(code=code):
                self.reject(code, src, bundle(src, row))
        src["entities"][1]["center"][0] = 60.004
        output, evidence = self.run_proposal(src)
        self.assertEqual(output["entities"][-1]["expected"], 60.004)
        self.assertEqual(evidence["dimensions"][0]["printed_mm"], 60.)
        self.reject("nominal_conflict", src, bundle(src, request(resolution=.001)))
        # Measured 60.006 is close enough to 60.0049, but the plotted 60.01 isn't.
        src["entities"][1]["center"][0] = 60.006
        self.reject("readback_value", src, bundle(src, request(value=60.0049)))

    def test_rejects_wrong_job_scope_and_invalid_layer_configuration(self):
        for field in ("drafting", "sheet"):
            src = job()
            del src[field]
            self.reject("job_scope", src, bundle(src))
        src = job()
        src["version"] = 1
        self.reject("job_scope", src, bundle(src))
        src = job()
        src["drafting"]["dimension_layer"] = "MISSING"
        self.reject("invalid_manifest", src, bundle(src))

    def test_equivalence_ignores_direction_sign_and_native_form(self):
        src = job(line("edge", [0, 0], [60, 0]), old_dimension(a=60, b=0, y=0))
        for direction in ("horizontal", "aligned"):
            row = request("new", "edge", "edge", first="start", last="end", direction=direction)
            self.reject("equivalent_dimension", src, bundle(src, row))
        src["entities"][1].update(type="aligned_dimension")
        del src["entities"][1]["angle"]
        self.reject("equivalent_dimension", src, bundle(src, row))
        src = job()
        self.reject("equivalent_dimension", src, bundle(src, request(), request("second", "right", "left")))
        self.reject("id_conflict", src, bundle(src, request(), request()))
        src["entities"].append(old_dimension(a=0, b=60))
        self.reject("ambiguous_stations", src, bundle(src))

    def test_known_source_conflicts_precede_any_layout(self):
        src = job(circle("left", 0), circle("right", 60),
                  old_dimension("one", -50, -20), old_dimension("two", -15, 15))
        src["drafting"]["chains"] = [{"id": "broken", "dimensions": ["one", "two"]}]
        with patch.object(draft_layout, "plan") as plan:
            details = self.reject("drawing_check", src, bundle(src))
            self.assertIn("disconnected_witnesses", details["checks"])
            del src["drafting"]["chains"]
            src["entities"][-1]["expected"] = 31
            details = self.reject("drawing_check", src, bundle(src))
            self.assertEqual(details["stage"], "source")
            self.assertIn("two", details["entities"])
            plan.assert_not_called()

    def test_old_dimension_on_wrong_declared_layer_is_not_silently_carried(self):
        old = old_dimension() | {"layer": "PART"}
        src = job(circle("left", 0), circle("right", 60), old)
        src["drafting"]["style"] = {"dimexo": 4.625}
        details = self.reject("drawing_check", src, bundle(src))
        self.assertEqual(details["stage"], "source")
        self.assertIn("dimension_layer", details["checks"])

    def test_network_checks_and_distinct_equal_lengths(self):
        src = job(circle("left", 0), circle("right", 60), circle("third", 120))
        other = request("second", "right", "third")
        total = request("total", b="third", value=120)
        output, _ = self.run_proposal(src, request(), other, total)
        self.assertEqual(len(output["entities"]), 6)
        bad = [request(value=60.004), other | {"nominal_mm": 60.004}, total | {"nominal_mm": 119.996}]
        for order in (bad, bad[::-1]):
            self.reject("nominal_cycle", src, bundle(src, *order))
        src["entities"].append(circle("fourth", 180))
        self.reject("nominal_path", src, bundle(src, *bad[:2], request("end", "third", "fourth", value=60.004)))

    def test_fixed_gap_or_infeasible_batch_returns_nothing(self):
        src = job()
        src["drafting"]["style"] = {"dimexo": .625}
        self.reject("fixed_extension_gap", src, bundle(src))
        del src["drafting"]["style"]
        src["entities"].append(old_dimension())
        self.reject("fixed_extension_gap", src, bundle(src))
        src = job(circle("left", 0), circle("right", 60), circle("third", 120),
                  line("top", [110, 5.5], [130, 5.5]), line("bottom", [110, -5.5], [130, -5.5]))
        src["drafting"]["layout"] = {"max_lanes": 2}
        self.run_proposal(src)
        details = self.reject("layout_infeasible", src, bundle(src, request(), request("next", "right", "third")))
        self.assertEqual(details["search"]["reason"], "no_feasible_combination")
        self.assertFalse(details["search"]["complete"])

    def test_budget_and_solver_result_are_checked(self):
        src = job()
        src["drafting"]["layout"] = {"max_lanes": 40}
        with patch.object(dxf, "build") as build:
            self.reject("layout_budget", src, bundle(src, *[request(str(i)) for i in range(13)]))
            large = job(*[circle(str(i), i) for i in range(2049)])
            self.reject("model_budget", large, bundle(large))
            build.assert_not_called()
        original = draft_layout.plan

        def altered(*args, **kwargs):
            output, report = original(*args, **kwargs)
            if mode == "incomplete":
                report["search"]["complete"] = False
            elif mode == "limited":
                report["balance"]["limited"] = True
            elif mode == "nested":
                report["balance"]["search"] = {"complete": False}
            elif mode == "visits":
                report["search"]["candidate_visits"] = 100000
            elif mode == "withheld":
                report["withheld"] = ["pitch"]
            else:
                output["entities"][0]["radius"] += .000001
            return output, report

        with patch.object(draft_layout, "plan", side_effect=altered):
            for mode in ("incomplete", "limited", "nested", "visits", "withheld", "other"):
                with self.subTest(mode=mode):
                    code = {"other": "layout_scope", "withheld": "layout_infeasible"}.get(mode, "layout_incomplete")
                    self.reject(code, src, bundle(src))

    def test_binding_actual_input_and_replaying_output(self):
        src = job()
        drawing = self.root / "input.dxf"
        path = self.root / "saved.dxf"
        req_path = self.root / "requests.json"
        dxf.save_new(dxf.build(src), drawing)
        source_hash = records.digest(drawing)
        req = bundle(src) | {"input_sha256": source_hash}
        req_path.write_text(json.dumps(req, ensure_ascii=False), encoding="utf-8-sig")
        before = records.digest(req_path)
        self.reject("source_binding", src, bundle(src), drawing=drawing)
        self.reject("source_digest", src, req | {"input_sha256": "0"*64}, drawing=drawing)
        candidate, proof = propose(src, req_path, drawing=drawing, scratch=self.root)
        dxf.save_new(dxf.build(candidate), path)
        output_hash = records.digest(path)
        verified = verify_readback(src, req_path, path, drawing=drawing, scratch=self.root)
        self.assertEqual(verified, proof | {"readback": "provided_dxf", "output_dxf_sha256": output_hash})
        self.assertEqual((records.digest(drawing), records.digest(req_path), records.digest(path)),
                         (source_hash, before, output_hash))

    def test_cross_process_class_order_but_not_class_payload_is_immaterial(self):
        src = job()
        candidate, proof = self.run_proposal(src)
        path = self.root / "rebuilt.dxf"
        dxf.save_new(dxf.build(candidate), path)
        prefix, section = path.read_text(encoding="utf-8").split("  2\nCLASSES\n", 1)
        body, rest = section.split("  0\nENDSEC\n", 1)
        records_ = body.split("  0\nCLASS\n")
        records_[-1], records_[-2] = records_[-2], records_[-1]
        reordered = prefix + "  2\nCLASSES\n" + "  0\nCLASS\n".join(records_) + "  0\nENDSEC\n" + rest
        changed = self.root / "class-order.dxf"
        changed.write_text(reordered, encoding="utf-8", newline="")
        self.assertNotEqual(records.digest(path), records.digest(changed))
        verified = verify_readback(src, bundle(src), changed, scratch=self.root)
        self.assertEqual(proof["dimensions"], verified["dimensions"])
        modified = self.root / "class-field.dxf"
        modified.write_text(reordered.replace("AcDbLayout\n", "AcDbLayoutX\n", 1), encoding="utf8", newline="")
        with self.assertRaises(ProposalError) as caught:
            verify_readback(src, bundle(src), modified, scratch=self.root)
        self.assertEqual(caught.exception.code, "class_records")

    def test_source_changed_during_layout(self):
        src = job()
        path = self.root / "input.dxf"
        dxf.save_new(dxf.build(src), path)
        req = bundle(src) | {"input_sha256": records.digest(path)}
        plan = draft_layout.plan

        def race(*args, **kwargs):
            with path.open("ab") as stream:
                stream.write(b"\n")
            return plan(*args, **kwargs)

        with patch.object(draft_layout, "plan", side_effect=race):
            self.reject("source_digest", src, req, drawing=path)

    def test_actual_source_digest_alone_cannot_authorize_drift(self):
        src = job()
        for field in ("tiny", "paper", "extra"):
            path = self.root / (field + ".dxf")
            doc = dxf.build(src)
            if field == "tiny":
                dxf.indexed(doc.modelspace())["left"].dxf.center = (.00001, 0)
            elif field == "paper":
                doc.layouts.get("SATURNCAD_SHEET").add_line((0, 0), (1, 1))
            else:
                doc.modelspace().add_circle((10, 0), 1)
            dxf.save_new(doc, path)
            details = self.reject("rebuild_mismatch", src, bundle(src) | {"input_sha256": records.digest(path)},
                                  drawing=path)
            self.assertEqual(details["stage"], "source")

    def test_saved_mutations_are_rejected_even_when_span_matches(self):
        src = job(circle("left", 0), circle("right", 60), line("fixed", [-40, -20], [-10, -20]))
        candidate, _ = self.run_proposal(src)
        for kind, code in [("pair", "dimension_witness"), ("reverse", "dimension_witness"),
                           ("original", "original_geometry"), ("fixed", "original_geometry"),
                           ("override", "dimension_type"), ("angle", "dimension_type"),
                           ("cache", "dimension_cache"), ("extra", "model_scope"),
                           ("extension", "missing_extension"),
                           ("layer", "rebuild_mismatch"), ("layout", "rebuild_mismatch")]:
            with self.subTest(kind=kind):
                doc = dxf.build(candidate)
                ids = dxf.indexed(doc.modelspace())
                dim = ids["pitch"]
                if kind == "pair":
                    dim.dxf.defpoint2, dim.dxf.defpoint3 = (0, .0001), (60, .0001)
                elif kind == "reverse":
                    dim.dxf.defpoint2, dim.dxf.defpoint3 = (60, 0), (0, 0)
                elif kind == "original":
                    ids["left"].dxf.radius = 4.000001
                elif kind == "fixed":
                    ids["fixed"].dxf.end = (-10.000001, -20)
                elif kind == "override":
                    dim.dxf.text = "60"
                elif kind == "angle":
                    dim.dxf.angle = 180
                elif kind == "cache":
                    dim.get_geometry_block().query("MTEXT").first.text = "61"
                elif kind == "extension":
                    block = dim.get_geometry_block()
                    extension = next(part for part in block.query("LINE")
                                     if part.dxf.start.x == part.dxf.end.x == 0.)
                    block.delete_entity(extension)
                elif kind == "extra":
                    doc.modelspace().add_line((0, 0), (1, 2))
                elif kind == "layer":
                    doc.layers.get("PART").dxf.color = 1
                else:
                    doc.layouts.get("SATURNCAD_SHEET").query("VIEWPORT").first.dxf.height += .0001
                path = self.root / (kind + ".dxf")
                dxf.save_new(doc, path)
                with self.assertRaises(ProposalError) as caught:
                    verify_readback(src, bundle(src), path, scratch=self.root)
                self.assertEqual(caught.exception.code, code)

    def test_internal_roundtrip_is_real_and_failure_isolated(self):
        src = job()
        save = dxf.save_new

        def shift(doc, path):
            if Path(path).name == "candidate.dxf":
                native = dxf.indexed(doc.modelspace())["pitch"]
                native.dxf.defpoint2, native.dxf.defpoint3 = (0, .001), (60, .001)
            save(doc, path)

        with patch.object(dxf, "save_new", side_effect=shift):
            self.reject("dimension_witness", src, bundle(src))

        def both_writes(doc, path):
            dxf.indexed(doc.modelspace())["right"].dxf.radius += .000001
            save(doc, path)

        with patch.object(dxf, "save_new", side_effect=both_writes):
            self.reject("original_geometry", src, bundle(src))
        with patch.object(dxf, "save_new", side_effect=OSError("disk full")):
            self.reject("invalid_or_unreadable", src, bundle(src))
        malformed = self.root / "broken.dxf"
        malformed.write_bytes(b"bad")
        self.reject("invalid_or_unreadable", src, bundle(src) | {"input_sha256": records.digest(malformed)},
                    drawing=malformed)
        self.assertEqual(malformed.read_bytes(), b"bad")


if __name__ == "__main__":
    unittest.main()

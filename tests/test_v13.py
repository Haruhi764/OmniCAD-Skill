"""Regression coverage for profiles, native dimensions and controlled layout."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from ezdxf.fonts import fonts

from saturncad import acceptance, backend, cli, draft_layout, dxf, manifest, omnigb, oqa, records


FONT = next((name for name in ("Arial.ttf","LiberationSans-Regular.ttf","DejaVuSans.ttf")
             if fonts.font_manager.has_font(name)), "Arial.ttf")


def spec(kind, name, layer="PART", **fields):
    return {"id":name,"type":kind,"layer":layer,"source":"reviewed fixture",**fields}


def rectangle(name, x, y, w, h):
    return spec("polyline",name,points=[[x,y],[x+w,y],[x+w,y+h],[x,y+h]],closed=True)


def linear(name, a, b, y=-8):
    return spec("linear_dimension",name,"DIMS",start=[a,0],end=[b,0],base=[0,y],expected=b-a)


def job(entities, profile="mechanical"):
    return {"version":2,"units":"mm","title":"Drafting fixture","drawing_id":"QA-13",
            "font":FONT,"layers":{"PART":{"weight":35},"DIMS":{"weight":18}},
            "sheet":{"size_mm":[420,297],"view_center":[50,15],"scale_denominator":1},
            "entities":entities,"requirements":[{"id":"proof","scope":"required","source":"fixture",
                "statement":"Retain reviewed entities","entities":[e["id"] for e in entities]}],
            "drafting":{"profile":profile,"paper":"A3","dimension_layer":"DIMS"}}


def codes(audit):
    return {item["check"]:item["severity"] for item in audit["drafting"]["findings"]}


class Profiles(unittest.TestCase):
    def test_catalog_is_loaded_by_profile_and_returns_copies(self):
        mechanical = omnigb.sources("mechanical")
        architectural = omnigb.sources("architecture")
        self.assertIn("GB/T 4458.4-2003",{row["standard"] for row in mechanical})
        self.assertEqual([row["standard"] for row in architectural],["GB/T 50001-2017"])
        mechanical[0]["scope"] = "edited"
        self.assertNotEqual("edited",omnigb.sources("mechanical")[0]["scope"])
        self.assertNotEqual(omnigb.style(job([]))["dimtxt"],omnigb.style(job([],"civil"))["dimtxt"])

    def test_bad_profile_override_and_non_annotation_targets_are_rejected(self):
        work = job([rectangle("wall",0,0,25,15)])
        work["drafting"]["layout"] = {"leaders":["wall"]}
        with self.assertRaises(manifest.InvalidJob):
            manifest.validate(work)
        work["drafting"] = {"profile":"civil","style":{"dimdec":False}}
        with self.assertRaises(manifest.InvalidJob):
            manifest.validate(work)

    def test_bad_paper_and_title_block_are_hard_errors(self):
        work = job([rectangle("work",0,0,80,30)])
        work["drafting"]["paper"] = "A2"
        drawing = dxf.build(work)
        drawing.layouts.get(dxf.LAYOUT).query("TEXT").first.dxf.text = "different"
        audit = dxf.audit(drawing,work)
        self.assertEqual(codes(audit)["declared_paper_size"],"A")
        self.assertEqual(codes(audit)["title_block_contents"],"A")
        self.assertFalse(records.clean(audit))


class DimensionEvidence(unittest.TestCase):
    def test_native_dimension_kinds_styles_and_placements(self):
        work = job([
            spec("aligned_dimension","aligned","DIMS",start=[0,0],end=[30,40],base=[-10,20],expected=50),
            spec("angular_dimension","angle","DIMS",center=[0,0],start=[30,0],end=[0,40],base=[20,20],expected=90),
            spec("radius_dimension","radius","DIMS",center=[60,30],radius=10,angle=15,expected=10),
            spec("diameter_dimension","diameter","DIMS",center=[-30,-20],radius=10,angle=40,expected=20),
        ])
        drawing = dxf.build(work)
        self.assertEqual(dxf.audit(drawing,work)["entity_errors"],{})
        dims = dxf.indexed(drawing.modelspace())
        self.assertEqual([dims[k].dimtype for k in ("aligned","angle","radius","diameter")],[1,5,4,3])
        dims["aligned"].dxf.defpoint += (0,9,0)
        dims["diameter"].dxf.text = "20"
        settings = dims["radius"].override()
        settings.update({"dimdec":7})
        settings.commit()
        self.assertIn("dimension line placement",dxf.audit(drawing,work)["entity_errors"]["aligned"])
        self.assertIn("dimension measurement or override",dxf.audit(drawing,work)["entity_errors"]["diameter"])
        self.assertIn("dimdec",dxf.audit(drawing,work)["entity_errors"]["radius"])

    def test_chain_true_total_reordered_and_missing(self):
        work = job([linear("one",0,30),linear("two",30,70),linear("total",0,70,-20)])
        work["drafting"]["chains"] = [{"id":"main","dimensions":["one","two"],"total":"total"}]
        drawing = dxf.build(work)
        self.assertTrue(records.clean(dxf.audit(drawing,work)))
        work["drafting"]["chains"][0]["dimensions"].reverse()
        self.assertEqual(codes(dxf.audit(drawing,work))["disconnected_witnesses"],"A")
        work["drafting"]["required_dimensions"] = ["two"]
        drawing.modelspace().delete_entity(dxf.indexed(drawing.modelspace())["two"])
        errors = codes(dxf.audit(drawing,work))
        self.assertEqual(errors["missing_required_dimension"],"A")
        self.assertEqual(errors["chain_missing_dimension"],"A")

    def test_units_change_graphical_size_and_display_independently(self):
        work = job([linear("one",0,30)])
        work["units"] = "cm"
        work["display_units"] = "mm"
        work["drafting"]["style"] = {"dimtxt":3,"dimdec":3}
        doc = dxf.build(work)
        entity = dxf.indexed(doc.modelspace())["one"]
        self.assertAlmostEqual(entity.override().get("dimtxt"),.3)
        self.assertEqual(entity.override().get("dimlfac"),10)
        self.assertEqual(entity.get_measurement(),30)
        entity.dxf.text = "300.0"
        result = acceptance._check_dimensions(doc,.005)
        self.assertEqual(result["state"],"passed")
        entity.dxf.text = "30.0"
        self.assertEqual(acceptance._check_dimensions(doc,.005)["state"],"failed")


class LayoutEvidence(unittest.TestCase):
    def test_lanes_adjust_only_authorized_dimension_bases(self):
        work = job([rectangle("part",0,0,100,20),linear("short",0,18),linear("long",0,100)])
        work["drafting"]["layout"] = {"dimensions":["short","long"]}
        baseline = deepcopy(work)
        self.assertEqual(codes(dxf.audit(dxf.build(work),work))["dimension_lines_cross_or_overlap"],"B")
        planned,evidence = draft_layout.plan(work,dxf.build(work))
        self.assertEqual(work,baseline)
        self.assertEqual(evidence["unplaced"],[])
        self.assertEqual({row["id"] for row in evidence["changes"]},{"long"})
        self.assertEqual(baseline["entities"][0],planned["entities"][0])
        self.assertEqual([row.get("expected") for row in work["entities"]],
                         [row.get("expected") for row in planned["entities"]])
        findings = codes(dxf.audit(dxf.build(planned),planned))
        self.assertNotIn("annotation_overlap",findings)
        self.assertNotIn("dimension_lines_cross_or_overlap",findings)

    def test_font_not_available_is_reported_and_never_passes_as_measured(self):
        work = job([linear("one",0,20)])
        work["font"] = "saturncad-test-absent.ttf"
        work["drafting"]["layout"] = {"dimensions":["one"]}
        drawing = dxf.build(work)
        planned,evidence = draft_layout.plan(work,drawing)
        self.assertEqual(work,planned)
        self.assertTrue(evidence["font_findings"])
        self.assertEqual(codes(dxf.audit(drawing,work))["annotation_font"],"C")

    def test_text_intersects_critical_geometry_and_oqa_reports_hard_gate(self):
        work = job([spec("line","line",start=[10,0],end=[10,30]),
                    spec("text","label",text="Crossing",height=4,insert=[5,13])])
        work["drafting"]["critical_layers"] = ["PART"]
        drawing = dxf.build(work)
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp)/"native.dxf"
            dxf.save_new(drawing,target)
            quality = oqa.inspect(target,job=work)
        rows = {row["check"]:row for row in quality["rows"]}
        self.assertEqual(rows["drafting:A"]["state"],"failed")
        self.assertEqual(rows["drafting:C"]["state"],"unverified")

    def test_reviewed_flow_direction_and_label_containment(self):
        work = job([rectangle("raw",0,0,30,20),rectangle("next",65,0,32,20),
                    spec("leader","wire",points=[[65,10],[30,10]],arrow=True),
                    spec("text","label",text="Pack",height=3,insert=[70,10])],"food-process")
        work["drafting"]["flow"] = [{"from":"raw","to":"next","connector":"wire","label":"label"}]
        self.assertTrue(records.clean(dxf.audit(dxf.build(work),work)))
        work["entities"][2]["points"].reverse()
        work["entities"][3]["insert"] = [100,10]
        errors = codes(dxf.audit(dxf.build(work),work))
        self.assertEqual(errors["flow_endpoint_or_direction"],"A")
        self.assertEqual(errors["flow_label_outside_node"],"A")

    def test_layout_cli_holds_original_and_exports_only_a_clear_plan(self):
        work = job([rectangle("part",0,0,100,20),linear("short",0,18),linear("long",0,100)])
        work["drafting"]["layout"] = {"dimensions":["short","long"]}
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            seed,planned,report = [folder/f"{name}.json" for name in ("seed","planned","report")]
            records.write_json(seed,work)
            original_hash = records.digest(seed)
            _,code = cli.run(cli.parser().parse_args(["draft-layout",str(seed),str(planned),"--report",str(report)]))
            self.assertEqual(code,0)
            self.assertEqual(records.digest(seed),original_hash)
            self.assertTrue(json.loads(report.read_text(encoding="utf-8"))["checks_clear"])
            self.assertEqual(manifest.load(planned)["entities"][0],work["entities"][0])

    def test_open_leader_reroutes_around_text_without_editing_endpoints(self):
        work = job([spec("leader","lead",points=[[0,0],[50,0]]),
                    spec("text","label",insert=[10,-2],height=4,text="Do not cross")])
        work["drafting"]["layout"] = {"leaders":["lead"]}
        planned,evidence = draft_layout.plan(work,dxf.build(work))
        self.assertEqual(evidence["unplaced"],[])
        self.assertEqual([row["id"] for row in evidence["changes"]],["lead"])
        self.assertEqual(planned["entities"][0]["points"][::len(planned["entities"][0]["points"])-1],
                         [[0,0],[50,0]])
        self.assertEqual(planned["entities"][1],work["entities"][1])


class SaveProxyEvidence(unittest.TestCase):
    @patch("saturncad.backend.time.sleep")
    def test_stale_save_method_lookup_rebinds_and_writes_once(self, delay):
        class Stale:
            @property
            def SaveAs(self):
                raise AttributeError("stale SaveAs")

        active_doc = Mock()
        rebind = Mock(return_value=active_doc)
        with self.assertLogs(level="WARNING"):
            backend.save_as(Stale(),Path("drawing.dwg"),64,rebind=rebind)
        rebind.assert_called_once()
        delay.assert_called_once()
        active_doc.SaveAs.assert_called_once_with("drawing.dwg",64)

    def test_exception_during_save_itself_does_not_rebind_or_repeat(self):
        error = AttributeError("SaveAs invocation failed after dispatch")
        document = Mock()
        document.SaveAs.side_effect = error
        rebind = Mock()
        with self.assertRaises(AttributeError) as seen:
            backend.save_as(document,Path("drawing.dwg"),64,rebind=rebind)
        self.assertIs(seen.exception,error)
        rebind.assert_not_called()
        document.SaveAs.assert_called_once()

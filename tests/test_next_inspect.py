"""A model-space report is for direct inspection, never release authority."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import ezdxf

from saturncad import cli, inspection, records, dxf
from test_v13 import job, linear


class ReadbackTests(unittest.TestCase):
    def setUp(self):
        td=TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.input=Path(td.name)/"办公区.dxf"
        self.report=Path(td.name)/"核查.json"
        self.doc=ezdxf.new(units=4)
        self.inspect=inspection.inspect_drawing

    def test_propose_sheet_immutable_and_keep_original_when_reproducing(self):
        from test_next_sheet_choice import job as drawing_job, outline
        spec=drawing_job(outline(340,190))
        file=self.input.with_suffix(".json")
        file.write_text(json.dumps(spec),encoding="utf-8")
        args=cli.parser().parse_args(["sheet-choice",str(file),"--family","ISO",
             "--paper","A3","--scale","1","--report",str(self.report)])
        output,rc=cli.run(args)
        self.assertEqual(rc,0)
        self.assertTrue(output["review_required"])
        self.assertEqual(output["choices"][0]["paper"],"ISO A3")
        self.assertEqual(json.loads(file.read_text()),spec)
        with self.assertRaises(ValueError):
            cli.run(args)
        file.write_text(json.dumps({**spec,"mode":"reproduction"}))
        args.report=file.parent/"preserve.json"
        self.assertEqual(cli.run(args)[1],2)
        self.assertFalse(json.loads(args.report.read_text())["drawing_accepted"])

    def test_openings_is_an_explicit_hypothesis(self):
        line=self.doc.modelspace().add_line((0,0),(4000,0))
        self.doc.modelspace().add_line((0,200),(4000,200))
        self.doc.saveas(self.input)
        args=cli.parser().parse_args(["inspect-engineering",str(self.input),
            "--openings","--changed-handle",line.dxf.handle,"--tolerance-mm","0.01",
            "--report",str(self.report)])
        summary,rc=cli.run(args)
        self.assertEqual(rc,0)
        evidence=json.loads(self.report.read_text(encoding="utf-8"))["openings"]
        self.assertTrue(evidence["requires_review"])
        self.assertIn("opening_candidates",summary)
        self.assertFalse(summary["approval"])

    def test_circular_tables_are_not_evidence_of_drilled_holes(self):
        handles=[self.doc.modelspace().add_circle((x,y),720).dxf.handle
                 for x in (0,3680) for y in (0,2830)]
        self.doc.saveas(self.input)
        args=cli.parser().parse_args(["inspect-engineering",str(self.input),
            "--changed-handle",handles[0],"--tolerance-mm","0.01","--report",str(self.report)])
        digest=records.digest(self.input)
        summary,rc=cli.run(args)
        self.assertEqual(rc,0)
        self.assertFalse(summary["approval"])
        self.assertEqual(summary["features"]["geometric_patterns"],{"circle_array":1})
        self.assertFalse(summary["features"]["functional_roles_verified"])
        self.assertEqual(summary["impact"]["peer_handles"],3)
        self.assertEqual(summary["sha256"],digest)
        self.assertEqual(records.digest(self.input),digest)
        detail=json.loads(self.report.read_text(encoding="utf8"))
        self.assertEqual(detail["summary"],summary)
        self.assertIn("hole_function_unverified",detail["semantics"]["features"][0]["uncertainties"])
        with self.assertRaises(ValueError):
            cli.run(args)

    def test_unit_budget_and_unknown_handle_are_not_passes(self):
        self.doc.units=0
        self.doc.modelspace().add_line((0,0),(2,0))
        self.doc.modelspace().add_line((2,0),(2,3))
        self.doc.saveas(self.input)
        with self.assertRaises(ValueError):
            self.inspect(self.input)
        partial=self.inspect(self.input,tolerance_mm=.01)
        self.assertIn("unknown_units",partial["summary"]["limitations"])
        tiny=self.inspect(self.input,tolerance_mm=.01,mm_per_unit=1000,max_entities=1)
        self.assertEqual(tiny["summary"]["state"],"incomplete")
        self.assertIsNone(tiny["semantics"])
        with self.assertRaisesRegex(ValueError,"pre-change"):
            self.inspect(self.input,tolerance_mm=.01,mm_per_unit=1000,changed_handles=["BEEF"])

    def test_critical_chain_is_bound_to_the_file(self):
        work=job([linear("D1",0,120)])
        doc=dxf.build(work)
        dxf.indexed(doc.modelspace())["D1"].dxf.defpoint3=(125,0)
        dxf.save_new(doc,self.input)
        report=self.inspect(self.input,job=work)
        self.assertEqual(report["summary"]["state"],"failed")
        self.assertIn("manifest_error",report["summary"]["blockers"])
        with self.assertRaisesRegex(ValueError,"resolution"):
            self.inspect(self.input,job=work,tolerance_mm=90)
        with self.assertRaisesRegex(ValueError,"conflicts"):
            self.inspect(self.input,job=work,mm_per_unit=25.4)

    def test_different_measurements_of_source_file_are_rejected(self):
        self.doc.modelspace().add_line((0,0),(2,0))
        self.doc.saveas(self.input)
        with patch.object(records,"digest",side_effect=["a","b"]),self.assertRaisesRegex(ValueError,"changed"):
            self.inspect(self.input,tolerance_mm=.01)

    def test_explicit_closed_boundary_layer(self):
        self.doc.layers.new("SHELL")
        self.doc.modelspace().add_line((0,0),(2,0),dxfattribs={"layer":"SHELL"})
        self.doc.saveas(self.input)
        report=self.inspect(self.input,tolerance_mm=.01,boundary_layers=["SHELL"])
        self.assertIn("topology_error",report["summary"]["blockers"])

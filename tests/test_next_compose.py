"""Fault-inject across an entire annotation transaction without AutoCAD."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from unittest.mock import patch
from contextlib import redirect_stdout
import io

import ezdxf
from saturncad import cli, composition, draft_layout, dxf, records
from test_next_curved_flow import through, link
from test_next_proposal import job as holes, bundle
from test_v13 import job, rectangle, linear
from examples.engineering.alignment import irregular, ground_truth


class Composition(unittest.TestCase):
    def setUp(self):
        folder=TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root=Path(folder.name)
        self.job=self.root/"尺寸.json"
        self.out=self.root/"候选"
        self.final=self.out/"candidate.dxf"
        self.review=self.out/"_INTERNAL_REVIEW"
        self.original=job(through(),"food-process")
        self.original["drafting"].update(flow=[link(),link(b="middle",wire="v")],
                                         layout={"leaders":["w"]})

    def invoke(self, content=None, *args):
        records.write_json(self.job,self.original if content is None else content)
        stream=io.StringIO()
        with redirect_stdout(stream):
            result=cli.main(["compose",str(self.job),str(self.out),*args])
        return result,json.loads(stream.getvalue())

    def withheld(self,status,reason):
        code,r=status
        self.assertEqual(code,2)
        self.assertEqual(r["status"],"withheld")
        self.assertIn(reason,r["reason"])
        self.assertFalse(self.final.exists())
        self.assertTrue((self.review/"failure.json").is_file())
        self.assertFalse(r["approval"])

    def test_flow_cli_repairs_real_obstruction(self):
        code,r=self.invoke()
        self.assertEqual(code,0)
        self.assertFalse(r["approval"])
        self.assertEqual(r["human_review"],"required")
        self.assertFalse(r["before"]["clean"])
        self.assertEqual(r["before"]["findings"]["A.flow_through_node"],1)
        self.assertTrue(r["after"]["clean"])
        self.assertEqual(r["scope"]["changed"],["Model:w"])
        self.assertFalse(r["native_execution"])
        self.assertEqual(r["dxf_sha256"],records.digest(self.final))
        self.assertEqual(r["job_sha256"],records.digest(self.review/"job.json"))
        self.assertEqual(self.original,cli.json_input(self.job))
        with self.assertRaises(FileExistsError):
            composition.compose(self.job,self.out)
        self.assertEqual(r["dxf_sha256"],records.digest(self.final))

    def test_failed_regeneration_keeps_only_internal_evidence(self):
        broken={"counts":{"differing":1},"matches":False}
        with patch("saturncad.reflow.compare_saved",return_value=broken):
            self.withheld(self.invoke(irregular()),"dimension_regeneration")
        self.assertEqual(cli.json_input(self.review/"regeneration.json"),broken)

    def test_new_annotation_requires_matching_contract(self):
        data=holes()
        request=self.root/"尺寸要求.json"
        records.write_json(request,bundle(data))
        code,r=self.invoke(data,"--request",str(request))
        self.assertEqual(code,0,r)
        self.assertTrue((self.review/"rebind.json").is_file())
        self.assertFalse(r["approval"])
        self.assertEqual(len(ezdxf.readfile(self.final).modelspace().query("DIMENSION")),1)

    def test_invalid_request_cannot_create_artifact(self):
        data=holes()
        request=self.root/"ref.json"
        records.write_json(request,bundle(data)|{"manifest_sha256":"0"*64})
        code,r=self.invoke(data,"--request",str(request))
        self.assertEqual((code,r["status"]),(2,"withheld"))
        self.assertFalse(self.final.exists())

    def test_joint_balance_reopened_artifact(self):
        code,r=self.invoke(irregular(),"--balance-chains")
        self.assertEqual(code,0,r)
        a=ground_truth(self.review/"before.dxf")
        b=ground_truth(self.final)
        self.assertEqual((a["breaks"],b["breaks"]),(15,0))
        self.assertEqual(a["witness_x"],b["witness_x"])
        self.assertGreater(r["changes"],1)

    def test_tick_between_validation_and_publication(self):
        real=composition._metadata
        def colliding(path,payload):
            proof=real(path,payload)
            if path.name=="checks.json":
                self.final.write_bytes(b"other session")
            return proof
        records.write_json(self.job,self.original)
        with patch.object(composition,"_metadata",colliding),self.assertRaises(FileExistsError):
            composition.compose(self.job,self.out)
        self.assertEqual(self.final.read_bytes(),b"other session")
        self.assertTrue((self.review/"pending.dxf").is_file())

    def test_changed_source(self):
        real=draft_layout.plan
        def changed(*a,**kw):
            self.job.write_text("{}",encoding="utf-8")
            return real(*a,**kw)
        with patch.object(draft_layout,"plan",changed):
            self.withheld(self.invoke(),"input_changed")

    def test_staged_bytes_changed_at_handoff(self):
        real=composition._metadata
        def changed(path,payload):
            proof=real(path,payload)
            if path.name=="checks.json":
                (self.review/"pending.dxf").write_bytes(b"bad")
            return proof
        with patch.object(composition,"_metadata",changed):
            self.withheld(self.invoke(),"staged_output_changed")

    def test_equipment_relocated_without_permission(self):
        real=draft_layout.plan
        def changed(*a,**kw):
            work,log=real(*a,**kw)
            work["entities"][0]["points"][0][1]=.01
            return work,log
        with patch.object(draft_layout,"plan",changed):
            self.withheld(self.invoke(),"unapproved_manifest_change")

    def test_serializer_cannot_silently_relocate_equipment(self):
        real=dxf.save_new
        def changed(doc,path):
            if path.name=="pending.dxf":
                doc.modelspace()[0].translate(.001,0,0)
            return real(doc,path)
        with patch.object(dxf,"save_new",changed):
            self.withheld(self.invoke(),"unexpected_drawing_change")

    def test_transfer_warning_not_an_improvement(self):
        def mock(key):
            return {"drafting":{"findings":[{"severity":"B","check":"collision","id":key}]}}
        self.assertEqual(composition._findings(mock("A")),composition._findings(mock("B")))
        self.assertNotEqual(composition._identities(mock("A")),composition._identities(mock("B")))

    def test_no_redraw_when_no_change(self):
        w=job([rectangle("rect",0,0,20,10)])
        with patch.object(dxf,"build",wraps=dxf.build) as build:
            code,r=self.invoke(w)
        self.assertEqual((code,r["changes"],build.call_count),(0,0,1))
        self.assertEqual(r["dxf_sha256"],r["before_sha256"])

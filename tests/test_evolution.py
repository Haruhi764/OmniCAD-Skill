"""Counterexamples for workflow gates and reported production cases."""
from math import sin, cos, radians, tau
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import ezdxf

from saturncad import backend, dxf, records, supervisor
from test_v13 import job, spec


class Busy(Exception):
    hresult = -2147418111


class EvolutionTests(TestCase):
    @patch("saturncad.backend.time.sleep")
    def test_readiness_can_survive_multiple_busy_reads_without_reopening(self, sleep):
        path = Path("sample.dxf")
        target = SimpleNamespace(FullName=str(path.resolve()), ModelSpace=SimpleNamespace(Count=2))
        open_document = Mock()
        docs = SimpleNamespace(Count=1, Item=lambda i: target, Open=open_document)

        class Session:
            def __init__(self):
                self.reads = 0

            @property
            def Documents(self):
                self.reads += 1
                if 2 <= self.reads <= 4:
                    raise Busy()
                return docs

            @property
            def ActiveDocument(self):
                raise Busy()

        self.assertIs(backend.open_exact(Session(), path), target)
        open_document.assert_called_once()

    def test_classification_survives_causal_context(self):
        try:
            raise Busy()
        except Busy as exc:
            err = RuntimeError("Could not bind exact document")
            err.__cause__ = exc
        self.assertEqual(supervisor.classify(err), "busy")

    def test_rotated_parallel_labels_use_oriented_bounds(self):
        drawing = ezdxf.new()
        m = drawing.modelspace()
        angle = radians(30)
        m1 = m.add_text("SEE NOTE 6", dxfattribs={"height": 1, "rotation": 30})
        m2 = m.add_text("SEE NOTE 6", dxfattribs={"height": 1, "rotation": 30})
        m2.dxf.insert = (-sin(angle)*2, cos(angle)*2)
        self.assertEqual(dxf.text_collisions({"first":m1,"second":m2},.01), [])
        m2.dxf.insert = (-sin(angle)*.4, cos(angle)*.4)
        self.assertEqual(dxf.text_collisions({"first":m1,"second":m2},.01), [["first","second"]])
        work=job([spec("text","first",insert=[0,0],text="SEE NOTE 6",height=1,rotation=30),
                  spec("text","second",insert=[-sin(angle)*2,cos(angle)*2],
                       text="SEE NOTE 6",height=1,rotation=30)])
        self.assertNotIn("annotation_overlap",
                         {entry["check"] for entry in dxf.audit(dxf.build(work),work)["drafting"]["findings"]})

    def test_serialized_full_ellipse_survives_validation_draw_and_audit(self):
        work = job([spec("ellipse", "loop", center=[5,5], major_axis=[3,0], ratio=.5,
                         end_param=round(tau,8))])
        drawing = dxf.build(work)
        self.assertEqual(drawing.modelspace().query("ELLIPSE").first.dxf.end_param, tau)
        self.assertEqual(dxf.audit(drawing,work)["entity_errors"], {})

    def test_mleader_compares_all_branches_and_restores_even_on_mismatch(self):
        for frozen_branch in (False,True):
            with self.subTest(frozen_branch=frozen_branch):
                entity=Mock(LeaderCount=2,TextString="Test note",Handle="A1")
                entity.GetLeaderLineIndexes.side_effect=lambda cluster: (6,) if cluster==0 else (2,)
                points={2:[1.,3.,0.,2.,3.,0.],6:[3.,4.,0.,4.,5.,0.]}
                before={i:coords.copy() for i,coords in points.items()}
                entity.GetLeaderLineVertices.side_effect=lambda index: points[index]
                def translate(start,end):
                    for index,coords in points.items():
                        if frozen_branch and index==6:
                            continue
                        for i in range(0,len(coords),3):
                            coords[i] += end-start
                entity.Move.side_effect=translate
                if frozen_branch:
                    with self.assertRaisesRegex(RuntimeError,"translation mismatch"):
                        backend._verify_mleader_move(entity,0.,.5,.5,1e-5)
                else:
                    backend._verify_mleader_move(entity,0.,.5,.5,1e-5)
                entity.GetBoundingBox.assert_not_called()
                self.assertEqual(entity.Move.call_count,2)
                self.assertEqual(points,before)

    def test_curved_profile_preserves_native_bulge_and_rejects_readback_tamper(self):
        work=job([spec("polyline","curb",points=[[0,0],[16,0,.414213562373095],[20,4],[20,9],[0,9]],closed=True)])
        drawing=dxf.build(work)
        profile=drawing.modelspace().query("LWPOLYLINE").first
        self.assertAlmostEqual(profile[1][4],.414213562373095)
        self.assertTrue(records.clean(dxf.audit(drawing,work)))
        profile[1]=(16,0,0,0,-.414213562373095)
        self.assertIn("curb",dxf.audit(drawing,work)["entity_errors"])

    def test_imperial_paper_viewport_has_native_ratio_and_optional_decorations(self):
        work=job([spec("line","shape",start=[0,0],end=[18,0])])
        work["units"]="in"
        work["sheet"]={"size_mm":[431.8,279.4],"paper_units":"in","view_center":[10,0],
                       "scale_denominator":12,"include_frame":False,"include_title_block":False}
        work["drafting"].pop("paper")
        drawing=dxf.build(work)
        sheet=drawing.layouts.get(dxf.LAYOUT)
        viewport=next(e for e in sheet.query("VIEWPORT") if e.dxf.layer==dxf.VIEW_LAYER)
        self.assertEqual(sheet.dxf.plot_paper_units,0)
        self.assertAlmostEqual(viewport.dxf.height/viewport.dxf.view_height,1/12)
        self.assertEqual(len(sheet.query("LWPOLYLINE TEXT")),0)
        self.assertTrue(records.clean(dxf.audit(drawing,work)))
        viewport.dxf.view_height /= 25.4
        self.assertTrue(dxf.check_sheet(drawing,work))

    def test_self_declared_human_review_cannot_authorize(self):
        work = job([spec("line","shape",start=[0,0],end=[10,0])])
        work["requirements"][0]["visual"] = True
        report = dxf.audit(dxf.build(work),work)
        artifacts = {"dxf":"sample"}
        receipt = {"sha256":artifacts,"note":"I signed my output"}
        self.assertFalse(records.trace(work,report,artifacts,{"proof":receipt})["release_ready_by_manifest"])
        receipt["reviewer"] = {"name":"Reviewer","role":"human","independent":True}
        receipt["intent_sha256"] = records.specification_digest(work["requirements"][0])
        self.assertFalse(records.trace(work,report,artifacts,{"proof":receipt})["release_ready_by_manifest"])
        work["requirements"][0]["statement"] = "Check the opposite routing"
        self.assertFalse(records.trace(work,report,artifacts,{"proof":receipt})["release_ready_by_manifest"])
        receipt["intent_sha256"] = records.specification_digest(work["requirements"][0])
        receipt["reviewer"]["independent"] = False
        self.assertFalse(records.trace(work,report,artifacts,{"proof":receipt})["release_ready_by_manifest"])

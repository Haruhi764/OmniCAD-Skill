"""Regression examples from independent RC1 qualification."""
import unittest
from copy import deepcopy

from saturncad import draft_layout, dxf
from test_v13 import job, linear, spec

def ring(lo, hi):
    return [[lo,lo],[hi,lo],[hi,hi],[lo,hi]]

def run_layout(items, dimensions=(), leaders=()):
    work=job(items)
    work["drafting"]["layout"]={"dimensions":list(dimensions),"leaders":list(leaders)}
    drawing=dxf.build(work)
    before=deepcopy(work)
    planned, report=draft_layout.plan(work,drawing)
    assert before==work
    return planned, report, dxf.audit(drawing,work)["drafting"]["findings"]

class IndependentCollisions(unittest.TestCase):
    def test_hatch_nested_and_pattern_regions(self):
        for pattern in ("SOLID","ANSI31"):
            hatch=spec("pattern_hatch","area",pattern=pattern,rings=[ring(-30,30),ring(-20,20),ring(-5,5)])
            for y,blocked in ((25,True),(15,False),(0,True)):
                with self.subTest(pattern=pattern,y=y):
                    wire=spec("leader","wire",points=[[-3,y],[3,y]])
                    _, report, findings=run_layout([hatch,wire],leaders=["wire"])
                    self.assertEqual(bool(report["unplaced"]),blocked)
                    self.assertEqual(any(i["check"]=="annotation_hatch_collision" for i in findings),blocked)

    def test_dimension_label_and_line_inside_hatch(self):
        h=spec("pattern_hatch","area",pattern="SOLID",rings=[ring(-30,30)])
        _,report,findings=run_layout([h,linear("dim",-12,12)],dimensions=["dim"])
        self.assertTrue(report["unplaced"])
        self.assertIn("annotation_hatch_collision",{f["check"] for f in findings})

    def test_curved_edge_and_hole_have_no_artificial_bridge(self):
        import ezdxf
        from ezdxf.math import Vec2
        doc=ezdxf.new()
        h=doc.modelspace().add_hatch()
        h.paths.add_edge_path(flags=1).add_arc((0,0),20,0,360)
        h.paths.add_edge_path(flags=0).add_arc((0,0),10,0,360)
        region=draft_layout.HatchRegion(h,.01)
        for a,b,expected in [((-5,0),(5,0),False),((11,1),(12,3),True),((-24,0),(24,0),True)]:
            self.assertEqual(region.hits(Vec2(a),Vec2(b),.001),expected)
        self.assertEqual(len(h.paths),2)

    def test_extension_crossing_overlap_text_and_witness_contact(self):
        for obstacle,blocked in [
            (spec("line","x",start=[-4,-4],end=[4,-4]),True),
            (spec("line","x",start=[0,-6],end=[0,-3]),True),
            (spec("text","x",insert=[-2,-6],height=2,text="ABCDE"),True),
            (spec("circle","x",center=[0,-4],radius=1.5),True),
            (spec("arc","x",center=[.2,-4],radius=2,start_angle=10,end_angle=170),True),
            (spec("polyline","x",points=[[-3,-4],[2,-4],[4,-5]],closed=False),True),
            (spec("polyline","x",points=[[-3,-4],[0,-4],[3,-5]],closed=False),True),
            (linear("x",-5,5,-4),True),
            (spec("line","x",start=[-3,0],end=[3,0]),False),
        ]:
            with self.subTest(obstacle=obstacle):
                planned,r,f=run_layout([obstacle,linear("dim",0,60)],dimensions=["dim"])
                self.assertEqual(bool(r["changes"] or r["unplaced"]),blocked)
                self.assertEqual(any(i["check"]=="dimension_extension_collision" for i in f),blocked)
                self.assertEqual(planned["entities"][1]["start"],[0,0])


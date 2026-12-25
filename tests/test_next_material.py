"""Analytic references deliberately independent of ezdxf path tessellation."""
from copy import deepcopy
import math
import unittest

import ezdxf
from ezdxf.math import Vec2
from saturncad import draft_layout, dxf, manifest
from test_v13 import job, spec, linear


def circle(r,x=0,y=0):
    b=math.sqrt(2)-1
    return [[x+r,y,b],[x,y+r,b],[x-r,y,b],[x,y-r,b]]


def ring(traces,tol=.01):
    return manifest.validate(dict(job([spec("pattern_hatch","rim",pattern="SOLID",rings=traces)]),
                                  tolerance_mm=tol))


def disk(r,hole=None,center=(0,0),precision=.05):
    doc=ezdxf.new()
    h=doc.modelspace().add_hatch()
    h.paths.add_edge_path(flags=1).add_arc(center,r,0,360)
    if hole is not None:
        h.paths.add_edge_path(flags=0).add_arc(center,hole,0,360)
    return draft_layout.HatchRegion(h,precision)


class Material(unittest.TestCase):
    def test_arc_classification_does_not_depend_on_tessellation_density(self):
        for r in (10,100,1000,10000):
            with self.subTest(radius=r):
                obj=disk(r)
                wrong=[(i,d) for i in range(1,90) for d in (-.015,.015)
                       if obj.contains(Vec2.from_deg_angle(i,r+d),.001)!=(d<0)]
                self.assertEqual(wrong[:3],[])

    def test_hole_on_large_survey_origin_is_an_empty_region(self):
        center=Vec2(1.e9,-8.e8)
        obj=disk(11000,10000,center)
        for theta in range(0,360,3):
            tip=center+Vec2.from_deg_angle(theta,10000.06)
            tail=center+Vec2.from_deg_angle(theta,10000.1)
            self.assertTrue(obj.hits(tip,tail,.001),theta)
            tip=center+Vec2.from_deg_angle(theta,9999.94)
            tail=center+Vec2.from_deg_angle(theta,9999.9)
            self.assertFalse(obj.hits(tip,tail,.001),theta)
        self.assertFalse(obj.hits_box((center-Vec2(100,100),center+Vec2(100,100)),.001))
        self.assertTrue(obj.hits_box((center-Vec2(20000,20000),center+Vec2(20000,20000)),.001))

    def test_close_island_rejected_at_every_edge_length(self):
        for length in (1,10,100,1000):
            with self.subTest(length=length):
                outer=[[0,0],[length,0],[length,1],[0,1]]
                for gap in (.005,.01):
                    with self.assertRaises(manifest.InvalidJob):
                        ring([outer,[[.1,gap],[length-.1,gap],[length-.1,.7],[.1,.7]]])
                ring([outer,[[.1,.011],[length-.1,.011],[length-.1,.7],[.1,.7]]])

    def test_large_radius_rings_need_no_approximation_budget(self):
        outer=circle(200000)
        inner=circle(199999.95)
        model=ring([outer,inner])
        doc=dxf.build(model)
        self.assertEqual(len(doc.modelspace()[0].paths),2)
        self.assertEqual(len(doc.modelspace()[0].paths[0].vertices),4)

    def test_internal_tangency_between_arc_interiors(self):
        for direction in (9,33,45,147,232):
            with self.subTest(theta=direction):
                delta=Vec2.from_deg_angle(direction,64)
                with self.assertRaises(manifest.InvalidJob):
                    ring([circle(100),circle(36,delta.x,delta.y)])
                small=Vec2.from_deg_angle(direction,64-.015)
                ring([circle(100),circle(36,small.x,small.y)])

    def test_clockwise_segment_area_and_two_ends_at_scan_height(self):
        doc=ezdxf.new()
        hatch=doc.modelspace().add_hatch()
        hatch.paths.add_polyline_path([(2,0,-1),(-2,0,0),(0,1,0)],is_closed=True)
        obj=draft_layout.HatchRegion(hatch,.05)
        for x,y,inside in [(0,0,True),(3,0,False),(0,1,False),(.5,-1,True),
                           (-2,0,False),(1,.8,False),(-.5,-1.95,False)]:
            self.assertEqual(obj.contains(Vec2(x,y),.001),inside,(x,y))
        self.assertFalse(obj.hits(Vec2(-3,-2),Vec2(3,-2),.001))  # tangent only
        self.assertTrue(obj.hits(Vec2(-3,-1.999),Vec2(3,-1.999),.0001))

    def test_planner_and_audit_share_analytic_curved_mask(self):
        # At R=1000 a common cubic approximation strays by > 0.2 at 20 degrees.
        p=Vec2.from_deg_angle(20,1000.13)
        q=Vec2.from_deg_angle(20,1000.17)
        work=job([spec("pattern_hatch","rim",pattern="SOLID",rings=[circle(1000)]),
                  spec("leader","wire",points=[list(p),list(q)])])
        work["sheet"].update(scale_denominator=10,view_center=[0,0])
        work["drafting"]["layout"]={"leaders":["wire"]}
        doc=dxf.build(work)
        self.assertEqual(draft_layout.plan(work,doc)[1]["unplaced"],[])
        self.assertNotIn("annotation_hatch_collision",
                         {r["check"] for r in dxf.audit(doc,work)["drafting"]["findings"]})

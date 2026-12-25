"""Physical contacts on declared nodes and curved barriers."""
from math import sqrt
from unittest import TestCase

from saturncad import draft_layout, dxf, manifest, records
from test_v13 import job, linear, rectangle, spec


def inspect(entities,links):
    work=job(entities,"food-process")
    work["drafting"]["flow"]=links
    doc=dxf.build(manifest.validate(work))
    return dxf.audit(doc,work)


def link(a="a",b="b",wire="w"):
    return {"from":a,"to":b,"connector":wire}


def through():
    return [rectangle("a",0,0,20,20),rectangle("b",95,0,20,20),
            spec("leader","w",points=[[95,10],[20,10]],arrow=True),
            rectangle("middle",50,-5,20,30),
            spec("leader","v",points=[[50,18],[20,18]],arrow=True)]


class Routes(TestCase):
    def test_cannot_pass_through_a_third_declared_stage_even_without_edge_crossing(self):
        report=inspect(through(),[link(),link(b="middle",wire="v")])
        self.assertFalse(records.clean(report))
        self.assertTrue(any(item["check"]=="flow_through_node" and item["ids"]==["w","middle"]
                            for item in report["drafting"]["findings"]))

    def test_line_connecting_wrong_sides_drills_through_both_nodes(self):
        work=through()[:3]
        work[-1]["points"]=[[115,10],[0,10]]
        report=inspect(work,[link()])
        self.assertFalse(records.clean(report))
        self.assertEqual(sorted(x["ids"][-1] for x in report["drafting"]["findings"]
                                 if x["check"]=="flow_through_node"),["a","b"])

    def test_router_can_reject_a_bad_direct_route_and_keep_the_ports(self):
        work=job(through(),"food-process")
        work["drafting"].update(flow=[link(),link(b="middle",wire="v")],layout={"leaders":["w"]})
        doc=dxf.build(work)
        planned,evidence=draft_layout.plan(work,doc)
        self.assertFalse(evidence["unplaced"],evidence)
        self.assertTrue(records.clean(dxf.audit(dxf.build(planned),planned)))
        old,new=[j["entities"][2]["points"] for j in (work,planned)]
        self.assertEqual((old[0],old[-1]),(new[0],new[-1]))
        self.assertNotEqual(old,new)
        self.assertTrue(any(y<-5 or y>25 for x,y in new))

    def test_round_node_true_wall_endpoint_not_cubic_approximation(self):
        r=1000
        b=sqrt(2)-1
        a=spec("polyline","a",closed=True,points=[[r,0,b],[0,r,b],[-r,0,b],[0,-r,b]])
        dest=rectangle("b",1200,100,20,400)
        x=sqrt(r*r-325**2)
        leader=spec("leader","w",points=[[1200,325],[x,325]],arrow=True)
        a_job=job([a,dest,leader],"food-process")
        a_job["sheet"].update(scale_denominator=10,view_center=[120,0])
        a_job["drafting"]["flow"]=[link()]
        observed=dxf.audit(dxf.build(a_job),a_job)
        self.assertTrue(records.clean(observed),observed["drafting"])
        leader["points"][1][0]+=.05
        self.assertFalse(records.clean(dxf.audit(dxf.build(a_job),a_job)))

    def test_concave_recess_intersecting_text_without_intersecting_its_corners(self):
        a=rectangle("a",0,0,20,20)
        b=spec("polyline","b",closed=True,points=[[50,0],[100,0],[100,20],[59,20],
                 [59,8],[58,8],[58,20],[50,20]])
        wire=spec("leader","w",points=[[50,4],[20,4]],arrow=True)
        label=spec("text","note",text="Mixing",height=4,insert=[54,11])
        r=inspect([a,b,wire,label],[dict(link(),label="note")])
        self.assertIn("flow_label_outside_node",{f["check"] for f in r["drafting"]["findings"]})

    def test_dimension_line_crossing_an_unrelated_arc_is_visible_on_readback(self):
        work=job([spec("arc","edge",center=[20,-10],radius=5,start_angle=0,end_angle=180),
                  linear("d",0,80,-8)])
        work["drafting"]["layout"]={"dimensions":["d"]}
        doc=dxf.build(work)
        qa=dxf.audit(doc,work)
        self.assertTrue(any(i["check"]=="dimension_line_collision" and i["ids"]==["d","edge"]
                            for i in qa["drafting"]["findings"]))
        planned,result=draft_layout.plan(work,doc)
        self.assertTrue(result["changes"] or result["unplaced"])
        if not result["unplaced"]:
            self.assertTrue(records.clean(dxf.audit(dxf.build(planned),planned)))

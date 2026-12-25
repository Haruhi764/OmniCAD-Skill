"""Independent polygon, tolerance-band and analytic curve counterexamples."""
from math import pi
import unittest
import ezdxf
from ezdxf.math import Vec2
from saturncad.regions import HatchRegion
from saturncad.topology_geometry import Edge


def shell(points, *holes):
    doc = ezdxf.new("R2018")
    hatch = doc.modelspace().add_hatch()
    for index, ring in enumerate((points,*holes)):
        hatch.paths.add_polyline_path(ring,is_closed=True,flags=1 if not index else 0)
    return HatchRegion(hatch,.01)


class WitnessBands(unittest.TestCase):
    def setUp(self):
        self.region = shell([(0,0),(10,0),(10,10),(0,10)],[(4,4),(6,4),(6,6),(4,6)])

    def reversible(self,region,p,q,value=True,t=.01):
        self.assertEqual(region.hits(p,q,t),value)
        self.assertEqual(region.hits(q,p,t),value)

    def test_near_hole_is_not_near_entire_edge(self):
        self.reversible(self.region,(1,6.005),(9,6.005))
        self.reversible(self.region,(0,6.005),(10,6.005))
        self.reversible(self.region,(-1,6.005),(11,6.005))
        self.reversible(self.region,(4.1,6.005),(5.9,6.005),False)

    def test_tiny_segments_keep_clearance_and_positive_overlap(self):
        self.reversible(self.region,(5,.006),(5,.014))
        self.reversible(self.region,(5,.004),(5,.009),False)
        self.reversible(self.region,(5,0),(5.001,0))
        self.reversible(self.region,(1,.015),(9,0))
        self.reversible(self.region,(5,0),(5,0),False)

    def test_three_local_minima_do_not_define_material(self):
        def gap(x):
            return [(x-.2,3),(x+.2,3),(x+.2,5),(x-.2,5)]
        # Endpoints, midpoint and quarter stations are all in tolerance bands.
        region=shell([(0,0),(12,0),(12,10),(0,10)],*(gap(x) for x in [2,4,6,8,10]))
        self.reversible(region,(2,5.005),(10,5.005))
        self.reversible(region,(2,4.995),(10,4.995))

    def test_curved_query_grazes_middle_of_strict_interior(self):
        reg=shell([(0,0),(12,0),(12,10),(0,10)],[(5.75,3),(6.25,3),(6.25,5),(5.75,5)])
        # Arc directed CCW along the underside of a circle.
        radius=4
        c=complex(6,9.005)
        a,b=c-radius,c+radius
        self.assertTrue(reg.hits_curve(Edge(a,b,c,radius,pi),.01))
        self.assertTrue(reg.hits_curve(Edge(b,a,c,radius,-pi),.01))

    def test_complete_shape_touches_box_at_each_vertex(self):
        triangle=shell([(0,1),(1,0),(3,1)])
        self.assertTrue(triangle.hits_box((Vec2(0,0),Vec2(3,6)),.01))
        doc=ezdxf.new()
        h=doc.modelspace().add_hatch()
        h.paths.add_edge_path().add_arc((0,0),5,0,360)
        region=HatchRegion(h,.01)
        self.assertTrue(region.hits_box((Vec2(-6,-6),Vec2(5,26)),.01))
        self.assertFalse(region.hits_box((Vec2(5,-5),Vec2(10,5)),.01))

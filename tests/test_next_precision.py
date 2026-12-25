"""Stress units with exact binary witnesses and high geometric condition numbers."""
from math import isclose
import unittest

import ezdxf
from ezdxf.math import Vec2

from saturncad.primitives import doubled_area
from saturncad.regions import HatchRegion, check_rings
from saturncad.topology_geometry import Edge, contacts
from test_next_material_contact import shell


def disk(radius,phase):
    h=ezdxf.new().modelspace().add_hatch()
    h.paths.add_edge_path().add_arc((0,0), radius,phase,phase+360)
    return HatchRegion(h,.01)


class PrecisionApplications(unittest.TestCase):
    def test_disk_seam_irrelevant_to_coverage(self):
        for phase in (0,45,90,180,270):
            with self.subTest(phase=phase):
                self.assertTrue(disk(16,phase).hits_box((Vec2(-16,-20),Vec2(16,80)),.01))
                self.assertFalse(disk(16,phase).hits_box((Vec2(16,0),Vec2(28,80)),.01))

    def test_cancellation_at_exact_limit(self):
        outline=[(0,0),(30000009,40000012),(29999929,40000072)]
        p=(29999948.96875,39999931.984375)
        before=(p[0]-3,p[1]-4)
        after=(p[0]+3,p[1]+4)
        for seq in (outline,outline[::-1]):
            for start in range(3):
                outer=seq[start:]+seq[:start]
                ring=shell(outer)
                self.assertFalse(ring.contains(p,1/64))
                self.assertFalse(ring.hits(before,after,1/64))
                self.assertTrue(ring.contains((p[0],p[1]+1/2048),1/64))
                with self.assertRaises(ValueError):
                    check_rings([[(x,y,0.) for x,y in path] for path in
                                (outer,[p,(29999948,39999939),(29999942,39999931)])],1/64)

    def test_remote_endpoints_do_not_redefine_tangency(self):
        r=disk(1,0)
        for scale in (1e8,1e10,1e12):
            for x,y in ((-scale,scale),(scale,-scale),(-scale,scale*.25)):
                a,b=(x,.998),(y,.998)
                self.assertTrue(r.hits(a,b,.001))
                self.assertFalse(r.hits((x,1.002),(y,1.002),.001))
                self.assertFalse(r.hits((x,1),(y,1),.001))
                _,points=contacts(Edge(complex(*a),complex(*b)),
                                  Edge(1,1,0j,1,6.283185307179586))
                self.assertEqual(len(points),2)
                for p in points:
                    self.assertAlmostEqual(abs(p),1.,places=13)

    def test_shallow_cap_both_directions(self):
        # Chord 2. Integral of the segment in the high-precision reference.
        for sign in (-1,1):
            area=doubled_area([(1,0,0),(0,0,0),(-1,0,sign*.0001)])
            self.assertTrue(isclose(area,sign*.0002666666672,rel_tol=1e-14))
            self.assertLess(abs(area),.01632993163570095**2)

"""Read persisted witnesses on signed semicircles and mixed paths."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import ezdxf

from saturncad.inspection import inspect_drawing
from saturncad.semantics import infer_features


class ArcWitness(unittest.TestCase):
    def fixture(self, points, *pairs, closed=False, code=4, width=0):
        doc=ezdxf.new("R2018",units=code)
        m=doc.modelspace()
        edge=m.add_lwpolyline(points,format="xyb",close=closed,dxfattribs={"const_width":width})
        for a,b in pairs:
            m.add_linear_dim((0,45),a,b,angle=0 if a[0]!=b[0] else 90).render()
        return doc,edge

    def read(self,doc,edge):
        with TemporaryDirectory() as tmp:
            p=Path(tmp)/"组合边界.dxf"
            doc.saveas(p)
            original=p.read_bytes()
            r=inspect_drawing(p,tolerance_mm=.001,changed_handles=[edge.dxf.handle])
            self.assertEqual(p.read_bytes(),original)
            self.assertFalse(r["summary"]["approval"])
            return r

    def test_lower_or_upper_semicircle_mixed_next_straight_and_chord(self):
        for polarity in (-1,1):
            with self.subTest(sign=polarity):
                doc,e=self.fixture([(0,0,polarity),(10,0,0),(22,0,0)],
                     ((5,-5*polarity),(17,0)),((4,0),(5,5*polarity)))
                old=infer_features(doc,tolerance_mm=.001)
                self.assertEqual(old["dependencies"][0]["handles"],[])
                r=self.read(doc,e)
                a,b=r['semantics']['dependencies']
                self.assertEqual(a["handles"],[e.dxf.handle])
                self.assertFalse(a["association_verified"])
                self.assertEqual([w['matches'][0]['role'] for w in a["witnesses"]],['rim','segment'])
                self.assertEqual(b['handles'],[])
                self.assertEqual(r['semantics']['impact']['direct_dimensions'],[a['dimension']])
                self.assertNotIn("bulged_path_vertices_only",r['summary']['limitations'])

    def test_close_segment_and_long_sweep(self):
        # From (0,0) to (10,0), b=2 has centre (5,-3.75) and radius 6.25.
        doc,e=self.fixture([(10,0,0),(10,10,0),(0,0,2)],
                            ((5,-10),(-1.25,-3.75)),((5,2.5),(11.25,-3.75)),closed=True)
        a,b=self.read(doc,e)['semantics']['dependencies']
        self.assertEqual([w['status'] for w in a["witnesses"]],['unique','unique'])
        self.assertEqual([w['status'] for w in b["witnesses"]],['unmatched','unique'])

    def test_radius_dimension_cannot_attach_to_invisible_complement(self):
        doc,e=self.fixture([(2,0,1),(8,0,0)])
        for angle in (270,90):
            doc.modelspace().add_radius_dim(center=(5,0),radius=3,angle=angle).render()
        a,b=self.read(doc,e)['semantics']['dependencies']
        self.assertEqual(a["handles"],[e.dxf.handle])
        self.assertFalse(b["handles"])

    def test_inches_tolerance_and_vertex_duplicate(self):
        doc,e=self.fixture([(2,0,1),(8,0,0)],((5,-3.00001),(8,0)),((5,-3.0001),(2,0)),code=1)
        a,b=self.read(doc,e)['semantics']['dependencies']
        self.assertEqual([w['status'] for w in a['witnesses']],['unique','unique'])
        self.assertAlmostEqual(a['witnesses'][0]['matches'][0]['error_mm'],.000254)
        self.assertEqual(b['witnesses'][0]['status'],'unmatched')
        self.assertEqual(len(a['witnesses'][1]['matches']),1)

    def test_no_unbounded_approximation_when_radius_unrepresentable_or_path_wide(self):
        for b,width in ((1e-120,0),(1.,3.)):
            with self.subTest(bulge=b,width=width):
                doc,e=self.fixture([(0,0,b),(10,0,0)],((5,-5),(14,0)),width=width)
                r=self.read(doc,e)
                self.assertIn('bulged_path_vertices_only',r['summary']['limitations'])
                self.assertFalse(r['semantics']['dependencies'][0]['handles'])

    def test_no_reclassification_as_a_hole_pattern(self):
        doc,e=self.fixture([(0,0,1),(10,0,1)],((5,-5),(5,5)),closed=True)
        for i in range(1,8):
            doc.modelspace().add_lwpolyline([(i*12,0,1),(i*12+10,0,1)],format='xyb',close=True)
        r=self.read(doc,e)
        self.assertEqual(r['semantics']['summary']['circles'],0)
        self.assertEqual(r['semantics']['dependencies'][0]['handles'],[e.dxf.handle])

"""Geometry, presentation and text react differently to a Regenerate."""
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from math import cos, radians, sin
import unittest

import ezdxf

from saturncad import backend, dimensions, dxf, records
from test_v13 import job, spec
from test_next_mm_dimension import LinearProbe


def round_trip(doc):
    stream=StringIO()
    doc.write(stream)
    return ezdxf.read(StringIO(stream.getvalue()))


def fingerprint(d):
    block=d.get_geometry_block()
    return (tuple(round(v,8) for v in d.dxf.text_midpoint),
            round(d.get_measurement(),8), d.dxf.text,
            tuple((tuple(round(v,8) for v in e.dxf.start),
                   tuple(round(v,8) for v in e.dxf.end)) for e in block.query("LINE")),
            tuple(e.dxf.text for e in block.query("MTEXT")))


def work(angle=90):
    x,y=7400,13900
    u,v=cos(radians(angle)),sin(radians(angle))
    dim=spec("linear_dimension","levels","DIMS",angle=angle,
             start=[x,y],end=[x+3600*u,y+3600*v],
             base=[x-1410*v,y+1410*u],expected=3600)
    w=job([dim])
    w["sheet"].update(scale_denominator=100,view_center=[7400,15000])
    return w


class Reflow(unittest.TestCase):
    def test_serialized_style_and_redrawn_geometry_are_stable(self):
        for angle in (0,30,90,135):
            with self.subTest(angle=angle):
                w=work(angle)
                doc=dxf.build(w)
                first=doc.modelspace().query("DIMENSION")[0]
                fresh=fingerprint(first)
                saved=round_trip(doc)
                d=saved.entitydb[first.dxf.handle]
                self.assertEqual(fresh,fingerprint(d))
                d.override().render()
                self.assertEqual(fresh,fingerprint(d))
                self.assertEqual(d.override().get("dimtad"),0)

    def test_overriding_alignment_with_same_measurement_requires_review(self):
        w=work()
        doc=dxf.build(w)
        d=doc.modelspace().query("DIMENSION")[0]
        before=fingerprint(d)
        s=d.override()
        s["dimtad"]=1
        s.commit()
        self.assertEqual(before,fingerprint(d))
        self.assertIn("dimtad",dimensions.style_errors(w["entities"][0],d,w))
        self.assertFalse(records.clean(dxf.audit(doc,w)))

    def test_same_printed_number_cannot_hide_dynamic_text_loss(self):
        class Literal(LinearProbe):
            TextOverride="<>"
            def Move(self,a,b):
                super().Move(a,b)
                self.TextOverride="3600"
        e=Literal()
        with self.assertRaisesRegex(RuntimeError,"override"):
            backend._verify_scaled_dimension(e,(0,0,0),(.5,0,0),.5,1e-5)
        self.assertEqual(e.moves,[.5,0.])

    def test_position_jump_on_first_update_does_not_become_baseline(self):
        class Reflowing(LinearProbe):
            def Update(self):
                super().Update()
                self.position=-207.5
        e=Reflowing()
        with TemporaryDirectory() as folder:
            path=Path(folder)/"立面.dxf"
            dxf.save_new(dxf.build(work()),path)
            anchor,=backend._seed_labels(path).values()
            self.assertEqual(anchor,(5990.,15700.,0.))
            with self.assertRaisesRegex(RuntimeError,"refresh"):
                backend._verify_scaled_dimension(e,(0,0,0),(.5,0,0),.5,1e-5,seed_position=anchor)
        self.assertEqual(e.moves,[])

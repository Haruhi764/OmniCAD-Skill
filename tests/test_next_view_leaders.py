"""Saved native leader coverage across paper windows. No CAD execution."""
import unittest
from tempfile import TemporaryDirectory
from pathlib import Path

import ezdxf
from ezdxf.math import Vec2
from examples.engineering.imperial import inspection_panel
from saturncad import dxf
from saturncad.detail_views import inspect_views
from saturncad.detail_views_dxf import model_shape
from saturncad.detail_views_geometry import Region


class LeaderViews(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp=TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.path=Path(tmp.name)/'英制.dxf'
        dxf.save_new(dxf.build(inspection_panel()),cls.path)

    def setUp(self):
        self.doc=ezdxf.readfile(self.path)
        self.leaders=list(self.doc.modelspace().query("MULTILEADER"))
        self.star,self.flex=self.leaders[0],self.leaders[2]

    def test_readback_all_branches_projection_and_disclosure(self):
        before=(len(self.doc.entitydb),str(self.doc.entitydb.handles),len(self.doc.blocks))
        result=inspect_views(self.doc,witnesses=[e.dxf.handle for e in self.leaders])
        self.assertEqual(result["summary"]["by_coverage"],{"inside":24})
        self.assertEqual(result["summary"]["by_code"]["leader_proxy_requires_review"],24)
        self.assertFalse(result["plot_verified"])
        self.assertTrue(all(w["range_proof"]=="leader_virtual_strokes_text_anchor"
                        for w in result["witnesses"]))
        self.assertEqual(before,(len(self.doc.entitydb),str(self.doc.entitydb.handles),len(self.doc.blocks)))

    def test_partial_second_branch_and_text_anchor(self):
        shape,_=model_shape(self.star,1.,.001)
        region=Region.rectangle(Vec2(22.,21.5),30.,2.)
        self.assertEqual(region.classify(shape,.001),"partial")
        left_cut=Region.rectangle(Vec2(26.,22.),26.,10.)
        self.assertEqual(left_cut.classify(shape,.001),"partial")
        self.assertTrue(any(p.distance(Vec2(32.01,22.99))<1e-7 for p in shape.points))

    def test_spline_hull_and_clipped_arrow_head(self):
        shape,_=model_shape(self.flex,1.,.001)
        self.assertTrue(any(len(s.control)==4 for s in shape.spans))
        self.assertEqual(Region.rectangle(Vec2(22,27.5),29.,1.1).classify(shape,.001),"partial")
        self.assertEqual(Region.rectangle(Vec2(22,28),29.,5.).classify(shape,.001),"inside")

    def test_required_view_must_fit_all_branches_not_just_label(self):
        layout=self.doc.layouts.get(dxf.LAYOUT)
        vp=next(v for v in layout.query("VIEWPORT") if v.dxf.id>1)
        g=self.star.context.leaders[0]
        g.lines[1].vertices[0]=ezdxf.math.Vec3(444,23,0)
        r=inspect_views(self.doc,witnesses=[{"handle":self.star.dxf.handle,"required_in":[vp.dxf.handle]}])
        self.assertEqual(r['summary']['by_code']['required_witness_not_covered'],1)

    def test_unsupported_variants_never_count_as_visible(self):
        self.star.dxf.is_annotative=1
        self.flex.context.leaders[0].lines[0].breaks=[1]
        self.leaders[3].context.leaders[0].lines=[]
        self.leaders[4].dxf.arrow_head_handle="ABC"
        self.leaders[5].context.leaders[0].lines[0].vertices=[]
        r=inspect_views(self.doc,witnesses=[self.leaders[i].dxf.handle for i in [0,2,3,4,5]])
        self.assertEqual(r['summary']['by_coverage'],{'unknown':5})

    def test_missing_arrow_block_has_no_implicit_side_effect(self):
        self.doc.blocks.delete_block("_CLOSEDFILLED",safe=False)
        with self.assertRaises(ValueError):
            model_shape(self.star,1.,.001)
        self.assertNotIn("_CLOSEDFILLED",self.doc.blocks)

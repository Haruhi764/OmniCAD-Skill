"""Read the engineering output independently of the layout score."""
from copy import deepcopy
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import ezdxf

from saturncad import dxf, draft_layout, records, units
from examples.engineering.alignment import compare, _sample_rail, clamp_rail
from unittest.mock import patch
from ezdxf.fonts import fonts
from test_v13 import job, linear, spec


class Alignment(unittest.TestCase):
    def test_sixteen_unequal_pitches_keep_the_original_witnesses(self):
        with TemporaryDirectory() as td:
            results=compare(Path(td)/"fixture")
            self.assertEqual(results["balanced"]["width_mm"],652)
            self.assertNotEqual(results["balanced"]["sha256"],results["original"]["sha256"])

    def test_portable_example_keeps_all_geometry_and_has_real_glyphs(self):
        original = clamp_rail()
        installed = fonts.font_manager.has_font
        with patch.object(fonts.font_manager, "has_font",
                          side_effect=lambda f: f != original["font"] and installed(f)):
            portable = _sample_rail()
        self.assertNotEqual(original["font"], portable["font"])
        self.assertTrue(installed(portable["font"]))
        doc = dxf.build(deepcopy(portable))
        for data in (original, portable):
            data.pop("font")
            data.pop("title")
        for entity in doc.modelspace().query("TEXT"):
            self.assertIsNone(draft_layout.font_problem(doc, entity))
        for data in (original, portable):
            for item in data["entities"]:
                if item["type"] == "text":
                    item.pop("text")
        self.assertEqual(original, portable)
        with patch.object(fonts.font_manager, "has_font", return_value=False):
            with self.assertRaisesRegex(ValueError, "requires"):
                _sample_rail()

    def chain(self):
        items=[linear(f"a{i}",i*24,24+i*24,y) for i,y in enumerate([-9,-14,-9,-16])]
        items.append(linear("overall",0,96,-29))
        work=job(items)
        keys=[e["id"] for e in items]
        work["drafting"].update(layout=dict(dimensions=keys),
            chains=[dict(id="width",dimensions=keys[:-1],total="overall")])
        return work

    def test_scale_and_unit_covariance(self):
        for unit,scale in (("mm",5),("in",12),("ft",20),("m",100)):
            with self.subTest(unit=unit):
                work=self.chain()
                factor=scale/units.MM[unit]
                work["units"]=unit
                work["display_units"]="mm"
                work["sheet"]["scale_denominator"]=scale
                work["sheet"]["view_center"]=[50*factor,15*factor]
                for e in work["entities"]:
                    for key in ("base","start","end"):
                        e[key]=[x*factor for x in e[key]]
                    e["expected"]*=factor
                before=deepcopy(work)
                out,r=draft_layout.plan(work,dxf.build(work),balance_chains=True)
                self.assertEqual(work,before)
                self.assertTrue(r["balance"]["accepted"],r)
                self.assertTrue(records.clean(dxf.audit(dxf.build(out),out)))
                for e,prior in zip(out["entities"][:-1],before["entities"]):
                    self.assertAlmostEqual(e["base"][1]/factor,-9,places=6)
                    self.assertEqual(e|{"base":prior["base"]},prior)

    def test_rotated_chain_uses_projected_clearance_and_reopens(self):
        work=self.chain()
        u,v=math.cos(.51),math.sin(.51)
        for e in work["entities"]:
            for key in ("start","end","base"):
                x,y=e[key]
                e[key]=[x*u-y*v,x*v+y*u]
            e["angle"]=math.degrees(.51)
        out,r=draft_layout.plan(work,dxf.build(work),balance_chains=True)
        self.assertFalse(r["unplaced"],r)
        with TemporaryDirectory() as td:
            path=Path(td)/"rotated.dxf"
            dxf.save_new(dxf.build(out),path)
            drawing=ezdxf.readfile(path)
            for idx,e in enumerate(drawing.modelspace()):
                p=e.dxf.defpoint
                self.assertAlmostEqual(-p.x*v+p.y*u,-9 if idx<4 else -29,places=6)
                self.assertAlmostEqual(e.get_measurement(),24 if idx<4 else 96)
            self.assertTrue(records.clean(dxf.audit(drawing,out)))

    def test_projected_tee_and_irrelevant_nearby_crossing_are_distinct(self):
        from ezdxf.math import Vec2
        for shift in (0.,1e5,1e9):
            for angle in range(0,180,3):
                u=Vec2.from_deg_angle(angle)
                n=u.orthogonal()
                p=Vec2(shift,shift)+u*72
                edge=(p-n*1,p-n*12,p)
                end=p-n*9
                # Perturbed joint vs a true 0.001 mm internal crossing,
                # much smaller than the 0.01 mm project tolerance.
                joint=(end-u*24,end,None)
                inside=(end-u*24,end+u*.001,None)
                self.assertFalse(draft_layout.stroke_collision(joint,edge,.01))
                self.assertTrue(draft_layout.stroke_collision(inside,edge,.01))

    def test_excluded_total_is_not_moved(self):
        work=self.chain()
        work["drafting"]["layout"]["dimensions"]=list(work["drafting"]["layout"]["dimensions"][:-1])
        out,r=draft_layout.plan(work,dxf.build(work),balance_chains=True)
        self.assertEqual(out,work)
        self.assertEqual(r["balance"]["excluded"],{"width":"outside_move_scope"})

    def test_unavailable_tiers_retain_the_good_nonuniform_arrangement(self):
        work=self.chain()
        work["drafting"]["layout"]["max_lanes"]=1
        # Both pitch offsets are obstructed, yet the original four levels are clear.
        work["entities"].extend([spec("line",k,start=[7,y],end=[7,y+1.])
                                  for k,y in (("a",6.5),("b",-7.5))])
        out,r=draft_layout.plan(work,dxf.build(work),balance_chains=True)
        self.assertFalse(r["unplaced"],r)
        self.assertFalse(r["balance"]["accepted"])
        self.assertEqual(out,work)

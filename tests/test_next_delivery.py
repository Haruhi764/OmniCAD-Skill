"""Mutations after generation: test the file, not the drawing recipe."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import ezdxf

from saturncad import cli, dxf, records
from test_v13 import job, linear, rectangle


class DeliveryMutations(unittest.TestCase):
    def _inspect(self, work, mutate):
        with TemporaryDirectory() as tmp:
            doc = dxf.build(work)
            good=Path(tmp)/"original.dxf"
            dxf.save_new(doc,good)
            audit=dxf.audit(ezdxf.readfile(good),work)
            self.assertTrue(records.clean(audit),audit)
            mutate(doc)
            output=Path(tmp)/"modified.dxf"
            dxf.save_new(doc,output)
            return dxf.audit(ezdxf.readfile(output),work)

    def assertHeld(self, work, mutate):
        result=self._inspect(work,mutate)
        self.assertFalse(records.clean(result),result)

    def test_single_display_digit_is_not_a_modelling_tolerance(self):
        def swap(d):
            e = dxf.indexed(d.modelspace())["dim"]
            list(e.get_geometry_block().query("MTEXT"))[0].text="30.01"
        self.assertHeld(job([linear("dim",0,30)]),swap)

    def test_paper_view_twist_is_a_geometric_change(self):
        def rotate(d):
            vp=next(v for v in d.layouts.get(dxf.LAYOUT).query("VIEWPORT") if v.dxf.layer==dxf.VIEW_LAYER)
            vp.dxf.view_twist_angle=0.6
        self.assertHeld(job([rectangle("footprint",0,0,30,5)]),rotate)

    def test_disappearing_and_locked_geometry(self):
        for attr,value in (("plot",0),("flags",1),("flags",4)):
            with self.subTest(attr=attr,value=value):
                self.assertHeld(job([rectangle("r",0,0,35,10)]),
                                lambda d: d.layers.get("PART").dxf.set(attr,value))

    def test_hidden_entity(self):
        self.assertHeld(job([rectangle("r",0,0,35,10)]),
                        lambda d: dxf.indexed(d.modelspace())["r"].dxf.set("invisible",1))

    def test_nonzero_width_is_not_a_centerline(self):
        self.assertHeld(job([rectangle("r",0,0,35,10)]),
                        lambda d: dxf.indexed(d.modelspace())["r"].dxf.set("const_width",3))

    def test_frame_bow_tie_same_corners(self):
        def twist(d):
            f=next(iter(d.layouts.get(dxf.LAYOUT).query("LWPOLYLINE")))
            p=list(f.get_points("xy"))
            f.set_points([p[i] for i in (0,2,1,3)],format="xy")
        self.assertHeld(job([rectangle("r",0,0,35,10)]),twist)

    def test_paper_without_drafting_also_checks_title(self):
        work=job([rectangle("r",0,0,35,10)])
        del work["drafting"]
        self.assertHeld(work,lambda d: next(iter(d.layouts.get(dxf.LAYOUT).query("TEXT"))).dxf.set("text","OTHER PART"))

    def test_dimension_base_and_style_without_profile(self):
        work=job([linear("d",0,60)])
        del work["drafting"]
        self.assertHeld(work,lambda d: dxf.indexed(d.modelspace())["d"].dxf.set("defpoint",(0,70)))
        def change_units(doc):
            style=dxf.indexed(doc.modelspace())["d"].override()
            style["dimlunit"]=5
            style.commit()
        self.assertHeld(work,change_units)

    def test_checkpoint_is_a_hint_not_substitute_for_actual_readback(self):
        with TemporaryDirectory() as tmp:
            jobfile,result,proof=[Path(tmp)/name for name in ("job.json","sheet.dxf","proof.json")]
            work=job([rectangle("outline",0,0,35,10)])
            records.write_json(jobfile,work)
            args=cli.parser().parse_args(["build",str(jobfile),str(result),"--checkpoint",str(proof)])
            self.assertEqual(cli.run(args)[1],0)
            approved=json.loads(proof.read_text(encoding="utf8"))
            doc=ezdxf.readfile(result)
            dxf.indexed(doc.modelspace())["outline"].translate(200,0,0)
            doc.saveas(result)
            approved["sha256"]=records.digest(result)
            proof.write_text(json.dumps(approved),encoding="utf8")
            with self.assertRaises(ValueError):
                cli.run(args)

    def test_drawing_with_unknown_additional_paper_entity(self):
        self.assertHeld(job([rectangle("r",0,0,35,10)]),
                        lambda d:d.layouts.get(dxf.LAYOUT).add_line((40,30),(220,50)))

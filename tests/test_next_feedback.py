"""Reported public inputs, with negative pairs. No user's project is needed."""
from copy import deepcopy
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
import ezdxf
from saturncad import dimensions, dxf, manifest, records
from test_v13 import job, linear, spec


def inch(value,post=None,mode="architectural"):
    target=dict(linear("D",0,value),dimlunit=mode,dimdec=3)
    if post is not None:
        target["display"]=post
    work=job([target])
    work.update(units="in",display_units="in")
    work.pop("drafting")
    work.pop("sheet")
    return work


class Feedback(TestCase):
    def test_11_only_one_unit_mark_when_architecture_supplies_quotes(self):
        for length,want in [(18,"1'-6\""),(11.5,'11 1/2"'),(6.5,'6 1/2"')]:
            for post,tail in [(None,''),('<>" MIN. (TYP.)',' MIN. (TYP.)'),('<> MIN. (TYP.)',' MIN. (TYP.)')]:
                with self.subTest(inches=length,post=post), TemporaryDirectory() as td:
                    work=inch(length,post)
                    original=deepcopy(work)
                    file=Path(td)/"英制.dxf"
                    dxf.save_new(dxf.build(manifest.validate(work)),file)
                    doc=ezdxf.readfile(file)
                    dim=doc.modelspace()[0]
                    self.assertEqual(dim.dxf.text,"<>")
                    self.assertEqual(dim.get_geometry_block().query("MTEXT").first.plain_text(),want+tail)
                    self.assertEqual(dimensions.cached_linear_measurement(dim),length)
                    self.assertTrue(records.clean(dxf.audit(doc,work)))
                    self.assertEqual(work,original)

    def test_suffix_is_retained_for_decimal_and_fractional_inches(self):
        for mode,display in [("decimal",'6.5" MIN.'),("fractional",'6 1/2" MIN.')]:
            work=inch(6.5,'<>" MIN.',mode)
            e=dxf.build(manifest.validate(work)).modelspace()[0]
            self.assertEqual(e.get_geometry_block().query("MTEXT").first.plain_text(),display)
            self.assertEqual(e.override().get("dimpost"),'<>" MIN.')
            self.assertEqual(dimensions.cached_linear_measurement(e),6.5)

    def test_reject_ambiguous_or_invisible_overrides(self):
        for value in ['<>"" MIN.', '<>\u202e999', '%<Field>% <>', '\u2067<>\u2069']:
            with self.subTest(value=value),self.assertRaises(manifest.InvalidJob):
                manifest.validate(inch(6,value))

    def test_corrupt_feet_and_inch_punctuation_cannot_pass_numeric_qa(self):
        for damaged in ["1'-6\"\"", "1'---6\"", "1'-6 0/2\"", "1'-4 4/2\"", "0'-18\""]:
            with self.subTest(text=damaged):
                work=inch(18)
                doc=dxf.build(work)
                dim=doc.modelspace()[0]
                dim.get_geometry_block().query("MTEXT").first.text=damaged
                self.assertIsNone(dimensions.cached_linear_measurement(dim))
                self.assertIn("D",dxf.audit(doc,work)["entity_errors"])

    def test_12_rotated_stacks_both_directions_and_true_collision(self):
        for angle in (30,-30):
            for step,collision in ((2.,False),(.45,True)):
                a=math.radians(angle)
                work=job([spec("text","A",insert=[0,0],text='28"',height=1,rotation=angle),
                          spec("text","B",insert=[-step*math.sin(a),step*math.cos(a)],
                               text="(SEE NOTE 6)",height=1,rotation=angle)])
                result=dxf.audit(dxf.build(work),work)
                self.assertEqual(bool(result["possible_text_overlaps"]),collision)
                self.assertEqual(any(f["check"]=="annotation_overlap" for f in
                                     result["drafting"]["findings"]),collision)

    def test_12_rounded_ellipse_and_reject_above_serialization_band(self):
        work=job([spec("ellipse","test",center=[0,0],major_axis=[10,0],ratio=.75,end_param=6.28318531)])
        doc=dxf.build(manifest.validate(work))
        self.assertEqual(doc.modelspace()[0].dxf.end_param,math.tau)
        self.assertEqual(dxf.audit(doc,work)["entity_errors"],{})
        work["entities"][0]["end_param"]=math.tau+.0001
        with self.assertRaises(manifest.InvalidJob):
            manifest.validate(work)

    def test_12_legacy_signed_looking_input_cannot_approve_a_drawing(self):
        work=job([linear("D",0,6.)])
        req=work["requirements"][0]
        req.update(visual=True,entities=["D"])
        checked=dxf.audit(dxf.build(work),work)
        self.assertTrue(records.clean(checked))
        state=records.trace(work,checked,{"dxf":"untrusted"},{req["id"]:{"state":"verified",
                            "visual":True,"reviewer":"self","signed":True}})
        self.assertFalse(state["candidate_ready"])
        self.assertFalse(state["release_ready_by_manifest"])
        self.assertEqual(state["blocking_requirements"],[req["id"]])
        self.assertEqual(state["authorization"]["state"],"pending")

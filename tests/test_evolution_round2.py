"""Counterexamples use explicit expected native measurements and geometry."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

import ezdxf

from saturncad import acceptance, dxf, manifest, records, reference_pdf
from test_v13 import job, linear, spec


class Counterexamples(TestCase):
    def test_geometry_revision_cannot_orphan_an_aligned_dimension(self):
        work = job([spec("line","edge",start=[0,0],end=[20,0]),
                    spec("aligned_dimension","span",layer="DIMS",start=[0,0],end=[20,0],
                         base=[0,8],expected=20)])
        drawing=dxf.build(work)
        with TemporaryDirectory() as tmp:
            parent=Path(tmp)
            seed=parent/"seed.dxf"
            dxf.save_new(drawing,seed)
            with self.assertRaisesRegex(ValueError,"dimension remapping"):
                records.revise(work,drawing,seed,{"input_sha256":records.digest(seed),"operations":[
                    {"id":"edge","op":"move","delta":[0,5],"reason":"Move measured edge"}]},parent/"revision")
            self.assertFalse((parent/"revision").exists())

    def test_greedy_pdf_matching_does_not_invent_a_missing_point(self):
        a={"paths":[],"text":[("same",(0.09,0)),("same",(0,0))]}
        b={"paths":[],"text":[("same",(0.05,0)),("same",(0.18,0))]}
        rows=reference_pdf.differences(a,b,(1,0,0,1,0,0),.1)["text"]
        self.assertEqual(rows["matched"],2)
        self.assertEqual(rows["missing"],[])
        self.assertEqual(rows["extra"],[])

    def test_dimension_cache_is_independently_audited(self):
        work=job([linear("width",0,18,-9)])
        drawing=dxf.build(work)
        d=drawing.modelspace().query("DIMENSION").first
        text=d.get_geometry_block().query("MTEXT").first
        text.text="41"
        self.assertEqual(acceptance._check_dimensions(drawing,.001)["state"],"failed")


    def test_hidden_or_unreadable_dimension_label_is_not_accepted(self):
        work = job([linear("width", 0, 18, -9)])
        drawing = dxf.build(work)
        dimension = drawing.modelspace().query("DIMENSION").first
        dimension.dxf.text = " "
        row = acceptance._check_dimensions(drawing, .001)
        self.assertEqual(row["state"], "unverified")
        self.assertIn(dimension.dxf.handle, row["evidence"]["manual_overrides"])

        dimension.dxf.text = "<>"
        dimension.get_geometry_block().query("MTEXT").first.text = "UNAVAILABLE"
        row = acceptance._check_dimensions(drawing, .001)
        self.assertEqual(row["state"], "unverified")
        self.assertIn(dimension.dxf.handle, row["evidence"]["unverified_cache"])
        self.assertIn("dimension display cache", dxf.audit(drawing, work)["entity_errors"]["width"])

    def test_revision_does_not_deliver_unapproved_serialization_loss(self):
        work = job([
            spec("mtext", "label", insert=[4, 10], text=r"Name\PNote", height=2, width=20),
            spec("mtext", "other", insert=[4, 30], text="Other", height=2, width=20),
        ])
        drawing = dxf.build(work)
        untouched = dxf.indexed(drawing.modelspace())["other"]
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            seed = root/"original.dxf"
            dxf.save_new(drawing, seed)
            # TagWriter can strip code 72=1 even when explicitly present. Add
            # the native wire representation to the untouched MTEXT fixture.
            lines = seed.read_text(encoding="utf8").splitlines()
            for index in range(0, len(lines), 2):
                if lines[index].strip() == "5" and lines[index + 1] == untouched.dxf.handle:
                    for marker in range(index + 2, len(lines), 2):
                        if lines[marker].strip() == "71":
                            lines[marker + 2:marker + 2] = [" 72", "1"]
                            break
                    break
            seed.write_text("\n".join(lines) + "\n", encoding="utf8")
            doc = ezdxf.readfile(seed)
            before = records.digest(seed)
            self.assertEqual(dxf.indexed(doc.modelspace())["other"].dxf.get("flow_direction"), 1)
            changes = {"input_sha256": before, "operations": [
                {"id": "label", "op": "set_text", "value": "Revised", "reason": "Approved title change"}]}
            out = root/"revision"
            # Inject the old serializer to retain regression coverage of the
            # readback gate after the specific MTEXT writer defect is repaired.
            def discard_explicit_flow(drawing, stream):
                drawing.write(stream)
            with mock.patch.object(dxf, "write_preserving_mtext", discard_explicit_flow):
                with self.assertRaisesRegex(ValueError, "Revision readback differs"):
                    records.revise(work, doc, seed, changes, out)
            self.assertTrue((out/"revision-candidate.dxf").exists())
            self.assertFalse((out/"revised.dxf").exists())
            self.assertIn("Model:other", (out/"revision-failure.json").read_text(encoding="utf8"))
            self.assertEqual(before, records.digest(seed))

    def test_pdf_reports_nonpainting_text_and_path_operator_differences(self):
        from pypdf import PdfWriter
        from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

        writer = PdfWriter()
        page = writer.add_blank_page(width=150, height=150)
        name = NameObject
        font = DictionaryObject({name("/Type"): name("/Font"), name("/Subtype"): name("/Type1"),
                                 name("/BaseFont"): name("/Helvetica")})
        page[name("/Resources")] = DictionaryObject({
            name("/Font"): DictionaryObject({name("/F1"): font})})
        content = DecodedStreamObject()
        content.set_data(
            b"q BT /F1 10 Tf 0 Tr 5 50 Td (Mark) Tj 3 Tr (OCR) Tj ET Q "
            b"BT /F1 10 Tf 5 70 Td (Glyph) Tj ET "
            b"0 0 80 80 re W n 5 5 m 15 5 l S 1 1 2 2 re f*")
        page[name("/Contents")] = writer._add_object(content)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "operators.pdf"
            writer.write(path)
            profile = reference_pdf.extract(path)["paint_profile"]
        self.assertEqual(profile["text_show_by_render_mode"], {"paint_capable": 2, "nonpainting": 1})
        self.assertEqual(profile["path_records_by_operator"], {"S": 1, "f*": 4})
        self.assertEqual(profile["graphics_operators"], {"W": 1})


class NativeRound2(TestCase):
    def test_full_loop_native_entities_and_corruptions(self):
        ring=[[0,0],[16,0,.414213562373095],[20,4],[20,9],[0,9]]
        work=job([
            spec("pattern_hatch","concrete",pattern="ANSI31",rings=[ring]),
            spec("mtext","notes",insert=[0,36],height=2,width=60,text=r"Item 1\PItem 2",rotation=15),
            spec("mleader","callout",insert=[60,41],text="DETAIL",height=2,arrow_size=1,
                 leader_type="spline",leaders=[{"side":"left","points":[[20,13],[35,23],[44,40]]}]),
            linear("width",0,18,-9) | {"dimlunit":"architectural","dimdec":3},
            linear("offset",25,36.5,-17) | {"dimlunit":"fractional","dimdec":3},
        ])
        work.update(units="in",display_units="in")
        work["sheet"].update(scale_denominator=12,paper_units="in",view_center=[30,15])
        drawing=dxf.build(work)
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/"readback.dxf"
            dxf.save_new(drawing,path)
            readback=ezdxf.readfile(path)
        audit=dxf.audit(readback,work)
        self.assertTrue(records.clean(audit),audit)
        e=dxf.indexed(readback.modelspace())
        self.assertAlmostEqual(e["concrete"].paths[0].vertices[1][2],math.tan(math.pi/8))
        self.assertEqual(e["callout"].dxf.leader_type,2)
        self.assertEqual(e["notes"].plain_text(),"Item 1\nItem 2")
        self.assertIn("1'-6",e["width"].get_geometry_block().query("MTEXT").first.text)
        self.assertIn("11",e["offset"].get_geometry_block().query("MTEXT").first.text)
        self.assertIn("1/2",e["offset"].get_geometry_block().query("MTEXT").first.text)

        e["concrete"].paths[0].vertices[1]=(16,0,-.414213562373095)
        e["notes"].dxf.width=15
        e["callout"].dxf.leader_type=1
        self.assertTrue({"concrete","callout","notes"} <= set(dxf.audit(readback,work)["entity_errors"]))

    def test_oblique_angle_is_rejected_before_an_incompatible_native_export(self):
        work=job([linear("span",0,20) | {"oblique_angle":65}])
        with self.assertRaisesRegex(manifest.InvalidJob,"Oblique|oblique"):
            dxf.build(work)

    def test_reject_a_hole_outside_curved_exterior_even_when_inside_chords(self):
        ring=[[0,0,-.5],[20,0],[20,20],[0,20]]
        work=job([spec("pattern_hatch","p",pattern="SOLID",
                       rings=[ring,[[8,1],[12,1],[12,2],[8,2]]])])
        with self.assertRaisesRegex(manifest.InvalidJob,"inside the exterior"):
            dxf.build(work)

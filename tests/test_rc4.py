"""Independent geometry and document fixtures for RC4."""
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock

import ezdxf
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject, RectangleObject, NumberObject

from saturncad import backend, capabilities, dxf, records, reference_pdf
from saturncad.manifest import load
from saturncad.native_worker import validate_output
from test_v12 import ROOT, temp
from test_v121 import CLS


class InstallationIdentity(TestCase):
    def test_layout_refreshes_before_switching_devices(self):
        class Layout:
            Name=backend.LAYOUT
            def __init__(self):
                self.refreshes=0
                self._device="Unconfigured"
            def RefreshPlotDeviceInfo(self):
                self.refreshes+=1
            @property
            def ConfigName(self):
                return self._device
            @ConfigName.setter
            def ConfigName(self,name):
                if not self.refreshes:
                    raise AttributeError("Item.ConfigName cannot be set before refresh")
                self._device=name
            def GetCanonicalMediaNames(self):
                return ["ISO_full_bleed_A1_(841.00_x_594.00_MM)"]
        layout=Layout()
        drawing=Mock(Layouts=Mock(Item=Mock(return_value=layout)))
        backend.layout_to_pdf(drawing,None,{"size_mm":[841,594]})
        self.assertEqual(layout.ConfigName,"DWG To PDF.pc3")
        self.assertEqual(layout.refreshes,2)
        backend.layout_to_pdf(drawing,None,{"size_mm":[841,594]})
        self.assertEqual(layout.refreshes,3)

    def test_executable_metadata_overrides_folder_name_and_missing_metadata_refuses(self):
        server=r"C:\AutoCAD 2023\acad.exe"
        registry={"AutoCAD.Application\\CLSID":CLS,f"CLSID\\{CLS}\\LocalServer32":server}
        for binary_year,state in ((2024,"identified"),(None,"incomplete")):
            result=capabilities.com_registration(read=lambda key:registry.get(key,""),
                                                 path_exists=lambda _:True,release=lambda _:binary_year)
            self.assertEqual((result.year,result.status),(binary_year,state))


class NativeDxf(TestCase):
    def test_native_worker_rejects_non_dwg_and_count_loss(self):
        with temp() as t:
            root=Path(t)
            doc=ezdxf.new()
            doc.modelspace().add_line((0,0),(1,1))
            doc.saveas(root/"readback.dxf")
            dwg=root/"drawing.dwg"
            dwg.write_bytes(b"not a real drawing")
            result={"dwg":str(dwg),"readback":str(root/"readback.dxf"),"model_entities":1}
            with self.assertRaisesRegex(ValueError,"invalid DWG"):
                validate_output(result)
            dwg.write_bytes(b"AC1032 header fixture")
            with self.assertRaisesRegex(ValueError,"entity count"):
                validate_output(result|{"model_entities":2})

    def test_partial_ellipse_and_explicit_spline_audit(self):
        job=load(ROOT/"examples/bracket.json")
        job.pop("sheet")
        job.update(version=2,required_formats=["dxf"])
        for spec in ({"id":"ellipse","type":"ellipse","center":[270,15],"major_axis":[16,3],
                      "ratio":.6,"start_param":.2,"end_param":4},
                     {"id":"spline","type":"spline","control_points":[[271,33],[291,36],[291,57],[271,33]],
                      "degree":2,"knots":[0,0,0,.5,1,1,1],"closed":True}):
            job["entities"].append(spec|{"layer":next(iter(job["layers"])),"source":"synthetic fixture"})
        with temp() as t:
            path=Path(t)/"curves.dxf"
            dxf.save_new(dxf.build(job),path)
            doc=ezdxf.readfile(path)
        self.assertTrue(records.clean(dxf.audit(doc,job)))
        doc.modelspace().query("ELLIPSE")[0].dxf.end_param=5
        doc.modelspace().query("SPLINE")[0].knots=[0,0,0,.6,1,1,1]
        self.assertEqual(set(dxf.audit(doc,job)["entity_errors"]),{"ellipse","spline"})

    def test_real_multileader_survives_dxf_and_checks_each_branch(self):
        job=load(ROOT/"examples/bracket.json")
        job.pop("sheet")
        job.update(version=2,required_formats=["dxf"])
        job["entities"].append({"id":"note","type":"mleader","layer":next(iter(job["layers"])),
                               "source":"native entity fixture","insert":[320,30],"height":2.5,
                               "arrow_size":1.25,"align":"center","text":r"复核 Ø25\P第二行",
                               "leaders":[{"side":"left","points":[[260,5],[285,25]]},
                                          {"side":"right","points":[[385,3],[365,25]]}]})
        with temp() as t:
            path=Path(t)/"引线.dxf"
            dxf.save_new(dxf.build(job),path)
            doc=ezdxf.readfile(path)
        lead=doc.modelspace().query("MULTILEADER")[0]
        self.assertEqual(lead.get_mtext_content(),r"复核 Ø25\P第二行")
        self.assertEqual(sum(len(x.lines) for x in lead.context.leaders),2)
        self.assertTrue(records.clean(dxf.audit(doc,job)))
        lead.context.leaders[0].lines[0].vertices.pop()
        self.assertIn("note",dxf.audit(doc,job)["entity_errors"])

    def test_solid_and_rotated_patterns_preserve_nested_rings_and_physical_pitch(self):
        rings=[[(0,0),(80,0),(80,80),(0,80)],[(10,10),(70,10),(70,70),(10,70)],
               [(20,20),(30,20),(30,30),(20,30)]]
        pitches=[]
        for unit,factor in (("mm",1),("m",1000),("in",25.4)):
            with self.subTest(unit=unit), temp() as t:
                job=load(ROOT/"examples/bracket.json")
                job={"version":2,"units":unit,"title":job["title"],"drawing_id":job["drawing_id"],
                     "layers":{"OUT":{}},"requirements":[{"id":"q","scope":"required","statement":"Hatch",
                     "source":"fixture","entities":["fill","solid"]}],"entities":[]}
                for id,name,options in (("fill","AR-CONC",{"angle":17,"scale":.8}),("solid","SOLID",{})):
                    job["entities"].append({"id":id,"type":"pattern_hatch","pattern":name,"layer":"OUT",
                                            "source":"fixture","rings":[[(x/factor,y/factor) for x,y in ring]
                                                                       for ring in rings],**options})
                path=Path(t)/"hatches.dxf"
                dxf.save_new(dxf.build(job),path)
                doc=ezdxf.readfile(path)
                self.assertTrue(records.clean(dxf.audit(doc,job)))
                a,b=doc.modelspace().query("HATCH")
                self.assertEqual(len(list(b.paths.rendering_paths(b.dxf.hatch_style))),3)
                self.assertEqual(a.dxf.pattern_angle,17)
                pitches.append(a.pattern.lines[0].offset.magnitude*factor)
                a.dxf.pattern_angle=18
                self.assertIn("fill",dxf.audit(doc,job)["entity_errors"])
        self.assertAlmostEqual(pitches[0],pitches[1],places=6)
        self.assertAlmostEqual(pitches[0],pitches[2],places=6)


class PDFReference(TestCase):
    def test_near_vertical_edges_match_regardless_of_endpoint_order(self):
        source={"paths":[("line",((0,0),(.01,20)))],"text":[]}
        target={"paths":[("line",((-.01,20),(.01,0)))],"text":[]}
        diff=reference_pdf.differences(source,target,(1,0,0,1,0,0),.03)
        self.assertEqual(diff["geometry"]["matched"],1)
        self.assertAlmostEqual(diff["geometry"]["max_matched_shift_pt"],.02)

    def test_rotated_crop_userunits_and_nested_form(self):
        with temp() as t:
            path=Path(t)/"form.pdf"
            writer=PdfWriter()
            page=writer.add_blank_page(200,150).rotate(90)
            page.cropbox=RectangleObject((10,20,110,100))
            page[NameObject("/UserUnit")]=NumberObject(2)
            def form(ops):
                stream=DecodedStreamObject()
                stream.set_data(ops)
                stream[NameObject("/Subtype")]=NameObject("/Form")
                stream[NameObject("/BBox")]=RectangleObject((0,0,50,50))
                return stream
            inner=form(b"2 3 m 9 3 l S 0 0 m 8 8 l W n")
            outer=form(b"q 1 0 0 1 1 0 cm /Inner Do Q")
            outer[NameObject("/Resources")]=DictionaryObject({
                NameObject("/XObject"):DictionaryObject({NameObject("/Inner"):writer._add_object(inner)})})
            page[NameObject("/Resources")]=DictionaryObject({
                NameObject("/XObject"):DictionaryObject({NameObject("/Outer"):writer._add_object(outer)})})
            contents=DecodedStreamObject()
            contents.set_data(b"q 1 0 0 1 10 20 cm /Outer Do Q")
            page[NameObject("/Contents")]=writer._add_object(contents)
            writer.write(path)
            result=reference_pdf.extract(path)
        self.assertEqual(result["page_size_pt"],(160,200))
        self.assertEqual(result["media_box_pt"],(0,0,400,300))
        self.assertEqual(result["paths"],[("line",((6,194),(6,180)))])
        self.assertIn("W",result["unsupported"])
        self.assertIn("form_bbox_clip",result["unsupported"])

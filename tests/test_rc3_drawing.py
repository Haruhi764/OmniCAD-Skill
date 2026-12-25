"""Geometry, units, execution-depth and PDF comparisons with independent fixtures."""
from copy import deepcopy
import math
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

import ezdxf
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, NameObject

from saturncad import cli, dxf, intake, oqa, records, reference_pdf
from saturncad.manifest import InvalidJob, load
from saturncad.paper import check_pdf
from test_v12 import ROOT, temp


class Drawing(TestCase):
    def test_checkpoint_reuses_without_drafting_and_rejects_tampering(self):
        with temp() as t:
            path=Path(t)/"build.dxf"
            args=cli.parser().parse_args(["build",str(ROOT/"examples/bracket.json"),str(path),
                                         "--checkpoint",str(Path(t)/"checkpoint.json")])
            first,code=cli.run(args)
            self.assertEqual(code,0)
            self.assertFalse(first["reused"])
            with patch.object(dxf,"build",side_effect=AssertionError("resume called builder")):
                again,code=cli.run(args)
                self.assertEqual(code,0)
                self.assertTrue(again["reused"])
            self.assertEqual(first["sha256"],again["sha256"])
            with patch.object(ezdxf,"__version__","next"):
                with self.assertRaisesRegex(ValueError,"checkpoint"):
                    cli.run(args)
            path.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError,"checkpoint"):
                cli.run(args)
            self.assertEqual(path.read_bytes(),b"changed")

    def test_intake_cache_invalidates_on_parser_upgrade(self):
        with temp() as t:
            root=Path(t)
            path=root/"source.dxf"
            dxf.save_new(dxf.build(load(ROOT/"examples/bracket.json")),path)
            first=intake.inspect(path,root/"cache")
            self.assertTrue(intake.inspect(path,root/"cache")["cache_hit"])
            with patch.object(intake,"parser_version",return_value="ezdxf-new-release"):
                new=intake.inspect(path,root/"cache")
            self.assertFalse(new["cache_hit"])
            self.assertNotEqual(first["path"],new["path"])

    def test_five_units_physical_viewport_dimension_and_roundtrip(self):
        for unit,factor,code in (("mm",1,4),("cm",10,5),("m",1000,6),("in",25.4,1),("ft",304.8,2)):
            with self.subTest(unit=unit), temp() as t:
                job=load(ROOT/"examples/bracket.json")
                job.update(version=2, units=unit, display_units="cm")
                for item in job["entities"]:
                    for key in ("start","end","base","insert","center"):
                        if key in item:
                            item[key]=[value/factor for value in item[key]]
                    for key in ("radius","height","expected"):
                        if key in item:
                            item[key]/=factor
                    if "points" in item:
                        item["points"]=[[x/factor,y/factor] for x,y in item["points"]]
                job["sheet"]["view_center"]=[coord/factor for coord in job["sheet"]["view_center"]]
                path=Path(t)/"scale.dxf"
                dxf.save_new(dxf.build(job),path)
                doc=ezdxf.readfile(path)
                self.assertEqual(doc.units,code)
                measure=int(unit not in {"in","ft"})
                self.assertEqual(doc.header["$MEASUREMENT"],measure)
                self.assertTrue(records.clean(dxf.audit(doc,job)))
                dim=doc.modelspace().query("DIMENSION")[0]
                self.assertAlmostEqual(dim.get_measurement()*factor,200)
                self.assertAlmostEqual(math.dist(dim.dxf.defpoint2,dim.dxf.defpoint3)*factor,200)
                self.assertAlmostEqual(dim.get_measurement()*dim.override().get("dimlfac",1),20)
                self.assertAlmostEqual(dim.override().get("dimtxt")*factor,2.5*job["sheet"]["scale_denominator"])
                self.assertAlmostEqual(dim.override().get("dimasz")*factor,1.8*job["sheet"]["scale_denominator"])
                if unit!="mm":
                    for key,physical in (("dimexe",1.25),("dimexo",.625),("dimgap",.625)):
                        self.assertAlmostEqual(dim.override().get(key)*factor,physical*job["sheet"]["scale_denominator"])
                    bad_style=dim.override()
                    saved=bad_style.get("dimexe")
                    bad_style.update({"dimexe":1.25})
                    bad_style.commit()
                    self.assertIn("dimension graphical lengths",dxf.audit(doc,job)["entity_errors"]["width"])
                    bad_style.update({"dimexe":saved})
                    bad_style.commit()
                view=doc.layouts.get(dxf.LAYOUT).query(f'VIEWPORT[layer=="{dxf.VIEW_LAYER}"]')[0]
                self.assertAlmostEqual(view.dxf.view_height*factor/view.dxf.height,job["sheet"]["scale_denominator"])
                pdf=Path(t)/"sheet.pdf"
                writer=PdfWriter()
                writer.add_blank_page(*(v*72/25.4 for v in job["sheet"]["size_mm"]))
                writer.write(pdf)
                self.assertTrue(check_pdf(pdf,job)["paper_and_crop_ok"])
                doc.header["$MEASUREMENT"]=1-measure
                self.assertFalse(records.clean(dxf.audit(doc,job)))
                doc.header["$MEASUREMENT"]=measure
                doc.units=4 if code!=4 else 1
                self.assertFalse(records.clean(dxf.audit(doc,job)))
                doc.units=code
                override=dim.override()
                override.update({"dimlfac":1.1234})
                override.commit()
                self.assertFalse(records.clean(dxf.audit(doc,job)))

    def test_native_dxf_primitives_and_unexpected_elevation(self):
        job=load(ROOT/"examples/bracket.json")
        job.pop("sheet")
        job["required_formats"]=["dxf"]
        job["version"]=2
        specs=[
            {"type":"ellipse","center":[270,15],"major_axis":[16,0],"ratio":0.5},
            {"type":"spline","points":[[260,30],[270,35],[281,30],[295,43]]},
            {"type":"leader","points":[[260,50],[280,60],[295,60]]},
            {"type":"pattern_hatch","pattern":"ANSI31","rings":[[[250,0],[300,0],[300,40],[250,40]],
                [[252,4],[255,4],[255,7],[252,7]], [[270,9],[273,9],[273,12],[270,12]]]},
            {"type":"pattern_hatch","pattern":"ANSI32","rings":[[[410,0],[430,0],[430,40],[410,40]]]},
        ]
        layer=next(iter(job["layers"]))
        job["entities"].extend([{"id":f"extra-{i}","source":"fixture","layer":layer,**v} for i,v in enumerate(specs)])
        label=next(e for e in job["entities"] if e["type"]=="text")
        label.update(rotation=34,oblique=-10,align="CENTER")
        with temp() as t:
            path=Path(t)/"原生.dxf"
            dxf.save_new(dxf.build(job),path)
            doc=ezdxf.readfile(path)
        qa=dxf.audit(doc,job)
        self.assertTrue(records.clean(qa),qa)
        self.assertEqual(qa["entity_types"]["HATCH"],2)
        self.assertEqual(qa["entity_types"]["LEADER"],1)
        circle=doc.modelspace().query("CIRCLE")[0]
        circle.dxf.center=(circle.dxf.center.x,circle.dxf.center.y,50)
        self.assertFalse(records.clean(dxf.audit(doc,job)))
        bad=deepcopy(job)
        bad["entities"][-1]["rings"].append([[0,0],[1,0],[0,1]])
        with self.assertRaises(InvalidJob):
            dxf.build(bad)

    def test_lite_retains_manifest_gate_and_standard_audits_once(self):
        job=load(ROOT/"examples/bracket.json")
        with temp() as t:
            path=Path(t)/"wrong.dxf"
            doc=dxf.build(job)
            doc.modelspace().query("CIRCLE")[0].dxf.radius*=2
            dxf.save_new(doc,path)
            with patch.object(ezdxf.document.Drawing, "audit", autospec=True,
                              side_effect=ezdxf.document.Drawing.audit) as audit:
                result=oqa.inspect(path,mode="lite",job=job)
            self.assertEqual(audit.call_count,1)
            self.assertEqual(result["execution_depth"],"lite")
            self.assertEqual(next(r["state"] for r in result["rows"] if r["check"]=="manifest_geometry"),"failed")
            self.assertEqual(oqa.inspect(path,mode="auto",job=job)["execution_depth"],"standard")

    def test_sparse_sweep_does_not_drop_reversed_order_collision(self):
        doc=ezdxf.new()
        model=doc.modelspace()
        entities={"first":model.add_text("AAAA",dxfattribs={"insert":(1,0)}),
                  "second":model.add_text("AAAA",dxfattribs={"insert":(200,0)}),
                  "third":model.add_text("AAAA",dxfattribs={"insert":(0,0)})}
        self.assertEqual(dxf.text_collisions(entities,.01),[["first","third"]])


class PDF(TestCase):
    def test_registration_validates_independent_holdouts(self):
        points=[(0,0),(5,0),(0,4),(5,4)]
        target=[(1+x*2+y,2+y*3) for x,y in points]
        m,r=reference_pdf.register(points,target,.001,method="affine")
        self.assertEqual((m,r),((2.,0.,1.,3.,1.,2.),0.))
        with self.assertRaises(ValueError):
            reference_pdf.register(points[:2],target[:2],.001)
        with self.assertRaisesRegex(ValueError,"residual"):
            reference_pdf.register(points,target[:-1]+[(15,15)],.001,"affine")
        with self.assertRaisesRegex(ValueError,"degenerate"):
            reference_pdf.register([(0,0),(1,0),(2,0)],[(0,0),(1,0),(2,0)],.001)

    def test_vector_difference_and_raster_classification(self):
        with temp() as t:
            root=Path(t)
            def fixture(path, operators):
                writer=PdfWriter()
                page=writer.add_blank_page(width=200,height=200)
                stream=DecodedStreamObject()
                stream.set_data(operators)
                page[NameObject("/Contents")]=writer._add_object(stream)
                writer.write(path)
            fixture(root/"reference.pdf",b"5 0 m 30 10 l S 3 4 m 5 5 6 6 9 9 c S")
            fixture(root/"generated.pdf",b"30 10 m 5 0 l S 8 9 m 9 10 l S")
            fixture(root/"scan.pdf",b"q BI /W 1 /H 1 /CS /G /BPC 8 ID \x00 EI Q")
            ref=reference_pdf.extract(root/"reference.pdf")
            gen=reference_pdf.extract(root/"generated.pdf")
            self.assertEqual(ref["classification"],"vector")
            self.assertEqual(reference_pdf.extract(root/"scan.pdf")["classification"],"scanned")
            ident=(1,0,0,1,0,0)
            diff=reference_pdf.differences(ref,gen,ident,0.1)
            self.assertEqual(diff["geometry"]["matched"],1)
            self.assertEqual(diff["geometry"]["missing"][0][0],"curve")
            self.assertEqual(diff["geometry"]["extra"][0][0],"line")
            reference_pdf.overlay_png(ref["paths"],gen["paths"],ident,root/"overlay.png")
            self.assertTrue((root/"overlay.png").read_bytes().startswith(b"\x89PNG"))

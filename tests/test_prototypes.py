from decimal import Decimal
from pathlib import Path
from unittest import TestCase

import ezdxf
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from saturncad.manifest import InvalidJob, load, validate
from prototypes import entities, units, vector_pdf
from test_v12 import ROOT, temp


class Prototypes(TestCase):
    def test_conversion_matrix_and_legacy_manifest(self):
        self.assertEqual(units.convert(1, "m", "mm"), 1000)
        self.assertEqual(units.convert(1, "ft", "in"), 12)
        self.assertEqual(units.convert(25.4, "mm", "in"), 1)
        for a in units.MM_PER_UNIT:
            for b in units.MM_PER_UNIT:
                self.assertLess(abs(units.convert(units.convert(53, a, b), b, a)-53), Decimal("1e-22"))
        with self.assertRaises(ValueError):
            units.convert("NaN", "mm", "in")
        job = load(ROOT/"examples/bracket.json")
        with self.assertRaises(InvalidJob):
            validate({**job, "units":"ft"})
        self.assertEqual(job["units"], "mm")

    def test_advanced_entities_ascii_dxf_roundtrip(self):
        with temp() as t:
            path=Path(t)/"形状.dxf"
            entities.fixture().saveas(path)
            doc=ezdxf.readfile(path)
            self.assertFalse(doc.audit().errors)
            model=doc.modelspace()
            self.assertEqual([e.dxf.pattern_name for e in model.query("HATCH")], ["ANSI31","ANSI32"])
            self.assertTrue(all(len(e.paths)==3 and all(p.is_closed for p in e.paths)
                                for e in model.query("HATCH")))
            self.assertEqual(model.query("TEXT")[0].dxf.rotation,37)
            self.assertEqual(model.query("TEXT")[0].dxf.text,"倾斜标注")
            self.assertEqual(model.query("ELLIPSE")[0].dxf.ratio,.5)
            self.assertEqual(len(model.query("SPLINE")[0].fit_points),4)
            self.assertEqual(doc.styles.get("Standard").dxf.font,"simfang.ttf")

    def test_native_mleader_object_as_dxf_only(self):
        with temp() as t:
            path=Path(t)/"leader.dxf"
            entities.mleader_fixture().saveas(path)
            model=ezdxf.readfile(path).modelspace()
            leaders=list(model.query("MULTILEADER"))
            self.assertEqual(len(leaders),1)
            self.assertEqual(leaders[0].get_mtext_content(),"Leader probe")

    def test_vector_registration_and_overlay(self):
        with temp() as t:
            path=Path(t)/"reference.pdf"
            writer=PdfWriter()
            page=writer.add_blank_page(200,200)
            stream=DecodedStreamObject()
            stream.set_data(b"q 2 0 0 2 10 20 cm 1 2 m 9 2 l 10 2 11 4 12 3 c S Q "
                            b"5 5 m 80 80 l n BT /F1 12 Tf 1 0 0 1 10 55 Tm (Note) Tj ET")
            page[NameObject("/Contents")]=writer._add_object(stream)
            font=DictionaryObject({NameObject("/Type"):NameObject("/Font"),
                                   NameObject("/Subtype"):NameObject("/Type1"),
                                   NameObject("/BaseFont"):NameObject("/Helvetica")})
            page[NameObject("/Resources")]=DictionaryObject({NameObject("/Font"):DictionaryObject({
                NameObject("/F1"):writer._add_object(font)})})
            writer.write(path)
            found=vector_pdf.extract(path)
            self.assertEqual(found["paths"][0],("line",((12.,24.),(28.,24.))))
            self.assertEqual(found["paths"][1][0],"curve")
            self.assertEqual(found["text"],[("Note",(10.,55.))])
            self.assertEqual(len(found["paths"]),2)
            m, residual=vector_pdf.register([(0,0),(2,0),(0,1)],[(1,2),(1,6),(-1,2)],.001)
            self.assertEqual(residual,0)
            self.assertIn("#1655b4",vector_pdf.overlay(found["paths"],found["paths"],m))
            with self.assertRaisesRegex(ValueError,"residual"):
                vector_pdf.register([(0,0),(2,0),(0,1)],[(1,2),(1,6),(7,2)],.001)

"""Mutation tests for native report interpretation. No CAD host is invoked."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import ezdxf
from saturncad import oqa, records


class NativeReportChecks(unittest.TestCase):
    def setUp(self):
        td=TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.folder=Path(td.name)
        self.drawing=self.folder/"readback.dxf"
        doc=ezdxf.new()
        self.line=doc.modelspace().add_line((0,0),(5,0))
        doc.modelspace().add_circle((1,3),.5)
        doc.saveas(self.drawing)
        self.dwg=self.folder/"not-a-drawing.dwg"
        self.dwg.write_text("not a saved DWG")
        self.report=dict(readback=str(self.drawing),dwg=str(self.dwg),
                         editable_reopened="false",model_entities=100,
                         edit_samples={"AcDbLine":"BAD"})
        self.publication=dict(autocad=self.report,trace=dict(artifacts_sha256={
                "dwg":records.digest(self.dwg),"dxf":records.digest(self.drawing)}))

    def test_non_dwg_cannot_back_a_reopen_claim(self):
        with self.assertRaises(ValueError):
            oqa.validate_publication(self.publication,self.drawing)

    def test_legacy_digest_binding_never_admits_a_file_into_qa(self):
        receipt=dict(self.publication,autocad={k:self.report[k] for k in ("dwg","readback")})
        self.assertEqual(oqa.validate_publication(receipt,self.drawing)[1]["dwg"],self.dwg)
        with self.assertRaisesRegex(ValueError,"header"):
            oqa.inspect(self.drawing,publication=receipt)
        receipt["autocad"]["editable_reopened"]=True
        with self.assertRaisesRegex(ValueError,"header"):
            oqa.validate_publication(receipt,self.drawing)

    def test_invalid_reopen_record_and_wrong_sample_are_not_proof(self):
        # Replace the file-reader gate only. Exercise the independent record
        # checks without ever generating a positive native report fixture.
        from unittest.mock import patch
        with patch.object(oqa,"validate_publication",return_value=(self.report,{"dwg":self.dwg})):
            for edits in ({"AcDbLine":"BAD"},{"AcDbCircle":self.line.dxf.handle},
                          {"AcDbLine":self.line.dxf.handle},{"other":True}):
                self.report["edit_samples"]=edits
                out=oqa.inspect(self.drawing,publication=self.publication)
                states={r["check"]:r["state"] for r in out["rows"]}
                self.assertEqual(states["dwg_reopen"],"failed")
                self.assertEqual(states["dwg_edit_samples"],"failed")

    def test_an_artifact_cannot_be_its_own_reprint(self):
        from unittest.mock import patch
        pdf=self.folder/"sheet.pdf"
        pdf.write_text("one file only")
        self.report.update(replot=str(pdf),replot_sha256=records.digest(pdf))
        with patch.object(oqa,"validate_publication",return_value=(self.report,{"dwg":self.dwg,"pdf":pdf})), \
                patch.object(oqa,"verify_print",return_value=True),patch.object(oqa,"_pdf_checks",return_value=[]):
            with self.assertRaisesRegex(ValueError,"[Ii]ndependent"):
                oqa.inspect(self.drawing,mode="full",publication=self.publication)

"""CLI must not lose required witnesses or report unmeasured glyphs as clear."""
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from contextlib import redirect_stderr, redirect_stdout

from saturncad import cli, inspection, records
from test_next_views import drawing, sheet, view, witness


class PrintInspection(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "局部详图.dxf"
        self.request = self.root / "views.json"
        self.report = self.root / "paper.json"
        doc = drawing()
        doc.modelspace().add_circle((0,0), 5)
        self.c = view(sheet(doc))
        self.key = self.c.dxf.handle
        doc.styles.new("Lost", dxfattribs={"font":"Missing-face-984556.ttf"})
        doc.modelspace().add_text("10", dxfattribs={"style":"Lost","height":2,"insert":(5,10)})
        doc.saveas(self.source)
        self.digest=records.digest(self.source)

    def run_cli(self, cfg, *args):
        self.request.write_text(json.dumps(cfg),encoding="utf-8")
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            rc=cli.main(["inspect-engineering",str(self.source),"--view-contract",str(self.request),
                        "--report",str(self.report),"--tolerance-mm","0.01",*args])
        self.assertEqual(records.digest(self.source),self.digest)
        return rc

    def test_saved_contract_physical_scale_checked_even_without_views_flag(self):
        spec={"expected_scales":{self.key:13},"require_locked":True}
        self.assertEqual(self.run_cli(spec),2)
        r=json.loads(self.report.read_text(encoding="utf-8"))
        self.assertEqual(r["view_contract_sha256"], records.specification_digest(spec))
        self.assertIn("detail_view_error",r["summary"]["blockers"])
        self.assertFalse(r["summary"]["approval"])

    def test_required_point_outside_clip(self):
        self.assertEqual(self.run_cli({"witnesses":[witness("edge",(80,0),self.c)]}),2)
        r=json.loads(self.report.read_text(encoding="utf-8"))
        self.assertIn("detail_view_error",r["summary"]["blockers"])

    def test_missing_ink_not_clear(self):
        r=inspection.inspect_drawing(self.source,tolerance_mm=.01,ink=["Model"],views=True)
        self.assertIn("incomplete_lettering:Model",r["summary"]["limitations"])
        self.assertEqual(r["summary"]["lettering"]["Model"]["unverified"],1)
        self.assertEqual(r["summary"]["views"]["viewports"],1)

    def test_invalid_contract_not_ignored(self):
        for invalid in ({},None,{"mm_per_unit":1000},{"scale":1},{"witnesses":None}):
            with self.subTest(invalid=invalid):
                self.assertEqual(self.run_cli(invalid),1)
                self.assertFalse(self.report.exists())

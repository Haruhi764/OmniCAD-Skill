"""Brand change must preserve existing drawings without relabelling them."""
from io import StringIO
from pathlib import Path
import unittest

import ezdxf
from saturncad import dxf, records
from saturncad.manifest import load


class DrawingIdentity(unittest.TestCase):
    def test_both_generations_without_rewriting_source(self):
        job = load(Path(__file__).parents[1] / "examples" / "bracket.json")
        stream = StringIO()
        dxf.build(job).write(stream)
        raw = stream.getvalue()
        self.assertNotIn(dxf.LEGACY_APPID, raw)
        for name in ("SATURNCAD", dxf.LEGACY_APPID):
            with self.subTest(name=name):
                doc = ezdxf.read(StringIO(raw.replace("SATURNCAD", name)))
                self.assertTrue(records.clean(dxf.audit(doc, job)))
                self.assertIn(name + "_SHEET", doc.layout_names())
                self.assertEqual(set(dxf.indexed(doc.modelspace())),
                                 {item["id"] for item in job["entities"]})

    def test_ambiguous_drawing_requires_review(self):
        doc = dxf.build(load(Path(__file__).parents[1] / "examples" / "bracket.json"))
        doc.appids.new(dxf.LEGACY_APPID)
        with self.assertRaisesRegex(ValueError, "Mixed"):
            dxf.indexed(doc.modelspace())

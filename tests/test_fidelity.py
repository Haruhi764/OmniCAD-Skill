"""Permanent regressions for independently observed CAD data loss."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import ezdxf

from saturncad import dxf, fidelity, native_oblique, reference_pdf


class FidelityTests(TestCase):
    def test_explicit_mtext_flow_preserves_format_and_block_properties(self):
        with TemporaryDirectory() as temp:
            p = Path(temp)/"drawing.dxf"
            doc = ezdxf.new("R2018")
            m = doc.modelspace()
            content = r"{\fArial|b1|i0;Section}\Pnotes"
            a = m.add_mtext_static_columns([content, "Other"], 10, 2, 5,
                                           {"flow_direction": 1, "rotation": 27, "attachment_point": 3})
            a.set_bg_color((13, 23, 37))
            b = doc.blocks.new("Label").add_mtext("Block", dxfattribs={"flow_direction": 1})
            inherited = m.add_mtext("Inherited", dxfattribs={"flow_direction": 5})
            m.add_blockref("Label", (1, 1))
            dxf.save_new(doc, p)
            out = ezdxf.readfile(p)
            text = out.entitydb[a.dxf.handle]
            self.assertEqual(text.dxf.get("flow_direction"), 1)
            self.assertEqual(text.dxf.bg_fill_true_color, a.dxf.bg_fill_true_color)
            self.assertAlmostEqual(text.get_rotation(), 27)
            self.assertFalse(a.dxf.hasattr("text_direction"))
            self.assertEqual(text.dxf.attachment_point, 3)
            self.assertTrue(text.has_columns)
            self.assertIn(content, text.all_columns_raw_content())
            self.assertEqual(out.entitydb[b.dxf.handle].dxf.get("flow_direction"), 1)
            self.assertEqual(out.entitydb[inherited.dxf.handle].dxf.get("flow_direction"), 5)
            self.assertEqual((len(out.audit().errors), len(out.audit().fixes)), (0, 0))

    def test_authorized_mtext_content_does_not_authorize_inherited_style(self):
        with TemporaryDirectory() as temp:
            files = [Path(temp)/f"{i}.dxf" for i in range(2)]
            doc = ezdxf.new("R2018")
            model = doc.modelspace()
            note = model.add_mtext("OLD", dxfattribs={"flow_direction": 1})
            model.add_line((0, 0), (20, 0))
            dxf.save_new(doc, files[0])
            note.text = "NEW"
            note.dxf.flow_direction = 5
            dxf.save_new(doc, files[1])
            handle = note.dxf.handle
            evidence = fidelity.compare(*(fidelity.snapshot(p) for p in files), {handle: ["mtext.content"]})
            self.assertEqual(evidence["changes_by_handle"][handle], ["attr.flow_direction", "mtext.content"])
            self.assertIn([handle, "attr.flow_direction"], evidence["unexpected_fields"])
            self.assertIn(f"ENTITIES:MTEXT:{handle}", evidence["raw_tag_drift"])
            self.assertFalse(evidence["observed_field_scope_clear"])

    def test_raw_xdata_drift_and_plot_order_are_reported(self):
        with TemporaryDirectory() as temp:
            files = [Path(temp)/f"{i}.dxf" for i in range(2)]
            doc = ezdxf.new("R2018")
            doc.appids.new("TEST")
            model = doc.modelspace()
            line = model.add_line((0, 0), (10, 0))
            other = model.add_line((0, 3), (10, 3))
            line.set_xdata("TEST", [(1000, "known")])
            dxf.save_new(doc, files[0])
            line.set_xdata("TEST", [(1000, "changed")])
            model.set_redraw_order([(line.dxf.handle, other.dxf.handle), (other.dxf.handle, line.dxf.handle)])
            dxf.save_new(doc, files[1])
            report = fidelity.compare(*(fidelity.snapshot(p) for p in files))
            self.assertTrue(report["redraw_order_changed"])
            self.assertIn(f"ENTITIES:LINE:{line.dxf.handle}", report["raw_tag_drift"])
            self.assertTrue(report["human_review_required"])


class ObliquePreflightTests(TestCase):
    def test_near_parallel_may_create_meter_scale_leaders(self):
        args = ("A1", (0, 0), (20, 0), (0, 8), 0)
        with self.assertRaisesRegex(ValueError, "exceeding"):
            native_oblique.plan(*args, .1, max_extension=100)
        with self.assertRaisesRegex(ValueError, "parallel"):
            native_oblique.plan(*args, 180, max_extension=10000)
        result = native_oblique.plan(*args, .1, max_extension=6000, beyond_dimension_line=1)
        self.assertAlmostEqual(result["extension_bound"], 9/math.sin(math.radians(.1)))
        self.assertIn('"_Oblique" (handent "A1")', result["script_form"])

    def test_relative_and_world_axis_semantics_stay_separate(self):
        base = (0, 8)
        for angle in (-70, 110, 290):
            result = native_oblique.plan("AF", (0, 0), (20, 0), base, 20, angle, max_extension=100)
            self.assertEqual(result["direction_deg"], 110)
        with self.assertRaisesRegex(ValueError, "hexadecimal"):
            native_oblique.plan('unsafe")', (0, 0), (20, 0), base, 0, 65, max_extension=100)


class PDFZones(TestCase):
    def test_zones_keep_publication_and_geometry_disagreements_separate(self):
        a = {"paths": [("line", ((0, 0), (8, 0))), ("line", ((10, 10), (12, 10)))], "text": []}
        b = {"paths": [("line", ((0, 0), (8, 0)))], "text": []}
        graph = reference_pdf.differences(a, b, (1, 0, 0, 1, 0, 0), .1)
        zones = [{"id": "detail", "role": "geometry", "bounds_pt": [-1, -1, 9, 3]},
                 {"id": "signoff", "role": "publication", "bounds_pt": [9, 9, 13, 13]}]
        detail, signoff = reference_pdf.regional_evidence(graph, zones)
        self.assertEqual(detail["geometry"]["matched_intersecting"], 1)
        self.assertEqual(signoff["geometry"]["missing_intersecting"], 1)
        self.assertEqual(signoff["state"], "review_needed")
        self.assertEqual(reference_pdf.regional_evidence(None, zones)[0]["state"], "no_vector_evidence")

    def test_unsupported_column_request_is_not_silently_discarded(self):
        from saturncad.manifest import InvalidJob
        from test_v13 import job, spec

        work = job([spec("mtext", "label", insert=[0, 10], text="Indented", height=2, width=18,
                         columns={"count": 2})])
        with self.assertRaisesRegex(InvalidJob, "Unsupported MTEXT manifest fields: columns"):
            dxf.build(work)

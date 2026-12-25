"""Keep plan geometry coverage separate from planar feature attribution."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
import ezdxf

from saturncad.inspection import inspect_drawing


class InspectionScope(TestCase):
    def inspect(self, doc, **kw):
        with TemporaryDirectory() as root:
            path=Path(root)/"层高.dxf"
            doc.saveas(path)
            return inspect_drawing(path,tolerance_mm=.01,**kw)["summary"]

    def test_elevated_geometry_is_not_an_empty_xy_success(self):
        doc=ezdxf.new("R2018",units=4)
        for x in range(6):
            doc.modelspace().add_circle((x*10,0,25),3)
        r=self.inspect(doc)
        self.assertEqual(r["topology"]["counts"]["inspected"],6)
        self.assertEqual(r["features"]["ignored"]["outside_xy_plane"],6)
        self.assertEqual(r["state"],"incomplete")
        self.assertIn("excluded_geometry",r["limitations"])

    def test_unsupported_selected_text_cannot_prove_no_dependencies(self):
        doc=ezdxf.new("R2018",units=4)
        doc.modelspace().add_line((0,0),(10,5))
        key=doc.modelspace().add_text("B").dxf.handle
        normal=self.inspect(doc)
        self.assertEqual(normal["state"],"review")
        self.assertFalse(normal["approval"])
        r=self.inspect(doc,changed_handles=[key.lower()])
        self.assertIn("changed_entity_out_of_scope",r["limitations"])

    def test_visual_crossing_is_only_a_network_error_on_declared_layers(self):
        doc=ezdxf.new("R2018",units=4)
        doc.modelspace().add_circle((0,0),5)
        doc.modelspace().add_circle((5,5),4)
        r=self.inspect(doc)
        self.assertEqual(r["network_layers"],[])
        self.assertFalse(r["across_all_layers_verified"])
        s=self.inspect(doc,boundary_layers=["0"])
        self.assertEqual(s["network_layers"],["0"])
        self.assertIn("topology_error",s["blockers"])

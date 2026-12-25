"""Regressions for reproducible gaps in the frozen RC3 candidate."""
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import ezdxf
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, NameObject

from saturncad import backend, capabilities as cap, primitives, reference_pdf, supervisor
from test_v12 import temp
from test_v121 import ComError, registered


class Feedback(TestCase):
    def test_misdirected_registration_can_only_attach_verified_running_release(self):
        registration = replace(registered(2024), progid=cap.RELEASE_PROGIDS[2023])
        correct = cap.Host("autocad", 2023, "win32", executable=registered(2023).executable)
        wrong = cap.Host("autocad", 2024, "win32", executable=registration.executable)
        replacement = replace(correct, executable=r"C:\Other\acad.exe")
        for host in (correct, wrong, replacement, None):
            with self.subTest(host=host), temp() as t, \
                    patch.object(cap, "version_registration", return_value=registration), \
                    patch.object(cap, "installed_windows", return_value=[correct, wrong]), \
                    patch.object(cap, "com_registration", return_value=registered(2024)), \
                    patch.object(backend, "ready_identity", return_value=host):
                client = Mock()
                if host is None:
                    client.GetActiveObject.side_effect = ComError(-2147221021)
                root = Path(t)
                seed = root/"source.dxf"
                seed.write_bytes(b"test")
                if host == correct:
                    self.assertIs(backend._connect(client, 2023), client.GetActiveObject.return_value)
                else:
                    req = {"operation":"publish","source":str(seed),"destination":str(root/"out"),"year":2023}
                    with self.assertRaises(cap.VersionConflict):
                        supervisor.execute(req, root/"state", global_state=root/"shared",
                                           runner=lambda _: backend._connect(client, 2023))
                    self.assertEqual(seed.read_bytes(), b"test")
                    self.assertFalse((root/"shared"/"circuit.json").exists())
                    self.assertFalse((root/"out").exists())
                client.GetActiveObject.assert_called_once_with(registration.progid)
                client.Dispatch.assert_not_called()
                client.DispatchEx.assert_not_called()

    def test_busy_tab_before_target_does_not_hide_target(self):
        with temp() as t:
            path = Path(t).resolve()/"owned.dwg"
            good = SimpleNamespace(FullName=str(path), ModelSpace=SimpleNamespace(Count=495))
            docs = Mock(Count=2, Item=Mock(side_effect=[ComError(-2147418111), good]))
            app = SimpleNamespace(ActiveDocument=None, Documents=docs)
            with patch.object(backend.time, "sleep") as sleep:
                self.assertIs(backend.active(app, path), good)
            sleep.assert_not_called()

    def test_plot_uses_current_engine_after_tab_activation(self):
        with temp() as t:
            target = Path(t)/"sheet.pdf"
            old, live, rebound = Mock(), Mock(), Mock()
            old.Plot.PlotToFile.side_effect = AttributeError("invalidated by Activate")
            live.Plot.PlotToFile.side_effect = lambda path, _: Path(path).write_bytes(b"%PDF-1.4")
            live.GetVariable.return_value = 3
            bind = Mock(side_effect=[live, rebound])
            self.assertIs(backend.plot(old,target,rebind=bind), rebound)
            old.Activate.assert_called_once()
            old.Plot.PlotToFile.assert_not_called()
            live.Plot.PlotToFile.assert_called_once()
            rebound.SetVariable.assert_called_once_with("BACKGROUNDPLOT",3)

    def test_ansi_arch_media_names_use_physical_size(self):
        for name, size, rotation in (
            ("ANSI_full_bleed_D_(34.00_x_22.00_Inches)", [863.6,558.8],0),
            ("ARCH_full_bleed_D_(24.00_x_36.00_Inches)", [914.4,609.6],1),
            ("ISO_full_bleed_A1_(841.00_x_594.00_MM)", [841,594],0),
        ):
            with self.subTest(name=name):
                layout = Mock(Name=backend.LAYOUT)
                layout.GetCanonicalMediaNames.return_value = ["ANSI_D_(34.00_x_22.00_Inches)",name]
                document = Mock(Layouts=Mock(Item=Mock(return_value=layout)))
                self.assertEqual(backend.layout_to_pdf(document,None,{"size_mm":size}),name)
                self.assertEqual(layout.PlotRotation,rotation)
                self.assertEqual(layout.PaperUnits,1)  # Drawing layout coordinates are mm.
        layout.GetCanonicalMediaNames.return_value = ["ANSI_D_(34.00_x_22.00_Inches)"]
        with self.assertRaises(ValueError):
            backend.layout_to_pdf(document,None,{"size_mm":[863.6,558.8]})

    def test_pattern_hatch_audit_rejects_rotated_or_ignored_islands(self):
        doc = ezdxf.new()
        spec = {"type":"pattern_hatch","pattern":"ANSI31",
                "rings":[[(0,0),(20,0),(20,20),(0,20)],[(2,2),(4,2),(4,4),(2,4)]]}
        for attribute, value in (("pattern_angle",22),("hatch_style",1),("hatch_style",2),("pattern_double",1)):
            with self.subTest(attribute=attribute):
                hatch = primitives.draw(doc.modelspace(),spec,{})
                close = lambda a,b: tuple(a)[:len(b)]==tuple(b)
                self.assertEqual(primitives.compare(spec,hatch,close),[])
                self.assertEqual(len(list(hatch.paths.rendering_paths(hatch.dxf.hatch_style))),2)
                hatch.dxf.set(attribute,value)
                self.assertTrue(primitives.compare(spec,hatch,close))

    def test_filled_pdf_closes_each_subpath_but_a_stroke_does_not(self):
        with temp() as t:
            path = Path(t)/"sketch.pdf"
            writer = PdfWriter()
            page = writer.add_blank_page(100,100)
            stream = DecodedStreamObject()
            stream.set_data(b"0 0 m 6 0 l 0 6 l 2 2 m 3 2 l 2 3 l f* 10 10 m 18 10 l 18 18 l S")
            page[NameObject("/Contents")] = writer._add_object(stream)
            writer.write(path)
            result = reference_pdf.extract(path)
            self.assertEqual(len(result["paths"]),8)
            self.assertIn(("line",((0,6),(0,0))),result["paths"])
            self.assertIn(("line",((2,3),(2,2))),result["paths"])
            self.assertNotIn(("line",((18,18),(10,10))),result["paths"])

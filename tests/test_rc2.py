"""Fault-injected native publication and isolated environment diagnostics."""
from pathlib import Path
import sys
from unittest import TestCase
from unittest.mock import Mock, patch

from saturncad import backend, cli, diagnostic, supervisor
from saturncad.paper import check_pdf
from test_v12 import temp


class PublicationTests(TestCase):
    def run_plot_case(self, verify, fail_plot=False):
        with temp() as temporary:
            # AutoCAD.publish resolves its destination before using the proxy.
            # Windows can return a short alias for the temporary directory.
            root = Path(temporary).resolve()
            seed = root / "测试件.dxf"
            seed.write_bytes(b"original")
            out = root / "native"
            app = Mock(Documents=Mock(Count=0))
            work = Mock()
            installed = {}
            restored = []
            events = []
            dwg = out / "drawing.dwg"
            raw = out / "raw-plot.pdf"
            replot = out / "independent.pdf"
            export = out / "readback.dxf"

            def save(path, fmt):
                events.append(("save", fmt))
                Path(path).write_bytes(b"artifact")
                installed[Path(path)] = Mock()

            def proxy(name):
                doc = Mock(ModelSpace=Mock(Count=495), ReadOnly=False)
                doc.SaveAs.side_effect = save
                doc.GetVariable.return_value = 3
                doc.SetVariable.side_effect = lambda key, value: restored.append((name, value))

                def plot(path, device):
                    output = Path(path)
                    events.append(("plot", output.name))
                    app.ActiveDocument = Mock(FullName=str(root / "foreign.dwg"))
                    installed[dwg] = proxy(name + "-new")
                    doc.SetVariable.side_effect = AttributeError("stale after plotting")
                    doc.SaveAs.side_effect = AttributeError("stale after plotting")
                    if fail_plot:
                        return False
                    output.write_bytes(b"%PDF-mock")
                    return True
                doc.Plot.PlotToFile.side_effect = plot
                return doc

            def activate(_app, path):
                if path == dwg:
                    return installed[dwg]
                if path == export:
                    return installed[export]
                return work

            def opening(_app, path):
                if path == dwg:
                    installed[dwg] = proxy("independent" if raw.exists() else "first")
                    return installed[dwg]
                return work

            def samples(doc, *, rebind):
                self.assertTrue(raw.exists())
                self.assertIs(doc, installed[dwg])
                return {"AcDbLine": "7"}

            work.SaveAs.side_effect = save
            with patch.object(backend, "connect", return_value=app), \
                    patch.object(backend, "open_exact", side_effect=opening), \
                    patch.object(backend, "active", side_effect=activate), \
                    patch.object(backend, "layout_to_pdf", return_value="A1"), \
                    patch.object(backend, "session_identity"), \
                    patch.object(backend, "edit_samples", side_effect=samples) as edits, \
                    patch("saturncad.pdfquality.repair_plot", return_value={"state": "unchanged"}):
                if fail_plot:
                    with self.assertRaisesRegex(RuntimeError, "valid-sized PDF"):
                        backend.AutoCAD().publish(seed, out, {"size_mm": [841, 594]}, verify_native=verify)
                else:
                    # A nonempty sheet triggers the PDF path.
                    backend.AutoCAD().publish(seed, out, {"size_mm": [841, 594]}, verify_native=verify)
            self.assertEqual(seed.read_bytes(), b"original")
            self.assertTrue(dwg.exists())
            self.assertEqual(edits.call_count, int(verify and not fail_plot))
            self.assertIn(("first-new", 3), restored)
            self.assertFalse(app.ActiveDocument.SaveAs.called)
            if fail_plot:
                self.assertEqual(events, [("save", 64), ("plot", raw.name)])
                self.assertFalse(export.exists())
            else:
                self.assertTrue((out/"sheet.pdf").exists())
                expected = [("save", 64), ("plot", raw.name)]
                if verify:
                    expected.append(("plot", replot.name))
                    self.assertIn(("independent-new", 3), restored)
                self.assertEqual(events, expected + [("save", 65)])

    def test_first_plot_rebind_without_verify(self):
        self.run_plot_case(False)

    def test_both_plots_rebind_with_verify(self):
        self.run_plot_case(True)

    def test_plot_failure_preserves_native_dwg_and_restores_setting(self):
        self.run_plot_case(False, fail_plot=True)


class EnvironmentTests(TestCase):
    def test_platform_injection_keeps_real_lock(self):
        platform = sys.platform
        with temp() as t, patch("saturncad.capabilities.platform_name", return_value="win32"):
            self.assertEqual(sys.platform, platform)
            with supervisor.exclusive(Path(t)/"lock"):
                self.assertEqual(sys.platform, platform)

    def test_doctor_write_probe_and_read_only_circuit(self):
        with temp() as t:
            path = Path(t)
            circuit = path / "circuit.json"
            circuit.write_text("diagnostic evidence", encoding="utf-8")
            with patch.object(supervisor, "default_state", return_value=path):
                report, code = cli.run(cli.parser().parse_args(["doctor", "--workspace", t]))
                bad = diagnostic.inspect(path/"missing")
            self.assertEqual(code, 0)
            self.assertTrue(report["workspace_writable"])
            self.assertTrue(report["circuit_present"])
            self.assertFalse(report["native_verified"])
            self.assertFalse(bad["workspace_writable"])
            self.assertEqual(list(path.iterdir()), [circuit])
            self.assertEqual(circuit.read_text(encoding="utf-8"), "diagnostic evidence")

    def test_same_size_shifted_pdf_crop_is_rejected(self):
        from pypdf import PdfWriter
        with temp() as t:
            path = Path(t)/"偏移.pdf"
            writer = PdfWriter()
            page = writer.add_blank_page(width=720,height=360)
            page.cropbox.lower_left = (10, 0)
            page.cropbox.upper_right = (730, 360)
            writer.write(path)
            self.assertFalse(check_pdf(path, {"sheet": {"size_mm": [254,127]}})["paper_and_crop_ok"])

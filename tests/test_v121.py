"""COM feedback regressions with no AutoCAD dependency."""
from contextlib import nullcontext
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from saturncad import backend, capabilities as cap, cli, dxf, records, supervisor
from saturncad.manifest import load
from test_v12 import ROOT, temp


class ComError(Exception):
    def __init__(self, code):
        self.hresult = code


CLS = "{8B4929F8-076F-4AEC-AFEE-8928747B7AE3}"


def registered(year, quoted=True):
    path = rf"C:\Program Files\Autodesk\AutoCAD {year}\acad.exe"
    cmd = f'"{path}" /Automation' if quoted else f"{path} /Automation"
    registry = {
        r"AutoCAD.Application\CurVer": "AutoCAD.Application.24",
        r"AutoCAD.Application\CLSID": CLS,
        rf"CLSID\{CLS}\LocalServer32": cmd,
    }
    return cap.com_registration(read=lambda key: registry.get(key, ""), path_exists=lambda exe: exe == path,
                                release=lambda _:year)


class ComVersionTests(TestCase):
    def setUp(self):
        # These regressions exercise the legacy ProgID scenarios, independent
        # of any version-specific registration on the machine running tests.
        specific = patch.object(cap, "version_registration", return_value=None)
        specific.start()
        self.addCleanup(specific.stop)

    def test_effective_server_not_curver_determines_version(self):
        for year in (2023, 2024, 2027):
            with self.subTest(year=year):
                reg = registered(year, quoted=year != 2024)
                self.assertEqual((reg.curver, reg.year, reg.clsid, reg.status),
                                 ("AutoCAD.Application.24", year, CLS, "identified"))
                self.assertNotIn("/Automation", reg.executable)

    def test_matches_launch_and_single_version_attach(self):
        client = Mock()
        client.GetActiveObject.side_effect = ComError(-2147221021)
        with patch.object(cap, "com_registration", return_value=registered(2023)), \
                patch.object(backend, "ready_identity", return_value=cap.Host(
                    "autocad", 2023, "win32", executable=registered(2023).executable)):
            self.assertIs(backend._connect(client, 2023), client.Dispatch.return_value)
            client.Dispatch.assert_called_once_with("AutoCAD.Application")
            client.GetActiveObject.side_effect = None
            self.assertIs(backend._connect(client, None), client.GetActiveObject.return_value)
            self.assertEqual(client.Dispatch.call_count, 1)

    def test_mismatch_or_missing_does_not_call_com(self):
        for target in (registered(2024), cap.com_registration(read=lambda _: "")):
            client = Mock()
            with patch.object(cap, "com_registration", return_value=target), self.assertRaises(cap.VersionConflict):
                backend._connect(client, 2023)
            self.assertEqual(client.mock_calls, [])

    def test_curver_alone_cannot_authorize_base_progid(self):
        keys = {r"AutoCAD.Application\CurVer": "AutoCAD.Application.24",
                r"AutoCAD.Application.24\CLSID": CLS,
                rf"CLSID\{CLS}\LocalServer32": r"C:\AutoCAD 2023\acad.exe /Automation"}
        result = cap.com_registration(read=lambda key: keys.get(key, ""), path_exists=lambda _: True)
        self.assertEqual(result.status, "incomplete")

    def test_registration_changes_between_rot_and_launch(self):
        client = Mock()
        client.GetActiveObject.side_effect = ComError(-2147221021)
        with patch.object(cap, "com_registration", side_effect=[registered(2023), registered(2024)]), \
                self.assertRaises(cap.VersionConflict):
            backend._connect(client, 2023)
        client.Dispatch.assert_not_called()

    def test_rot_wrong_version_no_dispatch_or_circuit(self):
        client = Mock()
        with temp() as tmp:
            root = Path(tmp)
            seed = root / "source.dxf"
            seed.write_bytes(b"test")
            dst = root / "publish"
            req = {"operation": "publish", "source": str(seed), "destination": str(dst), "year": 2023}
            with patch.object(cap, "com_registration", return_value=registered(2023)), \
                    patch.object(backend, "ready_identity", return_value=cap.Host("autocad", 2024, "win32")), \
                    self.assertRaisesRegex(cap.VersionConflict, "2024"):
                supervisor.execute(req, root/"state", runner=lambda _: backend._connect(client, 2023),
                                   global_state=root/"shared")
            client.Dispatch.assert_not_called()
            self.assertFalse(dst.exists())
            self.assertFalse((root/"shared"/"circuit.json").exists())
            self.assertFalse((root/"shared"/"native-in-progress.json").exists())
            self.assertEqual(seed.read_bytes(), b"test")
            self.assertEqual(len(list((root/"state").glob("*.json"))), 2)

    def test_existing_circuit_untouched(self):
        with temp() as tmp:
            root = Path(tmp)
            seed = root/"source.dxf"
            seed.write_bytes(b"test")
            circuit = root/"circuit.json"
            circuit.write_text('{"reason":"previous"}', encoding="ascii")
            runner = Mock()
            req = {"operation": "publish", "source": str(seed), "destination": str(root/"out"), "year": 2023}
            with self.assertRaisesRegex(RuntimeError, "circuit is open"):
                supervisor.execute(req, root/"state", runner=runner, global_state=root)
            self.assertEqual(circuit.read_text(), '{"reason":"previous"}')
            runner.assert_not_called()

    def test_cli_inventory_and_mismatch_preserve_source(self):
        hosts = [cap.Host("autocad", year, "win32") for year in (2023, 2024, 2027)]
        parser = cli.parser()
        with temp() as tmp, patch.object(cap, "platform_name", return_value="win32"), \
                patch.object(cap, "installed_windows", return_value=hosts), \
                patch.object(cap, "com_registration", return_value=registered(2024)):
            output, _ = cli.run(parser.parse_args(["capabilities", "--year", "2023"]))
            self.assertEqual(len(output["installed"]), 3)
            self.assertEqual(output["com_registration"]["year"], 2024)
            self.assertEqual(output["running_instance"]["status"], "not_probed")
            self.assertEqual(output["backend"], "blocked")
            output, _ = cli.run(parser.parse_args(["capabilities", "--year", "2024"]))
            self.assertIsNone(output["version_conflict"])
            root = Path(tmp)
            source, dst = root/"seed.dxf", root/"out"
            job = ROOT/"examples"/"bracket.json"
            dxf.save_new(dxf.build(load(job)), source)
            before = records.digest(source)
            with patch.object(supervisor, "default_state", return_value=root/"shared"), \
                    patch.object(supervisor.subprocess, "Popen") as spawn:
                result, status = cli.run(parser.parse_args(["publish", str(job), str(source), str(dst),
                                                           "--year", "2023"]))
            spawn.assert_not_called()
            self.assertEqual((status, result["status"]), (2, "version_conflict"))
            self.assertEqual(before, records.digest(source))
            self.assertFalse((root/"shared"/"circuit.json").exists())
            self.assertFalse(dst.exists())


class EditProxyTests(TestCase):
    def variants(self):
        modules = {"pythoncom": SimpleNamespace(VT_ARRAY=1, VT_DISPATCH=2, VT_R8=4),
                   "win32com.client": SimpleNamespace(VARIANT=lambda _, value: value)}
        return patch.dict(sys.modules, modules)

    def fixture(self, count, move_error=None):
        point = [0.0]
        def move(start, end):
            if move_error:
                raise move_error
            point[0] += end[0] - start[0]
        entity = SimpleNamespace(ObjectName="AcDbLine", Handle="AB", Layer="0", Move=Mock(side_effect=move),
                                 GetBoundingBox=lambda: ((point[0], 0, 0), (2, 2, 0)))
        selection = Mock(Count=1)
        collection = Mock()
        collection.Add.return_value = selection
        doc = SimpleNamespace(SelectionSets=collection, ModelSpace=SimpleNamespace(Count=count, Item=lambda _: entity))
        return doc, entity, selection

    def test_selection_sets_then_modelspace_fail_once_on_495_entities(self):
        live, entity, pick = self.fixture(495)
        class Stale:
            @property
            def SelectionSets(self):
                raise AttributeError("obsolete.SelectionSets")
        class Busy:
            SelectionSets = live.SelectionSets
            @property
            def ModelSpace(self):
                raise ComError(-2147418111)
        bind = Mock(side_effect=[Busy(), live])
        with self.variants(), patch.object(backend.time, "sleep"):
            self.assertEqual(backend.edit_samples(Stale(), rebind=bind), {"AcDbLine": "AB"})
        self.assertEqual(bind.call_count, 2)
        live.SelectionSets.Add.assert_called_once()
        pick.Delete.assert_called_once()
        self.assertEqual(entity.Move.call_count, 2)

    def test_move_failure_is_not_replayed_or_compensated(self):
        doc, entity, pick = self.fixture(6, move_error=ComError(-2147418111))
        bind = Mock()
        with self.variants(), self.assertRaises(ComError):
            backend.edit_samples(doc, rebind=bind)
        entity.Move.assert_called_once()
        pick.Delete.assert_called_once()
        bind.assert_not_called()

    def test_publish_rebinds_after_plot_and_preserves_files_on_failure(self):
        for fail in (False, True):
            with self.subTest(fail=fail), temp() as tmp:
                root = Path(tmp)
                seed = root/"in.dxf"
                seed.write_bytes(b"DXF")
                dst = root/"out"
                original = Mock()
                original.SaveAs.side_effect = lambda file, _: Path(file).write_bytes(b"DWG")
                fresh = Mock()
                fresh.SaveAs.side_effect = lambda file, _: Path(file).write_bytes(b"DXF")
                stale = Mock(ModelSpace=Mock(Count=495), ReadOnly=False)
                plotted = []
                def plot(document, path, *, rebind):
                    plotted.append(document)
                    path.write_bytes(b"PDF")
                    return rebind()
                def edit(document, *, rebind):
                    self.assertEqual(plotted, [stale])
                    self.assertIs(document, fresh)
                    if fail:
                        raise AttributeError("test acceptance failure")
                    return {"AcDbLine": "AB"}
                with patch.object(backend, "connect", return_value=Mock(Documents=Mock(Count=0))), \
                        patch.object(backend, "open_exact", side_effect=[original, original, stale, fresh]), \
                        patch.object(backend, "active", side_effect=[original,original]+[fresh]*8), \
                        patch.object(backend, "layout_to_pdf", return_value="A1"), \
                        patch.object(backend, "session_identity", return_value=cap.Host("autocad", 2024, "win32")), \
                        patch.object(backend, "plot", side_effect=plot), \
                        patch("saturncad.pdfquality.repair_plot", return_value={"state": "unchanged"}), \
                        patch.object(backend, "edit_samples", side_effect=edit):
                    context = self.assertRaisesRegex(AttributeError, "acceptance") if fail else nullcontext()
                    with context:
                        result = backend.AutoCAD().publish(seed, dst, {"size_mm": [841, 594]}, verify_native=True)
                self.assertEqual((dst/"drawing.dwg").read_bytes(), b"DWG")
                self.assertEqual((dst/"sheet.pdf").read_bytes(), b"PDF")
                original.SaveAs.assert_called_once()
                self.assertEqual(fresh.SaveAs.call_count, 0 if fail else 1)
                self.assertEqual(plotted, [stale] if fail else [stale, fresh])
                if not fail:
                    self.assertEqual(result["model_entities"], 495)

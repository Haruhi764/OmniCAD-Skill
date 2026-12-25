"""Synthetic COM fault injection. No installed CAD or live COM is needed."""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch

from saturncad import backend, capabilities, supervisor


class Busy(Exception):
    hresult = -2147418111


class Offline(Exception):
    hresult = 0x800401FD


class Tab:
    def __init__(self, app, path):
        self.Application = app
        self.HWND = app.serial
        app.serial += 1
        self.FullName = str(path)
        self.ModelSpace = NS(Count=2)
        self.ReadOnly = False
        self.Plot = self
        self.setting = 3
        app.tabs.append(self)

    def Activate(self):
        self.Application.ActiveDocument = self

    def Close(self, save):
        self.Application.events.append(("close", self.HWND, Path(self.FullName).name, save))
        self.Application.tabs.remove(self)

    def SaveAs(self, name, code):
        self.Application.events.append(("save", self.HWND, Path(self.FullName).name, code))
        self.FullName = name
        Path(name).write_bytes(b"fixture")

    def PlotToFile(self, name, device):
        self.Application.events.append(("plot", self.HWND))
        Path(name).write_bytes(b"fixture")
        return True

    def GetVariable(self, name):
        return self.setting

    def SetVariable(self, name, value):
        self.Application.events.append(("set", self.HWND, value))
        self.setting = value


class App:
    def __init__(self, root):
        self.tabs = []
        self.events = []
        self.serial = 1
        self.Documents = self
        self.foreign = self.ActiveDocument = Tab(self, root / "foreign.dwg")

    @property
    def Count(self):
        return len(self.tabs)

    def Item(self, index):
        return self.tabs[index]

    def Open(self, path, read_only):
        self.events.append(("open", Path(path).name))
        doc = next((d for d in self.tabs if d.FullName == path), None)
        self.ActiveDocument = doc or Tab(self, path)
        return self.ActiveDocument


class NativeCase(TestCase):
    def setUp(self):
        evidence = Path(".local/evidence/native")
        evidence.mkdir(parents=True, exist_ok=True)
        temp = TemporaryDirectory(dir=evidence)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.source = self.root / "source.dwg"
        self.source.write_bytes(b"original")
        self.out = self.root / "out"
        self.app = App(self.root)
        for name, value in (("connect", self.app), ("session_identity", capabilities.Host(
                "autocad", 2024, "win32"))):
            p = patch.object(backend, name, return_value=value)
            p.start()
            self.addCleanup(p.stop)
        p = patch.object(backend.time, "sleep")
        self.sleep = p.start()
        self.addCleanup(p.stop)

    def test_document_alias_checks_identity_and_rejects_duplicate_tabs(self):
        alias = self.root / "ALIAS~1" / self.source.name
        tab = Tab(self.app, alias)
        original = backend._long_local_name
        with patch.object(backend, "_long_local_name",
                          side_effect=lambda path: self.source if path == alias else original(path)):
            self.assertIs(backend.active(self.app, self.source), tab)
            with self.assertRaises(backend._ExistingTab):
                backend.open_exact(self.app, self.source)
            with self.assertRaisesRegex(RuntimeError, "Native document changed"):
                backend._check_document(tab, self.source, ("window", tab.HWND + 1))
            Tab(self.app, self.source)
            with self.assertRaisesRegex(RuntimeError, "Ambiguous"):
                backend._matching_tabs(self.app, {self.source})
        self.assertFalse(self.app.events)

    def test_same_leaf_in_another_directory_does_not_bind(self):
        Tab(self.app, self.root / "elsewhere" / self.source.name)
        with self.assertRaises(backend._BindingFailure):
            backend.active(self.app, self.source)
        self.assertIsNone(backend._full_path(NS(FullName=self.source.name)))
        self.assertFalse(self.app.events)

    def test_document_spelling_in_existing_directory(self):
        folder = self.root / "Fixture ~ with a long directory name"
        folder.mkdir()
        alias = folder
        if sys.platform == "win32":
            import ctypes
            short = ctypes.create_unicode_buffer(32768)
            n = ctypes.windll.kernel32.GetShortPathNameW(str(folder), short, len(short))
            self.assertTrue(0 < n < len(short))
            # On volumes with 8.3 disabled, Windows returns the original spelling.
            alias = Path(short.value)
        doc = Tab(self.app, alias / self.source.name)
        target = folder / self.source.name
        self.assertIs(backend.active(self.app, target), doc)
        target.write_bytes(b"fixture")
        self.assertIs(backend.active(self.app, target), doc)
        self.assertEqual(backend._full_path(doc), target)
        self.assertFalse(self.app.events)

    def test_preexisting_target_tab_is_neither_saved_nor_closed(self):
        existing = Tab(self.app, self.out / "working.dwg")
        with self.assertRaises(RuntimeError):
            backend.AutoCAD().readback(self.source, self.out)
        self.assertIn(existing, self.app.tabs)
        self.assertEqual(self.app.events, [])

    def test_tab_opened_while_waiting_for_idle_is_not_acquired(self):
        def ready():
            if self.app.GetAcadState.call_count == 1:
                return NS(IsQuiescent=False)
            self.other = Tab(self.app, self.out / "working.dwg")
            return NS(IsQuiescent=True)
        self.app.GetAcadState = Mock(side_effect=ready)
        with self.assertRaises(RuntimeError):
            backend.AutoCAD().readback(self.source, self.out)
        self.assertIn(self.other, self.app.tabs)
        self.assertEqual(self.app.events, [])

    def test_target_opened_during_method_resolution_is_not_acquired(self):
        app = self.app
        class Later:
            @property
            def Open(inner):
                self.other = Tab(app, self.out / "working.dwg")
                return app.Open
            @property
            def Count(inner):
                return app.Count
            def Item(inner, index):
                return app.Item(index)
        self.app.Documents = Later()
        with self.assertRaises(RuntimeError):
            backend.AutoCAD().readback(self.source, self.out)
        self.assertIn(self.other, self.app.tabs)
        self.assertEqual(self.app.events, [])

    def test_reusing_path_does_not_authorize_close_of_a_different_document(self):
        original_open = self.app.Open
        dwg = self.out / "drawing.dwg"
        def opening(path, read_only):
            if Path(path).name == "working.dxf" and dwg.exists():
                self.app.ActiveDocument.FullName = str(self.root / "reassigned.dwg")
                self.replacement = Tab(self.app, dwg)
            return original_open(path, read_only)
        self.app.Open = opening
        with self.assertRaises(RuntimeError):
            backend.AutoCAD().publish(self.source, self.out, None)
        self.assertIn(self.replacement, self.app.tabs)
        self.assertFalse([e for e in self.app.events if e[0] == "close" and e[2] != "working.dxf"])
        self.assertEqual(self.source.read_bytes(), b"original")

    def test_save_as_method_resolution_cannot_redirect_a_write(self):
        original_open = self.app.Open
        class Drift(Tab):
            @property
            def SaveAs(tab):
                tab.FullName = str(self.root / "drift.dwg")
                return super().SaveAs
        def opening(path, read_only):
            if Path(path).name == "working.dwg":
                self.app.ActiveDocument = Drift(self.app, path)
                return self.app.ActiveDocument
            return original_open(path, read_only)
        self.app.Open = opening
        with self.assertRaises(RuntimeError):
            backend.AutoCAD().readback(self.source, self.out)
        self.assertEqual(self.app.events, [])
        self.assertFalse((self.out / "readback.dxf").exists())

    def test_unknown_open_result_does_not_close_an_unconfirmed_tab(self):
        def fail(path, read_only):
            self.other = Tab(self.app, path)
            raise Busy("open rejected")
        self.app.Open = Mock(side_effect=fail)
        with self.assertRaises(Busy):
            backend.AutoCAD().readback(self.source, self.out)
        self.app.Open.assert_called_once()
        self.assertIn(self.other, self.app.tabs)
        self.assertEqual(self.app.events, [])

    def test_activate_is_not_proof_that_plot_uses_the_right_tab(self):
        doc = Tab(self.app, self.root / "job.dwg")
        doc.Activate = Mock()
        with self.assertRaises(RuntimeError):
            backend.plot(doc, self.root / "p.pdf", rebind=lambda: doc)
        self.assertEqual(self.app.events, [])

    def test_zero_background_plot_needs_no_variable_writes(self):
        doc = Tab(self.app, self.root / "job.dwg")
        doc.setting = 0
        backend.plot(doc, self.root / "p.pdf", rebind=lambda: doc)
        self.assertEqual(self.app.events, [("plot", doc.HWND)])

    def test_close_rebinds_after_multiple_busy_reads(self):
        work = self.root / "job.dwg"
        doc = Tab(self.app, work)
        class Loading:
            attempts = 0
            @property
            def Documents(inner):
                inner.attempts += 1
                if inner.attempts <= 4:
                    raise Busy()
                return self.app
        with backend.owned_documents(Loading()) as owned:
            owned.add(work)
        self.assertEqual(self.app.events, [("close", doc.HWND, work.name, False)])
        self.assertEqual(self.sleep.call_count, 4)

    def test_empty_ownership_never_enumerates_tabs(self):
        class Lost:
            @property
            def Documents(self):
                raise AssertionError("unneeded Documents")
        with backend.owned_documents(Lost()):
            pass

    def test_busy_save_lookup_then_busy_write_is_invoked_once(self):
        class Loading:
            @property
            def SaveAs(self):
                raise Busy("lookup")
        live = Mock()
        live.SaveAs.side_effect = Busy("dispatched")
        bind = Mock(side_effect=[Loading(), Loading(), live])
        with self.assertRaisesRegex(Busy, "dispatched"):
            backend.save_as(Loading(), self.root / "saved.dwg", 64, rebind=bind)
        live.SaveAs.assert_called_once()
        self.assertEqual(bind.call_count, 3)

    def test_plot_busy_on_engine_and_restore_lookup_only(self):
        class Loading(Tab):
            attempts = 0
            @property
            def Plot(self):
                self.attempts += 1
                if self.attempts < 4:
                    raise Busy()
                return self
            @Plot.setter
            def Plot(self, value):
                pass
        doc = Loading(self.app, self.root / "job.dwg")
        bind = Mock(side_effect=[doc, doc, doc, doc, Busy(), Busy(), doc])
        self.assertIs(backend.plot(doc, self.root / "p.pdf", rebind=bind), doc)
        self.assertEqual(self.app.events, [("set", doc.HWND, 0), ("plot", doc.HWND), ("set", doc.HWND, 3)])

    def test_disconnect_from_identity_is_never_swallowed_or_retried(self):
        class Session:
            Name = "AutoCAD"
            Version = "24.3"
            Documents = NS(Count=1)
            @property
            def FullName(self):
                raise Offline()
        with self.assertRaises(Offline):
            capabilities.session_identity(Session())
        self.assertEqual(supervisor.classify(Offline()), "disconnected")
        self.sleep.assert_not_called()

    def test_busy_exhaustion_is_bounded_and_does_not_change_documents(self):
        class Loading:
            @property
            def ActiveDocument(self):
                raise Busy()
            @property
            def Documents(self):
                raise AttributeError("stale fallback")
        with self.assertRaises(RuntimeError) as failure:
            backend.active(Loading(), self.root / "job.dwg")
        self.assertEqual(supervisor.classify(failure.exception), "busy")
        self.assertEqual(self.sleep.call_count, backend.READ_ATTEMPTS - 1)
        self.assertLess(sum(call.args[0] for call in self.sleep.call_args_list), 10)

    def test_complete_sample_coverage_stops_the_read_only_scan(self):
        kinds = sorted(backend.EDITABLE_KINDS)
        model = NS(Count=495, Item=Mock(side_effect=lambda i: NS(ObjectName=kinds[i % len(kinds)])))
        _, candidates = backend._edit_inputs(NS(ModelSpace=model, SelectionSets=object()), None)
        self.assertEqual(set(candidates), set(kinds))
        self.assertEqual(model.Item.call_count, len(kinds))

    def test_no_early_stop_when_last_kind_is_rare(self):
        model = NS(Count=495, Item=Mock(side_effect=lambda i: NS(
            ObjectName="AcDbMLeader" if i == 494 else "AcDbLine")))
        _, candidates = backend._edit_inputs(NS(ModelSpace=model, SelectionSets=object()), None)
        self.assertEqual(candidates["AcDbMLeader"][0], 494)
        self.assertEqual(model.Item.call_count, 495)

    def test_same_iunknown_with_new_dispatch_wrappers_is_safe_to_rebind(self):
        # Each wrapper has its own Python identity. Only the underlying COM
        # identity stays stable, even when the document changes its filename.
        iid = object()
        def wrap(tab):
            def query(requested):
                self.assertIs(requested, iid)
                return tab
            return NS(_oleobj_=NS(QueryInterface=query), FullName=tab.FullName, ModelSpace=tab.ModelSpace,
                      ReadOnly=False, SaveAs=tab.SaveAs, Close=tab.Close)
        original = self.app.Open
        def open_doc(path, read_only):
            tab = original(path, read_only)
            self.app.ActiveDocument = self.app.foreign
            return wrap(tab)
        self.app.Open = open_doc
        self.app.Item = lambda i: wrap(self.app.tabs[i])
        with patch.dict(sys.modules, {"pythoncom": NS(IID_IUnknown=iid)}):
            result = backend.AutoCAD().readback(self.source, self.out)
        self.assertEqual(result.read_bytes(), b"fixture")
        self.assertEqual(self.app.tabs, [self.app.foreign])
        self.assertEqual([e[0] for e in self.app.events], ["open", "save", "close"])

    def test_rebinding_after_stale_save_never_falls_through_to_other_tab(self):
        class Unavailable(Tab):
            @property
            def SaveAs(self):
                raise AttributeError("wrapper invalidated")
        old = Unavailable(self.app, self.root / "job.dwg")
        with self.assertRaises(RuntimeError):
            backend.save_as(old, self.root / "export.dxf", 65, rebind=lambda: self.app.foreign)
        self.assertEqual(self.app.events, [])

    def test_plot_cannot_set_variables_on_a_foreign_restore_proxy(self):
        doc = Tab(self.app, self.root / "job.dwg")
        bind = Mock(side_effect=[doc, self.app.foreign])
        with self.assertRaises(RuntimeError):
            backend.plot(doc, self.root / "p.pdf", rebind=bind)
        self.assertNotIn(("set", self.app.foreign.HWND, 3), self.app.events)
        self.assertEqual(self.app.events.count(("plot", doc.HWND)), 1)

    def test_plot_does_not_overwrite_a_concurrently_changed_setting(self):
        doc = Tab(self.app, self.root / "job.dwg")
        plot = doc.PlotToFile
        def change_setting(*args):
            doc.setting = 2
            return plot(*args)
        doc.PlotToFile = change_setting
        with self.assertRaises(RuntimeError):
            backend.plot(doc, self.root / "p.pdf", rebind=lambda: doc)
        self.assertEqual(doc.setting, 2)
        self.assertEqual(self.app.events.count(("plot", doc.HWND)), 1)

    def test_busy_rebind_cannot_multiply_the_retry_budget(self):
        class Loading:
            @property
            def ActiveDocument(self):
                raise Busy()
            @property
            def Documents(self):
                raise Busy()
        class Stale:
            @property
            def SaveAs(self):
                raise AttributeError("no method")
        old = self.root / "job.dwg"
        with self.assertRaises(RuntimeError) as failure:
            backend.save_as(Stale(), self.root / "x.dxf", 65, rebind=lambda: backend.active(Loading(), old))
        self.assertEqual(supervisor.classify(failure.exception), "busy")
        self.assertLessEqual(self.sleep.call_count, backend.READ_ATTEMPTS)

    def test_quiescence_exhaustion_is_busy_and_open_is_never_called(self):
        self.app.GetAcadState = Mock(return_value=NS(IsQuiescent=False))
        with self.assertRaises(RuntimeError) as failure:
            backend.open_exact(self.app, self.source)
        self.assertEqual(supervisor.classify(failure.exception), "busy")
        self.assertEqual(self.app.events, [])
        self.assertEqual(self.app.GetAcadState.call_count, backend.READ_ATTEMPTS)

    def test_dispatch_exception_preserves_its_inner_disconnect(self):
        wrapped = Exception("dispatch")
        wrapped.hresult = -2147352567
        wrapped.excepinfo = (None, None, None, None, None, -2147417848)
        self.assertEqual(supervisor.classify(wrapped), "disconnected")
        self.assertIsNone(backend._transient_read(wrapped))

    def test_inactive_document_with_relative_name_cannot_be_matched(self):
        self.app.ActiveDocument.FullName = "relative.dwg"
        with self.assertRaises(RuntimeError):
            backend.active(self.app, Path("relative.dwg"))
        self.assertEqual(self.app.events, [])

    def test_registration_or_product_name_cannot_substitute_for_live_executable(self):
        for exe in (r"C:\AutoCAD 2024\viewer.exe", "acad.exe", ""):
            host = capabilities.Host("autocad", 2024, "win32", executable=exe)
            client = Mock()
            with self.subTest(exe), patch.object(backend, "require_registered_year", return_value=None), \
                    patch.object(backend, "ready_identity", return_value=host), self.assertRaises(RuntimeError):
                backend._connect(client, None)
            client.Dispatch.assert_not_called()
            client.DispatchEx.assert_not_called()

    def test_unknown_native_close_result_is_not_dispatched_again(self):
        original_open = self.app.Open
        failure = RuntimeError("uncertain close")
        close = Mock(side_effect=failure)
        def opening(path, read_only):
            tab = original_open(path, read_only)
            if tab.HWND == 2:
                tab.Close = close
            return tab
        self.app.Open = opening
        with self.assertRaises(RuntimeError) as result:
            backend.AutoCAD().publish(self.source, self.out, None)
        self.assertIs(result.exception, failure)
        close.assert_called_once_with(False)
        self.assertEqual((self.out / "drawing.dwg").read_bytes(), b"fixture")

    def test_anchor_restore_failure_never_masks_forward_mismatch(self):
        doc = Mock(TextString="unchanged", InsertionPoint=(0., 1., 0.), Handle="9")
        doc.Move.side_effect = [None, OSError("secondary restore error")]
        with self.assertRaisesRegex(RuntimeError, "translation mismatch"), self.assertLogs(level="WARNING"):
            backend._verify_anchor_move(doc, "AcDbMText", 0., .5, .5, 1e-5)
        self.assertEqual(doc.Move.call_count, 2)

    def test_disconnected_save_keeps_evidence_without_further_cad_calls(self):
        original = Tab.SaveAs
        def save(doc, name, code):
            original(doc, name, code)
            raise Offline()
        with patch.object(Tab, "SaveAs", save), self.assertRaises(Offline):
            backend.AutoCAD().readback(self.source, self.out)
        self.assertEqual([e[0] for e in self.app.events], ["open", "save"])
        self.assertEqual((self.out / "readback.dxf").read_bytes(), b"fixture")
        self.assertEqual(self.source.read_bytes(), b"original")

    def test_read_only_property_failure_rebinds_before_any_save(self):
        original = self.app.Open
        class Stale:
            @property
            def ReadOnly(self):
                self.app.ActiveDocument = self.live
                raise AttributeError("stale ReadOnly")
        def opening(path, read_only):
            live = original(path, read_only)
            stale = Stale()
            stale.app, stale.live = self.app, live
            stale.HWND, stale.FullName, stale.ModelSpace = live.HWND, live.FullName, live.ModelSpace
            self.app.ActiveDocument = stale
            return stale
        self.app.Open = opening
        backend.AutoCAD().readback(self.source, self.out)
        self.assertEqual([e[0] for e in self.app.events], ["open", "save", "close"])

    def test_save_target_held_open_before_export_is_not_touched(self):
        existing = Tab(self.app, self.out / "readback.dxf")
        with self.assertRaises(RuntimeError):
            backend.AutoCAD().readback(self.source, self.out)
        self.assertEqual(self.app.tabs, [self.app.foreign, existing])
        self.assertEqual([e[0] for e in self.app.events], ["open", "close"])

    def test_export_target_opened_during_save_lookup_is_left_alone(self):
        class DuringSave(Tab):
            @property
            def SaveAs(tab):
                self.other = Tab(self.app, self.out / "readback.dxf")
                return super().SaveAs
        def opening(path, read_only):
            self.app.ActiveDocument = DuringSave(self.app, path)
            return self.app.ActiveDocument
        self.app.Open = opening
        with self.assertRaises(RuntimeError):
            backend.AutoCAD().readback(self.source, self.out)
        self.assertEqual(self.app.tabs, [self.app.foreign, self.other])
        self.assertEqual([e[0] for e in self.app.events], ["close"])

    def test_layout_from_foreign_tab_is_rejected_before_setting_active_layout(self):
        doc = Tab(self.app, self.root / "working.dxf")
        doc.Activate()
        layout = Mock(Name=backend.LAYOUT, Document=self.app.foreign, ConfigName="DWG To PDF.pc3")
        layout.GetCanonicalMediaNames.return_value = ("ISO_full_bleed_A3_(420.00_x_297.00_MM)",)
        doc.Layouts = NS(Item=lambda name: layout)
        doc.Regen = Mock()
        with self.assertRaises(RuntimeError):
            backend.layout_to_pdf(doc, None, {"size_mm": [420, 297]})
        self.assertFalse(hasattr(doc, "ActiveLayout"))
        layout.RefreshPlotDeviceInfo.assert_not_called()

    def test_failed_restore_does_not_hide_original_plot_failure(self):
        doc = Tab(self.app, self.root / "working.dwg")
        original = RuntimeError("ambiguous plot")
        doc.PlotToFile = Mock(side_effect=original)
        doc.SetVariable = Mock(side_effect=[None, Busy()])
        with self.assertLogs(level="WARNING"), self.assertRaises(RuntimeError) as failure:
            backend.plot(doc, self.root / "p.pdf", rebind=lambda: doc)
        self.assertIs(failure.exception, original)
        self.assertEqual(doc.SetVariable.call_count, 2)
        doc.PlotToFile.assert_called_once()

    def test_save_does_not_overwrite_an_existing_file(self):
        target = self.root / "readback.dxf"
        target.write_bytes(b"retained")
        doc = Tab(self.app, self.root / "working.dwg")
        with self.assertRaises(FileExistsError):
            backend.save_as(doc, target, 65, rebind=lambda: doc)
        self.assertEqual(target.read_bytes(), b"retained")
        self.assertFalse(self.app.events)

    def test_multiple_tabs_with_same_full_path_cannot_be_closed_by_guess(self):
        work = self.root / "working.dwg"
        first, second = Tab(self.app, work), Tab(self.app, work)
        with self.assertRaises(RuntimeError):
            with backend.owned_documents(self.app) as owned:
                owned.add(work)
        self.assertEqual(self.app.tabs, [self.app.foreign, first, second])
        self.assertFalse(self.app.events)

    def test_wrapped_busy_after_close_does_not_authorize_repeating_a_write(self):
        work = self.root / "working.dwg"
        tab = Tab(self.app, work)
        ambiguous = RuntimeError("uncertain close")
        ambiguous.__cause__ = Busy()
        tab.Close = Mock(side_effect=ambiguous)
        with self.assertRaises(RuntimeError):
            with backend.owned_documents(self.app) as owned:
                owned.add(work)
        tab.Close.assert_called_once_with(False)

    def test_busy_close_must_not_retarget_a_new_document_at_the_same_path(self):
        work = self.root / "working.dwg"
        original = Tab(self.app, work)
        def reject(_save):
            self.app.tabs.remove(original)
            self.other = Tab(self.app, work)
            raise Busy()
        original.Close = Mock(side_effect=reject)
        with self.assertRaises(RuntimeError):
            with backend.owned_documents(self.app) as owned:
                owned.add(work)
        original.Close.assert_called_once_with(False)
        self.assertIn(self.other, self.app.tabs)
        self.assertFalse(self.app.events)

    def test_layout_media_lookup_rebinds_without_replaying_device_refresh(self):
        name = "ISO_full_bleed_A3_(420.00_x_297.00_MM)"
        lay = Mock(Name=backend.LAYOUT, ConfigName="DWG To PDF.pc3")
        lay.GetCanonicalMediaNames.side_effect = [Busy(), Busy(), (name,)]
        doc = Mock()
        doc.Layouts.Item.return_value = lay
        self.assertEqual(backend.layout_to_pdf(doc, None, {"size_mm": [420, 297]}), name)
        lay.RefreshPlotDeviceInfo.assert_called_once()
        doc.Regen.assert_called_once_with(1)
        self.assertEqual(lay.GetCanonicalMediaNames.call_count, 3)

    def test_stale_selection_sets_must_not_rebind_to_foreign_drawing(self):
        class Stale(Tab):
            @property
            def SelectionSets(self):
                raise AttributeError("stale selection sets")
        old = Stale(self.app, self.root / "working.dwg")
        self.app.foreign.SelectionSets = Mock()
        self.app.foreign.ModelSpace = NS(Count=0)
        with self.assertRaises(RuntimeError):
            backend._edit_inputs(old, lambda: self.app.foreign)
        self.app.foreign.SelectionSets.Add.assert_not_called()

    def edit_fixture(self):
        doc = Tab(self.app, self.root / "working.dwg")
        class Line:
            Layer = "test"
            ObjectName = "AcDbLine"
            Document = doc
            reads = 0
            x = 0.
            @property
            def Handle(self):
                self.reads += 1
                return "AE"
            def GetBoundingBox(self):
                return ((self.x, 0., 0.), (self.x+1., 1., 0.))
            def translate(self, start, end):
                self.x += end[0] - start[0]
        line = Line()
        line.Move = Mock(side_effect=line.translate)
        doc.ModelSpace = NS(Count=1, Item=lambda _: line)
        doc.SelectionSets = Mock()
        doc.SelectionSets.Add.return_value = Mock(Count=1)
        modules = {"pythoncom": NS(VT_ARRAY=1, VT_DISPATCH=2, VT_R8=4),
                   "win32com.client": NS(VARIANT=lambda _, value: value)}
        return patch.dict(sys.modules, modules), doc, line

    def test_foreign_entity_rejected_before_selection_or_edit(self):
        variants, doc, line = self.edit_fixture()
        line.Document = self.app.foreign
        with variants, self.assertRaises(RuntimeError):
            backend.edit_samples(doc)
        doc.SelectionSets.Add.assert_not_called()
        line.Move.assert_not_called()

    def test_foreign_entity_after_selection_is_not_moved(self):
        variants, doc, line = self.edit_fixture()
        pick = doc.SelectionSets.Add.return_value
        pick.AddItems.side_effect = lambda _: setattr(line, "Document", self.app.foreign)
        with variants, self.assertRaises(RuntimeError):
            backend.edit_samples(doc)
        pick.Delete.assert_called_once()
        line.Move.assert_not_called()

    def test_handle_lookup_is_shared_by_evidence_and_return_value(self):
        variants, doc, line = self.edit_fixture()
        with variants, self.assertLogs("saturncad.backend", level="INFO") as evidence:
            self.assertEqual(backend.edit_samples(doc), {"AcDbLine": "AE"})
        self.assertIn("handle=AE", str(evidence.output))
        self.assertEqual(line.reads, 1)
        self.assertEqual(line.Move.call_count, 2)
        self.assertEqual(line.x, 0.)

    def test_no_selection_set_or_claim_without_an_editable_entity(self):
        variants, doc, line = self.edit_fixture()
        line.ObjectName = "Unsupported"
        with variants:
            self.assertEqual(backend.edit_samples(doc), {})
        doc.SelectionSets.Add.assert_not_called()

    def test_imperial_two_branch_publish_through_worker_and_checkpoint(self):
        """Use a real synthetic DXF and blank PDF containers, with simulated CAD only."""
        import ezdxf
        from ezdxf.math import Vec2
        from ezdxf.render import ConnectionSide
        from pypdf import PdfWriter
        from saturncad import native_worker

        seed = self.root / "fixture.dxf"
        drawing = ezdxf.new("R2018")
        drawing.units = 1
        leader = drawing.modelspace().add_multileader_mtext()
        leader.set_content("TEST", char_height=.1)
        leader.add_leader_line(ConnectionSide.left, [Vec2(1, 2), Vec2(3, 3)])
        leader.add_leader_line(ConnectionSide.right, [Vec2(9, 2), Vec2(7, 3)])
        leader.build(insert=Vec2(5, 4))
        drawing.saveas(seed)
        original = seed.read_bytes()
        entity = drawing.modelspace().query("MULTILEADER")[0]
        branches = [tuple(line.vertices) for group in entity.context.leaders for line in group.lines]
        self.assertEqual(len(branches), 2)
        moves = []
        displacement = 0.

        def move(start, end):
            nonlocal displacement
            moves.append(end[0]-start[0])
            displacement += moves[-1]

        class JobTab(Tab):
            def SaveAs(tab, name, code):
                self.app.events.append(("save", code))
                Path(name).write_bytes(b"AC1032 synthetic header" if code == 64 else original)
                tab.FullName = name

            def PlotToFile(tab, name, device):
                self.app.events.append(("plot", Path(name).name))
                writer = PdfWriter()
                writer.add_blank_page(width=17*72, height=11*72)
                with Path(name).open("xb") as file:
                    writer.write(file)
                return True

        def open_tab(name, read_only):
            self.app.events.append(("open", Path(name).name))
            doc = JobTab(self.app, name)
            doc.Activate()
            lay = Mock(Name=backend.LAYOUT, Document=doc, ConfigName="DWG To PDF.pc3")
            lay.GetCanonicalMediaNames.return_value = ("ANSI_full_bleed_B_(17.00_x_11.00_Inches)",)
            doc.Layouts = NS(Item=lambda _: lay)
            doc.Regen = Mock()
            doc.SelectionSets = Mock()
            doc.SelectionSets.Add.return_value = Mock(Count=1)
            sample = NS(Document=doc, ObjectName="AcDbMLeader", TextString="TEST", Layer="0",
                        Handle=entity.dxf.handle, Move=move, LeaderCount=2,
                        GetLeaderLineIndexes=lambda i: (i,),
                        GetLeaderLineVertices=lambda i: tuple(
                            v for p in branches[i] for v in (p.x+displacement, p.y, p.z)))
            doc.ModelSpace = NS(Count=1, Item=lambda _: sample)
            return doc

        def run(args, **_):
            with patch.object(sys, "argv", ["native_worker", *args[-2:]]), \
                    patch.object(native_worker.logging, "basicConfig"):
                return Mock(returncode=native_worker.main())

        self.app.Open = open_tab
        request = {"operation": "publish", "source": str(seed), "destination": str(self.out),
                   "sheet": {"size_mm": [431.8, 279.4], "paper_units": "in"},
                   "model_unit_mm": 25.4, "verify_native": True, "year": 2024}
        modules = {"pythoncom": NS(VT_ARRAY=1, VT_DISPATCH=2, VT_R8=4),
                   "win32com.client": NS(VARIANT=lambda _, value: value)}
        with patch.dict(sys.modules, modules), patch.object(supervisor, "require_registered_year"), \
                patch.object(supervisor.subprocess, "Popen", side_effect=run) as spawn:
            result, first = supervisor.execute(request, self.root / "state", global_state=self.root / "session")
            replay, second = supervisor.execute(request, self.root / "state", global_state=self.root / "session")
        self.assertFalse(first["reused"])
        self.assertTrue(second["reused"])
        self.assertEqual(replay, result)
        spawn.assert_called_once()
        self.assertEqual(moves, [.5/25.4, -.5/25.4])
        self.assertEqual(seed.read_bytes(), original)
        self.assertEqual(result["edit_samples"], {"AcDbMLeader": entity.dxf.handle})
        self.assertEqual([event for event in self.app.events if event[0] in ("save", "plot")],
                         [("save", 64), ("plot", "raw-plot.pdf"), ("plot", "independent.pdf"), ("save", 65)])
        self.assertEqual(self.app.tabs, [self.app.foreign])


class MLeaderTests(TestCase):
    def setUp(self):
        self.x = 0.
        self.doc = Mock(LeaderCount=2, TextString="branch", Handle="96")
        self.doc.GetLeaderLineIndexes.side_effect = lambda cluster: (cluster + 5,)
        self.doc.GetLeaderLineVertices.side_effect = lambda index: (self.x, index, 0., self.x+2, 3., 0.)
        def move(start, end):
            self.x += end - start
        self.doc.Move.side_effect = move

    def verify(self):
        backend._verify_mleader_move(self.doc, 0., .5/25.4, .5/25.4, 1e-5/25.4)

    def test_nonfinite_and_missing_branch_are_never_verified(self):
        with self.subTest("NaN"):
            self.doc.GetLeaderLineVertices.side_effect = lambda i: (float("nan"), i, 0., self.x, 1., 0.)
            with self.assertRaises(RuntimeError):
                self.verify()
            self.doc.Move.assert_not_called()
        with self.subTest("empty branch"):
            self.setUp()
            self.doc.GetLeaderLineIndexes.side_effect = lambda cluster: () if cluster else (5,)
            with self.assertRaises(RuntimeError):
                self.verify()
            self.doc.Move.assert_not_called()

    def test_cluster_swap_even_with_unchanged_line_ids_is_detected(self):
        self.doc.GetLeaderLineIndexes.side_effect = lambda cluster: (6-cluster if self.x else 5+cluster,)
        with self.assertRaisesRegex(RuntimeError, "translation"):
            self.verify()
        self.assertEqual(self.doc.Move.call_count, 2)
        self.assertEqual(self.x, 0.)

    @patch.object(backend.time, "sleep")
    def test_busy_vertex_read_after_move_never_replays_move(self, sleep):
        read = self.doc.GetLeaderLineVertices.side_effect
        def vertices(index):
            if self.x and sleep.call_count < 3:
                raise Busy()
            return read(index)
        self.doc.GetLeaderLineVertices.side_effect = vertices
        self.verify()
        self.assertEqual(self.doc.Move.call_count, 2)
        self.assertEqual(sleep.call_count, 3)
        self.assertEqual(self.x, 0.)
        self.doc.GetBoundingBox.assert_not_called()

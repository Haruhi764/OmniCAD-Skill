"""Fault injection around actual AutoCAD orchestration, with a fake document collection."""
from pathlib import Path
from types import SimpleNamespace
import sys
from unittest import TestCase
from unittest.mock import Mock, patch

from saturncad import backend
from test_v12 import temp
from test_v121 import ComError


class CAD:
    def __init__(self, root, fail, late_cleanup_failure=False):
        self.failure = RuntimeError("injected " + fail)
        self.fail = fail
        self.late_cleanup_failure = late_cleanup_failure
        self.events = []
        self.documents = [Document(self, root / "user.dwg")]
        self.original = self.documents[0]
        self.Documents = self

    def step(self, operation):
        self.events.append(operation)
        if operation == self.fail:
            raise self.failure

    def Open(self, path, _read_only):
        path = Path(path)
        doc = Document(self, path)
        self.documents.append(doc)
        # AutoCAD can complete Open before the caller receives a failure.
        self.step("open:" + path.name)
        return doc

    @property
    def ActiveDocument(self):
        return self.original

    @property
    def Count(self):
        return len(self.documents)

    def Item(self, index):
        return self.documents[index]


class Document:
    def __init__(self, cad, path):
        self.cad = cad
        self.FullName = str(path)
        self.Plot = self

    @property
    def ModelSpace(self):
        if Path(self.FullName).name == "drawing.dwg":
            self.cad.step("modelspace")
        return SimpleNamespace(Count=4)

    @property
    def ReadOnly(self):
        self.cad.step("read-only")
        return False

    def SaveAs(self, path, _version):
        path = Path(path)
        path.write_bytes(b"saved")
        self.FullName = str(path)
        self.cad.step("save:" + path.name)

    def Close(self, _save):
        name = Path(self.FullName).name
        self.cad.step("close:" + name)
        if self.cad.late_cleanup_failure:
            raise OSError("injected cleanup failure")
        self.cad.documents.remove(self)

    def PlotToFile(self, path, _device):
        path = Path(path)
        path.write_bytes(b"%PDF-test")
        self.cad.step("plot:" + path.name)
        return True

    def GetVariable(self, _name):
        return 3

    def Activate(self):
        self.cad.step("activate:" + Path(self.FullName).name)

    def SetVariable(self, _name, _value):
        pass


class Lifecycle(TestCase):
    def test_cleanup_rebinds_busy_close_and_preserves_foreign_tab(self):
        with temp() as t:
            root=Path(t).resolve()
            cad=CAD(root,"unused")
            work=root/"working.dxf"
            initial=Document(cad,work)
            replacement=Document(cad,work)
            cad.documents.append(initial)
            close=Document.Close
            def rejected(document,save):
                if document is initial:
                    cad.documents[cad.documents.index(document)]=replacement
                    raise ComError(-2147418111)
                close(document,save)
            with patch.object(Document,"Close",autospec=True,side_effect=rejected) as calls, \
                    patch.object(backend.time,"sleep"):
                with backend.owned_documents(cad) as paths:
                    paths.add(work)
            self.assertEqual([c.args for c in calls.call_args_list],[(initial,False),(replacement,False)])
            self.assertEqual(cad.documents,[cad.original])

    def test_cleanup_does_not_replay_busy_close_if_document_is_gone(self):
        with temp() as t:
            root=Path(t).resolve()
            cad=CAD(root,"unused")
            work=root/"working.dxf"
            own=Document(cad,work)
            cad.documents.append(own)
            def rejected(document,_save):
                self.assertIs(document,own)
                cad.documents.remove(document)
                raise ComError(-2147418111)
            with patch.object(Document,"Close",autospec=True,side_effect=rejected) as calls, \
                    patch.object(backend.time,"sleep"):
                with backend.owned_documents(cad) as paths:
                    paths.add(work)
            calls.assert_called_once_with(own,False)
            self.assertEqual(cad.documents,[cad.original])

    def exercise_close(self, close_state, *, after_edit=False):
        with temp() as t:
            root = Path(t).resolve()
            seed = root / "seed.dxf"
            seed.write_bytes(b"original")
            out = root / "out"
            dwg = out / "drawing.dwg"
            cad = CAD(root, "unused")
            close = Document.Close
            failure = AttributeError("stale Close proxy") if close_state == "stale" else RuntimeError("close failure")
            attempts = []
            trigger = 2 if after_edit else 1

            def close_with_fault(document, save):
                if document.FullName == str(dwg):
                    attempts.append(document)
                    if len(attempts) == trigger and close_state != "success":
                        if close_state == "already_closed":
                            close(document, save)
                        if close_state == "stale":
                            index = cad.documents.index(document)
                            cad.documents[index] = Document(cad, dwg)
                        raise failure
                    if len(attempts) > trigger and close_state == "persistent":
                        raise OSError("cleanup Close failure")
                close(document, save)

            with patch.object(Document, "Close", close_with_fault), \
                    patch.object(backend, "connect", return_value=cad), \
                    patch.object(backend, "layout_to_pdf", return_value="A1"), \
                    patch.object(backend, "session_identity", return_value=SimpleNamespace(report=lambda: {})), \
                    patch.object(backend, "edit_samples", return_value={"AcDbLine": "1"}), \
                    patch("saturncad.pdfquality.repair_plot"), \
                    patch.object(backend.logging, "warning") as warning:
                adapter = backend.AutoCAD()
                if close_state == "success":
                    result = adapter.publish(seed, out, {"size_mm": [841, 594]}, verify_native=True)
                    self.assertTrue(result["editable_reopened"])
                    self.assertTrue((out / "independent.pdf").is_file())
                else:
                    with self.assertRaises(type(failure)) as raised:
                        adapter.publish(seed, out, {"size_mm": [841, 594]}, verify_native=True)
                    self.assertIs(raised.exception, failure)
                if close_state == "persistent":
                    warning.assert_called_once()
                    self.assertIn("cleanup Close failure", str(warning.call_args.args[1]))
                    self.assertEqual([d.FullName for d in cad.documents], [cad.original.FullName, str(dwg)])
                else:
                    warning.assert_not_called()
                    self.assertEqual(cad.documents, [cad.original])
            expected = 2 if close_state == "success" else trigger + (close_state != "already_closed")
            self.assertEqual(len(attempts), expected)
            if close_state == "stale":
                self.assertIsNot(attempts[-1], attempts[-2])
            self.assertNotIn("close:user.dwg", cad.events)
            self.assertEqual(cad.events.count("save:drawing.dwg"), 1)
            self.assertEqual(dwg.read_bytes(), b"saved")
            self.assertEqual(seed.read_bytes(), b"original")
            if after_edit or close_state == "success":
                self.assertEqual((out / "sheet.pdf").read_bytes(), b"%PDF-test")

    def test_close_success_reopens_and_cleans_up(self):
        self.exercise_close("success")

    def test_close_failure_at_either_reopen_is_cleaned_up(self):
        for after_edit in (False, True):
            with self.subTest(after_edit=after_edit):
                self.exercise_close("transient", after_edit=after_edit)

    def test_persistent_close_failure_preserves_primary_error_and_files(self):
        self.exercise_close("persistent", after_edit=True)

    def test_close_applied_before_error_is_not_replayed(self):
        self.exercise_close("already_closed")

    def test_cleanup_binds_fresh_proxy_after_close_error(self):
        self.exercise_close("stale", after_edit=True)

    def test_non_mm_dimension_sample_translates_text_and_geometry_and_restores(self):
        class Dim:
            ObjectName="AcDbRotatedDimension"
            Handle="A4"
            Layer="DIMS"
            Measurement=20.
            x=2.
            updated=False
            moves=[]

            @property
            def TextPosition(self):
                self.assert_updated()
                return (self.x,3.,0.)

            def assert_updated(self):
                if not self.updated:
                    raise AssertionError("Dimension display geometry is stale")

            def Update(self):
                self.updated=True

            def GetBoundingBox(self):
                self.assert_updated()
                return ((self.x-1.,2.,0.),(self.x+1.,4.,0.))

            def Move(self, origin, offset):
                self.assert_updated()
                self.x+=offset[0]-origin[0]
                self.moves.append((origin,offset))
                self.updated=False

        dim=Dim()
        model=SimpleNamespace(Count=1,Item=lambda _:dim)
        pick=Mock(Count=1)
        doc=SimpleNamespace(SelectionSets=Mock(),ModelSpace=model)
        doc.SelectionSets.Add.return_value=pick
        modules={"pythoncom":SimpleNamespace(VT_ARRAY=1,VT_DISPATCH=2,VT_R8=4),
                 "win32com.client":SimpleNamespace(VARIANT=lambda _,value:value)}
        with patch.dict(sys.modules,modules):
            self.assertEqual(backend.edit_samples(doc,unit_mm=1000.),{"AcDbRotatedDimension":"A4"})
        zero,delta=(0.,0.,0.),(.0005,0.,0.)
        self.assertEqual(dim.moves,[(zero,delta),(delta,zero)])
        self.assertEqual(dim.TextPosition,(2.,3.,0.))
        self.assertEqual(dim.GetBoundingBox(),((1.,2.,0.),(3.,4.,0.)))
        pick.Delete.assert_called_once()

    def test_dimension_translation_checks_bounds_even_if_label_moved_and_keeps_first_failure(self):
        dim=Mock(TextPosition=(0.,0.,0.),Measurement=20.)
        dim.GetBoundingBox.return_value=((0.,0.,0.),(1.,1.,0.))
        restore=OSError("secondary failure")
        def move(start,end):
            if end==(0.,0.,0.):
                raise restore
            dim.TextPosition=end
        dim.Move.side_effect=move
        with self.assertLogs(level="WARNING") as log, self.assertRaisesRegex(RuntimeError,"translation mismatch"):
            backend._verify_scaled_dimension(dim,(0.,0.,0.),(.0005,0.,0.),.0005,1e-8)
        self.assertIn(str(restore),str(log.output))
        self.assertEqual(dim.Move.call_count,2)

    def test_dimension_failed_forward_write_is_not_replayed(self):
        dim=Mock(TextPosition=(0.,0.,0.),Measurement=20.)
        dim.GetBoundingBox.return_value=((0.,0.,0.),(1.,1.,0.))
        dim.Move.side_effect=OSError("uncertain write")
        with self.assertRaisesRegex(OSError,"uncertain write"):
            backend._verify_scaled_dimension(dim,(0.,0.,0.),(.0005,0.,0.),.0005,1e-8)
        dim.Move.assert_called_once()

    def exercise(self, failure, operation="publish", cleanup_error=False):
        with temp() as t:
            root = Path(t).resolve()
            src = root / "seed.dxf"
            src.write_bytes(b"original")
            out = root / "out"
            cad = CAD(root, failure, cleanup_error)
            host = SimpleNamespace(report=lambda: {})

            def layout(*_):
                cad.step("layout")
                return "A1"

            def identity(*_):
                cad.step("identity")
                return host

            def edits(*_, **_kwargs):
                cad.step("edits")
                return {"AcDbLine": "1"}

            with patch.object(backend, "connect", return_value=cad), \
                    patch.object(backend, "layout_to_pdf", side_effect=layout), \
                    patch.object(backend, "session_identity", side_effect=identity), \
                    patch.object(backend, "edit_samples", side_effect=edits), \
                    patch("saturncad.pdfquality.repair_plot"):
                with self.assertRaises(RuntimeError) as raised:
                    adapter = backend.AutoCAD()
                    if operation == "publish":
                        adapter.publish(src, out, {"size_mm": [841, 594]}, verify_native=True)
                    else:
                        adapter.readback(src, out)
            self.assertIs(raised.exception, cad.failure)
            self.assertIn(cad.original, cad.documents)
            self.assertNotIn("close:user.dwg", cad.events)
            if failure != "close:drawing.dwg" and not cleanup_error:
                self.assertEqual(cad.documents, [cad.original])
            for action in cad.events:
                if action.startswith(("save:", "plot:")):
                    self.assertEqual(cad.events.count(action), 1)
                    self.assertTrue((out / action.split(":", 1)[1]).exists())
            self.assertEqual(src.read_bytes(), b"original")

    def test_publish_failure_matrix(self):
        for failure in ("layout", "save:drawing.dwg", "open:drawing.dwg", "modelspace", "read-only",
                        "identity", "plot:raw-plot.pdf", "edits", "plot:independent.pdf",
                        "save:readback.dxf", "close:drawing.dwg"):
            with self.subTest(failure=failure):
                self.exercise(failure)

    def test_readback_save_failure(self):
        self.exercise("save:readback.dxf", operation="readback")

    def test_cleanup_failure_preserves_main_exception(self):
        self.exercise("layout", cleanup_error=True)

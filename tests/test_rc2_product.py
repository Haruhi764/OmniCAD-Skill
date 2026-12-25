from email.message import Message
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, mock
from urllib.error import HTTPError

from saturncad import backend, supervisor, update
from test_update import bundle


class Busy(Exception):
    hresult = -2147418111


class Disconnect(Exception):
    hresult = -2147023174


class EngineeringRegression(TestCase):
    def test_busy_state_lookup_does_not_abort_open_or_replay_it(self):
        class App:
            ticks = 0

            @property
            def GetAcadState(self):
                self.ticks += 1
                if self.ticks < 4:
                    raise Busy()
                return lambda: SimpleNamespace(IsQuiescent=True)

        app = App()
        app.Documents = SimpleNamespace(Open=mock.Mock())
        with mock.patch.object(backend, "_read_delay"), mock.patch.object(backend, "active"):
            backend.open_exact(app, Path("drawing.dxf"))
        app.Documents.Open.assert_called_once()
        self.assertEqual(app.ticks, 4)

    def test_mixed_busy_and_stale_does_not_end_read_loop_early(self):
        expected = Path("example.dwg").resolve()

        class App:
            attempts = 0

            @property
            def ActiveDocument(self):
                self.attempts += 1
                if self.attempts < 4:
                    raise Busy()
                return SimpleNamespace(FullName=str(expected), ModelSpace=SimpleNamespace(Count=3))

            @property
            def Documents(self):
                raise AttributeError("stale fallback")

        with mock.patch.object(backend, "_read_delay"):
            self.assertEqual(backend.active(App(), expected).ModelSpace.Count, 3)

    def test_disconnect_is_not_retried_and_context_is_classified(self):
        class App:
            @property
            def GetAcadState(self):
                raise Disconnect()
        with mock.patch.object(backend, "_read_delay") as wait, self.assertRaises(Disconnect):
            backend.ready_for_open(App())
        wait.assert_not_called()
        try:
            try:
                raise Busy()
            except Busy:
                raise RuntimeError("worker wrapper")
        except RuntimeError as error:
            self.assertEqual(supervisor.classify(error), "busy")


class UpdateBoundaries(TestCase):
    def test_proxy_denial_and_api_rate_limit_are_distinct(self):
        for remaining, expected in (("0","rate_limited"), ("14","http_error")):
            headers = Message()
            headers["X-RateLimit-Remaining"] = remaining
            error = HTTPError(update.API, 403, "Forbidden", headers, BytesIO(b'{"message":"Forbidden"}'))
            with mock.patch.object(update, "fetch_releases", side_effect=error):
                result = update.check("1.3.0", "stable")
            self.assertEqual((result["status"], result["http_status"]), (expected, 403))

    def test_archive_cannot_prepopulate_runtime(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            unzip = root/"unzip"
            unzip.mkdir()
            package, digest = bundle(root, "1.4.0rc2", {"venv/Scripts/python.exe": b"unexpected"})
            with self.assertRaisesRegex(ValueError, "Unsafe"):
                update.unpack(package, unzip, digest)
            self.assertFalse((unzip/"venv").exists())

    def test_startup_has_no_network_without_opt_in_and_respects_retries(self):
        with TemporaryDirectory() as directory, mock.patch.object(update, "check") as check:
            root = Path(directory)
            self.assertEqual(update.reminder(root,"1.3.0",online=True)["status"],"offer_opt_in")
            update.save_state(root, {"enabled":True,"channel":"stable","hours":1}, "preferences.json")
            self.assertEqual(update.reminder(root,"1.3.0",now=0)["status"],"check_due")
            check.assert_not_called()
            check.return_value = {"status":"rate_limited","current":"1.3.0","retry_after":"7200"}
            update.reminder(root,"1.3.0",online=True,now=0)
            self.assertTrue(update.reminder(root,"1.3.0",online=True,now=4000)["cached"])
            check.assert_called_once()

    def test_mixed_model_and_paper_scales_match_independent_physics(self):
        from saturncad import dxf
        from test_v13 import job, spec
        for label, length in (("mm",1.),("cm",10.),("m",1000.),("in",25.4),("ft",304.8)):
            for paper_unit, paper_mm in (("mm",1.),("in",25.4)):
                for scale in (12,48,100):
                    work = job([spec("line", "edge", start=[0, 0], end=[1, 0])])
                    work["units"] = label
                    work["sheet"].update(paper_units=paper_unit, scale_denominator=scale)
                    layout = dxf.build(work).layout(dxf.LAYOUT)
                    view = next(e for e in layout.query("VIEWPORT") if e.dxf.id != 1)
                    self.assertAlmostEqual(view.dxf.height / view.dxf.view_height * paper_mm, length/scale)

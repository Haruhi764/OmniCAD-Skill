"""Explicit release routes, independent of Windows and the running workstation."""
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

from saturncad import backend, capabilities as cap, diagnostic
from test_v12 import temp
from test_v121 import ComError, registered


class Connection(TestCase):
    def test_persistent_startup_busy_is_bounded_and_stays_classified(self):
        with patch.object(backend, "session_identity", side_effect=ComError(-2147418111)) as probe, \
                patch.object(backend.time,"sleep") as delay, self.assertRaises(ComError) as error:
            backend.ready_identity(Mock())
        self.assertEqual(probe.call_count,10)
        self.assertLess(sum(call.args[0] for call in delay.call_args_list),10)
        self.assertEqual(backend.classify(error.exception),"busy")

    def test_implicit_version_never_launches_with_multiple_installed(self):
        client=Mock()
        inventory=[cap.Host("autocad",y,"win32") for y in (2023,2024,2027)]
        with patch.object(cap,"installed_windows",return_value=inventory), \
                self.assertRaisesRegex(cap.VersionConflict,"--year"):
            backend._connect(client,None)
        self.assertEqual(client.mock_calls,[])

    def test_exact_registry_with_three_installed_releases(self):
        hosts = [cap.Host("autocad", y, "win32", executable=registered(y).executable)
                 for y in (2023, 2024, 2027)]
        requested = cap.ComRegistration(executable=hosts[1].executable, year=2024,
                                       progid=cap.RELEASE_PROGIDS[2024], status="identified")
        for not_running in (False, True):
            with self.subTest(not_running=not_running):
                client = Mock()
                if not_running:
                    client.GetActiveObject.side_effect = ComError(-2147221021)
                with patch.object(cap, "version_registration", return_value=requested), \
                        patch.object(cap, "installed_windows", return_value=hosts), \
                        patch.object(cap, "com_registration", return_value=registered(2027)), \
                        patch.object(backend, "ready_identity", return_value=hosts[1]):
                    app = backend._connect(client, 2024)
                client.GetActiveObject.assert_called_once_with(requested.progid)
                client.Dispatch.assert_not_called()
                if not_running:
                    client.DispatchEx.assert_called_once_with(requested.progid)
                    self.assertIs(app, client.DispatchEx.return_value)
                else:
                    client.DispatchEx.assert_not_called()
                    self.assertIs(app, client.GetActiveObject.return_value)

    def test_no_matching_install_or_wrong_executable_blocks(self):
        reg = cap.ComRegistration(year=2024, status="identified", executable=registered(2024).executable,
                                  progid=cap.RELEASE_PROGIDS[2024])
        with patch.object(cap, "version_registration", return_value=reg), \
                patch.object(cap, "installed_windows", return_value=[]), \
                patch.object(cap, "com_registration", return_value=registered(2027)), \
                self.assertRaises(cap.VersionConflict):
            backend._connect(Mock(), 2024)

    def test_other_instance_or_disconnected_never_launches(self):
        registration = registered(2024)
        for crash in (False, True):
            client = Mock()
            with patch.object(cap, "version_registration", return_value=None), \
                    patch.object(cap, "com_registration", return_value=registration), \
                    patch.object(backend, "ready_identity") as inspect:
                if crash:
                    inspect.side_effect = ComError(-2147023174)
                else:
                    inspect.return_value = cap.Host("autocad", 2027, "win32")
                with self.assertRaises(ComError if crash else cap.VersionConflict):
                    backend._connect(client, 2024)
            client.Dispatch.assert_not_called()
            client.DispatchEx.assert_not_called()

    def test_doctor_omits_application_and_workspace_paths(self):
        target = registered(2023)
        with temp() as t, patch.object(cap, "com_registration", return_value=target):
            report = diagnostic.inspect(Path(t) / "private_directory")
            self.assertFalse(report["workspace_writable"])
            self.assertNotIn("private_directory", str(report))
            self.assertNotIn(target.executable, str(report))
            self.assertTrue(report["next_actions"])

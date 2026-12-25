"""Regression checks for the online installer trust boundary."""
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from saturncad import update


class SignedOnlineInstall(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.trust = self.root / "provisioned-signers"
        self.verifier = self.root / "provisioned-verifier"
        self.trust.touch()
        self.verifier.touch()
        self.tag = "v1.4.0rc4"
        self.digest = "a" * 64
        self.url = update.DOWNLOAD + self.tag + "/" + update.asset_name(self.tag)
        self.args = ["--root", str(self.root), "install", self.tag, self.digest, "--confirm"]

    def invoke(self, *args):
        with redirect_stdout(StringIO()):
            return update.main([*self.args, *args])

    def trust_args(self):
        return ["--release-trust", str(self.trust), "--ssh-keygen", str(self.verifier)]

    def test_digest_confirmation_alone_cannot_download_or_run_an_installer(self):
        with mock.patch.object(update, "check") as check, mock.patch.object(update, "install") as install:
            self.assertEqual(self.invoke(), 2)
            check.assert_not_called()
            install.assert_not_called()

    def test_failed_signature_prevents_downloading_the_zip(self):
        feed = {"status": "available", "tag": self.tag, "asset": {"url": self.url, "sha256": self.digest}}
        with mock.patch.object(update, "check", return_value=feed), mock.patch.object(
                update, "transfer") as transfer, mock.patch.object(update, "install") as install, mock.patch.object(
                update.subprocess, "run", side_effect=subprocess.CalledProcessError(1, "ssh-keygen")):
            self.assertEqual(self.invoke(*self.trust_args()), 2)
            self.assertEqual([call.args[0] for call in transfer.call_args_list], [self.url + ".sig"])
            install.assert_not_called()

    def test_signature_binds_repository_release_filename_and_digest_before_install(self):
        feed = {"status": "available", "tag": self.tag, "asset": {"url": self.url, "sha256": self.digest}}
        with mock.patch.object(update, "check", return_value=feed), mock.patch.object(
                update, "transfer") as transfer, mock.patch.object(
                update, "install", return_value={}) as install, mock.patch.object(update.subprocess, "run") as verify:
            trace = mock.Mock()
            trace.attach_mock(transfer, "transfer")
            trace.attach_mock(verify, "verify")
            trace.attach_mock(install, "install")
            self.assertEqual(self.invoke(*self.trust_args()), 0)
            self.assertEqual([call[0] for call in trace.mock_calls], ["transfer", "verify", "transfer", "install"])
            self.assertEqual(verify.call_args.kwargs["input"],
                             f"Haruhi764/SaturnCAD-Skill\n{self.tag}\nSaturnCAD-1.4.0rc4-managed.zip\n{self.digest}\n".encode())
            self.assertIn(update.RELEASE_NAMESPACE, verify.call_args.args[0])

    def test_wheel_site_packages_paths_are_checked_before_install(self):
        from zipfile import ZipFile

        wheel = self.root / "pywin32-fixture.whl"
        with ZipFile(wheel, "w") as archive:
            archive.writestr("pywin32.dist-info/licenses/" + "a" * 130 + "/LICENSE", "")
        update.check_windows_install_paths(Path("/managed"), [wheel])
        with self.assertRaisesRegex(ValueError, "shorter installation root"):
            update.check_windows_install_paths(Path("/managed") / ("nested" * 25), [wheel])

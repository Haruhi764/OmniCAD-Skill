from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock
from urllib.error import URLError
from zipfile import ZipFile

from saturncad import update


def bundle(root, version, extra=None):
    name = f"wheelhouse/saturncad_skill-{version}-py3-none-any.whl"
    data = BytesIO()
    with ZipFile(data, "w") as wheel:
        wheel.writestr("saturncad/__init__.py", "")
    items = {name: data.getvalue(), "skill/src/saturncad/__init__.py": b"",
             "skill/SKILL.md": b"skill", "skill/examples/bracket.json": b"{}",
             "skill/references/start.md": b"reference"}
    items.update(extra or {})
    path = root/f"{version}.zip"
    with ZipFile(path, "w") as z:
        z.writestr("bundle.json", json.dumps({"schema": 1, "version": version, "wheel": name,
                   "files": {name: sha256(content).hexdigest() for name, content in items.items()}}))
        for name, content in items.items():
            z.writestr(name, content)
    return path, update.file_hash(path)


class ManagedUpdateTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        versions = mock.patch.object(update, "version", return_value="1.3.0")
        versions.start()
        self.addCleanup(versions.stop)

    def test_feed_channels_and_missing_managed_asset(self):
        def row(tag, pre):
            return {"tag_name": tag, "prerelease": pre, "draft": False, "assets": []}
        rows = [row("v1.3.1", False), row("v1.4.0rc3", True), row("v1.5.0b2", True)]
        with mock.patch.object(update, "fetch_releases", return_value=rows):
            for channel, tag in (("stable","v1.3.1"),("rc","v1.4.0rc3"),("beta","v1.5.0b2")):
                result = update.check("1.3.0", channel)
                self.assertEqual(result["tag"], tag)
                self.assertIsNone(result["asset"])
        with mock.patch.object(update, "fetch_releases", side_effect=URLError("offline")):
            self.assertEqual(update.check("1.3.0","stable")["status"],"offline")
            self.assertFalse((self.root/"current.json").exists())

    def test_install_health_failure_retry_and_rollback(self):
        first = bundle(self.root,"1.4.0rc1")
        second = bundle(self.root,"1.4.0rc2")
        with mock.patch.object(update,"prepare"), mock.patch.object(update,"health") as health:
            with self.assertRaisesRegex(ValueError,"confirmation"):
                update.install(self.root,*first,"v1.4.0rc1",confirmed=False)
            self.assertFalse((self.root/"versions").exists())
            good = update.install(self.root,*first,"v1.4.0rc1",confirmed=True)["active"]
            health.side_effect = OSError("health failed")
            with self.assertRaises(OSError):
                update.install(self.root,*second,"v1.4.0rc2",confirmed=True)
            self.assertEqual(update.state(self.root)["active"],good)
            health.side_effect = None
            update.install(self.root,*second,"v1.4.0rc2",confirmed=True)
            self.assertEqual(update.rollback(self.root,confirmed=True)["active"],good)
            with self.assertRaisesRegex(ValueError,"newer"):
                update.install(self.root,*first,"v1.4.0rc1",confirmed=True)

    def test_lock_permissions_and_bad_installer(self):
        path,digest = bundle(self.root,"1.4.0rc1",{"skill/../escaped": b"bad"})
        with update.lock(self.root), self.assertRaises(FileExistsError):
            update.install(self.root,path,digest,"v1.4.0rc1",confirmed=True)
        with mock.patch.object(Path,"open",side_effect=PermissionError("denied")):
            with self.assertRaises(PermissionError):
                update.install(self.root,path,digest,"v1.4.0rc1",confirmed=True)
        with self.assertRaisesRegex(ValueError,"SHA-256"):
            update.install(self.root,path,"0"*64,"v1.4.0rc1",confirmed=True)
        with self.assertRaisesRegex(ValueError,"Unsafe"):
            update.install(self.root,path,digest,"v1.4.0rc1",confirmed=True)
        self.assertIsNone(update.state(self.root)["active"])

    def test_drift_and_release_pin(self):
        path,digest = bundle(self.root,"1.4.0rc1",{"skill/src/saturncad/__init__.py":b"mismatch"})
        with self.assertRaisesRegex(ValueError,"source differs"):
            update.install(self.root,path,digest,"v1.4.0rc1",confirmed=True)
        with self.assertRaisesRegex(ValueError,"official"):
            update._validate_url("https://github.com@invalid.example/download")

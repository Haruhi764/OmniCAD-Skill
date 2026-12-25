"""An approval for one stopped CAD job is scoped to its retained marker."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from saturncad import supervisor as sup


class ReviewBoundary(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.marker = self.root / "circuit.json"
        self.marker.write_bytes(b'{"reason":"worker_error","checkpoint":"job"}')
        self.sha = sup.digest(self.marker)

    def review(self, confirmed=True):
        return sup.reset_circuit(confirmed, self.root, expected_circuit_sha256=self.sha)

    def test_bound_archive_can_run_only_once(self):
        self.review()
        archive, = self.root.glob("reviewed-*.json")
        self.assertEqual(self.sha, sup.digest(archive))
        self.assertFalse(self.marker.exists())
        with self.assertRaises(RuntimeError):
            self.review()

    def test_digest_cannot_replace_confirmation(self):
        with self.assertRaises(ValueError):
            self.review(False)
        self.assertEqual(self.sha, sup.digest(self.marker))

    def test_changed_record_untouched(self):
        self.marker.write_bytes(b'{"reason":"changed"}')
        with self.assertRaises(RuntimeError):
            self.review()
        self.assertEqual(self.marker.read_bytes(), b'{"reason":"changed"}')
        self.assertFalse(list(self.root.glob("reviewed-*")))

    def test_in_progress_must_not_be_archived_with_old_record(self):
        pending = self.root / "native-in-progress.json"
        pending.write_bytes(b"unreviewed")
        with self.assertRaises(RuntimeError):
            self.review()
        self.assertEqual(self.sha, sup.digest(self.marker))
        self.assertEqual(pending.read_bytes(), b"unreviewed")
        self.assertFalse(list(self.root.glob("reviewed-*")))

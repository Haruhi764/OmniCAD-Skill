"""Local checkpoint/worker fixtures, with no host discovery or child launches."""
import json
import math
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import ezdxf

from saturncad import native_oblique, native_worker, supervisor
from saturncad.capabilities import VersionConflict
from saturncad.records import digest


class SupervisorTests(TestCase):
    def setUp(self):
        evidence = Path(".local/evidence/native")
        evidence.mkdir(parents=True, exist_ok=True)
        temp = TemporaryDirectory(dir=evidence)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.out = self.root / "out"
        self.source = self.root / "source.dwg"
        self.source.write_bytes(b"synthetic input")
        self.state = self.root / "state"
        self.shared = self.root / "session"
        self.job = {"operation": "readback", "destination": str(self.out), "source": str(self.source)}
        self.runner = Mock(side_effect=self.readback)
        for name in ("require_registered_year", "subprocess.Popen"):
            stub = patch("saturncad.supervisor." + name)
            instance = stub.start()
            if name == "subprocess.Popen":
                self.spawn = instance
            self.addCleanup(stub.stop)

    def readback(self, _request):
        self.out.mkdir()
        path = self.out / "readback.dxf"
        path.write_bytes(b"synthetic artifact")
        return {"readback": str(path)}

    def execute(self, *, child=False):
        return supervisor.execute(self.job, self.state, global_state=self.shared,
                                  runner=None if child else self.runner)

    def test_atomic_write_fits_if_native_request_fits(self):
        path = self.root / ("c" * 64 + ".request.json")
        replace = supervisor.os.replace
        def verify_and_replace(temp, target):
            self.assertEqual(temp.parent, path.parent)
            self.assertNotEqual(temp, target)
            self.assertEqual(target, path)
            # Long output paths must not grow further just to stage the JSON.
            self.assertLessEqual(len(str(temp)), len(str(target)))
            replace(temp, target)
        with patch.object(supervisor.os, "replace", side_effect=verify_and_replace):
            supervisor.atomic_json(path, {"status": "running"})
            supervisor.atomic_json(path, {"status": "succeeded"})
        self.assertEqual(json.loads(path.read_text()), {"status": "succeeded"})
        self.assertFalse(list(path.parent.glob("*.tmp")))

    def test_interrupted_atomic_replace_preserves_previous_checkpoint(self):
        path = self.root / ("c" * 64 + ".request.json")
        path.write_bytes(b'{"prior":true}')
        with patch.object(supervisor.os, "replace", side_effect=PermissionError("in use")) as replace:
            with self.assertRaises(PermissionError):
                supervisor.atomic_json(path, {"new": True})
        self.assertEqual(path.read_bytes(), b'{"prior":true}')
        pending, target = replace.call_args.args
        self.assertEqual(pending.parent, target.parent)
        self.assertEqual(json.loads(pending.read_text()), {"new": True})

    def test_cached_request_and_result_must_still_match(self):
        _, execution = self.execute()
        self.assertTrue(self.execute()[1]["reused"])
        path = Path(execution["checkpoint"])
        original = json.loads(path.read_text(encoding="utf-8"))
        for field, update in (("request", {"operation": "publish"}),
                              ("result", {"editable_reopened": True, "model_entities": 12})):
            with self.subTest(field):
                supervisor.atomic_json(path, original | {field: original[field] | update})
                with self.assertRaises(RuntimeError):
                    self.execute()
        self.runner.assert_called_once()
        self.spawn.assert_not_called()

    def test_no_cache_success_with_an_interrupted_global_session(self):
        self.execute()
        marker = self.shared / "native-in-progress.json"
        marker.write_text('{"reason":"interrupted"}')
        with self.assertRaisesRegex(RuntimeError, "circuit"):
            self.execute()
        self.assertTrue(marker.exists())
        self.runner.assert_called_once()

    def test_shared_artifact_or_wrong_filename_is_not_an_independent_result(self):
        self.out.mkdir()
        path = self.out / "drawing.dwg"
        path.write_bytes(b"not two outputs")
        with self.assertRaises(ValueError):
            supervisor._artifact_hashes({"dwg": str(path), "readback": str(path)}, self.out,
                                        {"operation": "publish"})
        with self.assertRaises(ValueError):
            supervisor._artifact_hashes({"readback": str(path)}, self.out, self.job)

    def test_independent_pdf_digest_is_bound_to_file(self):
        self.out.mkdir()
        artifacts = {}
        for key, name in (("dwg", "drawing.dwg"), ("readback", "readback.dxf"),
                          ("pdf", "sheet.pdf"), ("replot", "independent.pdf")):
            path = self.out / name
            path.write_bytes(name.encode())
            artifacts[key] = str(path)
        job = {"operation": "publish", "sheet": {"id": 1}, "verify_native": True}
        with self.assertRaises(ValueError):
            supervisor._artifact_hashes(artifacts | {"replot_sha256": "wrong"}, self.out, job)
        result = artifacts | {"replot_sha256": digest(Path(artifacts["replot"]))}
        self.assertEqual(len(supervisor._artifact_hashes(result, self.out, job)), 4)

    def test_old_worker_envelope_cannot_be_reused_by_a_new_invocation(self):
        def fake_worker(args, **_kwargs):
            stale = {"ok": True, "result": self.readback({}), "attempt_id": "old"}
            supervisor.atomic_json(args[-1], stale)
            return Mock(returncode=0)
        self.spawn.side_effect = fake_worker
        with self.assertRaisesRegex(RuntimeError, "worker"):
            self.execute(child=True)
        self.assertTrue((self.shared / "circuit.json").exists())
        self.assertTrue((self.out / "readback.dxf").exists())
        self.spawn.assert_called_once()

    def test_interrupted_worker_keeps_its_evidence_and_blocks_replay(self):
        worker = Mock()
        worker.wait.side_effect = [subprocess.TimeoutExpired("worker", 15), 1]
        self.spawn.return_value = worker
        with self.assertRaisesRegex(RuntimeError, "timeout"):
            self.execute(child=True)
        worker.kill.assert_called_once()
        self.assertEqual(len(list(self.state.glob("*.log"))), 1)
        self.assertEqual(len(list(self.state.glob("*.request.json"))), 1)
        self.assertEqual(json.loads((self.shared / "circuit.json").read_text())["reason"], "timeout")
        with self.assertRaises(RuntimeError):
            self.execute(child=True)
        self.spawn.assert_called_once()

    def test_existing_per_job_diagnostics_are_never_truncated(self):
        request = {**self.job, "source_sha256": digest(self.source), "protocol": 1,
                   "backend_sha256": supervisor.backend_fingerprint()}
        self.state.mkdir()
        log = self.state / (supervisor._fingerprint(request) + ".log")
        log.write_bytes(b"retained")
        self.spawn.side_effect = OSError("unexpected worker")
        with self.assertRaises(RuntimeError):
            self.execute(child=True)
        self.assertEqual(log.read_bytes(), b"retained")
        self.spawn.assert_not_called()

    def test_state_alias_cannot_overwrite_source(self):
        self.state.mkdir()
        usage = self.state / "usage.json"
        before = b'{"native_jobs":0,"seconds":0}'
        usage.write_bytes(before)
        self.job["source"] = str(usage)
        with self.assertRaises((ValueError, RuntimeError)):
            self.execute()
        self.assertEqual(usage.read_bytes(), before)
        self.runner.assert_not_called()

    def test_changed_backend_during_execution_cannot_be_checkpointed(self):
        with patch.object(supervisor, "backend_fingerprint", side_effect=["first", "changed"]):
            with self.assertRaisesRegex(RuntimeError, "backend"):
                self.execute()
        self.runner.assert_called_once()
        self.assertTrue((self.shared / "circuit.json").exists())

    def test_worker_rejects_unreadable_independent_pdf(self):
        drawing = ezdxf.new()
        drawing.saveas(self.root / "readback.dxf")
        bad = self.root / "independent.pdf"
        bad.write_bytes(b"not a PDF")
        with self.assertRaises(ValueError):
            native_worker.validate_output({"readback": str(self.root / "readback.dxf"),
                                           "replot": str(bad), "replot_sha256": digest(bad)})

    def test_worker_checks_request_binding_before_adapter_construction(self):
        request = self.job | {"backend_sha256": supervisor.backend_fingerprint(),
                              "source_sha256": digest(self.source), "attempt_id": "new",
                              "request_sha256": "old"}
        payload = self.root / "input.json"
        out = self.root / "result.json"
        supervisor.atomic_json(payload, request)
        with patch.object(sys, "argv", ["worker", str(payload), str(out)]), \
                patch.object(native_worker, "AutoCAD") as adapter, patch.object(native_worker.traceback, "print_exc"):
            self.assertEqual(native_worker.main(), 1)
        adapter.assert_not_called()
        self.assertFalse(json.loads(out.read_text())["ok"])

    def _worker_in_process(self, *, change_after=False, error=None):
        def readback(source, destination):
            self.assertEqual(source, self.source)
            if error is not None:
                raise error
            destination.mkdir()
            path = destination / "readback.dxf"
            drawing = ezdxf.new()
            drawing.modelspace().add_line((0, 0), (3, 4))
            drawing.saveas(path)
            return path

        def run(args, **_kwargs):
            with patch.object(sys, "argv", ["worker", *args[-2:]]), \
                    patch.object(native_worker, "AutoCAD") as adapter, \
                    patch.object(native_worker.traceback, "print_exc"), \
                    patch.object(native_worker.logging, "basicConfig"):
                adapter.return_value.readback.side_effect = readback
                code = native_worker.main()
                adapter.return_value.readback.assert_called_once()
            if change_after:
                (self.out / "readback.dxf").write_bytes(b"replaced")
            return Mock(returncode=code)
        self.spawn.side_effect = run

    def test_worker_round_trip_and_idempotent_cache(self):
        self._worker_in_process()
        result, details = self.execute(child=True)
        self.assertFalse(details["reused"])
        self.assertEqual(len(ezdxf.readfile(result["readback"]).modelspace()), 1)
        self.assertEqual(self.execute(child=True), (result, details | {"reused": True}))
        self.spawn.assert_called_once()
        self.assertEqual(json.loads((self.state / "usage.json").read_text())["native_jobs"], 1)

    def test_worker_validated_hashes_checked_again_before_checkpoint(self):
        self._worker_in_process(change_after=True)
        with self.assertRaisesRegex(RuntimeError, "after worker validation"):
            self.execute(child=True)
        self.assertTrue((self.shared / "circuit.json").exists())
        self.assertEqual((self.out / "readback.dxf").read_bytes(), b"replaced")
        self.spawn.assert_called_once()

    def test_confirmed_version_refusal_preserves_evidence_on_retry(self):
        self._worker_in_process(error=VersionConflict("wrong host"))
        with self.assertRaisesRegex(VersionConflict, "wrong host"):
            self.execute(child=True)
        self.assertFalse((self.shared / "circuit.json").exists())
        self.assertFalse(self.out.exists())
        diagnostic = next(self.state.glob("*.result.json")).read_bytes()
        self._worker_in_process()
        self.assertFalse(self.execute(child=True)[1]["reused"])
        self.assertEqual(self.spawn.call_count, 2)
        self.assertIn(diagnostic, [p.read_bytes() for p in self.state.glob("*.result.json")])

    def test_failure_while_writing_diagnostics_does_not_mask_primary(self):
        original = supervisor.atomic_json
        def fail_late(path, content):
            if content.get("status") == "failed" or content.get("seconds", 0) > 0:
                raise OSError("diagnostic storage unavailable")
            original(path, content)
        self.runner.side_effect = RuntimeError("uncertain native write")
        with patch.object(supervisor, "atomic_json", side_effect=fail_late), self.assertLogs(level="WARNING"):
            with self.assertRaisesRegex(RuntimeError, "uncertain native write"):
                self.execute()
        self.assertTrue((self.shared / "native-in-progress.json").exists())
        with self.assertRaisesRegex(RuntimeError, "circuit"):
            self.execute()
        self.runner.assert_called_once()

    def test_worker_timeout_during_kill_preserves_timeout_classification(self):
        self.spawn.return_value.wait.side_effect = subprocess.TimeoutExpired("worker", 30)
        self.spawn.return_value.kill.side_effect = OSError("already exited")
        with self.assertLogs(level="WARNING"), self.assertRaisesRegex(RuntimeError, "timeout"):
            self.execute(child=True)
        self.spawn.return_value.kill.assert_called_once()
        self.assertEqual(json.loads((self.shared / "circuit.json").read_text())["reason"], "timeout")

    def test_crash_cannot_be_misread_as_safe_version_refusal(self):
        def crash(args, **_):
            payload = json.loads(Path(args[-2]).read_text(encoding="utf-8"))
            reply = {key: payload[key] for key in ("attempt_id", "request_sha256")}
            supervisor.atomic_json(args[-1], reply | {
                "ok": False, "type": "VersionConflict", "category": "version_conflict"})
            return Mock(returncode=9)
        self.spawn.side_effect = crash
        with self.assertRaises(RuntimeError):
            self.execute(child=True)
        self.assertTrue((self.shared / "circuit.json").exists())

    def test_changed_reason_cannot_turn_an_interruption_into_a_safe_retry(self):
        self.runner.side_effect = RuntimeError("uncertain native write")
        with self.assertRaises(RuntimeError):
            self.execute()
        marker = json.loads((self.shared / "circuit.json").read_text())
        failure = Path(marker["checkpoint"])
        checkpoint = json.loads(failure.read_text(encoding="utf-8"))
        supervisor.atomic_json(failure, checkpoint | {"reason": "version_conflict"})
        supervisor.reset_circuit(True, global_state=self.shared)
        with self.assertRaises(RuntimeError):
            self.execute()
        self.runner.assert_called_once()

    def test_corrupt_usage_cannot_raise_the_job_budget(self):
        self.state.mkdir()
        path = self.state / "usage.json"
        supervisor.atomic_json(path, {"native_jobs": -1, "seconds": 0})
        with self.assertRaises((RuntimeError, ValueError)):
            supervisor.execute(self.job, self.state, global_state=self.shared, runner=self.runner, budget=1)
        self.runner.assert_not_called()
        self.assertFalse(self.out.exists())


class ObliqueTests(TestCase):
    def test_command_rounding_cannot_exceed_extension_budget(self):
        # Rounding down in a near-parallel command increases the required reach.
        direction = .00000000006049
        bound = 1 / math.sin(math.radians(direction))
        with self.assertRaisesRegex(ValueError, "exceeding"):
            native_oblique.plan("A1", (0, 0), (1, 0), (0, 1), 0, direction, max_extension=bound*1.002)

    def test_nonplanar_witness_is_not_silently_projected(self):
        with self.assertRaises(ValueError):
            native_oblique.plan("A1", (0, 0, 20), (1, 0, 0), (0, 1, 0), 0, 45, max_extension=10)

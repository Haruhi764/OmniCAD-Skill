"""Bounded worker execution; never terminates or restarts the CAD application."""
from contextlib import contextmanager
import hashlib
import json
import logging
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import uuid

from .records import DRAWING_INPUTS, digest
from .capabilities import VersionConflict, com_failure, require_registered_year


def atomic_json(path, value):
    path = Path(path)
    # A 64-hex request name plus a UUID can exceed Windows' path limit
    # even when the checkpoint itself fits. Stage beside it on the same volume.
    tmp = path.with_name(".om-" + uuid.uuid4().hex + ".tmp")
    with tmp.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(tmp, path)


@contextmanager
def exclusive(path):
    with Path(path).open("a+b") as stream:
        if not stream.tell():
            stream.write(b"0")
            stream.flush()
        stream.seek(0)
        if sys.platform == "win32":
            import msvcrt
            try:
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as e:
                raise RuntimeError("Native execution lock is busy") from e
            try:
                yield
            finally:
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as e:
                raise RuntimeError("Native execution lock is busy") from e
            try:
                yield
            finally:
                fcntl.flock(stream, fcntl.LOCK_UN)


def default_state():
    # One circuit and lock for the current user's CAD session, regardless of project.
    return Path(os.environ.get("LOCALAPPDATA", tempfile.gettempdir())) / "SaturnCAD" / "native-v12"


class NativeBusy(RuntimeError):
    """The host reported that commands are still in progress."""


def classify(error):
    seen = set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        if isinstance(error, VersionConflict):
            return "version_conflict"
        if isinstance(error, NativeBusy):
            return "busy"
        failure = com_failure(error)
        if failure:
            return failure
        error = error.__cause__ or (None if error.__suppress_context__ else error.__context__)
    return "worker_error"


def _fingerprint(request):
    return hashlib.sha256(json.dumps(request, sort_keys=True, ensure_ascii=True, allow_nan=False).encode()).hexdigest()


def backend_fingerprint():
    """Invalidate native reuse when code affecting native publication changes."""
    root=Path(__file__).resolve().parent
    names=DRAWING_INPUTS + ("backend.py","capabilities.py","native_worker.py","supervisor.py",
                            "pdfquality.py","native_sampling.py","oqa.py","paper.py","profiles.py")
    from importlib.metadata import version, PackageNotFoundError
    inventory={name:digest(root/name) for name in names}
    inventory["python"]=sys.version
    for package in ("ezdxf","pywin32","pypdf","Pillow"):
        try:
            inventory[package]=version(package)
        except PackageNotFoundError:
            inventory[package]=None
    return _fingerprint(inventory)


def _artifact_hashes(result, destination, request):
    required = ("dwg", "readback") if request["operation"] == "publish" else ("readback",)
    if request.get("sheet"):
        required += ("pdf",)
        if request.get("verify_native"):
            required += ("replot",)
    if any(not result.get(key) for key in required):
        raise ValueError("Worker omitted required artifacts")
    names = {"readback": "readback.dxf", "dwg": "drawing.dwg", "pdf": "sheet.pdf",
             "replot": "independent.pdf", "raw_plot": "raw-plot.pdf"}
    if result.get("raw_replot"):
        names.update(raw_replot="independent.pdf", replot="independent-repaired.pdf")
    hashes = {}
    for key, name in names.items():
        if not result.get(key):
            continue
        path = Path(result[key])
        if (path != destination / name or path.resolve() != path or not path.is_file()
                or not path.stat().st_size or path.stat().st_nlink != 1):
            raise ValueError("Missing, empty, or out-of-scope native artifact: " + key)
        hashes[key] = digest(path)
    if "replot" in hashes and result.get("replot_sha256") != hashes["replot"]:
        raise ValueError("Independent plot fingerprint changed")
    if request.get("indexed_sampling"):
        proof=result.get("sampling")
        if (not isinstance(proof,dict) or proof.get("method") not in ("handles","full_scan")
                or proof.get("seed_sha256")!=request["source_sha256"]
                or proof.get("readback_sha256")!=hashes["readback"]
                or proof.get("model_entities")!=result.get("model_entities")
                or not result.get("edit_samples")):
            raise ValueError("Missing or inconsistent indexed sampling evidence")
    return hashes


def _record(**fields):
    return {**fields, "record_sha256": _fingerprint(fields)}


def _verify_record(prior):
    # This is a local consistency check, not a signature or a grant of trust.
    if prior.get("record_sha256") != _fingerprint({k: v for k, v in prior.items() if k != "record_sha256"}):
        raise RuntimeError("Checkpoint record changed; preserve it and use a new output directory")


def _reuse(prior, request, destination):
    result = prior["result"]
    if _artifact_hashes(result, destination, request) != prior["hashes"]:
        raise RuntimeError("Checkpoint artifact changed; use a new output directory")
    return result


def _run_worker(request, payload_path, result_path, log_path, timeout):
    payload = {**request, "attempt_id": uuid.uuid4().hex}
    payload["request_sha256"] = _fingerprint(payload)
    atomic_json(payload_path, payload)
    with log_path.open("xb") as log:
        worker = subprocess.Popen([sys.executable, "-m", "saturncad.native_worker",
                                   str(payload_path), str(result_path)],
                                  stdout=log, stderr=subprocess.STDOUT)
        try:
            worker.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                worker.kill()  # Only our Python worker, never the CAD process.
                worker.wait(timeout=10)
            except (OSError, subprocess.TimeoutExpired) as cleanup:
                logging.warning("Could not confirm worker exit after timeout: %s", cleanup)
            raise
    if not result_path.is_file() or result_path.resolve() != result_path:
        raise RuntimeError("Native worker returned no structured result")
    response = json.loads(result_path.read_text(encoding="utf-8"))
    if (not isinstance(response, dict) or response.get("attempt_id") != payload["attempt_id"]
            or response.get("request_sha256") != payload["request_sha256"]):
        raise RuntimeError("Native worker response does not match this invocation")
    if not ((worker.returncode == 0 and response.get("ok") is True)
            or (worker.returncode == 1 and response.get("ok") is False)):
        raise RuntimeError("Native worker exited abnormally")
    if response.get("category") == "version_conflict" and response.get("type") != "VersionConflict":
        raise RuntimeError("Inconsistent native worker version refusal")
    return response


def execute(request, state=None, timeout=180, budget=None, runner=None, global_state=None):
    """One worker/job; hash-bound checkpoints; fail closed after unknown native state."""
    if not 1 <= timeout <= 1800 or (budget is not None and (not math.isfinite(budget) or budget < 1)):
        raise ValueError("Invalid native timeout or budget")
    if request.get("operation") not in ("publish", "readback"):
        raise ValueError("Unknown native operation")
    if {"attempt_id", "request_sha256"} & request.keys():
        raise ValueError("Reserved worker request fields")
    state = Path(state or default_state()).resolve()
    root = Path(global_state or default_state()).resolve()
    destination = Path(request["destination"]).resolve()
    source = Path(request["source"]).resolve()
    if state.is_relative_to(destination) or root.is_relative_to(destination):
        raise ValueError("Native state cannot be stored inside the new output directory")
    lock = root / "native.lock"
    circuit = root / "circuit.json"
    pending = root / "native-in-progress.json"
    counter = state / "usage.json"
    if source in (counter, lock, pending, circuit) or lock.is_symlink():
        raise ValueError("Native state conflicts with the original source or lock")
    root.mkdir(parents=True, exist_ok=True)
    state.mkdir(parents=True, exist_ok=True)
    with exclusive(lock):
        if circuit.exists() or pending.exists():
            raise RuntimeError("Native circuit is open; review CAD session and reset explicitly")
        request = {**request, "source": str(source), "destination": str(destination),
                   "source_sha256": digest(source), "protocol": 1,
                   "backend_sha256": backend_fingerprint()}
        if request.get("audited_sha256", request["source_sha256"]) != request["source_sha256"]:
            raise ValueError("Native input changed since preflight")
        if request.get("indexed_sampling") and (not request.get("verify_native") or
                request["operation"]!="publish" or not request.get("audited_sha256")):
            raise ValueError("Indexed sampling requires an audited native publication")
        key = _fingerprint(request)
        checkpoint = state / (key + ".json")
        payload = state / (key + ".request.json")
        response_path = state / (key + ".result.json")
        log = state / (key + ".log")
        evidence = (checkpoint, payload, response_path, log)
        if any(p == source or p.is_symlink() for p in evidence):
            raise ValueError("Unsafe native evidence path")
        if checkpoint.exists():
            prior = json.loads(checkpoint.read_text(encoding="utf-8"))
            if not isinstance(prior, dict) or _fingerprint(prior.get("request")) != key:
                raise RuntimeError("Checkpoint request changed; preserve the evidence")
            _verify_record(prior)
            if prior.get("status") == "succeeded":
                result = _reuse(prior, request, destination)
                return result, {"reused": True, "checkpoint": str(checkpoint)}
            if (prior.get("status") != "failed" or prior.get("reason") != "version_conflict"
                    or destination.exists()):
                raise RuntimeError("Prior native job did not complete; preserve evidence and use a new output directory")
        elif any(p.exists() for p in evidence):
            raise RuntimeError("Native worker evidence already exists without a checkpoint; preserve it for review")
        if destination.exists():
            raise FileExistsError("Native output must be a new directory")
        require_registered_year(request.get("year"))
        usage = json.loads(counter.read_text(encoding="utf-8")) if counter.exists() else {"native_jobs": 0, "seconds": 0}
        if (not isinstance(usage, dict) or type(usage.get("native_jobs")) is not int or usage["native_jobs"] < 0
                or type(usage.get("seconds")) not in (int, float) or not math.isfinite(usage["seconds"])
                or usage["seconds"] < 0):
            raise ValueError("Invalid native job accounting; preserve the evidence for review")
        if budget is not None and usage["native_jobs"] >= budget:
            raise RuntimeError("Native job budget exhausted")
        if checkpoint.exists():
            # Archive a version refusal only after all preflight checks pass.
            suffix = uuid.uuid4().hex
            for path in evidence:
                if path.exists():
                    path.rename(state / (suffix + "." + path.name))
        usage["native_jobs"] += 1
        atomic_json(counter, usage)
        atomic_json(checkpoint, _record(status="running", request=request))
        atomic_json(pending, {"reason": "in_progress_or_interrupted", "checkpoint": str(checkpoint)})
        started = time.perf_counter()
        reason = None
        response = {}
        try:
            if runner is None:
                response = _run_worker(request, payload, response_path, log, timeout)
                if response.get("ok") is not True:
                    reason = response.get("category", "worker_error")
                    raise RuntimeError("Native worker: " + str(response))
                result = response["result"]
            else:
                result = runner(request)
            if _fingerprint(request) != key or digest(source) != request["source_sha256"]:
                raise RuntimeError("Original source or request changed during execution")
            if backend_fingerprint() != request["backend_sha256"]:
                raise RuntimeError("Native backend changed during execution")
            hashes = _artifact_hashes(result, destination, request)
            if runner is None and response.get("hashes") != hashes:
                raise RuntimeError("Native artifacts changed after worker validation")
            atomic_json(checkpoint, _record(status="succeeded", request=request, result=result, hashes=hashes))
            pending.unlink()
            return result, {"reused": False, "checkpoint": str(checkpoint)}
        except Exception as exc:
            reason = reason or ("timeout" if isinstance(exc, subprocess.TimeoutExpired) else classify(exc))
            refused = reason == "version_conflict" and not destination.exists()
            try:
                atomic_json(checkpoint, _record(status="failed", request=request, reason=reason, error=str(exc)))
                if not refused:
                    atomic_json(circuit, {"reason": reason, "checkpoint": str(checkpoint)})
                pending.unlink()
            except Exception as diagnostic:
                # Keep the in-progress marker if durable failure reporting failed.
                logging.warning("Could not finalize native diagnostics: %s", diagnostic)
                refused = False
            if refused:
                raise VersionConflict(response.get("error", str(exc))) from exc
            raise RuntimeError(f"Native execution stopped ({reason}): {exc}") from exc
        finally:
            try:
                usage["seconds"] = round(usage["seconds"] + time.perf_counter() - started, 4)
                atomic_json(counter, usage)
            except Exception as accounting:
                # The job charge was persisted before dispatch. Never hide a CAD failure.
                logging.warning("Could not record elapsed native time: %s", accounting)


def reset_circuit(confirmed=False, global_state=None, *, expected_circuit_sha256=None):
    """A job-specific review must not release a later or still-running job."""
    if not confirmed:
        raise ValueError("Review the CAD session and retained work before resetting the circuit")
    root = Path(global_state or default_state())
    root.mkdir(parents=True, exist_ok=True)
    with exclusive(root / "native.lock"):
        markers = ("circuit.json", "native-in-progress.json")
        if expected_circuit_sha256 is not None:
            pending = root / "native-in-progress.json"
            reviewed = root / "circuit.json"
            if pending.exists() or pending.is_symlink():
                raise RuntimeError("New native work requires a separate review")
            if (reviewed.is_symlink() or not reviewed.is_file()
                    or digest(reviewed) != expected_circuit_sha256):
                raise RuntimeError("Reviewed circuit no longer matches the retained evidence")
            markers = ("circuit.json",)
        for marker in markers:
            path = root / marker
            if path.exists():
                path.rename(root / ("reviewed-" + uuid.uuid4().hex + ".json"))

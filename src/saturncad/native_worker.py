"""Private subprocess entry point; controlled inputs from the supervisor only."""
import json
import logging
from pathlib import Path
import sys
import traceback

from .backend import AutoCAD
from .records import digest
from .supervisor import _artifact_hashes, _fingerprint, atomic_json, backend_fingerprint, classify


def validate_output(result):
    """Reject mislabeled or structurally unreadable output before checkpointing."""
    import ezdxf
    readback=ezdxf.readfile(result["readback"])
    if "dwg" in result:
        with Path(result["dwg"]).open("rb") as stream:
            version=stream.read(6)
        if len(version)!=6 or not version.startswith(b"AC10") or not version[4:].isdigit():
            raise ValueError("Native output has an invalid DWG file header")
        if len(readback.modelspace())!=result["model_entities"]:
            raise ValueError("Native DXF readback entity count differs from reopened DWG")
    for key in ("pdf", "replot"):
        if not result.get(key):
            continue
        from .pdfquality import strict_reader
        try:
            if not len(strict_reader(Path(result[key]).read_bytes()).pages):
                raise ValueError("No pages")
        except ImportError:
            raise
        except Exception as exc:
            raise ValueError(f"Invalid native {key} PDF: {exc}") from exc


def main():
    logging.basicConfig(level=logging.INFO)
    request = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    output = Path(sys.argv[2])
    if output.exists() or output.is_symlink():
        raise FileExistsError("Refusing to replace a previous worker result")
    binding = {key: request.get(key) for key in ("attempt_id", "request_sha256")}
    try:
        expected = request.pop("request_sha256", None)
        if (not binding["attempt_id"] or expected != _fingerprint(request)
                or request.get("protocol") != 1):
            raise ValueError("Worker request binding changed before execution")
        if backend_fingerprint() != request["backend_sha256"]:
            raise ValueError("Native backend changed before execution")
        source = Path(request["source"])
        if digest(source) != request["source_sha256"]:
            raise ValueError("Source fingerprint changed before execution")
        adapter = AutoCAD(expected_year=request.get("year"),unit_mm=request.get("model_unit_mm",1.))
        destination = Path(request["destination"])
        if request["operation"] == "publish":
            result = adapter.publish(source, destination, request.get("sheet"),
                                     verify_native=request.get("verify_native", False),
                                     indexed_sampling=request.get("indexed_sampling", False),
                                     expected_seed_sha256=request["source_sha256"])
        elif request["operation"] == "readback":
            result = {"readback": str(adapter.readback(source, destination))}
        else:
            raise ValueError("Unknown native operation")
        hashes = _artifact_hashes(result, destination, request)
        validate_output(result)
        atomic_json(output, {**binding, "ok": True, "result": result, "hashes": hashes})
        return 0
    except Exception as exc:
        traceback.print_exc()
        atomic_json(output, {**binding, "ok": False, "category": classify(exc), "error": str(exc),
                            "type": type(exc).__name__})
        return 1


if __name__ == "__main__":
    sys.exit(main())

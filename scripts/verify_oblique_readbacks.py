
"""Audit Core Console artifacts from the isolated 2023 oblique-dimension probe."""
import argparse
import json
import math
from pathlib import Path

import ezdxf


SAMPLES = {
    "AF": {"kind": 0, "first": (0, 0, 0), "second": (20, 10, 0),
           "measurement": 20 * math.cos(math.radians(20)) + 10 * math.sin(math.radians(20)),
           "wanted": 65.0, "orthogonal": 110.0},
    "BC": {"kind": 1, "first": (30, 0, 0), "second": (50, 10, 0),
           "measurement": math.hypot(20, 10), "wanted": 70.0,
           "orthogonal": 90.0 + math.degrees(math.atan2(10, 20))},
}


def audit(path, expected_angles, regenerate):
    doc = ezdxf.readfile(path)
    rows = {}
    for key, sample in SAMPLES.items():
        dim = doc.entitydb[key]
        assert dim.dimtype == sample["kind"]
        witnesses = (tuple(dim.dxf.defpoint2), tuple(dim.dxf.defpoint3))
        assert witnesses == (sample["first"], sample["second"])
        measure = dim.get_measurement()
        assert math.isclose(measure, sample["measurement"], abs_tol=1e-9)
        # Identify extensions by their origins on the witness rays. An anonymous
        # DIMENSION block contains other lines for the dimension bar.
        angles = []
        for point in witnesses:
            directions = []
            for stroke in dim.get_geometry_block().query("LINE"):
                start, end = stroke.dxf.start, stroke.dxf.end
                vector = end - start
                if vector.magnitude < 1e-8:
                    continue
                offset = start - ezdxf.math.Vec3(point)
                if offset.magnitude <= 2 and offset.cross(vector.normalize()).magnitude <= 1e-8:
                    directions.append(math.degrees(vector.angle) % 180)
            assert len(directions) == 1, (path, key, directions)
            angles.append(directions[0])
        assert all(math.isclose(angle, sample[expected_angles], abs_tol=1e-7) for angle in angles)
        if regenerate:
            assert math.isclose(dim.override().get("dimtxt"), 1.031, abs_tol=1e-8)
        rows[key] = {"measurement": measure, "extension_angles_deg": angles, "witnesses": witnesses,
                     "ezdxf_group_52": dim.dxf.get("oblique_angle"), "height": dim.override().get("dimtxt")}
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    args = parser.parse_args()
    root = args.evidence
    result = {
        "host": "AutoCAD 2023 Core Console T.53.0.0",
        "initial_dxf_cache": audit(root/"native-oblique.dxf", "wanted", False),
        "dwg_after_reopen_and_recompute": audit(root/"dwg"/"recomputed.dxf", "wanted", True),
        "dxf_after_reopen_and_recompute": audit(root/"dxf"/"recomputed.dxf", "orthogonal", True),
        "common_group_52_after_recompute": audit(root/"common"/"recomputed.dxf", "orthogonal", True),
    }
    for key, sample in SAMPLES.items():
        row = result["common_group_52_after_recompute"][key]
        assert row["ezdxf_group_52"] is not None
        assert not math.isclose(row["extension_angles_deg"][0], sample["wanted"], abs_tol=1e-7)
    aligned = root/"aligned"/"recomputed.dxf"
    raw = (root/"aligned"/"core.log").read_bytes()
    assert not aligned.exists()
    # PowerShell's native redirection may preserve Core Console's UTF-16LE stream
    # or transcode it with embedded NULs. The ASCII status survives either way.
    assert b"ErrorStatus=53" in raw.replace(b"\x00", b"")
    result["aligned_subclass_probe"] = {"status": "open_failed", "core_error_status": 53}
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()

"""Validate the permanent WSDOT MTEXT provenance sample using independently exported readbacks."""
import argparse
from pathlib import Path
import json

import ezdxf

from saturncad import fidelity, records

CASES = {
    "f10.12-04_e": {
        "dwg": "54649bcf83fe9bb2ce1a079d6a31fdef0a6a6170b0bd2bf6adca18832256dbed",
        "model": 3256, "mtext": 37, "allowed_title_edit": "9258",
    },
    "b5.20-03_e": {
        "dwg": "bad4fe78404c1b46c1b704329d83d05a301500765e3a448435105217b9a247f5",
        "model": 508, "mtext": 19, "allowed_title_edit": None,
    },
}


def verify(stem, original_dwg, baseline_dxf, saved_reopened_dxf):
    case = CASES[stem]
    if records.digest(original_dwg) != case["dwg"]:
        raise ValueError("The original WSDOT drawing is a different revision")
    originals = [ezdxf.readfile(p) for p in (baseline_dxf, saved_reopened_dxf)]
    source, rebuilt = [{e.dxf.handle: e for e in doc.modelspace().query("MTEXT")} for doc in originals]
    counts = [len(doc.modelspace()) for doc in originals]
    assert counts == [case["model"]] * 2
    assert source.keys() == rebuilt.keys() and len(source) == case["mtext"]
    title_handle = case["allowed_title_edit"]
    for h, e in source.items():
        replacement = rebuilt[h]
        assert e.dxf.get("flow_direction") == replacement.dxf.get("flow_direction") == 1, h
        for attr in ("style", "width", "char_height", "attachment_point", "bg_fill",
                     "line_spacing_style", "line_spacing_factor"):
            assert e.dxf.get(attr) == replacement.dxf.get(attr), (h, attr)
        if h == title_handle:
            assert e.plain_text().strip() == "CEMENT CONCRETE CURBS"
            assert replacement.all_columns_raw_content() in {
                e.all_columns_raw_content(), e.all_columns_raw_content().replace(
                    "CEMENT CONCRETE CURBS", "Cement Concrete Curbs", 1)}
        else:
            assert e.all_columns_raw_content() == replacement.all_columns_raw_content(), h
    allowed = {title_handle: ["mtext.content"]} if title_handle else {}
    report = fidelity.compare(fidelity.snapshot(baseline_dxf), fidelity.snapshot(saved_reopened_dxf), allowed)
    return {"explicit_mtext_preserved": case["mtext"], "model_entity_counts": counts,
            "original_dwg_sha256": case["dwg"], "fidelity": report}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stem", choices=tuple(CASES))
    for item in ("original_dwg", "baseline_dxf", "saved_reopened_dxf"):
        parser.add_argument(item, type=Path)
    args = parser.parse_args()
    print(json.dumps(verify(args.stem, args.original_dwg, args.baseline_dxf, args.saved_reopened_dxf), indent=2))

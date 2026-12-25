"""Export the entire offline corpus to a fresh local directory. Never overwrite files."""
import argparse
import json
from pathlib import Path
import stat

import ezdxf
from saturncad import dxf, manifest

from . import SCENES, multiview


def empty_directory(path):
    directory = Path(path)
    if str(path).replace("\\", "/").startswith("//") or directory.drive.startswith("\\\\"):
        raise ValueError("输出目录须在本地")
    directory = directory.absolute()
    for parent in (*reversed(directory.parents), directory):
        try:
            info = parent.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError(f"不跟随链接或重解析点 {parent}")
    directory.mkdir(parents=True, exist_ok=True)
    if any(directory.iterdir()):
        raise FileExistsError(f"目录非空，拒绝写入 {directory}")
    return directory


def check(doc, job):
    """Only machine-checkable readback. Keep manual findings visible to the caller."""
    report = dxf.audit(doc, job)
    flags = ("entity_errors", "unexpected_ids", "untagged_model_entities", "layers_bad",
             "sheet_errors", "duplicates", "possible_text_overlaps", "audit_errors",
             "audit_fixes", "internal_notes")
    errors = {key: report[key] for key in flags if report[key]}
    if not all(report[k] for k in ("units_mm", "measurement_match", "units_match")):
        errors["units"] = report["model_units"]
    findings = report["drafting"]["findings"]
    for issue in findings:
        if issue["severity"] != "C":
            errors.setdefault("drafting", []).append(issue)
    if errors:
        raise ValueError(f"{job['drawing_id']} DXF 回读异常 {str(errors)[:900]}")
    return report


def export(path):
    out = empty_directory(path)
    reports = {}
    for factory in SCENES:
        job = factory()
        stem = job["drawing_id"]
        source = out / f"{stem}.json"
        drawing = out / f"{stem}.dxf"
        with source.open("x", encoding="utf-8", newline="\n") as f:
            json.dump(job, f, ensure_ascii=False, indent=2, allow_nan=False)
            f.write("\n")
        # Exercise the serialized source too, not just the in-memory recipe.
        loaded = manifest.load(source)
        dxf.save_new(dxf.build(loaded), drawing)
        reports[stem] = check(ezdxf.readfile(drawing), loaded)

    original = out / "M-01.dxf"
    detail = out / f"{multiview.LAYOUT}.dxf"
    dxf.save_new(multiview.add_layout(ezdxf.readfile(original)), detail)
    multi = ezdxf.readfile(detail)
    multiview.check_layout(multi)
    check(multi, manifest.load(original.with_suffix(".json")))
    return reports


def main():
    parser = argparse.ArgumentParser(description="全量导出原创工程图样与三视口配套 DXF，保留人工复核项。")
    parser.add_argument("--out", type=Path, required=True, help="空的本地目录，也可指定新目录")
    try:
        reports = export(parser.parse_args().out)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    pending = set()
    for code, report in reports.items():
        counts = report["entity_types"]
        print(f"{code}  模型实体 {sum(counts.values()):4d}  原生尺寸 {counts['DIMENSION']:2d}")
        pending.update(i["check"] for i in report["drafting"]["findings"])
    print(f"{len(reports)} 对 JSON / DXF 已回读，另有 M-01V.dxf 三视口配套图。")
    print("需人工复核", "、".join(sorted(pending)))


if __name__ == "__main__":
    main()

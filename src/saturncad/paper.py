"""Compare physical sheet dimensions and render the visible page at paper scale."""
from functools import lru_cache
import io
from math import ceil, dist, isfinite
from pathlib import Path
import shutil
import struct
import subprocess
from tempfile import TemporaryDirectory

from .pdfquality import finite_number, page_geometry
from .units import MM


MAX_PAGE_PIXELS = 64_000_000


def _mm(points):
    # 25.4/72 = 127/360. Multiply first to preserve common integer sheet sizes.
    value = points * 127 / 360
    if not isfinite(value):
        raise ValueError("Invalid physical paper length")
    return value


def _document(path, *, strict=False):
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise ValueError("PDF paper checks require the [intake] extra") from exc
    reader = PdfReader(path, strict=strict)
    if reader.is_encrypted:
        raise ValueError("Encrypted PDF requires an authorized decrypted local copy")
    return reader


def check_pdf(path, sheet, tolerance_mm=.5):
    """One manifest sheet requires exactly one page. Compare before rounding."""
    if not isinstance(sheet, dict) or not isinstance(sheet.get("sheet"), dict):
        raise ValueError("PDF QA requires a sheet in the manifest")
    spec = sheet["sheet"]
    expected = spec.get("size_mm")
    units = spec.get("paper_units", "mm")
    if (units not in ("mm", "in") or not isinstance(expected, (list, tuple)) or len(expected) != 2
            or any(not finite_number(x) or x <= 0 for x in expected)
            or not finite_number(tolerance_mm) or tolerance_mm < 0):
        raise ValueError("Expected positive sheet.size_mm, mm/in paper units and finite nonnegative tolerance")
    pages = []
    for number, page in enumerate(_document(path, strict=True).pages, 1):
        info = page_geometry(page)
        media, crop = info["media_box_pt"], info["crop_box_pt"]
        sizes = [[_mm(x) for x in info[key]]
                 for key in ("media_size_pt", "crop_size_pt", "page_size_pt")]
        edges = [_mm(b-a) for a, b in zip(media, crop)]
        delta = max(abs(a-b) for size in sizes for a, b in zip(size, expected))
        error = max(delta, *map(abs, edges))
        pages.append({"page": number, "size_mm": sizes[0], "crop_mm": sizes[1],
                      "visible_mm": sizes[2], "crop_edge_delta_mm": edges,
                      "size_paper_units": [x / MM[units] for x in sizes[0]],
                      "rotation": info["rotation"], "user_unit": info["user_unit"],
                      "max_error_mm": error, "within_tolerance": error <= tolerance_mm})
    return {"pages": pages, "expected_mm": expected, "paper_units": units,
            "tolerance_mm": tolerance_mm, "paper_and_crop_ok": len(pages) == 1 and pages[0]["within_tolerance"],
            "visual_review_needed": True}


def measure_line(evidence, index, job, model_length, tolerance_mm):
    """Measure a reviewer-selected visible line from extract(), before registration."""
    scale = job["sheet"]["scale_denominator"]
    units = job["units"]
    if (not isinstance(units, str) or units not in MM or not finite_number(scale)
            or scale <= 0 or not finite_number(model_length)
            or model_length <= 0 or not finite_number(tolerance_mm) or tolerance_mm < 0
            or type(index) is not int or not 0 <= index < len(evidence["paths"])
            or evidence["coordinate_unit"] != "pdf_point"):
        raise ValueError("Expected a PDF line index, positive scale and length, and a nonnegative mm tolerance")
    kind, points = evidence["paths"][index]
    if kind != "line" or len(points) != 2:
        raise ValueError("Select a straight visible path, not a Bézier chord")
    expected = model_length * MM[units] / scale
    actual = _mm(dist(*points))
    if not (isfinite(expected) and isfinite(actual) and expected > 0 and actual > 0):
        raise ValueError("Invalid paper measurement")
    return {"page": evidence["paint_profile"]["page"], "path_index": index, "endpoints_pt": points,
            "model_length": model_length, "model_units": units, "scale_denominator": scale,
            "expected_mm": expected, "visible_length_mm": actual, "tolerance_mm": tolerance_mm,
            "within_tolerance": abs(actual-expected) <= tolerance_mm,
            "unsupported": evidence["unsupported"], "clipping": evidence["paint_profile"]["clipping"],
            "review_required": True, "drawing_accepted": False}


@lru_cache(maxsize=4)
def _renderer_applies_unit(exe):
    """Probe once for non-default UserUnit. Some Poppler builds ignore it."""
    from pypdf import PdfWriter
    from pypdf.generic import NameObject, NumberObject

    writer = PdfWriter()
    page = writer.add_blank_page(72, 36)
    page[NameObject("/UserUnit")] = NumberObject(2)
    data = io.BytesIO()
    writer.write(data)
    probe = subprocess.run([exe, "-r", "72", "-singlefile", "-png", "-"], input=data.getvalue(),
                           capture_output=True, timeout=15, check=True)
    size = struct.unpack(">II", probe.stdout[16:24])
    if size not in ((72, 36), (144, 72)):
        raise ValueError("Cannot calibrate PDF UserUnit rendering")
    return size == (144, 72)


def _render(pdf, out, info, region, dpi, page, box):
    from .records import copy_new

    exe = shutil.which("pdftoppm")
    if not exe:
        raise ValueError("Preview requires local Poppler pdftoppm on PATH")
    if not finite_number(dpi) or not 48 <= dpi <= 350:
        raise ValueError("Preview DPI must be 48–350")
    if box not in ("crop", "media"):
        raise ValueError("Expected crop or media box")
    extent = info["page_size_pt" if box == "crop" else "media_size_pt"]
    # Bound the full coordinate range even for a small output tile.
    if max(extent) > 1_000_000 * 72 / dpi:
        raise ValueError("Excessively large PDF page")
    width, height = (ceil(x * dpi / 72) for x in extent)
    args = [exe, "-f", str(page), "-l", str(page), "-singlefile", "-png"]
    if box == "crop":
        args.append("-cropbox")
    if region is not None:
        if (not isinstance(region, (tuple, list)) or len(region) != 4
                or any(type(n) is not int for n in region)):
            raise ValueError("Expected a pixel crop (X, Y, width, height)")
        x, y, w, h = region
        if min(x, y) < 0 or min(w, h) < 1 or w*h > 24_000_000 or x >= width or y >= height:
            raise ValueError("Invalid or excessively large crop region")
        args.extend(["-x", str(x), "-y", str(y), "-W", str(min(w, width-x)), "-H", str(min(h, height-y))])
    elif width * height > MAX_PAGE_PIXELS:
        raise ValueError("Full page exceeds preview pixel limit. Use a region or lower DPI")
    unit = info["user_unit"]
    resolution = dpi if unit == 1 or _renderer_applies_unit(exe) else dpi * unit
    if not isfinite(resolution) or resolution <= 0:
        raise ValueError("Invalid physical render resolution")
    args.extend(["-r", str(resolution)])
    with TemporaryDirectory(dir=out.parent) as tmp:
        prefix = Path(tmp) / "render"
        subprocess.run([*args, str(pdf.resolve()), str(prefix.resolve())], check=True, timeout=45,
                       capture_output=True)
        copy_new(prefix.with_suffix(".png"), out)


def preview(pdf, out, region=None, dpi=120, page=1, *, box="media"):
    """Keep the full media preview by default. Use box='crop' for visible paper."""
    if pdf.suffix.lower() != ".pdf" or out.suffix.lower() != ".png":
        raise ValueError("Expected a PDF input and a new PNG output")
    if out.exists():
        raise FileExistsError(out)
    reader = _document(pdf)
    if type(page) is not int or not 1 <= page <= len(reader.pages):
        raise ValueError("Preview page must be a positive integer within the document")
    _render(pdf, out, page_geometry(reader.pages[page-1]), region, dpi, page, box)


def _paper_dimensions(info):
    """Oriented sheet size and crop insets, independent of the PDF origin."""
    a, b, c, d = info["media_box_pt"]
    x, y, u, v = info["crop_box_pt"]
    insets = (x-a, y-b, c-u, d-v)
    offset = (info["rotation"] % 360) // 90
    return (*info["media_size_pt"], *info["crop_size_pt"], *insets[offset:], *insets[:offset])


def compare_reprints(first, second, dpi=100):
    """Compare every physical page and both raster extents. Never approve a drawing."""
    from PIL import Image, ImageChops

    paths = Path(first), Path(second)
    readers = [_document(path) for path in paths]
    counts = [len(reader.pages) for reader in readers]
    rows = []
    report = {"page_counts": counts, "dpi": dpi, "pages": rows, "consistent": False,
              "review_required": True, "drawing_accepted": False}
    if not counts[0] or counts[0] != counts[1]:
        return report
    for index in range(counts[0]):
        pages = [page_geometry(reader.pages[index]) for reader in readers]
        dims = [_paper_dimensions(page) for page in pages]
        delta = max(abs(a-b) for a, b in zip(*dims))
        row = {"page": index+1, "max_box_delta_pt": delta, "media_pixels_equal": None,
               "crop_pixels_equal": None, "consistent": False}
        rows.append(row)
        if delta:
            continue
        # Keep the original full-sheet check even if the visible crop is smaller.
        for box in ("media", "crop"):
            if box == "crop" and all(p["crop_box_pt"] == p["media_box_pt"] for p in pages):
                row["crop_pixels_equal"] = row["media_pixels_equal"]
                continue
            with TemporaryDirectory(dir=paths[0].parent) as out:
                images = [Path(out)/name for name in ("first.png", "second.png")]
                for pdf, png, info in zip(paths, images, pages):
                    _render(pdf, png, info, None, dpi, index+1, box)
                with Image.open(images[0]) as a, Image.open(images[1]) as b:
                    row[f"{box}_pixels_equal"] = (a.size == b.size and a.mode == b.mode == "RGB"
                                                   and ImageChops.difference(a, b).getbbox() is None)
        row["consistent"] = row["media_pixels_equal"] and row["crop_pixels_equal"]
    report["consistent"] = all(row["consistent"] for row in rows)
    return report

"""Independent checks and a narrow repair for a known AutoCAD PDF catalog issue."""
import io
from math import isfinite
import re


def finite_number(obj):
    """PDF numeric subclasses are allowed. JSON booleans and oversized integers are not."""
    try:
        return isinstance(obj, (float, int)) and not isinstance(obj, bool) and isfinite(obj)
    except OverflowError:
        return False


def page_geometry(page):
    """Physical PDF points. Preserve declared boxes as well as the visible intersection."""
    def value(obj):
        obj = obj.get_object() if hasattr(obj, "get_object") else obj
        if not finite_number(obj):
            raise ValueError("PDF page coordinates must be finite numbers")
        return float(obj)

    unit = value(page.get("/UserUnit", 1))
    rotation = value(page.get("/Rotate", 0))
    if unit <= 0 or rotation % 90:
        raise ValueError("PDF requires positive UserUnit and rotation in multiples of 90 degrees")

    def box(name):
        raw = page[name]
        if not isinstance(raw, (list, tuple)) or len(raw) != 4:
            raise ValueError(f"Invalid PDF {name}")
        result = tuple(value(x) * unit for x in raw)
        x0, y0, x1, y1 = result
        if not (x1 > x0 and y1 > y0 and isfinite(x1 - x0) and isfinite(y1 - y0)):
            raise ValueError(f"Invalid PDF {name} extent")
        return result

    if "/MediaBox" not in page:
        raise ValueError("PDF page is missing MediaBox")
    media = box("/MediaBox")
    crop = box("/CropBox") if "/CropBox" in page else media
    visible = (max(media[0], crop[0]), max(media[1], crop[1]),
               min(media[2], crop[2]), min(media[3], crop[3]))
    if visible[0] >= visible[2] or visible[1] >= visible[3]:
        raise ValueError("PDF CropBox does not intersect MediaBox")

    def size(bounds):
        wh = bounds[2] - bounds[0], bounds[3] - bounds[1]
        return wh[::-1] if rotation % 180 else wh

    return {"media_box_pt": media, "crop_box_pt": crop, "visible_box_pt": visible,
            "media_size_pt": size(media), "crop_size_pt": size(crop), "page_size_pt": size(visible),
            "rotation": int(rotation), "user_unit": unit}


def strict_reader(content):
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(content), strict=True)
    if reader.is_encrypted:
        raise ValueError("Encrypted PDFs require a separate review")
    _ = reader.root_object, reader.metadata
    if len(reader.pages) == 0:
        raise ValueError("PDF has no pages")
    for page in reader.pages:
        page_geometry(page)
        streams = page.get_contents()
        if streams is not None:
            _ = streams.operations
    return reader


def repair_plot(source, output):
    """Keep the first PageMode and preserve all byte offsets. Write only on repair."""
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    original = source.read_bytes()
    try:
        strict_reader(original)
    except PdfReadError as exc:
        if not re.search(r"Multiple definitions.* /PageMode(?:\s|$)", str(exc)):
            raise ValueError(f"Unsupported PDF structure error: {exc}") from exc
    else:
        return {"state": "unchanged"}
    if re.search(rb"/(?:Sig|ByteRange)\b", original):
        raise ValueError("Signed or signature-bearing PDFs cannot be repaired")

    reader = PdfReader(io.BytesIO(original))
    if reader.is_encrypted:
        raise ValueError("Encrypted PDFs cannot be repaired")
    root = reader.trailer.raw_get("/Root")
    offset = reader.xref.get(root.generation, {}).get(root.idnum)
    if offset is None:
        raise ValueError("PDF catalog must be a plain indirect object")
    header = re.match(rb"\d+\s+\d+\s+obj\s*", original[offset:offset+128])
    if not header:
        raise ValueError("Unexpected PDF catalog offset")
    start = offset + header.end()
    end = original.find(b"endobj", start, start+65536)
    if end < 0:
        raise ValueError("PDF catalog boundary is unavailable")
    modes = _catalog_modes(original[start:end])
    if len(modes) != 2:
        raise ValueError("Expected exactly two top-level PageMode entries")
    first, second = modes
    a, b, removed = second
    normalized = original[:start+a] + b" "*(b-a) + original[start+b:]
    strict_reader(normalized)
    with output.open("xb") as f:
        f.write(normalized)
    return {"state": "repaired", "kept": first[2], "removed": removed}


def _catalog_modes(data):
    # Accept the plain, name-based catalogs produced by the tested driver.
    # Parenthesized strings and comments are outside this restricted lexer.
    if not data.startswith(b"<<") or b"(" in data or b"%" in data:
        raise ValueError("Unsupported PDF catalog syntax")
    tokens = list(re.finditer(rb"<<|>>|<[^<>]*>|/[^\s<>\[\]/]+|[^\s<>\[\]/]+|[\[\]]", data))
    depth = arrays = 0
    modes = []
    allowed = {b"/UseNone", b"/UseOutlines", b"/UseThumbs", b"/FullScreen", b"/UseOC", b"/UseAttachments"}
    for i, token in enumerate(tokens):
        key = token.group()
        if key == b"<<":
            depth += 1
        elif key == b">>":
            depth -= 1
        elif key == b"[":
            arrays += 1
        elif key == b"]":
            arrays -= 1
        elif depth == 1 and arrays == 0 and key == b"/PageMode":
            value = tokens[i+1]
            if value.group() not in allowed:
                raise ValueError("Unsupported PageMode value")
            modes.append((token.start(), value.end(), value.group().decode("ascii")))
        if min(depth, arrays) < 0:
            raise ValueError("Malformed PDF catalog nesting")
    if depth or arrays:
        raise ValueError("Unclosed PDF catalog")
    return modes

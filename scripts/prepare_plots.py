"""Run at the project root. No arguments rebuild the six reviewed CAD plots.

--check replays the original-to-copy comparison without writing.
--verify-public DIR checks the six released copies independently. No originals,
audit sidecar or Poppler are used in that mode. DIR must be under the project.
Private parsing helpers expect input which has passed the pinned-byte check.
"""
from __future__ import annotations

import hashlib
from io import BytesIO
import json
import math
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory

from fontTools.ttLib import TTFont
import pypdf
from pypdf.generic import DecodedStreamObject, IndirectObject, NameObject, StreamObject


# Sheet -> source folder token, original PDF digest, digest of the reviewed
# Unicode Tj runs (joined with LF in painting order). Never learn pins at runtime.
SHEETS = {
    "A-01": ("office", "c8427c8cb931471bfb38f930f142ef5da0d99a90dccbac6ae4bb85fc86f18294",
             "63e40747047a1653b4ca818f2ef391e6c2a92926a5e3fe55531b9af64c630174"),
    "I-01": ("inch", "a545453224ad5073b19d5e6d50319be99ce1eda2345b56f384891688c70170f7",
             "4b34d7f83a55d3fe8b98fa598d2b27ccd8629623672e5178c458832ba79dd682"),
    "M-01": ("M-01", "b40c824f6455eed2bc3b11041bd54819e56915398deed17d3f247ba2ad1edf33",
             "27731f044f64538023a905c12902ce85f3143e03db1fb7191086af2489b9ecd2"),
    "M-03": ("M-03", "bf427889e8cdaad366f3f23eff671ba54fa24ec850ac7e38d14affb1e1eb718d",
             "96faadddd46829691b64785dc7018874fe5d638601e1677c0fb4b8c8ccfd789d"),
    "C-01": ("C-01", "6fb557aac51622fb5d3b560e768d3073a2f0bd728aed02b2c8cff3384a84cbb5",
             "562e4e0dc43e4b364c116ef743420fd75db0be3934773cc3d2065e46396d9e20"),
    "S-01": ("S-01", "2530d5292951b7e9a34a657c04147e0be8685ad84d01856b8a0c4592079cbb3c",
             "9779da4bcc49432032ad601347f5ea0a70de91dc38904fb4172a45cfd0b61bcb"),
}
# Independently pinned bytes of the reviewed deliverables. Never replace these
# from a supplied manifest, a regenerated file, or a private verification run.
PUBLIC_SHA256 = {
    "A-01": "d8c0e9d48334016ce5562d3d5a18f87cec5a7926198bfe3a62f5672ad3fb8031",
    "I-01": "a8c5a78d1fb63d88af3c81115bec81cc153b1a0488867c887f1d87c8d4c6e689",
    "M-01": "901f402fc7d6287e57c882ea593963d376c3b46ed9ccb2bf5da5e35336002b52",
    "M-03": "44fab8c1f7c1248b1d2eef41095c94f9c4692666e4c54578c5e8b693834b79c3",
    "C-01": "bfa2285893ef9d4268521b31229575cb62ae766c0d49c6329c90282fd34b4470",
    "S-01": "bdb87296423ffb228abbd5224e9e74fc775339321b443a2dd1ed0b328f428b67",
}
BASE = Path(".local/evidence/public-plots")
SAMPLES = BASE / "samples"
AUDIT = BASE / "checks.json"
RGB_DPI = 216
ZOOM_DPI = 288
MAX_BYTES = 256 * 1024
LAYER_NAMES = frozenset("""MARK KEY MUTE INK GUIDE EDGE GLASS FINE NOTE 0 DIM CUT AXIS SHADE
                           NOTES PROFILE DETAIL MEASURE _OMNICAD_FRAME""".split())
AUTO_TITLE = "OMNICAD_SHEET"
CREATOR = "AutoCAD 2023 - 简体中文 (Simplified Chinese) 2023 (24.2s (LMS Tech))"
PRODUCER = "pdfplot16.hdi 16.02.053.00000"
OPS = set(b"BDC BT CS EMC ET J M Q RG S Tc Tf Tj Tm Tr Tz W b c cm gs h j l m n q rg w".split())


class Refused(ValueError):
    """Only fixed diagnostic codes reach the CLI. Do not echo input data."""


def _require(ok, code):
    if not ok:
        raise Refused(code)


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _keys(obj, fields):
    _require(isinstance(obj, dict) and set(obj) == set(fields.split()), "unexpected_fields")


def _canonical(obj):
    """Object-number-independent page payload. Called only on acyclic subtrees."""
    if isinstance(obj, IndirectObject):
        return _canonical(obj.get_object())
    if isinstance(obj, dict):
        fields = {str(k): _canonical(v) for k, v in obj.items()}
        if isinstance(obj, StreamObject):
            fields["decoded_sha256"] = _sha(obj.get_data())
        return fields
    if isinstance(obj, list):
        return [_canonical(v) for v in obj]
    # pypdf writes the real 1.0 as integer 1 (e.g. opaque /ca and /CA).
    # Normalize integral values only. No rounding of dimensions or scales.
    if isinstance(obj, float) and obj.is_integer():
        return int(obj)
    return obj


def _fingerprint(obj):
    data = json.dumps(_canonical(obj), sort_keys=True, ensure_ascii=False, allow_nan=False)
    return _sha(data.encode())


def _graph(reader, sheet, original):
    """No detached xref entries, alternative document trees, actions or file specs."""
    _keys(reader.trailer, "/Size /Root /Info")
    size = int(reader.trailer["/Size"])
    _require(1 < size < 64 and not reader.xref_objStm and
             all(not v for k, v in reader.xref.items() if k), "unexpected_xref")
    ids = set(range(1, size))
    _require(set(reader.xref[0]) == ids, "xref_gap")
    # Check decoded scalar strings, including UTF-16 values not visible in
    # raw byte searches. Stream contents are checked separately.
    strings = LAYER_NAMES | {" ", "PDFAUTOCAD", "Indentity0",
                             "Arial" if sheet == "I-01" else "DengXian"}
    if original:
        strings |= {AUTO_TITLE, "[1] " + AUTO_TITLE, "图纸和视图", CREATOR, PRODUCER}
    else:
        strings |= {sheet}
    banned = set(("/AA /OpenAction /JS /JavaScript /Launch /URI /GoToR /SubmitForm /Annots "
                  "/AcroForm /XFA /EmbeddedFiles /Names /AF /EF /Filespec /FileAttachment "
                  "/RichMedia /Sound /Movie /Metadata /PieceInfo /ActualText /Alt /ArtBox "
                  "/CropBox /Rotate /UserUnit /SMask /XObject /Pattern /Shading /OCMD").split())
    seen = set()
    pending = [reader.trailer]
    while pending:
        obj = pending.pop()
        if isinstance(obj, IndirectObject):
            _require(obj.generation == 0 and obj.idnum in ids, "foreign_reference")
            if obj.idnum not in seen:
                seen.add(obj.idnum)
                pending.append(obj.get_object())
        elif isinstance(obj, dict):
            _require(not banned.intersection(obj) and "/S" not in obj and
                     ("/A" not in obj or obj.get("/Type") == "/Measure") and
                     obj.get("/Type") not in ("/Action", "/Filespec", "/EmbeddedFile", "/Annot"),
                     "active_or_unexpected_object")
            pending.extend(obj.values())
        elif isinstance(obj, list):
            pending.extend(obj)
        elif isinstance(obj, bytes):
            raise Refused("opaque_string")
        elif isinstance(obj, str) and not isinstance(obj, NameObject):
            _require(obj in strings or (original and re.fullmatch(r"D:\d{14}", obj)),
                     "unreviewed_string")
    _require(seen == ids, "unreachable_object")


def _document(reader, sheet, original):
    _graph(reader, sheet, original)
    root, info = reader.root_object, reader.trailer["/Info"]
    common = "/Type /Pages /OCProperties /PageMode /PageLayout"
    _keys(root, common + (" /PageLabels /Outlines" if original else ""))
    _keys(root["/Pages"], "/Type /Kids /Count")
    _require(root["/Type"] == "/Catalog" and root["/PageMode"] == "/UseOC" and
             root["/PageLayout"] == "/SinglePage" and len(reader.pages) == 1, "unexpected_catalog")
    page = reader.pages[0]
    _keys(page, "/Type /Parent /MediaBox /Contents /VP /Resources")
    dims = (1224, 792) if sheet == "I-01" else (1191, 842)
    _require(list(page.mediabox) == [0, 0, *dims] and page.rotation == 0, "unexpected_media")
    if original:
        _keys(info, "/Creator /Producer /Title /CreationDate /ModDate")
        _require(info["/Title"] == AUTO_TITLE and
                 info["/Creator"] == CREATOR and info["/Producer"] == PRODUCER and
                 all(re.fullmatch(r"D:\d{14}", info[k]) for k in ("/CreationDate", "/ModDate")),
                 "unknown_source_info")
        outlines = root["/Outlines"]
        first, child = outlines["/First"], outlines["/First"]["/First"]
        _keys(outlines, "/Type /Count /First /Last")
        _keys(first, "/Title /Parent /Count /First /Last")
        _keys(child, "/Title /Parent /Dest")
        _require(first["/Title"] == "图纸和视图" and child["/Title"] == AUTO_TITLE and
                 child["/Dest"] == [page.indirect_reference, "/Fit"] and
                 root["/PageLabels"] == {"/Nums": [0, {"/P": "[1] " + AUTO_TITLE}]},
                 "unreviewed_bookmark_or_label")
    else:
        _require(info == {"/Title": sheet}, "residual_info")
    _require(len(page["/VP"]) == 2, "viewport_count")
    for vp in page["/VP"]:
        _keys(vp, "/Measure /Type /BBox")
        m = vp["/Measure"]
        _keys(m, "/Subtype /A /D /X /R /Type")
        _require(vp["/Type"] == "/Viewport" and m["/Type"] == "/Measure" and
                 m["/Subtype"] == "/RL" and m["/R"] == " ", "viewport_type")
        for k in ("/A", "/D", "/X"):
            _require(len(m[k]) == 1, "measure_array")
            _keys(m[k][0], "/C /U")
            _require(m[k][0]["/U"] == " " and m[k][0]["/C"] > 0, "measure_units")
    return page, dims


def _layers(reader, resources):
    _keys(resources, "/ProcSet /ExtGState /Font /Properties")
    _keys(resources["/ExtGState"], "/GT255")
    _require(resources["/ExtGState"]["/GT255"] ==
             {"/Type": "/ExtGState", "/ca": 1, "/BM": "/Normal", "/CA": 1} and
             resources["/ProcSet"] == ["/PDF", "/Text"], "transparency_or_resources")
    oc = reader.root_object["/OCProperties"]
    _keys(oc, "/OCGs /D")
    _keys(oc["/D"], "/Order /OFF")
    _require(not oc["/D"]["/OFF"], "hidden_layers")
    groups = {}
    for ref in oc["/OCGs"]:
        layer = ref.get_object()
        _keys(layer, "/Type /Name")
        _require(layer["/Type"] == "/OCG" and layer["/Name"] in LAYER_NAMES, "unknown_layer")
        groups[ref.idnum] = str(layer["/Name"])
    props = resources["/Properties"]
    order = [o.idnum for o in oc["/D"]["/Order"]]
    _require(len(set(groups.values())) == len(oc["/OCGs"]) == len(groups) and
             sorted(groups) == sorted(order) == sorted(v.idnum for v in props.values())
             and all(re.fullmatch(r"/oc[0-9]+", key) for key in props), "layer_mapping")
    return {str(k): groups[v.idnum] for k, v in props.items()}, [groups[i] for i in order]


def _font(resources, sheet):
    _keys(resources["/Font"], "/F1")
    font = resources["/Font"]["/F1"]
    _keys(font, "/Type /Subtype /BaseFont /Encoding /ToUnicode /DescendantFonts")
    name = "/ArialMT" if sheet == "I-01" else "/DengXian"
    _require(font["/BaseFont"] == name and font["/Subtype"] == "/Type0" and
             font["/Encoding"] == "/Identity-H" and len(font["/DescendantFonts"]) == 1,
             "unexpected_font")
    child = font["/DescendantFonts"][0].get_object()
    _keys(child, "/Type /Subtype /BaseFont /FontDescriptor /CIDSystemInfo /W")
    _require(child["/Subtype"] == "/CIDFontType2" and child["/BaseFont"] == name and
             child["/CIDSystemInfo"] == {"/Registry": "PDFAUTOCAD", "/Ordering": "Indentity0",
                                         "/Supplement": 0},
             "unexpected_cid_font")
    descriptor = child["/FontDescriptor"]
    _keys(descriptor, "/Type /FontName /FontFamily /FontWeight /FontBBox /Ascent /Descent "
          "/CapHeight /Flags /ItalicAngle /StemV /FontFile2" + (" /Leading" if sheet == "I-01" else ""))
    program = descriptor["/FontFile2"]
    data = program.get_data()
    _require(0 < len(data) == program["/Length1"] < 1_000_000, "invalid_embedding")
    table = font["/ToUnicode"].get_data()
    pairs = re.findall(rb"^<([\da-f]{4})>\s*<([\da-f]{4})>", table, re.M | re.I)
    _require(pairs[0] == (b"0000", b"FFFF") and table.count(b"beginbfchar") == 1, "cmap_format")
    cmap = {int(k, 16): chr(int(v, 16)) for k, v in pairs[1:]}
    w = child["/W"]
    widths = {int(i): float(a[0]) for i, a in zip(w[::2], w[1::2]) if len(a) == 1}
    _require(len(w) == 2*len(cmap) == 2*(len(pairs)-1) and set(cmap) == set(widths),
             "cid_widths")
    boxes = {}
    with TTFont(BytesIO(data), lazy=True) as tt:
        order, upem = tt.getGlyphOrder(), tt["head"].unitsPerEm
        _require("glyf" in tt and 0 < upem and all(0 < k < len(order) for k in cmap), "missing_glyph")
        for gid, char in cmap.items():
            glyph = tt["glyf"][order[gid]]
            _require(bool(glyph.numberOfContours) == (char != " "), "empty_glyph")
            if char != " ":
                boxes[gid] = tuple(t/upem for t in (glyph.xMin, glyph.yMin, glyph.xMax, glyph.yMax))
        names = [(n.nameID, n.toUnicode()) for n in tt["name"].names]
        _require({0, 13} <= {k for k, value in names if value.strip()}, "missing_font_notices")
        forbidden = re.compile(r"\b[a-z]:[\\/]|\\\\|file:|@|/users/|/home/|\.dwg|\.dxf|\.pdf|OMNICAD_SHEET", re.I)
        _require(not any(forbidden.search(v) or (k != 13 and re.search(r"https?://", v, re.I))
                         for k, v in names), "unexpected_font_info")
        details = dict(name=name[1:], embedded_bytes=len(data), embedded_sha256=_sha(data),
                       cmap_sha256=_sha(table), mapped_glyphs=len(cmap), fsType=int(tt["OS/2"].fsType),
                       copyright_and_license_records=True, name_records=len(names),
                       license_url_records=sum(bool(re.search(r"https?://", v, re.I))
                                               for k, v in names if k == 13))
    return details, cmap, widths, boxes


def _inside(clip, points):
    x0, y0, x1, y1 = clip
    return all(x0 <= x <= x1 and y0 <= y <= y1 for x, y in points)


def _operators(page, dims, layers, font, sheet):
    """Recognize only the observed straight CAD plot dialect, not general PDF."""
    _, cmap, widths, boxes = font
    stream = page.get_contents()
    raw = stream.get_data()
    _require(len(raw) < 100_000 and b"%" not in raw, "unexpected_stream")
    ops = stream.operations
    _require(ops[0] == ([.12, 0, 0, .12, 0, 0], b"cm") and len(ops) < 7000, "page_transform")
    scale = .12
    clip = (0, 0, dims[0]/scale, dims[1]/scale)
    stack, points, runs, windows = [], [], [], []
    painted, used = set(), set()
    matrix = layer = size = None
    text = clipping = False
    for args, op in ops[1:]:
        _require(op in OPS and op != b"cm", "operator_not_allowed")
        if op == b"q":
            stack.append((clip, size))
        elif op == b"Q":
            _require(stack, "unbalanced_restore")
            clip, size = stack.pop()
        elif op == b"BDC":
            _require(layer is None and args[0] == "/OC" and args[1] in layers, "marked_content")
            layer = args[1]
        elif op == b"EMC":
            _require(layer is not None, "unbalanced_layer")
            layer = None
        elif op == b"gs":
            _require(args == ["/GT255"], "graphics_state")
        elif op in (b"rg", b"RG"):
            _require(args == [0, 0, 0], "unexpected_color")
        elif op == b"CS":
            _require(args == ["/DeviceGray"], "unexpected_colorspace")
        elif op in (b"m", b"l", b"c"):
            points.extend(zip(args[::2], args[1::2]))
        elif op == b"W":
            _require(len(points) == 5 and points[0] == points[-1] and _inside(clip, points),
                     "unexpected_clip")
            (x, y), (u, v) = points[0], points[2]
            _require(points == [(x, y), (u, y), (u, v), (x, v), (x, y)] and x < u and y < v,
                     "nonrectangular_clip")
            clipping = True
            clip = (x, y, u, v)
        elif op in (b"S", b"b", b"n"):
            _require(points and _inside(clip, points) and clipping == (op == b"n"),
                     "hidden_or_clipped_path")
            points.clear()
            clipping = False
        elif op == b"BT":
            _require(not text, "nested_text")
            text = True
        elif op == b"ET":
            _require(text, "unbalanced_text")
            text = False
        elif op == b"Tf":
            _require(args[0] == "/F1" and 70 < args[1] < 210, "unexpected_text_size")
            size = float(args[1])
        elif op in (b"Tr", b"Tc", b"Tz"):
            _require(args == ([100] if op == b"Tz" else [0]), "hidden_or_scaled_text")
        elif op == b"Tm":
            _require(tuple(args[:4]) in ((1, 0, 0, 1), (0, 1, -1, 0)), "text_transform")
            matrix = args
        elif op == b"Tj":
            _require(text and matrix and size and len(args) == 1, "text_state")
            a, b, c, d, x, y = matrix
            binary = args[0].original_bytes
            _require(binary and len(binary) % 2 == 0, "invalid_cid")
            gids = [int.from_bytes(binary[i:i+2], "big") for i in range(0, len(binary), 2)]
            _require(all(i in cmap for i in gids), "unmapped_cid")
            used.update(gids)
            runs.append("".join(cmap[i] for i in gids))
            for gid in gids:
                if gid in boxes:
                    x0, y0, x1, y1 = boxes[gid]
                    corners = [(x+size*(a*u+c*v), y+size*(b*u+d*v)) for u in (x0, x1) for v in (y0, y1)]
                    _require(_inside(clip, corners), "clipped_glyph")
                    xs, ys = zip(*corners)
                    windows.append((cmap[gid], scale*min(xs), dims[1]-scale*max(ys),
                                    scale*max(xs), dims[1]-scale*min(ys)))
                step = size*widths[gid]/1000
                x, y = x+step*a, y+step*b
            matrix = None
        if op in (b"S", b"b", b"Tj"):
            _require(layer in layers, "unassigned_paint")
            painted.add(str(layer))
    _require(not (stack or points or layer or text or clipping or matrix) and
             painted == set(layers) and used == set(cmap), "incomplete_paint")
    digest = _sha("\n".join(runs).encode())
    _require(digest == SHEETS[sheet][2] and runs[0].startswith(sheet), "unreviewed_text")
    extracted = page.extract_text()
    _require("".join(extracted.split()) == "".join("".join(runs).split()), "text_extraction")
    details = dict(runs=len(runs), glyphs=len(windows), unicode_runs_sha256=digest,
                   extracted_sha256=_sha(extracted.encode()), operators=len(ops))
    return details, windows


def _inspect(data, sheet, *, original):
    _require(data.startswith(b"%PDF-1.7") and data.rstrip().endswith(b"%%EOF") and
             data.count(b"%%EOF") == data.count(b"startxref") == 1, "revision_or_tail")
    reader = pypdf.PdfReader(BytesIO(data), strict=True)
    _require(not reader.is_encrypted, "encrypted")
    page, dims = _document(reader, sheet, original)
    res = page["/Resources"]
    properties, order = _layers(reader, res)
    font = _font(res, sheet)
    text, windows = _operators(page, dims, properties, font, sheet)
    payload = [page[k] for k in ("/Contents", "/Resources", "/VP", "/MediaBox")]
    metrics = dict(points=list(dims), effective_crop=list(page.mediabox), rotation=page.rotation,
                   user_unit=page.user_unit, layer_order=order, layer_mapping=properties,
                   font=font[0], text=text, payload_sha256=_fingerprint(payload),
                   content_sha256=[_sha(o.get_object().get_data()) for o in page["/Contents"]],
                   viewport_sha256=_fingerprint(page["/VP"]))
    return reader, metrics, windows


def _rewrite(reader, sheet, *, omit_text=False):
    # Copy only the drawing and its layer controls. Never clone the catalog or
    # update in place. A fresh writer drops labels, bookmarks, dates and old xrefs.
    writer = pypdf.PdfWriter()
    writer.pdf_header = "%PDF-1.7"
    writer.metadata = {"/Title": sheet}
    page = writer.add_page(reader.pages[0])
    for key in ("/OCProperties", "/PageMode", "/PageLayout"):
        writer.root_object[NameObject(key)] = reader.root_object[key].clone(writer)
    if omit_text:
        # In-memory visibility control only. Each Tj starts at an explicit Tm.
        raw = page.get_contents().get_data()
        reduced, count = re.subn(rb"<[a-fA-F0-9\s]+>\s*Tj\b", b"", raw)
        _require(count == raw.count(b"Tj") and count > 0, "visibility_control")
        stream = DecodedStreamObject()
        stream.set_data(reduced)
        page.replace_contents(stream)
    buf = BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _raster(data, dims, *, gray=False):
    """Return exactly the complete PPM/PGM pixel plane, excluding its header."""
    dpi = ZOOM_DPI if gray else RGB_DPI
    tool = shutil.which("pdftoppm")
    _require(tool is not None, "pdftoppm_missing")
    command = [tool, "-singlefile", "-r", str(dpi)] + (["-gray"] if gray else []) + ["-"]
    result = subprocess.run(command, input=data, capture_output=True, timeout=25,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    _require(result.returncode == 0 and not result.stderr, "rasterizer_diagnostic")
    width, height = (n*dpi//72 for n in dims)
    magic, channels = ("P5", 1) if gray else ("P6", 3)
    header = f"{magic}\n{width} {height}\n255\n".encode("ascii")
    _require(result.stdout.startswith(header) and
             len(result.stdout) == len(header)+width*height*channels, "raster_dimensions")
    return memoryview(result.stdout)[len(header):]


def _full_page(data, dims):
    pixels = _raster(data, dims)
    return dict(dpi=RGB_DPI, rgb_pixels=[n*RGB_DPI//72 for n in dims], sha256=_sha(pixels))


def _visibility(data, reader, sheet, dims, windows):
    """Require actual darkening in each projected non-space glyph window."""
    factor = ZOOM_DPI//72
    width = dims[0]*factor
    actual = _raster(data, dims, gray=True)
    without = _raster(_rewrite(reader, sheet, omit_text=True), dims, gray=True)
    changed = []
    counts = {"han": 0, "latin": 0, "other": 0}
    active = []
    for char, left, top, right, bottom in sorted(windows, key=lambda v: v[1]):
        # Reject ambiguous attribution. Count whole pixels inside the predicted
        # glyph window and verify that no other window shares its interior.
        active = [item for item in active if item[0] > left]
        _require(all(t >= bottom or b <= top for _, t, b in active), "overlapping_glyph_windows")
        active.append((right, top, bottom))
        x0, x1 = math.ceil(left*factor), math.floor(right*factor)
        y0, y1 = math.ceil(top*factor), math.floor(bottom*factor)
        hits = sum(without[i]-actual[i] >= 32 for y in range(y0, y1)
                   for i in range(y*width+x0, y*width+x1))
        _require(hits > 0, "no_visible_glyph_difference")
        changed.append(hits)
        group = "han" if "\u4e00" <= char <= "\u9fff" else (
            "latin" if char.isascii() and char.isalpha() else "other")
        counts[group] += 1
    _require(counts["latin"] and (sheet == "I-01" or counts["han"]), "expected_script_missing")
    return dict(dpi=ZOOM_DPI, grayscale_sha256=_sha(actual), without_text_sha256=_sha(without),
                windows=counts, minimum_pixels_changed=min(changed), threshold=32)


def _trusted(sheet, data):
    _require(isinstance(sheet, str) and sheet in SHEETS, "unknown_sheet")
    _require(isinstance(data, bytes) and 0 < len(data) <= MAX_BYTES and
             _sha(data) == SHEETS[sheet][1], "untrusted_source")


def prepare_plot(sheet, data):
    """Return (clean bytes, evidence). Never open paths supplied by a PDF."""
    _trusted(sheet, data)
    source, before, windows = _inspect(data, sheet, original=True)
    clean = _rewrite(source, sheet)
    output, after, new_windows = _inspect(clean, sheet, original=False)
    _require(before == after and windows == new_windows, "changed_page_structure")
    dims = before["points"]
    raw_pixels = _full_page(data, dims)
    clean_pixels = _full_page(clean, dims)
    _require(raw_pixels == clean_pixels, "changed_page_pixels")
    zoom = _visibility(clean, output, sheet, dims, windows)
    zoom["source_grayscale_sha256"] = _sha(_raster(data, dims, gray=True))
    _require(zoom["source_grayscale_sha256"] == zoom["grayscale_sha256"], "changed_zoom_pixels")
    report = dict(id=sheet, source_sha256=_sha(data), copy_sha256=_sha(clean),
                  source_bytes=len(data), copy_bytes=len(clean),
                  source_payload_sha256=before["payload_sha256"],
                  copy_payload_sha256=after["payload_sha256"],
                  source_rgb=raw_pixels, copy_rgb=clean_pixels, zoom=zoom, shared=after,
                  source_objects=source.trailer["/Size"]-1, copy_objects=output.trailer["/Size"]-1)
    return clean, report


def _plain(path, *, directory=False, optional=False):
    """Refuse links, junctions and non-regular nodes before opening a fixed path."""
    _require(path.parts and not path.anchor and ".." not in path.parts and
             all(":" not in p and "\\" not in p and "\0" not in p for p in path.parts),
             "unsafe_location")
    node = Path()
    for part in path.parts:
        node /= part
        try:
            info = node.lstat()
        except FileNotFoundError:
            if optional:
                return False
            raise Refused("file_missing") from None
        folder = directory or node != path
        _require(not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                 and (stat.S_ISDIR(info.st_mode) if folder else
                      stat.S_ISREG(info.st_mode) and info.st_nlink == 1), "unsafe_file_type")
    return True


def _read(path):
    _plain(path)
    with path.open("rb") as stream:
        data = stream.read(MAX_BYTES+1)
    _require(len(data) <= MAX_BYTES, "oversize_file")
    return data


def _inputs(*, allow_absent=False):
    """Only tests may opt into recognizing a completely absent private corpus."""
    paths = {sheet: BASE.parent / f"com-{token}-01" / "out" / "sheet.pdf"
             for sheet, (token, _, _) in SHEETS.items()}
    present = [sheet for sheet, path in paths.items() if _plain(path, optional=True)]
    if not present and allow_absent:
        return {}
    _require(present, "missing_sources")
    _require(len(present) == len(paths), "incomplete_sources")
    inputs = {sheet: _read(path) for sheet, path in paths.items()}
    for sheet, data in inputs.items():
        _trusted(sheet, data)
    return inputs


def _sample_set(directory, expected):
    _plain(directory, directory=True)
    _require({p.name for p in directory.iterdir()} == set(expected), "unexpected_sample_set")


def verify_public(directory):
    """Read only the six exact public files. Return independently observed facts."""
    folder = Path(directory)
    if folder.is_absolute():
        _require(folder.is_relative_to(Path.cwd()), "unsafe_location")
        folder = folder.relative_to(Path.cwd())
    _require(PUBLIC_SHA256.keys() == SHEETS.keys(), "incomplete_public_pins")
    _sample_set(folder, {sheet + ".pdf" for sheet in PUBLIC_SHA256})
    files = {}
    for sheet, expected in PUBLIC_SHA256.items():
        data = _read(folder / (sheet + ".pdf"))
        _require(_sha(data) == expected, "untrusted_public_copy")
        files[sheet] = data

    # Parse only after every member has matched. This checks the actual page
    # payload, OCG bindings, embedded fonts, glyphs, text and stripped catalog.
    rows = []
    for sheet, data in files.items():
        reader, metrics, _ = _inspect(data, sheet, original=False)
        rows.append(dict(id=sheet, copy_sha256=_sha(data), copy_bytes=len(data),
                         copy_objects=reader.trailer["/Size"]-1, page=metrics))
    _verify_files({sheet+".pdf": data for sheet, data in files.items()}, directory=folder)
    return dict(mode="public_copies", source_compared=False, rendered=False,
                manual_approval=False, sheets=rows)


def _verify_files(files, *, directory=None):
    folder = SAMPLES if directory is None else directory
    _sample_set(folder, files)
    for name, expected in files.items():
        _require(_read(folder / name) == expected, "copy_not_identical")


def _publish(files, evidence, check):
    _require(set(files) == {key+".pdf" for key in SHEETS}, "unsafe_sample_names")
    payload = (json.dumps(evidence, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()
    if not _plain(BASE, directory=True, optional=True):
        _require(not check, "missing_evidence")
        BASE.mkdir()
    exists = _plain(SAMPLES, directory=True, optional=True)
    audited = _plain(AUDIT, optional=True)
    if audited:
        _require(_read(AUDIT) == payload, "audit_mismatch")
    if exists:
        _verify_files(files)
    if check:
        _require(exists and audited, "incomplete_sample_set")
        return
    if not exists:
        # Only this newly allocated staging folder is disposable. The six
        # originals are never write targets, even on a failed verification.
        with TemporaryDirectory(prefix=".plots-", dir=BASE) as tmp:
            staged = Path(tmp) / "samples"
            staged.mkdir()
            for name, data in files.items():
                with (staged / name).open("xb") as out:
                    out.write(data)
                _require((staged / name).read_bytes() == data, "staged_copy_mismatch")
            staged.rename(SAMPLES)
        _verify_files(files)
    if not audited:
        with AUDIT.open("xb") as out:
            out.write(payload)


def _project_root():
    _require(Path(__file__).absolute() == Path.cwd() / "scripts" / "prepare_plots.py",
             "run_from_project_root")


def prepare(*, check=False):
    _project_root()
    sources = _inputs()
    files, rows = {}, []
    for sheet, data in sources.items():
        files[sheet+".pdf"], row = prepare_plot(sheet, data)
        rows.append(row)
    _require(_inputs() == sources, "input_changed")
    evidence = dict(pypdf=pypdf.__version__, sheets=rows, manual_approval=False,
                    original_creator=CREATOR, original_producer=PRODUCER,
                    source_info_removed=["Title", "Creator", "Producer", "CreationDate", "ModDate"],
                    removed_navigation=["PageLabels", "Outlines"], copy_info="Title=visible sheet id")
    _publish(files, evidence, check)
    return evidence


def main(argv):
    try:
        if len(argv) == 2 and argv[0] == "--verify-public":
            _project_root()
            print(json.dumps(verify_public(argv[1]), allow_nan=False))
            return 0
        _require(argv in ([], ["--check"]), "usage_prepare_plots_or_check_or_verify_public_dir")
        report = prepare(check=bool(argv))
    except Refused as error:
        print("refused", error, file=sys.stderr)
        return 1
    except (OSError, subprocess.SubprocessError, pypdf.errors.PyPdfError) as error:
        print("failed", type(error).__name__, file=sys.stderr)
        return 1
    print("verified", len(report["sheets"]), "sample PDFs in", SAMPLES.as_posix())
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

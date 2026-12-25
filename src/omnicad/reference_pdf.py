"""Review-only PDF comparison in visible page coordinates, measured in points."""
from collections import Counter
from copy import copy
from itertools import chain
from math import dist, isfinite

from pypdf import PdfReader
from pypdf.generic import ContentStream, DictionaryObject, NameObject

from .paper_geometry import Clip, curve_pixels, split_curve
from .paper_match import pair_records
from .pdfquality import finite_number, page_geometry


IDENTITY = (1, 0, 0, 1, 0, 0)


def compose(a, b):
    """Return affine matrix that applies b, then a."""
    return (a[0]*b[0]+a[2]*b[1], a[1]*b[0]+a[3]*b[1],
            a[0]*b[2]+a[2]*b[3], a[1]*b[2]+a[3]*b[3],
            a[0]*b[4]+a[2]*b[5]+a[4], a[1]*b[4]+a[3]*b[5]+a[5])


def transform(m, p):
    x, y = map(float, p)
    result = (m[0]*x+m[2]*y+m[4], m[1]*x+m[3]*y+m[5])
    if not all(map(isfinite, result)):
        raise ValueError("Nonfinite PDF coordinates")
    return result


def page_coordinates(page):
    return _page_matrix(page_geometry(page))


def _page_matrix(info):
    unit = info["user_unit"]
    x0, y0, x1, y1 = info["visible_box_pt"]
    return {0: (unit, 0, 0, unit, -x0, -y0),
            90: (0, -unit, unit, 0, -y0, x1),
            180: (-unit, 0, 0, -unit, x1, y1),
            270: (0, unit, -unit, 0, y1, -x0)}[info["rotation"] % 360]


def _resource(resources, category, name):
    table = resources.get(category)
    ref = table.get_object().get(name) if table else None
    return ref.get_object() if ref is not None else None


def graphics(contents, resources, pdf, unsupported, ancestors=(), cache=None):
    if contents is None:
        return
    if cache is None:
        cache = {}
    for args, op in contents.operations:
        if op in (b"form_begin", b"form_clip", b"form_end"):
            raise ValueError("Invalid internal Form operator")
        if op != b"Do":
            yield args, op
            continue
        if len(args) != 1:
            raise ValueError("Invalid PDF XObject invocation")
        obj = _resource(resources, "/XObject", args[0])
        if obj is not None and obj.get("/Subtype") == "/Image":
            yield (), b"INLINE IMAGE"
        elif (obj is not None and obj.get("/Subtype") == "/Form"
              and len(ancestors) < 12 and id(obj) not in ancestors):
            unsupported.add("form_bbox_clip")
            if obj.get("/OC") or obj.get("/Group"):
                unsupported.add("form_visibility_or_transparency")
            nested = obj["/Resources"] if "/Resources" in obj else resources
            if id(obj) not in cache:
                cache[id(obj)] = ContentStream(obj, pdf, "bytes")
            yield nested, b"form_begin"
            yield obj["/Matrix"] if "/Matrix" in obj else IDENTITY, b"cm"
            if "/BBox" not in obj:
                raise ValueError("Missing PDF Form BBox")
            yield obj["/BBox"], b"form_clip"
            yield from graphics(cache[id(obj)], nested, pdf, unsupported, (*ancestors, id(obj)), cache)
            yield (), b"form_end"
        else:
            unsupported.add("unparsed_xobject")


def _decode_runs(page, runs, skipped):
    """Use pypdf's font decoders once, without recursing into Forms a second time."""
    if not runs:
        return []
    fonts, aliases, ops = DictionaryObject(), {}, []
    for _, font, size, shows in runs:
        if id(font) not in aliases:
            alias = NameObject(f"/F{len(fonts)}")
            fonts[alias] = font
            aliases[id(font)] = alias
        ops.extend([([], b"BT"), ([aliases[id(font)], size], b"Tf"), *shows, ([], b"ET")])
    contents = ContentStream(None, page.pdf)
    contents.operations = ops
    scratch = copy(page)
    scratch[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): fonts})
    scratch[NameObject("/Contents")] = contents
    decoded = []

    def begin(op, *_):
        if op == b"BT":
            decoded.append([])

    def collect(value, *_):
        if value and decoded:
            decoded[-1].append(value)

    scratch.extract_text(visitor_operand_before=begin, visitor_text=collect)
    if len(decoded) != len(runs):
        skipped.add("unresolved_text_runs")
        return []
    return [(value, run[0]) for run, parts in zip(runs, decoded) if (value := "".join(parts).strip())]


def _can_fill(records):
    """An open collinear subpath has no painted area when implicitly closed."""
    points = (p for _, coords in records for p in coords)
    p = next(points, None)
    q = next((q for q in points if q != p), None)
    return q is not None and any((x-p[0])*(q[1]-p[1]) != (y-p[1])*(q[0]-p[0]) for x, y in points)


def _clip_path(clip, paths, skipped):
    if not paths:
        return clip.narrow(())
    records = paths[0]
    if len(paths) == 1 and len(records) <= 64 and all(kind == "line" for kind, _ in records):
        corners = [records[0][1][0], *(points[1] for _, points in records)]
        if corners[-1] == corners[0]:
            corners.pop()
        if not _can_fill(records):
            return clip.narrow(())
        if len(set(corners)) == len(corners):
            try:
                return clip.narrow(corners)
            except ValueError:
                pass
    skipped.add("unresolved_clip")
    return clip


_ARITY = {b"cm": 6, b"m": 2, b"l": 2, b"c": 6, b"v": 4, b"y": 4, b"re": 4,
          b"Tr": 1, b"Tm": 6, b"Td": 2, b"TD": 2, b"TL": 1, b"Ts": 1, b"form_clip": 4}
_PAINT = {b"S", b"s", b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*", b"n"}
_FILL = {b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*"}
_STROKE = {b"S", b"s", b"B", b"B*", b"b", b"b*"}


def extract(path, page_number=0):
    document = PdfReader(path, strict=True)
    if document.is_encrypted:
        raise ValueError("Encrypted PDF requires an authorized decrypted copy")
    if type(page_number) is not int or not 0 <= page_number < len(document.pages):
        raise ValueError("PDF page number exceeds the document")
    page = document.pages[page_number]
    info = page_geometry(page)
    matrix = _page_matrix(info)
    clip = Clip((0, 0, *info["page_size_pt"]))
    resources = page["/Resources"] if "/Resources" in page else {}
    stack, forms, painted, runs = [], [], [], []
    paths, pending = [], []
    skipped = set()
    operators, paint_paths, text_modes, visibility = Counter(), Counter(), Counter(), Counter()
    text_mode, font, size, leading, rise, tm = 0, None, 0, 0, 0, IDENTITY
    stroke_alpha = fill_alpha = 1
    image = clipping = advanced = False
    first = current = None

    def close():
        nonlocal current
        if current is not None and current != first:
            pending.append(("line", (current, first)))
            current = first

    def finish():
        nonlocal pending
        if pending:
            paths.append(pending)
            pending = []

    contents = ContentStream(page["/Contents"], document, "bytes") if "/Contents" in page else None
    for index, (args, op) in enumerate(graphics(contents, resources, document, skipped)):
        if index >= 500_000:
            raise ValueError("PDF graphics exceed comparison operation limit")
        if op in _ARITY:
            if len(args) != _ARITY[op] or not all(map(finite_number, args)):
                raise ValueError(f"Invalid PDF operands for {op!r}")
            args = tuple(map(float, args))
        elif op in (b"Tf", b"gs") and (len(args) != (2 if op == b"Tf" else 1)
                                         or not isinstance(args[0], NameObject)
                                         or op == b"Tf" and not finite_number(args[1])):
            raise ValueError(f"Invalid PDF resource operands for {op!r}")
        if op in (b"W", b"W*", b"INLINE IMAGE", b"form_begin", b"sh", b"gs"):
            operators[op.decode("ascii")] += 1
        if op in (b"q", b"form_begin"):
            stack.append((matrix, clip, text_mode, font, size, leading, rise, stroke_alpha, fill_alpha))
            if op == b"form_begin":
                forms.append((len(stack), resources, first, current, pending, paths, clipping, tm, advanced))
                first = current = None
                paths, pending = [], []
                clipping = advanced = False
                resources = args
        elif op in (b"Q", b"form_end"):
            if op == b"form_end":
                if not forms or clipping or len(stack) != forms[-1][0]:
                    raise ValueError("Invalid PDF Form graphics state")
                _, resources, first, current, pending, paths, clipping, tm, advanced = forms.pop()
            elif not stack or forms and len(stack) <= forms[-1][0]:
                raise ValueError("Invalid PDF graphics state stack")
            matrix, clip, text_mode, font, size, leading, rise, stroke_alpha, fill_alpha = stack.pop()
        elif op == b"cm":
            matrix = compose(matrix, args)
            if not all(map(isfinite, matrix)):
                raise ValueError("Nonfinite PDF transform")
        elif op == b"form_clip":
            a, b, c, d = args
            clip = clip.narrow([transform(matrix, p) for p in ((a,b), (c,b), (c,d), (a,d))])
        elif op == b"m":
            finish()
            first = current = transform(matrix, args)
        elif op in (b"l", b"c", b"v", b"y", b"h"):
            if current is None:
                raise ValueError("Path command without a current point")
            if op == b"h":
                close()
                continue
            points = [transform(matrix, args[i:i+2]) for i in range(0, len(args), 2)]
            if op == b"v":
                points.insert(0, current)
            if op == b"y":
                points.append(points[-1])
            pending.append(("line" if op == b"l" else "curve", (current, *points)))
            current = points[-1]
        elif op == b"re":
            finish()
            x, y, w, h = args
            corners = [transform(matrix, p) for p in ((x,y), (x+w,y), (x+w,y+h), (x,y+h), (x,y))]
            pending = [("line", pair) for pair in zip(corners, corners[1:])]
            first = current = corners[0]
        elif op in (b"W", b"W*"):
            skipped.add(op.decode("ascii"))
            clipping = True
        elif op in _PAINT:
            if op in (b"s", b"b", b"b*"):
                close()
            finish()
            stroke, fill = op in _STROKE and stroke_alpha > 0, op in _FILL and fill_alpha > 0
            for records in paths:
                start, end = records[0][1][0], records[-1][1][-1]
                if op != b"n":
                    paint_paths[op.decode("ascii")] += len(records) + int(op in _FILL and start != end)
                if not stroke and not (fill and _can_fill(records)):
                    continue
                if fill and start != end and _can_fill(records):
                    records.append(("line", (end, start)))
                for kind, points in records:
                    parts = clip.fragments(points)
                    if not parts:
                        visibility["outside_clip"] += 1
                    elif parts[0] != points:
                        visibility["clipped"] += 1
                    painted.extend((kind, part) for part in parts)
            if clipping:
                clip = _clip_path(clip, paths, skipped)
            paths = []
            first = current = None
            clipping = False
        elif op == b"gs":
            skipped.add("gs")
            state = _resource(resources, "/ExtGState", args[0])
            if state:
                stroke_alpha = float(state.get("/CA", stroke_alpha))
                fill_alpha = float(state.get("/ca", fill_alpha))
        elif op == b"Tr":
            if args[0] not in range(8):
                raise ValueError("Invalid PDF text rendering mode")
            text_mode = int(args[0])
            if text_mode:
                skipped.add("Tr")
        elif op == b"Tf":
            font, size = _resource(resources, "/Font", args[0]), args[1]
        elif op in (b"TL", b"Ts"):
            if op == b"TL":
                leading = args[0]
            else:
                rise = args[0]
        elif op in (b"BT", b"Tm", b"Td", b"TD", b"T*", b"'", b'"', b"Tj", b"TJ"):
            if op in (b"BT", b"Tm"):
                tm = IDENTITY if op == b"BT" else args
            elif op in (b"Td", b"TD"):
                if op == b"TD":
                    leading = -args[1]
                tm = compose(tm, (1, 0, 0, 1, *args))
            elif op in (b"T*", b"'", b'"'):
                tm = compose(tm, (1, 0, 0, 1, 0, -leading))
            if op not in (b"Tj", b"TJ"):
                advanced = False
            if op not in (b"Tj", b"TJ", b"'", b'"'):
                continue
            text_modes["nonpainting" if text_mode in (3, 7) else "paint_capable"] += 1
            can_paint = ((text_mode % 4 in (0, 2) and fill_alpha > 0)
                         or (text_mode % 4 in (1, 2) and stroke_alpha > 0))
            anchor = transform(compose(matrix, tm), (0, rise))
            if can_paint:
                if font is None:
                    skipped.add("unresolved_font")
                elif not clip.contains(anchor):
                    skipped.add("text_anchor_outside_clip")
                else:
                    if not advanced or not runs or runs[-1][0] != anchor or runs[-1][1] is not font:
                        if advanced:
                            skipped.add("text_advance")
                        runs.append((anchor, font, size, []))
                    runs[-1][3].append((args[-1:], b"TJ" if op == b"TJ" else b"Tj"))
            advanced = True
        elif op in (b"sh", b"INLINE IMAGE", b"BDC", b"scn", b"SCN"):
            image |= op == b"INLINE IMAGE"
            skipped.add(op.decode("ascii"))
        elif op not in {b"w", b"J", b"j", b"M", b"d", b"ri", b"i", b"CS", b"cs", b"SC", b"sc",
                        b"G", b"g", b"RG", b"rg", b"K", b"k", b"ET", b"Tc", b"Tw", b"Tz",
                        b"BMC", b"EMC", b"MP", b"DP"}:
            skipped.add("operator:"+op.decode("ascii", errors="replace"))
    if stack or clipping:
        raise ValueError("Unbalanced PDF graphics state or unterminated clipping path")
    text = _decode_runs(page, runs, skipped)
    if "unparsed_xobject" in skipped:
        skipped.add("text_in_unresolved_page")
    category = ("mixed" if painted or text else "scanned") if image else (
        "unknown" if "unparsed_xobject" in skipped or not (painted or text) else "vector")
    return {**info, "paths": painted, "text": text, "unsupported": sorted(skipped),
            "classification": category, "coordinate_unit": "pdf_point",
            "paint_profile": {"path_records_by_operator": dict(paint_paths),
                              "text_show_by_render_mode": dict(text_modes),
                              "graphics_operators": dict(operators), "clipping": dict(visibility),
                              "page": page_number + 1, "page_count": len(document.pages)}}


def _valid_matrix(matrix):
    if not isinstance(matrix, (tuple, list)) or len(matrix) != 6 or not all(map(finite_number, matrix)):
        return False
    det = matrix[0]*matrix[3] - matrix[1]*matrix[2]
    return finite_number(det) and det != 0


def register(source, target, tolerance, method="similarity"):
    """Use two (similarity) or three (affine) fit points plus clean holdouts."""
    if method not in ("similarity", "affine"):
        raise ValueError("Expected similarity or affine registration")
    required = 3 if method == "similarity" else 4
    if (not isinstance(source, (list, tuple)) or not isinstance(target, (list, tuple))
            or len(source) != len(target) or len(source) < required
            or not finite_number(tolerance) or tolerance <= 0
            or any(not isinstance(p, (list, tuple)) or len(p) != 2 or not all(map(finite_number, p))
                   for points in (source, target) for p in points)):
        raise ValueError("Need finite matched controls, an independent holdout and positive tolerance")
    def basis(points):
        origin = complex(*points[0])
        a,b = (complex(*p)-origin for p in points[1:3])
        area = a.real*b.imag-a.imag*b.real
        scale = max(abs(a), abs(b))
        if not scale or not isfinite(area) or abs(area)/scale/scale <= 1e-6:
            raise ValueError("Control distribution is degenerate or nearly collinear")
        return origin,a,b,area
    p,a,b,area = basis(source)
    q,c,d,_ = basis(target)
    if method == "similarity":
        ratio=(c/a)
        coefficients=(ratio.real, ratio.imag, -ratio.imag, ratio.real)
    else:
        coefficients=((c.real*b.imag-d.real*a.imag)/area, (c.imag*b.imag-d.imag*a.imag)/area,
                      (d.real*a.real-c.real*b.real)/area, (d.imag*a.real-c.imag*b.real)/area)
        def separate(point, origin, first, second):
            v = complex(*point)-origin
            return min(abs(v), abs(v-first), abs(v-second)) > 1e-6*max(abs(first), abs(second))
        if not any(separate(u,p,a,b) and separate(v,q,c,d) for u,v in zip(source[3:],target[3:])):
            raise ValueError("Affine registration needs a separate matched holdout")
    x,y = transform((*coefficients,0,0), (p.real,p.imag))
    m = (*coefficients,q.real-x,q.imag-y)
    if not _valid_matrix(m):
        raise ValueError("Invalid registration transform")
    residual = max(dist(transform(m,p),q) for p,q in zip(source,target))
    if residual > tolerance:
        raise ValueError("Control residual exceeds tolerance")
    return m, residual


def differences(reference, generated, mapping, tolerance):
    """Consume matched vector/text records once, preserving duplicate evidence."""
    if not finite_number(tolerance) or tolerance <= 0 or not _valid_matrix(mapping):
        raise ValueError("Expected an invertible transform and finite positive tolerance")

    def match(left, right, original=None):
        assignments, extra = pair_records(left, right, tolerance)
        pairs, missing = [], []
        for i, result in enumerate(assignments):
            if result is None:
                missing.append(left[i])
                continue
            shift, aligned = result
            pair = {"reference": left[i][1], "generated": aligned, "shift_pt": shift}
            if original is not None and left[i][0] == "line":
                # Never measure the reference through the fitted scale or shear.
                pair["reference_length_mm"] = dist(*original[i][1]) * 127 / 360
                pair["generated_length_mm"] = dist(*aligned) * 127 / 360
            pairs.append(pair)
        return {"missing": missing, "extra": extra, "matched": len(pairs), "matched_pairs": pairs,
                "max_matched_shift_pt": max((p["shift_pt"] for p in pairs), default=None)}

    def geometry(data, matrix):
        identity = tuple(matrix) == IDENTITY
        for kind, points in data["paths"]:
            if kind not in ("line", "curve") or len(points) != (2 if kind == "line" else 4):
                raise ValueError("Expected line endpoints or cubic Bézier controls")
            if identity:
                coords = tuple((float(x), float(y)) for x, y in points)
                if not all(isfinite(x) and isfinite(y) for x, y in coords):
                    raise ValueError("Nonfinite PDF coordinates")
            else:
                coords = tuple(transform(matrix, p) for p in points)
            yield kind, min(coords, coords[::-1])

    vectors = match(list(geometry(reference, mapping)), list(geometry(generated, IDENTITY)), reference["paths"])
    labels = match([(s, (transform(mapping, p),)) for s, p in reference["text"]],
                   [(s, (transform(IDENTITY, p),)) for s, p in generated["text"]])
    lengths = (abs(p["generated_length_mm"]-p["reference_length_mm"])
               for p in vectors["matched_pairs"] if "reference_length_mm" in p)
    return {"geometry": vectors, "text": labels,
            "paper_measurements": {"max_matched_line_length_delta_mm": max(lengths, default=None),
                                   "reflected": mapping[0]*mapping[3] < mapping[1]*mapping[2],
                                   "review_required": True}}


def regional_evidence(comparison, regions):
    """Count intersecting records by reviewed paper zone without inferring equivalence."""
    if not isinstance(regions, list) or len(regions) > 64:
        raise ValueError("Supply a list of at most 64 reviewed sheet regions")
    ids = set()
    output = []
    for item in regions:
        if not isinstance(item, dict):
            raise ValueError("Invalid reviewed sheet region")
        name = item.get("id")
        role = item.get("role")
        bounds = item.get("bounds_pt")
        if (not isinstance(name, str) or not name.strip() or name in ids
                or role not in ("geometry", "dimensions", "annotations", "title", "publication", "legend")
                or not isinstance(bounds, (list, tuple)) or len(bounds) != 4 or not all(map(finite_number, bounds))):
            raise ValueError("Invalid reviewed sheet region")
        x0, y0, x1, y1 = bounds
        if x0 >= x1 or y0 >= y1:
            raise ValueError("Reviewed sheet region must have positive area")
        ids.add(name)
        row = {"id": name, "role": role, "bounds_pt": bounds,
               "state": "review_needed" if comparison else "no_vector_evidence"}
        if comparison:
            zone = Clip(tuple(bounds))

            def overlaps(points):
                return bool(zone.fragments(points, touches=True))

            for kind in ("geometry", "text"):
                table = comparison[kind]
                row[kind] = {
                    "matched_intersecting": sum(overlaps(pair["reference"]) or overlaps(pair["generated"])
                                                for pair in table["matched_pairs"]),
                    "missing_intersecting": sum(overlaps(points) for _, points in table["missing"]),
                    "extra_intersecting": sum(overlaps(points) for _, points in table["extra"]),
                }
        output.append(row)
    return output


def overlay_png(reference, generated, mapping, path, region=None, comparison=None):
    from PIL import Image, ImageDraw
    aligned = [(kind, tuple(transform(mapping,p) for p in coords)) for kind,coords in reference]
    if not aligned and not generated:
        raise ValueError("Overlay needs vector paths")
    if region is None:
        left = bottom = float("inf")
        right = top = -left
        for _, coords in chain(aligned, generated):
            for x, y in coords:
                left, bottom = min(left, x-1), min(bottom, y-1)
                right, top = max(right, x+1), max(top, y+1)
    else:
        left, bottom, right, top = region
    if not (all(isfinite(x) for x in (left,bottom,right,top)) and right>left and top>bottom):
        raise ValueError("Invalid crop region")
    scale=1400/max(right-left,top-bottom)
    image=Image.new("RGB", (max(1,round((right-left)*scale)),max(1,round((top-bottom)*scale))),"white")
    drawing=ImageDraw.Draw(image)
    window = Clip((left, bottom, right, top))

    def pixel(p):
        return ((p[0]-left)*scale, (top-p[1])*scale)

    for geometry,color in ((aligned,"#cc281d"),(generated,"#1655b4")):
        for kind,coords in geometry:
            for part in window.fragments(coords):
                pixels = tuple(map(pixel, part))
                if kind == "curve":
                    pixels = list(curve_pixels(pixels))
                drawing.line(pixels, fill=color, width=2)
    if comparison:
        for item in comparison["geometry"]["matched_pairs"]:
            if item["shift_pt"]>1e-9:
                def samples(points):
                    if len(points) == 2:
                        return points
                    return [split_curve(points, t)[0][-1] for t in (0, .25, .5, .75, 1)]

                pairs = zip(samples(item["reference"]), samples(item["generated"]))
                a, b = map(pixel, max(pairs, key=lambda pair: dist(*pair)))
                drawing.line((a,b),fill="#d78100",width=2)
                drawing.ellipse((a[0]-3,a[1]-3,a[0]+3,a[1]+3),outline="#d78100")
            else:
                drawing.point(pixel(item["reference"][0]),fill="#207750")
        for key,color in (("missing","#cc281d"),("extra","#1655b4")):
            for _,coords in comparison["text"][key]:
                x,y=pixel(coords[0])
                drawing.rectangle((x-3,y-3,x+3,y+3),outline=color,width=2)
        for item in comparison["text"]["matched_pairs"]:
            a,b=map(pixel,(item["reference"][0],item["generated"][0]))
            if item["shift_pt"]>1e-9:
                drawing.line((a,b),fill="#d78100",width=2)
            x,y=b
            drawing.rectangle((x-3,y-3,x+3,y+3),outline="#207750" if item["shift_pt"]<=1e-9 else "#d78100")
    with path.open("xb") as stream:
        image.save(stream, format="PNG")


def overlay(reference, generated, mapping):
    groups = []
    for paths, color, matrix in ((reference, "#cc281d", mapping), (generated, "#1655b4", (1,0,0,1,0,0))):
        commands = []
        for shape, points in paths:
            mapped = [transform(matrix, p) for p in points]
            coords = [f"{x:.6f},{-y:.6f}" for x,y in mapped]
            commands.append(f'M {coords[0]} {"C" if shape=="curve" else "L"} {" ".join(coords[1:])}')
        groups.append(f'<path fill="none" stroke="{color}" d="{" ".join(commands)}"/>')
    all_points = [transform(m,p) for paths,m in ((reference,mapping), (generated,(1,0,0,1,0,0)))
                  for _,points in paths for p in points]
    if not all_points:
        raise ValueError("Overlay needs vector paths")
    xs, ys = zip(*all_points)
    box = f"{min(xs)-1} {-max(ys)-1} {max(xs)-min(xs)+2} {max(ys)-min(ys)+2}"
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{box}">{"".join(groups)}</svg>'

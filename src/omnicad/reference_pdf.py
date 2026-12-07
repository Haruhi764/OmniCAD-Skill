"""Review-only PDF comparison in visible page coordinates, measured in points."""
from collections import Counter, defaultdict, deque
from itertools import product
from math import floor, hypot, isfinite

from pypdf import PdfReader
from pypdf.generic import ContentStream


def compose(a, b):
    """Return affine matrix that applies b, then a."""
    return (a[0]*b[0]+a[2]*b[1], a[1]*b[0]+a[3]*b[1],
            a[0]*b[2]+a[2]*b[3], a[1]*b[2]+a[3]*b[3],
            a[0]*b[4]+a[2]*b[5]+a[4], a[1]*b[4]+a[3]*b[5]+a[5])


def transform(m, p):
    x, y = map(float, p)
    return (m[0]*x+m[2]*y+m[4], m[1]*x+m[3]*y+m[5])


def page_coordinates(page):
    unit=float(page.user_unit)
    x0,y0,x1,y1=map(float,page.cropbox)
    rotation=page.rotation % 360
    if not all(isfinite(n) for n in (unit,x0,y0,x1,y1)) or unit<=0 or x1<=x0 or y1<=y0:
        raise ValueError("Invalid PDF page units or CropBox")
    axes={0:(1,0,0,1,-x0,-y0),90:(0,-1,1,0,-y0,x1),
          180:(-1,0,0,-1,x1,y1),270:(0,1,-1,0,y1,-x0)}
    if rotation not in axes:
        raise ValueError("PDF page rotation must be a multiple of 90 degrees")
    return tuple(a*unit for a in axes[rotation])


def graphics(contents, resources, pdf, unsupported, ancestors=()):
    if contents is None:
        return
    for args, op in contents.operations:
        if op != b"Do":
            yield args,op
            continue
        table=resources.get("/XObject")
        ref=table.get_object().get(args[0]) if table else None
        obj=ref.get_object() if ref is not None else None
        if obj is not None and obj.get("/Subtype")=="/Image":
            yield (),b"INLINE IMAGE"
        elif obj is not None and obj.get("/Subtype")=="/Form" and len(ancestors)<12 and id(obj) not in ancestors:
            unsupported.add("form_bbox_clip")
            if obj.get("/OC") or obj.get("/Group"):
                unsupported.add("form_visibility_or_transparency")
            nested=obj.get("/Resources")
            yield (),b"form_begin"
            yield (),b"q"
            yield obj.get("/Matrix",(1,0,0,1,0,0)),b"cm"
            yield from graphics(ContentStream(obj,pdf),nested.get_object() if nested else resources,
                                pdf,unsupported,(*ancestors,id(obj)))
            yield (),b"Q"
            yield (),b"form_end"
        else:
            unsupported.add("unparsed_xobject")


def extract(path, page_number=0):
    document = PdfReader(path, strict=True)
    if document.is_encrypted:
        raise ValueError("Encrypted PDF requires an authorized decrypted copy")
    if not 0 <= page_number < len(document.pages):
        raise ValueError("PDF page number exceeds the document")
    page = document.pages[page_number]
    page_matrix=page_coordinates(page)
    matrix=page_matrix
    stack, painted, pending, text = [], [], [], []
    open_subpaths = []
    path_stack = []
    skipped = set()
    operators, paint_paths = Counter(), Counter()
    text_modes = Counter()
    text_mode = 0
    image = False
    first = current = None

    def close():
        nonlocal current
        if current is not None and first is not None and current != first:
            pending.append(("line", (current, first)))
            current = first

    def require_current():
        if current is None:
            raise ValueError("Path command without a current point")

    def record_open_subpath():
        if current is not None and first is not None and current != first:
            open_subpaths.append(("line", (current, first)))

    contents = page.get_contents()
    resources=page.get("/Resources")
    for index,(args,op) in enumerate(graphics(contents,resources.get_object() if resources else {},document,skipped)):
        if index>=500_000:
            raise ValueError("PDF graphics exceed comparison operation limit")
        if op in (b"W", b"W*", b"INLINE IMAGE", b"form_begin", b"sh", b"gs"):
            operators[op.decode("ascii")] += 1
        if op == b"form_begin":
            path_stack.append((first,current,pending,open_subpaths,len(stack)))
            first=current=None
            pending,open_subpaths=[],[]
        elif op == b"form_end":
            first,current,pending,open_subpaths,depth=path_stack.pop()
            if len(stack)!=depth:
                raise ValueError("Invalid PDF Form graphics state")
        elif op == b"q":
            stack.append((matrix, text_mode))
        elif op == b"Q":
            if not stack:
                raise ValueError("Invalid PDF graphics state stack")
            matrix, text_mode = stack.pop()
        elif op == b"cm":
            matrix = compose(matrix, tuple(map(float, args)))
        elif op == b"m":
            record_open_subpath()
            first = current = transform(matrix, args)
        elif op == b"l":
            require_current()
            end = transform(matrix, args)
            pending.append(("line", (current, end)))
            current = end
        elif op in (b"c", b"v", b"y"):
            require_current()
            points = [transform(matrix, args[i:i+2]) for i in range(0, len(args), 2)]
            if op == b"v":
                points.insert(0, current)
            if op == b"y":
                points.insert(1, points[1])
            pending.append(("curve", (current, *points)))
            current = points[-1]
        elif op == b"re":
            record_open_subpath()
            x, y, w, h = map(float, args)
            corners = [transform(matrix, p) for p in ((x,y), (x+w,y), (x+w,y+h), (x,y+h), (x,y))]
            pending.extend(("line", (p, q)) for p, q in zip(corners, corners[1:]))
            first = current = corners[0]
        elif op == b"h":
            close()
        elif op in (b"S",b"s",b"f",b"F",b"f*",b"B",b"B*",b"b",b"b*",b"n"):
            if op == b"s":
                close()
            if op in (b"f",b"F",b"f*",b"B",b"B*",b"b",b"b*"):
                record_open_subpath()
                pending.extend(open_subpaths)
            if op != b"n":
                painted.extend(pending)
                paint_paths[op.decode("ascii")] += len(pending)
            pending.clear()
            open_subpaths.clear()
            first = current = None
        elif op == b"Tr":
            text_mode = int(args[0])
            if text_mode != 0:
                skipped.add("Tr")
        elif op in (b"Tj", b"TJ", b"'", b'"'):
            text_modes["nonpainting" if text_mode in (3, 7) else "paint_capable"] += 1
        elif op in (b"W",b"W*",b"sh",b"INLINE IMAGE",b"BDC",b"gs",b"scn",b"SCN"):
            image |= op == b"INLINE IMAGE"
            skipped.add(op.decode("ascii"))
        elif op not in {b"w",b"J",b"j",b"M",b"d",b"ri",b"i",b"CS",b"cs",b"SC",b"sc",b"G",b"g",
                       b"RG",b"rg",b"K",b"k",b"BT",b"ET",b"Tc",b"Tw",b"Tz",b"TL",b"Tf",b"Ts",
                       b"Td",b"TD",b"Tm",b"T*",b"Tj",b"TJ",b"'",b'"',b"BMC",b"EMC",b"MP",b"DP"}:
            skipped.add("operator:"+op.decode("ascii",errors="replace"))
    if stack:
        raise ValueError("Unbalanced PDF graphics state")

    def visitor(value, cm, tm, _font, _size):
        if value.strip():
            text.append((value.strip(),transform(compose(page_matrix,compose(cm,tm)),(0,0))))

    if "unparsed_xobject" not in skipped:
        page.extract_text(visitor_text=visitor)
    else:
        skipped.add("text_in_unresolved_page")
    category = ("mixed" if painted or text else "scanned") if image else (
        "unknown" if "unparsed_xobject" in skipped or not (painted or text) else "vector")
    media,crop=(tuple(float(v)*float(page.user_unit) for v in box) for box in (page.mediabox,page.cropbox))
    size=(crop[2]-crop[0],crop[3]-crop[1])
    if page.rotation%180:
        size=size[::-1]
    return {"paths":painted,"text":text,"unsupported":sorted(skipped),"page_size_pt":size,
            "media_box_pt":media,"crop_box_pt":crop,"rotation":page.rotation,"user_unit":float(page.user_unit),
            "classification":category,"coordinate_unit":"pdf_point",
            "paint_profile":{"path_records_by_operator": dict(paint_paths),
                             "text_show_by_render_mode": dict(text_modes),
                             "graphics_operators": dict(operators)}}


def register(source, target, tolerance, method="similarity"):
    """Use two (similarity) or three (affine) fit points plus clean holdouts."""
    if method not in {"similarity", "affine"}:
        raise ValueError("Expected similarity or affine registration")
    required = 3 if method == "similarity" else 4
    if (len(source) != len(target) or len(source) < required or not isfinite(tolerance) or tolerance <= 0
            or any(len(p)!=2 or not all(isfinite(c) for c in p) for p in (*source,*target))):
        raise ValueError("Need finite matched controls, an independent holdout and positive tolerance")
    def basis(points):
        origin = complex(*points[0])
        a,b = (complex(*p)-origin for p in points[1:3])
        area = a.real*b.imag-a.imag*b.real
        if abs(area) <= 1e-6 * max(abs(a), abs(b))**2:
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
        for points, origin, first, second in ((source,p,a,b), (target,q,c,d)):
            holdout = [complex(*v)-origin for v in points[3:]]
            if not any(min(abs(v), abs(v-first), abs(v-second))>1e-6*max(abs(first),abs(second))
                       for v in holdout):
                raise ValueError("Affine registration needs a separate holdout")
    x,y = transform((*coefficients,0,0), (p.real,p.imag))
    m = (*coefficients,q.real-x,q.imag-y)
    residual = max(hypot(*(a-b for a,b in zip(transform(m,p),q))) for p,q in zip(source,target))
    if residual > tolerance:
        raise ValueError("Control residual exceeds tolerance")
    return m, residual


def differences(reference, generated, mapping, tolerance):
    """Consume matched vector/text records once, preserving duplicate evidence."""
    def match(left, right):
        def cell(point):
            return tuple(floor(value/tolerance) for value in point)
        cells = defaultdict(deque)
        for index,(kind,coords) in enumerate(right):
            for anchor in {cell(coords[0]),cell(coords[-1])}:
                cells[(kind,*anchor)].append(index)
        def candidates(item):
            kind,coords = item
            x,y = cell(coords[0])
            visited = set()
            for i,j in product((-1,0,1), repeat=2):
                entries = cells.get((kind,x+i,y+j), ())
                for index in entries:
                    if index in visited:
                        continue
                    visited.add(index)
                    compare = right[index][1]
                    if len(compare) != len(coords):
                        continue
                    # The anchor index prunes most pairs. Reject distant endpoints
                    # before considering the interior controls of a Bézier.
                    orientations = (compare,compare[::-1]) if len(compare)>1 else (compare,)
                    best = None
                    for aligned in orientations:
                        endpoint = max(hypot(p[0]-q[0],p[1]-q[1])
                                       for p,q in ((coords[0],aligned[0]),(coords[-1],aligned[-1])))
                        if endpoint > tolerance:
                            continue
                        shift = max((hypot(p[0]-q[0],p[1]-q[1])
                                     for p,q in zip(coords[1:-1],aligned[1:-1])),default=0.)
                        entry = max(endpoint,shift),aligned
                        if entry[0] <= tolerance and (best is None or entry < best):
                            best = entry
                    if best is not None:
                        yield best[0],index,best[1]

        assignments, owners, unmatched = {}, {}, {}
        for i,item in enumerate(left):
            edges = list(candidates(item))
            best = min((c for c in edges if c[1] not in owners),default=None)
            if best is not None:
                assignments[i] = best
                owners[best[1]] = i
            elif edges:
                unmatched[i] = edges
        # An unmatched item can still fit by moving other assignments along
        # an alternating path. Keep searching until this item has no such path.
        for root,root_edges in unmatched.items():
            queue, found, parents, queued = deque([root]),None,{}, {root}
            while queue and found is None:
                current = queue.popleft()
                edges = root_edges if current == root else candidates(left[current])
                for edge in edges:
                    index = edge[1]
                    if index in parents:
                        continue
                    parents[index] = current,edge
                    if index not in owners:
                        found = index
                        break
                    owner = owners[index]
                    if owner not in queued:
                        queued.add(owner)
                        queue.append(owner)
            while found is not None:
                current,edge = parents[found]
                previous = assignments.get(current)
                assignments[current],owners[found] = edge,current
                found = previous[1] if previous else None
        matched_pairs = [{"reference":left[i][1],"generated":aligned,"shift_pt":shift}
                         for i,(shift,_,aligned) in sorted(assignments.items())]
        return {"missing":[item for i,item in enumerate(left) if i not in assignments],
                "extra":[item for i,item in enumerate(right) if i not in owners],
                "matched":len(owners),"matched_pairs":matched_pairs,
                "max_matched_shift_pt":max((item["shift_pt"] for item in matched_pairs),default=None)}
    def geometry(data, matrix):
        for kind, points in data["paths"]:
            coords = tuple(transform(matrix,p) for p in points)
            yield kind, min(coords, coords[::-1])
    ident=(1,0,0,1,0,0)
    return {"geometry":match(list(geometry(reference,mapping)),list(geometry(generated,ident))),
            "text":match([(s,(transform(mapping,p),)) for s,p in reference["text"]],
                         [(s,(p,)) for s,p in generated["text"]])}


def regional_evidence(comparison, regions):
    """Count intersecting records by reviewed paper zone without inferring equivalence."""
    if not isinstance(regions, list) or len(regions) > 64:
        raise ValueError("Supply a list of at most 64 reviewed sheet regions")
    ids = set()
    output = []
    for item in regions:
        name = item["id"]
        role = item["role"]
        bounds = item["bounds_pt"]
        if (not isinstance(name, str) or not name.strip() or name in ids
                or role not in {"geometry", "dimensions", "annotations", "title", "publication", "legend"}
                or len(bounds) != 4 or any(type(v) not in (float, int) or not isfinite(v) for v in bounds)):
            raise ValueError("Invalid reviewed sheet region")
        x0, y0, x1, y1 = bounds
        if x0 >= x1 or y0 >= y1:
            raise ValueError("Reviewed sheet region must have positive area")
        ids.add(name)
        row = {"id": name, "role": role, "bounds_pt": bounds,
               "state": "review_needed" if comparison else "no_vector_evidence"}
        if comparison:
            def overlaps(points):
                xs, ys = zip(*points)
                return min(xs) <= x1 and max(xs) >= x0 and min(ys) <= y1 and max(ys) >= y0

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
    points = [p for _,coords in (*aligned,*generated) for p in coords]
    if not points:
        raise ValueError("Overlay needs vector paths")
    xs,ys = zip(*points)
    left,bottom,right,top = region or (min(xs)-1,min(ys)-1,max(xs)+1,max(ys)+1)
    if not (all(isfinite(x) for x in (left,bottom,right,top)) and right>left and top>bottom):
        raise ValueError("Invalid crop region")
    scale=1400/max(right-left,top-bottom)
    image=Image.new("RGB", (max(1,round((right-left)*scale)),max(1,round((top-bottom)*scale))),"white")
    drawing=ImageDraw.Draw(image)
    for geometry,color in ((aligned,"#cc281d"),(generated,"#1655b4")):
        for kind,coords in geometry:
            if kind=="curve":
                seq=[]
                for i in range(17):
                    t=i/16
                    weights=((1-t)**3,3*t*(1-t)**2,3*t*t*(1-t),t**3)
                    seq.append(tuple(sum(p[axis]*w for p,w in zip(coords,weights)) for axis in range(2)))
            else:
                seq=coords
            drawing.line([((x-left)*scale,(top-y)*scale) for x,y in seq], fill=color, width=2)
    if comparison:
        def pixel(p):
            return ((p[0]-left)*scale,(top-p[1])*scale)
        for item in comparison["geometry"]["matched_pairs"]:
            a,b=map(pixel,(item["reference"][0],item["generated"][0]))
            if item["shift_pt"]>1e-9:
                drawing.line((a,b),fill="#d78100",width=2)
                drawing.ellipse((a[0]-3,a[1]-3,a[0]+3,a[1]+3),outline="#d78100")
            else:
                drawing.point(a,fill="#207750")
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

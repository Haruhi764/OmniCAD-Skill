"""Read-only, review-only TEXT/MTEXT outline evidence on one DXF layout."""
from __future__ import annotations

from collections import Counter
from contextlib import ExitStack
from dataclasses import dataclass
from math import cos, isfinite, radians, sin, tan, ulp
import re
import unicodedata

from ezdxf.enums import TextEntityAlignment
from ezdxf.tools.text import unified_alignment
from fontTools.ttLib import TTLibError

from .ink_bounds_fonts import Face, Fonts, Unverified
from .ink_bounds_geometry import edges, intersect, quad_intersects, translated
from .spatial import BoxIndex, candidate_pairs, union


@dataclass(slots=True)
class _Glyph:
    index: int
    char: str
    origin: tuple
    box: tuple


@dataclass(slots=True)
class _Label:
    handle: str
    face: Face
    matrix: tuple
    quad: tuple
    bounds: tuple
    glyphs: list
    height: float
    index: BoxIndex | None = None

    def query(self, box):
        if self.index is None:
            self.index = BoxIndex(g.box for g in self.glyphs)
        for i in self.index.query(box):
            yield self.glyphs[i]

    def segments(self, glyph):
        return edges(self.face.outline(glyph.char), self.matrix, glyph.origin)


def _lines(entity, face):
    text = entity.dxf.text
    if "%<" in text or "^" in text or re.search(r"%%(?![dcp])", text, re.I):
        raise Unverified("field_or_decoration")
    if entity.dxftype() == "MTEXT":
        if entity.has_columns or entity.dxf.bg_fill or entity.dxf.flow_direction not in (1, 5):
            raise Unverified("columns_background_or_flow")
        # No renderer-dependent interpretation of font, stack, height or tab codes.
        plain = text.replace(r"\P", "\n")
        if any(c in plain for c in "\\{}") or "%%" in text:
            raise Unverified("inline_mtext_format")
        rows = plain.split("\n")
    else:
        if "\\" in text or "\n" in text:
            raise Unverified("unresolved_text_encoding")
        rows = [entity.plain_text()]
    chars = set("".join(rows))
    if "\ufffd" in chars:
        raise Unverified("replacement_character")
    if any(unicodedata.category(c) in ("Cc", "Cf", "Cs") for c in chars):
        raise Unverified("control_or_direction_character")
    missing = sorted(ord(c) for c in chars if not face.has(c))
    if missing:
        raise Unverified("missing_glyphs", font=face.name, missing_count=len(missing),
                         codepoints=[f"U+{c:04X}" for c in missing[:16]])
    if any(unicodedata.category(c).startswith("M") or unicodedata.bidirectional(c) in ("R", "AL", "AN")
           or 0x0900 <= ord(c) <= 0x109F or 0x1780 <= ord(c) <= 0x17FF for c in chars):
        raise Unverified("shaping_required")
    return rows


def _place(entity, face, rows):
    """Nominal cell and per-row origins. Lengths use advances, never glyph boxes."""
    d = entity.dxf
    if not d.extrusion.isclose((0., 0., 1.)) or d.insert.z != 0:
        raise Unverified("non_planar_text")
    multi = entity.dxftype() == "MTEXT"
    if not multi and d.thickness:
        raise Unverified("non_planar_text")
    h = d.char_height if multi else d.height
    if not isfinite(h) or h <= 0:
        raise Unverified("invalid_height")
    halign, valign = unified_alignment(entity)
    span = [sum(face.advance(c) for c in row) for row in rows]
    position, angle = d.insert, 0.
    sx = sy = h / face.cap
    mx = my = 1
    shear = spacing = 0.
    if multi:
        if d.hasattr("text_direction") and (d.text_direction.z or not d.text_direction.magnitude
                                            or not isfinite(d.text_direction.magnitude)):
            raise Unverified("invalid_text_direction")
        angle = radians(entity.get_rotation())
        if d.attachment_point not in range(1, 10) or d.line_spacing_style not in (1, 2):
            raise Unverified("unsupported_mtext_placement")
        spacing = (5/3)*h*d.line_spacing_factor
        column_width = d.width or 0.
        advance = max(span)*sx
        if (not isfinite(spacing) or spacing <= 0 or not isfinite(column_width)
                or column_width < 0 or not isfinite(advance)):
            raise Unverified("invalid_text_dimensions")
        width = column_width or advance
        if advance > width + 1e-9*h:
            raise Unverified("wrap_required", line_advance=advance, width=width)
    else:
        alignment, position, end = entity.get_placement()
        if position.z or d.text_generation_flag & ~6 or not 0 < d.width or abs(d.oblique) >= 90:
            raise Unverified("unsupported_text_transform")
        if alignment in (TextEntityAlignment.FIT, TextEntityAlignment.ALIGNED):
            if end is None or end.z or end.isclose(position) or not span[0] or d.width != 1:
                raise Unverified("invalid_stretch")
            angle = (end-position).angle
            sx = (end-position).magnitude/span[0]
            if alignment == TextEntityAlignment.ALIGNED:
                sy = sx
                h = face.cap*sy
            position = position.lerp(end)
        else:
            angle = radians(d.rotation)
            sx *= d.width
        width = span[0]*sx
        shear = tan(radians(d.oblique))
        mx, my = (-1 if entity.is_backward else 1), (-1 if entity.is_upside_down else 1)
    if (not all(map(isfinite, (sx, sy, h, width, angle, shear, position.x, position.y)))
            or min(sx, sy) <= 0):
        raise Unverified("nonfinite_transform")
    descent = face.descent*sy
    delta = (len(rows)-1)*spacing
    if valign == 0:
        baseline = 0.
    elif valign == 1:
        baseline = delta+descent
    elif valign == 3:
        baseline = -h
    elif multi or valign == 4:
        baseline = (delta-face.x_height*sy)/2
    else:
        baseline = -h/2
    co, si = cos(angle), sin(angle)

    def world(x, y):
        return position.x+mx*x*co-my*y*si, position.y+mx*x*si+my*y*co

    # ezdxf's TextLine shears at the baseline, then shifts and reflects.
    matrix = (mx*co*sx, mx*si*sx, (mx*co*shear-my*si)*sy, (mx*si*shear+my*co)*sy)
    left = -halign*width/2
    bottom, top = -delta-descent, h
    quad = tuple(world(x+y*shear, baseline+y) for x, y in
                 ((left, bottom), (left+width, bottom), (left+width, top), (left, top)))
    glyphs = []
    offset = 0
    for i, row in enumerate(rows):
        x, y = world(-halign*span[i]*sx/2, baseline-i*spacing)
        cursor = 0
        for j, c in enumerate(row):
            bounds = face.box(c, matrix)
            if bounds is not None:
                ox = x + cursor*matrix[0] - face.base*matrix[2]
                oy = y + cursor*matrix[1] - face.base*matrix[3]
                glyphs.append(_Glyph(offset+j, c, (ox, oy), translated(bounds, ox, oy)))
            cursor += face.advance(c)
        offset += len(row)+1
    if not glyphs:
        raise Unverified("no_ink")
    ink = union(g.box for g in glyphs)
    if not all(isfinite(n) for p in quad for n in p) or not all(map(isfinite, ink)):
        raise Unverified("nonfinite_placement")
    if (max(map(ulp, ink)) > h*1e-5 or max(map(abs, ink)) >= 1e140 or h < 1e-120
            or max(abs(n) for p in quad for n in p) >= 1e140):
        raise Unverified("insufficient_coordinate_precision")
    return _Label(entity.dxf.handle, face, matrix, quad, ink, glyphs, h)


class _Limit(Exception):
    pass


def _depth(a, b):
    return min(min(a[2], b[2])-max(a[0], b[0]), min(a[3], b[3])-max(a[1], b[1]))


def _review(left, right, tolerance, counts, spend):
    """One certificate suffices per entity pair. Do not count overlapping boxes as ink."""
    depth = _depth(left.bounds, right.bounds)
    pair = {"handles": [left.handle, right.handle], "cell_overlap": quad_intersects(left.quad, right.quad),
            "outline_bounds_overlap": depth > 0, "glyph_bounds_overlap": False,
            "ink_state": "separate_bounds"}
    if depth < 0:
        return pair
    flip = len(left.glyphs) > len(right.glyphs)
    a, b = (right, left) if flip else (left, right)
    eps = max(tolerance, min(a.height, b.height)*1e-8,
              16*max(map(ulp, (*a.bounds, *b.bounds))))
    ambiguous = False
    pair["ink_state"] = "separate_glyph_bounds"
    for ga in a.glyphs:
        spend(1)
        for gb in b.query(ga.box):
            counts["glyph_candidates"] += 1
            spend(1)
            shared = _depth(ga.box, gb.box)
            if shared > 0:
                pair["glyph_bounds_overlap"] = True
            if shared <= 2*eps:
                ambiguous = True
                continue
            low, high = max(ga.box[1], gb.box[1]), min(ga.box[3], gb.box[3])
            counts["contour_checks"] += 1
            spend(len(a.face.outline(ga.char)) + len(b.face.outline(gb.char)))
            try:
                state, point = intersect(a.segments(ga), b.segments(gb), low, high, eps, spend)
            except ArithmeticError:
                state, point = "uncertain", None
            if point is not None:
                indices = [ga.index, gb.index]
                pair.update(ink_state=state, witness={"xy": list(point), "clearance": eps,
                            "indices": indices[::-1] if flip else indices})
                return pair
            ambiguous |= state == "uncertain"
    if ambiguous:
        pair["ink_state"] = "uncertain"
    elif pair["glyph_bounds_overlap"]:
        pair["ink_state"] = "separate_ink"
    return pair

_CARRIERS = {"INSERT", "DIMENSION", "MULTILEADER", "MLEADER", "TOLERANCE",
             "ATTDEF", "ATTRIB", "ACAD_TABLE", "ACAD_PROXY_ENTITY"}


def inspect_ink(doc, *, layout="Model", faces=None, tolerance=0., max_texts=5000,
                max_chars=60000, max_pairs=20000, max_work=2_000_000, max_details=500):
    """Review planar top-level TEXT and simple MTEXT in one layout, in drawing units.

    faces may map bare .ttf names to caller-provided, already loaded TTFont objects.
    No lettering is substituted. Costs and omissions are part of the result.
    """
    if not isinstance(layout, str) or layout not in doc.layout_names():
        raise ValueError("Expected an existing DXF layout")
    if type(tolerance) not in (int, float) or not 0 <= tolerance < 1e140:
        raise ValueError("Expected 0 <= tolerance < 1e140 in layout units")
    for value, cap in ((max_texts, 20000), (max_chars, 200000), (max_pairs, 100000),
                       (max_work, 10000000), (max_details, 5000)):
        if type(value) is not int or not 1 <= value <= cap:
            raise ValueError(f"Inspection limits must be integers from 1 to {cap}")
    counts = Counter({k: 0 for k in ("texts", "measured", "unverified", "characters", "positioned_glyphs",
                     "outline_loads", "entity_candidates", "glyph_candidates", "contour_checks",
                     "overlap_witnesses", "uncertain_pairs", "work", "pairs_omitted")})
    report = {"layout": layout, "scope": "top_level_TEXT_MTEXT", "coordinate_units": "layout_units",
              "method": "truetype_quadratic_nonzero", "automatic_substitution": False,
              "placement": "A_x_p_metrics_hmtx_no_shaping_or_kerning",
              "review_required": True, "drawing_accepted": False, "entities": [], "unverified": [],
              "limits_hit": [], "tolerance": tolerance}
    excluded, carriers = Counter(), Counter()
    labels, broad, positive, uncertain, separate = [], [], [], [], []

    def spend(amount):
        if counts["work"]+amount > max_work:
            raise _Limit("max_work")
        counts["work"] += amount

    with ExitStack() as stack:
        resolver = Fonts(stack, faces, spend)
        for entity in doc.layouts.get(layout):
            kind = entity.dxftype()
            if kind not in ("TEXT", "MTEXT"):
                if kind in _CARRIERS:
                    carriers[kind] += 1
                continue
            if counts["texts"] >= max_texts:
                report["limits_hit"].append("max_texts")
                break
            counts["texts"] += 1
            d = entity.dxf
            meta = {"handle": d.handle, "type": kind}
            if not isinstance(d.text, str):
                report["unverified"].append({**meta, "reason": "malformed_text_or_glyph"})
                continue
            if counts["characters"] + len(d.text) > max_chars:
                report["limits_hit"].append("max_chars")
                report["unverified"].append({**meta, "reason": "character_budget"})
                break
            counts["characters"] += len(d.text)
            try:
                if d.layer not in doc.layers:
                    raise Unverified("missing_layer")
                layer = doc.layers.get(d.layer)
                if (d.invisible or layer.is_off() or layer.is_frozen() or not layer.dxf.plot
                        or d.layer.casefold() == "defpoints"):
                    excluded["hidden_or_nonplot"] += 1
                    continue
                if not d.text.strip():
                    excluded["no_ink"] += 1
                    continue
                face = resolver.resolve(doc, entity)
                rows = _lines(entity, face)
                label = _place(entity, face, rows)
            except _Limit as exc:
                report["limits_hit"].append(str(exc))
                report["unverified"].append({**meta, "reason": "outline_budget"})
                break
            except Unverified as exc:
                if exc.reason == "no_ink":
                    excluded["no_ink"] += 1
                    continue
                report["unverified"].append({**meta, "reason": exc.reason, **exc.evidence})
                continue
            except (LookupError, TypeError, ValueError, ArithmeticError, TTLibError, RecursionError):
                report["unverified"].append({**meta, "reason": "malformed_text_or_glyph"})
                continue
            counts["positioned_glyphs"] += len(label.glyphs)
            counts["measured"] += 1
            labels.append(label)
            broad.append(union([label.bounds, *[(*p, *p) for p in label.quad]]))
            report["entities"].append({**meta, "font": face.name, "font_source": face.source,
                     "cell_quad": [list(p) for p in label.quad], "outline_bounds": list(label.bounds),
                     "glyphs": len(label.glyphs), "lines": len(rows), "cap_height": label.height})

        for i, j in candidate_pairs(broad if "max_work" not in report["limits_hit"] else []):
            if counts["entity_candidates"] >= max_pairs:
                report["limits_hit"].append("max_pairs")
                break
            counts["entity_candidates"] += 1
            i, j = min(i, j), max(i, j)
            try:
                pair = _review(labels[i], labels[j], tolerance, counts, spend)
            except _Limit as exc:
                report["limits_hit"].append(str(exc))
                report["interrupted_pair"] = [labels[i].handle, labels[j].handle]
                counts["uncertain_pairs"] += 1
                break
            if pair["ink_state"] == "overlap_witness":
                counts["overlap_witnesses"] += 1
                group = positive
            elif pair["ink_state"] == "uncertain":
                counts["uncertain_pairs"] += 1
                group = uncertain
            else:
                group = separate
            if len(group) < max_details:
                group.append(pair)
        counts["outline_loads"] = sum(f.draws for f in resolver.loaded.values())
    report["pairs"] = (positive+uncertain+separate)[:max_details]
    counts["pairs_omitted"] = counts["entity_candidates"]-len(report["pairs"])
    counts["unverified"] = len(report["unverified"])
    report.update(counts=dict(counts), skipped=dict(excluded), out_of_scope=dict(carriers),
                  truncated=bool(report["limits_hit"]), details_truncated=bool(counts["pairs_omitted"]))
    return report

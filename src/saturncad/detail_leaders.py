"""Bounded, review-only projections of native multileader display primitives."""
import math

import ezdxf

from .detail_views_geometry import Shape, Span
from .detail_views_paths import _point, spline_shape


def leader_shape(e, scale, tol, spend):
    """Use explicit arrow outlines and virtual linework, never a tip-to-text chord.

    Even an inside result still needs a plot check for font metrics, line
    weight, resolved color and any difference in native curve interpolation.
    """
    d, ctx = e.dxf, e.context
    if (d.leader_type not in (1, 2) or d.content_type != 2 or not ctx.mtext
            or d.is_annotative or d.has_text_frame or e.arrow_heads
            or d.arrow_head_handle or not (0 < len(ctx.leaders) <= 32)
            or not e.doc or "_CLOSEDFILLED" not in e.doc.blocks
            or e.doc.entitydb.get(d.text_style_handle) is None
            or e.doc.entitydb.get(d.style_handle) is None
            or not ctx.mtext.default_content or ctx.mtext.has_bg_fill
            or tuple(ctx.mtext.extrusion) != (0., 0., 1.)):
        raise ValueError("unsupported_leader_style")
    arrow = e.doc.blocks.get("_CLOSEDFILLED")
    if (len(arrow) != 1 or arrow[0].dxftype() != "SOLID"
            or arrow[0].dxf.layer != "0" or arrow[0].dxf.invisible):
        raise ValueError("unverified_arrow_block")
    if not all(math.isfinite(v) and v > 0 for v in (ctx.arrow_head_size, ctx.char_height,
                                                    ctx.scale, d.arrow_head_size)):
        raise ValueError("invalid_leader_metrics")
    anchor = _point(ctx.mtext.insert, scale, tol)
    tips = []
    for group in ctx.leaders:
        if (group.breaks or not group.has_last_leader_line
                or not (0 < len(group.lines) <= 32-len(tips))):
            raise ValueError("unsupported_leader_group")
        _point(group.last_leader_point, scale, tol)
        for line in group.lines:
            if line.breaks or not (1 <= len(line.vertices) <= 64):
                raise ValueError("unresolved_leader_vertices")
            spend(len(line.vertices)**(3 if d.leader_type == 2 else 1))
            pts = [_point(p, scale, tol) for p in line.vertices]
            if any(a == b for a, b in zip(pts, pts[1:])):
                raise ValueError("repeated_leader_vertices")
            tips.append(pts[0])

    spans = []
    labels = strokes = 0
    branches = len(tips)
    try:
        for piece in e.copy().virtual_entities():
            spend(1)
            kind, v = piece.dxftype(), piece.dxf
            if v.layer != d.layer or v.invisible:
                raise ValueError("unsupported_leader_visibility")
            if kind == "MTEXT":
                if _point(v.insert, scale, tol).distance(anchor) > tol:
                    raise ValueError("unverified_leader_text_position")
                spans.append(Span((anchor, anchor)))
                labels += 1
            elif kind == "INSERT" and v.name.upper() == "_CLOSEDFILLED":
                parts = list(piece.virtual_entities())
                if len(parts) != 1 or parts[0].dxftype() != "SOLID":
                    raise ValueError("missing_arrow_outline")
                vertices = [_point(p, scale, tol) for p in parts[0].vertices()]
                if len(vertices) != 3:
                    raise ValueError("unknown_arrow_shape")
                tip = _point(v.insert, scale, tol)
                hits = [p for p in tips if p.distance(tip) <= tol]
                if len(hits) != 1 or all(tip.distance(p) > tol for p in vertices):
                    raise ValueError("unpaired_leader_tip")
                tips.remove(hits[0])
                spans.extend(Span((a, b)) for a, b in zip(vertices, vertices[1:]+vertices[:1]))
            elif kind == "LINE" and d.leader_type == 1:
                spans.append(Span(tuple(_point(p, scale, tol) for p in (v.start, v.end))))
                strokes += 1
            elif kind == "SPLINE" and d.leader_type == 2:
                spans.extend(spline_shape(piece, scale, tol, spend).spans)
                strokes += 1
            else:
                raise ValueError("unsupported_leader_primitive")
    except (ezdxf.DXFError, AttributeError, IndexError, KeyError, TypeError, AssertionError) as exc:
        raise ValueError("unresolved_leader_projection") from exc
    if tips or labels != 1 or strokes < branches:
        raise ValueError("incomplete_leader_projection")
    points = tuple(p for span in spans for p in (span.control[0],span.control[-1]))
    return Shape(points, spans=tuple(spans), range_proof="leader_virtual_strokes_text_anchor")

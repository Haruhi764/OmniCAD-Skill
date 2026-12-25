"""Read paper geometry, view transforms and layer masks without rendering a DXF."""
from __future__ import annotations

from dataclasses import dataclass
import math
import re

from ezdxf.lldxf import const
from ezdxf.math import ConstructionArc, Vec2, bulge_to_arc

from .detail_views_geometry import Region, Shape, box, contains
from .detail_views_paths import edge_spans, ellipse_shape, hatch_boundary, spline_shape
from .semantics_witness import FIELDS
from .spatial import BoxIndex
from .topology_entities import arc as circular_edge, bulged


def _valid(*values):
    return all(math.isfinite(x) and abs(x) <= 1e100 for x in values)


def _positive(*values):
    return _valid(*values) and all(x > 1e-100 for x in values)


def layers(doc):
    result = {}
    for layer in doc.layers:
        reasons = []
        if layer.is_off():
            reasons.append("layer_off")
        if layer.is_frozen():
            reasons.append("layer_frozen")
        if not layer.dxf.plot or layer.dxf.name.casefold() == "defpoints":
            reasons.append("nonplot_layer")
        result[layer.dxf.name.casefold()] = reasons
    return result


def masks(entity, table):
    result = list(table.get(entity.dxf.layer.casefold(), ["unknown_layer"]))
    if entity.dxf.invisible:
        result.append("entity_invisible")
    return result


def _flat_polyline(e, scale, tol, limit, allow_arcs=False):
    if not 2 <= len(e) <= limit:
        raise ValueError("polyline_vertex_limit")
    if ((e.has_arc and not allow_arcs) or e.has_width or abs(e.dxf.elevation * scale) > tol
            or tuple(e.dxf.extrusion) != (0., 0., 1.)):
        raise ValueError("unsupported_polyline")
    return [Vec2(p) for p in e.get_points("xy")]


def _unmetered(n=1):
    """Bounded standalone conversions have no review counter."""


def model_shape(e, scale, tol, spend=_unmetered):
    """Use complete linework where possible. Never join unrelated witnesses."""
    d, kind = e.dxf, e.dxftype()
    if d.hasattr("extrusion") and tuple(d.extrusion) != (0., 0., 1.):
        raise ValueError("unsupported_extrusion")
    if d.hasattr("thickness") and not abs(d.thickness * scale) <= tol:
        raise ValueError("nonzero_thickness")
    if kind == "HATCH":
        return hatch_boundary(e, scale, tol, spend), "hatch_boundary"
    if kind == "ELLIPSE":
        return ellipse_shape(e, scale, tol, spend), kind
    if kind == "SPLINE":
        return spline_shape(e, scale, tol, spend), kind
    if kind == "MULTILEADER":
        from .detail_leaders import leader_shape
        return leader_shape(e, scale, tol, spend), "leader_strokes_and_text_anchor"
    radius = 0.
    connected = False
    curved = False
    spans = []
    if kind == "LWPOLYLINE":
        points = _flat_polyline(e, scale, tol, 512, allow_arcs=True)
        if e.closed:
            points.append(points[0])
        connected = True
        if e.has_arc:
            curved = True
            spend(len(points))
            for (bulge,), a, b in zip(e.get_points("b"), points[:], points[1:]):
                if bulge:
                    if a == b or not _valid(bulge):
                        raise ValueError("invalid_bulge")
                    c, start, end, r = bulge_to_arc(a, b, bulge)
                    arc = ConstructionArc(c, r, math.degrees(start), math.degrees(end))
                    points.extend(arc.main_axis_points())
                edge = bulged(complex(a.x, a.y), complex(b.x, b.y), bulge)
                spans.extend(edge_spans(edge, scale, tol))
    elif kind == "ARC":
        if not _positive(d.radius) or not _valid(d.start_angle, d.end_angle, *d.center):
            raise ValueError("invalid_arc")
        if (d.end_angle - d.start_angle) % 360 == 0 or abs(d.center.z * scale) > tol:
            raise ValueError("unresolved_arc")
        arc = ConstructionArc(d.center, d.radius, d.start_angle, d.end_angle)
        points = [arc.start_point, arc.end_point, *arc.main_axis_points()]
        edge = circular_edge(d.center, d.radius, d.start_angle, d.end_angle, 1)
        spans.extend(edge_spans(edge, scale, tol))
        curved = True
    elif kind == "LINE":
        points = (d.start, d.end)
        connected = True
    elif kind == "CIRCLE":
        points = (d.center,)
        radius = d.radius * scale
        if not _positive(radius):
            raise ValueError("invalid_circle")
    elif kind == "POINT":
        points = (d.location,)
    elif kind == "DIMENSION" and e.dimtype in FIELDS:
        points = [d.get(k) for k in FIELDS[e.dimtype][1]]
        kind = "dimension_witnesses"
    elif kind in ("TEXT", "MTEXT"):
        points = (e.get_placement()[1] if kind == "TEXT" else d.insert,)
        kind = "text_anchor"
    else:
        raise ValueError("unsupported_" + kind)
    for p in points:
        if (p is None or not _valid(*p) or abs(getattr(p, "z", 0.) * scale) > tol
                or max(math.ulp(p[0] * scale), math.ulp(p[1] * scale)) > tol):
            raise ValueError("unresolved_model_coordinate")
    vertices = tuple(Vec2(p) * scale for p in points)
    corners = ()
    if curved:
        x, y, u, v = box(vertices)
        if x >= u or y >= v:
            raise ValueError("unresolved_curve_extent")
        corners = (Vec2(x, y), Vec2(u, y), Vec2(u, v), Vec2(x, v))
    return Shape(vertices, radius, connected, corners, tuple(spans)), kind


@dataclass
class Paper:
    factor: float
    origin: Vec2
    media: tuple
    printable: tuple
    first: bool

    def point(self, p):
        return self.origin + Vec2(p) * self.factor


def paper_layout(layout):
    d = layout.dxf
    if d.plot_paper_units not in (0, 1) or d.plot_type != 5 or d.plot_rotation != 0:
        raise ValueError("unsupported_plot_setup")
    flags = d.plot_layout_flags
    if flags & (layout.PLOT_CENTERED | layout.PLOT_HIDDEN):
        raise ValueError("unsupported_plot_flags")
    num, den = d.scale_numerator, d.scale_denominator
    if not _positive(num, den, d.paper_width, d.paper_height):
        raise ValueError("invalid_page_scale_or_size")
    if flags & layout.USE_STANDARD_SCALE:
        standard = const.STD_SCALES.get(d.standard_scale_type)
        if not standard or not math.isclose(standard[0] / standard[1], num / den, rel_tol=1e-10):
            raise ValueError("unresolved_standard_or_fit_scale")
    factor = (25.4 if d.plot_paper_units == 0 else 1.) * num / den
    origin = Vec2(d.left_margin + d.plot_origin_x_offset, d.bottom_margin + d.plot_origin_y_offset)
    media = (0., 0., d.paper_width, d.paper_height)
    printable = (d.left_margin, d.bottom_margin, d.paper_width - d.right_margin,
                 d.paper_height - d.top_margin)
    if (not _positive(factor) or not _valid(*origin, *printable) or not contains(media, printable, 0.)
            or printable[0] >= printable[2] or printable[1] >= printable[3]):
        raise ValueError("invalid_margins_or_origin")
    return Paper(factor, origin, media, printable, bool(flags & layout.DRAW_VIEWPORTS_FIRST))


@dataclass
class View:
    info: dict
    paper: Paper
    clip: Region
    model_clip: Region
    center: Vec2
    model_center: Vec2
    ratio: float
    twist: float
    frozen: frozenset
    overlays: object

    def project(self, p):
        return self.center + (p - self.model_center).rotate_deg(self.twist) * self.ratio


def _boundary(vp, entities, paper, rect, tol):
    d = vp.dxf
    handle = d.clipping_boundary_handle
    active = bool(d.flags & const.VSF_NON_RECTANGULAR_CLIPPING)
    if not active:
        if handle and handle != "0":
            raise ValueError("inconsistent_clip_flag")
        return rect, "rectangle"
    edge = entities.get(handle)
    if edge is None:
        raise ValueError("missing_or_foreign_clip_boundary")
    if edge.dxftype() == "CIRCLE":
        c = edge.dxf
        if (tuple(c.extrusion) != (0., 0., 1.) or abs(c.center.z * paper.factor) > tol
                or not _positive(c.radius)):
            raise ValueError("unsupported_clip_circle")
        region = Region([paper.point(c.center)], c.radius * paper.factor)
        kind = "circle"
    elif edge.dxftype() == "LWPOLYLINE" and edge.closed:
        region = Region([paper.point(p) for p in _flat_polyline(edge, paper.factor, tol, 65)])
        kind = "convex_polygon"
    else:
        raise ValueError("unsupported_clip_boundary")
    if not contains(rect.bounds, region.bounds, tol):
        raise ValueError("clip_exceeds_viewport_rectangle")
    return region, kind


def read_view(vp, info, paper, entities, overlays, scale, tol):
    d = vp.dxf
    if d.status < 0 or d.id < 2 or d.invisible:
        raise ValueError("indeterminate_viewport_status")
    if "layer_frozen" in info["border_masks"]:
        raise ValueError("frozen_viewport_layer")
    if min(d.width, d.height, d.view_height) <= 0:
        raise ValueError("nonpositive_view_extent")
    if d.flags & (const.VSF_PERSPECTIVE_MODE | const.VSF_FRONT_CLIPPING
                  | const.VSF_BACK_CLIPPING | const.VSF_HIDE_PLOT_MODE) or d.render_mode != 0:
        raise ValueError("unsupported_view_mode")
    if tuple(d.view_direction_vector)[:2] != (0., 0.) or not d.view_direction_vector.z > 0:
        raise ValueError("non_top_view")
    if (not _positive(d.width, d.height, d.view_height)
            or not _valid(*d.center, *d.view_target_point, *d.view_center_point, d.view_twist_angle)):
        raise ValueError("invalid_viewport_geometry")
    center = paper.point(d.center)
    width, height = d.width * paper.factor, d.height * paper.factor
    twist = d.view_twist_angle % 360
    ratio = height / (d.view_height * scale)
    if not _positive(ratio, width, height, d.view_height * scale):
        raise ValueError("unresolved_physical_scale")
    # The target is in WCS, the centre offset is in the twisted DCS.
    target = Vec2(d.view_target_point) * scale
    model_center = target + Vec2(d.view_center_point).rotate_deg(-twist) * scale
    if (max(math.ulp(k) for k in center) > tol or
            max(math.ulp(k) for k in (*target, *model_center)) * ratio > tol):
        raise ValueError("insufficient_coordinate_precision")
    rect = Region.rectangle(center, width, height)
    info.update(twist_deg=twist, center_mm=list(center), size_mm=[width, height],
                model_center_mm=list(model_center), target_mm=list(target),
                scale_denominator=1 / ratio, paper_per_model_mm=ratio)
    clip, kind = _boundary(vp, entities, paper, rect, tol)
    model = clip.transform(lambda p: model_center + (p - center).rotate_deg(-twist) / ratio, 1 / ratio)
    info.update(clip=kind, bounds_mm=list(clip.bounds), model_bounds_mm=list(model.bounds),
                model_clip_mm=[list(p) for p in model.points])
    if model.radius:
        info["model_clip_radius_mm"] = model.radius
    frozen = frozenset(layer.casefold() for layer in vp.frozen_layers)
    return View(info, paper, clip, model, center, model_center, ratio, twist, frozen, overlays)


_RATIO = re.compile(r"(?<![\d.])(\d{1,9}(?:\.\d{1,9})?)\s*[:：∶]\s*(\d{1,9}(?:\.\d{1,9})?)(?![\d.])")


def _label(e, paper):
    text = e.dxf.text
    if len(text) > 512:
        return None
    pairs = _RATIO.findall(text)
    if len(pairs) != 1:
        return None
    a, b = map(float, pairs[0])
    if not a or not b:
        return None
    anchor = e.get_placement()[1] if e.dxftype() == "TEXT" else e.dxf.insert
    if not _valid(*anchor):
        return None
    return e.dxf.handle, paper.point(anchor), b / a


def _overlay(e, paper, tol):
    if e.dxftype() == "WIPEOUT":
        if not e.dxf.clipping or e.dxf.clip_mode or (e.dxf.flags & 7) != 7 or len(e.boundary_path) > 65:
            raise ValueError("unsupported_wipeout")
        pts = e.boundary_path_wcs()
    elif e.dxftype() == "SOLID":
        pts = e.wcs_vertices()
    elif e.dxftype() == "HATCH":
        # Paper masks are areas. A multiring model boundary must never be
        # flattened into a single polygon and used as an opaque paper mask.
        if (len(e.paths) != 1 or not hasattr(e.paths[0], "vertices") or
                len(e.paths[0].vertices) > 64 or e.paths[0].has_bulge()):
            raise ValueError("unresolved_paper_overlay")
        shape, _ = model_shape(e, paper.factor, tol)
        return Region([p + paper.origin for p in shape.points])
    else:
        raise ValueError("unresolved_paper_overlay")
    if any(abs(p.z * paper.factor) > tol for p in pts):
        raise ValueError("nonplanar_paper_overlay")
    return Region([paper.point(p) for p in pts])


class Overlays:
    """Only a normal paper WIPEOUT drawn after viewports is a definite mask."""

    def __init__(self, entities, table, paper, tol):
        self.labels, self.masks, self.unresolved = [], [], []
        for e in entities.values():
            kind = e.dxftype()
            if kind not in ("WIPEOUT", "SOLID", "HATCH", "IMAGE", "INSERT", "TEXT", "MTEXT"):
                continue
            reasons = masks(e, table)
            if any(r != "unknown_layer" for r in reasons):
                continue
            if kind in ("TEXT", "MTEXT"):
                if not reasons and (label := _label(e, paper)):
                    self.labels.append(label)
                continue
            if kind == "HATCH" and not e.dxf.solid_fill:
                continue
            try:
                region = _overlay(e, paper, tol)
            except ValueError:
                self.unresolved.append(e.dxf.handle)
            else:
                definite = kind == "WIPEOUT" and paper.first and not reasons
                self.masks.append((e.dxf.handle, region, definite))
        self.mask_index = BoxIndex(region.bounds for _, region, _ in self.masks)
        self.label_index = BoxIndex((p.x, p.y, p.x, p.y) for _, p, _ in self.labels)
        self.by_handle = {h: value for h, _, value in self.labels}


class ModelMasks:
    """A model wipeout may overlap a target, but drawing order is unverified."""

    def __init__(self, space, table, scale, tol):
        self.items, self.unresolved = [], []
        model = Paper(scale, Vec2(), (), (), False)
        for e in space:
            if e.dxftype() != "WIPEOUT" or any(r != "unknown_layer" for r in masks(e, table)):
                continue
            layer = e.dxf.layer.casefold()
            try:
                region = _overlay(e, model, tol)
            except ValueError:
                self.unresolved.append((layer, e.dxf.handle))
            else:
                self.items.append((layer, e.dxf.handle, region))
        self.index = BoxIndex(region.bounds for _, _, region in self.items)

    def possible_mask(self, shape, view, review):
        for layer, h in self.unresolved:
            review.spend()
            if layer not in view.frozen:
                return h
        tol = review.tol / view.ratio
        for i in self.index.query(shape.bounds(), tol):
            layer, h, region = self.items[i]
            review.spend(len(region.points) * shape.cost())
            if layer not in view.frozen and region.classify(shape, tol, review.spend) != "outside":
                return h
        return None

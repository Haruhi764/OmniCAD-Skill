"""Read-only, scoped 2-D topology evidence for ezdxf drawings.

See references/topology.md for the report contract and coverage limits.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from math import fsum, sin, sqrt, tau, ulp

from ezdxf.lldxf.const import DXFError
from ezdxf.lldxf.validator import make_table_key

from .topology_entities import Budget, Invalid, Limit, Path, SUPPORTED, Unsupported, paths
from .topology_geometry import box_pairs, contacts, coordinate_key, cross, signature, spacing


# Physical model units only. No inference from display precision, size or paper.
_UNITS = {
    1: ('in', 25.4), 2: ('ft', 304.8), 3: ('mi', 1609344.),
    4: ('mm', 1.), 5: ('cm', 10.), 6: ('m', 1000.), 7: ('km', 1e6),
    8: ('microin', .0000254), 9: ('mil', .0254), 10: ('yd', 914.4),
    11: ('angstrom', 1e-7), 12: ('nm', 1e-6), 13: ('um', .001),
    14: ('dm', 100.), 15: ('dam', 1e4), 16: ('hm', 1e5), 17: ('Gm', 1e12),
    21: ('us-ft', 1200000 / 3937), 22: ('us-in', 100000 / 3937),
    23: ('us-yd', 3600000 / 3937), 24: ('us-mi', 6336000000 / 3937),
}
_IGNORED = frozenset(('TEXT', 'MTEXT', 'ATTRIB', 'ATTDEF', 'LEADER', 'MLEADER',
                      'MULTILEADER', 'DIMENSION', 'ARC_DIMENSION', 'LARGE_RADIAL_DIMENSION',
                      'TOLERANCE', 'POINT', 'VIEWPORT', 'ACAD_TABLE'))


def _positive(value, name):
    if type(value) not in (int, float) or not 1e-120 <= value <= 1e120:
        raise ValueError(f'{name} must be a finite number in [1e-120, 1e120]')
    return float(value)


def _units(doc, model_units, mm_per_unit):
    header = doc.header.get('$INSUNITS', 0)
    code = header if type(header) is int else None
    if model_units is not None and mm_per_unit is not None:
        raise ValueError('Specify only one model unit override')
    if model_units is not None:
        lookup = dict(_UNITS.values())
        if not isinstance(model_units, str) or model_units not in lookup:
            raise ValueError('Unsupported model_units')
        name, scale, source = model_units, lookup[model_units], 'override'
    elif mm_per_unit is not None:
        name, scale, source = 'custom', _positive(mm_per_unit, 'mm_per_unit'), 'override'
    else:
        name, scale = _UNITS.get(code, (None, None))
        source = '$INSUNITS' if scale else 'unknown'
    return dict(insunits=code, model_units=name, mm_per_unit=scale, source=source)


def _selector(values, name, cap):
    if values is None:
        return None
    if isinstance(values, str):
        values = (values,)
    result = set()
    for i, value in enumerate(values):
        if i >= cap or not isinstance(value, str) or not value.strip():
            raise ValueError(f'Invalid or oversized {name}')
        result.add(value.upper() if name == 'handles' else make_table_key(value))
    return result


@dataclass(slots=True)
class _Trace:
    path: Path
    ref: dict
    closed: bool
    boundary: bool

    def at(self, index):
        return dict(self.ref, segment=self.path.edges[index].index)


@dataclass(slots=True)
class _Node:
    trace: _Trace
    end: str
    epsilon: float
    degree: int = 1
    nearest: int = -1
    distance: float = float('inf')

    def ref(self):
        return dict(self.trace.ref, end=self.end)


def _signed_area(edges):
    origin = edges[0].a

    def terms():
        for edge in edges:
            yield cross(edge.a - origin, edge.b - origin)
            t = edge.turn
            if t:
                # Avoid cancellation of theta - sin(theta) at small sweeps.
                diff = t - sin(t) if abs(t) > .01 else t**3 * (1/6 - t*t/120 + t**4/5040)
                yield edge.radius**2 * diff
    return fsum(terms()) / 2


def _position(p, z):
    return [p.real, p.imag, z]


def _at_end(edge, p, eps):
    return abs(edge.turn) != tau and min(abs(p - edge.a), abs(p - edge.b)) <= eps


def _touch(e, f, p, eps):
    if _at_end(e, p, eps) or _at_end(f, p, eps):
        return True
    if e.center is None and f.center is None:
        return False

    def direction(edge):
        if edge.center is None:
            return (edge.b - edge.a) / edge.length
        return 1j * (p - edge.center) / edge.radius

    radius = min(edge.radius for edge in (e, f) if edge.center is not None)
    return abs(cross(direction(e), direction(f))) <= sqrt(8 * eps / radius)


def _expected_join(left, i, right, j, p, eps):
    a, b = left.path.edges[i], right.path.edges[j]
    if left is right:
        if i > j:
            i, j, a, b = j, i, b, a
        if i + 1 == j and max(abs(a.b - p), abs(b.a - p)) <= eps:
            return True
        return ((left.closed or left.path.loop is not None or left.path.closed)
                and i == 0 and j == len(left.path.edges) - 1
                and max(abs(a.a - p), abs(b.b - p)) <= eps)

    def terminal(trace, index, edge):
        if trace.closed or trace.path.loop is not None:
            return False
        return ((index == 0 and abs(edge.a - p) <= eps) or
                (index == len(trace.path.edges) - 1 and abs(edge.b - p) <= eps))

    return terminal(left, i, a) and terminal(right, j, b)


class _Inspection:
    def __init__(self, units, tolerance_mm, layers, handles, boundaries, limits):
        self.scale = units['mm_per_unit']
        self.tol = tolerance_mm / self.scale if self.scale else None
        self.layers, self.handles, self.boundaries = layers, handles, boundaries
        self.limits = limits
        self.budget = Budget(limits['max_segments'])
        self.findings = []
        self.codes, self.severity, self.reasons = Counter(), Counter(), Counter()
        self.ignored, self.skipped = Counter(), Counter()
        self.counts = dict(visited=0, selected=0, inspected=0, paths=0, open_paths=0,
                           closed_paths=0, segments=0, approximate_paths=0,
                           numeric_joins=0, candidate_pairs=0, findings_dropped=0)
        self.resolution = dict(max_ulp_model=0., max_epsilon_mm=0., max_chord_error_mm=0.)
        self.report = dict(
            schema='saturncad.topology.v1', units=units, tolerance_mm=tolerance_mm,
            tolerance_model=self.tol, resolution=self.resolution, limits=limits,
            scope=dict(layout='Model', layers=None if layers is None else sorted(layers),
                       handles=None if handles is None else sorted(handles),
                       boundary_layers=sorted(boundaries), plane='WCS_XY', group_by=['layer', 'z']),
            counts=self.counts, findings=self.findings)
        self.signatures = {}
        self.network = defaultdict(dict)
        self.boundary_paths = defaultdict(list)
        self.blocked_layers = set()

    def emit(self, code, severity, refs=(), *, inferred=False, **data):
        self.codes[code] += 1
        self.severity[severity] += 1
        if len(self.findings) < self.limits['max_findings']:
            self.findings.append(dict(code=code, severity=severity, refs=list(refs),
                                      confidence='inferred' if inferred else 'observed', **data))
        else:
            self.counts['findings_dropped'] += 1
            self.reasons['max_findings'] = 1

    def partial(self, code, refs=(), **data):
        self.reasons[code] += 1
        self.emit(code, 'coverage', refs, **data)

    def finish(self):
        self.counts['segment_budget_used'] = self.budget.used
        self.counts['findings'] = sum(self.codes.values())
        status = ('incomplete' if self.reasons else 'errors' if self.severity['error']
                  else 'review' if self.severity['review'] else 'no_findings')
        self.report.update(status=status, complete=not self.reasons,
                           by_code=dict(self.codes), by_severity=dict(self.severity),
                           coverage=dict(reasons=dict(self.reasons),
                                         ignored_types=dict(self.ignored), skipped_types=dict(self.skipped)))
        return self.report

    def pairs(self, boxes):
        for i, j in box_pairs(boxes):
            if self.counts['candidate_pairs'] >= self.limits['max_candidates']:
                raise Limit('max_candidates')
            self.counts['candidate_pairs'] += 1
            yield i, j

    def intersections(self, traces):
        entries = [(trace, i, e) for trace in traces for i, e in enumerate(trace.path.edges)]
        if len(entries) < 2:
            return
        for k, l in self.pairs([e.box() for _, _, e in entries]):
            left, i, e = entries[k]
            right, j, f = entries[l]
            if left is right and left.path.simple:
                continue
            overlap, points = contacts(e, f)
            eps = max(e.epsilon, f.epsilon)
            for p in points:
                if not overlap and _expected_join(left, i, right, j, p, eps):
                    continue
                prefix = 'self' if left is right else 'boundary'
                event = 'overlap' if overlap else 'touch' if _touch(e, f, p, eps) else 'intersection'
                approximate = bool(left.path.approximation or right.path.approximation)
                uncertain = (overlap and e.center is not None and
                             (e.center != f.center or e.radius != f.radius))
                hard = left.boundary and event != 'touch' and not approximate and not uncertain
                self.emit(f'{prefix}_{event}', 'error' if hard else 'review',
                          [left.at(i), right.at(j)], inferred=approximate or uncertain,
                          at=_position(p, left.path.z), epsilon_mm=eps * self.scale,
                          chord_error_mm=(left.path.approximation + right.path.approximation) * self.scale)

    def add_ends(self, plane, trace):
        edges = trace.path.edges
        nodes = self.network[plane]
        for p, end, edge in ((edges[0].a, 'start', edges[0]), (edges[-1].b, 'end', edges[-1])):
            eps = edge.epsilon if trace.path.computed_ends else 0.
            key = coordinate_key(p)
            node = nodes.get(key)
            if node is not None:
                node.degree += 1
                node.epsilon = max(eps, node.epsilon)
            else:
                nodes[key] = _Node(trace, end, eps)

    def endpoints(self, plane, nodes):
        layer, z = plane
        points, ends = [complex(x, y) for x, y in nodes], list(nodes.values())
        tol = self.tol
        # Resolve trig endpoint roundoff first. Matched vertices must not
        # conceal a gap between two other, still-unmatched endpoints.
        if any(node.epsilon for node in ends):
            boxes = [(p.real - n.epsilon, p.imag - n.epsilon,
                      p.real + n.epsilon, p.imag + n.epsilon) for p, n in zip(points, ends)]
            for i, j in self.pairs(boxes):
                a, b = ends[i], ends[j]
                if abs(points[i] - points[j]) <= max(a.epsilon, b.epsilon):
                    a.degree += 1
                    b.degree += 1
                    self.counts['numeric_joins'] += 1
        free = [i for i, node in enumerate(ends) if node.degree == 1]
        boxes = [(p.real, p.imag, p.real + tol, p.imag + tol) for p in (points[i] for i in free)]
        for u, v in self.pairs(boxes):
            i, j = free[u], free[v]
            a, b = ends[i], ends[j]
            distance = abs(points[i] - points[j])
            if distance > tol:
                continue
            if a.trace is b.trace and len(a.trace.path.edges) == 1:
                edge = a.trace.path.edges[0]
                if abs(edge.turn) <= tau / 2:
                    continue
            if distance < a.distance:
                a.nearest, a.distance = j, distance
            if distance < b.distance:
                b.nearest, b.distance = i, distance

        for i, node in enumerate(ends):
            if layer in self.boundaries and layer not in self.blocked_layers and node.degree != 2:
                code = 'open_boundary' if node.degree == 1 else 'boundary_branch'
                self.emit(code, 'error', [node.ref()], degree=node.degree, at=_position(points[i], z))
            j = node.nearest
            if j <= i or node.degree != 1 or ends[j].degree != 1 or ends[j].nearest != i:
                continue
            eps = max(node.epsilon, ends[j].epsilon,
                      2 * max(spacing(points[i]), spacing(points[j])) + 16 * ulp(node.distance))
            self.emit('micro_gap', 'review', [node.ref(), ends[j].ref()], inferred=True,
                      at=_position(points[i], z), other=_position(points[j], z),
                      distance_model=node.distance, distance_mm=node.distance * self.scale,
                      epsilon_mm=eps * self.scale, sub_resolution=node.distance <= eps)

    def prepare(self, path, ref):
        edges = path.edges
        if not edges:
            raise Invalid('empty_boundary')
        eps = max(e.epsilon for e in edges)
        grid = max(max(spacing(e.a), spacing(e.b)) for e in edges)
        self.resolution['max_ulp_model'] = max(self.resolution['max_ulp_model'], grid)
        self.resolution['max_epsilon_mm'] = max(self.resolution['max_epsilon_mm'], eps * self.scale)
        if eps >= self.tol / 4:
            raise Unsupported('resolution_limit')
        valid = []
        for i, edge in enumerate(edges):
            edge.index = i
            length = edge.length
            if not length:
                if path.approximation:
                    raise Unsupported('curve_resolution')
                self.emit('zero_length', 'error', [dict(ref, segment=i)], at=_position(edge.a, path.z))
                continue
            if (length <= max(edge.epsilon, 1e-135)
                    or (edge.center is not None and (edge.radius <= edge.epsilon or
                        (abs(edge.turn) != tau and abs(edge.a - edge.b) <= edge.epsilon)))):
                raise Unsupported('resolution_limit')
            if edge.center is not None and 2 * edge.radius * sin(edge.turn / 4)**2 <= edge.epsilon:
                # Sagitta below the numerical scale of the support circle.
                raise Unsupported('curve_resolution')
            if not path.approximation:
                if length <= self.tol:
                    self.emit('short_edge', 'review', [dict(ref, segment=i)],
                              length_mm=length * self.scale, at=_position(edge.a, path.z))
                if edge.center is not None and edge.radius <= self.tol:
                    self.emit('small_radius', 'review', [dict(ref, segment=i)],
                              radius_mm=edge.radius * self.scale, at=_position(edge.center, path.z))
            valid.append(edge)
        path.edges = valid
        return bool(valid)

    def trace(self, path, ref, layer):
        self.counts['paths'] += 1
        self.counts['segments'] += len(path.edges)
        ref = dict(ref, z=path.z)
        if path.loop is not None:
            ref['loop'] = path.loop
        if not self.prepare(path, ref):
            return
        if path.approximation:
            self.counts['approximate_paths'] += 1
            self.resolution['max_chord_error_mm'] = path.approximation * self.scale
        edges = path.edges
        boundary = path.loop is not None or layer in self.boundaries
        continuous = True
        closed = edges[0].a == edges[-1].b
        if path.loop is not None or path.closed:
            for i, prev in enumerate(edges):
                nxt = edges[(i + 1) % len(edges)]
                dist = abs(prev.b - nxt.a)
                if not dist:
                    continue
                if ((prev.center is not None or nxt.center is not None or path.approximation)
                        and dist <= max(prev.epsilon, nxt.epsilon)):
                    self.counts['numeric_joins'] += 1
                    continue
                continuous = False
                self.emit('boundary_gap', 'error', [dict(ref, segment=prev.index),
                          dict(ref, segment=nxt.index)], at=_position(prev.b, path.z),
                          other=_position(nxt.a, path.z), distance_mm=dist * self.scale,
                          distance_model=dist, within_tolerance=dist <= self.tol)
            closed = continuous
        if path.closed is False and closed:
            self.emit('closure_flag', 'review', [ref], at=_position(edges[0].a, path.z))
        self.counts['closed_paths' if closed else 'open_paths'] += 1
        trace = _Trace(path, ref, closed, boundary)
        plane = (layer, path.z)
        group = (plane, ref['handle'] if path.loop is not None else None)

        if continuous:
            sampled = bool(path.approximation and path.key is None)
            key = group, sampled, path.key if path.key is not None else signature(edges, closed)
            previous = self.signatures.setdefault(key, ref)
            if previous is not ref:
                self.emit('duplicate', 'review', [previous, ref], inferred=sampled)
            if closed and not path.approximation and len(edges) > 1:
                area = _signed_area(edges)
                noise = fsum(e.epsilon * e.length for e in edges)
                if abs(area) <= noise:
                    # A bow tie can cancel algebraically without collapsing.
                    self.emit('near_zero_signed_area', 'review', [ref],
                              signed_area_model2=area, noise_model2=noise)

        if boundary:
            self.boundary_paths[group].append(trace)
        elif len(edges) > 1 and not path.simple:
            self.intersections([trace])
        if not closed and path.loop is None and not path.closed:
            self.add_ends(plane, trace)

    def run(self, doc):
        if not self.scale:
            self.partial('unknown_units')
            return
        found_layers, found_handles, geometric_layers = set(), set(), set()
        for entity in doc.modelspace():
            if self.counts['visited'] >= self.limits['max_entities']:
                raise Limit('max_entities')
            self.counts['visited'] += 1
            layer, handle = entity.dxf.layer, entity.dxf.handle
            if not isinstance(layer, str) or not isinstance(handle, str):
                self.partial('missing_identity')
                continue
            name = make_table_key(layer)
            if ((self.layers is not None and name not in self.layers)
                    or (self.handles is not None and handle.upper() not in self.handles)):
                continue
            found_layers.add(name)
            found_handles.add(handle.upper())
            self.counts['selected'] += 1
            kind = entity.dxftype()
            if kind in _IGNORED:
                self.ignored[kind] += 1
                continue
            ref = dict(handle=handle, type=kind, layer=layer)
            try:
                if kind not in SUPPORTED:
                    raise Unsupported('unsupported_type')
                geometric_layers.add(name)
                for path in paths(entity, self.budget, self.tol):
                    self.trace(path, ref, name)
                self.counts['inspected'] += 1
            except Invalid as exc:
                self.emit(str(exc), 'error', [ref])
                self.skipped[kind] += 1
                self.reasons['invalid_geometry'] += 1
                self.blocked_layers.add(name)
            except Unsupported as exc:
                self.partial(str(exc), [ref])
                self.skipped[kind] += 1
                self.blocked_layers.add(name)
            except (DXFError, ValueError, ArithmeticError, IndexError, TypeError, AttributeError):
                self.partial('unreadable_geometry', [ref])
                self.skipped[kind] += 1
                self.blocked_layers.add(name)

        if (not self.counts['selected'] or (self.layers or set()) - found_layers
                or (self.handles or set()) - found_handles or self.boundaries - geometric_layers):
            self.partial('unmatched_scope')
        if not self.counts['inspected'] and not self.skipped:
            self.partial('no_geometry')
        for traces in self.boundary_paths.values():
            self.intersections(traces)
        for plane, nodes in self.network.items():
            if plane[0] in self.blocked_layers:
                self.partial('endpoint_scope_incomplete', layer=plane[0])
            self.endpoints(plane, nodes)


def inspect_topology(doc, *, tolerance_mm=0.01, model_units=None, mm_per_unit=None,
                     layers=None, handles=None, boundary_layers=(),
                     max_entities=100_000, max_segments=200_000,
                     max_candidates=500_000, max_findings=1_000):
    """Return JSON-safe, scoped topology observations. Does not edit or audit doc.

    Supply a reopened ezdxf drawing. Layers and handles are intersected. A layer
    in boundary_layers explicitly requests a closed, non-branching network in
    the selected subset. HATCH loops are always inspected independently of their
    source geometry. Only endpoints of otherwise open paths suggest micro-gaps.
    """
    limits = dict(max_entities=max_entities, max_segments=max_segments,
                  max_candidates=max_candidates, max_findings=max_findings)
    if any(type(n) is not int or n <= 0 for n in limits.values()):
        raise ValueError('Inspection limits must be positive integers')
    tolerance_mm = _positive(tolerance_mm, 'tolerance_mm')
    units = _units(doc, model_units, mm_per_unit)
    if units['mm_per_unit']:
        _positive(tolerance_mm / units['mm_per_unit'], 'model tolerance')
    inspection = _Inspection(units, tolerance_mm,
                             _selector(layers, 'layers', max_entities),
                             _selector(handles, 'handles', max_entities),
                             _selector(boundary_layers, 'boundary_layers', max_entities) or set(),
                             limits)
    try:
        inspection.run(doc)
    except Limit as exc:
        inspection.partial(str(exc))
    return inspection.finish()

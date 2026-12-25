"""Geometry-only, read-only opening candidates for an ezdxf model space."""
from __future__ import annotations

from collections import Counter, defaultdict
from math import isfinite
from numbers import Real

from .openings_geometry import LIMITS, MAX_SPAN, MIN_DEPTH, Work, angle, handles, point, read_planes, refs
from .openings_swing import swings
from .openings_walls import profile, rails, strips, wall_geometry, wall_parameters
from .semantics import impact_for
from .topology_entities import Limit
from .units import INSUNITS, MM


def _positive(value, name):
    if (isinstance(value, bool) or not isinstance(value, Real)
            or not 1e-100 <= value <= 1e100 or not isfinite(value)):
        raise ValueError(f'{name} must be a positive finite physical scale')
    return float(value)


def _token(lines):
    return tuple(sorted((line.refs[0], line.refs[-1]) for line in lines))


def _key(refs_):
    return '-'.join(f'{h}.{i}' for h, i in sorted(set(refs_)))


def _emit(features, key, *, kind, members, support, confidence, evidence, parameters, uncertainties):
    ident = f'{kind}:{key}'
    if ident in features:
        return ident
    if len(features) >= LIMITS['features']:
        raise Limit('features')
    features[ident] = dict(id=ident, kind=kind, members=sorted(set(members)),
                           support=sorted(set(support) - set(members)), confidence=confidence,
                           evidence=evidence, parameters=parameters, uncertainties=uncertainties)
    return ident


class _Plan:
    def __init__(self, plane, features):
        self.plane = plane
        self.features = features
        self.occupied = set()
        self.links = defaultdict(set)
        self.walls = {}
        self.linked_faces = set()
        self.glazing = set()
        self.standalone = {}
        self.mates = Counter()
        self.seen_bands = set()

    @staticmethod
    def _stamp(wall):
        if wall.faces:
            return _token([end.line for f in wall.faces for end in (f.left, f.right)])
        return _token([line for line in wall.caps if line])

    def link(self, wall, feature_id):
        self.occupied.add(self._stamp(wall))
        if not wall.paired or wall.through:
            return
        for first, second in wall.sides():
            key = _token([first, second])
            self.walls[key] = (first, second)
            self.links[key].add(feature_id)
            self.linked_faces.update(first.refs)
            self.linked_faces.update(second.refs)

    def doors(self):
        for proposal in swings(self.plane):
            wall = proposal.wall
            row = proposal.output(self.plane)
            if proposal.qualifies and self._stamp(wall) in self.occupied:
                # Retain competing swings but never count the same cut twice.
                row.update(kind='swing_candidate', confidence='low')
                row['uncertainties'].append('opening_already_claimed')
            ident = _emit(self.features, _key(leaf.arc.ref for leaf in proposal.leaves), **row)
            if row['kind'] == 'door_opening':
                self.link(wall, ident)

    def band(self, wall, *, gap):
        plane = self.plane
        if not wall.paired and not (all(wall.caps) and wall.through):
            return
        stamp = self._stamp(wall)
        if stamp in self.occupied:
            return
        width = abs(wall.b - wall.a)
        depth = wall.depth
        if width < max(150., 1.15 * depth):
            return
        if wall.faces and any(max(line.length for line in side) < .55 * depth for side in wall.sides()):
            return
        band = rails(plane, wall)
        lines = [line for _, line in band]
        clear = wall.paired and not wall.through
        visible = len(lines) >= 2
        framed_single = len(lines) == 1 and all(wall.caps)
        if not clear and not (visible and all(wall.caps)):
            return
        if not gap and not (visible or framed_single):
            return
        params = dict(z_mm=plane.z, direction_deg=angle(wall.b - wall.a),
                      stations_mm=[point(wall.a), point(wall.b)],
                      rail_count=len(lines), rails=[refs([line]) for line in lines],
                      rail_offsets_mm=[y for y, _ in band], **wall.describe())
        evidence = []
        doubts = []
        if clear:
            evidence.extend(['outward_material_both_ends', 'two_interrupted_face_pairs'])
        else:
            doubts.append('unbroken_stroke_across_span')
        if all(wall.caps):
            evidence.append('two_transverse_returns')
        if visible or framed_single:
            tag = _token(lines)
            if tag in self.seen_bands:
                return
            self.seen_bands.add(tag)
            evidence.append('parallel_inner_rails' if visible else 'single_inner_stroke')
            kind = 'window_band' if visible and clear else 'band_candidate'
            confidence = 'medium' if kind == 'window_band' else 'low'
            doubts.append('glazing_or_other_infill')
            if not visible:
                doubts.append('single_stroke_may_be_centerline')
            if not clear:
                doubts.append('wall_cut_unverified')
            members, support = handles(lines), wall.support()
            token = _key(ref for line in lines for ref in (line.refs[0], line.refs[-1]))
            for line in lines:
                self.glazing.update(line.refs)
        else:
            kind, confidence = 'wall_gap', 'low'
            doubts.append('unclassified_break_or_separate_objects')
            side_lines = [e.line for face in wall.faces for e in (face.left, face.right)]
            members, support = handles(side_lines), wall.support()
            token = _key(ref for line in side_lines for ref in (line.refs[0], line.refs[-1]))
        ident = _emit(self.features, token, kind=kind, members=members, support=support,
                      evidence=evidence, uncertainties=doubts, parameters=params,
                      confidence=confidence)
        self.link(wall, ident)

    def scan_strips(self):
        plane = self.plane
        tried = set()
        for line, other, offset, aligned in strips(plane):
            depth, length = abs(offset), line.length
            # Two rails can be present even when the wall faces run straight
            # through (symbol overlay). Require a separate pair of returns.
            if (aligned and line not in tried and length <= MAX_SPAN and
                    length >= max(220., 1.15 * depth)):
                tried.add(line)
                self.band(profile(plane, line.a, line.b), gap=False)
            if depth < MIN_DEPTH - plane.tol or length < 2.5 * depth:
                continue
            key = _token([line, other])
            self.mates[line] += 1
            self.mates[other] += 1
            if key in self.walls:
                continue
            if len(self.standalone) >= LIMITS['features']:
                raise Limit('wall_pairs')
            self.standalone[key] = (line, other)

    def publish_wall(self, key, first, second):
        plane = self.plane
        linked = sorted(self.links.get(key, ()))
        a, b, shift = wall_geometry(first, second)
        length, depth = abs(b-a), abs(shift)
        if length <= plane.tol:
            return
        caps = [line for line in (plane.connecting(a, a+shift), plane.connecting(b, b+shift)) if line]
        if not linked:
            if any(ref in self.glazing or ref in self.linked_faces
                   for line in (first, second) for ref in line.refs):
                return
            if len(caps) < 2 and max(self.mates[first], self.mates[second]) > 1:
                return
            if length < (2.5 if len(caps) == 2 else 5. if caps else 12.) * depth:
                return
        params = wall_parameters(first, second, plane.z)
        params.update(linked_openings=linked, end_returns=refs(caps))
        evidence = ['parallel_continuous_faces']
        if linked:
            evidence.append('bounds_opening')
        if caps:
            evidence.append('transverse_end_return')
        doubts = ['material_or_role_unverified']
        if not linked:
            doubts.append('isolated_strip_may_be_furniture_or_frame')
        token = _key(ref for line in (first, second) for ref in (line.refs[0], line.refs[-1]))
        _emit(self.features, token, kind='wall_segment', members=handles([first, second]),
              support=handles(caps), confidence='medium' if linked else 'low',
              evidence=evidence, parameters=params, uncertainties=doubts)

    def run(self):
        self.plane.index()
        self.doors()
        for a, b in self.plane.gaps:
            self.band(profile(self.plane, a, b), gap=True)
        self.scan_strips()
        for key, (a, b) in self.walls.items():
            self.publish_wall(key, a, b)
        for key, (a, b) in self.standalone.items():
            if key not in self.walls:
                self.publish_wall(key, a, b)


def infer_openings(doc, *, tolerance_mm, mm_per_unit=None):
    """Return review candidates in the semantics feature format, with lengths in mm.

    No entity names, layer conventions, text, XDATA or business identifiers
    participate. Input is an already reopened ezdxf document. Does not mutate it.
    """
    tol = _positive(tolerance_mm, 'tolerance_mm')
    code = int(doc.units)
    source = 'override' if mm_per_unit is not None else 'INSUNITS'
    if mm_per_unit is None:
        mm_per_unit = {value: MM[unit] for unit, value in INSUNITS.items()}.get(code)
        if mm_per_unit is None:
            raise ValueError('Unknown model units. Supply mm_per_unit explicitly.')
    scale = _positive(mm_per_unit, 'mm_per_unit')
    features = {}
    work = Work()
    planes = read_planes(doc, scale, tol, work)
    if tol > 40.:
        work.limits['coarse_tolerance'] += 1
    else:
        try:
            for plane in planes.values():
                _Plan(plane, features).run()
        except Limit as exc:
            work.limits[str(exc)] += 1

    rows = sorted(features.values(), key=lambda f: f['id'])
    if work.limits:
        for row in rows:
            row['uncertainties'].append('partial_search')
            if row['confidence'] == 'high':
                row['confidence'] = 'medium'
    kinds = Counter(row['kind'] for row in rows)
    doors = [row['parameters']['leaf_count'] for row in rows if row['kind'] == 'door_opening']
    summary = dict(model_entities=work.entities, feature_count=len(rows),
                   by_kind=dict(kinds), by_confidence=dict(Counter(row['confidence'] for row in rows)),
                   single_doors=doors.count(1), double_doors=doors.count(2), door_leaves=sum(doors),
                   linked_wall_segments=sum(bool(row['parameters']['linked_openings'])
                                            for row in rows if row['kind'] == 'wall_segment'),
                   segments=sum(len(p.lines) for p in planes.values()),
                   swing_arcs=sum(len(p.arcs) for p in planes.values()),
                   planes=len(planes), probes=work.probes, ignored=dict(work.ignored),
                   limits=dict(work.limits))
    limitations = ['geometric_candidates_only', 'modelspace_xy_by_elevation',
                   'no_block_expansion', 'no_names_or_role_metadata',
                   'bounded_physical_size_search', 'wall_material_and_glazing_unverified']
    if work.limits:
        limitations.append('partial_search')
    report = dict(schema='saturncad.semantics.v1', detector='saturncad.openings.v1',
                  scope='modelspace_xy', requires_review=True, tolerance_mm=tol,
                  units=dict(insunits=code, mm_per_unit=scale, source=source),
                  summary=summary, features=rows, dependencies=[],
                  limitations=limitations, budgets=dict(LIMITS))
    report['impact'] = impact_for(report, ())
    return report

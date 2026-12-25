"""Test both assignments of the arc endpoints before assigning a door pose."""
from __future__ import annotations

from dataclasses import dataclass
from math import degrees

from .openings_geometry import Arc, Stroke, angle, handles, point, refs
from .openings_walls import Profile, profile
from .topology_geometry import cross, dot


@dataclass(slots=True)
class Leaf:
    arc: Arc
    closed: complex
    opened: complex
    closed_line: Stroke | None
    open_line: Stroke | None

    def lines(self):
        return [line for stroke in (self.closed_line, self.open_line) if stroke for line in stroke.lines]

    def describe(self):
        arc = self.arc
        turn = arc.turn if self.closed == arc.a else -arc.turn
        return dict(arc=dict(handle=arc.ref[0], segment=arc.ref[1]),
                    hinge_mm=point(arc.center), radius_mm=arc.radius,
                    closed_tip_mm=point(self.closed), open_tip_mm=point(self.opened),
                    swing_deg=degrees(turn),
                    closed_edges=refs(self.closed_line.lines) if self.closed_line else [],
                    open_edges=refs(self.open_line.lines) if self.open_line else [],
                    closed_stroke=self.closed_line.mode if self.closed_line else None,
                    open_stroke=self.open_line.mode if self.open_line else None,
                    closed_end_error_mm=self.closed_line.end_error if self.closed_line else None,
                    open_end_error_mm=self.open_line.end_error if self.open_line else None)


@dataclass(slots=True)
class Proposal:
    leaves: tuple
    wall: Profile
    rank: tuple
    qualifies: bool
    meeting: float | None
    ambiguous: bool = False

    def output(self, plane):
        wall, leaves = self.wall, self.leaves
        strokes = [line for leaf in leaves for line in leaf.lines()]
        members = sorted({leaf.arc.ref[0] for leaf in leaves} | set(handles(strokes)))
        evidence = ['bounded_sweep', 'center_as_hinge']
        doubts = ['symbol_use_unverified']
        if wall.faces:
            evidence.append('outward_material_both_ends')
        elif any(wall.nearby):
            doubts.append('only_partial_or_misaligned_wall_ends')
        else:
            doubts.append('no_terminating_wall_evidence')
        if wall.paired:
            evidence.append('two_interrupted_face_pairs' if not wall.through else 'parallel_face_pairs')
        elif wall.faces:
            doubts.append('single_wall_trace')
        if all(wall.caps):
            evidence.append('two_transverse_returns')
        if wall.through:
            doubts.append('unbroken_stroke_across_span')
        if any(leaf.open_line for leaf in leaves):
            evidence.append('drawn_open_radius')
        if any(leaf.closed_line for leaf in leaves):
            evidence.append('drawn_closed_radius')
        modes = {stroke.mode for leaf in leaves for stroke in (leaf.open_line, leaf.closed_line)
                 if stroke}
        if 'outlined' in modes:
            evidence.append('capped_leaf_outline')
        if 'trimmed' in modes:
            doubts.append('shortened_radius_stroke')
        if not all(leaf.open_line for leaf in leaves):
            doubts.append('open_edge_inferred')
        if not all(leaf.closed_line for leaf in leaves):
            doubts.append('closed_edge_inferred')
        if self.ambiguous:
            doubts.append('competing_pose_or_partner')
        if not self.qualifies:
            doubts.append('opening_not_established')
        if not wall.faces:
            doubts.append('pose_assignment_tentative')
        width = abs(wall.b - wall.a)
        if any(abs(e.x) > plane.tol for f in wall.faces for e in (f.left, f.right)):
            doubts.append('hinge_or_leaf_inset')
        if self.meeting is not None:
            evidence.append('opposed_radii_common_meeting')
            if self.meeting > plane.tol:
                doubts.append('meeting_clearance')
            a, b = leaves
            if cross(wall.b - wall.a, a.opened - wall.a) * cross(wall.b - wall.a, b.opened - wall.b) < 0:
                doubts.append('opposite_swing_sides')
        high = (self.qualifies and wall.paired and all(leaf.open_line for leaf in leaves)
                and not self.ambiguous and modes == {'exact'} and 'hinge_or_leaf_inset' not in doubts
                and 'meeting_clearance' not in doubts)
        confidence = 'high' if high else 'medium' if self.qualifies else 'low'
        params = dict(z_mm=plane.z, leaf_count=len(leaves), leaves=[leaf.describe() for leaf in leaves],
                      nominal_span_mm=width, direction_deg=angle(wall.b-wall.a),
                      stations_mm=[point(wall.a), point(wall.b)],
                      meeting_error_mm=self.meeting, **wall.describe())
        if not wall.faces:
            params['nearby_ends'] = [refs([e.line for e in group[:2]]) for group in wall.nearby]
        return dict(kind='door_opening' if self.qualifies else 'swing_candidate',
                    members=members, support=wall.support(), confidence=confidence,
                    evidence=evidence, parameters=params, uncertainties=doubts)


def _proposal(plane, first, partner=None):
    leaves = (first, partner) if partner else (first,)
    x = first.arc.center
    y = partner.arc.center if partner else first.closed
    omit = {ref for leaf in leaves for line in leaf.lines() for ref in line.refs}
    wall = profile(plane, x, y, exclude=omit, inset=True)
    if not any(leaf.lines() for leaf in leaves) and not wall.paired:
        return None
    # A drawn closed stroke alone is compatible with an ordinary wall line.
    # Require independent returns on BOTH faces if an open stroke is missing.
    radial = all(leaf.lines() for leaf in leaves)
    opens = sum(bool(leaf.open_line) for leaf in leaves)
    both_sides = bool(wall.faces) and not wall.through
    exact = all(leaf.open_line and leaf.open_line.mode == 'exact' for leaf in leaves)
    minimum = .55 * wall.depth if wall.paired else min(300., .25 * abs(y - x))
    material = both_sides and all(max(line.length for line in side) >= minimum
                                  for side in wall.sides())
    qualifies = bool(material and radial and (exact or wall.paired))
    meeting = abs(first.closed - partner.closed) if partner else None
    score = (qualifies, both_sides, wall.paired, bool(partner), opens,
             sum(bool(cap) for cap in wall.caps), sum(bool(side) for side in wall.nearby),
             -sum(abs(e.x) for f in wall.faces for e in (f.left, f.right)), -(meeting or 0.))
    return Proposal(leaves, wall, score, qualifies, meeting)


def _leaves(plane, arc):
    line_a = plane.radial(arc.center, arc.a)
    line_b = plane.radial(arc.center, arc.b)
    return (Leaf(arc, arc.a, arc.b, line_a, line_b), Leaf(arc, arc.b, arc.a, line_b, line_a))


def swings(plane):
    """Keep only the best single and double hypothesis per arc; never reuse a leaf."""
    choices = {arc: _leaves(plane, arc) for arc in plane.arcs}
    proposals = []
    for arc, orientations in choices.items():
        single, double = None, None
        for leaf in orientations:
            trial = _proposal(plane, leaf)
            if trial:
                if single is None or trial.rank > single.rank:
                    single = trial
                elif trial.rank == single.rank:
                    single.ambiguous = True
            reach = max(plane.tol, min(25., arc.radius * .025))
            for other, closed, _ in plane.tips.near(leaf.closed, reach):
                if other.ref <= arc.ref:
                    continue
                partner = choices[other][0 if closed == other.a else 1]
                axis = other.center - arc.center
                if not abs(axis):
                    continue
                u = axis / abs(axis)
                v, w = leaf.closed - arc.center, partner.closed - other.center
                if (dot(u, v) <= 0 or dot(u, w) >= 0 or
                        max(abs(cross(u, v)), abs(cross(u, w))) > plane.tol):
                    continue
                if not .35 <= arc.radius / other.radius <= 1 / .35:
                    continue
                trial = _proposal(plane, leaf, partner)
                if trial and (double is None or trial.rank > double.rank):
                    double = trial
                elif trial and trial.rank == double.rank:
                    double.ambiguous = True
        if single:
            proposals.append(single)
        if double:
            proposals.append(double)

    used = set()
    for trial in sorted(proposals, key=lambda p: p.rank, reverse=True):
        if any(leaf.arc.ref in used for leaf in trial.leaves):
            continue
        used.update(leaf.arc.ref for leaf in trial.leaves)
        yield trial

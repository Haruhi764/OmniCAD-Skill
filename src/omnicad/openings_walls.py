"""Local wall-end evidence in an arbitrary orthonormal frame."""
from __future__ import annotations

from dataclasses import dataclass

from .openings_geometry import MAX_DEPTH, MIN_DEPTH, Line, angle, handles, parallel, point, refs
from .topology_geometry import cross, dot


@dataclass(slots=True)
class End:
    line: Line
    x: float                    # longitudinal offset from the proposed jamb
    y: float                    # transverse offset from the opening axis
    tip: complex


@dataclass(slots=True)
class Face:
    left: End
    right: End
    y: float


@dataclass(slots=True)
class Profile:
    a: complex
    b: complex
    faces: tuple
    caps: tuple
    through: tuple
    nearby: tuple

    @property
    def paired(self):
        return len(self.faces) == 2

    @property
    def depth(self):
        if self.paired:
            return self.faces[-1].y - self.faces[0].y
        return self.caps[0].length if all(self.caps) else None

    @property
    def width(self):
        if not self.faces:
            return None
        return sum(abs(f.left.tip - f.right.tip) for f in self.faces) / len(self.faces)

    def sides(self):
        return (tuple(f.left.line for f in self.faces), tuple(f.right.line for f in self.faces))

    def support(self):
        a, b = self.sides()
        near = [end.line for group in self.nearby for end in group] if not self.faces else []
        return handles((*a, *b, *(cap for cap in self.caps if cap), *self.through, *near))

    def describe(self):
        sides = []
        for i, lines in enumerate(self.sides()):
            cap = self.caps[i]
            ends = [f.right if i else f.left for f in self.faces]
            sides.append(dict(terminal_points_mm=[point(e.tip) for e in ends],
                              axial_offsets_mm=[e.x for e in ends], faces=refs(lines),
                              jamb=refs([cap]) if cap else []))
        return dict(boundaries=sides, measured_span_mm=self.width,
                    wall_depth_mm=self.depth, paired_faces=self.paired,
                    opposed_ends=bool(self.faces and not self.through), wall_cut_verified=False,
                    through_segments=refs(self.through))


def _side(plane, p, u, sign, allowance, excluded):
    """Actual outward-going endpoints and bounded transverse returns."""
    tol = plane.tol
    ends, caps = [], {}
    for line, near, far in plane.ends.near(p, MAX_DEPTH + allowance + tol):
        if excluded and any(ref in excluded for ref in line.refs):
            continue
        x, y = dot(near - p, u), cross(u, near - p)
        if abs(x) > allowance + tol or abs(y) > MAX_DEPTH + tol:
            continue
        if parallel(u, line, tol) and sign * dot(far - near, u) >= max(45., 4 * tol):
            ends.append(End(line, x, y, near))
        elif (parallel(1j * u, line, tol) and MIN_DEPTH - tol <= line.length <= MAX_DEPTH + tol):
            top = cross(u, far - p)
            caps[line] = (x, min(y, top), max(y, top))
    # Choose the longest actual continuation for each coincident endpoint.
    chosen = []
    for end in sorted(ends, key=lambda e: (e.y, abs(e.x), -e.line.length, e.line.key())):
        if chosen and abs(end.y - chosen[-1].y) <= tol:
            prev = chosen[-1]
            if (abs(end.x), -end.line.length) < (abs(prev.x), -prev.line.length):
                chosen[-1] = end
        else:
            chosen.append(end)
    return chosen, caps


def _cap(caps, x, bottom, top, tol, work):
    work.charge(len(caps))
    return next((line for line, (a, b, c) in caps.items()
                 if max(abs(a - x), abs(b - bottom), abs(c - top)) <= tol), None)


def _through(plane, a, b, u):
    """Raw unbroken strokes extending beyond BOTH jamb stations."""
    depth, tol = MAX_DEPTH, plane.tol
    mid = (a + b) * .5
    width = abs(b - a)
    found = []
    for line in plane.body.near(mid, depth + tol):
        if not parallel(u, line, tol):
            continue
        lo, hi = sorted((dot(line.a - a, u), dot(line.b - a, u)))
        y = cross(u, line.a - mid)
        if lo < -tol and hi > width + tol and abs(y) <= depth + tol:
            found.append((y, line))
    return found


def profile(plane, a, b, *, exclude=(), inset=False):
    """Match independently terminating faces at two proposed stations."""
    tol, work = plane.tol, plane.work
    width = abs(b - a)
    allowance = min(120., width * .12) if inset else 0.
    u = (b - a) / width
    left, lc = _side(plane, a, u, -1, allowance, exclude)
    right, rc = _side(plane, b, u, 1, allowance, exclude)
    nearby = tuple(tuple(sorted(side, key=lambda e: abs(e.x) + abs(e.y))[:2])
                   for side in (left, right))
    common = []
    for first in left:
        work.charge(len(right))
        for last in right:
            if abs(first.y - last.y) <= tol:
                common.append(Face(first, last, (first.y + last.y) * .5))
    crossing = _through(plane, a, b, u)
    best, winner = None, None
    for i, first in enumerate(common):
        for last in common[i + 1:]:
            work.charge()
            lo, hi = first.y, last.y
            depth = hi - lo
            if not MIN_DEPTH - tol <= depth <= MAX_DEPTH + tol:
                continue
            if lo > tol + min(40., allowance) or hi < -tol - min(40., allowance):
                continue
            if max(abs(first.left.x - last.left.x), abs(first.right.x - last.right.x)) > tol:
                continue
            cap_a = _cap(lc, first.left.x, lo, hi, tol, work)
            cap_b = _cap(rc, first.right.x, lo, hi, tol, work)
            work.charge(len(crossing))
            through = tuple(line for y, line in crossing if min(abs(y-lo), abs(y-hi)) <= tol)
            rank = (not through, int(bool(cap_a)) + int(bool(cap_b)),
                    -max(abs(first.left.x), abs(first.right.x)), -abs(lo + hi), -depth)
            if best is None or rank > best:
                best = rank
                winner = Profile(a, b, (first, last), (cap_a, cap_b), through, nearby)
    if winner:
        return winner
    # A single interrupted trace is weaker evidence than two wall faces.
    if common:
        face = min(common, key=lambda f: (abs(f.y), abs(f.left.x) + abs(f.right.x)))
        if abs(face.y) <= tol + min(140., width * .16):
            through = tuple(line for y, line in crossing if abs(y - face.y) <= tol)
            return Profile(a, b, (face,), (None, None), through, nearby)
    # A narrow framed strip sitting *on* unbroken walls is ambiguous. Never
    # infer removal of material from a pair of framing ticks alone.
    for ca, (x, lo, hi) in lc.items():
        if abs(x) > tol or not lo - tol <= 0 <= hi + tol:
            continue
        cb = _cap(rc, 0., lo, hi, tol, work)
        if not cb:
            continue
        work.charge(len(crossing))
        lines = tuple(line for y, line in crossing if min(abs(y-lo), abs(y-hi)) <= tol)
        if len(lines) >= 2 and any(abs(cross(u, line.a-a) - lo) <= tol for line in lines) and any(
                abs(cross(u, line.a-a) - hi) <= tol for line in lines):
            return Profile(a, b, (), (ca, cb), lines, nearby)
    return Profile(a, b, (), (None, None), (), nearby)


def rails(plane, context):
    """Parallel strokes spanning a proposed strip, with distinct transverse offsets."""
    a, b = context.a, context.b
    width, tol = abs(b - a), plane.tol
    u = (b - a) / width
    if context.paired:
        lo, hi = context.faces[0].y, context.faces[1].y
    elif not context.faces and context.caps[0]:
        cap = context.caps[0]
        lo, hi = sorted((cross(u, cap.a-a), cross(u, cap.b-a)))
    else:
        return []
    allowance = min(120., width * .12)
    candidates = []
    for line, near, far in plane.ends.near(a, MAX_DEPTH + allowance + tol):
        if not parallel(u, line, tol):
            continue
        x, end = dot(near - a, u), dot(far - b, u)
        y = cross(u, near - a)
        if lo + tol < y < hi - tol and -tol <= x <= allowance + tol and -allowance - tol <= end <= tol:
            candidates.append((y, line))
    result = []
    for y, line in sorted(candidates, key=lambda item: (item[0], -item[1].length, item[1].key())):
        if not result or y - result[-1][0] >= max(5., 3 * tol):
            result.append((y, line))
    return result


def strips(plane):
    """Parallel spans, allowing a wall corner setback of one wall depth."""
    tol = plane.tol
    for line in plane.lines + plane.chains:
        if line.length < 150.:
            continue
        u = line.u
        for other, near, far in plane.ends.near(line.a, 1.42 * MAX_DEPTH + 2 * tol):
            if other.refs <= line.refs or not parallel(u, other, tol):
                continue
            if dot(far - near, u) <= 0.:
                continue
            y = cross(u, near - line.a)
            delta = max(abs(dot(near - line.a, u)), abs(dot(far - line.b, u)))
            if (max(tol * 2, 5.) <= abs(y) <= MAX_DEPTH + tol and
                    delta <= abs(y) + tol and min(line.length, other.length) >= 150.):
                yield line, other, y, delta <= tol


def wall_geometry(first, second):
    u = first.u
    y = cross(u, second.a - first.a)
    left, right = sorted((dot(second.a - first.a, u), dot(second.b - first.a, u)))
    a = first.a + u * max(left, 0.)
    b = first.a + u * min(right, first.length)
    shift = u * 1j * y
    return a, b, shift


def wall_parameters(first, second, z):
    a, b, shift = wall_geometry(first, second)
    return dict(centerline_mm=[point(a + shift / 2), point(b + shift / 2)],
                length_mm=abs(b-a), depth_mm=abs(shift), direction_deg=angle(first.u),
                faces=[refs([first]), refs([second])], z_mm=z)

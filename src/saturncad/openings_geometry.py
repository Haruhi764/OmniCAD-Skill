"""Geometry-only input and bounded local searches for plan opening hypotheses."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from math import atan2, degrees, floor, frexp, isfinite, ldexp, pi, ulp

from ezdxf.lldxf.const import DXFError

from .topology_entities import Budget, Invalid, Limit, Unsupported, paths
from .topology_geometry import cross, dot


# Hard work bounds, independent of the caller's drawing tolerance.
LIMITS = dict(entities=80000, segments=160000, probes=3000000,
              local_probes=1536, features=20000, chain_parts=128)
MAX_DEPTH = 650.0
MIN_DEPTH = 50.0
MAX_SPAN = 18000.0


def point(p):
    return [p.real, p.imag]


def angle(u):
    return degrees(atan2(u.imag, u.real)) % 180.


def parallel(u, line, tol):
    return abs(cross(u, line.b - line.a)) <= tol


def handles(lines):
    return sorted({h for line in lines for h, _ in line.refs})


def refs(lines):
    return [dict(handle=h, segment=i) for h, i in sorted({r for line in lines for r in line.refs})]


@dataclass(slots=True, eq=False)
class Line:
    a: complex
    b: complex
    refs: tuple

    @property
    def length(self):
        return abs(self.b - self.a)

    @property
    def u(self):
        return (self.b - self.a) / self.length

    def key(self):
        return self.refs[0]


@dataclass(slots=True, eq=False)
class Arc:
    center: complex
    a: complex
    b: complex
    radius: float
    turn: float
    ref: tuple


@dataclass(slots=True)
class Stroke:
    lines: tuple
    mode: str
    end_error: float


class Work:
    def __init__(self):
        self.probes = 0
        self.entities = 0
        self.budget = Budget(LIMITS['segments'])
        self.ignored, self.limits = Counter(), Counter()

    def charge(self, n=1):
        self.probes += n
        if self.probes > LIMITS['probes']:
            raise Limit('probes')


class Index:
    """Binary sized cells. Objects enter one cell, including very long lines."""
    def __init__(self, work, minimum):
        self.work = work
        self.minimum = minimum
        self.levels = {}
        self.ranges = {}

    def add(self, p, item, reach=0.):
        step = ldexp(1., frexp(max(reach, self.minimum))[1])
        bucket = self.levels.setdefault(step, defaultdict(list))
        self.ranges[step] = max(self.ranges.get(step, 0.), reach)
        bucket[floor(p.real / step), floor(p.imag / step)].append((p, reach, item))

    def near(self, p, radius):
        # Queries are bounded by the minimum scale of this particular index.
        seen = 0
        for step, cells in self.levels.items():
            x, y = floor(p.real / step), floor(p.imag / step)
            distance = 1 if radius + self.ranges[step] <= step else 2
            for i in range(x - distance, x + distance + 1):
                for j in range(y - distance, y + distance + 1):
                    bucket = cells.get((i, j))
                    if not bucket:
                        continue
                    seen += len(bucket)
                    if seen > LIMITS['local_probes']:
                        raise Limit('local_probes')
                    self.work.charge(len(bucket))
                    for origin, reach, value in bucket:
                        if abs(p - origin) <= reach + radius:
                            yield value


def _directions(lines, tol):
    """Collinear chain construction, with an angular seam away from a cluster."""
    data = sorted(((atan2(line.u.imag, line.u.real) % pi, line) for line in lines),
                  key=lambda item: item[0])
    if not data:
        return
    cut = max(range(len(data)), key=lambda i: data[i][0] - data[i-1][0] + (pi if i == 0 else 0))
    data = data[cut:] + [(a + pi, line) for a, line in data[:cut]]
    cluster = []
    for a, line in data:
        if cluster and a - start > min(.001, tol / 100.):
            yield cluster
            cluster = []
        if not cluster:
            start = a
        cluster.append(line)
    yield cluster


def _tracks(lines, tol):
    for group in _directions(lines, tol):
        if len(group) < 2:
            continue
        base = max(group, key=lambda item: item.length)
        origin, u = base.a, base.u
        values = []
        for line in group:
            if not parallel(u, line, tol):
                continue
            x, y = dot(line.a - origin, u), dot(line.b - origin, u)
            offset = cross(u, (line.a - origin) * .5 + (line.b - origin) * .5)
            values.append((offset, min(x, y), max(x, y), line))
        track = []
        for off, a, b, line in sorted(values, key=lambda row: row[0]):
            if track and off - first > tol:
                yield u, track
                track = []
            if not track:
                first = off
            track.append((a, b, line))
        if track:
            yield u, track


def _runs(track, u, tol, work):
    """Merge connected collinear pieces, preserving endpoints of the raw pieces too."""
    part = []
    for lo, hi, line in sorted(track, key=lambda row: (row[0], -row[1], row[2].key())):
        if part and lo > end + tol:
            if len(part) <= LIMITS['chain_parts']:
                yield Line(a, b, tuple(part))
            else:
                work.limits['chain_parts'] += 1
                yield None  # never jump across an omitted chain to infer a break
            part = []
        if part and hi <= end + tol:
            continue
        p, q = (line.a, line.b) if dot(line.u, u) > 0 else (line.b, line.a)
        if not part:
            a = p
        b, end = q, hi
        part.extend(line.refs)
    if part:
        if len(part) <= LIMITS['chain_parts']:
            yield Line(a, b, tuple(part))
        else:
            work.limits['chain_parts'] += 1
            yield None


class Plane:
    def __init__(self, z, tol, work):
        self.z, self.tol, self.work = z, tol, work
        self.lines, self.arcs = [], []
        self.chains, self.gaps = [], []
        self.ends = Index(work, 900.)
        self.body = Index(work, 900.)
        self.tips = Index(work, 100.)

    def index(self):
        for u, track in _tracks(self.lines, self.tol):
            previous = None
            for line in _runs(track, u, self.tol, self.work):
                if line is None:
                    previous = None
                    continue
                if len(line.refs) > 1 and parallel(u, line, self.tol):
                    self.chains.append(line)
                if previous is not None:
                    width = abs(line.a - previous.b)
                    if 150. <= width <= MAX_SPAN and abs(cross(u, line.a - previous.b)) <= self.tol:
                        self.gaps.append((previous.b, line.a))
                previous = line
        for line in self.lines + self.chains:
            self.ends.add(line.a, (line, line.a, line.b))
            self.ends.add(line.b, (line, line.b, line.a))
            # Raw segments alone can prove material running through an opening.
            if len(line.refs) == 1:
                self.body.add((line.a + line.b) * .5, line, line.length * .5)
        for arc in self.arcs:
            self.tips.add(arc.a, (arc, arc.a, arc.b))
            self.tips.add(arc.b, (arc, arc.b, arc.a))

    def connecting(self, a, b):
        for line, p, q in self.ends.near(a, self.tol):
            if abs(q - b) <= self.tol:
                return line
        return None

    def radial(self, hinge, tip):
        """Bounded radius, axially trimmed stroke or two capped leaf faces."""
        tol = self.tol
        radius = abs(tip - hinge)
        u = (tip - hinge) / radius
        allowance = min(65., .075 * radius)
        found, sides = [], []
        for line, p, q in self.ends.near(hinge, 110. + tol):
            err = max(abs(hinge - p), abs(tip - q))
            if err <= tol:
                found.append((err, len(line.refs), line.key(), line))
                continue
            if not parallel(u, line, tol):
                continue
            left, right = dot(p - hinge, u), dot(tip - q, u)
            if min(left, right) < -tol or max(left, right) > allowance:
                continue
            y = cross(u, p - hinge)
            if max(abs(y), abs(cross(u, q - tip))) <= tol:
                found.append((err, len(line.refs), line.key(), line))
            elif abs(y) <= min(55., .08 * radius):
                sides.append((y, p, q, line))
        if found:
            err, _, _, line = min(found, key=lambda item: item[:3])
            return Stroke((line,), 'exact' if err <= tol else 'trimmed', err)
        for y, p, q, first in sides:
            for v, c, d, other in sides:
                self.work.charge()
                if not y < 0 < v or not 12. <= v-y <= 100.:
                    continue
                if max(abs(dot(p - c, u)), abs(dot(q - d, u))) > tol:
                    continue
                start, end = self.connecting(p, c), self.connecting(q, d)
                if start and end:
                    return Stroke((first, other, start, end), 'outlined',
                                  max(abs((p+c)*.5 - hinge), abs((q+d)*.5 - tip)))
        return None


def read_planes(doc, scale, tol, work):
    """Never consult layers, text, block names, extension records or XDATA."""
    planes = {}
    for entity in doc.modelspace():
        if work.entities >= LIMITS['entities']:
            work.limits['entities'] += 1
            break
        work.entities += 1
        kind = entity.dxftype()
        if kind not in ('LINE', 'ARC', 'LWPOLYLINE', 'POLYLINE'):
            work.ignored[kind] += 1
            continue
        handle = entity.dxf.handle
        if not isinstance(handle, str) or not handle:
            work.ignored['missing_handle'] += 1
            continue
        try:
            path = next(paths(entity, work.budget, tol / scale))
            z = path.z * scale
            if not isfinite(z):
                raise Unsupported('coordinate_range')
            if z not in planes:
                planes[z] = Plane(z, tol, work)
            plane = planes[z]
            for i, edge in enumerate(path.edges):
                a, b = edge.a * scale, edge.b * scale
                radius = edge.radius * scale
                bound = max(abs(a), abs(b), radius)
                if not isfinite(bound) or bound > 1e100 or ulp(bound) * 16 > tol:
                    work.limits['resolution'] += 1
                    continue
                if abs(b - a) <= tol:
                    work.ignored['short_or_closed'] += 1
                elif edge.center is None:
                    plane.lines.append(Line(a, b, ((handle, i),)))
                elif (220. - tol <= radius <= 3000. + tol and
                      25. - 1e-9 <= abs(degrees(edge.turn)) <= 155. + 1e-9
                      and radius > 20 * tol):
                    plane.arcs.append(Arc(edge.center * scale, a, b, radius, edge.turn, (handle, i)))
                else:
                    work.ignored['arc_outside_search'] += 1
        except Limit:
            work.limits['segments'] += 1
            break
        except (Unsupported, Invalid) as exc:
            work.ignored[str(exc)] += 1
        except (DXFError, ValueError, TypeError, IndexError, ArithmeticError, AttributeError):
            work.ignored['unreadable'] += 1
    return planes

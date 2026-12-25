"""Centreline and Bézier intersections in physical page points."""
from dataclasses import dataclass
from math import sqrt


def _mix(a, b, t):
    return a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t


def split_curve(points, t):
    a, b, c, d = points
    ab, bc, cd = _mix(a, b, t), _mix(b, c, t), _mix(c, d, t)
    left, right = _mix(ab, bc, t), _mix(bc, cd, t)
    middle = _mix(left, right, t)
    return (a, ab, left, middle), (middle, right, cd, d)


def curve_pixels(points):
    """Subdivide in display pixels until the chord is within a quarter pixel."""
    yield points[0]
    stack = [(points, 0)]
    while stack:
        segment, depth = stack.pop()
        a, b, c, d = segment
        if depth >= 14 or all(abs(p[i]-q[i]) <= .25 for p, q in
                              ((b, _mix(a, d, 1/3)), (c, _mix(a, d, 2/3))) for i in (0, 1)):
            yield d
        else:
            left, right = split_curve(segment, .5)
            stack.extend(((right, depth+1), (left, depth+1)))


def _roots(values):
    """Roots on [0,1] of a scalar cubic in Bernstein form, including tangencies."""
    a, b, c, d = values
    # The derivative's zeros split the cubic into monotone intervals.
    aa, bb, cc = d - 3*c + 3*b - a, 2*(a - 2*b + c), b - a
    roots = []
    if aa:
        disc = bb*bb - 4*aa*cc
        if disc >= 0:
            q = -.5 * (bb + (sqrt(disc) if bb >= 0 else -sqrt(disc)))
            if q:
                roots = [q/aa, cc/q]
    elif bb:
        roots = [-cc/bb]
    cuts = [0., *sorted(t for t in roots if 0 < t < 1), 1.]

    def value(t):
        u = 1 - t
        return u*u*u*a + 3*u*u*t*b + 3*u*t*t*c + t*t*t*d

    for lo, hi in zip(cuts, cuts[1:]):
        first, last = value(lo), value(hi)
        if abs(first) <= 1e-10:
            yield lo
        if first * last < 0:
            for _ in range(52):
                mid = (lo + hi) / 2
                if (value(mid) > 0) == (first > 0):
                    lo = mid
                else:
                    hi = mid
            yield (lo + hi) / 2


@dataclass(frozen=True)
class Clip:
    """A box plus optional inward half-planes for oblique convex boundaries."""
    bounds: tuple
    planes: tuple = ()

    def narrow(self, corners):
        """Intersect a transformed rectangle or a simple convex path."""
        if not corners:
            return Clip((0, 0, -1, -1))
        xs, ys = zip(*corners)
        x0, y0, x1, y1 = self.bounds
        bounds = max(min(xs), x0), max(min(ys), y0), min(max(xs), x1), min(max(ys), y1)
        if bounds[0] >= bounds[2] or bounds[1] >= bounds[3]:
            return Clip((0, 0, -1, -1))
        planes = list(self.planes)
        for (x, y), (u, v) in zip(corners, (*corners[1:], corners[0])):
            nx, ny = y - v, u - x
            length = max(abs(nx), abs(ny))
            if not length:
                continue
            nx, ny = nx / length, ny / length
            offsets = [nx*(px-x) + ny*(py-y) for px, py in corners]
            if min(offsets) < -1e-9:
                if max(offsets) > 1e-9:
                    raise ValueError("Nonconvex clip")
                nx, ny = -nx, -ny
            if nx and ny:
                planes.append((nx, ny, -nx*x-ny*y))
        if len(planes) > 256:
            raise ValueError("Too many oblique clip edges")
        return Clip(bounds, tuple(planes))

    def contains(self, point, eps=0.):
        x, y = point
        a, b, c, d = self.bounds
        return (a-eps <= x <= c+eps and b-eps <= y <= d+eps
                and (not self.planes or all(nx*x + ny*y + k >= -eps for nx, ny, k in self.planes)))

    def _edges(self):
        a, b, c, d = self.bounds
        return ((1, 0, -a), (-1, 0, c), (0, 1, -b), (0, -1, d), *self.planes)

    def _line(self, points, touches):
        p, q = points
        lo, hi = 0., 1.
        for nx, ny, k in self._edges():
            a, b = nx*p[0]+ny*p[1]+k, nx*q[0]+ny*q[1]+k
            if a < 0 and b < 0:
                return []
            if a < 0:
                lo = max(lo, a/(a-b))
            elif b < 0:
                hi = min(hi, a/(a-b))
            if lo > hi or (lo == hi and not touches):
                return []
        return [(p if lo == 0 else _mix(p, q, lo), q if hi == 1 else _mix(p, q, hi))]

    def fragments(self, points, *, touches=False):
        """Return exact subcurves, never chords or a clipped control polygon."""
        if len(points) == 1:
            return [points] if self.contains(points[0]) else []
        if len(points) == 2:
            a, b, c, d = self.bounds
            (x, y), (u, v) = points
            if x < a and u < a or y < b and v < b or x > c and u > c or y > d and v > d:
                return []
            if self.contains(points[0]) and (touches or self.contains(points[1])):
                return [points]
            return self._line(points, touches)
        if len(points) != 4:
            raise ValueError("Expected a point, line or cubic")
        if all(self.contains(p) for p in points):
            return [points]
        cuts = {0., 1.}
        for nx, ny, k in self._edges():
            values = [nx*x + ny*y + k for x, y in points]
            if max(values) < 0:
                return []
            if min(values) < 0:
                cuts.update(_roots(values))
        cuts = sorted(cuts)
        if touches and any(self.contains(split_curve(points, t)[0][-1], 1e-9) for t in cuts):
            return [points]
        intervals = []
        for lo, hi in zip(cuts, cuts[1:]):
            if hi - lo <= 1e-14:
                continue
            midpoint = split_curve(points, (lo+hi)/2)[0][-1]
            if self.contains(midpoint, 1e-10):
                if intervals and intervals[-1][1] == lo:
                    intervals[-1] = intervals[-1][0], hi
                else:
                    intervals.append((lo, hi))
        return [split_curve(split_curve(points, hi)[0], lo/hi)[1] for lo, hi in intervals]

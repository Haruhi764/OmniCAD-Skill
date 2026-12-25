"""Quadratic extrema and nonzero-fill intersection evidence for planar TrueType."""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite, sqrt


def apply(matrix, point):
    a, b, c, d = matrix
    x, y = point
    return a*x+c*y, b*x+d*y


def translated(box, x, y):
    return box[0]+x, box[1]+y, box[2]+x, box[3]+y


def quad_intersects(left, right):
    """Separating axes of the two nominal (possibly slanted) text cells."""
    for quad in (left, right):
        for i in (0, 1):
            x, y = quad[i]
            u, v = quad[i+1]
            nx, ny = y-v, u-x
            a = [nx*(s-x) + ny*(t-y) for s, t in left]
            b = [nx*(s-x) + ny*(t-y) for s, t in right]
            if max(a) <= min(b) or max(b) <= min(a):
                return False
    return True


def _extremum(p, q, r):
    denom = p - 2*q + r
    if denom:
        t = (p-q)/denom
        if 0 < t < 1:
            return t
    return None


def _quadratic(p, q, r, t):
    u = 1-t
    return u*u*p + 2*u*t*q + t*t*r


def outline_bounds(segments, matrix):
    """Extrema *after* transforming control points, excluding off-curve handles."""
    if not segments:
        return None
    x0 = y0 = float("inf")
    x1 = y1 = -x0
    for segment in segments:
        x, y = apply(matrix, segment[0])
        u, v = apply(matrix, segment[-1])
        x0, x1 = min(x0, x, u), max(x1, x, u)
        y0, y1 = min(y0, y, v), max(y1, y, v)
        if len(segment) == 3:
            a, b = apply(matrix, segment[1])
            t = _extremum(x, a, u)
            if t is not None:
                z = _quadratic(x, a, u, t)
                x0, x1 = min(x0, z), max(x1, z)
            t = _extremum(y, b, v)
            if t is not None:
                z = _quadratic(y, b, v, t)
                y0, y1 = min(y0, z), max(y1, z)
    return x0, y0, x1, y1


@dataclass(frozen=True, slots=True)
class _Edge:
    """An arc monotone in both axes, ordered by y. Sign preserves winding."""
    x: float
    y: float
    u: float
    v: float
    sign: int
    control: tuple | None

    def at(self, y):
        if y <= self.y:
            return self.x
        if y >= self.v:
            return self.u
        dy = y-self.y
        if self.control is None:
            return self.x + (self.u-self.x)*(dy/(self.v-self.y))
        cx, cy = self.control
        b = cy-self.y
        a = self.v-self.y-2*b
        # Stable positive solution of a*t^2 + 2*b*t = dy.
        divisor = b+sqrt(max(0., b*b+a*dy))
        if divisor <= 0:
            raise ArithmeticError("unstable quadratic root")
        return _quadratic(self.x, cx, self.u, min(1., dy/divisor))

    def span(self, lo, hi):
        x, u = self.at(lo), self.at(hi)
        return (x, u, self.sign) if x <= u else (u, x, self.sign)


def _edge(p, q, control=None):
    if p[1] < q[1]:
        yield _Edge(*p, *q, 1, control)
    elif p[1] > q[1]:
        yield _Edge(*q, *p, -1, control)


def _arcs(points):
    if len(points) == 2:
        yield from _edge(*points)
        return
    p, c, q = points
    cuts = {0., 1.}
    for axis in (0, 1):
        t = _extremum(p[axis], c[axis], q[axis])
        if t is not None:
            cuts.add(t)
    start, lo = p, 0.
    for hi in sorted(cuts)[1:]:
        end = tuple(_quadratic(a, b, d, hi) for a, b, d in zip(p, c, q))
        # Evaluate half the derivative at lo to recover the subarc control.
        control = tuple(s+(hi-lo)*((1-lo)*(b-a)+lo*(d-b))
                        for s, a, b, d in zip(start, p, c, q))
        yield from _edge(start, end, control)
        start, lo = end, hi


def edges(segments, matrix, origin):
    ox, oy = origin
    for segment in segments:
        pts = [apply(matrix, p) for p in segment]
        yield from _arcs([(x+ox, y+oy) for x, y in pts])


def _ranges(spans):
    """Superset of the nonzero fill across a band, exact on a single scan line.

    When no edge can cross a gap the accumulated winding is constant there.
    An entire uncertain cluster of edge projections is retained for refinement.
    """
    start = end = None
    winding = 0
    for lo, hi, sign in sorted(spans):
        if start is not None and not winding and lo > end:
            if start < end:
                yield start, end
            start = end = None
        if start is None:
            start, end = lo, hi
        else:
            end = max(end, hi)
        winding += sign
    if winding:
        raise ArithmeticError("unbalanced winding")
    if start is not None and start < end:
        yield start, end


def _overlaps(a, b):
    i = j = 0
    while i < len(a) and j < len(b):
        lo, hi = max(a[i][0], b[j][0]), min(a[i][1], b[j][1])
        if lo <= hi:
            yield lo, hi
        if a[i][1] <= b[j][1]:
            i += 1
        else:
            j += 1


def _witness(active, y, eps):
    fills = []
    for group in active:
        cuts = []
        for edge in group:
            x = edge.at(y)
            if not isfinite(x):
                raise ArithmeticError("nonfinite intersection")
            cuts.append((x, x, edge.sign))
        fills.append(list(_ranges(cuts)))
    # A seam between two touching contours can run right through the midpoint.
    # Subtract projections of all nearby edges in one ordered pass instead of
    # testing each possible interval against the entire glyph again.
    blocked = None
    i = 0
    for lo, hi in _overlaps(*fills):
        lo, hi = lo+eps, hi-eps
        if hi <= lo:
            continue
        if blocked is None:
            blocked = sorted((l-eps, r+eps) for group in active for edge in group
                             for l, r, _ in (edge.span(y-eps, y+eps),))
        while i < len(blocked):
            left, right = blocked[i]
            if left > lo:
                break
            lo = max(lo, right)
            if lo >= hi:
                break
            i += 1
        if lo < hi:
            end = min(hi, blocked[i][0]) if i < len(blocked) else hi
            x = (lo+end)/2
            if lo < x < end:
                return x, y
    return None


def intersect(a, b, bottom, top, eps, spend):
    """Return a shared interior point, a separation, or inconclusive evidence.

    Split at every endpoint and extremum so each edge is either fully active or
    absent inside a band. Never infer separation just from missing a sample.
    """
    cuts = {bottom, top}
    groups = []
    for group in (a, b):
        active = [e for e in group if e.v > bottom and e.y < top]
        for edge in active:
            cuts.update((max(bottom, edge.y), min(top, edge.v)))
        groups.append(sorted(active, key=lambda e: e.y, reverse=True))
    uncertain = False
    remaining = 256
    active = [[], []]
    cuts = sorted(cuts)
    for lo, hi in zip(cuts, cuts[1:]):
        for i, queue in enumerate(groups):
            active[i] = [e for e in active[i] if e.v > lo]
            while queue and queue[-1].y <= lo:
                active[i].append(queue.pop())
        if not all(active):
            continue
        pending = [(lo, hi, 0)]
        while pending:
            low, high, depth = pending.pop()
            spend(len(active[0])+len(active[1]))
            mid = (low+high)/2
            if high-low > 2*eps:
                point = _witness(active, mid, eps)
                if point is not None:
                    return "overlap_witness", point
            covers = [list(_ranges(e.span(low, high) for e in group)) for group in active]
            if not any(_overlaps(*covers)):
                continue
            if high-low <= 2*eps or depth >= 12 or remaining <= 0 or not low < mid < high:
                uncertain = True
                continue
            remaining -= 1
            pending.extend(((low, mid, depth+1), (mid, high, depth+1)))
    return ("uncertain" if uncertain else "separate_ink"), None

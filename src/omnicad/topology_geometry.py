"""Planar predicates for topology inspection. XY vectors are complex numbers."""
from __future__ import annotations

from cmath import phase
from dataclasses import dataclass
from fractions import Fraction
from heapq import heappop, heappush
from math import cos, inf, pi, sin, sqrt, tau, ulp


def unit(angle):
    # Cardinal endpoints are common, including the 0/360 seam.
    a = angle % tau
    if a % (pi / 2) == 0:
        return (1, 1j, -1, -1j)[int(a / (pi / 2)) % 4]
    return complex(cos(a), sin(a))


def cross(a, b):
    return a.real * b.imag - a.imag * b.real


def dot(a, b):
    return a.real * b.real + a.imag * b.imag


def spacing(p):
    return max(ulp(p.real), ulp(p.imag))


@dataclass(slots=True)
class Edge:
    a: complex
    b: complex
    center: complex | None = None
    radius: float = 0.0
    turn: float = 0.0
    index: int = 0

    @property
    def length(self):
        return abs(self.turn) * self.radius if self.center is not None else abs(self.b - self.a)

    @property
    def epsilon(self):
        # Separate loss of coordinate bits from error in local computations.
        position = max(spacing(self.a), spacing(self.b))
        if self.center is not None:
            position = max(position, spacing(self.center))
        return 2 * position + 16 * ulp(max(abs(self.b - self.a), self.radius))

    def contains_angle(self, p, eps):
        if abs(self.turn) == tau or min(abs(p - self.a), abs(p - self.b)) <= eps:
            return True
        angle = phase(p - self.center) - phase(self.a - self.center)
        return (angle if self.turn > 0 else -angle) % tau <= abs(self.turn)

    def box(self):
        points = [self.a, self.b]
        eps = self.epsilon
        if self.center is not None:
            for direction in (1, 1j, -1, -1j):
                p = self.center + self.radius * direction
                if self.contains_angle(p, eps):
                    points.append(p)
        x = [p.real for p in points]
        y = [p.imag for p in points]
        return min(x) - eps, min(y) - eps, max(x) + eps, max(y) + eps


def box_pairs(boxes):
    """Sweep X. A segment tree on sorted Y minima stores active Y maxima.

    Unlike scanning an X-active list, parallel strips with the same X range
    cost O(n log n). Each yielded pair is charged by the caller.
    """
    n = len(boxes)
    if n < 2:
        return
    order = sorted(range(n), key=lambda i: boxes[i][1])
    size = 1 << (n - 1).bit_length()
    maxima = [-inf] * (size * 2)
    leaves = [0] * n
    for k, i in enumerate(order):
        leaves[i] = size + k

    def update(leaf, value):
        maxima[leaf] = value
        while leaf > 1:
            leaf //= 2
            maxima[leaf] = max(maxima[leaf * 2], maxima[leaf * 2 + 1])

    endings = []
    for i in sorted(range(n), key=lambda k: boxes[k][0]):
        x, y, xmax, ymax = boxes[i]
        while endings and endings[0][0] < x:
            update(heappop(endings)[1], -inf)
        stack = [(1, 0, size)]
        while stack:
            node, lo, hi = stack.pop()
            if maxima[node] < y or lo >= n or boxes[order[lo]][1] > ymax:
                continue
            if node >= size:
                yield order[lo], i
            else:
                mid = (lo + hi) // 2
                stack.append((node * 2 + 1, mid, hi))
                stack.append((node * 2, lo, mid))
        update(leaves[i], ymax)
        heappush(endings, (xmax, leaves[i]))


def _exact_cross(a, b, c, d):
    # Only used for ill-conditioned determinants, on the stored binary values.
    def delta(p, q):
        return Fraction(q.real) - Fraction(p.real), Fraction(q.imag) - Fraction(p.imag)
    x, y = delta(a, b)
    u, v = delta(c, d)
    return x * v - y * u


def _orientation(a, b, p):
    if p == a or p == b:
        return 0
    u, v = b - a, p - a
    if (not u.real and not v.real) or (not u.imag and not v.imag):
        return 0
    det = cross(u, v)
    if abs(det) <= 4 * ulp(abs(u.real * v.imag) + abs(u.imag * v.real)):
        det = _exact_cross(a, b, a, p)
    return (det > 0) - (det < 0)


def _lines(e, f):
    a, b, c, d = e.a, e.b, f.a, f.b
    s, t = _orientation(a, b, c), _orientation(a, b, d)
    if s * t > 0:
        return False, ()
    if not s and not t:
        key = (lambda p: p.real) if abs((b-a).real) >= abs((b-a).imag) else (lambda p: p.imag)
        lo = max(min(a, b, key=key), min(c, d, key=key), key=key)
        hi = min(max(a, b, key=key), max(c, d, key=key), key=key)
        if key(hi) < key(lo):
            return False, ()
        return lo != hi, (lo,)
    v, w = _orientation(c, d, a), _orientation(c, d, b)
    if v * w > 0:
        return False, ()
    for sign, point in ((s, c), (t, d), (v, a), (w, b)):
        if not sign:
            return False, (point,)
    delta, other = b - a, d - c
    den = cross(delta, other)
    if abs(den) <= 1e-10 * abs(delta) * abs(other):
        ratio = float(_exact_cross(a, c, c, d) / _exact_cross(a, b, c, d))
    else:
        ratio = cross(c - a, other) / den
    return False, (a + ratio * delta,)


def _shared(e, f, eps):
    points = []
    for p in (e.a, e.b):
        if min(abs(p - f.a), abs(p - f.b)) <= eps and p not in points:
            points.append(p)
    return points


def _line_arc(line, arc, eps):
    # A remote endpoint controls station precision, not the radius or
    # tangency error at the local curve. Construct roots from the circle.
    radial_eps = arc.epsilon
    shared = _shared(line, arc, radial_eps)
    if shared:
        # One root is given exactly. Solving for it again near tangency
        # amplifies roundoff and invents a second, adjacent-edge crossing.
        if len(shared) == 2:
            return False, shared
        p = shared[0]
        u = ((line.b if p == line.a else line.a) - p) / line.length
        t = 2 * dot(arc.center - p, u)
        if radial_eps < t <= line.length + eps:
            q = p + t * u
            if arc.contains_angle(q, radial_eps):
                shared.append(q)
        return False, shared
    u = (line.b - line.a) / line.length
    offset = arc.center - line.a
    r = arc.radius
    signed = cross(offset,u)
    products = abs(offset.real*u.imag)+abs(offset.imag*u.real)
    if 8*ulp(products)>radial_eps:
        signed = float(_exact_cross(line.a,arc.center,line.a,line.b))/line.length
    h = abs(signed)
    if h > r + radial_eps:
        return False, ()
    delta = sqrt(max(0.0, (r - h) * (r + h)))
    # Close to tangency, a radial perturbation of one ULP can split a
    # single contact into two roots separated by O(sqrt(radius * ULP)).
    base = arc.center + 1j*u*signed
    roots = (base,) if abs(r-h)<=radial_eps else (base-delta*u,base+delta*u)
    points = []
    for p in roots:
        if (dot(p-line.a,u)>=-max(radial_eps,2*spacing(line.a)) and
                dot(p-line.b,u)<=max(radial_eps,2*spacing(line.b))):
            if arc.contains_angle(p, radial_eps):
                points.append(p)
    return False, points


def _concentric(e, f, eps):
    # Compare directed arc intervals after mapping both to CCW.
    a = e.a if e.turn > 0 else e.b
    b = f.a if f.turn > 0 else f.b
    start = (phase(b - f.center) - phase(a - e.center)) % tau
    points = []
    for shift in (-tau, 0, tau):
        left = max(0.0, start + shift)
        right = min(abs(e.turn), start + shift + abs(f.turn))
        if (right - left) * e.radius > eps:
            return True, (e.center + (a - e.center) * unit((left + right) / 2),)
        if (left - right) * e.radius <= eps:
            p = e.center + (a - e.center) * unit(left)
            if all(abs(p - q) > eps for q in points):
                points.append(p)
    return False, points


def contacts(e, f):
    """Return (overlap, contact points) on bounded edges, never infinite supports."""
    if e.center is None and f.center is None:
        return _lines(e, f)
    eps = max(e.epsilon, f.epsilon)
    if e.center is None:
        return _line_arc(e, f, eps)
    if f.center is None:
        return _line_arc(f, e, eps)
    delta = f.center - e.center
    d = abs(delta)
    total, diff = e.radius + f.radius, e.radius - f.radius
    if d > total + eps or d < abs(diff) - eps:
        return False, ()
    if d <= eps and abs(diff) <= eps:
        return _concentric(e, f, eps)
    u = delta / d
    shared = _shared(e, f, eps)
    if shared:
        if len(shared) == 1:
            # The other root is its reflection across the line of centers.
            p = shared[0]
            q = p + 2j * u * cross(u, e.center - p)
            if abs(p - q) > eps and e.contains_angle(q, eps) and f.contains_angle(q, eps):
                shared.append(q)
        return False, shared
    base = e.center + (d + diff * total / d) * 0.5 * u
    # Factored triangle area remains well conditioned near tangencies.
    h = (sqrt(max(0., (total - d) * (total + d))) *
         (sqrt(max(0., (d - abs(diff)) * (d + abs(diff)))) / d) / 2)
    tangent = min(abs(total - d), abs(abs(diff) - d)) <= eps
    roots = (base,) if tangent else (base + 1j * u * h, base - 1j * u * h)
    return False, tuple(p for p in roots if e.contains_angle(p, eps) and f.contains_angle(p, eps))


def _least_rotation(values):
    """Linear-time cyclic canonicalization, including repeated vertices."""
    n = len(values)
    seq = values + values
    i, j, k = 0, 1, 0
    while i < n and j < n and k < n:
        if seq[i + k] == seq[j + k]:
            k += 1
            continue
        if seq[i + k] > seq[j + k]:
            i = max(i + k + 1, j + 1)
        else:
            j = max(j + k + 1, i + 1)
        k = 0
    start = min(i, j)
    return seq[start:start + n]


def coordinate_key(p):
    # A complex hash mixes x + 1000003*y on CPython. A physical row of
    # equally spaced holes can send every center to the same bucket.
    # Preserve exact coordinates and let tuple mixing keep the axes apart.
    return p.real, p.imag


def signature(edges, closed):
    """Exact geometry, invariant under reversal and closed chain rotation."""
    if len(edges) == 1 and abs(edges[0].turn) == tau:
        return 'circle', coordinate_key(edges[0].center), edges[0].radius
    forward = tuple((e.a.real, e.a.imag, e.b.real, e.b.imag, e.turn) for e in edges)
    reverse = tuple((x, y, u, v, -t) for u, v, x, y, t in reversed(forward))
    if closed:
        forward, reverse = _least_rotation(forward), _least_rotation(reverse)
    return 'chain', min(forward, reverse)

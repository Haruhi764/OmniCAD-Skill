"""Local coordinates for straight probes through filled planar regions."""
from fractions import Fraction
from math import ulp
from operator import attrgetter

from .topology_geometry import Edge, contacts


class SegmentCuts:
    """Order events along the dominant axis, without measuring from a remote end.

    The two intersections of a small circle keep their local precision even
    when their distances from the first endpoint round to the same float.
    Keep the input line intact for overlap, endpoint and tangency decisions.
    """

    __slots__ = ("line", "length", "axis", "lo", "hi", "points",
                 "_vertical", "_affine", "_interval", "_exact")

    def __init__(self, line):
        self.length = line.length
        d = line.b - line.a
        self._vertical = abs(d.real) < abs(d.imag)
        self.axis = attrgetter("imag" if self._vertical else "real")
        # A filled segment is unoriented. Use the same arithmetic for both
        # input directions, including reconstruction of line-line contacts.
        if self.axis(line.a) > self.axis(line.b):
            line = Edge(line.b, line.a)
        self.line = line
        self.lo, self.hi = self.axis(line.a), self.axis(line.b)
        self.points = [line.a, line.b]
        self._affine = None

    def add(self, edge):
        # Line-line contacts are reconstructed from the first operand.
        # Prefer the shorter supporting segment. Arc roots are already local.
        if edge.center is None and edge.length < self.length:
            overlap, roots = contacts(edge, self.line)
        else:
            overlap, roots = contacts(self.line, edge)
        for p in roots:
            if self.lo < self.axis(p) < self.hi:
                self.points.append(p)
        return overlap

    def exact_sample(self):
        """Current interval midpoint on the exact support, before WCS rounding."""
        if self._exact is not None:
            return self._exact
        if self._affine is None:
            a, b = self.line.a, self.line.b
            x, y = Fraction(a.real), Fraction(a.imag)
            dx, dy = Fraction(b.real) - x, Fraction(b.imag) - y
            self._affine = (y, x, dx / dy) if self._vertical else (x, y, dy / dx)
        start, base, slope = self._affine
        lo, hi = self._interval
        u = (Fraction(lo) + Fraction(hi)) / 2
        v = base + slope * (u - start)
        self._exact = (v, u) if self._vertical else (u, v)
        return self._exact

    def in_radial_band(self, edge, tol):
        """Test closed radial clearance with no rounded world-space midpoint."""
        x, y = self.exact_sample()
        x -= Fraction(edge.center.real)
        y -= Fraction(edge.center.imag)
        radius, width = Fraction(edge.radius), Fraction(tol)
        return max(0, radius-width)**2 <= x*x+y*y <= (radius+width)**2

    def samples(self):
        """Yield local midpoints. exact_sample() refers to the current yield."""
        self.points.sort(key=self.axis)
        a, b = self.line.a, self.line.b
        oblique = a.real != b.real and a.imag != b.imag
        resolution = ulp(self.length)
        for p, q in zip(self.points, self.points[1:]):
            lo, hi = self.axis(p), self.axis(q)
            if lo == hi:
                continue
            self._interval = lo, hi
            self._exact = None
            # Usually averaging the two local contacts is sufficient. If the
            # line's scale loses more than four bits relative to both contacts,
            # interpolate on its exact support instead of averaging root errors.
            if oblique and resolution > 16 * ulp(max(abs(p), abs(q))):
                x, y = self.exact_sample()
                yield complex(float(x), float(y))
            elif not oblique:
                mid = lo * .5 + hi * .5
                yield complex(a.real, mid) if self._vertical else complex(mid, a.imag)
            else:
                yield p * .5 + q * .5

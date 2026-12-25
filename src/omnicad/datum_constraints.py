"""Reviewed station constraints and signed differences on dimension networks."""
from __future__ import annotations

from dataclasses import dataclass
import math
import re

from ezdxf.math import Vec2

from . import omnigb


@dataclass(frozen=True)
class Constraint:
    id: str
    handle: str | None
    start: str
    end: str
    value: float
    role: str
    required: bool


@dataclass
class Group:
    id: str
    datum: str | None
    angle: float
    axis: Vec2
    points: dict[str, Vec2]
    positions: dict[str, float]
    edges: list[Constraint]


def number(value, name, *, positive=False):
    if type(value) not in (float, int) or not -1e120 <= value <= 1e120:
        raise ValueError(f"{name} must be a finite number within ±1e120")
    if positive and value < 1e-120:
        raise ValueError(f"{name} must be positive and at least 1e-120")
    return float(value)


def _label(value, name):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Expected a non-empty string for {name}")
    return value


def _fields(data, fields, context):
    if not isinstance(data, dict) or data.keys() - fields:
        raise ValueError(f"Invalid {context} object or unknown fields")


def _items(data, name):
    items = data.get(name)
    if not isinstance(items, list) or not items:
        raise ValueError(f"{name} must be a non-empty list")
    return items


def _constraint(item, positions, selectors, tol):
    _fields(item, {"id", "handle", "from", "to", "value_mm", "role", "required"}, "dimension")
    name = _label(item.get("id"), "dimension.id")
    h = None
    if "handle" in item:
        h = _label(item["handle"], "handle").upper()
        if not re.fullmatch("[A-F0-9]+", h):
            raise ValueError(f"Invalid DXF handle for {name}")
    selector = ("handle", h) if h else ("id", name)
    if selector in selectors:
        raise ValueError(f"Repeated dimension selector for {name}")
    selectors.add(selector)
    a, b = (_label(item.get(k), k) for k in ("from", "to"))
    if a not in positions or b not in positions or abs(positions[a] - positions[b]) <= tol:
        raise ValueError(f"Unknown or indistinguishable projected stations for {name}")
    role = item.get("role")
    if role not in ("driving", "reference"):
        raise ValueError(f"Specify driving or reference for {name}")
    required = item.get("required", role == "driving")
    if type(required) is not bool or (role == "driving" and not required):
        raise ValueError("Driving dimensions are required. required must be boolean.")
    value = number(item.get("value_mm"), "value_mm", positive=True)
    return Constraint(name, h, a, b, value, role, required)


def read_requirements(data, tol):
    """Only an explicit caller declaration activates nominal constraints."""
    if data is None:
        return []
    _fields(data, {"approved", "source", "groups"}, "requirements")
    if type(data.get("approved", False)) is not bool:
        raise ValueError("approved must be boolean")
    if not data.get("approved"):
        return []
    _label(data.get("source"), "source")
    result, names, selectors = [], set(), set()
    for item in _items(data, "groups"):
        _fields(item, {"id", "datum", "angle_deg", "points_mm", "dimensions"}, "group")
        name = _label(item.get("id"), "group.id")
        if name in names:
            raise ValueError("Duplicate group ID")
        names.add(name)
        angle = number(item.get("angle_deg"), "angle_deg") % 180
        axis = Vec2.from_deg_angle(angle)
        raw = item.get("points_mm")
        if not isinstance(raw, dict) or not raw:
            raise ValueError("points_mm must map station names to XY coordinates")
        points = {}
        for key, xy in raw.items():
            _label(key, "station name")
            if not isinstance(xy, (list, tuple)) or len(xy) != 2:
                raise ValueError("Expected a two-coordinate point in mm")
            point = Vec2(number(xy[0], "x"), number(xy[1], "y"))
            if any(math.ulp(x) > tol for x in point):
                raise ValueError("Station coordinates exceed requested resolution")
            points[key] = point
        datum = item.get("datum")
        if datum is not None and _label(datum, "datum") not in points:
            raise ValueError("Unknown datum station")
        origin = points[datum] if datum else next(iter(points.values()))
        positions = {k: (p - origin).dot(axis) for k, p in points.items()}
        edges = [_constraint(d, positions, selectors, tol) for d in _items(item, "dimensions")]
        if len({e.id for e in edges}) != len(edges):
            raise ValueError(f"Repeated dimension ID in {name}")
        result.append(Group(name, datum, angle, axis, points, positions, edges))
    return result


class Differences:
    """Weighted disjoint sets, without recursion or enumerating all cycles.

    A potential stores only the residual relative to a station's projection.
    This avoids adding large absolute coordinates repeatedly along a long path.
    """

    def __init__(self):
        self.parent = {}
        self.delta = {}
        self.size = {}

    def find(self, node):
        if node not in self.parent:
            self.parent[node] = node
            self.delta[node] = 0.
            self.size[node] = 1
        root, offset = node, 0.
        while root != self.parent[root]:
            offset += self.delta[root]
            root = self.parent[root]
        self.parent[node] = root
        self.delta[node] = offset
        return root, offset

    def difference(self, a, b, residual, *, connect=True):
        """Return the implied residual for an existing path, else None."""
        x, ax = self.find(a)
        y, by = self.find(b)
        if x == y:
            return by - ax
        if connect:
            gap = residual + ax - by
            if self.size[x] < self.size[y]:
                x, y, gap = y, x, -gap
            self.parent[y] = x
            self.delta[y] = gap
            self.size[x] += self.size[y]
        return None

    def extremes(self, relative_to=None):
        """Largest open path discrepancy per component, in one scan."""
        bounds = {}
        for node in self.parent:
            root, offset = self.find(node)
            if relative_to is not None:
                offset -= relative_to.find(node)[1]
            if root not in bounds:
                bounds[root] = [(offset, node), (offset, node)]
            pair = bounds[root]
            if offset < pair[0][0]:
                pair[0] = (offset, node)
            if offset > pair[1][0]:
                pair[1] = (offset, node)
        for root, ((lo, first), (hi, last)) in bounds.items():
            if self.size[root] >= 3:
                yield first, last, hi - lo


def ordered_edges(group):
    pos = group.positions
    return sorted(group.edges, key=lambda e: (
        e.role == "reference", abs(pos[e.end] - pos[e.start]), e.id))


def check_network(group, edges, measured, report):
    """Check the approved equations and saved measurements independently."""
    phase = "requirement" if measured is None else "measured"
    pos = group.positions
    net = Differences()
    connected, seen = set(), set()
    cycles = 0
    for edge in edges:
        if measured is not None and edge.id not in measured:
            continue
        value = edge.value if measured is None else measured[edge.id][2]
        a, b = sorted((edge.start, edge.end), key=pos.get)
        span = pos[b] - pos[a]
        residual = value - span
        driving = edge.role == "driving"
        implied = net.difference(a, b, residual, connect=driving)
        if driving:
            connected.update((a, b))
        info = dict(group=group.id, dimension=edge.id, stations=[a, b])
        if measured is None:
            if abs(residual) > report.tol:
                report.emit("requirement_projection_conflict", "error", **info,
                            value_mm=value, projected_mm=span)
            if not driving and (a, b) in seen:
                report.emit("redundant_reference", "review", **info)
            seen.add((a, b))
        if implied is None:
            if not driving and (measured is None or edge.required):
                report.emit("reference_without_driving_path", "review", phase=phase, **info)
            continue
        cycles += 1
        if abs(residual - implied) > report.tol:
            report.emit(phase + "_chain_conflict", "error", **info, value_mm=value,
                        implied_mm=span + implied, delta_mm=residual - implied)
        elif driving and measured is None:
            report.emit("redundant_driving", "review", **info)
    for a, b, drift in net.extremes():
        if drift > report.tol:
            report.emit(phase + "_path_drift", "error", group=group.id,
                        stations=[a, b], drift_mm=drift)
    if measured is None:
        if not group.datum:
            report.emit("datum_unspecified", "review", group=group.id)
        elif group.datum not in connected or len({net.find(k)[0] for k in connected}) > 1:
            report.emit("datum_disconnected", "review", group=group.id, datum=group.datum)
    return net, cycles


def compare_paths(group, declared, actual, report):
    # Both networks can be within tolerance of the projected coordinates,
    # but on opposite sides. Compare the two potentials directly as well.
    for a, b, delta in actual.extremes(relative_to=declared):
        if delta <= report.tol:
            continue
        nominal = declared.find(b)[1] - declared.find(a)[1]
        measured = actual.find(b)[1] - actual.find(a)[1]
        if max(abs(nominal), abs(measured)) <= report.tol:
            projection = group.positions[b] - group.positions[a]
            report.emit("measurement_path_mismatch", "error", group=group.id, stations=[a, b],
                        expected_signed_mm=projection + nominal, measured_signed_mm=projection + measured,
                        drift_mm=delta)


def check_ordered_path(group, measured, report):
    """Delegate simple monotone paths and optional totals to OmniGB."""
    stations = group.positions
    ordered = []
    totals = {}
    for edge in group.edges:
        if edge.id not in measured:
            if edge.role == "driving":
                return False
            continue
        a, b = edge.start, edge.end
        p, q, length = measured[edge.id]
        if stations[a] > stations[b]:
            a, b, p, q = b, a, q, p
        span = p, q, length
        if edge.role == "driving":
            ordered.append((a, b, span))
        else:
            totals[a, b] = span
    ordered.sort(key=lambda item: stations[item[0]])
    if len(ordered) < 2 or any(i[1] != j[0] for i, j in zip(ordered, ordered[1:])):
        return False
    total = totals.get((ordered[0][0], ordered[-1][1]))
    for code in omnigb.chain_issues([s for _, _, s in ordered], total, report.tol):
        report.emit(code, "error", group=group.id, method="omnigb.chain_issues")
    return True

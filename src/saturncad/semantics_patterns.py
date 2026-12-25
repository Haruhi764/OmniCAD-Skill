"""Bounded searches for geometric regularity in the model XY plane."""
from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass
from math import degrees, fsum, pi, sin, tau

from ezdxf.math import Vec2

from .semantics_witness import ProbeLimit, SpatialIndex


def _feature(kind, entities, confidence, evidence, parameters, *, support=(), doubts=()):
    members = sorted(e.handle for e in entities)
    key = "-".join(members) if kind == "wall_pair" else members[0]
    if kind == "mirror_symmetry":
        key += "-" + support[0]
    return dict(id=kind + ":" + key, kind=kind, members=members,
                support=sorted(support), confidence=confidence, evidence=evidence,
                parameters=parameters, uncertainties=list(doubts))


def _mean(points):
    return Vec2(fsum(p.x for p in points) / len(points), fsum(p.y for p in points) / len(points))


def _bands(items, key, width):
    # Compare with the first value, not the previous one: no tolerance chaining.
    band = []
    for item in sorted(items, key=key):
        value = key(item)
        if band and value - start > width:
            yield band
            band = []
        if not band:
            start = value
        band.append(item)
    if band:
        yield band


def _ring(circles, tol):
    n = len(circles)
    center = _mean([c.center for c in circles])
    offsets = sorted((c.center - center for c in circles), key=lambda v: v.angle)
    step = tau / n
    # Fit phase and radius jointly. Checking against a full turn catches
    # missing/duplicated slots as well as irregular angular gaps.
    first = _mean([v.rotate(-i * step) for i, v in enumerate(offsets)])
    pitch = first.magnitude
    if pitch * sin(pi / n) <= max(c.radius for c in circles) + tol:
        return None
    error = max(v.distance(first.rotate(i * step)) for i, v in enumerate(offsets))
    if error <= tol:
        return dict(center_mm=list(center), pitch_diameter_mm=2 * pitch,
                    step_deg=360 / n, phase_deg=degrees(first.angle % step),
                    max_error_mm=error)


def _axis_fit(values, tol):
    bands = list(_bands(values, float, 2 * tol))
    n = len(bands)
    if n == 1:
        return n, 0.
    first, last = bands[0], bands[-1]
    pitch = (fsum(last) / len(last) - fsum(first) / len(first)) / (n - 1)
    return n, pitch


def _array(circles, tol):
    # A farthest corner and its nearest neighbour give a trial direction.
    # Refine with opposite edges, to avoid extrapolating one noisy short step.
    points = [c.center for c in circles]
    center = _mean(points)
    offsets = [p - center for p in points]
    corner = max(offsets, key=lambda v: v.magnitude)
    distances = [p - corner for p in offsets if p is not corner]
    nearest = min(distances, key=lambda v: v.magnitude)
    clearance = 2 * (max(c.radius for c in circles) + tol)
    if nearest.magnitude <= clearance:
        return None
    u = nearest.normalize()
    v = u.orthogonal()
    if v.dot(corner) > 0:
        v = -v
    opposite = max(offsets, key=(u + v).dot)
    side1 = max(offsets, key=(u - v).dot)
    side2 = max(offsets, key=(v - u).dot)
    a, b = side1 - corner + opposite - side2, side2 - corner + opposite - side1
    long_edge = max((a, b), key=lambda d: d.magnitude)
    if long_edge.magnitude <= clearance:
        return None
    u = long_edge.normalize()
    v = u.orthogonal()
    nx, dx = _axis_fit([u.dot(p) for p in offsets], tol)
    ny, dy = _axis_fit([v.dot(p) for p in offsets], tol)
    if nx * ny != len(points) or nx < 2 or dx <= clearance or (ny > 1 and dy <= clearance):
        return None
    # Never materialise the Cartesian product of the projected coordinates.
    occupied = set()
    worst = 0.
    for p in offsets:
        i = round(u.dot(p) / dx + (nx - 1) / 2)
        j = round(v.dot(p) / dy + (ny - 1) / 2) if ny > 1 else 0
        if not (0 <= i < nx and 0 <= j < ny) or (i, j) in occupied:
            return None
        occupied.add((i, j))
        ideal = u * ((i - (nx - 1) / 2) * dx) + v * ((j - (ny - 1) / 2) * dy)
        worst = max(worst, p.distance(ideal))
        if worst > tol:
            return None
    return dict(center_mm=list(center), shape=[nx, ny], pitch_mm=[dx, dy],
                direction_deg=degrees(u.angle) % 180, max_error_mm=worst)


def _hole_feature(circles, tol, *, guide=None):
    marked = circles[0].role == "hole"
    params = _ring(circles, tol) if len(circles) > 3 or marked or guide else None
    evidence = ["equal_radii", "distinct_nonoverlapping_slots"]
    doubts = ["hole_function_unverified"]
    support = []
    if params is not None:
        kind = "hole_ring"
        evidence.append("full_equal_angular_spacing")
        if guide:
            if (guide.center.distance(Vec2(params["center_mm"])) > tol
                    or abs(guide.radius - params["pitch_diameter_mm"] / 2) > tol):
                return None
            evidence.append("matching_pitch_guide")
            support.append(guide.handle)
        elif len(circles) == 4:
            doubts.append("also_square_array")
    else:
        if guide:
            return None
        params = _array(circles, tol)
        if params is None:
            return None
        kind = "hole_array"
        evidence.append("complete_regular_lattice")
    radii = [c.radius for c in circles]
    params.update(count=len(circles), radius_mm=fsum(radii) / len(radii),
                  radius_spread_mm=max(radii) - min(radii))
    if marked:
        evidence.append("hole_layer_hint")
    confidence = "high" if support else "medium" if marked else "low"
    return _feature(kind, circles, confidence, evidence, params, support=support, doubts=doubts)


def _separate(circles, tol):
    # Try large empty strips only. Small distortions must not split a
    # defective pattern into an arbitrary collection of short rows.
    widest = 0.
    split = None
    for axis in (0, 1):
        values = sorted(circles, key=lambda c: c.center[axis])
        gaps = [b.center[axis] - a.center[axis] for a, b in zip(values, values[1:])]
        # Several repeated views can have the very same inter-view gap.
        ranked = sorted(gaps, reverse=True)
        for i in range(len(values) // 3):
            rest = ranked[i + 1]
            if rest <= 2 * values[0].radius + tol:
                break
            if ranked[i] > max(widest, 2.2 * rest):
                widest = ranked[i]
                cuts = [0, *(j + 1 for j, gap in enumerate(gaps) if gap >= ranked[i]), len(values)]
                split = [values[a:b] for a, b in zip(cuts, cuts[1:])]
                break
    return split


def _shells(group, tol):
    # One well-spread triangle estimates the common centre even with an
    # unrelated inner circle. It proposes bands only, never proves a ring.
    if len(group) < 5:
        return
    points = [c.center for c in group]
    a = max(points, key=_mean(points).distance)
    chord = max(points, key=a.distance) - a
    if chord.magnitude <= tol:
        return
    axis = chord.normalize()
    normal = axis.orthogonal()
    side = max((p - a for p in points), key=lambda d: abs(normal.dot(d)))
    height = normal.dot(side)
    if abs(height) <= tol:
        return
    offset = side.dot(side - chord) / (2 * height)
    center = a + chord * .5 + normal * offset
    fits = []
    for band in _bands(group, lambda c: c.center.distance(center), 2 * tol):
        # A broken lattice can contain several perfect four-corner squares.
        if not 5 <= len(band) < len(group):
            continue
        result = _hole_feature(band, tol)
        if (result and result["kind"] == "hole_ring"
                and center.distance(Vec2(result["parameters"]["center_mm"])) <= 2 * tol):
            result["uncertainties"].append("subset_of_radius_group")
            fits.append(result)
    if 2 * sum(len(f["members"]) for f in fits) > len(group):
        yield from fits


def _unguided(circles, scene):
    pending = [(circles, 0)]
    while pending:
        group, depth = pending.pop()
        if len(group) < 3:
            continue
        if result := _hole_feature(group, scene.tol):
            yield result
            continue
        shells = list(_shells(group, scene.tol))
        if shells:
            yield from shells
            continue
        split = _separate(group, scene.tol)
        if split:
            if depth < 8:
                pending.extend((part, depth + 1) for part in split)
                continue
            scene.limits["partition_depth"] += 1


def circle_patterns(scene):
    guides = SpatialIndex(scene.tol)
    layers = defaultdict(list)
    for curve in scene.curves:
        if curve.arc is not None:
            continue
        if curve.role == "axis":
            guides.add(curve.center, curve.radius, curve)
        elif curve.role in ("hole", "neutral"):
            layers[curve.layer].append(curve)
    for layer in layers.values():
        for group in _bands(layer, lambda c: c.radius, scene.tol):
            if len(group) < 3:
                continue
            guided = defaultdict(list)
            by_handle = {}
            for circle in group:
                try:
                    hits = [g for g in guides.near(circle.center)
                            if abs(g.center.distance(circle.center) - g.radius) <= scene.tol]
                except ProbeLimit:
                    scene.limits["guide_probes"] += 1
                    continue
                if len(hits) == 1:
                    g = hits[0]
                    guided[g.handle].append(circle)
                    by_handle[g.handle] = g
            used = set()
            for h, subset in guided.items():
                if len(subset) >= 3 and (result := _hole_feature(subset, scene.tol, guide=by_handle[h])):
                    yield result
                    used.update(c.handle for c in subset)
            yield from _unguided([c for c in group if c.handle not in used], scene)


def _reflection(group, index, axis, tol):
    handle, a, u, length = axis
    normal = u.orthogonal()
    pairs = {}
    worst = 0.
    for c in group:
        along, side = (c.center - a).dot(u), (c.center - a).dot(normal)
        if not -tol <= along <= length + tol or abs(side) <= tol:
            return None
        target = c.center - normal * (2 * side)
        hits = [p for p in index.near(target) if p.center.distance(target) <= tol
                and abs(p.radius - c.radius) <= tol]
        if len(hits) != 1:
            return None
        other = hits[0]
        pairs[c.handle] = other.handle
        worst = max(worst, other.center.distance(target), abs(c.radius - other.radius))
    if any(pairs.get(b) != a for a, b in pairs.items()):
        return None
    return _feature("mirror_symmetry", group, "medium",
                    ["explicit_axis", "mutual_reflection", "paired_radii"],
                    dict(direction_deg=degrees(u.angle) % 180, max_error_mm=worst,
                         pairs=sorted([a, b] for a, b in pairs.items() if a < b)),
                    support=[handle], doubts=["intent_unknown"])


def mirror_patterns(scene, grouped):
    # A complete mirror mapping fixes the centroid. Probe only finite axes
    # near that point, and do not re-describe known ring/array members.
    groups = defaultdict(list)
    for c in scene.curves:
        if c.arc is None and c.handle not in grouped and c.role in ("hole", "neutral"):
            groups[c.layer].append(c)
    if not any(len(g) >= 4 for g in groups.values()):
        return
    axes = SpatialIndex(scene.tol)
    for (_, role), lines in scene.lines.items():
        if role == "axis":
            for h, a, b in lines:
                length = a.distance(b)
                axes.add((a + b) * .5, length / 2, (h, a, (b - a).normalize(), length))
    for group in groups.values():
        if len(group) < 4 or len(group) % 2:
            continue
        center = _mean([c.center for c in group])
        try:
            candidates = [axis for axis in axes.near(center)
                          if abs((center - axis[1]).det(axis[2])) <= scene.tol
                          and -scene.tol <= (center - axis[1]).dot(axis[2]) <= axis[3] + scene.tol]
            if len(candidates) > 4:
                scene.limits["mirror_axes"] += 1
                continue
            if not candidates:
                continue
            index = SpatialIndex(scene.tol)
            for c in group:
                index.add(c.center, 0, c)
            for axis in candidates:
                if result := _reflection(group, index, axis, scene.tol):
                    yield result
        except ProbeLimit:
            scene.limits["mirror_probes"] += 1


@dataclass
class _Run:
    handle: str
    lo: float
    hi: float
    offset: float
    drift: float


def _frames(lines, tol):
    # Group orientations modulo a right angle. Cut at the largest gap, so
    # nearly horizontal lines do not split at the wrap-around boundary.
    quarter = pi / 2
    angles = sorted(((b - a).angle % quarter, h, a, b) for h, a, b in lines)
    cut = max(range(len(angles)), key=lambda i: (angles[i][0] - angles[i - 1][0]) % quarter)
    runs = [[], []]
    for angle, handle, a, b in angles[cut:] + angles[:cut]:
        d = b - a
        if not any(runs) or min(abs(d.dot(axis)) for axis in axes) > tol:
            if any(runs):
                yield axes, runs
            base = Vec2.from_angle(angle)
            axes = (base, base.orthogonal())
            origin = a
            runs = [[], []]
        i = int(abs(d.dot(axes[1])) > abs(d.dot(axes[0])))
        along, across = axes[i], axes[1 - i]
        lo, hi = sorted(((p - origin).dot(along) for p in (a, b)))
        drift = abs(d.dot(across))
        if drift <= tol:
            runs[i].append(_Run(handle, lo, hi, ((a + b) * .5 - origin).dot(across), drift))
    if any(runs):
        yield axes, runs


def _walls(runs, angle, tol):
    ordered = sorted(runs, key=lambda r: r.offset)
    for a, b in zip(ordered, ordered[1:]):
        gap = b.offset - a.offset
        overlap = min(a.hi, b.hi) - max(a.lo, b.lo)
        ratio = overlap / max(a.hi - a.lo, b.hi - b.lo)
        if gap > 2 * tol and overlap >= 4 * gap and ratio >= .8:
            yield _feature("wall_pair", [a, b], "medium",
                           ["wall_layer_hint", "adjacent_parallel_runs", "common_span"],
                           dict(direction_deg=angle, gap_mm=gap, overlap_mm=overlap,
                                overlap_ratio=ratio, max_drift_mm=max(a.drift, b.drift)),
                           doubts=["wall_function_unverified", "other_pairings_possible"])


@dataclass
class _Family:
    runs: list
    start: float
    end: float
    lo: float
    hi: float
    pitch: float
    error: float
    aligned: bool

    def covers(self, other, margin):
        return self.lo + margin <= other.start and self.hi - margin >= other.end


def _families(runs, tol):
    # Similar endpoints isolate groups in different views on the same layer.
    current = []
    for run in sorted(runs, key=lambda r: (r.lo, r.hi)):
        if current:
            first = current[0]
            margin = max(tol, (first.hi - first.lo) * .2)
            if abs(run.lo - first.lo) > margin or abs(run.hi - first.hi) > margin:
                if family := _family(current, tol):
                    yield family
                current = []
        current.append(run)
    if family := _family(current, tol):
        yield family


def _family(runs, tol):
    if len(runs) < 2:
        return None
    runs.sort(key=lambda r: r.offset)
    if any(b.offset - a.offset <= 2 * tol for a, b in zip(runs, runs[1:])):
        return None
    start, end = runs[0].offset, runs[-1].offset
    pitch = (end - start) / (len(runs) - 1)
    error = max(abs(r.offset - start - i * pitch) for i, r in enumerate(runs))
    lo, hi = max(r.lo for r in runs), min(r.hi for r in runs)
    aligned = all(lo - r.lo <= tol and r.hi - hi <= tol for r in runs)
    return _Family(runs, start, end, lo, hi, pitch, error, aligned)


def _grids(runs, angles, marked, scene):
    tol = scene.tol
    first, second = [list(_families(group, tol)) for group in runs]
    second.sort(key=lambda g: g.start + g.end)
    midpoints = [(g.start + g.end) / 2 for g in second]
    used = set()
    for a in first:
        mid = bisect_left(midpoints, (a.lo + a.hi) / 2)
        if len(second) > 16:
            scene.limits["grid_neighbors"] += 1
        start = max(0, min(mid - 8, len(second) - 16))
        for b in second[start:start + 16]:
            if b.runs[0].handle in used:
                continue
            regular = max(a.error, b.error) <= tol
            if not marked and (not regular or min(len(a.runs), len(b.runs)) < 3):
                continue
            # Common spans prove coverage of the extrema, without enumerating crossings.
            margin = -tol if marked else 2 * tol
            if not (a.covers(b, margin) and b.covers(a, margin)):
                continue
            members = a.runs + b.runs
            used.update(r.handle for r in members)
            evidence = ["orthogonal_families", "mutual_span"]
            if marked:
                evidence.append("axis_layer_or_linetype")
            if regular:
                evidence.append("regular_spacing")
            yield _feature("axis_grid", members, "medium" if marked else "low", evidence,
                           dict(directions_deg=angles, counts=[len(a.runs), len(b.runs)],
                                pitch_mm=[g.pitch if g.error <= tol else None for g in (a, b)],
                                max_drift_mm=max(r.drift for r in members)),
                           doubts=["grid_function_unverified"])
            break
    for families, angle in zip((first, second), angles):
        for group in families:
            if (group.runs[0].handle not in used and len(group.runs) >= 3
                    and group.aligned and group.error <= tol):
                yield _feature("linear_repeat", group.runs, "medium",
                               ["parallel", "aligned_extents", "equal_pitch"],
                               dict(direction_deg=angle, pitch_mm=group.pitch, count=len(group.runs),
                                    max_error_mm=group.error), doubts=["intent_unknown"])


def line_patterns(scene):
    for (_, role), lines in scene.lines.items():
        if len(lines) < 2:
            continue
        for axes, runs in _frames(lines, scene.tol):
            angles = [degrees(axis.angle) % 180 for axis in axes]
            if role == "wall":
                for group, angle in zip(runs, angles):
                    yield from _walls(group, angle, scene.tol)
            elif role in ("neutral", "axis"):
                yield from _grids(runs, angles, role == "axis", scene)

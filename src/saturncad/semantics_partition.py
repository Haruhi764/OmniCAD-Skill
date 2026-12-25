"""Conservative two-bank proof for equal-radius model-space circles, in mm."""
from collections import defaultdict
from dataclasses import dataclass
from math import ceil, degrees, floor, fsum, ulp

from .semantics_patterns import _bands, _hole_feature, _mean


@dataclass(frozen=True)
class _Stations:
    count: int
    pitch: float
    cut: int = 0
    divider: float = 0.
    gap: float = 0.
    missing: int = 0


def _stations(values, clearance, tol, bound):
    # Each projected station must contain the same number of actual centres.
    # Check the whole width of each band, not just its average position.
    bands = []
    size = None
    for band in _bands(values, float, 2 * tol):
        if len(band) < 3 or (size is not None and len(band) != size):
            return
        if bands and band[0] - bands[-1][1] <= clearance:
            return
        size = len(band)
        bands.append((band[0], band[-1], fsum(band) / size))
    n = len(bands)
    if n < 3:
        return
    means = [b[2] for b in bands]
    k = max(range(1, n), key=lambda i: means[i] - means[i - 1])
    gap = means[k] - means[k - 1]
    # Both sides need at least two repeats of the axial pitch.
    if 3 <= k <= n - 3:
        pitch = ((means[k - 1] - means[0]) + (means[-1] - means[k])) / (n - 2)
        # Four endpoint errors in the sum of the two occupied spans.
        uncertainty = 4 * bound / (n - 2)
        upper = pitch + uncertainty
        # A shift that still rounds to the next station is not a break,
        # even for tiny bores. Also reserve half a cell on each side
        # and require room for a complete circle between those cells.
        free = gap - 2 * bound - upper
        split = free > max(upper / 2, clearance)
    else:
        split = False
    if split:
        runs = ((0, k), (k, n))
    else:
        pitch = (means[-1] - means[0]) / (n - 1)
        runs = ((0, n),)
    if pitch <= clearance:
        return
    for start, end in runs:
        center = fsum(means[start:end]) / (end - start)
        for i in range(start, end):
            ideal = center + (i - (start + end - 1) / 2) * pitch
            lo, hi, _ = bands[i]
            if max(ideal - lo, hi - ideal) > tol:
                return
    if not split:
        return _Stations(n, pitch)
    # Is any integer pitch count consistent with both measurement intervals?
    # One missing column can look like a much wider strip in world X or Y.
    first = ceil((gap - 2 * bound) / upper)
    last = floor((gap + 2 * bound) / (pitch - uncertainty))
    missing = first - 1 if first <= last else 0
    return _Stations(n, pitch, k, (means[k - 1] + means[k]) / 2, gap, missing)


def _pair(group, previous, tol):
    # The outside corners of co-registered rectangular banks form a rectangle.
    # A diameter and the extrema normal to it give its two diagonals. Their
    # sum/difference supply a trial frame only. Every centre is checked below.
    points = [c.center for c in group]
    origin = max(points, key=_mean(points).distance)
    offsets = [p - origin for p in points]
    diagonal = max(offsets, key=lambda p: p.magnitude)
    normal = diagonal.orthogonal().dot
    other = max(offsets, key=normal) - min(offsets, key=normal)
    edge = max((diagonal + other, diagonal - other), key=lambda p: p.magnitude)
    clearance = 2 * (max(c.radius for c in group) + tol)
    # WCS subtraction, local projection and averaging can move an exact
    # interval endpoint by a few ulps. Widen the rejection interval only,
    # never the allowed residuals or the station band width.
    rounding = 8 * ulp(max(abs(origin.x), abs(origin.y), diagonal.magnitude))
    if edge.magnitude <= clearance or rounding >= tol:
        return
    axis = edge.normalize()
    cross = axis.orthogonal()
    cols = _stations(map(axis.dot, offsets), clearance, tol, tol + rounding)
    if not cols:
        return
    rows = _stations(map(cross.dot, offsets), clearance, tol, tol + rounding)
    if not rows or cols.count * rows.count != len(group) or bool(cols.cut) == bool(rows.cut):
        return
    if rows.cut:
        axis, cols, rows = cross, rows, cols

    banks = ([], [])
    for circle, point in zip(group, offsets):
        banks[axis.dot(point) > cols.divider].append(circle)
    if previous:
        # World-axis strips can fragment a rotated bank into rows. Only
        # coalesce them if no existing relationship crosses the proposed cut.
        left = {c.handle for c in banks[0]}
        for f in previous:
            if not (left.isdisjoint(f["members"]) or left.issuperset(f["members"])):
                return
    pair = []
    for bank, width in zip(banks, (cols.cut, cols.count - cols.cut)):
        # Reuse the complete 2-D lattice check (unique slots and Euclidean
        # residuals). A valid half must never escape when its partner fails.
        feature = None
        if previous:
            handles = sorted(c.handle for c in bank)
            feature = next((f for f in previous if f["members"] == handles), None)
        if feature is None:
            feature = _hole_feature(bank, tol)
        if not feature or feature["kind"] != "hole_array":
            return
        if sorted(feature["parameters"]["shape"]) != sorted((width, rows.count)):
            return
        pair.append(feature)
    if not cols.missing:
        for feature in pair:
            feature["evidence"].extend(("aligned_rectangular_banks", "nonintegral_gap_at_fitted_pitch"))
            feature["uncertainties"].append("partition_intent_unverified")
            feature["parameters"]["partition"] = dict(
                center_gap_mm=cols.gap, pitch_mm=cols.pitch,
                direction_deg=degrees(axis.angle) % 180, shared_rows=rows.count)
    return pair, cols.missing


def rectangular_banks(eligible, holes, tol):
    """Revisit whole radius cohorts only. Never mine leftovers or expand a search tree."""
    if len(eligible) < 18 or (len(holes) == 1 and len(holes[0]["members"]) == len(eligible)):
        return holes, 0
    # circle_patterns uses these exact layer/radius bands, so a single
    # representative identifies a prior feature's entire cohort.
    representatives = {f["members"][0]: f for f in holes}
    layers = defaultdict(list)
    for c in eligible:
        layers[c.layer].append(c)
    added, withdrawn = [], set()
    ambiguous = 0
    for layer in layers.values():
        for group in _bands(layer, lambda c: c.radius, tol):
            if len(group) < 18:  # at least 3 x 3 actual centres per side
                continue
            previous = [representatives[c.handle] for c in group if c.handle in representatives]
            if any(f["kind"] != "hole_array" for f in previous):
                continue
            if len(previous) == 1 and len(previous[0]["members"]) == len(group):
                continue
            result = _pair(group, previous, tol)
            if not result:
                continue
            pair, missing = result
            if missing:
                ambiguous += len(group)
                if missing == 1 and len(previous) == 2 and sum(
                        len(f["members"]) for f in previous) == len(group):
                    withdrawn.update(f["id"] for f in previous)
                else:
                    # Retain existing wide-view context for edit review, but
                    # never infer a new pair from an integer-pitch gap.
                    for feature in previous:
                        feature["uncertainties"].append("possible_missing_stations")
            else:
                withdrawn.update(f["id"] for f in previous)
                added.extend(pair)
    return [f for f in holes if f["id"] not in withdrawn] + added, ambiguous

"""Independent cubic designs for the L-01 and I-01 examples.

The waterfront uses squared chords and C2 seams. The panel uses chord lengths
and natural ends. These are design choices, not inferred CAD defaults.
"""
import argparse
from bisect import bisect_right
from copy import deepcopy
from decimal import Decimal, localcontext
from fractions import Fraction as Q
from itertools import accumulate, product
from math import dist, hypot, isfinite
from pathlib import Path

import ezdxf
from saturncad import dxf, manifest, records, topology

from .__main__ import empty_directory
from .imperial import inspection_panel
from .landscape import waterfront


def _second_derivatives(p, h, closed):
    """Solve the small interpolation system once with two right-hand sides."""
    n = len(h) if closed else len(p)
    rows = [[Q(0)]*(n+2) for _ in range(n)]
    for i, row in enumerate(rows):
        if not closed and i in (0, n-1):
            row[i] = Q(1)  # natural end
            continue
        prev, nxt = (i-1) % n, (i+1) % n
        a, b = h[i-1], h[i]
        row[prev], row[i], row[nxt] = a, 2*(a+b), b
        for axis in (0, 1):
            row[n+axis] = 6*((p[nxt][axis]-p[i][axis])/b - (p[i][axis]-p[prev][axis])/a)
    # Strict diagonal dominance, exact fractions for the chosen increments.
    for i in range(n):
        pivot = rows[i][i]
        rows[i] = [v/pivot for v in rows[i]]
        for k in range(n):
            if k != i and rows[k][i]:
                rows[k] = [v-rows[k][i]*u for v, u in zip(rows[k], rows[i])]
    m = [row[-2:] for row in rows]
    return m + [m[0]] if closed else m


def control_net(points, *, closed):
    """Return the explicit manifest fields for one small, planar example."""
    p = [(Q(x), Q(y)) for x, y in points]
    if len(p) < 4 or (p[0] == p[-1]) != closed:
        raise ValueError("Expected an open sequence or an explicitly repeated seam point")
    h = [sum((x-y)**2 for x, y in zip(a, b)) if closed else Q(dist(a, b))
         for a, b in zip(p, p[1:])]
    if not all(h):
        raise ValueError("Consecutive stations must be distinct")
    m = _second_derivatives(p, h, closed)
    total = sum(h)
    knots = [Q(0)]*4 + list(accumulate(h)) + [total]*3
    # The second derivative is a linear B-spline with controls m. Integrate
    # twice and clamp both ends. Retain cumulative values in the DXF: this
    # keeps all of the waterfront's integer knot values exact on readback.
    v = [(p[1][k]-p[0][k])/h[0] - h[0]*(2*m[0][k]+m[1][k])/6 for k in (0, 1)]
    net = [p[0]]
    for i in range(len(p)+1):
        step = (knots[i+4]-knots[i+1])/3
        net.append(tuple(net[-1][k]+step*v[k] for k in (0, 1)))
        if i < len(m):
            step = (knots[i+4]-knots[i+2])/2
            v = [v[k]+step*m[i][k] for k in (0, 1)]
    if net[-1] != p[-1]:
        raise ArithmeticError("Endpoint not recovered")
    return {"degree": 3, "closed": closed, "knots": [float(x) for x in knots],
            "control_points": [[float(x), float(y)] for x, y in net]}


def variant(source):
    """Derive a separate DXF-only manifest, preserving the original entity IDs."""
    base = source["drawing_id"]
    closed, ids = {"L-01": (True, {"bank.island0", "bank.island1"}),
                   "I-01": (False, {"legend-flex"})}[base]
    job = deepcopy(source)
    job.update(drawing_id=base+"E", required_formats=["dxf"])
    items = {e["id"]: e for e in job["entities"]}
    if {e["id"] for e in job["entities"] if e["type"] == "spline"} != ids:
        raise ValueError("Unexpected source spline inventory")
    label = items["title.text1" if closed else "no"]
    if label["text"] != base:
        raise ValueError("Source sheet number changed")
    label["text"] = job["drawing_id"]
    if not closed:
        # Allow room for the longer sheet number and the right-hand view label.
        items["title"]["insert"][0] = 17
        items["view"]["insert"][0] = 118
    boundary = "closed C2 seam" if closed else "open natural ends"
    spacing = "squared chord lengths" if closed else "chord lengths"
    for key in sorted(ids):
        e = items[key]
        e.update(control_net(e.pop("points"), closed=closed))
        e["source"] = f"{base} / {key} stations, explicit cubic, cumulative {spacing}, {boundary}"
    job["requirements"].append(dict(id="explicit-curves", scope="required", entities=sorted(ids),
        source=f"{base} source stations and independently specified boundary conditions",
        statement=f"Check every station, cumulative {spacing} and {boundary}.", visual=True))
    return manifest.validate(job)


def _parameters(points, closed):
    # Recompute the expected grid without using the solver or its knot vector.
    with localcontext() as ctx:
        ctx.prec = 48
        p = [(Decimal(str(x)), Decimal(str(y))) for x, y in points]
        t = [Decimal(0)]
        for (x, y), (u, v) in zip(p, p[1:]):
            square = (u-x)**2+(v-y)**2
            t.append(t[-1]+(square if closed else square.sqrt()))
        return [Q(x) for x in t]


def _jet(net, knots, i, t):
    """Direct de Boor evaluation of value, d/du and d²/du² on a specified span."""
    def axis(k):
        v = [(p[k], Q(0), Q(0)) for p in net[i-3:i+1]]
        for r in (1, 2, 3):
            for j in range(3, r-1, -1):
                a, b, c = v[j-1]
                x, y, z = v[j]
                offset = i-3+j
                width = knots[offset+4-r]-knots[offset]
                alpha = (t-knots[offset])/width
                v[j] = (a+alpha*(x-a), b+alpha*(y-b)+(x-a)/width,
                        c+alpha*(z-c)+2*(y-b)/width)
        return v[3]
    return tuple(zip(axis(0), axis(1)))


def _read_net(entity):
    net = [(Q(float(p[0])), Q(float(p[1]))) for p in entity.control_points]
    return net, [Q(float(t)) for t in entity.knots]


def verify_curve(entity, points, *, closed, mm_per_unit):
    """Check the reopened net against the input stations, without refitting."""
    if not isfinite(mm_per_unit) or mm_per_unit <= 0:
        raise ValueError("Expected a positive finite unit scale")
    if (entity.dxftype() != "SPLINE" or entity.dxf.degree != 3 or
            entity.dxf.flags & 7 != int(closed) or len(entity.fit_points) or len(entity.weights)
            or len(entity.control_points) != len(points)+2 or any(p[2] for p in entity.control_points)):
        raise ValueError("Expected explicit unweighted WCS XY cubic")
    net, knots = _read_net(entity)
    grid = knots[3:-3]
    if (len(knots) != len(net)+4 or knots[:4] != [0]*4 or knots[-4:] != [knots[-1]]*4
            or any(a >= b for a, b in zip(grid, grid[1:]))):
        raise ValueError("Invalid clamped knot sequence")
    expected = _parameters(points, closed)
    drift = max(abs(t-u) for t, u in zip(grid, expected))/expected[-1]
    if drift > 1e-14:
        raise ValueError("Incorrect chord parameters")

    # Normalize for derivative comparisons only. u is dimensionless, so the
    # position and both derivative residuals can all be reported in mm.
    knots = [t/knots[-1] for t in knots]
    stations = [t/expected[-1] for t in expected]
    def residual(a, b):
        # Subtract before conversion to float. Small residuals on large WCS
        # coordinates would otherwise round to a misleading zero.
        return hypot(*(x-Q(y) for x, y in zip(a, b)))*mm_per_unit

    errors = []
    tool = entity.construction_tool()
    tool_errors = []
    for p, u in zip(points, stations):
        i = min(bisect_right(knots, u)-1, len(net)-1)
        errors.append(residual(_jet(net, knots, i, u)[0], p))
        tool_errors.append(dist(tool.point(float(u)*tool.max_t), (*p, 0))*mm_per_unit)
    joins = [(_jet(net, knots, i-1, knots[i]), _jet(net, knots, i, knots[i]))
             for i in range(4, len(net))]
    start = _jet(net, knots, 3, Q(0))
    end = _jet(net, knots, len(net)-1, Q(1))
    boundary = ([residual(start[k], end[k]) for k in (0, 1, 2)] if closed else
                [residual(jet[2], (0, 0)) for jet in (start, end)])
    continuity = [max(residual(a[k], b[k]) for a, b in joins) for k in (0, 1, 2)]
    if not all(e <= 1e-6 for e in errors + tool_errors + boundary + continuity):
        raise ValueError("Station, continuity or endpoint condition failed")
    return {"handle": entity.dxf.handle, "stations": points, "parameters": list(map(float, expected)),
            "spacing": "squared chord length" if closed else "chord length",
            "degree": 3, "controls": len(net), "knots": len(knots), "relative_grid_error": float(drift),
            "tool_station_errors_mm": tool_errors,
            "station_errors_mm": errors, "join_errors_mm": continuity,
            "boundary": "C2 seam" if closed else "natural", "boundary_errors_mm": boundary}


def _beziers(entity):
    net, knots = _read_net(entity)
    for i in range(3, len(net)):
        a, u, _ = _jet(net, knots, i, knots[i])
        b, v, _ = _jet(net, knots, i, knots[i+1])
        step = (knots[i+1]-knots[i])/3
        yield (a, tuple(x+step*d for x, d in zip(a, u)), tuple(x-step*d for x, d in zip(b, v)), b)


def _split(p):
    left, right = [p[0]], [p[-1]]
    while len(p) > 1:
        p = [tuple((x+y)/2 for x, y in zip(a, b)) for a, b in zip(p, p[1:])]
        left.append(p[0])
        right.append(p[-1])
    return tuple(left), tuple(reversed(right))


def island_separation(inner, outer):
    """Prove separation across layers by disjoint Bézier boxes, or leave it unresolved."""
    pending = [(a, b, 0) for a, b in product(_beziers(inner), _beziers(outer))]
    checked = 0
    while pending and checked < 10_000:
        a, b, level = pending.pop()
        checked += 1
        if any(max(x) < min(y) or max(y) < min(x) for x, y in zip(zip(*a), zip(*b))):
            continue
        if level >= 48:
            return {"separation_proved": False, "box_pairs": checked}
        # Alternate sides so each nested pair shrinks in both parameters.
        pending.extend((b, half, level+1) for half in _split(a))
    return {"separation_proved": checked > 0 and not pending, "box_pairs": checked}


def export(path):
    """Write new files only. Preserve machine checks and all review items."""
    out = empty_directory(path)
    reports = {}
    for recipe in (waterfront, inspection_panel):
        source = recipe()
        job = variant(source)
        code = job["drawing_id"]
        spec, drawing = out / f"{code}.json", out / f"{code}.dxf"
        records.write_json(spec, job)
        loaded = manifest.load(spec)
        dxf.save_new(dxf.build(loaded), drawing)
        doc = ezdxf.readfile(drawing)
        ids = dxf.indexed(doc.modelspace())
        mm = {"mm": 1., "in": 25.4}[source["units"]]
        curves = {e["id"]: verify_curve(ids[e["id"]], e["points"],
                  closed=source["drawing_id"] == "L-01", mm_per_unit=mm)
                  for e in source["entities"] if e["type"] == "spline"}
        scan = topology.inspect_topology(doc)
        audit = dxf.audit(doc, loaded)
        report = {"drawing_id": code, "source": source["drawing_id"], "units": source["units"],
                  "source_sha256": records.specification_digest(source),
                  "files": {p.name: records.digest(p) for p in (spec, drawing)},
                  "curves": curves, "topology": scan, "audit": audit}
        if code == "L-01E":
            report["islands"] = island_separation(ids["bank.island0"], ids["bank.island1"])
        records.write_json(out / f"{code}.checks.json", report)
        findings = audit.get("drafting", {}).get("findings", [])
        if (not records.clean(audit) or any(f["severity"] != "C" for f in findings)
                or not scan["complete"] or scan["status"] != "no_findings"
                or ("islands" in report and not report["islands"]["separation_proved"])):
            raise ValueError(f"{code} 检查未通过，详见 {code}.checks.json")
        reports[code] = report
    return reports


def main():
    parser = argparse.ArgumentParser(description="生成两张独立的显式三次样条变体，并回读检查。")
    parser.add_argument("--out", type=Path, required=True, help="空的本地目录或新目录")
    reports = export(parser.parse_args().out)
    for code, report in reports.items():
        curves = report["curves"].values()
        error = max(max(c["station_errors_mm"]) for c in curves)
        print(f"{code}  样条 {len(curves)}  最大过点偏差 {error:.3g} mm  拓扑 {report['topology']['status']}")
    print("图面和字体仍需人工复核。")


if __name__ == "__main__":
    main()

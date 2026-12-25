"""WCS oblique-dimension preflight and independent graphics verification."""
import math
import re

from ezdxf.math import Vec2


def plan(handle, first, second, base, axis_degrees, direction_degrees, *, max_extension,
         beyond_dimension_line=0.0):
    """Prepare one bounded native command. Use a DWG copy with WCS, ANGBASE=0, ANGDIR=0 and AUNITS=0."""
    if not isinstance(handle, str) or not re.fullmatch("[0-9A-F]+", handle):
        raise ValueError("Expected an uppercase hexadecimal dimension handle")
    points = tuple(tuple(point) for point in (first, second, base))
    if any(len(point) not in (2, 3) or (len(point) == 3 and point[2] != 0) for point in points):
        raise ValueError("Expected witnesses and base in the WCS XY plane")
    vectors = tuple(map(Vec2, points))
    numbers = (*vectors[0], *vectors[1], *vectors[2], axis_degrees,
               direction_degrees, max_extension, beyond_dimension_line)
    if not all(math.isfinite(x) for x in numbers) or max_extension <= 0 or beyond_dimension_line < 0:
        raise ValueError("Finite planar geometry and a positive extension budget are required")
    a, b, location = vectors
    if a.isclose(b):
        raise ValueError("Dimension witnesses coincide")
    axis = Vec2.from_deg_angle(axis_degrees)
    normal = axis.orthogonal()
    # Check the exact decimal angle sent to DIMEDIT. Decimal rounding
    # matters when a line is nearly parallel to the dimension axis.
    direction = float(f"{direction_degrees % 180:.12f}") % 180
    projection = Vec2.from_deg_angle(direction).dot(normal)
    if abs(projection) < 1e-12:
        raise ValueError("Extension direction is parallel to the dimension line")
    required = max(abs((location - p).dot(normal)) for p in (a, b))
    maximum = (required + beyond_dimension_line)/abs(projection)
    if not math.isfinite(maximum) or maximum > max_extension:
        raise ValueError(f"Oblique extensions need {maximum:.6g} drawing units, exceeding the declared budget")
    command = f'(command "_.DIMEDIT" "_Oblique" (handent "{handle}") "" "{direction:.12f}")'
    return {"script_form": command, "direction_deg": direction, "extension_bound": maximum}


def extension_angles(entity, line_tolerance):
    """Measure line directions from the actual cached graphics, independent of group 52."""
    if (entity.dimtype not in (0, 1) or not math.isfinite(line_tolerance) or line_tolerance <= 0):
        raise ValueError("Expected a linear dimension and positive digital tolerance")
    block = entity.get_geometry_block()
    if block is None:
        return [[], []]
    points = (entity.dxf.defpoint2, entity.dxf.defpoint3)
    output = [[], []]
    for line in block.query("LINE"):
        start = line.dxf.start
        vector = line.dxf.end - start
        if vector.magnitude <= line_tolerance:
            continue
        unit = vector.normalize()
        for index, point in enumerate(points):
            if (point-start).cross(unit).magnitude <= line_tolerance:
                output[index].append(math.degrees(vector.angle) % 180)
    return output

"""Native dimension construction and readback for manifest v2."""
import math
import re
from fractions import Fraction

from ezdxf.math import Vec2
from ezdxf.tools.text import plain_mtext

from . import omnigb, units
from .manifest import InvalidJob, number, point


NEW = omnigb.DIMENSIONS - {"linear_dimension"}
BASE_LENGTHS = {"dimtxt": 2.5, "dimasz": 1.8}
EXTRA_LENGTHS = {"dimexo": .625, "dimexe": 1.25, "dimgap": .625}


LINEAR_UNITS = {"decimal":2,"architectural":4,"fractional":5}


def validate_linear_style(spec, job):
    kind, version = spec["type"],job["version"]
    if "oblique_angle" in spec:
        raise InvalidJob("Native oblique dimension export is not supported on the verified AutoCAD route")
    if kind not in omnigb.LINEAR or version != 2:
        if {"dimlunit","dimdec"} & spec.keys():
            raise InvalidJob("Native linear dimension format requires manifest v2")
        if "display" in spec and not re.fullmatch(r"%%c<>(?: [A-Za-z][0-9]{1,2})?",spec["display"]):
            raise InvalidJob("Dimension display must preserve the native measurement")
        return
    format_ = spec.get("dimlunit","decimal")
    if format_ not in LINEAR_UNITS:
        raise InvalidJob("Unknown linear dimension format")
    if format_ != "decimal" and job.get("display_units",job["units"]) != "in":
        raise InvalidJob("Fractional and architectural dimensions require inch display units")
    if "dimdec" in spec and (type(spec["dimdec"]) is not int or not 0 <= spec["dimdec"] <= 8):
        raise InvalidJob("Dimension precision must be an integer from 0 to 8")
    if "display" in spec:
        label = spec["display"]
        if (not isinstance(label,str) or label.count("<>") != 1 or any(ord(c)<32 for c in label)
                or any(c in label for c in "{}") or "\\" in label.replace(r"\P","")):
            raise InvalidJob("Use one native measurement token and optional printable text or \\P")


def imperial_text(value, style):
    denominator = 2**style.get("dimdec",0)
    rounded = math.floor(abs(value)*denominator + .5)
    whole, numerator = divmod(rounded,denominator)
    sign = "-" if value < 0 and rounded else ""
    feet = ""
    unit = ""
    if style.get("dimlunit",2) == 4:
        foot_count, whole = divmod(whole,12)
        feet = f"{foot_count}'-" if foot_count else ""
        unit = '"'
    fraction = Fraction(numerator,denominator)
    stacked = rf"\S{fraction.numerator}/{fraction.denominator};" if fraction else ""
    inches = str(whole) if whole or not stacked or feet else ""
    spacer = " " if inches and stacked else ""
    return sign+feet+inches+spacer+stacked+unit


def validate(spec, tol):
    key, kind = spec["id"], spec["type"]
    number(spec["expected"], f"{key}.expected", 0)
    if kind in ("aligned_dimension", "angular_dimension"):
        a, b = (point(spec[k], key) for k in ("start", "end"))
        base = point(spec["base"], key)
        if math.dist(a, b) <= tol:
            raise InvalidJob(f"{key}: coincident dimension witnesses")
        if kind == "aligned_dimension":
            return
        center = point(spec["center"], key)
        if any(math.dist(center, item) <= tol for item in (a, b, base)):
            raise InvalidJob(f"{key}: coincident angular vertex and witness")
        first, second, location = ((Vec2(p) - Vec2(center)).angle_deg for p in (a, b, base))
        sweep = (second - first) % 360
        if not 0 < (location - first) % 360 < sweep < 180:
            raise InvalidJob(f"{key}: use a non-reflex angle and place the arc between its rays")
    else:
        point(spec["center"], key)
        number(spec["radius"], key, 0)
        number(spec["angle"], key)


def options(job, kind):
    scale = units.viewport_scale(job)
    lengths = BASE_LENGTHS
    if job["units"] != "mm" or "drafting" in job or kind in NEW:
        lengths = lengths | EXTRA_LENGTHS
    style = omnigb.style(job) if "drafting" in job else {}
    override = {key: style.get(key, value)*scale for key, value in lengths.items()}
    override.update(dimdec=style.get("dimdec", 4 if job["version"] == 2 else 2), dimdsep=46, dimzin=8)
    if kind == "angular_dimension":
        override.update(dimadec=override["dimdec"], dimaunit=0)
    elif job["version"] == 2:
        override["dimlfac"] = units.dimension_factor(job)
    if kind in omnigb.LINEAR and job.get("sheet", {}).get("architectural_ticks", False):
        override["dimblk"] = "ARCHTICK"
    return override


def draw(space, spec, attrs, job, text_style):
    kind = spec["type"]
    override = options(job, kind) | {"dimtxsty": text_style}
    if "display" in spec:
        override["dimpost"] = spec["display"]
    if "dimlunit" in spec:
        override["dimlunit"] = LINEAR_UNITS[spec["dimlunit"]]
    if "dimdec" in spec:
        override["dimdec"] = spec["dimdec"]
    if override.get("dimlunit",2) in (4,5):
        # Native AutoCAD format. The cache is rendered explicitly below because
        # ezdxf 1.4 renders linear values in decimal even with DIMLUNIT 4 or 5.
        override.update(dimfrac=0,dimzin=0)
    options_ = {"override": override, "dxfattribs": attrs}
    if kind in omnigb.LINEAR:
        angle = math.degrees(omnigb.axis(spec)) if kind == "aligned_dimension" else spec.get("angle", 0)
        dim = space.add_linear_dim(base=spec["base"], p1=spec["start"], p2=spec["end"],
                                   angle=angle, **options_)
        if kind == "aligned_dimension":
            dim.dimension.dxf.dimtype = (dim.dimension.dxf.dimtype & ~15) | 1
    elif kind == "angular_dimension":
        dim = space.add_angular_dim_3p(spec["base"], spec["center"], spec["start"], spec["end"], **options_)
    else:
        add = space.add_radius_dim if kind == "radius_dimension" else space.add_diameter_dim
        dim = add(spec["center"], radius=spec["radius"], angle=spec["angle"], **options_)
    d = dim.dimension
    if override.get("dimlunit",2) in (4,5):
        value = d.get_measurement()*override.get("dimlfac",1)
        display = spec.get("display","<>").replace("<>",imperial_text(value,override))
        saved = d.dxf.text
        d.dxf.text = display
        try:
            dim.render()
        finally:
            d.dxf.text = saved
    else:
        dim.render()
    return d


def cached_linear_measurement(entity):
    """Read the plotted cache using a parser independent of the formatter."""
    if entity.dimtype not in (0,1):
        return None
    style = entity.override()
    mode = style.get("dimlunit",2)
    block = entity.get_geometry_block()
    if block is None or mode not in (2,4,5) or any(style.get(k) for k in ("dimrnd","dimtol","dimlim")):
        return None
    labels = [part.plain_text() if part.dxftype()=="MTEXT" else part.dxf.text
              for part in block.query("TEXT MTEXT")]
    if len(labels)!=1:
        return None
    label = " ".join(labels[0].replace("\u00a0"," ").split())
    template = style.get("dimpost") or "<>"
    if template.count("<>")!=1:
        return None
    prefix, suffix = [" ".join(s.split()) for s in plain_mtext(template).split("<>")]
    if not label.startswith(prefix) or not label.endswith(suffix) or len(prefix)+len(suffix)>=len(label):
        return None
    value = label[len(prefix):len(label)-len(suffix)].strip()
    if mode == 2:
        separator = style.get("dimdsep",46)
        if not isinstance(separator,int) or not 0 <= separator <= 255:
            return None
        value=value.replace(chr(separator),".")
        return float(value) if re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)",value) else None
    if mode==4 and not value.endswith('"'):
        return None
    sign=-1 if value.startswith("-") else 1
    value=value.lstrip("-").rstrip('"').strip()
    feet=0
    if mode==4 and "'" in value:
        parts=value.split("'")
        if len(parts)!=2 or not parts[0].strip().isdigit():
            return None
        feet=int(parts[0])
        value=parts[1].lstrip(" -")
    tokens=value.split()
    if not tokens or len(tokens)>2 or any(re.fullmatch(r"\d+(?:/\d+)?",t) is None for t in tokens):
        return None
    try:
        if len(tokens)==2 and (not tokens[0].isdigit() or "/" not in tokens[1]):
            return None
        inches=sum(Fraction(token) for token in tokens)
    except (ValueError,ZeroDivisionError):
        return None
    return sign*float(12*feet+inches)


def cache_evidence(entity, model_tol, *, modelspace=True):
    displayed = cached_linear_measurement(entity)
    if displayed is None:
        return None
    style = entity.override()
    factor = style.get("dimlfac",1)
    if factor < 0:
        factor=1. if modelspace else -factor
    measurement = entity.get_measurement()
    precision = style.get("dimdec",4)
    if not isinstance(measurement,(int,float)) or not isinstance(precision,int) or not 0 <= precision <= 8:
        return None
    rounding = 2**(-precision) if style.get("dimlunit",2) in (4,5) else 10**(-precision)
    expected = measurement*factor
    return {"measured":measurement,"display_expected":expected,"cached_display":displayed,
            "matches":abs(displayed-expected)<= .5*rounding+max(abs(factor)*model_tol,1e-10)}


def geometry_errors(spec, entity, tol):
    kind = spec["type"]
    applicable = {"linear_dimension": 0, "aligned_dimension": 1, "angular_dimension": 5,
                  "radius_dimension": 4, "diameter_dimension": 3}
    if entity.dimtype != applicable[kind]:
        return ["native dimension type"]
    angle = omnigb.axis(spec)
    normal = Vec2(-math.sin(angle), math.cos(angle))
    errors = []
    if kind in omnigb.LINEAR:
        witnesses = (entity.dxf.defpoint2, entity.dxf.defpoint3)
        cache = cache_evidence(entity,tol)
        if cache is None or not cache["matches"]:
            errors.append("dimension display cache")
        if abs((Vec2(entity.dxf.defpoint) - Vec2(spec["base"])).dot(normal)) > tol:
            errors.append("dimension line placement")
        if kind == "linear_dimension" and abs((entity.dxf.angle-math.degrees(angle)+180) % 360-180) > 1e-6:
            errors.append("dimension angle")
    elif kind == "angular_dimension":
        witnesses = (entity.dxf.defpoint2, entity.dxf.defpoint3)
        center = entity.dxf.defpoint4
        origin = Vec2(center)
        if origin.distance(Vec2(spec["center"])) > tol or abs(
            origin.distance(Vec2(entity.dxf.defpoint)) - origin.distance(Vec2(spec["base"]))
        ) > tol:
            errors.append("angular vertex or arc position")
    else:
        witnesses = ()
        a, b = Vec2(entity.dxf.defpoint), Vec2(entity.dxf.defpoint4)
        radial = Vec2.from_deg_angle(spec["angle"], spec["radius"])
        origin = Vec2(spec["center"])
        expected = (origin, origin+radial) if kind == "radius_dimension" else (origin+radial, origin-radial)
        if max(a.distance(expected[0]), b.distance(expected[1])) > tol:
            errors.append("radial center, radius or direction")
    if any(Vec2(actual).distance(Vec2(spec[key])) > tol or abs(actual.z) > tol
           for actual, key in zip(witnesses, ("start", "end"))):
        errors.append("dimension witnesses")
    measured = entity.get_measurement()
    measurement_tol = 1e-6 if kind == "angular_dimension" else tol
    if abs(measured-spec["expected"]) > measurement_tol or entity.dxf.text not in ("", "<>"):
        errors.append("dimension measurement or override")
    return errors


def style_errors(spec, entity, job):
    kind = spec["type"]
    style = entity.override()
    expected = options(job, kind)
    if "dimlunit" in spec:
        expected["dimlunit"] = LINEAR_UNITS[spec["dimlunit"]]
    if "dimdec" in spec:
        expected["dimdec"] = spec["dimdec"]
    if expected.get("dimlunit",2) in (4,5):
        expected.update(dimfrac=0,dimzin=0)
    watched = ("dimlunit","dimfrac","dimzin","dimlfac", "dimtxt", "dimasz", "dimexo", "dimexe", "dimgap", "dimdec",
               "dimadec", "dimaunit", "dimblk")
    return [key for key in watched if key in expected and (
        (style.get(key) != expected[key]) if isinstance(expected[key], str)
        else not math.isclose(style.get(key, 0), expected[key], abs_tol=1e-10, rel_tol=1e-8)
    )]

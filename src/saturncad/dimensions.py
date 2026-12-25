"""Native dimension construction and readback for manifest v2."""
import math
import re
import unicodedata
from fractions import Fraction

from ezdxf.entities import DimStyleOverride
from ezdxf.math import Vec2
from ezdxf.tools.text import plain_mtext

from . import omnigb, units
from .manifest import InvalidJob, number, point


NEW = omnigb.DIMENSIONS - {"linear_dimension"}
BASE_LENGTHS = {"dimtxt": 2.5, "dimasz": 1.8}
EXTRA_LENGTHS = {"dimexo": .625, "dimexe": 1.25, "dimgap": .625}


LINEAR_UNITS = {"decimal":2,"architectural":4,"fractional":5}


def display_template(spec):
    """DIMLUNIT=4 supplies the inch mark. Keep the native measurement token."""
    post=spec.get("display","")
    if spec.get("dimlunit")=="architectural":
        post=post.replace('<>"','<>')
    return post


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
        if (not isinstance(label,str) or label.count("<>") != 1 or any(unicodedata.category(c) in {"Cc","Cf"} for c in label)
                or any(token in label for token in ('<>""',"%<"))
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
    if kind in omnigb.LINEAR:
        # The fresh Standard style omits DIMTAD (renderer fallback 0), but
        # serialization materializes 1. Keep the intended break about the text
        # across reload / REGEN without changing the user's style table.
        # The persisted default is ByBlock. A fresh renderer would use
        # ByLayer instead, losing the owning entity's colour on regeneration.
        override.update(dimtad=0, dimclrd=0, dimclre=0, dimclrt=0)
        if "dimexo" not in override:
            # A legacy unprofiled mm manifest drew flush extension lines.
            # Standard writes .625 / 1.25 on save even if the new renderer
            # used 0 / 0. Preserve the original stroke endpoints on REGEN.
            override.update(dimexo=0., dimexe=0., dimgap=.625)
    if kind in omnigb.LINEAR and job.get("sheet", {}).get("architectural_ticks", False):
        override["dimblk"] = "ARCHTICK"
    return override


def draw(space, spec, attrs, job, text_style):
    kind = spec["type"]
    override = options(job, kind) | {"dimtxsty": text_style}
    if "display" in spec:
        override["dimpost"] = display_template(spec)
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
    render_cache(dim)
    return dim.dimension


class _DecimalCacheStyle(DimStyleOverride):
    """Bridge the difference between a stored DXF zero and ezdxf's xround."""

    def get(self, attribute, default=None):
        value = super().get(attribute, default)
        # Standard writes DIMRND=0 on save. DXF means no rounding increment.
        # ezdxf 1.4.5 instead rounds to an integer if handed a numeric zero.
        # Translate the renderer's read only. Never write None into DSTYLE.
        if attribute == "dimrnd" and value == 0:
            return None
        return value


def render_cache(dim):
    """Use the actual style and measurement for an authored dimension's display.

    For a new or scratch drawing only. The DXF measurement token must survive
    renderer errors as well as normal execution. No user-provided numeric text.
    """
    d=dim.dimension
    if d.dimtype in (0,1) and dim.get("dimlunit",2)==2 and dim.get("dimrnd")==0:
        _DecimalCacheStyle(d, dim.dimstyle_attribs).render()
        return
    if d.dimtype not in (0,1) or dim.get("dimlunit",2) not in (4,5):
        dim.render()
        return
    saved=d.dxf.text
    template=dim.get("dimpost") or "<>"
    if (saved not in ("","<>") or template.count("<>")!=1
            or not 0<=dim.get("dimdec",0)<=8 or not dim.get("dimlfac",1)>0
            or any(dim.get(k) for k in ("dimrnd","dimtol","dimlim"))):
        raise ValueError("Unverified imperial measurement or override")
    value=d.get_measurement()*dim.get("dimlfac",1)
    d.dxf.text=template.replace("<>",imperial_text(value,dim))
    try:
        dim.render()
    finally:
        d.dxf.text=saved


def cached_linear_measurement(entity):
    """Read the plotted cache using a parser independent of the formatter."""
    if entity.dimtype not in (0,1):
        return None
    style = entity.override()
    mode = style.get("dimlunit",2)
    block = entity.get_geometry_block()
    if block is None or mode not in (2,4,5) or any(style.get(k) for k in ("dimrnd","dimtol","dimlim")):
        return None
    labels = list(block.query("TEXT MTEXT"))
    if len(labels)!=1:
        return None
    part = labels[0]
    if part.dxf.invisible or (part.dxftype()=="TEXT" and part.dxf.text_generation_flag):
        return None
    if part.dxf.layer in entity.doc.layers:
        layer = entity.doc.layers.get(part.dxf.layer)
        if not layer.dxf.plot or layer.is_off() or layer.is_frozen():
            return None
    content = part.plain_text() if part.dxftype()=="MTEXT" else part.dxf.text
    label = " ".join(content.replace("\u00a0"," ").split())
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
    if mode==4:
        if not value.endswith('"'):
            return None
        value=value[:-1].rstrip()
    sign=-1 if value.startswith("-") else 1
    value=value.removeprefix("-")
    feet=0
    if mode==4 and "'" in value:
        match=re.fullmatch(r"([0-9]{1,16})'\s*-?\s*(.*)",value)
        if match is None:
            return None
        feet=int(match[1])
        value=match[2]
    # Parse the saved glyph sequence, not the expected formatter input.
    # Multiple signs, stray unit marks and improper fractions can otherwise
    # sum to precisely the right number while giving a misleading callout.
    match=re.fullmatch(r"(?:([0-9]{1,16})\s+)?([0-9]{1,16})/([0-9]{1,16})",value)
    if match:
        a,b=int(match[2]),int(match[3])
        if not 0<a<b:
            return None
        inches=int(match[1] or 0)+Fraction(a,b)
    elif re.fullmatch(r"[0-9]{1,16}",value):
        inches=int(value)
    else:
        return None
    if mode==4 and inches>=12:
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
    # Model tolerance applies to the underlying geometry, never to the
    # agreement of a plotted numeral with the *actual* saved measurement.
    if not all(math.isfinite(v) for v in (displayed,expected,rounding)):
        return None
    numerical = 8 * max(math.ulp(expected),math.ulp(displayed),math.ulp(rounding))
    if numerical >= rounding/2:
        return None  # cannot distinguish one display increment at this magnitude
    # A number lying within half a tick but between two ticks is not a
    # representation of the chosen precision, e.g. 40.004 with DIMDEC=2.
    on_tick = abs(displayed-round(displayed/rounding)*rounding) <= numerical
    return {"measured":measurement,"display_expected":expected,"cached_display":displayed,
            "matches":on_tick and abs(displayed-expected)<= .5*rounding+numerical}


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
    if kind in omnigb.LINEAR:
        expected["dimlunit"] = LINEAR_UNITS[spec.get("dimlunit","decimal")]
    if "dimdec" in spec:
        expected["dimdec"] = spec["dimdec"]
    if expected.get("dimlunit",2) in (4,5):
        expected.update(dimfrac=0,dimzin=0)
    watched = ("dimlunit","dimfrac","dimzin","dimlfac", "dimtxt", "dimasz", "dimexo", "dimexe", "dimgap", "dimdec",
               "dimadec", "dimaunit", "dimblk", "dimtad", "dimclrd", "dimclre", "dimclrt")
    return [key for key in watched if key in expected and (
        (style.get(key) != expected[key]) if isinstance(expected[key], str)
        else not math.isclose(style.get(key, 2 if key=="dimlunit" else 0), expected[key], abs_tol=1e-10, rel_tol=1e-8)
    )]

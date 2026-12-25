"""Original DXF records retained independently of ezdxf's entity exporter."""
from collections import Counter, defaultdict
from hashlib import sha256
import json
import math

from ezdxf.entities import factory
from ezdxf.lldxf.attributes import XType
from ezdxf.lldxf.loader import load_dxf_structure
from ezdxf.lldxf.tagger import ascii_tags_loader, binary_tags_loader
from ezdxf.lldxf.types import TYPE_TABLE

from . import leader_tokens


# These track a save or an allocation, not drawing settings. Report separately.
SAVE_VARS = frozenset({
    "$HANDSEED", "$VERSIONGUID", "$LASTSAVEDBY", "$TDCREATE", "$TDUCREATE",
    "$TDUPDATE", "$TDUUPDATE", "$TDINDWG", "$TDUSRTIMER",
})


def _number(code, value):
    # Compare typed numbers exactly. Never strip strings, handles or text runs.
    cast = TYPE_TABLE.get(code)
    if cast is None:
        return value
    try:
        result = cast(value)
    except ValueError:
        return value
    if isinstance(result, float) and not math.isfinite(result):
        raise ValueError(f"Non-finite DXF group {code}")
    return result


def _structure(path, encoding):
    with path.open("rb") as stream:
        if stream.read(22) == b"AutoCAD Binary DXF\r\n\x1a\x00":
            stream.seek(0)
            return load_dxf_structure(binary_tags_loader(stream.read()))
    with path.open(encoding=encoding, errors="surrogateescape") as stream:
        return load_dxf_structure(ascii_tags_loader(stream))


def _header(rows):
    result = {}
    name = None
    for row in rows:
        for code, value in row:
            if code == 9:
                name = value
                result.setdefault(name, []).append([])
            elif name is not None:
                result[name][-1].append([code, _number(code, value)])
    return result


def _collections(kind, row):
    """Variable-length data best observed before parsing into editable entities."""
    if kind in leader_tokens.LEADER_TYPES:
        return leader_tokens.leader_fields(row)
    fields = {}
    if kind == "LWPOLYLINE" and row.has_tag(91):
        identifiers = []
        vertex = -1
        for code, value in row:
            if code == 10:
                vertex += 1
            elif code == 91:
                identifiers.append([vertex, _number(code, value)])
        fields["vertices.ids"] = identifiers
    elif kind in {"HATCH", "MPOLYGON"}:
        # 91 starts the paths, 75 ends them. Pattern lines run from 78 to 98.
        group = None
        for code, value in row:
            if code == 91:
                group = fields["hatch.boundaries"] = []
            elif code == 78:
                group = fields["hatch.pattern"] = []
            elif code in (75, 98, 1001):
                group = None
            if group is not None:
                group.append([code, _number(code, value)])
    return fields


def read_records(path, encoding):
    """Keep compact original payloads. Only decode them again for changed keys."""
    sections = _structure(path, encoding)
    raw, payloads, handles, collections = {}, {}, set(), {}
    anonymous = Counter()
    for section in ("ENTITIES", "BLOCKS", "OBJECTS", "TABLES", "CLASSES", "ACDSDATA"):
        for row in sections.get(section, ()):
            kind = row[0].value
            if kind in {"SECTION", "ENDTAB"}:
                continue
            handle = row.get_first_value(105 if kind == "DIMSTYLE" else 5, None)
            if kind == "ACDSRECORD" and row.has_tag(320):
                # Binary ACIS data is stored outside the 3DSOLID entity.
                handle = "ref-" + row.get_first_value(320)
                anonymous[handle] += 1
                if anonymous[handle] > 1:
                    handle += f"@{anonymous[handle]}"
            elif handle is None:
                # Retain even records that the reader silently assigns a handle.
                anonymous[section] += 1
                handle = f"@{anonymous[section]}"
            elif handle.upper() in handles:
                raise ValueError(f"Duplicate record {section}:{kind}:{handle} in raw DXF")
            else:
                handles.add(handle.upper())
                if extras := _collections(kind, row):
                    collections[handle] = extras
            key = f"{section}:{kind}:{handle}"
            if key in raw:
                raise ValueError(f"Duplicate record {key} in raw DXF")
            # Same serialization as specification_digest, also for binary chunks.
            pairs = [(code, value.hex().upper() if isinstance(value, bytes) else value)
                     for code, value in row]
            payload = json.dumps(pairs, ensure_ascii=True, separators=(",", ":"), allow_nan=False)
            raw[key] = sha256(payload.encode("ascii")).hexdigest()
            payloads[key] = payload
    return raw, payloads, handles, _header(sections.get("HEADER", ())), collections


def _attribute_codes(kind, fields):
    codes = set()
    attrs = factory.cls(kind).DXFATTRIBS
    for name in fields:
        if not name.startswith("attr.") or name in {"attr.owner", "attr.handle"}:
            continue
        attr = attrs.get(name[5:])
        if attr is None or attr.code <= 0 or attr.xtype == XType.callback:
            continue
        codes.add(attr.code)
        if attr.xtype in (XType.point2d, XType.point3d, XType.any_point):
            codes.add(attr.code + 10)
            if attr.xtype != XType.point2d:
                codes.add(attr.code + 20)
    return codes


def _masked(payload, kind, fields):
    """Mask only the exact edited fields, never a whole handle or subclass."""
    row = json.loads(payload)
    codes = _attribute_codes(kind, fields) if fields else set()
    text = kind == "MTEXT" and "mtext.content" in fields
    xy = kind == "LWPOLYLINE" and "vertices.xy" in fields
    counts = Counter(code for code, _ in row) if codes or text else {}
    result = []
    protected = False
    app_depth = 0
    leader = kind in leader_tokens.LEADER_TYPES
    tags = leader_tokens.scoped_tags(row) if leader else ((None, c, v) for c, v in row)
    for scope, code, value in tags:
        if code == 101 or code >= 1000:
            protected = True  # embedded object or extended data
        if code == 102:
            app_depth += 1 if value.startswith("{") else -1
        # A colour or mask moved to AcDbEntity is outside the authorized
        # AcDbMLeader subclass even if it is the only occurrence in the row.
        shared = leader and code in leader_tokens.SHARED_CODES
        editable = scope == leader_tokens.MAIN or (scope is None and not shared)
        if editable and not protected and not app_depth:
            if code in codes and counts[code] == 1:
                continue
            if text and code in (1, 3) and counts[1] == 1:
                continue  # MTEXT is encoded in chunks of variable length.
            if xy and code in (10, 20):
                # Keep positions relative to per-vertex widths, IDs and bulges.
                result.append((code, None))
                continue
        number = _number(code, value)
        # The same numeric group may change owners without changing its flat
        # value list. An allowed outer attribute never authorizes nested tags.
        if shared and scope is not None:
            number = (scope, number)
        result.append((code, number))
    return result


def _group_changes(a, b):
    """Explain differences without exposing any text or binary payloads."""
    values = defaultdict(list)
    for code, value in a:
        values[code].append(value)
    other = defaultdict(list)
    for code, value in b:
        other[code].append(value)
    changed = {code for code in values.keys() | other.keys() if values[code] != other[code]}
    if not changed:  # Only interleaving changed, e.g. bulges moved between vertices.
        changed = {code for x, y in zip(a, b) if x != y for code in (x[0], y[0])}
    return sorted(changed)


def residual_drift(before, after, drift, authorized):
    """A change in an allowed text must not obscure a second change in XDATA."""
    old, new = before.get("tag_payloads", {}), after.get("tag_payloads", {})
    unresolved = {}
    for key in drift:
        _, kind, handle = key.split(":", 2)
        fields = authorized.get(handle, ())
        if key not in old or key not in new:
            unresolved[key] = None  # missing record, not a comparison of two bodies
            continue
        a, b = _masked(old[key], kind, fields), _masked(new[key], kind, fields)
        if a != b:
            unresolved[key] = _group_changes(a, b)
    return unresolved

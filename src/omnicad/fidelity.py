"""Independent, same-lineage CAD readback comparison with exact field scope."""
from collections import Counter
from pathlib import Path

import ezdxf
from ezdxf.lldxf.loader import load_dxf_structure
from ezdxf.lldxf.tagger import ascii_tags_loader

from .records import digest, specification_digest


def _value(value):
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return list(value)


def _raw_records(path, encoding):
    # Parse the original exchange tags. A TagCollector re-exports entities and
    # can drop the very fields under examination, such as MTEXT group 72.
    with path.open(encoding=encoding, errors="surrogateescape") as stream:
        sections = load_dxf_structure(ascii_tags_loader(stream))
    found = {}
    for section, rows in sections.items():
        if section not in {"ENTITIES", "BLOCKS", "OBJECTS", "TABLES"}:
            continue
        for row in rows:
            kind = row[0].value
            handle = row.get_first_value(105 if kind == "DIMSTYLE" else 5, None)
            if handle is not None:
                key = f"{section}:{kind}:{handle}"
                if key in found:
                    raise ValueError(f"Duplicate record {key} in raw DXF")
                found[key] = specification_digest([(t.code, t.value) for t in row])
    return found


def snapshot(path):
    path = Path(path)
    original = digest(path)
    doc = ezdxf.readfile(path)
    entities = {}
    for e in doc.entitydb.values():
        if not e.is_alive or e.dxftype() == "SECTION":
            continue
        fields = {f"attr.{name}": _value(value) for name, value in e.dxf.all_existing_dxf_attribs().items()}
        entities[e.dxf.handle] = fields | {"type": e.dxftype()}
        if e.dxftype() == "MTEXT":
            entities[e.dxf.handle]["mtext.content"] = e.all_columns_raw_content()
        elif e.dxftype() == "DIMENSION":
            entities[e.dxf.handle]["dimension.style_overrides"] = e.override().dimstyle_attribs
            try:
                measure = e.get_measurement()
                entities[e.dxf.handle]["dimension.measurement"] = _value(measure)
            except (TypeError, ValueError, NotImplementedError):
                entities[e.dxf.handle]["dimension.measurement"] = "unreadable"
    ordered = {layout.name: list(layout.get_redraw_order()) for layout in doc.layouts}
    raw = _raw_records(path, doc.output_encoding)
    if original != digest(path):
        raise ValueError("DXF changed during snapshot")
    return {"sha256": original, "entities": entities, "raw_tags": raw, "redraw_order": ordered,
            "units": doc.units}


def compare(before, after, allowed=None):
    """Field changes and raw drift are separate evidence, with no fuzzy equality."""
    allowed = {} if allowed is None else allowed
    a, b = before["entities"], after["entities"]
    if any(handle not in a or not isinstance(fields, list) or not fields
           or any(not isinstance(field, str) or field not in a[handle] for field in fields)
           for handle, fields in allowed.items()):
        raise ValueError("Allowed changes must identify known baseline handles and exact fields")
    changes, outside = {}, []
    categories = Counter()
    for handle in sorted(a.keys() & b.keys()):
        old, new = a[handle], b[handle]
        fields = sorted(name for name in old.keys() | new.keys()
                        if (name in old) != (name in new) or old.get(name) != new.get(name))
        if fields:
            changes[handle] = fields
            categories[old["type"]] += 1
            outside.extend([handle, name] for name in fields if name not in allowed.get(handle, ()))
    raw_before, raw_after = before["raw_tags"], after["raw_tags"]
    raw_drift = sorted(key for key in raw_before.keys() | raw_after.keys()
                       if raw_before.get(key) != raw_after.get(key))
    added, removed = sorted(b.keys()-a.keys()), sorted(a.keys()-b.keys())
    redraw_changed = before["redraw_order"] != after["redraw_order"]
    units_changed = before["units"] != after["units"]
    return {"before": before["sha256"], "after": after["sha256"], "changes_by_handle": changes,
            "changed_entities_by_type": dict(categories), "unexpected_fields": outside,
            "raw_tag_drift": raw_drift, "redraw_order_changed": redraw_changed, "units_changed": units_changed,
            "added": added, "removed": removed, "human_review_required": True,
            "observed_field_scope_clear": not (outside or added or removed or redraw_changed or units_changed)}

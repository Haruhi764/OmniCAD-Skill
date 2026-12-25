"""Independent, same-lineage CAD readback comparison with exact field scope."""
from collections import Counter
from pathlib import Path
import re

import ezdxf

from .fidelity_tags import read_records, residual_drift, SAVE_VARS
from .records import digest, specification_digest


def _value(value):
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return list(value)


def _compound(e, fields):
    """Collections which are not members of the DXF attribute namespace."""
    kind = e.dxftype()
    if kind == "LWPOLYLINE":
        points = e.get_points("xyseb")
        fields["vertices.xy"] = [list(p[:2]) for p in points]
        fields["vertices.widths"] = [list(p[2:4]) for p in points]
        fields["vertices.bulge"] = [p[4] for p in points]
    elif kind == "SPLINE":
        for name in ("control_points", "fit_points"):
            fields[f"spline.{name}"] = [list(p) for p in getattr(e, name)]
        for name in ("knots", "weights"):
            fields[f"spline.{name}"] = list(getattr(e, name))
    elif kind == "LEADER":
        fields["leader.vertices"] = [list(p) for p in e.vertices]
    elif kind in {"MULTILEADER", "MLEADER"}:
        fields["mleader.branches"] = [
            [[list(p) for p in line.vertices] for line in leader.lines]
            for leader in e.context.leaders]
        text = e.context.mtext
        if text is not None:
            fields["mleader.content"] = text.default_content
            fields["mleader.text_style"] = text.style_handle
    elif kind == "VIEWPORT":
        fields["viewport.frozen_layers"] = sorted(e.frozen_layers)
    elif kind == "INSERT":
        fields["insert.attributes"] = [a.dxf.handle for a in e.attribs]
    elif kind in {"ATTDEF", "ATTRIB"} and e.has_embedded_mtext_entity:
        nested = e.virtual_mtext_entity()
        fields["attribute.mtext"] = nested.text
        fields["attribute.flow_direction"] = nested.dxf.get("flow_direction")
    elif kind == "POLYLINE":
        fields["polyline.vertices"] = [v.dxf.handle for v in e.vertices]
    elif kind == "LTYPE":
        fields["linetype.pattern"] = [(t.code, _value(t.value)) for t in e.pattern_tags.tags]
    if e.xdata:
        fields["xdata"] = specification_digest({
            app: [(t.code, _value(t.value)) for t in tags]
            for app, tags in e.xdata.data.items()})


def _save_stamp(doc):
    meta = doc.rootdict.get("EZDXF_META")
    if meta is not None and meta.dxftype() == "DICTIONARY":
        stamp = meta.get("WRITTEN_BY_EZDXF")
        if (stamp is not None and stamp.dxftype() == "DICTIONARYVAR"
                and stamp.dxf.owner == meta.dxf.handle
                and re.fullmatch(r"[\d.]+ @ \d{4}-\d\d-\d\dT[\d:.+-]+", stamp.dxf.value)):
            return stamp.dxf.handle
    return None


def snapshot(path):
    return read_snapshot(path)[1]


def read_snapshot(path):
    """Return the document and evidence from the same read, before audit fixes."""
    path = Path(path)
    original = digest(path)
    doc = ezdxf.readfile(path)
    raw, payloads, handles, header, collections = read_records(path, doc.output_encoding)
    entities = {}
    for e in doc.entitydb.values():
        if not e.is_alive or e.dxftype() == "SECTION":
            continue
        # ezdxf synthesizes SEQENDs for INSERTs without attributes on load.
        if e.dxftype() == "SEQEND" and e.dxf.handle.upper() not in handles:
            continue
        fields = {f"attr.{name}": _value(value) for name, value in e.dxf.all_existing_dxf_attribs().items()}
        fields.update(collections.get(e.dxf.handle, ()))
        _compound(e, fields)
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
    order = {block.name: [e.dxf.handle for e in block] for block in doc.blocks}
    if original != digest(path):
        raise ValueError("DXF changed during snapshot")
    return doc, {"sha256": original, "entities": entities, "raw_tags": raw,
                 "tag_payloads": payloads, "redraw_order": ordered, "entity_order": order,
                 "header": header, "write_stamp": _save_stamp(doc), "units": doc.units}


def compare(before, after, allowed=None):
    """Field changes and raw drift are separate evidence, with no fuzzy equality."""
    allowed = {} if allowed is None else allowed
    a, b = before["entities"], after["entities"]
    if not isinstance(allowed, dict) or any(handle not in a or not isinstance(fields, list) or not fields
           or any(not isinstance(field, str) or field not in a[handle] for field in fields)
           for handle, fields in allowed.items()):
        raise ValueError("Allowed changes must identify known baseline handles and exact fields")
    changes, outside, authorized = {}, [], {}
    categories = Counter()
    for handle in sorted(a.keys() & b.keys()):
        old, new = a[handle], b[handle]
        fields = sorted(name for name in old.keys() | new.keys()
                        if (name in old) != (name in new) or old.get(name) != new.get(name))
        if fields:
            changes[handle] = fields
            categories[old["type"]] += 1
            authorized[handle] = set(fields).intersection(allowed.get(handle, ()))
            if handle == before.get("write_stamp") == after.get("write_stamp") and "attr.value" in fields:
                authorized[handle].add("attr.value")
            outside.extend([handle, name] for name in fields if name not in authorized[handle])
    raw_before, raw_after = before["raw_tags"], after["raw_tags"]
    raw_drift = sorted(key for key in raw_before.keys() | raw_after.keys()
                       if raw_before.get(key) != raw_after.get(key))
    residual = residual_drift(before, after, raw_drift, authorized)
    h1, h2 = before.get("header", {}), after.get("header", {})
    headers = {k for k in h1.keys() | h2.keys() if h1.get(k) != h2.get(k)}
    header_changes = sorted(headers - SAVE_VARS)
    added, removed = sorted(b.keys()-a.keys()), sorted(a.keys()-b.keys())
    redraw_changed = before["redraw_order"] != after["redraw_order"]
    first, second = before.get("entity_order", {}), after.get("entity_order", {})
    spaces = sorted(k for k in first.keys() | second.keys() if first.get(k) != second.get(k))
    order_changed = bool(spaces) or any("insert.attributes" in names or "polyline.vertices" in names
                                        for names in changes.values())
    units_changed = before["units"] != after["units"]
    return {"before": before["sha256"], "after": after["sha256"], "changes_by_handle": changes,
            "changed_entities_by_type": dict(categories), "unexpected_fields": outside,
            "raw_tag_drift": raw_drift, "unresolved_tag_drift": list(residual),
            "unresolved_group_codes": residual, "order_changed_spaces": spaces,
            "redraw_order_changed": redraw_changed, "entity_order_changed": order_changed,
            "units_changed": units_changed, "header_changes": header_changes,
            "save_metadata_changes": sorted(headers & SAVE_VARS),
            "added": added, "removed": removed, "human_review_required": True,
            "observed_field_scope_clear": not (outside or added or removed or redraw_changed or units_changed
                                                or order_changed or header_changes or residual)}

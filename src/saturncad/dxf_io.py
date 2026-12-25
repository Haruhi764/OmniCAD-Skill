"""Preserve explicitly written MTEXT flow absent from ezdxf's default output."""
from tempfile import SpooledTemporaryFile

from ezdxf.lldxf.const import DXF2000, DXF2018


_ATTRIBUTES = {"ATTRIB", "ATTDEF"}


def write_preserving_mtext(doc, destination):
    # In a generated drawing, a missing field is deliberate. Only explicit
    # horizontal flow is omitted by ezdxf's default-suppression rule.
    texts, handles = [], set()
    for e in doc.entitydb.values():
        if not e.is_alive:
            continue
        if e.dxftype() == "MTEXT":
            texts.append(e)
            if e.dxf.get("flow_direction") == 1:
                handles.add(e.dxf.handle)
        elif e.dxftype() in _ATTRIBUTES and e.has_embedded_mtext_entity:
            if doc.dxfversion < DXF2018:
                raise ValueError("Embedded attribute MTEXT requires DXF R2018 or later")
            if e.virtual_mtext_entity().dxf.get("flow_direction") == 1:
                handles.add(e.dxf.handle)
    if handles and doc.dxfversion < DXF2000:
        raise ValueError("Cannot preserve MTEXT flow in this DXF version")
    # R2018 embeds a second direction vector for columns. ezdxf otherwise
    # writes its default X direction there, overriding an explicit rotation.
    column_directions = [e for e in texts if doc.dxfversion >= DXF2018 and e.has_columns
                         and e.dxf.hasattr("rotation") and not e.dxf.hasattr("text_direction")]
    try:
        for e in column_directions:
            e.dxf.text_direction = e.get_text_direction()
        if not handles:
            doc.write(destination)
            return
        with SpooledTemporaryFile(max_size=4 << 20, mode="w+t", encoding="utf-8", newline="") as tags:
            doc.write(tags)
            tags.seek(0)
            _write_tags(tags, destination, handles)
    finally:
        for e in column_directions:
            e.dxf.discard("text_direction")


def _write_tags(source, destination, handles):
    entity_type = handle = subclass = None
    verified = set()
    for code, value in zip(source, source, strict=True):
        tag, payload = code.strip(), value.strip()
        if tag == "0":
            entity_type, handle, subclass = payload, None, None
        elif tag == "5" and (entity_type == "MTEXT" or entity_type in _ATTRIBUTES):
            handle = payload
        elif tag in {"100", "101"}:
            subclass = payload
        # ATTRIB/ATTDEF also use 72 outside the embedded object for alignment.
        if handle in handles and (
                (entity_type == "MTEXT" and subclass == "AcDbMText") or
                (entity_type in _ATTRIBUTES and subclass == "Embedded Object")):
            if tag == "72":
                if payload != "1":
                    raise ValueError(f"Unexpected serialized MTEXT flow for handle {handle}")
                verified.add(handle)
            elif tag in {"1", "3"} and handle not in verified:
                # Insert before the first chunk without reconstructing text.
                destination.write(" 72\n1\n")
                verified.add(handle)
        destination.write(code)
        destination.write(value)
    if handles != verified:
        raise ValueError("Could not preserve explicit flow on every MTEXT entity")

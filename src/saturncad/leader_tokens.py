"""MULTILEADER colour ownership in the original DXF tag stream.

A parsed LeaderLine has the same colour value for an omitted 92 and an
explicit ByBlock 92. Only the original record can distinguish these cases.
"""
import re

LEADER_TYPES = frozenset({"MULTILEADER", "MLEADER"})
MAIN = "AcDbMLeader"
_CONTEXT_FIELDS = {90: "mleader.context_color", 91: "mleader.background_color",
                   92: "mleader.background_transparency", 93: "mleader.context_block_color"}
SHARED_CODES = frozenset(_CONTEXT_FIELDS)
_END_DEPTH = {301: 0, 303: 1, 305: 2}


def scoped_tags(row):
    """Yield (path, code, value). Paths are ordinal, never derived from tag values.

    None = outside the subclass, MAIN = common MLeader attributes,
    () = context, (i,) = leader, (i, j) = leader line.
    A 304 at context level is text, even if its content is 'LEADER_LINE{'.
    Likewise 302 can be block attribute text outside the context.
    """
    active = seen_main = found = tail = False
    app_depth = 0
    path = None
    cluster = line = -1
    for code, value in row:
        if code == 102:
            app_depth += 1 if value.startswith("{") else -1
            if app_depth < 0:
                raise ValueError("MULTILEADER unmatched application group")
        elif not app_depth and not tail:
            if code == 101 or code >= 1000 or code == 100:
                if path is not None:
                    raise ValueError("MULTILEADER interrupted context")
                tail = code != 100
                active = not tail and value == MAIN
                if active:
                    if seen_main:
                        raise ValueError("MULTILEADER duplicate subclass")
                    seen_main = True
            elif active:
                if code == 300:
                    if found or value != "CONTEXT_DATA{":
                        raise ValueError("MULTILEADER invalid or duplicate context")
                    path = ()
                    found = True
                elif code == 302 and path is not None:
                    if path != () or value != "LEADER{":
                        raise ValueError("MULTILEADER misplaced leader")
                    cluster += 1
                    line = -1
                    path = (cluster,)
                elif code == 304 and path:
                    if len(path) != 1 or value != "LEADER_LINE{":
                        raise ValueError("MULTILEADER misplaced leader line")
                    line += 1
                    path = (cluster, line)
                elif code in _END_DEPTH:
                    if path is None or len(path) != _END_DEPTH[code] or value != "}":
                        raise ValueError(f"MULTILEADER invalid closing group {code}")
                    path = path[:-1] if path else None
        # Application payloads must neither create markers nor supply colour fields.
        scope = None
        if active and not app_depth and code != 102:
            scope = MAIN if path is None else path
        yield scope, code, value
    if not found or path is not None or app_depth:
        raise ValueError("MULTILEADER missing or incomplete context")


def _assign(record, key, code, value):
    if record[key] is not None:
        raise ValueError(f"MULTILEADER duplicate group {code} in the same scope")
    try:
        if type(value) is not int and not (
                isinstance(value, str) and re.fullmatch(r"[+-]?[0-9]+", value.strip())):
            raise ValueError
        record[key] = int(value)
    except ValueError:
        raise ValueError(f"MULTILEADER invalid integer group {code}") from None


def _unique_indices(records):
    # Indices restart for each cluster in ezdxf. Do not flatten or fill missing IDs.
    indices = [r["index"] for r in records if r["index"] is not None]
    if len(set(indices)) != len(indices):
        raise ValueError("MULTILEADER duplicate index in the same scope")


def leader_fields(row):
    """Return JSON-safe snapshot fields from one complete, unexported DXF record.

    Ordered lists retain scope even if IDs are absent. None means absence, never
    a resolved colour. The outer override mask and colours are DXF attributes.
    """
    fields = dict.fromkeys(_CONTEXT_FIELDS.values())
    common = set()
    clusters = []
    for path, code, value in scoped_tags(row):
        if path is None:
            continue
        if path == MAIN:
            if code in SHARED_CODES:
                if code in common:
                    raise ValueError(f"MULTILEADER duplicate outer group {code}")
                common.add(code)
            continue
        if not path:
            if code in _CONTEXT_FIELDS:
                _assign(fields, _CONTEXT_FIELDS[code], code, value)
        elif len(path) == 1:
            if code == 302:
                clusters.append({"index": None, "lines": []})
            elif code == 90:
                _assign(clusters[-1], "index", code, value)
        else:
            lines = clusters[-1]["lines"]
            if code == 304:
                lines.append({"index": None, "color": None})
            elif code in (91, 92):
                _assign(lines[-1], "index" if code == 91 else "color", code, value)
            # A line's repeating 90 tags identify breaks, not clusters.
    _unique_indices(clusters)
    for cluster in clusters:
        _unique_indices(cluster["lines"])
    fields["mleader.branch_colors"] = clusters
    return fields


def generated_color_errors(entity):
    """Reject unrequested colour overrides in SaturnCAD's MTEXT leader subset.

    This guard sees parsed values only. Use leader_fields on both original
    records for presence, ownership, and changes between inheritance modes.
    """
    from ezdxf.colors import BY_BLOCK_RAW_VALUE, BY_LAYER_RAW_VALUE

    errors = []
    for name in ("leader_line_color", "text_color"):
        if entity.dxf.get(name) != BY_BLOCK_RAW_VALUE:
            errors.append(f"mleader {name}")
    text = entity.context.mtext
    if text is not None and text.color not in (BY_BLOCK_RAW_VALUE, BY_LAYER_RAW_VALUE):
        errors.append("mleader context color")
    for i, leader in enumerate(entity.context.leaders):
        for j, line in enumerate(leader.lines):
            if line.color != BY_BLOCK_RAW_VALUE:
                errors.append(f"mleader branch color [{i}][{j}]")
    return errors

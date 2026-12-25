"""Backend boundary and the opt-in AutoCAD Windows adapter."""
from contextlib import contextmanager
import logging
import math
import ntpath
import re
import time
from pathlib import Path
from typing import NamedTuple, Protocol
from uuid import uuid4

from .dxf import LAYOUT, LEGACY_APPID
from .records import copy_new, digest
from .capabilities import (AUTOCAD_PROGID, VersionConflict, platform_name, require_registered_year,
                           session_identity)
from .supervisor import NativeBusy, classify


class CadBackend(Protocol):
    def publish(self, seed: Path, destination: Path, sheet: dict | None) -> dict:
        """Return artifacts and independently verified capabilities."""


class _BindingFailure(RuntimeError):
    """Document resolution already exhausted its read budget."""


def _transient_read(exc):
    if isinstance(exc, _BindingFailure):
        return None
    kind = classify(exc)
    if kind == "busy":
        return kind
    if kind == "worker_error" and isinstance(exc, AttributeError):
        return "stale_proxy"
    return None


READ_ATTEMPTS = 10


def _read_delay(attempt):
    time.sleep(min(.25*1.5**attempt, 1.25))


def _read(probe, *, rebind=None, document=None):
    """Bound retries to reads and method resolution. Never pass a write here."""
    previous = None
    for attempt in range(READ_ATTEMPTS):
        try:
            if rebind is None:
                return probe()
            if attempt or document is None:
                document = rebind()
            return probe(document)
        except Exception as exc:
            state = _transient_read(exc)
            if (not state or attempt == READ_ATTEMPTS-1
                    or state == previous == "stale_proxy"):
                raise
            previous = state
        _read_delay(attempt)


def ready_identity(app):
    """Wait briefly for read-only COM startup queries. Never replay a CAD write."""
    def probe():
        host = session_identity(app)
        if host.product == "autocad":
            _ = app.Documents.Count
        return host
    return _read(probe)


def _connect(client, expected_year):
    selected = require_registered_year(expected_year)
    progid = selected.progid if selected else AUTOCAD_PROGID
    try:
        app = _read(lambda: client.GetActiveObject(progid))
    except Exception as exc:
        if ((getattr(exc, "hresult", 0) or 0) & 0xffffffff) != 0x800401E3:
            raise
        if selected and not selected.allow_launch:
            raise VersionConflict(
                f"No running AutoCAD {expected_year} is visible through {progid}. "
                "The registration cannot safely launch it. Open the original input in the requested version."
            ) from exc
        # Recheck after ROT lookup. A concurrent registration change must not
        # redirect a version-specific launch.
        if require_registered_year(expected_year) != selected:
            raise VersionConflict("COM registration changed during lookup. Keep the DXF and retry after inspecting doctor.")
        app = client.Dispatch(progid) if progid == AUTOCAD_PROGID else client.DispatchEx(progid)
    host = ready_identity(app)
    path_mismatch = selected and (not ntpath.isabs(host.executable) or
                   ntpath.normcase(host.executable) != ntpath.normcase(selected.executable))
    if expected_year is not None and (host.year != expected_year or host.product != "autocad" or path_mismatch):
        actual = f"{host.product} {host.year}" if host.year is not None else "unverified"
        raise VersionConflict(
            f"AutoCAD {expected_year} requested; the COM session returned {actual} "
            "with an incompatible version, product or executable identity. "
            "No drawing was opened or changed. Open the original input manually in the requested release."
        )
    if (host.product != "autocad" or not ntpath.isabs(host.executable)
            or not ntpath.splitdrive(host.executable)[0] or ntpath.basename(host.executable).casefold() != "acad.exe"):
        raise RuntimeError("Live host identity is not confirmed full AutoCAD; use DXF exchange")
    return app


def connect(expected_year=None):
    if platform_name() != "win32":
        raise ValueError("AutoCAD COM requires Windows")
    try:
        import win32com.client
    except ImportError as exc:
        raise ValueError("AutoCAD COM requires the [autocad] extra") from exc
    return _connect(win32com.client, expected_year)


def _long_local_name(path):
    """Expand DOS names only. Do not follow links, map drives or match basenames."""
    if not path.is_absolute() or len(path.drive) != 2 or "~" not in str(path) or ".." in path.parts:
        return path
    from ctypes import WinDLL, c_wchar_p, c_uint32, create_unicode_buffer, get_last_error
    expand = WinDLL("kernel32", use_last_error=True).GetLongPathNameW
    expand.argtypes = (c_wchar_p, c_wchar_p, c_uint32)
    expand.restype = c_uint32
    buf = create_unicode_buffer(32768)
    size = expand(str(path), buf, len(buf))
    if 0 < size < len(buf):
        return Path(buf.value)
    # An Open wrapper can already name a new file in an existing short directory.
    # Only expand its parent when the leaf itself does not exist.
    if not size and get_last_error() == 2 and "~" in str(path.parent):
        size = expand(str(path.parent), buf, len(buf))
        if 0 < size < len(buf):
            return Path(buf.value) / path.name
    raise RuntimeError("Cannot safely expand a native document path")


def _full_path(document):
    # An unsaved tab may expose only a basename. Resolving it against the
    # worker's current directory would manufacture a match.
    value = document.FullName
    if isinstance(value, (str, Path)) and Path(value).is_absolute():
        return _long_local_name(Path(value))
    return None


def _document_id(document):
    """Keep the controlling IUnknown alive across dispatch wrappers and SaveAs."""
    try:
        dispatch = object.__getattribute__(document, "_oleobj_")
    except AttributeError:
        # Plain adapters can supply a stable document window handle instead.
        try:
            hwnd = object.__getattribute__(document, "HWND")
        except AttributeError:
            return None
        return ("window", hwnd) if isinstance(hwnd, int) and hwnd else None
    from pythoncom import IID_IUnknown
    return ("com", dispatch.QueryInterface(IID_IUnknown))


def _check_document(document, expected, identity):
    if _full_path(document) != expected or (identity is not None and _document_id(document) != identity):
        raise RuntimeError(f"Native document changed before operation on {expected.name}")


def _document_guard(document):
    """Bind even a caller-supplied rebind callback to the original document."""
    identity = _document_id(document)
    try:
        expected = _full_path(document)
    except AttributeError:
        if identity is not None:
            raise
        expected = None
    if expected is None and identity is not None:
        raise RuntimeError("Cannot confirm native document path")

    def check(candidate):
        if expected is not None:
            _check_document(candidate, expected, identity)
    return check


def active(app, expected):
    """Resolve a verified full path even if AutoCAD keeps a different tab active."""
    expected_path = expected.resolve()

    def matches(candidate):
        if candidate is None or _full_path(candidate) != expected_path:
            return False
        # Dynamic dispatch can expose FullName on the Open wrapper itself.
        # Confirm a document-only read before retaining the proxy.
        _ = candidate.ModelSpace.Count
        return True

    last = None
    previous_state = None
    for attempt in range(READ_ATTEMPTS):
        read_failure = None
        try:
            candidate = app.ActiveDocument
            if matches(candidate):
                return candidate
        except Exception as exc:
            if not _transient_read(exc):
                raise
            read_failure = exc
        try:
            documents = app.Documents
            for index in range(documents.Count):
                try:
                    candidate = documents.Item(index)
                    if matches(candidate):
                        return candidate
                except Exception as exc:
                    if not _transient_read(exc):
                        raise
                    if not read_failure or _transient_read(exc) == "busy":
                        read_failure = exc
        except Exception as exc:
            if not _transient_read(exc):
                raise
            if not read_failure or _transient_read(exc) == "busy":
                read_failure = exc
        state = _transient_read(read_failure) if read_failure else None
        if read_failure is not None:
            last = read_failure
            if state == previous_state == "stale_proxy":
                break
        previous_state = state
        if attempt < READ_ATTEMPTS-1:
            _read_delay(attempt)
    raise _BindingFailure(f"Could not bind exact AutoCAD document {expected.name}") from last


def ready_for_open(app):
    """Wait for the live host to become idle before issuing Open once."""
    def probe():
        read_state = getattr(app, "GetAcadState", None)
        if read_state is not None and not read_state().IsQuiescent:
            raise NativeBusy("AutoCAD did not become quiescent before opening the drawing")
    _read(probe)


class _ExistingTab(RuntimeError):
    """An open document cannot be claimed by a new job."""


def open_exact(app, path):
    ready_for_open(app)
    expected = path.resolve()

    def resolve():
        docs = app.Documents
        method = docs.Open
        # Check *after* waiting and resolving the method. A user may have
        # opened the target during either wait. An Open-only wrapper without
        # a native identity or a Close method is not a document.
        try:
            count = docs.Count
        except AttributeError:
            if _document_id(docs) is not None:
                raise
            count = 0
        for index in range(count):
            tab = docs.Item(index)
            if (_full_path(tab) == expected and
                    (_document_id(tab) is not None or callable(getattr(tab, "Close", None)))):
                raise _ExistingTab(f"Refusing to take ownership of an existing tab: {path.name}")
        return method

    method = _read(resolve)
    opened = method(str(expected), False)
    document = active(app, path)
    # Use the fresh document proxy. Only the native identity is retained
    # from the Open result, never its possibly stale dispatched methods.
    opened_id = _read(lambda: _document_id(opened))
    if _read(lambda: _document_id(document)) != opened_id:
        raise RuntimeError(f"AutoCAD changed documents after opening {path.name}")
    return document


def save_as(document, destination, format_code, *, rebind, check=None):
    """Resolve a possibly stale method before invoking the save exactly once."""
    if check is None:
        check = _read(lambda: _document_guard(document))

    def resolve(doc):
        method = doc.SaveAs
        check(doc)
        return method

    def refresh():
        logging.warning("Rebinding native document before %s", destination.name)
        return rebind()

    method = _read(resolve, document=document, rebind=refresh)
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(f"Refusing to overwrite {destination.name}")
    method(str(destination), format_code)


def layout_to_pdf(c,pdf,sheet):
    check = _read(lambda: _document_guard(c))
    identity = _read(lambda: _document_id(c))

    layout_name = LAYOUT
    if identity is not None and _read(lambda: getattr(c.Layouts, "Count", 0)):
        names = _read(lambda: {item.Name for item in c.Layouts})
        previous = LEGACY_APPID + "_SHEET"
        if previous in names:
            if LAYOUT in names:
                raise RuntimeError("Ambiguous paper layout")
            layout_name = previous

    def verify_layout(layout):
        if identity is not None:
            check(layout.Document)
            _require_active(c)
        return layout

    def current_layout():
        layout = c.ActiveLayout
        if layout.Name != layout_name:
            raise RuntimeError("AutoCAD did not activate the requested paper layout")
        return verify_layout(layout)

    def configuration(layout):
        return layout, str(layout.ConfigName).casefold()

    def media_names(layout):
        return layout, tuple(layout.GetCanonicalMediaNames())

    selected = _read(lambda: verify_layout(c.Layouts.Item(layout_name)))
    c.ActiveLayout = selected
    c.MSpace = False
    lay = _read(current_layout)
    lay.RefreshPlotDeviceInfo()
    lay, device = _read(configuration, document=lay, rebind=current_layout)
    if device != "dwg to pdf.pc3":
        lay.ConfigName="DWG To PDF.pc3"
        lay.RefreshPlotDeviceInfo()
    w,h=sheet["size_mm"]
    candidates=[]
    lay, names = _read(media_names, document=lay, rebind=current_layout)
    for name in names:
        media=re.search(r"\((\d+(?:\.\d+)?)_x_(\d+(?:\.\d+)?)_(MM|Inches)\)",name,re.IGNORECASE)
        if not media or "full_bleed" not in name.lower():
            continue
        factor = 25.4 if media[3].casefold()=="inches" else 1.
        a,b=(float(value)*factor for value in media.groups()[:2])
        if abs(a-w)<.1 and abs(b-h)<.1:
            candidates.append((0,name))
        elif abs(a-h)<.1 and abs(b-w)<.1:
            candidates.append((1,name))
    if not candidates:
        raise ValueError("No matching full-bleed media for these physical dimensions on DWG To PDF.pc3")
    rotation,name=min(candidates)
    _read(lambda: verify_layout(lay))
    lay.CanonicalMediaName=name
    lay.PlotRotation=rotation
    lay.PaperUnits=0 if sheet.get("paper_units")=="in" else 1
    lay.UseStandardScale=True
    lay.StandardScale=16
    lay.PlotType=5
    lay.PlotWithLineweights=True
    lay.PlotWithPlotStyles=True
    lay.StyleSheet="monochrome.ctb"
    c.Regen(1)
    return name


def _require_active(document):
    """Activate may return before the intended tab actually becomes active."""
    if getattr(document, "Active", None) is False:
        raise RuntimeError("AutoCAD did not activate the requested document")
    identity = _document_id(document)
    if identity is not None:
        expected = _full_path(document)
        if expected is None:
            raise RuntimeError("Cannot verify the active drawing")
        _check_document(document.Application.ActiveDocument, expected, identity)


def plot(c, target, *, rebind):
    """Plot once, including when a read or a restoration fails."""
    check = _read(lambda: _document_guard(c))

    def activation(doc):
        method = doc.Activate
        check(doc)
        return method

    def require_target(doc):
        check(doc)
        _require_active(doc)

    def resolve(doc):
        check(doc)
        original = doc.GetVariable("BACKGROUNDPLOT")
        engine = doc.Plot
        method = engine.PlotToFile
        setter = doc.SetVariable if original != 0 else None
        require_target(doc)
        return doc, original, method, setter

    def restore_method(doc):
        method = doc.SetVariable
        if _document_id(doc) is not None and doc.GetVariable("BACKGROUNDPLOT") not in (0, original):
            raise RuntimeError("BACKGROUNDPLOT changed concurrently; refusing to overwrite it")
        check(doc)
        return doc, method

    if target.exists() or target.is_symlink():
        raise FileExistsError(f"Refusing to overwrite {target.name}")
    activate = _read(activation, document=c, rebind=rebind)
    activate()
    c, original, write, setter = _read(resolve, rebind=rebind)
    primary = None
    try:
        if setter is not None:
            setter("BACKGROUNDPLOT", 0)
            _read(lambda: require_target(c))
        if not write(str(target), "DWG To PDF.pc3") or target.stat().st_size == 0:
            raise RuntimeError("AutoCAD did not write a valid-sized PDF")
    except Exception as exc:
        primary = exc
        raise
    finally:
        if primary is None or classify(primary) != "disconnected":
            try:
                if setter is not None:
                    c, restore = _read(restore_method, rebind=rebind)
                    restore("BACKGROUNDPLOT", original)
                elif primary is None:
                    c = _read(rebind)
                    _read(lambda: check(c))
            except Exception as restore:
                if primary is None:
                    raise
                logging.warning("Could not restore CAD plot setting after plot failure: %s", restore)
        else:
            logging.warning("CAD disconnected during plotting. Review BACKGROUNDPLOT (was %s)", original)
    return c


EDITABLE_KINDS = {"AcDbLine", "AcDbCircle", "AcDbArc", "AcDbPolyline", "AcDbText", "AcDbMText",
                  "AcDbHatch", "AcDbRotatedDimension", "AcDbAlignedDimension", "AcDbFcf",
                  "AcDb3PointAngularDimension", "AcDbRadialDimension", "AcDbDiametricDimension",
                  "AcDbMLeader", "AcDbLeader", "AcDbEllipse", "AcDbSpline", "AcDbBlockReference"}


def _edit_inputs(c, rebind, *, check=None):
    """Only the first entity of each supported kind is selected for editing."""
    if check is None:
        check = _read(lambda: _document_guard(c))

    def scan(document):
        if document is not c:
            check(document)
        selection_sets = document.SelectionSets
        model = document.ModelSpace
        candidates = {}
        for index in range(model.Count):
            entity = model.Item(index)
            kind = entity.ObjectName
            if kind in EDITABLE_KINDS and kind not in candidates:
                candidates[kind] = (index, entity)
                if len(candidates) == len(EDITABLE_KINDS):
                    break
        check(document)
        return selection_sets, candidates

    if rebind is None:
        return _read(lambda: scan(c))
    return _read(scan, document=c, rebind=rebind)


@contextmanager
def _restore_after(restore, label):
    """Enter only after the forward write returned successfully."""
    try:
        yield
    except BaseException as primary:
        if classify(primary) != "disconnected":
            try:
                restore()
            except Exception as secondary:
                logging.warning("%s restoration also failed: %s", label, secondary)
        raise
    else:
        restore()


def _same_points(actual, expected, tolerance):
    # NaN must fail closed, including when supplied by the initial snapshot.
    return (len(actual) == len(expected) and
            all(len(a) == len(b) == 3 and math.dist(a, b) < tolerance
                for a, b in zip(actual, expected)))


class _LinearSeed(NamedTuple):
    kind: str
    anchor: tuple[float, float, float]
    measurement: float
    override: str
    factor: float


def _explicit_linear_factor(d):
    """The streaming reader detaches the entity from the DIMSTYLE table."""
    from ezdxf.lldxf.const import DXFValueError
    try:
        tags = d.get_xdata_list("ACAD", "DSTYLE")[2:-1]
    except DXFValueError:
        return None
    if len(tags) % 2:
        raise ValueError("Incomplete dimension style data")
    factor = None
    for key, value in zip(tags[::2], tags[1::2]):
        if key.code != 1070:
            raise ValueError("Malformed dimension style key")
        if key.value == 144:  # DIMLFAC. A value of 144 on another key is unrelated.
            if value.code != 1040 or factor is not None:
                raise ValueError("Ambiguous dimension scale in seed DXF")
            factor = value.value
    return factor


def _seed_labels(path, *, with_geometry=False):
    """Stream reference dimensions from the staged, preflighted file.

    An imported proxy may already need a refresh. Its stale properties cannot
    be an independent reference, nor can refreshed geometry prove its own fit.
    """
    from ezdxf.addons import iterdxf
    anchors={}
    inherited=None
    for d in iterdxf.modelspace(str(path),types=["DIMENSION"]):
        if d.dimtype not in (0,1):
            continue
        h=d.dxf.handle
        if not h or h in anchors or not d.dxf.hasattr("text_midpoint"):
            raise ValueError("Missing or ambiguous linear dimension anchor in the seed DXF")
        point=tuple(d.ocs().to_wcs(d.dxf.text_midpoint))
        if not all(map(math.isfinite,point)):
            raise ValueError("Nonfinite dimension anchor")
        if not with_geometry:
            anchors[h]=point
            continue
        # Neither the displayed number nor DXF 42 is a measurement oracle.
        # 13/14 are WCS witnesses. The rotated axis is expressed in the OCS.
        if not all(d.dxf.hasattr(k) for k in ("defpoint2","defpoint3")):
            raise ValueError("Missing dimension witnesses in the seed DXF")
        delta=d.dxf.defpoint3-d.dxf.defpoint2
        if d.dimtype==0:
            angle=math.radians(d.dxf.get("angle",0.))
            axis=d.ocs().to_wcs((math.cos(angle),math.sin(angle),0.))
            value=abs(delta.dot(axis))
            kind="AcDbRotatedDimension"
        else:
            value=delta.magnitude
            kind="AcDbAlignedDimension"
        if not math.isfinite(value):
            raise ValueError("Nonfinite dimension measurement in the seed DXF")
        factor=_explicit_linear_factor(d)
        if factor is None:
            # Old jobs can inherit the multiplier. Read the table just once,
            # only when an explicit per-object factor is absent.
            if inherited is None:
                import ezdxf
                inherited={s.dxf.name.casefold():s.dxf.get("dimlfac",1.)
                           for s in ezdxf.readfile(path).dimstyles}
            factor=inherited.get(d.dxf.dimstyle.casefold())
        if factor is None or not math.isfinite(factor) or factor<=0:
            raise ValueError("Invalid linear dimension scale in seed DXF")
        anchors[h]=_LinearSeed(kind,point,value,d.dxf.get("text","<>"),factor)
    return anchors


def _verify_scaled_dimension(entity, origin, offset, distance, tolerance, *, seed_position=None,
                             reference=None):
    # Normalize imported display geometry. TextPosition alone is constrained by DIMTMOVE.
    def label():
        # Native dimensions expose TextOverride. Adapters without that optional
        # property still permit the position/measurement part of the probe.
        literal = (entity.TextOverride if getattr(entity,"_oleobj_",None) is not None
                   else getattr(entity,"TextOverride",None))
        return tuple(entity.TextPosition),literal

    def snapshot():
        insertion,literal = label()
        points = (insertion, *map(tuple, entity.GetBoundingBox()))
        measurement = entity.Measurement
        if reference is not None:
            factor = entity.LinearScaleFactor
            if (type(factor) not in (int, float) or not math.isfinite(factor)
                    or not math.isclose(factor, reference.factor, rel_tol=1e-12)):
                raise RuntimeError("Native dimension scale differs from the seed DXF")
        if (len(points) != 3 or not _same_points(points, points, tolerance)
                or type(measurement) not in (int, float) or not math.isfinite(measurement)):
            raise RuntimeError("Invalid dimension geometry")
        return points, measurement, literal

    entity.Update()
    before, measurement, override = _read(snapshot)
    if reference is not None:
        seed_position=reference.anchor
        # ActiveX reports the linear reading with DIMLFAC applied. Always
        # compare in model units, using the independently verified seed factor.
        if abs(measurement/reference.factor-reference.measurement)>=tolerance:
            raise RuntimeError(f"Dimension refresh measurement differs from seed witnesses: "
                               f"expected {reference.measurement} model units, read {measurement} "
                               f"with scale {reference.factor}")
        # Both a missing override and '<>' retain the native measuring field.
        automatic=("", "<>")
        if (override!=reference.override
                and not (override in automatic and reference.override in automatic)):
            raise RuntimeError("Dimension refresh changed the saved text override before editing")
    if seed_position is not None and not _same_points((seed_position,),before[:1],tolerance):
        raise RuntimeError(f"Dimension refresh changed the saved text position before editing: "
                           f"seed {seed_position}, observed {before[0]}")
    expected = tuple((x+distance, y, z) for x, y, z in before)
    if any(not math.isfinite(x+distance) or abs((x+distance)-x-distance)>=tolerance
           for x,_,_ in before):
        raise RuntimeError("Cannot resolve dimension trial displacement at these coordinates")

    def check(points, stage):
        entity.Update()
        actual, current, literal = _read(snapshot)
        if literal!=override:
            raise RuntimeError(f"Dimension text override changed during {stage}")
        if not _same_points(actual, points, tolerance):
            raise RuntimeError(f"Dimension {stage} mismatch: expected {points}, read {actual}")
        if not math.isclose(current, measurement, rel_tol=1e-12, abs_tol=0.):
            raise RuntimeError(f"Dimension measurement changed during {stage}")

    def restore():
        entity.Move(offset, origin)
        check(before, "restoration")

    entity.Move(origin, offset)
    with _restore_after(restore, "Temporary dimension"):
        check(expected, "translation")


def _verify_anchor_move(entity, kind, origin, offset, distance, tolerance):
    # Aligned/Fit TEXT has two anchors, other justified TEXT uses its alignment point.
    alignment = _read(lambda: entity.Alignment) if kind == "AcDbText" else 0
    names = ["InsertionPoint"]
    if alignment:
        names = (["InsertionPoint", "TextAlignmentPoint"] if alignment in (3, 5)
                 else ["TextAlignmentPoint"])

    def snapshot():
        content = entity.Name if kind == "AcDbBlockReference" else entity.TextString
        return [tuple(getattr(entity, name)) for name in names], content

    before, content = _read(snapshot)
    if not _same_points(before, before, tolerance):
        raise RuntimeError(f"Invalid {kind} anchors")
    expected = [(x+distance, y, z) for x, y, z in before]

    def check(points, stage):
        actual, current = _read(snapshot)
        if content != current or not _same_points(actual, points, tolerance):
            raise RuntimeError(f"{kind} {stage} mismatch at {entity.Handle}")

    def restore():
        entity.Move(offset, origin)
        check(before, "restoration")

    entity.Move(origin, offset)
    with _restore_after(restore, kind):
        check(expected, "translation")


def _verify_mleader_move(entity, origin, offset, distance, tolerance):
    """Check every native branch and vertex, independent of cached display extents."""
    def snapshot():
        lines = {}
        seen = set()
        for cluster in range(entity.LeaderCount):
            indexes = tuple(entity.GetLeaderLineIndexes(cluster) or ())
            if not indexes:
                raise RuntimeError(f"Empty multileader cluster at {entity.Handle}")
            for index in indexes:
                coords = tuple(entity.GetLeaderLineVertices(index) or ())
                if (index in seen or len(coords) < 6 or len(coords) % 3
                        or not all(math.isfinite(value) for value in coords)):
                    raise RuntimeError(f"Invalid multileader vertices at {entity.Handle}, line {index}")
                seen.add(index)
                lines[cluster, index] = tuple(zip(coords[::3], coords[1::3], coords[2::3]))
        if not lines:
            raise RuntimeError(f"No editable multileader lines at {entity.Handle}")
        return lines, entity.TextString

    before, text = _read(snapshot)

    def check(shift, stage):
        actual, current = _read(snapshot)
        if (text != current or actual.keys() != before.keys()
                or any(not _same_points(actual[key], [(x+shift, y, z) for x, y, z in points], tolerance)
                       for key, points in before.items())):
            raise RuntimeError(f"MULTILEADER {stage} mismatch at {entity.Handle}")

    def restore():
        entity.Move(offset, origin)
        check(0, "restoration")

    entity.Move(origin, offset)
    with _restore_after(restore, "MULTILEADER"):
        check(distance, "translation")


def _verify_simple_edit(entity, kind, origin, offset, distance, tolerance):
    if kind == "AcDbFcf":
        previous = _read(lambda: entity.TextString)
        changed = previous + " "
        entity.TextString = changed
        with _restore_after(lambda: setattr(entity, "TextString", previous), kind):
            changed_ok = _read(lambda: entity.TextString) == changed
        return changed_ok and _read(lambda: entity.TextString) == previous

    def bounds():
        corners=tuple(map(tuple,entity.GetBoundingBox()))
        if len(corners)!=2 or not _same_points(corners,corners,tolerance):
            raise RuntimeError(f"Invalid {kind} extents")
        return corners

    previous = _read(bounds)
    x,y,z=previous[0]
    if not math.isfinite(x+distance) or abs((x+distance)-x-distance)>=tolerance:
        raise RuntimeError(f"Cannot resolve {kind} trial displacement at these coordinates")

    def restore():
        entity.Move(offset,origin)
        if not _same_points(_read(bounds),previous,tolerance):
            raise RuntimeError(f"Native {kind} restoration changed bounding geometry")

    entity.Move(origin, offset)
    with _restore_after(restore,kind):
        moved = _same_points((_read(bounds)[0],),((x+distance,y,z),),tolerance)
    return moved


def edit_samples(c, *, rebind=None, unit_mm=1., resolve_inputs=None, seed_labels=None):
    if not math.isfinite(unit_mm) or unit_mm <= 0:
        raise ValueError("Native edit units must be positive and finite")
    from pythoncom import VT_ARRAY, VT_DISPATCH, VT_R8
    from win32com.client import VARIANT

    point = lambda x: VARIANT(VT_ARRAY | VT_R8, (x, 0., 0.))
    distance = .5 / unit_mm
    tolerance = 1e-5 / unit_mm
    if not math.isfinite(distance) or not 0 < tolerance < distance:
        raise ValueError("Native edit displacement is outside the numeric range")
    verified = {}
    check = _read(lambda: _document_guard(c))
    identity = _read(lambda: _document_id(c))

    def check_owner(obj):
        if identity is not None:
            check(obj.Document)

    resolver = resolve_inputs if resolve_inputs is not None else _edit_inputs
    selection_sets, candidates = resolver(c, rebind, check=check)
    if not candidates:
        return verified
    logger = logging.getLogger(__name__)

    def prepare():
        add = selection_sets.Add
        for _, entity in candidates.values():
            check_owner(entity)
        return add

    add = _read(prepare)
    pick = add("SaturnCADVerification_" + uuid4().hex)
    primary_error = None
    try:
        for kind, (index,e) in candidates.items():
            handle = _read(lambda: e.Handle)
            seed = seed_labels.get(handle) if seed_labels is not None else None
            reference = seed if isinstance(seed, _LinearSeed) else None
            if reference is not None and kind != reference.kind:
                raise RuntimeError("Native dimension class differs from seed DXF")
            if logger.isEnabledFor(logging.INFO):
                logger.info("Edit sample index=%s kind=%s handle=%s layer=%s",
                            index, kind, handle, _read(lambda: e.Layer))
            pick.AddItems(VARIANT(VT_ARRAY | VT_DISPATCH, (e,)))
            if _read(lambda: pick.Count) != 1:
                raise RuntimeError(f"Could not select {kind}")
            _read(lambda: check_owner(e))
            if kind in {"AcDbText","AcDbMText","AcDbBlockReference"}:
                _verify_anchor_move(e,kind,point(0),point(distance),distance,tolerance)
                ok = True
            elif kind == "AcDbMLeader":
                _verify_mleader_move(e,point(0),point(distance),distance,tolerance)
                ok = True
            elif kind in {"AcDb3PointAngularDimension", "AcDbRadialDimension", "AcDbDiametricDimension",
                          "AcDbRotatedDimension","AcDbAlignedDimension"}:
                # Imported display geometry can reflow in millimetres too.
                # Always compare text position, both extents and measurement.
                anchor=None
                if seed_labels is not None and kind in {"AcDbRotatedDimension","AcDbAlignedDimension"}:
                    if seed is None:
                        raise RuntimeError("Cannot bind linear dimension to a seed anchor")
                    if reference is None:
                        anchor=seed
                _verify_scaled_dimension(e,point(0),point(distance),distance,tolerance,
                                         seed_position=anchor,reference=reference)
                ok = True
            else:
                ok = _verify_simple_edit(e, kind, point(0), point(distance), distance, tolerance)
            if not ok:
                raise RuntimeError(f"Native edit and restore failed: {kind}")
            verified[kind] = handle
            pick.Clear()
    except Exception as exc:
        primary_error = exc
        raise
    finally:
        try:
            if primary_error is None or classify(primary_error) != "disconnected":
                pick.Delete()
        except Exception as exc:
            if primary_error is None:
                raise
            logging.warning("Could not delete temporary selection set: %s", exc)
    return verified


def _matching_tabs(app, expected):
    """Read a whole snapshot before any close. Never choose between duplicates."""
    docs = app.Documents
    matches = {}
    for index in range(docs.Count):
        document = docs.Item(index)
        path = _full_path(document)
        if path not in expected:
            continue
        if path in matches:
            raise RuntimeError(f"Ambiguous native document {path.name}")
        matches[path] = document
    return matches


def _rejected_close(exc):
    """A nested busy read is not proof that a Close invocation was rejected."""
    code = getattr(exc, "hresult", None)
    return isinstance(code, int) and (code & 0xffffffff) in (0x80010001, 0x8001010A)


class _OwnedDocuments(set):
    """Track paths for cleanup and native identities for safe cross-proxy writes."""
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.identities = {}
        self.rejected = set()

    def _check(self, document, path):
        identity = self.identities[path]
        if identity is not None:
            _check_document(document, path, identity)
        else:
            value = document.FullName
            if isinstance(value, (str, Path)) and _long_local_name(Path(value)) != path:
                raise RuntimeError(f"Native document changed before operation on {path.name}")

    def bind(self, path):
        document = active(self.app, path)
        _read(lambda: self._check(document, path))
        return document

    def open(self, path):
        self.add(path)
        self.identities[path] = None
        try:
            document = open_exact(self.app, path)
        except Exception as exc:
            if isinstance(exc, _ExistingTab) or classify(exc) in ("busy", "disconnected"):
                self.discard(path)
            raise
        self.identities[path] = _read(lambda: _document_id(document))

        def writable(doc):
            readonly = doc.ReadOnly
            if (isinstance(readonly, int) and readonly) or (
                    self.identities[path] is not None and not isinstance(readonly, int)):
                raise RuntimeError(f"Native work document opened read-only: {path.name}")
            self._check(doc, path)
            return doc
        return _read(writable, document=document, rebind=lambda: self.bind(path))

    def save(self, document, old, new, format_code):
        # A failed SaveAs can already have renamed the same COM object. Retain
        # both paths until we have evidence of the new name on that object.
        def preflight(doc):
            if _matching_tabs(self.app, {new}):
                raise _ExistingTab(f"Refusing to save over an existing tab: {new.name}")
            self._check(doc, old)

        self.identities[new] = self.identities[old]
        self.add(new)
        try:
            save_as(document, new, format_code, rebind=lambda: self.bind(old), check=preflight)
        except _ExistingTab:
            self.discard(new)
            raise
        current = self.bind(new)
        self.remove(old)
        return current

    def close(self, path):
        # Opening the keep-alive drawing can invalidate the preceding proxy.
        def resolve(doc):
            method = doc.Close
            self._check(doc, path)
            return method
        close = _read(resolve, rebind=lambda: self.bind(path))
        try:
            close(False)
        except Exception as exc:
            # An ambiguous native write must not be repeated during cleanup.
            if _rejected_close(exc):
                self.rejected.add(path)
            elif self.identities[path] is not None:
                self.discard(path)
                logging.warning("Close result is unknown. Review %s", path.name)
            raise
        self.remove(path)

    def cleanup(self):
        remaining = self.copy()
        errors = []
        while remaining:
            def resolve():
                tabs = _matching_tabs(self.app, remaining)
                if not tabs:
                    return None
                path, doc = next(iter(tabs.items()))
                # Legacy callers add paths directly. Pin the first verified
                # match before a rejected Close can invalidate that wrapper.
                if path not in self.identities:
                    self.identities[path] = _document_id(doc)
                method = doc.Close
                identity = self.identities[path]
                if identity is None and _document_id(doc) is not None:
                    raise RuntimeError(f"Unconfirmed document after failed open: {path.name}")
                _check_document(doc, path, identity)
                return path, method
            try:
                target = _read(resolve)
            except Exception as exc:
                errors.append(exc)
                break
            if target is None:
                break
            path, close = target
            try:
                close(False)
            except Exception as exc:
                # Only a rejected call may be retried, once, after a fresh scan.
                if _rejected_close(exc) and path not in self.rejected:
                    self.rejected.add(path)
                    _read_delay(0)
                    continue
                errors.append(exc)
                if classify(exc) == "disconnected":
                    break
            remaining.remove(path)
        return errors


@contextmanager
def owned_documents(app):
    """Clean up only verified job documents, preserving the primary failure."""
    paths = _OwnedDocuments(app)
    cause = None
    try:
        yield paths
    except BaseException as exc:
        cause = exc
        raise
    finally:
        if cause is not None and classify(cause) == "disconnected":
            logging.warning("CAD disconnected. Review retained native work before retrying.")
        else:
            errors = paths.cleanup()
            for error in errors:
                logging.warning("Native document cleanup could not finish: %s", error)
            if errors and cause is None:
                raise RuntimeError("Native document cleanup could not finish") from errors[0]


class AutoCAD:
    """AutoCAD is launched/attached only when this adapter is invoked explicitly."""

    def __init__(self, expected_year=None, unit_mm=1.):
        self.expected_year = expected_year
        self.unit_mm = unit_mm

    def publish(self,seed,destination,sheet,verify_native=False,*,indexed_sampling=False,
                expected_seed_sha256=None):
        plan = None
        if indexed_sampling:
            if not verify_native or not expected_seed_sha256:
                raise ValueError("Indexed sampling requires a preflighted --verify-native job")
            from . import native_sampling
            plan = native_sampling.build_plan(seed,expected_sha256=expected_seed_sha256)
        destination=destination.resolve()
        app=connect(self.expected_year)
        destination.mkdir()
        work=destination/"working.dxf"
        copy_new(seed,work)
        if expected_seed_sha256 and digest(work)!=expected_seed_sha256:
            raise ValueError("Staged DXF differs from the preflighted source")
        labels=_seed_labels(work,with_geometry=True) if verify_native and expected_seed_sha256 else {}
        if labels and digest(work)!=expected_seed_sha256:
            raise ValueError("Staged DXF changed during dimension preflight")
        dwg,pdf,export=(destination/name for name in ("drawing.dwg","sheet.pdf","readback.dxf"))
        with owned_documents(app) as paths:
            app.Visible = True
            c = paths.open(work)
            if sheet:
                c.Activate()
                c = paths.bind(work)
                _read(lambda: _require_active(c))
            media = layout_to_pdf(c, pdf, sheet) if sheet else None
            if sheet:
                c = paths.bind(work)
            paths.save(c, work, dwg, 64)
            # Keep a work document open while reopening the persisted DWG.
            paths.open(work)
            paths.close(dwg)
            c = paths.open(dwg)
            c, count = _read(lambda doc: (doc, doc.ModelSpace.Count), document=c, rebind=lambda: paths.bind(dwg))
            output = {"dwg": str(dwg), "pdf": str(pdf) if sheet else None, "readback": str(export),
                      "host": _read(lambda: session_identity(app)).report(),
                      "editable_reopened": True, "model_entities": count, "media": media}
            if sheet:
                from .pdfquality import repair_plot

                raw = destination/"raw-plot.pdf"
                c=plot(c,raw,rebind=lambda: paths.bind(dwg))
                output["raw_plot"] = str(raw)
                output["pdf_structure_repair"] = repair_plot(raw,pdf)
                if not pdf.exists():
                    copy_new(raw,pdf)
            if verify_native:
                c=paths.bind(dwg)
                options={"unit_mm":self.unit_mm} if self.unit_mm!=1. else {}
                if labels:
                    options["seed_labels"]=labels
                if plan is not None:
                    sampling={"method":"full_scan","fallback_reason":"small_inventory"}
                    if native_sampling.prefer_handles(plan):
                        def resolve(doc,rebind,*,check):
                            inputs=native_sampling.sample_inputs(doc,plan,expected_dwg=dwg,
                                                                rebind=rebind,check=check)
                            sampling.update(method=inputs.method,fallback_reason=inputs.fallback_reason)
                            return inputs.selection_sets,inputs.candidates
                        options["resolve_inputs"]=resolve
                output["edit_samples"] = edit_samples(c, rebind=lambda: paths.bind(dwg), **options)
                paths.close(dwg)
                c = paths.open(dwg)
                if sheet:
                    replot = destination/"independent.pdf"
                    c=plot(c,replot,rebind=lambda: paths.bind(dwg))
                    repaired = destination/"independent-repaired.pdf"
                    output["replot_structure_repair"] = repair_plot(replot, repaired)
                    if repaired.exists():
                        output["raw_replot"] = str(replot)
                        replot = repaired
                    output["replot"] = str(replot)
                    output["replot_sha256"] = digest(replot)
            paths.save(c, dwg, export, 65)
        if plan is not None:
            inventory=native_sampling.verify_readback(plan, export, output["edit_samples"], model_count=count)
            output["sampling"]={**sampling,**inventory}
        return output

    def readback(self,source,destination):
        """Export a trusted local DWG copy; leave the original unchanged."""
        destination=destination.resolve()
        app=connect(self.expected_year)
        destination.mkdir()
        work,export=(destination/name for name in ("working.dwg","readback.dxf"))
        copy_new(source,work)
        with owned_documents(app) as paths:
            app.Visible = True
            c = paths.open(work)
            paths.save(c, work, export, 65)
        return export

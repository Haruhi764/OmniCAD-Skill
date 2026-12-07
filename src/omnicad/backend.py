"""Backend boundary and the opt-in AutoCAD Windows adapter."""
from contextlib import contextmanager
import logging
import math
import ntpath
import re
import time
from pathlib import Path
from typing import Protocol
from uuid import uuid4

from .dxf import LAYOUT
from .records import copy_new, digest
from .capabilities import AUTOCAD_PROGID, VersionConflict, platform_name, require_registered_year, session_identity
from .supervisor import classify


class CadBackend(Protocol):
    def publish(self, seed: Path, destination: Path, sheet: dict | None) -> dict:
        """Return artifacts and independently verified capabilities."""


def _transient_read(exc):
    if isinstance(exc, AttributeError):
        return "stale_proxy"
    return "busy" if classify(exc) == "busy" else None


READ_ATTEMPTS = 10


def _read_delay(attempt):
    time.sleep(min(.25*1.5**attempt, 1.25))


def ready_identity(app):
    """Wait briefly for read-only COM startup queries. Never replay a CAD write."""
    for attempt in range(READ_ATTEMPTS):
        try:
            host = session_identity(app)
            if host.product == "autocad":
                _ = app.Documents.Count
            return host
        except Exception as exc:
            if classify(exc) != "busy" or attempt == READ_ATTEMPTS-1:
                raise
            _read_delay(attempt)


def _connect(client, expected_year):
    selected = require_registered_year(expected_year)
    progid = selected.progid if selected else AUTOCAD_PROGID
    try:
        app = client.GetActiveObject(progid)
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
    if host.product != "autocad":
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


def active(app, expected):
    """Resolve a verified full path even if AutoCAD keeps a different tab active."""
    expected_path = expected.resolve()

    def matches(candidate):
        if candidate is None or Path(candidate.FullName).resolve() != expected_path:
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
    raise RuntimeError(f"Could not bind exact AutoCAD document {expected.name}") from last


def ready_for_open(app):
    """Wait for the live host to become idle before issuing Open once."""
    last = None
    for attempt in range(READ_ATTEMPTS):
        try:
            read_state = getattr(app, "GetAcadState", None)
            if read_state is None or read_state().IsQuiescent:
                return
        except Exception as exc:
            if classify(exc) != "busy":
                raise
            last = exc
        if attempt < READ_ATTEMPTS-1:
            _read_delay(attempt)
    raise RuntimeError("AutoCAD did not become quiescent before opening the drawing") from last


def open_exact(app,path):
    ready_for_open(app)
    # Closing the last drawing can invalidate the collection briefly. Retry
    # resolving the method, not invoking an open that may already have succeeded.
    previous_state = None
    for i in range(READ_ATTEMPTS):
        try:
            method=app.Documents.Open
            break
        except Exception as exc:
            state = _transient_read(exc)
            if not state:
                raise
            if i==READ_ATTEMPTS-1 or state==previous_state=="stale_proxy":
                raise RuntimeError("AutoCAD Documents.Open is unavailable") from exc
            previous_state = state
            _read_delay(i)
    method(str(path.resolve()),False)
    return active(app,path)


def save_as(document, destination, format_code, *, rebind):
    """Resolve a possibly stale method before invoking the save exactly once."""
    try:
        method = document.SaveAs
    except Exception as exc:
        if not _transient_read(exc):
            raise
        logging.warning("Rebinding native document before %s: %s", destination.name, exc)
        time.sleep(.35)
        method = rebind().SaveAs
    method(str(destination), format_code)


def layout_to_pdf(c,pdf,sheet):
    c.ActiveLayout=c.Layouts.Item(LAYOUT)
    c.MSpace=False
    lay=c.ActiveLayout
    if lay.Name != LAYOUT:
        raise RuntimeError("AutoCAD did not activate the requested paper layout")
    lay.RefreshPlotDeviceInfo()
    if str(lay.ConfigName).casefold()!="dwg to pdf.pc3":
        lay.ConfigName="DWG To PDF.pc3"
        lay.RefreshPlotDeviceInfo()
    w,h=sheet["size_mm"]
    candidates=[]
    for name in lay.GetCanonicalMediaNames():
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


def plot(c, target, *, rebind):
    """Plot once and return an exact, live proxy after the plot boundary."""
    c.Activate()  # PlotToFile requires its drawing to be active.
    c = rebind()
    original = c.GetVariable("BACKGROUNDPLOT")
    engine = c.Plot
    primary = None
    try:
        c.SetVariable("BACKGROUNDPLOT", 0)
        if not engine.PlotToFile(str(target), "DWG To PDF.pc3") or target.stat().st_size == 0:
            raise RuntimeError("AutoCAD did not write a valid-sized PDF")
    except Exception as exc:
        primary = exc
        raise
    finally:
        try:
            c = rebind()
            c.SetVariable("BACKGROUNDPLOT", original)
        except Exception as restore:
            if primary is not None:
                logging.warning("Could not restore CAD plot setting after plot failure: %s", restore)
            else:
                raise
    return c


EDITABLE_KINDS = {"AcDbLine", "AcDbCircle", "AcDbArc", "AcDbPolyline", "AcDbText", "AcDbMText",
                  "AcDbHatch", "AcDbRotatedDimension", "AcDbAlignedDimension", "AcDbFcf",
                  "AcDb3PointAngularDimension", "AcDbRadialDimension", "AcDbDiametricDimension",
                  "AcDbMLeader", "AcDbLeader", "AcDbEllipse", "AcDbSpline", "AcDbBlockReference"}


def _edit_inputs(c, rebind):
    """Resolve read-only COM access before creating a selection set or editing."""
    previous_state = None
    for attempt in range(READ_ATTEMPTS):
        try:
            selection_sets = c.SelectionSets
            model = c.ModelSpace
            candidates = {}
            for index in range(model.Count):
                entity = model.Item(index)
                kind = entity.ObjectName
                if kind in EDITABLE_KINDS and kind not in candidates:
                    candidates[kind] = (index, entity)
            return selection_sets, candidates
        except Exception as exc:
            state = _transient_read(exc)
            if (not state or rebind is None or attempt == READ_ATTEMPTS-1
                    or state == previous_state == "stale_proxy"):
                raise
            previous_state = state
            _read_delay(attempt)
            c = rebind()


def _verify_scaled_dimension(entity, origin, offset, distance, tolerance):
    # Normalize the imported dimension's display block before comparing its
    # coordinates. TextPosition alone is constrained by DIMTMOVE.
    def snapshot():
        return (tuple(entity.TextPosition), *map(tuple,entity.GetBoundingBox()))

    entity.Update()
    before=snapshot()
    measurement=entity.Measurement
    expected=tuple((x+distance,y,z) for x,y,z in before)
    entity.Move(origin,offset)
    primary=None
    try:
        entity.Update()
        shifted=snapshot()
        if any(math.dist(a,b)>=tolerance for a,b in zip(shifted,expected)):
            raise RuntimeError(f"Dimension translation mismatch: expected {expected}, read {shifted}")
        if not math.isclose(entity.Measurement,measurement,rel_tol=1e-12,abs_tol=0.):
            raise RuntimeError("Dimension measurement changed during translation")
    except Exception as exc:
        primary=exc
        raise
    finally:
        try:
            entity.Move(offset,origin)
            entity.Update()
            restored=snapshot()
            if any(math.dist(a,b)>=tolerance for a,b in zip(restored,before)):
                raise RuntimeError(f"Dimension restoration mismatch: expected {before}, read {restored}")
            if not math.isclose(entity.Measurement,measurement,rel_tol=1e-12,abs_tol=0.):
                raise RuntimeError("Dimension measurement changed during restoration")
        except Exception as restore:
            if primary is None:
                raise
            logging.warning("Temporary dimension restoration also failed: %s",restore)


def _verify_anchor_move(entity, kind, origin, offset, distance, tolerance):
    # TEXT with left justification uses its insertion point. Aligned/Fit TEXT
    # has two anchors, other justified TEXT is positioned by alignment point.
    names = ["InsertionPoint"]
    if kind == "AcDbText" and entity.Alignment:
        names = (["InsertionPoint", "TextAlignmentPoint"] if entity.Alignment in (3,5)
                 else ["TextAlignmentPoint"])
    def snapshot():
        content = entity.Name if kind == "AcDbBlockReference" else entity.TextString
        return [tuple(getattr(entity, name)) for name in names], content

    before, content = snapshot()
    expected = [(x+distance,y,z) for x,y,z in before]
    def check(points, stage):
        actual, current = snapshot()
        if content != current or any(math.dist(a,b) >= tolerance for a,b in zip(points,actual)):
            raise RuntimeError(f"{kind} {stage} mismatch at {entity.Handle}")

    entity.Move(origin,offset)
    try:
        check(expected,"translation")
    finally:
        entity.Move(offset,origin)
        check(before,"restoration")


def _verify_mleader_move(entity, origin, offset, distance, tolerance):
    """Measure native leader vertices independently of cached display extents."""
    def snapshot():
        lines = {}
        for cluster in range(entity.LeaderCount):
            for index in entity.GetLeaderLineIndexes(cluster):
                coords = tuple(entity.GetLeaderLineVertices(index))
                if index in lines or len(coords) < 6 or len(coords) % 3:
                    raise RuntimeError(f"Invalid multileader vertices at {entity.Handle}, line {index}")
                lines[index] = tuple(zip(coords[::3],coords[1::3],coords[2::3]))
        if not lines:
            raise RuntimeError(f"No editable multileader lines at {entity.Handle}")
        return lines,entity.TextString

    before, text = snapshot()

    def check(shift, stage):
        actual, current = snapshot()
        if (text != current or actual.keys() != before.keys()
                or any(len(points) != len(actual[index])
                       or any(math.dist((x+shift,y,z),p) >= tolerance
                              for (x,y,z),p in zip(points,actual[index]))
                       for index,points in before.items())):
            raise RuntimeError(f"MULTILEADER {stage} mismatch at {entity.Handle}")

    entity.Move(origin,offset)
    original_error = None
    try:
        check(distance,"translation")
    except Exception as exc:
        original_error = exc
        raise
    finally:
        try:
            entity.Move(offset,origin)
            check(0,"restoration")
        except Exception as exc:
            if original_error is None:
                raise
            logging.warning("MULTILEADER restoration also failed: %s",exc)


def edit_samples(c, *, rebind=None, unit_mm=1.):
    from pythoncom import VT_ARRAY, VT_DISPATCH, VT_R8
    from win32com.client import VARIANT

    point = lambda x: VARIANT(VT_ARRAY | VT_R8, (x, 0., 0.))
    distance = .5 / unit_mm
    tolerance = 1e-5 / unit_mm
    verified = {}
    selection_sets, candidates = _edit_inputs(c, rebind)
    pick = selection_sets.Add("OmniCADVerification_" + uuid4().hex)
    primary_error = None
    try:
        for kind, (index,e) in candidates.items():
            logging.getLogger(__name__).info("Edit sample index=%s kind=%s handle=%s layer=%s",
                                             index,kind,e.Handle,e.Layer)
            pick.AddItems(VARIANT(VT_ARRAY | VT_DISPATCH, (e,)))
            if pick.Count != 1:
                raise RuntimeError(f"Could not select {kind}")
            if kind in {"AcDbText","AcDbMText","AcDbBlockReference"}:
                _verify_anchor_move(e,kind,point(0),point(distance),distance,tolerance)
                ok = True
            elif kind == "AcDbMLeader":
                _verify_mleader_move(e,point(0),point(distance),distance,tolerance)
                ok = True
            elif kind == "AcDbFcf":
                previous = e.TextString
                changed = previous + " "
                e.TextString = changed
                try:
                    ok = e.TextString == changed
                finally:
                    e.TextString = previous
                ok = ok and e.TextString == previous
            elif (kind in {"AcDb3PointAngularDimension", "AcDbRadialDimension", "AcDbDiametricDimension"}
                  or unit_mm != 1. and kind in {"AcDbRotatedDimension","AcDbAlignedDimension"}):
                _verify_scaled_dimension(e,point(0),point(distance),distance,tolerance)
                ok = True
            else:
                previous = e.GetBoundingBox()[0][0]
                e.Move(point(0), point(distance))
                try:
                    ok = abs(e.GetBoundingBox()[0][0]-previous-distance) < tolerance
                finally:
                    e.Move(point(distance), point(0))
                ok = ok and abs(e.GetBoundingBox()[0][0]-previous) < tolerance
            if not ok:
                raise RuntimeError(f"Native edit and restore failed: {kind}")
            verified[kind] = e.Handle
            pick.Clear()
    except Exception as exc:
        primary_error = exc
        raise
    finally:
        try:
            pick.Delete()
        except Exception:
            if primary_error is None:
                raise
    return verified


@contextmanager
def owned_documents(app):
    """Clean up opened documents from an exclusively created job directory."""
    paths = set()
    cause = None
    try:
        yield paths
    except BaseException as exc:
        cause = exc
        raise
    finally:
        errors = []
        remaining = paths.copy()
        # Take a fresh snapshot before each sweep. A Close can invalidate
        # other proxies, and only a rejected (busy) Close may be retried.
        for attempt in range(2):
            unresolved = []
            retry = False
            try:
                docs = app.Documents
                open_documents = [docs.Item(index) for index in range(docs.Count)]
            except Exception as exc:
                if attempt or not _transient_read(exc):
                    errors.append(exc)
                    break
                time.sleep(.35)
                continue
            for doc in open_documents:
                try:
                    path = Path(doc.FullName).resolve()
                except Exception as exc:
                    if _transient_read(exc) and not attempt:
                        retry = True
                    else:
                        unresolved.append(exc)
                    continue
                if path not in remaining:
                    continue
                try:
                    doc.Close(False)
                except Exception as exc:
                    if classify(exc)=="busy" and not attempt:
                        retry = True
                    else:
                        unresolved.append(exc)
                        remaining.remove(path)
                else:
                    remaining.remove(path)
            errors.extend(unresolved)
            if not retry or not remaining:
                break
            time.sleep(.35)
        for error in errors:
            logging.warning("Native document cleanup could not finish: %s", error)
        if errors and cause is None:
            raise RuntimeError("Native document cleanup could not finish") from errors[0]


class AutoCAD:
    """AutoCAD is launched/attached only when this adapter is invoked explicitly."""

    def __init__(self, expected_year=None, unit_mm=1.):
        self.expected_year = expected_year
        self.unit_mm = unit_mm

    def publish(self,seed,destination,sheet,verify_native=False):
        destination=destination.resolve()
        app=connect(self.expected_year)
        destination.mkdir()
        work=destination/"working.dxf"
        copy_new(seed,work)
        dwg,pdf,export=(destination/name for name in ("drawing.dwg","sheet.pdf","readback.dxf"))
        with owned_documents(app) as paths:
            app.Visible = True
            paths.add(work)
            c = open_exact(app, work)
            if sheet:
                c.Activate()
                c=active(app,work)
            media = layout_to_pdf(c, pdf, sheet) if sheet else None
            if sheet:
                c=active(app,work)
            paths.add(dwg)
            save_as(c,dwg,64,rebind=lambda: active(app,work))
            c = active(app, dwg)
            # Keep a work document open while reopening the persisted DWG.
            open_exact(app, work)
            c.Close(False)
            paths.remove(dwg)
            paths.add(dwg)
            c = open_exact(app, dwg)
            count = c.ModelSpace.Count
            if c.ReadOnly:
                raise RuntimeError("New DWG reopened read-only")
            output = {"dwg": str(dwg), "pdf": str(pdf) if sheet else None, "readback": str(export),
                      "host": session_identity(app).report(),
                      "editable_reopened": True, "model_entities": count, "media": media}
            if sheet:
                from .pdfquality import repair_plot

                raw = destination/"raw-plot.pdf"
                c=plot(c,raw,rebind=lambda: active(app,dwg))
                output["pdf_structure_repair"] = repair_plot(raw,pdf)
                if not pdf.exists():
                    copy_new(raw,pdf)
            if verify_native:
                c=active(app,dwg)
                options={"unit_mm":self.unit_mm} if self.unit_mm!=1. else {}
                output["edit_samples"] = edit_samples(c, rebind=lambda: active(app,dwg), **options)
                c=active(app,dwg)
                c.Close(False)
                paths.remove(dwg)
                paths.add(dwg)
                c = open_exact(app,dwg)
                if sheet:
                    replot = destination/"independent.pdf"
                    c=plot(c,replot,rebind=lambda: active(app,dwg))
                    output["replot"] = str(replot)
                    output["replot_sha256"] = digest(replot)
            paths.add(export)
            save_as(c,export,65,rebind=lambda: active(app,dwg))
            active(app,export)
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
            paths.add(work)
            c = open_exact(app, work)
            paths.add(export)
            save_as(c,export,65,rebind=lambda: active(app,work))
            active(app, export)
        return export

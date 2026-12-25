"""Shareable environment diagnostics. Never launches CAD or resets a circuit."""
from importlib.metadata import PackageNotFoundError, version
from importlib.util import find_spec
import ntpath
from pathlib import Path
import platform
import os
import shutil
import sys
from tempfile import NamedTemporaryFile

from . import capabilities, supervisor


def public_registration(registered):
    return {"progid": registered.progid, "curver": registered.curver,
            "year": registered.year, "status": registered.status,
            "executable_name": ntpath.basename(registered.executable)}


def public_route(route):
    return {**public_registration(route.registration), "requested_year":route.year,
            "connection_mode":"attach_or_launch" if route.allow_launch else "attach_only"}


def probe_instance(route=None):
    from .supervisor import classify
    try:
        import win32com.client
        app = win32com.client.GetActiveObject(route.progid if route else capabilities.AUTOCAD_PROGID)
        host = capabilities.session_identity(app)
    except Exception as exc:
        if ((getattr(exc, "hresult", 0) or 0) & 0xffffffff) == 0x800401E3:
            return {"status": "no_visible_rot_instance"}
        return {"status": "probe_failed", "category": classify(exc), "type": type(exc).__name__}
    status = "identified" if host.year and host.product == "autocad" else "unverified"
    if route and (host.product != "autocad" or host.year != route.year or not ntpath.isabs(host.executable)
                  or ntpath.normcase(host.executable) != ntpath.normcase(route.executable)):
        status = "mismatch"
    return {"status": status, "year": host.year, "product": host.product}


def _installed_version(name):
    try:
        return version(name)
    except PackageNotFoundError:
        return None


def support_files(fonts, plot_directory):
    windows_fonts = Path(os.environ.get("WINDIR", "C:/Windows"))/"Fonts"
    names = {p.name.casefold() for p in windows_fonts.iterdir()} if os.name == "nt" and windows_fonts.is_dir() else set()
    font_results = {font: ("system_file_present" if font.casefold() in names else "not_verified")
                    for font in fonts}
    plots = sorted(p.name for p in plot_directory.glob("*.pc3")) if plot_directory and plot_directory.is_dir() else []
    return {"fonts": font_results, "font_mapping": "requires_cad_plot",
            "pc3_files": plots, "plot_devices": "requires_cad_plot"}


def inspect(workspace, year=None, probe_running=False, fonts=(), plot_directory=None):
    installed = capabilities.installed_windows()
    registered = capabilities.com_registration()
    dependencies = {name: find_spec(name) is not None for name in ("ezdxf", "pypdf", "PIL", "win32com")}
    try:
        with NamedTemporaryFile(dir=workspace, prefix=".saturncad-doctor-") as f:
            f.write(b"write test")
            f.flush()
        writable = True
        write_error = None
    except OSError as exc:
        writable = False
        write_error = {"type": type(exc).__name__, "errno": exc.errno}
    conflict = None
    route = None
    try:
        route = capabilities.require_registered_year(year, registered)
    except capabilities.VersionConflict as exc:
        conflict = str(exc)
    state = supervisor.default_state()
    try:
        skill_version = version("saturncad-skill")
    except PackageNotFoundError:
        skill_version = "source_checkout"
    running = {"status": "not_probed"}
    if probe_running:
        running = (probe_instance(route) if capabilities.platform_name() == "win32" and dependencies["win32com"]
                   else {"status": "requires_windows_and_autocad_extra"})
    actions = []
    if not writable:
        actions.append("Choose an existing writable directory. Close a program holding the output and retry in a new directory.")
    if not dependencies["pypdf"] or not dependencies["PIL"]:
        actions.append("Install the [intake] extra in the interpreter running SaturnCAD for PDF support.")
    if capabilities.platform_name() == "win32" and not dependencies["win32com"]:
        actions.append("Install the [autocad] extra for full AutoCAD COM, or use DXF mode.")
    if conflict:
        actions.append("Open the DXF in the intended installed AutoCAD release or select a verified COM route.")
    if route and not route.allow_launch:
        actions.append("Launch the requested AutoCAD yourself. Automation can attach only if the running executable matches.")
    if running["status"] in {"probe_failed","mismatch","unverified","no_visible_rot_instance"}:
        actions.append("Check that the intended AutoCAD is running and visible to this Windows user/session.")
    return {
        "python": sys.version.split()[0], "architecture": platform.machine(),
        "support_files": support_files(fonts, plot_directory),
        "dependency_versions": {package: _installed_version(package)
                                for package in ("ezdxf", "pypdf", "Pillow", "pywin32")}, "skill_version": skill_version, "platform": capabilities.platform_name(),
        "isolated_python": sys.prefix != sys.base_prefix,
        "dependencies_present": dependencies, "poppler_available": shutil.which("pdftoppm") is not None,
        "workspace_writable": writable, "workspace_error": write_error,
        "installed": [{"product": h.product, "year": h.year, "version": h.version, "evidence": h.evidence}
                      for h in installed], "com_registration": public_registration(registered),
        "requested_com_route": public_route(route) if route else None,
        "requested_year": year, "running_instance": running, "version_conflict": conflict, "next_actions": actions,
        "circuit_present": (state / "circuit.json").exists(),
        "interrupted_job_present": (state / "native-in-progress.json").exists(),
        "native_verified": False,
    }

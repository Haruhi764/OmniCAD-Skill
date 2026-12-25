"""Product identity, installed-host discovery and conservative capability negotiation."""
from dataclasses import asdict, dataclass
import ntpath
import os
import re
import sys
from pathlib import Path
from .profiles import BACKENDS

PRODUCTS = ("autocad", "lt", "unknown")
AUTOCAD_PROGID = "AutoCAD.Application"


def platform_name():
    """Platform for capability routing; callers can inject it in isolation."""
    return sys.platform


class VersionConflict(ValueError):
    """A requested AutoCAD release cannot be used before any drawing write."""


@dataclass(frozen=True)
class ComRegistration:
    curver: str = ""
    clsid: str = ""
    local_server32: str = ""
    executable: str = ""
    year: int | None = None
    status: str = "incomplete"
    progid: str = AUTOCAD_PROGID

    def report(self):
        return {**asdict(self), "evidence": "read_only_com_registration"}


@dataclass(frozen=True)
class ComRoute:
    registration: ComRegistration
    year: int
    executable: str
    allow_launch: bool = True

    @property
    def progid(self):
        return self.registration.progid

    def report(self):
        return {**self.registration.report(), "requested_year": self.year,
                "connection_mode": "attach_or_launch" if self.allow_launch else "attach_only"}


def _registry_default(key):
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, key, 0, winreg.KEY_READ) as handle:
            value, _ = winreg.QueryValueEx(handle, "")
    except OSError:
        return ""
    return value.strip() if isinstance(value, str) else ""


def _server_executable(command):
    # LocalServer32 can be quoted or a legacy unquoted path followed by options.
    value = os.path.expandvars(command).strip()
    match = re.match(r'(?i)^(?:"([^"]+\.exe)"|([^"]+?\.exe))(?=\s|$)', value)
    return (match[1] or match[2]) if match else ""


def _executable_year(exe):
    match = re.search(r"(?i)(?:^|[\\/])AutoCAD(?:\s+LT)?\s+(20\d{2})(?=$|[\\/])", exe)
    return int(match[1]) if match else None


RELEASE_PROGIDS = {year: f"{AUTOCAD_PROGID}.{version}" for year, version in (
    (2021, "24.0"), (2022, "24.1"), (2023, "24.2"), (2024, "24.3"),
    (2025, "25.0"), (2026, "25.1"), (2027, "26.0"),
)}


def executable_release(executable):
    """Read Windows product metadata without launching the executable."""
    try:
        import win32api
        from pywintypes import error as win32_error
    except ImportError:
        return None
    try:
        value=win32api.GetFileVersionInfo(executable,"\\")["ProductVersionMS"]
    except (win32_error,OSError,ValueError,KeyError):
        return None
    return acadver_year(f"{value>>16}.{value&0xffff}")


def _com_registration(progid, read=None, path_exists=None, release=None):
    """Read the effective HKCR view used by this interpreter; never call COM."""
    if read is None and platform_name() != "win32":
        return ComRegistration(status="unsupported_platform", progid=progid)
    release=release or executable_release
    read = read or _registry_default
    path_exists = path_exists or (lambda exe: Path(exe).is_file())
    curver = read(progid + r"\CurVer")
    clsid = read(progid + r"\CLSID")
    # CurVer is diagnostic. Our actual COM call uses the base ProgID;
    # do not authorize it using another ProgID's CLSID.
    if not re.fullmatch(r"\{[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\}", clsid):
        return ComRegistration(curver=curver, clsid=clsid, progid=progid)
    server = read("CLSID\\" + clsid + r"\LocalServer32")
    exe = _server_executable(server)
    valid_executable=ntpath.isabs(exe) and ntpath.basename(exe).casefold()=="acad.exe" and path_exists(exe)
    year=release(exe) if valid_executable else None
    verified=year is not None
    return ComRegistration(curver, clsid, server, exe, year if verified else None,
                           "identified" if verified else "incomplete", progid)


def com_registration(*, read=None, path_exists=None, release=None):
    return _com_registration(AUTOCAD_PROGID, read, path_exists, release)


def version_registration(year):
    progid = RELEASE_PROGIDS.get(year)
    return _com_registration(progid) if progid else None


def require_registered_year(year, registration=None):
    if year is None:
        full = {h.year for h in installed_windows() if h.product == "autocad" and h.year is not None}
        if len(full)>1:
            raise VersionConflict("Multiple full AutoCAD releases are installed. Select a release with --year "
                                  "or open the preserved DXF manually.")
        return None
    specific = version_registration(year)
    expected = set()
    if specific and specific.status == "identified":
        expected = {ntpath.normcase(host.executable) for host in installed_windows()
                    if host.product == "autocad" and host.year == year and ntpath.isabs(host.executable)}
        # Resolve the exact executable in the versioned CLSID against installed
        # inventory. A directory's name alone cannot authorize this route.
        if specific.year == year and ntpath.normcase(specific.executable) in expected:
            return ComRoute(specific, year, specific.executable)
    target = registration if registration is not None else com_registration()
    if target.status == "identified" and target.year == year:
        return ComRoute(target, year, target.executable)
    if specific and specific.clsid and specific.status == "identified" and len(expected)==1:
        # An overwritten LocalServer32 is unsafe for activation. Resolving the
        # known CLSID from the ROT cannot start a process, and the returned
        # application must match the installed executable before any write.
        return ComRoute(specific, year, next(iter(expected)), allow_launch=False)
    actual = f"AutoCAD {target.year}" if target.status == "identified" else "unverified"
    raise VersionConflict(
        f"AutoCAD {year} requested; Windows COM registration target is {actual}. "
        "No verified version-specific COM route was available. "
        "Open the original input manually in the requested AutoCAD release."
    )

@dataclass(frozen=True)
class Host:
    product: str
    year: int | None
    platform: str
    version: str = ""
    executable: str = ""
    evidence: str = "unknown"

    def __post_init__(self):
        if self.product not in PRODUCTS:
            raise ValueError("Unknown product identity")
        if self.year is not None and not 1982 <= self.year <= 2100:
            raise ValueError("Invalid release year")

    @property
    def interfaces(self):
        windows = self.platform == "win32"
        full = self.product == "autocad"
        lite = self.product == "lt"
        known_version = self.year is not None
        return {
            "external_com": windows and full,
            "autolisp": (full and self.platform in {"win32", "darwin"}) or
                        (lite and windows and known_version and self.year >= 2024),
            "visual_lisp": "full" if full and windows else
                           "limited" if lite and windows and known_version and self.year >= 2024 else "unknown",
            "scr": self.product in {"autocad", "lt"},
            "dxf_exchange": True,
            "native_runtime_verified": False,
        }

    def report(self):
        return {**asdict(self), "interfaces": self.interfaces,
                "runtime_status": "pending_native_test"}

def identity(text):
    normalized = str(text or "").casefold().strip()
    if re.search(r"\bautocad\s*lt\b|\bacadlt\b|\baclt\b", normalized):
        return "lt"
    if re.search(r"\bautocad\b|\bacad\b", normalized):
        return "autocad"
    return "unknown"

def release_year(*texts):
    for text in texts:
        match = re.search(r"(?<!\d)(20\d{2})(?!\d)", str(text or ""))
        if match:
            return int(match.group(1))
    return None

def acadver_year(version):
    # Autodesk ACADVER (product version), not DXF database $ACADVER.
    # Unknown releases remain unknown rather than extrapolating the sequence.
    match = re.match(r"R?(\d+\.\d+)", str(version or ""))
    return {"24.0":2021,"24.1":2022,"24.2":2023,"24.3":2024,
            "25.0":2025,"25.1":2026,"26.0":2027}.get(match.group(1)) if match else None

def installed_windows():
    """Read registered product information; no COM attach, launch or registry writes."""
    if platform_name() != "win32":
        return []
    import winreg
    found = {}
    def children(key):
        count = winreg.QueryInfoKey(key)[0]
        return [winreg.EnumKey(key, i) for i in range(count)]

    def value(key, *names):
        for n in names:
            try:
                data = winreg.QueryValueEx(key, n)[0]
                if isinstance(data, str) and data:
                    return data
            except OSError:
                continue
        return ""

    for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for family in ("AutoCAD", "AutoCAD LT"):
            prefix = r"SOFTWARE\Autodesk" + "\\" + family
            try:
                with winreg.OpenKey(root, prefix) as top:
                    releases = children(top)
                for release in releases:
                    with winreg.OpenKey(root, prefix+"\\"+release) as group:
                        names = children(group)
                    for sku in names:
                        with winreg.OpenKey(root, prefix+"\\"+release+"\\"+sku) as key:
                            title = value(key, "ProductName", "DisplayName")
                            loc = value(key, "AcadLocation", "InstallLocation", "InstallPath")
                        # SKU prefixes are checked as well because shared registries
                        # can contain LT registrations under the AutoCAD family.
                        kind = identity("acadlt" if sku.upper().startswith(("ACADLT-", "ACLT-")) else family)
                        explicit = identity(title)
                        if explicit != "unknown":
                            kind = explicit
                        if not loc:
                            continue
                        exe = Path(loc) / ("acadlt.exe" if kind == "lt" else "acad.exe")
                        if Path(loc).suffix.casefold() == ".exe":
                            exe = Path(loc)
                        if not exe.is_file() or identity(exe.stem) != kind:
                            continue
                        year = release_year(title, loc) or (
                            acadver_year(release) if kind=="autocad" else
                            {"R29":2023,"R30":2024,"R31":2025,"R32":2026}.get(release.upper()))
                        host = Host(kind, year, "win32", release,
                                    str(exe), "registry_and_executable")
                        found[(kind, str(exe).casefold())] = host
            except OSError:
                continue
    return list(found.values())

def com_failure(exc):
    """Classify transport errors, including signed HRESULTs inside DISP_E_EXCEPTION."""
    code = getattr(exc, "hresult", None)
    if not isinstance(code, int):
        return None
    code &= 0xffffffff
    if code == 0x80020009:
        info = getattr(exc, "excepinfo", None)
        if isinstance(info, (list, tuple)) and len(info) > 5 and isinstance(info[5], int):
            code = info[5] & 0xffffffff
    if code in (0x800706BA, 0x800706BE, 0x800706BF, 0x80010108,
                0x80010007, 0x80010012, 0x800401FD):
        return "disconnected"
    if code in (0x80010001, 0x8001010A):
        return "busy"
    return None


def session_identity(application):
    """Inspect a full COM object after attach, never infer LT support from its version."""
    facts = []
    version = ""
    exe = ""
    for field, getter in (("name", lambda: application.Name),
                          ("path", lambda: application.FullName),
                          ("program", lambda: application.ActiveDocument.GetVariable("PROGRAM"))):
        try:
            item = str(getter())
            if field == "path" and item.casefold().endswith(".exe"):
                exe = item
                # Directory names alone cannot identify the running product.
                facts.append(identity(ntpath.basename(item)))
            else:
                facts.append(identity(item))
        except AttributeError:
            continue
        except Exception as exc:
            # Busy or disconnected is not an identity result.
            if com_failure(exc):
                raise
    try:
        version = str(application.Version)
    except AttributeError:
        pass
    known = set(facts) - {"unknown"}
    product = next(iter(known)) if len(known) == 1 else "unknown"
    if exe and ntpath.basename(exe).casefold() not in ("acad.exe", "acadlt.exe"):
        product = "unknown"
    reported_year = acadver_year(version)
    path_year = _executable_year(exe)
    year = None if path_year and reported_year != path_year else reported_year
    return Host(product, year, platform_name(), version, exe, "live_com_identity")

def probe_session_file(path):
    """Read a native in-application diagnostic; treat it as user-supplied evidence."""
    fields = dict(line.split("=", 1) for line in Path(path).read_text(encoding="utf-8-sig").splitlines()
                  if "=" in line)
    program = fields.get("PROGRAM", "").casefold()
    if program not in {"acad", "acadlt"} or not fields.get("ACADVER"):
        raise ValueError("Expected PROGRAM and ACADVER from a CAD session")
    # PLATFORM can be localized; the script emits WINDOWS or OTHER.
    platform = "win32" if fields.get("OS") == "WINDOWS" else "unknown"
    return Host(identity(program), acadver_year(fields["ACADVER"]), platform,
                fields["ACADVER"], evidence="user_supplied_native_session_probe")

def choose(hosts, backend="auto", product="auto", year=None, platform=None):
    if backend not in BACKENDS or product not in ("auto", "autocad", "lt"):
        raise ValueError("Invalid backend/product preference")
    platform = platform or platform_name()
    options = [h for h in hosts if product == "auto" or h.product == product]
    if year is not None:
        options = [h for h in options if h.year == year]
    options = list({(h.product, h.year, h.executable.casefold()): h for h in options}.values())
    host = options[0] if len(options) == 1 else Host(
        product if product != "auto" else "unknown", year, platform,
        evidence="requested_unverified" if product != "auto" else "ambiguous_or_absent")
    if backend == "com":
        if not host.interfaces["external_com"] or len(options) > 1 or (hosts and not options):
            raise ValueError("COM requires an identified full Windows AutoCAD; use exchange for LT or an ambiguous host")
        return host, "com"
    if backend == "auto" and host.interfaces["external_com"] and len(options) == 1:
        return host, "com"
    return host, "exchange"


def publication_route(hosts, backend, product, year, experimental_lt, platform=None):
    """Keep the established COM entry point and require explicit LT opt-in."""
    platform = platform or platform_name()
    if backend == "exchange" or product == "lt" or experimental_lt:
        if (backend, product, experimental_lt) != ("exchange", "lt", True):
            raise ValueError("Experimental LT requires --backend exchange --product lt --experimental-lt")
        return choose(hosts, "exchange", "lt", year, platform)
    if platform != "win32":
        raise ValueError("Full AutoCAD native publication requires Windows")
    if hosts and not any(host.product == "autocad" for host in hosts):
        raise ValueError("Full AutoCAD was not found. LT exchange requires explicit Experimental opt-in")
    # A full installation can be unregistered or coexist with other full versions.
    # The worker confirms the live product and any explicitly requested year.
    return Host("autocad", year, platform, evidence="live_full_product_check_required"), "com"

"""Explicit, side-by-side release updates for a user-selected installation root."""
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
from importlib.metadata import PackageNotFoundError, version
import json
import os
import platform
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import time
from tempfile import NamedTemporaryFile, TemporaryDirectory, TemporaryFile, mkdtemp
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
import venv
from zipfile import BadZipFile, ZipFile

REPOSITORY = "Haruhi764/SaturnCAD-Skill"
API = f"https://api.github.com/repos/{REPOSITORY}"
DOWNLOAD = f"https://github.com/{REPOSITORY}/releases/download/"
HOSTS = {"api.github.com", "github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"}
CHANNELS = {"stable": 2, "beta": 0, "rc": 1}
CAP = 180 << 20
RELEASE_PRINCIPAL = "saturncad-release"
RELEASE_NAMESPACE = "release@saturncad-skill"


def release_statement(tag, digest):
    """Canonical LF-delimited statement for one repository, tag and installer."""
    release_version(tag)
    if not re.fullmatch(r"[a-f0-9]{64}", digest):
        raise ValueError("Missing exact installer SHA-256")
    return f"{REPOSITORY}\n{tag}\n{asset_name(tag)}\n{digest}\n".encode("ascii")


def verify_release(tag, digest, signature, trust, verifier):
    if trust is None or verifier is None:
        raise ValueError("Online installation requires an independently provisioned release trust file and verifier")
    if any(not path.is_absolute() or not path.is_file() for path in (trust, verifier)):
        raise ValueError("Release trust file and OpenSSH verifier must be existing absolute paths")
    try:
        subprocess.run([str(verifier), "-Y", "verify", "-f", str(trust), "-I", RELEASE_PRINCIPAL,
                        "-n", RELEASE_NAMESPACE, "-s", str(signature)],
                       input=release_statement(tag, digest), capture_output=True, timeout=15, check=True)
    except subprocess.CalledProcessError as exc:
        raise ValueError("Managed release signature verification failed") from exc


def release_version(value):
    match = re.fullmatch(r"v?(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:(b|rc)([1-9]\d*))?", value)
    if not match:
        raise ValueError("Expected a stable, beta or RC release version")
    major, minor, patch, phase, serial = match.groups()
    return int(major), int(minor), int(patch), {None: 2, "rc": 1, "b": 0}[phase], int(serial or 0)


def asset_name(tag):
    return f"SaturnCAD-{tag.removeprefix('v')}-managed.zip"


def _validate_url(url):
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or parsed.netloc not in HOSTS or parsed.username or parsed.fragment):
        raise ValueError("Update URL is outside the official HTTPS endpoints")


class OfficialRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _validate_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def transfer(url, target, limit):
    _validate_url(url)
    request = Request(url, headers={"User-Agent": "SaturnCAD-Update", "Accept": "application/vnd.github+json" if url.startswith(API + "/") else "*/*"})
    total = 0
    with build_opener(OfficialRedirect()).open(request, timeout=12) as response:
        while block := response.read(1 << 17):
            total += len(block)
            if total > limit:
                raise ValueError("Update download exceeds size limit")
            target.write(block)


def fetch_releases(channel):
    from io import BytesIO
    data = BytesIO()
    suffix = "/releases/latest" if channel == "stable" else "/releases?per_page=100"
    transfer(API + suffix, data, 4 << 20)
    payload = json.loads(data.getvalue())
    return [payload] if channel == "stable" else payload


def check(current, channel):
    installed = release_version(current)
    try:
        rows = fetch_releases(channel)
    except HTTPError as exc:
        with exc:
            raw = exc.read(8192)
        try:
            message = json.loads(raw).get("message", "")
        except (ValueError, AttributeError):
            message = ""
        quota = exc.headers.get("X-RateLimit-Remaining")
        retry = exc.headers.get("Retry-After")
        secondary = "secondary rate limit" in str(message).lower()
        limited = exc.code == 429 or (exc.code == 403 and (quota == "0" or retry or secondary))
        return {"status": "rate_limited" if limited else "http_error", "current": current,
                "http_status": exc.code, "remaining": quota, "retry_after": retry,
                "rate_reset": exc.headers.get("X-RateLimit-Reset"),
                "github_request_id": exc.headers.get("X-GitHub-Request-Id"),
                "diagnostic": "secondary_rate_limit" if secondary else None}
    except (URLError, TimeoutError, OSError) as exc:
        return {"status": "offline", "current": current, "detail": type(exc).__name__}
    candidates = []
    for row in rows:
        if row["draft"]:
            continue
        tag = row["tag_name"]
        try:
            parsed = release_version(tag)
        except ValueError:
            continue
        if parsed[3] < CHANNELS[channel] or row["prerelease"] != (parsed[3] != 2):
            continue
        candidates.append((parsed, row))
    if not candidates:
        return {"status": "no_release", "current": current}
    newest, row = max(candidates, key=lambda item: item[0])
    tag = row["tag_name"]
    expected = DOWNLOAD + tag + "/" + asset_name(tag)
    matching = [a for a in row["assets"] if a["name"] == asset_name(tag)
                and a["browser_download_url"] == expected
                and re.fullmatch(r"sha256:[a-f0-9]{64}", a.get("digest") or "")]
    legacy = [{"name": a["name"], "sha256": (a.get("digest") or "").removeprefix("sha256:")}
              for a in row["assets"] if a["name"] == "SHA256SUMS.txt" or a["name"].endswith((".zip", ".whl"))]
    return {"status": "available" if newest > installed else "up_to_date", "current": current, "tag": tag,
            "notes": (row.get("body") or "")[:16000], "url": f"https://github.com/{REPOSITORY}/releases/tag/{tag}",
            "legacy_manual_assets": legacy if not matching else [],
            "asset": {"url": expected, "sha256": matching[0]["digest"][7:]} if len(matching) == 1 else None}


def runtime_identity():
    return {"platform": sys.platform, "machine": platform.machine().casefold(),
            "python": ".".join(map(str, sys.version_info[:2]))}


def file_hash(path):
    h = sha256()
    with path.open("rb") as stream:
        while block := stream.read(1 << 20):
            h.update(block)
    return h.hexdigest()


def unpack(bundle, destination, expected_hash):
    if not re.fullmatch("[a-f0-9]{64}", expected_hash):
        raise ValueError("Installer SHA-256 mismatch")
    # Verify and extract the same private bytes, even if the source is replaced.
    with TemporaryFile(dir=destination) as snapshot, bundle.open("rb") as source:
        digest = sha256()
        total = 0
        while data := source.read(1 << 20):
            total += len(data)
            if total > CAP:
                raise ValueError("Installer file exceeds size limit")
            digest.update(data)
            snapshot.write(data)
        if digest.hexdigest() != expected_hash:
            raise ValueError("Installer SHA-256 mismatch")
        snapshot.seek(0)
        with ZipFile(snapshot) as archive:
            extract_members(archive, destination)
    meta = json.loads((destination/"bundle.json").read_bytes())
    existing = {p.relative_to(destination).as_posix(): file_hash(p)
                for p in destination.rglob("*") if p.is_file() and p != destination/"bundle.json"}
    if (meta.get("schema") != 1 or meta["files"] != existing or "skill/SKILL.md" not in existing
            or "skill/examples/bracket.json" not in existing or not any(p.startswith("skill/references/") for p in existing)):
        raise ValueError("Installer requires matching Skill, references, example and complete checksums")
    runtime = meta.get("runtime")
    if runtime and runtime != runtime_identity():
        raise ValueError(f"Installer runtime {runtime} does not match {runtime_identity()}")
    version_tag = meta["version"]
    release_version(version_tag)
    wheel = meta["wheel"]
    if wheel != f"wheelhouse/saturncad_skill-{version_tag}-py3-none-any.whl" or wheel not in existing:
        raise ValueError("Installer wheel/version mismatch")
    with ZipFile(destination/wheel) as installed:
        payload = {name for name in installed.namelist() if name.startswith("saturncad/")}
        source = {name.removeprefix("skill/src/") for name in existing if name.startswith("skill/src/saturncad/")}
        if not payload or payload != source or any(
                installed.read(name).replace(b"\r\n", b"\n") !=
                (destination/"skill/src"/name).read_bytes().replace(b"\r\n", b"\n") for name in payload):
            raise ValueError("Wheel source differs from the bundled Skill source")
    return meta


def extract_members(archive, destination):
    entries = archive.infolist()
    if len(entries) > 3000 or sum(item.file_size for item in entries) > CAP:
        raise ValueError("Installer expansion exceeds limits")
    names = set()
    devices = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(10)), *(f"LPT{i}" for i in range(10))}
    for item in entries:
        path = PurePosixPath(item.filename)
        allowed = (item.filename == "bundle.json" or
                   (len(path.parts) > 1 and path.parts[0] == "skill") or
                   (len(path.parts) == 2 and path.parts[0] == "wheelhouse" and path.suffix == ".whl"))
        if (not allowed or path.is_absolute() or path.as_posix() != item.filename or
                any(not re.fullmatch(r"[A-Za-z0-9_.+-]+", part) or part in {".", ".."} or part.endswith(".") or
                    part.split(".")[0].upper() in devices for part in path.parts)
                or stat.S_ISLNK(item.external_attr >> 16) or item.is_dir() or item.filename.casefold() in names):
            raise ValueError("Unsafe installer archive member")
        names.add(item.filename.casefold())
        target = destination.joinpath(*path.parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        with archive.open(item) as source, target.open("xb") as output:
            shutil.copyfileobj(source, output)


def state(root):
    path = root/"current.json"
    if path.exists():
        return json.loads(path.read_bytes())
    try:
        local = version("saturncad-skill")
    except PackageNotFoundError:
        local = None
    return {"active": None, "previous": None, "baseline": local, "history": []}


@contextmanager
def lock(root):
    if not root.is_dir():
        raise ValueError("Choose an existing dedicated managed installation directory")
    path = root/".update-lock"
    with path.open("x", encoding="ascii") as stream:
        stream.write(str(os.getpid()))
    try:
        yield
    finally:
        path.unlink()


def process_exists(pid):
    if not 0 < pid < 2**31:
        raise ValueError("Invalid lock owner PID")
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        return True
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel.OpenProcess(0x1000, False, pid)
    if handle:
        kernel.CloseHandle(handle)
        return True
    code = ctypes.get_last_error()
    if code == 87:  # ERROR_INVALID_PARAMETER for a nonexistent PID.
        return False
    raise ctypes.WinError(code)


def recover_lock(root, pid, *, confirmed):
    if not confirmed:
        raise ValueError("Explicit recovery confirmation required")
    marker = root/".update-lock"
    # Serialize recovery separately. The active updater owns .update-lock.
    guard = root/".recovery-lock"
    with guard.open("x", encoding="ascii"):
        pass
    try:
        if marker.read_text(encoding="ascii") != str(pid) or process_exists(pid):
            raise ValueError("The lock owner changed or is still running")
        archive = root/f".interrupted-{pid}-{time.time_ns()}.lock"
        marker.rename(archive)
        return {"recovered": True, "archived_marker": archive.name}
    finally:
        guard.unlink()


def save_state(root, settings, filename="current.json"):
    with NamedTemporaryFile(dir=root, prefix=".state-", delete=False) as stream:
        pending = Path(stream.name)
        stream.write(json.dumps(settings, indent=2).encode("utf8"))
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(pending, root/filename)


def python_at(directory):
    return directory/"venv"/("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _environment():
    return {key: value for key, value in os.environ.items() if not key.upper().startswith(("PYTHON", "PIP_"))}


def check_windows_install_paths(candidate, wheels):
    # Site-packages paths in a standard Windows wheel are unchanged by pip.
    # Enforce the portable Win32 length even when a local policy permits more.
    site_packages = candidate/"venv/Lib/site-packages"
    for wheel in wheels:
        with ZipFile(wheel) as archive:
            for entry in archive.infolist():
                parts = PurePosixPath(entry.filename).parts
                if not parts:
                    continue
                path = site_packages.joinpath(*parts)
                if len(str(path).encode("utf-16-le")) // 2 >= 260:
                    raise ValueError("Managed install paths exceed the portable Windows limit; use a shorter installation root")


def prepare(candidate, meta):
    wheel = candidate/meta["wheel"]
    wheels = sorted(wheel.parent.glob("*.whl"))
    if sys.platform == "win32":
        check_windows_install_paths(candidate, wheels)
    venv.create(candidate/"venv", with_pip=True)
    python = python_at(candidate)
    subprocess.run([str(python), "-I", "-m", "pip", "--isolated", "install", "--no-index", "--no-deps",
                    *map(str, wheels)],
                   check=True, timeout=180, env=_environment())


def health(candidate, expected):
    python = python_at(candidate)
    env = _environment()
    commands = [
        ["-c", "from importlib.metadata import version; print(version('saturncad-skill'))"],
        ["-m", "pip", "check"],
        ["-c", "import PIL, pypdf; import sys; "
         "exec('import win32com.client') if sys.platform == 'win32' else None"],
    ]
    for idx, args in enumerate(commands):
        out = subprocess.run([str(python), "-I", *args], timeout=30, check=True, env=env, capture_output=True)
        if idx == 0 and out.stdout.decode().strip() != expected:
            raise ValueError("Installed interpreter reports a different version")
    with TemporaryDirectory(dir=candidate) as temp:
        sample = candidate/"skill/examples/bracket.json"
        drawing = Path(temp)/"health.dxf"
        subprocess.run([str(python), "-I", "-m", "saturncad", "build", str(sample), str(drawing)],
                       timeout=45, check=True, env=env, capture_output=True)
        if not drawing.is_file():
            raise ValueError("DXF health check did not produce a drawing")
        outcome = subprocess.run([str(python), "-I", "-m", "saturncad", "audit", str(sample), str(drawing)],
                                 timeout=45, env=env, capture_output=True)
        proof = json.loads(outcome.stdout)
        if not proof["trace"]["checks_clear"]:
            raise ValueError("DXF health check failed readback")


def event(settings, operation, **fields):
    settings["history"] = [*settings["history"], {"action": operation,
        "utc": datetime.now(timezone.utc).isoformat(), **fields}][-100:]


def install(root, bundle, expected_hash, tag, *, confirmed):
    if not confirmed:
        raise ValueError("Explicit confirmation required before modifying the managed root")
    target_version = tag.removeprefix("v")
    requested = release_version(target_version)
    with lock(root):
        settings = state(root)
        current = settings["active"]["version"] if settings["active"] else settings["baseline"]
        if current and requested <= release_version(current):
            raise ValueError("Update must be newer than the active version")
        name = target_version + "-" + expected_hash[:12]
        if not re.fullmatch("[a-f0-9]{64}", expected_hash):
            raise ValueError("Missing exact installer SHA-256")
        versions = root/"versions"
        versions.mkdir(exist_ok=True)
        candidate = Path(mkdtemp(prefix=name + "-", dir=versions))
        name = candidate.name
        try:
            meta = unpack(bundle, candidate, expected_hash)
            if meta["version"] != target_version:
                raise ValueError("Installer version does not match the confirmed tag")
            prepare(candidate, meta)
            health(candidate, target_version)
        except Exception as failure:
            event(settings, "failed_before_activation", version=target_version, candidate=name)
            try:
                save_state(root, settings)
            except OSError as log_error:
                raise failure from log_error
            raise
        settings["previous"] = settings["active"]
        settings["active"] = {"version": target_version, "directory": name, "sha256": expected_hash,
                              "installed_sha256": installed_fingerprint(candidate)}
        event(settings, "activated", version=target_version, sha256=expected_hash)
        save_state(root, settings)
        return settings


def installed_fingerprint(path):
    """Hash persisted Skill inputs and executable environment without importing it."""
    files = {}
    for file in path.rglob("*"):
        relative = file.relative_to(path)
        if relative.parts[0] not in {"bundle.json", "skill", "wheelhouse", "venv"}:
            continue
        if file.is_file() and "__pycache__" not in relative.parts and file.suffix != ".pyc":
            files[relative.as_posix()] = file_hash(file)
    return sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode("ascii")).hexdigest()


def verify_generation(root, item):
    path = generation(root, item)
    if not item.get("installed_sha256"):
        raise ValueError("Unpinned older generation; reinstall using its verified installer before reactivation")
    if installed_fingerprint(path) != item["installed_sha256"]:
        raise ValueError("Managed installation integrity changed; preserve it and reinstall from a verified bundle")
    return path


def rollback(root, *, confirmed):
    if not confirmed:
        raise ValueError("Explicit confirmation required for rollback")
    with lock(root):
        settings = state(root)
        active = settings["active"]
        if active is None:
            raise ValueError("No managed version to roll back")
        previous = settings["previous"]
        if previous:
            verify_generation(root, previous)
        settings["active"], settings["previous"] = previous, active
        event(settings, "rolled_back", version=previous["version"] if previous else settings["baseline"])
        save_state(root, settings)
        return settings


def generation(root, item):
    name = item["directory"]
    release_version(item["version"])
    prefix = item["version"] + "-" + item["sha256"][:12]
    if not re.fullmatch(re.escape(prefix) + r"-[a-z0-9_]+", name):
        raise ValueError("Invalid managed generation")
    return root/"versions"/name

def reminder(root, current, *, online=False, now=None):
    """Explicit startup hook. Drawing commands never call the feed."""
    now = time.time() if now is None else now
    config_path = root/"preferences.json"
    if not config_path.is_file():
        return {"status": "offer_opt_in", "current": current}
    config = json.loads(config_path.read_bytes())
    if not config["enabled"]:
        return {"status": "disabled", "current": current}
    channel = config["channel"]
    cache_path = root/f"reminder-{channel}.json"
    with lock(root):
        cached = json.loads(cache_path.read_bytes()) if cache_path.is_file() else {}
        usable = cached.get("result", {}).get("current") == current
        if usable and now < cached["next_check"]:
            return cached["result"] | {"cached": True}
        if not online:
            return {"status": "check_due", "current": current, "channel": channel}
        result = check(current, channel)
        deadline = now + config["hours"] * 3600
        if result["status"] == "rate_limited":
            retry = str(result.get("retry_after") or "")
            reset = str(result.get("rate_reset") or "")
            if retry.isdigit():
                deadline = max(deadline, now + int(retry))
            if reset.isdigit():
                deadline = max(deadline, int(reset))
        save_state(root, {"result": result, "next_check": deadline}, cache_path.name)
        return result | {"cached": False}


def main(argv=None):
    from argparse import ArgumentParser
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    actions = parser.add_subparsers(dest="action", required=True)
    for action in ("check", "install"):
        item = actions.add_parser(action)
        item.add_argument("--channel", choices=CHANNELS, default="stable")
        if action == "install":
            item.add_argument("tag")
            item.add_argument("sha256")
            item.add_argument("--bundle", type=Path, help="Manual offline installation from an independently verified ZIP")
            item.add_argument("--release-trust", type=Path, help="Out-of-band OpenSSH allowed signers file")
            item.add_argument("--ssh-keygen", type=Path, help="Trusted absolute path to OpenSSH ssh-keygen")
            item.add_argument("--confirm", action="store_true")
    startup = actions.add_parser("startup", help="Explicit update reminder hook")
    startup.add_argument("--online", action="store_true")
    config = actions.add_parser("preferences")
    config.add_argument("mode", choices=("on", "off"))
    config.add_argument("--channel", choices=CHANNELS, default="stable")
    config.add_argument("--hours", type=int, choices=range(1, 169), default=24, metavar="1..168")
    actions.add_parser("history")
    active_cmd = actions.add_parser("active")
    active_cmd.add_argument("--skill-path", type=Path)
    active_cmd.add_argument("--interpreter", type=Path)
    actions.add_parser("rollback").add_argument("--confirm", action="store_true")
    recovery = actions.add_parser("recover-lock")
    recovery.add_argument("pid", type=int)
    recovery.add_argument("--confirm", action="store_true")
    args = parser.parse_args(argv)
    root = args.root.resolve()
    try:
        settings = state(root)
        active = settings["active"]
        current = active["version"] if active else settings["baseline"]
        if args.action == "check":
            result = check(current or "0.0.0", args.channel)
        elif args.action == "startup":
            result = reminder(root, current or "0.0.0", online=args.online)
        elif args.action == "preferences":
            result = {"enabled": args.mode == "on", "channel": args.channel, "hours": args.hours}
            with lock(root):
                save_state(root, result, "preferences.json")
        elif args.action == "history":
            result = settings
        elif args.action == "active":
            result = {"active": active, "baseline": settings["baseline"]}
            if active:
                path = generation(root, active)
                pin = active.get("installed_sha256")
                integrity = ("unverified_legacy" if not pin else
                             "matched" if installed_fingerprint(path) == pin else "changed")
                result.update(skill=str(path/"skill"), interpreter=str(python_at(path)),
                              integrity=integrity, agent_paths="not_supplied")
                if args.skill_path is not None or args.interpreter is not None:
                    if args.skill_path is None or args.interpreter is None:
                        raise ValueError("Supply both observed Agent paths for comparison")
                    matched = (args.skill_path.resolve() == (path/"skill").resolve() and
                               args.interpreter.resolve() == python_at(path).resolve() and integrity == "matched")
                    result["agent_paths"] = "matched" if matched else "mismatch"
        elif args.action == "rollback":
            result = rollback(root, confirmed=args.confirm)
        elif args.action == "recover-lock":
            result = recover_lock(root, args.pid, confirmed=args.confirm)
        elif not args.confirm:
            raise ValueError("Review the version and digest first, then explicitly confirm")
        elif args.bundle:
            if args.release_trust is not None or args.ssh_keygen is not None:
                raise ValueError("Release trust options apply to online installation only")
            result = install(root, args.bundle, args.sha256, args.tag, confirmed=True)
        else:
            if args.release_trust is None or args.ssh_keygen is None:
                raise ValueError("Online installation requires an independently provisioned release trust file and verifier")
            chosen = check(current or "0.0.0", args.channel)
            asset = chosen.get("asset")
            if (chosen["status"] != "available" or chosen.get("tag") != args.tag or
                    not asset or asset["sha256"] != args.sha256):
                raise ValueError("Confirmed release or digest differs from GitHub metadata")
            with TemporaryDirectory(dir=root) as temporary:
                signature = Path(temporary)/"release.sig"
                with signature.open("xb") as output:
                    transfer(asset["url"] + ".sig", output, 16 << 10)
                verify_release(args.tag, args.sha256, signature, args.release_trust, args.ssh_keygen)
                download = Path(temporary)/"release.zip"
                with download.open("xb") as output:
                    transfer(asset["url"], output, CAP)
                result = install(root, download, args.sha256, args.tag, confirmed=True)
    except (ValueError, KeyError, TypeError, OSError, BadZipFile, subprocess.SubprocessError) as exc:
        print(json.dumps({"status": "error", "type": type(exc).__name__, "detail": str(exc)}))
        return 2
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

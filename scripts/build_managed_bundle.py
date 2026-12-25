"""Assemble a managed installer from a committed Skill and a platform wheelhouse."""
import argparse
from hashlib import sha256
from pathlib import Path
import json
import platform
import sys
from subprocess import check_output
from zipfile import ZIP_DEFLATED, ZipFile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("version")
    parser.add_argument("wheelhouse", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    sources = check_output(["git", "ls-tree", "-r", "--name-only", "HEAD"], text=True).splitlines()
    paths = [p for p in sources if p.startswith(("references/", "examples/", "src/saturncad/", "scripts/")) or
             p in {"SKILL.md","README.md","README_EN.md","CHANGELOG.md","LICENSE","pyproject.toml"}]
    files = {f"skill/{path}": check_output(["git", "show", "HEAD:"+path]) for path in paths}
    for path in args.wheelhouse.glob("*.whl"):
        files[f"wheelhouse/{path.name}"] = path.read_bytes()
    target = f"wheelhouse/saturncad_skill-{args.version}-py3-none-any.whl"
    if target not in files:
        raise ValueError("Missing primary wheel")
    runtime = {"platform":sys.platform,"machine":platform.machine().casefold(),
               "python":".".join(map(str,sys.version_info[:2]))}
    meta = {"schema":1,"version":args.version,"wheel":target,"runtime":runtime,
            "files":{name:sha256(data).hexdigest() for name,data in files.items()}}
    with ZipFile(args.output,"x",ZIP_DEFLATED,compresslevel=5) as z:
        for file, content in files.items():
            z.writestr(file,content)
        z.writestr("bundle.json",json.dumps(meta))
    with ZipFile(args.output) as z:
        assert z.testzip() is None
    digest=sha256(args.output.read_bytes()).hexdigest()
    args.output.with_suffix(".zip.sha256").write_text(f"{digest}  {args.output.name}\n",encoding="ascii")
    print(digest)


if __name__ == "__main__":
    main()

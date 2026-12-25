"""Verify that installable package contents match this source checkout."""
from argparse import ArgumentParser
import base64
from collections import Counter
import configparser
import csv
from email.parser import BytesParser
import hashlib
from io import StringIO
from pathlib import Path
import stat
from zipfile import ZipFile

from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10 release jobs
    import tomli as tomllib


def _required(condition, message):
    if not condition:
        raise ValueError(message)


def _record(package, record):
    rows=csv.reader(StringIO(package.read(record).decode("utf-8")),strict=True)
    seen=set()
    for name,digest,size in rows:
        _required(name not in seen and name in package.NameToInfo,"Duplicate or foreign RECORD member")
        seen.add(name)
        if name==record:
            _required(not digest and not size,"Invalid RECORD self-entry")
        else:
            data=package.read(name)
            code=base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
            _required(digest=="sha256="+code and size==str(len(data)),f"Incorrect RECORD for {name}")
    _required(seen==set(package.namelist()),"Incomplete wheel RECORD")


def _metadata(package, prefix, project):
    data=BytesParser().parsebytes(package.read(prefix+"METADATA"))
    for key,value in [("Name",project["name"]),("Version",project["version"])]:
        _required(data.get_all(key)==[value],f"Wheel {key} differs from project")
    python=data.get_all("Requires-Python",[])
    _required(len(python)==1 and SpecifierSet(python[0])==SpecifierSet(project["requires-python"]),
              "Python requirement differs")
    extras=project.get("optional-dependencies",{})
    _required(sorted(data.get_all("Provides-Extra",[]))==sorted(extras),"Wheel extras differ")
    deps=[Requirement(raw) for raw in project["dependencies"]]
    for group,specs in extras.items():
        for spec in specs:
            base,_,marker=spec.partition(";")
            condition=f"({marker.strip()}) and " if marker.strip() else ""
            deps.append(Requirement(f'{base}; {condition}extra == "{group}"'))
    _required(Counter(map(Requirement,data.get_all("Requires-Dist",[])))==Counter(deps),
              "Wheel dependencies or markers differ")
    parser=configparser.ConfigParser(interpolation=None)
    parser.optionxform=str
    parser.read_string(package.read(prefix+"entry_points.txt").decode("utf8"))
    _required(not parser.defaults() and parser.sections()==["console_scripts"]
              and dict(parser["console_scripts"])==project["scripts"],"Unexpected launch target")
    _required(package.read(prefix+"top_level.txt").split()==[b"saturncad"],"Unexpected package root")
    wheel=BytesParser().parsebytes(package.read(prefix+"WHEEL"))
    _required(wheel.get_all("Tag")==["py3-none-any"] and wheel.get_all("Root-Is-Purelib")==["true"]
              and wheel.get_all("Wheel-Version")==["1.0"],"Unexpected wheel tags")


def verify(wheel, root):
    sources = {
        item.relative_to(root/"src").as_posix(): item
        for item in (root/"src"/"saturncad").rglob("*")
        if item.is_file() and "__pycache__" not in item.parts and item.suffix != ".pyc"
    }
    project=tomllib.loads((root/"pyproject.toml").read_text(encoding="utf8"))["project"]
    prefix="saturncad_skill-"+project["version"]+".dist-info/"
    info={prefix+s for s in ("METADATA","WHEEL","RECORD","entry_points.txt","top_level.txt")}
    with ZipFile(wheel) as package:
        names=set(package.namelist())
        _required(len(names)==len(package.filelist) and
                  not any(stat.S_ISLNK(m.external_attr >> 16) for m in package.filelist),
                  "Wheel contains duplicate or linked members")
        licenses=names & {prefix+"LICENSE",prefix+"licenses/LICENSE"}
        _required(len(licenses)==1 and names==set(sources)|info|licenses,"Unexpected wheel file set")
        if package.testzip() is not None:
            raise ValueError("Invalid wheel archive")
        _required(package.read(next(iter(licenses))).replace(b"\r\n",b"\n")
                  ==(root/"LICENSE").read_bytes().replace(b"\r\n",b"\n"),"License differs")
        _record(package,prefix+"RECORD")
        _metadata(package,prefix,project)
        contents = [name for name in package.namelist() if name.startswith("saturncad/")]
        if set(contents) != sources.keys() or len(contents) != len(sources):
            raise ValueError("Wheel package manifest differs from the source directory")
        for name in contents:
            expected = sources[name].read_bytes().replace(b"\r\n",b"\n")
            if package.read(name).replace(b"\r\n",b"\n") != expected:
                raise ValueError(f"Wheel payload differs: {name}")
    return len(sources)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("wheel",type=Path)
    parser.add_argument("--root",type=Path,default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    print(f"Wheel matches source ({verify(args.wheel,args.root)} package files)")

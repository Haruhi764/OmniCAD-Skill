"""Check release provenance against matched content with independently re-built RECORD rows."""
import base64
import hashlib
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile
from scripts.verify_wheel_source import verify


class VerifyDistribution(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        package=self.root/"src"/"saturncad"
        package.mkdir(parents=True)
        project=('[project]\nname = "saturncad-skill"\nversion = "1.5.0b1"\nrequires-python = ">=3.10"\n'
                 'dependencies = ["ezdxf>=1.4,<2"]\n[project.optional-dependencies]\n'
                 'autocad = ["pywin32>=306; platform_system == \'Windows\'"]\n'
                 '[project.scripts]\nsaturncad = "saturncad.cli:main"\n')
        (self.root/'pyproject.toml').write_text(project, encoding='utf8')
        (self.root/'LICENSE').write_bytes(b"license\n")
        (package/'__init__.py').write_bytes(b"# offline fixture\r\n")
        self.prefix='saturncad_skill-1.5.0b1.dist-info/'
        self.entries={
            "saturncad/__init__.py":b"# offline fixture\n",
            self.prefix+'METADATA':b'Metadata-Version: 2.4\nName: saturncad-skill\nVersion: 1.5.0b1\n'
                b'Requires-Python: >=3.10\nProvides-Extra: autocad\nRequires-Dist: ezdxf<2,>=1.4\n'
                b'Requires-Dist: pywin32>=306; platform_system == "Windows" and extra == "autocad"\n',
            self.prefix+'licenses/LICENSE':b"license\n",
            self.prefix+'WHEEL':b"Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
            self.prefix+'entry_points.txt':b"[console_scripts]\nsaturncad = saturncad.cli:main\n",
            self.prefix+'top_level.txt':b"saturncad\n"}

    def archive(self, edits=None, damage=False):
        entries=dict(self.entries)
        entries.update(edits or {})
        data=BytesIO()
        with ZipFile(data,'w') as wheel:
            rows=[]
            for key,v in entries.items():
                if v is None:
                    continue
                wheel.writestr(key,v)
                digest=hashlib.sha256(v).digest()
                rows.append(f"{key},sha256={base64.urlsafe_b64encode(digest).rstrip(b'=').decode()},{len(v)}\n")
            name=self.prefix+"RECORD"
            wheel.writestr(name,''.join(rows[int(damage):])+name+',,\n')
        data.seek(0)
        return data

    def test_fresh_build_and_source_eol(self):
        self.assertEqual(verify(self.archive(),self.root),1)

    def test_rebuilt_metadata_cannot_mask_missing_requirements(self):
        k=self.prefix+"METADATA"
        m=self.entries[k]
        for change in [m.replace(b'Requires-Dist:',b'Omitted:'),
                       m.replace(b'Windows',b'Linux'),m.replace(b'3.10',b'3.7'),
                       m.replace(b'saturncad-skill',b'other-name'),m+b'Version: 2.0.0\n']:
            with self.subTest(change=change[-50:]),self.assertRaises(ValueError):
                verify(self.archive({k:change}),self.root)

    def test_package_scope_license_and_launch_target(self):
        for k,v in [(self.prefix+'licenses/LICENSE',None),(self.prefix+'licenses/LICENSE',b'other'),
                    ('extra.txt',b'unreviewed'), (self.prefix+'extra.txt',b'test'),
                    (self.prefix+'entry_points.txt',b'[console_scripts]\nsaturncad = different:run\n'),
                    (self.prefix+'top_level.txt',b'other\n'),(self.prefix+'WHEEL',None),
                    ('saturncad/__init__.py',b'other')]:
            with self.subTest(member=k), self.assertRaises(ValueError):
                verify(self.archive({k:v}),self.root)

    def test_record_omits_one_file(self):
        with self.assertRaises(ValueError):
            verify(self.archive(damage=True),self.root)

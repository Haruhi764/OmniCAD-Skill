"""Ambiguous parameters must fail before planning or drawing."""
from pathlib import Path
import json
from tempfile import TemporaryDirectory
import unittest

from saturncad import manifest, cli
from test_v13 import job, rectangle


class Ambiguity(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path=Path(temp.name)/"参数.json"

    def test_duplicate_units_including_escaped_key(self):
        inp = json.dumps(job([rectangle("part",10,5,30,50)]))
        self.path.write_text('{"un\\u0069ts":"ft",'+inp[1:],encoding="utf-8-sig")
        with self.assertRaisesRegex(ValueError,"Duplicate"):
            manifest.load(self.path)

    def test_contracts_never_let_the_last_value_win(self):
        for params in ['{"witnesses":[1],"witnesses":[]}',
                       '{"expected_scales":{"D2":100,"D2":10}}',
                       '{"changes":[{"x":12,"x":13}]}']:
            with self.subTest(params=params):
                self.path.write_text(params,encoding="utf-8")
                with self.assertRaisesRegex(ValueError,"Duplicate"):
                    cli.json_input(self.path)

    def test_invalid_and_lost_quantities(self):
        for val in ["-1e-800", "1e999", "NaN","-Infinity","Infinity"]:
            self.path.write_text('{"x":'+val+'}',encoding="utf-8")
            with self.subTest(val=val),self.assertRaisesRegex(ValueError,"representable"):
                cli.json_input(self.path)
        self.path.write_text('[0,0.0e-800,1e-25,0.25,-2.5E1]',encoding="utf-8-sig")
        self.assertEqual(cli.json_input(self.path),[0,0.,1e-25,.25,-25.])

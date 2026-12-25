"""A released wheel or a source checkout must not reuse stale geometry evidence."""
import ast
from pathlib import Path
import unittest
from unittest.mock import patch

from saturncad import records, supervisor


ROOT = Path(records.__file__).parent


def transitive(names):
    # Independent static check, including lazy and optional relative imports.
    # Only the two revision operations are separate from build/native execution.
    seen = set()
    todo = set(names)
    while todo:
        key = todo.pop()
        if key in seen:
            continue
        path = ROOT / (key + '.py')
        if not path.is_file():
            continue
        seen.add(key)
        module = ast.parse(path.read_text(encoding='utf8'))
        if key == "records":
            module.body = [node for node in module.body if not (
                isinstance(node, ast.FunctionDef) and node.name in ('revise','restore'))]
        for n in ast.walk(module):
            if isinstance(n, ast.ImportFrom) and n.level:
                todo.update([n.module] if n.module else (a.name for a in n.names))
    return {s+'.py' for s in seen} | {'omni_gb_standards.json'}


class Inputs(unittest.TestCase):
    seeds = ('dxf','records','draft_layout','draft_audit','reflow')

    def test_build_and_native_inputs_cover_transitive_modules_and_rules(self):
        built = records.drawing_checkpoint({}, Path('unused.dxf'))['builder']
        with self.subTest(pipeline='DXF'):
            self.assertEqual(transitive(self.seeds)-built.keys(),set())
        with patch.object(supervisor,'digest',wraps=records.digest) as probe:
            supervisor.backend_fingerprint()
        native = {p.args[0].name for p in probe.call_args_list}
        self.assertEqual(transitive(self.seeds+('native_worker','oqa','pdfquality'))-native,set())

    def test_changed_rule_database_invalidates_native_evidence(self):
        old = supervisor.backend_fingerprint()
        with patch.object(supervisor,'digest',
                          lambda p: 'a'*64 if p.suffix == '.json' else records.digest(p)):
            self.assertNotEqual(old, supervisor.backend_fingerprint())

    def test_native_evidence_bound_to_host_library_versions(self):
        old = supervisor.backend_fingerprint()
        with patch("importlib.metadata.version", return_value="0.0.0+changed"):
            self.assertNotEqual(old, supervisor.backend_fingerprint())

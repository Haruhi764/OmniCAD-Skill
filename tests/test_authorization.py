"""Adversarial acceptance tests. Keys here are disposable and never enrolled."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
from unittest import TestCase, mock

from saturncad import authorization as auth, records


class ReleaseAuthorityTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.directory.cleanup)
        cls.root = Path(cls.directory.name)
        tool = shutil.which("ssh-keygen")
        if not tool:
            raise RuntimeError("OpenSSH ssh-keygen is required for the authority regression suite")
        cls.tool = Path(tool).resolve()
        for name in ("reviewer-test-only", "attacker-test-only"):
            subprocess.run([tool, "-q", "-t", "ed25519", "-N", "", "-f", str(cls.root/name)],
                           capture_output=True, check=True, timeout=15)
        cls.trust = cls.root/"allowed_signers"
        pub = (cls.root/"reviewer-test-only.pub").read_text(encoding="ascii").split()
        cls.trust.write_text(f'engineer namespaces="{auth.NAMESPACE}" {" ".join(pub[:2])}\n', encoding="ascii")

    def setUp(self):
        case = tempfile.TemporaryDirectory(dir=self.root)
        self.addCleanup(case.cleanup)
        self.case = Path(case.name)
        self.stage = self.case/"stage"
        self.stage.mkdir()
        self.state = self.case/"authority"
        job = {"drawing_id": "X-102", "requirements": [{"id": "R1", "scope": "required", "visual": True}]}
        policy = {"model_units": 4}
        for ext in auth.ARTIFACTS:
            (self.stage/f"drawing.{ext}").write_bytes(f"fixture {ext}".encode())
        self.write(self.stage/"job.json", job)
        self.write(self.stage/"contract.json", policy)
        names = {"dwg_reopen", "dwg_edit_samples", "dwg_pdf_consistency",
                 "pdf_structure", "pdf_paper_and_crop", "pdf_render", "dxf_integrity",
                 "expected_units", "critical_expectations", "manifest_geometry"}
        rows = [{"check": name, "state": "passed"} for name in sorted(names)]
        rows.extend({"check": name, "state": "unverified"} for name in
                    ("engineering_completeness", "visual_labels", "layout_and_scale"))
        self.qa = {"rows": rows + [{"check": "requirement:R1", "state": "unverified"}],
                   "target": "dwg-pdf", "domain": "civil", "hard_pending": ["requirement:R1"],
                   "hard_failures": [], "sha256": auth.fingerprint(self.stage, auth.ARTIFACTS),
                   "intent_sha256": records.specification_digest({"job": job, "contract": policy,
                                                                 "target": "dwg-pdf", "domain": "civil"})}
        self.write(self.stage/"technical.json", self.qa)
        self.challenge = auth.register(self.state, self.stage, "Roadway-1", "rev-A", "dwg-pdf", ttl=600)

    @staticmethod
    def write(path, value):
        path.write_text(json.dumps(value), encoding="utf8")

    def approval(self, challenge=None, *, principal="engineer"):
        challenge = challenge or self.challenge
        return {"schema": auth.NAMESPACE, "challenge": deepcopy(challenge),
                "principal": principal, "decision": "approve", "issued_at": auth.timestamp(),
                "checks": {key: {"state": "passed", "note": "Test fixture only"}
                           for key in challenge["required_checks"]}}

    def signed(self, value, key="reviewer-test-only", name="receipt"):
        receipt = self.case/name
        self.write(receipt, value)
        subprocess.run([str(self.tool), "-Y", "sign", "-f", str(self.root/key),
                        "-n", auth.NAMESPACE, str(receipt)], capture_output=True, check=True, timeout=15)
        return receipt, self.case/(name+".sig")

    def consume(self, pair, state=None):
        return auth.authorize(state or self.state, *pair, self.trust, self.tool)

    def test_valid_approval_and_atomic_replay(self):
        pair = self.signed(self.approval())
        def verify():
            try:
                return self.consume(pair)["authorized"]
            except ValueError as exc:
                self.assertIn("consumed", str(exc))
                return False
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(lambda _: verify(), range(2))), [False, True])

    def test_forged_reviewer_or_ordinary_json_cannot_authorize(self):
        with self.assertRaisesRegex(ValueError, "signature"):
            self.consume(self.signed(self.approval(), "attacker-test-only"))
        with self.assertRaisesRegex(ValueError, "signature"):
            self.consume(self.signed(self.approval(principal="someone-else"), name="other"))
        receipt = self.case/"unsigned"
        self.write(receipt, self.approval())
        with self.assertRaisesRegex(ValueError, "missing"):
            self.consume((receipt, self.case/"absent.sig"))

    def test_altered_signed_decisions_are_rejected(self):
        value = self.approval()
        receipt, sig = self.signed(value)
        value["checks"]["requirement:R1"]["note"] = "Replaced after signing"
        self.write(receipt, value)
        with self.assertRaisesRegex(ValueError, "signature"):
            self.consume((receipt, sig))

    def test_changed_artifact_or_requirements_invalidates_approval(self):
        pair = self.signed(self.approval())
        for name in ("drawing.dwg", "drawing.pdf", "drawing.dxf", "job.json", "contract.json", "technical.json"):
            with self.subTest(name=name):
                path = self.stage/name
                original = path.read_bytes()
                path.write_bytes(b"changed")
                try:
                    with self.assertRaisesRegex(ValueError, "changed after review"):
                        self.consume(pair)
                finally:
                    path.write_bytes(original)
        self.assertTrue(self.consume(pair)["authorized"])

    def test_challenge_scope_and_time(self):
        pair = self.signed(self.approval())
        other = self.case/"another-authority"
        challenge = auth.register(other, self.stage, "Other project", "rev-B", "dwg-pdf")
        with self.assertRaisesRegex(ValueError, "substituted"):
            self.consume(pair, state=other)
        swapped = self.approval(challenge)
        swapped["challenge"]["revision"] = "rev-A"
        with self.assertRaisesRegex(ValueError, "substituted"):
            self.consume(self.signed(swapped, name="swap"), state=other)
        with mock.patch.object(auth, "timestamp", return_value=self.challenge["expires_at"]):
            with self.assertRaisesRegex(ValueError, "Expired"):
                self.consume(pair)

    def test_caller_cannot_install_a_signing_key_via_receipt(self):
        value = self.approval()
        value["private_key"] = str(self.root/"reviewer-test-only")
        with self.assertRaisesRegex(ValueError, "schema"):
            self.consume(self.signed(value))
        receipt, sig = self.signed(self.approval(), name="files")
        with mock.patch.object(auth.subprocess, "run", wraps=subprocess.run) as verify:
            self.assertTrue(self.consume((receipt,sig))["authorized"])
            self.assertNotIn(str(self.root/"reviewer-test-only"), verify.call_args.args[0])

    def test_failed_technical_checks_do_not_offer_a_challenge(self):
        self.qa["hard_failures"] = ["expected_units"]
        self.write(self.stage/"technical.json", self.qa)
        with self.assertRaisesRegex(ValueError, "Technical failures"):
            auth.register(self.state, self.stage, "Roadway-1", "rev-B", "dwg-pdf")


    def test_drawing_cli_never_treats_plain_json_as_authorized(self):
        from saturncad import cli, dxf
        from test_v13 import job, spec

        work = job([spec("line", "edge", start=[0, 0], end=[10, 0])])
        work["requirements"].append({"id": "review", "statement": "Inspect the sheet", "scope": "required",
                                     "source": "test review", "entities": ["edge"], "visual": True})
        manifest, seed, review = (self.case/name for name in ("manifest.json", "sheet.dxf", "review.json"))
        self.write(manifest, work)
        dxf.save_new(dxf.build(work), seed)
        self.write(review, {"review": {"reviewer": {"name": "Simulated", "role": "human", "independent": True},
                                      "sha256": {"dxf": records.digest(seed)}, "note": "Approve",
                                      "intent_sha256": records.specification_digest(work["requirements"][-1])}})
        arguments = cli.parser().parse_args(["audit", str(manifest), str(seed), "--review", str(review)])
        report, status = cli.run(arguments)
        self.assertEqual(status, 2)
        self.assertEqual(report["trace"]["authorization"], {"state": "pending", "legacy_review_ignored": True})
        self.assertFalse(report["trace"]["release_ready_by_manifest"])
        # The drawing command exposes no trust-anchor, signer, or publish override.
        default = cli.parser().parse_args(["publish", str(manifest), str(seed), str(self.case/"candidate")])
        self.assertFalse(hasattr(default, "review"))
        self.assertFalse(hasattr(default, "private_key"))

    def test_review_rows_cannot_be_omitted_or_preapproved(self):
        for transformation in ("omitted", "preapproved", "duplicate"):
            with self.subTest(transformation=transformation):
                data = deepcopy(self.qa)
                rows = data["rows"]
                target = next(row for row in rows if row["check"] == "visual_labels")
                if transformation == "omitted":
                    rows.remove(target)
                elif transformation == "preapproved":
                    target["state"] = "passed"
                else:
                    rows.append(target.copy())
                self.write(self.stage/"technical.json", data)
                with self.assertRaisesRegex(ValueError, "Independent review rows"):
                    auth.register(self.state, self.stage, "Roadway-1", "rev-B", "dwg-pdf")

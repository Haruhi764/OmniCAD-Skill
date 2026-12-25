"""Operator-side approval verifier. Keep its runtime, ledger and output off the drawing host."""
import argparse
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import secrets
import sqlite3
import subprocess

from . import records

NAMESPACE = "omnicad-engineering-release-v1"
LIMIT = 262144
ARTIFACTS = {"dxf", "dwg", "pdf"}
FORMATS = {"dxf": {"dxf"}, "dwg-pdf": ARTIFACTS}
REVIEW_STATES = {"passed", "failed"}


def timestamp():
    return int(datetime.now(timezone.utc).timestamp())


def unique_json(raw):
    def unique_pairs(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate key in approval JSON")
            result[key] = value
        return result

    def invalid_constant(value):
        raise ValueError(f"Non-finite JSON value: {value}")

    return json.loads(raw, object_pairs_hook=unique_pairs, parse_constant=invalid_constant)


def bounded(path):
    with path.open("rb") as stream:
        raw = stream.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError("Approval document exceeds size limit")
    return raw


def protected_json(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Expected regular staged file {path.name}")
    return bounded(path)


def fingerprint(root, roles):
    result = {}
    for role in sorted(roles):
        path = root/f"drawing.{role}"
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"Expected staged drawing.{role}")
        result[role] = records.digest(path)
    return result


def register(state, staged, project, revision, target, ttl=86400):
    """Run only in the operator deployment, after staging trusted QA evidence."""
    if not project.strip() or not revision.strip() or not 60 <= ttl <= 86400:
        raise ValueError("An explicit project, revision and TTL of 60–86400 seconds are required")
    if target not in FORMATS:
        raise ValueError("Unknown delivery target")
    hashes = fingerprint(staged, FORMATS[target])
    for role in ARTIFACTS - FORMATS[target]:
        if (staged/f"drawing.{role}").exists():
            raise ValueError(f"Unexpected drawing.{role} in staged target")
    manifest, contract, qa = (protected_json(staged/name) for name in ("job.json", "contract.json", "technical.json"))
    meta = unique_json(qa)
    rows = meta["rows"]
    by_check = {row["check"]: row["state"] for row in rows}
    if len(by_check) != len(rows) or any(by_check.get(check) != "unverified" for check in
            ("engineering_completeness", "visual_labels", "layout_and_scale")):
        raise ValueError("Independent review rows are missing, duplicated or already claimed")
    if (meta["sha256"] != hashes or meta["target"] != target or meta["hard_failures"]
            or any(row["state"] == "failed" for row in rows)):
        raise ValueError("Technical failures or mismatched technical evidence")
    expected = {"job": unique_json(manifest), "contract": unique_json(contract),
                "domain": meta["domain"], "target": target}
    if meta["intent_sha256"] != records.specification_digest(expected):
        raise ValueError("Technical report intent differs from staged requirements")
    if any(req["scope"] == "undecided" for req in expected["job"]["requirements"]):
        raise ValueError("The drawing has unresolved engineering scope")
    if set(expected["job"].get("required_formats", ["dxf"])) - FORMATS[target]:
        raise ValueError("Target omits a required drawing format")
    passed = {row["check"] for row in rows if row["state"] == "passed"}
    if {"dxf_integrity", "expected_units", "critical_expectations", "manifest_geometry"} - passed:
        raise ValueError("Required geometry and contract evidence unavailable")
    if target == "dwg-pdf":
        native = {"dwg_reopen", "dwg_edit_samples", "dwg_pdf_consistency",
                  "pdf_structure", "pdf_paper_and_crop", "pdf_render"}
        if native - passed:
            raise ValueError("Required AutoCAD and PDF evidence unavailable")
    unresolved = {row["check"] for row in rows if row["state"] != "passed"}
    manual = {"dimension_display", "pdf_visual_layout", "drafting:C",
              "engineering_completeness", "visual_labels", "layout_and_scale"}
    if any(name not in manual and not name.startswith("requirement:") for name in unresolved):
        raise ValueError("Unresolved technical evidence cannot be approved away")
    required = {"requirement:"+req["id"] for req in expected["job"]["requirements"]
                if req["scope"] == "required" and (req.get("visual") or not req.get("entities"))}
    if (set(meta["hard_pending"]) | required) - unresolved:
        raise ValueError("Unresolved required evidence missing from the report rows")
    now = timestamp()
    nonce = secrets.token_hex(32)
    challenge = {
        "schema": NAMESPACE, "project": project, "revision": revision, "target": target,
        "nonce": nonce, "created_at": now, "expires_at": now + ttl,
        "sha256": hashes, "job_sha256": sha256(manifest).hexdigest(),
        "contract_sha256": sha256(contract).hexdigest(), "technical_sha256": sha256(qa).hexdigest(),
        "required_checks": sorted(unresolved | {"professional_delivery"}),
    }
    state.mkdir(exist_ok=True)
    with closing(sqlite3.connect(state/"ledger.sqlite3")) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS approvals (nonce TEXT PRIMARY KEY, stage TEXT NOT NULL, "
                   "challenge TEXT NOT NULL, consumed_at INTEGER, principal TEXT, receipt_sha256 TEXT)")
        db.execute("INSERT INTO approvals (nonce,stage,challenge) VALUES (?,?,?)",
                   (nonce, str(staged.resolve()), json.dumps(challenge)))
    return challenge


def verify_signature(ssh_keygen, trust, principal, signature, message, revoked=None):
    if not ssh_keygen.is_absolute() or not trust.is_absolute():
        raise ValueError("Operator must configure absolute verifier and trust policy paths")
    if not trust.is_file() or not signature.is_file():
        raise ValueError("Review signature or authority policy is missing")
    command = [str(ssh_keygen), "-Y", "verify", "-f", str(trust), "-I", principal,
               "-n", NAMESPACE, "-s", str(signature.resolve())]
    if revoked:
        if not revoked.is_absolute() or not revoked.is_file():
            raise ValueError("Configured reviewer revocation list unavailable")
        command += ["-r", str(revoked)]
    result = subprocess.run(command, input=message, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            timeout=10, check=False)
    if result.returncode != 0:
        raise ValueError("Receipt signature did not verify against operator policy")


def authorize(state, receipt_path, signature, trust, ssh_keygen, revoked=None):
    """Consume a valid approval once. Operate on protected staged artifacts."""
    raw = bounded(receipt_path)
    receipt = unique_json(raw)
    fields = {"schema", "challenge", "principal", "decision", "issued_at", "checks"}
    if not isinstance(receipt, dict) or receipt.keys() != fields or receipt["schema"] != NAMESPACE:
        raise ValueError("Invalid approval receipt schema")
    principal = receipt["principal"]
    challenge = receipt["challenge"]
    if (not isinstance(principal, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.@-]{0,127}", principal)
            or not isinstance(challenge, dict) or not re.fullmatch(r"[a-f0-9]{64}", str(challenge.get("nonce")))):
        raise ValueError("Invalid reviewer principal or challenge")
    if not (state/"ledger.sqlite3").is_file():
        raise ValueError("Operator approval ledger is missing")
    nonce = challenge["nonce"]
    with closing(sqlite3.connect(state/"ledger.sqlite3")) as db, db:
        row = db.execute("SELECT stage,challenge,consumed_at FROM approvals WHERE nonce=?", (nonce,)).fetchone()
    if row is None or row[2] is not None or challenge != json.loads(row[1]):
        raise ValueError("Unknown, substituted or already consumed approval challenge")
    now = timestamp()
    issued = receipt["issued_at"]
    if (type(issued) is not int or not challenge["created_at"] <= issued <= now
            or not now < challenge["expires_at"]):
        raise ValueError("Expired, premature or future-dated approval")
    checks = receipt["checks"]
    if (receipt["decision"] != "approve" or not isinstance(checks, dict)
            or set(checks) != set(challenge["required_checks"])
            or any(not isinstance(v, dict) or v.get("state") != "passed" or
                   not isinstance(v.get("note"), str) or not v["note"].strip() for v in checks.values())):
        raise ValueError("Approval does not explicitly pass the required review checks")
    verify_signature(ssh_keygen, trust, principal, signature, raw, revoked)
    stage = Path(row[0])
    if (fingerprint(stage, FORMATS[challenge["target"]]) != challenge["sha256"]
            or any(sha256(protected_json(stage/name)).hexdigest() != challenge[key] for name, key in
                   (("job.json", "job_sha256"), ("contract.json", "contract_sha256"),
                    ("technical.json", "technical_sha256")))):
        raise ValueError("Staged artifacts or evidence changed after review")
    commit_time = timestamp()
    if commit_time >= challenge["expires_at"]:
        raise ValueError("Approval expired while verifying the staged artifacts")
    receipt_hash = sha256(raw).hexdigest()
    with closing(sqlite3.connect(state/"ledger.sqlite3")) as db, db:
        updated = db.execute("UPDATE approvals SET consumed_at=?, principal=?, receipt_sha256=? "
                             "WHERE nonce=? AND consumed_at IS NULL",
                             (commit_time, principal, receipt_hash, nonce)).rowcount
        if not updated:
            raise ValueError("Approval was already consumed")
    return {"authorized": True, "principal": principal, "challenge": challenge,
            "receipt_sha256": receipt_hash, "consumed_at": commit_time}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="operation", required=True)
    issue = sub.add_parser("issue")
    for name in ("state", "staged", "output"):
        issue.add_argument(name, type=Path)
    for name in ("project", "revision", "target"):
        issue.add_argument(name)
    issue.add_argument("--ttl", type=int, default=86400)
    consume = sub.add_parser("consume")
    for name in ("state", "receipt", "signature", "trust", "ssh_keygen"):
        consume.add_argument(name, type=Path)
    consume.add_argument("--revoked", type=Path)
    args = parser.parse_args()
    if args.operation == "issue":
        if args.output.exists():
            parser.error("Use a new challenge path")
        records.write_json(args.output, register(args.state, args.staged, args.project,
                                                 args.revision, args.target, args.ttl))
    else:
        print(json.dumps(authorize(args.state, args.receipt, args.signature, args.trust,
                                   args.ssh_keygen, args.revoked)))


if __name__ == "__main__":
    main()

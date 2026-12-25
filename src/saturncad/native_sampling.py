"""Read-only native sample discovery for trusted, generated SaturnCAD drawings.

Only use a plan built from the current job's preflighted DXF. Discovery is
provisional: call verify_readback after export and before recording success.
This module never creates a selection set or invokes a CAD write.
"""
from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
from io import StringIO
from pathlib import Path
import re

import ezdxf
from ezdxf.lldxf.const import DXF2018
from ezdxf.lldxf.tagger import ascii_tags_loader
from ezdxf.lldxf.tags import group_tags

from . import backend, dxf, oqa, records


class SamplingError(ValueError):
    """Stop the job. Do not retry a write or publish partial evidence."""


class _LookupUnavailable(AttributeError):
    """Only this condition can select the original read-only scanner."""


@dataclass(frozen=True, slots=True)
class Member:
    handle: str
    kind: str
    entity_id: str


@dataclass(frozen=True, slots=True)
class SamplingPlan:
    seed: Path
    seed_sha256: str
    model_handle: str
    members: tuple[Member, ...]

    @property
    def model_count(self):
        return len(self.members)

    @property
    def counts(self):
        """All observed types, including the generated non-editable DXF SOLID."""
        return dict(Counter(member.kind for member in self.members))

    @property
    def targets(self):
        """COM class -> (zero-based model index, handle), in first-seen order."""
        targets = {}
        for index, member in enumerate(self.members):
            if member.kind in backend.EDITABLE_KINDS:
                targets.setdefault(member.kind, (index, member.handle))
        return targets


@dataclass(frozen=True, slots=True)
class SampleInputs:
    selection_sets: object
    candidates: dict
    method: str
    fallback_reason: str | None = None


def prefer_handles(plan):
    """Estimate logical COM reads, excluding local file I/O and retries.

    With the standard caller guard the existing scan needs 5 fixed reads
    plus Item/ObjectName per visited object. The checked handle path needs
    26 fixed reads plus 11 per target. See the metered regression tests.
    """
    targets = plan.targets
    visited = plan.model_count
    if targets.keys() == backend.EDITABLE_KINDS:
        visited = 1 + max(index for index, _ in targets.values())
    return 26 + 11 * len(targets) < 5 + 2 * visited


def _handle(value):
    if not isinstance(value, str) or not re.fullmatch(r"[1-9A-F][0-9A-F]{0,15}", value):
        raise SamplingError("Missing or invalid native handle")
    return value


def _check_serialized(text, owner, expected):
    """ezdxf can assign a missing handle or repair an owner during loading."""
    inside = False
    sections = 0
    found = []
    seen = set()
    for tags in group_tags(ascii_tags_loader(StringIO(text))):
        kind = tags[0].value
        if kind == "SECTION":
            inside = tags.get_first_value(2, "") == "ENTITIES"
            sections += int(inside)
        elif kind == "ENDSEC":
            inside = False
        elif inside:
            # Only the entity header declares ownership. HATCH boundaries,
            # reactors and other references may carry additional group 330s.
            handles, owners = [], []
            in_group = False
            for code, value in tags:
                if code == 100:
                    break
                if code == 102:
                    in_group = value.startswith("{")
                elif not in_group and code == 330:
                    owners.append(value)
                elif not in_group and code == 5:
                    handles.append(value)
            if len(handles) != 1 or _handle(handles[0]) in seen:
                raise SamplingError("Missing or duplicate serialized entity handle")
            seen.add(handles[0])
            flags = [int(value) for code, value in tags if code == 67]
            if flags == [1] and owner not in owners:
                continue  # paper space
            if owners != [owner] or flags not in ([], [0]):
                raise SamplingError("Ambiguous serialized model entity handle or owner")
            subtype = None
            if kind == "DIMENSION":
                values = [int(value) for code, value in tags if code == 70]
                if len(values) != 1:
                    raise SamplingError("Missing or duplicate DIMENSION type")
                # Preserve the subtype, allowing the block and text-placement
                # flags. Masking the low nibble alone also accepts corrupt data.
                subtype = values[0] & ~(32 | 128)
                if subtype not in oqa._DIM_CLASS:
                    raise SamplingError("Unsupported DIMENSION type or flags")
            found.append((handles[0], kind, subtype))
    if sections != 1 or inside or found != expected:
        raise SamplingError("Serialized DXF model membership differs from the parsed model")


def _check_mappings():
    if (set(oqa._CLASS.values()) | set(oqa._DIM_CLASS.values())) != backend.EDITABLE_KINDS:
        raise SamplingError("Native editing and DXF class mappings disagree")


def _kind(entity):
    name = entity.dxftype()
    if name == "SOLID":
        return name  # generated triangle, counted but never edited
    kind = (oqa._DIM_CLASS.get(entity.dimtype) if name == "DIMENSION"
            else oqa._CLASS.get(name))
    if kind not in backend.EDITABLE_KINDS:
        raise SamplingError(f"No unambiguous native mapping for {name}")
    return kind


def _inventory(path, expected_sha256=None):
    """Read and hash one byte snapshot. Never recover, audit-fix or save it."""
    path = Path(path).resolve(strict=True)
    if path.suffix.casefold() != ".dxf":
        raise SamplingError("Expected a generated DXF file")
    data = path.read_bytes()
    fingerprint = sha256(data).hexdigest()
    if expected_sha256 is not None and fingerprint != expected_sha256:
        raise SamplingError("Seed fingerprint changed")
    _check_mappings()
    try:
        # AutoCAD Windows emits CRLF, while our writer uses LF.
        text = data.decode("utf-8-sig").replace("\r\n", "\n")
        drawing = ezdxf.read(StringIO(text))
        if drawing.dxfversion != DXF2018 or dxf.drawing_app(drawing) not in drawing.appids:
            raise SamplingError("Expected a SaturnCAD R2018 drawing")
        model = drawing.modelspace()
        owner = _handle(model.block_record_handle)
        indexed = dxf.indexed(model)
        if len(indexed) != len(model):
            raise SamplingError("Untagged model entity")
        members, serialized = [], []
        for entity_id, entity in indexed.items():
            handle = _handle(entity.dxf.handle)
            if not isinstance(entity_id, str) or not entity_id.strip():
                raise SamplingError("Empty model entity ID")
            if (entity.dxf.owner != owner or entity.dxf.paperspace or handle == owner
                    or drawing.entitydb.get(handle) is not entity):
                raise SamplingError("Invalid model owner or duplicate entity handle")
            members.append(Member(handle, _kind(entity), entity_id))
            name = entity.dxftype()
            serialized.append((handle, name, entity.dimtype if name == "DIMENSION" else None))
        _check_serialized(text, owner, serialized)
    except SamplingError:
        raise
    except Exception as exc:
        raise SamplingError("Cannot establish a complete DXF model inventory") from exc
    plan = SamplingPlan(path, fingerprint, owner, tuple(members))
    if not plan.targets:
        raise SamplingError("No editable samples in this model")
    return plan, model


def build_plan(seed, *, expected_sha256):
    """Require the trusted input fingerprint supplied by the publishing job."""
    if not isinstance(expected_sha256, str) or not re.fullmatch("[0-9a-fA-F]{64}", expected_sha256):
        raise SamplingError("A trusted SHA-256 fingerprint is required")
    return _inventory(seed, expected_sha256.lower())[0]


def _check_seed(plan):
    _check_mappings()
    if records.digest(plan.seed) != plan.seed_sha256:
        raise SamplingError("Seed changed after sampling plan creation")


def _object_id(value):
    # ObjectID and OwnerID are live, pointer-sized integers. DXF handles
    # are a different namespace. Never truncate the former to 32 bits.
    if type(value) is not int or value <= 0:
        raise SamplingError("Invalid native object ID")
    return value


class _Session:
    """Pin one reopened DWG and its model record across read-only rebinds."""
    def __init__(self, document, plan, expected_dwg, check):
        self.path = Path(expected_dwg)
        if not self.path.is_absolute() or self.path.suffix.casefold() != ".dwg":
            raise SamplingError("Expected the absolute path of the owned DWG")
        self.identity = backend._read(lambda: backend._document_id(document))
        if self.identity is None or self.identity[1] is None:
            raise SamplingError("Cannot prove native document identity")
        self.check = check
        self.plan = plan
        self.targets = plan.targets
        self.document = document
        self.owner = None

    def model(self, doc):
        backend._check_document(doc, self.path, self.identity)
        if self.check is not None and self.check(doc) is False:
            raise SamplingError("Caller denied ownership of the sample document")
        readonly = doc.ReadOnly
        if not isinstance(readonly, int) or readonly:
            raise SamplingError("DWG is read-only or its write status is unknown")
        model = doc.ModelSpace
        backend._check_document(model.Document, self.path, self.identity)
        owner = _object_id(model.ObjectID)
        if (self.owner is not None and self.owner != owner) or _handle(model.Handle) != self.plan.model_handle:
            raise SamplingError("Unexpected native model-space identity")
        count = model.Count
        if type(count) is not int or count != self.plan.model_count:
            raise SamplingError("Live model count differs from the seed")
        self.owner = owner
        self.document = doc
        return model

    def validate(self, model, candidates, *, indexed):
        if candidates.keys() != self.targets.keys():
            raise SamplingError("Incomplete or unexpected native sample classes")
        seen = set()
        for kind, (index, handle) in self.targets.items():
            position, entity = candidates[kind]
            if position != index:
                raise SamplingError("First native sample position changed")
            backend._check_document(entity.Document, self.path, self.identity)
            if _object_id(entity.OwnerID) != self.owner:
                raise SamplingError("Sample does not belong to the owned model space")
            if entity.ObjectName != kind or _handle(entity.Handle) != handle:
                raise SamplingError("Wrong native sample class or handle")
            live_id = _object_id(entity.ObjectID)
            if live_id == self.owner or live_id in seen:
                raise SamplingError("Ambiguous native sample object ID")
            seen.add(live_id)
            if indexed:
                # A handle alone cannot establish the position logged by
                # edit_samples. Check just the K expected positions.
                member = model.Item(index)
                if _object_id(member.ObjectID) != live_id or _handle(member.Handle) != handle:
                    raise SamplingError("Handle lookup disagrees with the native model index")

    def fast(self, doc):
        model = self.model(doc)
        candidates = {}
        try:
            lookup = doc.HandleToObject
            if not callable(lookup):
                raise AttributeError("HandleToObject is unavailable")
            for kind, (index, handle) in self.targets.items():
                entity = lookup(handle)
                if entity is None:
                    raise LookupError("Unresolved native handle")
                candidates[kind] = (index, entity)
        except (AttributeError, LookupError) as exc:
            if backend.classify(exc) != "worker_error":
                raise
            raise _LookupUnavailable("Native handle lookup unavailable") from exc
        selection_sets = doc.SelectionSets
        self.validate(model, candidates, indexed=True)
        self.model(doc)
        return SampleInputs(selection_sets, candidates, "handles")

    def scan(self, rebind):
        doc = backend._read(rebind) if rebind is not None else self.document
        backend._read(lambda: self.model(doc))
        sets, candidates = backend._edit_inputs(doc, rebind, check=self.model)
        # The scanner can rebind. Its final check records the actual document.
        backend._read(lambda: self.validate(None, candidates, indexed=False))
        backend._read(lambda: self.model(self.document))
        return SampleInputs(sets, candidates, "full_scan", "handle_lookup_unavailable")


def sample_inputs(document, plan, *, expected_dwg, rebind=None, check=None, allow_fallback=True):
    """Resolve provisional inputs before SelectionSets.Add, never during editing.

    Pass the verified document returned by the job's ownership guard, plus
    its expected absolute DWG path. Only an unavailable lookup may fall back
    to backend._edit_inputs. A contradiction or transport failure propagates.
    """
    _check_seed(plan)
    session = _Session(document, plan, expected_dwg, check)
    bind = rebind if rebind is not None else lambda: document
    try:
        result = backend._read(session.fast, document=document, rebind=bind)
    except _LookupUnavailable as exc:
        if not allow_fallback:
            raise SamplingError("Native handle lookup unavailable; full scan disabled") from exc
        result = session.scan(rebind)
    _check_seed(plan)
    return result


def verify_readback(plan, readback, edit_samples, *, model_count):
    """Independently inventory the exported DXF, including unsampled members."""
    _check_seed(plan)
    if Path(readback).samefile(plan.seed):
        raise SamplingError("Readback must be a separate export")
    if type(model_count) is not int or model_count != plan.model_count:
        raise SamplingError("Reopened DWG count disagrees with the seed")
    actual, model = _inventory(readback)
    if actual.model_count != model_count or actual.counts != plan.counts:
        raise SamplingError("Readback model type counts changed")
    if actual.model_handle != plan.model_handle or set(actual.members) != set(plan.members):
        raise SamplingError("Readback model membership changed")
    expected = {kind: handle for kind, (_, handle) in plan.targets.items()}
    first = {kind: handle for kind, (_, handle) in actual.targets.items()}
    if (first != expected or edit_samples != expected
            or not oqa._reported_edits(model, edit_samples)):
        raise SamplingError("Readback does not confirm every first edited sample")
    _check_seed(plan)
    if Path(readback).resolve(strict=True) != actual.seed or records.digest(readback) != actual.seed_sha256:
        raise SamplingError("Readback changed during model verification")
    return {"model_entities": actual.model_count, "counts": actual.counts,
            "readback_sha256": actual.seed_sha256, "seed_sha256": plan.seed_sha256}

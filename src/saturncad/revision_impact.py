"""Pre-edit context and independent readback for bounded modelspace moves."""
import json
import math

from . import semantics, topology_entities, units
from .dxf import indexed
from .omnigb import DIMENSIONS
from .spatial import BoxIndex


class RevisionBlocked(ValueError):
    """A conservative stop, with evidence even before an output directory exists."""

    def __init__(self, message, impact):
        super().__init__(message)
        self.impact = impact


def _references(doc, wire, targets):
    """References that actually occur in the file, independent of proximity."""
    found = set()

    def add(target, owner, relation):
        if target and target.upper() in targets:
            found.add((target.upper(), owner, relation))

    for obj in doc.entitydb.values():
        if not obj.is_alive:
            continue
        kind = obj.dxftype()
        if kind == "LEADER":
            add(obj.dxf.annotation_handle, obj.dxf.handle, "LEADER.annotation_handle")
        elif kind == "HATCH":
            for path in obj.paths:
                for source in path.source_boundary_objects:
                    add(source, obj.dxf.handle, "HATCH.source_boundary_objects")
    # ezdxf can retain a DIMASSOC object without a high-level entity class.
    for key, payload in wire["tag_payloads"].items():
        if key.startswith("OBJECTS:DIMASSOC:"):
            for code, value in json.loads(payload):
                if code in (331, 332):
                    add(value, key.rsplit(":", 1)[1], f"DIMASSOC.{code}")
    for h in targets:
        for other in doc.entitydb[h].get_reactors():
            ref = doc.entitydb.get(other)
            if ref is not None and ref.dxftype() in {"DIMASSOC", "DIMENSION", "LEADER",
                                                      "MULTILEADER", "MLEADER", "HATCH"}:
                add(h, other, ref.dxftype() + ".reactor")
    return [{"target": targets[h], "target_handle": h, "reference_handle": r, "field": field}
            for h, r, field in sorted(found)]


def _tips(entities):
    for key, obj in entities.items():
        if obj.dxftype() == "LEADER":
            branches = [obj.vertices]
        elif obj.dxftype() in ("MULTILEADER", "MLEADER"):
            branches = [line.vertices for leader in obj.context.leaders for line in leader.lines]
        else:
            continue
        if not branches or any(not v for v in branches):
            raise ValueError(f"{key}: missing leader branch vertices")
        for index, vertices in enumerate(branches):
            tip = vertices[0]
            yield key, obj.dxf.handle, index, complex(tip[0], tip[1]), tip[2]


def _distance(edge, p):
    if edge.center is None:
        direction = edge.b - edge.a
        if not direction:
            return abs(p - edge.a)
        fraction = min(1., max(0., ((p - edge.a) / direction).real))
        return abs(p - (edge.a + direction * fraction))
    if edge.contains_angle(p, 0.):
        return abs(abs(p - edge.center) - edge.radius)
    return min(abs(p - edge.a), abs(p - edge.b))


def _location(kind, path, index, edge, p, tol):
    if kind == "CIRCLE":
        return "rim"  # a circle's parameter seam is not a real endpoint
    if abs(p - edge.a) <= tol:
        return f"vertex:{index}"
    if abs(p - edge.b) <= tol:
        end = 0 if path.closed and index == len(path.edges)-1 else index+1
        return f"vertex:{end}"
    return f"edge:{index}"


def _contacts(entities, moved, tol):
    """Only test actual arrow tips, never knees, crossings or a bulge's chord."""
    tips = list(_tips(entities))
    if not tips:
        return {}
    index = BoxIndex((p.real, p.imag, p.real, p.imag) for _, _, _, p, _ in tips)
    contacts = {}
    for handle, name in moved.items():
        obj = entities[name]
        budget = topology_entities.Budget(len(obj) if obj.dxftype() == "LWPOLYLINE" else 1)
        for path in topology_entities.paths(obj, budget, tol):
            for n, edge in enumerate(path.edges):
                for i in index.query(edge.box(), tol):
                    leader, ref, branch, p, z = tips[i]
                    if math.hypot(_distance(edge, p), z - path.z) <= tol:
                        location = _location(obj.dxftype(), path, n, edge, p, tol)
                        contacts[ref, branch, handle, location] = dict(
                            target=name, target_handle=handle, leader=leader, leader_handle=ref,
                            branch=branch, point=[p.real, p.imag], location=location)
        if obj.dxftype() in {"CIRCLE", "ARC"}:
            x, y, z = obj.dxf.center
            for i in index.query((x, y, x, y), tol):
                leader, ref, branch, p, height = tips[i]
                if math.dist((x, y, z), (p.real, p.imag, height)) <= tol:
                    contacts[ref, branch, handle, "center"] = dict(
                        target=name, target_handle=handle, leader=leader, leader_handle=ref,
                        branch=branch, point=[p.real, p.imag], location="center")
    return contacts


def _landings(entities, labels, tol):
    """An unbound LEADER ending at a text anchor is only contextual evidence."""
    if not labels:
        return {}
    positions = []
    for handle, name in labels.items():
        e = entities[name]
        p = e.get_placement()[1] if e.dxftype() == "TEXT" else e.dxf.insert
        positions.append((handle, name, p))
    index = BoxIndex((p.x, p.y, p.x, p.y) for _, _, p in positions)
    found = {}
    for key, obj in entities.items():
        if obj.dxftype() != "LEADER" or obj.dxf.annotation_handle not in ("0", None):
            continue
        x, y, z = obj.vertices[-1]
        for i in index.query((x, y, x, y), tol):
            h, name, pos = positions[i]
            if math.dist(pos, (x, y, z)) <= tol:
                found[obj.dxf.handle, "landing", h] = dict(
                    target=name, target_handle=h, leader=key, leader_handle=obj.dxf.handle,
                    point=[x, y], landing=True)
    return found


def _survey(doc, job, moved, labels):
    tol = units.model_tolerance(job)
    entities = indexed(doc.modelspace())
    contacts = _landings(entities, labels, tol)
    if not moved:
        return None, {}, contacts
    # infer_features calls impact_for on this exact report, before any mutation.
    result = semantics.infer_features(doc, tolerance_mm=job.get("tolerance_mm", .01),
                                      changed_handles=moved)
    features = {}
    for f in result["features"]:
        if moved.keys().isdisjoint(f["members"]) and moved.keys().isdisjoint(f["support"]):
            continue
        # An ID can survive even when a member disappears.
        features[f["kind"], tuple(f["members"]), tuple(f["support"])] = f
    contacts.update(_contacts(entities, moved, tol))
    return result["impact"], features, contacts


def _lost(old, new):
    return [old[k] for k in sorted(old.keys() - new.keys())]


class Review:
    def __init__(self, doc, wire, job, edits):
        ids = {e.dxf.handle: k for k, e in indexed(doc.modelspace()).items()}
        targets = {h: ids[h] for h in edits}
        moving = {h for h, op in edits.items() if op["op"] == "move"}
        self.geometry = {h: ids[h] for h in sorted(moving) if doc.entitydb[h].dxftype() not in {"TEXT", "MTEXT"}}
        self.labels = {h: ids[h] for h in sorted(moving - self.geometry.keys())}
        self.delta = {h: tuple(edits[h]["delta"]) for h in self.geometry}
        refs = _references(doc, wire, targets)
        before, self.features, self.contacts = _survey(doc, job, self.geometry, self.labels)
        affected = set(targets.values())
        if before:
            affected.update(ids.get(h) for h in before["peer_handles"] + before["direct_dimensions"]
                            + before["peer_dimensions"])
        affected.update(item["leader"] for item in self.contacts.values())
        affected.update(ids.get(r["reference_handle"]) for r in refs)
        self.report = dict(before=before, after=None, references=refs, targets=targets,
                           association_verified=False, requires_review=True,
                           leader_contacts=list(self.contacts.values()), scope="modelspace_xy",
                           review_requirements=[r["id"] for r in job["requirements"]
                                                if affected.intersection(r.get("entities", ()))],
                           tolerance_mm=job.get("tolerance_mm", .01))
        # Preserve the existing all-dimensions boundary. Failure to infer a
        # witness never authorizes moving an object on a dimensioned drawing.
        if self.geometry and any(s["type"] in DIMENSIONS for s in job["entities"]):
            raise RevisionBlocked("Moving geometry in a dimensioned drawing requires explicit dimension remapping",
                                  self.report)
        if any(r["target_handle"] in moving for r in refs):
            raise RevisionBlocked("Move requires remapping explicit DXF references", self.report)

    def readback(self, doc, job):
        after, features, contacts = _survey(doc, job, self.geometry, self.labels)
        # The inferred layout may still exist after its pitch or gap changes.
        # Retain measurements for review; a hypothesis is not a design constraint.
        relative = []
        for key, old in self.features.items():
            if key in features and len({self.delta.get(h, (0, 0))
                                        for h in old["members"] + old["support"]}) > 1:
                relative.append(dict(id=old["id"], before=old["parameters"],
                                     after=features[key]["parameters"]))
        self.report.update(after=after, lost_features=_lost(self.features, features),
                           new_features=_lost(features, self.features),
                           relative_moves=relative,
                           lost_leader_contacts=_lost(self.contacts, contacts),
                           new_leader_contacts=_lost(contacts, self.contacts))
        if self.report["lost_leader_contacts"]:
            raise RevisionBlocked("Move displaced a possible leader target. Review and remap the annotation",
                                  self.report)
        if self.report["lost_features"]:
            raise RevisionBlocked("An inferred feature no longer matches. Review the changed membership",
                                  self.report)

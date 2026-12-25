"""Discipline profiles, public standards metadata, and dimension-chain evidence."""
from functools import lru_cache
from importlib.resources import files
import json
import math

from .manifest import InvalidJob, nonempty, number

# Paper data adapted from OmniSolidWorks-Skill OmniGB Core (MIT).
# Copyright (c) 2026 Haruhi764. See OMNIGB_LICENSE.txt for the full notice.
PAPER_MM = {"A0": (1189, 841), "A1": (841, 594), "A2": (594, 420),
            "A3": (420, 297), "A4": (297, 210)}

COMMON = ("GB/T 14689-2008", "GB/T 14690-1993", "GB/T 14691-1993",
          "GB/T 17450-1998", "GB/T 10609.1-2008")
BUILDING = "GB/T 50001-2017"
PIPEWORK = "GB/T 6567.1-2008"

# These are editable project presets in physical paper mm, not clause values.
# tuple: text, arrow, extension offset, extension beyond, text gap, lane pitch, decimals
PROFILES = {
    "mechanical": ((2.5, 1.8, .625, 1.25, .625, 7., 2), COMMON + (
        "GB/T 14692-2008", "GB/T 4458.4-2003", "GB/T 4458.5-2003", "GB/T 4457.4-2002")),
    "architecture": ((3., 2., .75, 1.5, .75, 9., 2), (BUILDING,)),
    "civil": ((3., 2., .75, 1.5, .75, 9., 3), COMMON),
    "food-process": ((3., 2., .75, 1.25, .75, 9., 2), COMMON + (PIPEWORK,)),
    "workshop-layout": ((3., 2., .75, 1.5, .75, 10., 2), (BUILDING,)),
}
STYLE_KEYS = ("dimtxt", "dimasz", "dimexo", "dimexe", "dimgap", "lane_pitch", "dimdec")
LINEAR = {"linear_dimension", "aligned_dimension"}
DIMENSIONS = LINEAR | {"angular_dimension", "radius_dimension", "diameter_dimension"}


@lru_cache(maxsize=1)
def _catalog():
    data = json.loads(files(__package__).joinpath("omni_gb_standards.json").read_text(encoding="utf-8"))
    if (data["schema"] != 1 or len({row["standard"] for row in data["rows"]}) != len(data["rows"])
            or any(not row["catalog"].startswith("https://openstd.samr.gov.cn/") for row in data["rows"])):
        raise ValueError("Invalid bundled OmniGB catalog")
    entries = {row["standard"]: {**row, "evidence": "catalog", "checked_on": data["checkedOn"]}
               for row in data["rows"]}
    entries.update({
        BUILDING: {"standard": BUILDING, "scope": "房屋建筑制图统一标准",
                   "catalog": "https://www.mohurd.gov.cn/gongkai/zc/wjk/art/2018/art_17339_234638.html",
                   "evidence": "official_announcement", "checked_on": "2026-12-02"},
        PIPEWORK: {"standard": PIPEWORK, "scope": "管路系统图形符号，仅在项目含管路符号时适用",
                   "catalog": "https://openstd.samr.gov.cn/bzgk/std/newGbInfo?hcno=DE4B897ED812B5E1586B9E0B80FE92C8",
                   "evidence": "catalog", "checked_on": "2026-12-02"},
    })
    return entries


def sources(profile):
    return [dict(_catalog()[key]) for key in PROFILES[profile][1]]


def style(job):
    drafting = job["drafting"]
    result = dict(zip(STYLE_KEYS, PROFILES[drafting["profile"]][0]))
    result.update(drafting.get("style", {}))
    return result


def declaration(job, entities):
    config = job["drafting"]
    keys = {"profile", "style", "dimension_layer", "paper", "chains", "layout", "flow",
            "required_dimensions", "critical_layers"}
    if not isinstance(config, dict) or config.keys() - keys or config.get("profile") not in PROFILES:
        raise InvalidJob("drafting requires a known profile and recognized configuration fields")
    overrides = config.get("style", {})
    if not isinstance(overrides, dict) or overrides.keys() - set(STYLE_KEYS):
        raise InvalidJob("Unknown dimension style field")
    for key, value in overrides.items():
        if key == "dimdec":
            if type(value) is not int or not 0 <= value <= 8:
                raise InvalidJob("dimdec must be a whole number from 0 to 8")
        else:
            number(value, key, 0)
    if "paper" in config and (config["paper"] not in PAPER_MM or "sheet" not in job):
        raise InvalidJob("drafting.paper requires an ISO A0–A4 sheet")
    if "dimension_layer" in config and config["dimension_layer"] not in job["layers"]:
        raise InvalidJob("Unknown dimension layer")
    critical_layers = config.get("critical_layers", [])
    if not isinstance(critical_layers, list) or set(critical_layers) - job["layers"].keys():
        raise InvalidJob("Unknown critical geometry layer")

    def ids(values, kinds, name):
        if (not isinstance(values, list) or len(values) != len(set(values))
                or any(key not in entities or entities[key]["type"] not in kinds for key in values)):
            raise InvalidJob(f"{name}: use distinct IDs of the declared entity type")

    ids(config.get("required_dimensions", []), DIMENSIONS, "required_dimensions")
    layout = config.get("layout", {})
    if not isinstance(layout, dict) or layout.keys() - {"dimensions", "max_lanes", "leaders"}:
        raise InvalidJob("Unknown layout field")
    if type(layout.get("max_lanes", 12)) is not int or not 1 <= layout.get("max_lanes", 12) <= 40:
        raise InvalidJob("max_lanes must be between 1 and 40")
    ids(layout.get("dimensions", []), LINEAR, "layout.dimensions")
    ids(layout.get("leaders", []), {"leader", "polyline"}, "layout.leaders")
    if any(entities[key].get("closed") for key in layout.get("leaders", [])):
        raise InvalidJob("A closed geometry outline cannot be routed as a leader")
    if any(any(len(p)>2 for p in entities[key]["points"]) for key in layout.get("leaders", [])):
        raise InvalidJob("Rerouting cannot discard native arc bulges on a polyline")
    chain_ids = set()
    for chain in config.get("chains", []):
        key = nonempty(chain["id"], "chain.id")
        if key in chain_ids or not 2 <= len(chain["dimensions"]) <= 512:
            raise InvalidJob("Each chain needs a unique ID and 2 to 512 segments")
        chain_ids.add(key)
        ids(chain["dimensions"] + ([chain["total"]] if "total" in chain else []), LINEAR, key)
    if config.get("flow") and config["profile"] != "food-process":
        raise InvalidJob("Explicit flow connections require the food-process profile")
    connectors = set()
    for link in config.get("flow", []):
        ids([link["from"], link["to"]], {"polyline"}, "flow nodes")
        ids([link["connector"]], {"line", "polyline", "leader"}, "flow connector")
        if link["connector"] in connectors or entities[link["connector"]].get("closed"):
            raise InvalidJob("Each flow link needs a distinct open connector")
        connectors.add(link["connector"])
        if "label" in link:
            ids([link["label"]], {"text"}, "flow label")


def chain_issues(spans, total, tolerance):
    """Test ordered measured spans in projected model coordinates.

    Reference totals close the chain without being counted as a driving segment.
    The tolerance is a job's digital verification tolerance in model units.
    """
    if any(abs(abs(end - start) - value) > tolerance for start, end, value in spans):
        return ["span_measurement"]
    if any(abs(end - next_start) > tolerance for (_, end, _), (next_start, _, _) in zip(spans, spans[1:])):
        return ["disconnected_witnesses"]
    origin, finish = spans[0][0], spans[-1][1]
    if abs(sum(value for _, _, value in spans) - abs(finish-origin)) > tolerance:
        return ["reversed_or_overlapping_span"]
    if total is not None:
        start, end, value = total
        if max(abs(start-origin), abs(end-finish), abs(value-abs(finish-origin))) > tolerance:
            return ["reference_total"]
    return []


def axis(spec):
    if spec["type"] == "aligned_dimension":
        a, b = spec["start"], spec["end"]
        return math.atan2(b[1]-a[1], b[0]-a[0])
    return math.radians(spec.get("angle", 0))

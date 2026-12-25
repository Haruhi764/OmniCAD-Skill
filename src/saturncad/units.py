"""Independent model, dimension display, and millimetre paper units."""
MM = {"mm": 1., "cm": 10., "m": 1000., "in": 25.4, "ft": 304.8}
INSUNITS = {"mm": 4, "cm": 5, "m": 6, "in": 1, "ft": 2}


def measurement(job):
    return int(job["units"] not in {"in", "ft"})


def model_tolerance(job):
    return job.get("tolerance_mm", .01) / MM[job["units"]]


def dimension_factor(job):
    return MM[job["units"]] / MM[job.get("display_units", job["units"])]


def paper_mm_per_unit(sheet):
    return MM[sheet.get("paper_units","mm")]


def viewport_scale(job):
    return job.get("sheet", {}).get("scale_denominator", 1) / MM[job["units"]]

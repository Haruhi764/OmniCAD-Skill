"""Argument vocabulary shared by the light CLI and CAD checks."""
BACKENDS = ("auto", "com", "exchange")
DOMAINS = {
    "general": (),
    "architecture": ("walls", "openings", "axes", "dimensions"),
    "civil": ("geometry", "elevations", "axes", "sections", "components"),
    "mechanical": ("profile", "dimensions", "annotations", "sections"),
    "food-process": ("equipment", "flow", "labels", "sequence"),
    "workshop-layout": ("walls", "openings", "axes", "dimensions", "equipment", "routes", "schedule"),
}
MODES = {"light": 0, "lite": 0, "standard": 1, "full": 2, "advanced": 2, "auto": None}

CRITICAL_FIELDS = {
    "architecture": {"walls": {"endpoints","closed"}, "axes": {"endpoints","length"}, "dimensions": {"measurement"}},
    "civil": {"geometry": {"endpoints","closed","length","radius"}, "axes": {"endpoints","length"},
              "elevations": {"text"}},
    "mechanical": {"profile": {"length","radius","endpoints","closed"}, "dimensions": {"measurement"}},
    "food-process": {"flow": {"endpoints"}, "sequence": {"text"}, "labels": {"text"}},
    "workshop-layout": {"walls": {"endpoints","closed"}, "axes": {"endpoints","length"},
                        "dimensions": {"measurement"}, "routes": {"endpoints"}, "schedule": {"text"}},
}

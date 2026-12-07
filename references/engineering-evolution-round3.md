# OmniCAD V1.4 RC4 candidate evidence and limits

The candidate test matrix covers offline Python behavior. Selected AutoCAD 2023 fixtures also cover reversible native editing, DWG reopen, DXF readback and independent PDF replot. AutoCAD 2024 original reporter scenarios, AutoCAD 2027 and multi-version operation need separate verification.

The DXF exchange route does not support oblique dimension extension lines. Correct cached graphics can change after regeneration even when the stored group 52 survives. The tool refuses the unsupported generation input. For engineering sign-off use a separate reviewer and operator-controlled authorization.

See [candidate install and testing](../PREVIEW.md) and [independent release authority](release-authority.md).

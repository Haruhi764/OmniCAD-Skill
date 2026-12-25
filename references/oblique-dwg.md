# Oblique extension lines • DWG-only transfer

Use this **only** with a reviewed, trusted standalone DXF and a new, isolated AutoCAD working directory. Do not execute the scripts on a user's open drawing. This is an opt-in preflight and readback tool. It never launches CAD, accepts free-form commands or bypasses the supervisor. Native execution requires separate host authorization, an idle host, a unique working directory, retained logs and the usual lock and circuit checks. Do not replay interrupted commands.

## What is measured

Autodesk describes [group 52](https://help.autodesk.com/cloudhelp/2024/ENU/AutoCAD-DXF/files/GUID-F0004556-493C-48D5-8619-61D6ADF05C04.htm) relative to the rotation angle. [DIMEDIT Oblique](https://help.autodesk.com/cloudhelp/2026/ENU/AutoCAD-Core/files/GUID-4C422870-32A1-457B-8D1E-BD4AF7967FF1.htm) instead takes a direction relative to the current UCS X axis. Use world axes, decimal degrees, zero ANGBASE and counterclockwise angles. A rotated or aligned dimension can have correct numeric text and a wrong extension direction after regeneration. A cached image or the presence of a tag is insufficient proof.

In the tested 2023 Core Console, one insertion under the aligned subclass failed on group 52. A previously observed layout accepted elsewhere lost its angle on regeneration. The manual DWG path applies the reviewed native direction after DXF import and requires an independent DWG reopen and a forced edit in the reopened copy. These observations do not identify every version's DXF parser implementation or establish portable oblique DXF exchange. Direct manifest oblique emission stays blocked.

## Contract

Supply the SHA-256 of the exact DXF, the integer INSUNITS, numeric drawing-space tolerance, an unsaved DIMTXT trial height different from the original, and 1–256 reviewed native dimensions in the active space. Each item requires an uppercase hex handle, expected geometric length in the dimension's own space, WCS direction in degrees modulo 180, and a maximum extension budget in those units. The base offset and extension beyond the line are projected onto the requested direction. Values approaching a parallel condition are rejected when over budget. Paper-space measurements require independent confirmation of viewport linkage and scale.

```text
saturncad oblique-stage reviewed.dxf contract.json new-stage
saturncad oblique-check reviewed.dxf contract.json new-stage --report new-evidence.json
```

Between commands, the operator runs apply.scr on new-stage/input.dxf and reopen.scr on new-stage/candidate.dwg in separate isolated sessions. The latter intentionally changes the text height for proof.dxf only. Close without saving. Keep before.dxf, opened.dxf, proof.dxf and the execution logs. The tool checks measured directions at both witnesses, projected start and end offsets, numeric cache, scaling, line placement, expected height, layer inventory and stable hashes. Fixed-length, angular, suppressed, rounded, alternate and tolerance presentations are outside this narrow transfer. A changed inventory, detached stroke or ambiguous witness blocks the result.

`readbacks_consistent` describes files supplied to the checker. It cannot authenticate their origin. No automatic approval, complete drawing equivalence, live association, layout certification or professional sign-off is implied. The master is the validated DWG, never a subsequently exported DXF.

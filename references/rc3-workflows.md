# RC4 candidate workflows and evidence boundaries

## Execution and recovery

Use `intake SOURCE --cache CACHE` to reuse unchanged source inventories; a parser upgrade changes the cache key. `build JOB DRAWING.dxf --checkpoint BUILD.json` saves a proof linking the manifest, builder, library and DXF hash. Repeating the command verifies the proof before skipping generation. When the proof or source changes, use a new output and checkpoint. A failed native job retains its artifacts, log, and circuit. Review the CAD session and evidence before a documented manual reset.

Use `oqa DRAWING.dxf --job JOB --mode auto` to adapt review depth. Lite runs integrity, native DXF and supplied geometry/contract checks. Standard adds encoding, symbols and duplicate dimensions. Advanced adds independent plotting and more expensive render verification when source artifacts are supplied. Auto weighs sheet, discipline, contract, output evidence and complexity. `accept` remains the separate hard-gate decision. The legacy mode names `light` and `full` still work.

No package command invokes an LLM. Pass compact facts and the unresolved checks between stages instead of re-reading every source. Host Agent model calls and actual Tokens are outside CLI telemetry. The benchmark reports zeros only inside its deterministic local workload.

## Manifest v2 and native entities

- V1 remains millimetres. In V2, `units` sets the model space and `display_units` optionally overrides dimension display. Supported values are `mm`, `cm`, `m`, `in` and `ft`. All geometry, expected dimension measurements, and sheet view center use model units. Paper area and `tolerance_mm` remain millimetres. Viewport scale reflects the physical paper-to-model conversion.
- Both `INSUNITS` and `MEASUREMENT` are checked. RC3 imperial DXFs generated with metric `MEASUREMENT` need rebuilding or reviewed migration before RC4 accepts them. Original paper-space geometry and `size_mm` remain in mm. Full-bleed driver names may express their sizes in inches.
- Rebuild affected non-mm candidates whose dimensions still inherit unscaled extension lengths, extension offsets or text gaps. The auditor checks these native lengths before publication, and native editing checks both text position and geometry after restoration.
- V2 `ellipse` takes `center`, `major_axis` (vector), `ratio` and optional `start_param`/`end_param` in radians. `spline` accepts legacy cubic fit `points` or explicit non-rational `control_points` with `degree`, `knots`, and `closed`. `leader` uses `points` and a native arrow.
- `pattern_hatch` accepts ezdxf's built-in pattern names, optional positive `scale` with consistent physical spacing, `angle` in degrees, and exterior-first non-intersecting `rings`. Nested loops alternate fill. `SOLID` omits `angle` and `scale`. The original sectional hatch retains line/arc edges.
- V2 TEXT accepts `rotation`, `oblique` and `align` (`LEFT`, `CENTER`, `RIGHT`, `MIDDLE_CENTER`). `mleader` generates one real DXF MULTILEADER with left/right branches, multi-line MTEXT (use `\P`), the job font, a closed arrow and alignment. It takes `insert`, `text`, `height`, `arrow_size`, optional `align` (left/center/right), and `leaders` (each with `side` and `points`). The new DXF entities require separate AutoCAD DWG verification.

## Vector PDF comparison

Use `python -m saturncad pdf-compare reference.pdf generated.pdf controls.json review-output` with `[intake]`. In the JSON control file, set `reference`, `generated` and `tolerance_pt`. Use at least three independent point pairs in page coordinates, including a noncollinear verification point. `--method affine` requires a fourth independent point. Give `--crop LEFT BOTTOM RIGHT TOP` for a local overlay in generated-page coordinates.

Coordinates are physical points from the lower-left of the rotated CropBox, after applying UserUnit. The comparison reports page boxes, dimensions, anchor residual and scales, missing and extra vector or text coordinates, and matched offsets. The PNG uses source red, generated blue, green match markers, amber offset markers and small squares for text anchors. Reported unsupported content remains a separate review item and may still be visible in the raster preview. The parser follows nested Form transforms and reports unverified clipping, visibility, and text origin ambiguities. A raster-only page can be previewed with Poppler. The command returns a review hold (2).

## Explicit AutoCAD version binding

An executable reported by installed inventory and the exact release ProgID can make a version-specific route eligible. AutoCAD may expose only one application through the Windows Running Object Table. The currently bound application's version and executable are checked before any drawing opens. If the registered route or live session is ambiguous, the original DXF is the manual handoff. Cross-version support requires the real host combinations listed in the acceptance report. [Autodesk ActiveX Application Object](https://help.autodesk.com/cloudhelp/2024/ENU/AutoCAD-ActiveX-Reference/files/GUID-0225808C-8C91-407B-990C-15AB966FFFA8.htm)

If the requested version is installed but its version-specific COM registration points elsewhere, `doctor` may show `attach_only`. In that case, the requested application must already be running and visible in the ROT. A wrong version, executable, or missing ROT entry stops the job before opening a drawing.

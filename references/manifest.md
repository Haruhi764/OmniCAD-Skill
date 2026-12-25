# Manifest and evidence

Use the original [example](../examples/bracket.json) as a starting point. The top-level fields are `version: 1`, `units: "mm"`, `title`, `drawing_id`, `layers`, `entities`, and `requirements`. Optional fields are `font`, `tolerance_mm`, `sheet` and `required_formats`. Model coordinates are WCS millimetres. A layer declares ACI `color`, `weight` in hundredths of a millimetre and `linetype` of CONTINUOUS, CENTER or DASHED.

| Entity type | Parameters besides id, layer and source |
|---|---|
| line | start, end |
| circle | center, radius |
| arc | center, radius, start_angle, end_angle in degrees, CCW |
| polyline | points, optional closed. Do not duplicate the first vertex at the end |
| text | insert, height, text |
| linear_dimension | start, end, base, expected measured value, optional angle in degrees |

Each entity has a stable `id` stored as DXF XDATA. Existing native handles are not relied on for generated documents. Every `source` should identify a source sheet, note, table cell or derivation. For calibrated approximations mention the calibration and limits, and avoid making unsupported model geometry appear exact.

Each requirement declares an `id`, `statement`, `source`, `scope` and optionally `entities` and `visual: true`. Use `required`, `optional`, `undecided` or `excluded`. Undecided and excluded both require a `decision` field. An unresolved scope blocks release. An excluded item should record who confirmed the decision or where the scope was stated. A result without a linked entity requires independent review evidence. Use a distinct entry for a section marker and each requested section sheet.

The sheet uses `size_mm`, `left_margin`, `edge_margin`, `scale_denominator`, `view_center` and optional `architectural_ticks`. The generated reference layout has one locked viewport. Set `sheet.paper_units` to `"mm"` (default) or `"in"` for the CAD layout. Keep physical page sizes and margins in millimetres. Set `include_frame` and `include_title_block` separately to omit built-in sheet decorations when the supplied drawing already includes them. Confirm installed fonts and printable bounds.

Manifest v2 polyline vertices may be `[x,y,bulge]`, with bulge assigned to the outgoing segment. For example `0.414213562373095` encodes a counterclockwise quarter arc. Omit the value for a straight segment. See [validation scope](engineering-evolution.md).

Manifest v2 also supports bulged `pattern_hatch` rings, standalone `mtext`, `spline` multipoint leaders and native architectural and fractional dimension formats. See the [tested inputs and native limitations](engineering-evolution-round2.md#稳定输入与输出). Use the native DWG route for existing drawings whose properties may change during DXF serialization.

A revision JSON uses the following structure. `move` accepts a two-element `delta`. `set_text` accepts `value`. Geometric moves in a dimensioned drawing need explicit remapping and are outside the patch API. Other modifications require a reviewed CAD copy or manifest update.

```json
{"input_sha256":"<fingerprint>","operations":[
  {"op":"set_text","id":"description","value":"复核完成","reason":"Confirmed wording change"}
]}
```

An independent human supplies visual evidence after examination. Use the audit report's complete `sha256` map and the requirement's `intent_sha256`. Add the reviewer object `{"name":"Actual reviewer","role":"human","independent":true}` and describe what was checked in `note`. The intake channel establishes the reviewer's identity. A changed requirement or artifact needs fresh review.

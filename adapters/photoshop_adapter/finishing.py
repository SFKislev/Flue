"""Finishing steps for the Photoshop bridge: crop and straighten, colour grading, output sharpening.

Everything here builds ExtendScript; `camera_raw_bridge.py` sends it to Photoshop.

* crop      – one History step; destructive to the open document (undo works), never touches the file on disk.
* grade     – a Color Balance adjustment layer ("Flue Grade"), non-destructive.
* sharpen   – a stamped copy of the visible image with Unsharp Mask ("Flue Sharpen"), run last.
"""

import adjustments as adj

MAX_STRAIGHTEN = 45.0
WARN_STRAIGHTEN = 10.0
MIN_ZOOM, MAX_ZOOM = 1.0, 4.0
WARM_FACTOR = 0.30  # Color Balance units per warmth / tint point
GRADE_LIMIT = 100

# (amount %, radius px at 3000 px long edge, threshold)
SHARPEN_PRESETS = {"light": (50, 0.5, 3), "medium": (80, 0.8, 2), "strong": (120, 1.0, 2)}
SHARPEN_SCALE_RANGE = (0.5, 2.5)
SHARPEN_REFERENCE_EDGE = 3000.0


# --------------------------------------------------------------------------- argument parsing


def parse_ratio(text):
    """'4:5' -> (4.0, 5.0); 'original' / 'free' / None -> None."""
    if text is None or str(text).strip().lower() in ("", "original", "free", "none"):
        return None
    try:
        a, b = str(text).replace("x", ":").replace("/", ":").split(":")
        a, b = float(a), float(b)
    except ValueError:
        raise ValueError("--ratio must look like 4:5, 3:2, 16:9 or 'original'.") from None
    if a <= 0 or b <= 0:
        raise ValueError("--ratio parts must be positive.")
    return (a, b)


def parse_pair(text, name):
    try:
        x, y = (float(v) for v in str(text).split(","))
    except ValueError:
        raise ValueError(f"--{name} must be two fractions like 0.5,0.4.") from None
    if not (0 <= x <= 1 and 0 <= y <= 1):
        raise ValueError(f"--{name} values must be between 0 and 1 (fractions of the image width and height).")
    return (x, y)


def parse_box(text):
    try:
        left, top, right, bottom = (float(v) for v in str(text).split(","))
    except ValueError:
        raise ValueError("--box must be four fractions: left,top,right,bottom, e.g. 0.1,0.05,0.9,0.95.") from None
    if not (0 <= left < right <= 1 and 0 <= top < bottom <= 1):
        raise ValueError("--box needs 0 <= left < right <= 1 and 0 <= top < bottom <= 1.")
    return (left, top, right, bottom)


def parse_keep(texts):
    """--keep L,T,R,B (repeatable): areas, as fractions of the original picture, that the crop must keep whole (people)."""
    out = []
    for text in texts or []:
        out.append(list(parse_box(text)))
    return out


def crop_plan(ratio, focus, zoom, box, straighten, keep=None):
    if box is not None and (ratio is not None or focus is not None or zoom != 1):
        raise ValueError("--box cannot be combined with --ratio, --focus or --zoom.")
    if not MIN_ZOOM <= zoom <= MAX_ZOOM:
        raise ValueError(f"--zoom must be between {MIN_ZOOM:g} and {MAX_ZOOM:g}.")
    if abs(straighten) > MAX_STRAIGHTEN:
        raise ValueError(f"--straighten must be within +/-{MAX_STRAIGHTEN:g} degrees.")
    if box is None and ratio is None and zoom == 1 and straighten == 0:
        raise ValueError("Nothing to do: give --ratio, --zoom, --box or --straighten.")
    plan = {"ratio": list(ratio) if ratio else None, "focus": list(focus or (0.5, 0.5)), "zoom": zoom,
            "box": list(box) if box else None, "straighten": straighten, "keep": [list(k) for k in (keep or [])]}
    plan["warnings"] = []
    if abs(straighten) > WARN_STRAIGHTEN:
        plan["warnings"].append(f"A {straighten:g} degree straighten crops away a large part of the frame; check the result.")
    return plan


def grade_plan(warmth, tint, shadows, midtones, highlights):
    """Colour Balance values as three [cyan-red, magenta-green, yellow-blue] triples."""

    def clamp(v):
        return max(-GRADE_LIMIT, min(GRADE_LIMIT, int(round(v))))

    def triple(text, name):
        if text is None:
            return [0, 0, 0]
        try:
            vals = [float(v) for v in str(text).split(",")]
        except ValueError:
            vals = []
        if len(vals) != 3 or any(abs(v) > GRADE_LIMIT for v in vals):
            raise ValueError(f"--{name} must be three numbers from -{GRADE_LIMIT} to {GRADE_LIMIT}: red,green,blue.")
        # --shadows R,G,B: positive red / green / blue. Color Balance's cyan-red, magenta-green and yellow-blue sliders
        # are positive toward red, green and blue, so the values pass straight through. (Positive --tint is magenta.)
        return [vals[0], vals[1], vals[2]]

    for label, value in (("warmth", warmth), ("tint", tint)):
        if abs(value) > GRADE_LIMIT:
            raise ValueError(f"--{label} must be between -{GRADE_LIMIT} and {GRADE_LIMIT}.")
    sh, mid, hi = triple(shadows, "shadows"), triple(midtones, "midtones"), triple(highlights, "highlights")
    mid[0] += WARM_FACTOR * warmth
    mid[2] -= WARM_FACTOR * warmth
    mid[1] -= WARM_FACTOR * tint
    out = {"shadows": [clamp(v) for v in sh], "midtones": [clamp(v) for v in mid], "highlights": [clamp(v) for v in hi]}
    if not any(any(v) for v in out.values()):
        raise ValueError("Nothing to do: give --warmth, --tint, --shadows, --midtones or --highlights.")
    return out


SKIN_LIMITS = {"hue": 15, "saturation": 25, "lightness": 15}   # deliberately small: this corrects casts, it does not change complexion
FEATHER_FRACTION = 0.25


def parse_regions(texts):
    """--region L,T,R,B (repeatable): where the faces / skin are, as fractions of the current picture."""
    return [list(parse_box(t)) for t in texts or []]


def skin_plan(hue, saturation, lightness, regions):
    values = {"hue": hue, "saturation": saturation, "lightness": lightness}
    for name, value in values.items():
        if abs(value) > SKIN_LIMITS[name]:
            raise ValueError(f"--{name} must be within +/-{SKIN_LIMITS[name]} (small moves only; this corrects casts, it does not change complexion).")
    if not any(values.values()):
        raise ValueError("Nothing to do: give --hue, --saturation or --lightness.")
    plan = {k: int(round(v)) for k, v in values.items()}
    plan["regions"] = [list(r) for r in (regions or [])]
    plan["warnings"] = []
    if not regions:
        plan["warnings"].append("No --region given, so the change applies to every red/yellow tone in the picture (lips, wood, clothes), not just faces. "
                                "Look at `shot` and pass --region around each face.")
    return plan


FACE_LIFT_LIMIT = 0.7          # stops
BACKGROUND_DARKEN_LIMIT = 1.0  # stops
BACKGROUND_FEATHER_FRACTION = 0.45


def face_plan(lift, regions):
    if not regions:
        raise ValueError("--region is required: give each face as L,T,R,B fractions of the picture, read off the preview.")
    if lift == 0:
        raise ValueError("Nothing to do: give --lift, e.g. --lift 0.3 (stops).")
    if abs(lift) > FACE_LIFT_LIMIT:
        raise ValueError(f"--lift must be within +/-{FACE_LIFT_LIMIT:g} stops (a subtle lift; faces should not look lit separately).")
    return {"lift": round(float(lift), 2), "regions": [list(r) for r in regions]}


def background_plan(darken, regions):
    if not regions:
        raise ValueError("--region is required: give each person or group (head to feet) as L,T,R,B fractions, so the darkening stays off them.")
    if not 0 < darken <= BACKGROUND_DARKEN_LIMIT:
        raise ValueError(f"--darken must be above 0 and at most {BACKGROUND_DARKEN_LIMIT:g} stops (subtle: 0.2 to 0.5 is usual).")
    return {"darken": round(float(darken), 2), "regions": [list(r) for r in regions]}


def sharpen_plan(strength, amount, radius, threshold):
    if strength not in SHARPEN_PRESETS:
        raise ValueError("--strength must be light, medium or strong.")
    base_amount, base_radius, base_threshold = SHARPEN_PRESETS[strength]
    amount = base_amount if amount is None else amount
    threshold = base_threshold if threshold is None else threshold
    if not 1 <= amount <= 500:
        raise ValueError("--amount must be between 1 and 500.")
    if radius is not None and not 0.1 <= radius <= 10:
        raise ValueError("--radius must be between 0.1 and 10.")
    if not 0 <= threshold <= 255:
        raise ValueError("--threshold must be between 0 and 255.")
    return {"strength": strength, "amount": amount, "radius": radius, "baseRadius": base_radius, "threshold": int(threshold)}


# --------------------------------------------------------------------------- ExtendScript

JSX_CROP_HELPERS = r"""
function PXSIZE(doc) { return [Math.round(doc.width.as("px")), Math.round(doc.height.as("px"))]; }
function INSCRIBED(w, h, deg) {
  /* Largest centred rectangle with the same aspect ratio that fits inside a w x h picture rotated by deg. */
  var t = Math.abs(deg) * Math.PI / 180;
  var longSide = Math.max(w / h, h / w);
  return 1 / (Math.cos(t) + Math.sin(t) * longSide);
}
function CROPBOX(w, h, ratio, fx, fy, zoom) {
  var cw = w, ch = h;
  if (ratio) {
    var r = ratio[0] / ratio[1];
    if (w / h > r) { cw = h * r; ch = h; } else { cw = w; ch = w / r; }
  }
  cw = cw / zoom; ch = ch / zoom;
  var l = fx * w - cw / 2, t = fy * h - ch / 2;
  l = Math.max(0, Math.min(w - cw, l)); t = Math.max(0, Math.min(h - ch, t));
  return [l, t, l + cw, t + ch];
}
"""


def build_crop(plan, prelude, jsx_literal):
    return prelude + JSX_CROP_HELPERS + f"""
var FLUE_CROP_RESULT = null;
var FLUE_CROP_PLAN = {jsx_literal(plan)};
var FLUE_CROP_GEOM = null;
function GEOMETRY(doc, p) {{
  /* Everything is worked out before the document is touched, so a refused crop changes nothing. */
  var before = PXSIZE(doc), w = before[0], h = before[1];
  var rotated = [w, h], region = [0, 0, w, h], shift = [0, 0];
  var t = p.straighten * Math.PI / 180, cs = Math.cos(t), sn = Math.sin(t);
  if (p.straighten) {{
    var at = Math.abs(t);
    rotated = [Math.round(w * Math.cos(at) + h * Math.sin(at)), Math.round(w * Math.sin(at) + h * Math.cos(at))];
    shift = [(rotated[0] - w) / 2, (rotated[1] - h) / 2];
    var s = INSCRIBED(w, h, p.straighten), rw = w * s, rh = h * s;
    var rl = (rotated[0] - rw) / 2, rt = (rotated[1] - rh) / 2;
    region = [rl, rt, rl + rw, rt + rh];
  }}
  var regionW = region[2] - region[0], regionH = region[3] - region[1];
  var box = region;
  if (p.box) {{
    box = [region[0] + p.box[0] * regionW, region[1] + p.box[1] * regionH, region[0] + p.box[2] * regionW, region[1] + p.box[3] * regionH];
  }} else if (p.ratio || p.zoom !== 1) {{
    var b = CROPBOX(regionW, regionH, p.ratio, p.focus[0], p.focus[1], p.zoom);
    box = [region[0] + b[0], region[1] + b[1], region[0] + b[2], region[1] + b[3]];
  }}
  var px = [Math.round(box[0]), Math.round(box[1]), Math.round(box[2]), Math.round(box[3])];
  /* Map each protected area (fractions of the original picture) into the rotated canvas and require it inside the crop. */
  var cut = [];
  for (var i = 0; i < p.keep.length; i++) {{
    var k = p.keep[i], xs = [], ys = [];
    var corners = [[k[0], k[1]], [k[2], k[1]], [k[0], k[3]], [k[2], k[3]]];
    for (var j = 0; j < 4; j++) {{
      var dx = corners[j][0] * w - w / 2, dy = corners[j][1] * h - h / 2;
      xs.push(w / 2 + dx * cs - dy * sn + shift[0]);
      ys.push(h / 2 + dx * sn + dy * cs + shift[1]);
    }}
    var l = Math.min.apply(null, xs), tp = Math.min.apply(null, ys), r = Math.max.apply(null, xs), bt = Math.max.apply(null, ys);
    if (l < px[0] - 0.5 || tp < px[1] - 0.5 || r > px[2] + 0.5 || bt > px[3] + 0.5) cut.push(i + 1);
  }}
  return {{before: before, px: px, cut: cut}};
}}
function FLUE_CROP() {{
  var doc = app.activeDocument, p = FLUE_CROP_PLAN, g = FLUE_CROP_GEOM;
  var oldUnits = app.preferences.rulerUnits;
  app.preferences.rulerUnits = Units.PIXELS;
  try {{
    if (p.straighten) doc.rotateCanvas(p.straighten);
    doc.crop(g.px);
    FLUE_CROP_RESULT = {{before: g.before, after: PXSIZE(doc), box: g.px, straightened: p.straighten}};
  }} finally {{
    app.preferences.rulerUnits = oldUnits;
  }}
}}
RUN(function () {{
  var doc = NEEDDOC();
  FLUE_CROP_GEOM = GEOMETRY(doc, FLUE_CROP_PLAN);
  if (FLUE_CROP_GEOM.cut.length)
    FAIL("CROP_CUTS_SUBJECT", "This crop would cut into protected area(s) " + FLUE_CROP_GEOM.cut.join(", ") + " (--keep). Nothing was changed. Use a wider --ratio, a different --focus, a smaller --zoom or --straighten, or do not crop.");
  doc.suspendHistory("Flue: crop", "FLUE_CROP()");
  var r = FLUE_CROP_RESULT;
  return {{ok: true, before: r.before, after: r.after, box: r.box, straightened: r.straightened, kept: FLUE_CROP_PLAN.keep.length}};
}});
"""


def build_grade(grade, replace, prelude, jsx_literal):
    return prelude + adj.JSX_HELPERS + f"""
var FLUE_GRADE_REMOVED = 0;
function FLUE_GRADE() {{
  var doc = app.activeDocument;
  FLUE_GRADE_REMOVED = REMOVE_FLUE(doc, {jsx_literal(list(adj.GRADE_NAMES) if replace else [adj.LAYER_SHARPEN])});
  if (doc.layers.length) doc.activeLayer = doc.layers[0];
  ADJ_COLORBALANCE({jsx_literal(grade["shadows"])}, {jsx_literal(grade["midtones"])}, {jsx_literal(grade["highlights"])}, {jsx_literal(adj.LAYER_GRADE)});
}}
RUN(function () {{
  var doc = NEEDDOC();
  doc.suspendHistory("Flue: colour grade", "FLUE_GRADE()");
  return {{ok: true, layer: {jsx_literal(adj.LAYER_GRADE)}, replaced: FLUE_GRADE_REMOVED}};
}});
"""


def build_masked(layer_call, layer_name, names, history_label, plan, replace, invert, feather, prelude, jsx_literal):
    """One adjustment layer (made by `layer_call`, ExtendScript) masked to elliptical regions of the picture, as one History step.
    invert=True masks everything EXCEPT the regions."""
    return prelude + adj.JSX_HELPERS + f"""
var FLUE_MASKED_REMOVED = 0;
var FLUE_MASKED_PLAN = {jsx_literal(plan)};
function SELECT_REGIONS(doc, regions, featherFraction) {{
  var w = doc.width.as("px"), h = doc.height.as("px");
  for (var i = 0; i < regions.length; i++) {{
    var g = regions[i];
    var cx = (g[0] + g[2]) / 2 * w, cy = (g[1] + g[3]) / 2 * h, rx = (g[2] - g[0]) / 2 * w, ry = (g[3] - g[1]) / 2 * h;
    var pts = [];
    for (var k = 0; k < 24; k++) {{ var a = 2 * Math.PI * k / 24; pts.push([cx + rx * Math.cos(a), cy + ry * Math.sin(a)]); }}
    var feather = Math.max(1, Math.round(Math.min(rx, ry) * featherFraction));
    doc.selection.select(pts, i === 0 ? SelectionType.REPLACE : SelectionType.EXTEND, feather, true);
  }}
}}
function FLUE_MASKED() {{
  var doc = app.activeDocument, p = FLUE_MASKED_PLAN;
  FLUE_MASKED_REMOVED = REMOVE_FLUE(doc, {jsx_literal(list(names) if replace else [adj.LAYER_SHARPEN])});
  if (doc.layers.length) doc.activeLayer = doc.layers[0];
  doc.selection.deselect();
  {layer_call}
  if (p.regions.length) {{
    SELECT_REGIONS(doc, p.regions, {feather});
    {"doc.selection.invert();" if invert else ""}
    MASK_FROM_SELECTION();
    doc.selection.deselect();
  }}
}}
RUN(function () {{
  var doc = NEEDDOC();
  doc.suspendHistory({jsx_literal(history_label)}, "FLUE_MASKED()");
  return {{ok: true, layer: {jsx_literal(layer_name)}, replaced: FLUE_MASKED_REMOVED, masked: FLUE_MASKED_PLAN.regions.length}};
}});
"""


def build_skin(plan, replace, prelude, jsx_literal):
    call = f"ADJ_HUESAT_SKIN(p.hue, p.saturation, p.lightness, {jsx_literal(adj.LAYER_SKIN)});"
    return build_masked(call, adj.LAYER_SKIN, adj.SKIN_NAMES, "Flue: skin", plan, replace, False, FEATHER_FRACTION, prelude, jsx_literal)


def build_face(plan, replace, prelude, jsx_literal):
    call = f"ADJ_EXPOSURE(p.lift, {jsx_literal(adj.LAYER_FACE)});"
    return build_masked(call, adj.LAYER_FACE, adj.FACE_NAMES, "Flue: face lift", plan, replace, False, FEATHER_FRACTION, prelude, jsx_literal)


def build_background(plan, replace, prelude, jsx_literal):
    call = f"ADJ_EXPOSURE(-p.darken, {jsx_literal(adj.LAYER_BACKGROUND)});"
    return build_masked(call, adj.LAYER_BACKGROUND, adj.BACKGROUND_NAMES, "Flue: background", plan, replace, True, BACKGROUND_FEATHER_FRACTION, prelude, jsx_literal)


def build_sharpen(plan, prelude, jsx_literal):
    return prelude + adj.JSX_HELPERS + f"""
var FLUE_SHARPEN_RESULT = null;
var FLUE_SHARPEN_PLAN = {jsx_literal(plan)};
function FLUE_SHARPEN() {{
  var doc = app.activeDocument, p = FLUE_SHARPEN_PLAN;
  var removed = REMOVE_FLUE(doc, {jsx_literal([adj.LAYER_SHARPEN])});
  var longEdge = Math.max(doc.width.as("px"), doc.height.as("px"));
  var scale = Math.max({SHARPEN_SCALE_RANGE[0]}, Math.min({SHARPEN_SCALE_RANGE[1]}, longEdge / {SHARPEN_REFERENCE_EDGE}));
  var radius = p.radius === null ? Math.round(p.baseRadius * scale * 10) / 10 : p.radius;
  doc.activeLayer = doc.layers[0];
  var d = new ActionDescriptor();
  d.putBoolean(charIDToTypeID("Dplc"), true);
  executeAction(stringIDToTypeID("mergeVisible"), d, DialogModes.NO);
  var layer = doc.activeLayer;
  layer.name = {jsx_literal(adj.LAYER_SHARPEN)};
  layer.applyUnSharpMask(p.amount, radius, p.threshold);
  FLUE_SHARPEN_RESULT = {{amount: p.amount, radius: radius, threshold: p.threshold, replaced: removed, longEdge: longEdge}};
}}
RUN(function () {{
  var doc = NEEDDOC();
  doc.suspendHistory("Flue: sharpen", "FLUE_SHARPEN()");
  var r = FLUE_SHARPEN_RESULT;
  return {{ok: true, layer: {jsx_literal(adj.LAYER_SHARPEN)}, amount: r.amount, radius: r.radius, threshold: r.threshold, replaced: r.replaced, longEdge: r.longEdge}};
}});
"""

"""Photoshop adjustment layers that stand in for Camera Raw develop settings.

The Camera Raw filter can't be driven reliably from a script (Photoshop 28.0.1 accepts the call and changes nothing),
but Photoshop's own adjustment layers can. This module maps the Lightroom / Camera Raw setting names the style
profile uses onto three non-destructive layers:

    "Flue Exposure"  Exposure adjustment    <- Exposure2012 (stops, same unit)
    "Flue Tone"      Curves adjustment      <- Contrast2012, Highlights2012, Shadows2012, Whites2012, Blacks2012
    "Flue Color"     Vibrance adjustment    <- Vibrance, Saturation

The mapping is an approximation: Lightroom's sliders are local-contrast algorithms, a curve is a global one. Every
other setting (Clarity, Texture, Dehaze, white balance, HSL, colour grading, detail, effects) is reported back as
`unsupported` instead of being silently dropped.
"""

LAYER_EXPOSURE = "Flue Exposure"
LAYER_TONE = "Flue Tone"
LAYER_COLOR = "Flue Color"
LAYER_GRADE = "Flue Grade"
LAYER_SKIN = "Flue Skin"
LAYER_FACE = "Flue Face"
LAYER_BACKGROUND = "Flue Background"
LAYER_SHARPEN = "Flue Sharpen"
# `adjust` replaces its own layers and the sharpening layer (a stamp of everything below it, stale once those change).
# `grade` replaces only its own layer and the sharpening layer. `adjust --clear` removes every Flue layer.
ADJUST_NAMES = (LAYER_EXPOSURE, LAYER_TONE, LAYER_COLOR, LAYER_SHARPEN)
GRADE_NAMES = (LAYER_GRADE, LAYER_SHARPEN)
SKIN_NAMES = (LAYER_SKIN, LAYER_SHARPEN)
FACE_NAMES = (LAYER_FACE, LAYER_SHARPEN)
BACKGROUND_NAMES = (LAYER_BACKGROUND, LAYER_SHARPEN)
LAYER_NAMES = (LAYER_EXPOSURE, LAYER_TONE, LAYER_COLOR, LAYER_GRADE, LAYER_SKIN, LAYER_FACE, LAYER_BACKGROUND, LAYER_SHARPEN)

TONE_KEYS = ("Contrast2012", "Highlights2012", "Shadows2012", "Whites2012", "Blacks2012")
COLOR_KEYS = ("Vibrance", "Saturation")
SUPPORTED = ("Exposure2012",) + TONE_KEYS + COLOR_KEYS

# Curve points move by (slider value x factor) levels out of 255. A slider at +-100 moves a point by +-100 x factor.
CONTRAST_FACTOR = 0.25   # quarter-tone points pushed apart (S-curve)
TONE_FACTOR = 0.30       # shadows (x=64) and highlights (x=192)
ENDPOINT_FACTOR = 0.20   # whites (x=255) and blacks (x=0)


def curve_points(settings):
    """Curve control points [(input, output), ...] on a 0..255 scale for the tone settings, or [] when none are set."""
    if not any(settings.get(k, 0) for k in TONE_KEYS):
        return []
    contrast = settings.get("Contrast2012", 0)
    shadows = settings.get("Shadows2012", 0)
    highlights = settings.get("Highlights2012", 0)
    whites = settings.get("Whites2012", 0)
    blacks = settings.get("Blacks2012", 0)

    low = 64 - contrast * CONTRAST_FACTOR + shadows * TONE_FACTOR
    high = 192 + contrast * CONTRAST_FACTOR + highlights * TONE_FACTOR
    points = {}
    # blacks: positive lifts the black point (output rises at input 0); negative crushes it (input rises at output 0)
    if blacks >= 0:
        points[0] = blacks * ENDPOINT_FACTOR
    else:
        points[0] = 0
        points[-blacks * ENDPOINT_FACTOR] = 0
    points[64] = low
    points[128] = 128
    points[192] = high
    # whites: positive pulls the white point in (input falls at output 255); negative lowers it
    if whites >= 0:
        points[255 - whites * ENDPOINT_FACTOR] = 255
        points[255] = 255
    else:
        points[255] = 255 + whites * ENDPOINT_FACTOR

    ordered = sorted((round(min(max(x, 0), 255), 2), round(min(max(y, 0), 255), 2)) for x, y in points.items())
    merged, prev_y = [], 0
    for x, y in ordered:
        if merged and x == merged[-1][0]:
            continue
        prev_y = max(prev_y, y)             # keep the curve from folding back on itself
        merged.append((x, prev_y))
    return merged


def plan(settings):
    """Split Camera Raw style settings into adjustment layers. Returns {layers: [...], unsupported: [...]}."""
    layers, unsupported = [], []
    for key in settings:
        if key not in SUPPORTED:
            unsupported.append(key)
    if settings.get("Exposure2012", 0):
        layers.append({"name": LAYER_EXPOSURE, "kind": "exposure", "exposure": float(settings["Exposure2012"])})
    points = curve_points(settings)
    if points:
        layers.append({"name": LAYER_TONE, "kind": "curves", "points": points})
    if any(settings.get(k, 0) for k in COLOR_KEYS):
        layers.append({"name": LAYER_COLOR, "kind": "vibrance", "vibrance": int(round(settings.get("Vibrance", 0))),
                       "saturation": int(round(settings.get("Saturation", 0)))})
    return {"layers": layers, "unsupported": sorted(unsupported)}


# --------------------------------------------------------------------------- ExtendScript

JSX_HELPERS = r"""
function MKADJ(typeId, body, label) {
  var d = new ActionDescriptor();
  var r = new ActionReference();
  r.putClass(stringIDToTypeID("adjustmentLayer"));
  d.putReference(charIDToTypeID("null"), r);
  var d2 = new ActionDescriptor();
  d2.putObject(charIDToTypeID("Type"), typeId, body);
  d.putObject(charIDToTypeID("Usng"), stringIDToTypeID("adjustmentLayer"), d2);
  executeAction(charIDToTypeID("Mk  "), d, DialogModes.NO);
  app.activeDocument.activeLayer.name = label;
}
function ADJ_EXPOSURE(ev, label) {
  var b = new ActionDescriptor();
  b.putDouble(charIDToTypeID("Exps"), ev);
  b.putDouble(charIDToTypeID("Ofst"), 0);
  b.putDouble(charIDToTypeID("Gmm "), 1);
  MKADJ(stringIDToTypeID("exposure"), b, label);
}
function ADJ_CURVES(points, label) {
  var b = new ActionDescriptor();
  var adjs = new ActionList();
  var ch = new ActionDescriptor();
  var ref = new ActionReference();
  ref.putEnumerated(charIDToTypeID("Chnl"), charIDToTypeID("Chnl"), charIDToTypeID("Cmps"));
  ch.putReference(charIDToTypeID("Chnl"), ref);
  var list = new ActionList();
  for (var i = 0; i < points.length; i++) {
    var p = new ActionDescriptor();
    p.putDouble(charIDToTypeID("Hrzn"), points[i][0]);
    p.putDouble(charIDToTypeID("Vrtc"), points[i][1]);
    list.putObject(charIDToTypeID("Pnt "), p);
  }
  ch.putList(charIDToTypeID("Crv "), list);
  adjs.putObject(charIDToTypeID("CrvA"), ch);
  b.putList(charIDToTypeID("Adjs"), adjs);
  MKADJ(charIDToTypeID("Crvs"), b, label);
}
function ADJ_VIBRANCE(vibrance, saturation, label) {
  var b = new ActionDescriptor();
  b.putInteger(stringIDToTypeID("vibrance"), vibrance);
  b.putInteger(charIDToTypeID("Strt"), saturation);
  MKADJ(stringIDToTypeID("vibrance"), b, label);
}
function ADJ_COLORBALANCE(shadows, mids, highs, label) {
  var b = new ActionDescriptor();
  var sets = [["ShdL", shadows], ["MdtL", mids], ["HghL", highs]];
  for (var i = 0; i < sets.length; i++) {
    var l = new ActionList();
    for (var j = 0; j < 3; j++) l.putInteger(sets[i][1][j]);
    b.putList(charIDToTypeID(sets[i][0]), l);
  }
  b.putBoolean(charIDToTypeID("PrsL"), true);
  MKADJ(charIDToTypeID("ClrB"), b, label);
}
function ADJ_HUESAT_SKIN(hue, sat, light, label) {
  /* Hue/Saturation limited to the red and yellow ranges, where skin lives. A master entry with zeros comes first. */
  var b = new ActionDescriptor();
  b.putBoolean(charIDToTypeID("Clrz"), false);
  var list = new ActionList();
  var m = new ActionDescriptor();
  m.putEnumerated(charIDToTypeID("Chnl"), charIDToTypeID("Chnl"), charIDToTypeID("Cmps"));
  m.putInteger(charIDToTypeID("H   "), 0);
  m.putInteger(charIDToTypeID("Strt"), 0);
  m.putInteger(charIDToTypeID("Lght"), 0);
  list.putObject(charIDToTypeID("Hst2"), m);
  var ranges = [["Rds ", 315, 345, 15, 45], ["Ylws", 15, 45, 75, 105]];
  for (var i = 0; i < ranges.length; i++) {
    var d = new ActionDescriptor();
    d.putEnumerated(charIDToTypeID("Clrs"), charIDToTypeID("Clrs"), charIDToTypeID(ranges[i][0]));
    d.putInteger(charIDToTypeID("BgnR"), ranges[i][1]);
    d.putInteger(charIDToTypeID("BgnS"), ranges[i][2]);
    d.putInteger(charIDToTypeID("EndS"), ranges[i][3]);
    d.putInteger(charIDToTypeID("EndR"), ranges[i][4]);
    d.putInteger(charIDToTypeID("H   "), hue);
    d.putInteger(charIDToTypeID("Strt"), sat);
    d.putInteger(charIDToTypeID("Lght"), light);
    list.putObject(charIDToTypeID("Hst2"), d);
  }
  b.putList(charIDToTypeID("Adjs"), list);
  MKADJ(charIDToTypeID("HStr"), b, label);
}
function MASK_FROM_SELECTION() {
  var d = new ActionDescriptor();
  d.putClass(charIDToTypeID("Nw  "), charIDToTypeID("Chnl"));
  var r = new ActionReference();
  r.putEnumerated(charIDToTypeID("Chnl"), charIDToTypeID("Chnl"), charIDToTypeID("Msk "));
  d.putReference(charIDToTypeID("At  "), r);
  d.putEnumerated(charIDToTypeID("Usng"), charIDToTypeID("UsrM"), charIDToTypeID("RvlS"));
  executeAction(charIDToTypeID("Mk  "), d, DialogModes.NO);
}
function MEANFLAT(doc) {
  /* The histogram can't be read while an adjustment layer is active, so measure a merged duplicate. */
  var dup = null;
  try { dup = doc.duplicate("Flue measure", true); return MEANLUM(dup); }
  catch (e) { return null; }
  finally { if (dup) { dup.close(SaveOptions.DONOTSAVECHANGES); } app.activeDocument = doc; }
}
function REMOVE_FLUE(doc, names) {
  var removed = 0;
  for (var i = doc.layers.length - 1; i >= 0; i--) {
    var layer = doc.layers[i];
    for (var j = 0; j < names.length; j++) if (layer.name === names[j]) { layer.remove(); removed++; break; }
  }
  return removed;
}
"""


def build_adjust(layer_plan, replace, jsx_literal, prelude):
    """ExtendScript that adds the planned adjustment layers as a single History step."""
    calls = []
    for layer in layer_plan["layers"]:
        if layer["kind"] == "exposure":
            calls.append(f"ADJ_EXPOSURE({layer['exposure']}, {jsx_literal(layer['name'])});")
        elif layer["kind"] == "curves":
            calls.append(f"ADJ_CURVES({jsx_literal([list(p) for p in layer['points']])}, {jsx_literal(layer['name'])});")
        else:
            calls.append(f"ADJ_VIBRANCE({layer['vibrance']}, {layer['saturation']}, {jsx_literal(layer['name'])});")
    body = "\n  ".join(calls)
    names = [layer["name"] for layer in layer_plan["layers"]]
    return prelude + JSX_HELPERS + f"""
var FLUE_RESULT = null;
function FLUE_ADJUST() {{
  var doc = app.activeDocument;
  var removed = {jsx_literal(bool(replace))} ? REMOVE_FLUE(doc, {jsx_literal(list(ADJUST_NAMES))}) : 0;
  if (doc.layers.length) doc.activeLayer = doc.layers[0];
  {body}
  FLUE_RESULT = {{removed: removed, layers: {jsx_literal(names)}}};
}}
RUN(function () {{
  var doc = NEEDDOC();
  var before = MEANFLAT(doc);
  doc.suspendHistory("Flue: adjustments", "FLUE_ADJUST()");
  var after = MEANFLAT(doc);
  return {{ok: true, layers: FLUE_RESULT.layers, replaced: FLUE_RESULT.removed, meanBefore: before, meanAfter: after}};
}});
"""


def build_clear(prelude, jsx_literal):
    """ExtendScript that deletes every layer this module created."""
    return prelude + JSX_HELPERS + f"""
var FLUE_REMOVED = 0;
function FLUE_CLEAR() {{ FLUE_REMOVED = REMOVE_FLUE(app.activeDocument, {jsx_literal(list(LAYER_NAMES))}); }}
RUN(function () {{
  var doc = NEEDDOC();
  doc.suspendHistory("Flue: remove adjustments", "FLUE_CLEAR()");
  return {{ok: true, removed: FLUE_REMOVED}};
}});
"""

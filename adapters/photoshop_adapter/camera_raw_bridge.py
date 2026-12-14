#!/usr/bin/env python3
"""Flue bridge for photo editing in Photoshop with the Camera Raw filter.

    agent shell -> camera_raw_bridge.py -> photoshop_bridge.py -> ExtendScript -> Photoshop (Camera Raw filter)

Builds ExtendScript for the common photo-editing jobs and sends it through the Photoshop bridge (same contract:
JSON on stdout on success, JSON on stderr and a non-zero exit on failure). Commands: ctx, open, adjust, acr, shot,
save-as, style (learn / show / apply / note) and eval (raw ExtendScript).

`adjust` applies the same Camera Raw / Lightroom setting names as native Photoshop adjustment layers (Exposure, Curves,
Vibrance). It works on every Photoshop version and is the default engine. `adjust --clear` removes those layers.

`acr` applies Camera Raw develop settings (Exposure2012, Contrast2012, Highlights2012, ... the same names Lightroom
uses) as a Camera Raw *smart filter* on the active layer, so the edit stays re-editable. `style` learns the user's
editing style from XMP develop settings in files they already edited, and applies it with `acr`.
"""

import argparse
import json
import mmap
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from shared import photo_style as ps  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
import adjustments as adj  # noqa: E402
import batch as batch_mod  # noqa: E402
import finishing as fin  # noqa: E402

HERE = Path(__file__).resolve().parent
COMMANDS = ("ctx", "open", "adjust", "crop", "grade", "skin", "face", "background", "sharpen", "batch", "acr", "shot", "save-as", "style", "eval")
RAW_EXTS = {".cr2", ".cr3", ".crw", ".nef", ".nrw", ".arw", ".srf", ".sr2", ".raf", ".orf", ".rw2", ".rwl", ".pef", ".srw", ".3fr", ".erf",
            ".kdc", ".mrw", ".x3f", ".iiq", ".dcr", ".mef", ".mos"}
XMP_BEARING_EXTS = {".dng", ".jpg", ".jpeg", ".tif", ".tiff", ".psd", ".psb", ".png", ".webp", ".heic", ".jxl"}
SAVE_FORMATS = {"psd": ".psd", "tiff": ".tif", "tif": ".tif", "jpeg": ".jpg", "jpg": ".jpg"}

# Numeric Camera Raw settings that take a decimal; everything else is an integer.
DECIMAL_KEYS = {"Exposure2012", "SharpenRadius"}
SETTING_RANGES = {"Exposure2012": (-5, 5), "Temperature": (2000, 50000), "Tint": (-150, 150), "Sharpness": (0, 150), "SharpenRadius": (0.5, 3.0)}
KNOWN_KEYS = set(ps.STYLE_KEYS) | {"Temperature", "Tint"}


# --------------------------------------------------------------------------- output


def dump(obj):
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False)


def ok(obj):
    print(dump(obj))
    return 0


def fail(obj, code=1):
    print(dump(obj), file=sys.stderr)
    return code


# --------------------------------------------------------------------------- ExtendScript

JSX_PRELUDE = r"""
function J(v) {
  if (v === null || v === undefined) return "null";
  var t = typeof v;
  if (t === "number") return isFinite(v) ? String(v) : "null";
  if (t === "boolean") return String(v);
  if (t === "string") return '"' + v.replace(/\\/g, "\\\\").replace(/"/g, '\\"').replace(/\r/g, "\\r").replace(/\n/g, "\\n").replace(/\t/g, "\\t") + '"';
  if (v instanceof Array) { var a = []; for (var i = 0; i < v.length; i++) a.push(J(v[i])); return "[" + a.join(",") + "]"; }
  var o = []; for (var k in v) if (v.hasOwnProperty(k)) o.push(J(k) + ":" + J(v[k]));
  return "{" + o.join(",") + "}";
}
function FAIL(code, msg) { throw {flueCode: code, message: msg}; }
function NEEDDOC() { if (app.documents.length === 0) FAIL("NO_DOCUMENT", "No document is open in Photoshop."); return app.activeDocument; }
function MEANLUM(doc) {
  try {
    var h = doc.histogram, s = 0, n = 0;
    for (var i = 0; i < 256; i++) { s += i * h[i]; n += h[i]; }
    return n ? Math.round(s / n * 100) / 100 : null;
  } catch (e) { return null; }
}
function RUN(body) {
  try { return J(body()); }
  catch (e) { return J({ok: false, code: e.flueCode || "EXTENDSCRIPT_ERROR", error: String(e.message || e)}); }
}
"""


def jsx_literal(value):
    """A JS literal for a Python str / number / bool / None / list / dict."""
    return json.dumps(value, ensure_ascii=False)


def jsx_path(path):
    return jsx_literal(Path(path).expanduser().resolve().as_posix())


def build_ctx():
    return JSX_PRELUDE + """
RUN(function () {
  var r = {ok: true, app: app.name, version: app.version, documents: app.documents.length, doc: null};
  if (app.documents.length) {
    var d = app.activeDocument, path = null;
    try { path = d.fullName.fsName; } catch (e) {}
    var layer = d.activeLayer;
    r.doc = {name: d.name, path: path, w: d.width.as("px"), h: d.height.as("px"), mode: String(d.mode).replace("DocumentMode.", ""),
             bits: String(d.bitsPerChannel).replace("BitsPerChannelType.", ""), layers: d.layers.length, activeLayer: layer.name,
             activeLayerKind: String(layer.kind).replace("LayerKind.", ""), profile: (function () { try { return d.colorProfileName; } catch (e) { return null; } })(),
             meanLuminance: MEANLUM(d)};
  }
  return r;
});
"""


def build_open(path, keep_settings):
    return JSX_PRELUDE + f"""
RUN(function () {{
  var f = new File({jsx_path(path)});
  if (!f.exists) FAIL("NO_SUCH_FILE", "File not found: " + f.fsName);
  var isRaw = {jsx_literal(Path(path).suffix.lower() in RAW_EXTS)};
  if (isRaw) {{
    var o = new CameraRAWOpenOptions();
    o.settings = {"CameraRAWSettingsType.CUSTOM" if keep_settings else "CameraRAWSettingsType.CAMERA"};
    app.open(f, o);
  }} else {{
    app.open(f);
  }}
  var d = app.activeDocument;
  return {{ok: true, doc: d.name, w: d.width.as("px"), h: d.height.as("px"), raw: isRaw}};
}});
"""


def build_acr(settings, smart):
    entries = []
    for key, value in settings.items():
        if key == "CameraProfile":
            entries.append(f"d.putString(stringIDToTypeID({jsx_literal(desc_key(key))}), {jsx_literal(str(value))});")
        elif key in DECIMAL_KEYS:
            entries.append(f"d.putDouble(stringIDToTypeID({jsx_literal(desc_key(key))}), {float(value)});")
        else:
            entries.append(f"d.putInteger(stringIDToTypeID({jsx_literal(desc_key(key))}), {int(round(float(value)))});")
    body = "\n    ".join(entries)
    return JSX_PRELUDE + f"""
var FLUE_RESULT = null;
function FLUE_ACR() {{
  var doc = app.activeDocument;
  var before = MEANLUM(doc);
  var converted = false;
  if ({jsx_literal(bool(smart))} && doc.activeLayer.kind !== LayerKind.SMARTOBJECT) {{
    executeAction(stringIDToTypeID("newPlacedLayer"), undefined, DialogModes.NO);
    converted = true;
  }}
  var d = new ActionDescriptor();
    {body}
  executeAction(stringIDToTypeID("Adobe Camera Raw Filter"), d, DialogModes.NO);
  var after = MEANLUM(doc);
  FLUE_RESULT = {{ok: true, applied: {len(settings)}, smartObject: doc.activeLayer.kind === LayerKind.SMARTOBJECT, converted: converted,
                 meanBefore: before, meanAfter: after, layer: doc.activeLayer.name}};
}}
RUN(function () {{
  var doc = NEEDDOC();
  doc.suspendHistory("Flue: Camera Raw", "FLUE_ACR()");
  return FLUE_RESULT;
}});
"""


def build_shot(path, maxpx):
    return JSX_PRELUDE + f"""
RUN(function () {{
  var src = NEEDDOC();
  var dup = src.duplicate("Flue preview", true);
  try {{
    var w = dup.width.as("px"), h = dup.height.as("px"), m = {int(maxpx)};
    if (Math.max(w, h) > m) {{
      var k = m / Math.max(w, h);
      dup.resizeImage(UnitValue(Math.round(w * k), "px"), UnitValue(Math.round(h * k), "px"), null, ResampleMethod.BICUBIC);
    }}
    if (dup.bitsPerChannel !== BitsPerChannelType.EIGHT) dup.bitsPerChannel = BitsPerChannelType.EIGHT;
    var f = new File({jsx_path(path)});
    f.parent.create();
    var o = new JPEGSaveOptions(); o.quality = 8; o.embedColorProfile = true;
    dup.saveAs(f, o, true, Extension.LOWERCASE);
    var out = {{ok: true, path: f.fsName, w: dup.width.as("px"), h: dup.height.as("px")}};
  }} finally {{
    dup.close(SaveOptions.DONOTSAVECHANGES);
    app.activeDocument = src;
  }}
  return out;
}});
"""


def build_save_as(path, fmt):
    options = {
        "psd": "var o = new PhotoshopSaveOptions(); o.layers = true; o.embedColorProfile = true;",
        "tiff": "var o = new TiffSaveOptions(); o.layers = true; o.imageCompression = TIFFEncoding.NONE; o.embedColorProfile = true;",
        "jpeg": "var o = new JPEGSaveOptions(); o.quality = 11; o.embedColorProfile = true;",
    }[fmt]
    return JSX_PRELUDE + f"""
RUN(function () {{
  var doc = NEEDDOC();
  var f = new File({jsx_path(path)});
  if (f.exists) FAIL("FILE_EXISTS", "Refusing to overwrite " + f.fsName);
  f.parent.create();
  {options}
  doc.saveAs(f, o, true, Extension.LOWERCASE);
  return {{ok: true, path: f.fsName, format: {jsx_literal(fmt)}}};
}});
"""


def desc_key(name):
    """Camera Raw filter descriptor keys are the develop setting names with a lower-case first letter."""
    return name[0].lower() + name[1:]


# --------------------------------------------------------------------------- running ExtendScript


def photoshop_bridge():
    return os.environ.get("FLUE_PHOTOSHOP_BRIDGE") or str(HERE / "photoshop_bridge.py")


def run_jsx(script, timeout):
    """Send ExtendScript through the Photoshop bridge. Returns the script's own result dict, or a failure dict."""
    proc = subprocess.run([sys.executable, photoshop_bridge(), "--stdin", "--timeout", str(int(timeout))], input=script,
                          capture_output=True, text=True, timeout=timeout + 30)
    stream = proc.stdout if proc.returncode == 0 else proc.stderr
    try:
        envelope = json.loads(stream.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {"ok": False, "code": "BRIDGE_ERROR", "error": (proc.stderr or proc.stdout or "no output from the Photoshop bridge").strip()[:600]}
    if not envelope.get("ok", False):
        envelope.setdefault("code", "PHOTOSHOP_UNREACHABLE")
        return envelope
    result = envelope.get("result")
    if isinstance(result, dict):
        return result
    return {"ok": False, "code": "BAD_RESULT", "error": f"Photoshop returned {result!r}"}


# --------------------------------------------------------------------------- settings


def parse_settings(items):
    settings = {}
    for item in items:
        key, sep, raw = item.partition("=")
        if not sep or not key:
            raise ValueError(f"Expected Key=value, got {item!r}.")
        if key not in KNOWN_KEYS and key != "CameraProfile":
            raise ValueError(f"Unknown Camera Raw setting {key!r}. Known: Exposure2012, Contrast2012, Highlights2012, Shadows2012, Whites2012, Blacks2012, "
                             "Texture, Clarity2012, Dehaze, Vibrance, Saturation, Temperature, Tint, HueAdjustment<Colour>, SaturationAdjustment<Colour>, "
                             "LuminanceAdjustment<Colour>, SplitToning*, ColorGrade*, Sharpness, PostCropVignette*, Grain*, CameraProfile.")
        if key == "CameraProfile":
            settings[key] = raw
            continue
        try:
            value = float(raw)
        except ValueError:
            raise ValueError(f"{key} needs a number, got {raw!r}.")
        lo, hi = SETTING_RANGES.get(key, (-100, 100) if key in ps.EDIT_KEYS or key in ps.STYLE_GROUPS["effects"] else (None, None))
        if lo is not None and not lo <= value <= hi:
            raise ValueError(f"{key}={raw} is outside {lo}..{hi}.")
        settings[key] = value
    if not settings:
        raise ValueError("Needs at least one Key=value, e.g. Exposure2012=0.3")
    return settings


def acr_warning(settings, res):
    before, after = res.get("meanBefore"), res.get("meanAfter")
    moves_light = any(k in settings and settings[k] != 0 for k in ("Exposure2012", "Contrast2012", "Highlights2012", "Shadows2012", "Whites2012", "Blacks2012"))
    if moves_light and before is not None and after is not None and abs(after - before) < 0.05:
        return ("Camera Raw reported success but the image brightness did not change. Look at `shot`; if the edit is missing, "
                "the filter may not have applied in this Photoshop version. Check with Filter > Camera Raw Filter.")
    return None


def adjust_warning(settings, res):
    before, after = res.get("meanBefore"), res.get("meanAfter")
    if res.get("replaced"):
        # "before" was measured with the earlier Flue layers still in place, so an unchanged mean only means the same settings were applied again.
        res["note"] = (f"Replaced {res['replaced']} earlier Flue layer(s); meanBefore includes them. "
                       "To compare with the untouched photo, run `adjust --clear` first or look at `shot`.")
        return None
    moves_light = any(settings.get(k, 0) for k in ("Exposure2012", "Contrast2012", "Highlights2012", "Shadows2012", "Whites2012", "Blacks2012"))
    if moves_light and res.get("layers") and before is not None and after is not None and abs(after - before) < 0.05:
        return "The layers were added but the brightness did not change. Check the Layers panel and run `shot` to look at the result."
    return None


def run_adjust(settings, replace, timeout):
    layer_plan = adj.plan(settings)
    if not layer_plan["layers"]:
        return {"ok": False, "code": "NOTHING_TO_APPLY", "unsupported": layer_plan["unsupported"],
                "error": "None of these settings can be applied as adjustment layers. Supported: " + ", ".join(adj.SUPPORTED) + "."}
    res = run_jsx(adj.build_adjust(layer_plan, replace, jsx_literal, JSX_PRELUDE), timeout)
    if res.get("ok"):
        res["unsupported"] = layer_plan["unsupported"]
        warning = adjust_warning(settings, res)
        if warning:
            res["warning"] = warning
    return res


# --------------------------------------------------------------------------- style learning (XMP)

CRS_ATTR = re.compile(r'crs:([A-Za-z0-9]+)\s*=\s*"([^"]*)"')
CRS_ELEM = re.compile(r"<crs:([A-Za-z0-9]+)>([^<]*)</crs:\1>")
RATING = re.compile(r'xmp:Rating\s*=\s*"(-?\d)"|<xmp:Rating>(-?\d)</xmp:Rating>')
MAX_SCAN_BYTES = 8 << 20


def read_xmp(path):
    """The first XMP packet of a file that carries Camera Raw settings, or None."""
    path = Path(path)
    try:
        size = path.stat().st_size
        if size == 0:
            return None
        with open(path, "rb") as handle:
            if path.suffix.lower() == ".xmp":
                return handle.read(MAX_SCAN_BYTES).decode("utf-8", "replace")
            with mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as mm:
                start = mm.find(b"<x:xmpmeta")
                while start != -1:
                    end = mm.find(b"</x:xmpmeta>", start)
                    if end == -1:
                        return None
                    packet = mm[start:end + 12].decode("utf-8", "replace")
                    if "crs:" in packet:
                        return packet
                    start = mm.find(b"<x:xmpmeta", end)
    except (OSError, ValueError):
        return None
    return None


def parse_crs(packet):
    """Camera Raw settings from an XMP packet: ({numeric}, {strings}, rating or None)."""
    raw = {}
    for name, value in CRS_ATTR.findall(packet):
        raw.setdefault(name, value)
    for name, value in CRS_ELEM.findall(packet):
        raw.setdefault(name, value.strip())
    numbers, strings = {}, {}
    for name, value in raw.items():
        try:
            numbers[name] = float(value.replace("+", ""))
        except ValueError:
            strings[name] = value
    m = RATING.search(packet)
    rating = int(m.group(1) or m.group(2)) if m else None
    return numbers, strings, rating


def is_edited(numbers):
    return any(numbers.get(k, 0) != 0 for k in ps.EDIT_KEYS)


def candidate_files(sources):
    """Sidecars and image files that can carry settings. Raw files are skipped: their .xmp sidecar is the record."""
    files = []
    for source in sources:
        path = Path(source).expanduser()
        if path.is_dir():
            found = [p for p in path.rglob("*") if p.is_file() and not p.name.startswith(".") and p.suffix.lower() in XMP_BEARING_EXTS | {".xmp"}]
        elif path.is_file():
            found = [path]
        else:
            raise ValueError(f"Not found: {path}")
        files.extend(found)
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return files


def collect_rows(files, min_rating, limit):
    rows, scanned, skipped = [], 0, {"no_settings": 0, "unedited": 0, "low_rating": 0}
    for path in files:
        if len(rows) >= limit:
            break
        scanned += 1
        packet = read_xmp(path)
        if not packet:
            skipped["no_settings"] += 1
            continue
        numbers, strings, rating = parse_crs(packet)
        if not numbers:
            skipped["no_settings"] += 1
            continue
        if not is_edited(numbers):
            skipped["unedited"] += 1
            continue
        if min_rating and (rating or 0) < min_rating:
            skipped["low_rating"] += 1
            continue
        vals = [numbers.get(k, 0 if k in ps.EDIT_KEYS else None) for k in ps.STYLE_KEYS]
        strs = [strings.get(k) for k in ps.STYLE_STRING_KEYS]
        rows.append([vals, [s.lower() if s in ("True", "False") else s for s in strs]])
    return rows, scanned, skipped


def cmd_style_learn(args):
    files = candidate_files(args.sources)
    rows, scanned, skipped = collect_rows(files, args.min_rating, args.max_photos)
    if not rows:
        return fail({"ok": False, "code": "NO_EDITED_PHOTOS", "error": "No edited photos with Camera Raw settings were found.", "scanned": scanned, "skipped": skipped,
                     "hint": "Point at a folder of finished edits: raw files with .xmp sidecars from Lightroom or Camera Raw, or DNG/JPEG/TIFF files that still carry "
                             "develop settings in their XMP. Lower --min-rating (0 = any edited photo) if ratings are missing. Photoshop layer edits are not readable this way."})
    stats, strings = ps.aggregate(list(ps.STYLE_KEYS), list(ps.STYLE_STRING_KEYS), rows)
    profile = {
        "name": args.name,
        "learnedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "source": {"kind": "xmp", "paths": [str(Path(s).expanduser()) for s in args.sources], "minRating": args.min_rating, "photosUsed": len(rows), "photosScanned": scanned},
        "summary": ps.describe(stats, strings, len(rows)),
        "keys": stats,
        "strings": strings,
        "notes": [],
    }
    path = ps.style_path(args.name)
    ps.save_style(profile, path)
    return ok({"ok": True, "profile": args.name, "file": str(path), "photosUsed": len(rows), "scanned": scanned, "skipped": skipped, "summary": profile["summary"]})


def cmd_style_show(args):
    profile, path = ps.load_style(args.name)
    view = dict(profile)
    if not args.full:
        view.pop("keys", None)
    view["file"] = str(path)
    return ok({"ok": True, **view})


def cmd_style_note(args):
    profile, path = ps.load_style(args.name)
    profile.setdefault("notes", []).append(args.text)
    ps.save_style(profile, path)
    return ok({"ok": True, "notes": profile["notes"]})


def cmd_style_apply(args):
    if not 0 <= args.strength <= 1:
        raise ValueError("--strength must be between 0 and 1.")
    profile, _ = ps.load_style(args.name)
    only = [g.strip() for g in args.only.split(",") if g.strip()] if args.only else None
    settings = ps.style_settings(profile, args.strength, args.with_exposure, only)
    if not settings:
        return fail({"ok": False, "code": "EMPTY_STYLE", "error": "The profile has nothing to apply for these groups."})
    if args.dry_run:
        out = {"ok": True, "dryRun": True, "engine": args.engine, "settings": settings, "notes": profile.get("notes", [])}
        if args.engine == "adjust":
            layer_plan = adj.plan(settings)
            out["layers"] = [layer["name"] for layer in layer_plan["layers"]]
            out["unsupported"] = layer_plan["unsupported"]
        return ok(out)
    if args.engine == "adjust":
        res = run_adjust(settings, not args.stack, args.timeout)
        if not res.get("ok"):
            return fail(res)
        res["settings"] = settings
    else:
        res = run_jsx(build_acr(settings, not args.no_smart), args.timeout)
        if not res.get("ok"):
            return fail(res)
        warning = acr_warning(settings, res)
        if warning:
            res["warning"] = warning
    res["style"] = args.name
    res["engine"] = args.engine
    res["notes"] = profile.get("notes", [])
    return ok(res)


def cmd_style(args):
    return {"learn": cmd_style_learn, "show": cmd_style_show, "apply": cmd_style_apply, "note": cmd_style_note}[args.style_cmd](args)


# --------------------------------------------------------------------------- args


def common():
    p = argparse.ArgumentParser(add_help=False)
    p.add_argument("--timeout", type=float, default=120, help="Seconds to wait for Photoshop (default 120).")
    return p


def build_parser():
    c = common()
    parser = argparse.ArgumentParser(prog="camera_raw_bridge.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("ctx", parents=[c], help="Photoshop version and the active document (read-only).")
    p = sub.add_parser("open", parents=[c], help="Open a photo. Raw files open with Camera Raw defaults, without the dialog.")
    p.add_argument("file")
    p.add_argument("--keep-settings", action="store_true", help="For raw files: use the settings stored with the file instead of Camera Raw defaults.")
    p = sub.add_parser("adjust", parents=[c], help="adjust Key=value ...  Apply Camera Raw style settings as Photoshop adjustment layers (non-destructive; works on any version).")
    p.add_argument("items", nargs="*", metavar="Key=value")
    p.add_argument("--stack", action="store_true", help="Keep the Flue layers from an earlier call instead of replacing them.")
    p.add_argument("--clear", action="store_true", help="Remove the Flue adjustment layers and do nothing else.")
    p = sub.add_parser("crop", parents=[c], help="Crop and/or straighten the open document in one undoable step (the file on disk is never touched).")
    p.add_argument("--ratio", help="W:H such as 4:5, 3:2, 16:9, or 'original'. Crops to the largest such frame.")
    p.add_argument("--focus", help="X,Y fractions of the image where the frame is centred (default 0.5,0.5). The frame is kept inside the picture.")
    p.add_argument("--zoom", type=float, default=1.0, help="Tighten the frame by this factor, 1 to 4 (default 1).")
    p.add_argument("--box", help="L,T,R,B as fractions of the picture, instead of --ratio/--focus/--zoom.")
    p.add_argument("--keep", action="append", metavar="L,T,R,B", help="Repeatable. An area (fractions of the ORIGINAL picture) the crop must keep whole, e.g. around each person. If the crop would cut into it, nothing is changed and the command fails with CROP_CUTS_SUBJECT.")
    p.add_argument("--straighten", type=float, default=0.0, help="Rotate clockwise by this many degrees (negative = anticlockwise) and trim the empty corners.")
    p = sub.add_parser("grade", parents=[c], help="Colour grade with a Color Balance adjustment layer (non-destructive).")
    p.add_argument("--warmth", type=float, default=0.0, help="-100 (cooler) to 100 (warmer).")
    p.add_argument("--tint", type=float, default=0.0, help="-100 (greener) to 100 (more magenta).")
    p.add_argument("--shadows", help="R,G,B shifts from -100 to 100, e.g. 0,0,8 adds blue to the shadows.")
    p.add_argument("--midtones", help="R,G,B shifts from -100 to 100.")
    p.add_argument("--highlights", help="R,G,B shifts from -100 to 100.")
    p.add_argument("--stack", action="store_true", help="Keep an earlier Flue Grade layer instead of replacing it.")
    p = sub.add_parser("skin", parents=[c], help="Gentle skin-tone correction: a Hue/Saturation layer limited to red/yellow tones, masked to the faces you give with --region.")
    p.add_argument("--region", action="append", metavar="L,T,R,B", help="Repeatable. A face (or skin area) as fractions of the current picture. Without it the change applies to every red/yellow tone.")
    p.add_argument("--hue", type=float, default=0.0, help="-15 to 15 (negative = redder, positive = yellower).")
    p.add_argument("--saturation", type=float, default=0.0, help="-25 to 25.")
    p.add_argument("--lightness", type=float, default=0.0, help="-15 to 15.")
    p.add_argument("--stack", action="store_true", help="Keep an earlier Flue Skin layer instead of replacing it.")
    p = sub.add_parser("face", parents=[c], help="Lift (or lower) the exposure of faces only, on a masked Exposure layer \"Flue Face\". Subtle: up to 0.7 stops.")
    p.add_argument("--region", action="append", metavar="L,T,R,B", required=True, help="Repeatable, required. A face as fractions of the current picture.")
    p.add_argument("--lift", type=float, required=True, help="Stops, e.g. 0.3. Positive brightens the faces.")
    p.add_argument("--stack", action="store_true", help="Keep an earlier Flue Face layer instead of replacing it.")
    p = sub.add_parser("background", parents=[c], help="Darken everything except the people, on a masked Exposure layer \"Flue Background\". Subtle: up to 1 stop.")
    p.add_argument("--region", action="append", metavar="L,T,R,B", required=True, help="Repeatable, required. A person or group (head to feet) to keep out of the darkening.")
    p.add_argument("--darken", type=float, required=True, help="Stops, above 0 (0.2 to 0.5 is usual).")
    p.add_argument("--stack", action="store_true", help="Keep an earlier Flue Background layer instead of replacing it.")
    p = sub.add_parser("sharpen", parents=[c], help="Output sharpening on a stamped copy of the visible image. Run it last, after adjust / grade / crop.")
    p.add_argument("--strength", choices=sorted(fin.SHARPEN_PRESETS), default="medium")
    p.add_argument("--amount", type=float, help="Unsharp Mask amount in percent (overrides the preset).")
    p.add_argument("--radius", type=float, help="Radius in pixels (default: preset scaled to the picture size).")
    p.add_argument("--threshold", type=float, help="Threshold, 0 to 255.")
    p = sub.add_parser("batch", parents=[c], help="Edit a whole folder into COPIES with a recipe (adjust, grade, sharpen; per-photo exposure). Originals are never written; finished photos are skipped on a re-run.")
    p.add_argument("--source", required=True, help="Folder with the photos.")
    p.add_argument("--out", required=True, help="Folder for the edited copies (created if missing).")
    p.add_argument("--recipe", required=True, help="Recipe JSON file; see batch.py.")
    p.add_argument("--suffix", default="_v2", help="Added to each file name before .jpg (default _v2).")
    p.add_argument("--ext", default=",".join(batch_mod.DEFAULT_EXTS), help="File types to edit, comma separated (default jpg,jpeg).")
    p.add_argument("--recursive", action="store_true", help="Include sub-folders (the output folder is always skipped).")
    p.add_argument("--limit", type=int, default=0, help="Edit at most this many photos in this run (0 = all).")
    p.add_argument("--dry-run", action="store_true", help="List what would be edited and do nothing.")
    p.add_argument("--report", help="Write a full JSON report to this new file.")
    p = sub.add_parser("acr", parents=[c], help="acr Key=value ...  Apply Camera Raw settings to the active layer as a smart filter. Experimental: Photoshop 28.0.1 ignores it.")
    p.add_argument("items", nargs="+", metavar="Key=value")
    p.add_argument("--no-smart", action="store_true", help="Do not convert the layer to a Smart Object first (the filter is then destructive).")
    p = sub.add_parser("shot", parents=[c], help="Write a JPEG preview of the active document (a duplicate is used; the document is untouched).")
    p.add_argument("-o", "--out")
    p.add_argument("--maxpx", type=int, default=1024)
    p = sub.add_parser("save-as", parents=[c], help="Save a COPY of the active document to a new file. Never overwrites.")
    p.add_argument("file")
    p.add_argument("--format", choices=sorted(SAVE_FORMATS), help="Default: from the file extension.")
    p = sub.add_parser("style", help="Learn, show and apply the user's editing style (shared with the Lightroom bridge).")
    ss = p.add_subparsers(dest="style_cmd", required=True)
    q = ss.add_parser("learn", help="Learn from XMP develop settings in files the user already edited.")
    q.add_argument("sources", nargs="+", help="Folders or files: .xmp sidecars, DNG / JPEG / TIFF / PSD that carry develop settings.")
    q.add_argument("--min-rating", type=int, default=0, help="Only photos rated at least this (default 0 = any edited photo).")
    q.add_argument("--max-photos", type=int, default=400)
    q.add_argument("--name", default="default")
    q = ss.add_parser("show", help="Print the learned profile.")
    q.add_argument("--name", default="default")
    q.add_argument("--full", action="store_true")
    q = ss.add_parser("apply", parents=[c], help="Apply the profile to the open photo (default: as adjustment layers).")
    q.add_argument("--engine", choices=("adjust", "acr"), default="adjust", help="adjust = adjustment layers (default, works everywhere); acr = Camera Raw smart filter (experimental).")
    q.add_argument("--stack", action="store_true", help="With --engine adjust: keep earlier Flue layers instead of replacing them.")
    q.add_argument("--name", default="default")
    q.add_argument("--strength", type=float, default=1.0)
    q.add_argument("--with-exposure", action="store_true")
    q.add_argument("--only", help="Comma separated groups: tone,presence,hsl,grading,detail,effects.")
    q.add_argument("--no-smart", action="store_true")
    q.add_argument("--dry-run", action="store_true")
    q = ss.add_parser("note", help="Add a free-text rule to the profile.")
    q.add_argument("text")
    q.add_argument("--name", default="default")
    p = sub.add_parser("eval", parents=[c], help="Run raw ExtendScript (helpers J, FAIL, NEEDDOC, MEANLUM, RUN available when you wrap it in RUN(function(){...})).")
    p.add_argument("code", nargs="?")
    p.add_argument("--stdin", action="store_true")
    p.add_argument("--file")
    return parser


def read_text(args):
    if args.stdin:
        return sys.stdin.read()
    if args.file:
        return Path(args.file).read_text(encoding="utf-8-sig")
    if args.code:
        return args.code
    raise ValueError("No input. Use --stdin, --file, or pass it as an argument.")


def default_shot_path():
    folder = Path(tempfile.gettempdir()) / "flue-photoshop"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"shot-{int(time.time() * 1000)}.jpg"


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        if not argv or argv[0] in ("-h", "--help") or argv[0] not in COMMANDS:
            build_parser().print_help()
            return 0 if argv and argv[0] in ("-h", "--help") else 2
        args = build_parser().parse_args(argv)
        if args.cmd == "style":
            return cmd_style(args)
        if args.cmd == "ctx":
            res = run_jsx(build_ctx(), args.timeout)
        elif args.cmd == "open":
            res = run_jsx(build_open(args.file, args.keep_settings), args.timeout)
        elif args.cmd == "adjust":
            if args.clear:
                res = run_jsx(adj.build_clear(JSX_PRELUDE, jsx_literal), args.timeout)
            else:
                res = run_adjust(parse_settings(args.items), not args.stack, args.timeout)
        elif args.cmd == "crop":
            plan = fin.crop_plan(fin.parse_ratio(args.ratio), fin.parse_pair(args.focus, "focus") if args.focus else None, args.zoom,
                                 fin.parse_box(args.box) if args.box else None, args.straighten, fin.parse_keep(args.keep))
            res = run_jsx(fin.build_crop(plan, JSX_PRELUDE, jsx_literal), args.timeout)
            if res.get("ok") and plan["warnings"]:
                res["warnings"] = plan["warnings"]
        elif args.cmd == "grade":
            grade = fin.grade_plan(args.warmth, args.tint, args.shadows, args.midtones, args.highlights)
            res = run_jsx(fin.build_grade(grade, not args.stack, JSX_PRELUDE, jsx_literal), args.timeout)
            if res.get("ok"):
                res["grade"] = grade
        elif args.cmd == "skin":
            plan = fin.skin_plan(args.hue, args.saturation, args.lightness, fin.parse_regions(args.region))
            res = run_jsx(fin.build_skin(plan, not args.stack, JSX_PRELUDE, jsx_literal), args.timeout)
            if res.get("ok") and plan["warnings"]:
                res["warnings"] = plan["warnings"]
        elif args.cmd == "face":
            plan = fin.face_plan(args.lift, fin.parse_regions(args.region))
            res = run_jsx(fin.build_face(plan, not args.stack, JSX_PRELUDE, jsx_literal), args.timeout)
        elif args.cmd == "background":
            plan = fin.background_plan(args.darken, fin.parse_regions(args.region))
            res = run_jsx(fin.build_background(plan, not args.stack, JSX_PRELUDE, jsx_literal), args.timeout)
        elif args.cmd == "sharpen":
            plan = fin.sharpen_plan(args.strength, args.amount, args.radius, args.threshold)
            res = run_jsx(fin.build_sharpen(plan, JSX_PRELUDE, jsx_literal), args.timeout)
        elif args.cmd == "batch":
            summary, batch_ok = batch_mod.run(sys.modules[__name__], ps, args)
            return ok(summary) if batch_ok else fail(summary)
        elif args.cmd == "acr":
            settings = parse_settings(args.items)
            res = run_jsx(build_acr(settings, not args.no_smart), args.timeout)
            if res.get("ok"):
                warning = acr_warning(settings, res)
                if warning:
                    res["warning"] = warning
        elif args.cmd == "shot":
            out = Path(args.out).expanduser() if args.out else default_shot_path()
            res = run_jsx(build_shot(out, args.maxpx), args.timeout)
        elif args.cmd == "save-as":
            target = Path(args.file).expanduser()
            fmt = args.format or next((k for k, ext in (("psd", ".psd"), ("tiff", ".tif"), ("tiff", ".tiff"), ("jpeg", ".jpg"), ("jpeg", ".jpeg")) if target.suffix.lower() == ext), None)
            if fmt is None:
                raise ValueError("Cannot tell the format from the file name; pass --format psd|tiff|jpeg.")
            fmt = "tiff" if fmt == "tif" else "jpeg" if fmt == "jpg" else fmt
            if target.exists():
                raise ValueError(f"Refusing to overwrite {target}.")
            res = run_jsx(build_save_as(target, fmt), args.timeout)
        else:  # eval
            res = run_jsx(read_text(args), args.timeout)
        return ok(res) if res.get("ok") else fail(res)
    except subprocess.TimeoutExpired:
        return fail({"ok": False, "code": "TIMEOUT", "error": "Photoshop did not answer in time. It may be showing a dialog; check Photoshop before retrying."})
    except (ValueError, OSError) as exc:
        return fail({"ok": False, "code": "BAD_INPUT", "error": str(exc)})


if __name__ == "__main__":
    raise SystemExit(main())

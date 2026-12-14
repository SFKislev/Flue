#!/usr/bin/env python3
"""Flue bridge for Adobe Lightroom Classic.

    agent shell -> lightroom_bridge.py -> local daemon <- (poll) Flue Bridge plugin -> Lightroom SDK (Lua)

Same contract as every Flue adapter: input via argv, --stdin or --file; JSON on stdout on success; JSON on
stderr and a non-zero exit on failure. Compact subcommands (ctx, find, get, dev, meta, preset, shot, export,
import, style) keep outputs small; raw Lua still works with `eval --stdin`, and JSON jobs
(`{"op":"ctx"}`) work with plain `--stdin`.
"""

import argparse
import json
import os
import re
import statistics
import sys
import time
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from bridges import polling_bridge as pb  # noqa: E402
from bridges.local_http_bridge import default_session_file  # noqa: E402

APP = "Lightroom"
SESSION = "lightroom"
DEFAULT_PORT = 47822  # Figma's daemon owns 47821
PLUGIN_DIR = Path(__file__).resolve().parent / "plugin" / "FlueBridge.lrdevplugin"
COMMANDS = ("ctx", "find", "get", "dev", "meta", "presets", "preset", "shot", "export", "import", "style",
            "eval", "pair", "status", "stop", "plugin", "setport")
GROUP_NAMES = "basic|tone|presence|wb|hsl|grading|detail|effects|crop|color|all"
PICKS = {"pick": 1, "p": 1, "none": 0, "unflagged": 0, "u": 0, "reject": -1, "r": -1, "x": -1}

# Style learning / applying. Keys mirror the plugin's STYLE_KEYS (the plugin sends the list with the data).
NEVER_APPLY = {"Temperature", "Tint"}        # absolute, camera- and scene-specific
EXPOSURE_KEYS = {"Exposure2012"}              # scene-specific; only with --with-exposure
MIN_USED = 0.25                               # apply a key only if >=25% of the learned photos moved it off zero


# --------------------------------------------------------------------------- output


def dump(obj):
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False)


def ok(obj):
    print(dump(obj))
    return 0


def fail(obj, code=1):
    print(dump(obj), file=sys.stderr)
    return code


# --------------------------------------------------------------------------- args


def effective_port(explicit):
    """Port precedence: --port, env, an existing session file, then our own default (not Figma's)."""
    if explicit:
        return int(explicit)
    if os.environ.get("FLUE_BRIDGE_PORT") or os.environ.get("FLUE_LIGHTROOM_PORT"):
        return pb.resolve_port(SESSION)
    session = pb.read_session(SESSION)
    if session and isinstance(session.get("port"), int):
        return session["port"]
    return DEFAULT_PORT


def common():
    p = argparse.ArgumentParser(add_help=False)
    p.add_argument("--timeout", type=float, default=90, help="Seconds to wait for Lightroom (default 90).")
    p.add_argument("--target", help="Which Lightroom catalog (name fragment or client id) if several are connected.")
    p.add_argument("--max-chars", type=int, default=pb.DEFAULT_MAX_CHARS, help="Cap on result size; bigger results are saved to a file (0 = no cap).")
    p.add_argument("--port", type=int, help=f"Daemon port (default {DEFAULT_PORT}, or FLUE_LIGHTROOM_PORT).")
    return p


def csv(value):
    return [v.strip() for v in value.split(",") if v.strip()] if value else None


def drop_none(d):
    return {k: v for k, v in d.items() if v is not None and v is not False}


def parse_value(raw):
    try:
        return json.loads(raw)
    except ValueError:
        return raw


def looks_like_id(item):
    return "=" not in item


def split_items(items):
    """['id', 'key=val', ...] -> (ids, {key: val})."""
    ids, props = [], {}
    for item in items:
        if looks_like_id(item):
            ids.append(item)
        else:
            key, _, raw = item.partition("=")
            props[key] = parse_value(raw)
    return ids, props


def build_parser():
    c = common()
    parser = argparse.ArgumentParser(prog="lightroom_bridge.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd")

    sub.add_parser("ctx", parents=[c], help="Catalog, module, selection (read-only).")

    p = sub.add_parser("find", parents=[c], help="Find photos as compact rows.")
    p.add_argument("--scope", default="source", help="selected | source (default: selection or the current grid) | catalog | collection:NAME")
    p.add_argument("--min-rating", type=int)
    p.add_argument("--pick", choices=sorted(PICKS), help="pick | none | reject")
    p.add_argument("--label", help="Colour label: red, yellow, green, blue, purple, none.")
    p.add_argument("--keyword")
    p.add_argument("--name", help="Substring of the file name.")
    p.add_argument("--edited", action="store_true", help="Only photos that already have develop edits.")
    p.add_argument("--unedited", action="store_true", help="Only photos without develop edits.")
    p.add_argument("--limit", type=int, default=50)
    p.add_argument("--offset", type=int, default=0)

    p = sub.add_parser("get", parents=[c], help="Develop settings (and optional metadata) of photos. No ids = the selection.")
    p.add_argument("ids", nargs="*")
    p.add_argument("--keys", default="basic", help=f"{GROUP_NAMES}, or comma separated setting names (default basic).")
    p.add_argument("--meta", action="store_true", help="Add title/caption/keywords/camera/lens/exposure.")

    p = sub.add_parser("dev", parents=[c], help="dev [ID...] Key=value ...  Set develop settings (no ids = the selection). One undo step.")
    p.add_argument("items", nargs="+", metavar="id|Key=value")
    p.add_argument("--rel", action="store_true", help="Add the values to the current ones instead of replacing them.")

    p = sub.add_parser("meta", parents=[c], help="meta [ID...] --rating N --pick/--label/--title/--caption/--add-kw/--rm-kw/--collection")
    p.add_argument("ids", nargs="*")
    p.add_argument("--rating", type=int, choices=range(0, 6))
    p.add_argument("--pick", choices=sorted(PICKS))
    p.add_argument("--label")
    p.add_argument("--title")
    p.add_argument("--caption")
    p.add_argument("--add-kw", help="Comma separated keywords to add.")
    p.add_argument("--rm-kw", help="Comma separated keywords to remove.")
    p.add_argument("--collection", help="Add to this collection (created if missing).")

    sub.add_parser("presets", parents=[c], help="List develop presets by folder.")

    p = sub.add_parser("preset", parents=[c], help="preset NAME [ID...]  Apply a develop preset (no ids = the selection).")
    p.add_argument("name")
    p.add_argument("ids", nargs="*")

    p = sub.add_parser("shot", parents=[c], help="Write a JPEG preview of one photo (current edits) and return its path.")
    p.add_argument("id", nargs="?")
    p.add_argument("--maxpx", type=int, default=1024)
    p.add_argument("-o", "--out")

    p = sub.add_parser("export", parents=[c], help="Render photos with their edits to a folder (e.g. a TIFF for Photoshop).")
    p.add_argument("ids", nargs="*")
    p.add_argument("--dir", required=True)
    p.add_argument("--format", default="JPEG", help="JPEG | TIFF | PNG | DNG")
    p.add_argument("--quality", type=int, default=92)
    p.add_argument("--maxpx", type=int)
    p.add_argument("--colorspace", help="sRGB | AdobeRGB | ProPhotoRGB (default sRGB for JPEG, AdobeRGB otherwise)")
    p.add_argument("--bitdepth", type=int, choices=[8, 16])

    p = sub.add_parser("import", parents=[c], help="Add image files (e.g. a Photoshop result) to the catalog.")
    p.add_argument("files", nargs="+")
    p.add_argument("--collection")

    p = sub.add_parser("style", help="Learn, show and apply the user's editing style.")
    ss = p.add_subparsers(dest="style_cmd")
    q = ss.add_parser("learn", parents=[c], help="Learn the style from photos the user already edited and rated.")
    q.add_argument("--scope", default="catalog", help="catalog (default) | selected | source | collection:NAME")
    q.add_argument("--min-rating", type=int, default=4, help="Only photos rated at least this (default 4; 0 = any edited photo).")
    q.add_argument("--pick", choices=sorted(PICKS))
    q.add_argument("--max-photos", type=int, default=400)
    q.add_argument("--name", default="default", help="Profile name (several styles are allowed).")
    q = ss.add_parser("show", help="Print the learned profile.")
    q.add_argument("--name", default="default")
    q.add_argument("--full", action="store_true", help="Include per-key statistics.")
    q = ss.add_parser("apply", parents=[c], help="Apply the profile to photos (no ids = the selection).")
    q.add_argument("ids", nargs="*")
    q.add_argument("--name", default="default")
    q.add_argument("--strength", type=float, default=1.0, help="0..1 scales every value (default 1).")
    q.add_argument("--with-exposure", action="store_true", help="Also set Exposure to the user's typical value (off by default: exposure is scene-specific).")
    q.add_argument("--rel", action="store_true", help="Add to the photo's current values instead of replacing them.")
    q.add_argument("--only", help="Comma separated groups to apply: tone,presence,hsl,grading,detail,effects.")
    q.add_argument("--dry-run", action="store_true", help="Print the settings that would be applied; change nothing.")
    q = ss.add_parser("note", help="Add a free-text rule to the profile (e.g. 'never crush blacks').")
    q.add_argument("text")
    q.add_argument("--name", default="default")

    p = sub.add_parser("eval", parents=[c], help="Run a Lua body inside Lightroom (has catalog, json, targets(ids), write(name, fn)).")
    p.add_argument("code", nargs="?")
    p.add_argument("--stdin", action="store_true")
    p.add_argument("--file")

    p = sub.add_parser("pair", parents=[c], help="Approve the plugin that is waiting (normal first run), or print a one-time code.")
    p.add_argument("--approve", action="store_true")
    p.add_argument("--file", help="With --approve: only the waiting plugin whose catalog name contains this.")
    p.add_argument("--code", action="store_true")
    sub.add_parser("status", parents=[c], help="Daemon and plugin connection state.")
    sub.add_parser("stop", parents=[c], help="Stop the background daemon.")
    sub.add_parser("plugin", help="Print where the Lightroom plugin lives and how to add it.")
    p = sub.add_parser("setport", help="Change the daemon port in the plugin (then reload the plugin in Lightroom).")
    p.add_argument("port", type=int)
    return parser


def legacy_parser():
    p = argparse.ArgumentParser(prog="lightroom_bridge.py", parents=[common()], description="Flue contract: JSON job(s) or Lua via argv, --stdin or --file.")
    p.add_argument("code", nargs="?")
    p.add_argument("--stdin", action="store_true")
    p.add_argument("--file")
    return p


def read_text(args):
    if getattr(args, "stdin", False):
        return sys.stdin.read()
    if getattr(args, "file", None):
        with open(args.file, "r", encoding="utf-8-sig") as handle:
            return handle.read()
    if getattr(args, "code", None):
        return args.code
    raise ValueError("No input. Use --stdin, --file, or pass it as an argument.")


def jobs_from_text(text):
    """JSON job(s) if the text is one, otherwise a raw Lua script to eval."""
    if not text.strip():
        raise ValueError("Input is empty.")
    if text.lstrip()[:1] in ("{", "["):
        try:
            data = json.loads(text)
        except ValueError:
            data = None
        if isinstance(data, dict) and "op" in data:
            return [data]
        if isinstance(data, list) and data and all(isinstance(x, dict) and "op" in x for x in data):
            return data
    return [{"op": "eval", "code": text}]


# --------------------------------------------------------------------------- command -> job


def ids_or_none(ids):
    return list(ids) if ids else None


def jobs_from_args(args):
    cmd, extra = args.cmd, {}
    if cmd == "ctx":
        return [{"op": "ctx"}], extra
    if cmd == "find":
        if args.edited and args.unedited:
            raise ValueError("--edited and --unedited exclude each other.")
        job = drop_none({"op": "find", "scope": args.scope, "minRating": args.min_rating, "label": args.label, "keyword": args.keyword,
                         "name": args.name, "limit": args.limit, "offset": args.offset})
        if args.pick:
            job["pick"] = PICKS[args.pick]
        if args.edited:
            job["edited"] = True
        if args.unedited:
            job["edited"] = False
        return [job], extra
    if cmd == "get":
        keys = args.keys
        if "," in keys:
            keys = csv(keys)
        return [drop_none({"op": "get", "ids": ids_or_none(args.ids), "keys": keys, "meta": args.meta})], extra
    if cmd == "dev":
        ids, props = split_items(args.items)
        if not props:
            raise ValueError("dev needs at least one Key=value, e.g. Exposure2012=0.3")
        return [drop_none({"op": "dev", "ids": ids or None, "settings": props, "rel": args.rel})], extra
    if cmd == "meta":
        sets = {}
        if args.rating is not None:
            sets["rating"] = args.rating
        if args.pick:
            sets["pick"] = PICKS[args.pick]
        for key in ("label", "title", "caption", "collection"):
            if getattr(args, key) is not None:
                sets[key] = getattr(args, key)
        if args.add_kw:
            sets["addKeywords"] = csv(args.add_kw)
        if args.rm_kw:
            sets["removeKeywords"] = csv(args.rm_kw)
        if not sets:
            raise ValueError("meta needs at least one of --rating --pick --label --title --caption --add-kw --rm-kw --collection.")
        return [drop_none({"op": "meta", "ids": ids_or_none(args.ids), "set": sets})], extra
    if cmd == "presets":
        return [{"op": "presets"}], extra
    if cmd == "preset":
        return [drop_none({"op": "preset", "name": args.name, "ids": ids_or_none(args.ids)})], extra
    if cmd == "shot":
        if args.out:
            extra["out"] = str(Path(args.out).resolve())
        return [drop_none({"op": "shot", "id": args.id, "maxpx": args.maxpx})], extra
    if cmd == "export":
        return [drop_none({"op": "export", "ids": ids_or_none(args.ids), "dir": str(Path(args.dir).expanduser().resolve()), "format": args.format,
                           "quality": args.quality, "maxpx": args.maxpx, "colorspace": args.colorspace, "bitdepth": args.bitdepth})], extra
    if cmd == "import":
        files = [str(Path(f).expanduser().resolve()) for f in args.files]
        missing = [f for f in files if not Path(f).exists()]
        if missing:
            raise ValueError(f"File not found: {missing[0]}")
        return [drop_none({"op": "import", "files": files, "collection": args.collection})], extra
    if cmd == "eval":
        return [{"op": "eval", "code": read_text(args)}], extra
    raise ValueError(f"unhandled command {cmd}")


# --------------------------------------------------------------------------- running


def add_pending_hint(res, args):
    if res.get("code") not in ("PLUGIN_NOT_CONNECTED", "TIMEOUT"):
        return res
    try:
        waiting = pb.admin(APP, SESSION, "/status", port=args.port, method="GET").get("pending")
    except (pb.BridgeError, urllib.error.URLError, OSError):
        return res
    if waiting:
        res = dict(res, pending=waiting, hint="The Flue Bridge plugin is waiting for approval. Run `lightroom_bridge.py pair --approve`, then retry.")
    return res


def send(job, args, extra=None, max_chars=None):
    extra = extra or {}
    res = pb.run_job(APP, SESSION, job, port=args.port, timeout=args.timeout, client=args.target,
                     max_chars=args.max_chars if max_chars is None else max_chars, out=extra.get("out"))
    if not res.get("ok", False):
        res = add_pending_hint(res, args)
    return res


def run_jobs(jobs, args, extra):
    results = []
    for index, job in enumerate(jobs):
        res = send(job, args, extra)
        if not res.get("ok", False):
            if len(jobs) == 1:
                return fail(res)
            return fail({"ok": False, "failedAt": index, "results": results, "failure": res})
        results.append(res)
    if len(results) == 1:
        return ok(results[0])
    for r in results:
        r.pop("ok", None)
    return ok({"ok": True, "results": results})


# --------------------------------------------------------------------------- style


def style_path(name):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", name):
        raise ValueError("Profile names may only contain letters, digits, - and _.")
    return Path(default_session_file(SESSION)).parent / f"lightroom-style-{name}.json"


def load_style(name):
    path = style_path(name)
    try:
        return json.loads(path.read_text(encoding="utf-8")), path
    except FileNotFoundError:
        raise ValueError(f'No style profile "{name}". Learn one first: lightroom_bridge.py style learn --min-rating 4')


def save_style(profile, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(profile, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def percentile(sorted_vals, q):
    if not sorted_vals:
        return None
    pos = (len(sorted_vals) - 1) * q
    lo, hi = int(pos), min(int(pos) + 1, len(sorted_vals) - 1)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (pos - lo)


def aggregate(keys, string_keys, rows):
    """rows: [[values], [strings]] -> per-key stats and string histograms."""
    stats = {}
    for i, key in enumerate(keys):
        vals = sorted(r[0][i] for r in rows if i < len(r[0]) and isinstance(r[0][i], (int, float)))
        if not vals:
            continue
        stats[key] = {
            "median": round(statistics.median(vals), 2),
            "p25": round(percentile(vals, 0.25), 2),
            "p75": round(percentile(vals, 0.75), 2),
            "mean": round(statistics.fmean(vals), 2),
            "used": round(sum(1 for v in vals if v != 0) / len(vals), 2),
            "n": len(vals),
        }
    strings = {}
    for i, key in enumerate(string_keys):
        hist = {}
        for r in rows:
            v = r[1][i] if i < len(r[1]) else None
            if v is not None:
                hist[str(v)] = hist.get(str(v), 0) + 1
        if hist:
            strings[key] = dict(sorted(hist.items(), key=lambda kv: -kv[1])[:5])
    return stats, strings


def describe(stats, strings, n):
    """A few plain sentences an agent can reason with."""
    out = []

    def sig(key, lo):
        s = stats.get(key)
        return s if s and s["used"] >= MIN_USED and abs(s["median"]) >= lo else None

    def fmt(key, label, lo=5):
        s = sig(key, lo)
        if s:
            out.append(f"{label} {s['median']:+g} (usually {s['p25']:+g} to {s['p75']:+g})")

    fmt("Contrast2012", "Contrast")
    fmt("Highlights2012", "Highlights")
    fmt("Shadows2012", "Shadows")
    fmt("Whites2012", "Whites")
    fmt("Blacks2012", "Blacks")
    fmt("Texture", "Texture")
    fmt("Clarity2012", "Clarity")
    fmt("Dehaze", "Dehaze")
    fmt("Vibrance", "Vibrance")
    fmt("Saturation", "Saturation")
    fmt("PostCropVignetteAmount", "Vignette")
    fmt("GrainAmount", "Grain", 1)
    for color_key in [k for k in stats if k.startswith(("HueAdjustment", "SaturationAdjustment", "LuminanceAdjustment"))]:
        s = sig(color_key, 8)
        if s:
            kind = re.match(r"[A-Z][a-z]+", color_key).group(0)
            out.append(f"{kind} {color_key[len(kind) + len('Adjustment'):]} {s['median']:+g}")
    gray = strings.get("ConvertToGrayscale")
    if gray:
        total = sum(gray.values())
        if gray.get("true", 0) / total >= 0.5:
            out.append("mostly black and white")
    prof = strings.get("CameraProfile")
    if prof:
        top = next(iter(prof))
        out.append(f"camera profile mostly {top}")
    if not out:
        out.append("light-handed: no global setting moves far from zero")
    return out


def cmd_style_learn(args):
    scope_args = {"scope": args.scope, "limit": 100}
    if args.min_rating:
        scope_args["minRating"] = args.min_rating
    if args.pick:
        scope_args["pick"] = PICKS[args.pick]
    rows, keys, string_keys, offset, scanned = [], None, None, 0, 0
    while len(rows) < args.max_photos:
        res = send({"op": "styledump", "offset": offset, **scope_args}, args, max_chars=0)
        if not res.get("ok"):
            return fail(res)
        keys, string_keys, scanned = res["keys"], res["stringKeys"], res.get("scanned", scanned)
        rows.extend(res["rows"])
        offset += res.get("consumed", 0)
        if res.get("done") or not res.get("consumed"):
            break
    rows = rows[: args.max_photos]
    if not rows:
        return fail({"ok": False, "code": "NO_EDITED_PHOTOS", "error": "No edited photos matched.",
                     "hint": "Lower --min-rating (0 = any edited photo), widen --scope catalog, or pick a collection with --scope collection:NAME."})
    stats, strings = aggregate(keys, string_keys, rows)
    profile = {
        "name": args.name,
        "learnedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "source": {"scope": args.scope, "minRating": args.min_rating, "pick": args.pick, "photosUsed": len(rows), "photosScanned": scanned},
        "summary": describe(stats, strings, len(rows)),
        "keys": stats,
        "strings": strings,
        "notes": [],
    }
    path = style_path(args.name)
    save_style(profile, path)
    return ok({"ok": True, "profile": args.name, "file": str(path), "photosUsed": len(rows), "summary": profile["summary"]})


def cmd_style_show(args):
    profile, path = load_style(args.name)
    view = dict(profile)
    if not args.full:
        view.pop("keys", None)
    view["file"] = str(path)
    return ok({"ok": True, **view})


def cmd_style_note(args):
    profile, path = load_style(args.name)
    profile.setdefault("notes", []).append(args.text)
    save_style(profile, path)
    return ok({"ok": True, "notes": profile["notes"]})


STYLE_GROUPS = {
    "tone": ("Contrast2012", "Highlights2012", "Shadows2012", "Whites2012", "Blacks2012"),
    "presence": ("Texture", "Clarity2012", "Dehaze", "Vibrance", "Saturation"),
    "hsl": tuple(f"{kind}Adjustment{c}" for kind in ("Hue", "Saturation", "Luminance")
                 for c in ("Red", "Orange", "Yellow", "Green", "Aqua", "Blue", "Purple", "Magenta")),
    "grading": ("SplitToningShadowHue", "SplitToningShadowSaturation", "SplitToningHighlightHue", "SplitToningHighlightSaturation",
                "SplitToningBalance", "ColorGradeMidtoneHue", "ColorGradeMidtoneSat", "ColorGradeShadowLum", "ColorGradeMidtoneLum",
                "ColorGradeHighlightLum", "ColorGradeBlending", "ColorGradeGlobalHue", "ColorGradeGlobalSat", "ColorGradeGlobalLum"),
    "detail": ("Sharpness", "SharpenRadius", "SharpenDetail", "SharpenEdgeMasking", "LuminanceSmoothing",
               "ColorNoiseReduction"),
    "effects": ("PostCropVignetteAmount", "PostCropVignetteMidpoint", "PostCropVignetteFeather", "PostCropVignetteRoundness",
                "GrainAmount", "GrainSize", "GrainFrequency"),
}


def style_settings(profile, strength, with_exposure, only):
    groups = set(only) if only else set(STYLE_GROUPS)
    unknown = groups - set(STYLE_GROUPS)
    if unknown:
        raise ValueError(f"Unknown group(s): {', '.join(sorted(unknown))}. Choose from {', '.join(STYLE_GROUPS)}.")
    wanted = [k for g in STYLE_GROUPS if g in groups for k in STYLE_GROUPS[g]]
    if with_exposure:
        wanted.append("Exposure2012")
    settings = {}
    for key in wanted:
        s = profile["keys"].get(key)
        if not s or key in NEVER_APPLY or s["used"] < MIN_USED or s["median"] == 0:
            continue  # a median of 0 would only reset the photo's own value
        settings[key] = round(s["median"] * strength, 2)
    return settings


def cmd_style_apply(args):
    if not 0 <= args.strength <= 1:
        raise ValueError("--strength must be between 0 and 1.")
    profile, _ = load_style(args.name)
    settings = style_settings(profile, args.strength, args.with_exposure, csv(args.only))
    if not settings:
        return fail({"ok": False, "code": "EMPTY_STYLE", "error": "The profile has nothing to apply for these groups."})
    if args.dry_run:
        return ok({"ok": True, "dryRun": True, "settings": settings})
    res = send(drop_none({"op": "dev", "ids": ids_or_none(args.ids), "settings": settings, "rel": args.rel, "undoName": f"Flue: style {args.name}"}), args)
    if not res.get("ok"):
        return fail(res)
    res["applied"] = len(settings)
    res["style"] = args.name
    return ok(res)


def cmd_style(args):
    if args.style_cmd == "learn":
        return cmd_style_learn(args)
    if args.style_cmd == "show":
        return cmd_style_show(args)
    if args.style_cmd == "apply":
        return cmd_style_apply(args)
    if args.style_cmd == "note":
        return cmd_style_note(args)
    build_parser().parse_args(["style", "--help"])
    return 2


# --------------------------------------------------------------------------- misc commands


def cmd_plugin(_args):
    return ok({
        "ok": True,
        "plugin": str(PLUGIN_DIR),
        "steps": [
            "Lightroom Classic > File > Plug-in Manager... > Add",
            f"Choose the folder {PLUGIN_DIR}",
            "Status should read 'Installed and running'. Then run: lightroom_bridge.py pair --approve",
        ],
        "note": "Add it once; Lightroom remembers the folder. If the daemon port was changed with `setport`, reload the plugin (Plug-in Manager > Reload Plug-in).",
    })


def cmd_setport(args):
    cfg = PLUGIN_DIR / "Config.lua"
    text = cfg.read_text(encoding="utf-8")
    new, count = re.subn(r"port = \d+,", f"port = {args.port},", text, count=1)
    if count != 1:
        return fail({"ok": False, "error": "could not find `port = N,` in Config.lua"})
    cfg.write_text(new, encoding="utf-8")
    return ok({"ok": True, "port": args.port, "next": f"Stop the old daemon, set FLUE_LIGHTROOM_PORT={args.port} (or pass --port), then Plug-in Manager > Reload Plug-in."})


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        if argv and argv[0] in COMMANDS:
            args = build_parser().parse_args(argv)
            if hasattr(args, "port"):
                args.port = effective_port(args.port)
            if args.cmd == "plugin":
                return cmd_plugin(args)
            if args.cmd == "setport":
                return cmd_setport(args)
            if args.cmd == "style":
                return cmd_style(args)
            if args.cmd == "pair":
                if args.code:
                    res = pb.admin(APP, SESSION, "/pairing", port=args.port)
                    if res.get("ok"):
                        res["next"] = "The Lightroom plugin pairs by approval, not by code; prefer `pair --approve`."
                    return ok(res) if res.get("ok") else fail(res)
                res = pb.admin(APP, SESSION, "/approve", port=args.port, body=drop_none({"file": args.file}))
                if res.get("ok"):
                    res["next"] = "Approved. The plugin pairs within a few seconds; try `ctx`."
                    return ok(res)
                if res.get("code") == "NO_PENDING":
                    res["hint"] = ("Make sure the Flue Bridge plugin is installed and enabled (`plugin` shows how), then run this again within a few seconds. "
                                   "The plugin retries every ~3s while it is not paired.")
                return fail(res)
            if args.cmd == "status":
                res = pb.admin(APP, SESSION, "/status", port=args.port, method="GET")
                if res.get("ok"):
                    res["plugin"] = "connected" if res.get("clients") else "not connected"
                    if res.get("pending") and not res.get("clients"):
                        res["hint"] = "The plugin is waiting for approval: run `lightroom_bridge.py pair --approve`."
                    elif not res.get("clients"):
                        res["hint"] = pb.NOT_CONNECTED_HINT.replace("open the target file and run the Flue Bridge plugin (Plugins > Development > Flue Bridge). It must stay open while you work.",
                                                                    "open Lightroom Classic with the Flue Bridge plugin enabled (File > Plug-in Manager). Run `plugin` for steps.")
                return ok(res) if res.get("ok") else fail(res)
            if args.cmd == "stop":
                return ok(pb.stop_daemon(APP, SESSION, port=args.port))
            jobs, extra = jobs_from_args(args)
            return run_jobs(jobs, args, extra)
        if argv and argv[0] in ("-h", "--help"):
            build_parser().print_help()
            return 0
        args = legacy_parser().parse_args(argv)
        args.port = effective_port(args.port)
        if not (args.stdin or args.file or args.code):
            build_parser().print_help()
            return 2
        return run_jobs(jobs_from_text(read_text(args)), args, {})
    except pb.BridgeError as exc:
        return fail(exc.body())
    except (urllib.error.URLError, ConnectionError) as exc:
        return fail({"ok": False, "code": "DAEMON_UNREACHABLE", "error": f"Cannot reach the bridge daemon: {exc}"})
    except (ValueError, OSError) as exc:
        return fail({"ok": False, "code": "BAD_INPUT", "error": str(exc)})


if __name__ == "__main__":
    raise SystemExit(main())

"""Batch recipe runner for the Photoshop bridge: one command edits a whole folder into copies.

For each photo: open it, apply the recipe (adjustment layers, grade, sharpen), save a COPY into the output folder, close
the document without saving. Originals are never written. It skips files whose output already exists, so an interrupted
run is resumed by running the same command again.

Deliberately NOT in a recipe: crop, skin, face, background. Those need a look at each photo (people must not be cut,
faces must be found), so they stay per-photo commands.

Recipe (JSON):
    {"style": "default", "strength": 0.8,            # optional: the learned style, minus exposure
     "settings": {"Contrast2012": 8, "Vibrance": 6}, # optional: Camera Raw names, as for `adjust`
     "target_mean": 112, "max_ev": 0.6,              # optional: per-photo exposure toward this mean luminance
     "grade": {"warmth": 5, "tint": 0},              # optional
     "sharpen": "medium"}                            # optional: light | medium | strong
"""

import json
import math
import time
from pathlib import Path

import adjustments as adj
import finishing as fin

DEFAULT_EXTS = ("jpg", "jpeg")
GAMMA = 2.2                # encoded mean luminance moves by 2**(ev / GAMMA) for an exposure change of ev stops
MIN_EV = 0.1               # smaller corrections are not worth a layer
DEFAULT_MAX_EV = 0.6
MAX_CONSECUTIVE_FAILURES = 3
RECIPE_KEYS = {"style", "strength", "settings", "target_mean", "max_ev", "grade", "sharpen"}
PER_PHOTO_KEYS = {"crop", "skin", "face", "background"}


def load_recipe(path, cr, ps):
    try:
        raw = json.loads(Path(path).expanduser().read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"Cannot read the recipe {path}: {exc}") from None
    if not isinstance(raw, dict):
        raise ValueError("The recipe must be a JSON object.")
    banned = sorted(set(raw) & PER_PHOTO_KEYS)
    if banned:
        raise ValueError(f"{', '.join(banned)} cannot be part of a batch recipe: they need a look at each photo "
                         "(people must not be cut, faces must be found). Run them per photo.")
    unknown = sorted(set(raw) - RECIPE_KEYS)
    if unknown:
        raise ValueError(f"Unknown recipe key(s): {', '.join(unknown)}. Allowed: {', '.join(sorted(RECIPE_KEYS))}.")

    settings = {}
    if raw.get("style"):
        strength = float(raw.get("strength", 0.8))
        if not 0 <= strength <= 1:
            raise ValueError("strength must be between 0 and 1.")
        profile, _ = ps.load_style(raw["style"])
        settings.update(ps.style_settings(profile, strength, False, None))
    explicit = raw.get("settings") or {}
    if not isinstance(explicit, dict):
        raise ValueError("settings must be an object like {\"Contrast2012\": 8}.")
    settings.update(cr.parse_settings([f"{k}={v}" for k, v in explicit.items()]) if explicit else {})
    settings.pop("Exposure2012", None)           # exposure is per photo; use target_mean

    target = raw.get("target_mean")
    if target is not None and not 30 <= float(target) <= 220:
        raise ValueError("target_mean must be between 30 and 220 (mean luminance on a 0-255 scale; about 100 to 125 is typical).")
    max_ev = float(raw.get("max_ev", DEFAULT_MAX_EV))
    if not 0 < max_ev <= 1.5:
        raise ValueError("max_ev must be above 0 and at most 1.5 stops.")

    grade = None
    if raw.get("grade"):
        g = raw["grade"]
        grade = fin.grade_plan(float(g.get("warmth", 0)), float(g.get("tint", 0)), g.get("shadows"), g.get("midtones"), g.get("highlights"))
    sharpen = None
    if raw.get("sharpen"):
        s = raw["sharpen"]
        s = {"strength": s} if isinstance(s, str) else dict(s)
        sharpen = fin.sharpen_plan(s.get("strength", "medium"), s.get("amount"), s.get("radius"), s.get("threshold"))

    if not (settings or target is not None or grade or sharpen):
        raise ValueError("The recipe does nothing: give style, settings, target_mean, grade or sharpen.")
    return {"settings": settings, "target": None if target is None else float(target), "max_ev": max_ev, "grade": grade, "sharpen": sharpen}


def exposure_for(mean, recipe):
    """Stops to add so that the photo's mean luminance moves toward the target, or 0."""
    target = recipe["target"]
    if target is None or not mean or mean <= 0:
        return 0.0
    ev = GAMMA * math.log2(target / mean)
    ev = max(-recipe["max_ev"], min(recipe["max_ev"], ev))
    return 0.0 if abs(ev) < MIN_EV else round(ev, 2)


def find_photos(source, exts, recursive, out_dir):
    source = Path(source).expanduser()
    if not source.is_dir():
        raise ValueError(f"Not a folder: {source}")
    wanted = {"." + e.strip().lower().lstrip(".") for e in exts}
    pattern = "**/*" if recursive else "*"
    out_resolved = out_dir.resolve()
    files = []
    for path in sorted(source.glob(pattern)):
        if not path.is_file() or path.name.startswith(".") or path.suffix.lower() not in wanted:
            continue
        if out_resolved in path.resolve().parents:
            continue
        files.append(path)
    return files


def output_names(files, suffix):
    """Output file name for each source. Photos that share a stem (IMG_1.jpg and IMG_1.dng) keep their extension in the name."""
    stems = {}
    for f in files:
        stems.setdefault(f.stem.lower(), []).append(f)
    names = {}
    for f in files:
        tag = f"_{f.suffix.lower().lstrip('.')}" if len(stems[f.stem.lower()]) > 1 else ""
        names[f] = f"{f.stem}{tag}{suffix}.jpg"
    return names


def close_script(cr, expected):
    return cr.JSX_PRELUDE + f"""
RUN(function () {{
  if (app.documents.length === 0) return {{ok: true, closed: false}};
  var d = app.activeDocument;
  if (d.name !== {cr.jsx_literal(expected)}) FAIL("WRONG_DOCUMENT", "Active document is " + d.name + ", not " + {cr.jsx_literal(expected)} + "; left open.");
  d.close(SaveOptions.DONOTSAVECHANGES);
  return {{ok: true, closed: true}};
}});
"""


def edit_one(cr, path, out_path, recipe, timeout):
    """Open, edit, save a copy, close. Returns a result dict; the document is closed again even when a step fails."""
    res = cr.run_jsx(cr.build_open(str(path), False), timeout)
    if not res.get("ok"):
        return {"ok": False, "file": str(path), "step": "open", "error": res.get("error", res)}
    opened = res.get("doc")
    result = _edit_steps(cr, path, out_path, recipe, timeout, res)
    closed = cr.run_jsx(close_script(cr, opened), timeout)
    if not closed.get("ok"):
        result["closeError"] = closed.get("error", closed)
    return result


def _edit_steps(cr, path, out_path, recipe, timeout, res):
    info = {"file": str(path), "out": str(out_path), "w": res.get("w"), "h": res.get("h")}
    settings = dict(recipe["settings"])
    if recipe["target"] is not None:
        ctx = cr.run_jsx(cr.build_ctx(), timeout)
        mean = (ctx.get("doc") or {}).get("meanLuminance") if ctx.get("ok") else None
        ev = exposure_for(mean, recipe)
        info["mean"] = mean
        info["ev"] = ev
        if ev:
            settings["Exposure2012"] = ev
    if adj.plan(settings)["layers"]:
        step = cr.run_adjust(settings, True, timeout)
        if not step.get("ok"):
            return {**info, "ok": False, "step": "adjust", "error": step.get("error", step)}
    if recipe["grade"]:
        step = cr.run_jsx(fin.build_grade(recipe["grade"], True, cr.JSX_PRELUDE, cr.jsx_literal), timeout)
        if not step.get("ok"):
            return {**info, "ok": False, "step": "grade", "error": step.get("error", step)}
    if recipe["sharpen"]:
        step = cr.run_jsx(fin.build_sharpen(recipe["sharpen"], cr.JSX_PRELUDE, cr.jsx_literal), timeout)
        if not step.get("ok"):
            return {**info, "ok": False, "step": "sharpen", "error": step.get("error", step)}
    step = cr.run_jsx(cr.build_save_as(out_path, "jpeg"), timeout)
    if not step.get("ok"):
        return {**info, "ok": False, "step": "save", "error": step.get("error", step)}
    return {**info, "ok": True}


def run(cr, ps, args):
    """Returns (summary dict, ok)."""
    out_dir = Path(args.out).expanduser()
    recipe = load_recipe(args.recipe, cr, ps)
    files = find_photos(args.source, args.ext.split(","), args.recursive, out_dir)
    if not args.suffix:
        raise ValueError("--suffix must not be empty: the output name must differ from the original.")
    names = output_names(files, args.suffix)
    todo, skipped = [], []
    for f in files:
        target = out_dir / names[f]
        (skipped if target.exists() else todo).append((f, target))
    if args.limit:
        todo = todo[:args.limit]
    summary = {"ok": True, "source": str(Path(args.source).expanduser()), "out": str(out_dir), "found": len(files), "toEdit": len(todo),
               "alreadyDone": len(skipped), "recipe": {k: v for k, v in recipe.items() if v not in (None, {}, [])}}
    if args.dry_run:
        summary.update(dryRun=True, plan=[{"file": str(f), "out": str(t)} for f, t in todo[:20]])
        return summary, True

    started = time.time()
    done, failed, streak, aborted = [], [], 0, False
    for f, target in todo:
        result = edit_one(cr, f, target, recipe, args.timeout)
        if result["ok"]:
            done.append(result)
            streak = 0
        else:
            failed.append(result)
            streak += 1
            if streak >= MAX_CONSECUTIVE_FAILURES:
                aborted = True
                break
    summary.update(edited=len(done), failed=len(failed), aborted=aborted, seconds=round(time.time() - started),
                   remaining=len(todo) - len(done) - len(failed), sample=[{k: r.get(k) for k in ("file", "out", "mean", "ev")} for r in done[:5]],
                   failures=failed[:10])
    if aborted:
        summary["error"] = (f"Stopped after {MAX_CONSECUTIVE_FAILURES} failures in a row; Photoshop may be showing a dialog. "
                            "Check it, then run the same command again to continue (finished photos are skipped).")
    if args.report:
        report = Path(args.report).expanduser()
        if report.exists():
            raise ValueError(f"Refusing to overwrite {report}.")
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(json.dumps({"edited": done, "failed": failed, "skipped": [str(t) for _, t in skipped]}, indent=1), encoding="utf-8")
        summary["report"] = str(report)
    ok = not failed
    if not ok:
        summary["ok"] = False
        summary["code"] = "BATCH_INCOMPLETE"
    return summary, ok

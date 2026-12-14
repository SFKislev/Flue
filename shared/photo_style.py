"""Style profiles shared by the Lightroom and Camera Raw (Photoshop) bridges.

A profile records, per develop setting (Lightroom / Camera Raw vocabulary, Process Version 2012+), the median,
quartiles and how often the user moves it off zero across photos they already edited. The same file serves
every bridge: the user's style does not depend on which app applies it.

Stored next to the Flue session files as ``photo-style-<name>.json`` (older ``lightroom-style-<name>.json``
files are still read).
"""

import json
import os
import re
import statistics
from pathlib import Path

from bridges.local_http_bridge import default_session_file

PICK_ALIASES = {"pick": 1, "p": 1, "none": 0, "unflagged": 0, "u": 0, "reject": -1, "r": -1, "x": -1}

NEVER_APPLY = {"Temperature", "Tint"}        # absolute, camera- and scene-specific
EXPOSURE_KEYS = {"Exposure2012"}              # scene-specific; only with --with-exposure
MIN_USED = 0.25                               # apply a key only if >=25% of the learned photos moved it off zero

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

TONE_KEYS = ("Exposure2012",) + STYLE_GROUPS["tone"]
STYLE_KEYS = TONE_KEYS + STYLE_GROUPS["presence"] + STYLE_GROUPS["hsl"] + STYLE_GROUPS["grading"] + STYLE_GROUPS["detail"] + STYLE_GROUPS["effects"]
STYLE_STRING_KEYS = ("CameraProfile", "ToneCurveName2012", "ConvertToGrayscale")
# Keys that are 0 on an untouched photo: any non-zero value means the photo was edited.
EDIT_KEYS = STYLE_GROUPS["tone"] + ("Exposure2012",) + STYLE_GROUPS["presence"] + STYLE_GROUPS["hsl"] + STYLE_GROUPS["grading"] + ("PostCropVignetteAmount", "GrainAmount")


PREFIX = "photo-style-"
LEGACY_PREFIX = "lightroom-style-"


def _profile_file(name, prefix):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", name):
        raise ValueError("Profile names may only contain letters, digits, - and _.")
    return Path(default_session_file("lightroom")).parent / f"{prefix}{name}.json"


def style_path(name):
    return _profile_file(name, PREFIX)


def load_style(name):
    path = style_path(name)
    if not path.exists() and _profile_file(name, LEGACY_PREFIX).exists():
        path = _profile_file(name, LEGACY_PREFIX)
    try:
        return json.loads(path.read_text(encoding="utf-8")), path
    except FileNotFoundError:
        raise ValueError(f'No style profile "{name}". Learn one first: `style learn` (see APP.md).')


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


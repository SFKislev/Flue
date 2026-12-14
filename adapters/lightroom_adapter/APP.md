# Lightroom Classic Notes

Bridge (run from the package root; `flue where` prints it):

```bash
python adapters/lightroom_adapter/lightroom_bridge.py <command>      # alias used below: LB
```

Runtime: **Flue Bridge** plugin (Lightroom Classic, Lua SDK) -> polls a localhost daemon (auto-started) -> catalog / develop APIs.
Lightroom has no COM/AppleScript scripting and its plugins cannot listen on a port, so, like Figma, the plugin calls out.
The user must have Lightroom Classic open with the plugin enabled. Smoke test: `LB ctx` (read-only).
Lightroom **Classic** only (the cloud "Lightroom" app has no plugin SDK). Daemon port: 47822 (`FLUE_LIGHTROOM_PORT`).

## First run (once)

1. `LB plugin` prints the plugin folder. User: Lightroom Classic > File > Plug-in Manager > Add > that folder.
2. `LB pair --approve` (the plugin retries every ~3 s until the daemon exists; run again if `NO_PENDING`).
3. `LB ctx`.

## Spend few tokens

1. `LB ctx` -> `LB find ...` -> `LB get ID --keys tone`. Never dump `--keys all` for many photos.
2. Photos are addressed by `id` (the catalog uuid shown in rows). No id = the user's **current selection**.
3. Look only when appearance matters: `LB shot ID -o /tmp/x.jpg`, then Read the image. It shows the current edits.
   Before/after: `shot` -> edit -> `shot`. Previews are screen-size and can lag a moment behind a fresh edit.
4. Results over 8000 chars are saved to a file (`truncated:true, file:`).

## Commands

```
ctx                                           catalog, module, selection (<=10 rows), version
find [--scope selected|source|catalog|collection:NAME] [--min-rating N] [--pick pick|none|reject]
     [--label red] [--keyword s] [--name s] [--edited|--unedited] [--limit 50] [--offset N]
                                              rows: id name rating pick label fmt w h
get [ID...] [--keys basic|tone|presence|wb|hsl|grading|detail|effects|crop|color|all|A,B] [--meta]
dev [ID...] Key=value ... [--rel]             develop settings; --rel adds to the current value. ONE undo step.
meta [ID...] [--rating 0-5] [--pick pick|none|reject] [--label red] [--title s] [--caption s]
     [--add-kw a,b] [--rm-kw a] [--collection NAME]
presets | preset NAME [ID...]                 list / apply develop presets
shot [ID] [--maxpx 1024] [-o path]            JPEG preview of the photo as currently edited
export [ID...] --dir D [--format JPEG|TIFF|PNG|DNG] [--quality 92] [--maxpx N] [--colorspace sRGB|AdobeRGB|ProPhotoRGB] [--bitdepth 8|16]
import FILE... [--collection NAME]            add files to the catalog (e.g. a Photoshop result)
style learn|show|apply|note                   the user's editing style, see below
eval --stdin                                  raw Lua body (catalog, json, targets(ids), write(name, fn))
--stdin                                       JSON job(s): {"op":"ctx"} or [{"op":"find",...},{"op":"get",...}]
pair [--approve] | status | stop | plugin | setport N
```

Success: JSON on stdout. Failure: JSON on stderr (`code`, `error`, often `hint`) and exit 1.
Add `--target NAME` if several catalogs are connected.

## Develop settings

Values are Lightroom's own keys (Process Version 2012+): `Exposure2012` (-5..5), `Contrast2012`, `Highlights2012`, `Shadows2012`,
`Whites2012`, `Blacks2012`, `Texture`, `Clarity2012`, `Dehaze`, `Vibrance`, `Saturation` (all -100..100), `Temperature` (K for
raw, shifted scale for JPEG/TIFF), `Tint`, `HueAdjustmentRed`..`LuminanceAdjustmentMagenta`, `SplitToning*`/`ColorGrade*`,
`Sharpness`, `PostCropVignetteAmount`, `GrainAmount`, `CropLeft/Right/Top/Bottom/Angle` (0..1). See `docs/develop-settings.md`.
Out-of-range values are clamped and reported in `clamped`. Unsure of a key? `LB get ID --keys all` on a real photo lists what
this Lightroom version supports; do not guess names.
`dev` returns `before` (the previous values for up to 20 photos): use it to revert exactly.

## The user's style

`style learn` reads the develop settings of photos the user **already edited and rated** (default: catalog, rating >= 4) and
stores per-setting median / quartiles / how often the setting is used in `creative-adapters/photo-style-<name>.json`
(next to the Flue session files; several named profiles are allowed). The same profile is used by the Photoshop Camera Raw bridge. It also writes a short plain-language `summary`.

```
LB style learn [--min-rating 4] [--scope catalog|selected|source|collection:NAME] [--pick pick] [--name default]
LB style show [--full]                 summary, notes, sample size
LB style note "never crush blacks"     free-text rules for later sessions
LB style apply [ID...] [--strength 0.7] [--only tone,presence,...] [--rel] [--with-exposure] [--dry-run]
```

`apply` sets the user's typical values for tone, presence, HSL, grading, detail and effects, scaled by `--strength`. It never
sets white balance (`Temperature`/`Tint`) and, unless `--with-exposure`, never exposure: both depend on the scene. Settings the
user rarely uses (<25% of learned photos) or whose median is 0 are skipped. Apply the style as a starting point, then adjust
exposure and white balance per photo, and look at a `shot`. If `style learn` finds nothing, ask the user for a collection of
their best edits (`--scope collection:NAME`) rather than inventing a style.

## Lightroom <-> Photoshop

Use Lightroom for global/raw-level work; hand a photo to Photoshop only for pixel work (retouching, compositing, masks,
generative fill). Round trip, all through Flue:

1. `LB export ID --dir <scratch> --format TIFF` (16-bit, AdobeRGB by default; `--colorspace ProPhotoRGB` for max gamut).
2. Open the returned path with the Photoshop adapter (`photoshop_bridge.py`), edit, **Save As a new file** (never overwrite the export).
3. `LB import <file> --collection "From Photoshop"` to bring the result back into the catalog.

## Coexistence

Edits are live in the user's catalog and undoable (one step per call, named `Flue: ...`). Do not delete photos, change
catalog settings, or write over originals. Changing the selection, switching modules or saving metadata to files is not
exposed. Read `shared/coexistence.md`.

## Connection recovery

- `PLUGIN_NOT_CONNECTED`: Lightroom is closed or the plugin is not enabled. Ask the user to open Lightroom Classic and check File > Plug-in Manager (`LB plugin`).
- `pair --approve` -> `NO_PENDING`: the plugin is not running or already paired. `LB status` says which.
- `BAD_TOKEN` / plugin stuck unpaired after a reset: the plugin re-pairs by itself; run `LB pair --approve`.
- `WRITE_BLOCKED`: Lightroom is busy (a dialog is open, or another plugin holds the catalog). Ask the user to close the dialog, retry.
- `TIMEOUT`: the job may still be running. Check state (`get`) before retrying anything that changes the catalog. Raise `--timeout` for big exports.
- `PORT_BUSY` / `DAEMON_START_FAILED`: another program uses port 47822. `LB setport N`, `LB stop`, reload the plugin (Plug-in Manager > Reload Plug-in), set `FLUE_LIGHTROOM_PORT=N`.
- Lua syntax or runtime errors from `eval` come back as `SYNTAX` / `LUA_ERROR` with Lightroom's message.

## Local Memory

If `APP.local.md` exists in this directory, review it before operating when local details or prior failures may matter.
After an operation, add a short note for any repeatable issue or verified local quirk (Lightroom version, plugin state,
settings keys that differ in this version). Keep notes concise and factual; do not copy this file.

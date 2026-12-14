# Photoshop Notes

Bridge:

```bash
python adapters/photoshop_adapter/photoshop_bridge.py --stdin
```

Runtime:

- Windows: COM `Photoshop.Application` -> `DoJavaScript`.
- macOS: AppleScript `do javascript`.

Context:

Windows:

```powershell
Get-Content adapters/photoshop_adapter/examples/context.jsx -Raw | python adapters/photoshop_adapter/photoshop_bridge.py --stdin
```

macOS:

```bash
cat adapters/photoshop_adapter/examples/context.jsx | python adapters/photoshop_adapter/photoshop_bridge.py --stdin
```

## Local Memory

If `APP.local.md` exists in this directory, review it before performing an
operation when local installation details, prior failures, or version-specific
behavior may matter.

After completing an operation, if you encountered a repeatable issue or
verified something worth remembering about this local installation, add a short
note to `APP.local.md`.

Keep notes concise and factual. Record only local, reusable insights such as
verified quirks, recovery steps, version-specific gaps, or runtime-discovered
details. Do not copy general guidance from `APP.md`, and do not add temporary
task-specific notes.

API lookup workflow:

- Use `docs/api-index.txt` as the primary operation index.
- Workflow for every task:
  1. Understand the user's intent.
  2. Search (`rg`) `docs/api-index.txt` for matching operations.
  3. If needed, introspect the live app/runtime to resolve ambiguity.
  4. If still needed, search official documentation online.
  5. Avoid over-relying on training, as it's fragile and can break. Do not directly read the index file, which can be heavy.

Connection recovery:

If the bridge cannot connect, ask the user to open Photoshop and retry the
context command. This adapter connects to the running app by default; do not
launch Photoshop unless the user explicitly asks.

Photoshop-specific notes:

- Use `app.activeDocument.suspendHistory("<label>", "main()")` for multi-step
  edits that should undo as one step.
- Prefer native Photoshop blending options/layer styles (for example: Outer
  Glow, Drop Shadow, Bevel/Emboss, Gradient Overlay) when they can achieve the
  requested effect. 
- `app.runMenuItem(stringIDToTypeID("<id>"))` is useful for menu commands.
- `app.doAction("<action name>", "<action set name>")` runs an installed
  Photoshop action.
- For visually judged edits, prefer the temporary preview-verification workflow
  in `shared/coexistence.md` instead of assuming the edit looks correct.
- Grep-friendly API index: `docs/api-index.txt` (records are prefixed with
  `CLASS`, `ENUMCLASS`, `ENUM`, `PROPERTY`, `METHOD`).

## Photo editing with Camera Raw (`camera_raw_bridge.py`)

For editing photographs, use the compact bridge instead of hand-written ExtendScript. It edits with native **adjustment layers** (`adjust`), which work
on every Photoshop version; the Camera Raw filter (`acr`) is experimental because Photoshop 28.0.1 accepts the scripted call and changes nothing:

```bash
python adapters/photoshop_adapter/camera_raw_bridge.py <command>      # alias used below: CR
```

It builds ExtendScript and sends it through `photoshop_bridge.py` (same contract and recovery: Photoshop must be open). Commands:

```
ctx                                   Photoshop version, active document (size, mode, bits, layers, mean luminance)
open FILE [--keep-settings]           open a photo; raw files open with Camera Raw defaults, no dialog
adjust Key=value ... [--stack]        apply develop settings as adjustment layers (default engine; non-destructive, one history step)
adjust --clear                        remove the layers `adjust` created (Flue Exposure / Flue Tone / Flue Color)
acr Key=value ... [--no-smart]        EXPERIMENTAL: Camera Raw SMART FILTER; ignored by Photoshop 28.0.1, see docs/camera-raw.md
shot [-o path] [--maxpx 1024]         JPEG preview of the active document (made from a duplicate; the document is untouched)
save-as FILE [--format psd|tiff|jpeg] save a COPY to a new file; never overwrites
style learn SOURCE... | show | apply | note     the user's editing style, see below
eval --stdin                          raw ExtendScript (helpers J, FAIL, NEEDDOC, MEANLUM, RUN)
```

`adjust` maps the settings it can onto three layers: `Exposure2012` -> an Exposure layer ("Flue Exposure", stops); `Contrast2012`, `Highlights2012`,
`Shadows2012`, `Whites2012`, `Blacks2012` -> one Curves layer ("Flue Tone"); `Vibrance`, `Saturation` -> a Vibrance layer ("Flue Color"). Everything else
(Clarity, Texture, Dehaze, Temperature, Tint, HSL, colour grading, detail, effects, CameraProfile) comes back as `unsupported`: say so to the user, do not
pretend it was applied. A second `adjust` replaces the first call's layers (use `--stack` to add instead). When it replaces earlier layers the result has a `note` instead of a brightness `warning`: `meanBefore` still included the old layers. The mapping approximates Lightroom's sliders with
global curves, so judge the result with `shot`.

`adjust` and `acr` use Lightroom's develop setting names: `Exposure2012` (-5..5), `Contrast2012`, `Highlights2012`, `Shadows2012`, `Whites2012`,
`Blacks2012`, `Texture`, `Clarity2012`, `Dehaze`, `Vibrance`, `Saturation` (-100..100), `Temperature`, `Tint`,
`HueAdjustment<Colour>` / `SaturationAdjustment<Colour>` / `LuminanceAdjustment<Colour>`, `SplitToning*`, `ColorGrade*`,
`Sharpness`, `PostCropVignetteAmount`, `GrainAmount`, `CameraProfile`. Out-of-range or unknown names are refused before Photoshop is touched.

Rules and limits:
- `adjust` leaves the photo's pixels alone: the user can hide, retune or delete the "Flue ..." layers in the Layers panel, and undo is one Ctrl/Cmd+Z per
  call. (The experimental `acr` converts the layer to a Smart Object and adds one filter per call.)
- Camera Raw settings cannot be read back from a document. To learn what the user already did, use `style learn` on files with XMP.
- The result carries `meanBefore` / `meanAfter` (mean luminance of the composite, measured on a merged duplicate because the histogram is unreadable
  while an adjustment layer is active). If you changed tone and they are equal, the response has a `warning`: look at `shot` and tell the user; do not
  assume it applied.
- Look before and after: `shot` -> `adjust` -> `shot`, and Read the JPEGs (delete them afterwards). Previews are for the agent; never overwrite the user's file.
- Hand results back with `save-as` (a new file). Do not save over the original photo.

### The user's style

```
CR style learn <folder|file>... [--min-rating 0] [--max-photos 400] [--name default]
CR style show [--full] | note "text" | apply [--strength 0.8] [--only tone,presence] [--with-exposure] [--dry-run] [--engine adjust|acr] [--stack]
```

`learn` reads Camera Raw settings (`crs:` XMP) from files the user already edited: `.xmp` sidecars next to raw files (Lightroom, Bridge, Camera Raw),
and DNG / JPEG / TIFF files that still carry develop settings. Raw files themselves are ignored (the sidecar is the record). It stores the median,
quartiles and usage of each setting in `photo-style-<name>.json` (same file and format as the Lightroom bridge), plus a plain-language `summary`.
Edits made only with Photoshop layers or the Camera Raw filter on a flattened file are not readable; ask the user for a folder of finished raw edits
with sidecars, or for a Lightroom export folder. `apply` sets the user's typical tone, presence, colour, detail and effects, scaled by `--strength`;
never white balance, and never exposure unless `--with-exposure` (both scene-specific). The default engine is `adjust`, so only the supported subset
is applied and the rest is listed under `unsupported` (`--dry-run` shows the layers it would make). Honour the profile's `notes`. Never invent a style.

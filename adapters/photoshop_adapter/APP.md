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
adjust --clear                        remove every Flue layer (Exposure / Tone / Color / Grade / Sharpen)
crop [--ratio 4:5] [--focus X,Y] [--zoom Z] [--box L,T,R,B] [--straighten DEG] [--keep L,T,R,B]...   crop / straighten the open document (one undo step)
grade [--warmth N] [--tint N] [--shadows R,G,B] [--midtones R,G,B] [--highlights R,G,B] [--stack]   colour grade (Color Balance layer "Flue Grade")
skin [--hue N] [--saturation N] [--lightness N] [--region L,T,R,B]... [--stack]   gentle skin-tone correction on a masked Hue/Saturation layer "Flue Skin"
face --lift STOPS --region L,T,R,B...   brighten faces only (masked Exposure layer "Flue Face", up to 0.7 stops)
background --darken STOPS --region L,T,R,B...   darken everything except the people (masked Exposure layer "Flue Background", up to 1 stop)
sharpen [--strength light|medium|strong] [--amount N] [--radius PX] [--threshold N]   output sharpening on a stamped layer "Flue Sharpen"; run it last
batch --source DIR --out DIR --recipe FILE [--suffix _v2] [--ext jpg,jpeg] [--limit N] [--recursive] [--dry-run] [--report FILE]   edit a whole folder into COPIES with a recipe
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

### Batch: a whole folder in one command

`batch` opens each photo, applies a recipe, saves a COPY (`NAME_v2.jpg`) into `--out`, and closes it without saving. It never writes to the originals, never
overwrites an output, and skips photos whose output already exists, so run the same command again to resume. It stops after 3 failures in a row (usually a
Photoshop dialog). Start with `--dry-run`, then `--limit 5`, look at the results, then run the rest. The recipe is JSON (see `recipes/safe-global.json`):
`style` + `strength` (the learned style, without exposure), `settings` (Camera Raw names, as for `adjust`), `target_mean` + `max_ev` (exposure is set per
photo from its measured brightness: `2.2 * log2(target / mean)`, clamped to +-`max_ev`, ignored under 0.1 stop), `grade` and `sharpen`. **Crop, skin, face and
background are refused in a recipe**: they need a look at each photo, so they stay per-photo commands. Each photo takes several seconds, so a big folder is
minutes to hours; use `--limit` to work in slices.

### Finishing: crop, grade, sharpen

Order matters: **adjust -> grade -> skin -> face -> background -> crop -> sharpen**. Sharpening is a stamp of what is visible, so `adjust` and `grade` delete a stale "Flue Sharpen"
layer when they run, and `sharpen` replaces its own earlier layer.

- `crop` works on the open document in one History step with the ruler in pixels (restored afterwards). `--ratio 4:5` takes the largest such frame;
  `--focus 0.4,0.5` centres it on that point (fractions of width and height; the frame stays inside the picture); `--zoom 1.5` tightens it; `--box` gives
  exact fractions instead. `--straighten 1.5` rotates clockwise (negative = anticlockwise) and trims the empty corners to the largest same-shape rectangle,
  then `--ratio`/`--zoom`/`--focus` apply inside that area. Above 10 degrees the result carries a `warnings` entry. Cropping deletes pixels from the open
  document (Ctrl/Cmd+Z undoes it); the file on disk is only changed by `save-as`, which writes a new file. **Show the user the crop (`shot`) and get a yes
  before saving it**, and never crop unasked.
- **Never crop through people.** Look at the `shot` first and give every person (or group) as a `--keep L,T,R,B` area, fractions of the *original* picture
  with some margin (head to feet, hand to hand). If the crop would cut into any of them the command fails with `CROP_CUTS_SUBJECT` and changes nothing:
  widen the `--ratio` (or skip the crop) instead of squeezing. Frame as the shot asks: keep headroom and room in the direction people look or move, put the
  subject where the picture's lines lead, and only trim empty or distracting space. `--keep` does not find people for you; only your look at the `shot` does.
- **Straighten direction:** a positive angle turns the picture clockwise. A horizon that slopes down to the right needs a negative angle; one that slopes up
  to the right needs a positive one. Measure after the first try: if the tilt grew, undo and flip the sign. Straightening trims the corners, so people near an
  edge need `--keep` too.
- **Check the undo:** after a crop, `shot`, and confirm everyone is whole. A crop is its own History step "Flue: crop"; one Cmd+Z should restore the old
  size, so verify it with `ctx` when you undo.
- `grade --warmth 20 --tint -5` shifts the midtones warmer (positive) or cooler, and toward magenta (positive tint) or green; `--shadows 0,0,8` adds blue to the shadows (R,G,B, each -100..100, with "preserve
  luminosity" on). One layer, "Flue Grade", replaced by the next `grade`.
- `skin` corrects the colour of faces, gently: a Hue/Saturation layer ("Flue Skin") limited to the red and yellow ranges, masked to the faces you give with
  `--region L,T,R,B` (repeatable; an ellipse inside each box, fractions of the *current* picture, so run it before `crop` or re-measure after). Limits are small
  on purpose: `--hue` +-15 (negative = redder, positive = yellower), `--saturation` +-25, `--lightness` +-15. Use it to remove a cast (a green or magenta face
  under indoor light, an over-red flush) or lift a face that is a touch dark, never to change anyone's complexion: do not lighten, darken or tint skin
  toward a different tone. Without `--region` it hits every red/yellow tone in the picture (lips, wood, clothes) and the result carries a `warnings` entry.
  It does not find faces: read the regions off the `shot`. Replaced by the next `skin`; `adjust` and `grade` leave it alone; `adjust --clear` removes it.
- `face --lift 0.3 --region L,T,R,B` and `background --darken 0.4 --region L,T,R,B` are the local-light pair: bring the faces up a touch and let the room fall
  away, so the eye goes to the people. Both are Exposure layers with a soft mask built from ellipses you read off the `shot` (fractions of the *current*
  picture, so run them before `crop`). `face` regions are the faces; `background` regions are whole people or the group, head to feet, because the darkening
  is everything *outside* them, with a wide soft edge. Keep both subtle: `face` is limited to +-0.7 stops, `background` to 1 stop, and 0.2 to 0.5 is usual.
  If the result shows a halo or looks lit, lower the value or widen the regions. They replace their own earlier layer (and a stale sharpen layer);
  `adjust --clear` removes them. They do not find people: only your look at the `shot` does.
- `sharpen` is for the final size: it stamps the visible image, names the layer "Flue Sharpen" and runs Unsharp Mask (radius scales with the picture's long edge
  unless `--radius` is given). Save the sharpened copy at the size you sharpened for; if the picture will be resized later, sharpen after resizing.

These three have only been run against a simulated Photoshop. The Color Balance and Stamp Visible descriptors are from memory: on first use, check the
result with `shot` and the Layers panel, and report a failure rather than retrying blindly.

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

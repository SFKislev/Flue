---
name: Photo Style
description: Learn, show, refine and apply the user's own photo-editing style from photos they already edited (Camera Raw XMP sidecars, or a Lightroom Classic catalog), so every edit an agent makes looks like theirs. Use when asked to find out my style, edit like me, or match my look.
---
A workflow for finding out **how this user edits** and reusing it. `CR` is `camera_raw_bridge.py` (Photoshop; see `../camera-raw/SKILL.md`), `LB` is `lightroom_bridge.py` (Lightroom Classic; see `../lightroom/SKILL.md`). Both write and read the same profile file (`photo-style-<name>.json`), so a style learned by one can be applied by the other.

## When to use
- "Find out my style", "edit like me", "match my look", "learn from my edits".
- Before any stylistic edit when no profile exists yet (`style show` fails with "No style profile").
- When the user says the results do not look like them: refine the profile instead of guessing.

## Learn
Best source: photos the user *chose to finish* (and rated highly).

```bash
CR style learn "/path/to/finished/shoot"                 # .xmp sidecars + DNG/JPEG/TIFF that carry develop settings
CR style learn "/path/to/folder" --min-rating 4 --name portfolio
LB style learn --min-rating 4                            # Lightroom Classic: edited photos rated >= 4 in the catalog
```

- `CR style learn` reads Camera Raw settings from XMP: `.xmp` sidecars next to raw files (Lightroom, Bridge, Camera Raw) and DNG / JPEG / TIFF files that still carry them. It reports what it skipped (unedited, low rated, no settings).
- Edits made only with Photoshop layers, or the Camera Raw filter on a flattened file, are **not** readable. If nothing is found, ask the user for a folder of finished raw edits with sidecars, or a Lightroom export folder. Never invent a style.
- Ask which source they trust if unclear. Several named profiles are allowed (wedding vs. street vs. black-and-white). Roughly 20+ edited photos make a representative profile; with fewer, call the result tentative.

## Show it back and check it
```bash
CR style show            # summary, sample size, notes
CR style show --full     # median / quartiles / how often each setting is used
```
Read the `summary` to the user in plain photographic terms (e.g. "you pull highlights down about 40, lift shadows 30, add a little vibrance, and rarely use clarity") and ask whether it sounds like them. Add corrections with `CR style note "text"` (e.g. "never crush blacks", "skin stays warm"); notes are kept with the profile and must be honoured when editing.

## Apply
```bash
CR style apply --dry-run                # show the settings; change nothing
CR style apply --strength 0.8           # adjustment layers on the open photo (Exposure / Curves / Vibrance); the rest is listed as unsupported
CR style apply --only tone,presence     # only some groups
LB style apply ID... --strength 0.8     # Lightroom Classic equivalent
```
- It sets tone (contrast, highlights, shadows, whites, blacks), presence, HSL, grading, detail and effects.
- It never sets white balance, and not exposure unless `--with-exposure`: both depend on the scene. Set them for each photo yourself.
- Settings the user rarely uses (<25% of learned photos) or whose median is 0 are skipped.
- Look at a `shot` afterwards. A style is a starting point, not a filter: adjust to the photo.

## Refine
Re-run `learn` when the user has edited more, or with a different source. A shift in the `summary` between runs is worth telling the user about.

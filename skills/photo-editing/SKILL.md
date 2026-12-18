---
name: Photo Editing
description: Edit photos in Photoshop with the Camera Raw filter (and in Lightroom Classic when installed) through Flue - develop, keep a shoot consistent, retouch. Use with the photo-style skill to edit in the user's own style.
---
A workflow for editing photographs with **Photoshop and the Camera Raw filter** (develop-style edits and pixel-level retouching) or, when the user has it, **Lightroom Classic** (which also organises). Driven through Flue. For Photoshop read the `Camera Raw` skill (`../camera-raw/SKILL.md`) and `adapters/photoshop_adapter/APP.md`; for Lightroom Classic read `../lightroom/SKILL.md` and `adapters/lightroom_adapter/APP.md`. The cloud "Lightroom" app has no scripting: use Photoshop. If you are a Claude Code agent with the `photo-editor` subagent installed (`flue setup`), delegate to it.

Below, `CR` is `camera_raw_bridge.py` (Photoshop) and `LB` is `lightroom_bridge.py` (Lightroom Classic).

## When to use
The human asks to edit, fix, grade, retouch, match or "make this look good" for one or many photographs.

## Workflow (Photoshop + Camera Raw)
1. **Connect and look.** `CR ctx`; open the photo with `CR open FILE` if needed. `CR shot`, then Read the JPEG. Never edit blind.
2. **Edit in the user's style.** If a style profile exists (`CR style show`), start from `CR style apply --strength 0.8`. If none exists, learn one (`CR style learn <folder of finished edits>`) or ask what look they want. See the `photo-style` skill.
3. **Fix what this photo needs.** Exposure and white balance first (`CR adjust Exposure2012=0.4`), then highlights/shadows and contrast (`CR adjust Highlights2012=-30 Shadows2012=20 Contrast2012=10`), then vibrance. Each `adjust` replaces the last one's layers and is one undo step. Re-`shot` after each meaningful move. White balance, clarity, HSL and detail are not available in this route: say so.
4. **Check it applied.** A `warning` in the result means brightness did not move: look at `shot`, and tell the user if the edit is missing. `unsupported` lists settings that were skipped.
4a. **Faces, only if needed.** If skin has a cast or looks too red or dark, `CR skin --saturation -8 --region L,T,R,B` for each face (small moves; never change anyone's complexion). Run it after `grade`.
4a2. **Local light, subtle.** `CR face --lift 0.3 --region ...` to bring faces up, `CR background --darken 0.3 --region ...` (regions around the people, head to feet) to let the room fall back. Look at the `shot`; undo if there is a halo or an obvious light.
4b. **Finish: grade, crop, sharpen (in that order).** `CR grade --warmth 8 --tint -3` (subtle: a few points). Crop or straighten only when the user asked for it or agreed to your suggestion; otherwise skip to sharpen. When they want it: `CR crop --ratio 4:5 --focus 0.45,0.5` or `--straighten 1.2` for a tilted horizon (apply, `shot`, keep it only on their yes; never crop through people: pass each person or group from the `shot` as `--keep L,T,R,B`, and a horizon sloping down to the right needs a negative `--straighten`), then `CR sharpen --strength medium` last. `adjust` and `grade` delete a stale sharpen layer, so re-run `sharpen` after them.
5. **Make a shoot consistent.** For a folder, `CR batch --source DIR --out DIR --recipe FILE --dry-run`, then `--limit 5`, check the results, then the rest. It scales exposure per photo and saves copies only; crops and anything with people stay per photo.
Edit one hero frame, give the others the same settings (adjusting exposure per frame), spot-check three or four.
6. **Pixel work last.** Retouching, removals and compositing with `photoshop_bridge.py` on layers, after the Camera Raw look is set.
7. **Hand back.** `CR save-as NEW_FILE` (a copy; never overwrites). Report what changed in photographic terms and how to undo (Ctrl/Cmd+Z per command).

## Workflow (Lightroom Classic)
`LB ctx` -> `LB find` / `LB get ID --keys basic` -> `LB style apply` -> `LB dev ID Exposure2012=... --rel` -> `LB shot ID -o <scratch>.jpg`. Send a photo to Photoshop with `LB export ID --dir <scratch> --format TIFF`, edit and save a new file, bring it back with `LB import FILE --collection "From Photoshop"`.

## Rules
- The human is the driver. No deleting, no overwriting originals, no saving or exporting unless asked.
- Say the count and planned settings before touching more than ~20 photos.
- Trust the live app over memory. Do not use `acr` (the Camera Raw filter): Photoshop 28.0.1 ignores it. If a `warning` appears or the picture does not change, say so.
- Delete scratch previews and exports you made when you are done, unless the user wants them.

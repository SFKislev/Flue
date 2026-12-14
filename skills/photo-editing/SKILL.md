---
name: Photo Editing
description: Edit photos with Lightroom Classic and Photoshop through Flue - cull, develop, keep a shoot consistent, and hand off to Photoshop for pixel work and back. Use with the photo-style skill to edit in the user's own style.
---
A workflow for editing photographs with **Lightroom Classic** (global, raw-level work and organisation) and **Photoshop** (pixel-level retouching), driven through Flue. Read the `Lightroom` skill (`../lightroom/SKILL.md`) and `adapters/lightroom_adapter/APP.md` for the commands; read `adapters/photoshop_adapter/APP.md` when Photoshop is needed. If you are a Claude Code agent with the `photo-editor` subagent installed (`flue setup`), delegate to it.

## When to use
The human asks to edit, fix, grade, cull, retouch, match or "make this look good" for one or many photographs, or to continue editing a photo in Photoshop and return it.

## Workflow
1. **Connect and look.** `LB ctx` (selection and catalog). `LB get ID --keys basic` and, when appearance matters, `LB shot ID -o <scratch>.jpg` then read the image. Never edit blind.
2. **Cull first if asked.** `LB find --scope selected|collection:NAME ...`; set `--rating`, `--pick`, `--label` only on the photos the user asked about.
3. **Edit in the user's style.** If a style profile exists (`LB style show`), start from `LB style apply ID --strength 0.8`, then set exposure and white balance for this photo. If none exists, learn one (`LB style learn`) or ask what look they want. See the `photo-style` skill.
4. **Fix what the photo needs.** Exposure and white balance first, then highlights/shadows, then contrast and presence, then colour (HSL, grading), then detail and effects. Re-`shot` after each meaningful move. Keep the move small; prefer `dev --rel` to nudge.
5. **Make a shoot consistent.** Edit one hero frame, copy its settings to the rest (`dev` with the same keys; `--rel` for exposure), spot-check three or four with `shot`.
6. **Photoshop only for pixel work.** `LB export ID --dir <scratch> --format TIFF` -> open with `photoshop_bridge.py` -> edit on layers -> **Save As a new file** -> `LB import FILE --collection "From Photoshop"`. Never overwrite the export or the original.
7. **Report.** What changed in photographic terms, how to undo (one Ctrl/Cmd+Z per command), and anything you were unsure about.

## Rules
- The human is the driver. No deleting, no overwriting originals, no export/publish unless asked.
- Say the count and planned change before touching more than ~20 photos.
- Trust the live app over memory: `LB get ID --keys all` shows the real setting names for this Lightroom version.
- Delete scratch previews and exports you made when you are done, unless the user wants them.

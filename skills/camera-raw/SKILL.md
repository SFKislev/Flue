---
name: Camera Raw
description: Edit photos in Adobe Photoshop with the Camera Raw filter from the shell via Flue - open, develop (exposure, tone, colour), preview, save a copy, and apply the user's learned style. No Lightroom Classic needed.
---
This skill lets a coding agent edit photographs in **Adobe Photoshop** through [Flue](https://github.com/SFKislev/flue). The agent runs `camera_raw_bridge.py` commands (`open`, `acr`, `shot`, `save-as`, `style`), which build ExtendScript and send it through the Photoshop bridge.

> agent shell -> `camera_raw_bridge.py` -> `photoshop_bridge.py` -> ExtendScript -> Photoshop (Camera Raw filter)

## When to use
The human wants a photo developed or graded in Photoshop: fix exposure and white balance, shape tone and colour, match a look, edit in their own style, or prepare a shoot. Works with any Photoshop that has the Camera Raw filter. The cloud "Lightroom" app cannot be scripted; this is the route for it.

## How to proceed
1. **Read `FLUE.md` in this directory first.** It explains how Flue works, the bridge contract and safety expectations.
2. **If Flue is installed:** read `adapters/photoshop_adapter/APP.md`, section "Photo editing with Camera Raw", and `adapters/photoshop_adapter/docs/camera-raw.md` (how the filter is scripted and its verification status).
3. **If Flue is not installed:** tell the human. The install command is `pip install flue && flue setup`. Do not install without explicit approval in the current session.
4. **Photoshop must be open.** `camera_raw_bridge.py ctx` is the read-only smoke test.

## Core loop
`ctx` -> `shot` (look) -> `style apply --strength 0.8` (the user's style, as adjustment layers) -> `adjust Exposure2012=...` (this photo's exposure) -> `grade --warmth N` -> `crop --ratio R` / `--straighten D` (only with the user's yes) -> `sharpen` (last) -> `shot` (look again) -> `save-as NEW_FILE`. `adjust` warns if tone settings did not change the image and lists `unsupported` settings; trust the picture, not the success message. The Camera Raw filter command `acr` is experimental: Photoshop 28.0.1 ignores it.

## Other apps
Flue also supports Lightroom Classic, Illustrator, Premiere, After Effects, InDesign, Audition, Figma, Blender, Houdini, 3ds Max, Unity, and Microsoft Office through the same contract.

## Safety
Flue acts inside the human's live Photoshop session. Treat the human as the driver; prefer small, inspectable steps (each `adjust` is one undo step and leaves removable layers); never overwrite the original; save only copies to new files, and only when asked. Flue is MIT-licensed and reviewable on GitHub / PyPI.

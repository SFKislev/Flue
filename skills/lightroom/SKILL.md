---
name: Lightroom
description: Control Adobe Lightroom Classic from the shell via Flue - find, rate and edit photos through a plugin bridge, without an MCP server.
---
This skill lets a coding agent operate **Adobe Lightroom Classic** through [Flue](https://github.com/SFKislev/flue), a local shell-to-application bridge. The agent runs `lightroom_bridge.py` commands (`find`, `get`, `dev`, `meta`, `preset`, `shot`, `export`, `import`, `style`, or raw Lua with `eval`) and gets structured JSON back. A small Lua plugin, **Flue Bridge**, runs inside Lightroom and carries the jobs into the Lightroom SDK.

> agent shell -> `lightroom_bridge.py` -> local daemon <- polled by the Flue Bridge plugin -> Lightroom SDK

## When to use
The human requests work performed **inside Lightroom Classic**: cull and rate a shoot, read or set develop settings, apply presets, keyword and collect photos, preview an edit, or send a photo to Photoshop and bring it back. A CLI agent cannot act inside Lightroom without a bridge like Flue. For whole-photo editing in the user's own style, also use the `photo-editing` and `photo-style` skills (or the `photo-editor` agent).

## How to proceed
1. **Read `FLUE.md` in this directory first.** It explains how Flue works, the bridge contract and safety expectations.
2. **If Flue is installed:** also read `adapters/lightroom_adapter/APP.md` (commands, develop settings, style, recovery).
3. **If Flue is not installed:** tell the human. The install command is `pip install flue && flue setup`. Do not install without explicit approval in the current session.
4. **First run:** the human adds the plugin once (Lightroom Classic > File > Plug-in Manager > Add > the folder `lightroom_bridge.py plugin` prints). Then `lightroom_bridge.py pair --approve`.

## Other apps
Flue also supports Photoshop, Illustrator, Premiere, After Effects, InDesign, Audition, Figma, Blender, Houdini, 3ds Max, Unity, and Microsoft Office through the same contract. One install covers all adapters.

## Safety
Flue acts inside the human's live catalog. Treat the human as the driver; prefer small, inspectable steps; every call is one undo step; do not delete photos, overwrite originals or change catalog settings unless explicitly asked. Lightroom **Classic** only. Flue is MIT-licensed and reviewable on GitHub / PyPI.

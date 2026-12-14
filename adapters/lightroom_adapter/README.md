# Lightroom Classic adapter

Drives Adobe Lightroom Classic from the shell: find and rate photos, read and set develop settings, apply presets, take
previews, export to Photoshop and import results back, and learn the user's editing style from photos they already edited.

```text
agent shell -> lightroom_bridge.py -> local daemon (127.0.0.1:47822) <- polled by the Flue Bridge plugin (Lua) -> Lightroom SDK
```

Lightroom Classic has no COM or AppleScript scripting surface, and its plugins cannot listen on a port. So a small Lua plugin
(`plugin/FlueBridge.lrdevplugin`) calls out to a loopback daemon (`bridges/polling_bridge.py`, shared with the Figma adapter)
that the shell commands talk to. The daemon only binds 127.0.0.1, rejects browser origins and requires a per-session token;
the plugin pairs once with an approval from the shell (`lightroom_bridge.py pair --approve`).

## Setup

```bash
python adapters/lightroom_adapter/lightroom_bridge.py plugin     # prints the plugin folder and steps
# Lightroom Classic > File > Plug-in Manager > Add > that folder
python adapters/lightroom_adapter/lightroom_bridge.py pair --approve
python adapters/lightroom_adapter/lightroom_bridge.py ctx
```

Full command list and agent guidance: [APP.md](APP.md).

## Files

| Path | What |
| --- | --- |
| `lightroom_bridge.py` | Shell side: commands, style learning/applying, daemon client |
| `plugin/FlueBridge.lrdevplugin/` | Lightroom plugin: `Poller.lua` (transport), `Ops.lua` (jobs), `Json.lua`, `Config.lua` |
| `docs/develop-settings.md` | Develop setting keys the adapter knows about |
| `tests/` | Real bridge + real daemon + the real plugin Lua (Lua 5.1 via `lupa`) against a fake Lightroom SDK |

## Tests

```bash
pip install lupa pytest
python -m pytest adapters/lightroom_adapter/tests -q
```

The tests cover the shell side, the daemon, pairing and every plugin op against `tests/lr_mock.lua`, a fake of the Lightroom
SDK. They do **not** run inside real Lightroom: SDK calls that the fake only approximates (export sessions, preview requests,
`batchGetRawMetadata`, collection lookups, develop-key names) should be smoke-tested once on a real catalog, starting with
`ctx`, `find`, `get`, then `dev` on a throwaway photo.

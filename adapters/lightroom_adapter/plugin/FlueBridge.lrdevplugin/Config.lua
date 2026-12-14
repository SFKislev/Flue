-- Port of the local Flue daemon. Must match the shell side (FLUE_LIGHTROOM_PORT / --port).
-- Change it with:  python lightroom_bridge.py setport N   (then reload the plugin).
return {
  host = '127.0.0.1',
  port = 47822,
}

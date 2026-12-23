"""Tests for the Lightroom adapter, minus Lightroom itself.

    lightroom_bridge.py (real) -> daemon (real, auto-started) <- Poller.lua (real) + Ops.lua (real) -> fake Lightroom SDK (lr_mock.lua)

The Lua runs in Lua 5.1 (what Lightroom embeds) through `lupa`. Run:
    python -m pytest adapters/lightroom_adapter/tests -v
"""

import base64
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

try:
    from lupa.lua51 import LuaRuntime
except ImportError:  # pragma: no cover
    LuaRuntime = None

HERE = Path(__file__).resolve().parent
ADAPTER = HERE.parent
REPO = ADAPTER.parents[1]
PLUGIN = ADAPTER / "plugin" / "FlueBridge.lrdevplugin"
BRIDGE = ADAPTER / "lightroom_bridge.py"


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def http(method, url, body, token):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-Bridge-Token"] = token
    req = urllib.request.Request(url, data=body.encode() if body else None, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            return r.read().decode(), r.status
    except urllib.error.HTTPError as e:
        return e.read().decode(), e.code
    except OSError:
        return "", 0


class Host:
    def sleep(self, s):
        time.sleep(min(float(s), 0.05))

    def b64(self, s):
        return base64.b64encode(s if isinstance(s, bytes) else str(s).encode("latin-1")).decode()

    def http(self, method, url, body, token):
        return http(method, url, body, token)


def new_runtime(port):
    lua = LuaRuntime(unpack_returned_tuples=True)
    host = Host()
    lua.execute(f"package.path = '{PLUGIN}/?.lua;{HERE}/?.lua;' .. package.path")
    mock = lua.eval("function(...) return dofile(...) end")(str(HERE / "lr_mock.lua"))(host)
    lua.globals()["_LR"] = mock
    lua.globals()["_PLUGIN"] = lua.table()
    lua.execute("import = function(name) return _LR.modules[name] end")
    # Point the plugin at the test daemon port without touching the shipped Config.lua.
    lua.execute(f"package.loaded['Config'] = {{ host = '127.0.0.1', port = {port} }}")
    return lua, mock


SPECS = [
    # uuid, name, rating, pick, dev
    dict(uuid="U1", name="IMG_0001.CR3", rating=5, dev={"Exposure2012": 0.4, "Contrast2012": 20, "Highlights2012": -40, "Shadows2012": 30, "Vibrance": 10, "Temperature": 5200}),
    dict(uuid="U2", name="IMG_0002.CR3", rating=4, dev={"Exposure2012": -0.2, "Contrast2012": 30, "Highlights2012": -60, "Shadows2012": 20, "Vibrance": 20, "Clarity2012": 5}),
    dict(uuid="U3", name="IMG_0003.CR3", rating=5, pick=1, dev={"Contrast2012": 10, "Highlights2012": -20, "Shadows2012": 40, "GrainAmount": 15}),
    dict(uuid="U4", name="IMG_0004.CR3", rating=5, dev={"Temperature": 5500}),           # rated but never edited
    dict(uuid="U5", name="IMG_0005.CR3", rating=2, dev={"Contrast2012": 90}),            # edited but low rated
    dict(uuid="U6", name="IMG_0006.CR3", rating=0, keywords=["beach", "sunset"], dev={}),
]


@unittest.skipIf(LuaRuntime is None, "lupa (Lua 5.1) is not installed: pip install lupa")
class LightroomAdapterTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.port = free_port()
        cls.env = dict(os.environ, HOME=cls.tmp.name, APPDATA=cls.tmp.name, TMPDIR=cls.tmp.name,
                       FLUE_LIGHTROOM_PORT=str(cls.port), PYTHONIOENCODING="utf-8")
        cls.lua, cls.lr = new_runtime(cls.port)
        for spec in SPECS:
            lua_spec = cls.lua.table()
            for k, v in spec.items():
                if isinstance(v, dict):
                    t = cls.lua.table()
                    for kk, vv in v.items():
                        t[kk] = vv
                    lua_spec[k] = t
                elif isinstance(v, list):
                    t = cls.lua.table()
                    for i, vv in enumerate(v, 1):
                        t[i] = vv
                    lua_spec[k] = t
                else:
                    lua_spec[k] = v
            cls.lr.add_photo(lua_spec)
        cls.poller = cls.lua.eval("require")("Poller")
        cls.ops = cls.lua.eval("require")("Ops")
        cls.json = cls.lua.eval("require")("Json")
        cls._pair()

    @classmethod
    def tearDownClass(cls):
        cls.run_bridge("stop")
        cls.tmp.cleanup()

    # -- helpers

    @classmethod
    def popen(cls, *args, stdin=None):
        return subprocess.Popen([sys.executable, str(BRIDGE), *args], stdin=subprocess.PIPE if stdin else subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=cls.env, text=True)

    @classmethod
    def run_bridge(cls, *args, stdin=None):
        """Run a bridge command that needs no plugin (status, pair, style show...)."""
        p = cls.popen(*args, stdin=stdin)
        out, err = p.communicate(stdin, timeout=60)
        return p.returncode, out, err

    @classmethod
    def _pair(cls):
        cls.run_bridge("status")  # starts the daemon
        for _ in range(3):
            cls.poller.step()  # pair-request + pair-status (pending)
        code, out, err = cls.run_bridge("pair", "--approve")
        assert code == 0, (out, err)
        cls.poller.step()  # picks the token up
        assert cls.lr.prefs["token"], "plugin did not receive a token"

    def call(self, *args, stdin=None):
        """Run a bridge command that needs Lightroom; the Poller serves it from this thread."""
        p = self.popen(*args, stdin=stdin)
        if stdin:
            p.stdin.write(stdin)
            p.stdin.close()
            p.stdin = None
        deadline = time.time() + 60
        while p.poll() is None and time.time() < deadline:
            self.poller.step()
            try:
                p.wait(timeout=3)
            except subprocess.TimeoutExpired:
                pass
        out, err = p.communicate(timeout=10)
        return p.returncode, (json.loads(out) if out.strip() else None), (json.loads(err) if err.strip() else None)

    def ok(self, *args, **kw):
        code, out, err = self.call(*args, **kw)
        self.assertEqual(code, 0, err)
        return out

    def photo(self, uuid):
        return next(p for p in self.lr.photos.values() if p.uuid == uuid)

    def dev(self, uuid):
        return dict(self.photo(uuid).dev.items())

    def last_undo(self):
        return self.lr.undo[len(self.lr.undo)]

    def select(self, *uuids):
        sel = self.lr.selection
        for k in list(sel.keys()):
            del sel[k]
        for i, u in enumerate(uuids, 1):
            sel[i] = self.photo(u)

    # -- json

    def test_json_round_trip(self):
        enc = self.json.encode
        self.assertEqual(enc(self.lua.eval("{a=1, b={1,2,3}, c='x\"y\\n', d=true}")), '{"a":1,"b":[1,2,3],"c":"x\\"y\\n","d":true}')
        self.assertEqual(enc(self.lua.eval("{}")), "{}")
        self.assertEqual(enc(self.lua.eval("require('Json').array({})")), "[]")
        self.assertEqual(enc(self.lua.eval("{0.5, 1e20}")), "[0.5,1e+20]")
        d = self.json.decode('{"s":"caf\\u00e9 \\ud83d\\ude00","n":-1.5e2,"a":[true,false],"o":{}}')
        self.assertEqual(d["s"], "café 😀")
        self.assertEqual(d["n"], -150)
        self.assertEqual(d["a"][1], True)
        with self.assertRaises(Exception):
            self.json.decode('{"a":1} x')

    # -- reads

    def test_ctx(self):
        r = self.ok("ctx")
        self.assertEqual(r["catalog"], "Test Catalog.lrcat")
        self.assertEqual(r["module"], "develop")
        self.assertEqual(r["version"], "14.1")

    def test_find_filters(self):
        r = self.ok("find", "--scope", "catalog", "--min-rating", "4")
        self.assertEqual([x["id"] for x in r["rows"]], ["U1", "U2", "U3", "U4"])
        r = self.ok("find", "--scope", "catalog", "--min-rating", "4", "--edited")
        self.assertEqual([x["id"] for x in r["rows"]], ["U1", "U2", "U3"])
        r = self.ok("find", "--scope", "catalog", "--keyword", "sunset")
        self.assertEqual([x["id"] for x in r["rows"]], ["U6"])
        r = self.ok("find", "--scope", "catalog", "--pick", "pick")
        self.assertEqual([x["id"] for x in r["rows"]], ["U3"])
        r = self.ok("find", "--scope", "catalog", "--limit", "2")
        self.assertEqual((len(r["rows"]), r["total"], r["more"]), (2, len(self.lr.photos), True))

    def test_get_groups_and_selection(self):
        self.select("U1")
        r = self.ok("get", "--keys", "tone")
        self.assertEqual(r["photos"][0]["id"], "U1")
        self.assertEqual(r["photos"][0]["dev"]["Contrast2012"], 20)
        self.assertNotIn("Vibrance", r["photos"][0]["dev"])
        self.assertTrue(r["photos"][0]["edited"])
        r = self.ok("get", "U6", "--keys", "Contrast2012,Dehaze")
        self.assertNotIn("Dehaze", r["photos"][0]["dev"])

    # -- writes

    def test_dev_absolute_relative_and_clamp(self):
        self.photo("U6").dev["Exposure2012"] = 0
        r = self.ok("dev", "U6", "Exposure2012=0.5", "Contrast2012=15")
        self.assertEqual(self.dev("U6")["Exposure2012"], 0.5)
        self.assertEqual(r["changed"], 1)
        self.ok("dev", "U6", "Exposure2012=0.25", "--rel")
        self.assertEqual(self.dev("U6")["Exposure2012"], 0.75)
        r = self.ok("dev", "U6", "Contrast2012=500")
        self.assertEqual(self.dev("U6")["Contrast2012"], 100)
        self.assertEqual(r["clamped"], ["Contrast2012"])
        self.assertEqual(self.last_undo(), "Flue: develop")  # one undo step per call

    def test_dev_uses_selection_when_no_ids(self):
        self.select("U2", "U3")
        self.ok("dev", "Whites2012=7")
        self.assertEqual((self.dev("U2")["Whites2012"], self.dev("U3")["Whites2012"]), (7, 7))

    def test_dev_without_selection_fails_cleanly(self):
        self.select()
        code, _, err = self.call("dev", "Whites2012=1")
        self.assertEqual(code, 1)
        self.assertEqual(err["code"], "NO_SELECTION")

    def test_meta(self):
        r = self.ok("meta", "U6", "--rating", "3", "--pick", "reject", "--label", "red", "--title", "Dusk",
                    "--add-kw", "dusk,sea", "--collection", "Best of")
        self.assertEqual(r["changed"], 1)
        p = self.photo("U6")
        self.assertEqual((p.raw["rating"], p.raw["pickStatus"], p.raw["label"], p.raw["title"]), (3, -1, "Red", "Dusk"))
        self.assertIn("dusk", list(p.keywords.values()))
        self.assertEqual(len(self.lr.collections["Best of"].photos), 1)
        self.ok("meta", "U6", "--rm-kw", "dusk")
        self.assertNotIn("dusk", list(p.keywords.values()))

    def test_presets(self):
        r = self.ok("presets")
        self.assertEqual(r["folders"][0]["presets"], ["Warm Film", "B&W High Contrast"])
        self.ok("preset", "warm film", "U6")
        self.assertEqual(self.dev("U6")["Temperature"], 6000)
        code, _, err = self.call("preset", "Nope", "U6")
        self.assertEqual(err["code"], "NO_SUCH_PRESET")

    def test_shot_writes_jpeg_and_reflects_edits(self):
        out = Path(self.tmp.name) / "shot.jpg"
        self.photo("U6").dev["Exposure2012"] = 1
        r = self.ok("shot", "U6", "--maxpx", "512", "-o", str(out))
        self.assertEqual(r["path"], str(out.resolve()))
        self.assertEqual(out.read_bytes(), b"JPEGBYTES:1")
        self.assertEqual(dict(self.lr.last_thumb.items()), {"w": 512, "h": 512})

    def test_export_and_import(self):
        d = Path(self.tmp.name) / "out"
        r = self.ok("export", "U1", "--dir", str(d), "--format", "tiff")
        self.assertEqual(r["format"], "TIFF")
        self.assertEqual((r["bitdepth"], r["colorspace"]), (16, "AdobeRGB"))
        self.assertEqual(r["files"], [str((d / "IMG_0001.tif").resolve())])
        r = self.ok("export", "U1", "--dir", str(d), "--format", "jpeg", "--maxpx", "2048", "--quality", "80")
        self.assertEqual(r["files"], [str((d / "IMG_0001.jpg").resolve())])  # only the new file is reported
        settings = dict(self.lr.exports[len(self.lr.exports)].items())
        self.assertEqual((settings["LR_jpeg_quality"], settings["LR_size_maxWidth"], settings["LR_export_colorSpace"]), (0.8, 2048, "sRGB"))
        f = Path(self.tmp.name) / "edited.tif"
        f.write_bytes(b"x")
        r = self.ok("import", str(f), "--collection", "From Photoshop")
        self.assertEqual(len(r["added"]), 1)
        self.assertEqual(self.lr.added[len(self.lr.added)], str(f.resolve()))
        code, _, err = self.call("import", str(Path(self.tmp.name) / "missing.tif"))
        self.assertEqual(err["code"], "BAD_INPUT")

    def test_eval_lua(self):
        r = self.ok("eval", "--stdin", stdin="return #catalog:getAllPhotos()")
        self.assertEqual(r["value"], len(self.lr.photos))
        code, _, err = self.call("eval", "--stdin", stdin="return (")
        self.assertEqual(err["code"], "SYNTAX")
        code, _, err = self.call("eval", "--stdin", stdin="error('boom')")
        self.assertEqual(err["code"], "LUA_ERROR")

    def test_json_job_via_stdin(self):
        r = self.ok("--stdin", stdin='{"op":"ctx"}')
        self.assertEqual(r["catalog"], "Test Catalog.lrcat")
        code, _, err = self.call("--stdin", stdin='{"op":"nope"}')
        self.assertEqual(err["code"], "UNKNOWN_OP")

    # -- style

    def test_style_learn_show_apply(self):
        r = self.ok("style", "learn", "--min-rating", "4", "--name", "t")
        self.assertEqual(r["photosUsed"], 3)  # U1,U2,U3: rated >=4 AND edited (U4 unedited, U5 low rated)
        profile = json.loads(Path(r["file"]).read_text())
        self.assertEqual(profile["keys"]["Highlights2012"]["median"], -40)
        self.assertEqual(profile["keys"]["Contrast2012"]["median"], 20)
        self.assertAlmostEqual(profile["keys"]["Vibrance"]["used"], 0.67, places=2)
        self.assertTrue(any("Highlights -40" in s for s in profile["summary"]))

        code, out, _ = self.run_bridge("style", "show", "--name", "t")
        self.assertEqual(code, 0)
        self.assertNotIn('"keys"', out)
        self.run_bridge("style", "note", "--name", "t", "keep skin tones warm")
        shown = json.loads(self.run_bridge("style", "show", "--name", "t")[1])
        self.assertEqual(shown["notes"], ["keep skin tones warm"])

        code, out, _ = self.run_bridge("style", "apply", "--name", "t", "--dry-run", "--strength", "0.5")
        dry = json.loads(out)["settings"]
        self.assertEqual(dry["Highlights2012"], -20)
        self.assertNotIn("Exposure2012", dry)   # scene-specific
        self.assertNotIn("Temperature", dry)    # absolute
        self.assertNotIn("Clarity2012", dry)    # median is 0: applying it would only clobber the photo

        self.photo("U6").dev["Highlights2012"] = 0
        r = self.ok("style", "apply", "--name", "t", "U6")
        self.assertEqual(self.dev("U6")["Highlights2012"], -40)
        self.assertEqual(self.dev("U6")["Contrast2012"], 20)
        self.assertEqual(self.last_undo(), "Flue: style t")
        self.assertEqual(r["changed"], 1)

    def test_style_errors(self):
        code, _, err = self.call("style", "learn", "--scope", "collection:Nope")
        self.assertEqual((code, err["code"]), (1, "NO_SUCH_COLLECTION"))
        code, out, err = self.run_bridge("style", "show", "--name", "does-not-exist")
        self.assertEqual(code, 1)
        self.assertIn("No style profile", json.loads(err)["error"])


if __name__ == "__main__":
    unittest.main()

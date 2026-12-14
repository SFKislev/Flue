"""Tests for `camera_raw_bridge.py batch` without Photoshop.

The real bridge and batch runner run for real; a fake photoshop_bridge.py plays Photoshop. It recognises each generated script by its
content, logs the step, and returns scripted results (a per-file mean luminance, optional failures).

    python -m pytest adapters/photoshop_adapter/tests/test_batch.py -q
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ADAPTER = HERE.parent
sys.path.insert(0, str(ADAPTER.parents[1]))
sys.path.insert(0, str(ADAPTER))

import batch  # noqa: E402

BRIDGE = ADAPTER / "camera_raw_bridge.py"

FAKE = r'''
import json, os, re, sys
code = sys.stdin.read()
cfg = json.load(open(os.environ["FAKE_CFG"]))
state_path = os.environ["FAKE_STATE"]
state = json.load(open(state_path)) if os.path.exists(state_path) else {"current": None, "log": []}

def done(step, result=None):
    state["log"].append(step if not state["current"] else step + ":" + state["current"])
    json.dump(state, open(state_path, "w"))
    print(json.dumps({"ok": True, "result": result if result is not None else {"ok": True}}))
    sys.exit(0)

def fail(step, msg):
    state["log"].append(step + "!")
    json.dump(state, open(state_path, "w"))
    print(json.dumps({"ok": True, "result": {"ok": False, "code": "STEP_FAILED", "error": msg}}))
    sys.exit(0)

if "app.open(f)" in code or "new CameraRAWOpenOptions" in code:
    name = re.search(r'new File\("([^"]+)"\)', code).group(1).split("/")[-1]
    state["current"] = name
    if name in cfg.get("failOpen", []):
        state["current"] = None
        fail("open", "cannot open " + name)
    done("open", {"ok": True, "doc": name, "w": 6000, "h": 4000, "raw": False})
if "app: app.name" in code:
    done("ctx", {"ok": True, "doc": {"name": state["current"], "meanLuminance": cfg["means"].get(state["current"], 100)}})
if "Flue: adjustments" in code:
    m = re.search(r"ADJ_EXPOSURE\(([-0-9.]+)", code)
    done("adjust" + ("(ev=" + m.group(1) + ")" if m else ""), {"ok": True, "layers": ["Flue Exposure"], "replaced": 0, "meanBefore": 90, "meanAfter": 95})
if "Flue: colour grade" in code:
    done("grade")
if "Flue: sharpen" in code:
    done("sharpen")
if "doc.saveAs" in code:
    path = re.search(r'new File\("([^"]+)"\)', code).group(1)
    if state["current"] in cfg.get("failSave", []):
        fail("save", "disk full")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    open(path, "w").write("fake jpeg")
    done("save", {"ok": True, "path": path, "format": "jpeg"})
if "DONOTSAVECHANGES" in code and "WRONG_DOCUMENT" in code:
    cur = state["current"]
    state["log"].append("close:" + str(cur))
    state["current"] = None
    json.dump(state, open(state_path, "w"))
    print(json.dumps({"ok": True, "result": {"ok": True, "closed": True}}))
    sys.exit(0)
fail("unknown", "unrecognised script")
'''


class BatchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.src = root / "shoot"
        self.src.mkdir()
        self.out = root / "shoot" / "edited"
        self.fake = root / "fake_bridge.py"
        self.fake.write_text(FAKE)
        self.cfg = root / "cfg.json"
        self.state = root / "state.json"
        self.recipe = root / "recipe.json"
        self.write_cfg()
        self.write_recipe({"settings": {"Contrast2012": 8}, "target_mean": 110, "grade": {"warmth": 5}, "sharpen": "medium"})

    def tearDown(self):
        self.tmp.cleanup()

    def write_cfg(self, **kw):
        cfg = {"means": {}, "failOpen": [], "failSave": []}
        cfg.update(kw)
        self.cfg.write_text(json.dumps(cfg))

    def write_recipe(self, recipe):
        self.recipe.write_text(json.dumps(recipe))

    def photos(self, *names):
        for n in names:
            (self.src / n).write_text("original " + n)

    def run_batch(self, *extra):
        env = dict(os.environ, FLUE_PHOTOSHOP_BRIDGE=str(self.fake), FAKE_CFG=str(self.cfg), FAKE_STATE=str(self.state))
        p = subprocess.run([sys.executable, str(BRIDGE), "batch", "--source", str(self.src), "--out", str(self.out), "--recipe", str(self.recipe), *extra],
                           capture_output=True, text=True, env=env)
        out = json.loads(p.stdout) if p.stdout.strip() else None
        err = json.loads(p.stderr) if p.stderr.strip() else None
        return p.returncode, out, err

    def log(self):
        return json.loads(self.state.read_text())["log"] if self.state.exists() else []

    def test_edits_every_photo_into_copies_and_never_touches_originals(self):
        self.photos("A.jpg", "B.JPG", "notes.txt")
        code, out, _ = self.run_batch()
        self.assertEqual(code, 0)
        self.assertEqual((out["found"], out["edited"], out["failed"]), (2, 2, 0))
        self.assertTrue((self.out / "A_v2.jpg").exists() and (self.out / "B_v2.jpg").exists())
        self.assertEqual((self.src / "A.jpg").read_text(), "original A.jpg")
        self.assertEqual(self.log()[:7], ["open:A.jpg", "ctx:A.jpg", "adjust(ev=0.3):A.jpg", "grade:A.jpg", "sharpen:A.jpg", "save:A.jpg", "close:A.jpg"])

    def test_exposure_is_scaled_to_each_photos_brightness(self):
        self.photos("dark.jpg", "ok.jpg", "bright.jpg")
        self.write_cfg(means={"dark.jpg": 80, "ok.jpg": 111, "bright.jpg": 160})
        code, out, _ = self.run_batch("--report", str(Path(self.tmp.name) / "report.json"))
        self.assertEqual(code, 0)
        report = json.loads(Path(out["report"]).read_text())
        ev = {Path(r["file"]).name: r["ev"] for r in report["edited"]}
        self.assertGreater(ev["dark.jpg"], 0.3)             # 2.2 * log2(110/80) = 1.0, clamped to max_ev 0.6
        self.assertEqual(ev["dark.jpg"], 0.6)
        self.assertEqual(ev["ok.jpg"], 0.0)                 # within the dead band: no exposure layer for it
        self.assertEqual(ev["bright.jpg"], -0.6)
        self.assertIn("adjust(ev=0.6):dark.jpg", self.log())
        self.assertIn("adjust(ev=-0.6):bright.jpg", self.log())
        self.assertIn("adjust:ok.jpg", self.log())          # contrast layer only

    def test_exposure_for_matches_the_measured_relationship(self):
        r = {"target": 98.97, "max_ev": 1.5}
        self.assertAlmostEqual(batch.exposure_for(90.67, r), 0.28, delta=0.03)       # +0.30 EV took 90.67 to 98.97 on the real Photoshop
        self.assertEqual(batch.exposure_for(None, r), 0.0)
        self.assertEqual(batch.exposure_for(100, {"target": None, "max_ev": 1}), 0.0)

    def test_rerun_skips_finished_photos_and_never_overwrites(self):
        self.photos("A.jpg", "B.jpg")
        self.run_batch()
        (self.out / "A_v2.jpg").write_text("user touched this")
        code, out, _ = self.run_batch()
        self.assertEqual((code, out["edited"], out["alreadyDone"]), (0, 0, 2))
        self.assertEqual((self.out / "A_v2.jpg").read_text(), "user touched this")

    def test_one_failure_is_reported_and_the_rest_still_run(self):
        self.photos("A.jpg", "B.jpg", "C.jpg")
        self.write_cfg(failSave=["B.jpg"])
        code, out, err = self.run_batch()
        self.assertEqual(code, 1)
        self.assertEqual((err["code"], err["edited"], err["failed"]), ("BATCH_INCOMPLETE", 2, 1))
        self.assertEqual(err["failures"][0]["step"], "save")
        self.assertIn("close:B.jpg", self.log())             # the failed photo is still closed, without saving
        self.assertFalse((self.out / "B_v2.jpg").exists())

    def test_stops_after_three_failures_in_a_row(self):
        self.photos("A.jpg", "B.jpg", "C.jpg", "D.jpg", "E.jpg")
        self.write_cfg(failOpen=["A.jpg", "B.jpg", "C.jpg"])
        code, _, err = self.run_batch()
        self.assertEqual(code, 1)
        self.assertTrue(err["aborted"])
        self.assertEqual((err["failed"], err["remaining"]), (3, 2))
        self.assertIn("run the same command again", err["error"])

    def test_dry_run_limit_and_naming(self):
        self.photos("IMG_1.jpg", "IMG_1.jpeg", "IMG_2.jpg", "IMG_3.jpg")
        code, out, _ = self.run_batch("--dry-run")
        self.assertEqual((code, out["toEdit"]), (0, 4))
        self.assertEqual(self.log(), [])
        names = sorted(Path(p["out"]).name for p in out["plan"])
        self.assertEqual(names, ["IMG_1_jpeg_v2.jpg", "IMG_1_jpg_v2.jpg", "IMG_2_v2.jpg", "IMG_3_v2.jpg"])   # shared stems keep the extension
        code, out, _ = self.run_batch("--limit", "2")
        self.assertEqual(out["edited"], 2)
        self.assertEqual(len(list(self.out.glob("*.jpg"))), 2)

    def test_output_folder_inside_the_source_is_never_scanned(self):
        self.photos("A.jpg")
        self.run_batch()
        code, out, _ = self.run_batch("--recursive")
        self.assertEqual((out["found"], out["alreadyDone"]), (1, 1))

    def test_recipe_refuses_per_photo_steps_and_bad_values(self):
        self.photos("A.jpg")
        for recipe in ({"crop": {"ratio": "4:5"}, "sharpen": "medium"}, {"face": {"lift": 0.3}}, {"mystery": 1}, {}, {"target_mean": 5},
                       {"settings": {"Exposure2012": 9}}, {"sharpen": "huge"}, {"grade": {"warmth": 500}}):
            self.write_recipe(recipe)
            code, _, err = self.run_batch()
            self.assertEqual((code, err["code"]), (1, "BAD_INPUT"), recipe)
        self.assertEqual(self.log(), [])

    def test_exposure_in_settings_is_ignored_in_favour_of_target_mean(self):
        self.photos("A.jpg")
        self.write_recipe({"settings": {"Exposure2012": 1.0, "Contrast2012": 5}})
        code, _, _ = self.run_batch()
        self.assertEqual(code, 0)
        self.assertIn("adjust:A.jpg", self.log())            # no ev= : the fixed exposure was dropped

    def test_suffix_cannot_be_empty(self):
        self.photos("A.jpg")
        code, _, err = self.run_batch("--suffix", "")
        self.assertEqual((code, err["code"]), (1, "BAD_INPUT"))


if __name__ == "__main__":
    unittest.main()

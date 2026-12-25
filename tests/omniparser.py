"""OmniParser screen.parse tests: fallback + mocked parser (v1.3).

No torch/weights needed: missing-deps path and a fake parser injected
into the module cache. Run: python3 tests/omniparser.py
"""
import importlib.util
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location(
    "link2link", os.path.join(ROOT, "link2link.py"))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

fails = []


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name, extra if not cond else "")
    if not cond:
        fails.append(name)


check("v1.3", m.VERSION == "1.3" and m.BUILD_LABEL == "v1.3 change 6", m.BUILD_LABEL)
tool = [t for t in m.TOOLS if t[0] == "screen.parse"]
check("screen.parse tool, screen_sharing permission",
      len(tool) == 1 and tool[0][1] == "screen_sharing", tool)
check("screen.parse schema present",
      "boxThreshold" in m.TOOL_SCHEMAS["screen.parse"]["properties"])
check("pause gates screen.parse",
      m.pause_blocks("screen.parse", "screen_sharing"))
check("screen.parse not consequential (read-only, no approval)",
      "screen.parse" not in m.CONSEQUENTIAL)

# --- fallback: nothing configured ---
os.environ.pop("LINK2LINK_OMNIPARSER_DIR", None)
m.STATE.cfg["omniparser_dir"] = ""
m._omniparser_parser = None
r = m.screen_parse({"engine": "omniparser"})
check("fallback available:false", r["available"] is False, r)
check("fallback empty elements, no guessed coords",
      r["elements"] == [] and r["count"] == 0)
check("fallback names exact missing piece",
      any("LINK2LINK_OMNIPARSER_DIR" in x for x in r["missing"]), r)
check("fallback install steps mention v2 weights + refs/pr/37",
      any("icon_detect_v3" in s and "refs/pr/37" in s
          for s in r["installSteps"]), r["installSteps"])

# --- fallback: dir set but weights missing ---
import tempfile
with tempfile.TemporaryDirectory() as td:
    os.environ["LINK2LINK_OMNIPARSER_DIR"] = td
    r = m.screen_parse({"engine": "omniparser"})
    check("missing weights named exactly",
          r["available"] is False and any(
              "icon_detect_v3/model.pt" in x for x in r["missing"])
          and any("icon_caption_florence" in x for x in r["missing"])
          and any("util/omniparser.py" in x for x in r["missing"]), r)
    os.environ.pop("LINK2LINK_OMNIPARSER_DIR", None)

# --- mocked parser: normalized + pixel boxes, upstream tuple form ---
class FakeParser:
    def parse(self, image_base64):
        assert image_base64  # captured frame handed over as base64
        return ("som-image", {0: [0.3, 0.4]}, [
            {"type": "icon", "content": "Play",
             "bbox": [0.2, 0.3, 0.4, 0.5], "interactivity": True},
            {"type": "text", "content": "YouTube",
             "bbox": [960, 540, 1920, 1080], "interactivity": False},
            {"type": "icon", "content": "no box"},
        ])


m.capture_screen = lambda max_width=1920, quality=80: (
    b"\xff\xd8fakejpeg", "jpeg", 1920, 1080)
m.foreground_window = lambda: {"title": "Chrome", "pid": 1}
m._omniparser_parser = FakeParser()
m._omniparser_key = ("", 0.05)
# _load_omniparser would rebuild for a real dir; bypass via cache key:
m._load_omniparser = lambda threshold: m._omniparser_parser
r = m.screen_parse({})
check("mocked available:true", r["available"] is True, r)
check("mocked count 2 (boxless skipped)", r["count"] == 2, r)
e0, e1 = r["elements"]
check("element id/type/content", e0["id"] == 0
      and e0["type"] == "icon" and e0["content"] == "Play", e0)
check("normalized bbox+center for click",
      e0["bbox"] == [0.2, 0.3, 0.4, 0.5]
      and e0["center"] == {"x": 0.3, "y": 0.4}, e0)
check("pixel bbox normalized by frame size",
      e1["bbox"] == [0.5, 0.5, 1.0, 1.0]
      and e1["center"] == {"x": 0.75, "y": 0.75}, e1)


# --- built-in engine: synthetic PNG, stdlib decode + regions ---
W, H = 640, 360
rgb = bytearray([255] * (W * H * 3))
def rect(x1, y1, x2, y2, v=0):
    for yy in range(y1, y2):
        for xx in range(x1, x2):
            j = (yy * W + xx) * 3
            rgb[j:j + 3] = bytes([v, v, v])
rect(40, 40, 220, 90)      # button-like block
rect(400, 200, 580, 250)   # second block
for i in range(8):         # text-like strokes
    rect(60 + i * 18, 300, 70 + i * 18, 330)
png = m._png_encode_rgb(W, H, bytes(rgb))
check("stdlib png decode", m._decode_png_gray(png)[:2] == (W, H))
m.capture_screen = lambda max_width=1920, quality=80: (png, "png", W, H)
m._omniparser_parser = None
r = m.screen_parse({"engine": "builtin"})
check("builtin available:true", r["available"] is True
      and r["engine"] == "builtin", r)
check("builtin regions found", r["count"] >= 2
      and any(e["type"] == "region" for e in r["elements"]), r)
check("builtin bbox/center normalized",
      all(0 <= e["bbox"][0] < e["bbox"][2] <= 1
          and 0 <= e["center"]["x"] <= 1 for e in r["elements"]), r)
r = m.screen_parse({})  # auto, no OmniParser -> builtin, no download
check("auto falls back to builtin", r["available"] is True
      and r["engine"] == "builtin", r)
# builtin honest false: undecodable frame + no tesseract
m.capture_screen = lambda max_width=1920, quality=80: (
    b"\xff\xd8fakejpeg", "jpeg", 1920, 1080)
_real_which = m.shutil.which
m.shutil.which = lambda name: None
r = m.screen_parse({"engine": "builtin"})
check("builtin available:false honest", r["available"] is False
      and r["elements"] == [] and r["missing"], r)
m.shutil.which = _real_which
# restore mocked-parser capture for dispatch checks
m.capture_screen = lambda max_width=1920, quality=80: (
    b"\xff\xd8fakejpeg", "jpeg", 1920, 1080)
m._omniparser_parser = FakeParser()
m._load_omniparser = lambda threshold: m._omniparser_parser

# --- dispatch permission + pause gating ---
m.STATE.cfg["permissions"]["screen_sharing"] = False
try:
    m.dispatch("screen.parse", {})
    check("permission OFF blocks", False)
except PermissionError:
    check("permission OFF blocks", True)
m.STATE.cfg["permissions"]["screen_sharing"] = True
m.STATE.paused = True
try:
    m.dispatch("screen.parse", {})
    check("paused blocks", False)
except PermissionError:
    check("paused blocks", True)
m.STATE.paused = False
r = m.dispatch("screen.parse", {})
check("dispatch ok when permitted+unpaused", r["available"] is True, r)

print("OMNIPARSER TESTS:", "FAIL %s" % fails if fails else "ALL PASS")
sys.exit(1 if fails else 0)

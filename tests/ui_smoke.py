"""UI smoke test under Xvfb: rainbow border, tap ripple, bind option,
approval expiry card, honest voice/update messages.

Run: xvfb-run -a -s "-screen 0 1280x800x24" python3 tests/ui_smoke.py
Config/log/audit are redirected to a temp dir. Exit 1 on any failure.
"""
import json
import os
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import link2link as m  # noqa: E402

TMP = tempfile.mkdtemp(prefix="l2l-ui-")
m.CONFIG_PATH = os.path.join(TMP, "config.json")
m.LOG_PATH = os.path.join(TMP, "startup.log")
m.AUDIT_PATH = os.path.join(TMP, "audit.jsonl")
ST = m.STATE
ST.cfg.update({"bind": "0.0.0.0", "port": 18767, "autostart": False,
               "approved_folder": TMP})
ST.cfg["permissions"] = dict(m.DEFAULT_CONFIG["permissions"])
ST.paused = False
ST.server = None

FAILURES = []


def check(name, cond, detail=""):
    print("%-7s %-46s %s" % ("PASS" if cond else "FAIL", name, detail),
          flush=True)
    if not cond:
        FAILURES.append(name)


thread = threading.Thread(target=m.run_ui, daemon=True)
thread.start()
for _ in range(100):
    if ST.ui is not None:
        break
    time.sleep(0.1)
check("UI starts", ST.ui is not None)
if ST.ui is None:
    sys.exit(1)
ui = ST.ui
done = threading.Event()
results = {}


def on_ui(fn):
    """Run fn on the Tk thread and wait for it."""
    box = {}
    ev = threading.Event()

    def wrap():
        try:
            box["value"] = fn()
        except Exception as e:  # noqa: BLE001
            box["error"] = "%s: %s" % (type(e).__name__, e)
        ev.set()
    ui.root.after(0, wrap)
    ev.wait(timeout=10)
    return box


# Bind option in Settings
box = on_ui(lambda: ui.bind_lbl.cget("text"))
check("Settings shows bind 0.0.0.0:18767",
      box.get("value") == "Bind: 0.0.0.0:18767", box)
box = on_ui(lambda: (ui._bind_tap(), ST.cfg["bind"])[1])
check("Change bind cycles to 127.0.0.1", box.get("value") == "127.0.0.1",
      box)
box = on_ui(lambda: ui.bind_lbl.cget("text"))
check("bind label updates", box.get("value") == "Bind: 127.0.0.1:18767",
      box)
ST.cfg["bind"] = "0.0.0.0"

# Rainbow border on/off
box = on_ui(lambda: (ui._update_border(True),
                     len(ui._border_wins))[1])
check("rainbow border: 4 strips while controlling",
      box.get("value") == 4, box)
time.sleep(0.4)  # let colour cycle run
box = on_ui(lambda: [w.winfo_exists() for w in ui._border_wins])
check("rainbow border strips exist", box.get("value") == [1, 1, 1, 1],
      box)
box = on_ui(lambda: (ui._update_border(False),
                     len(ui._border_wins))[1])
check("rainbow border removed when control stops",
      box.get("value") == 0, box)

# Tap ripple appears then cleans itself up
ui.show_tap_ripple(0.5, 0.5)
time.sleep(0.25)
box = on_ui(lambda: len(ui._ripples))
check("tap ripple window shown", (box.get("value") or 0) >= 1, box)
time.sleep(0.9)
box = on_ui(lambda: len(ui._ripples))
check("tap ripple cleans up", box.get("value") == 0, box)

# Honest voice / update messages
on_ui(lambda: ui._mic_tap()); time.sleep(0.3)
box = on_ui(lambda: ui.flash_lbl.cget("text"))
check("mic tap: honest voice/Gemini not-built message",
      "not built yet" in str(box.get("value")), box)
on_ui(lambda: ui._update_tap()); time.sleep(0.3)
box = on_ui(lambda: ui.flash_lbl.cget("text"))
check("update tap: honest no-update-server message",
      "no update server" in str(box.get("value")), box)

# Expired approval card disappears (timeout = deny)
ST.approvals["oldtest"] = {
    "tool": "files.write", "args_summary": {"name": "x.txt"},
    "fingerprint": "x", "status": "pending",
    "ts": int(time.time()) - m.APPROVAL_TTL_SEC - 1}
box = on_ui(lambda: (ui._fill_approvals(),
                     ST.approvals["oldtest"]["status"])[1])
check("expired approval card removed, status expired",
      box.get("value") == "expired", box)
box = on_ui(lambda: (ui._decide("oldtest", "approved"),
                     ST.approvals["oldtest"]["status"])[1])
check("expired approval cannot be approved late",
      box.get("value") == "expired", box)

# Pause refresh keeps border off
ST.paused = True
box = on_ui(lambda: (ui.refresh(), time.sleep(0.05),
                     len(ui._border_wins))[2])
time.sleep(0.3)
box = on_ui(lambda: len(ui._border_wins))
check("paused: rainbow border off", box.get("value") == 0, box)
ST.paused = False

# Change 9: floating bar + its toggle are gone completely
box = on_ui(lambda: [hasattr(ui, a) for a in
                     ("pill", "pill_cv", "floating_var", "floating_toggle")])
check("no floating bar overlay or toggle objects",
      box.get("value") == [False, False, False, False], box)
check("no floating_bar/pill config keys in defaults",
      not any(k in m.DEFAULT_CONFIG
              for k in ("floating_bar", "pill_x", "pill_y")))
def _all_texts(w, out):
    try:
        out.append(str(w.cget("text")))
    except Exception:
        pass
    for c in w.winfo_children():
        _all_texts(c, out)
    return out
box = on_ui(lambda: _all_texts(ui.root, []))
check("no 'Floating bar' label anywhere in the UI",
      not any("Floating bar" in x for x in (box.get("value") or [])), box)
# Legacy config keys are dropped on load, not re-saved
with open(m.CONFIG_PATH, "w", encoding="utf-8") as f:
    json.dump({"floating_bar": True, "pill_x": 10, "pill_y": 20,
               "token": ST.cfg["token"]}, f)
_loaded = ST._load()
check("legacy floating-bar config keys dropped on load",
      not any(k in _loaded for k in ("floating_bar", "pill_x", "pill_y")))

# Change 1 toward v1.2: Light theme = white/lavender reference,
# Dark stays dark purple, Auto follows OS; floating bar stays gone.
box = on_ui(lambda: (ui._apply_theme("Light"), ui._effective_theme,
                     str(ui.root.cget("bg")))[1:])
check("Light theme applies (light lavender page bg)",
      box.get("value") == ("Light", "#f7f5fc"), box)
box = on_ui(lambda: (ui._apply_theme("Dark"), ui._effective_theme,
                     str(ui.root.cget("bg")))[1:])
check("Dark theme stays dark purple",
      box.get("value") == ("Dark", "#0f0c17"), box)
box = on_ui(lambda: (ui._apply_theme("Auto"), ui._effective_theme)[1])
check("Auto theme resolves via OS probe",
      box.get("value") in ("Light", "Dark"), box)
box = on_ui(lambda: _all_texts(ui.root, []))
check("floating bar still absent after theme switches",
      not any("Floating bar" in x for x in (box.get("value") or [])), box)

# Change 2 toward v1.2: UI scaling helpers (JD 150% photo)
check("ui_scale 96dpi = 1.0", m.ui_scale_for_dpi(96) == 1.0)
check("ui_scale 144dpi = 1.5", m.ui_scale_for_dpi(144) == 1.5)
check("ui_scale clamps 1.0-2.0",
      m.ui_scale_for_dpi(48) == 1.0 and m.ui_scale_for_dpi(384) == 2.0)
check("ui_scale bad input = 1.0", m.ui_scale_for_dpi("x") == 1.0)
box = on_ui(lambda: float(ui.root.tk.call("tk", "scaling")))
check("tk scaling set from DPI", (box.get("value") or 0) > 0, box)
box = on_ui(lambda: ui.root.winfo_width())
check("window sized for layout", (box.get("value") or 0) >= 1000, box)

# Change 3 toward v1.2: true arc corners (JD: Emergency, Pause/Resume,
# token bar, up button more rounded/circular). Geometry: a pill's
# corner arc passes through the 45-degree point at full radius, and
# radius clamps to half the smaller side (up button = circle).
import math as _math
_pts = m.rounded_rect_points(0, 0, 300, 56, 28)
_pairs = list(zip(_pts[::2], _pts[1::2]))
check("pill corner arc at full radius (45deg point)",
      any(abs(x - (272 + 28 * _math.cos(_math.radians(-45)))) < 0.01
          and abs(y - (28 + 28 * _math.sin(_math.radians(-45)))) < 0.01
          for x, y in _pairs), _pairs[:3])
_pts = m.rounded_rect_points(0, 0, 46, 46, 99)
_pairs = list(zip(_pts[::2], _pts[1::2]))
check("radius clamps to half side (circle)",
      all(abs(_math.hypot(x - 23, y - 23) - 23) < 0.01
          for x, y in _pairs), _pairs[:3])
check("zero radius = plain rectangle",
      m.rounded_rect_points(0, 0, 10, 10, 0) == [0, 0, 10, 0, 10, 10, 0, 10])

# Change 6 toward v1.2: Linux/Kali fit - fit scale, measured pills,
# no mapped widget outside the window.
check("fit scale 1024x600 shrinks design", abs(m.fit_ui_scale(96,1024,600)-0.8)<1e-9)
check("fit scale 1920x1080@150% keeps 1.5", m.fit_ui_scale(144,1920,1080)==1.5)
check("fit scale floor 0.65", m.fit_ui_scale(96,640,400)==0.65)
# Change 9: Linux 96dpi on 1920x1080 grows to fill (JD Kali small UI)
check("fit scale 1920x1080@96dpi grows 1.38", abs(m.fit_ui_scale(96,1920,1080)-1.38)<1e-9)
check("fit scale 1280x720 stays 1.0", m.fit_ui_scale(96,1280,720)==1.0)
box = on_ui(lambda: (int(ui.emergency_btn.cget("width")) >= ui.emergency_btn.min_width,
                     int(ui.pause_btn.cget("width")) >= ui.pause_btn.min_width))
check("Pause/Emergency width >= measured text", box.get("value")==(True,True), box)
def _overflow():
    r=ui.root; r.update_idletasks(); bad=[]
    def walk(w):
        if w.winfo_ismapped():
            x,y=w.winfo_rootx()-r.winfo_rootx(),w.winfo_rooty()-r.winfo_rooty()
            if x<-2 or y<-2 or x+w.winfo_width()>r.winfo_width()+2 or y+w.winfo_height()>r.winfo_height()+2:
                bad.append(str(w))
        for c in w.winfo_children(): walk(c)
    walk(r); return bad
box = on_ui(_overflow)
check("no mapped widget cropped outside window", box.get("value")==[], box)

# Change 7 toward v1.2: Light->Dark must restore deep purple card/
# sidebar (duplicate palette values used to remap both to grey), and
# the token bar is a centred max-width column, not full-width stretch.
def _theme_roundtrip():
    ui._apply_theme("Light"); ui.root.update_idletasks()
    ui._apply_theme("Dark"); ui.root.update_idletasks()
    return (str(ui.bar.cget("bg")), str(ui.theme_cv.cget("bg")),
            str(ui.root.cget("bg")))
box = on_ui(_theme_roundtrip)
check("Light->Dark: card/sidebar deep purple, not grey",
      box.get("value")==("#1b1529", "#151020", "#0f0c17"), box)
def _bar_width():
    ui.root.geometry("1600x900"); ui.root.update()
    return ui.bar.winfo_width(), ui.home_wrap.winfo_width()
box = on_ui(_bar_width)
check("token bar centred column 72% (change 9), not full width",
      box.get("value") is not None and box["value"][0] <= 1000
      and box["value"][0] < box["value"][1] - 100, box)


# Change 6: Skydive overlay panel REMOVED completely (JD order) -
# back to change 3 behavior: rainbow border + tap ripple only.
check("no Skydive panel attrs on UI",
      not hasattr(ui, "_robot_win") and not hasattr(ui, "_robot_cv"))
check("no robot overlay helpers in module",
      not hasattr(m, "robot_overlay_visible")
      and not hasattr(m, "robot_eye_offset")
      and not hasattr(m, "robot_eye_step"))
check("no sigma.png bundled beside app",
      not os.path.exists(os.path.join(os.path.dirname(
          os.path.abspath(m.__file__)), "sigma.png")))
check("border + tap ripple still present (change 3 behavior)",
      callable(getattr(ui, "_update_border", None))
      and callable(getattr(ui, "show_tap_ripple", None)))
# refresh() with both perms ON but link stopped: no overlay window
ST.cfg["permissions"]["screen_control"] = True
ST.cfg["permissions"]["screen_sharing"] = True
on_ui(lambda: ui.refresh()); time.sleep(0.3)
box = on_ui(lambda: (hasattr(ui, "_robot_win"), len(ui._border_wins)))
check("refresh: no panel, no border while link stopped",
      box.get("value") == (False, 0), box)
ST.cfg["permissions"]["screen_control"] = False
ST.cfg["permissions"]["screen_sharing"] = False

on_ui(lambda: ui.root.destroy())
thread.join(timeout=5)
print("\n==== UI SMOKE: %s ====" % ("FAIL " + str(FAILURES)
                                   if FAILURES else "ALL PASS"))
sys.stdout.flush()
# Tk ran on a worker thread in this harness; hard-exit avoids Tcl's
# async-delete abort during interpreter teardown masking the result.
os._exit(1 if FAILURES else 0)

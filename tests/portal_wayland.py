"""Wayland portal tests (change 6 toward v1.3).

No real portal exists in the build sandbox, so this verifies:
1. Simulated portal ABSENCE (WAYLAND_DISPLAY set, grim/spectacle dead,
   PyGObject import blocked): capture fails with a clear named error
   carrying the exact install command, probe-once (second call does
   not re-probe), no crash, no black-frame loop, no gnome-screenshot.
2. Install-command backend selection (GNOME vs KDE).
3. Keysym/axis mapping units.
4. Fake active portal session: move/click/scroll/key/type dispatch to
   NotifyPointerMotionAbsolute/NotifyPointerButton/NotifyPointerAxis/
   NotifyKeyboardKeysym with correct arguments; complex text falls
   back to clipboard paste.
5. Fake PipeWire pipeline: appsink frame returned as JPEG; a static
   screen (no new sample) returns the cached last frame.
6. Restore token is in the audit redaction set (never logged).

Run: python3 tests/portal_wayland.py   (exit 1 on any failure)
Real GNOME/KDE portal approval + PipeWire frames can only be proven on
JD's Kali machine - that test is still pending and is NOT claimed here.
"""
import os
import sys
import tempfile
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import link2link as m  # noqa: E402

TMP = tempfile.mkdtemp(prefix="l2l-portal-")
m.CONFIG_PATH = os.path.join(TMP, "config.json")
m.LOG_PATH = os.path.join(TMP, "startup.log")
m.AUDIT_PATH = os.path.join(TMP, "audit.jsonl")
m.STATE.cfg["portal_restore_token"] = ""

FAILURES = []


def check(name, cond, detail=""):
    print("%-7s %-52s %s" % ("PASS" if cond else "FAIL", name, detail),
          flush=True)
    if not cond:
        FAILURES.append(name)


def reset_portal():
    m._portal.update({"state": "idle", "error": "", "capture_error": "",
                      "conn": None, "Gio": None, "GLib": None, "Gst": None,
                      "session": "", "stream": 0, "stream_w": 0,
                      "stream_h": 0, "fd": -1, "pipeline": None,
                      "sink": None, "enc": None, "launch": False,
                      "last_frame": None, "logged": False, "mode": "",
                      "input": False, "screenshot_error": ""})
    m._capture_tool_dead = set()
    m._capture_tool_preferred = ""
    m._capture_tool_logged = ""
    m._capture_last_black = None
    m._capture_last_size = None


# --- 1. simulated portal absence -------------------------------------
os.environ["WAYLAND_DISPLAY"] = "wayland-test"
os.environ["XDG_SESSION_TYPE"] = "wayland"
os.environ["XDG_CURRENT_DESKTOP"] = "GNOME"
os.environ.pop("DESKTOP_SESSION", None)
reset_portal()
m._capture_tool_dead = {"grim", "spectacle"}  # blocked, as on GNOME/KDE
attempts = []
real_start = m._portal_start_session


def counting_start():
    attempts.append(1)
    return real_start()


m._portal_start_session = counting_start
saved_gi = sys.modules.get("gi")
sys.modules["gi"] = None  # import gi -> ImportError (python3-gi absent)
try:
    err1 = err2 = ""
    try:
        m.capture_screen(1280, 65)
    except RuntimeError as e:
        err1 = str(e)
    try:
        m.capture_screen(1280, 65)
    except RuntimeError as e:
        err2 = str(e)
finally:
    if saved_gi is None:
        sys.modules.pop("gi", None)
    else:
        sys.modules["gi"] = saved_gi
    m._portal_start_session = real_start
check("absence: named Wayland portal error", "Wayland portal" in err1,
      err1[:120])
check("absence: exact GNOME install command in error",
      "sudo apt install python3-gi python3-gi-cairo "
      "gir1.2-gstreamer-1.0 gir1.2-gst-plugins-base-1.0 "
      "gstreamer1.0-pipewire "
      "gstreamer1.0-plugins-base gstreamer1.0-plugins-good "
      "xdg-desktop-portal xdg-desktop-portal-gnome" in err1)
check("absence: grim/spectacle failure named too",
      "grim/spectacle failed" in err1)
check("absence: probe-once (no re-probe/popup loop)",
      len(attempts) == 1 and err1 == err2, "attempts=%d" % len(attempts))
check("absence: no gnome-screenshot/flameshot fallback",
      "gnome-screenshot/flameshot deliberately not used" in err1)
# Input absence path: no ydotool in sandbox PATH sense is not assumed;
# call the portal directly - cached failure must raise the same error.
try:
    m._portal_ensure()
    check("absence: _portal_ensure raises cached error", False)
except RuntimeError as e:
    check("absence: _portal_ensure raises cached error",
          "Wayland portal" in str(e) and len(attempts) == 1)

# --- 2. install backend selection ------------------------------------
os.environ["XDG_CURRENT_DESKTOP"] = "KDE"
check("install command: KDE backend",
      m.portal_install_command().endswith("xdg-desktop-portal-kde"),
      m.portal_install_command())
os.environ["XDG_CURRENT_DESKTOP"] = "GNOME"
check("install command: GNOME backend",
      m.portal_install_command().endswith("xdg-desktop-portal-gnome"))

# --- 3. keysym / axis units ------------------------------------------
check("keysym: basic ASCII", m._portal_keysym_for_char("A") == 0x41
      and m._portal_keysym_for_char("!") == 0x21
      and m._portal_keysym_for_char(" ") == 0x20)
check("keysym: enter/tab", m._portal_keysym_for_char("\n") == 0xFF0D
      and m._portal_keysym_for_char("\t") == 0xFF09)
check("keysym: non-ASCII -> paste fallback (None)",
      m._portal_keysym_for_char("é") is None)
check("keysym: named ctrl/esc/f5",
      m._portal_named_keysym("ctrl") == 0xFFE3
      and m._portal_named_keysym("esc") == 0xFF1B
      and m._portal_named_keysym("f5") == 0xFFC2)
check("axis: notches up -> dy negative, down -> positive",
      m._portal_axis_dy(3) == -3.0 and m._portal_axis_dy(-3) == 3.0)

# --- 4. fake active session dispatch ---------------------------------
reset_portal()
calls = []


class FakeVariant:
    def __init__(self, sig, val):
        self.sig, self.val = sig, val


class FakeConn:
    def call_sync(self, dest, path, iface, method, params, reply,
                  flags, timeout, cancellable):
        calls.append((method, params.sig, params.val))
        return None


m._portal.update({
    "state": "active", "session": "/org/freedesktop/portal/desktop/"
    "session/test", "stream": 42, "stream_w": 1920, "stream_h": 1080,
    "conn": FakeConn(), "mode": "remotedesktop", "input": True,
    "Gio": types.SimpleNamespace(
        DBusCallFlags=types.SimpleNamespace(NONE=0)),
    "GLib": types.SimpleNamespace(Variant=FakeVariant)})
check("fake session: screen_size is portal stream size",
      m.screen_size() == (1920, 1080, 1), m.screen_size())

calls.clear()
m.mouse_move(0.5, 0.5)
check("dispatch: NotifyPointerMotionAbsolute stream/x/y",
      calls == [("NotifyPointerMotionAbsolute", "(oa{sv}udd)",
                 (m._portal["session"], {}, 42, 960.0, 540.0))], calls)

# change 8: GNOME 150% - logical 1280x720, frame 1920x1080.
import os as _os
_os.environ["XDG_CURRENT_DESKTOP"] = "GNOME"
m._portal.update({"stream_w": 1280, "stream_h": 720,
                  "frame_w": 1920, "frame_h": 1080})
check("change8: screen_size is frame (stream-pixel) size",
      m.screen_size() == (1920, 1080, 1), m.screen_size())
calls.clear(); m.mouse_move(0.286, 0.81)
check("change8: absolute stream px, y clamped+relative",
      calls[0][2][3:] == (549.0, 719.0) and
      calls[1][0] == "NotifyPointerMotion" and
      abs(calls[1][2][3] - (874 - 719) / 1.5) < 0.01, calls)
calls.clear(); m.mouse_move(0.9, 0.9)
check("change8: past logical -> clamp + relative remainder",
      calls[0][2][3:] == (1279.0, 719.0) and
      calls[1][0] == "NotifyPointerMotion" and
      abs(calls[1][2][2] - (1728 - 1279) / 1.5) < 0.01 and
      abs(calls[1][2][3] - (972 - 719) / 1.5) < 0.01, calls)
m._portal.update({"stream_w": 1920, "stream_h": 1080,
                  "frame_w": 0, "frame_h": 0})

calls.clear()
m.mouse_click(0.25, 0.5, button="right")
btn = [c for c in calls if c[0] == "NotifyPointerButton"]
check("dispatch: NotifyPointerButton right down/up (273)",
      [c[2][2:] for c in btn] == [(273, 1), (273, 0)], btn)

calls.clear()
m.mouse_scroll(0.5, 0.5, -3)  # 3 notches down
axis = [c for c in calls if c[0] == "NotifyPointerAxis"]
check("dispatch: NotifyPointerAxis dy=+3 for scroll down",
      len(axis) == 1 and axis[0][2][2:] == (0.0, 3.0), axis)

calls.clear()
m.press_key("ctrl+c")
syms = [(c[2][2], c[2][3]) for c in calls
        if c[0] == "NotifyKeyboardKeysym"]
check("dispatch: NotifyKeyboardKeysym ctrl+c down/up reversed",
      syms == [(0xFFE3, 1), (ord("c"), 1), (ord("c"), 0), (0xFFE3, 0)],
      syms)

calls.clear()
m.type_text("Hi!")
syms = [(c[2][2], c[2][3]) for c in calls
        if c[0] == "NotifyKeyboardKeysym"]
check("dispatch: type basic ASCII via keysyms",
      syms == [(ord("H"), 1), (ord("H"), 0), (ord("i"), 1),
               (ord("i"), 0), (ord("!"), 1), (ord("!"), 0)], syms)

pasted = []
real_paste = m.paste_text
m.paste_text = lambda text: pasted.append(text) or {"pastedChars": len(text)}
try:
    m.type_text("héllo")
finally:
    m.paste_text = real_paste
check("dispatch: complex text -> clipboard paste fallback",
      pasted == ["héllo"], pasted)

try:
    m.press_key("nosuchkey123")
    check("dispatch: unknown key ValueError, no popup", False)
except ValueError:
    check("dispatch: unknown key ValueError, no popup", True)

# --- 5. fake PipeWire pipeline ---------------------------------------
JPEG = b"\xff\xd8" + b"\x00" * 64 + b"\xff\xd9"


class FakeBuf:
    def get_size(self):
        return len(JPEG)

    def extract_dup(self, off, size):
        return JPEG[off:off + size]


class FakeStruct:
    def get_value(self, name):
        return {"width": 1920, "height": 1080}[name]


class FakeCaps:
    def get_structure(self, i):
        return FakeStruct()


class FakeSample:
    def get_buffer(self):
        return FakeBuf()

    def get_caps(self):
        return FakeCaps()


class FakeSink:
    def __init__(self):
        self.samples = [FakeSample(), None]  # then static screen

    def try_pull_sample(self, timeout):
        return self.samples.pop(0) if self.samples else None


class FakeBus:
    def pop_filtered(self, kind):
        return None


class FakePipe:
    def get_bus(self):
        return FakeBus()

    def set_state(self, state):
        return None


m._portal.update({"pipeline": FakePipe(), "sink": FakeSink(),
                  "enc": None,
                  "Gst": types.SimpleNamespace(
                      SECOND=1000000000,
                      MessageType=types.SimpleNamespace(ERROR=2),
                      State=types.SimpleNamespace(NULL=1))})
m._capture_tool_preferred = "portal"
data, fmt, w, h = m.capture_screen(1920, 65)
check("pipeline: appsink frame returned as JPEG 1920x1080",
      data == JPEG and fmt == "jpeg" and (w, h) == (1920, 1080),
      (fmt, w, h, len(data)))
data2, fmt2, w2, h2 = m.capture_screen(1920, 65)
check("pipeline: static screen returns cached last frame",
      data2 == JPEG and (w2, h2) == (1920, 1080))

# --- 5b. stale-frame fix (v1.3 change 1, JD live bug) ----------------
# Drain-to-newest: queued backlog must collapse to the newest sample.
class TaggedBuf(FakeBuf):
    def __init__(self, tag):
        self.tag = tag
    def get_size(self):
        return len(self.tag)
    def extract_dup(self, off, size):
        return self.tag[off:off + size]

class TaggedSample(FakeSample):
    def __init__(self, tag):
        self.tag = tag
    def get_buffer(self):
        return TaggedBuf(self.tag)

NEWJPEG = b"\xff\xd8" + b"\x11" * 64 + b"\xff\xd9"
sink = FakeSink()
sink.samples = [TaggedSample(JPEG), TaggedSample(NEWJPEG), None]
got = m._portal_pull_newest(sink, m._portal["Gst"], 0.1)
check("stale fix: drain-to-newest keeps newest sample",
      got is not None and got.get_buffer().tag == NEWJPEG)
src = open(os.path.join(ROOT, "link2link.py")).read()
check("stale fix: leaky queue before jpegenc in pipeline",
      "queue leaky=downstream max-size-buffers=1" in src)
check("cpu change3: videorate framerate cap before jpegenc",
      "videorate drop-only=true" in src
      and "video/x-raw,framerate=%d/1" in src)
check("cpu change3: jpeg header size parse, no decode",
      m._jpeg_size(b"\xff\xd8\xff\xc0\x00\x11\x08\x04\x38\x07\x80\x03")
      == (1920, 1080))
_hdr = b"\xff\xd8\xff\xc0\x00\x11\x08\x04\x38\x07\x80\x03" + b"\x00" * 32
check("cpu change3: already-jpeg frame returned untouched",
      m._linux_to_jpeg(_hdr, 3840, 65) == (_hdr, 1920, 1080))
# Stale cache (>4s, no sample) -> rebuild pipeline, fresh frame wins.
import time as _time
m._portal["last_frame"] = (JPEG, 1920, 1080)
m._portal["last_frame_ts"] = _time.time() - 600
m._portal["last_rebuild_ts"] = 0.0
m._portal["sink"] = FakeSink(); m._portal["sink"].samples = [None]
rebuilt = []
real_build, real_teardown = m._portal_build_pipeline, m._portal_teardown_pipeline
def fake_build(q):
    rebuilt.append(q)
    m._portal["pipeline"] = FakePipe()
    m._portal["sink"] = FakeSink()
    m._portal["sink"].samples = [TaggedSample(NEWJPEG), None]
m._portal_build_pipeline = fake_build
m._portal_teardown_pipeline = lambda: None
try:
    d3, f3, w3, h3 = m._portal_capture_stream(1920, 65)
finally:
    m._portal_build_pipeline, m._portal_teardown_pipeline = real_build, real_teardown
check("stale fix: stale cache rebuilds pipeline, fresh frame returned",
      rebuilt and d3 == NEWJPEG, (rebuilt, len(d3)))
check("stale fix: honest frame ts updated on real frame",
      abs(m._capture_frame_ts - _time.time()) < 5)
# Stale + rebuild gives nothing -> honest RuntimeError (screenshot
# fallback in _portal_capture), never the ancient cache as live.
m._portal["last_frame_ts"] = _time.time() - 600
m._portal["last_rebuild_ts"] = 0.0
m._portal["sink"] = FakeSink(); m._portal["sink"].samples = [None]
def fake_build_dead(q):
    m._portal["pipeline"] = FakePipe()
    m._portal["sink"] = FakeSink(); m._portal["sink"].samples = [None]
m._portal_build_pipeline = fake_build_dead
m._portal_teardown_pipeline = lambda: None
try:
    m._portal_capture_stream(1920, 65)
    check("stale fix: dead rebuild raises, no stale-as-live", False)
except RuntimeError as e:
    check("stale fix: dead rebuild raises, no stale-as-live",
          "stale" in str(e), str(e)[:80])
finally:
    m._portal_build_pipeline, m._portal_teardown_pipeline = real_build, real_teardown
m._portal["last_frame_ts"] = _time.time()

# --- 6. restore token redaction --------------------------------------
check("restore token in audit redaction set",
      "portal_restore_token" in m.SENSITIVE_KEYS
      and m.redact_detail({"portal_restore_token": "SECRETVALUE"})
      ["portal_restore_token"] != "SECRETVALUE")
check("v1.3 BUILD_CHANGE is 6", m.BUILD_CHANGE == 6 and m.VERSION == "1.3", m.BUILD_LABEL)


# --- 7. change 5: Xfce backend + ScreenCast-only + Screenshot -------
os.environ["XDG_CURRENT_DESKTOP"] = "XFCE"
cmd = m.portal_install_command()
check("install command: Xfce gtk+wlr+ydotool backend",
      cmd.endswith("xdg-desktop-portal-gtk xdg-desktop-portal-wlr "
                   "ydotool wl-clipboard"), cmd)
os.environ["XDG_CURRENT_DESKTOP"] = "labwc"
check("install command: labwc gtk+wlr backend",
      "xdg-desktop-portal-wlr" in m.portal_install_command())
os.environ["XDG_CURRENT_DESKTOP"] = "GNOME"
check("mode: rd+sc -> remotedesktop",
      m._portal_mode_for(3, 1) == "remotedesktop")
check("mode: no devices -> screencast-only",
      m._portal_mode_for(0, 1) == "screencast")
check("mode: no source -> None (Screenshot fallback)",
      m._portal_mode_for(3, 0) is None and m._portal_mode_for(0, 0) is None)


class FakeVariant2:
    def __init__(self, sig, val):
        self.sig, self.val = sig, val


def fake_request_factory(fail_stage=None):
    stages = []

    def request(stage, iface, method, build_params, timeout_s):
        stages.append((stage, iface))
        build_params("tok")  # params must construct without error
        if stage == fail_stage:
            raise m._PortalResponseError(stage, 2)
        if stage == "CreateSession":
            return {"session_handle": "/session/fake"}
        if stage == "Start":
            return {"streams": [(42, {"size": (1920, 1080)})],
                    "restore_token": ""}
        return {}
    return stages, request


stages, req = fake_request_factory()
sess, res, used = m._portal_run_session(req, FakeVariant2, "",
                                        "screencast")
check("screencast-only: no SelectDevices, all ScreenCast",
      used == "screencast" and stages == [
          ("CreateSession", m.PORTAL_SC),
          ("SelectSources", m.PORTAL_SC),
          ("Start", m.PORTAL_SC)], stages)

stages, req = fake_request_factory(fail_stage="SelectDevices")
sess, res, used = m._portal_run_session(req, FakeVariant2, "",
                                        "remotedesktop")
check("remotedesktop SelectDevices fail -> screencast fallback",
      used == "screencast"
      and ("SelectDevices", m.PORTAL_RD) in stages
      and stages[-1] == ("Start", m.PORTAL_SC), stages)

# ScreenCast-only active session: input must go ydotool, never Notify*
reset_portal()
calls.clear()
m._portal.update({
    "state": "active", "session": "/session/fake", "stream": 42,
    "stream_w": 1920, "stream_h": 1080, "mode": "screencast",
    "input": False, "conn": FakeConn(),
    "Gio": types.SimpleNamespace(
        DBusCallFlags=types.SimpleNamespace(NONE=0)),
    "GLib": types.SimpleNamespace(Variant=FakeVariant)})
check("screencast-only: input not portal-active",
      m._portal_active() and not m._portal_input_active())
yd = []
real_which, real_ydotool = m.shutil.which, m._ydotool
m.shutil.which = lambda name: "/usr/bin/ydotool" if name == "ydotool" else real_which(name)
m._ydotool = lambda args, timeout=10: yd.append(args)
try:
    m.mouse_click(0.5, 0.5)
finally:
    m.shutil.which, m._ydotool = real_which, real_ydotool
check("screencast-only: click via ydotool, no Notify* calls",
      bool(yd) and not [c for c in calls
                        if c[0].startswith("Notify")], (yd, calls))
check("screencast-only: capture session not marked broken",
      m._portal["state"] == "active")

# Screenshot fallback: fake portal returns a PNG file URI
import struct as _struct
png = (b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\x0dIHDR"
       + _struct.pack(">II", 800, 600) + b"\x08\x02\x00\x00\x00"
       + b"\x00" * 9000)
shot_path = os.path.join(TMP, "shot.png")
open(shot_path, "wb").write(png)
real_req = m._portal_request
m._portal_request = lambda stage, iface, method, bp, t: (
    {"uri": "file://" + shot_path} if iface == m.PORTAL_SHOT else {})
try:
    data, fmt, w, h = m._portal_screenshot_capture(800, 65)
finally:
    m._portal_request = real_req
check("screenshot fallback: frame returned, file deleted",
      (w, h) == (800, 600) and len(data) > 0
      and not os.path.exists(shot_path), (fmt, w, h))
m._portal_request = lambda *a: (_ for _ in ()).throw(
    RuntimeError("no screenshot portal"))
try:
    try:
        m._portal_screenshot_capture(800, 65)
    except RuntimeError:
        pass
    cached = m._portal["screenshot_error"]
    try:
        m._portal_screenshot_capture(800, 65)
    except RuntimeError as e:
        check("screenshot fallback: failure cached probe-once",
              bool(cached) and str(e) == cached)
finally:
    m._portal_request = real_req
    m._portal["screenshot_error"] = ""

# --- change 6: no persist on RemoteDesktop; InvalidArgument retry ---
seen=[]
def fake_req(stage, iface, method, bp, t):
    params=bp("tok")
    seen.append((stage, str(params)))
    if stage=="CreateSession": return {"session_handle":"/sess"}
    return {"streams":[(1,{"size":(800,600)})]}
m._portal_run_session(fake_req, lambda sig,val: val, "tok123", "remotedesktop")
check("change6: RemoteDesktop sends no persist/restore",
      not any("persist_mode" in x[1] or "restore_token" in x[1] for x in seen), seen)
seen.clear(); calls={"n":0}
def fake_req2(stage, iface, method, bp, t):
    seen.append((stage,str(bp("tok"))))
    if stage=="SelectSources" and calls["n"]==0:
        calls["n"]+=1
        raise RuntimeError("GDBus.Error:org.freedesktop.portal.Error.InvalidArgument: Remote desktop sessions cannot persist (36)")
    if stage=="CreateSession": return {"session_handle":"/sess"}
    return {"streams":[(1,{"size":(800,600)})]}
m._portal_run_session(fake_req2, lambda sig,val: val, "tok123", "screencast")
check("change6: InvalidArgument retried without persist",
      calls["n"]==1 and "persist_mode" not in seen[-1][1], seen)


# --- change 7: GstAppSink try_pull_sample fallback -------------------
class EmitOnlySink:
    def __init__(self):
        self.calls = []
    def emit(self, signal, timeout):
        self.calls.append((signal, timeout))
        return "SAMPLE"
_es = EmitOnlySink()
check("appsink: emit try-pull-sample fallback when method missing",
      m._portal_pull_sample(_es, 123) == "SAMPLE"
      and _es.calls == [("try-pull-sample", 123)], _es.calls)
_src = open(m.__file__).read()
check("appsink: GstApp typelib imported before pipeline",
      'gi.require_version("GstApp", "1.0")' in _src
      and "GstApp as _GstApp" in _src)
check("install command: gir1.2-gst-plugins-base-1.0 included",
      "gir1.2-gst-plugins-base-1.0" in m.portal_install_command(),
      m.portal_install_command())

print("PORTAL TESTS %s (%d failures)"
      % ("OK" if not FAILURES else "FAILED", len(FAILURES)))
sys.exit(1 if FAILURES else 0)



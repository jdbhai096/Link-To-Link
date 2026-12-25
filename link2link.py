#!/usr/bin/env python3
"""Link To Link v1.0 - let your AI see and control your own PC, visibly, with your permission.

Windows + Linux (Kali) agent. Pure Python standard library, zero dependencies.
Protocol-compatible with Universal Bridge style clients:
  GET  /tools       -> tool discovery
  GET  /stream      -> MJPEG live screen stream (Screen Sharing ON)
  POST /tools/call  -> {"name": "screen.click", "arguments": {...}}
  Header: X-Bridge-Token: <pairing token shown in the app>

Built for JD (JD's AI Studio), 2026-12-24. Inspired by the MIT-licensed
Universal Bridge by Muhammad Sufiyan; this is a fresh implementation with a
new UI, stronger security defaults, approvals, audit log and a Linux agent.
See docs/ANALYSIS.md for the A-to-Z analysis of the original.
"""
import base64
import ctypes
import hashlib
import hmac
import ipaddress
import json
import math
import os
import platform
import re
import secrets
import shlex
import shutil
import socket
import string
import struct
import zlib
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

VERSION = "1.3"
BUILD_CHANGE = 6  # v1.3 change 6 (2026-12-25): Skydive overlay panel REMOVED completely at JD order - back to change 3 behavior (rainbow border + tap ripple only, no robot/Sigma panel, no sigma.png); change 3 CPU optimization, change 2 built-in screen.parse, change 1 stale portal frame fix
BUILD_LABEL = ("v%s" % VERSION if BUILD_CHANGE == 0
               else "v%s change %d" % (VERSION, BUILD_CHANGE))
APP_NAME = "Link To Link"
DEFAULT_PORT = 8766
IS_WINDOWS = os.name == "nt"
IS_LINUX = sys.platform.startswith("linux")

# ---------------------------------------------------------------- DPI fix
# Change 8 (2026-12-24, JD's live Windows test): his HP ProBook panel is
# 1920x1080 at 150% display scaling. Without DPI awareness Windows
# virtualizes every coordinate this process sees: GetSystemMetrics said
# 1280x720, screenshots captured the 1280x720 logical desktop, and
# SetCursorPos(1280-logical) landed at 2/3 of the physical screen - so
# normalized (0..1) clicks mapped to the logical size, not the real one.
# Fix: declare Per-Monitor-V2 DPI awareness at import time, before Tk is
# created and before any capture/click, so screen_size(), BitBlt capture
# and SetCursorPos all work in PHYSICAL pixels and stay consistent.
# Fallback chain for older Windows: shcore Per-Monitor aware, then the
# legacy system-DPI-aware call. Every step is best-effort; a failure
# leaves the old (virtualized but self-consistent) behaviour, never a crash.
DPI_AWARENESS = None  # "per-monitor-v2" | "per-monitor" | "system" | None
_DPI_ATTEMPTED = False


def enable_dpi_awareness(user32=None, shcore=None, is_windows=None):
    """Set Windows DPI awareness once; return the mode achieved or None.

    user32/shcore/is_windows are injectable for tests. On non-Windows
    this is a no-op returning None."""
    global DPI_AWARENESS, _DPI_ATTEMPTED
    if is_windows is None:
        is_windows = IS_WINDOWS
    if not is_windows:
        return None
    if _DPI_ATTEMPTED and user32 is None and shcore is None:
        return DPI_AWARENESS
    _DPI_ATTEMPTED = True
    try:
        u = user32 if user32 is not None else ctypes.windll.user32
    except Exception:
        return None
    # 1) Per-Monitor-V2 (Windows 10 1703+): context handle value -4.
    try:
        fn = u.SetProcessDpiAwarenessContext
        fn.argtypes = [ctypes.c_void_p]
        fn.restype = ctypes.c_int
        if fn(ctypes.c_void_p(-4)):
            DPI_AWARENESS = "per-monitor-v2"
            return DPI_AWARENESS
    except Exception:
        pass
    # 2) shcore Per-Monitor aware (Windows 8.1+): PROCESS_PER_MONITOR_DPI_AWARE=2.
    try:
        s = shcore if shcore is not None else ctypes.windll.shcore
        fn = s.SetProcessDpiAwareness
        fn.argtypes = [ctypes.c_int]
        fn.restype = ctypes.c_long  # HRESULT, S_OK == 0
        if fn(2) == 0:
            DPI_AWARENESS = "per-monitor"
            return DPI_AWARENESS
    except Exception:
        pass
    # 3) Legacy system-DPI-aware (Vista+).
    try:
        fn = u.SetProcessDPIAware
        fn.argtypes = []
        fn.restype = ctypes.c_int
        if fn():
            DPI_AWARENESS = "system"
            return DPI_AWARENESS
    except Exception:
        pass
    return None


# Must run before Tk/capture: module import is the earliest point we own.
enable_dpi_awareness()


def ui_scale_for_dpi(dpi):
    """UI scale factor for a display DPI (96 = 100%). Clamped 1.0-2.0:
    never shrink below the designed layout, never explode on 4K."""
    try:
        return min(2.0, max(1.0, float(dpi) / 96.0))
    except Exception:
        return 1.0


def fit_ui_scale(dpi, screen_w, screen_h):
    """Change 6 toward v1.2 (JD Kali screenshot 2026-12-24): the design
    is 1280x720 logical. On Linux system_dpi() used to return 96 always,
    so a scaled/small Kali display got full-size fixed layout in a
    smaller window - sidebar/top-bar/token/Emergency all cropped.
    Scale down (never below 0.65) so the whole design fits the screen;
    fonts scale with it via tk scaling."""
    scale = ui_scale_for_dpi(dpi)
    try:
        fit = min(float(screen_w) / 1280.0, float(screen_h) / 720.0)
        # Change 9 (JD Kali GNOME 2026-12-25): Linux Tk reports
        # 96dpi even at GNOME 150%, so scale stayed 1.0 and the
        # window opened small (1280x800 on 1920x1080) with a tiny
        # sidebar, unlike Windows full-filled UI. Grow the design
        # toward the real display size (92% of fit, cap 1.75) so
        # fonts/layout fill the screen; small screens still shrink.
        scale = min(scale, fit) if fit < 1.0 else max(scale, min(1.75, fit * 0.92))
    except Exception:
        pass
    return max(0.65, scale)


def rounded_rect_points(x1, y1, x2, y2, r, steps=12):
    """Polygon points for a TRUE rounded rectangle (arc corners).

    Change 3 toward v1.2 (JD order 2026-12-24): the old rrect used a
    smoothed spline through the corner points, which shrinks the
    effective radius a lot - even a radius = height/2 "pill" rendered
    with small corners. Sampling each corner arc gives the real
    radius, so Pause/Emergency are full pills, the token bar is
    near-pill and the up-arrow button is a circle. Radius is clamped
    to half the smaller side."""
    r = max(0.0, min(float(r), (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    if r == 0:
        return [x1, y1, x2, y1, x2, y2, x1, y2]
    pts = []
    corners = ((x2 - r, y1 + r, -90), (x2 - r, y2 - r, 0),
               (x1 + r, y2 - r, 90), (x1 + r, y1 + r, 180))
    for cx, cy, start in corners:
        for i in range(steps + 1):
            a = math.radians(start + 90.0 * i / steps)
            pts.extend((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts


def system_dpi():
    """Display DPI for UI scaling. Env override LINK2LINK_UI_SCALE
    (e.g. 1.5) wins - used to simulate JD's 150% on the test VM.
    Windows: GetDpiForSystem, fallback GetDeviceCaps(LOGPIXELSX).
    Else 96 (100%). Best-effort, never raises."""
    env = os.environ.get("LINK2LINK_UI_SCALE")
    if env:
        try:
            return 96.0 * float(env)
        except Exception:
            pass
    if IS_WINDOWS:
        try:
            fn = ctypes.windll.user32.GetDpiForSystem
            fn.restype = ctypes.c_uint
            dpi = int(fn())
            if dpi > 0:
                return float(dpi)
        except Exception:
            pass
        try:
            hdc = ctypes.windll.user32.GetDC(None)
            dpi = int(ctypes.windll.gdi32.GetDeviceCaps(hdc, 88))
            ctypes.windll.user32.ReleaseDC(None, hdc)
            if dpi > 0:
                return float(dpi)
        except Exception:
            pass
    return 96.0


def app_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


CONFIG_PATH = os.path.join(app_dir(), "link2link_config.json")
LOG_PATH = os.path.join(app_dir(), "link2link_startup.log")
AUDIT_PATH = os.path.join(app_dir(), "link2link_audit.jsonl")


def slog(msg):
    line = "%s %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass
    print(line, flush=True)


DEFAULT_CONFIG = {
    "token": "",
    "token_created": 0,
    "token_ttl_hours": 24,
    "port": DEFAULT_PORT,
    "bind": "0.0.0.0",
    "approved_folder": os.path.join(os.path.expanduser("~"), "Link2LinkFiles"),
    "permissions": {
        "device": True,
        "files": False,
        "apps": False,
        "screen_control": False,
        "screen_sharing": False,
        "clipboard": False,
        "power": False,
    },
    "autostart": False,
    # Wayland portal restore token (change 4 toward v1.3): lets GNOME/KDE
    # restore the approved screen-share session without a popup every
    # start. Stored only in this 0600 config next to the app, never logged.
    "portal_restore_token": "",
    # OmniParser (v1.3): external checkout only, never bundled/downloaded.
    # Env LINK2LINK_OMNIPARSER_DIR overrides this. Empty = unavailable.
    "omniparser_dir": "",
    "approvals_required": True,
    "hands_free": False,
    "theme": "Auto",
}

# Tools that change state on the PC: need JD's approval tap unless hands-free.
CONSEQUENTIAL = {
    "apps.open", "files.write", "files.upload", "clipboard.set",
    "device.shutdown", "screen.type", "screen.paste_text",
    "screen.type_fast",
}
APPROVAL_TTL_SEC = 600  # pending/approved approvals expire after 10 minutes
# Approval timeout = DENY: no tap within APPROVAL_TTL_SEC means the request
# expires and can never execute; a fresh approval must be requested.

# Token: 12 chars from a 36-symbol alphabet (A-Z, 0-9), each drawn with
# secrets.choice. Entropy = 12 * log2(36) ~= 62 bits. The dashes in
# XXXX-XXXX-XXXX are formatting only and add no entropy.
TOKEN_ALPHABET = string.ascii_uppercase + string.digits  # 36 symbols
TOKEN_LENGTH = 12
TOKEN_ENTROPY_BITS = 62  # 12 * log2(36) = 62.04

# Pause gates EVERY consequential permission, not just screen: while paused
# only device info/stats/processes, audit.recent and shutdown_cancel (the
# safety cancel) still work. Files/apps/clipboard/power/screen all block.
PAUSED_PERMISSIONS = {"files", "apps", "clipboard", "power",
                      "screen_control", "screen_sharing"}
PAUSE_EXEMPT_TOOLS = {"device.shutdown_cancel"}  # cancelling is always safe


def pause_blocks(name, perm):
    return perm in PAUSED_PERMISSIONS and name not in PAUSE_EXEMPT_TOOLS


# File limits: write (text) 1 MiB, upload (binary) 10 MiB, read 1 MiB.
# Overwrite rule: files.write / files.upload NEVER silently overwrite an
# existing file; the caller must pass {"overwrite": true} (shown on the
# approval card) or the call is refused and the old file is untouched.
MAX_WRITE_BYTES = 1024 * 1024
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_READ_BYTES = 1024 * 1024

# Live stream limits: one shared capture loop feeds at most this many
# concurrent /stream clients; capture fps is capped whatever a client asks.
MAX_STREAM_CLIENTS = 2
MAX_STREAM_FPS = 15
LINUX_MAX_STREAM_FPS = 2  # change 1 toward v1.3: gentle Linux capture
def max_stream_fps():
    return MAX_STREAM_FPS if IS_WINDOWS else LINUX_MAX_STREAM_FPS
DEFAULT_STREAM_FPS = 10

# Audit/log redaction: typed, pasted, clipboard, file-content and secret
# values must NEVER reach the audit log, audit.recent or the startup log.
# audit() redacts these keys recursively (including screen.actions steps),
# and audit.recent redacts again on read so even an old log line is safe.
SENSITIVE_KEYS = {"text", "content", "base64", "clipboard", "token",
                  "password", "secret", "api_key", "apikey",
                  "portal_restore_token", "restore_token"}


def redact_detail(obj):
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if str(k).lower() in SENSITIVE_KEYS:
                out[k] = "[redacted: %d chars]" % len(str(v))
            else:
                out[k] = redact_detail(v)
        return out
    if isinstance(obj, (list, tuple)):
        return [redact_detail(v) for v in obj]
    return obj


def validate_bind(value):
    """Return a safe bind address or raise ValueError.

    "0.0.0.0" = all interfaces (LAN + Tailscale; the default, because the
    Tailscale address can change), "127.0.0.1" = this PC only, or one
    specific IPv4 address (e.g. the PC's Tailscale 100.x address).
    """
    v = str(value or "").strip()
    try:
        ip = ipaddress.IPv4Address(v)
    except Exception:
        raise ValueError("bind must be an IPv4 address such as 0.0.0.0, "
                         "127.0.0.1 or this PC's Tailscale IP")
    return str(ip)


def bind_warning(bind):
    if bind == "0.0.0.0":
        return ("bound to 0.0.0.0 (all interfaces: LAN + Tailscale). "
                "Allow Windows Firewall on Private networks only, use "
                "over Tailscale, and NEVER port-forward this port to "
                "the internet.")
    if bind == "127.0.0.1":
        return "bound to 127.0.0.1 (this PC only; no LAN/Tailscale access)."
    return ("bound to %s only. Use over Tailscale; never port-forward "
            "this port to the internet." % bind)


# screen.actions step-name aliases: our {do: ...} shape and the original
# Universal Bridge {type: ...} shape both normalize through this map.
ACTION_ALIASES = {
    "click": "click", "tap": "tap", "move": "move",
    "cursor_move": "move", "move_mouse": "move", "mousemove": "move",
    "key": "key", "press_key": "key", "press": "key",
    "type": "type", "paste": "paste", "type_fast": "paste",
    "wait": "wait", "sleep": "wait", "delay": "wait",
    "scroll": "scroll", "swipe": "swipe", "drag": "swipe",
    "long_press": "long_press", "longpress": "long_press",
    "long-press": "long_press",
}


def action_steps_raw(args):
    """Raw step list from either protocol shape, or None if absent/bad type.
    Accepts {"steps": [{do: ...}]} (ours) and {"actions": [{type: ...}]}
    (original Universal Bridge). "steps" wins if both are sent."""
    if not isinstance(args, dict):
        return None
    steps = args.get("steps")
    if steps is None:
        steps = args.get("actions")
    return steps if isinstance(steps, list) else None


def step_action(step):
    """Normalized action name for one step dict ('' if unusable)."""
    if not isinstance(step, dict):
        return ""
    raw = step.get("do")
    if raw is None:
        raw = step.get("type")
    return ACTION_ALIASES.get(str(raw).strip().lower(), str(raw or ""))


def normalize_action_steps(args):
    """Validated screen.actions steps: 1..50 dicts, each with a "do" key.
    Empty or >50 batches are rejected, never silently truncated."""
    steps = action_steps_raw(args)
    if steps is None or not all(isinstance(st, dict) for st in steps):
        raise ValueError(
            "screen.actions needs steps:[{do:...}] or actions:[{type:...}] "
            "(a list of objects)")
    if not steps:
        raise ValueError("screen.actions: empty batch (send 1..50 steps)")
    if len(steps) > 50:
        raise ValueError(
            "screen.actions: %d steps is over the 50-step limit; "
            "split the batch" % len(steps))
    out = []
    for st in steps:
        s = dict(st)
        s["do"] = step_action(st)
        out.append(s)
    return out


def needs_approval(name, args):
    """Consequential tools need JD's tap. A screen.actions batch counts too
    when it contains a type/paste step (text entry must not bypass approval),
    in either the {do:...} or the original {type:...} step shape."""
    if name in CONSEQUENTIAL:
        return True
    if name == "screen.actions":
        steps = action_steps_raw(args)
        if steps:
            return any(step_action(st) in ("type", "paste") for st in steps)
    return False


def approval_fingerprint(name, args):
    """Bind an approval to the exact tool + arguments JD approved."""
    raw = json.dumps([name, args], sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()

TOOLS = [
    ("device.info", "device", "Hostname, OS, CPU, RAM, screen, uptime."),
    ("device.stats", "device", "Live CPU/RAM/disk/battery stats."),
    ("device.processes", "device", "Top processes by memory. Args {limit}."),
    ("device.shutdown", "power", "Shut down PC. Args {delaySeconds}. Approval + permission required."),
    ("device.shutdown_cancel", "power", "Cancel a pending shutdown."),
    ("files.list", "files", "List approved folder only."),
    ("files.read", "files", "Read text file from approved folder (1MB). Args {name}."),
    ("files.write", "files", "Write text file (max 1MiB) into approved folder. Args {name, content, overwrite}. Existing file is refused unless overwrite:true. Approval required."),
    ("files.upload", "files", "Upload base64 file (max 10MiB) into approved folder. Args {name, base64, overwrite}. Existing file is refused unless overwrite:true. Approval required."),
    ("apps.list", "apps", "Installed/launchable apps found on this PC."),
    ("apps.open", "apps", "Launch an installed app by exact {name} from apps.list (allowlist only, no shell). Approval required."),
    ("windows.list", "screen_control", "Open windows (title, pid)."),
    ("windows.focus", "screen_control", "Focus window matching {title}."),
    ("clipboard.get", "clipboard", "Read clipboard text."),
    ("clipboard.set", "clipboard", "Set clipboard text. Args {text}. Approval required."),
    ("screen.size", "screen_control", "Primary screen size + monitor count."),
    ("screen.screenshot", "screen_control", "Screenshot JPEG base64. Args {maxWidth|width,quality} optional; smaller width = faster."),
    ("screen.frame", "screen_sharing", "Latest live-sharing frame JPEG base64 + ageMs/fps/foreground. Args {maxWidth,quality} optional."),
    ("screen.frame_config", "screen_sharing", "Set live stream {maxWidth|width,quality,fps} (fps capped at 15, max 2 stream clients); returns current config."),
    ("screen.parse", "screen_sharing", "Read-only UI-element detection on an internally captured frame. Returns elements {id,type,content,bbox,center} normalized 0..1 for screen.click. Args {maxWidth,quality,boxThreshold,engine:auto|builtin|omniparser} optional. Built-in engine is stdlib-only (edge-region boxes + tesseract OCR words if tesseract is installed; no download). OmniParser external checkout used only when configured/engine=omniparser. If no engine can run returns available:false, no guessed coordinates."),
    ("screen.frame_region", "screen_sharing", "Crop zoom of screen region {x,y,w,h} 0..1, upscaled up to 2x. Args {x,y,w,h,maxWidth,quality}."),
    ("screen.cursor_move", "screen_control", "Move mouse. Args {x,y} 0..1."),
    ("screen.click", "screen_control", "Click. Args {x,y,button,double}."),
    ("screen.tap", "screen_control", "Tap (click alias). Args {x,y,button,double}."),
    ("screen.click_verify", "screen_control", "Click and verify screen changed. Args {x,y}."),
    ("screen.long_press", "screen_control", "Press and hold. Args {x,y,durationMs,button}."),
    ("screen.swipe", "screen_control", "Mouse drag. Args {x1,y1,x2,y2,durationMs}."),
    ("screen.scroll", "screen_control", "Scroll at {x,y,dy}. Small dy = wheel notches, positive up (dy:-3 = 3 down). Original units also accepted: |dy|>=120 means dy/120 notches, positive down (dy:360 = 3 down, dy:-240 = 2 up)."),
    ("screen.type", "screen_control", "Type text. Args {text}. Approval required."),
    ("screen.paste_text", "screen_control", "Paste text via clipboard. Args {text}. Approval required."),
    ("screen.type_fast", "screen_control", "Paste text via clipboard (paste_text alias). Args {text}. Approval required."),
    ("screen.key", "screen_control", "Press key/combo. Args {key} e.g. enter, ctrl+l, alt+tab."),
    ("screen.back", "screen_control", "Back (Alt+Left)."),
    ("screen.home", "screen_control", "Show desktop (Win+D / Super+D)."),
    ("screen.actions", "screen_control", "Batch 1..50 steps: {steps:[{do:click|tap|move|key|type|paste|wait|scroll|swipe|long_press,...}]} or original {actions:[{type:...}]}. Wait step takes {ms} (or {seconds}). Empty or >50 rejected. Type/paste steps need approval. {screenshot:true,width,quality} returns final frame in same response (one round trip)."),
    ("audit.recent", "device", "Recent audit log entries. Args {limit}."),
]


def _schema(properties=None, required=None):
    out = {"type": "object", "properties": properties or {},
           "additionalProperties": False}
    if required:
        out["required"] = required
    return out


_COORD = {"type": "number", "minimum": 0, "maximum": 1,
          "description": "Normalized coordinate 0..1 (0,0 = top-left)."}
_STR = {"type": "string"}
_BOOL = {"type": "boolean"}
_BUTTON = {"type": "string", "enum": ["left", "right", "middle"],
           "default": "left"}
_MAXW = {"type": "integer", "minimum": 16, "maximum": 3840}
_QUALITY = {"type": "integer", "minimum": 1, "maximum": 100}
_DURATION = {"type": "integer", "minimum": 50, "maximum": 10000}

# Full input schema for every tool, served in GET /tools and mirrored by
# the MCP wrapper (mcp/link2link_mcp.py) so MCP clients get real schemas.
TOOL_SCHEMAS = {
    "device.info": _schema(),
    "device.stats": _schema(),
    "device.processes": _schema(
        {"limit": {"type": "integer", "minimum": 1, "maximum": 50,
                   "default": 15}}),
    "device.shutdown": _schema(
        {"delaySeconds": {"type": "integer", "minimum": 5,
                          "maximum": 3600, "default": 60}}),
    "device.shutdown_cancel": _schema(),
    "files.list": _schema(),
    "files.read": _schema({"name": _STR}, ["name"]),
    "files.write": _schema(
        {"name": _STR, "content": _STR, "overwrite": _BOOL},
        ["name", "content"]),
    "files.upload": _schema(
        {"name": _STR, "base64": _STR, "overwrite": _BOOL},
        ["name", "base64"]),
    "apps.list": _schema(),
    "apps.open": _schema({"name": _STR}, ["name"]),
    "windows.list": _schema(),
    "windows.focus": _schema({"title": _STR}, ["title"]),
    "clipboard.get": _schema(),
    "clipboard.set": _schema({"text": _STR}, ["text"]),
    "screen.size": _schema(),
    "screen.screenshot": _schema({"maxWidth": _MAXW, "width": _MAXW,
                                  "quality": _QUALITY}),
    "screen.frame": _schema({"maxWidth": _MAXW, "width": _MAXW,
                             "quality": _QUALITY}),
    "screen.frame_config": _schema({
        "maxWidth": {"type": "integer", "minimum": 320, "maximum": 1920},
        "width": {"type": "integer", "minimum": 320, "maximum": 1920},
        "quality": {"type": "integer", "minimum": 20, "maximum": 92},
        "fps": {"type": "integer", "minimum": 1,
                "maximum": MAX_STREAM_FPS}}),
    "screen.parse": _schema(
        {"maxWidth": _MAXW, "width": _MAXW, "quality": _QUALITY,
         "boxThreshold": {"type": "number", "minimum": 0.01,
                          "maximum": 0.99, "default": 0.05},
         "engine": {"type": "string",
                    "enum": ["auto", "builtin", "omniparser"],
                    "default": "auto"}}),
    "screen.frame_region": _schema(
        {"x": _COORD, "y": _COORD, "w": _COORD, "h": _COORD,
         "maxWidth": _MAXW, "quality": _QUALITY}, ["x", "y", "w", "h"]),
    "screen.cursor_move": _schema({"x": _COORD, "y": _COORD}, ["x", "y"]),
    "screen.click": _schema(
        {"x": _COORD, "y": _COORD, "button": _BUTTON, "double": _BOOL},
        ["x", "y"]),
    "screen.tap": _schema(
        {"x": _COORD, "y": _COORD, "button": _BUTTON, "double": _BOOL},
        ["x", "y"]),
    "screen.click_verify": _schema({"x": _COORD, "y": _COORD}, ["x", "y"]),
    "screen.long_press": _schema(
        {"x": _COORD, "y": _COORD, "durationMs": _DURATION,
         "button": _BUTTON}, ["x", "y"]),
    "screen.swipe": _schema(
        {"x1": _COORD, "y1": _COORD, "x2": _COORD, "y2": _COORD,
         "durationMs": _DURATION}, ["x1", "y1", "x2", "y2"]),
    "screen.scroll": _schema(
        {"x": _COORD, "y": _COORD,
         "dy": {"type": "number",
                "description": "Wheel notches, positive up (dy:-3 = 3 "
                               "down); |dy|>=120 = original units."}},
        ["x", "y"]),
    "screen.type": _schema({"text": _STR}, ["text"]),
    "screen.paste_text": _schema({"text": _STR}, ["text"]),
    "screen.type_fast": _schema({"text": _STR}, ["text"]),
    "screen.key": _schema({"key": _STR}, ["key"]),
    "screen.back": _schema(),
    "screen.home": _schema(),
    "screen.actions": {
        "type": "object",
        "properties": {
            "steps": {"type": "array", "minItems": 1, "maxItems": 50,
                      "items": {"type": "object",
                                "properties": {
                                    "do": {"type": "string", "enum": [
                                        "click", "tap", "move", "key",
                                        "type", "paste", "wait", "scroll",
                                        "swipe", "long_press"]},
                                    "x": _COORD, "y": _COORD,
                                    "x1": _COORD, "y1": _COORD,
                                    "x2": _COORD, "y2": _COORD,
                                    "text": _STR, "key": _STR,
                                    "button": _BUTTON, "double": _BOOL,
                                    "dy": {"type": "number"},
                                    "ms": {"type": "number"},
                                    "seconds": {"type": "number"},
                                    "durationMs": _DURATION},
                                "required": ["do"]}},
            "actions": {"type": "array", "minItems": 1, "maxItems": 50,
                        "items": {"type": "object"}},
            "stopOnError": _BOOL, "screenshot": _BOOL,
            "screenshotWidth": _MAXW, "width": _MAXW,
            "quality": _QUALITY},
        "anyOf": [{"required": ["steps"]}, {"required": ["actions"]}]},
    "audit.recent": _schema(
        {"limit": {"type": "integer", "minimum": 1, "maximum": 200,
                   "default": 30}}),
}


def new_token():
    raw = "".join(secrets.choice(TOKEN_ALPHABET)
                  for _ in range(TOKEN_LENGTH))
    return "%s-%s-%s" % (raw[:4], raw[4:8], raw[8:])


class State:
    def __init__(self):
        self.cfg = self._load()
        self.server = None
        self.last_server_error = ""
        self.last_capture_error = ""
        self.ui = None
        self.lock = threading.Lock()
        self.failures = {}          # ip -> [timestamps]
        self.approvals = {}         # id -> dict
        self.paused = False
        self.started_at = time.time()
        # Live screen sharing (change 5): latest frame in memory only.
        self.latest_frame = None      # (bytes, format, width, height, ts)
        self.frame_cond = threading.Condition()
        self.stream_fps = 0
        self.frame_width = 1280
        self.frame_quality = 55
        self.frame_fps_target = 10 if IS_WINDOWS else LINUX_MAX_STREAM_FPS
        self._sharing_thread = None
        self.stream_clients = 0  # concurrent /stream clients (capped)

    def _load(self):
        cfg = json.loads(json.dumps(DEFAULT_CONFIG))
        try:
            with open(CONFIG_PATH, encoding="utf-8") as f:
                saved = json.load(f)
            for k, v in saved.items():
                if k == "permissions" and isinstance(v, dict):
                    cfg["permissions"].update(v)
                else:
                    cfg[k] = v
        except Exception:
            pass
        # Change 9: the floating bar was removed at JD's order; drop its
        # legacy keys from an older saved config so they are not re-saved.
        for legacy in ("floating_bar", "pill_x", "pill_y"):
            cfg.pop(legacy, None)
        # Approvals and hands-free must never both be ON (contradictory):
        # an old/hand-edited config with both falls back to approvals ON.
        if cfg.get("approvals_required") and cfg.get("hands_free"):
            cfg["hands_free"] = False
        if cfg.get("theme") not in ("Light", "Dark", "Auto"):
            cfg["theme"] = "Auto"
        try:
            cfg["bind"] = validate_bind(cfg.get("bind", "0.0.0.0"))
        except ValueError:
            cfg["bind"] = "127.0.0.1"  # bad hand-edited bind: fail safe
        if not cfg["token"]:
            cfg["token"] = new_token()
            cfg["token_created"] = int(time.time())
        return cfg

    def save(self):
        try:
            with open(CONFIG_PATH, "w", encoding="utf-8") as f:
                json.dump(self.cfg, f, indent=2)
            if not IS_WINDOWS:
                os.chmod(CONFIG_PATH, 0o600)
        except Exception as e:
            slog("config save failed: %s" % e)

    def token_expired(self):
        ttl = float(self.cfg.get("token_ttl_hours", 24)) * 3600
        return ttl > 0 and (time.time() - self.cfg.get("token_created", 0)) > ttl

    def regenerate_token(self, why):
        self.cfg["token"] = new_token()
        self.cfg["token_created"] = int(time.time())
        self.save()
        self.audit("token.regenerated", {"why": why})
        if self.ui:
            self.ui.refresh()

    def audit(self, event, detail=None):
        # Redact here, at the single write point, so no caller can ever
        # log typed/pasted/clipboard/file content or a secret by mistake.
        entry = {"ts": int(time.time()), "event": event,
                 "detail": redact_detail(detail or {})}
        try:
            with open(AUDIT_PATH, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry) + "\n")
        except Exception:
            pass
        if self.ui:
            self.ui.on_audit(entry)
        return entry

    def rate_limited(self, ip):
        """Per-IP lock, NOT global: 5 wrong tokens from one IP locks only
        that IP for 5 minutes; JD's own correct IP keeps working. (IPs
        behind the same NAT/Tailscale address share one counter.)"""
        now = time.time()
        hits = [t for t in self.failures.get(ip, []) if now - t < 300]
        if hits:
            self.failures[ip] = hits
        else:
            self.failures.pop(ip, None)
        return len(hits) >= 5

    def note_failure(self, ip):
        now = time.time()
        if len(self.failures) > 10000:  # bound memory under IP spraying
            self.failures = {
                k: [t for t in v if now - t < 300]
                for k, v in self.failures.items()}
            self.failures = {k: v for k, v in self.failures.items() if v}
        hits = [t for t in self.failures.get(ip, []) if now - t < 300]
        hits.append(now)
        self.failures[ip] = hits[-20:]


STATE = State()


# ---------------------------------------------------------------- backends
def silent_env():
    """Env for EVERY child process: no event/shutter sounds, ever.

    Change 8/9 (JD Kali "ton ton ton" every second, still heard after
    change 8): CANBERRA_DRIVER=null silences libcanberra event sounds
    in children without touching JD's system setting. Change 9 also
    removes sound-making capture tools from the chain entirely (see
    capture_screen) - this env is the second line of defence, applied
    to all subprocess/Popen calls, not just run(). v1.2 (change 10,
    sound STILL heard with change 9 confirmed): also SDL_AUDIODRIVER=
    dummy so no SDL-based child can open an audio device."""
    env = dict(os.environ, CANBERRA_DRIVER="null",
               SDL_AUDIODRIVER="dummy")
    # Change 2 toward v1.3 (JD Kali black frame): capture children must
    # target the real X session even if the app was launched without
    # DISPLAY/XAUTHORITY in its environment (e.g. from a service/TTY).
    env.setdefault("DISPLAY", ":0")
    if "XAUTHORITY" not in env:
        xa = os.path.expanduser("~/.Xauthority")
        if os.path.exists(xa):
            env["XAUTHORITY"] = xa
    return env


def run(cmd, timeout=10):
    return subprocess.run(cmd, capture_output=True, text=True,
                          timeout=timeout, env=silent_env())


def run_checked(cmd, timeout=10):
    """run() that raises on failure instead of faking success."""
    r = run(cmd, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError("%s failed: %s" % (
            cmd[0], (r.stderr or r.stdout or "exit %d" % r.returncode).strip()))
    return r


def need(tool, hint):
    if not shutil.which(tool):
        raise RuntimeError("%s not installed. Install: %s" % (tool, hint))
    return tool


def is_wayland():
    """Change 3 toward v1.3: JD Kali session confirmed Wayland
    (XDG_SESSION_TYPE=wayland), so X11 capture (ffmpeg x11grab,
    import, scrot) only sees the black XWayland root and xdotool
    cannot click/type into native Wayland apps."""
    if IS_WINDOWS:
        return False
    return (os.environ.get("XDG_SESSION_TYPE", "").strip().lower()
            == "wayland" or bool(os.environ.get("WAYLAND_DISPLAY")))


def session_type():
    if IS_WINDOWS:
        return "windows"
    return "wayland" if is_wayland() else (
        os.environ.get("XDG_SESSION_TYPE", "").strip().lower() or "x11")


def portal_install_command():
    """Exact apt line for the Wayland portal path (change 5 toward
    v1.3). Backend must match the desktop: KDE/Plasma -> -kde,
    GNOME -> -gnome, Xfce/labwc/wlroots (JD's Kali: Xfce top bar,
    grim blocked, portal offered no RemoteDesktop devices) ->
    -gtk + -wlr (ScreenCast via wlr-screencopy, dialogs via gtk)
    plus ydotool/wl-clipboard for input, since that backend has no
    RemoteDesktop keyboard/pointer."""
    desktop = (os.environ.get("XDG_CURRENT_DESKTOP", "") + " "
               + os.environ.get("DESKTOP_SESSION", "")).upper()
    if "KDE" in desktop or "PLASMA" in desktop:
        backend = "xdg-desktop-portal-kde"
    elif any(k in desktop for k in ("XFCE", "LABWC", "WLROOTS",
                                    "SWAY", "HYPRLAND", "RIVER",
                                    "WAYFIRE")):
        backend = ("xdg-desktop-portal-gtk xdg-desktop-portal-wlr "
                   "ydotool wl-clipboard")
    else:
        backend = "xdg-desktop-portal-gnome"
    return ("sudo apt install python3-gi python3-gi-cairo "
            "gir1.2-gstreamer-1.0 gir1.2-gst-plugins-base-1.0 "
            "gstreamer1.0-pipewire "
            "gstreamer1.0-plugins-base gstreamer1.0-plugins-good "
            "xdg-desktop-portal " + backend)


def wayland_help():
    return (
        "Wayland session detected. Screen view tries grim/spectacle "
        "first (silent); if blocked, it uses xdg-desktop-portal: "
        "RemoteDesktop+ScreenCast when the backend offers "
        "keyboard/pointer (approve the system popup once), otherwise "
        "ScreenCast-only capture via PipeWire with click/type/scroll "
        "via ydotool (ydotoold must run), and the portal Screenshot "
        "single-frame as last capture fallback. If the portal "
        "packages are missing, install: "
        + portal_install_command()
        + " - then restart the app. An X11/Xorg login session also "
        "still works fully. (gnome-screenshot/flameshot deliberately "
        "not used: sound.)")


WAYLAND_HELP = wayland_help()


_wayland_help_logged = False


def _log_wayland_help_once():
    global _wayland_help_logged
    if not _wayland_help_logged:
        _wayland_help_logged = True
        slog(wayland_help())
        STATE.audit("screen.wayland_help", {"session": "wayland"})


def _ydotool_or_raise(action):
    if shutil.which("ydotool"):
        return "ydotool"
    _log_wayland_help_once()
    raise RuntimeError(
        "Cannot %s on Wayland: ydotool not installed and xdotool only "
        "controls X11/XWayland apps. %s" % (action, wayland_help()))


def screen_size():
    if IS_WINDOWS:
        _win_signatures()
        u = ctypes.windll.user32
        return u.GetSystemMetrics(0), u.GetSystemMetrics(1), u.GetSystemMetrics(80)
    if is_wayland():
        # Change 8: Start's stream "size" is the compositor LOGICAL
        # size (JD GNOME 150%: 1280x720 logical, 1920x1080 stream
        # pixels). Mutter treats NotifyPointerMotionAbsolute coords
        # as stream pixels and divides by scale, so input mapping
        # must use the PipeWire frame (stream-pixel) size once a
        # frame is captured; logical size is the pre-frame fallback.
        portal = globals().get("_portal") or {}
        if portal.get("state") == "active" and portal.get("frame_w"):
            return portal["frame_w"], portal["frame_h"], 1
        if portal.get("state") == "active" and portal.get("stream_w"):
            return portal["stream_w"], portal["stream_h"], 1
        # wlr-randr (wlroots) reports the current mode; XWayland tools
        # below are only a fallback and may report a virtual size.
        if shutil.which("wlr-randr"):
            out = run(["wlr-randr"])
            if out.returncode == 0:
                for line in out.stdout.splitlines():
                    m = re.search(r"(\d+)x(\d+)\s+px.*current", line)
                    if m:
                        return int(m.group(1)), int(m.group(2)), 1
        if shutil.which("kscreen-doctor"):
            out = run(["kscreen-doctor", "-o"])
            if out.returncode == 0:
                m = re.search(r"(\d+)x(\d+)@", out.stdout)
                if m:
                    return int(m.group(1)), int(m.group(2)), 1
        if _capture_last_size:
            # Real captured frame size beats the XWayland virtual size.
            return _capture_last_size[0], _capture_last_size[1], 1
    out = run(["xdotool", "getdisplaygeometry"]) if shutil.which("xdotool") else None
    if out and out.returncode == 0:
        w, h = out.stdout.split()
        return int(w), int(h), 1
    out = run(["xrandr"]) if shutil.which("xrandr") else None
    if out:
        for line in out.stdout.splitlines():
            if " connected" in line and "x" in line:
                geo = [p for p in line.split() if "x" in p and "+" in p]
                if geo:
                    w, h = geo[0].split("+")[0].split("x")
                    return int(w), int(h), out.stdout.count(" connected")
    if _capture_last_size:
        return _capture_last_size[0], _capture_last_size[1], 1
    raise RuntimeError("Cannot read screen size. " + (wayland_help() if is_wayland()
                       else "Install xdotool: sudo apt install xdotool"))



def _win_signatures():
    """64-bit handle safety: without restype/argtypes ctypes truncates
    pointers to 32-bit (the original's type_fast crash). Set them once."""
    if not IS_WINDOWS:
        return
    u, g, k = ctypes.windll.user32, ctypes.windll.gdi32, ctypes.windll.kernel32
    VP, UL, I, UI = ctypes.c_void_p, ctypes.c_ulonglong, ctypes.c_int, ctypes.c_uint
    for fn, rest, args in [
        (u.GetDC, VP, [VP]), (u.ReleaseDC, I, [VP, VP]),
        (u.GetSystemMetrics, I, [I]),
        (g.CreateCompatibleDC, VP, [VP]), (g.CreateCompatibleBitmap, VP, [VP, I, I]),
        (g.SelectObject, VP, [VP, VP]), (g.DeleteObject, I, [VP]),
        (g.DeleteDC, I, [VP]),
        # BitBlt/GetDIBits were missing: their HDC/HBITMAP args (>2^31)
        # overflowed ctypes' default int conversion (JD's 2026-12-24 bug:
        # screen.screenshot "argument 6: OverflowError").
        (g.BitBlt, I, [VP, I, I, I, I, VP, I, I, ctypes.c_uint32]),
        (g.GetDIBits, I, [VP, VP, UI, UI, VP, VP, UI]),
        (u.SetCursorPos, I, [I, I]), (u.GetCursorPos, I, [VP]),
        (u.mouse_event, None, [ctypes.c_uint32, ctypes.c_uint32,
                               ctypes.c_uint32, ctypes.c_int32, UL]),
        (u.keybd_event, None, [ctypes.c_uint8, ctypes.c_uint8,
                               ctypes.c_uint32, UL]),
        (u.VkKeyScanW, ctypes.c_short, [ctypes.c_wchar]),
        (u.OpenClipboard, I, [VP]), (u.CloseClipboard, I, []),
        (u.EmptyClipboard, I, []), (u.GetClipboardData, VP, [UI]),
        (u.SetClipboardData, VP, [UI, VP]),
        (k.GlobalAlloc, VP, [UI, UL]), (k.GlobalLock, VP, [VP]),
        (k.GlobalUnlock, I, [VP]), (k.GlobalFree, VP, [VP]),
        (k.GlobalMemoryStatusEx, I, [VP]),
        (u.GetForegroundWindow, VP, []), (u.FindWindowW, VP, [VP, ctypes.c_wchar_p]),
        (u.SetForegroundWindow, I, [VP]),
        (u.GetWindowTextW, I, [VP, VP, I]),
        (u.GetWindowThreadProcessId, ctypes.c_uint32, [VP, VP]),
        (u.IsWindowVisible, I, [VP]),
        (u.EnumWindows, I, [VP, VP]),
    ]:
        fn.restype, fn.argtypes = rest, args

def _png_encode_rgb(w, h, rgb):
    """Pure-stdlib PNG (fallback if JPEG encoding is unavailable)."""
    raw = bytearray()
    stride = w * 3
    for y in range(h):
        raw.append(0)
        raw += rgb[y * stride:(y + 1) * stride]
    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(bytes(raw), 3)) + chunk(b"IEND", b""))


class _GUID(ctypes.Structure):
    _fields_ = [("d1", ctypes.c_uint32), ("d2", ctypes.c_uint16),
                ("d3", ctypes.c_uint16), ("d4", ctypes.c_uint8 * 8)]


def _guid(text):
    parts = text.split("-")
    g = _GUID(int(parts[0], 16), int(parts[1], 16), int(parts[2], 16),
              (ctypes.c_uint8 * 8)(*bytes.fromhex(parts[3] + parts[4])))
    return g


def _win_jpeg_encode(w, h, bgra, quality):
    """JPEG via Windows GDI+ (gdiplus.dll, ships with Windows) - zero deps.
    bgra: top-down 32bpp buffer, stride w*4. Returns bytes or None."""
    try:
        gdip = ctypes.windll.gdiplus
        ole = ctypes.windll.ole32
        k = ctypes.windll.kernel32
    except Exception:
        return None
    VP, I, UI = ctypes.c_void_p, ctypes.c_int, ctypes.c_uint
    class StartupInput(ctypes.Structure):
        _fields_ = [("version", UI), ("callback", VP),
                    ("suppress_bg", I), ("suppress_codecs", I)]
    class EncParam(ctypes.Structure):
        _fields_ = [("guid", _GUID), ("num_values", ctypes.c_ulong),
                    ("type", ctypes.c_ulong), ("value", VP)]
    class EncParams(ctypes.Structure):
        _fields_ = [("count", UI), ("params", EncParam * 1)]
    gdip.GdiplusStartup.argtypes = [VP, VP, VP]; gdip.GdiplusStartup.restype = I
    gdip.GdiplusShutdown.argtypes = [VP]; gdip.GdiplusShutdown.restype = None
    gdip.GdipCreateBitmapFromScan0.argtypes = [I, I, I, I, VP, VP]
    gdip.GdipCreateBitmapFromScan0.restype = I
    gdip.GdipSaveImageToStream.argtypes = [VP, VP, VP, VP]
    gdip.GdipSaveImageToStream.restype = I
    gdip.GdipDisposeImage.argtypes = [VP]; gdip.GdipDisposeImage.restype = I
    ole.CreateStreamOnHGlobal.argtypes = [VP, I, VP]
    ole.CreateStreamOnHGlobal.restype = ctypes.c_long
    ole.GetHGlobalFromStream.argtypes = [VP, VP]
    ole.GetHGlobalFromStream.restype = ctypes.c_long
    k.GlobalLock.argtypes = [VP]; k.GlobalLock.restype = VP
    k.GlobalUnlock.argtypes = [VP]; k.GlobalUnlock.restype = I
    k.GlobalSize.argtypes = [VP]; k.GlobalSize.restype = ctypes.c_size_t

    token = VP()
    si = StartupInput(1, None, 0, 0)
    if gdip.GdiplusStartup(ctypes.byref(token), ctypes.byref(si), None) != 0:
        return None
    bitmap = VP(); stream = VP()
    try:
        buf = ctypes.create_string_buffer(bgra, len(bgra))
        # PixelFormat32bppARGB = 0x26200A; memory layout is BGRA, matches.
        if gdip.GdipCreateBitmapFromScan0(
                w, h, w * 4, 0x26200A,
                ctypes.cast(buf, VP), ctypes.byref(bitmap)) != 0:
            return None
        if ole.CreateStreamOnHGlobal(None, True, ctypes.byref(stream)) != 0:
            return None
        clsid = _guid("557cf401-1a04-11d3-9a73-0000f81ef32e")  # JPEG encoder
        q = ctypes.c_ulong(max(20, min(92, int(quality))))
        ep = EncParams(1, (EncParam(
            _guid("1d5be4b5-fa4a-452d-9cdd-5db35105e7eb"),  # EncoderQuality
            1, 4, ctypes.cast(ctypes.byref(q), VP)),))
        if gdip.GdipSaveImageToStream(bitmap, stream, ctypes.byref(clsid),
                                      ctypes.byref(ep)) != 0:
            return None
        hglobal = VP()
        if ole.GetHGlobalFromStream(stream, ctypes.byref(hglobal)) != 0:
            return None
        size = k.GlobalSize(hglobal)
        ptr = k.GlobalLock(hglobal)
        if not ptr or not size:
            return None
        try:
            return ctypes.string_at(ptr, size)
        finally:
            k.GlobalUnlock(hglobal)
    except Exception:
        return None
    finally:
        if bitmap:
            gdip.GdipDisposeImage(bitmap)
        if stream:  # IStream::Release is vtable slot 2
            try:
                vtbl = ctypes.cast(stream, ctypes.POINTER(VP))[0]
                release = ctypes.CFUNCTYPE(ctypes.c_ulong, VP)(
                    ctypes.cast(vtbl, ctypes.POINTER(VP))[2])
                release(stream)
            except Exception:
                pass
        gdip.GdiplusShutdown(token)


def _win_capture(max_width=1280, quality=65):
    """Capture scaled to max_width, JPEG-encoded (GDI+), PNG fallback."""
    _win_signatures()
    u, g = ctypes.windll.user32, ctypes.windll.gdi32
    g.StretchBlt.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
        ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_int,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint32]
    g.StretchBlt.restype = ctypes.c_int
    g.SetStretchBltMode.argtypes = [ctypes.c_void_p, ctypes.c_int]
    g.SetStretchBltMode.restype = ctypes.c_int
    w, h, _ = screen_size()
    tw = min(w, max(160, int(max_width)))
    th = max(1, int(h * tw / w))
    hdc = u.GetDC(None)
    mem = g.CreateCompatibleDC(hdc)
    bmp = g.CreateCompatibleBitmap(hdc, tw, th)
    old = g.SelectObject(mem, bmp)
    try:
        g.SetStretchBltMode(mem, 4)  # HALFTONE
        g.StretchBlt(mem, 0, 0, tw, th, hdc, 0, 0, w, h, 0x00CC0020)
        class BMIH(ctypes.Structure):
            _fields_ = [("biSize", ctypes.c_uint32), ("biWidth", ctypes.c_int32),
                        ("biHeight", ctypes.c_int32), ("biPlanes", ctypes.c_uint16),
                        ("biBitCount", ctypes.c_uint16), ("biCompression", ctypes.c_uint32),
                        ("biSizeImage", ctypes.c_uint32), ("biXPels", ctypes.c_int32),
                        ("biYPels", ctypes.c_int32), ("biClrUsed", ctypes.c_uint32),
                        ("biClrImportant", ctypes.c_uint32)]
        hdr = BMIH(ctypes.sizeof(BMIH), tw, -th, 1, 32, 0, tw * th * 4, 0, 0, 0, 0)
        buf = ctypes.create_string_buffer(tw * th * 4)
        g.GetDIBits(mem, bmp, 0, th, ctypes.cast(buf, ctypes.c_void_p),
                    ctypes.cast(ctypes.byref(hdr), ctypes.c_void_p), 0)
        bgra = buf.raw
    finally:
        g.SelectObject(mem, old)
        g.DeleteObject(bmp); g.DeleteDC(mem); u.ReleaseDC(None, hdc)
    jpeg = _win_jpeg_encode(tw, th, bgra, quality)
    if jpeg:
        return jpeg, "jpeg", tw, th
    rgb = bytearray(tw * th * 3)
    rgb[0::3] = bgra[2::4]; rgb[1::3] = bgra[1::4]; rgb[2::3] = bgra[0::4]
    return _png_encode_rgb(tw, th, bytes(rgb)), "png", tw, th


def _jpeg_size(data):
    """(w, h) from a JPEG SOF marker, header-only (no decode), else None.
    Change 3 CPU: lets already-JPEG frames skip a full decode/re-encode."""
    try:
        if data[:2] != b"\xff\xd8":
            return None
        pos, end = 2, len(data)
        while pos + 4 <= end:
            if data[pos] != 0xFF:
                return None
            marker = data[pos + 1]
            if marker in (0xC0, 0xC1, 0xC2):  # SOF0/1/2: len,prec,h,w
                if pos + 9 > end:
                    return None
                h = (data[pos + 5] << 8) | data[pos + 6]
                w = (data[pos + 7] << 8) | data[pos + 8]
                return (w, h) if w and h else None
            if marker == 0xDA:  # SOS: scan data, no SOF found
                return None
            seg = (data[pos + 2] << 8) | data[pos + 3]
            if seg < 2:
                return None
            pos += 2 + seg
    except Exception:
        pass
    return None


def _linux_to_jpeg(png_data, max_width, quality):
    """PNG bytes -> (jpeg_bytes, w, h) via PIL or ffmpeg if present, else None."""
    # Change 3 CPU: portal frames are ALREADY JPEG at the requested
    # quality (jpegenc quality is set before the pull). Decoding and
    # re-encoding them every sharing tick was pure waste; when no
    # resize is needed return the frame untouched - same format,
    # same dimensions, same picture (one less lossy generation).
    size = _jpeg_size(png_data)
    if size and size[0] <= max_width:
        return png_data, size[0], size[1]
    try:
        from PIL import Image
        import io
        img = Image.open(io.BytesIO(png_data))
        if img.width > max_width:
            target_h = max(1, int(img.height * max_width / img.width))
            # draft(): JPEG DCT downscale (1/2, 1/4, 1/8) inside the
            # decoder, then an exact resize to the same output size
            # computed from the ORIGINAL dimensions above.
            try:
                img.draft("RGB", (max_width, target_h))
            except Exception:
                pass
            img = img.resize((max_width, target_h))
        if img.mode != "RGB":
            img = img.convert("RGB")
        out = io.BytesIO()
        img.save(out, "JPEG", quality=max(20, min(92, int(quality))))
        return out.getvalue(), img.width, img.height
    except Exception:
        pass
    if shutil.which("ffmpeg"):
        try:
            r = subprocess.run(
                ["ffmpeg", "-y", "-i", "pipe:0", "-vf",
                 "scale='min(%d,iw)':-2" % int(max_width),
                 "-q:v", str(max(2, min(31, int(31 - quality * 0.29)))),
                 "-f", "mjpeg", "pipe:1"],
                input=png_data, capture_output=True, timeout=20,
                env=silent_env())
            if r.returncode == 0 and r.stdout[:2] == b"\xff\xd8":
                return r.stdout, None, None
        except Exception:
            pass
    return None


_capture_tool_dead = set()  # tools probed once this session and failed/black
_capture_tool_logged = ""  # last tool named in Activity log (log once)
_capture_tool_preferred = ""  # cached working silent tool (only tool used)
_capture_fallback_logged = set()  # (from,to) pairs already in Activity
_capture_last_black = None  # cached black PNG if every tool was black
_capture_last_size = None  # (w,h) of last real frame (Wayland size fallback)
_capture_frame_ts = None  # wall ts of last REAL frame (None = fresh capture)
PORTAL_STALE_S = 4.0  # cached portal frame older than this = frozen stream
PORTAL_REBUILD_COOLDOWN_S = 15.0


def _frame_is_black(png_data):
    """True if a captured PNG is black/near-black (change 2 toward
    v1.3: JD Kali connected, everything ON, but ffmpeg x11grab
    returned a black frame - wrong DISPLAY/Wayland XWayland root).
    Mean luminance < 8 and brightest sampled pixel < 24 counts as
    black. Undecodable data returns False (never reject a frame we
    cannot judge). PIL first, then ffmpeg downscale-to-gray, then a
    tiny-file heuristic for large frames."""
    # Change 3 CPU: identical bytes (static screen, cached portal
    # frame re-checked every tick) reuse the last verdict - same
    # answer, no re-decode / no ffmpeg respawn.
    cache_key = (len(png_data), hash(png_data))
    if _black_cache[0] == cache_key:
        return _black_cache[1]
    verdict = _frame_is_black_uncached(png_data)
    _black_cache[0], _black_cache[1] = cache_key, verdict
    return verdict


_black_cache = [None, False]  # (len,hash) -> verdict, change 3 CPU


def _frame_is_black_uncached(png_data):
    try:
        from PIL import Image
        import io
        img = Image.open(io.BytesIO(png_data))
        try:
            img.draft("L", (64, 36))  # JPEG DCT downscale in decoder
        except Exception:
            pass
        img = img.convert("L").resize((64, 36))
        px = list(img.getdata())
        return bool(px) and (sum(px) / len(px) < 8 and max(px) < 24)
    except Exception:
        pass
    if shutil.which("ffmpeg"):
        try:
            r = subprocess.run(
                ["ffmpeg", "-v", "error", "-i", "pipe:0", "-vf",
                 "scale=64:36,format=gray", "-f", "rawvideo", "pipe:1"],
                input=png_data, capture_output=True, timeout=20,
                env=silent_env())
            px = r.stdout
            if r.returncode == 0 and len(px) >= 64:
                return (sum(px) / len(px) < 8 and max(px) < 24)
        except Exception:
            pass
    # No decoder available: a large-dimension PNG this small can only
    # be (near-)uniform - treat as black so the chain falls through.
    if png_data[:8] == b"\x89PNG\r\n\x1a\n" and len(png_data) > 24:
        w, h = struct.unpack(">II", png_data[16:24])
        if w >= 800 and h >= 600 and len(png_data) < 8192:
            return True
    return False


# ------------------------------------------------- Wayland portal (change 4+5)
# Change 4 toward v1.3 (JD Kali Wayland, 2026-12-24): grim is blocked on
# GNOME/KDE (portal restrictions) and xdotool cannot control native
# Wayland apps, while X11 sessions had mouse/scroll problems - JD wants
# BOTH sessions working. So on Wayland, when grim/spectacle fail, capture
# + control go through ONE xdg-desktop-portal session:
#   org.freedesktop.portal.RemoteDesktop.CreateSession
#   -> SelectDevices(keyboard|pointer)
#   -> org.freedesktop.portal.ScreenCast.SelectSources(monitor,
#      persist_mode=2 + restore_token when the portal supports it)
#   -> RemoteDesktop.Start (JD approves the system popup ONCE; the
#      restore token is kept in link2link_config.json next to the app,
#      0600, and is NEVER logged)
#   -> OpenPipeWireRemote fd -> GStreamer pipewiresrc path=<node> fd=<fd>
#      -> videoconvert -> jpegenc -> appsink (frames in memory only;
#      gst-launch-1.0 to a deleted-immediately tmp file is the fallback
#      when the Gst Python typelib is missing but the tool exists)
#   Input: NotifyPointerMotionAbsolute / NotifyPointerButton /
#   NotifyPointerAxis / NotifyKeyboardKeysym on the same session,
#   preferred whenever the session is active; ydotool stays the fallback.
# Probe-once: the session/node/fd/pipeline are cached for the app
# session and a failure is cached too - no popup/sound/retry loop, ever.
# Restarting the app re-probes (e.g. after installing the packages).
# Missing gi/Gst/portal degrades to a clear named Activity/UI error with
# the exact install command; it never crashes and never falls back to
# gnome-screenshot/flameshot (sound). X11 paths are untouched.
PORTAL_DEST = "org.freedesktop.portal.Desktop"
PORTAL_PATH = "/org/freedesktop/portal/desktop"
PORTAL_RD = "org.freedesktop.portal.RemoteDesktop"
PORTAL_SC = "org.freedesktop.portal.ScreenCast"
PORTAL_SHOT = "org.freedesktop.portal.Screenshot"

_portal = {"state": "idle",  # idle | active | failed (cached, probe-once)
           "error": "", "capture_error": "",
           "conn": None, "Gio": None, "GLib": None, "Gst": None,
           "session": "", "stream": 0, "stream_w": 0, "stream_h": 0,
           "frame_w": 0, "frame_h": 0, "stream_x": 0, "stream_y": 0,
           "fd": -1, "pipeline": None, "sink": None, "enc": None,
           "launch": False, "last_frame": None, "last_frame_ts": 0.0,
           "last_rebuild_ts": 0.0, "loop_started": False,
           "logged": False, "mode": "", "input": False,
           "screenshot_error": ""}
_portal_lock = threading.RLock()
_portal_capture_lock = threading.Lock()


class _PortalResponseError(RuntimeError):
    """Portal Request.Response != 0 (1 = user cancelled, 2 = other)."""
    def __init__(self, stage, code):
        super().__init__("portal %s response %d" % (stage, code))
        self.stage, self.code = stage, code


def _portal_active():
    return _portal.get("state") == "active" and bool(_portal.get("session"))


def _portal_input_active():
    """True only when the session really has RemoteDesktop devices.
    Change 5: a ScreenCast-only session (Xfce/labwc/gtk+wlr portal,
    JD Kali) captures fine but Notify* input would fail and must
    never mark the capture session broken - input goes to ydotool."""
    return _portal_active() and bool(_portal.get("input"))


def _portal_mode_for(rd_devices, sc_sources):
    """Which portal session to open: RemoteDesktop+ScreenCast when
    keyboard/pointer exist, ScreenCast-only when only a monitor
    source exists, None when neither (Screenshot fallback then)."""
    if int(sc_sources or 0) & 0x1:
        return "remotedesktop" if int(rd_devices or 0) & 0x3 else "screencast"
    return None


def _portal_log_once(msg):
    if not _portal.get("logged"):
        _portal["logged"] = True
        slog(msg)
        STATE.audit("screen.portal", {"message": msg[:300]})


def _portal_fail(msg):
    """Cache the failure (probe-once: no repeated popup/retry), name it
    once in Activity, and raise it so the caller/UI shows it too."""
    _portal["state"] = "failed"
    _portal["error"] = msg
    _portal_log_once(msg)
    raise RuntimeError(msg)


def _portal_mark_broken(exc):
    """An active session stopped answering (revoked/closed/compositor
    restart): cache it as failed so capture/input fall back or error
    cleanly instead of hammering a dead session."""
    if _portal.get("state") != "failed":
        _portal["state"] = "failed"
        _portal["error"] = (
            "Wayland portal session stopped (%s). Restart Link To Link "
            "and approve the system popup again, or use an X11/Xorg "
            "session. Install if needed: %s"
            % (exc, portal_install_command()))
        _portal_log_once(_portal["error"])
    _portal_teardown_pipeline()


def _portal_teardown_pipeline():
    pipe = _portal.get("pipeline")
    _portal["pipeline"] = _portal["sink"] = _portal["enc"] = None
    if pipe is not None:
        try:
            Gst = _portal.get("Gst")
            pipe.set_state(Gst.State.NULL if Gst else 1)
        except Exception:
            pass


def _portal_ensure():
    """Start (once) or return the cached portal session. Raises a clear
    named RuntimeError with the install command when gi/D-Bus/portal is
    unavailable or JD declines the popup; the failure is cached so the
    sharing loop never re-pops the approval dialog."""
    if not is_wayland():
        raise RuntimeError("Wayland portal requested outside a Wayland "
                           "session")
    with _portal_lock:
        if _portal_active():
            return _portal
        if _portal["state"] == "failed":
            raise RuntimeError(_portal["error"])
        try:
            _portal_start_session()
        except RuntimeError as e:
            _portal_fail(str(e))
        except Exception as e:  # never crash on a portal surprise
            _portal_fail(
                "Wayland portal unavailable (%s: %s). Install: %s - then "
                "restart Link To Link and approve the system popup once. "
                "Or log in with an X11/Xorg session."
                % (type(e).__name__, e, portal_install_command()))
        return _portal



def _portal_request(stage, iface, method, build_params, timeout_s):
    """Portal request/response dance on the cached D-Bus connection:
    subscribe to Response on the handle_token path BEFORE calling so a
    fast reply cannot be missed; wait for JD's popup on Start."""
    Gio, GLib, conn = _portal["Gio"], _portal["GLib"], _portal["conn"]
    sender = (conn.get_unique_name() or ":0.0")[1:].replace(".", "_")
    token = "l2l" + secrets.token_hex(8)
    path = ("/org/freedesktop/portal/desktop/request/%s/%s"
            % (sender, token))
    box, done = {}, threading.Event()

    def on_response(_c, _s, obj_path, _i, _m, params, _u):
        if obj_path == path:
            box["value"] = params.unpack()  # (response, results)
            done.set()
    sub = conn.signal_subscribe(
        PORTAL_DEST, "org.freedesktop.portal.Request", "Response",
        path, None, Gio.DBusSignalFlags.NONE, on_response, None)
    try:
        conn.call_sync(PORTAL_DEST, PORTAL_PATH, iface, method,
                       build_params(token),
                       GLib.VariantType.new("(o)"),
                       Gio.DBusCallFlags.NONE,
                       int(timeout_s * 1000) + 10000, None)
        if not done.wait(timeout_s):
            raise RuntimeError(
                "Wayland portal %s timed out after %ds waiting for "
                "the system popup - approve it, then restart Link To "
                "Link to retry." % (stage, timeout_s))
    finally:
        try:
            conn.signal_unsubscribe(sub)
        except Exception:
            pass
    code, results = box["value"]
    if code != 0:
        raise _PortalResponseError(stage, int(code))
    return results or {}


def _portal_run_session(request, variant, restore, mode):
    """Open one portal session. mode remotedesktop: CreateSession +
    SelectDevices on RemoteDesktop, SelectSources on ScreenCast,
    Start on RemoteDesktop (capture+input). mode screencast
    (change 5, Xfce/labwc/gtk+wlr with no RemoteDesktop devices):
    CreateSession/SelectSources/Start all on ScreenCast, NO
    SelectDevices - capture only, input via ydotool. If the
    RemoteDesktop path fails at CreateSession/SelectDevices (not a
    user-cancelled Start popup), fall back to ScreenCast-only in
    the same attempt. One bounded retry without a stale restore
    token. Returns (session, results, mode_used)."""
    def opts(token, extra=None):
        d = {"handle_token": variant("s", token)}
        if extra:
            d.update(extra)
        return d

    modes = ["remotedesktop", "screencast"] if mode == "remotedesktop" \
        else ["screencast"]
    no_persist = False
    for attempt in (0, 1, 2):
        use_restore = restore if attempt == 0 else ""
        for mode_used in modes:
            iface = PORTAL_RD if mode_used == "remotedesktop" else PORTAL_SC
            try:
                results = request(
                    "CreateSession", iface, "CreateSession",
                    lambda tok: variant("(a{sv})", (opts(tok, {
                        "session_handle_token": variant(
                            "s", "l2l" + secrets.token_hex(8))}),)), 30)
                session = str(results.get("session_handle") or "")
                if not session:
                    raise RuntimeError("Wayland portal CreateSession "
                                       "returned no session handle")
                # change 6: GNOME rejects persist on RemoteDesktop
                # ("Remote desktop sessions cannot persist") - only
                # ScreenCast-only sessions may persist/restore.
                persist = {}
                if mode_used == "screencast" and not no_persist:
                    persist = {"persist_mode": variant("u", 2)}
                    if use_restore:
                        persist["restore_token"] = variant("s", use_restore)
                if mode_used == "remotedesktop":
                    request("SelectDevices", PORTAL_RD, "SelectDevices",
                            lambda tok: variant("(oa{sv})", (session, opts(
                                tok, dict(persist,
                                          types=variant("u", 3))))),
                            30)  # types: 1=keyboard | 2=pointer
                request("SelectSources", PORTAL_SC, "SelectSources",
                        lambda tok: variant("(oa{sv})", (session, opts(
                            tok, dict(persist,
                                      types=variant("u", 1),
                                      multiple=variant("b", False),
                                      cursor_mode=variant("u", 2))))),
                        30)  # types: 1=monitor; cursor embedded
                slog("Wayland portal: starting %s session - approve "
                     "the system popup once if it appears%s"
                     % (mode_used,
                        " (monitor + keyboard/pointer)"
                        if mode_used == "remotedesktop"
                        else " (share the monitor; input via ydotool)"))
                results = request(
                    "Start", iface, "Start",
                    lambda tok: variant("(osa{sv})",
                                        (session, "", opts(tok))), 180)
                return session, results, mode_used
            except Exception as e:
                msg = str(e)
                if (not no_persist and attempt < 2 and
                        ("InvalidArgument" in msg or
                         "cannot persist" in msg)):
                    no_persist = True
                    slog("Wayland portal: persist rejected (%s) - "
                         "retrying without persist_mode/restore_token"
                         % msg[:120])
                    break  # next attempt, no persist anywhere
                if not isinstance(e, _PortalResponseError):
                    raise
                if (mode_used == "remotedesktop" and e.code != 1
                        and e.stage in ("CreateSession", "SelectDevices")):
                    slog("Wayland portal: RemoteDesktop %s failed "
                         "(response %d) - falling back to "
                         "ScreenCast-only capture, input via ydotool"
                         % (e.stage, e.code))
                    continue  # next mode: screencast-only
                if use_restore and attempt == 0 and e.code != 1:
                    STATE.cfg["portal_restore_token"] = ""
                    STATE.save()  # stale token forgotten, never logged
                    restore = ""
                    break  # retry attempt without restore token
                if e.code == 1:
                    raise RuntimeError(
                        "Wayland portal approval was cancelled/"
                        "declined in the system popup (%s). Restart "
                        "Link To Link and approve the popup for "
                        "Wayland capture, or log in with an "
                        "X11/Xorg session." % e.stage)
                raise RuntimeError(
                    "Wayland portal %s failed (response %d). "
                    "Install: %s - then restart Link To Link, or use "
                    "an X11/Xorg session."
                    % (e.stage, e.code, portal_install_command()))
    raise RuntimeError("Wayland portal session could not be started. "
                       "Install: %s - then restart Link To Link."
                       % portal_install_command())


def _portal_start_session():
    try:
        import gi
        gi.require_version("Gio", "2.0")
        gi.require_version("GLib", "2.0")
        from gi.repository import Gio, GLib
    except Exception as e:
        raise RuntimeError(
            "Wayland portal unavailable: PyGObject (python3-gi) is not "
            "installed (%s), so grim-blocked GNOME/KDE Wayland cannot be "
            "captured/controlled. Install: %s - then restart Link To "
            "Link. (gnome-screenshot/flameshot deliberately not used: "
            "sound.)" % (e, portal_install_command()))
    _portal["Gio"], _portal["GLib"] = Gio, GLib
    try:
        conn = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    except Exception as e:
        raise RuntimeError(
            "Wayland portal unavailable: no D-Bus session bus (%s). Log "
            "into a GNOME/KDE Wayland desktop session, install: %s - "
            "then restart Link To Link." % (e, portal_install_command()))
    _portal["conn"] = conn
    if not _portal["loop_started"]:
        # Response/Closed signals are delivered on the GLib main loop;
        # run it on its own daemon thread (Tk keeps the main thread).
        _portal["loop_started"] = True
        loop = GLib.MainLoop()
        threading.Thread(target=loop.run, daemon=True,
                         name="l2l-portal-glib").start()

    def call(iface, method, params, reply_sig, timeout_ms=30000):
        return conn.call_sync(
            PORTAL_DEST, PORTAL_PATH, iface, method, params,
            GLib.VariantType.new(reply_sig) if reply_sig else None,
            Gio.DBusCallFlags.NONE, timeout_ms, None)

    # Is the portal service even running?
    try:
        owned = conn.call_sync(
            "org.freedesktop.DBus", "/org/freedesktop/DBus",
            "org.freedesktop.DBus", "NameHasOwner",
            GLib.Variant("(s)", (PORTAL_DEST,)),
            GLib.VariantType.new("(b)"), Gio.DBusCallFlags.NONE,
            10000, None).unpack()[0]
    except Exception:
        owned = True  # let the real calls below name the failure
    if not owned:
        raise RuntimeError(
            "Wayland portal unavailable: %s is not running (no "
            "xdg-desktop-portal backend for this desktop). Install: %s "
            "- then log out/in and restart Link To Link."
            % (PORTAL_DEST, portal_install_command()))
    # Interface sanity (change 5): missing/empty RemoteDesktop is
    # NOT fatal - Xfce/labwc/gtk+wlr portals offer ScreenCast only
    # (JD Kali: "offers no keyboard/pointer devices"). Capture then
    # runs ScreenCast-only and input falls back to ydotool.
    props = {}
    for iface, prop in ((PORTAL_RD, "AvailableDeviceTypes"),
                        (PORTAL_SC, "AvailableSourceTypes")):
        try:
            props[iface] = int(call(
                "org.freedesktop.DBus.Properties", "Get",
                GLib.Variant("(ss)", (iface, prop)), "(v)",
                10000).unpack()[0])
        except Exception:
            props[iface] = 0  # interface not offered by this backend
    mode = _portal_mode_for(props.get(PORTAL_RD, 0),
                            props.get(PORTAL_SC, 0))
    if mode is None:
        raise RuntimeError(
            "Wayland portal offers no monitor screen-cast source "
            "(RemoteDesktop devices=%d, ScreenCast sources=%d). "
            "Install: %s - then log out/in and restart Link To Link."
            % (props.get(PORTAL_RD, 0), props.get(PORTAL_SC, 0),
               portal_install_command()))
    if mode == "screencast":
        slog("Wayland portal: no keyboard/pointer devices offered - "
             "using ScreenCast-only capture; click/type/scroll via "
             "ydotool (install: %s)" % portal_install_command())
    restore = str(STATE.cfg.get("portal_restore_token") or "")
    session, results, mode_used = _portal_run_session(
        _portal_request, GLib.Variant, restore, mode)
    streams = results.get("streams") or []
    if not streams:
        raise RuntimeError(
            "Wayland portal session started but no monitor stream was "
            "shared - restart Link To Link and share the monitor in "
            "the system popup.")
    node, sprops = streams[0][0], (streams[0][1] or {})
    # "size" = logical compositor size; "logical_size" (newer
    # portals) is the same space explicitly - prefer it if present.
    size = sprops.get("logical_size") or sprops.get("size") or (0, 0)
    pos = sprops.get("position") or (0, 0)
    _portal.update({"state": "active", "error": "", "session": session,
                    "stream": int(node), "mode": mode_used,
                    "input": mode_used == "remotedesktop",
                    "stream_w": int(size[0]) if len(size) > 0 else 0,
                    "stream_h": int(size[1]) if len(size) > 1 else 0,
                    "frame_w": 0, "frame_h": 0,
                    "stream_x": int(pos[0]) if len(pos) > 0 else 0,
                    "stream_y": int(pos[1]) if len(pos) > 1 else 0,
                    "fd": -1, "capture_error": "", "last_frame": None})
    new_token = str(results.get("restore_token") or "")
    if new_token and new_token != restore:
        STATE.cfg["portal_restore_token"] = new_token
        STATE.save()  # config next to app, 0600; value never logged
        STATE.audit("screen.portal_restore_saved",
                    {"restore_token_saved": True})
    # If JD stops sharing from the system indicator, fail cleanly once.
    try:
        def on_closed(_c, _s, _p, _i, _m, _params, _u):
            if _portal.get("session") == session:
                _portal_mark_broken("session closed by the system")
        conn.signal_subscribe(
            PORTAL_DEST, "org.freedesktop.portal.Session", "Closed",
            session, None, Gio.DBusSignalFlags.NONE, on_closed, None)
    except Exception:
        pass
    slog("Wayland portal session ACTIVE (%s, monitor stream %dx%d; "
         "capture via PipeWire, input via %s)"
         % (mode_used, _portal["stream_w"], _portal["stream_h"],
            "portal" if _portal["input"] else "ydotool"))
    STATE.audit("screen.portal_active",
                {"stream_w": _portal["stream_w"],
                 "stream_h": _portal["stream_h"], "mode": mode_used,
                 "input": _portal["input"]})

def _portal_open_fd():
    """OpenPipeWireRemote -> cached PipeWire fd for the session."""
    if _portal.get("fd", -1) >= 0:
        return _portal["fd"]
    Gio, GLib, conn = _portal["Gio"], _portal["GLib"], _portal["conn"]
    reply, fd_list = conn.call_with_unix_fd_list_sync(
        PORTAL_DEST, PORTAL_PATH, PORTAL_SC, "OpenPipeWireRemote",
        GLib.Variant("(oa{sv})", (_portal["session"], {})),
        GLib.VariantType.new("(h)"), Gio.DBusCallFlags.NONE,
        30000, None, None)
    fd = fd_list.get(int(reply.unpack()[0]))
    _portal["fd"] = int(fd)
    return _portal["fd"]


def _portal_capture_fail(msg):
    """Capture-only failure (input may still work): cached, named once
    in Activity, raised to the caller - no rebuild/retry loop."""
    _portal["capture_error"] = msg
    _portal_log_once(msg)
    raise RuntimeError(msg)


_frame_result_cache = [None, None]  # change 3 CPU: static-screen reuse


def _portal_frame_result(data, w, h, max_width, quality):
    # Change 3 CPU: a static screen returns the SAME cached JPEG every
    # sharing tick; resizing/re-encoding it each time was pure waste.
    # Identical input bytes + width + quality => identical result.
    key = (len(data), hash(data), w, h, max_width, quality)
    if _frame_result_cache[0] == key:
        return _frame_result_cache[1]
    conv = _linux_to_jpeg(data, max_width, quality)
    if conv:
        jpeg, jw, jh = conv
        if jw is None:
            jw = min(w, max_width)
            jh = max(1, int(h * jw / w)) if w else h
        result = (jpeg, "jpeg", jw, jh)
    else:
        result = (data, "jpeg", w, h)
    _frame_result_cache[0], _frame_result_cache[1] = key, result
    return result


def _portal_build_pipeline(quality):
    if _portal.get("pipeline") is not None or _portal.get("launch"):
        return
    Gst = None
    try:
        import gi
        gi.require_version("Gst", "1.0")
        # GstApp typelib must be loaded or appsink has no
        # try_pull_sample method (JD GNOME error, change 7).
        gi.require_version("GstApp", "1.0")
        from gi.repository import Gst as _Gst, GstApp as _GstApp
        Gst = _Gst
        _portal["GstApp"] = _GstApp
        Gst.init(None)
    except Exception:
        Gst = None
    elements = ("pipewiresrc", "queue", "videorate", "videoconvert",
                "jpegenc", "appsink")
    if Gst is None or any(Gst.ElementFactory.find(e) is None
                          for e in elements):
        if shutil.which("gst-launch-1.0"):
            _portal["launch"] = True  # tmp-file fallback, deleted after
            return
        _portal_capture_fail(
            "Wayland portal session is active but GStreamer PipeWire "
            "capture is missing (pipewiresrc/jpegenc). Install: %s - "
            "then restart Link To Link." % portal_install_command())
    _portal["Gst"] = Gst
    try:
        fd = _portal_open_fd()
    except Exception as e:
        _portal_capture_fail(
            "Wayland portal OpenPipeWireRemote failed (%s). Install: "
            "%s - then restart Link To Link."
            % (e, portal_install_command()))
    try:
        # Change 3 CPU (JD Kali python3 ~51%): PipeWire delivers the
        # monitor at its refresh rate (up to 60fps) and the old
        # pipeline videoconvert+jpegenc-encoded EVERY frame at full
        # 1920x1080, while the sharing loop only ever pulls
        # max_stream_fps() (2 on Linux). videorate drop-only caps the
        # stream to that same fps BEFORE convert/encode, so ~30x
        # fewer frames are encoded; delivered frames, fps, size and
        # quality are unchanged. drop-only = never duplicate a frame
        # on a static screen (stale-frame logic untouched).
        pipe = Gst.parse_launch(
            "pipewiresrc name=src do-timestamp=true ! "
            "queue leaky=downstream max-size-buffers=1 "
            "max-size-bytes=0 max-size-time=0 ! "
            "videorate drop-only=true ! "
            "video/x-raw,framerate=%d/1 ! videoconvert ! "
            "jpegenc name=enc quality=%d ! appsink name=sink "
            "max-buffers=1 drop=true sync=false"
            % (max_stream_fps(), max(20, min(92, int(quality)))))
        src = pipe.get_by_name("src")
        try:
            src.set_property("path", str(_portal["stream"]))
        except Exception:
            src.set_property("path", int(_portal["stream"]))
        # Hand the element a dup: our cached fd stays ours to reuse.
        src.set_property("fd", os.dup(fd))
        _portal["pipeline"] = pipe
        _portal["sink"] = pipe.get_by_name("sink")
        _portal["enc"] = pipe.get_by_name("enc")
        if pipe.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
            raise RuntimeError("pipeline refused PLAYING state")
    except Exception as e:
        _portal_teardown_pipeline()
        _portal_capture_fail(
            "Wayland portal PipeWire pipeline failed (%s). Install: %s "
            "- then restart Link To Link."
            % (e, portal_install_command()))


def _portal_capture_launch(max_width, quality):
    """gst-launch-1.0 fallback: one frame to a tmp JPEG, read, delete.
    Only used when the Gst Python typelib/elements are missing."""
    try:
        fd = _portal_open_fd()
    except Exception as e:
        _portal_capture_fail(
            "Wayland portal OpenPipeWireRemote failed (%s). Install: "
            "%s - then restart Link To Link."
            % (e, portal_install_command()))
    tmp_fd, tmp = tempfile.mkstemp(prefix="l2l-portal-", suffix=".jpg")
    os.close(tmp_fd)
    try:
        r = subprocess.run(
            ["gst-launch-1.0", "-q",
             "pipewiresrc", "path=%d" % _portal["stream"],
             "fd=%d" % fd, "num-buffers=1", "!",
             "videoconvert", "!",
             "jpegenc", "quality=%d" % max(20, min(92, int(quality))),
             "!", "filesink", "location=" + tmp],
            capture_output=True, text=True, timeout=15,
            pass_fds=(fd,), env=silent_env())
        data = open(tmp, "rb").read() if os.path.exists(tmp) else b""
        if r.returncode != 0 or data[:2] != b"\xff\xd8":
            _portal_capture_fail(
                "Wayland portal gst-launch capture failed (%s). "
                "Install: %s - then restart Link To Link."
                % ((r.stderr or r.stdout or "no frame").strip()[:160],
                   portal_install_command()))
    except subprocess.TimeoutExpired:
        _portal_capture_fail(
            "Wayland portal gst-launch capture timed out (no PipeWire "
            "frame). Restart Link To Link and approve the popup again.")
    finally:
        try:
            os.remove(tmp)
        except Exception:
            pass
    w = _portal["stream_w"] or 0
    h = _portal["stream_h"] or 0
    return data, w, h


def _portal_screenshot_capture(max_width=1280, quality=65):
    """Last capture fallback (change 5): org.freedesktop.portal.
    Screenshot single frame, non-interactive (no picker). The portal
    writes a PNG file and returns its URI; we read it, delete it
    immediately (in-memory-only promise), convert to JPEG. Failure
    is cached probe-once - no popup/retry loop, no sound tools."""
    if _portal.get("screenshot_error"):
        raise RuntimeError(_portal["screenshot_error"])
    if not (_portal.get("conn") and _portal.get("Gio")
            and _portal.get("GLib")):
        raise RuntimeError("Wayland portal Screenshot unavailable: "
                           "no portal D-Bus connection")
    GLib = _portal["GLib"]
    try:
        results = _portal_request(
            "Screenshot", PORTAL_SHOT, "Screenshot",
            lambda tok: GLib.Variant("(sa{sv})", ("", {
                "handle_token": GLib.Variant("s", tok),
                "interactive": GLib.Variant("b", False),
                "modal": GLib.Variant("b", False)})), 30)
        uri = str(results.get("uri") or "")
        if not uri.startswith("file://"):
            raise RuntimeError("portal Screenshot returned no file URI")
        from urllib.parse import unquote, urlparse
        path = unquote(urlparse(uri).path)
        try:
            data = open(path, "rb").read()
        finally:
            try:
                os.remove(path)
            except Exception:
                pass
        if not data or _frame_is_black(data):
            raise RuntimeError("portal Screenshot frame empty/black")
        if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) > 24:
            w, h = struct.unpack(">II", data[16:24])
        else:
            w = h = 0
        if w and h:
            globals()["_capture_last_size"] = (w, h)
        conv = _linux_to_jpeg(data, max_width, quality)
        if conv:
            jpeg, jw, jh = conv
            if jw is None:
                jw = min(w, max_width)
                jh = max(1, int(h * jw / w)) if w else h
            _portal["last_frame"] = (jpeg, jw, jh)
            _portal["last_frame_ts"] = time.time()
            globals()["_capture_frame_ts"] = _portal["last_frame_ts"]
            return jpeg, "jpeg", jw, jh
        _portal["last_frame_ts"] = time.time()
        globals()["_capture_frame_ts"] = _portal["last_frame_ts"]
        return data, "png", w, h
    except Exception as e:
        msg = ("Wayland portal Screenshot fallback failed (%s). "
               "Install: %s - then restart Link To Link."
               % (e, portal_install_command()))
        if "empty/black" not in str(e):
            _portal["screenshot_error"] = msg  # probe-once (black may
            # just be a locked screen; sharing loop backs off 30s)
        _portal_log_once(msg)
        raise RuntimeError(msg)


def _portal_capture(max_width=1280, quality=65):
    """Portal capture: PipeWire stream first; if the session cannot
    start or the stream pipeline fails, the portal Screenshot
    single-frame is the last fallback (change 5)."""
    try:
        return _portal_capture_stream(max_width, quality)
    except RuntimeError as stream_err:
        try:
            frame = _portal_screenshot_capture(max_width, quality)
        except RuntimeError:
            raise stream_err  # name the primary failure
        if _capture_tool_logged != "portal-screenshot":
            globals()["_capture_tool_logged"] = "portal-screenshot"
            slog("Screen capture tool: portal-screenshot "
                 "(xdg-desktop-portal Screenshot single-frame, "
                 "silent; gnome-screenshot/flameshot never used)")
            STATE.audit("screen.capture_tool",
                        {"tool": "portal-screenshot"})
        globals()["_capture_tool_preferred"] = "portal-screenshot"
        return frame


def _portal_pull_sample(sink, timeout_ns):
    """Pull one appsink sample. Prefer try_pull_sample (needs the
    GstApp typelib loaded, change 7); fall back to the
    try-pull-sample action signal if the method is missing."""
    try:
        return sink.try_pull_sample(timeout_ns)
    except AttributeError:
        return sink.emit("try-pull-sample", timeout_ns)


def _portal_pull_newest(sink, Gst, wait_s):
    """Pull one sample, then drain any queued samples and keep only
    the NEWEST - never serve encoder backlog frame-by-frame."""
    sample = _portal_pull_sample(sink, int(wait_s * Gst.SECOND))
    if sample is None:
        return None
    for _ in range(240):
        newer = _portal_pull_sample(sink, 0)
        if newer is None:
            break
        sample = newer
    return sample


def _portal_capture_stream(max_width=1280, quality=65):
    """One JPEG frame from the portal PipeWire stream, in memory.
    Static screens produce no new PipeWire frames, so a pull timeout
    returns the cached last frame instead of erroring/looping."""
    _portal_ensure()
    if _portal.get("capture_error"):
        raise RuntimeError(_portal["capture_error"])
    with _portal_capture_lock:
        if _portal.get("capture_error"):
            raise RuntimeError(_portal["capture_error"])
        _portal_build_pipeline(quality)
        if _portal.get("launch"):
            data, w, h = _portal_capture_launch(max_width, quality)
        else:
            Gst, sink = _portal["Gst"], _portal["sink"]
            if _portal.get("enc") is not None:
                try:
                    _portal["enc"].set_property(
                        "quality", max(20, min(92, int(quality))))
                except Exception:
                    pass
            bus = _portal["pipeline"].get_bus()
            msg = bus.pop_filtered(Gst.MessageType.ERROR) if bus else None
            if msg is not None:
                err, _dbg = msg.parse_error()
                _portal_teardown_pipeline()
                _portal_capture_fail(
                    "Wayland portal PipeWire stream error (%s). "
                    "Restart Link To Link and approve the popup again."
                    % err)
            sample = _portal_pull_newest(
                sink, Gst, 5.0 if not _portal.get("last_frame") else 1.0)
            if sample is None and _portal.get("last_frame"):
                age = time.time() - (_portal.get("last_frame_ts") or 0)
                if age <= PORTAL_STALE_S:
                    # Static screen: no damage, cached frame IS current.
                    data, w, h = _portal["last_frame"]
                    globals()["_capture_frame_ts"] = \
                        _portal["last_frame_ts"]
                    return _portal_frame_result(data, w, h, max_width,
                                                 quality)
                # Frozen/backlogged stream (JD: same JPEG for minutes
                # while the screen changed). Rebuild the pipeline on
                # the SAME approved session (no new popup), once per
                # cooldown; a fresh pipewiresrc gets the current frame
                # immediately even on a static screen.
                if time.time() - (_portal.get("last_rebuild_ts")
                                  or 0) >= PORTAL_REBUILD_COOLDOWN_S:
                    _portal["last_rebuild_ts"] = time.time()
                    slog("Wayland portal frame stale %.0fs - rebuilding "
                         "PipeWire pipeline (same session)" % age)
                    _portal_teardown_pipeline()
                    _portal_build_pipeline(quality)
                    if not _portal.get("launch"):
                        sample = _portal_pull_newest(
                            _portal["sink"], _portal["Gst"], 2.0)
                    if sample is None:
                        # Honest error -> _portal_capture falls back to
                        # a fresh portal Screenshot frame. Never serve
                        # the ancient cache as if it were live.
                        raise RuntimeError(
                            "Wayland portal PipeWire frame stale "
                            "(%.0fs, pipeline rebuild gave no frame)"
                            % age)
                else:
                    data, w, h = _portal["last_frame"]
                    globals()["_capture_frame_ts"] = \
                        _portal["last_frame_ts"]
                    return _portal_frame_result(data, w, h, max_width,
                                                 quality)
            if sample is None:
                _portal_capture_fail(
                    "Wayland portal gave no PipeWire frame within 5s "
                    "(screen locked/asleep, or sharing not approved). "
                    "Unlock the screen, restart Link To Link and "
                    "approve the system popup.")
            buf = sample.get_buffer()
            data = buf.extract_dup(0, buf.get_size())
            w, h = _portal["stream_w"], _portal["stream_h"]
            try:
                struct = sample.get_caps().get_structure(0)
                w = int(struct.get_value("width") or w)
                h = int(struct.get_value("height") or h)
            except Exception:
                pass
        if not data or data[:2] != b"\xff\xd8":
            _portal_capture_fail(
                "Wayland portal frame was not a JPEG. Install: %s - "
                "then restart Link To Link." % portal_install_command())
        if _frame_is_black(data):
            # Keep the session (screen may unlock); named error, and
            # the sharing loop's 30s backoff prevents any busy loop.
            raise RuntimeError(
                "Screen sharing paused: Wayland portal frame is black "
                "(screen locked/black?). Unlock the screen - capture "
                "resumes on the same approved portal session.")
        _portal["last_frame"] = (data, w, h)
        _portal["last_frame_ts"] = time.time()
        globals()["_capture_frame_ts"] = _portal["last_frame_ts"]
        if w and h:
            _portal["frame_w"], _portal["frame_h"] = int(w), int(h)
            globals()["_capture_last_size"] = (w, h)
        return _portal_frame_result(data, w, h, max_width, quality)


# Portal input: evdev button codes + X keysyms (original tables).
PORTAL_BUTTONS = {"left": 272, "right": 273, "middle": 274}
PORTAL_KEYSYMS = {
    "esc": 0xFF1B, "escape": 0xFF1B, "enter": 0xFF0D, "tab": 0xFF09,
    "space": 0x20, "backspace": 0xFF08, "delete": 0xFFFF,
    "home": 0xFF50, "left": 0xFF51, "up": 0xFF52, "right": 0xFF53,
    "down": 0xFF54, "pageup": 0xFF55, "pagedown": 0xFF56,
    "end": 0xFF57, "insert": 0xFF63, "ctrl": 0xFFE3, "control": 0xFFE3,
    "shift": 0xFFE1, "alt": 0xFFE9, "win": 0xFFEB,
    "capslock": 0xFFE5, "numlock": 0xFF7F, "scrolllock": 0xFF14,
    "pause": 0xFF13, "printscreen": 0xFF61}
for _i in range(1, 13):
    PORTAL_KEYSYMS["f%d" % _i] = 0xFFBE + _i - 1


def _portal_named_keysym(name):
    if name in PORTAL_KEYSYMS:
        return PORTAL_KEYSYMS[name]
    if len(name) == 1 and 32 <= ord(name) <= 126:
        return ord(name)
    return None


def _portal_keysym_for_char(ch):
    """Basic ASCII keysym for one typed character, else None (caller
    falls back to clipboard paste for complex/Unicode text)."""
    if ch in ("\n", "\r"):
        return 0xFF0D
    if ch == "\t":
        return 0xFF09
    if len(ch) == 1 and 32 <= ord(ch) <= 126:
        return ord(ch)
    return None


def _portal_axis_dy(notches):
    """Our notches are positive=up; portal axis dy positive=down, one
    unit per wheel notch."""
    return float(-int(notches))


class _PortalNotifyError(RuntimeError):
    """A Notify* D-Bus call failed: the session itself is broken."""


def _portal_notify(method, sig, args):
    Gio, GLib, conn = _portal["Gio"], _portal["GLib"], _portal["conn"]
    try:
        conn.call_sync(PORTAL_DEST, PORTAL_PATH, PORTAL_RD, method,
                       GLib.Variant(sig, args), None,
                       Gio.DBusCallFlags.NONE, 5000, None)
    except Exception as e:
        raise _PortalNotifyError("%s failed: %s" % (method, e))


def _portal_scale():
    """Stream-pixel / logical ratio (1.5 on JD's GNOME 150%).
    1.0 until a frame reveals the real stream-pixel size."""
    if _portal.get("frame_w") and _portal.get("stream_w"):
        return max(1.0, _portal["frame_w"] / _portal["stream_w"])
    return 1.0


def _portal_move_px(px, py):
    """px/py are in stream-pixel space (screen_size frame size).
    Change 8 (JD live, GNOME 150%): mutter divides absolute coords
    by scale, so sending logical coords landed at 1/scale (67%).
    Send stream-pixel coords; the portal frontend rejects coords
    past the logical size, so clamp the absolute move there and
    cover the remainder with relative motion (logical px).
    Non-GNOME (KDE expects logical): convert down by scale."""
    px, py = int(px), int(py)
    scale = _portal_scale()
    lw, lh = _portal.get("stream_w") or 0, _portal.get("stream_h") or 0
    if scale > 1.01 and lw and lh:
        if "GNOME" not in os.environ.get("XDG_CURRENT_DESKTOP", "").upper():
            px, py = int(px / scale), int(py / scale)
            scale = 1.0
    if lw and lh and scale <= 1.01:
        px = max(0, min(lw - 1, px)); py = max(0, min(lh - 1, py))
    ax = max(0, min(lw - 1, px)) if lw else px
    ay = max(0, min(lh - 1, py)) if lh else py
    _portal_notify("NotifyPointerMotionAbsolute", "(oa{sv}udd)",
                   (_portal["session"], {}, int(_portal["stream"]),
                    float(ax), float(ay)))
    if scale > 1.01 and (px > ax or py > ay):
        _portal_notify("NotifyPointerMotion", "(oa{sv}dd)",
                       (_portal["session"], {},
                        (px - ax) / scale, (py - ay) / scale))


def _portal_button(button, down):
    _portal_notify("NotifyPointerButton", "(oa{sv}iu)",
                   (_portal["session"], {}, PORTAL_BUTTONS[button],
                    1 if down else 0))


def _portal_scroll(notches):
    _portal_notify("NotifyPointerAxis", "(oa{sv}dd)",
                   (_portal["session"], {}, 0.0,
                    _portal_axis_dy(notches)))


def _portal_keysym(keysym, down):
    _portal_notify("NotifyKeyboardKeysym", "(oa{sv}iu)",
                   (_portal["session"], {}, int(keysym),
                    1 if down else 0))


def _portal_key_combo(parts):
    syms = []
    for part in parts:
        sym = _portal_named_keysym(part)
        if sym is None:
            raise ValueError("unknown key for Wayland portal: %s" % part)
        syms.append(sym)
    pressed = []
    try:
        for sym in syms:
            _portal_keysym(sym, True)
            pressed.append(sym)
        time.sleep(0.05)
    finally:
        for sym in reversed(pressed):  # never leave a key held
            try:
                _portal_keysym(sym, False)
            except Exception:
                pass


def _portal_type_basic(text):
    for ch in str(text):
        sym = _portal_keysym_for_char(ch)
        if sym is None:  # caller checked; be safe, skip nothing silently
            raise ValueError("non-ASCII character needs clipboard paste")
        _portal_keysym(sym, True)
        try:
            _portal_keysym(sym, False)
        except Exception:
            try:
                _portal_keysym(sym, False)
            except Exception:
                pass
            raise
        time.sleep(0.005)


def capture_screen(max_width=1280, quality=65):
    """(image_bytes, format, width, height). JPEG on Windows via GDI+;
    Linux converts to JPEG when PIL/ffmpeg exist, else PNG. In-memory only
    (temp capture file on Linux is deleted immediately).

    Change 9 HARD FIX: gnome-screenshot (and any sound-making tool)
    is REMOVED from the chain entirely - JD still heard the shutter
    sound after change 8, so it is never called again, even if it is
    the only tool installed. v1.2 (change 10): sound STILL heard with
    change 9 confirmed running, so flameshot is removed too - on
    Kali/XFCE it can fire a desktop notification (with sound) per
    capture. ONLY truly silent tools remain: scrot, maim, grim,
    ImageMagick import, ffmpeg x11grab. No notify-send/paplay/aplay/
    bell anywhere in this path. If none works, raise a clear install
    instruction; the sharing loop then backs off 30s and logs once -
    never a sound retry. The tool actually used is named ONCE in the
    Activity log so JD can report it if sound ever persists.

    Change 4 toward v1.3: on Wayland, if grim/spectacle are missing,
    blocked (GNOME/KDE) or black, capture falls through to the
    xdg-desktop-portal RemoteDesktop/ScreenCast + PipeWire session
    (approve the system popup once; see the portal section above).
    Once the portal is the working tool it is cached and used directly.
    X11 chain unchanged."""
    global _capture_tool_logged, _capture_tool_preferred, _capture_last_black
    globals()["_capture_frame_ts"] = None  # portal sets it if cached
    max_width = max(160, min(3840, int(max_width)))
    if IS_WINDOWS:
        return _win_capture(max_width, quality)
    if is_wayland() and _capture_tool_preferred == "portal" \
            and _portal_active():
        return _portal_capture(max_width, quality)
    if is_wayland() and _capture_tool_preferred == "portal-screenshot" \
            and not _portal.get("screenshot_error"):
        return _portal_screenshot_capture(max_width, quality)
    fd, tmp = tempfile.mkstemp(prefix="l2l-shot-", suffix=".png")
    os.close(fd)
    errors = []
    black_from = []  # tools that returned a black frame this call
    last_black = _capture_last_black  # cached; no re-probe if all black
    try:
        # Change 1 toward v1.3: scrot BEEPS by default on some builds
        # (JD Kali: capture_tool=scrot, ton-ton persisted) - it goes
        # LAST and always with -z/--silent. ffmpeg/import first.
        # Change 2: a tool that returns a BLACK frame (ffmpeg x11grab
        # on the wrong DISPLAY / Wayland XWayland root, JD Kali with
        # everything ON) is treated as failed and the chain falls
        # through to the next silent tool in the SAME call; the last
        # tool that gave a real frame is tried first next time, so
        # scrot -z effectively becomes first after one fallback.
        if is_wayland():
            # Change 3: Wayland capture only - grim (silent, wlroots)
            # first, then KDE spectacle background/no-notification.
            # X11 tools are NOT probed here: they return the black
            # XWayland root and waste the probe-once budget.
            # gnome-screenshot/flameshot NEVER (sound, JD Kali).
            _log_wayland_help_once()
            chain = [["grim", tmp],
                     ["spectacle", "-b", "-n", "-o", tmp]]
        else:
            chain = [["ffmpeg", "-y", "-f", "x11grab", "-i",
                      os.environ.get("DISPLAY") or ":0",
                      "-frames:v", "1", tmp],
                     ["import", "-window", "root", tmp],
                     ["maim", tmp],
                     ["grim", tmp],
                     ["scrot", "-z", "-o", tmp]]
        if _capture_tool_preferred:
            chain.sort(key=lambda c: c[0] != _capture_tool_preferred)
        for cmd in chain:
            tool = cmd[0]
            if not shutil.which(tool):
                if is_wayland():
                    errors.append("%s not installed" % tool)
                continue
            # Change 2 (JD: sound once per minute for one second):
            # each tool is probed AT MOST ONCE per session. The old
            # 60s skip timer re-probed a failing/beeping tool every
            # minute. Failed/black tools are dead for the session;
            # once a working silent tool is cached it is the ONLY
            # tool ever run again (preferred sorts first and returns
            # on success). Restarting the app re-probes from scratch.
            if tool in _capture_tool_dead:
                errors.append("%s (probed once this session, skipped)"
                              % tool)
                continue
            try:
                r = run(cmd, timeout=20)
            except Exception as e:
                _capture_tool_dead.add(tool)
                if _capture_tool_preferred == tool:
                    _capture_tool_preferred = ""
                errors.append("%s: %s" % (tool, e))
                continue
            if r.returncode == 0 and os.path.getsize(tmp) > 0:
                data = open(tmp, "rb").read()
                if _frame_is_black(data):
                    # Black frame = wrong display/session, not a real
                    # screen. Fall through to the next tool and never
                    # probe this one again this session (no periodic
                    # re-probe = no once-per-minute sound). If EVERY
                    # tool is black we return the cached black frame
                    # below instead of re-probing or erroring.
                    _capture_tool_dead.add(tool)
                    if _capture_tool_preferred == tool:
                        _capture_tool_preferred = ""
                    black_from.append(tool)
                    last_black = (data, tool)
                    _capture_last_black = last_black
                    errors.append("%s: black frame (wrong DISPLAY/"
                                  "Wayland?)" % tool)
                    continue
                _capture_tool_preferred = tool  # cached: only tool used now
                if black_from:
                    pair = (",".join(black_from), tool)
                    if pair not in _capture_fallback_logged:
                        _capture_fallback_logged.add(pair)
                        slog("Screen capture fallback: %s gave a black "
                             "frame, using %s instead" % pair)
                        STATE.audit("screen.capture_fallback",
                                    {"from": pair[0], "to": tool,
                                     "reason": "black_frame"})
                if tool != _capture_tool_logged:
                    _capture_tool_logged = tool
                    slog("Screen capture tool: %s (silent chain only; "
                         "gnome-screenshot/flameshot never used)" % tool)
                    STATE.audit("screen.capture_tool", {"tool": tool})
                # Real frame dimensions from PNG header first (Wayland:
                # xdotool size is virtual/black-root sized, grim frame
                # is truth for click mapping).
                if data[:8] == b"\x89PNG\r\n\x1a\n":
                    w, h = struct.unpack(">II", data[16:24])
                else:
                    try:
                        w, h, _ = screen_size()
                    except Exception:
                        w, h = (0, 0)
                if w and h:
                    globals()["_capture_last_size"] = (w, h)
                conv = _linux_to_jpeg(data, max_width, quality)
                if conv:
                    jpeg, jw, jh = conv
                    if jw is None:
                        jw = min(w, max_width); jh = max(1, int(h * jw / w))
                    return jpeg, "jpeg", jw, jh
                return data, "png", w, h
            _capture_tool_dead.add(tool)
            if _capture_tool_preferred == tool:
                _capture_tool_preferred = ""
            errors.append("%s: %s" % (tool, (r.stderr or r.stdout or
                              "exit %d" % r.returncode).strip()[:120]))
    finally:
        try:
            os.remove(tmp)
        except Exception:
            pass
    if is_wayland():
        # Change 4: grim/spectacle missing, blocked by GNOME/KDE, or
        # black -> the portal session (popup approval once, restore
        # token after that). A portal failure is cached probe-once, so
        # this raises the same clear named error without re-popping the
        # dialog or looping on black frames; the sharing loop backs
        # off 30s and logs/flashes it once.
        _log_wayland_help_once()
        try:
            frame = _portal_capture(max_width, quality)
        except RuntimeError as portal_err:
            detail = ("; ".join(errors)
                      or ("black frame from " + ", ".join(black_from)
                          if black_from else "grim/spectacle not installed"))
            raise RuntimeError(
                "Screen sharing paused: grim/spectacle failed (%s) and "
                "Wayland portal capture unavailable: %s"
                % (detail, portal_err))
        if _capture_tool_preferred != "portal-screenshot":
            _capture_tool_preferred = "portal"  # cached working tool
        if _capture_tool_logged not in ("portal", "portal-screenshot"):
            _capture_tool_logged = "portal"
            slog("Screen capture tool: portal (xdg-desktop-portal + "
                 "PipeWire, silent; gnome-screenshot/flameshot never "
                 "used)")
            STATE.audit("screen.capture_tool", {"tool": "portal"})
        return frame
    if last_black and is_wayland():
        _log_wayland_help_once()
        raise RuntimeError("Screen sharing paused: Wayland capture "
                           "returned a black frame (%s). %s"
                           % (", ".join(black_from) or "grim/spectacle",
                              wayland_help()))
    if last_black:
        # Every silent tool returned black: genuinely black/locked/
        # virtual screen, or wrong session for all of them. Return
        # the black frame (old behaviour) and say so ONCE in
        # Activity instead of failing every capture.
        data, tool = last_black
        pair = (",".join(black_from), "none-black")
        if pair not in _capture_fallback_logged:
            _capture_fallback_logged.add(pair)
            slog("Screen capture: all tools returned a black frame "
                 "(%s) - screen locked/black or wrong DISPLAY/Wayland "
                 "session" % pair[0])
            STATE.audit("screen.capture_black",
                        {"tools": black_from})
        try:
            w, h, _ = screen_size()
        except Exception:
            w, h = (struct.unpack(">II", data[16:24])
                    if data[:8] == b"\x89PNG\r\n\x1a\n" else (0, 0))
        conv = _linux_to_jpeg(data, max_width, quality)
        if conv:
            jpeg, jw, jh = conv
            if jw is None:
                jw = min(w, max_width); jh = max(1, int(h * jw / w))
            return jpeg, "jpeg", jw, jh
        return data, "png", w, h
    if is_wayland():
        _log_wayland_help_once()
        raise RuntimeError("Screen sharing paused: no Wayland screenshot "
                           "tool works (%s). %s"
                           % ("; ".join(errors) or "grim/spectacle not installed",
                              wayland_help()))
    if errors:
        raise RuntimeError(
            "Screen sharing paused: no silent screenshot tool works "
            "(%s). Install one: sudo apt install ffmpeg imagemagick scrot xdotool xclip "
            "wmctrl - then turn Screen Sharing off/on. "
            "(gnome-screenshot/flameshot deliberately not used: sound.)"
            % "; ".join(errors))
    raise RuntimeError(
        "Screen sharing paused: no silent screenshot tool installed. "
        "Install: sudo apt install ffmpeg imagemagick scrot xdotool xclip wmctrl - then "
        "turn Screen Sharing off/on. (gnome-screenshot/flameshot "
        "deliberately not used: sound.)")


def _crop_upscale_pil(data, cx, cy, cw, ch, out_w, out_h, quality):
    """Decode + crop + upscale via Pillow. Returns JPEG bytes or None."""
    try:
        from PIL import Image
        import io
        img = Image.open(io.BytesIO(data))
        img = img.crop((cx, cy, cx + cw, cy + ch))  # crop, then convert
        if img.mode != "RGB":                       # only the crop
            img = img.convert("RGB")
        if (out_w, out_h) != img.size:
            img = img.resize((out_w, out_h), Image.LANCZOS)
        out = io.BytesIO()
        img.save(out, "JPEG", quality=max(20, min(92, int(quality))))
        return out.getvalue()
    except Exception:
        return None


def _crop_upscale_ffmpeg(data, cx, cy, cw, ch, out_w, out_h, quality):
    """Decode + crop + upscale via ffmpeg. Returns JPEG bytes or None."""
    if not shutil.which("ffmpeg"):
        return None
    try:
        r = subprocess.run(
            ["ffmpeg", "-y", "-i", "pipe:0", "-vf",
             "crop=%d:%d:%d:%d,scale=%d:%d" % (cw, ch, cx, cy, out_w, out_h),
             "-frames:v", "1",
             "-q:v", str(max(2, min(31, int(31 - quality * 0.29)))),
             "-f", "mjpeg", "pipe:1"],
            input=data, capture_output=True, timeout=20,
            env=silent_env())
        if r.returncode == 0 and r.stdout[:2] == b"\xff\xd8":
            return r.stdout
    except Exception:
        pass
    return None


def _win_gdip_crop_jpeg(data, cx, cy, cw, ch, out_w, out_h, quality):
    """Windows fallback: decode the captured JPEG with GDI+, clone the crop
    region, scale it up and re-encode as JPEG. Returns bytes or None; never
    raises (any GDI+ failure falls through to ffmpeg / a clear error)."""
    try:
        gdip = ctypes.windll.gdiplus
        ole = ctypes.windll.ole32
        k = ctypes.windll.kernel32
    except Exception:
        return None
    VP, I, UI = ctypes.c_void_p, ctypes.c_int, ctypes.c_uint
    class StartupInput(ctypes.Structure):
        _fields_ = [("version", UI), ("callback", VP),
                    ("suppress_bg", I), ("suppress_codecs", I)]
    class EncParam(ctypes.Structure):
        _fields_ = [("guid", _GUID), ("num_values", ctypes.c_ulong),
                    ("type", ctypes.c_ulong), ("value", VP)]
    class EncParams(ctypes.Structure):
        _fields_ = [("count", UI), ("params", EncParam * 1)]
    gdip.GdiplusStartup.argtypes = [VP, VP, VP]; gdip.GdiplusStartup.restype = I
    gdip.GdiplusShutdown.argtypes = [VP]; gdip.GdiplusShutdown.restype = None
    gdip.GdipCreateBitmapFromStream.argtypes = [VP, VP]
    gdip.GdipCreateBitmapFromStream.restype = I
    gdip.GdipCloneBitmapAreaI.argtypes = [I, I, I, I, I, VP, VP]
    gdip.GdipCloneBitmapAreaI.restype = I
    gdip.GdipCreateBitmapFromScan0.argtypes = [I, I, I, I, VP, VP]
    gdip.GdipCreateBitmapFromScan0.restype = I
    gdip.GdipGetImageGraphicsContext.argtypes = [VP, VP]
    gdip.GdipGetImageGraphicsContext.restype = I
    gdip.GdipSetInterpolationMode.argtypes = [VP, I]
    gdip.GdipSetInterpolationMode.restype = I
    gdip.GdipDrawImageRectI.argtypes = [VP, VP, I, I, I, I]
    gdip.GdipDrawImageRectI.restype = I
    gdip.GdipDeleteGraphics.argtypes = [VP]; gdip.GdipDeleteGraphics.restype = I
    gdip.GdipSaveImageToStream.argtypes = [VP, VP, VP, VP]
    gdip.GdipSaveImageToStream.restype = I
    gdip.GdipDisposeImage.argtypes = [VP]; gdip.GdipDisposeImage.restype = I
    ole.CreateStreamOnHGlobal.argtypes = [VP, I, VP]
    ole.CreateStreamOnHGlobal.restype = ctypes.c_long
    ole.GetHGlobalFromStream.argtypes = [VP, VP]
    ole.GetHGlobalFromStream.restype = ctypes.c_long
    k.GlobalAlloc.argtypes = [UI, ctypes.c_size_t]; k.GlobalAlloc.restype = VP
    k.GlobalLock.argtypes = [VP]; k.GlobalLock.restype = VP
    k.GlobalUnlock.argtypes = [VP]; k.GlobalUnlock.restype = I
    k.GlobalFree.argtypes = [VP]; k.GlobalFree.restype = VP
    k.GlobalSize.argtypes = [VP]; k.GlobalSize.restype = ctypes.c_size_t

    def release(stream):
        if stream:  # IStream::Release is vtable slot 2
            try:
                vtbl = ctypes.cast(stream, ctypes.POINTER(VP))[0]
                fn = ctypes.CFUNCTYPE(ctypes.c_ulong, VP)(
                    ctypes.cast(vtbl, ctypes.POINTER(VP))[2])
                fn(stream)
            except Exception:
                pass

    token = VP()
    si = StartupInput(1, None, 0, 0)
    if gdip.GdiplusStartup(ctypes.byref(token), ctypes.byref(si), None) != 0:
        return None
    in_stream = VP(); out_stream = VP()
    bitmap = VP(); crop = VP(); scaled = VP(); graphics = VP()
    try:
        hglobal = k.GlobalAlloc(0x0002, len(data))  # GMEM_MOVEABLE
        if not hglobal:
            return None
        ptr = k.GlobalLock(hglobal)
        if not ptr:
            k.GlobalFree(hglobal)
            return None
        ctypes.memmove(ptr, data, len(data))
        k.GlobalUnlock(hglobal)
        # deleteOnRelease=True: releasing the stream frees hglobal.
        if ole.CreateStreamOnHGlobal(hglobal, True,
                                     ctypes.byref(in_stream)) != 0:
            k.GlobalFree(hglobal)
            return None
        if gdip.GdipCreateBitmapFromStream(in_stream,
                                           ctypes.byref(bitmap)) != 0:
            return None
        # PixelFormat32bppARGB = 0x26200A, same as _win_jpeg_encode.
        if gdip.GdipCloneBitmapAreaI(cx, cy, cw, ch, 0x26200A, bitmap,
                                     ctypes.byref(crop)) != 0:
            return None
        image = crop
        if (out_w, out_h) != (cw, ch):
            if gdip.GdipCreateBitmapFromScan0(out_w, out_h, 0, 0x26200A,
                                              None,
                                              ctypes.byref(scaled)) != 0:
                return None
            if gdip.GdipGetImageGraphicsContext(
                    scaled, ctypes.byref(graphics)) != 0:
                return None
            gdip.GdipSetInterpolationMode(graphics, 7)  # HighQualityBicubic
            if gdip.GdipDrawImageRectI(graphics, crop, 0, 0,
                                       out_w, out_h) != 0:
                return None
            image = scaled
        if ole.CreateStreamOnHGlobal(None, True,
                                     ctypes.byref(out_stream)) != 0:
            return None
        clsid = _guid("557cf401-1a04-11d3-9a73-0000f81ef32e")  # JPEG encoder
        q = ctypes.c_ulong(max(20, min(92, int(quality))))
        ep = EncParams(1, (EncParam(
            _guid("1d5be4b5-fa4a-452d-9cdd-5db35105e7eb"),  # EncoderQuality
            1, 4, ctypes.cast(ctypes.byref(q), VP)),))
        if gdip.GdipSaveImageToStream(image, out_stream, ctypes.byref(clsid),
                                      ctypes.byref(ep)) != 0:
            return None
        out_hglobal = VP()
        if ole.GetHGlobalFromStream(out_stream,
                                    ctypes.byref(out_hglobal)) != 0:
            return None
        size = k.GlobalSize(out_hglobal)
        ptr = k.GlobalLock(out_hglobal)
        if not ptr or not size:
            return None
        try:
            return ctypes.string_at(ptr, size)
        finally:
            k.GlobalUnlock(out_hglobal)
    except Exception:
        return None
    finally:
        if graphics:
            gdip.GdipDeleteGraphics(graphics)
        for img in (scaled, crop, bitmap):
            if img:
                gdip.GdipDisposeImage(img)
        release(out_stream)
        release(in_stream)
        gdip.GdiplusShutdown(token)


def _arg_width(args, default=None):
    """Width arg: maxWidth (canonical) or width (alias clients send).
    The alias was silently ignored before change 4, so width:960 kept
    returning 1280px frames."""
    for k in ("maxWidth", "width"):
        if args.get(k) is not None:
            return int(args[k])
    return default


def _shot_dict(max_width, quality):
    t0 = time.time()
    data, fmt, w, h = capture_screen(max_width, quality=quality)
    return {"format": fmt, "width": w, "height": h,
            "captureMs": int((time.time() - t0) * 1000),
            "bytes": len(data),
            "foreground": foreground_window(),
            "base64": base64.b64encode(data).decode()}


# ------------------------------------------------------- OmniParser (v1.3)
# Read-only UI-element detection via microsoft/OmniParser, loaded ONLY
# from an external checkout JD installs himself. Nothing is bundled,
# auto-downloaded or auto-installed here: no torch, no weights, no
# public server. The old AGPL ultralytics detector path is not used;
# the v2 icon_detect_v3 weights (refs/pr/37) are required instead.
_omniparser_lock = threading.Lock()
_omniparser_parser = None      # cached Omniparser instance (or test mock)
_omniparser_key = None         # (dir, threshold) the cache was built for

OMNIPARSER_INSTALL_STEPS = [
    "git clone https://github.com/microsoft/OmniParser.git",
    "cd OmniParser && pip install -r requirements.txt",
    "Download weights microsoft/OmniParser-v2.0 into weights/: "
    "icon_detect_v3/model.pt (from refs/pr/37) and "
    "icon_caption_florence/ (caption weights)",
    "Set LINK2LINK_OMNIPARSER_DIR to the OmniParser checkout folder "
    "(or omniparser_dir in link2link_config.json), then restart "
    "Link To Link",
]


def _omniparser_dir():
    return (os.environ.get("LINK2LINK_OMNIPARSER_DIR", "").strip()
            or str(STATE.cfg.get("omniparser_dir") or "").strip())


def _omniparser_missing():
    """Exact missing pieces, [] when the external checkout looks usable.
    Checks files only - imports nothing heavy."""
    root = _omniparser_dir()
    if not root:
        return ["LINK2LINK_OMNIPARSER_DIR not set (no OmniParser "
                "checkout configured)"]
    if not os.path.isdir(root):
        return ["OmniParser checkout folder not found: %s" % root]
    missing = []
    if not os.path.isfile(os.path.join(root, "util", "omniparser.py")):
        missing.append("util/omniparser.py in %s" % root)
    if not os.path.isfile(os.path.join(
            root, "weights", "icon_detect_v3", "model.pt")):
        missing.append("weights/icon_detect_v3/model.pt "
                       "(microsoft/OmniParser-v2.0, refs/pr/37)")
    cap = os.path.join(root, "weights", "icon_caption_florence")
    if not (os.path.isdir(cap) and os.listdir(cap)):
        missing.append("weights/icon_caption_florence/ "
                       "(microsoft/OmniParser-v2.0 caption weights)")
    return missing


def _omniparser_unavailable(missing):
    return {"available": False, "elements": [], "count": 0,
            "missing": missing,
            "installSteps": OMNIPARSER_INSTALL_STEPS,
            "note": "OmniParser is external and optional; Link To Link "
                    "never downloads or installs it. No coordinates "
                    "are guessed."}


def _load_omniparser(threshold):
    """Lazy-load the external parser once. Raises RuntimeError naming
    the exact missing dependency; never installs anything."""
    global _omniparser_parser, _omniparser_key
    root = _omniparser_dir()
    key = (root, round(float(threshold), 4))
    with _omniparser_lock:
        if _omniparser_parser is not None and _omniparser_key == key:
            return _omniparser_parser
        if root and root not in sys.path:
            sys.path.insert(0, root)
        try:
            from util.omniparser import Omniparser
        except ImportError as e:
            raise RuntimeError(
                "OmniParser dependency missing: %s (install the "
                "checkout's requirements.txt in this Python, then "
                "restart Link To Link)" % (getattr(e, "name", None) or e))
        config = {
            "som_model_path": os.path.join(
                root, "weights", "icon_detect_v3", "model.pt"),
            "caption_model_name": "florence2",
            "caption_model_path": os.path.join(
                root, "weights", "icon_caption_florence"),
            "BOX_TRESHOLD": float(threshold),
        }
        try:
            parser = Omniparser(config)
        except Exception as e:
            raise RuntimeError("OmniParser failed to load: %s" % e)
        _omniparser_parser, _omniparser_key = parser, key
        return parser


def _normalize_elements(raw, img_w, img_h):
    """Upstream parsed_content_list -> [{id,type,content,bbox,center}]
    with bbox/center normalized 0..1 for screen.click. Pixel boxes
    (any value > 1) are divided by the captured frame size."""
    if isinstance(raw, dict):
        items = (raw.get("parsed_content_list") or raw.get("elements")
                 or raw.get("content") or [])
    elif isinstance(raw, (list, tuple)):
        items = []
        for part in raw:  # (som_image, label_coords, parsed_list)
            if isinstance(part, list) and part and \
                    isinstance(part[0], dict):
                items = part
                break
    else:
        items = []
    out = []
    for i, it in enumerate(items):
        if not isinstance(it, dict):
            continue
        bbox = it.get("bbox") or it.get("box") or it.get("coordinates")
        if not bbox or len(bbox) != 4:
            continue
        try:
            x1, y1, x2, y2 = (float(v) for v in bbox)
        except (TypeError, ValueError):
            continue
        if max(x1, y1, x2, y2) > 1.0:  # pixel coordinates
            if not img_w or not img_h:
                continue
            x1, x2 = x1 / img_w, x2 / img_w
            y1, y2 = y1 / img_h, y2 / img_h
        x1, x2 = sorted((clamp01(x1), clamp01(x2)))
        y1, y2 = sorted((clamp01(y1), clamp01(y2)))
        out.append({
            "id": int(it.get("id", i)),
            "type": str(it.get("type") or "icon"),
            "content": str(it.get("content") or it.get("label") or ""),
            "bbox": [round(x1, 4), round(y1, 4),
                     round(x2, 4), round(y2, 4)],
            "center": {"x": round((x1 + x2) / 2, 4),
                       "y": round((y1 + y2) / 2, 4)},
        })
    return out


# ------------------------------------------- built-in parse (v1.3 change 2)
# Lightweight, stdlib-only: NO torch/OmniParser download (JD Kali disk
# filled by that install). Two honest signals only:
#  1. OCR words via the system `tesseract` binary IF already installed
#     (never auto-installed; small apt package, JD approves).
#  2. Edge-region boxes from pure image analysis: gradient mask ->
#     dilation -> connected components -> merged clusters. These are
#     clickable REGIONS (text/icon/button clusters), NOT semantic
#     labels - content is "" and type is "region". No guessing.
# Decoding: Pillow/ffmpeg if already present, else a stdlib PNG
# decoder (8-bit gray/RGB/RGBA/palette, non-interlaced). JPEG with
# neither Pillow nor ffmpeg cannot be decoded stdlib-only.

def _decode_png_gray(data):
    """Stdlib PNG -> (w,h,bytearray gray) or None. 8-bit, non-interlaced,
    color types 0/2/3/4/6."""
    try:
        if data[:8] != b"\x89PNG\r\n\x1a\n":
            return None
        pos, idat, plte = 8, bytearray(), None
        w = h = depth = ctype = interlace = None
        while pos + 8 <= len(data):
            ln = struct.unpack(">I", data[pos:pos + 4])[0]
            tag = data[pos + 4:pos + 8]
            body = data[pos + 8:pos + 8 + ln]
            if tag == b"IHDR":
                w, h, depth, ctype, _c, _f, interlace = struct.unpack(
                    ">IIBBBBB", body[:13])
            elif tag == b"PLTE":
                plte = body
            elif tag == b"IDAT":
                idat += body
            elif tag == b"IEND":
                break
            pos += 12 + ln
        if not w or depth != 8 or interlace:
            return None
        ch = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(ctype)
        if not ch:
            return None
        raw = zlib.decompress(bytes(idat))
        stride = w * ch
        if len(raw) < h * (stride + 1):
            return None
        gray = bytearray(w * h)
        prev = bytearray(stride)
        for y in range(h):
            off = y * (stride + 1)
            filt, line = raw[off], bytearray(raw[off + 1:off + 1 + stride])
            if filt == 1:
                for i in range(ch, stride):
                    line[i] = (line[i] + line[i - ch]) & 255
            elif filt == 2:
                for i in range(stride):
                    line[i] = (line[i] + prev[i]) & 255
            elif filt == 3:
                for i in range(stride):
                    a = line[i - ch] if i >= ch else 0
                    line[i] = (line[i] + ((a + prev[i]) >> 1)) & 255
            elif filt == 4:
                for i in range(stride):
                    a = line[i - ch] if i >= ch else 0
                    b = prev[i]
                    c = prev[i - ch] if i >= ch else 0
                    pp = a + b - c
                    pa, pb, pc = abs(pp - a), abs(pp - b), abs(pp - c)
                    pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                    line[i] = (line[i] + pr) & 255
            elif filt != 0:
                return None
            prev = line
            base = y * w
            if ctype == 0:
                gray[base:base + w] = line
            elif ctype == 3:
                if not plte:
                    return None
                for x in range(w):
                    j = line[x] * 3
                    gray[base + x] = (plte[j] * 299 + plte[j + 1] * 587
                                      + plte[j + 2] * 114) // 1000
            else:
                for x in range(w):
                    j = x * ch
                    gray[base + x] = (line[j] * 299 + line[j + 1] * 587
                                      + line[j + 2] * 114) // 1000
        return w, h, gray
    except Exception:
        return None


def _decode_gray(data, fmt):
    """Frame bytes -> (w,h,gray,decoder_name) or (0,0,None,"")."""
    try:
        from PIL import Image
        import io
        img = Image.open(io.BytesIO(data))
        if img.mode != "L":
            img = img.convert("L")
        return img.width, img.height, bytearray(img.tobytes()), "pillow"
    except Exception:
        pass
    if fmt == "png" or data[:8] == b"\x89PNG\r\n\x1a\n":
        got = _decode_png_gray(data)
        if got:
            return got[0], got[1], got[2], "stdlib-png"
    ff = shutil.which("ffmpeg")
    if ff:
        try:
            # Probe size from PNG/JPEG headers we know, else let ffmpeg
            # scale to width 1280 keeping aspect; parse stderr size.
            r = subprocess.run(
                [ff, "-v", "error", "-i", "pipe:0",
                 "-vf", "scale='min(1280,iw)':-2", "-f", "rawvideo",
                 "-pix_fmt", "gray", "pipe:1"],
                input=data, capture_output=True, timeout=30)
            # rawvideo has no header: recover dims via ffprobe-free
            # second pass is wasteful; use known frame dims from caller
            # by returning bytes with w=h=0 marker handled there.
            if r.returncode == 0 and r.stdout:
                return 0, 0, bytearray(r.stdout), "ffmpeg-raw"
        except Exception:
            pass
    return 0, 0, None, ""


def _region_boxes(w, h, gray, max_boxes=80):
    """Edge clusters -> normalized region boxes. Pure stdlib.
    Downsamples to <=640 wide, gradient threshold, dilates, labels
    connected components, filters/merges. Returns [{bbox,center,...}]
    without id (caller assigns)."""
    if not w or not h or not gray or len(gray) < w * h:
        return []
    step = max(1, w // 640)
    sw, sh = w // step, h // step
    if sw < 16 or sh < 16:
        return []
    # Change 3 CPU: same math, same boxes, C-speed primitives instead
    # of per-pixel Python loops (parse was ~460ms on a busy 1080p
    # frame here; JD Kali CPU is slower). Downsample by row slicing,
    # dilate by big-int bytewise OR/shift (each byte is 0/1, shifts
    # are whole bytes so no cross-byte bleed), label components by
    # regex row-runs + union-find (4-connectivity: adjacent-row runs
    # sharing a column are one component - identical components,
    # bboxes and pixel counts to the old flood fill).
    small_rows = []
    for y in range(sh):
        src = (y * step) * w
        small_rows.append(bytes(gray[src:src + sw * step:step]))
    edge_rows = []
    for y in range(sh - 1):
        row, nxt = small_rows[y], small_rows[y + 1]
        edge_rows.append(bytes(
            1 if (abs(a - b) > 28 or abs(a - c) > 28) else 0
            for a, b, c in zip(row, row[1:], nxt)) + b"\x00")
    edge_rows.append(bytes(sw))
    # Dilate horizontally/vertically so letters of a word / parts of
    # an icon merge into one cluster (radius ~1.2% of width).
    rad = max(2, sw // 80)
    mask = (1 << (8 * sw)) - 1
    dil_ints = []
    for row in edge_rows:
        v = int.from_bytes(row, "big")
        acc = v
        for d in range(1, rad + 1):
            acc |= (v << (8 * d)) | (v >> (8 * d))
        dil_ints.append(acc & mask)
    vrad = max(1, rad // 2)
    dil2_rows = []
    for y in range(sh):
        acc = 0
        for yy in range(max(0, y - vrad), min(sh, y + vrad + 1)):
            acc |= dil_ints[yy]
        dil2_rows.append(acc.to_bytes(sw, "big"))
    # Connected components via row runs + union-find.
    import re as _re
    runs = []        # (y, x1, x2) inclusive, scan order
    parent = []
    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    prev = []        # run indexes of previous row
    for y, row in enumerate(dil2_rows):
        cur = []
        for mtch in _re.finditer(rb"\x01+", row):
            i = len(runs)
            runs.append((y, mtch.start(), mtch.end() - 1))
            parent.append(i)
            cur.append(i)
            for j in prev:
                _py, px1, px2 = runs[j]
                if px1 <= mtch.end() - 1 and mtch.start() <= px2:
                    ri, rj = find(i), find(j)
                    if ri != rj:
                        parent[max(ri, rj)] = min(ri, rj)
        prev = cur
    comps = {}
    for i, (y, x1, x2) in enumerate(runs):
        r = find(i)
        c = comps.get(r)
        if c is None:
            comps[r] = [x1, x2, y, y, x2 - x1 + 1]
        else:
            c[0] = min(c[0], x1); c[1] = max(c[1], x2)
            c[2] = min(c[2], y); c[3] = max(c[3], y)
            c[4] += x2 - x1 + 1
    boxes = []
    for r in sorted(comps):
        x1, x2, y1, y2, n = comps[r]
        bw, bh = x2 - x1 + 1, y2 - y1 + 1
        # Filter: too small = noise; near-full-screen = background/photo
        if bw < 4 or bh < 3 or n < 12:
            continue
        if bw > sw * 0.92 and bh > sh * 0.5:
            continue
        if bw > sw * 0.98 or bh > sh * 0.98:
            continue
        boxes.append([x1 / sw, y1 / sh, (x2 + 1) / sw, (y2 + 1) / sh])
    # Merge overlapping / very close boxes (reading-order stable).
    merged = True
    while merged and len(boxes) > 1:
        merged = False
        out = []
        for b in boxes:
            hit = None
            for o in out:
                if (b[0] <= o[2] + 0.004 and o[0] <= b[2] + 0.004
                        and b[1] <= o[3] + 0.004 and o[1] <= b[3] + 0.004):
                    hit = o
                    break
            if hit:
                hit[0], hit[1] = min(hit[0], b[0]), min(hit[1], b[1])
                hit[2], hit[3] = max(hit[2], b[2]), max(hit[3], b[3])
                merged = True
            else:
                out.append(list(b))
        boxes = out
    boxes = [b for b in boxes
             if not (b[2] - b[0] > 0.92 and b[3] - b[1] > 0.5)]
    boxes.sort(key=lambda b: (round(b[1], 2), b[0]))
    return [{"type": "region", "content": "",
             "bbox": [round(clamp01(v), 4) for v in b],
             "center": {"x": round((b[0] + b[2]) / 2, 4),
                        "y": round((b[1] + b[3]) / 2, 4)}}
            for b in boxes[:max_boxes]]


def _tesseract_words(data, img_w, img_h):
    """OCR words via system tesseract, or None if not installed/failed.
    Returns normalized text elements (no id)."""
    exe = shutil.which("tesseract")
    if not exe or not img_w or not img_h:
        return None
    try:
        r = subprocess.run([exe, "stdin", "stdout", "--psm", "11", "tsv"],
                           input=data, capture_output=True, timeout=60)
        if r.returncode != 0:
            return None
        lines = r.stdout.decode("utf-8", "replace").splitlines()
    except Exception:
        return None
    out = []
    for line in lines[1:]:
        f = line.split("\t")
        if len(f) < 12:
            continue
        text = f[11].strip()
        try:
            conf = float(f[10])
            left, top, wid, hei = (int(float(f[6])), int(float(f[7])),
                                   int(float(f[8])), int(float(f[9])))
        except ValueError:
            continue
        if not text or conf < 30 or wid <= 0 or hei <= 0:
            continue
        x1, y1 = clamp01(left / img_w), clamp01(top / img_h)
        x2, y2 = clamp01((left + wid) / img_w), clamp01((top + hei) / img_h)
        out.append({"type": "text", "content": text,
                    "confidence": round(conf / 100.0, 3),
                    "bbox": [round(x1, 4), round(y1, 4),
                             round(x2, 4), round(y2, 4)],
                    "center": {"x": round((x1 + x2) / 2, 4),
                               "y": round((y1 + y2) / 2, 4)}})
    return out


def _builtin_parse(args, threshold):
    max_w = _arg_width(args, 1920) or 1920
    quality = max(20, min(92, int(args.get("quality", 80))))
    t0 = time.time()
    data, fmt, w, h = capture_screen(max_width=max_w, quality=quality)
    words = _tesseract_words(data, w, h)
    dw, dh, gray, decoder = _decode_gray(data, fmt)
    if decoder == "ffmpeg-raw" and gray and w and h:
        # ffmpeg scaled to min(1280,w) wide, height even-rounded.
        dw = min(1280, w)
        dh = max(2, int(round(h * dw / w / 2.0)) * 2)
        if len(gray) < dw * dh:
            gray, decoder = None, ""
    regions = _region_boxes(dw, dh, gray) if gray else []
    if words is None and not regions:
        missing = []
        if not shutil.which("tesseract"):
            missing.append("tesseract OCR not installed "
                           "(optional, small: sudo apt install "
                           "tesseract-ocr)")
        if not gray:
            missing.append("no image decoder for %s frame (install "
                           "Pillow or ffmpeg, or capture PNG)" % fmt)
        else:
            missing.append("no UI regions detected in frame")
        return {"available": False, "engine": "builtin",
                "elements": [], "count": 0, "missing": missing,
                "installSteps": ["sudo apt install tesseract-ocr "
                                 "(optional OCR words; built-in "
                                 "regions need no install)"],
                "note": "Built-in parse is stdlib-only, nothing was "
                        "downloaded. No coordinates are guessed."}
    elements = (words or []) + regions
    for i, e in enumerate(elements):
        e2 = {"id": i}
        e2.update(e)
        elements[i] = e2
    return {"available": True, "engine": "builtin",
            "elements": elements, "count": len(elements),
            "width": w, "height": h, "boxThreshold": threshold,
            "ocr": words is not None, "decoder": decoder or None,
            "parseMs": int((time.time() - t0) * 1000),
            "foreground": foreground_window(),
            "note": "Built-in: text = tesseract OCR words (if ocr), "
                    "region = edge-cluster box with no label. Click "
                    "an element with screen.click {x,y} = its center. "
                    "For semantic icon labels use engine=omniparser "
                    "with an external checkout."}

def screen_parse(args=None):
    """screen.parse: capture internally, detect UI elements, return
    normalized coordinates. Read-only; permission/pause are enforced
    by dispatch() like every screen_sharing tool."""
    args = args or {}
    engine = str(args.get("engine", "auto") or "auto").lower()
    if engine not in ("auto", "builtin", "omniparser"):
        raise ValueError("engine must be auto|builtin|omniparser")
    threshold = args.get("boxThreshold", 0.05)
    try:
        threshold = max(0.01, min(0.99, float(threshold)))
    except (TypeError, ValueError):
        raise ValueError("boxThreshold must be a number 0.01..0.99")
    if engine == "builtin":
        return _builtin_parse(args, threshold)
    missing = _omniparser_missing()
    if missing and _omniparser_parser is None:
        if engine == "omniparser":
            return _omniparser_unavailable(missing)
        return _builtin_parse(args, threshold)  # auto: no download
    try:
        parser = _load_omniparser(threshold)
    except RuntimeError as e:
        if engine == "omniparser":
            return _omniparser_unavailable([str(e)])
        return _builtin_parse(args, threshold)
    max_w = _arg_width(args, 1920) or 1920
    quality = max(20, min(92, int(args.get("quality", 80))))
    t0 = time.time()
    data, fmt, w, h = capture_screen(max_width=max_w, quality=quality)
    with _omniparser_lock:
        raw = parser.parse(base64.b64encode(data).decode())
    elements = _normalize_elements(raw, w, h)
    return {"available": True, "engine": "omniparser",
            "elements": elements,
            "count": len(elements), "width": w, "height": h,
            "boxThreshold": threshold,
            "parseMs": int((time.time() - t0) * 1000),
            "foreground": foreground_window(),
            "note": "Click an element with screen.click {x,y} = its "
                    "center."}


def frame_region(x, y, w, h, max_width=None, quality=80):
    """Crop zoom: capture at native resolution, crop the normalized region
    {x,y,w,h} (0..1) and upscale it up to 2x (output capped at 1920 wide,
    or max_width when given) so small text is readable."""
    x, y, w, h = float(x), float(y), float(w), float(h)
    if w <= 0 or h <= 0:
        raise ValueError("region w and h must be > 0")
    x = clamp01(x); y = clamp01(y)
    w = min(w, 1.0 - x); h = min(h, 1.0 - y)
    if w <= 0 or h <= 0:
        raise ValueError("region is outside the screen")
    quality = max(20, min(92, int(quality)))
    # Capture as large as capture_screen allows so the crop keeps detail.
    data, fmt, sw, sh = capture_screen(max_width=3840, quality=max(quality, 80))
    if not sw or not sh:
        raise RuntimeError("could not read captured frame size")
    cx = min(sw - 1, int(x * sw)); cy = min(sh - 1, int(y * sh))
    cw = max(1, min(sw - cx, int(round(w * sw))))
    ch = max(1, min(sh - cy, int(round(h * sh))))
    out_w = min(cw * 2, 1920)
    if max_width is not None:
        out_w = min(out_w, max(16, int(max_width)))
    out_w = max(1, out_w)
    out_h = max(1, int(round(ch * out_w / cw)))
    jpeg = _crop_upscale_pil(data, cx, cy, cw, ch, out_w, out_h, quality)
    if jpeg is None and IS_WINDOWS:
        jpeg = _win_gdip_crop_jpeg(data, cx, cy, cw, ch, out_w, out_h, quality)
    if jpeg is None:
        jpeg = _crop_upscale_ffmpeg(data, cx, cy, cw, ch,
                                    out_w, out_h, quality)
    if jpeg is None:
        raise RuntimeError(
            "screen.frame_region needs an image decoder to crop the "
            "captured frame, and none worked: install Pillow "
            "(pip install Pillow) or ffmpeg, then retry")
    return {"format": "jpeg", "width": out_w, "height": out_h,
            "region": {"x": x, "y": y, "w": w, "h": h},
            "sourceWidth": sw, "sourceHeight": sh,
            "scale": round(out_w / cw, 2),
            "foreground": foreground_window(),
            "base64": base64.b64encode(jpeg).decode()}


# ------------------------------------------------------- live screen sharing
def _sharing_active():
    return bool(STATE.server and not STATE.paused
                and STATE.cfg["permissions"].get("screen_sharing"))


def _sharing_loop():
    frames = 0
    failures = 0
    last_error = ""
    window_start = time.time()
    while _sharing_active():
        t0 = time.time()
        try:
            data, fmt, w, h = capture_screen(max_width=STATE.frame_width,
                                             quality=STATE.frame_quality)
            # Honest ts: a cached portal frame keeps its REAL capture
            # time - never restamp it fresh (JD stale-frame bug).
            ts = _capture_frame_ts or time.time()
            with STATE.frame_cond:
                if not (STATE.latest_frame
                        and STATE.latest_frame[4] == ts
                        and STATE.latest_frame[0] == data):
                    STATE.latest_frame = (data, fmt, w, h, ts)
                    STATE.frame_cond.notify_all()
                    frames += 1
            failures = 0
            last_error = ""
            STATE.last_capture_error = ""
            if time.time() - window_start >= 2.0:
                STATE.stream_fps = round(frames / (time.time() - window_start))
                frames = 0
                window_start = time.time()
        except Exception as e:
            # Change 9: flat 30s backoff, log + UI notice ONCE per
            # distinct error - never a sound/error retry loop.
            failures += 1
            if str(e) != last_error:
                last_error = str(e)
                STATE.last_capture_error = str(e)
                slog("screen sharing capture error (retry in 30s, "
                     "will not repeat): %s" % e)
                STATE.audit("screen.capture_error", {"error": str(e)})
                ui = STATE.ui
                if ui is not None:
                    try:
                        ui.root.after(0, lambda m=str(e):
                                      ui._flash(m, error=True))
                    except Exception:
                        pass
            with STATE.frame_cond:
                STATE.frame_cond.wait(timeout=30.0)
            continue
        elapsed = time.time() - t0
        fps = max(1, min(max_stream_fps(), STATE.frame_fps_target))
        # Interruptible: frame_config notifies so a new fps/width applies
        # on the very next frame instead of after the old sleep.
        with STATE.frame_cond:
            STATE.frame_cond.wait(timeout=max(0.0, 1.0 / fps - elapsed))
    with STATE.frame_cond:
        STATE.latest_frame = None
        STATE.frame_cond.notify_all()
    STATE.stream_fps = 0
    if STATE._sharing_thread is threading.current_thread():
        STATE._sharing_thread = None


def ensure_sharing():
    """Start the capture loop if sharing should be live (idempotent)."""
    with STATE.lock:
        if not _sharing_active() or (STATE._sharing_thread
                                     and STATE._sharing_thread.is_alive()):
            return
        STATE._sharing_thread = threading.Thread(target=_sharing_loop,
                                                 daemon=True)
        STATE._sharing_thread.start()
        slog("Screen sharing LIVE (%dpx, q%d, target %d fps, in-memory only)"
             % (STATE.frame_width, STATE.frame_quality, STATE.frame_fps_target))


def clamp01(v):
    return max(0.0, min(1.0, float(v)))


def normalized_to_pixel(x, y, w, h):
    """Normalized (0..1) point -> physical pixel on a w x h screen.

    w/h must come from screen_size() (physical pixels once DPI awareness
    is set - see enable_dpi_awareness), the same size capture_screen()
    grabs, so a point seen in a screenshot clicks where it appears.
    1.0 maps to the last pixel (w-1), never one past the edge."""
    return (min(w - 1, int(clamp01(x) * w)),
            min(h - 1, int(clamp01(y) * h)))


YDOTOOL_KEYS = {"esc": 1, "escape": 1, "backspace": 14, "tab": 15,
                "enter": 28, "ctrl": 29, "control": 29, "shift": 42,
                "alt": 56, "space": 57, "capslock": 58, "numlock": 69,
                "scrolllock": 70, "home": 102, "up": 103, "pageup": 104,
                "left": 105, "right": 106, "end": 107, "down": 108,
                "pagedown": 109, "insert": 110, "delete": 111,
                "pause": 119, "win": 125, "printscreen": 99}
for _i in range(1, 13):
    YDOTOOL_KEYS["f%d" % _i] = 58 + _i  # F1=59 .. F12=70 approx row
YDOTOOL_KEYS.update({c: code for c, code in zip(
    "qwertyuiop", range(16, 26))})
YDOTOOL_KEYS.update({c: code for c, code in zip(
    "asdfghjkl", range(30, 39))})
YDOTOOL_KEYS.update({c: code for c, code in zip(
    "zxcvbnm", range(44, 51))})
YDOTOOL_KEYS.update({c: code for c, code in zip(
    "1234567890", list(range(2, 11)) + [11])})


def _ydotool(args, timeout=10):
    """Run ydotool, raising the honest Wayland error if it or its
    daemon (ydotoold, needs /dev/uinput access) is unavailable."""
    _ydotool_or_raise("control the screen")
    r = run(["ydotool"] + args, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError(
            "ydotool failed: %s. Is ydotoold running? "
            "sudo systemctl enable --now ydotool (or run ydotoold). "
            "For full control, an X11/Xorg login session also works."
            % ((r.stderr or r.stdout or "exit %d" % r.returncode).strip()))
    return r


def _wayland_input(action, portal_fn, ydotool_fn):
    """Change 4 input dispatch on Wayland: the approved portal session
    is preferred whenever it is active; otherwise ydotool (if present);
    if ydotool is missing/failing, start the portal session (system
    popup approval once, then cached) and use it. A broken portal
    session is cached as failed and ydotool gets its chance - never a
    popup/retry loop. Errors name both paths + the install command."""
    if _portal_input_active():
        try:
            portal_fn()
            return
        except _PortalNotifyError as e:
            _portal_mark_broken(e)  # session dead: ydotool gets a chance
        # ValueError (bad key) and other errors (e.g. clipboard paste
        # for complex text) propagate: not a session failure.
    if shutil.which("ydotool"):
        try:
            ydotool_fn()
            return
        except RuntimeError as ydotool_err:
            try:
                _portal_ensure()
                if not _portal_input_active():
                    raise RuntimeError(
                        "portal is ScreenCast-only (no input devices)")
                portal_fn()
                return
            except ValueError:
                raise
            except Exception as portal_err:
                raise RuntimeError(
                    "Cannot %s on Wayland: ydotool failed (%s) and "
                    "Wayland portal unavailable: %s"
                    % (action, ydotool_err, portal_err))
    # No ydotool: starting the portal only helps if it has input.
    _portal_ensure()  # raises the clear named portal error if unusable
    if not _portal_input_active():
        raise RuntimeError(
            "Cannot %s on Wayland: this portal backend offers "
            "ScreenCast-only capture (no keyboard/pointer devices), "
            "so input needs ydotool with ydotoold running. Install: "
            "%s - then: sudo systemctl enable --now ydotool (or run "
            "ydotoold), restart Link To Link. Capture still works "
            "via the portal." % (action, portal_install_command()))
    try:
        portal_fn()
    except _PortalNotifyError as e:
        _portal_mark_broken(e)
        raise RuntimeError(_portal["error"])


def _move_px(px, py):
    if IS_WINDOWS:
        _win_signatures()
        ctypes.windll.user32.SetCursorPos(px, py)
    elif is_wayland():
        def via_ydotool():
            try:
                _ydotool(["mousemove", "--absolute", "-x", str(px),
                          "-y", str(py)])
            except RuntimeError:
                # Older ydotool syntax: mousemove --absolute X Y
                _ydotool(["mousemove", "--absolute", str(px), str(py)])
        _wayland_input("move the pointer",
                       lambda: _portal_move_px(px, py), via_ydotool)
    else:
        run_checked(["xdotool", "mousemove", str(px), str(py)])


def _input_screen_size():
    """Screen size for input mapping. On Wayland with no wlr-randr/
    kscreen-doctor/captured frame yet, starting the portal session
    (approval popup once) is what provides the true stream size - a
    first click must not die on size before the portal can start."""
    try:
        return screen_size()
    except RuntimeError:
        if is_wayland():
            _portal_ensure()  # raises the named portal error if unusable
            return screen_size()
        raise


def mouse_move(x, y):
    if not IS_WINDOWS and not is_wayland():
        need("xdotool", "sudo apt install xdotool")
    w, h, _ = _input_screen_size()
    px, py = normalized_to_pixel(x, y, w, h)
    _move_px(px, py)
    return {"x": clamp01(x), "y": clamp01(y), "pixelX": px, "pixelY": py}


def mouse_click(x, y, button="left", double=False):
    if button not in ("left", "right", "middle"):
        raise ValueError("button must be left, right or middle")
    # Move first and let hover settle, then hold the button ~100ms.
    # A 30ms down/up was too fast for some web UIs (YouTube thumbnail
    # only showed its hover preview and never navigated - JD, live
    # Windows test 2026-12-24). The tap ripple is shown by callers
    # AFTER this returns, never before: a ripple window spawned at
    # the click point before mouse-down eats the click itself.
    # Stepped move like a real mouse (teleporting with SetCursorPos
    # skips WM_MOUSEMOVE/hover on some apps - buttons, links, message
    # boxes, Install, profiles must all click properly, JD 2026-12-24).
    tx = ty = None
    if IS_WINDOWS:
        w, h, _ = screen_size()
        tx, ty = normalized_to_pixel(x, y, w, h)
        _win_signatures()
        u = ctypes.windll.user32
        class _PT(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]
        pt = _PT()
        if u.GetCursorPos(ctypes.byref(pt)):
            for i in range(1, 6):
                _move_px(pt.x + (tx - pt.x) * i // 5,
                         pt.y + (ty - pt.y) * i // 5)
                time.sleep(0.012)
    pos = mouse_move(x, y)
    time.sleep(0.08)
    for _ in range(2 if double else 1):
        _button_event(button, True)
        try:
            time.sleep(0.10)
        finally:
            _button_event(button, False)  # never leave button held
        time.sleep(0.05)
    return pos


def scroll_notches(dy):
    """Normalize screen.scroll dy to wheel notches, positive = up.

    Two protocol dialects, by magnitude:
    - Small dy (|dy| < 120): our original behaviour — dy is a notch count,
      positive scrolls up, negative down (dy=-3 -> 3 notches down).
    - Original Universal Bridge units (|dy| >= 120): dy is in wheel units
      of 120 per notch and positive means DOWN (dy=360 -> 3 notches down,
      dy=-240 -> 2 notches up), so it is divided by 120 and sign-flipped.
    Result is capped at 100 notches either way."""
    dy = int(round(float(dy)))
    if abs(dy) >= 120:
        notches = -int(round(dy / 120.0))
    else:
        notches = dy
    return max(-100, min(100, notches))


def mouse_scroll(x, y, dy):
    dy = int(round(float(dy)))
    notches = scroll_notches(dy)  # positive = up, see scroll_notches()
    mouse_move(x, y)
    if notches == 0:
        return {"scrolled": 0, "notchesDown": 0, "dy": dy}
    if IS_WINDOWS:
        _win_signatures()
        ctypes.windll.user32.mouse_event(0x0800, 0, 0, notches * 120, 0)
    elif is_wayland():
        # Portal NotifyPointerAxis (dy positive = down, our notches
        # positive = up) preferred; ydotool wheel fallback (its -y is
        # positive = down there, so the sign flips the same way).
        _wayland_input(
            "scroll",
            lambda: _portal_scroll(notches),
            lambda: _ydotool(["mousemove", "--wheel", "-y",
                              str(-notches)]))
    else:
        btn = "4" if notches > 0 else "5"  # X button 4 = up, 5 = down
        run_checked(["xdotool", "click", "--repeat", str(abs(notches)), btn])
    return {"scrolled": notches, "notchesDown": -notches, "dy": dy}


def _button_event(button, down):
    """One mouse button press (down=True) or release, Windows + Linux."""
    if button not in ("left", "right", "middle"):
        raise ValueError("button must be left, right or middle")
    if IS_WINDOWS:
        _win_signatures()
        flags = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010),
                 "middle": (0x0020, 0x0040)}[button]
        ctypes.windll.user32.mouse_event(flags[0] if down else flags[1],
                                         0, 0, 0, 0)
    elif is_wayland():
        # Portal NotifyPointerButton (evdev codes) preferred; ydotool
        # click codes fallback: down 0x40/41/42, up 0x80/81/82.
        base = {"left": 0, "right": 1, "middle": 2}[button]
        _wayland_input(
            "click",
            lambda: _portal_button(button, down),
            lambda: _ydotool(["click",
                              hex((0x40 if down else 0x80) + base)]))
    else:
        need("xdotool", "sudo apt install xdotool")
        btn = {"left": "1", "middle": "2", "right": "3"}[button]
        run_checked(["xdotool", "mousedown" if down else "mouseup", btn])


def _duration_ms(value, default):
    return max(50, min(10000, int(default if value is None else value)))


def mouse_long_press(x, y, duration_ms=600, button="left"):
    duration_ms = _duration_ms(duration_ms, 600)
    pos = mouse_move(x, y)
    time.sleep(0.08)
    _button_event(button, True)
    try:
        time.sleep(duration_ms / 1000.0)
    finally:
        _button_event(button, False)  # never leave the button held down
    return dict(pos, durationMs=duration_ms, button=button)


def mouse_swipe(x1, y1, x2, y2, duration_ms=300):
    """Mouse drag from (x1,y1) to (x2,y2) over duration_ms (0..1 coords)."""
    duration_ms = _duration_ms(duration_ms, 300)
    if not IS_WINDOWS and not is_wayland():
        need("xdotool", "sudo apt install xdotool")
    w, h, _ = _input_screen_size()
    px1, py1 = normalized_to_pixel(x1, y1, w, h)
    px2, py2 = normalized_to_pixel(x2, y2, w, h)
    _move_px(px1, py1)
    time.sleep(0.06)
    _button_event("left", True)
    try:
        steps = max(5, min(40, duration_ms // 16))
        for i in range(1, steps + 1):
            _move_px(int(px1 + (px2 - px1) * i / steps),
                     int(py1 + (py2 - py1) * i / steps))
            time.sleep(duration_ms / 1000.0 / steps)
    finally:
        _button_event("left", False)  # never leave the button held down
    return {"from": {"x": clamp01(x1), "y": clamp01(y1),
                     "pixelX": px1, "pixelY": py1},
            "to": {"x": clamp01(x2), "y": clamp01(y2),
                   "pixelX": px2, "pixelY": py2},
            "durationMs": duration_ms}


WIN_KEYS = {"enter": 0x0D, "esc": 0x1B, "escape": 0x1B, "tab": 0x09,
            "space": 0x20, "backspace": 0x08, "delete": 0x2E, "home": 0x24,
            "end": 0x23, "pageup": 0x21, "pagedown": 0x22, "up": 0x26,
            "down": 0x28, "left": 0x25, "right": 0x27, "ctrl": 0x11,
            "control": 0x11, "alt": 0x12, "shift": 0x10, "win": 0x5B,
            "capslock": 0x14, "insert": 0x2D, "numlock": 0x90,
            "scrolllock": 0x91, "printscreen": 0x2C, "pause": 0x13}
for _i in range(1, 13):
    WIN_KEYS["f%d" % _i] = 0x6F + _i

# Key-name aliases clients actually send (original bridge + common variants)
# mapped to the canonical names above / in the xdotool table in press_key().
KEY_ALIASES = {
    "return": "enter", "del": "delete", "ins": "insert",
    "caps": "capslock", "caps_lock": "capslock", "capslock_key": "capslock",
    "pgup": "pageup", "pgdn": "pagedown", "page_up": "pageup",
    "page_down": "pagedown", "prior": "pageup", "next": "pagedown",
    "bksp": "backspace", "back_space": "backspace",
    "spacebar": "space", "esc_key": "esc",
    "meta": "win", "super": "win", "cmd": "win", "command": "win",
    "windows": "win", "option": "alt", "ctl": "ctrl",
    "arrowup": "up", "arrowdown": "down", "arrowleft": "left",
    "arrowright": "right", "arrow_up": "up", "arrow_down": "down",
    "arrow_left": "left", "arrow_right": "right",
    "num_lock": "numlock", "scroll_lock": "scrolllock",
    "print_screen": "printscreen", "prtsc": "printscreen",
}


def press_key(combo):
    parts = []
    for p in str(combo).split("+"):
        p = p.strip().lower()
        if not p:
            continue
        if len(p) > 1:  # "caps-lock" / "page up" -> caps_lock / page_up
            p = p.replace("-", "_").replace(" ", "_")
        parts.append(KEY_ALIASES.get(p, p))
    if not parts:
        raise ValueError("empty key")
    if IS_WINDOWS:
        _win_signatures()
        u = ctypes.windll.user32
        codes = []
        for p in parts:
            if p in WIN_KEYS:
                codes.append(WIN_KEYS[p])
            elif len(p) == 1:
                codes.append(u.VkKeyScanW(p) & 0xFF)
            else:
                raise ValueError("unknown key: %s" % p)
        for c in codes:
            u.keybd_event(c, 0, 0, 0)
        time.sleep(0.05)
        for c in reversed(codes):
            u.keybd_event(c, 0, 2, 0)
    elif is_wayland():
        # Validate before any popup: a key neither path knows is a
        # plain ValueError, exactly as before.
        for part in parts:
            if part not in YDOTOOL_KEYS \
                    and _portal_named_keysym(part) is None:
                raise ValueError("unknown key: %s" % part)

        def via_ydotool():
            codes = []
            for part in parts:
                if part not in YDOTOOL_KEYS:
                    # Portal knows it (e.g. punctuation): signal the
                    # dispatcher to fall through to the portal path.
                    raise RuntimeError(
                        "unknown key for ydotool: %s" % part)
                codes.append(YDOTOOL_KEYS[part])
            seq = ["%d:1" % c for c in codes] + \
                  ["%d:0" % c for c in reversed(codes)]
            _ydotool(["key"] + seq)
        _wayland_input("press keys",
                       lambda: _portal_key_combo(parts), via_ydotool)
    else:
        need("xdotool", "sudo apt install xdotool")
        # xdotool uses X keysym names (case-sensitive): Prior, BackSpace, ...
        xkeys = {"ctrl": "ctrl", "control": "ctrl", "alt": "alt",
                 "shift": "shift", "win": "super", "esc": "Escape",
                 "escape": "Escape", "enter": "Return", "tab": "Tab",
                 "space": "space", "backspace": "BackSpace",
                 "delete": "Delete", "home": "Home", "end": "End",
                 "pageup": "Prior", "pagedown": "Next", "up": "Up",
                 "down": "Down", "left": "Left", "right": "Right",
                 "capslock": "Caps_Lock", "insert": "Insert",
                 "numlock": "Num_Lock", "scrolllock": "Scroll_Lock",
                 "printscreen": "Print", "pause": "Pause"}
        name = "+".join(xkeys.get(p, p.upper() if re.fullmatch(r"f\d{1,2}", p)
                                  else p) for p in parts)
        run_checked(["xdotool", "key", name])
    return {"pressed": combo}


def type_text(text):
    if IS_WINDOWS:
        _win_signatures()
        u = ctypes.windll.user32
        for ch in str(text):
            vk = u.VkKeyScanW(ch)
            if vk == -1:
                continue
            code, shift = vk & 0xFF, (vk >> 8) & 1
            if shift:
                u.keybd_event(0x10, 0, 0, 0)
            u.keybd_event(code, 0, 0, 0); u.keybd_event(code, 0, 2, 0)
            if shift:
                u.keybd_event(0x10, 0, 2, 0)
            time.sleep(0.012)
    elif is_wayland():
        def via_portal():
            # Basic ASCII types keysym-by-keysym through the portal;
            # complex/Unicode text goes via clipboard paste (Ctrl+V
            # through the same portal session), restoring the old
            # clipboard - paste_text() handles that.
            if all(_portal_keysym_for_char(ch) is not None
                   for ch in str(text)):
                _portal_type_basic(str(text))
            else:
                try:
                    paste_text(str(text))
                except Exception as e:
                    raise RuntimeError(
                        "Wayland portal typing of complex text needs "
                        "clipboard paste, which failed (%s). Install: "
                        "sudo apt install wl-clipboard" % e)
        _wayland_input(
            "type text", via_portal,
            lambda: _ydotool(["type", "--key-delay", "12", str(text)],
                             timeout=60 + len(str(text)) // 20))
    else:
        need("xdotool", "sudo apt install xdotool")
        run_checked(["xdotool", "type", "--delay", "12", str(text)],
                    timeout=60 + len(str(text)) // 20)
    return {"typedChars": len(str(text))}


def clipboard_get():
    if IS_WINDOWS:
        _win_signatures()
        u, k = ctypes.windll.user32, ctypes.windll.kernel32
        if not u.OpenClipboard(None):
            raise RuntimeError("clipboard busy")
        try:
            h = u.GetClipboardData(13)  # CF_UNICODETEXT
            if not h:
                return ""
            ptr = k.GlobalLock(h)
            text = ctypes.wstring_at(ptr)
            k.GlobalUnlock(h)
            return text
        finally:
            u.CloseClipboard()
    cmds = ([["wl-paste", "--no-newline"]] if is_wayland() else []) + \
        [["xclip", "-selection", "clipboard", "-o"],
         ["xsel", "--clipboard", "--output"]]
    for cmd in cmds:
        if shutil.which(cmd[0]):
            r = run(cmd)
            if r.returncode == 0:
                return r.stdout
            if "not available" in (r.stderr or ""):
                return ""  # empty clipboard, not an error
            raise RuntimeError("%s failed: %s" % (cmd[0],
                               (r.stderr or "").strip()))
    raise RuntimeError("No clipboard tool. Install: sudo apt install " + ("wl-clipboard" if is_wayland() else "xclip"))


def clipboard_set(text):
    if IS_WINDOWS:
        _win_signatures()
        u, k = ctypes.windll.user32, ctypes.windll.kernel32
        if not u.OpenClipboard(None):
            raise RuntimeError("clipboard busy")
        try:
            u.EmptyClipboard()
            data = (str(text) + "\0").encode("utf-16-le")
            h = k.GlobalAlloc(0x0002, len(data))
            ptr = k.GlobalLock(h)
            ctypes.memmove(ptr, data, len(data))
            k.GlobalUnlock(h)
            u.SetClipboardData(13, h)
        finally:
            u.CloseClipboard()
        return {"setChars": len(str(text))}
    cmds = ([["wl-copy"]] if is_wayland() else []) + \
        [["xclip", "-selection", "clipboard"],
         ["xsel", "--clipboard", "--input"]]
    for cmd in cmds:
        if shutil.which(cmd[0]):
            r = subprocess.run(cmd, input=str(text), text=True,
                               capture_output=True, timeout=10,
                               env=silent_env())
            if r.returncode != 0:
                raise RuntimeError("%s failed: %s" % (cmd[0],
                                   (r.stderr or "").strip()))
            return {"setChars": len(str(text))}
    raise RuntimeError("No clipboard tool. Install: sudo apt install "
                       + ("wl-clipboard" if is_wayland() else "xclip"))


def paste_text(text):
    """Paste via clipboard + Ctrl+V, restoring the previous clipboard.
    Backs screen.paste_text, screen.type_fast and the paste batch step."""
    old, have_old = "", False
    try:
        old = clipboard_get(); have_old = True
    except Exception:
        pass
    clipboard_set(text)
    press_key("ctrl+v")
    time.sleep(0.2)
    if have_old:
        try:
            clipboard_set(old)
        except Exception:
            pass
    return {"pastedChars": len(str(text))}


def foreground_window():
    try:
        if IS_WINDOWS:
            _win_signatures()
            u = ctypes.windll.user32
            hwnd = u.GetForegroundWindow()
            buf = ctypes.create_unicode_buffer(512)
            u.GetWindowTextW(hwnd, ctypes.cast(buf, ctypes.c_void_p), 512)
            pid = ctypes.c_ulong(0)
            u.GetWindowThreadProcessId(hwnd, ctypes.cast(ctypes.byref(pid), ctypes.c_void_p))
            return {"title": buf.value, "pid": pid.value}
        if shutil.which("xdotool"):
            wid = run(["xdotool", "getactivewindow"]).stdout.strip()
            title = run(["xdotool", "getwindowname", wid]).stdout.strip()
            pid = run(["xdotool", "getwindowpid", wid]).stdout.strip()
            return {"title": title, "pid": int(pid) if pid.isdigit() else None}
    except Exception:
        pass
    return {"title": "", "pid": None}


def list_windows():
    wins = []
    if IS_WINDOWS:
        _win_signatures()
        u = ctypes.windll.user32
        @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        def cb(hwnd, _):
            if u.IsWindowVisible(hwnd):
                buf = ctypes.create_unicode_buffer(512)
                u.GetWindowTextW(hwnd, ctypes.cast(buf, ctypes.c_void_p), 512)
                if buf.value:
                    pid = ctypes.c_ulong(0)
                    u.GetWindowThreadProcessId(hwnd, ctypes.cast(ctypes.byref(pid), ctypes.c_void_p))
                    wins.append({"title": buf.value, "pid": pid.value})
            return True
        u.EnumWindows(ctypes.cast(cb, ctypes.c_void_p), None)
        return wins
    if shutil.which("wmctrl"):
        for line in run_checked(["wmctrl", "-l"]).stdout.splitlines():
            parts = line.split(None, 3)
            if len(parts) == 4:
                wins.append({"title": parts[3], "id": parts[0]})
        return wins
    if shutil.which("xdotool"):
        for wid in run_checked(["xdotool", "search", "--onlyvisible",
                                "--name", ""]).stdout.split():
            title = run(["xdotool", "getwindowname", wid]).stdout.strip()
            if title:
                wins.append({"title": title, "id": wid})
        return wins
    raise RuntimeError("No window tool. Install: sudo apt install wmctrl xdotool")


def focus_window(title):
    if IS_WINDOWS:
        for w in list_windows():
            if str(title).lower() in w["title"].lower():
                _win_signatures()
                u = ctypes.windll.user32
                hwnd = u.FindWindowW(None, w["title"])
                u.SetForegroundWindow(hwnd)
                return {"focused": w["title"]}
        raise ValueError("window not found: %s" % title)
    if shutil.which("wmctrl"):
        r = run(["wmctrl", "-a", str(title)])
        if r.returncode == 0:
            return {"focused": title}
    if shutil.which("xdotool"):
        r = run(["xdotool", "search", "--name", str(title), "windowactivate"])
        if r.returncode == 0:
            return {"focused": title}
    raise ValueError("window not found or no wmctrl/xdotool: %s" % title)


def ram_info():
    if IS_WINDOWS:
        _win_signatures()
        class MS(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        ms = MS(); ms.dwLength = ctypes.sizeof(MS)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.cast(ctypes.byref(ms), ctypes.c_void_p))
        return ms.ullTotalPhys / 1e9, ms.ullAvailPhys / 1e9
    info = {}
    try:
        for line in open("/proc/meminfo"):
            k, v = line.split(":", 1)
            info[k] = int(v.split()[0]) * 1024
        return info["MemTotal"] / 1e9, info.get("MemAvailable", 0) / 1e9
    except Exception:
        return 0, 0


def approved_path(name):
    folder = os.path.realpath(STATE.cfg["approved_folder"])
    os.makedirs(folder, exist_ok=True)
    name = str(name)
    if not name or name in (".", "..") or "\x00" in name:
        raise ValueError("file name required")
    if "/" in name or "\\" in name:
        # No sub-paths, no ../ traversal, no absolute paths: plain names only.
        raise PermissionError("approved folder only: plain file name required")
    target = os.path.realpath(os.path.join(folder, name))
    if not target.startswith(folder + os.sep):
        raise PermissionError("approved folder only")
    return target


def scan_apps():
    apps = []
    if IS_WINDOWS:
        roots = [os.path.join(os.environ.get("ProgramData", ""), r"Microsoft\Windows\Start Menu\Programs"),
                 os.path.join(os.path.expanduser("~"), r"AppData\Roaming\Microsoft\Windows\Start Menu\Programs")]
        for root in roots:
            for dp, _, files in os.walk(root):
                for f in files:
                    if f.lower().endswith(".lnk"):
                        apps.append({"name": f[:-4], "path": os.path.join(dp, f)})
        return apps
    for root in ("/usr/share/applications", os.path.expanduser("~/.local/share/applications")):
        if os.path.isdir(root):
            for f in sorted(os.listdir(root)):
                if f.endswith(".desktop"):
                    name, argv, hidden = f[:-8], None, False
                    try:
                        for line in open(os.path.join(root, f), errors="replace"):
                            if line.startswith("[") and line.strip() != "[Desktop Entry]":
                                break  # ignore [Desktop Action ...] sections
                            if line.startswith("Name=") and name == f[:-8]:
                                name = line[5:].strip()
                            elif line.startswith("Exec="):
                                try:
                                    argv = [t for t in shlex.split(line[5:].strip())
                                            if not (t.startswith("%") and len(t) == 2)]
                                except ValueError:
                                    argv = None
                            elif line.strip() in ("NoDisplay=true", "Hidden=true"):
                                hidden = True
                    except Exception:
                        pass
                    if argv and not hidden:
                        apps.append({"name": name, "path": argv[0],
                                     "argv": argv})
    return apps

def battery_info():
    """(percent or None, charging or None); best-effort, never raises."""
    try:
        if IS_WINDOWS:
            class SPS(ctypes.Structure):
                _fields_ = [("ac", ctypes.c_uint8), ("flag", ctypes.c_uint8),
                            ("pct", ctypes.c_uint8), ("r1", ctypes.c_uint8),
                            ("life", ctypes.c_ulong), ("full", ctypes.c_ulong)]
            sps = SPS()
            if ctypes.windll.kernel32.GetSystemPowerStatus(
                    ctypes.cast(ctypes.byref(sps), ctypes.c_void_p)):
                pct = None if sps.pct == 255 else int(sps.pct)
                return pct, bool(sps.ac)
            return None, None
        base = "/sys/class/power_supply"
        for entry in sorted(os.listdir(base)):
            if entry.startswith("BAT"):
                pct = int(open(os.path.join(base, entry, "capacity")).read())
                status = open(os.path.join(base, entry, "status")).read().strip()
                return pct, status in ("Charging", "Full")
    except Exception:
        pass
    return None, None


def try_acquire_stream_slot():
    """At most MAX_STREAM_CLIENTS concurrent /stream clients (CPU/bandwidth
    cap). One shared capture loop feeds them all. Returns True if taken."""
    with STATE.lock:
        if STATE.stream_clients >= MAX_STREAM_CLIENTS:
            return False
        STATE.stream_clients += 1
        return True


def release_stream_slot():
    with STATE.lock:
        STATE.stream_clients = max(0, STATE.stream_clients - 1)


def notify_tap(x, y):
    """Visible-control tap ripple: ask the UI (if any) to flash a ring at
    the normalized point the AI just touched. Headless: no-op. Never let
    a UI hiccup break the tool call."""
    ui = STATE.ui
    if ui is not None:
        try:
            ui.show_tap_ripple(float(x), float(y))
        except Exception:
            pass


# ------------------------------------------------------------- apps.open
# Command-injection guard: the requested name is NEVER passed to a shell.
# It must match an installed app found by scan_apps() (the allowlist);
# the launch target comes from that scan, is launched without a shell
# (os.startfile on a Start-Menu .lnk / Popen argv list), and shell
# interpreters / shell metacharacters in the target are refused.
_SHELL_METACHARS = set(";|&$`<>\n\r\0")
_SHELL_PROGRAMS = {"sh", "bash", "zsh", "fish", "dash", "ksh", "csh",
                   "tcsh", "cmd", "cmd.exe", "powershell", "powershell.exe",
                   "pwsh", "pwsh.exe", "wscript", "wscript.exe",
                   "cscript", "cscript.exe", "mshta", "mshta.exe",
                   "rundll32", "rundll32.exe"}


def validate_app_request(name):
    wanted = str(name or "").strip()
    if not wanted:
        raise ValueError("apps.open needs {name} from apps.list")
    if len(wanted) > 100:
        raise ValueError("app name too long")
    if (any(ch in _SHELL_METACHARS for ch in wanted)
            or "/" in wanted or "\\" in wanted
            or wanted.startswith("-") or ".." in wanted):
        raise ValueError("app name contains characters that are not "
                         "allowed; use the exact name from apps.list")
    return wanted


def validate_launch_target(match):
    """Refuse a scanned launch target that is, or wraps, a shell."""
    argv = match.get("argv")
    if argv:
        prog = os.path.basename(str(argv[0])).lower()
        if prog in _SHELL_PROGRAMS:
            raise PermissionError("refusing to launch a shell: %s" % prog)
        for tok in argv:
            tok = str(tok)
            if tok in ("-c", "/c", "-Command", "-EncodedCommand"):
                raise PermissionError("refusing shell command flag: %s"
                                      % tok)
            if any(ch in _SHELL_METACHARS for ch in tok):
                raise PermissionError(
                    "refusing launch argument with shell characters")
    else:
        path = str(match.get("path", ""))
        if IS_WINDOWS and not path.lower().endswith(".lnk"):
            raise PermissionError("refusing non-shortcut launch target")
        if os.path.basename(path).lower() in _SHELL_PROGRAMS:
            raise PermissionError("refusing to launch a shell")
    return match


def find_app(name):
    """Exact (case-insensitive) allowlist match wins; a substring match
    is accepted only when it is unique, so a vague name can never launch
    an unintended app."""
    wanted = validate_app_request(name).lower()
    apps = scan_apps()
    for a in apps:
        if a["name"].lower() == wanted:
            return validate_launch_target(a)
    hits = [a for a in apps if wanted in a["name"].lower()]
    if len(hits) == 1:
        return validate_launch_target(hits[0])
    if len(hits) > 1:
        raise ValueError("app name matches %d apps (%s); use the exact "
                         "name from apps.list"
                         % (len(hits),
                            ", ".join(a["name"] for a in hits[:5])))
    raise ValueError("app not found; call apps.list first")


def dispatch(name, args):
    perm = dict((t[0], t[1]) for t in TOOLS).get(name)
    if perm is None:
        raise ValueError("unknown tool: %s" % name)
    if not STATE.cfg["permissions"].get(perm, False):
        raise PermissionError("permission OFF: %s (turn it on in Link To Link)" % perm)
    if STATE.paused and pause_blocks(name, perm):
        raise PermissionError("Link To Link is PAUSED by JD")

    if name == "device.info":
        total, free = ram_info()
        try:
            w, h, mons = screen_size()
        except Exception:
            w, h, mons = 0, 0, 0
        return {"hostname": socket.gethostname(), "os": platform.system(),
                "osVersion": platform.release(), "cpuCount": os.cpu_count(),
                "ramTotalGB": round(total, 1), "ramFreeGB": round(free, 1),
                "screenWidth": w, "screenHeight": h, "monitors": mons,
                "dpiAwareness": DPI_AWARENESS,
                "agent": APP_NAME, "agentVersion": VERSION, "build": BUILD_LABEL,
                "sessionType": session_type(),
                "uptimeSec": int(time.time() - STATE.started_at)}
    if name == "device.stats":
        total, free = ram_info()
        disk = shutil.disk_usage(os.path.expanduser("~"))
        load = os.getloadavg()[0] if hasattr(os, "getloadavg") else None
        batt_pct, batt_charging = battery_info()
        return {"ramUsedPercent": round(100 * (1 - free / total), 1) if total else None,
                "diskFreeGB": round(disk.free / 1e9, 1), "diskTotalGB": round(disk.total / 1e9, 1),
                "load1m": load, "batteryPercent": batt_pct,
                "batteryCharging": batt_charging,
                "foreground": foreground_window()}
    if name == "device.processes":
        limit = max(1, min(50, int(args.get("limit", 15))))
        procs = []
        if IS_WINDOWS:
            out = run(["tasklist", "/FO", "CSV", "/NH"], timeout=20).stdout
            for line in out.splitlines():
                p = [x.strip('"') for x in line.split('","')]
                if len(p) >= 5:
                    procs.append({"name": p[0], "pid": p[1], "mem": p[4]})
        else:
            out = run(["ps", "-eo", "pid,comm,%mem,%cpu", "--sort=-%mem"], timeout=20).stdout
            for line in out.splitlines()[1:limit + 1]:
                p = line.split(None, 3)
                if len(p) == 4:
                    procs.append({"pid": int(p[0]), "name": p[1],
                                  "memPercent": float(p[2]), "cpuPercent": float(p[3])})
            return {"processes": procs}
        return {"processes": procs[:limit]}
    if name == "device.shutdown":
        delay = max(5, min(3600, int(args.get("delaySeconds", 60))))
        if IS_WINDOWS:
            run_checked(["shutdown.exe", "/s", "/t", str(delay), "/c",
                         "Link To Link: remote shutdown"])
            actual = delay
        else:
            minutes = max(1, math.ceil(delay / 60))  # shutdown takes minutes
            run_checked(["shutdown", "-h", "+%d" % minutes])
            actual = minutes * 60
        return {"shutdownInSec": actual, "cancelWith": "device.shutdown_cancel"}
    if name == "device.shutdown_cancel":
        r = run(["shutdown.exe", "/a"] if IS_WINDOWS else ["shutdown", "-c"])
        return {"cancelled": r.returncode == 0,
                "detail": (r.stderr or r.stdout or "").strip()}
    if name == "files.list":
        folder = os.path.realpath(STATE.cfg["approved_folder"])
        os.makedirs(folder, exist_ok=True)
        entries = []
        for f in sorted(os.listdir(folder)):
            full = os.path.join(folder, f)
            try:
                size = os.path.getsize(full)
            except OSError:
                size = 0  # broken symlink etc: list it, don't crash
            entries.append({"name": f, "size": size,
                            "isDir": os.path.isdir(full)})
        return {"folder": folder, "files": entries}
    if name == "files.read":
        p = approved_path(args.get("name", ""))
        if os.path.isdir(p):
            raise ValueError("that is a folder, not a file")
        if not os.path.exists(p):
            raise FileNotFoundError("file not found: %s" % os.path.basename(p))
        if os.path.getsize(p) > MAX_READ_BYTES:
            raise ValueError("file larger than 1MiB")
        return {"name": os.path.basename(p),
                "content": open(p, encoding="utf-8", errors="replace").read()}
    if name == "files.write":
        content = args.get("content", "")
        if not isinstance(content, str):
            raise ValueError("files.write content must be text")
        if len(content.encode("utf-8")) > MAX_WRITE_BYTES:
            raise ValueError("content larger than 1MiB write limit")
        p = approved_path(args.get("name", ""))
        if os.path.isdir(p):
            raise ValueError("that is a folder, not a file")
        existed = os.path.exists(p)
        if existed and not args.get("overwrite"):
            raise ValueError("file already exists: %s (pass "
                             "overwrite:true to replace it)"
                             % os.path.basename(p))
        # "x" when not overwriting: an existing file can never be
        # clobbered by a race between the check above and the write.
        with open(p, "w" if existed else "x", encoding="utf-8") as f:
            f.write(content)
        return {"written": os.path.basename(p), "bytes": os.path.getsize(p),
                "overwritten": existed}
    if name == "files.upload":
        p = approved_path(args.get("name", ""))
        if os.path.isdir(p):
            raise ValueError("that is a folder, not a file")
        b64 = args.get("base64", "")
        if not isinstance(b64, str):
            raise ValueError("files.upload base64 must be text")
        # Reject by encoded size BEFORE decoding, so an oversized payload
        # never expands in memory: 10MiB -> ~13.98M base64 chars.
        if len(b64) > (MAX_UPLOAD_BYTES * 4 // 3) + 1024:
            raise ValueError("file larger than 10MiB upload limit")
        try:
            data = base64.b64decode(b64, validate=True)
        except Exception:
            raise ValueError("invalid base64 data")
        if len(data) > MAX_UPLOAD_BYTES:
            raise ValueError("file larger than 10MiB upload limit")
        existed = os.path.exists(p)
        if existed and not args.get("overwrite"):
            raise ValueError("file already exists: %s (pass "
                             "overwrite:true to replace it)"
                             % os.path.basename(p))
        with open(p, "wb" if existed else "xb") as f:
            f.write(data)
        return {"uploaded": os.path.basename(p), "bytes": len(data),
                "overwritten": existed}
    if name == "apps.list":
        return {"apps": scan_apps()}
    if name == "apps.open":
        # Allowlist only (scan_apps), no shell anywhere; see find_app().
        match = find_app(args.get("name", ""))
        if IS_WINDOWS:
            os.startfile(match["path"])
        else:
            try:
                subprocess.Popen(match.get("argv") or [match["path"]],
                                 stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL,
                                 start_new_session=True, env=silent_env())
            except OSError as e:
                raise RuntimeError("could not launch %s: %s"
                                   % (match["name"], e))
        return {"launched": match["name"]}
    if name == "windows.list":
        return {"windows": list_windows(), "foreground": foreground_window()}
    if name == "windows.focus":
        return focus_window(args.get("title", ""))
    if name == "clipboard.get":
        return {"text": clipboard_get()}
    if name == "clipboard.set":
        return clipboard_set(args.get("text", ""))
    if name == "screen.size":
        w, h, mons = screen_size()
        return {"width": w, "height": h, "monitors": mons,
                "dpiAwareness": DPI_AWARENESS}
    if name == "screen.screenshot":
        return _shot_dict(_arg_width(args, 1280),
                          int(args.get("quality", 70)))
    if name == "screen.frame":
        ensure_sharing()
        want_w = _arg_width(args)
        want_q = args.get("quality")
        if ((want_w and int(want_w) != STATE.frame_width)
                or (want_q and int(want_q) != STATE.frame_quality)):
            t0 = time.time()
            data, fmt, w, h = capture_screen(
                max_width=int(want_w) if want_w else STATE.frame_width,
                quality=int(want_q) if want_q else STATE.frame_quality)
            age_ms = int((time.time()
                          - (_capture_frame_ts or t0)) * 1000)
            return {"format": fmt, "width": w, "height": h,
                    "ageMs": age_ms, "stale": age_ms > 4000,
                    "captureMs": int((time.time() - t0) * 1000),
                    "fps": STATE.stream_fps,
                    "foreground": foreground_window(),
                    "base64": base64.b64encode(data).decode()}
        with STATE.frame_cond:
            if STATE.latest_frame is None:
                STATE.frame_cond.wait(timeout=2.0)
            frame = STATE.latest_frame
        if frame is None:  # loop not running yet: one fresh capture
            data, fmt, w, h = capture_screen(STATE.frame_width,
                                             STATE.frame_quality)
            frame = (data, fmt, w, h, time.time())
        data, fmt, w, h, ts = frame
        age_ms = int((time.time() - ts) * 1000)
        return {"format": fmt, "width": w, "height": h,
                "ageMs": age_ms, "stale": age_ms > 4000,
                "fps": STATE.stream_fps,
                "foreground": foreground_window(),
                "base64": base64.b64encode(data).decode()}
    if name == "screen.frame_config":
        if _arg_width(args) is not None:
            STATE.frame_width = max(320, min(1920, _arg_width(args)))
        if args.get("quality") is not None:
            STATE.frame_quality = max(20, min(92, int(args["quality"])))
        if args.get("fps") is not None:
            STATE.frame_fps_target = max(1, min(max_stream_fps(),
                                                int(args["fps"])))
        ensure_sharing()
        with STATE.frame_cond:
            STATE.frame_cond.notify_all()  # wake loop: apply now
        STATE.audit("frame.config", {"maxWidth": STATE.frame_width,
                    "quality": STATE.frame_quality, "fps": STATE.frame_fps_target})
        return {"maxWidth": STATE.frame_width, "quality": STATE.frame_quality,
                "fpsTarget": STATE.frame_fps_target,
                "fpsActual": STATE.stream_fps, "fpsCap": max_stream_fps(),
                "streamClients": STATE.stream_clients,
                "maxStreamClients": MAX_STREAM_CLIENTS}
    if name == "screen.parse":
        return screen_parse(args)
    if name == "screen.frame_region":
        t0 = time.time()
        r = frame_region(args["x"], args["y"], args["w"], args["h"],
                         max_width=_arg_width(args),
                         quality=int(args.get("quality", 80)))
        r["captureMs"] = int((time.time() - t0) * 1000)
        return r
    if name == "screen.cursor_move":
        return {"cursor": mouse_move(args["x"], args["y"])}
    if name == "screen.click":
        pos = mouse_click(args["x"], args["y"],
                          str(args.get("button", "left")),
                          bool(args.get("double", False)))
        notify_tap(args["x"], args["y"])  # ripple AFTER the click lands
        return {"clicked": pos, "foreground": foreground_window()}
    if name == "screen.tap":  # click alias, as in the original
        pos = mouse_click(args["x"], args["y"],
                          str(args.get("button", "left")),
                          bool(args.get("double", False)))
        notify_tap(args["x"], args["y"])
        return {"tapped": pos, "foreground": foreground_window()}
    if name == "screen.long_press":
        pos = mouse_long_press(args["x"], args["y"],
                               args.get("durationMs", 600),
                               str(args.get("button", "left")))
        notify_tap(args["x"], args["y"])
        return {"longPressed": pos, "foreground": foreground_window()}
    if name == "screen.swipe":
        pos = mouse_swipe(args["x1"], args["y1"], args["x2"], args["y2"],
                          args.get("durationMs", 300))
        notify_tap(args["x1"], args["y1"])
        return {"swiped": pos, "foreground": foreground_window()}
    if name == "screen.click_verify":
        before = hashlib.sha256(capture_screen(640, 40)[0]).hexdigest()
        pos = mouse_click(args["x"], args["y"])
        notify_tap(args["x"], args["y"])
        time.sleep(0.6)
        after = hashlib.sha256(capture_screen(640, 40)[0]).hexdigest()
        return {"clicked": pos, "changed": before != after,
                "foreground": foreground_window()}
    if name == "screen.scroll":
        r = mouse_scroll(args["x"], args["y"], args.get("dy", -3))
        notify_tap(args["x"], args["y"])
        return r
    if name == "screen.type":
        return type_text(args.get("text", ""))
    if name in ("screen.paste_text", "screen.type_fast"):
        return paste_text(args.get("text", ""))
    if name == "screen.key":
        return press_key(args.get("key", ""))
    if name == "screen.back":
        return press_key("alt+left")
    if name == "screen.home":
        # Win+D on Windows; press_key maps win -> super on Linux (Super+D).
        press_key("win+d")
        return {"pressed": "win+d" if IS_WINDOWS else "super+d"}
    if name == "screen.actions":
        # {steps:[{do:...}]} and original {actions:[{type:...}]} both work;
        # empty or >50 batches are rejected, never truncated.
        steps = normalize_action_steps(args)
        results = []
        for s in steps:
            do = s.get("do")
            t0 = time.time()
            try:
                if do in ("click", "tap"):
                    r = mouse_click(s["x"], s["y"], str(s.get("button", "left")),
                                    bool(s.get("double", False)))
                    notify_tap(s["x"], s["y"])
                elif do == "move":
                    r = mouse_move(s["x"], s["y"])
                elif do == "long_press":
                    r = mouse_long_press(s["x"], s["y"],
                                         s.get("durationMs", 600),
                                         str(s.get("button", "left")))
                    notify_tap(s["x"], s["y"])
                elif do == "swipe":
                    r = mouse_swipe(s["x1"], s["y1"], s["x2"], s["y2"],
                                    s.get("durationMs", 300))
                    notify_tap(s["x1"], s["y1"])
                elif do == "key":
                    r = press_key(s["key"])
                elif do == "type":
                    r = type_text(s.get("text", ""))
                elif do == "paste":
                    r = paste_text(s.get("text", ""))
                elif do == "scroll":
                    r = mouse_scroll(s["x"], s["y"], s.get("dy", -3))
                elif do == "wait":
                    # Original shape waits in ms; ours used seconds. ms wins.
                    if s.get("ms") is not None:
                        wait_s = float(s["ms"]) / 1000.0
                    elif s.get("durationMs") is not None:
                        wait_s = float(s["durationMs"]) / 1000.0
                    else:
                        wait_s = float(s.get("seconds", 1))
                    wait_s = max(0.0, min(10.0, wait_s))
                    time.sleep(wait_s)
                    r = {"waited": True, "waitedMs": int(wait_s * 1000)}
                else:
                    raise ValueError("unknown step: %s" % do)
                results.append({"do": do, "type": do, "ok": True,
                                "ms": int((time.time() - t0) * 1000), "result": r})
            except Exception as e:
                results.append({"do": do, "type": do, "ok": False,
                                "error": str(e)})
                if args.get("stopOnError", True):
                    break
        out = {"steps": results, "foreground": foreground_window()}
        if args.get("screenshot"):
            # One round trip: act + verify frame in the same response,
            # instead of actions call + separate screenshot call (each
            # ~0.8s Tailscale RTT on JD's link).
            sw = args.get("screenshotWidth") or _arg_width(args, 960)
            out["screenshot"] = _shot_dict(
                int(sw), int(args.get("quality", 60)))
        return out
    if name == "audit.recent":
        limit = max(1, min(200, int(args.get("limit", 30))))
        lines = []
        try:
            lines = open(AUDIT_PATH, encoding="utf-8").read().splitlines()[-limit:]
        except Exception:
            pass
        entries = []
        for x in lines:
            try:
                entries.append(redact_detail(json.loads(x)))
            except Exception:
                continue  # one bad line must not break the audit view
        return {"entries": entries}
    raise ValueError("unhandled tool: %s" % name)


def _expire_approval(ap):
    """Approval timeout defaults to DENY: a pending request JD never taps,
    and an approved request never re-called, both expire after
    APPROVAL_TTL_SEC and can never execute."""
    if (ap.get("status") in ("pending", "approved")
            and time.time() - ap.get("ts", 0) > APPROVAL_TTL_SEC):
        ap["status"] = "expired"
    return ap


class Handler(BaseHTTPRequestHandler):
    # HTTP/1.1 + Content-Length on every JSON reply = keep-alive, so a
    # client reuses one Tailscale TCP connection instead of paying a
    # fresh handshake per tool call (was HTTP/1.0 close-per-request).
    protocol_version = "HTTP/1.1"

    def setup(self):
        super().setup()
        try:
            import socket as _s
            self.connection.setsockopt(_s.IPPROTO_TCP, _s.TCP_NODELAY, 1)
        except Exception:
            pass

    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def _auth(self):
        ip = self.client_address[0]
        if STATE.rate_limited(ip):
            self._send(429, {"error": "too many wrong tokens from this IP; "
                                  "this IP is locked for 5 minutes "
                                  "(per-IP lock, not global)"})
            return False
        if STATE.token_expired():
            STATE.regenerate_token("expired")
        given = self.headers.get("X-Bridge-Token", "")
        if not hmac.compare_digest(given.encode("utf-8", "replace"),
                                   STATE.cfg["token"].encode("utf-8")):
            STATE.note_failure(ip)
            STATE.audit("auth.failed", {"ip": ip})
            self._send(401, {"error": "unauthorized: wrong or missing X-Bridge-Token"})
            return False
        STATE.failures.pop(ip, None)  # a correct token clears the failure count
        return True

    def do_GET(self):
        try:
            return self._do_GET()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            try:
                return self._send(500, {"error": "internal: %s" % e})
            except Exception:
                pass

    def _do_GET(self):
        path = urlsplit(self.path).path
        if path == "/health":
            return self._send(200, {"app": APP_NAME, "version": VERSION, "build": BUILD_LABEL, "ok": True})
        if not self._auth():
            return
        if path == "/stream":
            if not STATE.cfg["permissions"].get("screen_sharing"):
                return self._send(403, {"error": "Screen Sharing is OFF in Link To Link"})
            if STATE.paused:
                return self._send(403, {"error": "Link To Link is PAUSED by JD"})
            return self._stream()
        if path == "/tools":
            return self._send(200, {"name": "link-to-link", "version": VERSION, "build": BUILD_LABEL, "tools": [
                {"name": n, "permission": p, "description": d,
                 "inputSchema": TOOL_SCHEMAS.get(n, _schema()),
                 "approvalRequired": (n in CONSEQUENTIAL or n == "screen.actions")
                 and STATE.cfg["approvals_required"]
                 and not STATE.cfg["hands_free"]}
                for n, p, d in TOOLS]})
        if path.startswith("/approvals/"):
            aid = path.split("/", 2)[2]
            ap = STATE.approvals.get(aid)
            if ap:
                _expire_approval(ap)
            if not ap:
                return self._send(404, {"error": "approval not found"})
            return self._send(200, {"id": aid, "status": ap["status"], "tool": ap["tool"]})
        return self._send(404, {"error": "not found"})

    def _stream(self):
        if not try_acquire_stream_slot():
            return self._send(429, {
                "error": "too many stream clients (max %d); close another "
                         "/stream client first" % MAX_STREAM_CLIENTS})
        try:
            return self._stream_capped()
        finally:
            release_stream_slot()

    def _stream_capped(self):
        # A dead/stalled client must release its slot: cap socket writes.
        try:
            self.connection.settimeout(15)
        except Exception:
            pass
        ensure_sharing()
        self.send_response(200)
        self.send_header("Content-Type",
                         "multipart/x-mixed-replace; boundary=frame")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")  # infinite stream
        self.end_headers()
        self.close_connection = True
        STATE.audit("stream.connected", {"ip": self.client_address[0]})
        sent = 0
        last_ts = 0
        try:
            while _sharing_active():
                with STATE.frame_cond:
                    if (STATE.latest_frame is None
                            or STATE.latest_frame[4] == last_ts):
                        STATE.frame_cond.wait(timeout=2.0)
                    frame = STATE.latest_frame
                if frame is None or frame[4] == last_ts:
                    continue
                data, fmt, _w, _h, last_ts = frame
                ctype = "image/jpeg" if fmt == "jpeg" else "image/png"
                head = ("--frame\r\nContent-Type: %s\r\n"
                        "Content-Length: %d\r\n\r\n"
                        % (ctype, len(data))).encode()
                self.wfile.write(head + data + b"\r\n")
                self.wfile.flush()
                sent += 1
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        STATE.audit("stream.disconnected", {"frames": sent})

    def do_POST(self):
        try:
            return self._do_POST()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            try:
                return self._send(500, {"error": "internal: %s" % e})
            except Exception:
                pass

    def _do_POST(self):
        if not self._auth():
            return
        if urlsplit(self.path).path != "/tools/call":
            return self._send(404, {"error": "not found"})
        try:
            length = int(self.headers.get("Content-Length", 0))
        except Exception:
            return self._send(400, {"error": "bad Content-Length"})
        if length < 0 or length > 20 * 1024 * 1024:  # 10MB upload as base64 fits
            return self._send(413, {"error": "request too large"})
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            return self._send(400, {"error": "bad JSON"})
        if not isinstance(payload, dict):
            return self._send(400, {"error": "JSON object required"})
        # Accept {"tool": ...} as alias of {"name": ...} (clients differ).
        name = payload.get("name") or payload.get("tool", "")
        args = payload.get("arguments", {})
        if args is None:
            args = {}
        if not isinstance(name, str) or not isinstance(args, dict):
            return self._send(400, {"error": "name must be text, arguments an object"})
        # Permission + pause are checked BEFORE the approval gate, so JD is
        # never asked to approve something that is switched OFF anyway
        # (e.g. shutdown with Remote Power OFF is a straight 403).
        perm = dict((t[0], t[1]) for t in TOOLS).get(name)
        if perm is None:
            return self._send(400, {"error": "unknown tool: %s" % name})
        if not STATE.cfg["permissions"].get(perm, False):
            STATE.audit("tool.denied", {"tool": name, "error": "permission OFF"})
            return self._send(403, {"error":
                "permission OFF: %s (turn it on in Link To Link)" % perm})
        if STATE.paused and pause_blocks(name, perm):
            STATE.audit("tool.denied", {"tool": name, "error": "paused"})
            return self._send(403, {"error": "Link To Link is PAUSED by JD"})
        # Approval gate for consequential actions. An approval is bound to
        # the exact tool + arguments, expires, and can be used only once.
        if (needs_approval(name, args) and STATE.cfg["approvals_required"]
                and not STATE.cfg["hands_free"]):
            aid = payload.get("approval_id")
            fingerprint = approval_fingerprint(name, args)
            if aid:
                ap = STATE.approvals.get(aid) if isinstance(aid, str) else None
                if not ap:
                    return self._send(404, {"error": "approval not found"})
                _expire_approval(ap)
                if ap["status"] in ("denied", "expired", "used", "invalidated"):
                    STATE.audit("approval.blocked",
                                {"id": aid, "tool": name, "status": ap["status"]})
                    return self._send(403, {"error":
                        "approval %s%s; request a fresh approval"
                        % (ap["status"],
                           " (timeout = denied)" if ap["status"] == "expired"
                           else "")})
                if ap["tool"] != name or ap.get("fingerprint") != fingerprint:
                    ap["status"] = "invalidated"
                    STATE.audit("approval.invalidated", {"id": aid, "tool": name})
                    return self._send(403, {"error":
                        "approval was for different arguments; request a fresh approval"})
                if ap["status"] == "pending":
                    return self._send(202, {"status": "approval_pending",
                        "approval_id": aid,
                        "message": "JD must approve in Link To Link, then re-call "
                                   "with approval_id. Poll GET /approvals/<id>."})
                ap["status"] = "used"  # approved: consume it, then execute below
            else:
                # Reuse an identical still-pending request instead of
                # stacking duplicate approval cards in the UI.
                for old_id, old in STATE.approvals.items():
                    _expire_approval(old)
                    if (old["status"] == "pending"
                            and old.get("fingerprint") == fingerprint):
                        return self._send(202, {"status": "approval_pending",
                            "approval_id": old_id,
                            "message": "JD must approve in Link To Link, then "
                                       "re-call with approval_id. Poll "
                                       "GET /approvals/<id>."})
                aid = secrets.token_hex(6)
                STATE.approvals[aid] = {
                    "tool": name, "args_summary": _summarize(args),
                    "fingerprint": fingerprint,
                    "status": "pending", "ts": int(time.time())}
                STATE.audit("approval.requested", {"id": aid, "tool": name})
                if STATE.ui:
                    STATE.ui.on_approval(aid)
                return self._send(202, {"status": "approval_pending",
                    "approval_id": aid,
                    "message": "JD must approve in Link To Link, then re-call "
                               "with approval_id. Poll GET /approvals/<id>."})
        try:
            result = dispatch(name, args)
            STATE.audit("tool.call", {"tool": name, "ok": True})
            return self._send(200, {"tool": name, "result": result})
        except PermissionError as e:
            STATE.audit("tool.denied", {"tool": name, "error": str(e)})
            return self._send(403, {"error": str(e)})
        except FileNotFoundError as e:
            STATE.audit("tool.error", {"tool": name, "error": str(e)})
            return self._send(404, {"error": str(e)})
        except (ValueError, KeyError, TypeError) as e:
            STATE.audit("tool.error", {"tool": name, "error": str(e)})
            return self._send(400, {"error": str(e)})
        except Exception as e:
            STATE.audit("tool.error", {"tool": name, "error": str(e)})
            return self._send(500, {"error": str(e)})

def _summarize(args):
    """Approval-card summary shown ONLY in JD's local app, so he sees
    exactly what he is approving. It is never written to the audit log
    or startup log (audit() redacts text/content/base64 regardless)."""
    out = {}
    for k, v in args.items():
        s = str(v)
        out[k] = s[:60] + ("..." if len(s) > 60 else "") + " (%d chars)" % len(s) \
            if k in ("text", "content", "base64") else v
    return out


def local_ips():
    """This PC's usable IPv4 addresses, best first, deduped.

    1. UDP outbound probe (original Universal Bridge style): connecting a
       UDP socket sends nothing, but the OS picks the outbound interface,
       so getsockname() reveals the LAN/Tailscale address a client can
       actually reach — hostname lookup alone often misses it.
    2. Hostname resolution, for any extra interfaces."""
    ips = []

    def add(ip):
        if (ip and ip not in ips and not ip.startswith("127.")
                and not ip.startswith("169.254.") and ip != "0.0.0.0"):
            ips.append(ip)

    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            probe.connect(("8.8.8.8", 80))
            add(probe.getsockname()[0])
        finally:
            probe.close()
    except Exception:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None,
                                       socket.AF_INET):
            add(info[4][0])
    except Exception:
        pass
    return ips


def connect_info_text():
    """Copyable connect info, including the exact auth header line."""
    port = STATE.cfg["port"]
    addrs = ["http://%s:%d" % (ip, port) for ip in local_ips()]
    return ("Link To Link connect info\n"
            "Token: %s\n"
            "Header: X-Bridge-Token: %s\n"
            "Addresses:\n%s"
            % (STATE.cfg["token"], STATE.cfg["token"],
               "\n".join(addrs) if addrs else "(no network address found)"))


# ------------------------------------------------------------- auto-start
def _autostart_argv():
    if getattr(sys, "frozen", False):
        return [sys.executable]
    return [sys.executable, os.path.join(app_dir(), "link2link.py")]


def _desktop_exec(argv):
    # .desktop Exec quoting: double quotes, escape " ` $ \ inside them.
    parts = []
    for a in argv:
        esc = a.replace("\\", "\\\\").replace('"', '\\"') \
               .replace("`", "\\`").replace("$", "\\$")
        parts.append('"%s"' % esc)
    return " ".join(parts)


def linux_autostart_path():
    return os.path.join(os.path.expanduser("~"), ".config", "autostart",
                        "link-to-link.desktop")


def set_autostart(enabled):
    """Real OS auto-start, only ever called from the Settings toggle
    (default OFF). Windows: HKCU Run key. Linux: ~/.config/autostart
    .desktop entry. Raises on failure so the UI can say so honestly."""
    if IS_WINDOWS:
        import winreg
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Run",
            0, winreg.KEY_SET_VALUE)
        try:
            if enabled:
                cmd = " ".join('"%s"' % a for a in _autostart_argv())
                winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, cmd)
            else:
                try:
                    winreg.DeleteValue(key, APP_NAME)
                except FileNotFoundError:
                    pass
        finally:
            winreg.CloseKey(key)
        return True
    path = linux_autostart_path()
    if enabled:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write("[Desktop Entry]\n"
                    "Type=Application\n"
                    "Name=Link To Link\n"
                    "Comment=Link To Link - AI PC control with your permission\n"
                    "Exec=%s\n"
                    "Terminal=false\n"
                    "X-GNOME-Autostart-enabled=true\n"
                    % _desktop_exec(_autostart_argv()))
        os.chmod(path, 0o644)
    else:
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
    return True


def start_server():
    if STATE.server:
        return True
    port = int(STATE.cfg["port"])
    try:
        bind = validate_bind(STATE.cfg.get("bind", "0.0.0.0"))
    except ValueError as e:
        STATE.last_server_error = str(e)
        slog("server start refused: %s" % e)
        return False
    STATE.cfg["bind"] = bind
    try:
        STATE.server = ThreadingHTTPServer((bind, port), Handler)
    except Exception as e:
        STATE.server = None
        STATE.last_server_error = str(e)
        slog("server start failed on %s:%d: %s" % (bind, port, e))
        return False
    STATE.last_server_error = ""
    threading.Thread(target=STATE.server.serve_forever, daemon=True).start()
    ensure_sharing()
    STATE.audit("server.started", {"port": port, "bind": bind})
    slog("%s %s listening on %s:%d - %s"
         % (APP_NAME, BUILD_LABEL, bind, port, bind_warning(bind)))
    return True


def stop_server(emergency=False):
    srv = STATE.server
    STATE.server = None  # sharing loop sees this and winds down
    if srv:
        srv.shutdown()
        srv.server_close()  # without this the port stays bound/open
    if emergency:
        STATE.cfg["permissions"]["screen_control"] = False
        STATE.cfg["permissions"]["screen_sharing"] = False
        STATE.save()
        STATE.regenerate_token("emergency disconnect")
    STATE.audit("server.stopped", {"emergency": emergency})
    if STATE.ui:
        STATE.ui.refresh()


# ---------------------------------------------------------------- UI
# Jiwa-style UI (JD's reference photos, 2026-12-24): very dark charcoal,
# flat and minimal, sidebar + hero. Layout/look matched to
# Jiwa; all content and controls are Link To Link's own and fully wired.
def run_ui():
    import tkinter as tk
    import tkinter.font as tkfont
    from tkinter import messagebox  # noqa: F401  (kept for future dialogs)

    # Mutable palette: these names are closure variables read at draw time,
    # so _apply_theme() can reassign them (nonlocal) and remap the colours
    # of already-built widgets old->new. Dark = Jiwa charcoal (default look).
    PALETTES = {
        # Change 7: every value in a palette is UNIQUE (near-identical
        # shades where roles share a colour). _apply_theme remaps
        # widgets by colour value; duplicate values (Light's many
        # #ffffff) collided, so switching Light->Dark turned CARD and
        # SIDEBAR grey #555555 (MICFG) on JD's Kali screenshot.
        "Dark": {   # JD reference 2026-12-24: deep purple dark theme
            "BG": "#0f0c17", "SIDEBAR": "#151020", "CARD": "#1b1529",
            "RAISED": "#251c3a", "ACTIVE": "#33245c", "BORDER": "#332a4d",
            "TEXT": "#ffffff", "MUTED": "#a79fc0", "BLUE": "#a678ff",
            "TEAL": "#b18cff", "ORANGE": "#f59e0b", "DANGER": "#e03434",
            "NAVFG": "#cfc8e6", "NAVACTIVE": "#fefefe",
            "ACCENT_HOVER": "#34255d", "GLOW_OUT": "#241b39",
            "GLOW_IN": "#32235b", "BARBORDER": "#5b3ea8",
            "UPBG": "#fdfdfd", "UPFG": "#1a1428",
            "MICBG": "#fcfcfc", "MICFG": "#555555",
            "SEGTRACK": "#261d3b", "SEGSEL": "#35265e",
        },
        "Light": {  # JD reference 2026-12-24: white / light lavender
            "BG": "#f7f5fc", "SIDEBAR": "#ffffff", "CARD": "#fefefe",
            "RAISED": "#fdfdfd", "ACTIVE": "#ede7fb", "BORDER": "#e6def5",
            "TEXT": "#14101f", "MUTED": "#6f6882", "BLUE": "#7c3aed",
            "TEAL": "#7b39ec", "ORANGE": "#f59e0b", "DANGER": "#e03434",
            "NAVFG": "#4a435e", "NAVACTIVE": "#7d3bee",
            "ACCENT_HOVER": "#6d28d9", "GLOW_OUT": "#f1eafd",
            "GLOW_IN": "#e4d8fb", "BARBORDER": "#c4b0f2",
            "UPBG": "#13101e", "UPFG": "#fcfcfc",
            "MICBG": "#151120", "MICFG": "#fbfbfb",
            "SEGTRACK": "#f3f0fa", "SEGSEL": "#d9d3e8",
        },
    }
    BG       = PALETTES["Dark"]["BG"]
    SIDEBAR  = PALETTES["Dark"]["SIDEBAR"]
    CARD     = PALETTES["Dark"]["CARD"]
    RAISED   = PALETTES["Dark"]["RAISED"]
    ACTIVE   = PALETTES["Dark"]["ACTIVE"]
    BORDER   = PALETTES["Dark"]["BORDER"]
    TEXT     = PALETTES["Dark"]["TEXT"]
    MUTED    = PALETTES["Dark"]["MUTED"]
    BLUE     = PALETTES["Dark"]["BLUE"]    # toggles / links
    TEAL     = PALETTES["Dark"]["TEAL"]    # Hands-free / Approvals-on text
    ORANGE   = PALETTES["Dark"]["ORANGE"]  # update icon / warnings
    DANGER   = PALETTES["Dark"]["DANGER"]
    NAVFG    = PALETTES["Dark"]["NAVFG"]
    NAVACTIVE = PALETTES["Dark"]["NAVACTIVE"]
    ACCENT_HOVER = PALETTES["Dark"]["ACCENT_HOVER"]
    GLOW_OUT = PALETTES["Dark"]["GLOW_OUT"]
    GLOW_IN  = PALETTES["Dark"]["GLOW_IN"]
    BARBORDER = PALETTES["Dark"]["BARBORDER"]
    UPBG     = PALETTES["Dark"]["UPBG"]
    UPFG     = PALETTES["Dark"]["UPFG"]
    MICBG    = PALETTES["Dark"]["MICBG"]
    MICFG    = PALETTES["Dark"]["MICFG"]
    SEGTRACK = PALETTES["Dark"]["SEGTRACK"]
    SEGSEL   = PALETTES["Dark"]["SEGSEL"]
    # Root first (change 6): font availability, real Linux DPI (Tk's
    # default scaling reflects Xft/fontconfig, system_dpi() is 96 on
    # Linux) and screen size decide the scale BEFORE any widget exists.
    root = tk.Tk()
    # v1.2: no Tk/X bell ever (JD Kali ton-ton). Option database +
    # direct bell-off where the Tk build supports it; both best-effort.
    try:
        root.option_add("*bellOff", "1")
        root.option_add("*visualBell", "0")
    except Exception:
        pass
    try:
        root.tk.call("bell", "off")
    except Exception:
        pass
    _families = set(tkfont.families(root))
    FONT = next((f for f in ("Segoe UI", "DejaVu Sans", "Noto Sans",
                             "Liberation Sans") if f in _families),
                "TkDefaultFont")
    MONO = next((f for f in ("Consolas", "DejaVu Sans Mono",
                             "Liberation Mono", "Noto Sans Mono")
                 if f in _families), "TkFixedFont")
    if IS_WINDOWS or os.environ.get("LINK2LINK_UI_SCALE"):
        _dpi = system_dpi()
    else:
        try:
            _dpi = float(root.tk.call("tk", "scaling")) * 72.0
        except Exception:
            _dpi = 96.0
    # Change 2 toward v1.2: px() scales layout, tk scaling scales fonts
    # by the same factor. Change 6: also fit the 1280x720 design to the
    # actual screen so nothing crops on Kali/small displays.
    S = fit_ui_scale(_dpi, root.winfo_screenwidth(),
                     root.winfo_screenheight())
    try:
        root.tk.call("tk", "scaling", S * 96.0 / 72.0)
    except Exception:
        pass

    def px(v):
        return int(round(v * S))

    def rrect(cv, x1, y1, x2, y2, r, **kw):
        """Rounded rectangle on a canvas, true arc corners (change 3
        toward v1.2: the old smoothed spline shrank the radius, so
        pill buttons looked barely rounded on JD's screen)."""
        return cv.create_polygon(
            rounded_rect_points(x1, y1, x2, y2, r), smooth=False, **kw)

    def card(parent, **kw):
        return tk.Frame(parent, bg=CARD, highlightbackground=BORDER,
                        highlightthickness=1, bd=0, **kw)

    ROUND_BTNS = []  # every btn() canvas, redrawn on theme switch

    def btn(parent, text, command, kind="ghost", font_size=10, padx=16, pady=8):
        """Large button = full pill, always (JD rule 2026-12-24: ALL
        large buttons rounded - Approvals Approve/Deny were still
        square tk.Buttons). Canvas-drawn like Chip/PillBtn so the
        corners are truly round in both themes; height px(42),
        radius = half height. Used by Approvals Deny/Approve,
        Activity Refresh, Settings Change bind - the only square
        buttons left in the app."""
        bold = kind in ("primary", "danger")
        f = tkfont.Font(family=FONT, size=font_size,
                        weight="bold" if bold else "normal")
        w = f.measure(text) + px(padx * 2 + 8)
        h = px(42)
        try:
            parent_bg = parent.cget("bg")
        except Exception:
            parent_bg = BG
        cv = tk.Canvas(parent, width=w, height=h, bg=parent_bg,
                       highlightthickness=0, bd=0, cursor="hand2")
        state = {"hover": False}

        def style():
            # Read the live palette so colours follow theme switches.
            return {
                "primary": (BLUE, "#ffffff", ACCENT_HOVER),
                "ghost":   (RAISED, TEXT, ACTIVE),
                "plain":   (RAISED, TEXT, ACTIVE),
                "danger":  (DANGER, "white", "#c22727"),
            }[kind]

        def draw():
            if not cv.winfo_exists():
                return
            bg, fg, hover = style()
            fill = hover if state["hover"] else bg
            cv.delete("all")
            rrect(cv, 1, 1, w - 1, h - 1, h // 2, fill=fill,
                  outline=BORDER if kind in ("ghost", "plain") else fill,
                  width=1)
            cv.create_text(w // 2, h // 2, text=text, fill=fg,
                           font=(FONT, font_size,
                                 "bold" if bold else "normal"),
                           anchor="center")
        cv._draw = draw
        cv.bind("<Button-1>", lambda e: command())
        cv.bind("<Enter>", lambda e: (state.update(hover=True), draw()))
        cv.bind("<Leave>", lambda e: (state.update(hover=False), draw()))
        draw()
        ROUND_BTNS[:] = [b for b in ROUND_BTNS if b.winfo_exists()]
        ROUND_BTNS.append(cv)
        return cv

    class Toggle(tk.Canvas):
        """Blue pill toggle switch, Jiwa style (click to flip)."""
        def __init__(self, parent, variable, command, bg=None):
            super().__init__(parent, width=px(46), height=px(26), bg=bg or CARD,
                             highlightthickness=0, bd=0, cursor="hand2")
            self.var, self.command = variable, command
            self.bind("<Button-1>", self._flip)
            self._draw()

        def _flip(self, _e=None):
            self.var.set(not self.var.get())
            self._draw()
            if self.command:
                self.command()

        def _draw(self):
            self.delete("all")
            on = bool(self.var.get())
            track = BLUE if on else ACTIVE
            self.create_oval(px(1), px(1), px(25), px(25), fill=track, outline=track)
            self.create_oval(px(21), px(1), px(45), px(25), fill=track, outline=track)
            self.create_rectangle(px(13), px(1), px(33), px(25), fill=track, outline=track)
            x = px(32) if on else px(13)
            self.create_oval(x - px(9), px(4), x + px(9), px(22),
                             fill="white", outline="white")

    class NavItem(tk.Canvas):
        """Sidebar nav row; active = grey #3d3d3d rounded pill (Jiwa)."""
        def __init__(self, parent, icon, label, command, width=None):
            super().__init__(parent, width=width or px(232), height=px(46), bg=SIDEBAR,
                             highlightthickness=0, bd=0, cursor="hand2")
            self.icon, self.label, self.command = icon, label, command
            self.active = False
            self.hover = False
            self.bind("<Button-1>", lambda e: self.command())
            self.bind("<Enter>", lambda e: self._set_hover(True))
            self.bind("<Leave>", lambda e: self._set_hover(False))
            self._draw()

        def _set_hover(self, on):
            self.hover = on
            self._draw()

        def set_active(self, on):
            self.active = on
            self._draw()

        def _draw(self):
            self.delete("all")
            _w = int(self.cget("width"))
            if self.active:
                rrect(self, px(2), px(3), _w - px(2), px(43), px(20),
                      fill=ACTIVE, outline=ACTIVE)
                rrect(self, px(4), px(10), px(8), px(36), px(2),
                      fill=BLUE, outline=BLUE)
            elif self.hover:
                rrect(self, px(2), px(3), _w - px(2), px(43), px(20),
                      fill=RAISED, outline=RAISED)
            fg = NAVACTIVE if self.active else (TEXT if self.hover else NAVFG)
            rrect(self, px(12), px(9), px(38), px(37), px(13),
                  fill=BG, outline=BG)
            self._draw_icon(BLUE if self.active else fg)
            self.create_text(px(50), px(23), text=self.label, fill=fg,
                             font=(FONT, 11, "bold" if self.active else "normal"),
                             anchor="w")

        def _draw_icon(self, col):
            """Drawn icons - no font glyphs (Segoe UI lacks the old
            symbols, they showed as boxes on JD's PC). Centre px(25,23)."""
            cx, cy, w = px(25), px(23), max(2, px(2))
            if self.icon == "Home":
                self.create_line(cx - px(7), cy, cx, cy - px(7),
                                 cx + px(7), cy, fill=col, width=w)
                self.create_rectangle(cx - px(5), cy, cx + px(5),
                                      cy + px(7), outline=col, width=w)
            elif self.icon == "Permissions":
                self.create_oval(cx - px(7), cy - px(5), cx + px(1),
                                 cy + px(5), outline=col, width=w)
                self.create_line(cx + px(1), cy, cx + px(8), cy,
                                 fill=col, width=w)
                self.create_line(cx + px(5), cy, cx + px(5), cy + px(4),
                                 fill=col, width=w)
            elif self.icon == "Approvals":
                self.create_line(cx - px(7), cy, cx - px(2), cy + px(6),
                                 cx + px(8), cy - px(7), fill=col, width=w,
                                 capstyle="round", joinstyle="round")
            elif self.icon == "Activity":
                for i, h in enumerate((6, 11, 8, 14)):
                    x = cx - px(8) + i * px(5)
                    self.create_rectangle(x, cy + px(7) - px(h),
                                          x + px(3), cy + px(7),
                                          fill=col, outline=col)
            else:  # Settings gear: ring + spokes
                self.create_oval(cx - px(5), cy - px(5), cx + px(5),
                                 cy + px(5), outline=col, width=w)
                for dx, dy in ((0, -8), (0, 8), (-8, 0), (8, 0),
                               (-6, -6), (6, 6), (-6, 6), (6, -6)):
                    self.create_line(cx + px(dx * 0.7), cy + px(dy * 0.7),
                                     cx + px(dx), cy + px(dy),
                                     fill=col, width=w)

    class Chip(tk.Canvas):
        """Outlined pill suggestion chip (Jiwa: Open Notepad / Show numbers)."""
        def __init__(self, parent, text, command, primary=False):
            f = tkfont.Font(family=FONT, size=10, weight="bold")
            w = f.measure(text) + px(48)
            super().__init__(parent, width=w, height=px(48), bg=CARD,
                             highlightthickness=0, bd=0, cursor="hand2")
            self.text, self.command, self.hover = text, command, False
            self.primary = primary
            self.bind("<Button-1>", lambda e: self.command())
            self.bind("<Enter>", lambda e: self._set_hover(True))
            self.bind("<Leave>", lambda e: self._set_hover(False))
            self._draw()

        def _set_hover(self, on):
            self.hover = on
            self._draw()

        def set_text(self, text):
            f = tkfont.Font(family=FONT, size=10, weight="bold")
            self.text = text
            self.config(width=f.measure(text) + px(48))
            self._draw()

        def _draw(self):
            self.delete("all")
            w = int(self.cget("width"))
            if self.primary:
                fill = ACCENT_HOVER if self.hover else BLUE
                rrect(self, 1, 1, w - 1, px(47), px(23), fill=fill, outline=fill, width=1)
                fg = "#ffffff"
            else:
                rrect(self, 1, 1, w - 1, px(47), px(23),
                      fill=ACTIVE if self.hover else RAISED, outline=BORDER, width=1)
                fg = TEXT
            self.create_text(w // 2, px(24), text=self.text, fill=fg,
                             font=(FONT, 10, "bold"), anchor="center")

    class PillBtn(tk.Canvas):
        """Rounded pill button (reference Pause/Emergency/top pills).
        Icon drawn, not a font glyph. kind: pause|resume|stop|plain."""
        def __init__(self, parent, text, command, kind="plain",
                     width=300, height=56, danger=False, font_size=11):
            # Change 6: never narrower than the measured text (Linux
            # fallback fonts are wider - Emergency text was cut).
            _f = tkfont.Font(family=FONT, size=font_size, weight="bold")
            _icon = px(22) if kind in ("pause", "resume", "stop") else 0
            self.min_width = _f.measure(text) + _icon + px(40)
            self.requested_width = px(width)
            width = max(self.requested_width, self.min_width)
            super().__init__(parent, width=width, height=px(height),
                             bg=BG, highlightthickness=0, bd=0,
                             cursor="hand2")
            self.text, self.command, self.kind = text, command, kind
            self.danger, self.font_size = danger, font_size
            self.hover = False
            self.bind("<Button-1>", lambda e: self.command())
            self.bind("<Enter>", lambda e: self._hover(True))
            self.bind("<Leave>", lambda e: self._hover(False))
            self._draw()

        def _hover(self, on):
            self.hover = on; self._draw()

        def set_text(self, text, kind=None):
            self.text = text
            if kind:
                self.kind = kind
            _f = tkfont.Font(family=FONT, size=self.font_size, weight="bold")
            _icon = px(22) if self.kind in ("pause", "resume", "stop") else 0
            _need = _f.measure(text) + _icon + px(40)
            if _need > int(self.cget("width")):
                self.config(width=_need)
            self._draw()

        def _draw(self):
            self.delete("all")
            w, h = int(self.cget("width")), int(self.cget("height"))
            if self.danger:
                fill = "#c22727" if self.hover else DANGER; fg = "#ffffff"
            else:
                fill = ACTIVE if self.hover else RAISED; fg = TEXT
            rrect(self, 1, 1, w - 1, h - 1, h // 2, fill=fill,
                  outline=BORDER if not self.danger else fill, width=1)
            f = tkfont.Font(family=FONT, size=self.font_size, weight="bold")
            tw = f.measure(self.text)
            icon_w = px(22) if self.kind in ("pause", "resume", "stop") else 0
            x = (w - tw - icon_w) // 2
            cy = h // 2
            if self.kind == "pause":
                for dx in (0, 7):
                    self.create_rectangle(x + px(dx), cy - px(7),
                                          x + px(dx + 4), cy + px(7),
                                          fill=fg, outline=fg)
            elif self.kind == "resume":
                self.create_polygon(x, cy - px(8), x, cy + px(8),
                                    x + px(13), cy, fill=fg, outline=fg)
            elif self.kind == "stop":
                self.create_rectangle(x, cy - px(6), x + px(12),
                                      cy + px(6), fill=fg, outline=fg)
            self.create_text(x + icon_w, cy, text=self.text, fill=fg,
                             font=(FONT, self.font_size, "bold"), anchor="w")

    class UI:
        def __init__(self, root):
            self.root = root
            self.current_page = "Home"
            self.chips = []
            self.pills = []
            self._flash_gen = 0
            self._effective_theme = "Dark"
            self._border_wins = []      # rainbow border strips (visible control)
            self._border_on = False
            self._border_step = 0
            self._ripples = []          # live tap-ripple windows
            root.title("%s %s" % (APP_NAME, BUILD_LABEL))
            sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
            # Change 9: open large/full like Windows (94%x92% of
            # the real display), not a small centred card.
            ww = min(max(px(1280), int(sw * 0.94)), sw - 24)
            wh = min(max(px(800), int(sh * 0.92)), sh - 48)
            root.geometry("%dx%d+%d+%d" % (ww, wh, max(0, (sw - ww) // 2),
                                           max(0, (sh - wh) // 3)))
            # Change 6: min size must never exceed the screen (that
            # forced the window off-screen/cropped on Kali).
            root.minsize(min(px(880), sw - 24), min(px(540), sh - 48))
            root.configure(bg=BG)
            # Esc = emergency stop, same as the ■ Stop button (Jiwa: Stop Esc).
            root.bind_all("<Escape>", lambda e: self._emergency())

            # ---------------- sidebar ----------------
            # Change 6: sidebar width from measured text, not fixed.
            _logo_w = (tkfont.Font(family=FONT, size=20, weight="bold")
                       .measure("\u25b2") +
                       tkfont.Font(family=FONT, size=16, weight="bold")
                       .measure("  Link To Link") + px(48))
            _nav_w = max(tkfont.Font(family=FONT, size=11, weight="bold")
                         .measure(n) for n in
                         ("Home", "Permissions", "Approvals", "Activity",
                          "Settings")) + px(72)
            self.sidebar_min_w = max(px(264), _logo_w, _nav_w + px(28))
            # Change 7 (JD): percentage/ratio layout - sidebar starts
            # at 18.5% of window width (clamped, see _root_resize).
            self.sidebar_w = max(self.sidebar_min_w,
                                 int(ww * 0.21))
            side = tk.Frame(root, bg=SIDEBAR, width=self.sidebar_w)
            self.side = side
            side.pack(side="left", fill="y")
            side.pack_propagate(False)
            tk.Frame(root, bg=BORDER, width=1).pack(side="left", fill="y")

            logo = tk.Frame(side, bg=SIDEBAR)
            logo.pack(fill="x", padx=px(22), pady=(px(26), px(26)))
            tk.Label(logo, text="▲", bg=SIDEBAR, fg=TEXT,
                     font=(FONT, 20, "bold")).pack(side="left")
            tk.Label(logo, text="  Link To Link", bg=SIDEBAR, fg=TEXT,
                     font=(FONT, 16, "bold")).pack(side="left", pady=(4, 0))

            self.nav = {}
            main = tk.Frame(root, bg=BG)
            main.pack(side="right", fill="both", expand=True)
            icons = {n: n for n in ("Home", "Permissions", "Approvals",
                                    "Activity", "Settings")}  # drawn
            for name in ("Home", "Permissions", "Approvals", "Activity"):
                item = NavItem(side, icons[name], name,
                               lambda n=name: self.show(n),
                               width=self.sidebar_w - px(28))
                item.pack(anchor="w", padx=px(14), pady=px(2))
                self.nav[name] = item

            # ---- sidebar bottom: Settings / theme / status
            self.status = tk.Label(side, text="", bg=SIDEBAR, fg=MUTED,
                                   font=(FONT, 8),
                                   wraplength=self.sidebar_w - px(44),
                                   justify="left")
            self.status.pack(side="bottom", anchor="w", padx=px(22), pady=(px(6), px(14)))
            self.theme = STATE.cfg.get("theme", "Auto")
            if self.theme not in ("Light", "Dark", "Auto"):
                self.theme = "Auto"
            self.theme_cv = tk.Canvas(side, width=self.sidebar_w - px(28),
                                      height=px(38), bg=SIDEBAR,
                                      highlightthickness=0, bd=0, cursor="hand2")
            self.theme_cv.pack(side="bottom", anchor="w", padx=px(14), pady=(px(4), 0))
            self.theme_cv.bind("<Button-1>", self._theme_click)
            self._draw_theme()
            settings_item = NavItem(side, icons["Settings"], "Settings",
                                    lambda: self.show("Settings"),
                                    width=self.sidebar_w - px(28))
            settings_item.pack(side="bottom", anchor="w", padx=px(14), pady=px(2))
            self.nav["Settings"] = settings_item

            # ---------------- top bar ----------------
            top = tk.Frame(main, bg=BG, height=px(62))
            top.pack(fill="x")
            top.pack_propagate(False)
            self.live_lbl = tk.Label(top, text="Link To Link Live  ▾", bg=BG,
                                     fg=TEXT, font=(FONT, 11, "bold"),
                                     cursor="hand2")
            self.live_lbl.pack(side="left", padx=(px(26), 0))
            self.live_lbl.bind("<Button-1>", lambda e: self._live_tap())

            right = tk.Frame(top, bg=BG)
            right.pack(side="right", padx=(0, px(18)))
            self.mode_lbl = tk.Label(right, text="", bg=BG, fg=TEAL,
                                     font=(FONT, 10, "bold"))
            self.mode_lbl.pack(side="left", padx=(0, 14))
            # Hands-free orange toggle (JD reference): real switch,
            # synced with Settings. ON = no approvals.
            self.hf_toggle = tk.Canvas(right, width=px(46), height=px(46), bg=BG,
                                       highlightthickness=0, bd=0,
                                       cursor="hand2")
            self.hf_toggle.bind("<Button-1>",
                                lambda e: self._hands_free_tap())
            self.hf_toggle.pack(side="left", padx=(0, 10))
            self._draw_hf_toggle()
            self.top_pause_btn = PillBtn(right, "Pause", self._toggle_pause,
                                         "plain", 92, 40, font_size=10)
            self.top_pause_btn.pack(side="left", padx=(0, px(8)))
            self.pills.append(self.top_pause_btn)
            _stop = PillBtn(right, "Stop  Esc", self._emergency, "stop",
                            118, 40, font_size=10)
            _stop.pack(side="left"); self.pills.append(_stop)

            # Center status pill in the top bar: ▲ Link To Link — ready
            self.top_pill = tk.Canvas(top, width=px(290), height=px(40), bg=BG,
                                      highlightthickness=0, bd=0,
                                      cursor="hand2")
            self.top_pill.place(relx=0.40, rely=0.5, anchor="center")
            self.top_pill.bind("<Button-1>", self._top_pill_tap)
            self._top_compact = None
            top.bind("<Configure>", self._top_resize)

            tk.Frame(main, bg=BORDER, height=1).pack(fill="x")
            self.body = tk.Frame(main, bg=BG)
            self.body.pack(fill="both", expand=True)
            self.pages = {n: tk.Frame(self.body, bg=BG) for n in
                          ("Home", "Permissions", "Approvals", "Activity",
                           "Settings")}

            self._home(tk); self._permissions(tk); self._approvals(tk)
            self._activity(tk); self._settings(tk)
            # Mouse wheel scrolls the Approvals list (Activity's Text and
            # its scrollbar handle their own wheel natively).
            root.bind_all("<MouseWheel>", self._on_mousewheel)
            root.bind_all("<Button-4>", self._on_mousewheel)
            root.bind_all("<Button-5>", self._on_mousewheel)
            root.bind("<Configure>", self._root_resize)
            self._apply_theme(self.theme)
            self.show("Home")
            self.refresh()

        def _root_resize(self, event):
            """Change 6: short window hides the waveform so Pause /
            Emergency pills below the card stay on screen."""
            if event.widget is not self.root:
                return
            # Change 7 (JD): percentage/ratio layout. Sidebar = 18.5%
            # of window width, clamped between its measured minimum
            # and 28% (small windows keep readable nav, ultrawide
            # does not get a giant sidebar). Page side padding =
            # 2.5% of width, clamped 16..48. Fonts/layout already
            # scale by fit_ui_scale (screen ratio) at launch.
            if hasattr(self, "side") and event.width > 1:
                want = int(event.width * 0.21)
                want = max(min(self.sidebar_min_w,
                               int(event.width * 0.30)),
                           min(want, int(event.width * 0.28)))
                if abs(want - self.sidebar_w) > 4:
                    self.sidebar_w = want
                    self.side.config(width=want)
                    for item in getattr(self, "nav", {}).values():
                        item.config(width=want - px(28))
                        item._draw()
                    if hasattr(self, "theme_cv"):
                        self.theme_cv.config(width=want - px(28))
                        self._draw_theme()
                    if hasattr(self, "status"):
                        self.status.config(wraplength=want - px(44))
                pad = max(16, min(48, int(event.width * 0.025)))
                if pad != getattr(self, "_page_pad", None):
                    self._page_pad = pad
                    page = self.pages.get(self.current_page)
                    if page is not None and page.winfo_ismapped():
                        page.pack_configure(padx=pad)
            # Pause/Emergency pills shrink to the page width (never
            # below measured text width) instead of cropping.
            if hasattr(self, "emergency_btn"):
                avail = (event.width - self.sidebar_w - px(64)
                         - px(14)) // 2
                for b in (self.pause_btn, self.emergency_btn):
                    b.config(width=max(b.min_width,
                                       min(b.requested_width, avail)))
                    b._draw()
            short = event.height < px(660)
            if short != getattr(self, "_short", None):
                self._short = short
                if short:
                    self.wave.pack_forget()
                else:
                    self.wave.pack(pady=(px(2), px(6)),
                                   before=self.home_title)
            # Change 7: very short window also hides the footer line
            # instead of cropping it half-off (800x500 check).
            tiny = event.height < px(560)
            if tiny != getattr(self, "_tiny", None) and \
                    hasattr(self, "home_footer"):
                self._tiny = tiny
                if tiny:
                    self.home_footer.pack_forget()
                else:
                    self.home_footer.pack(pady=(10, 0))

        def _top_resize(self, event):
            """Change 6: narrow top bar hides the centre pill + mode
            label instead of overlapping/cropping Pause/Stop."""
            compact = event.width < px(980)
            if compact == self._top_compact:
                return
            self._top_compact = compact
            if compact:
                self.top_pill.place_forget()
                self.mode_lbl.pack_forget()
            else:
                self.top_pill.place(relx=0.40, rely=0.5, anchor="center")
                self.mode_lbl.pack(side="left", padx=(0, 14),
                                   before=self.hf_toggle)

        # ---------------- navigation / headings ----------------
        def show(self, name):
            self.current_page = name
            for p in self.pages.values():
                p.pack_forget()
            for n, item in self.nav.items():
                item.set_active(n == name)
            self.pages[name].pack(
                fill="both", expand=True,
                padx=getattr(self, "_page_pad", px(32)), pady=px(16))
            if name == "Activity":
                self._fill_audit()
            if name == "Approvals":
                self._fill_approvals()

        def _h(self, tk, page, text, sub=""):
            tk.Label(page, text=text, bg=BG, fg=TEXT,
                     font=(FONT, 22, "bold")).pack(anchor="w")
            if sub:
                tk.Label(page, text=sub, bg=BG, fg=MUTED,
                         font=(FONT, 10)).pack(anchor="w", pady=(4, 0))
            tk.Frame(page, bg=BG, height=20).pack()

        # ---------------- theme segmented control ----------------
        def _draw_theme(self):
            cv = self.theme_cv
            cv.delete("all")
            _tw = int(cv.cget("width")); _seg = (_tw - px(8)) // 3
            rrect(cv, 1, 1, _tw - 1, px(37), px(18),
                  fill=SEGTRACK, outline=SEGTRACK)
            names = ("Light", "Dark", "Auto")
            for i, name in enumerate(names):
                x1 = px(4) + i * _seg
                if name == self.theme:
                    rrect(cv, x1, px(4), x1 + _seg - px(3), px(34), px(15),
                          fill=SEGSEL, outline=SEGSEL)
                cv.create_text(x1 + _seg // 2, px(19), text=name,
                               fill=TEXT if name == self.theme else MUTED,
                               font=(FONT, 10,
                                     "bold" if name == self.theme else "normal"))

        def _theme_click(self, event):
            _seg = max(1, (int(self.theme_cv.cget("width")) - px(8)) // 3)
            name = ("Light", "Dark", "Auto")[min(2, max(0, event.x // _seg))]
            self.theme = name
            STATE.cfg["theme"] = name   # persisted across launches
            STATE.save()
            self._apply_theme(name)
            self._flash("Theme: %s (saved)" % name)

        def _os_prefers_dark(self):
            """Best-effort OS dark-mode probe for the Auto theme.
            Defaults to dark (the charcoal look) when undetectable."""
            try:
                if IS_WINDOWS:
                    import winreg
                    key = winreg.OpenKey(
                        winreg.HKEY_CURRENT_USER,
                        r"Software\Microsoft\Windows\CurrentVersion"
                        r"\Themes\Personalize")
                    try:
                        light, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
                    finally:
                        winreg.CloseKey(key)
                    return not bool(light)
                if shutil.which("gsettings"):
                    out = run(["gsettings", "get",
                               "org.gnome.desktop.interface",
                               "color-scheme"], timeout=3).stdout.lower()
                    if "dark" in out:
                        return True
                    if "light" in out or "default" in out:
                        # 'default' with a dark gtk-theme still means dark.
                        gtk = run(["gsettings", "get",
                                   "org.gnome.desktop.interface",
                                   "gtk-theme"], timeout=3).stdout.lower()
                        return "dark" in gtk
            except Exception:
                pass
            return True

        def _apply_theme(self, name):
            """Switch Light/Dark (Auto follows the OS) for real: reassign
            the palette closure variables, remap every built widget's
            colours old->new, then redraw the custom canvases."""
            nonlocal BG, SIDEBAR, CARD, RAISED, ACTIVE, BORDER, TEXT, MUTED
            nonlocal BLUE, TEAL, ORANGE, DANGER, NAVFG, NAVACTIVE
            nonlocal ACCENT_HOVER, GLOW_OUT, GLOW_IN, BARBORDER
            nonlocal UPBG, UPFG, MICBG, MICFG, SEGTRACK, SEGSEL
            effective = name
            if name == "Auto":
                effective = "Dark" if self._os_prefers_dark() else "Light"
            old = PALETTES[self._effective_theme]
            new = PALETTES[effective]
            self._effective_theme = effective
            if old is not new:
                BG, SIDEBAR, CARD = new["BG"], new["SIDEBAR"], new["CARD"]
                RAISED, ACTIVE, BORDER = (new["RAISED"], new["ACTIVE"],
                                          new["BORDER"])
                TEXT, MUTED, NAVFG = new["TEXT"], new["MUTED"], new["NAVFG"]
                BLUE, TEAL, ORANGE, DANGER = (new["BLUE"], new["TEAL"],
                                              new["ORANGE"], new["DANGER"])
                NAVACTIVE = new["NAVACTIVE"]
                ACCENT_HOVER = new["ACCENT_HOVER"]
                GLOW_OUT, GLOW_IN = new["GLOW_OUT"], new["GLOW_IN"]
                BARBORDER = new["BARBORDER"]
                UPBG, UPFG = new["UPBG"], new["UPFG"]
                MICBG, MICFG = new["MICBG"], new["MICFG"]
                SEGTRACK, SEGSEL = new["SEGTRACK"], new["SEGSEL"]
                # old colour -> new colour (skip unchanged, e.g. DANGER)
                cmap = {}
                for k, v in old.items():
                    if new[k] != v:
                        cmap[v.lower()] = new[k]
                opts = ("bg", "fg", "activebackground", "activeforeground",
                        "highlightbackground", "insertbackground",
                        "selectbackground", "troughcolor")
                stack = [self.root]
                while stack:
                    w = stack.pop()
                    stack.extend(w.winfo_children())
                    for opt in opts:
                        try:
                            cur = str(w.cget(opt)).lower()
                        except Exception:
                            continue
                        if cur in cmap:
                            try:
                                w.config(**{opt: cmap[cur]})
                            except Exception:
                                pass
                self.root.configure(bg=BG)
            # Redraw custom-drawn canvases in the (possibly new) palette.
            self._draw_theme()
            for item in getattr(self, "nav", {}).values():
                item._draw()
            for chip in getattr(self, "chips", []):
                chip._draw()
            for pill in getattr(self, "pills", []):
                pill.config(bg=BG); pill._draw()
            # btn() pills (Approve/Deny/Refresh/Change bind): canvas bg
            # follows its parent (CARD or BG), already remapped above.
            for b in list(ROUND_BTNS):
                if b.winfo_exists():
                    try:
                        b.config(bg=b.master.cget("bg"))
                    except Exception:
                        pass
                    b._draw()
            if hasattr(self, "wave"):
                self._draw_wave()
            if hasattr(self, "bar"):
                self.refresh()

        def _live_tap(self):
            """'Link To Link Live' label: go Home and report real status."""
            self.show("Home")
            if STATE.paused:
                msg = "Control is paused — tap Resume when you are ready."
            elif STATE.server:
                msg = "Link is LIVE on port %d." % STATE.cfg["port"]
            else:
                msg = "Link is stopped — tap Start Link to go live."
            self._flash(msg)

        def _mic_tap(self):
            # Honest: no voice / Gemini chat is built. Never fake one,
            # and no Gemini/API key is stored by this app.
            self._flash("Voice / Gemini chat is not built yet — use the "
                        "token / connect info instead.")

        def _top_pill_tap(self, event):
            if event.x >= px(238):  # mic circle on the right
                self._mic_tap()
            else:
                self._live_tap()

        def _on_mousewheel(self, event):
            if self.current_page != "Approvals":
                return
            if getattr(event, "num", None) == 4:
                delta = -1
            elif getattr(event, "num", None) == 5:
                delta = 1
            else:
                delta = -1 if event.delta > 0 else 1
            try:
                self.appr_canvas.yview_scroll(delta * 3, "units")
            except Exception:
                pass

        def _update_tap(self):
            # Honest: there is no update server/endpoint, so no update
            # check is faked. JD installs a newer zip manually.
            self.show("Settings")
            self._flash("Link To Link v%s — no update check built in "
                        "(no update server yet)." % VERSION)

        def _draw_hf_toggle(self):
            cv = getattr(self, "hf_toggle", None)
            if cv is None:
                return
            cv.delete("all")
            on = bool(STATE.cfg.get("hands_free")) or \
                not STATE.cfg.get("approvals_required", True)
            fill = ORANGE if on else RAISED
            rrect(cv, px(2), px(2), px(44), px(44), px(21), fill=fill,
                  outline=fill if on else BORDER)
            # dark pause-bar glyph like the reference
            cv.create_rectangle(px(20), px(15), px(26), px(31),
                                fill="#1b1529" if on else MUTED,
                                outline="#1b1529" if on else MUTED)

        def _hands_free_tap(self):
            # Real toggle: flip hands-free, keep Settings vars in sync.
            want = not (bool(STATE.cfg.get("hands_free")) or
                        not STATE.cfg.get("approvals_required", True))
            if hasattr(self, "hf_var"):
                self.hf_var.set(want)
                if want and hasattr(self, "appr_var"):
                    self.appr_var.set(False)
                elif not want and hasattr(self, "appr_var"):
                    self.appr_var.set(True)
                self._save_settings("hands_free" if want else "approvals")
            else:
                STATE.cfg["hands_free"] = want
                STATE.cfg["approvals_required"] = not want
                STATE.save(); self.refresh()
            self._flash("Hands-free %s — approvals %s."
                        % ("ON" if want else "OFF",
                           "OFF" if want else "ON"))

        # ---------------- Home hero ----------------
        def _home(self, tk):
            p = self.pages["Home"]
            # Big rounded purple-glow card (JD reference 2026-12-24)
            cardf = tk.Frame(p, bg=CARD, highlightbackground=BORDER,
                             highlightthickness=1, bd=0)
            cardf.pack(fill="both", expand=True)
            wrap = tk.Frame(cardf, bg=CARD)
            wrap.pack(expand=True, fill="both", pady=px(6))
            self.home_wrap = wrap
            # Change 7: content is a centred column (max px(760)),
            # vertically centred in the card - not full-width stretch
            # with a huge empty area below (JD Kali screenshot).
            _sp_top = tk.Frame(wrap, bg=CARD)
            _sp_top.pack(expand=True, fill="both")

            self.wave = tk.Canvas(wrap, width=px(150), height=px(122), bg=CARD,
                                  highlightthickness=0, bd=0)
            self.wave.pack(pady=(px(2), px(6)))
            self._draw_wave()

            title = tk.Frame(wrap, bg=CARD); title.pack()
            self.home_title = title
            tk.Label(title, text="What can I do ", bg=CARD, fg=TEXT,
                     font=(FONT, 28, "bold")).pack(side="left")
            tk.Label(title, text="for you?", bg=CARD, fg=BLUE,
                     font=(FONT, 28, "bold")).pack(side="left")
            self.subtitle = tk.Label(wrap, text="", bg=CARD, fg=MUTED,
                                     font=(FONT, 11))
            self.subtitle.pack(pady=(px(6), px(16)))

            # Big rounded bar: pairing token (mono) + mic + white ↑ circle.
            # Clicking the bar copies the full connect info.
            self.bar = tk.Canvas(wrap, width=px(760), height=px(76), bg=CARD,
                                 highlightthickness=0, bd=0, cursor="hand2")
            self.bar.pack(fill="x", padx=px(28))
            self.bar.bind("<Button-1>", self._bar_tap)
            self.bar.bind("<Configure>",
                          lambda e: self._draw_bar(STATE.cfg["token"]))

            self.addr_lbl = tk.Label(wrap, text="", bg=CARD, fg=MUTED,
                                     font=(MONO, 9), justify="center")
            # two IP chips (real addresses, drawn in refresh)
            ip_row = tk.Frame(wrap, bg=CARD)
            self.ip_row = ip_row
            ip_row.pack(fill="x", padx=px(28), pady=(px(12), px(14)))
            self.ip_chips = []
            for _ in range(2):
                c = tk.Canvas(ip_row, width=px(272), height=px(40), bg=CARD,
                              highlightthickness=0, bd=0, cursor="hand2")
                c.pack(side="left", expand=True, fill="x", padx=6)
                c.bind("<Configure>", lambda e: self._draw_ip_chips())
                c.bind("<Button-1>", lambda e: self._copy_info())
                self.ip_chips.append(c)

            chips = tk.Frame(wrap, bg=CARD)
            chips.pack()
            self.start_chip = Chip(chips, "Start Link", self._toggle_server, primary=True)
            self.start_chip.pack(side="left", padx=5)
            self.chips = [self.start_chip]
            for text, cmd in (("Copy token", self._copy_token),
                              ("New token",
                               lambda: STATE.regenerate_token("manual")),
                              ("Permissions",
                               lambda: self.show("Permissions"))):
                chip = Chip(chips, text, cmd)
                chip.pack(side="left", padx=5)
                self.chips.append(chip)

            # The Approvals toggle lives in Settings — label says so.
            link = tk.Label(wrap,
                            text="Approvals settings — you tap before "
                                 "anything runs  ›",
                            bg=CARD, fg=BLUE, font=(FONT, 11, "bold"),
                            cursor="hand2")
            link.pack(pady=(px(12), px(2)))
            link.bind("<Button-1>", lambda e: self.show("Settings"))

            self.flash_lbl = tk.Label(wrap, text="", bg=CARD, fg=TEAL,
                                      font=(FONT, 10))
            self.flash_lbl.pack(pady=(2, 8))
            _sp_bot = tk.Frame(wrap, bg=CARD)
            _sp_bot.pack(expand=True, fill="both")
            wrap.bind("<Configure>", self._home_column_resize)

            # Reference: two rounded pills side by side below the card,
            # equal height, fixed width (never stretched full-width).
            row = tk.Frame(p, bg=BG)
            row.pack(pady=(px(12), 0))
            self.pause_btn = PillBtn(row, "Pause control",
                                     self._toggle_pause, "pause", 300, 56)
            self.pause_btn.pack(side="left", padx=(0, px(14)))
            self.pills.append(self.pause_btn)
            _em = PillBtn(row, "Emergency disconnect", self._emergency,
                          "stop", 340, 56, danger=True)
            _em.pack(side="left"); self.pills.append(_em)
            self.emergency_btn = _em

            self.home_footer = tk.Label(
                p, text="Use over Tailscale only. Never port-forward this "
                        "port to the internet.",
                bg=BG, fg=MUTED, font=(FONT, 9))
            self.home_footer.pack(pady=(10, 0))

        def _home_column_resize(self, event):
            """Change 7: token bar + IP chips are a centred column =
            62% of card width (percentage layout), clamped between
            px(420) and px(820) so it never stretches full width on
            ultrawide and never crops on small windows."""
            col = int(event.width * 0.72)
            col = max(min(px(420), event.width - px(56)),
                      min(col, px(980), event.width - px(56)))
            pad = max(px(28), (event.width - col) // 2)
            if pad == getattr(self, "_home_pad", None):
                return
            self._home_pad = pad
            self.bar.pack_configure(padx=pad)
            self.ip_row.pack_configure(padx=pad)
            for c in getattr(self, "ip_chips", []):
                c.config(width=max(px(140), (col - px(24)) // 2))

        def _draw_wave(self):
            cv = self.wave
            cv.delete("all")
            # purple glow rings + solid purple circle + dark bars
            for r, col in ((59, GLOW_OUT), (50, GLOW_IN)):
                cv.create_oval(px(75 - r), px(61 - r), px(75 + r),
                               px(61 + r), fill=col, outline=col)
            cv.create_oval(px(33), px(19), px(117), px(103),
                           fill=BLUE, outline=BLUE)
            for i, h in enumerate((20, 37, 51, 37, 20)):
                x = px(49 + i * 13)
                cv.create_line(x, px(61 - h // 2), x, px(61 + h // 2),
                               fill=CARD, width=max(3, px(7)),
                               capstyle="round")

        def _bar_tap(self, event):
            # Mic glyph + white circle on the right are the voice control
            # (not built yet); the rest of the bar copies connect info.
            if event.x >= int(self.bar.cget("width")) - px(125):
                self._mic_tap()
            else:
                self._copy_info()

        def _draw_bar(self, token):
            cv = self.bar
            cv.delete("all")
            # Change 3: near-pill bar, circular up button. Change 6:
            # drawn to the canvas's real width; token font shrinks and
            # the hint moves after the measured token (never overlaps,
            # never cropped) on narrow/Linux-font displays.
            w = max(cv.winfo_width(), px(320)); h = px(76)
            rrect(cv, 1, 1, w - 1, h - 1, px(36), fill=CARD,
                  outline=BARBORDER, width=max(2, px(3)))
            rrect(cv, px(4), px(4), w - px(4), h - px(4), px(33),
                  fill=CARD, outline=BORDER, width=1)
            hint = "tap to copy connect info"
            hint_w = tkfont.Font(family=FONT, size=10).measure(hint)
            size = 18
            while size > 11 and (tkfont.Font(family=MONO, size=size,
                                             weight="bold").measure(token)
                                 + hint_w + px(190) > w):
                size -= 1
            token_w = tkfont.Font(family=MONO, size=size,
                                  weight="bold").measure(token)
            cv.create_text(px(30), px(38), text=token, fill=TEXT,
                           anchor="w", font=(MONO, size, "bold"))
            if px(30) + token_w + px(24) + hint_w < w - px(125):
                cv.create_text(px(30) + token_w + px(24), px(39),
                               text=hint, fill=MUTED, anchor="w",
                               font=(FONT, 10))
            mx = w - px(102)
            rrect(cv, mx - px(5), px(24), mx + px(5), px(43), px(5),
                  fill=MUTED, outline=MUTED)
            cv.create_arc(mx - px(10), px(30), mx + px(10), px(51),
                          start=180, extent=180, style="arc",
                          outline=MUTED, width=max(2, px(2)))
            cv.create_line(mx, px(51), mx, px(55), fill=MUTED,
                           width=max(2, px(2)))
            rrect(cv, w - px(66), px(15), w - px(20), px(61), px(23),
                  fill=UPBG, outline=UPBG)
            cv.create_text(w - px(43), px(38), text="\u2191", fill=UPFG,
                           font=(FONT, 17, "bold"))

        # ---------------- Permissions ----------------
        def _permissions(self, tk):
            p = self.pages["Permissions"]
            self._h(tk, p, "Permissions",
                    "Only Device Info is ON by default; every other "
                    "permission is OFF. You decide.")
            box = card(p); box.pack(fill="x")
            self.perm_vars, self.perm_toggles = {}, {}
            rows = [
                ("device", "Device Info + Stats", "Name, OS, CPU, RAM, processes"),
                ("files", "Files", "Approved folder only"),
                ("apps", "App Launch", "Open applications on this PC"),
                ("screen_control", "Screen Control", "Mouse + keyboard control"),
                ("screen_sharing", "Screen Sharing", "Live MJPEG stream /stream + frames"),
                ("clipboard", "Clipboard", "Read / set clipboard text"),
                ("power", "Remote Power", "Shutdown this PC (token still required)"),
            ]
            for i, (key, label, desc) in enumerate(rows):
                if i:
                    tk.Frame(box, bg=BORDER, height=1).pack(fill="x", padx=18)
                r = tk.Frame(box, bg=CARD); r.pack(fill="x", padx=18, pady=10)
                txt = tk.Frame(r, bg=CARD); txt.pack(side="left", fill="x", expand=True)
                tk.Label(txt, text=label, bg=CARD, fg=TEXT,
                         font=(FONT, 11, "bold")).pack(anchor="w")
                tk.Label(txt, text=desc, bg=CARD, fg=MUTED,
                         font=(FONT, 9)).pack(anchor="w")
                v = tk.BooleanVar(value=bool(STATE.cfg["permissions"].get(key)))
                self.perm_vars[key] = v
                t = Toggle(r, v, lambda k=key: self._perm(k))
                t.pack(side="right")
                self.perm_toggles[key] = t

        def _perm(self, key):
            STATE.cfg["permissions"][key] = bool(self.perm_vars[key].get())
            STATE.save()
            STATE.audit("permission.changed", {"permission": key,
                                               "on": STATE.cfg["permissions"][key]})
            ensure_sharing()
            self.refresh()

        # ---------------- Approvals ----------------
        def _approvals(self, tk):
            p = self.pages["Approvals"]
            self._h(tk, p, "Approvals",
                    "Consequential actions wait here for your tap. "
                    "No tap within 10 minutes = denied automatically.")
            # Scrollable list (canvas + scrollbar + mouse wheel) so 10+
            # pending approvals are all reachable, not clipped off-page.
            holder = tk.Frame(p, bg=BG)
            holder.pack(fill="both", expand=True)
            self.appr_canvas = tk.Canvas(holder, bg=BG, bd=0,
                                         highlightthickness=0)
            appr_sb = tk.Scrollbar(holder, orient="vertical",
                                   command=self.appr_canvas.yview,
                                   bg=ACTIVE, troughcolor=RAISED,
                                   activebackground=ACTIVE, bd=0,
                                   highlightthickness=0)
            self.appr_canvas.config(yscrollcommand=appr_sb.set)
            appr_sb.pack(side="right", fill="y")
            self.appr_canvas.pack(side="left", fill="both", expand=True)
            self.appr_box = tk.Frame(self.appr_canvas, bg=BG)
            self._appr_win = self.appr_canvas.create_window(
                (0, 0), window=self.appr_box, anchor="nw")
            self.appr_box.bind(
                "<Configure>",
                lambda e: self.appr_canvas.config(
                    scrollregion=self.appr_canvas.bbox("all")))
            self.appr_canvas.bind(
                "<Configure>",
                lambda e: self.appr_canvas.itemconfig(
                    self._appr_win, width=e.width))

        def _fill_approvals(self):
            import tkinter as tk
            for w in self.appr_box.winfo_children():
                w.destroy()
            for a in STATE.approvals.values():
                _expire_approval(a)  # timeout = deny: card disappears
            pending = [(i, a) for i, a in STATE.approvals.items()
                       if a["status"] == "pending"]
            if not pending:
                c = card(self.appr_box); c.pack(fill="x")
                tk.Label(c, text="✓  Nothing waiting", bg=CARD, fg=TEAL,
                         font=(FONT, 12, "bold")).pack(anchor="w", padx=18, pady=(14, 2))
                tk.Label(c, text="Open app, write file, type and shutdown requests "
                         "will appear here for your approval.",
                         bg=CARD, fg=MUTED, font=(FONT, 10), wraplength=px(620),
                         justify="left").pack(anchor="w", padx=18, pady=(0, 14))
            for aid, ap in pending:
                row = card(self.appr_box); row.pack(fill="x", pady=6)
                tk.Label(row, text="⚠  %s" % ap["tool"], bg=CARD, fg=ORANGE,
                         font=(FONT, 11, "bold")).pack(anchor="w", padx=16, pady=(12, 0))
                tk.Label(row, text=json.dumps(ap["args_summary"]), bg=CARD, fg=MUTED,
                         font=(MONO, 9), wraplength=px(620), justify="left"
                         ).pack(anchor="w", padx=16, pady=(2, 10))
                brow = tk.Frame(row, bg=CARD); brow.pack(anchor="e", padx=12, pady=(0, 12))
                btn(brow, "Deny", lambda i=aid: self._decide(i, "denied"),
                    "danger", 10, 16, 7).pack(side="left", padx=(0, 8))
                btn(brow, "✓ Approve", lambda i=aid: self._decide(i, "approved"),
                    "primary", 10, 16, 7).pack(side="left")
            # Keep the scroll region honest after every refill.
            self.appr_box.update_idletasks()
            self.appr_canvas.config(
                scrollregion=self.appr_canvas.bbox("all"))

        def _decide(self, aid, status):
            ap = STATE.approvals.get(aid)
            if ap:
                _expire_approval(ap)
                if ap["status"] != "pending":
                    self._flash("That approval already expired "
                                "(timeout = denied).")
                else:
                    ap["status"] = status
                    STATE.audit("approval." + status, {"id": aid})
            self._fill_approvals()

        # ---------------- Activity (audit log) ----------------
        def _activity(self, tk):
            p = self.pages["Activity"]
            self._h(tk, p, "Activity",
                    "Every action recorded. Typed text is never logged.")
            box = card(p); box.pack(fill="both", expand=True)
            audit_sb = tk.Scrollbar(box, orient="vertical", bg=RAISED,
                                    troughcolor=CARD, activebackground=ACTIVE,
                                    bd=0, highlightthickness=0)
            audit_sb.pack(side="right", fill="y")
            self.audit_text = tk.Text(box, bg=CARD, fg=TEXT, font=(MONO, 9), bd=0,
                                      padx=14, pady=12, insertbackground=BLUE,
                                      highlightthickness=0, state="disabled",
                                      yscrollcommand=audit_sb.set)
            self.audit_text.pack(side="left", fill="both", expand=True)
            audit_sb.config(command=self.audit_text.yview)
            btn(p, "Refresh", self._fill_audit).pack(anchor="e", pady=10)

        def _fill_audit(self):
            # Change 1 toward v1.3: tail-read only (never whole file),
            # cap rendered lines - Activity tab froze on JD Kali while
            # sharing because every audit event re-read/re-rendered all.
            try:
                with open(AUDIT_PATH, "rb") as f:
                    f.seek(0, 2); size = f.tell()
                    f.seek(max(0, size - 65536))
                    lines = f.read().decode("utf-8", "replace").splitlines()[-50:]
            except Exception:
                lines = ["(no audit entries yet)"]
            # Read-only: only this refill may write, then lock it again.
            self.audit_text.config(state="normal")
            self.audit_text.delete("1.0", "end")
            self.audit_text.insert("end", "\n".join(lines))
            self.audit_text.config(state="disabled")
            self.audit_text.see("end")

        # ---------------- Settings ----------------
        def _settings(self, tk):
            p = self.pages["Settings"]
            self._h(tk, p, "Settings",
                    "Safe defaults. Change only what you understand.")
            box = card(p); box.pack(fill="x")
            self.appr_var = tk.BooleanVar(value=STATE.cfg["approvals_required"])
            self.hf_var = tk.BooleanVar(value=STATE.cfg["hands_free"])
            self.autostart_var = tk.BooleanVar(
                value=bool(STATE.cfg.get("autostart", False)))
            self.settings_toggles = []
            rows = [
                (self.appr_var, "Require my approval",
                 "Recommended — consequential actions wait for you", TEXT,
                 lambda: self._save_settings("approvals")),
                (self.hf_var, "Hands-free mode",
                 "NO approvals — only if you fully trust the AI. "
                 "Turning this ON turns approvals OFF.", ORANGE,
                 lambda: self._save_settings("hands_free")),
                (self.autostart_var, "Start with my computer",
                 "OFF by default. ON = Link To Link opens at login "
                 "and the link starts by itself.", TEXT,
                 self._autostart_changed),
            ]
            for i, (var, label, desc, fg, cmd) in enumerate(rows):
                if i:
                    tk.Frame(box, bg=BORDER, height=1).pack(fill="x", padx=18)
                r = tk.Frame(box, bg=CARD); r.pack(fill="x", padx=18, pady=11)
                txt = tk.Frame(r, bg=CARD); txt.pack(side="left", fill="x", expand=True)
                tk.Label(txt, text=label, bg=CARD, fg=fg,
                         font=(FONT, 11, "bold")).pack(anchor="w")
                tk.Label(txt, text=desc, bg=CARD, fg=MUTED,
                         font=(FONT, 9)).pack(anchor="w")
                t = Toggle(r, var, cmd)
                t.pack(side="right")
                self.settings_toggles.append(t)

            info = card(p); info.pack(fill="x", pady=14)
            bind_row = tk.Frame(info, bg=CARD)
            bind_row.pack(fill="x", padx=18, pady=(14, 4))
            self.bind_lbl = tk.Label(bind_row, text="", bg=CARD, fg=TEXT,
                                     font=(FONT, 10, "bold"),
                                     wraplength=px(460), justify="left")
            self.bind_lbl.pack(side="left", fill="x", expand=True)
            btn(bind_row, "Change bind", self._bind_tap,
                "ghost", 9, 12, 6).pack(side="right")
            tk.Label(info, text="Bind = which network address the link "
                     "listens on. 0.0.0.0 = all interfaces (LAN + "
                     "Tailscale; firewall Private only, never "
                     "port-forward). 127.0.0.1 = this PC only. A "
                     "Tailscale 100.x address = Tailscale only. "
                     "Restart the link after changing.",
                     bg=CARD, fg=MUTED, font=(FONT, 10), wraplength=px(640),
                     justify="left").pack(anchor="w", padx=18, pady=4)
            tk.Label(info, text="Pause blocks everything except device "
                     "info and cancelling a shutdown: screen, files, "
                     "apps, clipboard and shutdown all stop.",
                     bg=CARD, fg=MUTED, font=(FONT, 10), wraplength=px(640),
                     justify="left").pack(anchor="w", padx=18, pady=4)
            tk.Label(info, text="Token: 12 characters from A-Z + 0-9 "
                     "(36 symbols, about 62 bits, made with Python "
                     "secrets). Expires after %s hours, then a new one "
                     "is made automatically. Wrong-token lock is "
                     "per-IP: 5 wrong tries lock only that IP for "
                     "5 minutes." % STATE.cfg["token_ttl_hours"],
                     bg=CARD, fg=MUTED, font=(FONT, 10), wraplength=px(640),
                     justify="left").pack(anchor="w", padx=18, pady=(14, 4))
            tk.Label(info, text="Approved folder:  %s" % STATE.cfg["approved_folder"],
                     bg=CARD, fg=MUTED, font=(MONO, 9)).pack(anchor="w", padx=18, pady=4)
            tk.Label(info, text="Auto-start is OFF by default and only "
                     "happens if you turn on “Start with my computer” above "
                     "(Windows Run key / Linux autostart entry).",
                     bg=CARD, fg=MUTED, font=(FONT, 10), wraplength=px(640),
                     justify="left").pack(anchor="w", padx=18, pady=4)
            tk.Label(info, text="Theme: Light, Dark or Auto (Auto follows "
                     "your OS). Your choice is saved.",
                     bg=CARD, fg=MUTED, font=(FONT, 10), wraplength=px(640),
                     justify="left").pack(anchor="w", padx=18, pady=(4, 14))

        def _save_settings(self, changed=None):
            # Approvals and hands-free are opposites: turning one ON
            # turns the other OFF, and both toggles redraw in sync.
            if changed == "approvals" and self.appr_var.get():
                self.hf_var.set(False)
            elif changed == "hands_free" and self.hf_var.get():
                self.appr_var.set(False)
            STATE.cfg["approvals_required"] = bool(self.appr_var.get())
            STATE.cfg["hands_free"] = bool(self.hf_var.get())
            STATE.save()
            STATE.audit("settings.changed",
                        {"approvals": STATE.cfg["approvals_required"],
                         "hands_free": STATE.cfg["hands_free"]})
            for t in self.settings_toggles:
                t._draw()
            self.refresh()

        def _autostart_changed(self):
            want = bool(self.autostart_var.get())
            try:
                set_autostart(want)
            except Exception as e:
                self.autostart_var.set(not want)   # revert: it did not apply
                for t in self.settings_toggles:
                    t._draw()
                self._flash("Could not change auto-start: %s" % e,
                            error=True)
                return
            STATE.cfg["autostart"] = want
            STATE.save()
            STATE.audit("autostart.changed", {"on": want})
            self._flash("Auto-start %s — Link To Link %s at login."
                        % ("ON" if want else "OFF",
                           "will open and start the link" if want
                           else "will not open by itself"))

        def _bind_text(self):
            return "Bind: %s:%d" % (STATE.cfg["bind"], STATE.cfg["port"])

        def _bind_tap(self):
            """Cycle bind: all interfaces -> this PC only -> Tailscale IP
            (when one is present) -> all interfaces. Saved immediately;
            applies on next link start."""
            options = ["0.0.0.0", "127.0.0.1"]
            for ip in local_ips():
                try:
                    if ipaddress.IPv4Address(ip) in ipaddress.IPv4Network(
                            "100.64.0.0/10"):
                        options.append(ip)
                        break
                except Exception:
                    pass
            cur = STATE.cfg.get("bind", "0.0.0.0")
            nxt = options[(options.index(cur) + 1) % len(options)] \
                if cur in options else options[0]
            STATE.cfg["bind"] = validate_bind(nxt)
            STATE.save()
            STATE.audit("bind.changed", {"bind": STATE.cfg["bind"]})
            if hasattr(self, "bind_lbl"):
                self.bind_lbl.config(text=self._bind_text())
            self._flash("Bind set to %s — restart the link to apply. %s"
                        % (nxt, bind_warning(nxt)))

        # ---------------- actions ----------------
        def _toggle_server(self):
            if STATE.server:
                stop_server()
                self.refresh()
                return
            ok = start_server()
            self.refresh()
            if not ok:
                # Never fail silently (e.g. port already in use).
                self._flash("Could not start Link on port %d: %s "
                            "(is another copy already running?)"
                            % (STATE.cfg["port"],
                               STATE.last_server_error or "unknown error"),
                            error=True)

        def _toggle_pause(self):
            STATE.paused = not STATE.paused
            STATE.audit("control.paused" if STATE.paused else "control.resumed", {})
            ensure_sharing()
            self.refresh()

        def _emergency(self):
            stop_server(emergency=True)
            self.refresh()

        def _copy_info(self):
            self.root.clipboard_clear()
            self.root.clipboard_append(connect_info_text())
            self._flash("Connect info copied ✓ (with X-Bridge-Token header)")

        def _copy_token(self):
            self.root.clipboard_clear()
            self.root.clipboard_append(STATE.cfg["token"])
            self._flash("Token copied ✓")

        def _flash(self, msg, error=False):
            """Show a message on Home AND in the sidebar status (visible
            from every page), then restore the status line. A generation
            counter stops an older timer clearing a newer message."""
            self._flash_gen += 1
            gen = self._flash_gen

            def go():
                if hasattr(self, "flash_lbl"):
                    self.flash_lbl.config(text=msg,
                                          fg=DANGER if error else TEAL)
                self.status.config(text=msg, fg=DANGER if error else TEAL)

                def clear():
                    if gen != self._flash_gen:
                        return
                    if hasattr(self, "flash_lbl"):
                        self.flash_lbl.config(text="")
                    self.refresh()   # restores the sidebar status line
                self.root.after(4000 if error else 3000, clear)
            try:
                self.root.after(0, go)
            except Exception:
                pass

        # ---------------- visible control: rainbow border + tap ripple
        _RAINBOW = ("#ff3b30", "#ff9500", "#ffcc00", "#34c759",
                    "#0a84ff", "#bf5af2")

        def _make_clickthrough(self, win):
            """Overlay windows (rainbow border, tap ripple) must NEVER
            intercept a click or steal focus. On Windows set
            WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_LAYERED on
            the frame HWND via SetWindowLongPtr, so clicks pass
            straight through to the app underneath and the window
            can never become foreground. Without this, the ripple
            (spawned at the exact click point) ate YouTube thumbnail
            clicks and foreground flipped to Link To Link itself
            (JD live test 2026-12-24). Linux: no-op (X11 overrideredirect
            strips are 4px; ripple is post-click and brief)."""
            if not IS_WINDOWS:
                return
            try:
                win.update_idletasks()
                u = ctypes.windll.user32
                hwnd = u.GetParent(win.winfo_id()) or win.winfo_id()
                GWL_EXSTYLE = -20
                WS_EX_TRANSPARENT = 0x00000020
                WS_EX_LAYERED = 0x00080000
                WS_EX_NOACTIVATE = 0x08000000
                get = getattr(u, "GetWindowLongPtrW", u.GetWindowLongW)
                setl = getattr(u, "SetWindowLongPtrW", u.SetWindowLongW)
                style = get(hwnd, GWL_EXSTYLE)
                setl(hwnd, GWL_EXSTYLE, style | WS_EX_TRANSPARENT
                     | WS_EX_NOACTIVATE | WS_EX_LAYERED)
            except Exception:
                pass

        def _update_border(self, on):
            """Rainbow border around the screen edges while AI control is
            live (server running + Screen Control/Sharing ON + not
            paused), like the original. Four thin always-on-top strips;
            colours cycle. Honest limit: on some Linux/Wayland setups
            the strips may sit under full-screen apps."""
            import tkinter as tk
            if on and not self._border_wins:
                sw = self.root.winfo_screenwidth()
                sh = self.root.winfo_screenheight()
                t = 4  # strip thickness px
                geoms = ("%dx%d+0+0" % (sw, t),
                         "%dx%d+0+%d" % (sw, t, sh - t),
                         "%dx%d+0+0" % (t, sh),
                         "%dx%d+%d+0" % (t, sh, sw - t))
                for g in geoms:
                    w = tk.Toplevel(self.root)
                    w.overrideredirect(True)
                    w.attributes("-topmost", True)
                    w.geometry(g)
                    w.configure(bg=self._RAINBOW[0])
                    self._make_clickthrough(w)
                    self._border_wins.append(w)
                self._border_on = True
                self._border_cycle()
            elif not on and self._border_wins:
                self._border_on = False
                for w in self._border_wins:
                    try:
                        w.destroy()
                    except Exception:
                        pass
                self._border_wins = []

        def _border_cycle(self):
            if not self._border_on or not self._border_wins:
                return
            self._border_step += 1
            for i, w in enumerate(self._border_wins):
                try:
                    # Colour only. Re-asserting -topmost/lift() every
                    # 160ms raised our own windows and stole focus
                    # from the controlled app (foreground flipped to
                    # Link To Link mid-click). Topmost is set once
                    # at creation; click-through keeps it harmless.
                    w.configure(bg=self._RAINBOW[
                        (self._border_step + i) % len(self._RAINBOW)])
                except Exception:
                    pass
            try:
                self.root.after(160, self._border_cycle)
            except Exception:
                pass

        def show_tap_ripple(self, x, y):
            """Flash an expanding ring where the AI just tapped/clicked.
            Called from the server thread via notify_tap(); all Tk work
            is marshalled onto the UI thread with root.after."""
            try:
                self.root.after(0, lambda: self._ripple(x, y))
            except Exception:
                pass

        def _ripple(self, x, y):
            import tkinter as tk
            sw = self.root.winfo_screenwidth()
            sh = self.root.winfo_screenheight()
            px, py = int(max(0.0, min(1.0, x)) * sw), \
                int(max(0.0, min(1.0, y)) * sh)
            size = 92
            win = tk.Toplevel(self.root)
            win.overrideredirect(True)
            win.attributes("-topmost", True)
            key = "#010101"  # transparent on Windows
            win.configure(bg=key)
            try:
                win.attributes("-transparentcolor", key)
            except Exception:
                try:
                    win.attributes("-alpha", 0.9)
                except Exception:
                    pass
            win.geometry("%dx%d+%d+%d" % (size, size, px - size // 2,
                                          py - size // 2))
            cv = tk.Canvas(win, width=size, height=size, bg=key,
                           highlightthickness=0, bd=0)
            cv.pack()
            self._make_clickthrough(win)
            self._ripples.append(win)

            def draw(step=0):
                if step > 5:
                    try:
                        win.destroy()
                    except Exception:
                        pass
                    if win in self._ripples:
                        self._ripples.remove(win)
                    return
                cv.delete("all")
                r = 8 + step * 7
                c = size // 2
                colour = self._RAINBOW[step % len(self._RAINBOW)]
                cv.create_oval(c - r, c - r, c + r, c + r,
                               outline=colour, width=3)
                cv.create_oval(c - 3, c - 3, c + 3, c + 3,
                               fill=colour, outline=colour)
                try:
                    self.root.after(70, lambda: draw(step + 1))
                except Exception:
                    pass
            draw()

        # ---------------- refresh / callbacks ----------------
        def _draw_ip_chips(self, ips=None):
            """Change 6: chips redraw to real width on resize only -
            NOT a full refresh (that would toggle the border state)."""
            if ips is None:
                ips = local_ips()
            for i, c in enumerate(getattr(self, "ip_chips", [])):
                c.delete("all")
                txt = ("http://%s:%d" % (ips[i], STATE.cfg["port"])
                       if i < len(ips) else "\u2014")
                _cw = max(c.winfo_width(), px(160))
                rrect(c, 1, 1, _cw - 1, px(39), px(19), fill=RAISED,
                      outline=BORDER, width=1)
                c.create_oval(px(16), px(16), px(23), px(23),
                              fill=BLUE, outline=BLUE)
                _sz = 9
                while _sz > 7 and tkfont.Font(
                        family=MONO, size=_sz).measure(txt) > _cw - px(44):
                    _sz -= 1
                c.create_text(px(32), px(20), text=txt, fill=MUTED,
                              anchor="w", font=(MONO, _sz))

        def refresh(self):
            def go():
                running = STATE.server is not None
                control_on = running and (
                    STATE.cfg["permissions"].get("screen_control")
                    or STATE.cfg["permissions"].get("screen_sharing"))

                # Home hero
                self._draw_bar(STATE.cfg["token"])
                ips = local_ips()
                addrs = "   ·   ".join("http://%s:%d" % (ip, STATE.cfg["port"])
                                       for ip in ips)
                self.addr_lbl.config(text=addrs or "no network address found")
                self._draw_ip_chips(ips)
                if STATE.paused:
                    self.subtitle.config(
                        text="Control is paused — tap Resume when you are ready.")
                elif running:
                    self.subtitle.config(
                        text="Link is live — give Bunty this token over Tailscale.")
                else:
                    self.subtitle.config(
                        text="Start the link, then give Bunty this token over Tailscale.")
                self.start_chip.set_text("Stop Link" if running
                                         else "Start Link")
                self.pause_btn.set_text(
                    "Resume control" if STATE.paused else "Pause control",
                    "resume" if STATE.paused else "pause")
                self.top_pause_btn.set_text("Resume" if STATE.paused else "Pause")

                # Top bar: center pill + teal mode text
                cv = self.top_pill
                cv.delete("all")
                state = "paused" if STATE.paused else ("live" if running else "ready")
                _label = "\u25b2  Link To Link \u2014 %s" % state
                _pw = (tkfont.Font(family=FONT, size=10, weight="bold")
                       .measure(_label) + px(76))
                if _pw != int(cv.cget("width")):
                    cv.config(width=_pw)
                rrect(cv, 1, 1, _pw - 1, px(39), px(19), fill=RAISED, outline=BORDER, width=1)
                cv.create_text(px(22), px(20), text=_label,
                               fill=TEXT, anchor="w", font=(FONT, 10, "bold"))
                _mx = _pw - px(28)
                cv.create_oval(_mx - px(16), px(5), _mx + px(17), px(38), fill=MICBG, outline=MICBG)
                rrect(cv, _mx - px(3), px(11), _mx + px(4), px(24), px(3), fill=MICFG, outline=MICFG)
                cv.create_arc(_mx - px(7), px(15), _mx + px(8), px(30), start=180, extent=180,
                              style="arc", outline=MICFG, width=2)
                cv.create_line(_mx, px(30), _mx, px(33), fill=MICFG, width=2)
                hands_free = STATE.cfg["hands_free"] or \
                    not STATE.cfg["approvals_required"]
                self.mode_lbl.config(text="Hands-free" if hands_free
                                     else "Approvals on")
                self._draw_hf_toggle()

                # Sidebar status line
                self.status.config(
                    text="%s · port %d · %s" % (BUILD_LABEL, STATE.cfg["port"],
                                                 "LIVE" if running else "stopped"),
                    fg=TEAL if running else MUTED)

                # Keep toggles in sync with config (e.g. after emergency).
                for key, var in self.perm_vars.items():
                    var.set(bool(STATE.cfg["permissions"].get(key)))
                    self.perm_toggles[key]._draw()
                self.appr_var.set(bool(STATE.cfg["approvals_required"]))
                self.hf_var.set(bool(STATE.cfg["hands_free"]))
                self.autostart_var.set(bool(STATE.cfg.get("autostart")))
                for t in self.settings_toggles:
                    t._draw()

                if hasattr(self, "bind_lbl"):
                    self.bind_lbl.config(text=self._bind_text())
                # Visible control indicator (change 9: no floating bar):
                # rainbow border while control is live and not paused,
                # plus the tap ripple where the AI clicks/taps.
                self._update_border(bool(control_on and not STATE.paused))
            try:
                self.root.after(0, go)
            except Exception:
                pass

        def on_audit(self, entry):
            # Coalesce: at most one Activity refresh per 700ms, and
            # only when Activity is the visible page.
            try:
                if getattr(self, "_audit_pending", False):
                    return
                self._audit_pending = True
                def go():
                    self._audit_pending = False
                    if getattr(self, "current_page", None) == "Activity":
                        self._fill_audit()
                self.root.after(700, go)
            except Exception:
                self._audit_pending = False

        def on_approval(self, aid):
            try:
                self.root.after(0, lambda: (self.root.deiconify(),
                                            self.show("Approvals"),
                                            self.root.lift()))
            except Exception:
                pass

    ui = UI(root)
    STATE.ui = ui
    STATE.save()
    slog("UI opened on %s" % platform.system())
    # The link auto-starts on launch ONLY when JD turned auto-start ON
    # in Settings. Otherwise the app opens stopped, waiting for Start Link.
    if STATE.cfg.get("autostart"):
        if start_server():
            ui.refresh()
            ui._flash("Auto-start is ON — link is LIVE on port %d."
                      % STATE.cfg["port"])
        else:
            ui.refresh()
            ui._flash("Auto-start: could not start Link on port %d: %s"
                      % (STATE.cfg["port"],
                         STATE.last_server_error or "unknown error"),
                      error=True)
    root.mainloop()

def main():
    # v1.2: silence event sounds for this process and every child.
    os.environ.setdefault("CANBERRA_DRIVER", "null")
    os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
    if "--bind" in sys.argv:
        i = sys.argv.index("--bind")
        try:
            STATE.cfg["bind"] = validate_bind(sys.argv[i + 1])
        except Exception as e:
            print("Bad --bind value: %s" % e)
            return 2
    slog("%s %s starting on %s (python %s)" % (APP_NAME, BUILD_LABEL, platform.system(),
                                                platform.python_version()))
    if IS_WINDOWS:
        slog("DPI awareness: %s (screen coords are physical pixels)"
             % (DPI_AWARENESS or "none - Windows may virtualize at >100% scaling"))
    slog("Bind: %s:%d - %s" % (STATE.cfg["bind"], STATE.cfg["port"],
                               bind_warning(STATE.cfg["bind"])))
    os.makedirs(STATE.cfg["approved_folder"], exist_ok=True)
    STATE.save()
    if "--headless" in sys.argv:
        if not start_server():
            return 1
        print("Link To Link headless on %s:%d. Token is in "
              "link2link_config.json (not printed)."
              % (STATE.cfg["bind"], STATE.cfg["port"]))
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            stop_server()
        return 0
    try:
        run_ui()
    except Exception:
        slog("UI failed:\n" + traceback.format_exc())
        print("UI could not open. On Linux install Tk: sudo apt install python3-tk")
        print("Or run headless: python3 link2link.py --headless")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Comprehensive backend audit for Link To Link (link2link.py, pre-UI section).

Run under Xvfb:  xvfb-run -a -s "-screen 0 1280x800x24" python3 tests/audit_backend.py

Safety: every `shutdown` command is intercepted by a mock and NEVER executed.
Config/log/audit/approved-folder are redirected to a temp dir and cleaned up.
Exit code 1 if any check FAILs. UNAVAIL = optional OS tool missing in this VM
(xdotool/scrot/xclip/wmctrl/xrandr), reported separately from failures.
"""
import base64
import http.client as http_client
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import link2link as m  # noqa: E402

RESULTS = []


def record(name, status, detail=""):
    RESULTS.append((name, status, str(detail)[:220]))
    print("%-7s %-46s %s" % (status, name, str(detail)[:160]), flush=True)


def check(name, cond, detail=""):
    record(name, "PASS" if cond else "FAIL", detail)
    return bool(cond)


def unavail(name, detail):
    record(name, "UNAVAIL", detail)


# ------------------------------------------------------------------ setup
TMP = tempfile.mkdtemp(prefix="l2l-audit-")
m.CONFIG_PATH = os.path.join(TMP, "config.json")
m.LOG_PATH = os.path.join(TMP, "startup.log")
m.AUDIT_PATH = os.path.join(TMP, "audit.jsonl")
APPROVED = os.path.join(TMP, "approved")
os.makedirs(APPROVED)

# Intercept shutdown: record, never execute.
SHUTDOWN_CALLS = []
_real_run = m.run


def guarded_run(cmd, timeout=10):
    if cmd and os.path.basename(str(cmd[0])).startswith("shutdown"):
        SHUTDOWN_CALLS.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, "", "")
    return _real_run(cmd, timeout=timeout)


m.run = guarded_run

# Free port
_s = socket.socket(); _s.bind(("127.0.0.1", 0)); PORT = _s.getsockname()[1]; _s.close()

ST = m.STATE
ST.cfg.update({"token": "TEST-TOKEN-0001", "token_created": int(time.time()),
               "token_ttl_hours": 24, "port": PORT, "bind": "127.0.0.1",
               "approved_folder": APPROVED, "approvals_required": True,
               "hands_free": False})
ST.cfg["permissions"] = dict(m.DEFAULT_CONFIG["permissions"])
ST.paused = False
ST.failures.clear(); ST.approvals.clear()
TOKEN = ST.cfg["token"]
BASE = "http://127.0.0.1:%d" % PORT

DESKTOP_DIR = os.path.expanduser("~/.local/share/applications")
DESKTOP_FILES = []
TK_ROOT = None


def http(method, path, payload=None, tok=TOKEN, raw=None, headers=None):
    data = raw if raw is not None else (
        json.dumps(payload).encode() if payload is not None else None)
    req = urllib.request.Request(BASE + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    if tok is not None:
        req.add_header("X-Bridge-Token", tok)
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            body = r.read()
            try:
                return r.status, json.loads(body or b"{}")
            except Exception:
                return r.status, {"_raw": body[:200]}
    except urllib.error.HTTPError as e:
        body = e.read()
        try:
            return e.code, json.loads(body or b"{}")
        except Exception:
            return e.code, {"_raw": body[:200]}
    except Exception as e:
        return 0, {"error": "%s: %s" % (type(e).__name__, e)}


def call(name, args=None, **kw):
    payload = {"name": name, "arguments": args or {}}
    if "approval_id" in kw:
        payload["approval_id"] = kw.pop("approval_id")
    return http("POST", "/tools/call", payload, **kw)


def approve(aid):
    ST.approvals[aid]["status"] = "approved"


def deny(aid):
    ST.approvals[aid]["status"] = "denied"


def approved_call(name, args):
    """Full 202 -> approve -> re-call flow. Returns (code, body)."""
    code, body = call(name, args)
    if code != 202:
        return code, body
    approve(body["approval_id"])
    return call(name, args, approval_id=body["approval_id"])


def result_of(body):
    return body.get("result", {}) if isinstance(body, dict) else {}


try:
    # ---------------------------------------------------------- unit: defaults
    saved_cfg_path = m.CONFIG_PATH
    m.CONFIG_PATH = os.path.join(TMP, "nonexistent.json")
    fresh = m.State()
    m.CONFIG_PATH = saved_cfg_path
    check("defaults: only device permission ON",
          fresh.cfg["permissions"] == {"device": True, "files": False,
          "apps": False, "screen_control": False, "screen_sharing": False,
          "clipboard": False, "power": False}, fresh.cfg["permissions"])
    check("defaults: approvals on, hands-free/autostart off",
          fresh.cfg["approvals_required"] and not fresh.cfg["hands_free"]
          and not fresh.cfg["autostart"])
    check("token format XXXX-XXXX-XXXX",
          re.fullmatch(r"[A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]{4}", m.new_token()))
    for _ in range(5):
        fresh.note_failure("1.2.3.4")
    check("rate-limit unit: 5 failures locks", fresh.rate_limited("1.2.3.4"))
    fresh.cfg["token_created"] = int(time.time()) - 25 * 3600
    check("token expiry unit: 25h > 24h TTL", fresh.token_expired())
    old_tok = fresh.cfg["token"]; fresh.regenerate_token("unit")
    check("regenerate unit: token changes, not expired",
          fresh.cfg["token"] != old_tok and not fresh.token_expired())
    ST.save()
    check("config save: file written, mode 600",
          os.path.exists(m.CONFIG_PATH)
          and (os.stat(m.CONFIG_PATH).st_mode & 0o777) == 0o600,
          oct(os.stat(m.CONFIG_PATH).st_mode & 0o777))

    check("server starts", m.start_server())
    time.sleep(0.3)

    # ---------------------------------------------------------- endpoints/auth
    code, body = http("GET", "/health", tok=None)
    check("GET /health no-auth 200", code == 200 and body.get("ok"), (code, body))
    code, _ = http("GET", "/tools", tok=None)
    check("GET /tools no token 401", code == 401, code)
    code, _ = http("GET", "/tools", tok="WRONG-TOKEN")
    check("GET /tools wrong token 401", code == 401, code)
    ST.failures.clear()
    code, body = http("GET", "/tools")
    names = [t["name"] for t in body.get("tools", [])]
    check("GET /tools 200, 36 tools incl frame_config+parse",
          code == 200 and len(names) == 36 and "screen.parse" in names and "screen.frame_config" in names,
          (code, len(names)))
    check("new desktop tools listed (frame_region/tap/long_press/swipe/"
          "back/home/type_fast)",
          all(n in names for n in ("screen.frame_region", "screen.tap",
              "screen.long_press", "screen.swipe", "screen.back",
              "screen.home", "screen.type_fast")), names)
    tf = [t for t in body.get("tools", []) if t["name"] == "screen.type_fast"]
    check("screen.type_fast approvalRequired in /tools",
          bool(tf) and tf[0].get("approvalRequired") is True, tf)
    check("tools list matches TOOLS table",
          names == [t[0] for t in m.TOOLS])
    code, _ = http("GET", "/tools?x=1")
    check("GET /tools?query 200", code == 200, code)
    code, _ = http("GET", "/nope")
    check("GET unknown path 404", code == 404, code)
    code, _ = http("GET", "/approvals/deadbeef")
    check("GET /approvals/<unknown> 404", code == 404, code)
    code, _ = http("POST", "/nope", {"name": "device.info", "arguments": {}})
    check("POST unknown path 404", code == 404, code)
    code, _ = http("POST", "/tools/call", raw=b"{bad json")
    check("POST bad JSON 400", code == 400, code)
    code, body = http("POST", "/tools/call",
                      {"name": "device.info", "arguments": [1, 2]})
    check("POST arguments not object 400", code == 400, (code, body))
    code, body = call("no.such.tool")
    check("unknown tool 400", code == 400, (code, body))
    # non-ASCII token must 401, not crash the handler
    try:
        sk = socket.create_connection(("127.0.0.1", PORT), timeout=5)
        sk.sendall("GET /tools HTTP/1.1\r\nHost: x\r\nX-Bridge-Token: "
                   .encode() + "tökén-üñïcode".encode("utf-8") + b"\r\n\r\n")
        first = sk.recv(200).decode("latin1").splitlines()[0]
        sk.close()
        check("non-ASCII token 401 (no crash)", "401" in first, first)
    except Exception as e:
        check("non-ASCII token 401 (no crash)", False, e)
    ST.failures.clear()
    # oversized Content-Length must be rejected, not hang
    try:
        sk = socket.create_connection(("127.0.0.1", PORT), timeout=5)
        sk.sendall(("POST /tools/call HTTP/1.1\r\nHost: x\r\n"
                    "X-Bridge-Token: %s\r\nContent-Length: 99999999\r\n\r\n"
                    % TOKEN).encode())
        sk.settimeout(5)
        first = sk.recv(200).decode("latin1").splitlines()[0]
        sk.close()
        check("oversized Content-Length 413", "413" in first, first)
    except Exception as e:
        check("oversized Content-Length 413", False, e)

    # ---------------------------------------------- permission defaults (403)
    for tool, args in [("files.list", {}), ("apps.list", {}),
                       ("windows.list", {}), ("clipboard.get", {}),
                       ("screen.size", {}), ("screen.screenshot", {}),
                       ("screen.frame", {}), ("screen.frame_config", {}),
                       ("files.write", {"name": "x.txt", "content": "x"}),
                       ("apps.open", {"name": "x"}),
                       ("clipboard.set", {"text": "x"}),
                       ("screen.type", {"text": "x"}),
                       ("screen.frame_region",
                        {"x": 0.1, "y": 0.1, "w": 0.5, "h": 0.5}),
                       ("screen.tap", {"x": 0.5, "y": 0.5}),
                       ("screen.long_press", {"x": 0.5, "y": 0.5}),
                       ("screen.swipe", {"x1": 0.2, "y1": 0.2,
                                         "x2": 0.8, "y2": 0.8}),
                       ("screen.back", {}), ("screen.home", {}),
                       ("screen.type_fast", {"text": "x"}),
                       ("device.shutdown", {"delaySeconds": 60}),
                       ("device.shutdown_cancel", {})]:
        code, body = call(tool, args)
        check("default OFF 403: %s" % tool, code == 403, (code, body))
    check("shutdown never invoked while power OFF", not SHUTDOWN_CALLS,
          SHUTDOWN_CALLS)
    code, _ = http("GET", "/stream")
    check("GET /stream sharing OFF 403", code == 403, code)
    code, _ = http("GET", "/stream", tok="WRONG")
    check("GET /stream wrong token 401", code == 401, code)
    ST.failures.clear()

    # ---------------------------------------------------------- enable perms
    for k in ST.cfg["permissions"]:
        if k != "power":
            ST.cfg["permissions"][k] = True

    # device.*
    code, body = call("device.info")
    r = result_of(body)
    check("device.info", code == 200 and r.get("agent") == "Link To Link"
          and r.get("cpuCount") and r.get("ramTotalGB"), (code, r))
    code, body = call("device.stats")
    r = result_of(body)
    check("device.stats (ram/disk/load/battery key)",
          code == 200 and r.get("diskTotalGB") and "batteryPercent" in r,
          (code, r))
    code, body = call("device.processes", {"limit": 5})
    r = result_of(body)
    check("device.processes limit=5",
          code == 200 and 0 < len(r.get("processes", [])) <= 5, (code, r))
    code, body = call("device.processes", {"limit": "abc"})
    check("device.processes bad limit 400", code == 400, (code, body))

    # shutdown gating: power ON but approval required -> 202, never executed
    ST.cfg["permissions"]["power"] = True
    code, body = call("device.shutdown", {"delaySeconds": 60})
    check("device.shutdown approval gate 202", code == 202, (code, body))
    check("shutdown not invoked before approval", not SHUTDOWN_CALLS)
    if code == 202:
        deny(body["approval_id"])
        code2, _ = call("device.shutdown", {"delaySeconds": 60},
                        approval_id=body["approval_id"])
        check("device.shutdown denied -> 403, not executed",
              code2 == 403 and not SHUTDOWN_CALLS, code2)
    # shutdown/cancel dispatch unit-level with mock (never real)
    try:
        r = m.dispatch("device.shutdown", {"delaySeconds": 30})
        expect_sec = 30 if m.IS_WINDOWS else 60
        check("device.shutdown dispatch (mocked cmd, honest delay)",
              SHUTDOWN_CALLS and r.get("shutdownInSec") == expect_sec,
              (r, SHUTDOWN_CALLS))
    except Exception as e:
        check("device.shutdown dispatch (mocked)", False, e)
    SHUTDOWN_CALLS.clear()
    code, body = call("device.shutdown_cancel")
    check("device.shutdown_cancel (mocked cmd)",
          code == 200 and result_of(body).get("cancelled") is True
          and SHUTDOWN_CALLS, (code, body, SHUTDOWN_CALLS))
    SHUTDOWN_CALLS.clear()
    ST.cfg["permissions"]["power"] = False

    # files.*
    code, body = call("files.write", {"name": "hello.txt", "content": "hi JD"})
    check("files.write approval 202 first", code == 202, (code, body))
    aid = body.get("approval_id")
    code2, body2 = http("GET", "/approvals/%s" % aid)
    check("approval poll pending", code2 == 200
          and body2.get("status") == "pending", (code2, body2))
    check("file not written before approval",
          not os.path.exists(os.path.join(APPROVED, "hello.txt")))
    approve(aid)
    code, body = call("files.write", {"name": "hello.txt", "content": "hi JD"},
                      approval_id=aid)
    check("files.write after approve executes", code == 200
          and result_of(body).get("written") == "hello.txt", (code, body))
    code, body = call("files.list")
    check("files.list shows hello.txt", code == 200 and any(
        f["name"] == "hello.txt" for f in result_of(body).get("files", [])),
        (code, body))
    code, body = call("files.read", {"name": "hello.txt"})
    check("files.read content", code == 200
          and result_of(body).get("content") == "hi JD", (code, body))
    blob = base64.b64encode(b"\x00\x01binary").decode()
    code, body = approved_call("files.upload",
                               {"name": "bin.dat", "base64": blob})
    check("files.upload approval+execute", code == 200
          and result_of(body).get("bytes") == 8, (code, body))
    # traversal: must be blocked (403/400), never read/write outside
    outside = os.path.join(TMP, "secret.txt")
    open(outside, "w").write("SECRET")
    for nm, tool, args in [
            ("read ../secret.txt", "files.read", {"name": "../secret.txt"}),
            ("read abs path", "files.read", {"name": outside}),
            ("write ../evil.txt", "files.write",
             {"name": "../evil.txt", "content": "x"}),
            ("upload ../evil2", "files.upload",
             {"name": "../evil2", "base64": blob})]:
        ST.cfg["hands_free"] = True  # bypass approval: test the path guard itself
        code, body = call(tool, args)
        ST.cfg["hands_free"] = False
        check("traversal blocked: %s" % nm, code in (400, 403)
              and "SECRET" not in json.dumps(body), (code, body))
    check("no file escaped approved folder",
          not os.path.exists(os.path.join(TMP, "evil.txt"))
          and not os.path.exists(os.path.join(TMP, "evil2")))
    # symlink inside approved -> outside must be blocked
    try:
        os.symlink(outside, os.path.join(APPROVED, "link.txt"))
        code, body = call("files.read", {"name": "link.txt"})
        check("symlink escape blocked", code in (400, 403)
              and "SECRET" not in json.dumps(body), (code, body))
    except OSError as e:
        unavail("symlink escape blocked", e)
    # broken symlink must not crash files.list
    try:
        os.symlink(os.path.join(TMP, "gone"), os.path.join(APPROVED, "broken"))
    except OSError:
        pass
    code, body = call("files.list")
    check("files.list survives broken symlink", code == 200, (code, body))
    code, body = call("files.read", {"name": "missing.txt"})
    check("files.read missing 400/404", code in (400, 404), (code, body))
    code, body = call("files.read", {})
    check("files.read no name 400", code == 400, (code, body))
    os.makedirs(os.path.join(APPROVED, "subdir"), exist_ok=True)
    code, body = call("files.read", {"name": "subdir"})
    check("files.read directory 400", code == 400, (code, body))
    ST.cfg["hands_free"] = True
    code, body = call("files.upload", {"name": "bad.bin", "base64": "!!!"})
    check("files.upload invalid base64 400", code == 400, (code, body))
    try:
        m.dispatch("files.upload", {"name": "big.bin", "base64":
                   base64.b64encode(b"x" * (10 * 1024 * 1024 + 1)).decode()})
        check("files.upload >10MB rejected", False, "no error")
    except Exception as e:
        check("files.upload >10MB rejected", True, e)
    open(os.path.join(APPROVED, "big.txt"), "w").write("y" * (1024 * 1024 + 1))
    code, body = call("files.read", {"name": "big.txt"})
    check("files.read >1MB rejected", code == 400, (code, body))
    ST.cfg["hands_free"] = False

    # approval binding / deny / reuse
    code, body = call("files.write", {"name": "bound.txt", "content": "A"})
    aid = body.get("approval_id"); approve(aid)
    code, body = call("files.write", {"name": "bound.txt", "content": "CHANGED"},
                      approval_id=aid)
    check("approval bound to exact args (changed args blocked)",
          code in (202, 403)
          and not os.path.exists(os.path.join(APPROVED, "bound.txt")),
          (code, body))
    code, body = call("files.write", {"name": "deny.txt", "content": "x"})
    aid = body.get("approval_id"); deny(aid)
    code, body = call("files.write", {"name": "deny.txt", "content": "x"},
                      approval_id=aid)
    check("denied approval -> 403, file not written", code == 403
          and not os.path.exists(os.path.join(APPROVED, "deny.txt")),
          (code, body))
    code, body = call("files.write", {"name": "once.txt", "content": "1"})
    once_aid = body.get("approval_id")
    code2, body2 = call("files.write", {"name": "once.txt", "content": "1"},
                        approval_id=once_aid)
    check("pending re-call returns same approval id",
          code2 == 202 and body2.get("approval_id") == once_aid, (code2, body2))
    approve(once_aid)
    code, body = call("files.write", {"name": "once.txt", "content": "1"},
                      approval_id=once_aid)
    check("approved write once.txt", code == 200, (code, body))
    code, body = call("files.write", {"name": "once.txt", "content": "2"},
                      approval_id=once_aid)
    check("used approval cannot be replayed", code == 403
          and open(os.path.join(APPROVED, "once.txt")).read() == "1",
          (code, body))
    # hands-free + approvals-off execute directly
    ST.cfg["hands_free"] = True
    code, body = call("files.write", {"name": "hf.txt", "content": "hf"})
    check("hands-free: no approval needed", code == 200, (code, body))
    ST.cfg["hands_free"] = False
    ST.cfg["approvals_required"] = False
    code, body = call("files.write", {"name": "na.txt", "content": "na"})
    check("approvals_required=False: direct execute", code == 200, (code, body))
    ST.cfg["approvals_required"] = True

    # apps.*
    os.makedirs(DESKTOP_DIR, exist_ok=True)
    for fname, content in [
            ("l2l-audit-true.desktop",
             "[Desktop Entry]\nType=Application\nName=L2LAuditTrue\n"
             "Exec=/bin/true\n"),
            ("l2l-audit-actions.desktop",
             "[Desktop Entry]\nType=Application\nName=L2LAuditActions\n"
             "Exec=/bin/true main\n\n[Desktop Action extra]\n"
             "Name=Extra\nExec=/bin/false extra\n"),
            ("l2l-audit-hidden.desktop",
             "[Desktop Entry]\nType=Application\nName=L2LAuditHidden\n"
             "Exec=/bin/true\nNoDisplay=true\n")]:
        p = os.path.join(DESKTOP_DIR, fname)
        open(p, "w").write(content); DESKTOP_FILES.append(p)
    code, body = call("apps.list")
    apps = result_of(body).get("apps", [])
    check("apps.list finds test app", code == 200 and any(
        a["name"] == "L2LAuditTrue" for a in apps), (code, len(apps)))
    check("apps.list excludes NoDisplay apps", not any(
        a["name"] == "L2LAuditHidden" for a in apps),
        [a["name"] for a in apps if "L2L" in a["name"]])
    act = [a for a in apps if a["name"] == "L2LAuditActions"]
    check("apps.list ignores [Desktop Action] Exec",
          bool(act) and act[0].get("argv") == ["/bin/true", "main"], act)
    code, body = approved_call("apps.open", {"name": "L2LAuditTrue"})
    check("apps.open /bin/true via approval", code == 200
          and result_of(body).get("launched") == "L2LAuditTrue", (code, body))
    code, body = approved_call("apps.open", {"name": "NoSuchAppXYZ"})
    check("apps.open unknown app error", code in (400, 404, 500), (code, body))

    # X window for screenshot content
    try:
        import tkinter as tk
        TK_ROOT = tk.Tk(); TK_ROOT.title("L2L Audit Window")
        TK_ROOT.geometry("640x400+50+50")
        tk.Label(TK_ROOT, text="Link To Link audit", font=("Sans", 24)).pack()
        TK_ROOT.update(); time.sleep(0.3); TK_ROOT.update()
    except Exception as e:
        record("tkinter test window", "UNAVAIL", e)

    have_xdotool = bool(shutil.which("xdotool"))
    have_wm = bool(shutil.which("wmctrl") or have_xdotool)
    have_clip = bool(shutil.which("xclip") or shutil.which("xsel"))
    have_size = bool(have_xdotool or shutil.which("xrandr"))

    # windows.*
    code, body = call("windows.list")
    if have_wm:
        check("windows.list", code == 200, (code, body))
    else:
        unavail("windows.list", "wmctrl/xdotool missing: %s" % body.get("error"))
        check("windows.list missing-tool error is clear",
              code == 500 and "Install" in body.get("error", ""), (code, body))
    code, body = call("windows.focus", {"title": "L2L Audit Window"})
    if have_wm:
        check("windows.focus", code == 200, (code, body))
    else:
        unavail("windows.focus", "wmctrl/xdotool missing: %s" % body.get("error"))

    # clipboard.*
    code, body = call("clipboard.set", {"text": "l2l-clip-test"})
    check("clipboard.set approval gate 202", code == 202, (code, body))
    if code == 202:
        approve(body["approval_id"])
        code, body = call("clipboard.set", {"text": "l2l-clip-test"},
                          approval_id=body["approval_id"])
    if have_clip:
        check("clipboard.set executes", code == 200, (code, body))
        code, body = call("clipboard.get")
        check("clipboard.get round-trip", code == 200 and
              result_of(body).get("text") == "l2l-clip-test", (code, body))
    else:
        unavail("clipboard.set/get", "xclip/xsel missing: %s" % body.get("error"))
        check("clipboard missing-tool error is clear",
              code == 500 and "xclip" in body.get("error", ""), (code, body))

    # screen size / screenshot / frame / frame_config / stream
    code, body = call("screen.size")
    if have_size:
        check("screen.size", code == 200 and result_of(body).get("width"),
              (code, body))
    else:
        unavail("screen.size", "xdotool/xrandr missing: %s" % body.get("error"))
    code, body = call("screen.screenshot", {"maxWidth": 800, "quality": 60})
    r = result_of(body)
    img_ok = False
    if code == 200 and r.get("base64"):
        raw = base64.b64decode(r["base64"])
        img_ok = raw[:2] == b"\xff\xd8" or raw[:8] == b"\x89PNG\r\n\x1a\n"
    check("screen.screenshot image bytes", code == 200 and img_ok
          and r.get("width"), (code, {k: r.get(k) for k in
          ("format", "width", "height", "captureMs")}, body.get("error")))
    code, body = call("screen.screenshot", {"maxWidth": "abc"})
    check("screen.screenshot bad maxWidth 400", code == 400, (code, body))
    code, body = call("screen.frame_config",
                      {"maxWidth": 1024, "quality": 50, "fps": 2})
    r = result_of(body)
    check("screen.frame_config set", code == 200
          and r.get("maxWidth") == 1024 and r.get("quality") == 50
          and r.get("fpsTarget") == 2, (code, r))
    code, body = call("screen.frame_config", {"maxWidth": 99999, "fps": 0})
    r = result_of(body)
    check("screen.frame_config clamps (1920 max, fps>=1)",
          code == 200 and r.get("maxWidth") == 1920 and r.get("fpsTarget") == 1,
          (code, r))
    call("screen.frame_config", {"maxWidth": 1024, "quality": 50, "fps": 2})
    code, body = call("screen.frame")
    r = result_of(body)
    check("screen.frame live frame", code == 200 and r.get("base64")
          and "ageMs" in r and "fps" in r,
          (code, {k: r.get(k) for k in ("format", "width", "ageMs", "fps")},
           body.get("error")))
    code, body = call("screen.frame", {"maxWidth": 640, "quality": 40})
    check("screen.frame other width fresh capture", code == 200
          and result_of(body).get("width") == 640, (code, body.get("error")))
    # frame_region: quarter-screen crop, upscaled (1280x800 Xvfb -> crop
    # 640x400 -> 2x = 1280x800). Needs a decoder (PIL here, else ffmpeg).
    have_decoder = False
    try:
        import PIL  # noqa: F401
        have_decoder = True
    except Exception:
        have_decoder = bool(shutil.which("ffmpeg"))
    code, body = call("screen.frame_region",
                      {"x": 0.25, "y": 0.25, "w": 0.5, "h": 0.5})
    r = result_of(body)
    if have_decoder:
        raw = base64.b64decode(r["base64"]) if r.get("base64") else b""
        check("screen.frame_region crop zoom JPEG, upscaled",
              code == 200 and raw[:2] == b"\xff\xd8"
              and r.get("width") == min(r.get("sourceWidth", 0), 1920)
              and r.get("scale") == 2.0
              and r.get("region", {}).get("w") == 0.5,
              (code, {k: r.get(k) for k in
               ("format", "width", "height", "scale", "sourceWidth")},
               body.get("error")))
        code, body = call("screen.frame_region",
                          {"x": 0, "y": 0, "w": 0.5, "h": 0.5,
                           "maxWidth": 320})
        check("screen.frame_region maxWidth caps output",
              code == 200 and result_of(body).get("width") == 320,
              (code, result_of(body).get("width"), body.get("error")))
    else:
        unavail("screen.frame_region", "no PIL/ffmpeg: %s" % body.get("error"))
        check("screen.frame_region no-decoder error is clear",
              code == 500 and "Pillow" in body.get("error", ""),
              (code, body))
    code, body = call("screen.frame_region",
                      {"x": 0.1, "y": 0.1, "w": 0, "h": 0.5})
    check("screen.frame_region w=0 rejected 400", code == 400, (code, body))
    code, body = call("screen.frame_region", {"x": 0.1, "y": 0.1})
    check("screen.frame_region missing w/h 400", code == 400, (code, body))
    # /stream 200 MJPEG first frame
    try:
        conn = http_client.HTTPConnection("127.0.0.1", PORT, timeout=10)
        conn.request("GET", "/stream", headers={"X-Bridge-Token": TOKEN})
        resp = conn.getresponse()
        chunk = resp.read(4096)
        check("GET /stream 200 MJPEG frame", resp.status == 200
              and b"--frame" in chunk
              and (b"\xff\xd8" in chunk or b"\x89PNG" in chunk),
              (resp.status, resp.getheader("Content-Type"), len(chunk)))
        resp.close(); conn.close()
    except Exception as e:
        check("GET /stream 200 MJPEG frame", False, e)

    time.sleep(2.2)
    code, body = call("screen.frame_config", {})
    check("screen.frame_config fpsActual > 0 while sharing",
          code == 200 and result_of(body).get("fpsActual", 0) >= 1,
          (code, result_of(body)))
    # screen input tools
    def input_tool(name, args, approval=False):
        if approval:
            code, body = approved_call(name, args)
        else:
            code, body = call(name, args)
        if have_xdotool:
            check(name, code == 200, (code, body))
        else:
            unavail(name, "xdotool missing: %s" % body.get("error"))
            check(name + " missing-tool error clear",
                  code == 500 and "xdotool" in body.get("error", ""),
                  (code, body))
        return code, body

    input_tool("screen.cursor_move", {"x": 0.5, "y": 0.5})
    input_tool("screen.click", {"x": 0.5, "y": 0.5})
    input_tool("screen.click_verify", {"x": 0.5, "y": 0.5})
    input_tool("screen.scroll", {"x": 0.5, "y": 0.5, "dy": -3})
    code, body = call("screen.type", {"text": "hello"})
    check("screen.type approval gate 202", code == 202, (code, body))
    if code == 202:
        approve(body["approval_id"])
        code, body = call("screen.type", {"text": "hello"},
                          approval_id=body["approval_id"])
        if have_xdotool:
            check("screen.type executes", code == 200, (code, body))
        else:
            unavail("screen.type executes", body.get("error"))
    code, body = call("screen.paste_text", {"text": "paste-me"})
    check("screen.paste_text approval gate 202", code == 202, (code, body))
    if code == 202:
        approve(body["approval_id"])
        code, body = call("screen.paste_text", {"text": "paste-me"},
                          approval_id=body["approval_id"])
        if have_xdotool and have_clip:
            check("screen.paste_text executes", code == 200, (code, body))
        else:
            unavail("screen.paste_text executes",
                    "xdotool/xclip missing: %s" % body.get("error"))
    code, body = call("screen.type_fast", {"text": "fast-paste"})
    check("screen.type_fast approval gate 202", code == 202, (code, body))
    if code == 202:
        approve(body["approval_id"])
        code, body = call("screen.type_fast", {"text": "fast-paste"},
                          approval_id=body["approval_id"])
        if have_xdotool and have_clip:
            check("screen.type_fast executes (paste alias)", code == 200
                  and result_of(body).get("pastedChars") == 10, (code, body))
        else:
            unavail("screen.type_fast executes",
                    "xdotool/xclip missing: %s" % body.get("error"))
    input_tool("screen.key", {"key": "ctrl+l"})
    input_tool("screen.tap", {"x": 0.5, "y": 0.5})
    input_tool("screen.long_press", {"x": 0.5, "y": 0.5, "durationMs": 100})
    input_tool("screen.swipe", {"x1": 0.2, "y1": 0.2, "x2": 0.8, "y2": 0.8,
                                "durationMs": 100})
    input_tool("screen.back", {})
    input_tool("screen.home", {})
    # actions: wait-only works anywhere; type step must need approval
    code, body = call("screen.actions", {"steps": [{"do": "wait", "seconds": 0.1}]})
    check("screen.actions wait step", code == 200
          and result_of(body).get("steps", [{}])[0].get("ok"), (code, body))
    code, body = call("screen.actions",
                      {"steps": [{"do": "type", "text": "sneaky"}]})
    check("screen.actions type step needs approval (no bypass)",
          code == 202, (code, body))
    if code == 202:
        deny(body["approval_id"])
    code, body = call("screen.actions",
                      {"steps": [{"do": "paste", "text": "sneaky"}]})
    check("screen.actions paste step needs approval (no bypass)",
          code == 202, (code, body))
    if code == 202:
        deny(body["approval_id"])
    # new step types: execute with xdotool, else per-step clear error
    for step in ({"do": "tap", "x": 0.5, "y": 0.5},
                 {"do": "long_press", "x": 0.5, "y": 0.5, "durationMs": 100},
                 {"do": "swipe", "x1": 0.2, "y1": 0.2, "x2": 0.8,
                  "y2": 0.8, "durationMs": 100}):
        code, body = call("screen.actions", {"steps": [step]})
        st = result_of(body).get("steps", [{}])[0]
        if have_xdotool:
            check("screen.actions %s step" % step["do"],
                  code == 200 and st.get("ok"), (code, body))
        else:
            unavail("screen.actions %s step" % step["do"],
                    "xdotool missing: %s" % st.get("error"))
            check("screen.actions %s step error clear" % step["do"],
                  code == 200 and st.get("ok") is False
                  and "xdotool" in st.get("error", ""), (code, body))
    code, body = call("screen.actions", {"steps": [{"do": "bogus"}]})
    check("screen.actions unknown step reported", code == 200
          and result_of(body).get("steps", [{}])[0].get("ok") is False,
          (code, body))
    code, body = call("screen.actions", {"steps": "notalist"})
    check("screen.actions bad steps 400", code == 400, (code, body))

    # key-name mapping + scroll dy=0 (unit, mocked xdotool)
    # Only xdotool is mocked: the sharing loop captures concurrently
    # through run(), and mocking ffmpeg there returned exit-0/empty,
    # marking the capture tool dead probe-once and cascading into
    # stream-slot + screenshot failures later in the suite.
    captured = []
    real_need, real_run2 = m.need, m.run
    m.need = lambda tool, hint: tool

    def mock_run(cmd, timeout=10):
        if cmd and cmd[0] == "xdotool":
            captured.append(list(cmd))
            return subprocess.CompletedProcess(cmd, 0, "", "")
        return real_run2(cmd, timeout=timeout)
    m.run = mock_run
    try:
        for combo, expect in [("pageup", "Prior"), ("pagedown", "Next"),
                              ("backspace", "BackSpace"), ("delete", "Delete"),
                              ("up", "Up"), ("enter", "Return"),
                              ("esc", "Escape"), ("ctrl+l", "ctrl+l"),
                              ("alt+tab", "alt+Tab"), ("f5", "F5"),
                              ("alt+left", "alt+Left"),  # screen.back
                              ("win+d", "super+d")]:     # screen.home
            captured.clear(); m.press_key(combo)
            check("key map %s -> %s" % (combo, expect),
                  captured and captured[0][-1] == expect, captured)
        captured.clear()
        # mouse_scroll needs screen_size; stub it
        real_ss = m.screen_size; m.screen_size = lambda: (1280, 800, 1)
        try:
            m.mouse_scroll(0.5, 0.5, 0)
            clicks = [c for c in captured if "click" in c]
            check("scroll dy=0 is a no-op (no click)", not clicks, captured)
        finally:
            m.screen_size = real_ss
        # long_press / swipe command sequences (mocked xdotool)
        m.screen_size = lambda: (1280, 800, 1)
        try:
            captured.clear()
            r = m.mouse_long_press(0.5, 0.5, 50)
            captured[:] = [c for c in captured if c and c[0] == "xdotool"]
            verbs = [c[1] for c in captured]
            check("long_press: move, mousedown, mouseup",
                  verbs == ["mousemove", "mousedown", "mouseup"]
                  and r["durationMs"] == 50, captured)
            captured.clear()
            r = m.mouse_swipe(0.25, 0.25, 0.75, 0.75, 80)
            # xdotool verbs only: a frame capture may interleave
            captured[:] = [c for c in captured if c and c[0] == "xdotool"]
            verbs = [c[1] for c in captured]
            check("swipe: mousedown, drag moves, mouseup at target",
                  verbs[0] == "mousemove" and verbs[1] == "mousedown"
                  and verbs[-1] == "mouseup"
                  and captured[-2][2:] == ["960", "600"]
                  and r["to"]["pixelX"] == 960, captured)
            check("durationMs clamped to 50..10000",
                  m._duration_ms(1, 600) == 50
                  and m._duration_ms(999999, 600) == 10000
                  and m._duration_ms(None, 600) == 600)
        finally:
            m.screen_size = real_ss
        # xdotool failure must surface, not fake success
        m.run = lambda cmd, timeout=10: (
            subprocess.CompletedProcess(cmd, 1, "", "boom")
            if cmd and cmd[0] == "xdotool"
            else real_run2(cmd, timeout=timeout))
        try:
            m.press_key("enter")
            check("xdotool failure raises", False, "no error")
        except Exception as e:
            check("xdotool failure raises", True, e)
    finally:
        m.need, m.run = real_need, real_run2

    # --- DPI awareness (change 8): JD panel 1920x1080 @150% scaling ---
    # Fake user32/shcore prove the fallback chain + context value without
    # Windows. normalized_to_pixel proves 0..1 maps onto PHYSICAL pixels.
    class _FakeFn:
        def __init__(self, ret): self.ret, self.calls = ret, []
        def __call__(self, *a): self.calls.append(a); return self.ret
    class _FakeDLL:
        pass
    saved_dpi = (m.DPI_AWARENESS, m._DPI_ATTEMPTED)
    try:
        u = _FakeDLL(); u.SetProcessDpiAwarenessContext = _FakeFn(1)
        check("dpi: per-monitor-v2 first choice",
              m.enable_dpi_awareness(user32=u, is_windows=True)
              == "per-monitor-v2")
        arg = u.SetProcessDpiAwarenessContext.calls[0][0]
        check("dpi: context value is -4 (PerMonitorV2)",
              m.ctypes.cast(arg, m.ctypes.c_void_p).value
              == m.ctypes.c_void_p(-4).value, arg)
        u2 = _FakeDLL(); u2.SetProcessDpiAwarenessContext = _FakeFn(0)
        sh = _FakeDLL(); sh.SetProcessDpiAwareness = _FakeFn(0)
        check("dpi: falls back to shcore per-monitor",
              m.enable_dpi_awareness(user32=u2, shcore=sh, is_windows=True)
              == "per-monitor"
              and sh.SetProcessDpiAwareness.calls[0][0] == 2)
        u3 = _FakeDLL(); u3.SetProcessDpiAwarenessContext = _FakeFn(0)
        u3.SetProcessDPIAware = _FakeFn(1)
        sh3 = _FakeDLL(); sh3.SetProcessDpiAwareness = _FakeFn(-2147024809)
        check("dpi: falls back to legacy SetProcessDPIAware",
              m.enable_dpi_awareness(user32=u3, shcore=sh3, is_windows=True)
              == "system")
        u4 = _FakeDLL()  # no DPI functions at all (very old Windows)
        check("dpi: missing APIs -> None, never raises",
              m.enable_dpi_awareness(user32=u4, shcore=_FakeDLL(),
                                     is_windows=True) is None)
        check("dpi: non-Windows is a no-op",
              m.enable_dpi_awareness(is_windows=False) is None)
        src = open(os.path.join(ROOT, "link2link.py"),
                   encoding="utf-8").read()
        check("dpi: enabled at import, before Tk creation",
              src.index("enable_dpi_awareness()")
              < src.index("root = tk.Tk()"))
    finally:
        m.DPI_AWARENESS, m._DPI_ATTEMPTED = saved_dpi
    check("coords: centre of 1920x1080 physical",
          m.normalized_to_pixel(0.5, 0.5, 1920, 1080) == (960, 540))
    check("coords: 2/3 point no longer lands at logical edge",
          m.normalized_to_pixel(2/3, 2/3, 1920, 1080) == (1280, 720))
    check("coords: corners clamp inside screen",
          m.normalized_to_pixel(0, 0, 1920, 1080) == (0, 0)
          and m.normalized_to_pixel(1, 1, 1920, 1080) == (1919, 1079)
          and m.normalized_to_pixel(5, -1, 1920, 1080) == (1919, 0))
    # mouse_move must use the same physical size screen_size() reports
    real_ss2, real_move, real_need2 = m.screen_size, m._move_px, m.need
    moved = []
    m.need = lambda tool, hint: tool
    m.screen_size = lambda: (1920, 1080, 1)
    m._move_px = lambda px, py: moved.append((px, py))
    try:
        r = m.mouse_move(0.5, 0.5)
        check("coords: mouse_move physical pixel + report agree",
              moved == [(960, 540)]
              and (r["pixelX"], r["pixelY"]) == (960, 540), (moved, r))
    finally:
        m.screen_size, m._move_px, m.need = real_ss2, real_move, real_need2

    # frame_region with no working decoder: clear error, never a crash
    real_cap, real_pil, real_ff = (m.capture_screen, m._crop_upscale_pil,
                                   m._crop_upscale_ffmpeg)
    m.capture_screen = lambda max_width=1280, quality=65: (b"junk", "jpeg",
                                                           1280, 800)
    m._crop_upscale_pil = lambda *a: None
    m._crop_upscale_ffmpeg = lambda *a: None
    try:
        m.frame_region(0.1, 0.1, 0.5, 0.5)
        check("frame_region no decoder -> clear error", False, "no error")
    except RuntimeError as e:
        check("frame_region no decoder -> clear error",
              "Pillow" in str(e) and "ffmpeg" in str(e), e)
    except Exception as e:
        check("frame_region no decoder -> clear error", False,
              "%s: %s" % (type(e).__name__, e))
    finally:
        m.capture_screen = real_cap
        m._crop_upscale_pil, m._crop_upscale_ffmpeg = real_pil, real_ff
    try:
        m.frame_region(0.1, 0.1, -0.5, 0.5)
        check("frame_region negative w rejected", False, "no error")
    except ValueError:
        check("frame_region negative w rejected", True)

    # audit.recent (+ malformed line resilience)
    code, body = call("audit.recent", {"limit": 10})
    check("audit.recent entries", code == 200
          and len(result_of(body).get("entries", [])) > 0, (code, body))
    with open(m.AUDIT_PATH, "a") as f:
        f.write("NOT JSON\n")
    code, body = call("audit.recent", {"limit": 10})
    check("audit.recent survives malformed line", code == 200, (code, body))

    # Pause
    ST.paused = True
    for tool, args in [("screen.size", {}), ("screen.screenshot", {}),
                       ("screen.frame", {}), ("screen.cursor_move",
                        {"x": 0.1, "y": 0.1}), ("windows.list", {}),
                       ("windows.focus", {"title": "x"}),
                       ("screen.frame_region",
                        {"x": 0.1, "y": 0.1, "w": 0.5, "h": 0.5}),
                       ("screen.tap", {"x": 0.5, "y": 0.5}),
                       ("screen.long_press", {"x": 0.5, "y": 0.5}),
                       ("screen.swipe", {"x1": 0.2, "y1": 0.2,
                                         "x2": 0.8, "y2": 0.8}),
                       ("screen.back", {}), ("screen.home", {}),
                       ("screen.type_fast", {"text": "x"}),
                       ("screen.actions", {"steps": [{"do": "tap",
                                                       "x": 0.5, "y": 0.5}]})]:
        code, body = call(tool, args)
        check("paused blocks %s" % tool, code == 403, (code, body))
    code, _ = http("GET", "/stream")
    check("paused blocks /stream 403", code == 403, code)
    code, body = call("device.info")
    check("paused still allows device.info", code == 200, code)
    ST.paused = False
    code, body = call("device.info")
    check("resume works", code == 200, code)

    # sharing OFF -> frame/stream 403
    ST.cfg["permissions"]["screen_sharing"] = False
    code, body = call("screen.frame")
    check("sharing OFF: screen.frame 403", code == 403, (code, body))
    code, body = call("screen.frame_region",
                      {"x": 0.1, "y": 0.1, "w": 0.5, "h": 0.5})
    check("sharing OFF: screen.frame_region 403", code == 403, (code, body))
    code, _ = http("GET", "/stream")
    check("sharing OFF: /stream 403", code == 403, code)
    ST.cfg["permissions"]["screen_sharing"] = True
    time.sleep(0.5)  # let sharing loop wind down/up cleanly

    # auth: success clears failure count; rate limit locks after 5
    ST.failures.clear()
    for _ in range(4):
        http("GET", "/tools", tok="WRONG")
    code, _ = http("GET", "/tools")
    check("4 wrong then correct still 200", code == 200, code)
    for _ in range(4):
        http("GET", "/tools", tok="WRONG")
    code, _ = http("GET", "/tools")
    check("success cleared failures (4+4 wrong, correct 200)",
          code == 200, code)
    ST.failures.clear()
    codes = [http("GET", "/tools", tok="WRONG")[0] for _ in range(5)]
    code, _ = http("GET", "/tools")
    check("rate limit: 5 wrong -> correct token 429",
          codes == [401] * 5 and code == 429, (codes, code))
    ST.failures.clear()
    code, _ = http("GET", "/tools")
    check("rate limit reset (unit) -> 200", code == 200, code)

    # token expiry over HTTP: old token 401, new token issued
    ST.cfg["token_created"] = int(time.time()) - 25 * 3600
    code, _ = http("GET", "/tools", tok=TOKEN)
    new_token = ST.cfg["token"]
    check("expired token 401 + regenerated", code == 401
          and new_token != TOKEN, (code, new_token != TOKEN))
    TOKEN = new_token
    code, _ = http("GET", "/tools", tok=TOKEN)
    check("regenerated token works", code == 200, code)
    ST.failures.clear()
    # manual regenerate
    ST.regenerate_token("audit-test")
    code, _ = http("GET", "/tools", tok=TOKEN)
    check("manual regenerate: old token 401", code == 401, code)
    TOKEN = ST.cfg["token"]; ST.failures.clear()
    code, _ = http("GET", "/tools", tok=TOKEN)
    check("manual regenerate: new token 200", code == 200, code)

    # ------------------------------------------ change 7: review fixes
    TOKEN = ST.cfg["token"]  # token was regenerated above; refresh defaults
    http.__defaults__ = (None, TOKEN, None, None)
    ST.failures.clear()
    # Token alphabet / entropy documented in code constants
    check("token alphabet A-Z0-9 (36), 12 chars, ~62 bits",
          m.TOKEN_ALPHABET == "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
          and len(m.TOKEN_ALPHABET) == 36 and m.TOKEN_LENGTH == 12
          and m.TOKEN_ENTROPY_BITS == 62)
    # Bind validation / warning
    check("bind validate: 0.0.0.0 / 127.0.0.1 / tailscale IP ok",
          m.validate_bind("0.0.0.0") == "0.0.0.0"
          and m.validate_bind("127.0.0.1") == "127.0.0.1"
          and m.validate_bind("100.64.1.2") == "100.64.1.2")
    for bad_bind in ("999.1.1.1", "example.com", "", "0.0.0.0/0"):
        try:
            m.validate_bind(bad_bind)
            check("bind validate rejects %r" % bad_bind, False)
        except ValueError:
            check("bind validate rejects %r" % bad_bind, True)
    check("bind warning: 0.0.0.0 says LAN+Tailscale, never port-forward",
          "LAN + Tailscale" in m.bind_warning("0.0.0.0")
          and "NEVER port-forward" in m.bind_warning("0.0.0.0"))
    check("bind warning: 127.0.0.1 says this PC only",
          "this PC only" in m.bind_warning("127.0.0.1"))
    # Per-IP rate limit (not global)
    ST.failures.clear()
    for _ in range(5):
        ST.note_failure("9.9.9.9")
    check("rate limit is per-IP: attacker IP locked, other IP free",
          ST.rate_limited("9.9.9.9") and not ST.rate_limited("8.8.8.8"))
    ST.failures.clear()
    # Pause gates files/apps/clipboard/shutdown too, before any approval
    ST.cfg["permissions"]["power"] = True
    ST.paused = True
    appr_before = len(ST.approvals)
    for tool, args in [("files.list", {}),
                       ("files.read", {"name": "hello.txt"}),
                       ("files.write", {"name": "p.txt", "content": "x"}),
                       ("files.upload", {"name": "p.bin", "base64": blob}),
                       ("apps.list", {}), ("apps.open", {"name": "x"}),
                       ("clipboard.get", {}),
                       ("clipboard.set", {"text": "x"}),
                       ("device.shutdown", {"delaySeconds": 60})]:
        code, body = call(tool, args)
        check("paused blocks %s" % tool, code == 403, (code, body))
    check("paused: no approval cards created, shutdown never invoked",
          len(ST.approvals) == appr_before and not SHUTDOWN_CALLS)
    code, body = call("device.shutdown_cancel")
    check("paused still allows shutdown_cancel (safety cancel)",
          code == 200 and result_of(body).get("cancelled") is True,
          (code, body))
    SHUTDOWN_CALLS.clear()
    code, _ = call("audit.recent", {"limit": 5})
    check("paused still allows audit.recent", code == 200, code)
    ST.paused = False
    ST.cfg["permissions"]["power"] = False
    # Approval timeout defaults to DENY (pending and approved-but-unused)
    code, body = call("files.write",
                      {"name": "timeout.txt", "content": "x"})
    aid = body.get("approval_id")
    ST.approvals[aid]["ts"] = int(time.time()) - m.APPROVAL_TTL_SEC - 1
    code2, body2 = http("GET", "/approvals/%s" % aid)
    check("approval timeout: poll shows expired",
          code2 == 200 and body2.get("status") == "expired", (code2, body2))
    code, body = call("files.write",
                      {"name": "timeout.txt", "content": "x"},
                      approval_id=aid)
    check("approval timeout = denied: recall 403, file not written",
          code == 403 and "timeout = denied" in body.get("error", "")
          and not os.path.exists(os.path.join(APPROVED, "timeout.txt")),
          (code, body))
    code, body = call("files.write",
                      {"name": "timeout2.txt", "content": "x"})
    aid = body.get("approval_id"); approve(aid)
    ST.approvals[aid]["ts"] = int(time.time()) - m.APPROVAL_TTL_SEC - 1
    code, body = call("files.write",
                      {"name": "timeout2.txt", "content": "x"},
                      approval_id=aid)
    check("approved-but-stale approval also expires (403, not written)",
          code == 403
          and not os.path.exists(os.path.join(APPROVED, "timeout2.txt")),
          (code, body))
    # Redaction: typed/clipboard/file secrets never in audit/log/recent
    secret = "L2L-SECRET-typed-9f3k"
    ST.cfg["hands_free"] = True
    call("screen.type", {"text": secret})
    call("clipboard.set", {"text": secret + "-clip"})
    call("screen.paste_text", {"text": secret + "-paste"})
    call("screen.actions", {"steps": [{"do": "type", "text": secret}]})
    code, body = call("files.write",
                      {"name": "secret-note.txt", "content": secret})
    check("redaction setup: secret file write executed", code == 200,
          (code, body))
    ST.cfg["hands_free"] = False
    audit_text = open(m.AUDIT_PATH, encoding="utf-8").read()
    log_text = ""
    if os.path.exists(m.LOG_PATH):
        log_text = open(m.LOG_PATH, encoding="utf-8").read()
    check("typed/clipboard/file secret absent from audit log file",
          secret not in audit_text)
    check("typed/clipboard/file secret absent from startup log",
          secret not in log_text)
    code, body = call("audit.recent", {"limit": 200})
    check("typed/clipboard/file secret absent from audit.recent",
          code == 200 and secret not in json.dumps(body), code)
    red = m.redact_detail({"tool": "screen.type", "text": secret,
                           "steps": [{"do": "paste", "text": secret}],
                           "token": secret, "ok": True})
    check("redact_detail: nested text/token redacted, other keys kept",
          secret not in json.dumps(red) and red["ok"] is True
          and "redacted" in red["text"], red)
    with open(m.AUDIT_PATH, "a", encoding="utf-8") as f:
        f.write(json.dumps({"ts": 1, "event": "legacy",
                            "detail": {"text": secret}}) + "\n")
    code, body = call("audit.recent", {"limit": 5})
    check("audit.recent redacts even a legacy log line on read",
          code == 200 and secret not in json.dumps(body), code)
    # Overwrite rules + write/upload size caps
    ST.cfg["hands_free"] = True
    code, body = call("files.write",
                      {"name": "hello.txt", "content": "REPLACED"})
    check("files.write refuses silent overwrite, old content kept",
          code == 400 and "overwrite" in body.get("error", "")
          and open(os.path.join(APPROVED, "hello.txt")).read() == "hi JD",
          (code, body))
    code, body = call("files.write",
                      {"name": "hello.txt", "content": "REPLACED",
                       "overwrite": True})
    check("files.write overwrite:true replaces, reports overwritten",
          code == 200 and result_of(body).get("overwritten") is True
          and open(os.path.join(APPROVED, "hello.txt")).read() == "REPLACED",
          (code, body))
    code, body = call("files.upload", {"name": "bin.dat", "base64": blob})
    check("files.upload refuses silent overwrite", code == 400, (code, body))
    code, body = call("files.upload",
                      {"name": "bin.dat", "base64": blob,
                       "overwrite": True})
    check("files.upload overwrite:true replaces",
          code == 200 and result_of(body).get("overwritten") is True,
          (code, body))
    ST.cfg["hands_free"] = False
    try:
        m.dispatch("files.write", {"name": "big-write.txt",
                                   "content": "y" * (1024 * 1024 + 1)})
        check("files.write >1MiB rejected", False, "no error")
    except ValueError as e:
        check("files.write >1MiB rejected", "1MiB" in str(e), e)
    try:
        m.dispatch("files.write", {"name": "nonstr.txt", "content": 123})
        check("files.write non-text content rejected", False, "no error")
    except ValueError:
        check("files.write non-text content rejected", True)
    try:
        m.dispatch("files.upload",
                   {"name": "huge.bin",
                    "base64": "A" * ((10 * 1024 * 1024 * 4 // 3) + 2048)})
        check("files.upload oversized base64 rejected pre-decode",
              False, "no error")
    except ValueError as e:
        check("files.upload oversized base64 rejected pre-decode",
              "10MiB" in str(e), e)
    # apps.open command-injection guard
    for evil in ("x; rm -rf /", "$(reboot)", "a|b", "a&&b", "`id`",
                 "../evil", "-rf", "a/b", "a\\b", ""):
        try:
            m.validate_app_request(evil)
            check("apps.open rejects name %r" % evil, False)
        except ValueError:
            check("apps.open rejects name %r" % evil, True)
    for evil_target in ({"name": "S", "path": "/bin/sh",
                         "argv": ["/bin/sh", "-c", "id"]},
                        {"name": "S", "path": "/bin/true",
                         "argv": ["/bin/true", ";id"]},
                        {"name": "S", "path": "/bin/true",
                         "argv": ["/bin/true", "$(id)"]}):
        try:
            m.validate_launch_target(evil_target)
            check("apps.open refuses shell target %s"
                  % evil_target["argv"], False)
        except PermissionError:
            check("apps.open refuses shell target %s"
                  % evil_target["argv"], True)
    check("apps.open allows plain argv target",
          m.validate_launch_target(
              {"name": "T", "path": "/bin/true",
               "argv": ["/bin/true"]})["name"] == "T")
    for fname, content in [
            ("l2l-audit-dup1.desktop",
             "[Desktop Entry]\nType=Application\nName=L2LDupOne\n"
             "Exec=/bin/true\n"),
            ("l2l-audit-dup2.desktop",
             "[Desktop Entry]\nType=Application\nName=L2LDupTwo\n"
             "Exec=/bin/true\n"),
            ("l2l-audit-shell.desktop",
             "[Desktop Entry]\nType=Application\nName=L2LShellApp\n"
             "Exec=/bin/sh -c id\n")]:
        pth = os.path.join(DESKTOP_DIR, fname)
        open(pth, "w").write(content); DESKTOP_FILES.append(pth)
    code, body = approved_call("apps.open", {"name": "L2LDup"})
    check("apps.open ambiguous substring refused (exact name needed)",
          code == 400 and "matches" in body.get("error", ""), (code, body))
    code, body = approved_call("apps.open", {"name": "L2LShellApp"})
    check("apps.open refuses .desktop shell launcher (403)",
          code == 403 and "shell" in body.get("error", ""), (code, body))
    code, body = approved_call("apps.open", {"name": "x;id"})
    check("apps.open injection name refused after approval (400)",
          code == 400, (code, body))
    # Stream client + fps caps
    code, body = call("screen.frame_config", {"fps": 99})
    r = result_of(body)
    _cap = 15 if os.name == "nt" else 2  # Linux cap 2fps (change 1)
    check("frame_config fps capped (15 Win / 2 Linux), caps reported",
          code == 200 and r.get("fpsTarget") == _cap
          and r.get("fpsCap") == _cap and r.get("maxStreamClients") == 2,
          (code, r))
    call("screen.frame_config", {"fps": 2})
    for _ in range(60):  # earlier /stream client must release its slot
        if ST.stream_clients == 0:
            break
        time.sleep(0.25)
    check("stream slot free before cap test", ST.stream_clients == 0,
          ST.stream_clients)
    conns = []
    try:
        for i in range(2):
            c = http_client.HTTPConnection("127.0.0.1", PORT, timeout=10)
            c.request("GET", "/stream",
                      headers={"X-Bridge-Token": ST.cfg["token"]})
            resp = c.getresponse(); resp.read(2048)
            conns.append((c, resp))
            check("stream client %d of 2 accepted" % (i + 1),
                  resp.status == 200, resp.status)
        code, body = http("GET", "/stream", tok=ST.cfg["token"])
        check("stream client 3 refused 429 (max 2)",
              code == 429 and "max 2" in body.get("error", ""),
              (code, body))
    finally:
        for c, resp in conns:
            resp.close(); c.close()
    for _ in range(30):
        if ST.stream_clients == 0:
            break
        time.sleep(0.2)
    check("stream slots released after disconnect",
          ST.stream_clients == 0, ST.stream_clients)
    # Full input schemas in /tools + MCP parity
    code, body = http("GET", "/tools", tok=ST.cfg["token"])
    tools = body.get("tools", [])
    check("/tools: every tool has full inputSchema object",
          code == 200 and len(tools) == 36 and all(
              t.get("inputSchema", {}).get("type") == "object"
              and "properties" in t["inputSchema"] for t in tools))
    by_name = {t["name"]: t for t in tools}
    check("/tools schemas: required fields real (write/click/open)",
          by_name["files.write"]["inputSchema"].get("required")
          == ["name", "content"]
          and by_name["screen.click"]["inputSchema"].get("required")
          == ["x", "y"]
          and by_name["apps.open"]["inputSchema"].get("required")
          == ["name"]
          and "overwrite" in
          by_name["files.upload"]["inputSchema"]["properties"])
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "link2link_mcp", os.path.join(ROOT, "mcp", "link2link_mcp.py"))
    mcp = importlib.util.module_from_spec(spec); spec.loader.exec_module(mcp)
    check("MCP wrapper: 36 tools, schemas identical to agent",
          len(mcp.TOOLS) == 36 and all(
              mcp.TOOLS[i]["inputSchema"]
              == m.TOOL_SCHEMAS[[t[0] for t in m.TOOLS][i]]
              and mcp.AGENT_NAME[mcp.TOOLS[i]["name"]]
              == [t[0] for t in m.TOOLS][i] for i in range(36)))
    # One exact permissions-default statement everywhere (current-facing)
    exact = "Only Device Info is ON by default; every other permission is OFF"
    for rel in ("README.md", "SECURITY.md", "CONTRIBUTING.md",
                os.path.join("docs", "index.html"),
                os.path.join("android", "README.md"),
                os.path.join("desktop", "README.md"),
                os.path.join("mcp", "README.md"), "link2link.py"):
        text = open(os.path.join(ROOT, rel), encoding="utf-8").read()
        flat = " ".join(text.split()).replace('" "', "")
        check("exact default statement in %s" % rel, exact in flat)
    src = open(os.path.join(ROOT, "link2link.py"), encoding="utf-8").read()
    check("honest voice/Gemini + update messages (not faked)",
          "Voice / Gemini chat is not built yet" in src
          and "no update server yet" in src
          and "rainbow" in src.lower() and "show_tap_ripple" in src)

    # --- change 4 speed: width alias, actions+screenshot, keep-alive
    ST.cfg["permissions"]["screen_control"] = True
    ST.cfg["permissions"]["screen_sharing"] = True
    code, body = call("screen.frame_config", {"width": 960, "quality": 50, "fps": 15})
    check("frame_config width alias honored (960)", code == 200
          and body["result"]["maxWidth"] == 960
          and body["result"]["fpsTarget"] == (15 if os.name == "nt" else 2), (code, body))
    code, body = call("screen.screenshot", {"width": 640, "quality": 50})
    r = body.get("result", {})
    check("screenshot width alias honored (<=640)", code == 200
          and r.get("width", 9999) <= 640 and r.get("bytes", 0) > 0, r.get("width"))
    code, body = call("screen.actions",
                      {"steps": [{"do": "wait", "ms": 10}],
                       "screenshot": True, "width": 640, "quality": 50})
    r = body.get("result", {})
    check("actions screenshot in same response", code == 200
          and r.get("screenshot", {}).get("width", 9999) <= 640
          and bool(r.get("screenshot", {}).get("base64")), list(r.keys()))
    code, body = call("screen.actions", {"steps": [{"do": "wait", "ms": 10}]})
    check("actions without screenshot flag: no frame", code == 200
          and "screenshot" not in body.get("result", {}))
    # --- change 5 click fix: ripple AFTER click, 100ms hold, overlays
    # click-through/no-activate, no lift() focus churn (JD live bug:
    # YouTube thumbnail click eaten, foreground flipped to Link To Link)
    check("overlay click-through styles in source",
          "WS_EX_TRANSPARENT" in src and "WS_EX_NOACTIVATE" in src
          and "_make_clickthrough(w)" in src
          and "_make_clickthrough(win)" in src)
    check("border cycle does not lift/re-topmost (focus steal)",
          "w.lift()" not in src and "win.lift()" not in src)
    _click_src = src[src.index('if name == "screen.click":'):]
    _click_src = _click_src[:_click_src.index('if name == "screen.tap":')]
    check("screen.click: mouse_click before notify_tap",
          _click_src.index("mouse_click") < _click_src.index("notify_tap"))
    _act_src = src[src.index('if do in ("click", "tap"):'):]
    _act_src = _act_src[:400]
    check("actions click: mouse_click before notify_tap",
          _act_src.index("mouse_click") < _act_src.index("notify_tap"))
    _events = []
    _orig_be, _orig_mm = m._button_event, m.mouse_move
    m._button_event = lambda b, d: _events.append((b, d, time.time()))
    m.mouse_move = lambda x, y: {"x": x, "y": y, "pixelX": 1, "pixelY": 1}
    try:
        m.mouse_click(0.5, 0.5)
    finally:
        m._button_event, m.mouse_move = _orig_be, _orig_mm
    _hold = _events[1][2] - _events[0][2] if len(_events) == 2 else 0
    check("mouse_click holds button ~100ms (80-200ms)",
          len(_events) == 2 and _events[0][1] and not _events[1][1]
          and 0.08 <= _hold <= 0.20, (_events, _hold))

    check("no square tk.Button left (all large buttons pill)",
          "tk.Button(" not in src and "ROUND_BTNS" in src
          and 'btn(brow, "Deny"' in src and '"✓ Approve"' in src)
    # keep-alive: two requests on one connection
    import http.client as _hc
    conn = _hc.HTTPConnection("127.0.0.1", PORT, timeout=10)
    conn.request("GET", "/health"); resp = conn.getresponse(); resp.read()
    ka1 = resp.version == 11 and resp.getheader("Connection") == "keep-alive"
    conn.request("GET", "/health"); resp2 = conn.getresponse(); resp2.read()
    check("HTTP/1.1 keep-alive, 2 requests 1 connection",
          ka1 and resp2.status == 200, (resp.version, resp2.status))
    conn.close()
    call("screen.frame_config", {"maxWidth": 1024, "quality": 50, "fps": 2})

    # emergency disconnect
    ST.cfg["permissions"]["screen_control"] = True
    ST.cfg["permissions"]["screen_sharing"] = True
    tok_before = ST.cfg["token"]
    m.stop_server(emergency=True)
    check("emergency: server stopped", ST.server is None)
    check("emergency: screen perms OFF",
          not ST.cfg["permissions"]["screen_control"]
          and not ST.cfg["permissions"]["screen_sharing"])
    check("emergency: token regenerated", ST.cfg["token"] != tok_before)
    try:
        socket.create_connection(("127.0.0.1", PORT), timeout=2).close()
        check("emergency: port closed", False, "connect succeeded")
    except OSError:
        check("emergency: port closed", True)
    # restart after emergency
    ST.cfg["permissions"]["screen_control"] = True
    check("server restarts after emergency", m.start_server())
    time.sleep(0.3)
    TOKEN = ST.cfg["token"]
    code, body = http("GET", "/health", tok=None)
    check("health after restart", code == 200, code)
    m.stop_server()
    check("normal stop: server None, token unchanged",
          ST.server is None and ST.cfg["token"] == TOKEN)
finally:
    try:
        if ST.server:
            m.stop_server()
    except Exception:
        pass
    ST.cfg["permissions"]["screen_sharing"] = False
    time.sleep(0.6)
    if TK_ROOT is not None:
        try:
            TK_ROOT.destroy()
        except Exception:
            pass
    for p in DESKTOP_FILES:
        try:
            os.remove(p)
        except OSError:
            pass
    for junk in ("_shot.png",):
        p = os.path.join(ROOT, junk)
        if os.path.exists(p):
            os.remove(p)
    shutil.rmtree(TMP, ignore_errors=True)

fails = [r for r in RESULTS if r[1] == "FAIL"]
unav = [r for r in RESULTS if r[1] == "UNAVAIL"]
passes = [r for r in RESULTS if r[1] == "PASS"]
print("\n==== SUMMARY: %d PASS, %d FAIL, %d UNAVAIL (of %d) ===="
      % (len(passes), len(fails), len(unav), len(RESULTS)))
for name, _, detail in fails:
    print("FAIL:", name, "-", detail)
for name, _, detail in unav:
    print("UNAVAIL:", name, "-", detail)
sys.exit(1 if fails else 0)

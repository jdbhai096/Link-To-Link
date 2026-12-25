#!/usr/bin/env python3
"""Link To Link MCP wrapper (stdio, zero dependencies).

Env: LINK2LINK_URL=http://100.x.x.x:8766  LINK2LINK_TOKEN=XXXX-XXXX-XXXX
Exposes every Link To Link tool with its full input schema (mirroring
TOOL_SCHEMAS in ../link2link.py, also served by GET /tools). Tool names
use underscores here (screen_click); the agent API uses dots
(screen.click). Consequential tools may return approval_pending: JD must
approve in the Link To Link app, then the call is retried with the
approval_id. Connect over Tailscale only — see ../SECURITY.md.
"""
import json
import os
import sys
import urllib.error
import urllib.request

URL = os.environ.get("LINK2LINK_URL", "").rstrip("/")
TOKEN = os.environ.get("LINK2LINK_TOKEN", "")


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

# (agent name, description, input schema) — keep in sync with
# TOOL_SCHEMAS/TOOLS in ../link2link.py (tests check parity).
_TOOLS = [
    ("device.info", "Hostname, OS, CPU, RAM, screen, uptime.", _schema()),
    ("device.stats", "Live CPU/RAM/disk/battery stats.", _schema()),
    ("device.processes", "Top processes by memory. Args {limit}.",
     _schema({"limit": {"type": "integer", "minimum": 1, "maximum": 50,
                        "default": 15}})),
    ("device.shutdown",
     "Shut down PC. Args {delaySeconds}. Approval + permission required.",
     _schema({"delaySeconds": {"type": "integer", "minimum": 5,
                               "maximum": 3600, "default": 60}})),
    ("device.shutdown_cancel", "Cancel a pending shutdown.", _schema()),
    ("files.list", "List approved folder only.", _schema()),
    ("files.read", "Read text file from approved folder (1MiB). Args {name}.",
     _schema({"name": _STR}, ["name"])),
    ("files.write",
     "Write text file (max 1MiB) into approved folder. Args {name, "
     "content, overwrite}. Existing file refused unless overwrite:true. "
     "Approval required.",
     _schema({"name": _STR, "content": _STR, "overwrite": _BOOL},
             ["name", "content"])),
    ("files.upload",
     "Upload base64 file (max 10MiB) into approved folder. Args {name, "
     "base64, overwrite}. Existing file refused unless overwrite:true. "
     "Approval required.",
     _schema({"name": _STR, "base64": _STR, "overwrite": _BOOL},
             ["name", "base64"])),
    ("apps.list", "Installed/launchable apps found on this PC.", _schema()),
    ("apps.open",
     "Launch an installed app by exact {name} from apps.list "
     "(allowlist only, no shell). Approval required.",
     _schema({"name": _STR}, ["name"])),
    ("windows.list", "Open windows (title, pid).", _schema()),
    ("windows.focus", "Focus window matching {title}.",
     _schema({"title": _STR}, ["title"])),
    ("clipboard.get", "Read clipboard text.", _schema()),
    ("clipboard.set", "Set clipboard text. Args {text}. Approval required.",
     _schema({"text": _STR}, ["text"])),
    ("screen.size", "Primary screen size + monitor count.", _schema()),
    ("screen.screenshot",
     "Screenshot JPEG base64. Args {maxWidth,quality} optional.",
     _schema({"maxWidth": _MAXW, "width": _MAXW,
              "quality": _QUALITY})),
    ("screen.frame",
     "Latest live-sharing frame JPEG base64 + ageMs/fps/foreground. "
     "Args {maxWidth,quality} optional.",
     _schema({"maxWidth": _MAXW, "width": _MAXW,
              "quality": _QUALITY})),
    ("screen.frame_config",
     "Set live stream {maxWidth,quality,fps} (fps capped at 15, max 2 "
     "stream clients); returns current config.",
     _schema({"maxWidth": {"type": "integer", "minimum": 320,
                           "maximum": 1920},
              "width": {"type": "integer", "minimum": 320,
                        "maximum": 1920},
              "quality": {"type": "integer", "minimum": 20, "maximum": 92},
              "fps": {"type": "integer", "minimum": 1, "maximum": 15}})),
    ("screen.parse",
     "Read-only UI-element detection on an internally captured frame. "
     "Returns elements {id,type,content,bbox,center} normalized 0..1 "
     "for screen.click. Args {maxWidth,quality,boxThreshold,engine} "
     "optional. Built-in stdlib engine (edge regions + tesseract OCR "
     "if installed, no download); OmniParser external only when "
     "configured. No engine = available:false, no guessed coords.",
     _schema({"maxWidth": _MAXW, "width": _MAXW, "quality": _QUALITY,
              "boxThreshold": {"type": "number", "minimum": 0.01,
                               "maximum": 0.99, "default": 0.05},
              "engine": {"type": "string",
                         "enum": ["auto", "builtin", "omniparser"],
                         "default": "auto"}})),
    ("screen.frame_region",
     "Crop zoom of screen region {x,y,w,h} 0..1, upscaled up to 2x. "
     "Args {x,y,w,h,maxWidth,quality}.",
     _schema({"x": _COORD, "y": _COORD, "w": _COORD, "h": _COORD,
              "maxWidth": _MAXW, "quality": _QUALITY},
             ["x", "y", "w", "h"])),
    ("screen.cursor_move", "Move mouse. Args {x,y} 0..1.",
     _schema({"x": _COORD, "y": _COORD}, ["x", "y"])),
    ("screen.click", "Click. Args {x,y,button,double}.",
     _schema({"x": _COORD, "y": _COORD, "button": _BUTTON,
              "double": _BOOL}, ["x", "y"])),
    ("screen.tap", "Tap (click alias). Args {x,y,button,double}.",
     _schema({"x": _COORD, "y": _COORD, "button": _BUTTON,
              "double": _BOOL}, ["x", "y"])),
    ("screen.click_verify", "Click and verify screen changed. Args {x,y}.",
     _schema({"x": _COORD, "y": _COORD}, ["x", "y"])),
    ("screen.long_press", "Press and hold. Args {x,y,durationMs,button}.",
     _schema({"x": _COORD, "y": _COORD, "durationMs": _DURATION,
              "button": _BUTTON}, ["x", "y"])),
    ("screen.swipe", "Mouse drag. Args {x1,y1,x2,y2,durationMs}.",
     _schema({"x1": _COORD, "y1": _COORD, "x2": _COORD, "y2": _COORD,
              "durationMs": _DURATION}, ["x1", "y1", "x2", "y2"])),
    ("screen.scroll",
     "Scroll at {x,y,dy}. Small dy = wheel notches, positive up "
     "(dy:-3 = 3 down). |dy|>=120 = original units (dy:360 = 3 down).",
     _schema({"x": _COORD, "y": _COORD,
              "dy": {"type": "number",
                     "description": "Wheel notches, positive up "
                                    "(dy:-3 = 3 down); |dy|>=120 = "
                                    "original units."}},
             ["x", "y"])),
    ("screen.type", "Type text. Args {text}. Approval required.",
     _schema({"text": _STR}, ["text"])),
    ("screen.paste_text", "Paste text via clipboard. Args {text}. "
     "Approval required.", _schema({"text": _STR}, ["text"])),
    ("screen.type_fast",
     "Paste text via clipboard (paste_text alias). Args {text}. "
     "Approval required.", _schema({"text": _STR}, ["text"])),
    ("screen.key", "Press key/combo. Args {key} e.g. enter, ctrl+l, alt+tab.",
     _schema({"key": _STR}, ["key"])),
    ("screen.back", "Back (Alt+Left).", _schema()),
    ("screen.home", "Show desktop (Win+D / Super+D).", _schema()),
    ("screen.actions",
     "Batch 1..50 steps: {steps:[{do:click|tap|move|key|type|paste|"
     "wait|scroll|swipe|long_press,...}]} or original "
     "{actions:[{type:...}]}. Type/paste steps need approval.",
     {"type": "object",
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
      "anyOf": [{"required": ["steps"]}, {"required": ["actions"]}]}),
    ("audit.recent", "Recent audit log entries. Args {limit}.",
     _schema({"limit": {"type": "integer", "minimum": 1, "maximum": 200,
                        "default": 30}})),
]

TOOLS = [{"name": name.replace(".", "_", 1), "description": desc,
          "inputSchema": schema} for name, desc, schema in _TOOLS]
AGENT_NAME = {t["name"]: name for t, (name, _d, _s) in zip(TOOLS, _TOOLS)}


def call(path, payload=None):
    req = urllib.request.Request(
        URL + path,
        data=json.dumps(payload).encode() if payload is not None else None,
        headers={"X-Bridge-Token": TOKEN,
                 "Content-Type": "application/json"},
        method="POST" if payload is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except Exception:
            return e.code, {"error": "HTTP %d" % e.code}


def main():
    # Static full schemas always list, even before the agent is reachable;
    # live discovery only refreshes descriptions for known tools.
    tools = [dict(t) for t in TOOLS]
    if URL and TOKEN:
        try:
            _code, body = call("/tools")
            live = {t["name"]: t for t in body.get("tools", [])}
            for t in tools:
                agent = AGENT_NAME[t["name"]]
                if agent in live and live[agent].get("description"):
                    t["description"] = live[agent]["description"]
                if agent in live and live[agent].get("inputSchema"):
                    t["inputSchema"] = live[agent]["inputSchema"]
        except Exception as e:
            print("Link To Link discovery failed (static schemas used): %s"
                  % e, file=sys.stderr)
    for line in sys.stdin:
        try:
            msg = json.loads(line)
        except Exception:
            continue
        method, mid = msg.get("method"), msg.get("id")
        if method == "initialize":
            result = {"protocolVersion": "2024-11-05",
                      "capabilities": {"tools": {}},
                      "serverInfo": {"name": "link-to-link",
                                     "version": "1.0"}}
        elif method == "tools/list":
            result = {"tools": tools}
        elif method == "tools/call":
            params = msg.get("params") or {}
            name = AGENT_NAME.get(params.get("name", ""))
            if name is None:
                result = {"content": [{"type": "text",
                                       "text": "error: unknown tool %s"
                                               % params.get("name")}],
                          "isError": True}
            else:
                payload = {"name": name,
                           "arguments": params.get("arguments", {})}
                if params.get("approval_id"):
                    payload["approval_id"] = params["approval_id"]
                try:
                    code, out = call("/tools/call", payload)
                    if code == 202:
                        text = ("approval_pending: JD must approve in "
                                "Link To Link, then retry with "
                                "approval_id=%s"
                                % out.get("approval_id"))
                        result = {"content": [{"type": "text",
                                               "text": text}]}
                    elif code >= 400:
                        result = {"content": [{"type": "text",
                                               "text": "error %d: %s"
                                               % (code, out.get(
                                                   "error", out))}],
                                  "isError": True}
                    else:
                        result = {"content": [{"type": "text",
                                               "text": json.dumps(out)}]}
                except Exception as e:
                    result = {"content": [{"type": "text",
                                           "text": "error: %s" % e}],
                              "isError": True}
        elif method == "ping":
            result = {}
        else:
            continue
        sys.stdout.write(json.dumps(
            {"jsonrpc": "2.0", "id": mid, "result": result}) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()

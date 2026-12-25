"""Local smoke test: start headless, check health/auth/tools/device.info/approval."""
import json, os, subprocess, sys, time, urllib.request, urllib.error

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
proc = subprocess.Popen([sys.executable, "link2link.py", "--headless"], cwd=ROOT)
try:
    time.sleep(2)
    token = json.load(open(os.path.join(ROOT, "link2link_config.json")))["token"]
    def call(path, payload=None, tok=token):
        req = urllib.request.Request("http://127.0.0.1:8766" + path,
            data=json.dumps(payload).encode() if payload else None,
            headers={"X-Bridge-Token": tok, "Content-Type": "application/json"},
            method="POST" if payload else "GET")
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())
    assert call("/health")[0] == 200
    assert call("/tools", tok="wrong")[0] == 401
    code, tools = call("/tools"); assert code == 200 and len(tools["tools"]) == 36
    code, info = call("/tools/call", {"name": "device.info", "arguments": {}})
    assert code == 200 and info["result"]["agent"] == "Link To Link"
    code, _ = call("/tools/call", {"name": "screen.size", "arguments": {}})
    assert code == 403  # permission OFF by default
    # Permission is checked before approval: apps OFF -> straight 403,
    # never an approval card for something switched off.
    code, ap = call("/tools/call", {"name": "apps.open", "arguments": {"name": "x"}})
    assert code == 403
    print("SMOKE OK")
finally:
    proc.terminate()

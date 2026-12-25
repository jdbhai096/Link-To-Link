# Universal Bridge — A-to-Z Analysis

**Subject:** Universal Bridge, an open-source prototype by Muhammad Sufiyan
(Karachi, Pakistan), December 2026.
**License:** MIT (`LICENSE` in the clone) — free to use, modify, and share,
with the copyright and permission notice kept in copies.
**Source examined:** the read-only clone at
`~/workspace/repo-checks/universal-bridge` — `README.md`, `SECURITY.md`,
`android/` (Java), `desktop/bridge_agent.py`, `mcp/universal_bridge_mcp.py`,
and the per-folder READMEs. Every claim below is based on that code; file
names are cited so each point can be checked. Nothing in the clone was
modified.
**Purpose of this document:** the design record for Link To Link, JD's new build
in `~/workspace/link-to-link/`. The last section tabulates what Link To Link changes
and why.

---

## 1. What it is

Universal Bridge turns a device the user owns — an Android phone or a Windows
PC — into a small HTTP "tool server" that an AI client can call: see the
screen (live frame or screenshot), tap/click, swipe/drag, type, press keys,
open apps, read files from one approved folder, and (desktop only) shut the
PC down remotely.

The stated design goals, from `README.md`, are worth quoting in substance
because they are the right goals:

- Control happens **with the owner's permission** — every capability sits
  behind an on-device permission toggle enforced by the server.
- Control is **visible** — a rainbow border frames the screen while screen
  control is active, taps show a ripple, and the desktop shows a floating
  "Control computer" pill bar with a stop button.
- There is an **instant stop** — emergency disconnect kills the server,
  turns control/sharing off, and regenerates the pairing code.

It is explicitly a **working prototype, not a finished product**
(`README.md`): tested live on a Pixel 7a, an Infinix 10 Pro, and a Windows 10
PC. Versions in the clone: Android v0.7.0-prototype
(`android/build.sh`, `BridgeServer.java`), desktop agent
v0.3.1-prototype (`desktop/bridge_agent.py`, `VERSION`), MCP wrapper 0.2.0
(`mcp/universal_bridge_mcp.py`). There is no test suite in the clone; the
evidence of correctness is live manual testing described in the READMEs.

The intended deployment is a **private network**: same Wi-Fi, or a mesh VPN
such as Tailscale so a cloud AI client can reach the device's `100.x.x.x`
address. `SECURITY.md` is blunt that port 8765 must never be exposed to the
public internet. That honesty is a strength of the project — and, as section
8 shows, the defaults do not always live up to it.

## 2. Repository layout

| Path | Contents |
|---|---|
| `README.md` | Project overview, protocol summary, roadmap/known limits |
| `SECURITY.md` | Safe-use rules and known prototype limitations |
| `LICENSE` | MIT, © 2026 Muhammad Sufiyan |
| `android/` | Android app: pure Java, zero dependencies, minSdk 26, targetSdk 34 |
| `android/src/com/sufiyan/universalbridge/` | `MainActivity.java`, `BridgeService.java`, `BridgeServer.java`, `BridgeState.java`, `BridgeAccessibilityService.java`, `ScreenStreamer.java` |
| `android/build.sh` | Manual aapt2 → javac → d8 → zipalign → apksigner pipeline (no Gradle), debug-signed |
| `desktop/bridge_agent.py` | The whole Windows agent in one Python file (~2,400 lines): server, tools, Win32 input/capture, Tkinter dashboard, pill bar, rainbow border, voice, Gemini chat |
| `desktop/build_exe.bat` / `run_agent.bat` | PyInstaller one-file EXE build, or run directly |
| `mcp/universal_bridge_mcp.py` | Zero-dependency stdio MCP wrapper (Python stdlib only) |
| `docs/` | Project website (`index.html`) and promo assets |
| `.github/workflows/release.yml` | CI release builds (referenced in `README.md`) |

Two engineering choices shape everything else:

1. **Zero dependencies everywhere.** Android uses only framework APIs;
   desktop and MCP use only the Python standard library (Pillow is optional
   on desktop for JPEG; without it, frames are PNG). Install friction is
   near zero and there is no supply chain to audit — but it also means
   hand-rolled HTTP parsing on Android and hand-rolled Win32 `ctypes` calls
   on desktop, with the bugs that implies (section 8.6).
2. **One protocol, two implementations.** Android and desktop speak the same
   wire protocol and mostly the same tool names, so one client (or the MCP
   wrapper) can drive either. The implementations are independent codebases
   (Java vs Python), so behaviour drifts in places — logging of typed text
   is the sharpest example (section 8.9).

## 3. Architecture

### 3.1 Android app

Six Java classes, each with one job:

- **`MainActivity.java`** — the dashboard, built programmatically with
  framework widgets (no XML layouts beyond resources). Shows bridge status,
  the pairing code, permission switches, accessibility/sharing status, the
  tool list, and the activity log. It polls state every 2 seconds. It also
  seeds sample files (`welcome.txt`, `notes.txt`, `about.json`) into the
  approved folder and launches the MediaProjection consent dialog when
  Screen Sharing is switched on. Destroying the activity does **not** stop
  the bridge.
- **`BridgeService.java`** — a foreground service that owns the server so it
  survives backgrounding/swipe-away. Persistent notification ("Universal
  Bridge active" / "screen LIVE") with a **Stop** action. Foreground-service
  type is `dataSync`, plus `mediaProjection` while sharing (promoted before
  creating the projection, as Android 14+ requires). Note the README's
  caveat: on Android 15+ the `dataSync` type has a ~6 hours/day runtime cap.
- **`BridgeServer.java`** — the HTTP server and tool dispatcher. Hand-rolled
  HTTP/1.1 over a raw `ServerSocket` (no web framework), one thread per
  client, 10-second socket timeout (lifted for the MJPEG stream). Contains
  tool discovery JSON, the permission gate, and every tool implementation.
- **`BridgeState.java`** — shared state singleton: pairing code and
  permission flags persisted in `SharedPreferences` (`MODE_PRIVATE`), the
  approved folder, and the activity log (in-memory list capped at 200
  entries, appended to `activity-log.txt` in the approved folder).
- **`BridgeAccessibilityService.java`** — gestures (`dispatchGesture`),
  focused-field text input, global actions (back/home/recents/…),
  accessibility screenshots, and the rainbow-border overlay with tap
  ripples/swipe trails. Detailed in section 9.1.
- **`ScreenStreamer.java`** — MediaProjection live capture into an
  `ImageReader`, JPEG-compressed, latest frame kept in memory only.
  Detailed in section 9.2.

`AndroidManifest.xml` requests INTERNET, ACCESS_NETWORK_STATE,
ACCESS_WIFI_STATE, FOREGROUND_SERVICE (+ dataSync/mediaProjection types),
and POST_NOTIFICATIONS. Two flags matter for security:
`android:usesCleartextTraffic="true"` (plain HTTP is intentional) and
`android:allowBackup="false"` (pairing code/permissions are not backed up —
good). The accessibility service is `exported="true"` guarded by
`BIND_ACCESSIBILITY_SERVICE`, which is the normal pattern; only Android
itself can bind it.

### 3.2 Desktop agent (Windows)

`desktop/bridge_agent.py` is a single-file Python 3 program, standard
library only, built into a one-file EXE with PyInstaller
(`desktop/build_exe.bat`) or run directly (`run_agent.bat`). Layers inside
the file, top to bottom:

- **Config** — `bridge_config.json` next to the script/EXE holding the
  pairing code, port, approved folder, permission flags, autostart flag,
  and the optional Gemini API key (plaintext — section 8.8).
- **State** — a `State` object with the config, server handle, log queue,
  latest live frame + condition variable, and frame settings
  (1280px / quality 55 / target 10 fps by default).
- **Win32 layer via `ctypes`** — per-monitor DPI awareness set before any
  window exists (the v0.2 zoom fix), cursor move/click/scroll/drag via
  `SetCursorPos`/`mouse_event`, keyboard via `SendInput` with
  `KEYEVENTF_UNICODE`, clipboard via `OpenClipboard`/`GlobalAlloc`,
  screenshot via GDI `StretchBlt` + `GetDIBits`, hand-rolled PNG encoder,
  JPEG only if Pillow happens to be installed. Windows-only calls are
  guarded so the file imports on Linux/macOS for syntax checking, but
  control features need Windows.
- **Tools** — a `TOOLS` registry (name, permission, description) and
  `_call_tool_impl`, which checks the permission before dispatching.
  `call_tool` wraps results for `screen.*` tools with a **focus guard**:
  every result carries the foreground window title/PID and the actual cursor
  position read back from Windows, so the controller can tell where input
  landed.
- **HTTP server** — `ThreadingHTTPServer` from the stdlib, handler class
  `BridgeHandler`.
- **Sharing loop** — a background thread capturing frames at the target fps
  while Screen Sharing is on; latest frame in memory only.
- **Bar chat + voice** — optional Gemini chat inside the pill bar (the bar
  cannot embed Muse; `desktop/README.md` explains this honestly), plus
  local voice commands via Windows `System.Speech` through PowerShell
  (`voice_status`, `dictate_once`, `parse_voice_command`): "open notepad",
  "type …", "press enter", "screenshot", "stop" execute locally with no API
  key; anything else goes to Gemini if a key is saved, else is copied to the
  clipboard and muse.ai is opened for paste.
- **UI** — Tkinter dashboard (pairing code, addresses, permission
  checkboxes, autostart checkbox, voice status, Gemini key field, activity
  log), the floating pill `ControlBar` (mic + black stop button, expandable
  chat panel, draggable), and `RainbowBorder`, a single full-screen
  click-through layered overlay. The overlay code carries hard-won fixes:
  styles must be applied to the top-level HWND (not Tk's child), layered
  alpha/colour-key must be set explicitly or the window is invisible
  (v0.2.0 bug), windows are shown with `SW_SHOWNOACTIVATE` so they never
  steal focus, topmost is re-asserted every ~2s, and plain fallback strips
  appear if the overlay fails — the UI must never be invisible.

### 3.3 MCP wrapper

`mcp/universal_bridge_mcp.py` is a stdio JSON-RPC MCP server that translates
MCP tool calls into bridge HTTP calls, so MCP clients (Cursor, Claude
Desktop) can drive the device. Covered in section 10.

### 3.4 How a call flows

1. The owner starts the bridge on the device and enables the permissions
   they want. The device shows a 6-digit pairing code and its address(es).
2. The AI client sends `GET /tools` with the code in the `X-Bridge-Token`
   header to discover tools, then `POST /tools/call` per action, and
   `GET /stream` or `screen.frame` to see the screen.
3. The server authenticates the header, checks the tool's permission group,
   executes, logs the call, and returns JSON (images as base64).
4. The owner watches the border/pill and the activity log, and can hit
   emergency disconnect at any time.

Coordinates are **normalized 0.0–1.0** (0,0 top-left) on both platforms, so
clients do not need pixel math; results report actual pixel/cursor
positions back.

## 4. Protocol

Identical on Android and desktop (`BridgeServer.java`,
`BridgeHandler` in `bridge_agent.py`), default **port 8765** on both
(`BridgeServer.PORT`, `DEFAULT_PORT`; desktop port is configurable in
`bridge_config.json`, Android's is a compile-time constant).

| Endpoint | Auth | Permission | Purpose |
|---|---|---|---|
| `GET /` | token required (Android only) | — | Service name, version, endpoint list |
| `GET /tools` | token required | — | Tool discovery: name, description, input schema (Android) / permission (desktop) |
| `POST /tools/call` | token required | per tool | Execute one tool: `{"name": "screen.tap", "arguments": {"x": 0.5, "y": 0.5}}` |
| `GET /stream` | token required | Screen Sharing | MJPEG live stream, `multipart/x-mixed-replace; boundary=frame` |

Details that matter:

- **Auth header:** `X-Bridge-Token: <6-digit pairing code>` on every
  request. Wrong or missing → **401**. There is no other credential, no
  session, no per-client identity.
- **Permission denial:** **403**, enforced in the dispatcher before the tool
  runs (`handleCall` in `BridgeServer.java`; `_call_tool_impl` in
  `bridge_agent.py`). Android also returns **409** for `/stream` when
  sharing is enabled but not live, **404** for unknown tools/paths, **400**
  for bad JSON or a tool result containing an `error`, **500** for
  exceptions. Desktop returns 401/403/404/400/500 similarly.
- **Response shape:** `{"tool": <name>, "result": {...}}` on success,
  `{"error": "..."}` on failure. Images are base64 inside the result with
  `format`, `width`, `height`, and for frames `ageMs`/`fps`.
- **Stream behaviour:** each stream client runs on its own thread and only
  ever receives the newest frame, so slow clients skip frames and streaming
  never blocks tool calls (both implementations). Desktop stream frames are
  JPEG if Pillow is installed, otherwise PNG (much larger). Android stream
  is always JPEG.
- **Discovery drift:** Android `/tools` returns full JSON input schemas;
  desktop `/tools` returns name/permission/description only, no schemas.
  A client written against one is not fully portable to the other.
- **Not real MCP on the wire:** the HTTP API is "MCP-style" (tool discovery +
  call), not MCP JSON-RPC transport; the wrapper in `mcp/` bridges that gap.
- **Transport:** plain HTTP, no TLS, on both platforms
  (`usesCleartextTraffic="true"`; `ThreadingHTTPServer` with no SSL). The
  pairing code and every screenshot/frame travel in cleartext on whatever
  network carries them. Safe only inside a private network/VPN — see
  section 8.3.

## 5. Tool inventory (every tool, grouped)

### 5.1 Desktop tools — 26 (`TOOLS` in `desktop/bridge_agent.py`)

**Device / power** (permissions: `device`, `power`)

| Tool | Notes |
|---|---|
| `device.info` | Hostname, platform, OS version, CPU count, RAM total/free/used %, screen size, agent version |
| `device.shutdown` | `shutdown.exe /s /t <delaySeconds>` (default 30, clamped 0–3600); Windows shows a notice; cancellable |
| `device.shutdown_cancel` | `shutdown.exe /a` |

**Files** (permission: `files`; approved folder
`%USERPROFILE%\UniversalBridgeFiles` by default)

| Tool | Notes |
|---|---|
| `files.list` | Names + sizes, approved folder only |
| `files.read` | `{name}`; realpath traversal check; 1MB limit; UTF-8 with replacement |

**Apps** (permission: `apps`)

| Tool | Notes |
|---|---|
| `apps.list` | Start Menu `.lnk`/`.url` shortcuts (user + ProgramData), name + path |
| `apps.open` | `{name}` matched against the scan, or `{path}` launched directly via `os.startfile` (see 8.7) |

**Screen — seeing** (permissions: `screen_control` / `screen_sharing`)

| Tool | Permission | Notes |
|---|---|---|
| `screen.size` | control | Primary monitor pixels |
| `screen.screenshot` | control | Base64 PNG/JPEG, default 1280px wide; border hidden during capture |
| `screen.frame` | sharing | Latest live frame + `ageMs`/`fps`; `{maxWidth, quality}` different from current settings forces a fresh capture at that size |
| `screen.frame_region` | sharing | `{x,y,w,h}` normalized crop, upscaled up to 2× — read small text, aim precisely |
| `screen.frame_config` | sharing | Retune live frame `{maxWidth 640–1920, quality 20–92, fps 1–15}` |
| `GET /stream` | sharing | MJPEG, target 10 fps |

**Screen — acting** (permission: `screen_control`)

| Tool | Notes |
|---|---|
| `screen.cursor_move` | Move mouse, normalized `{x,y}`; verifies position, retries once if >2px off |
| `screen.tap` | Click `{x,y}`, optional `{button:"right"}` |
| `screen.click` | Atomic move → settle (default 60ms) → real 30ms press; `{button, double, settleMs}`; returns actual cursor pixels |
| `screen.click_verify` | Click, then hash a 0.30×0.30 region around the point before/after (inset from edges so the animated border cannot fake a change); returns `changed`, hashes, foreground before/after, optional `expect_change` |
| `screen.long_press` | Press-and-hold, `{durationMs}` default 600 |
| `screen.swipe` | Mouse drag `{x1,y1,x2,y2,durationMs}` |
| `screen.scroll` | Real wheel events at `{x,y,dy}` (120 = one notch) |
| `screen.type` | Per-character unicode typing via `SendInput`, max 5000 chars |
| `screen.type_fast` | Clipboard + Ctrl+V paste, max 10000 chars, restores previous clipboard, typing fallback if clipboard busy (**crash risk — 8.6**) |
| `screen.paste_text` | Alias of `screen.type_fast` |
| `screen.key` | `enter`, `esc`, `tab`, arrows, `ctrl+c`, `alt+tab`, `win+d`, F1–F12, etc. |
| `screen.back` | Alt+Left |
| `screen.home` | Win+D (show desktop) |
| `screen.actions` | Batch ≤50 steps server-side in one call (`click/tap/move/key/type/paste/wait/swipe/scroll/long_press`), per-step `{ok, ms, foreground}`, `stopOnError` default true |

Every `screen.*` result also includes `foreground {title, pid}` and
`cursor {x, y, pixelX, pixelY}` (the focus guard).

There is deliberately **no shell/command tool** on either platform
(`desktop/README.md` states this as a security property). The nearest
equivalents are `apps.open` and typing into a terminal the user opened —
which is why screen control must be treated as full control (section 7).

### 5.2 Android tools — 19 (`toolsJson` / `handleCall` in `BridgeServer.java`)

**Device / files / apps** (permissions: device info / file access / app launch)

| Tool | Notes |
|---|---|
| `device.info` | Model, manufacturer, Android version, SDK int, battery %, charging |
| `files.list` | Approved folder contents (name, size, isDirectory) |
| `files.read` | `{name}`; canonical-path traversal check; 1MB limit |
| `apps.list` | Launchable apps (label + package) via launcher-intent query |
| `apps.open` | `{package}`; launch intent with `FLAG_ACTIVITY_NEW_TASK` |

Approved folder on Android is the app-specific external files dir
(`Android/data/com.sufiyan.universalbridge/files`, falling back to internal
files dir) — `BridgeState.approvedDir()`.

**Screen — seeing**

| Tool | Permission | Notes |
|---|---|---|
| `screen.size` | control | Pixels + density + whether accessibility is enabled |
| `screen.screenshot` | control | Accessibility `takeScreenshot()` (API 30+), JPEG base64, default max 720px wide (clamped 160–1440), border hidden during capture; secure/DRM screens blank; Android rate-limits to ~1/sec |
| `screen.frame` | sharing | Latest MediaProjection frame JPEG base64 + `ageMs`/`fps`/`targetFps`/`quality`/`maxWidth`/`bytes`; `{quality, maxWidth, fps}` retunes live capture (defaults 60/720/10fps) |
| `GET /stream` | sharing | MJPEG, target 10 fps, default max 720px wide |

**Screen — acting** (permission: screen control + accessibility service enabled)

| Tool | Notes |
|---|---|
| `screen.cursor_move` | Brief pulse at `{x,y}` only — no persistent cursor since v0.6 |
| `screen.tap` | Gesture tap; ripple ring shows where it landed |
| `screen.long_press` | `{durationMs}` default 600, clamped 300–5000 |
| `screen.swipe` | `{x1,y1,x2,y2,durationMs}` default 300ms; fading dot trail |
| `screen.type` | `{text, append?}` into the **focused** field via `ACTION_SET_TEXT`, clipboard-paste fallback; returns `{ok, chars, method}` |
| `screen.paste_text` | `{text, append?}` clipboard + `ACTION_PASTE`; previous clipboard restored when readable |
| `screen.key` | `back/home/recents/notifications/quick_settings/enter/delete/clear/select_all/copy/cut/paste` mapped to global + focused-node actions (no raw key injection exists for accessibility services) |
| `screen.click_verify` | Tap + 16×16 grayscale sample-hash of the region before/after (live frame if sharing, else screenshot); returns `{changed, diffScore, hashBefore, hashAfter, source}` |
| `screen.actions` | Batch ≤50 steps (`tap/long_press/swipe/cursor_move/key/type/paste/wait/back/home`), per-step `{index, type, ok, ms}` |
| `screen.back` / `screen.home` | System buttons via global actions |

Android has no `device.shutdown`, no `screen.click`/`scroll`/`frame_region`/
`frame_config` (frame tuning is folded into `screen.frame` arguments), and
typing only works into a focused editable field — there is no global
keyboard. Desktop has no recents/notifications equivalents. Tool-name
parity is close but not exact; clients must discover, not assume.

### 5.3 MCP wrapper tools — 14 (`mcp/universal_bridge_mcp.py`)

Underscore names mapping to dotted bridge names by replacing the first
underscore: `device_info`, `files_list`, `files_read`, `apps_list`,
`apps_open`, `screen_size`, `screen_frame`, `screen_screenshot`,
`screen_cursor_move`, `screen_tap`, `screen_long_press`, `screen_swipe`,
`screen_back`, `screen_home`. This list predates Android v0.7 / desktop
v0.3: it exposes **no** type/paste/key/actions/click_verify/scroll/shutdown
tools, so MCP clients get a materially weaker device than HTTP clients.
Section 10 covers the wrapper itself.

## 6. Permissions model and defaults

Permissions are **group toggles**, one per tool family, stored on-device and
checked server-side on every call. Turning a toggle off returns 403
immediately, including mid-session; the stream loop and sharing loop also
stop when their toggle goes off.

| Permission | Gates | Android default | Desktop default | Source |
|---|---|---|---|---|
| File Access (`files`) | `files.list`, `files.read` | **ON** | **ON** | `BridgeState.permFiles()`; `DEFAULT_CONFIG` |
| App Launch (`apps`) | `apps.list`, `apps.open` | **ON** | **ON** | `BridgeState.permApps()`; `DEFAULT_CONFIG` |
| Device Info (`device`) | `device.info` | **ON** | **ON** | `BridgeState.permDeviceInfo()`; `DEFAULT_CONFIG` |
| Screen Control (`screen_control`) | `screen.*` acting + screenshot/size | OFF | OFF | `BridgeState.permScreen()`; `DEFAULT_CONFIG` |
| Screen Sharing (`screen_sharing`) | `screen.frame`, `GET /stream` (+ desktop `frame_region`/`frame_config`) | OFF | OFF | `BridgeState.permSharing()`; `DEFAULT_CONFIG` |
| Remote Power (`power`) | `device.shutdown`, `device.shutdown_cancel` | n/a | **ON** | `DEFAULT_CONFIG` |
| Start with Windows + bridge auto-on (`autostart_bridge`) | HKCU Run entry + server auto-start at login | n/a | **ON** | `DEFAULT_CONFIG`, `ensure_windows_autostart()` |

Persistence behaviour:

- **Android:** all toggles persist in `SharedPreferences`. Screen Control
  therefore stays ON across app restarts if left on (the border reappears
  when the accessibility service connects — `syncBorderVisibility()`).
  Screen Sharing is the exception in practice: MediaProjection consent is
  per-session and cannot persist, and `MainActivity.onCreate` forces the
  sharing pref off if no capture is live.
- **Desktop:** all toggles persist in `bridge_config.json`, including Screen
  Control and Screen Sharing. Combined with autostart default ON, a PC can
  reboot, log in, start the bridge server by itself, and come back with
  screen control still enabled from last session — with nobody watching the
  border. The sharing capture loop itself only (re)starts when the toggle
  is flipped on (`start_sharing_if_needed` is called from the dashboard
  handler), but `screen.frame` with a different `maxWidth` and
  `screen.frame_region` capture fresh frames on demand under the sharing
  permission, so a persisted-ON sharing toggle still exposes the screen
  after reboot.
- **Emergency disconnect** turns Screen Control and Screen Sharing off on
  both platforms, but leaves files/apps/device/power toggles as they were
  (`emergency_disconnect()` in `bridge_agent.py`;
  `emergencyDisconnect()` in `MainActivity.java`).

There is no finer granularity: no per-tool toggles, no read-only vs
write split (files are read-only anyway), no per-client permissions, no
time-boxed grants, and no approval prompt before individual consequential
actions (section 8.7). The toggle is the whole model — simple, legible, and
coarse.

## 7. Security model (as designed)

Stated in `SECURITY.md` and the READMEs, implemented as follows:

1. **One shared secret.** The 6-digit pairing code is the only credential;
   every request must present it. Treat it like a password to the device.
2. **Private network only.** Same Wi-Fi or Tailscale; never port-forward
   8765, never a public tunnel without auth in front. The code itself does
   not enforce this — it is a deployment rule (see 8.2).
3. **Server-enforced permission toggles** (section 6), with the two most
   dangerous capabilities (screen control, screen sharing) default OFF.
4. **Visibility.** Rainbow border while control/sharing is active; tap
   ripples/swipe trails on Android; pill bar with stop button on desktop;
   persistent notification on Android; dashboard status + activity log on
   both.
5. **Emergency disconnect** stops the server, disables control/sharing, and
   regenerates (desktop) or clears (Android) the pairing code, so a leaked
   code dies with the disconnect.
6. **Approved-folder sandbox** for files, with traversal blocked and a 1MB
   read cap (both platforms).
7. **No shell tool.** The tool surface is fixed; there is no arbitrary
   command execution endpoint.
8. **Activity log** records tool names, coordinates, and outcomes —
   on Android, typed/pasted text is logged as a character count only
   (`logSummary` in `BridgeServer.java`). Desktop logging is weaker
   (section 8.9).
9. **Remote shutdown** still needs the code + Remote Power permission and
   runs with a 30-second cancellable delay and a Windows notice.
10. **Android platform gates:** accessibility must be enabled by the user in
    Settings (apps cannot self-enable); MediaProjection shows the system
    consent dialog every session; secure/DRM screens capture blank.

The honest summary the project itself gives: prototype-grade secret, plain
HTTP, safe on a private network, unsafe on the open internet. The next
section is where the implementation falls short of even that model.

## 8. Weaknesses

### 8.1 Six-digit code, generated with a non-cryptographic RNG

`new_pairing_code()` in `desktop/bridge_agent.py` is
`"%06d" % random.randint(0, 999999)` — Python's Mersenne Twister, seeded
from OS entropy but not designed as a secret generator, and predictable if
its state is ever observed. Android is the same shape:
`new Random().nextInt(1000000)` in `BridgeState.regenerateCode()` —
`java.util.Random`, a 48-bit LCG, explicitly not for security. Either way
the space is only 1,000,000 codes (~20 bits). The code also never expires:
it persists in config/prefs until manually regenerated or an emergency
disconnect. A code seen once in a screenshot or chat (the dashboard shows
it in large type, and "Copy connect info" bundles it with addresses for
pasting into a chat) remains valid indefinitely.

### 8.2 Binds all interfaces (`0.0.0.0` / wildcard)

Desktop: `ThreadingHTTPServer(("0.0.0.0", port), BridgeHandler)` in
`start_server()`. Android: `new ServerSocket(PORT)` in
`BridgeServer.start()`, which binds the wildcard address. So the bridge
listens on **every** interface — LAN, Tailscale, any other VPN, and the
public interface if the device has one. The "private network only" rule is
entirely up to the user's firewall/router. On desktop the only mitigation
is the Windows Firewall prompt (allow on Private networks, per
`desktop/README.md`); nothing in code restricts source addresses, and there
is no allowlist option. Combined with 8.1 and 8.5, anyone who can route
packets to port 8765 can brute-force the code at network speed.

### 8.3 Plain HTTP everywhere

No TLS on either platform (section 4). On shared Wi-Fi, anyone sniffing can
read the pairing code from the header and every frame/screenshot from the
responses, then replay the code. Tailscale encrypts the transport, which is
why the docs push it — but the same-Wi-Fi path the Android README leads
with has no such protection. `android:usesCleartextTraffic="true"` also
opts the whole app out of Android's cleartext protections.

### 8.4 Autostart + remote shutdown default ON (desktop)

`DEFAULT_CONFIG` sets `"autostart_bridge": True` and
`"power": True`. On first run the agent registers itself in the HKCU Run
key (`ensure_windows_autostart`) and auto-starts the server at every login
(`Dashboard.__init__`), and `device.shutdown` is available to anyone with
the code. The v0.3.1 rationale is documented in `desktop/README.md` (reach
and shut down a PC nobody is sitting at), and it is a legitimate feature —
but as a **default** it means installing the agent silently makes the PC
remotely reachable and remotely shutdown-able forever, including after the
user has forgotten about it. Safe defaults would be opt-in. Emergency
disconnect does not remove the Run entry either, so the bridge returns at
next login (with the regenerated code, which at least invalidates the old
one).

### 8.5 No rate limiting, lockout, or constant-time compare

Neither server throttles authentication attempts. Desktop logs a rejected
call (`Rejected call: bad pairing code from <ip>`) and immediately answers
401; Android logs the 401 and answers. There is no delay, no per-IP
counter, no lockout, no alert. A million-code space with unlimited online
guessing over a LAN/Tailscale link is minutes of work, not years. The token
comparison is also a plain `==`/`equals`
(`BridgeHandler._authed`, `BridgeServer.handle`), not constant-time —
a minor point next to the missing rate limit, but free to fix. There are
likewise no request-size limits (desktop reads `Content-Length` bytes
unbounded; Android allocates a `char[contentLength]`), no connection caps,
and no timeout on desktop handler threads, so trivial resource-exhaustion
is possible for anyone who can reach the port, authenticated or not.

### 8.6 `screen.type_fast` access-violation crash (hit by JD, 2026-12-24)

JD hit a hard crash — a Windows access violation that killed the agent
process — when using `screen.type_fast` on 2026-12-24. The code explains
why. The clipboard helpers in `desktop/bridge_agent.py`
(`_clipboard_get_text`, `_clipboard_set_text`, used by `paste_text`, which
backs `screen.type_fast`/`screen.paste_text` and the `paste` batch step)
call Win32 through `ctypes` **without declaring `restype`/`argtypes` for
any function**. By default `ctypes` assumes every function returns a C
`int` (32-bit) and treats integer arguments as 32-bit. On 64-bit Windows
that truncates every pointer-sized value:

- `kernel32.GlobalAlloc` returns an `HGLOBAL` handle — truncated to 32 bits
  before being passed to `GlobalLock`, `SetClipboardData`, `GlobalFree`.
- `kernel32.GlobalLock` returns a raw pointer — truncated before
  `ctypes.memmove(ptr, …)` writes the text and before
  `ctypes.wstring_at(ptr)` reads it.
- `user32.GetClipboardData` returns a handle — truncated before locking.

Writing through a truncated pointer is exactly an access violation, and
because it happens in native code inside the agent process, Python cannot
catch it: the whole agent (server, dashboard, border, pill) dies at once,
mid-task, with no error returned to the client. Whether it crashes on a
given machine depends on whether the real addresses happen to fit in the
low 4GB, which is why it can work in the author's testing and crash for JD.
The same undeclared-signature pattern is used across the Win32 layer
(`GetDC`, `CreateCompatibleDC`, `SelectObject`, `GetForegroundWindow`, …);
those mostly pass handles back into other Win32 calls, where truncation is
equally wrong in principle and a latent crash/corruption risk. The fix is
mechanical: declare `restype`/`argtypes` with pointer-sized types
(`c_void_p`, `wintypes.HANDLE`, etc.) for every Win32 function used, or use
a maintained binding. Any rebuild must treat this as a release-blocking
correctness issue, not a typing nicety — a remote-control agent that can be
crashed by one ordinary tool call fails its basic job, and a crash also
removes the visible border/pill while leaving the user unsure what state
the PC is in.

### 8.7 No per-action approvals; coarse trust once connected

Once a client has the code and a permission toggle is on, every tool in
that group runs immediately — no confirmation on the device, no distinction
between looking and acting. With Screen Control on, a client can type into
any focused window (including a terminal or browser), press any key combo,
open apps, and batch 50 actions per call, indefinitely, with the border as
the only safeguard. `apps.open` on desktop widens this further: besides
`{name}` lookup it accepts a raw `{path}` and passes it to `os.startfile`
with no check against the scanned Start Menu list, so any executable,
shortcut, script, or document path on the PC can be launched under the
"App Launch" permission that defaults ON. (Android's `apps.open` is
narrower: package name → launch intent only.) The MCP wrapper's
instructions tell the *model* to ask before sending/posting/buying/deleting
(section 10), but that is prompt-level guidance to one client, not a
server-enforced control; a different or compromised client ignores it.

### 8.8 Secrets in plaintext config

Desktop `bridge_config.json` stores the pairing code and the Gemini API key
in plaintext JSON next to the EXE (`load_config`/`save_config`), with
default file permissions — readable by any process running as the user, and
copied along if the folder is backed up or shared. The Gemini key is also
sent as a URL query parameter (`…:generateContent?key=…` in
`gemini_chat`), which tends to end up in logs and proxies. Android stores
the pairing code in `SharedPreferences` (`MODE_PRIVATE`, `allowBackup`
off — better, but still plaintext at rest). The MCP wrapper takes the code
from the `BRIDGE_TOKEN` environment variable, which in practice means
plaintext in the MCP client's config JSON (`mcp/README.md` shows exactly
that). None of this is unusual for a prototype, but a password-equivalent
secret deserves at least restrictive file permissions and, on Windows,
DPAPI-style protection.

### 8.9 Desktop logging leaks typed text (Android does it right)

The project claims "typed text is never logged — only character counts"
(`README.md`, `SECURITY.md`). Android honours this: `logSummary` in
`BridgeServer.java` logs chars + method for `screen.type`/`paste_text` and
step counts for `screen.actions`. **Desktop does not.**
`BridgeHandler.do_POST` logs `Tool call: <name> <arguments JSON, first 160
chars>` for every call except most `screen.frame` polls — so the text of
`screen.type`, `screen.type_fast`, `screen.paste_text`, and `screen.actions`
paste/type steps is written to the dashboard log and to
`activity-log.txt` in the approved folder. The bar-chat path logs tool
arguments the same way (`gemini_chat`), and voice transcripts are logged in
full (`Voice heard: …` in `ControlBar._voice_done`). Worse, the activity
log lives **inside the approved folder** on both platforms, so anyone with
the code and File Access (default ON) can read the log back through
`files.read` — including, on desktop, snippets of everything typed through
the bridge. This is the clearest example of the two implementations
drifting apart on a stated security property.

### 8.10 Smaller issues worth recording

- **Files/apps/device default ON** (both platforms, section 6): a fresh
  install with the server started immediately exposes device info, the app
  inventory, app launching, and approved-folder reads to code-holders,
  before the user has made any explicit choice. The approved folder starts
  with only sample files, which limits the blast radius, but the log file
  (8.9) accumulates there.
- **Persisted Screen Control** (section 6): leaving control on is sticky
  across restarts/reboots on both platforms; only emergency disconnect or
  manually toggling off clears it. Android at least re-shows the border;
  desktop autostart makes the exposure unattended.
- **Unsigned / debug-signed binaries:** Windows EXE unsigned (SmartScreen
  warning; SignPath application in progress per `README.md`), Android
  debug-signed (`android/build.sh` generates a debug keystore with the
  well-known `android` password if absent). Users are trained to click
  through warnings, and update authenticity rests on the download channel.
- **Hand-rolled Android HTTP:** header parsing, `Content-Length` counted in
  chars while the body is read through a UTF-8 `Reader` (multi-byte text
  can misalign the read), no chunked encoding, no keep-alive
  (`Connection: close`). Works with curl/clients tested; fragile beyond
  that.
- **Discovery/schema drift** between platforms (section 4) and the stale
  MCP tool list (5.3) mean clients cannot rely on one contract.
- **Primary monitor only** on desktop (coordinates, screenshot); admin
  windows cannot be clicked unless the agent runs elevated; anti-cheat may
  block synthetic input (`desktop/README.md` — documented honestly).
- **Android limits:** screenshot needs API 30+ and is rate-limited ~1/sec;
  secure screens blank; rotation mid-stream keeps the original capture
  size; `dataSync` foreground-service cap on Android 15+; accessibility
  use is heavily restricted by Play Store policy, so this is a sideload
  design.
- **No audit integrity:** the activity log is a plain append-only text file
  in a folder the bridge itself can expose; nothing prevents tampering by
  anything running as the user, and there is no structured record (who,
  when, result) beyond timestamped lines.

## 9. Android parts in depth

### 9.1 Accessibility service (`BridgeAccessibilityService.java`)

Config (`android/res/xml/accessibility_service_config.xml`):
`canPerformGestures`, `canRetrieveWindowContent`, `canTakeScreenshot` all
true; event types limited to window-state-changed and view-focused;
50ms notification timeout. The user must enable it manually in Settings
(Android 13+ may require "Allow restricted settings" for the sideloaded
app first); the app can only link to Settings and report status. Even
enabled, gestures only run while the in-app Screen Control toggle is on —
the server gate runs first (`BridgeServer.handleCall`), and screen tools
return a clear "accessibility service not enabled" error with fix steps if
the toggle is on but the service is off.

What it does:

- **Gestures** via `dispatchGesture` with a completion latch (duration +
  3s timeout): tap (60ms stroke), long-press (300–5000ms), swipe
  (80–5000ms), all from normalized coordinates clamped to the real display
  size. No cursor glide — gestures fire immediately (v0.6 change).
- **Visible indicator:** a full-screen, non-touchable, non-focusable
  `TYPE_ACCESSIBILITY_OVERLAY` window (no draw-over-apps permission
  needed) drawing only an ~8dp rainbow gradient border (sweep gradient,
  hue rotating, soft glow) plus transient tap ripples (expanding white +
  rainbow rings, ~450ms) and swipe-trail dots. Redraws ~12fps idle,
  ~60fps while a ripple is alive. Shown/hidden to match the Screen Control
  toggle; hidden instantly on toggle-off/emergency disconnect.
- **Text input (v0.7):** finds the focused editable node (input-focus node
  first, then a depth-bounded tree walk), then `ACTION_SET_TEXT` for
  one-shot character-exact typing, with clipboard + `ACTION_PASTE`
  fallback for custom editors that reject set-text; append vs replace
  semantics; hint text distinguished from real text; previous clipboard
  restored after ~400ms. `screen.key` maps to global actions
  (back/home/recents/notifications/quick settings) and node actions
  (IME enter/newline, delete, clear, select-all via selection range, copy,
  cut, paste). Only the focused editable is ever touched;
  `onAccessibilityEvent` deliberately reads nothing — though
  `canRetrieveWindowContent=true` means the *capability* to read window
  content exists and a future/compromised build could use it; the current
  code does not.
- **Screenshot:** `takeScreenshot()` (API 30+), border hidden ~90ms before
  capture and restored after, hardware buffer copied to a software bitmap,
  downscaled to the requested max width. The live stream, by contrast,
  deliberately shows the border.

### 9.2 MediaProjection streaming (`ScreenStreamer.java`, `BridgeService.java`)

- Turning Screen Sharing on launches Android's system consent dialog
  **every session** — enforced by Android, cannot be bypassed or persisted;
  denial leaves sharing off with a logged reason. The foreground service
  promotes to `mediaProjection` type before creating the projection
  (Android 14+ rule), and a persistent "screen LIVE" notification shows
  while capturing. Stopping from the system cast chip fires the projection
  `onStop` callback, which clears the permission and logs it.
- Capture: virtual display (`AUTO_MIRROR`) into an `ImageReader`
  (RGBA_8888, 2 buffers) on a dedicated handler thread; default max 720px
  wide, JPEG quality 60, throttled to a 10fps target; row-padding handled;
  latest JPEG + timestamp kept in memory under a lock with wait/notify for
  stream clients. **Frames are never written to disk.**
- Live retuning: `screen.frame {quality, maxWidth, fps}` clamps to
  20–95 / 320–1440 / 1–15; a width change resizes the virtual display and
  swaps the `ImageReader` on the capture thread (blocking up to ~2s) so
  subsequent frames really are the new size. Config survives stop/start.
- `screen.frame` returns the newest frame immediately with `ageMs` — no
  1/sec screenshot limit — and logs only the 1st and every 100th call to
  avoid spam. `/stream` clients each wait for frames newer than the last
  one sent, so slow clients skip rather than queue.
- Honest limits (documented): frame delivery is fast (<200ms locally), but
  AI decision time per step is seconds — navigation yes, real-time gaming
  no. Secure/DRM content captures blank. Rotation keeps the original
  capture geometry until sharing restarts.

## 10. MCP wrapper (`mcp/universal_bridge_mcp.py`)

A single-file, zero-dependency stdio MCP server. The MCP client (Cursor,
Claude Desktop) launches it with two environment variables: `BRIDGE_URL`
(e.g. `http://100.x.x.x:8765`) and `BRIDGE_TOKEN` (the pairing code). It
implements `initialize`, `tools/list`, `tools/call`, and `ping` over
newline-delimited JSON-RPC, advertising protocol version from the client
(default `2024-11-05`).

Strengths:

- **Real image content:** `screen_frame`/`screen_screenshot` results are
  returned as MCP image blocks (plus a text line with width/height/ageMs/
  fps metadata), so the model actually sees the screen.
- **Good instructions:** the `initialize` instructions tell the model the
  border/ripple semantics, to prefer `screen_frame` over the rate-limited
  screenshot, to look before every tap and verify after, and never to
  send/post/buy/delete or open banking/password screens without explicit
  user instruction. Tool descriptions repeat the look-first rule.
- **Actionable errors:** 401 → "code wrong or regenerated, ask the user";
  403 → "toggle is OFF, stop and ask"; unreachable → checklist (bridge
  started, same Wi-Fi/Tailscale, current IP). 20-second HTTP timeout.

Weaknesses:

- **Stale tool list** (section 5.3): 14 tools, missing everything added in
  Android v0.7/desktop v0.3 (type, paste, key, actions, click_verify,
  scroll, frame_region/config, shutdown). An MCP client cannot type at
  all — a major functional gap versus the HTTP API.
- **Name mapping** is `replace("_", ".", 1)`, which happens to work for the
  current 14 names but is a convention, not a table.
- **Image MIME type is hardcoded** `image/jpeg`; correct for Android,
  wrong for a desktop agent without Pillow returning PNG.
- **Token handling:** plaintext in client config (8.8); no support for
  code regeneration mid-session beyond the 401 message.
- It works against the desktop agent unchanged if `BRIDGE_URL` points at
  the PC (`desktop/README.md`), subject to the tool-list limits above.
  ChatGPT cannot connect to a local MCP server directly (needs a public
  HTTPS relay) — documented in `mcp/README.md`.

## 11. What works well (keep these)

1. **Visible control as a first-class feature.** Rainbow border on both
   platforms, tap ripples/swipe trails on Android, pill bar with mic +
   stop on desktop, persistent Android notification, dashboard status.
   The desktop overlay engineering (no-activate, click-through, topmost
   re-assert, invisible-UI fallback strips, DPI awareness before window
   creation) shows real care: the indicator must never steal focus, rescale
   the desktop, or silently disappear.
2. **Emergency disconnect that actually revokes.** One tap/button/voice
   "stop": server stopped, control + sharing off, border hidden, pairing
   code regenerated (desktop) or cleared (Android). A leaked code is dead
   from that moment. This is the single most important safety control and
   it is implemented properly.
3. **Server-enforced permissions.** The gate is in the dispatcher, not the
   UI: a client cannot talk its way past a disabled toggle, and denial is
   a clean 403 with a reason. Screen control/sharing default OFF.
4. **Approved-folder traversal block.** Both platforms canonicalize/
   realpath the target and require it to stay inside the approved folder,
   with a 1MB read cap. Simple, correct, and tested by design intent.
5. **Typed text not logged (Android).** Character counts + method only, in
   both the on-screen log and the file. This is the right rule — desktop
   just fails to follow it (8.9).
6. **Focus guard + verify tools.** Desktop results carry foreground window
   and true cursor position; `screen.click_verify` proves a click changed
   the screen (region hash inset from the animated border); batch
   `screen.actions` returns per-step ok/ms/foreground. These come from
   live-session lessons documented in `desktop/README.md` and make the
   agent controllable rather than guessy.
7. **Honest documentation.** `SECURITY.md` and the READMEs state the
   prototype limits plainly: 6-digit code, no TLS, no rate limiting,
   unsigned binaries, latency reality, what the bar can and cannot embed.
   A user who reads them knows exactly what they are running.
8. **Zero-dependency, single-file builds.** Trivial to audit, trivial to
   install, no account, no cloud, no cost. The whole desktop agent can be
   read in one sitting — which is also how the weaknesses above were found.
9. **Android platform respect.** Per-session MediaProjection consent,
   user-enabled accessibility, foreground-service notification with Stop,
   `allowBackup="false"`, frames in memory only, clipboard restoration
   after paste on both platforms.
10. **No shell tool.** The fixed tool surface is a deliberate boundary;
    control is powerful but enumerable and loggable.

## 12. What Link To Link changes

Link To Link (`~/workspace/link-to-link/link2link.py`, v1.0, built 2026-12-24) is a
fresh implementation inspired by Universal Bridge under its MIT license —
same protocol shape (`GET /tools`, `POST /tools/call`, `X-Bridge-Token`
header) so clients feel familiar — with a new UI, stronger security
defaults, approvals, an audit log, and a Linux (Kali) agent alongside
Windows. The table below is grounded in `link2link.py` as it stands; rows
marked "retained risk" are honest non-changes that still need the private-
network deployment rule.

| Area | Universal Bridge (original) | Link To Link (new build) | Why |
|---|---|---|---|
| Pairing secret | 6-digit code, `random.randint` / `java.util.Random`, never expires | 12-character token (`XXXX-XXXX-XXXX`, uppercase+digits) from `secrets.choice` (CSPRNG), 24-hour TTL (`token_ttl_hours`) | ~62 bits vs ~20; a leaked token dies on its own |
| Auth failures | Unlimited guesses, 401 only | Rate limiting: 5 failures per IP per 5 minutes → locked out (`rate_limited`/`note_failure`); constant-time compare available via `hmac` | Makes online guessing impractical even if the port is reachable |
| Default permissions | Files/apps/device **ON**; desktop power **ON** | Only Device Info is ON by default; every other permission is OFF (`files`, `apps`, `screen_control`, `screen_sharing`, `clipboard`, `power`) | Fresh install exposes almost nothing until JD opts in |
| Autostart | Desktop autostart + bridge auto-on **default ON** (HKCU Run) | `autostart: False` by default | No silent persistence; JD turns it on deliberately |
| Remote shutdown | Available by default (power ON) | `power` OFF by default + approval required | Shutdown is consequential, not a default |
| Per-action approvals | None; toggles only | `approvals_required: True`, `hands_free: False`; consequential tools (`apps.open`, `files.write`, `files.upload`, `clipboard.set`, `device.shutdown`, `screen.type`, `screen.paste_text`) need JD's approval tap unless he enables hands-free | Looking ≠ acting; state-changing actions get a human gate |
| Audit log | Plain-text `activity-log.txt` inside the approved folder (readable via `files.read`; desktop logs typed text) | Structured `link2link_audit.jsonl` next to the app, outside the approved folder; `audit.recent` tool to read it back | Tamper-evident-er, queryable, not exposed by file access; typed text must stay out (chars only, Android rule) |
| Config secrets | Pairing code + Gemini key plaintext, default permissions | Token still in `link2link_config.json` (plaintext — retained risk) but `chmod 600` on Linux; no Gemini key stored (no bar chat) | Smaller secret surface; Windows DPAPI remains a future step |
| Port | 8765 both platforms | 8766 default | Can run beside Universal Bridge during migration/testing without clashing |
| Platforms | Android + Windows | Windows + Linux (Kali) desktop agent; Android not in v1 scope | Matches JD's HP ProBook dual-boot; phone control is a later decision |
| Tool surface | 26 desktop / 19 Android / 14 MCP (stale) | 27 tools incl. new `device.stats`, `device.processes`, `files.write`, `files.upload`, `windows.list`, `windows.focus`, `clipboard.get/set` (own permission), `audit.recent`; MCP wrapper kept in step with the agent | Fills real gaps (window management, stats, file delivery) with permissions/approvals attached |
| Clipboard | Implicit via `type_fast`, no permission, crash-prone `ctypes` (8.6) | Explicit `clipboard` permission (OFF default), approval for `clipboard.set` | Clipboard is sensitive (passwords live there); it gets its own gate |
| `apps.open` | Desktop accepts raw `{path}` → `os.startfile` unchecked | Launch by `{name}` from the discovered list, approval required | Closes the arbitrary-path launch hole (8.7) |
| Voice / Gemini bar chat | Built in; Gemini key in config + URL; transcripts logged | Not carried over in v1 | JD's control path is Muse over the bridge/MCP; less secret surface, less logging risk |
| Bind address / transport | `0.0.0.0`, plain HTTP | Still `0.0.0.0` + plain HTTP (retained risk) | Tailscale/private-network rule still applies; firewall to Private/Tailscale interface and never port-forward. TLS or interface binding is the top future hardening item |
| Visible control + emergency stop | Rainbow border, pill, disconnect regenerates code | Kept as design requirements: visible indicator while control is active, one-tap disconnect that regenerates the token | The original's best ideas (section 11) are non-negotiable |

### Release-blocking checks carried over from this analysis

1. **`ctypes` signatures (8.6):** every Win32 call in Link To Link must declare
   pointer-sized `restype`/`argtypes` (clipboard, GDI capture, window
   enumeration) and be exercised on JD's actual 64-bit Windows before any
   "final" claim — the `type_fast` access violation must be impossible by
   construction, not by luck.
2. **Logging rule (8.9):** typed/pasted/clipboard text never enters the
   audit log — character counts only — verified by test, on every path
   including batches and approvals.
3. **Defaults test:** a fresh config must come up with only `device` on,
   autostart off, approvals on, hands-free off.
4. **Auth test:** wrong-token attempts must trip the rate limiter; expired
   tokens must be rejected; emergency disconnect must invalidate the old
   token immediately.
5. **Traversal test:** `files.read`/`write`/`upload` must refuse anything
   outside the approved folder, including `..`, absolute paths, and
   symlinks.

---

*Analysis based solely on reading the clone at
`~/workspace/repo-checks/universal-bridge` (MIT, Muhammad Sufiyan) and
`~/workspace/link-to-link/link2link.py` for the comparison table. No code from
the original was copied into Link To Link; protocol compatibility is by design.*

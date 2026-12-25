# Link To Link v1.3

![Link To Link app](docs/app-screenshot.png)

**Give any AI chatbot/agent the power to access your own computer and execute commands on it — visibly, with your permission.**

Link To Link is an open-source bridge for Windows, Linux (Kali/GNOME/KDE/X11/Wayland) and Android. Your AI agent connects over your private network (Tailscale recommended) with a token, then it can see the screen (live MJPEG stream + frames), click, type, scroll, open apps, read/write files, run approved commands and use 36 tools — every consequential action waits for your approval tap, with Pause and emergency stop always available.

Works with AI agents that can call HTTP/MCP tools, for example: **Muse, Claude Code, Codex, ChatGPT-based agents, Gemini-based agents, Cursor, Windsurf, OpenCode, Aider, and any custom MCP/HTTP agent.** If your agent can send an HTTP request with a header, it can drive Link To Link.

A free, open-source alternative to Skydive-style live device control — your device, your token, your approvals, no cloud middleman.


## Quick Setup — copy, paste, run

### Windows
```bat
git clone https://github.com/jdbhai096/Link-To-Link.git
cd Link-To-Link
run_windows.bat
```
No git? Download ZIP from the green Code button, extract, double-click `run_windows.bat`. Needs Python 3.10+ from python.org.

### Linux / Kali
```bash
git clone https://github.com/jdbhai096/Link-To-Link.git
cd Link-To-Link
chmod +x run_linux.sh
./run_linux.sh
```
Wayland GNOME packages if the app asks:
```bash
sudo apt install python3-gi python3-gi-cairo gir1.2-gstreamer-1.0 gir1.2-gst-plugins-base-1.0 gstreamer1.0-pipewire gstreamer1.0-plugins-base gstreamer1.0-plugins-good xdg-desktop-portal xdg-desktop-portal-gnome
```

### Then connect your AI agent
1. In the app turn ON only needed permissions, keep Approvals ON, press Start Link.
2. Copy the token shown.
3. Give your agent: `http://<your-tailscale-ip>:8766` + header `X-Bridge-Token: <token>`
4. Agent calls `/tools` to discover, `POST /tools/call` to execute, `/stream` for live screen.

Full details: [SETUP.md](SETUP.md)

License: MIT.


v1.3 change 6 (2026-12-25): Skydive overlay panel REMOVED completely at JD order - the change 4/5 robot/Sigma top panel, its eye/head tracking, drag handling and bundled sigma.png are gone; back to change 3 behavior exactly (visible control = rainbow border while live + tap ripple where the AI clicks, nothing else on screen). CPU optimization (change 3), built-in screen.parse (change 2) and stale-frame fix (change 1) unchanged.

v1.3 (change 10 of 10 from v1.2, 2026-12-25): OmniParser `screen.parse` - read-only UI-element detection (microsoft/OmniParser) on an internally captured frame, returning elements {id,type,content,bbox,center} normalized 0..1 so the agent clicks exact centers with screen.click. Permission screen_sharing, Pause-gated, no approval (read-only). OmniParser is EXTERNAL and optional: nothing bundled, never auto-downloaded/installed, no public server, old AGPL ultralytics detector not used. JD installs it himself and approves the install: `git clone https://github.com/microsoft/OmniParser.git`, `pip install -r requirements.txt` in that checkout, weights microsoft/OmniParser-v2.0 into `weights/` (`icon_detect_v3/model.pt` from refs/pr/37 + `icon_caption_florence/`), then set env `LINK2LINK_OMNIPARSER_DIR` to the checkout (or `omniparser_dir` in link2link_config.json) and restart. Without it, screen.parse returns available:false, empty elements, the exact missing piece and install steps - never guessed coordinates. 36 tools total.

v1.3 change 3 (2026-12-25): CPU optimization ONLY, same behavior exactly, no feature change (JD Kali python3 ~51% while Chrome played video). Root cause: the PipeWire pipeline videoconvert+jpegenc-encoded EVERY monitor frame (up to 60fps, full 1920x1080) while the sharing loop only pulls 2fps on Linux. Fix: `videorate drop-only=true` + framerate caps at the existing stream cap BEFORE videoconvert/jpegenc (~30x fewer encodes; delivered fps/size/quality unchanged, drop-only never duplicates static frames). Plus: already-JPEG portal frames are no longer decoded+re-encoded in Python when no resize is needed (header-only size parse), static-screen resized results and black-frame verdicts are cached for identical bytes, JPEG resize/black-check use decoder DCT draft downscale, and built-in parse region boxes use exact-output C-speed primitives (row slicing, big-int dilation, regex run-length union-find; verified identical boxes vs change 2, ~460ms -> ~36ms on a busy synthetic 1080p frame in the build sandbox). Click mapping/frame_w untouched (no pipeline videoscale, deliberately). Real Kali CPU drop to be confirmed in JD's live test.

v1.3 change 2 (2026-12-25): lightweight BUILT-IN `screen.parse` - stdlib only, no torch/OmniParser download (that install filled JD's Kali disk). Default engine=auto: external OmniParser only if already configured, otherwise built-in. Built-in returns OCR word elements via system `tesseract` IF already installed (never auto-installed; optional small `sudo apt install tesseract-ocr`) plus edge-cluster `region` boxes (clickable text/icon/button clusters, no semantic label) from pure image analysis. Decoding via Pillow/ffmpeg if present, else stdlib PNG decoder. If neither OCR nor regions can run: available:false with exact missing piece, no guessed coords. engine=builtin|omniparser forces one path.

Change 1 toward v1.4 / v1.3 change 1 (2026-12-25): stale portal frame fix - JD live Kali GNOME: screen.frame returned the same old JPEG for minutes (ageMs 0) while device.info/stats were live. Root cause: PipeWire pipeline had no leaky queue, so jpegenc backlogged old frames, and a pull timeout returned the cached last frame restamped fresh. Fix: `queue leaky=downstream max-size-buffers=1` before videoconvert/jpegenc (drop old frames before encoding), drain-to-newest on every pull, cached frame keeps its real capture ts (honest ageMs + `stale` flag in screen.frame, sharing loop never restamps), and a cache older than 4s with no new sample rebuilds the pipeline on the same approved session (15s cooldown, no new popup), falling back to a fresh portal Screenshot frame or an honest stale error - never stale-as-live.

Change 9 toward v1.3 (2026-12-25): Linux UI full-size fix - JD live Kali GNOME: app opened small, sidebar tiny/separate, unlike Windows full-filled UI. Linux Tk reports 96dpi at GNOME 150%, so scale stayed 1.0. UI scale now grows toward real display size (1920x1080 -> 1.38), window opens 94%x92% of display, sidebar 21% proportional, home column 72%. Rounded pills, purple/white themes, no floating bar unchanged.

Change 8 toward v1.3 (2026-12-25): GNOME fractional-scaling pointer fix - JD live test at 150% landed clicks at 67% of target. Start stream size is logical (1280x720) while PipeWire frames are stream pixels (1920x1080) and mutter divides NotifyPointerMotionAbsolute coords by scale. Input now maps in stream-pixel (frame) size, clamps the absolute move to the logical size (portal rejects beyond it) and covers the remainder with NotifyPointerMotion relative motion; KDE converts to logical. device.info/screen size report the real frame size once captured.

Change 7 toward v1.3 (2026-12-24): JD's GNOME portal session started but capture failed with `'GstAppSink' object has no attribute 'try_pull_sample'` - the GstApp typelib was not loaded. The app now does `gi.require_version("GstApp", "1.0")` and imports GstApp before building the PipeWire pipeline, with a `try-pull-sample` action-signal fallback if the method is still missing. Install messages now include `gir1.2-gst-plugins-base-1.0`.

Change 5 toward v1.3 (2026-12-24): JD's Kali Xfce Wayland portal offers no RemoteDesktop keyboard/pointer devices (grim blocked, spectacle needs KWin), so capture now falls back to a ScreenCast-only portal session (CreateSession/SelectSources/Start on ScreenCast, no SelectDevices) with click/type/scroll via ydotool, plus org.freedesktop.portal.Screenshot single-frame as last capture fallback. Install message auto-suggests xdg-desktop-portal-gtk + xdg-desktop-portal-wlr + ydotool/wl-clipboard on Xfce/labwc/wlroots, -kde on KDE, -gnome on GNOME. Silent, probe-once, X11 unchanged, never gnome-screenshot/flameshot. Real-portal test on JD's Kali still pending (fake-session/absence tested here).


Change 4 toward v1.3 (2026-12-24): Wayland portal capture+control - grim is blocked on GNOME/KDE and xdotool cannot control native Wayland apps, so when grim/spectacle fail the app opens ONE xdg-desktop-portal RemoteDesktop+ScreenCast session (CreateSession -> SelectDevices keyboard|pointer -> SelectSources monitor with persist_mode/restore_token -> Start: approve the system popup once; the restore token is kept in link2link_config.json next to the app, 0600, never logged). Frames come via OpenPipeWireRemote + GStreamer pipewiresrc -> videoconvert -> jpegenc -> appsink (gst-launch-1.0 tmp-file fallback, deleted immediately); click/move/scroll/key/type use NotifyPointerMotionAbsolute/NotifyPointerButton/NotifyPointerAxis/NotifyKeyboardKeysym on the same session (basic-ASCII keysyms, clipboard paste for complex text), ydotool fallback. Install: `sudo apt install python3-gi python3-gi-cairo gir1.2-gstreamer-1.0 gir1.2-gst-plugins-base-1.0 gstreamer1.0-pipewire gstreamer1.0-plugins-base gstreamer1.0-plugins-good xdg-desktop-portal xdg-desktop-portal-gnome` (KDE/Plasma: `xdg-desktop-portal-kde` instead of `-gnome`). Missing gi/Gst/portal = clear named Activity/UI error with that command, probe-once cached, no popup/sound/black-frame loop, never gnome-screenshot/flameshot. X11 unchanged. Real-portal test on JD's Kali still pending (no portal in the build sandbox; absence path + fake-session dispatch tested).

Change 3 toward v1.3 (2026-12-24): Wayland support - JD's Kali session is Wayland (confirmed), so X11 capture returned black. On Wayland the app now captures with grim first (silent, wlroots), then spectacle -b -n; gnome-screenshot/flameshot never (sound). Click/type/key/scroll use ydotool if present (needs ydotoold), clipboard uses wl-copy/wl-paste. Honest limit: GNOME/KDE may block grim via portal restrictions, and xdotool cannot control native Wayland apps - for full control install grim/ydotool (`sudo apt install grim ydotool wl-clipboard`) or log in with an X11/Xorg session at the login screen. Clear instruction shown in Activity/UI error, probe-once, black fallback, 2fps kept.

Change 2 toward v1.3 (2026-12-24): black-frame detection - if a capture tool returns a black/near-black frame (ffmpeg x11grab on wrong DISPLAY/Wayland), it is skipped and the chain falls through to the next silent tool (import, maim, grim, scrot -z) in the same call; last good tool is tried first next time; fallback logged once in Activity; each tool probed at most once per session (no 60s re-probe, no once-per-minute sound), working tool cached. DISPLAY/XAUTHORITY defaults ensured for capture children.

Change 1 toward v1.3 (2026-12-24): scrot beeps by default - capture order now ffmpeg x11grab, ImageMagick import, maim/grim, scrot LAST with -z silent; Linux sharing capped 2fps; Activity tab refresh coalesced/tail-read so it no longer freezes while sharing.

Let your AI see and control **your own** Windows or Kali/Linux PC — visibly,
with your permission, approvals for consequential actions, and an instant stop.

Built for JD (JD's AI Studio). Fresh implementation inspired by the
MIT-licensed Universal Bridge by Muhammad Sufiyan — see `docs/ANALYSIS.md`
for the A-to-Z analysis of the original and `LICENSE-ORIGINAL.txt` for
attribution. The original project was not modified.

Renamed to **Link To Link** at JD's order on 2026-12-24. This is a rename
only — version stays v1.0 and the change count was unchanged (0 of 10).

UI rebuilt Jiwa-style at JD's order on 2026-12-24 (change 2 of 10 toward
v1.1), matching his Jiwa reference photos: very dark charcoal theme,
sidebar with grey active pill, Light/Dark/Auto
segmented control, top bar with center status pill, teal Approvals-on/
Hands-free text, orange update icon, Pause and ■ Stop Esc (Esc key =
emergency stop), Home hero with waveform, "What can I do for you?",
rounded token bar (tap copies connect info) and suggestion chips.
(The floating bar overlay and its sidebar toggle from that build were
removed completely in change 9 at JD's order — see below.)
Only Device Info is ON by default; every other permission is OFF.

## What is new vs Universal Bridge

- **Windows + Kali/Linux** in one agent (original desktop agent is Windows-only)
- **New UI**: Jiwa-style charcoal sidebar (Home / Permissions / Approvals /
  Activity / Settings), Pause + emergency stop in the app window (Esc too)
- **Stronger token**: 12 characters from A-Z + 0-9 (36-symbol alphabet,
  about 62 bits, generated with Python `secrets`; original: 6-digit code),
  constant-time check, **per-IP rate limiting** (5 wrong tries lock only
  that IP for 5 minutes, not globally), **24h token expiry**
- **Safe defaults**: Only Device Info is ON by default; every other permission is OFF; auto-start OFF;
  remote shutdown OFF (original: files/apps/device/power + autostart default ON)
- **Approvals**: open app / write or upload file / type / paste / set clipboard /
  shutdown wait for JD's Approve tap (hands-free is explicit opt-in);
  no tap within 10 minutes = denied automatically (timeout defaults to deny)
- **Pause** gates screen, files, apps, clipboard and shutdown (only device
  info, audit and cancelling a shutdown still work); emergency disconnect
  regenerates token
- **Bind option** in Settings (and `--bind`): `0.0.0.0` all interfaces
  (default, LAN + Tailscale — firewall Private only, never port-forward),
  `127.0.0.1` this PC only, or the Tailscale 100.x address only
- **Visible control**: rainbow border around the screen while control
  is live, and a tap ripple where the AI clicks/taps (no floating bar)
- **Files**: write max 1MiB, upload max 10MiB, existing files are never
  silently overwritten (`overwrite: true` required, shown on approval)
- **apps.open** is allowlist-only (exact name from apps.list, no shell,
  shell launchers refused); typed/pasted/clipboard content is never
  written to the audit log, `audit.recent`, or the startup log
- **Stream limits**: max 2 concurrent `/stream` clients, capture fps
  capped at 15 (default 10), one shared capture loop
- **MCP wrapper** (`mcp/link2link_mcp.py`) carries full input schemas for
  all 36 tools, identical to the schemas served by `GET /tools`
- **Audit log** viewer + `audit.recent` tool (JSONL on disk)
- **New tools**: device.stats, device.processes, files.write, files.upload,
  windows.list, windows.focus, clipboard.get/set, multi-monitor count
- Protocol stays compatible: `GET /tools`, `POST /tools/call`,
  `X-Bridge-Token` header — Bunty connects the same way over Tailscale.
  Default port **8766** (so it can run beside the original on 8765).

## Run — Windows

1. Install Python from python.org, tick "Add python.exe to PATH".
2. Double-click `run_windows.bat`.
3. Press **Start Link**, allow firewall on **Private networks** only.
4. Turn on only the permissions you want. Note the token, do not share photos of it.

## Run — Kali / Linux

```bash
sudo apt install python3-tk xdotool scrot xclip wmctrl
# Wayland (GNOME/KDE) portal capture+control:
sudo apt install python3-gi python3-gi-cairo gir1.2-gstreamer-1.0 gir1.2-gst-plugins-base-1.0 gstreamer1.0-pipewire gstreamer1.0-plugins-base gstreamer1.0-plugins-good xdg-desktop-portal xdg-desktop-portal-gnome grim ydotool wl-clipboard
# KDE/Plasma: xdg-desktop-portal-kde instead of -gnome; Xfce/labwc: xdg-desktop-portal-gtk xdg-desktop-portal-wlr ydotool wl-clipboard instead of -gnome
chmod +x run_linux.sh
./run_linux.sh
```

No display/Tk? `python3 link2link.py --headless` runs the server only.
Copy `link-to-link.desktop` to `~/.local/share/applications/` for a menu entry
(adjust the path inside if you put the folder elsewhere).

## Connect (Bunty / any AI client)

Put PC and client on the same **Tailscale** network (free). Never port-forward
8766 to the internet — the token is the only credential and traffic is HTTP,
safe inside Tailscale's encrypted tunnel, unsafe on the open internet.

```
curl http://<tailscale-ip>:8766/tools -H "X-Bridge-Token: XXXX-XXXX-XXXX"
curl -X POST http://<tailscale-ip>:8766/tools/call \
  -H "X-Bridge-Token: XXXX-XXXX-XXXX" -H "Content-Type: application/json" \
  -d '{"name":"device.info","arguments":{}}'
```

Consequential tools return `202 approval_pending` with an `approval_id`;
JD approves in the app, then re-call with `"approval_id": "..."` in the body.
Poll `GET /approvals/<id>` for status.

## Honest limits

- Frames are JPEG (Windows: GDI+ built into Windows; Linux: PIL/ffmpeg if
  present, else PNG). X11 needs `scrot` (or maim/grim/ImageMagick/ffmpeg);
  Wayland uses grim/spectacle where allowed, else the xdg-desktop-portal
  + PipeWire session (change 4, approve the popup once).
- Admin windows need the agent run as administrator on Windows.
- JD's Windows test 2026-12-24: connected, device.info OK; screenshot hit
  an OverflowError (missing BitBlt/GetDIBits ctypes signatures) — fixed in
  change 4; retest connected and screenshot worked (BMP). Live-stream/JPEG
  change 5 retest pending. Kali test still pending.
- Version rule: decimal versions, bump after 10 modifications. v1.1 = change 10 of 10 complete (2026-12-24).

## Creator / Contributor

**JD** — creator of Link To Link, **JD's AI Studio, Pakistan**. Designed at
JD's direction for his Windows + Kali HP ProBook, developed under his rules.
See `CONTRIBUTING.md`. Inspired by the MIT-licensed Universal Bridge by
Muhammad Sufiyan (attribution in `LICENSE-ORIGINAL.txt`); fresh
implementation, original project untouched.

## Completeness vs the original repo (change 3 of 10, 2026-12-24)

At JD's correction, every part of the original repo (hidden and showing)
was audited and carried over in JD's own adapted form: CONTRIBUTING,
SECURITY, LICENSE, .gitignore, .github release workflow, docs landing
page, icons, version_info, desktop/mcp READMEs.

Honestly **not** carried over:
- **Android app** — planned, not in v1 (`android/README.md` says so).
- **Promo video/poster** — not made yet; no original media copied.
- **SignPath application** — not applied; EXE is unsigned (`SIGNPATH-NOTE.md`).

Version stays v1.0; this completeness pass is change 3 of 10 toward v1.1.

## Screenshot OverflowError fix (change 4 of 10, 2026-12-24)

JD's real Windows test: `screen.frame` / `screen.screenshot` returned
`OverflowError: int too long to convert`. Root cause: `BitBlt` and
`GetDIBits` had no ctypes argtypes, so 64-bit HDC/HBITMAP handles were
converted as 32-bit int. Fixed by signing every GDI/user32/kernel32 call
(capture, cursor, mouse, keys, clipboard, windows, memory) with
c_void_p handle types. Version stays v1.0; change 4 of 10 toward v1.1.

## Live screen sharing + JPEG frames (change 5 of 10, 2026-12-24)

JD caught a missing part: the original Universal Bridge desktop has live
screen sharing (`GET /stream` MJPEG, capture loop target 10 fps, 1280px
quality 55, `screen.frame_config`), and Link To Link's `screen.frame`
returned a huge BMP (~4.9 MB base64) that was slow over Tailscale. Fixed:

- `GET /stream` MJPEG live stream: token auth, Screen Sharing permission
  required, Pause/emergency stops it; capture loop target 10 fps, latest
  frame in memory only, nothing saved to disk.
- `screen.frame` / `screen.screenshot` return JPEG honouring
  `maxWidth`/`quality` (Windows via GDI+ ctypes, zero dependencies, PNG
  fallback; Linux via PIL/ffmpeg when present, else PNG).
- `screen.frame_config` tool sets stream width/quality/fps.
- Defaults/permissions/approvals unchanged. Version stays v1.0;
  change 5 of 10 toward v1.1. JD's Windows retest pending.

## Full feature audit (change 6 of 10, 2026-12-24)

JD ordered every feature/option checked. Backend audit
(`tests/audit_backend.py`, Xvfb): 181 PASS / 0 FAIL / 20 UNAVAIL
(xdotool/xclip/wmctrl missing in the test VM; gating + clear errors
verified). UI audit under Xvfb: every page/toggle/chip/pill option
checked. Fixes: emergency stop now closes the socket; approvals bound
to exact arguments with TTL; permission checked before approval;
files plain-names only (traversal blocked); Pause blocks windows too;
Linux key names corrected; auth/HTTP robustness; local IP probe;
visible start errors; scrollable Approvals; readonly Activity; pill
clamped + persisted; real autostart toggle (default OFF); real
Light/Dark/Auto themes persisted; scroll/actions protocol compatible
with the original. Added original desktop tools: screen.frame_region,
screen.tap, screen.long_press, screen.swipe, screen.back, screen.home,
screen.type_fast (36 tools total). Still honestly not built: voice/
Gemini bar chat, rainbow border, update check, Android app, promo,
code signing. Version stays v1.0; change 6 of 10 toward v1.1.
JD's Windows/Kali retest pending.

## Three-review debugging (change 7 of 10, 2026-12-24)

JD ordered the debugging from all three checks (Bunty audit + Glint +
Jarvis reviews), leaving Android app / promo / code signing for later:

- **Bind stated/enforced**: Settings bind option + `--bind`, validated
  IPv4, startup log/audit state the bind with the LAN/Tailscale warning.
- **Token documented**: A-Z + 0-9 alphabet (36 symbols), 12 characters,
  about 62 bits, `secrets`-generated (dashes add no entropy).
- **Rate limit is per-IP** (stated in code, UI, docs and the 429 reply):
  5 wrong tries lock only that IP for 5 minutes, never globally.
- **Pause gates everything consequential**: files, clipboard, apps and
  shutdown now block too, before any approval card; only device info,
  audit and shutdown-cancel still work while paused.
- **Approval timeout defaults to deny**: 10 minutes with no tap (or an
  approved request never re-called) expires and can never execute.
- **No typed/clipboard content in logs**: audit writes redact
  text/content/base64/token recursively, and `audit.recent` redacts
  again on read. The local approval card still shows JD what he is
  approving; that preview is never logged.
- **Upload/write rules**: write 1MiB, upload 10MiB (oversized base64
  rejected before decoding), no silent overwrite — `overwrite: true`
  required and shown on the approval card.
- **apps.open injection guard**: allowlist-only exact/unique match, name
  never reaches a shell, shell interpreters/`-c`/metacharacters refused.
- **Stream limits**: max 2 concurrent `/stream` clients (3rd gets 429),
  fps capped at 15, one shared capture loop.
- **MCP full schemas**: all 36 tools with real properties/required
  fields, identical in the wrapper and `GET /tools` (parity tested).
- **Tap ripple + rainbow border** built in Tkinter: ring flashes where
  the AI taps/clicks; rainbow strips frame the screen while control is
  live and not paused. Windows/Kali visual check still JD's to confirm.
- **One exact default statement everywhere**: Only Device Info is ON by default; every other permission is OFF.
- Honestly still not built: voice/Gemini chat (mic shows an honest
  not-built message, no API key stored) and update check (no update
  server/endpoint exists, so none is faked), plus the JD-deferred
  Android app, promo and code signing.
- Version stays v1.0; change 7 of 10 toward v1.1. JD's Windows/Kali
  retest pending.

## DPI scaling fix (change 8 of 10, 2026-12-24)

JD's live Windows test found it: his panel is 1920x1080 at 150% display
scaling, but the app reported/captured 1280x720 and clicks landed at 2/3
of the intended position — Windows was virtualizing coordinates for a
process that had not declared DPI awareness. Now the app declares
Per-Monitor-V2 DPI awareness at startup (before the UI and any capture;
fallbacks: shcore per-monitor, then legacy system-DPI-aware), so
`device.info` / `screen.size` report the physical resolution (they also
return `dpiAwareness`), screenshots capture the full physical desktop,
and normalized (0..1) clicks map onto those same physical pixels.
Note: the app window itself may render smaller/sharper at >100% scaling
now that Windows no longer bitmap-stretches it. Version stays v1.0;
change 8 of 10 toward v1.1. JD's Windows retest pending.

## Floating bar removed (change 9 of 10, 2026-12-24)

At JD's order the floating bar is gone completely: the always-on-top
overlay pill itself and its "Floating bar" toggle in the sidebar are
both removed, along with the `floating_bar` / `pill_x` / `pill_y`
config keys (older saved configs have those keys dropped on load).
Visible control while the AI is controlling is now the rainbow screen
border plus the tap ripple where it clicks/taps; Pause and emergency
stop live in the app window (Esc = emergency stop). Version stays
v1.0; change 9 of 10 toward v1.1. JD's Windows/Kali retest pending.

## Dark purple UI (v1.1, change 10 of 10, 2026-12-24)

At JD's order the UI now matches his dark-purple reference: purple
sidebar with purple Home pill, top bar (Link To Link Live, center ready
pill + mic, Hands-free text + real orange toggle, Pause, Stop Esc),
rounded purple-glow Home card, purple waveform circle, two-tone
"What can I do for you?", token bar with tap-to-copy + mic + up button,
two real IP chips, purple Start Link pill, Copy token / New token /
Permissions pills, approvals-settings link, Pause control + red
Emergency disconnect. The floating bar and its toggle stay removed
(change 9) even though the reference image showed them. All controls
are real: token, IPs, hands-free toggle (synced with Settings) and
Light/Dark/Auto theme all work. This completes 10 changes, so the
version becomes **v1.1**. JD's Windows/Kali retest pending.

## Light theme white/lavender (change 1 of 10 toward v1.2, 2026-12-24)

At JD's order the Light theme now matches his white reference: white
sidebar, light-purple Home pill with purple label, light-lavender page,
white Home card, purple waveform circle with white bars and lavender
glow rings, black/purple "What can I do for you?", white token bar with
purple border and black up button, white IP chips and pills, purple
Start Link, white Pause control and red Emergency disconnect, black mic
circle in the top ready pill, orange Hands-free toggle. Dark theme stays
the dark-purple reference above; Auto follows the OS. The floating bar
and its toggle stay removed (change 9) even though the reference image
showed them. Version stays **v1.1**; this is change 1 of 10 toward v1.2.
JD's Windows/Kali retest pending.

## UI scaling at 150% (change 2 of 10 toward v1.2, 2026-12-24)

JD's photo of v1.1 on his 1920x1080 / 150% Windows showed the UI tiny
with cut sidebar text and box glyphs: DPI awareness (change 8) made
coordinates physical but Tk never scaled. Fixed: display DPI is read
(GetDpiForSystem, fallback GetDeviceCaps; `LINK2LINK_UI_SCALE` env
override for testing), `tk scaling` is set to dpi/72 so point fonts
scale, and every fixed layout size goes through `px()` = logical x
scale (clamped 1.0-2.0). Window opens 1280x800 logical, centred,
capped to the screen; sidebar widened so nothing is cut. Nav/chip
icons are now drawn shapes instead of font glyphs Segoe UI lacks.
Pause/Emergency match the reference exactly: two rounded pills side
by side below the card (white Pause control with pause bars, red
Emergency disconnect with stop square, equal height, fixed width),
top-bar Pause and Stop Esc pills; paused state reads Resume control.
Verified under Xvfb at simulated 150% (1920x1080) in both themes.
Version stays **v1.1**; change 2 of 10 toward v1.2. JD's Windows
retest pending - only it proves the real Segoe UI look at 150%.

## More rounded big buttons (change 3 of 10 toward v1.2, 2026-12-24)

At JD's order the four big elements are now properly rounded/circular:
Emergency disconnect, Pause/Resume control, the token/code bar, and the
up-arrow (enter) button beside the mic. Root cause of the old look: the
rounded-rectangle helper drew a smoothed spline through the corner
points, which shrinks the effective radius - even a radius = height/2
"pill" rendered with small corners. It now samples true corner arcs
(`rounded_rect_points`, radius clamped to half the smaller side), so
Pause/Emergency are full pills, the token bar radius went 20 -> 36
(near-pill, inner 17 -> 33) and the up button 14 -> 23 (a full circle).
Both themes, layout/scaling unchanged. Version stays **v1.1**; change 3
of 10 toward v1.2. JD's Windows retest pending.

## Speed (change 4 of 10 toward v1.2, 2026-12-24)

JD reported control felt slow. Measured on his link: ~0.8s Tailscale
round trip per call (network, cannot be removed in code), screenshot
~2.1s end to end. Fixes: (1) `screen.actions` accepts
`{screenshot:true, width, quality}` and returns the final JPEG frame in
the same response — click+type+enter+verify in ONE round trip instead
of two; (2) `width` is now honored as an alias of `maxWidth` in
frame_config/screenshot/frame/frame_region (width:960 was silently
ignored before, frames stayed 1280px); frame_config minimum width
lowered to 320; (3) HTTP/1.1 keep-alive + TCP_NODELAY (was HTTP/1.0,
fresh connection per call); (4) capture loop sleep is interruptible so
a new fps/width applies on the next frame; fps up to 15 honored.
Recommended fast settings: frame_config {width:960, quality:55, fps:15},
actions with screenshot:true width:960. Version stays **v1.1**;
change 4 of 10 toward v1.2. JD's Windows retest pending.

## Click fix (change 5 of 10 toward v1.2, 2026-12-24)

JD live on Windows: clicking a YouTube video thumbnail only showed the
hover preview and never navigated; foreground after a tap flipped to
Link To Link itself. Root cause: the tap-ripple overlay window was
spawned BEFORE the click, at the exact click point, so it could eat
the mouse-down; the rainbow border also re-lifted/re-topmosted its
strips every 160ms, stealing focus from the controlled app; and the
button hold was only 30ms. Fixes: ripple is shown AFTER the click
lands (all paths: click/tap/long_press/swipe/scroll/click_verify/
actions); border and ripple windows are click-through and
no-activate on Windows (WS_EX_TRANSPARENT | WS_EX_NOACTIVATE |
WS_EX_LAYERED via SetWindowLongPtr); border cycle only changes colour,
never lift(); mouse_click moves, settles 80ms, holds the button
~100ms. Version stays **v1.1**; change 5 of 10 toward v1.2. Only JD's
Windows retest can prove the thumbnail click now navigates.
Same change, JD order: ALL large buttons rounded. Approvals
Approve/Deny (plus Activity Refresh, Settings Change bind) were the
last square tk.Buttons; btn() now draws a full pill canvas (height
42, radius half height) in both themes, redrawn on theme switch.
Home chips/Pause/Emergency/top pills were already pills. No dialogs
exist in the app.
JD clarified the click must work like a real mouse everywhere
(buttons, links, message box, Install, profiles), and rounded means
EVERY button in the whole app. mouse_click now moves in 5 steps so
hover/mousemove fire, settles, holds ~100ms (all paths share it:
click/tap/click_verify/actions; long_press settle matched). Nav rows,
nav icon boxes, theme segmented track/segment and the hands-free
toggle are now full pill/circle like chips, Pause/Emergency, top
pills, token bar, IP chips, toggles and btn() pills - no square
button remains on any screen, both themes.

## Linux/Kali UI fit (change 6 of 10 toward v1.2, 2026-12-24)

JD's Kali screenshot showed v1.1 light theme cropped/overlapping:
sidebar title cut, top-bar Hands-free/Pause/Stop cut, token text over
the "tap to copy" hint, IP chips and Emergency disconnect cut. Root
cause: on Linux the DPI helper always returned 96 (ignoring
Xft/fontconfig scaling), fixed canvas widths assumed Segoe UI/Consolas
metrics, and the window minimum size could exceed the screen. Fixes:
real Linux DPI from Tk's default scaling, fit-to-screen scale for the
1280x720 design (fonts and layout scale together), available-font
selection (DejaVu/Noto on Linux, Segoe UI/Consolas on Windows),
measured widths for sidebar/nav/theme/PillBtn/top pill, token bar and
IP chips redraw to their real width with the hint after the measured
token, compact top bar (centre pill + mode label hide when narrow),
short-window waveform hide, Pause/Emergency pills shrink to page
width but never below measured text, and a screen-capped minimum
window size. All buttons stay rounded/pill, both purple-dark and
white-light themes unchanged, no floating bar. Version stays **v1.1**;
change 6 of 10 toward v1.2. Verified under Xvfb (800x500, 1024x600,
1280x800 both themes, 1920x1080, simulated 150%, resized 900x560);
JD's Kali retest is the deciding evidence.

## Dark theme grey + full-width stretch fix (change 7 of 10 toward v1.2, 2026-12-24)

JD's Kali dark-theme screenshot after change 6 showed both issues:
(1) token bar and IP chips stretched full width across a huge card
with empty space below; (2) card and sidebar flat grey instead of
deep purple. Root cause of (2): theme switching remaps widgets by
colour value, and duplicate palette values collided — Light's many
`#ffffff` roles all remapped to the last one (MICFG `#555555`), so
switching Light→Dark turned card/sidebar grey. Fix: every palette
value is now unique (near-identical shades where roles share a
colour), so Light→Dark restores deep purple card `#1b1529` /
sidebar `#151020`; white light theme unchanged. Fix for (1): token
bar + IP chips keep a centred column of at most 760px (reference
pill width) at any window size, and home content is vertically
centred in the card; very short windows hide the footer line
instead of cropping it. Change-6 fixes kept: no cropping/overlap,
measured pill buttons, all rounded, no floating bar,
Pause/Emergency below the card. Version stays **v1.1**; change 7
of 10 toward v1.2. Verified under Xvfb (dark/light 1920x1080,
dark 1024x600, light 800x500 screenshots; ui_smoke ALL PASS incl.
new Light→Dark colour and centred-column checks; audit_backend
275 PASS / 0 FAIL / 20 UNAVAIL; smoke OK). JD's Kali retest is the
deciding evidence.
Percentage/ratio layout (JD, same change 7): sidebar = 18.5% of
window width (clamped to measured minimum / 28%), page side
padding = 2.5% of width (16..48), home content column = 62% of
card width (clamped 420..820 scaled px), IP chips split the column
evenly, content vertically centred; fonts/layout scale by
fit_ui_scale from screen size/ratio at launch. Verified at
1920x1080 (16:9 dark), 1024x768 (4:3 dark), 2560x1080 (ultrawide
light), 800x500 (small dark) under Xvfb.

## Kali sound/error loop fix (change 8 of 10 toward v1.2, 2026-12-24)

JD clicked Start Link on Kali and heard "ton ton ton" every second.
Reproduced headless: with Screen Sharing ON and no working screenshot
tool, the capture loop retried and logged an error every 1.0s; a
screenshot tool that plays a shutter sound (gnome-screenshot via
libcanberra) makes that a sound every second. Fix: child processes
run with CANBERRA_DRIVER=null (silent capture, JD's system setting
untouched); silent tools first (scrot, flameshot, import, ffmpeg,
gnome-screenshot last); a failing tool is skipped for 60s; the
sharing loop backs off 1,2,4,...30s and logs once until a capture
succeeds; screenshot errors name the failing tool + install command.
HTTP handler never drops the connection on an internal error (500
JSON instead) and accepts {"tool": ...} as alias of {"name": ...},
so device.info always answers. Percentage UI, purple dark, rounded
pills, no floating bar unchanged. Version stays **v1.1**; change 8
of 10 toward v1.2. Verified: headless Linux curl /health +
device.info (both payload forms) + screen.frame clear error, capture
error logged once in 9s (was every 1s); ui_smoke ALL PASS;
audit_backend 275 PASS / 0 FAIL / 20 UNAVAIL under Xvfb; smoke OK.
JD's Kali retest is the deciding evidence.

## Kali sound hard fix (change 9 of 10 toward v1.2, 2026-12-24)

JD still heard the screen-sharing shutter sound after change 8.
Hard fix: gnome-screenshot (and any sound-making capture tool) is
REMOVED from the capture chain entirely - never called, even if it
is the only tool installed. Only silent tools: scrot, maim, grim,
flameshot, ImageMagick import, ffmpeg x11grab. If none works,
screen sharing shows a clear install instruction in the UI/Activity
log, backs off a flat 30s, and logs once per distinct error - no
sound retry loop. CANBERRA_DRIVER=null now applies to every child
process (all subprocess/Popen calls). Build marker: UI footer and
window title show "v1.1 change 9", run_linux.sh prints it at
startup, /health reports build. Verified: simulated PATH with only
gnome-screenshot present -> it is NOT called, clear install error;
ui_smoke/audit/smoke + headless server checks. JD's Kali retest
(delete old folder first, verify footer change 9) is deciding.

## Kali sound v1.2 (change 10 of 10, 2026-12-24)

JD confirmed v1.1 change 9 was running (footer) and the screen-sharing
sound STILL happened. Every remaining Linux sound source removed:
flameshot is out of the capture chain too (Kali/XFCE notification sound
per capture); only scrot, maim, grim, ImageMagick import, ffmpeg
x11grab remain - no gnome-screenshot, no notify-send/paplay/aplay, no
bell. Tk bell disabled (option *bellOff + bell off where supported);
every child process gets CANBERRA_DRIVER=null + SDL_AUDIODRIVER=dummy,
also exported by run_linux.sh and set in main(). The capture tool
actually used is named once in the Activity log (screen.capture_tool)
so JD can report it if sound persists. If no silent tool works:
install instruction, flat 30s backoff, logged once. Version becomes
**v1.2**; footer/title/run_linux banner//health show v1.2. JD's Kali
retest (delete old folder, verify v1.2, install scrot tools) decides.

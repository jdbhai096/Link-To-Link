# Link To Link Android v1.1 (Skydive-style live)

Change 0 of 10 toward v1.2. Package `com.jd.linktolink`, versionCode 2,
same keystore as v1.0 (`link-to-link-android.keystore`, reused for updates).

Phone companion to desktop Link To Link. HTTP server on port 8766, endpoints
`/health`, `/tools`, `/tools/call`, and live MJPEG **`/stream`**, auth via
`X-Bridge-Token` header (never in the URL). 12-character `XXXX-XXXX-XXXX`
token (SecureRandom), constant-time compare, per-IP rate limit
(5 wrong = 5 minute lock). Token is never logged.

## What's new in v1.1
- **Live stream**: `GET /stream?width=720&quality=55&fps=5` returns
  `multipart/x-mixed-replace` JPEG frames (width 320-1440, fps 1-10,
  max 2 clients). Needs Screen permission ON, not paused, and one
  approval per connection unless hands-free is on.
- **Faster frames**: capture returns JPEG bytes directly, closes the
  hardware buffer, recycles bitmaps, and reuses a frame younger than
  150 ms instead of recapturing. `screen.frame` now reports honest
  `ageMs` + `captureMs`; an old frame is never served as live, and the
  stream waits/retries on secure screens instead of replaying stale frames.
- **Overlay cursor/ripple**: every tap/swipe shows a purple ripple and
  `screen.cursor_move` shows a cursor ring on the phone, so JD sees
  exactly where Sigma is acting. Uses the accessibility overlay, with
  "display over other apps" as fallback; the overlay is never touchable.
- **Voice-ready UI**: "Voice command - tap and speak" uses Android speech
  recognition on the phone and stores the text for the `voice.last` tool
  (Voice command permission, OFF by default).

Tools (26): device.info, device.stats, screen.size, screen.screenshot,
screen.frame, screen.click, screen.tap, screen.long_press, screen.swipe,
screen.scroll, screen.type, screen.paste_text, screen.key, screen.back,
screen.home, screen.cursor_move, voice.last, apps.list, apps.open,
windows.list, clipboard.get, clipboard.set, files.list, files.read,
files.write, audit.recent. Coordinates are normalized 0-1 like desktop.

Safety defaults: only Device Info permission ON, all others OFF.
Approvals ON by default (notification Approve/Deny, 60s timeout = deny),
hands-free is explicit opt-in. Pause/Resume and Emergency disconnect
(closes port, rotates token) in the app. Files are limited to the
app folder `Android/data/com.jd.linktolink/files/Link2LinkFiles`
with traversal protection and 1 MiB caps.

## Setup on the phone
1. Install the APK over v1.0 (same key, settings kept), allow notifications.
2. Keep Tailscale ON.
3. In the app tap "Enable Accessibility control", tap
   "Link To Link Control", turn it ON.
4. Optional: "Allow overlay cursor" for the tap ripple/cursor.
5. Turn ON only the permissions you want (Screen view for live stream).
6. Tap Start Link. Share the token privately with Sigma only.
   Never send a photo of the token publicly.

## Honest limits
- **No Muse login inside this app.** Sigma connects from chat with the
  token over Tailscale; the app itself has no account or AI in it.
- The live view is MJPEG frames, not WebRTC video like Skydive/Joyride.
  Real speed is decided by Android's accessibility `takeScreenshot`
  (expect roughly 2-5 fps at 720px on the Galaxy A07; not yet measured
  on JD's phone). Sigma still samples frames; she does not watch
  continuous video.
- Secure screens (banking apps) can block screenshots/stream frames.
- Typing needs a text field tapped/focused first. Clipboard reading may
  be restricted by Android when the app is in background.
- Voice is Android speech recognition on the phone; microphone audio is
  not streamed to Sigma, and `voice.last` only returns the last text.
- Screenshot uses Accessibility takeScreenshot (Android 11+).

Build: `./build.sh` (javac + d8 + aapt2 + apksigner, no Gradle).
Keystore `link-to-link-android.keystore` must be reused for every update.

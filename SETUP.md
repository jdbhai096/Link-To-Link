# Link To Link — Setup Guide

Open-source bridge that lets your AI agent see and control **your own**
Windows, Linux (Kali/GNOME/KDE/X11/Wayland) computer and Android phone —
visibly, with permissions, approvals, pause and emergency stop.

## Requirements

### Desktop (Windows / Linux)
- Python 3.10 or newer (standard library only for the core app)
- Windows 10/11, or Linux with a desktop session
- Linux Wayland (GNOME/KDE): `python3-gi`, GStreamer + PipeWire portal packages
  (exact apt command is shown by the app if missing)
- Linux X11: `ffmpeg` or ImageMagick for silent capture, `xdotool`, `xclip`
- Optional: Tailscale for safe remote access (recommended)
- Optional: `tesseract-ocr` for built-in screen.parse OCR words
- Optional: Microsoft OmniParser checkout for external screen.parse
  (never auto-downloaded; see README)

### Android app
- Android 8.0 (API 26) or newer
- Accessibility service enabled for Link To Link
- To build: JDK 17 + Android SDK build-tools (see `android-app/build.sh`)

## Desktop setup

### Windows
1. Install Python from python.org (tick "Add python.exe to PATH").
2. Download/clone this repository.
3. Double-click `run_windows.bat` (or run `python link2link.py`).
4. In the app: turn ON only the permissions you want (only Device Info is
   ON by default), keep Approvals ON, press Start Link.
5. Copy the token shown in the app. It expires in 24 hours; regenerate anytime.
6. Connect your agent to `http://<pc-ip>:8766` with header
   `X-Bridge-Token: <token>`. Endpoints: `/health`, `/tools`,
   `POST /tools/call`, `/stream` (MJPEG).

### Linux / Kali
1. `sudo apt install python3 python3-tk`
2. Wayland GNOME: `sudo apt install python3-gi python3-gi-cairo gir1.2-gstreamer-1.0 gir1.2-gst-plugins-base-1.0 gstreamer1.0-pipewire gstreamer1.0-plugins-base gstreamer1.0-plugins-good xdg-desktop-portal xdg-desktop-portal-gnome`
   (KDE: use `xdg-desktop-portal-kde` instead of `-gnome`)
3. Clone this repository, then `./run_linux.sh`
4. Approve the system screen-share popup once when sharing starts.
5. Same token / endpoints as Windows, port 8766.

## Android setup
1. Build with `android-app/build.sh` (needs JDK 17 + Android SDK), or install
   a release APK if provided.
2. Open the app, enable Accessibility for Link To Link, turn ON only needed
   permissions (only Device Info ON by default), keep Approvals ON.
3. Press Start Link, copy the token, connect your agent to
   `http://<phone-tailscale-ip>:8766` with `X-Bridge-Token` header.

## MCP
`mcp/link2link_mcp.py` exposes the same tools over MCP. Set
`LINK2LINK_URL` and `LINK2LINK_TOKEN` environment variables, then run it.
Never commit the token.

## Security — read this
- Use Tailscale/private network only. **Never port-forward 8766 to the internet.**
- Firewall: Private network only.
- Token = full control password. Never share it publicly, regenerate after testing.
- Approvals ON by default; hands-free is explicit opt-in.
- Pause gates screen/files/apps/clipboard/shutdown. Emergency disconnect
  stops the server and rotates the token.
- Auto-start and remote power are OFF by default.
- See `SECURITY.md` for the full model.

## License
MIT — see `LICENSE`. Inspired by the MIT-licensed Universal Bridge by
Muhammad Sufiyan; attribution in `LICENSE-ORIGINAL.txt`, analysis in
`docs/ANALYSIS.md`. The original project was not modified.

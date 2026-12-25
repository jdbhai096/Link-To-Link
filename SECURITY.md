# Security — Link To Link

Link To Link lets an AI client see and control **your own** PC. Treat the
pairing token like a password to your computer.

## Security model

- **Token:** 12 characters from A-Z + 0-9 (36-symbol alphabet, about
  62 bits) generated with Python `secrets` (the dashes in XXXX-XXXX-XXXX
  add no entropy), constant-time comparison, **per-IP** rate limiting
  (5 wrong tries lock only that IP for 5 minutes, not globally),
  24-hour expiry, regenerated on emergency disconnect.
- **Bind:** default `0.0.0.0` (all interfaces: LAN + Tailscale).
  Settings / `--bind` can restrict it to `127.0.0.1` (this PC only) or
  the Tailscale 100.x address only. The startup log states the bind.
- **Approvals:** consequential actions (open app, write/upload file, type,
  paste, set clipboard, shutdown) wait for the owner's Approve tap.
  No tap within 10 minutes = denied automatically (timeout defaults to
  deny). Hands-free mode is explicit opt-in only.
- **Safe defaults:** Only Device Info is ON by default; every other permission is OFF. Auto-start OFF. Remote
  shutdown OFF.
- **Pause** blocks screen, files, apps, clipboard and shutdown (only
  device info, audit and cancelling a shutdown still work).
- **Visible control:** rainbow screen border while control is live and
  a tap ripple where the AI clicks (no floating bar — removed in
  change 9); Pause and emergency stop are in the app window, and the
  Esc key also stops.
- **Files/apps:** write max 1MiB, upload max 10MiB, no silent overwrite
  (`overwrite: true` required). apps.open is allowlist-only with no
  shell; shell launchers and metacharacters are refused.
- **Stream:** max 2 concurrent `/stream` clients, fps capped at 15.
- **Audit log:** every tool call is recorded (JSONL) and viewable
  in-app. Typed, pasted, clipboard and file content is redacted and
  never written to the audit log, `audit.recent`, or the startup log.

## Rules for safe use

- Connect over **Tailscale** (or another private encrypted network) only.
- **Never** port-forward 8766 to the public internet. Traffic is HTTP;
  inside Tailscale's tunnel it is encrypted, on the open internet it is not.
- Windows Firewall: allow **Private networks only**.
- Never share photos/screenshots showing your token. If exposed, press
  emergency stop — the token regenerates.
- Turn on only the permissions you need, only while you need them.

## Reporting

Found a security issue? Do not post tokens or private screenshots publicly.
Describe the issue and steps to reproduce, without secrets.

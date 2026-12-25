# Link To Link — MCP wrapper

`link2link_mcp.py` exposes Link To Link tools to MCP-capable AI clients.

Set environment variables `LINK2LINK_URL` (e.g. `http://<tailscale-ip>:8766`)
and `LINK2LINK_TOKEN` (the token shown in the app), then run:

```bash
python3 link2link_mcp.py
```

The wrapper carries full input schemas for all 36 tools, identical to
the schemas served by the agent's `GET /tools` endpoint.

Only Device Info is ON by default; every other permission is OFF.
Never commit the token. Connect over Tailscale only — see `../SECURITY.md`.

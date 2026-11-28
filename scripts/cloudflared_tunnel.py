#!/usr/bin/env python3
"""
cloudflared_tunnel.py
----------------------
Runs a Cloudflare quick tunnel in front of status_server.py and captures the
public *.trycloudflare.com URL cloudflared assigns on startup, writing it to
tunnel_url.txt so the dashboard can display it (see draw_status() in run.py).

The URL changes every time this restarts (quick tunnels aren't fixed) — that's
expected; the dashboard always shows whatever's currently in tunnel_url.txt.

Usage:
    python scripts/cloudflared_tunnel.py
"""

import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).parent.parent
TUNNEL_URL_PATH = REPO_ROOT / "tunnel_url.txt"
LOCAL_URL = "http://localhost:8765"

URL_RE = re.compile(r"https://[a-zA-Z0-9-]+\.trycloudflare\.com")


def main():
    proc = subprocess.Popen(
        ["cloudflared", "tunnel", "--url", LOCAL_URL],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )

    found = False
    for line in proc.stdout:
        print(line, end="")
        sys.stdout.flush()
        if not found:
            match = URL_RE.search(line)
            if match:
                TUNNEL_URL_PATH.write_text(match.group(0))
                found = True
                print(f"[cloudflared_tunnel] Public URL: {match.group(0)}")

    proc.wait()
    sys.exit(proc.returncode)


if __name__ == "__main__":
    main()

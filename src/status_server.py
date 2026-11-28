#!/usr/bin/python
# -*- coding:utf-8 -*-
"""
status_server.py
-----------------
Tiny stdlib-only web app for posting a short status message that shows up on
the e-ink dashboard (see draw_status() in run.py). Protected by a shared
passphrase (STATUS_APP_TOKEN env var) — not real auth, just enough to stop
randoms from posting to your kitchen display.

Usage:
    STATUS_APP_TOKEN=your-secret python src/status_server.py
"""

import hmac
import html
import http.server
import json
import logging
import os
import socketserver
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    datefmt="%H:%M:%S",
)

REPO_ROOT = Path(__file__).parent.parent
STATUS_PATH = REPO_ROOT / "status.json"
PORT = 8765
TOKEN = os.environ.get("STATUS_APP_TOKEN", "")

PAGE = """<!doctype html>
<title>Home monitor status</title>
<style>
body {{ font-family: sans-serif; max-width: 480px; margin: 40px auto; padding: 0 16px; }}
textarea {{ width: 100%; height: 6em; font-size: 1rem; }}
input[type=password] {{ width: 100%; font-size: 1rem; margin: 8px 0; }}
button {{ font-size: 1rem; padding: 6px 16px; margin-right: 8px; }}
.error {{ color: #b00; }}
.current {{ color: #555; font-size: 0.9rem; white-space: pre-wrap; }}
</style>
<h2>Dashboard status</h2>
{message}
<form method="post">
  <textarea name="message" placeholder="What's up?">{current}</textarea>
  <input type="password" name="token" placeholder="Passphrase" required>
  <button name="action" value="post">Post</button>
  <button name="action" value="clear">Clear</button>
</form>
<p class="current">Currently showing: {escaped_current}</p>
"""


def read_current_message():
    try:
        data = json.loads(STATUS_PATH.read_text())
        return data.get("message", "")
    except (FileNotFoundError, json.JSONDecodeError):
        return ""


def write_status(message):
    STATUS_PATH.write_text(json.dumps({
        "message": message,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }))


class Handler(http.server.BaseHTTPRequestHandler):
    def _render(self, error=None):
        current = read_current_message()
        body = PAGE.format(
            message=f'<p class="error">{html.escape(error)}</p>' if error else "",
            current=html.escape(current),
            escaped_current=html.escape(current) if current else "(nothing)",
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/":
            self._render()
        else:
            self.send_error(404)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        fields = parse_qs(self.rfile.read(length).decode())
        token = fields.get("token", [""])[0]
        action = fields.get("action", ["post"])[0]
        message = fields.get("message", [""])[0]

        if not TOKEN or not hmac.compare_digest(token, TOKEN):
            logging.warning("Rejected status post — bad passphrase")
            self._render(error="Wrong passphrase.")
            return

        write_status("" if action == "clear" else message)
        logging.info("Status %s", "cleared" if action == "clear" else "updated")
        self._render()

    def log_message(self, format, *args):
        pass


class Server(socketserver.TCPServer):
    allow_reuse_address = True


def main():
    if not TOKEN:
        logging.warning("STATUS_APP_TOKEN not set — all posts will be rejected")
    with Server(("0.0.0.0", PORT), Handler) as httpd:
        logging.info("Status server listening on port %d", PORT)
        httpd.serve_forever()


if __name__ == "__main__":
    main()

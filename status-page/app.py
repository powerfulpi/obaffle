"""Public status page with periodic checks and a small read-only HTTP surface."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from http.client import HTTPException, HTTPSConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import json
import socket
import threading

WEBSITES = (
    ("RadiObama", "radio.shantry.com"),
    ("Drop Zone", "drop.shantry.com"),
    ("TubeDrop", "you.shantry.com"),
    ("Trivia", "trivia.shantry.com"),
    ("RSVP", "rsvp.shantry.com"),
    ("Castle Chess", "chess.shantry.com"),
)
MINECRAFT = (("All the Mods 10", 25565),)
PAGE = Path(__file__).with_name("index.html").read_bytes()
snapshot = b'{"checkedAt":null,"services":[]}'


def website(entry):
    name, host = entry
    connection = HTTPSConnection(host, timeout=5)
    try:
        connection.request("GET", "/", headers={"User-Agent": "Shantry-Status/1.0"})
        status = connection.getresponse().status
        available = 200 <= status < 400
    except (OSError, HTTPException):
        available = False
    finally:
        connection.close()
    return {"name": name, "group": "Websites", "url": f"https://{host}", "available": available}


def minecraft(entry):
    name, port = entry
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=3):
            available = True
    except OSError:
        available = False
    return {"name": name, "group": "Minecraft", "available": available}


def monitor():
    global snapshot
    with ThreadPoolExecutor(max_workers=len(WEBSITES) + len(MINECRAFT)) as pool:
        while True:
            checks = [pool.submit(website, entry) for entry in WEBSITES]
            checks += [pool.submit(minecraft, entry) for entry in MINECRAFT]
            snapshot = json.dumps({
                "checkedAt": datetime.now(timezone.utc).isoformat(),
                "services": [check.result() for check in checks],
            }).encode()
            threading.Event().wait(60)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/":
            body, content_type = PAGE, "text/html; charset=utf-8"
        elif self.path == "/api/status":
            body, content_type = snapshot, "application/json"
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    threading.Thread(target=monitor, daemon=True).start()
    ThreadingHTTPServer(("127.0.0.1", 3011), Handler).serve_forever()

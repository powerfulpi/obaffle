"""A small, dependency-free RSVP server."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import html
import os
import re
import secrets
import sqlite3
from email.utils import parseaddr
from datetime import datetime, timedelta, timezone
from email.parser import BytesParser
from email.policy import default
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


HERE = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("RSVP_DATA_DIR", HERE / "data"))
DB_PATH = DATA_DIR / "rsvp.sqlite3"
PASSWORD_PATH = DATA_DIR / "admin_password"
MAX_FORM_BYTES = 16_384
MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_IMAGES = 5
MAX_UPLOAD_BYTES = MAX_IMAGES * MAX_IMAGE_BYTES + MAX_FORM_BYTES
DEFAULT_TIME_ZONE = os.environ.get("RSVP_DEFAULT_TIME_ZONE", "America/New_York")
STYLESHEET = b"""
.shantry-home { display: inline-flex; align-items: center; gap: .35em; padding: .45em .7em; border: 1px solid currentColor; border-radius: .4em; color: inherit; font: 500 .85rem/1.25 system-ui, sans-serif; text-decoration: none; white-space: nowrap; max-width: 100%; }
.shantry-home:hover { text-decoration: underline; }
.shantry-brand { display: flex; justify-content: space-between; align-items: center; gap: .75rem; margin: 0 0 .75rem; }
.shantry-credit { display: inline-block; font: 500 .85rem/1.3 system-ui, sans-serif; letter-spacing: normal; text-transform: none; white-space: nowrap; }

main { width: 100%; padding: clamp(.75rem, 2vw, 1.25rem); text-align: center; font-size: 1rem; line-height: 1.35; }
main h1 { margin: .25rem 0 .5rem; font-size: clamp(1.8rem, 4vw, 2.5rem); }
main h2, main h3 { margin: .5rem 0 .25rem; }
main p { margin: .4rem 0; }
main img, main input, main textarea, main select { max-width: 100%; }
main ul { list-style-position: inside; padding-left: 0; }
.invite-images { display: flex; justify-content: center; gap: .5rem; overflow-x: auto; }
.invite-images img { max-width: min(35vw, 180px); max-height: min(18vh, 160px); object-fit: contain; }
.rsvp-fields { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: .5rem; }
.rsvp-fields label { display: block; text-align: left; }
.rsvp-fields input { width: 100%; }
.admin-events { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 20rem), 1fr)); gap: .75rem; }
.admin-event { overflow-wrap: anywhere; margin: 0; padding: .5rem; }
.admin-event li form { display: inline; margin: 0; padding: 0; border: 0; background: none; }
.admin-event li button { margin: 0 0 0 .25rem; padding: .15rem .4rem; font-size: .8rem; }
.editor label { display: block; }
.editor input:not([type=file]):not([type=checkbox]), .editor textarea { width: 100%; }
main details { margin: .5rem 0; }
@media (max-width: 480px) { .rsvp-fields { grid-template-columns: 1fr; } }
"""


def image_dir() -> Path:
    return DATA_DIR / "images"


def image_type(content: bytes) -> str | None:
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if content.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if content.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if content.startswith(b"RIFF") and content[8:12] == b"WEBP":
        return "webp"
    return None


def escape(value: object) -> str:
    return html.escape(str(value or ""), quote=True)


def format_event_date(value: str) -> str:
    try:
        event_date = datetime.fromisoformat(value)
    except ValueError:
        return value
    day = event_date.day
    suffix = "th" if 11 <= day % 100 <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")
    formatted = f"{event_date.strftime('%B')} {day}{suffix}, {event_date.year}"
    if "T" in value or " " in value:
        hour = event_date.hour % 12 or 12
        period = "AM" if event_date.hour < 12 else "PM"
        formatted += f" at {hour}:{event_date.minute:02d} {period}"
    return formatted


def calendar_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\\n").replace(";", "\\;").replace(",", "\\,")


def calendar_line(value: str) -> str:
    pieces: list[str] = []
    current = ""
    size = 0
    for character in value:
        width = len(character.encode("utf-8"))
        if size + width > 75:
            pieces.append(current)
            current = " "
            size = 1
        current += character
        size += width
    pieces.append(current)
    return "\r\n".join(pieces)


def calendar_file(token: str, title: str, date: str, location: str, details: str, time_zone: str) -> bytes | None:
    try:
        start = datetime.fromisoformat(date)
        event_zone = ZoneInfo(time_zone)
    except (ValueError, ZoneInfoNotFoundError):
        return None
    if start.tzinfo is None:
        start = start.replace(tzinfo=event_zone)
    if "T" in date or " " in date:
        start_utc = start.astimezone(timezone.utc)
        end_utc = start_utc + timedelta(hours=1)
        date_lines = [
            f"DTSTART:{start_utc:%Y%m%dT%H%M%SZ}",
            f"DTEND:{end_utc:%Y%m%dT%H%M%SZ}",
        ]
    else:
        date_lines = [
            f"DTSTART;VALUE=DATE:{start:%Y%m%d}",
            f"DTEND;VALUE=DATE:{start + timedelta(days=1):%Y%m%d}",
        ]
    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//RSVP//Invitation//EN", "CALSCALE:GREGORIAN",
        "BEGIN:VEVENT", f"UID:{token}@rsvp.local", f"DTSTAMP:{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}",
        *date_lines, f"SUMMARY:{calendar_escape(title)}",
    ]
    if location:
        lines.append(f"LOCATION:{calendar_escape(location)}")
    if details:
        lines.append(f"DESCRIPTION:{calendar_escape(details)}")
    lines.extend(("END:VEVENT", "END:VCALENDAR"))
    return ("\r\n".join(calendar_line(line) for line in lines) + "\r\n").encode("utf-8")


def timezone_field(value: str) -> str:
    choices = ("America/New_York", "America/Chicago", "America/Denver", "America/Phoenix",
               "America/Los_Angeles", "UTC")
    options = "".join(f'<option value="{choice}">' for choice in choices)
    return (
        f'<p><label>Time zone <input name="timezone" list="timezones" required maxlength="100" value="{escape(value)}">'
        f'</label><datalist id="timezones">{options}</datalist></p>'
    )


def valid_slug(value: str) -> bool:
    return re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value) is not None


def valid_email(value: str) -> bool:
    name, address = parseaddr(value)
    return (not name and address == value and len(value) <= 320 and "\n" not in value
            and "\r" not in value and re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value) is not None)


def event_for_slug(db: sqlite3.Connection, slug: str) -> tuple[sqlite3.Row | tuple | None, bool]:
    event = db.execute("SELECT * FROM events WHERE slug = ?", (slug,)).fetchone()
    if event is not None:
        return event, False
    event = db.execute(
        "SELECT events.* FROM events JOIN url_aliases ON url_aliases.event_id = events.id "
        "WHERE url_aliases.slug = ?", (slug,)
    ).fetchone()
    return event, event is not None


def slug_available(db: sqlite3.Connection, slug: str, event_id: int | None = None) -> bool:
    event = db.execute("SELECT id FROM events WHERE slug = ?", (slug,)).fetchone()
    alias = db.execute("SELECT event_id FROM url_aliases WHERE slug = ?", (slug,)).fetchone()
    return (event is None or event[0] == event_id) and (alias is None or alias[0] == event_id)


def page(title: str, body: str, metadata: str = "", *, arrival: bool = False, branded: bool = True) -> bytes:
    transition = (
        '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Cinzel:wght@400&amp;family=DM+Sans:wght@400&amp;display=swap">'
        '<link rel="stylesheet" href="https://drop.shantry.com/static/shantry-transition/linkTransition.css?v=2">'
        '<script src="https://drop.shantry.com/static/shantry-transition/linkArrival.js?v=1"></script>'
    ) if arrival else ""
    credit = " · by shantry" if branded else ""
    branding = (
        '<div class="shantry-brand"><strong>RSVP <small class="shantry-credit">· by shantry</small></strong>'
        '<a class="shantry-home" href="https://shantry.com/" aria-label="Home — shantry.com">⌂ Home</a></div>'
    ) if branded else ""
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<link rel="stylesheet" href="https://cdn.simplecss.org/simple.min.css">'
        '<link rel="stylesheet" href="/style.css?v=shantry-credit">'
        f"<title>{escape(title)}{credit}</title>{metadata}{transition}</head><body><main>{branding}"
        f"{body}</main></body></html>"
    ).encode("utf-8")


def initialize() -> str:
    DATA_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    DATA_DIR.chmod(0o700)
    password = os.environ.get("RSVP_ADMIN_PASSWORD")
    if not password:
        try:
            fd = os.open(PASSWORD_PATH, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            pass
        else:
            with os.fdopen(fd, "w", encoding="utf-8") as file:
                file.write(secrets.token_urlsafe(24) + "\n")
        password = PASSWORD_PATH.read_text(encoding="utf-8").strip()
    if not password:
        raise RuntimeError("RSVP_ADMIN_PASSWORD cannot be empty")

    with sqlite3.connect(DB_PATH) as db:
        db.execute("PRAGMA foreign_keys = ON")
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY,
                token TEXT NOT NULL UNIQUE,
                slug TEXT,
                title TEXT NOT NULL,
                event_date TEXT NOT NULL DEFAULT '',
                event_timezone TEXT NOT NULL DEFAULT 'America/New_York',
                location TEXT NOT NULL DEFAULT '',
                details TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS acceptances (
                id INTEGER PRIMARY KEY,
                event_id INTEGER NOT NULL REFERENCES events(id),
                name TEXT NOT NULL,
                email TEXT NOT NULL DEFAULT '',
                reminder_opt_in INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS acceptances_event_id ON acceptances(event_id);
            CREATE TABLE IF NOT EXISTS event_images (
                id INTEGER PRIMARY KEY,
                event_id INTEGER NOT NULL REFERENCES events(id),
                filename TEXT NOT NULL UNIQUE
            );
            CREATE INDEX IF NOT EXISTS event_images_event_id ON event_images(event_id);
            CREATE TABLE IF NOT EXISTS url_aliases (
                slug TEXT PRIMARY KEY,
                event_id INTEGER NOT NULL REFERENCES events(id)
            );
            CREATE TABLE IF NOT EXISTS sent_confirmations (
                event_id INTEGER NOT NULL REFERENCES events(id),
                email TEXT NOT NULL,
                sent_at TEXT NOT NULL,
                PRIMARY KEY (event_id, email)
            );
            CREATE TABLE IF NOT EXISTS sent_reminders (
                event_id INTEGER NOT NULL REFERENCES events(id),
                email TEXT NOT NULL,
                sent_at TEXT NOT NULL,
                PRIMARY KEY (event_id, email)
            );
            """
        )
        if "event_timezone" not in {row[1] for row in db.execute("PRAGMA table_info(events)")}:
            db.execute("ALTER TABLE events ADD COLUMN event_timezone TEXT NOT NULL DEFAULT 'America/New_York'")
        if "slug" not in {row[1] for row in db.execute("PRAGMA table_info(events)")}:
            db.execute("ALTER TABLE events ADD COLUMN slug TEXT")
        if "reminder_opt_in" not in {row[1] for row in db.execute("PRAGMA table_info(acceptances)")}:
            db.execute("ALTER TABLE acceptances ADD COLUMN reminder_opt_in INTEGER NOT NULL DEFAULT 0")
        if "confirmation_pending" not in {row[1] for row in db.execute("PRAGMA table_info(acceptances)")}:
            db.execute("ALTER TABLE acceptances ADD COLUMN confirmation_pending INTEGER NOT NULL DEFAULT 0")
        db.execute("UPDATE events SET slug = token WHERE slug IS NULL")
        db.execute("CREATE UNIQUE INDEX IF NOT EXISTS events_slug ON events(slug)")
    DB_PATH.chmod(0o600)
    image_dir().mkdir(mode=0o700, exist_ok=True)
    image_dir().chmod(0o700)
    return password


class RSVPHandler(BaseHTTPRequestHandler):
    server: "RSVPServer"

    def page(self, title: str, body: str, metadata: str = "", *, arrival: bool = False) -> bytes:
        path = urlsplit(self.path).path
        branded = path != "/admin" and not path.startswith("/admin/")
        return page(title, body, metadata, arrival=arrival, branded=branded)

    def respond(self, status: int, content: bytes, *, auth: bool = False, arrival: bool = False) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        style_sources = "'self' https://cdn.simplecss.org"
        transition_policy = ""
        if arrival:
            style_sources += " https://fonts.googleapis.com https://drop.shantry.com/static/shantry-transition/"
            transition_policy = (
                "script-src https://drop.shantry.com/static/shantry-transition/linkArrival.js; "
                "font-src https://fonts.gstatic.com; "
            )
        self.send_header(
            "Content-Security-Policy",
            f"default-src 'none'; img-src 'self'; style-src {style_sources}; "
            f"{transition_policy}form-action 'self'; base-uri 'none'",
        )
        if auth:
            self.send_header("WWW-Authenticate", 'Basic realm="RSVP admin", charset="UTF-8"')
        self.end_headers()
        self.wfile.write(content)

    def redirect(self, path: str) -> None:
        self.send_response(303)
        self.send_header("Location", path)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def redirect_alias(self, path: str) -> None:
        self.send_response(302)
        self.send_header("Location", path)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def public_base_url(self) -> str:
        configured = os.environ.get("RSVP_PUBLIC_URL", "").rstrip("/")
        if configured:
            return configured
        scheme = "https" if self.headers.get("X-Forwarded-Proto") == "https" else "http"
        return f"{scheme}://{self.headers.get('Host', '127.0.0.1')}"

    def respond_image(self, filename: str) -> None:
        if not re.fullmatch(r"[0-9a-f]{32}\.(png|jpeg|gif|webp)", filename):
            self.respond(404, self.page("Not found", "<h1>Not found</h1>"))
            return
        try:
            content = (image_dir() / filename).read_bytes()
        except FileNotFoundError:
            self.respond(404, self.page("Not found", "<h1>Not found</h1>"))
            return
        self.send_response(200)
        self.send_header("Content-Type", f"image/{filename.rsplit('.', 1)[1]}")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(content)

    def admin_authorized(self) -> bool:
        header = self.headers.get("Authorization", "")
        if not header.startswith("Basic "):
            return False
        try:
            credentials = base64.b64decode(header[6:], validate=True).decode("utf-8")
        except (ValueError, UnicodeError, binascii.Error):
            return False
        username, separator, password = credentials.partition(":")
        return bool(separator) and hmac.compare_digest(username, "admin") and hmac.compare_digest(
            password, self.server.admin_password
        )

    def csrf_token(self, action: str) -> str:
        return hmac.new(self.server.admin_password.encode(), action.encode(), hashlib.sha256).hexdigest()

    def form(self) -> tuple[dict[str, str], list[bytes], list[str]] | None:
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            length = -1
        content_type = self.headers.get("Content-Type", "")
        media_type = content_type.split(";", 1)[0].strip().lower()
        limit = MAX_UPLOAD_BYTES if media_type == "multipart/form-data" else MAX_FORM_BYTES
        if length < 0 or length > limit:
            self.respond(413, self.page("Invalid form", "<h1>Invalid form size</h1>"))
            return None
        if media_type not in ("application/x-www-form-urlencoded", "multipart/form-data"):
            self.respond(415, self.page("Invalid form", "<h1>Invalid form type</h1>"))
            return None
        origin = self.headers.get("Origin")
        if origin and urlsplit(origin).netloc != self.headers.get("Host", ""):
            self.respond(403, self.page("Forbidden", "<h1>Forbidden</h1>"))
            return None
        body = self.rfile.read(length)
        if media_type == "application/x-www-form-urlencoded":
            values = parse_qs(body.decode("utf-8", "replace"), keep_blank_values=True)
            return {key: value[0].strip() for key, value in values.items()}, [], values.get("remove_images", [])
        message = BytesParser(policy=default).parsebytes(
            b"Content-Type: " + content_type.encode("ascii", "replace") + b"\r\nMIME-Version: 1.0\r\n\r\n" + body
        )
        if not message.is_multipart():
            self.respond(400, self.page("Invalid form", "<h1>Invalid upload</h1>"))
            return None
        fields: dict[str, str] = {}
        uploads: list[bytes] = []
        removals: list[str] = []
        for part in message.iter_parts():
            if part.get_content_disposition() != "form-data":
                continue
            name = part.get_param("name", header="content-disposition")
            content = part.get_payload(decode=True)
            if not isinstance(content, bytes):
                self.respond(400, self.page("Invalid form", "<h1>Invalid upload</h1>"))
                return None
            if name == "images" and part.get_filename():
                if len(content) > MAX_IMAGE_BYTES or len(uploads) >= MAX_IMAGES:
                    self.respond(413, self.page("Invalid image", "<h1>Images must be under 5 MB each, up to five.</h1>"))
                    return None
                if image_type(content) is None:
                    self.respond(400, self.page("Invalid image", "<h1>Use PNG, JPEG, GIF, or WebP images.</h1>"))
                    return None
                uploads.append(content)
            elif name == "remove_images":
                removals.append(content.decode("utf-8", "replace").strip())
            elif name and name not in fields:
                fields[name] = content.decode("utf-8", "replace").strip()
        return fields, uploads, removals

    def save_images(self, db: sqlite3.Connection, event_id: int, uploads: list[bytes], saved: list[Path]) -> None:
        for content in uploads:
            filename = f"{secrets.token_hex(16)}.{image_type(content)}"
            path = image_dir() / filename
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            saved.append(path)
            with os.fdopen(descriptor, "wb") as file:
                file.write(content)
            db.execute("INSERT INTO event_images (event_id, filename) VALUES (?, ?)", (event_id, filename))

    def valid_event(self, fields: dict[str, str]) -> bool:
        if fields.get("date"):
            try:
                datetime.fromisoformat(fields["date"])
            except ValueError:
                return False
        zone_name = fields.get("timezone") or DEFAULT_TIME_ZONE
        if len(zone_name) > 100:
            return False
        try:
            ZoneInfo(zone_name)
        except (ValueError, ZoneInfoNotFoundError):
            return False
        return bool(fields.get("title")) and len(fields["title"]) <= 200 and all(
            len(fields.get(key, "")) <= 2000 for key in ("date", "location", "details")
        )

    def do_GET(self) -> None:
        path = urlsplit(self.path).path
        if path == "/style.css":
            self.send_response(200)
            self.send_header("Content-Type", "text/css; charset=utf-8")
            self.send_header("Content-Length", str(len(STYLESHEET)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(STYLESHEET)
            return
        if path.startswith("/images/"):
            self.respond_image(path[8:])
            return
        if path == "/":
            self.respond(200, self.page(
                "RSVP",
                '<h1>RSVP</h1><p>Use the invitation link from your host.</p>'
                '<p><a href="https://shantry.com/privacy/index.html#rsvp" rel="noreferrer">Privacy</a></p>',
                arrival=True,
            ), arrival=True)
            return
        if path == "/admin":
            if not self.admin_authorized():
                self.respond(401, self.page("Admin", "<h1>Admin access required</h1>"), auth=True)
                return
            self.show_admin()
            return
        edit_match = re.fullmatch(r"/admin/events/(\d+)/edit", path)
        if edit_match:
            if not self.admin_authorized():
                self.respond(401, self.page("Admin", "<h1>Admin access required</h1>"), auth=True)
                return
            self.show_edit(int(edit_match.group(1)))
            return
        if path.startswith("/r/") and len(path.split("/")) == 3:
            self.show_rsvp(path[3:])
            return
        calendar_match = re.fullmatch(r"/r/([^/]+)/calendar\.ics", path)
        if calendar_match:
            self.show_calendar(calendar_match.group(1))
            return
        if path.startswith("/r/") and path.endswith("/thanks") and len(path.split("/")) == 4:
            slug = path[3:-7]
            with sqlite3.connect(DB_PATH) as db:
                db.row_factory = sqlite3.Row
                event, alias = event_for_slug(db, slug)
            if event:
                if alias:
                    self.redirect_alias(f"/r/{event['slug']}/thanks")
                    return
                parts = ["<h1>Thank you</h1><p>Your RSVP has been recorded.</p>"]
                if event["event_date"] and calendar_file(
                    event["token"], event["title"], event["event_date"], event["location"],
                    event["details"], event["event_timezone"]
                ):
                    parts.append(
                        f'<p>Don&#x27;t forget to mark your calendar! '
                        f'<a href="/r/{escape(event["slug"])}/calendar.ics">Add to calendar</a></p>'
                    )
                self.respond(200, self.page("RSVP received", "".join(parts)))
                return
        self.respond(404, self.page("Not found", "<h1>Not found</h1>"))

    def update_event(self, event_id: int) -> None:
        parsed = self.form()
        if parsed is None:
            return
        fields, uploads, removals = parsed
        if not hmac.compare_digest(fields.get("csrf", ""), self.csrf_token(f"edit-event:{event_id}")):
            self.respond(403, self.page("Forbidden", "<h1>Forbidden</h1>"))
            return
        if not self.valid_event(fields):
            self.respond(400, self.page("Invalid RSVP", "<h1>Title is required and fields must be short.</h1>"))
            return
        new_slug = fields.get("slug", "")
        if new_slug and not valid_slug(new_slug):
            self.respond(400, self.page("Invalid link", "<h1>Use 1–64 letters, numbers, hyphens, or underscores for the link.</h1>"))
            return
        if any(not value.isdecimal() for value in removals):
            self.respond(400, self.page("Invalid image", "<h1>Invalid image selection</h1>"))
            return
        remove_ids = {int(value) for value in removals}
        saved: list[Path] = []
        removed: list[Path] = []
        try:
            with sqlite3.connect(DB_PATH) as db:
                db.execute("BEGIN IMMEDIATE")
                event = db.execute("SELECT slug, event_timezone FROM events WHERE id = ?", (event_id,)).fetchone()
                if event is None:
                    self.respond(404, self.page("Not found", "<h1>Not found</h1>"))
                    return
                new_slug = event[0] if not new_slug or new_slug == event[0] else new_slug.lower()
                if not slug_available(db, new_slug, event_id):
                    self.respond(409, self.page("Link in use", "<h1>That invitation link is already in use.</h1>"))
                    return
                images = db.execute("SELECT id, filename FROM event_images WHERE event_id = ?", (event_id,)).fetchall()
                if not remove_ids.issubset({image[0] for image in images}):
                    self.respond(400, self.page("Invalid image", "<h1>Invalid image selection</h1>"))
                    return
                if len(images) - len(remove_ids) + len(uploads) > MAX_IMAGES:
                    self.respond(400, self.page("Too many images", "<h1>Use up to five images per RSVP.</h1>"))
                    return
                db.execute(
                    "UPDATE events SET title = ?, event_date = ?, event_timezone = ?, location = ?, details = ?, slug = ? "
                    "WHERE id = ?",
                    (fields["title"], fields.get("date", ""), fields.get("timezone") or event[1],
                     fields.get("location", ""), fields.get("details", ""), new_slug, event_id),
                )
                if new_slug != event[0]:
                    db.execute("DELETE FROM url_aliases WHERE slug = ? AND event_id = ?", (new_slug, event_id))
                    db.execute("INSERT OR IGNORE INTO url_aliases (slug, event_id) VALUES (?, ?)", (event[0], event_id))
                for image_id, filename in images:
                    if image_id in remove_ids:
                        db.execute("DELETE FROM event_images WHERE id = ?", (image_id,))
                        removed.append(image_dir() / filename)
                self.save_images(db, event_id, uploads, saved)
        except Exception:
            for image_path in saved:
                image_path.unlink(missing_ok=True)
            raise
        for image_path in removed:
            image_path.unlink(missing_ok=True)
        self.redirect("/admin")

    def do_POST(self) -> None:
        path = urlsplit(self.path).path
        if path == "/admin/events":
            if not self.admin_authorized():
                self.respond(401, self.page("Admin", "<h1>Admin access required</h1>"), auth=True)
                return
            parsed = self.form()
            if parsed is None:
                return
            fields, uploads, _ = parsed
            if not hmac.compare_digest(fields.get("csrf", ""), self.csrf_token("create-event")):
                self.respond(403, self.page("Forbidden", "<h1>Forbidden</h1>"))
                return
            if not self.valid_event(fields):
                self.respond(400, self.page("Invalid RSVP", "<h1>Title is required and fields must be short.</h1>"))
                return
            slug = fields.get("slug", "").lower()
            if slug and not valid_slug(slug):
                self.respond(400, self.page("Invalid link", "<h1>Use 1–64 letters, numbers, hyphens, or underscores for the link.</h1>"))
                return
            saved: list[Path] = []
            try:
                with sqlite3.connect(DB_PATH) as db:
                    db.execute("BEGIN IMMEDIATE")
                    token = secrets.token_urlsafe(18)
                    slug = slug or token
                    if not slug_available(db, slug):
                        self.respond(409, self.page("Link in use", "<h1>That invitation link is already in use.</h1>"))
                        return
                    event_id = db.execute(
                        "INSERT INTO events (token, slug, title, event_date, event_timezone, location, details, created_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (token, slug, fields["title"], fields.get("date", ""),
                         fields.get("timezone") or DEFAULT_TIME_ZONE, fields.get("location", ""),
                         fields.get("details", ""), datetime.now(timezone.utc).isoformat()),
                    ).lastrowid
                    self.save_images(db, event_id, uploads, saved)
            except Exception:
                for image_path in saved:
                    image_path.unlink(missing_ok=True)
                raise
            self.redirect("/admin")
            return
        edit_match = re.fullmatch(r"/admin/events/(\d+)/edit", path)
        if edit_match:
            if not self.admin_authorized():
                self.respond(401, self.page("Admin", "<h1>Admin access required</h1>"), auth=True)
                return
            self.update_event(int(edit_match.group(1)))
            return
        delete_match = re.fullmatch(r"/admin/acceptances/(\d+)/delete", path)
        if delete_match:
            if not self.admin_authorized():
                self.respond(401, self.page("Admin", "<h1>Admin access required</h1>"), auth=True)
                return
            parsed = self.form()
            if parsed is None:
                return
            fields, _, _ = parsed
            acceptance_id = int(delete_match.group(1))
            if not hmac.compare_digest(fields.get("csrf", ""), self.csrf_token(f"delete-acceptance:{acceptance_id}")):
                self.respond(403, self.page("Forbidden", "<h1>Forbidden</h1>"))
                return
            with sqlite3.connect(DB_PATH) as db:
                acceptance = db.execute("SELECT event_id FROM acceptances WHERE id = ?", (acceptance_id,)).fetchone()
                if acceptance is None:
                    self.respond(404, self.page("Not found", "<h1>Acceptance not found</h1>"))
                    return
                db.execute("DELETE FROM acceptances WHERE id = ?", (acceptance_id,))
            self.redirect(f"/admin?open={acceptance[0]}#event-{acceptance[0]}")
            return
        if path.startswith("/r/") and path.endswith("/accept"):
            slug = path[3:-7]
            parsed = self.form()
            if parsed is None:
                return
            fields, _, _ = parsed
            name, email = fields.get("name", ""), fields.get("email", "")
            reminder_opt_in = fields.get("reminder_opt_in") == "yes"
            if (not name or len(name) > 200 or (email and not valid_email(email))
                    or (reminder_opt_in and not email)):
                self.respond(400, self.page("Invalid RSVP", "<h1>Enter your name.</h1>"))
                return
            with sqlite3.connect(DB_PATH) as db:
                db.row_factory = sqlite3.Row
                event, _ = event_for_slug(db, slug)
                if event is None:
                    self.respond(404, self.page("Not found", "<h1>Not found</h1>"))
                    return
                db.execute(
                    "INSERT INTO acceptances (event_id, name, email, reminder_opt_in, created_at, confirmation_pending) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (event["id"], name, email, int(reminder_opt_in), datetime.now(timezone.utc).isoformat(),
                     int(bool(email) and os.environ.get("RSVP_CONFIRM_EMAIL") == "1")),
                )
            self.redirect(f"/r/{event['slug']}/thanks")
            return
        self.respond(404, self.page("Not found", "<h1>Not found</h1>"))

    def show_calendar(self, slug: str) -> None:
        with sqlite3.connect(DB_PATH) as db:
            db.row_factory = sqlite3.Row
            event, alias = event_for_slug(db, slug)
        if alias:
            self.redirect_alias(f"/r/{event['slug']}/calendar.ics")
            return
        content = calendar_file(
            event["token"], event["title"], event["event_date"], event["location"],
            event["details"], event["event_timezone"]
        ) if event else None
        if content is None:
            self.respond(404, self.page("Not found", "<h1>Calendar event unavailable</h1>"))
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/calendar; charset=utf-8")
        self.send_header("Content-Disposition", 'attachment; filename="invitation.ics"')
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(content)

    def invitation_metadata(self, event: sqlite3.Row, preview_image: str | None) -> str:
        title = event["title"]
        description_parts = [
            format_event_date(event["event_date"]) if event["event_date"] else "",
            event["location"], event["details"],
        ]
        description = " · ".join(" ".join(part.split()) for part in description_parts if part).strip()
        description = description[:200].rstrip() or f"You're invited to {title}. RSVP here."
        url = f"{self.public_base_url()}/r/{event['slug']}"
        tags = [
            f'<meta name="description" content="{escape(description)}">',
            f'<link rel="canonical" href="{escape(url)}">',
            f'<meta property="og:type" content="website">',
            f'<meta property="og:site_name" content="RSVP">',
            f'<meta property="og:title" content="{escape(title)}">',
            f'<meta property="og:description" content="{escape(description)}">',
            f'<meta property="og:url" content="{escape(url)}">',
            f'<meta name="twitter:title" content="{escape(title)}">',
            f'<meta name="twitter:description" content="{escape(description)}">',
        ]
        if preview_image:
            image_url = f"{self.public_base_url()}/images/{preview_image}"
            tags.extend((
                '<meta name="twitter:card" content="summary_large_image">',
                f'<meta property="og:image" content="{escape(image_url)}">',
                f'<meta property="og:image:alt" content="{escape(title)} invitation image">',
                f'<meta name="twitter:image" content="{escape(image_url)}">',
            ))
        else:
            tags.append('<meta name="twitter:card" content="summary">')
        return "".join(tags)

    def show_rsvp(self, slug: str) -> None:
        with sqlite3.connect(DB_PATH) as db:
            db.row_factory = sqlite3.Row
            event, alias = event_for_slug(db, slug)
            images = db.execute(
                "SELECT filename FROM event_images WHERE event_id = ? ORDER BY id", (event[0],)
            ).fetchall() if event else []
        if event is None:
            self.respond(404, self.page("Not found", "<h1>Not found</h1>"))
            return
        if alias:
            self.redirect_alias(f"/r/{event['slug']}")
            return
        title, date, location, details = (
            event["title"], event["event_date"], event["location"], event["details"]
        )
        parts = [f"<h1>{escape(title)}</h1>"]
        for label, value in (("When", format_event_date(date) if date else ""), ("Where", location), ("Details", details)):
            if value:
                parts.append(f"<p><strong>{label}:</strong> {escape(value)}</p>")
        if images:
            parts.append('<div class="invite-images">')
        for number, (filename,) in enumerate(images, 1):
            parts.append(
                f'<a href="/images/{escape(filename)}"><img src="/images/{escape(filename)}" '
                f'alt="{escape(title)} image {number}" loading="lazy"></a>'
            )
        if images:
            parts.append("</div>")
        reminder_field = (
            '<p><label><input type="checkbox" name="reminder_opt_in" value="yes"> '
            'Email me one reminder about 24 hours before this event</label></p>'
            if date else ""
        )
        parts.append(
            f'<form action="/r/{escape(slug)}/accept" method="post">'
            '<div class="rsvp-fields"><label>Name <input name="name" required maxlength="200"></label>'
            f'<label>Email ({"optional, for RSVP confirmation" if os.environ.get("RSVP_CONFIRM_EMAIL") == "1" else "optional"}) <input name="email" type="email" maxlength="320"></label></div>'
            f'{reminder_field}'
            '<p>The organizer can see your name and any email you provide. '
            '<a href="https://shantry.com/privacy/index.html#rsvp" rel="noreferrer">RSVP privacy notice</a></p>'
            '<p><button type="submit">Accept invitation</button></p></form>'
        )
        self.respond(200, self.page(title, "".join(parts), self.invitation_metadata(event, images[0][0] if images else None)))

    def show_edit(self, event_id: int) -> None:
        with sqlite3.connect(DB_PATH) as db:
            db.row_factory = sqlite3.Row
            event = db.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone()
            images = db.execute(
                "SELECT id, filename FROM event_images WHERE event_id = ? ORDER BY id", (event_id,)
            ).fetchall() if event else []
        if event is None:
            self.respond(404, self.page("Not found", "<h1>Not found</h1>"))
            return
        parts = [
            f'<p><a href="/admin">Back to RSVPs</a></p><h1>Edit {escape(event["title"])}</h1>',
            f'<form class="editor" action="/admin/events/{event_id}/edit" method="post" enctype="multipart/form-data">',
            f'<input type="hidden" name="csrf" value="{self.csrf_token(f"edit-event:{event_id}")}">',
            f'<p><label>Title <input name="title" required maxlength="200" value="{escape(event["title"])}"></label></p>',
            f'<p><label>Invitation link /r/ <input name="slug" required maxlength="64" '
            f'pattern="[A-Za-z0-9_-]+" value="{escape(event["slug"])}"></label>'
            '<small>Letters, numbers, hyphens, or underscores. Old links continue to work.</small></p>',
            f'<p><label>Date and time <input name="date" type="datetime-local" value="{escape(event["event_date"])}"></label></p>',
            timezone_field(event["event_timezone"]),
            f'<p><label>Location <input name="location" maxlength="2000" value="{escape(event["location"])}"></label></p>',
            f'<p><label>Details <textarea name="details" maxlength="2000">{escape(event["details"])}</textarea></label></p>',
        ]
        if images:
            parts.append("<h2>Current images</h2>")
            for image in images:
                parts.append(
                    f'<p><img src="/images/{escape(image["filename"])}" alt="RSVP image" width="240"> '
                    f'<label><input type="checkbox" name="remove_images" value="{image["id"]}"> Remove image</label></p>'
                )
        parts.extend([
            '<p><label>Add images <input name="images" type="file" accept="image/png,image/jpeg,image/gif,image/webp" multiple></label></p>',
            '<p>Up to five images per RSVP, 5 MB each. The first image appears in shared-link previews.</p>',
            '<button type="submit">Save changes</button></form>',
        ])
        self.respond(200, self.page(f'Edit {event["title"]}', "".join(parts)))

    def show_admin(self) -> None:
        csrf = self.csrf_token("create-event")
        base_url = self.public_base_url()
        open_event = parse_qs(urlsplit(self.path).query).get("open", [""])[0]
        parts = [
            "<h1>RSVP admin</h1><details><summary>Create RSVP</summary>",
            '<form class="editor" action="/admin/events" method="post" enctype="multipart/form-data">',
            f'<input type="hidden" name="csrf" value="{csrf}">',
            '<p><label>Title <input name="title" required maxlength="200"></label></p>',
            '<p><label>Custom link /r/ <input name="slug" maxlength="64" '
            'pattern="[A-Za-z0-9_-]+"></label>'
            '<small>Optional; letters, numbers, hyphens, or underscores.</small></p>',
            '<p><label>Date and time <input name="date" type="datetime-local"></label></p>',
            timezone_field(DEFAULT_TIME_ZONE),
            '<p><label>Location <input name="location" maxlength="2000"></label></p>',
            '<p><label>Details <textarea name="details" maxlength="2000"></textarea></label></p>',
            '<p><label>Images <input name="images" type="file" accept="image/png,image/jpeg,image/gif,image/webp" multiple></label></p>',
            '<p>Up to five images per RSVP, 5 MB each. The first image appears in shared-link previews.</p>',
            '<button type="submit">Create RSVP</button></form></details><h2>RSVPs</h2><div class="admin-events">',
        ]
        with sqlite3.connect(DB_PATH) as db:
            db.row_factory = sqlite3.Row
            events = db.execute("SELECT * FROM events ORDER BY id DESC").fetchall()
            for event in events:
                path = f"/r/{event['slug']}"
                guest_url = base_url + path
                parts.append(f'<section class="admin-event" id="event-{event["id"]}"><h3>{escape(event["title"])}</h3>')
                parts.append(f'<p>Guest link: <a href="{escape(guest_url)}">{escape(guest_url)}</a></p>')
                parts.append(f'<p><a href="/admin/events/{event["id"]}/edit">Edit RSVP and images</a></p>')
                if event["event_date"]:
                    parts.append(f"<p>When: {escape(format_event_date(event['event_date']))}</p>")
                responses = db.execute(
                    "SELECT id, name, email, reminder_opt_in FROM acceptances WHERE event_id = ? ORDER BY id",
                    (event["id"],),
                ).fetchall()
                opened = " open" if open_event == str(event["id"]) else ""
                parts.append(f"<details{opened}><summary>Acceptances: {len(responses)}</summary><ul>")
                for response in responses:
                    email = f" ({escape(response['email'])})" if response["email"] else ""
                    reminder = " · reminder requested" if response["reminder_opt_in"] else ""
                    csrf = self.csrf_token(f'delete-acceptance:{response["id"]}')
                    parts.append(
                        f'<li>{escape(response["name"])}{email}{reminder} '
                        f'<form action="/admin/acceptances/{response["id"]}/delete" method="post">'
                        f'<input type="hidden" name="csrf" value="{csrf}">'
                        f'<button type="submit" aria-label="Remove acceptance from {escape(response["name"])}">Remove</button>'
                        '</form></li>'
                    )
                parts.append("</ul></details></section>")
        if not events:
            parts.append("<p>No RSVPs yet.</p>")
        parts.append("</div>")
        self.respond(200, self.page("RSVP admin", "".join(parts)))


class RSVPServer(ThreadingHTTPServer):
    def __init__(self, address: tuple[str, int], admin_password: str):
        super().__init__(address, RSVPHandler)
        self.admin_password = admin_password


def main() -> None:
    password = initialize()
    host = os.environ.get("RSVP_HOST", "127.0.0.1")
    port = int(os.environ.get("RSVP_PORT", "3007"))
    server = RSVPServer((host, port), password)
    print(f"RSVP server: http://{host}:{port}/", flush=True)
    print(f"Admin: http://{host}:{port}/admin (user: admin)", flush=True)
    if not os.environ.get("RSVP_ADMIN_PASSWORD"):
        print(f"Admin password is in {PASSWORD_PATH}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()

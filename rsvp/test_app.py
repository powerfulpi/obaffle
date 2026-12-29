import base64
import http.client
import sqlite3
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode

import app
import reminders


class RSVPTests(unittest.TestCase):
    def test_event_date_format(self):
        self.assertEqual(app.format_event_date("2026-12-02T16:00"), "December 2nd, 2026 at 4:00 PM")
        self.assertEqual(app.format_event_date("2026-12-11T00:15"), "December 11th, 2026 at 12:15 AM")
        self.assertEqual(app.format_event_date("2026-12-21"), "December 21st, 2026")
        self.assertEqual(app.format_event_date("unrecognized"), "unrecognized")

    def test_calendar_file(self):
        content = app.calendar_file(
            "token", "Lunch, fun; \\ party", "2026-12-02T16:00", "Café", "First line\nSecond line",
            "America/New_York",
        ).decode()
        self.assertIn("DTSTART:20261202T210000Z\r\nDTEND:20261202T220000Z", content)
        self.assertIn("SUMMARY:Lunch\\, fun\\; \\\\ party", content)
        self.assertIn("DESCRIPTION:First line\\nSecond line", content)
        self.assertTrue(content.endswith("END:VCALENDAR\r\n"))
        self.assertNotIn("\n", content.replace("\r\n", ""))
        self.assertIn("DTSTART;VALUE=DATE:20261202", app.calendar_file(
            "token", "All day", "2026-12-02", "", "", "UTC",
        ).decode())
        long_content = app.calendar_file("token", "Café " * 40, "2026-12-02T16:00", "", "", "UTC")
        self.assertTrue(all(len(line) <= 75 for line in long_content.split(b"\r\n")))

    def test_reminders_require_opt_in_and_send_once(self):
        now = datetime(2026, 12, 6, 12, tzinfo=timezone.utc)
        event_date = (now + timedelta(hours=23)).strftime("%Y-%m-%dT%H:%M")
        _, _, admin = self.request("GET", "/admin", headers={"Authorization": self.auth})
        csrf = admin.split('name="csrf" value="')[1].split('"')[0]
        self.assertEqual(self.request(
            "POST", "/admin/events",
            {"csrf": csrf, "title": "Lunch", "date": event_date, "timezone": "UTC"},
            {"Authorization": self.auth},
        )[0], 303)
        with sqlite3.connect(app.DB_PATH) as db:
            slug = db.execute("SELECT slug FROM events").fetchone()[0]
        _, _, guest = self.request("GET", f"/r/{slug}")
        self.assertIn('name="reminder_opt_in"', guest)
        self.assertEqual(self.request("POST", f"/r/{slug}/accept", {
            "name": "No consent", "email": "no@example.com",
        })[0], 303)
        self.assertEqual(self.request("POST", f"/r/{slug}/accept", {
            "name": "Sam", "email": "sam@example.com", "reminder_opt_in": "yes",
        })[0], 303)
        self.assertEqual(self.request("POST", f"/r/{slug}/accept", {
            "name": "Sam again", "email": "SAM@example.com", "reminder_opt_in": "yes",
        })[0], 303)
        self.assertEqual(self.request("POST", f"/r/{slug}/accept", {
            "name": "Missing email", "reminder_opt_in": "yes",
        })[0], 400)
        self.assertEqual(self.request("POST", f"/r/{slug}/accept", {
            "name": "Bad email", "email": "bad@example.com\nBcc:evil@example.com", "reminder_opt_in": "yes",
        })[0], 400)
        with sqlite3.connect(app.DB_PATH) as db:
            self.assertEqual(len(reminders.due_reminders(db, now)), 1)
        with patch.dict("os.environ", {"RSVP_SMTP_PASSWORD": "test-key"}), patch.object(
            reminders.smtplib, "SMTP_SSL"
        ) as smtp:
            self.assertEqual(reminders.run(now=now), 1)
            self.assertEqual(smtp.return_value.__enter__.return_value.send_message.call_count, 1)
            message = smtp.return_value.__enter__.return_value.send_message.call_args.args[0]
            self.assertEqual(message["To"], "sam@example.com")
            self.assertEqual(message["From"], "Jedediah <jedediah@shantry.com>")
            self.assertIn("Lunch", message.get_content())
            self.assertEqual(reminders.run(now=now), 0)
            self.assertEqual(smtp.return_value.__enter__.return_value.send_message.call_count, 1)

    def test_reminders_skip_events_more_than_a_day_away(self):
        now = datetime(2026, 12, 6, 12, tzinfo=timezone.utc)
        with sqlite3.connect(app.DB_PATH) as db:
            event_id = db.execute(
                "INSERT INTO events (token, slug, title, event_date, event_timezone, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                ("token", "token", "Party", "2026-12-08T12:00", "UTC", now.isoformat()),
            ).lastrowid
            db.execute(
                "INSERT INTO acceptances (event_id, name, email, reminder_opt_in, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (event_id, "Sam", "sam@example.com", 1, now.isoformat()),
            )
        with sqlite3.connect(app.DB_PATH) as db:
            self.assertEqual(reminders.due_reminders(db, now), [])
            self.assertEqual(len(reminders.due_reminders(db, now + timedelta(hours=25))), 1)

    def test_existing_database_gets_time_zone(self):
        legacy_path = app.DATA_DIR / "legacy.sqlite3"
        with sqlite3.connect(legacy_path) as db:
            db.execute(
                "CREATE TABLE events (id INTEGER PRIMARY KEY, token TEXT NOT NULL UNIQUE, title TEXT NOT NULL, "
                "event_date TEXT NOT NULL DEFAULT '', location TEXT NOT NULL DEFAULT '', "
                "details TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL)"
            )
            db.execute("INSERT INTO events (token, title, created_at) VALUES (?, ?, ?)", ("old", "Existing", ""))
        original_path = app.DB_PATH
        try:
            app.DB_PATH = legacy_path
            app.initialize()
            with sqlite3.connect(legacy_path) as db:
                self.assertEqual(db.execute("SELECT event_timezone FROM events").fetchone()[0], "America/New_York")
                self.assertEqual(db.execute("SELECT slug FROM events").fetchone()[0], "old")
        finally:
            app.DB_PATH = original_path

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.old_paths = app.DATA_DIR, app.DB_PATH, app.PASSWORD_PATH
        app.DATA_DIR = Path(self.temp_dir.name)
        app.DB_PATH = app.DATA_DIR / "rsvp.sqlite3"
        app.PASSWORD_PATH = app.DATA_DIR / "admin_password"
        password = app.initialize()
        self.server = app.RSVPServer(("127.0.0.1", 0), password)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.auth = "Basic " + base64.b64encode(f"admin:{password}".encode()).decode()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        app.DATA_DIR, app.DB_PATH, app.PASSWORD_PATH = self.old_paths
        self.temp_dir.cleanup()

    def request(self, method, path, fields=None, headers=None, raw=False):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port)
        body = fields if isinstance(fields, bytes) else urlencode(fields).encode() if fields is not None else None
        request_headers = headers or {}
        if body is not None and not isinstance(fields, bytes):
            request_headers["Content-Type"] = "application/x-www-form-urlencoded"
        connection.request(method, path, body=body, headers=request_headers)
        response = connection.getresponse()
        content = response.read()
        result = response.status, dict(response.getheaders()), content if raw else content.decode()
        connection.close()
        return result

    def multipart(self, fields, images=()):
        boundary = "rsvp-test-boundary"
        chunks = []
        for key, value in fields:
            chunks.append(
                f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode()
            )
        for filename, content in images:
            chunks.append(
                f'--{boundary}\r\nContent-Disposition: form-data; name="images"; filename="{filename}"\r\n'
                'Content-Type: application/octet-stream\r\n\r\n'.encode() + content + b'\r\n'
            )
        chunks.append(f'--{boundary}--\r\n'.encode())
        return b"".join(chunks), {"Authorization": self.auth, "Content-Type": f"multipart/form-data; boundary={boundary}"}

    def test_create_and_accept(self):
        status, _, homepage = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertNotIn("admin", homepage.lower())
        self.assertIn('href="https://cdn.simplecss.org/simple.min.css"', homepage)
        self.assertNotIn("css-preview", homepage)
        self.assertRegex(homepage, r'href="/style\.css(?:\?[^"]*)?"')
        self.assertIn('href="https://shantry.com/privacy/index.html#rsvp" rel="noreferrer"', homepage)
        self.assertEqual(self.request("GET", "/admin")[0], 401)
        status, _, admin = self.request("GET", "/admin", headers={"Authorization": self.auth})
        self.assertEqual(status, 200)
        csrf = admin.split('name="csrf" value="')[1].split('"')[0]
        status, headers, _ = self.request(
            "POST", "/admin/events",
            {"csrf": csrf, "title": "Lunch <party>", "date": "2026-12-01T12:00", "location": "Home"},
            {"Authorization": self.auth},
        )
        self.assertEqual((status, headers["Location"]), (303, "/admin"))
        _, _, admin = self.request("GET", "/admin", headers={"Authorization": self.auth})
        self.assertIn("Lunch &lt;party&gt;", admin)
        self.assertIn("December 1st, 2026 at 12:00 PM", admin)
        guest_url = admin.split('Guest link: <a href="')[1].split('"')[0]
        invite = "/" + guest_url.split("/", 3)[3]
        status, _, guest = self.request("GET", invite)
        self.assertEqual(status, 200)
        self.assertIn("December 1st, 2026 at 12:00 PM", guest)
        self.assertIn("The organizer can see your name and any email you provide.", guest)
        self.assertIn('href="https://shantry.com/privacy/index.html#rsvp" rel="noreferrer"', guest)
        self.assertNotIn("Add to calendar", guest)
        self.assertNotIn("one-hour block", guest)
        self.assertNotIn("America/New_York", guest)
        status, calendar_headers, calendar = self.request("GET", invite + "/calendar.ics")
        self.assertEqual(status, 200)
        self.assertEqual(calendar_headers["Content-Type"], "text/calendar; charset=utf-8")
        self.assertIn("DTSTART:20261201T170000Z", calendar)
        self.assertIn("DTEND:20261201T180000Z", calendar)
        self.assertIn("LOCATION:Home", calendar)
        status, headers, _ = self.request("POST", invite + "/accept", {"name": "Sam <script>", "email": "s@example.com"})
        self.assertEqual(status, 303)
        self.assertEqual(headers["Location"], invite + "/thanks")
        status, _, thanks = self.request("GET", invite + "/thanks")
        self.assertEqual(status, 200)
        self.assertIn("Don&#x27;t forget to mark your calendar!", thanks)
        self.assertIn(f'href="{invite}/calendar.ics"', thanks)
        self.assertNotIn("one-hour block", thanks)
        self.assertNotIn("America/New_York", thanks)
        _, _, admin = self.request("GET", "/admin", headers={"Authorization": self.auth})
        self.assertIn("Acceptances: 1", admin)
        self.assertIn("Sam &lt;script&gt; (s@example.com)", admin)

    def test_admin_write_requires_auth_and_csrf(self):
        self.assertEqual(self.request("POST", "/admin/events", {"title": "Test"})[0], 401)
        self.assertEqual(
            self.request("POST", "/admin/events", {"title": "Test", "csrf": "bad"}, {"Authorization": self.auth})[0],
            403,
        )

    def test_remove_acceptance(self):
        _, _, admin = self.request("GET", "/admin", headers={"Authorization": self.auth})
        create_csrf = admin.split('name="csrf" value="')[1].split('"')[0]
        self.assertEqual(self.request(
            "POST", "/admin/events", {"csrf": create_csrf, "title": "Dinner"},
            {"Authorization": self.auth},
        )[0], 303)
        with sqlite3.connect(app.DB_PATH) as db:
            event_id, slug = db.execute("SELECT id, slug FROM events").fetchone()
        self.assertEqual(self.request("POST", f"/r/{slug}/accept", {"name": "Sam"})[0], 303)
        self.assertEqual(self.request("POST", f"/r/{slug}/accept", {"name": "Taylor"})[0], 303)
        with sqlite3.connect(app.DB_PATH) as db:
            acceptance_id = db.execute("SELECT id FROM acceptances WHERE name = 'Sam'").fetchone()[0]
        action = f"/admin/acceptances/{acceptance_id}/delete"
        _, _, admin = self.request("GET", "/admin", headers={"Authorization": self.auth})
        self.assertIn("Acceptances: 2", admin)
        self.assertIn(f'action="{action}" method="post"', admin)
        delete_csrf = admin.split(f'action="{action}"')[1].split('name="csrf" value="')[1].split('"')[0]
        self.assertEqual(self.request("POST", action, {"csrf": delete_csrf})[0], 401)
        self.assertEqual(self.request("POST", action, {"csrf": "bad"}, {"Authorization": self.auth})[0], 403)
        with sqlite3.connect(app.DB_PATH) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM acceptances").fetchone()[0], 2)
        status, headers, _ = self.request("POST", action, {"csrf": delete_csrf}, {"Authorization": self.auth})
        self.assertEqual((status, headers["Location"]), (303, f"/admin?open={event_id}#event-{event_id}"))
        _, _, admin = self.request("GET", f"/admin?open={event_id}", headers={"Authorization": self.auth})
        self.assertIn("<details open><summary>Acceptances: 1", admin)
        self.assertNotIn("<li>Sam ", admin)
        self.assertIn("<li>Taylor ", admin)
        self.assertEqual(self.request("POST", action, {"csrf": delete_csrf}, {"Authorization": self.auth})[0], 404)
        self.assertEqual(self.request("GET", f"/r/{slug}")[0], 200)

    def test_calendar_uses_event_time_zone(self):
        _, _, admin = self.request("GET", "/admin", headers={"Authorization": self.auth})
        csrf = admin.split('name="csrf" value="')[1].split('"')[0]
        self.assertEqual(self.request(
            "POST", "/admin/events",
            {"csrf": csrf, "title": "West coast", "date": "2026-12-02T16:00", "timezone": "America/Los_Angeles"},
            {"Authorization": self.auth},
        )[0], 303)
        with sqlite3.connect(app.DB_PATH) as db:
            token = db.execute("SELECT token FROM events").fetchone()[0]
        _, _, calendar = self.request("GET", f"/r/{token}/calendar.ics")
        self.assertIn("DTSTART:20261203T000000Z", calendar)
        self.assertIn("DTEND:20261203T010000Z", calendar)
        _, _, guest = self.request("GET", f"/r/{token}")
        self.assertNotIn("America/Los_Angeles", guest)
        self.assertEqual(self.request(
            "POST", "/admin/events",
            {"csrf": csrf, "title": "Invalid", "date": "2026-12-02T16:00", "timezone": "Not/AZone"},
            {"Authorization": self.auth},
        )[0], 400)

    def test_custom_link_and_share_preview(self):
        _, _, admin = self.request("GET", "/admin", headers={"Authorization": self.auth})
        csrf = admin.split('name="csrf" value="')[1].split('"')[0]
        image = b"\x89PNG\r\n\x1a\n" + b"preview image"
        body, headers = self.multipart(
            [("csrf", csrf), ("title", "Party & friends"), ("slug", "Winter-Party"),
             ("date", "2026-12-02T16:00"), ("location", "Home"), ("details", "Bring snacks")],
            [("preview.png", image)],
        )
        self.assertEqual(self.request("POST", "/admin/events", body, headers)[0], 303)
        with sqlite3.connect(app.DB_PATH) as db:
            event_id, token, slug = db.execute("SELECT id, token, slug FROM events").fetchone()
            filename = db.execute("SELECT filename FROM event_images").fetchone()[0]
        self.assertEqual(slug, "winter-party")
        self.assertNotEqual(token, slug)
        _, _, admin = self.request("GET", "/admin", headers={"Authorization": self.auth})
        self.assertIn("/r/winter-party", admin)
        _, _, guest = self.request("GET", "/r/winter-party")
        self.assertIn('property="og:title" content="Party &amp; friends"', guest)
        self.assertIn('property="og:description" content="December 2nd, 2026 at 4:00 PM · Home · Bring snacks"', guest)
        self.assertIn('property="og:url" content="http://127.0.0.1:', guest)
        self.assertIn('/r/winter-party', guest)
        self.assertIn(f'property="og:image" content="http://127.0.0.1:', guest)
        self.assertIn(f'/images/{filename}', guest)
        self.assertIn('name="twitter:card" content="summary_large_image"', guest)
        self.assertEqual(self.request("GET", "/r/winter-party/calendar.ics")[0], 200)
        _, _, edit = self.request("GET", f"/admin/events/{event_id}/edit", headers={"Authorization": self.auth})
        edit_csrf = edit.split('name="csrf" value="')[1].split('"')[0]
        self.assertEqual(self.request(
            "POST", f"/admin/events/{event_id}/edit",
            {"csrf": edit_csrf, "title": "Party & friends", "slug": "Holiday-Party", "date": "2026-12-02T16:00"},
            {"Authorization": self.auth},
        )[0], 303)
        self.assertEqual(self.request("GET", "/r/winter-party")[1]["Location"], "/r/holiday-party")
        self.assertEqual(self.request("GET", "/r/winter-party/calendar.ics")[1]["Location"],
                         "/r/holiday-party/calendar.ics")
        _, _, guest = self.request("GET", "/r/holiday-party")
        self.assertIn('property="og:url" content="http://127.0.0.1:', guest)
        self.assertIn('/r/holiday-party', guest)
        self.assertEqual(self.request(
            "POST", "/r/winter-party/accept", {"name": "Sam"},
        )[1]["Location"], "/r/holiday-party/thanks")
        self.assertEqual(self.request("GET", "/r/winter-party/thanks")[1]["Location"],
                         "/r/holiday-party/thanks")
        with sqlite3.connect(app.DB_PATH) as db:
            self.assertEqual(db.execute("SELECT token FROM events").fetchone()[0], token)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM acceptances").fetchone()[0], 1)
        self.assertEqual(self.request(
            "POST", "/admin/events", {"csrf": csrf, "title": "Collision", "slug": "winter-party"},
            {"Authorization": self.auth},
        )[0], 409)
        self.assertEqual(self.request(
            "POST", "/admin/events", {"csrf": csrf, "title": "Invalid", "slug": "not/a/link"},
            {"Authorization": self.auth},
        )[0], 400)

    def test_edit_existing_rsvp_and_manage_images(self):
        _, _, admin = self.request("GET", "/admin", headers={"Authorization": self.auth})
        csrf = admin.split('name="csrf" value="')[1].split('"')[0]
        image = b"\x89PNG\r\n\x1a\n" + b"image contents"
        body, headers = self.multipart([("csrf", csrf), ("title", "First title")], [("photo.png", image)])
        self.assertEqual(self.request("POST", "/admin/events", body, headers)[0], 303)
        with sqlite3.connect(app.DB_PATH) as db:
            event_id, token = db.execute("SELECT id, token FROM events").fetchone()
            image_id, filename = db.execute("SELECT id, filename FROM event_images").fetchone()
        invite = f"/r/{token}"
        self.assertEqual(self.request("GET", f"/images/{filename}", raw=True)[2], image)
        self.assertIn(f'/images/{filename}', self.request("GET", invite)[2])
        self.assertEqual(self.request("GET", invite + "/calendar.ics")[0], 404)
        self.assertNotIn("Add to calendar", self.request("GET", invite + "/thanks")[2])
        self.assertEqual(self.request("GET", f"/admin/events/{event_id}/edit")[0], 401)
        _, _, edit = self.request("GET", f"/admin/events/{event_id}/edit", headers={"Authorization": self.auth})
        edit_csrf = edit.split('name="csrf" value="')[1].split('"')[0]
        self.assertIn('value="First title"', edit)
        second_image = b"GIF89a" + b"second image"
        body, headers = self.multipart(
            [("csrf", edit_csrf), ("title", "Updated <title>"), ("slug", token),
             ("date", "2026-12-01T12:00"),
             ("location", "Park"), ("details", "New details"), ("remove_images", str(image_id))],
            [("new.gif", second_image)],
        )
        self.assertEqual(self.request("POST", f"/admin/events/{event_id}/edit", body, headers)[0], 303)
        with sqlite3.connect(app.DB_PATH) as db:
            self.assertEqual(db.execute("SELECT token FROM events WHERE id = ?", (event_id,)).fetchone()[0], token)
            new_filename = db.execute("SELECT filename FROM event_images").fetchone()[0]
            self.assertEqual(db.execute("SELECT COUNT(*) FROM event_images").fetchone()[0], 1)
        self.assertEqual(self.request("GET", f"/images/{filename}")[0], 404)
        self.assertEqual(self.request("GET", f"/images/{new_filename}", raw=True)[2], second_image)
        _, _, guest = self.request("GET", invite)
        self.assertIn("Updated &lt;title&gt;", guest)
        self.assertIn("New details", guest)
        self.assertIn(f'/images/{new_filename}', guest)

    def test_reject_invalid_image_and_edit_csrf(self):
        _, _, admin = self.request("GET", "/admin", headers={"Authorization": self.auth})
        csrf = admin.split('name="csrf" value="')[1].split('"')[0]
        body, headers = self.multipart([("csrf", csrf), ("title", "Test")], [("bad.svg", b"<svg></svg>")])
        self.assertEqual(self.request("POST", "/admin/events", body, headers)[0], 400)
        with sqlite3.connect(app.DB_PATH) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM events").fetchone()[0], 0)
        self.request("POST", "/admin/events", {"csrf": csrf, "title": "Test"}, {"Authorization": self.auth})
        with sqlite3.connect(app.DB_PATH) as db:
            event_id = db.execute("SELECT id FROM events").fetchone()[0]
        self.assertEqual(
            self.request("POST", f"/admin/events/{event_id}/edit", {"csrf": "bad", "title": "Changed"},
                         {"Authorization": self.auth})[0], 403,
        )
        self.assertEqual(
            self.request("POST", f"/admin/events/{event_id}/edit", {"title": "Changed"})[0], 401,
        )


if __name__ == "__main__":
    unittest.main()

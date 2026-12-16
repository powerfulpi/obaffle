"""Send opted-in RSVP reminders from a systemd timer or cron."""

from __future__ import annotations

import argparse
import fcntl
import os
import smtplib
import sqlite3
from datetime import datetime, time, timedelta, timezone
from email.message import EmailMessage
from email.utils import formataddr
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import app


def event_start(date: str, zone: str) -> datetime | None:
    try:
        start = datetime.fromisoformat(date)
        if start.tzinfo is None:
            if "T" not in date and " " not in date:
                start = datetime.combine(start.date(), time(9, 0))
            start = start.replace(tzinfo=ZoneInfo(zone))
        return start.astimezone(timezone.utc)
    except (ValueError, ZoneInfoNotFoundError):
        return None


def due_reminders(db: sqlite3.Connection, now: datetime) -> list[sqlite3.Row]:
    db.row_factory = sqlite3.Row
    rows = db.execute(
        "SELECT events.id AS event_id, events.slug, events.title, events.event_date, "
        "events.event_timezone, events.location, acceptances.name, "
        "LOWER(acceptances.email) AS email FROM acceptances "
        "JOIN events ON events.id = acceptances.event_id "
        "WHERE acceptances.reminder_opt_in = 1 AND acceptances.email != '' "
        "AND events.event_date != '' "
        "AND NOT EXISTS (SELECT 1 FROM sent_reminders WHERE sent_reminders.event_id = events.id "
        "AND sent_reminders.email = LOWER(acceptances.email)) "
        "GROUP BY events.id, LOWER(acceptances.email) ORDER BY events.id, acceptances.id"
    ).fetchall()
    due = []
    for row in rows:
        start = event_start(row["event_date"], row["event_timezone"])
        if start is not None and now < start <= now + timedelta(hours=24):
            due.append(row)
    return due


def make_message(row: sqlite3.Row, sender: str, base_url: str) -> EmailMessage:
    message = EmailMessage()
    message["From"] = formataddr((os.environ.get("RSVP_FROM_NAME", "Jedediah"), sender))
    message["To"] = row["email"]
    message["Subject"] = "Reminder: " + " ".join(row["title"].splitlines())
    when = app.format_event_date(row["event_date"])
    if "T" in row["event_date"] or " " in row["event_date"]:
        when += f" ({row['event_timezone']})"
    location = f"\nWhere: {row['location']}" if row["location"] else ""
    message.set_content(
        f"Hi {row['name']},\n\nThis is your reminder for {row['title']}.\n"
        f"When: {when}{location}\n"
        f"Invitation: {base_url}/r/{row['slug']}\n\nSee you there!\n"
    )
    return message


def run(*, dry_run: bool = False, now: datetime | None = None) -> int:
    app.initialize()
    now = now or datetime.now(timezone.utc)
    with open(app.DATA_DIR / "reminders.lock", "w", encoding="utf-8") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Another reminder run is already active.")
            return 0
        with sqlite3.connect(app.DB_PATH) as db:
            due = due_reminders(db, now)
            if dry_run:
                print(f"{len(due)} reminder(s) due; no email sent.")
                return len(due)
            password = os.environ.get("RSVP_SMTP_PASSWORD", "")
            if not password:
                print("Reminder sending disabled: RSVP_SMTP_PASSWORD is not configured.")
                return 0
            if not due:
                print("No reminders due.")
                return 0
            sender = os.environ.get("RSVP_FROM_EMAIL", "jedediah@shantry.com")
            if not app.valid_email(sender):
                raise ValueError("RSVP_FROM_EMAIL must be a valid email address")
            host = os.environ.get("RSVP_SMTP_HOST", "smtp.resend.com")
            port = int(os.environ.get("RSVP_SMTP_PORT", "465"))
            user = os.environ.get("RSVP_SMTP_USER", "resend")
            base_url = os.environ.get("RSVP_PUBLIC_URL", "https://rsvp.shantry.com").rstrip("/")
            with smtplib.SMTP_SSL(host, port, timeout=20) as smtp:
                smtp.login(user, password)
                for row in due:
                    smtp.send_message(make_message(row, sender, base_url))
                    db.execute(
                        "INSERT OR IGNORE INTO sent_reminders (event_id, email, sent_at) VALUES (?, ?, ?)",
                        (row["event_id"], row["email"], datetime.now(timezone.utc).isoformat()),
                    )
                    db.commit()
                    print(f"Sent reminder for event {row['event_id']} to {row['email']}.")
            return len(due)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="Count due reminders without sending")
    args = parser.parse_args()
    run(dry_run=args.dry_run)

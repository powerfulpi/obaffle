"""Private local state, durable jobs and audit history."""
import json
import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

DATA = Path(os.environ.get('PANEL_DATA', Path.home() / '.local/share/obaffle-panel')).resolve()


class Store:
    def __init__(self, root=DATA):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.root, 0o700)
        self.path = self.root / 'panel.sqlite3'
        with self.connect() as db:
            db.executescript('''
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, at REAL, kind TEXT, message TEXT);
                CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, server TEXT, action TEXT, status TEXT,
                    stage TEXT, detail TEXT, created REAL, updated REAL);
                CREATE TABLE IF NOT EXISTS deliveries (id INTEGER PRIMARY KEY, channel TEXT, payload TEXT,
                    attempts INTEGER DEFAULT 0, next_try REAL DEFAULT 0, created REAL);
            ''')
        os.chmod(self.path, 0o600)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def get(self, key, default=None):
        with self.connect() as db:
            row = db.execute('SELECT value FROM settings WHERE key=?', (key,)).fetchone()
        return json.loads(row['value']) if row else default

    def put(self, key, value):
        with self.connect() as db:
            db.execute('INSERT INTO settings VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                       (key, json.dumps(value)))

    def mutate(self, key, default, change):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT value FROM settings WHERE key=?', (key,)).fetchone()
            value = change(json.loads(row['value']) if row else default)
            db.execute('INSERT INTO settings VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                       (key, json.dumps(value)))
        return value

    def event(self, kind, message):
        with self.connect() as db:
            db.execute('INSERT INTO events(at,kind,message) VALUES (?,?,?)', (time.time(), kind, message[:4000]))
            db.execute('DELETE FROM events WHERE id NOT IN (SELECT id FROM events ORDER BY id DESC LIMIT 500)')

    def events(self):
        with self.connect() as db:
            return [dict(row) for row in db.execute('SELECT * FROM events ORDER BY id DESC LIMIT 80')]

    def jobs(self):
        with self.connect() as db:
            return [dict(row) for row in db.execute('SELECT * FROM jobs ORDER BY created DESC LIMIT 30')]

    def job_update(self, job, status=None, stage=None, detail=None):
        with self.connect() as db:
            db.execute('UPDATE jobs SET status=COALESCE(?,status),stage=COALESCE(?,stage),detail=COALESCE(?,detail),updated=? WHERE id=?',
                       (status, stage, detail, time.time(), job))

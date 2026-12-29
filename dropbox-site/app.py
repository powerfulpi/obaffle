import hmac
import re
import os
import secrets
import sqlite3
import subprocess
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from flask import Flask, abort, flash, jsonify, redirect, render_template, request, send_from_directory, session, url_for
from werkzeug.exceptions import HTTPException, RequestEntityTooLarge
from werkzeug.security import generate_password_hash, check_password_hash

import resend
from resend.exceptions import ResendError


BASE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("DROP_DATA_DIR", BASE / "data")).resolve()
ACCOUNTS = DATA / "accounts"
ACCOUNTS.mkdir(parents=True, exist_ok=True, mode=0o700)
LIBRARY = DATA / "library"
LIBRARY.mkdir(parents=True, exist_ok=True)
DB = DATA / "files.sqlite3"
MAX_FILE = 2 * 1024 * 1024 * 1024
CHUNK_SIZE = 8 * 1024 * 1024
EMBED_LIMIT = 9 * 1024 * 1024
QUOTA = 6 * 1024**3
SECRET = os.environ.get("DROP_SECRET", "")
if not SECRET:
    raise RuntimeError("Set DROP_SECRET before starting")

VERIFY_EMAIL = os.environ.get("DROP_VERIFY_EMAIL") == "1"
VERIFY_TEMPLATE = os.environ.get("DROP_VERIFY_TEMPLATE", "drop-account-verification")
MAIL_FROM = os.environ.get("DROP_MAIL_FROM", "Drop <mailbot@shantry.com>")

app = Flask(__name__)
app.secret_key = SECRET
app.config.update(MAX_CONTENT_LENGTH=512 * 1024 * 1024, SESSION_COOKIE_HTTPONLY=True,
                  SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_SECURE=os.environ.get("DROP_HTTPS") == "1")


def db():
    conn = sqlite3.connect(DB, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def account_directory(account_id, kind):
    return ACCOUNTS / account_id / kind


def create_account_storage(account_id):
    for kind in ("files", "parts", "previews"):
        account_directory(account_id, kind).mkdir(parents=True, exist_ok=True, mode=0o700)


def migrate_storage(conn):
    # Persist the new account ID before moving bytes, so a restart can resume a partial migration.
    if conn.execute("SELECT 1 FROM accounts WHERE id = 'legacy'").fetchone():
        account_id = secrets.token_urlsafe(24)
        conn.execute("UPDATE accounts SET id = ?, legacy_links = 1 WHERE id = 'legacy'", (account_id,))
        for table in ("files", "uploads", "folders"):
            conn.execute(f"UPDATE {table} SET owner_id = ? WHERE owner_id = 'legacy'", (account_id,))
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    for account in conn.execute("SELECT id FROM accounts"):
        create_account_storage(account["id"])
    old_directories = [DATA / kind for kind in ("files", "parts", "previews")]
    if not any(path.is_dir() for path in old_directories):
        return

    for item in conn.execute("SELECT * FROM files"):
        create_account_storage(item["owner_id"])
        source = DATA / "files" / item["stored"]
        target = account_directory(item["owner_id"], "files") / item["stored"]
        if source.exists():
            if target.exists():
                raise RuntimeError(f"Conflicting original files: {source} and {target}")
            source.rename(target)
        if not target.is_file():
            raise RuntimeError(f"Missing original file: {target}")
        preview_name = item["stored"] + ".gif"
        preview = DATA / "previews" / preview_name
        if preview.exists():
            destination = account_directory(item["owner_id"], "previews") / preview_name
            if not destination.exists():
                preview.rename(destination)
        # Retain the existing server-local links used by the disc burner.
        link = LIBRARY / item["id"] / item["name"]
        if link.is_symlink():
            link.unlink()
            link.symlink_to(target)

    for item in conn.execute("SELECT * FROM uploads"):
        create_account_storage(item["owner_id"])
        source = DATA / "parts" / item["stored"]
        target = account_directory(item["owner_id"], "parts") / item["stored"]
        if source.exists():
            if target.exists():
                raise RuntimeError(f"Conflicting upload parts: {source} and {target}")
            source.rename(target)

    for path in old_directories:
        if path.is_dir() and not any(path.iterdir()):
            path.rmdir()


with db() as conn:
    conn.execute("BEGIN IMMEDIATE")
    conn.execute("CREATE TABLE IF NOT EXISTS files (id TEXT PRIMARY KEY, name TEXT NOT NULL, stored TEXT NOT NULL, size INTEGER NOT NULL, created TEXT NOT NULL)")
    conn.execute("CREATE TABLE IF NOT EXISTS uploads (id TEXT PRIMARY KEY, name TEXT NOT NULL, stored TEXT NOT NULL, size INTEGER NOT NULL, received INTEGER NOT NULL, created REAL NOT NULL)")
    conn.execute("CREATE TABLE IF NOT EXISTS folders (id TEXT PRIMARY KEY, parent_id TEXT, name TEXT NOT NULL, created TEXT NOT NULL)")
    if "folder_id" not in {row["name"] for row in conn.execute("PRAGMA table_info(files)")}:
        conn.execute("ALTER TABLE files ADD COLUMN folder_id TEXT")
    if "folder_id" not in {row["name"] for row in conn.execute("PRAGMA table_info(uploads)")}:
        conn.execute("ALTER TABLE uploads ADD COLUMN folder_id TEXT")
    conn.execute("CREATE TABLE IF NOT EXISTS accounts (id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL)")
    if "legacy_links" not in {row["name"] for row in conn.execute("PRAGMA table_info(accounts)")}:
        conn.execute("ALTER TABLE accounts ADD COLUMN legacy_links INTEGER NOT NULL DEFAULT 0")
    conn.execute("CREATE TABLE IF NOT EXISTS pending_registrations (id TEXT PRIMARY KEY, email TEXT NOT NULL, password_hash TEXT NOT NULL, code_hash TEXT NOT NULL, expires REAL NOT NULL, attempts INTEGER NOT NULL DEFAULT 0)")
    if "resend_at" not in {row["name"] for row in conn.execute("PRAGMA table_info(pending_registrations)")}:
        conn.execute("ALTER TABLE pending_registrations ADD COLUMN resend_at REAL NOT NULL DEFAULT 0")
    conn.execute("DELETE FROM pending_registrations WHERE expires < ?", (time.time(),))
    conn.execute("CREATE TABLE IF NOT EXISTS auth_attempts (address TEXT NOT NULL, email TEXT NOT NULL, created REAL NOT NULL)")
    conn.execute("CREATE INDEX IF NOT EXISTS auth_attempts_created ON auth_attempts(created)")
    for table in ("files", "uploads", "folders"):
        if "owner_id" not in {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN owner_id TEXT NOT NULL DEFAULT 'legacy'")
    conn.execute("DROP INDEX IF EXISTS folders_siblings_unique")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS folders_owner_siblings ON folders (owner_id, COALESCE(parent_id, ''), name COLLATE NOCASE)")
    conn.execute("CREATE INDEX IF NOT EXISTS files_folder_idx ON files (folder_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS folders_parent_idx ON folders (parent_id)")
    migrate_storage(conn)
    stale = conn.execute("SELECT stored, owner_id FROM uploads WHERE created < ?", (time.time() - 86400,)).fetchall()
    for row in stale:
        (account_directory(row["owner_id"], "parts") / row["stored"]).unlink(missing_ok=True)
    conn.execute("DELETE FROM uploads WHERE created < ?", (time.time() - 86400,))
    conn.commit()


def owner():
    account_id = session.get("account_id")
    return account_id if account_id != "legacy" else None


def logged_in():
    return bool(owner())


def usage(conn):
    return sum(conn.execute(f"SELECT COALESCE(SUM(size), 0) FROM {table} WHERE owner_id = ?", (owner(),)).fetchone()[0]
               for table in ("files", "uploads"))


def expire_uploads(conn):
    cutoff = time.time() - 86400
    for row in conn.execute("SELECT stored, owner_id FROM uploads WHERE created < ?", (cutoff,)):
        (account_directory(row["owner_id"], "parts") / row["stored"]).unlink(missing_ok=True)
    conn.execute("DELETE FROM uploads WHERE created < ?", (cutoff,))


def clean_name(value):
    name = str(value or "").strip()
    if not name or name in (".", "..") or len(name) > 200 or any(char in name for char in "/\\\0\r\n"):
        return None
    return name


def preview_type(name):
    extension = Path(name).suffix.lower()
    image_types = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
                   ".gif": "image/gif", ".webp": "image/webp", ".avif": "image/avif"}
    audio_types = {".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".aac": "audio/aac",
                   ".wav": "audio/wav", ".ogg": "audio/ogg", ".flac": "audio/flac"}
    video_types = {".mp4": "video/mp4", ".webm": "video/webm", ".mov": "video/quicktime",
                   ".m4v": "video/mp4"}
    for kind, types in (("image", image_types), ("audio", audio_types), ("video", video_types)):
        if extension in types:
            return kind, types[extension]
    if extension == ".pdf":
        return "pdf", "application/pdf"
    return None, None


@app.template_filter("previewable")
def previewable(name):
    return preview_type(name)[0] is not None


def local_file_path(item):
    folder = LIBRARY / item["id"]
    folder.mkdir(exist_ok=True)
    path = folder / item["name"]
    source = account_directory(item["owner_id"], "files") / item["stored"]
    if not path.is_symlink() or path.resolve() != source:
        path.unlink(missing_ok=True)
        path.symlink_to(source)
    return path


def gif_preview(item):
    if Path(item["name"]).suffix.lower() != ".gif" or item["size"] <= EMBED_LIMIT:
        return None
    previews = account_directory(item["owner_id"], "previews")
    target = previews / (item["stored"] + ".gif")
    if target.is_file() and target.stat().st_size <= EMBED_LIMIT:
        return target
    source = account_directory(item["owner_id"], "files") / item["stored"]
    for width, fps, colors in ((480, 12, 128), (360, 10, 96), (240, 8, 64)):
        temporary = previews / (item["stored"] + "." + secrets.token_hex(6) + ".gif")
        filter_graph = (f"[0:v]fps={fps},scale={width}:-1:flags=lanczos,split[a][b];"
                        f"[a]palettegen=max_colors={colors}[p];[b][p]paletteuse=dither=bayer:bayer_scale=3")
        try:
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(source),
                            "-filter_complex", filter_graph, "-loop", "0", str(temporary)],
                           check=True, timeout=90, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if temporary.stat().st_size <= EMBED_LIMIT:
                os.replace(temporary, target)
                return target
        except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
            break
        finally:
            temporary.unlink(missing_ok=True)
    return None


def valid_folder(conn, folder_id):
    if not folder_id:
        return None
    if conn.execute("SELECT 1 FROM folders WHERE id = ? AND owner_id = ?", (folder_id, owner())).fetchone() is None:
        abort(404)
    return folder_id


def folder_url(folder_id=None):
    return url_for("index", folder=folder_id) if folder_id else url_for("index")


def folder_options(folders):
    children = {}
    for folder in folders:
        children.setdefault(folder["parent_id"], []).append(folder)
    for group in children.values():
        group.sort(key=lambda row: row["name"].lower())
    options = []
    def visit(parent, prefix):
        for folder in children.get(parent, []):
            path = f"{prefix} / {folder['name']}" if prefix else folder["name"]
            options.append((folder["id"], path))
            visit(folder["id"], path)
    visit(None, "")
    return options


def descendants(folders, folder_id):
    children = {}
    for folder in folders:
        children.setdefault(folder["parent_id"], []).append(folder["id"])
    found = {folder_id}
    pending = [folder_id]
    while pending:
        for child in children.get(pending.pop(), []):
            found.add(child)
            pending.append(child)
    return found


@app.context_processor
def csrf_context():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(24)
    return {"csrf": session["csrf"]}


@app.before_request
def check_csrf():
    supplied = request.headers.get("X-CSRF-Token", "") if request.path.startswith("/api/") else request.form.get("csrf", "")
    if request.method == "POST" and (not session.get("csrf") or not hmac.compare_digest(supplied, session["csrf"])):
        abort(403)


@app.template_filter("size")
def size_filter(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{n} B"
        n /= 1024


def verification_hash(registration_id, code):
    return hmac.new(SECRET.encode(), f"{registration_id}:{code}".encode(), "sha256").hexdigest()


def send_verification(email, registration_id, code):
    if not os.environ.get("RESEND_API_KEY"):
        app.logger.error("Drop email verification requires RESEND_API_KEY")
        return False
    resend.api_key = os.environ["RESEND_API_KEY"]
    params = {
        "from": MAIL_FROM,
        "to": [email],
        "template": {"id": VERIFY_TEMPLATE, "variables": {"CODE": code}},
    }
    for attempt in range(3):
        try:
            result = resend.Emails.send(params, {"idempotency_key": f"drop-verification/{registration_id}"})
            app.logger.info("Verification email sent: %s", result["id"])
            return True
        except ResendError as error:
            status = str(error.code)
            if attempt == 2 or (status != "429" and not status.startswith("5")):
                app.logger.warning("Verification email failed (%s)", status)
                return False
            delay = 2 ** attempt
            if status == "429":
                try:
                    delay = max(delay, float(error.headers.get("retry-after", delay)))
                except ValueError:
                    pass
            if delay > 10:
                return False
            time.sleep(delay)
    return False


def begin_registration(conn, email, password):
    registration_id = secrets.token_urlsafe(24)
    code = f"{secrets.randbelow(1_000_000):06d}"
    conn.execute("DELETE FROM pending_registrations WHERE expires < ?", (time.time(),))
    conn.execute("INSERT INTO pending_registrations (id, email, password_hash, code_hash, expires) VALUES (?, ?, ?, ?, ?)",
                 (registration_id, email, generate_password_hash(password), verification_hash(registration_id, code), time.time() + 900))
    conn.commit()
    if not send_verification(email, registration_id, code):
        conn.execute("DELETE FROM pending_registrations WHERE id = ?", (registration_id,))
        conn.commit()
        flash("Could not send a verification code. Please try again later.")
        return
    session["pending_registration"] = registration_id
    return True


@app.get("/verify-email")
def verification_screen():
    if logged_in():
        return redirect(url_for("index"))
    with db() as conn:
        pending = conn.execute("SELECT email, expires, attempts FROM pending_registrations WHERE id = ?",
                               (session.get("pending_registration", ""),)).fetchone()
    if not pending or pending["expires"] < time.time() or pending["attempts"] >= 5:
        session.pop("pending_registration", None)
        flash("Verification expired. Please create your account again.")
        return redirect(url_for("index"))
    return render_template("index.html", files=None, verification_email=pending["email"])


@app.post("/verify-email/resend")
def resend_verification():
    if logged_in():
        return redirect(url_for("index"))
    registration_id = session.get("pending_registration", "")
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        pending = conn.execute("SELECT * FROM pending_registrations WHERE id = ?", (registration_id,)).fetchone()
        now = time.time()
        if not pending or pending["expires"] <= now or pending["attempts"] >= 5:
            return redirect(url_for("verification_screen"))
        last_sent = max(pending["resend_at"], pending["expires"] - 900)
        if now - last_sent < 60:
            flash("Please wait a minute between verification emails.")
            return redirect(url_for("verification_screen"))
        conn.execute("UPDATE pending_registrations SET resend_at = ? WHERE id = ?", (now, registration_id))
        conn.commit()

        code = f"{secrets.randbelow(1_000_000):06d}"
        if not send_verification(pending["email"], secrets.token_urlsafe(24), code):
            flash("Could not resend the code. Please try again later.")
            return redirect(url_for("verification_screen"))

        conn.execute("UPDATE pending_registrations SET code_hash = ?, expires = ? WHERE id = ? AND resend_at = ?",
                     (verification_hash(registration_id, code), time.time() + 900, registration_id, now))
        flash("A new verification code was sent. Use the latest email.")
    return redirect(url_for("verification_screen"))


@app.post("/verify-email/back")
def cancel_verification():
    if logged_in():
        return redirect(url_for("index"))
    with db() as conn:
        conn.execute("DELETE FROM pending_registrations WHERE id = ?",
                     (session.pop("pending_registration", ""),))
    return redirect(url_for("index"))


@app.post("/verify-email")
def verify_email():
    if logged_in():
        return redirect(url_for("index"))
    registration_id = session.get("pending_registration", "")
    code = request.form.get("code", "").strip()
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        pending = conn.execute("SELECT * FROM pending_registrations WHERE id = ?", (registration_id,)).fetchone()
        if not pending or pending["expires"] < time.time() or pending["attempts"] >= 5:
            session.pop("pending_registration", None)
            flash("Verification expired. Please create your account again.")
        elif not re.fullmatch(r"[0-9]{6}", code) or not hmac.compare_digest(pending["code_hash"], verification_hash(registration_id, code)):
            conn.execute("UPDATE pending_registrations SET attempts = attempts + 1 WHERE id = ?", (registration_id,))
            if pending["attempts"] < 4:
                flash("Incorrect verification code. Please try again.")
                return redirect(url_for("verification_screen"))
            session.pop("pending_registration", None)
            flash("Verification expired. Please create your account again.")
        else:
            account_id = secrets.token_urlsafe(24)
            try:
                conn.execute("INSERT INTO accounts (id, email, password_hash) VALUES (?, ?, ?)",
                             (account_id, pending["email"], pending["password_hash"]))
            except sqlite3.IntegrityError:
                session.pop("pending_registration", None)
                flash("An account with that email already exists.")
            else:
                create_account_storage(account_id)
                conn.execute("DELETE FROM pending_registrations WHERE email = ?", (pending["email"],))
                session.clear()
                session["account_id"] = account_id
    return redirect(url_for("index"))


@app.route("/app", methods=["GET", "POST"])
def index():
    if request.method == "POST" and not logged_in():
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        if len(email) > 254 or len(password) > 128:
            flash("Email or password is too long.")
            return render_template("index.html", files=None), 400
        address = request.headers.get("CF-Connecting-IP", request.remote_addr or "")
        with db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            now = time.time()
            conn.execute("DELETE FROM auth_attempts WHERE created < ?", (now - 300,))
            address_attempts = conn.execute("SELECT COUNT(*) FROM auth_attempts WHERE address = ?", (address,)).fetchone()[0]
            email_attempts = conn.execute("SELECT COUNT(*) FROM auth_attempts WHERE email = ?", (email,)).fetchone()[0]
            if address_attempts >= 30 or email_attempts >= 10:
                flash("Too many account attempts. Try again in a few minutes.")
                return render_template("index.html", files=None), 429
            conn.execute("INSERT INTO auth_attempts VALUES (?, ?, ?)", (address, email, now))
            conn.commit()
            account = conn.execute("SELECT * FROM accounts WHERE email = ?", (email,)).fetchone()
            if request.form.get("action") == "register":
                if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email) or len(email) > 254 or not 8 <= len(password) <= 128:
                    flash("Enter a valid email and a password of 8–128 characters.")
                elif account:
                    flash("An account with that email already exists.")
                elif VERIFY_EMAIL:
                    if begin_registration(conn, email, password):
                        return redirect(url_for("verification_screen"))
                    return redirect(url_for("index"))
                else:
                    try:
                        account_id = secrets.token_urlsafe(24)
                        conn.execute("INSERT INTO accounts (id, email, password_hash) VALUES (?, ?, ?)", (account_id, email, generate_password_hash(password)))
                        create_account_storage(account_id)
                        conn.commit()
                        session.clear()
                        session["account_id"] = account_id
                        return redirect(url_for("index"))
                    except sqlite3.IntegrityError:
                        flash("An account with that email already exists.")
            elif account and len(password) <= 128 and check_password_hash(account["password_hash"], password):
                conn.execute("DELETE FROM auth_attempts WHERE email = ?", (email,))
                conn.commit()
                session.clear()
                session["account_id"] = account["id"]
                return redirect(url_for("index"))
            else:
                flash("Email or password is incorrect.")
    if not logged_in():
        if request.method == "GET" and session.get("pending_registration"):
            return redirect(url_for("verification_screen"))
        return render_template("index.html", files=None)
    with db() as conn:
        current_id = valid_folder(conn, request.args.get("folder"))
        conn.execute("BEGIN IMMEDIATE")
        expire_uploads(conn)
        account = conn.execute("SELECT * FROM accounts WHERE id = ?", (owner(),)).fetchone()
        if not account:
            session.clear()
            return redirect(url_for("index"))
        used = usage(conn)
        folders = conn.execute("SELECT * FROM folders WHERE owner_id = ?", (owner(),)).fetchall()
        current = next((folder for folder in folders if folder["id"] == current_id), None)
        breadcrumbs = []
        node = current
        while node:
            breadcrumbs.append(node)
            node = next((folder for folder in folders if folder["id"] == node["parent_id"]), None)
        breadcrumbs.reverse()
        subfolders = [folder for folder in folders if folder["parent_id"] == current_id]
        subfolders.sort(key=lambda row: row["name"].lower())
        files = conn.execute("SELECT * FROM files WHERE folder_id IS ? AND owner_id = ? ORDER BY created DESC", (current_id, owner())).fetchall()
    choices = folder_options(folders)
    destinations = {folder["id"]: [(fid, path) for fid, path in choices if fid not in descendants(folders, folder["id"])]
                    for folder in subfolders}
    preview_paths = {}
    if account["legacy_links"]:
        with db() as conn:
            all_files = conn.execute("SELECT name, folder_id FROM files WHERE owner_id = ?", (owner(),)).fetchall()
        library_counts = Counter(file["name"] for file in all_files)
        root_counts = Counter(file["name"] for file in all_files if file["folder_id"] is None)
        name_counts = Counter(file["name"] for file in files)
        routes = app.url_map.bind("")
        for file in files:
            name = file["name"]
            candidates = []
            if library_counts[name] == 1 or (current_id is None and root_counts[name] == 1):
                candidates.append(name)
            if name_counts[name] == 1:
                candidates.append("/".join([folder["name"] for folder in breadcrumbs] + [name]))
            for path in candidates:
                # Avoid offering links intercepted by another application route.
                try:
                    endpoint, _ = routes.match("/" + path, method="GET")
                except HTTPException:
                    continue
                if endpoint == "named_preview":
                    preview_paths[file["id"]] = path
                    break
            local_file_path(file)
    return render_template("index.html", files=files, subfolders=subfolders, current_id=current_id,
                           breadcrumbs=breadcrumbs, folder_choices=choices, folder_destinations=destinations,
                           preview_paths=preview_paths, used=used, quota=QUOTA, email=account["email"])


@app.get("/")
def home():
    return redirect(url_for("index"))


@app.post("/folders/new")
def create_folder():
    if not logged_in():
        abort(403)
    name = clean_name(request.form.get("name"))
    if name is None:
        return "Enter a folder name without slashes, up to 200 characters.", 400
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        parent_id = valid_folder(conn, request.form.get("parent_id"))
        try:
            conn.execute("INSERT INTO folders (id,parent_id,name,created,owner_id) VALUES (?, ?, ?, ?, ?)",
                         (secrets.token_urlsafe(18), parent_id, name, datetime.now(timezone.utc).isoformat(), owner()))
            conn.commit()
        except sqlite3.IntegrityError:
            return "A folder with that name already exists here.", 409
    flash(f"Created {name}.")
    return redirect(folder_url(parent_id))


@app.post("/folders/<folder_id>/rename")
def rename_folder(folder_id):
    if not logged_in():
        abort(403)
    name = clean_name(request.form.get("name"))
    if name is None:
        return "Enter a folder name without slashes, up to 200 characters.", 400
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        valid_folder(conn, folder_id)
        try:
            conn.execute("UPDATE folders SET name = ? WHERE id = ?", (name, folder_id))
            conn.commit()
        except sqlite3.IntegrityError:
            return "A folder with that name already exists here.", 409
    flash("Folder renamed.")
    return redirect(folder_url(request.form.get("current_folder")))


@app.post("/folders/<folder_id>/move")
def move_folder(folder_id):
    if not logged_in():
        abort(403)
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        valid_folder(conn, folder_id)
        destination = valid_folder(conn, request.form.get("destination"))
        folders = conn.execute("SELECT id, parent_id FROM folders WHERE owner_id = ?", (owner(),)).fetchall()
        if destination in descendants(folders, folder_id):
            return "A folder cannot go inside itself or one of its subfolders.", 400
        try:
            conn.execute("UPDATE folders SET parent_id = ? WHERE id = ?", (destination, folder_id))
            conn.commit()
        except sqlite3.IntegrityError:
            return "A folder with that name already exists in the destination.", 409
    flash("Folder moved.")
    return redirect(folder_url(request.form.get("current_folder")))


@app.post("/folders/<folder_id>/delete")
def delete_folder(folder_id):
    if not logged_in():
        abort(403)
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        valid_folder(conn, folder_id)
        if conn.execute("SELECT 1 FROM folders WHERE parent_id = ?", (folder_id,)).fetchone() or conn.execute("SELECT 1 FROM files WHERE folder_id = ?", (folder_id,)).fetchone() or conn.execute("SELECT 1 FROM uploads WHERE folder_id = ?", (folder_id,)).fetchone():
            return "Move or delete the contents before deleting this folder.", 409
        conn.execute("DELETE FROM folders WHERE id = ?", (folder_id,))
        conn.commit()
    flash("Empty folder deleted.")
    return redirect(folder_url(request.form.get("current_folder")))


@app.post("/files/<token>/rename")
def rename_file(token):
    if not logged_in():
        abort(403)
    name = clean_name(request.form.get("name"))
    if name is None:
        return "Enter a file name without slashes, up to 200 characters.", 400
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        item = conn.execute("SELECT * FROM files WHERE id = ? AND owner_id = ?", (token, owner())).fetchone()
        if item is None:
            abort(404)
        conn.execute("UPDATE files SET name = ? WHERE id = ?", (name, token))
        conn.commit()
    if name != item["name"] and (LIBRARY / token).is_dir():
        (LIBRARY / token / item["name"]).unlink(missing_ok=True)
        local_file_path({**dict(item), "name": name})
    flash("File renamed. Its share link still works.")
    return redirect(folder_url(request.form.get("current_folder")))


@app.post("/files/<token>/move")
def move_file(token):
    if not logged_in():
        abort(403)
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("SELECT 1 FROM files WHERE id = ? AND owner_id = ?", (token, owner())).fetchone() is None:
            abort(404)
        destination = valid_folder(conn, request.form.get("destination"))
        conn.execute("UPDATE files SET folder_id = ? WHERE id = ?", (destination, token))
        conn.commit()
    flash("File moved. Its share link still works.")
    return redirect(folder_url(request.form.get("current_folder")))


@app.post("/upload")
def upload():
    if not logged_in():
        abort(403)
    incoming = request.files.getlist("files")
    if not incoming or all(not item.filename for item in incoming):
        flash("Choose at least one file.")
        return redirect(url_for("index"))
    count = 0
    uploaded_tokens = []
    targets = []
    try:
        with db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            expire_uploads(conn)
            folder_id = valid_folder(conn, request.form.get("folder_id"))
            remaining = QUOTA - usage(conn)
            for item in incoming:
                if not item.filename:
                    continue
                name = clean_name(item.filename)
                if name is None:
                    abort(400, "Invalid file name.")
                token, stored = secrets.token_urlsafe(24), secrets.token_hex(24)
                target = account_directory(owner(), "files") / stored
                targets.append(target)
                item.save(target)
                size = target.stat().st_size
                if size > MAX_FILE or remaining < size:
                    abort(413, "Storage quota or file size limit exceeded.")
                remaining -= size
                conn.execute("INSERT INTO files (id,name,stored,size,created,folder_id,owner_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
                             (token, name, stored, size, datetime.now(timezone.utc).isoformat(), folder_id, owner()))
                uploaded_tokens.append(token)
                count += 1
    except Exception:
        for target in targets:
            target.unlink(missing_ok=True)
        raise
    flash(f"Uploaded {count} file{'s' if count != 1 else ''}.")
    with db() as conn:
        recent = [conn.execute("SELECT * FROM files WHERE id = ?", (token,)).fetchone() for token in uploaded_tokens]
    for saved in recent:
        gif_preview(saved)
    return redirect(folder_url(folder_id))


@app.post("/api/uploads")
def start_upload():
    if not logged_in():
        abort(403)
    data = request.get_json(silent=True) or {}
    name = clean_name(data.get("name"))
    if name is None:
        return jsonify(error="Invalid file name."), 400
    size = data.get("size")
    if not isinstance(size, int) or size < 0 or size > MAX_FILE:
        return jsonify(error="File must be 2 GB or smaller."), 400
    upload_id = secrets.token_urlsafe(24)
    stored = secrets.token_hex(24)
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        expire_uploads(conn)
        folder_id = valid_folder(conn, data.get("folder_id"))
        if usage(conn) + size > QUOTA:
            return jsonify(error="Your 6 GB storage limit would be exceeded."), 413
        (account_directory(owner(), "parts") / stored).touch(exist_ok=False)
        conn.execute("INSERT INTO uploads (id, name, stored, size, received, created, folder_id, owner_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                     (upload_id, name, stored, size, 0, time.time(), folder_id, owner()))
        conn.commit()
    return jsonify(id=upload_id, chunk_size=CHUNK_SIZE), 201


@app.post("/api/uploads/<upload_id>/chunks")
def upload_chunk(upload_id):
    if not logged_in():
        abort(403)
    offset = request.headers.get("X-Upload-Offset", "")
    if not offset.isdecimal():
        return jsonify(error="Missing upload offset."), 400
    offset = int(offset)
    if request.content_length is None or request.content_length > CHUNK_SIZE or request.content_length == 0:
        return jsonify(error="Chunk must be between 1 byte and 8 MB."), 400
    body = request.get_data()
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        item = conn.execute("SELECT * FROM uploads WHERE id = ? AND owner_id = ?", (upload_id, owner())).fetchone()
        if item is None:
            abort(404)
        if offset != item["received"] or len(body) + offset > item["size"]:
            return jsonify(error="Upload is out of order."), 409
        target = account_directory(item["owner_id"], "parts") / item["stored"]
        with target.open("r+b") as part:
            part.truncate(offset)
            part.seek(offset)
            part.write(body)
        received = offset + len(body)
        conn.execute("UPDATE uploads SET received = ?, created = ? WHERE id = ?", (received, time.time(), upload_id))
        conn.commit()
    return jsonify(received=received)


@app.post("/api/uploads/<upload_id>/finish")
def finish_upload(upload_id):
    if not logged_in():
        abort(403)
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        item = conn.execute("SELECT * FROM uploads WHERE id = ? AND owner_id = ?", (upload_id, owner())).fetchone()
        if item is None:
            abort(404)
        part = account_directory(item["owner_id"], "parts") / item["stored"]
        if item["received"] != item["size"] or part.stat().st_size != item["size"]:
            return jsonify(error="Upload is incomplete."), 409
        token = secrets.token_urlsafe(24)
        os.replace(part, account_directory(item["owner_id"], "files") / item["stored"])
        conn.execute("INSERT INTO files (id, name, stored, size, created, folder_id, owner_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
                     (token, item["name"], item["stored"], item["size"], datetime.now(timezone.utc).isoformat(), item["folder_id"], owner()))
        conn.execute("DELETE FROM uploads WHERE id = ?", (upload_id,))
        conn.commit()
    with db() as conn:
        saved = conn.execute("SELECT * FROM files WHERE id = ?", (token,)).fetchone()
    gif_preview(saved)
    return jsonify(url=url_for("download", token=token, _external=True)), 201


@app.post("/api/uploads/<upload_id>/cancel")
def cancel_upload(upload_id):
    if not logged_in():
        abort(403)
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        item = conn.execute("SELECT * FROM uploads WHERE id = ? AND owner_id = ?", (upload_id, owner())).fetchone()
        if item is None:
            abort(404)
        (account_directory(item["owner_id"], "parts") / item["stored"]).unlink(missing_ok=True)
        conn.execute("DELETE FROM uploads WHERE id = ?", (upload_id,))
    return jsonify(ok=True)


@app.get("/f/<token>")
def download(token):
    with db() as conn:
        item = conn.execute("SELECT * FROM files WHERE id = ?", (token,)).fetchone()
    if item is None:
        abort(404)
    return send_from_directory(account_directory(item["owner_id"], "files"), item["stored"], as_attachment=True, download_name=item["name"],
                               mimetype="application/octet-stream", max_age=0)


def preview_response(item):
    _, mime = preview_type(item["name"])
    if mime is None:
        return redirect(url_for("download", token=item["id"]))
    optimized = gif_preview(item)
    directory = account_directory(item["owner_id"], "previews" if optimized else "files")
    stored = optimized.name if optimized else item["stored"]
    return send_from_directory(directory, stored, as_attachment=False, download_name=item["name"],
                               mimetype=mime, conditional=True, max_age=3600)


@app.get("/preview/<token>")
def preview_by_id(token):
    with db() as conn:
        item = conn.execute("SELECT * FROM files WHERE id = ?", (token,)).fetchone()
    if item is None:
        abort(404)
    return preview_response(item)


@app.get("/media/<token>")
def media(token):
    with db() as conn:
        item = conn.execute("SELECT * FROM files WHERE id = ?", (token,)).fetchone()
    if item is None:
        abort(404)
    _, mime = preview_type(item["name"])
    if mime is None:
        abort(404)
    return preview_response(item)


@app.get("/<path:requested_path>")
def named_preview(requested_path):
    parts = requested_path.split("/")
    if any(clean_name(part) != part for part in parts):
        abort(404)
    with db() as conn:
        legacy_account = conn.execute("SELECT id FROM accounts WHERE legacy_links = 1").fetchone()
        if legacy_account is None:
            abort(404)
        account_id = legacy_account["id"]
        if len(parts) == 1:
            root_matches = conn.execute("SELECT * FROM files WHERE owner_id = ? AND name = ? AND folder_id IS NULL", (account_id, parts[0])).fetchall()
            matches = root_matches or conn.execute("SELECT * FROM files WHERE owner_id = ? AND name = ?", (account_id, parts[0])).fetchall()
        else:
            parent_id = None
            for name in parts[:-1]:
                folder = conn.execute("SELECT id FROM folders WHERE owner_id = ? AND parent_id IS ? AND name = ?", (account_id, parent_id, name)).fetchone()
                if folder is None:
                    abort(404)
                parent_id = folder["id"]
            matches = conn.execute("SELECT * FROM files WHERE owner_id = ? AND folder_id = ? AND name = ?", (account_id, parent_id, parts[-1])).fetchall()
    if not matches:
        abort(404)
    if len(matches) > 1:
        return "More than one file has this name. Use its unique preview or download link.", 409
    return preview_response(matches[0])


@app.post("/delete/<token>")
def delete(token):
    if not logged_in():
        abort(403)
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        item = conn.execute("SELECT * FROM files WHERE id = ? AND owner_id = ?", (token, owner())).fetchone()
        if item is None:
            abort(404)
        conn.execute("DELETE FROM files WHERE id = ? AND owner_id = ?", (token, owner()))
        conn.commit()
    (account_directory(item["owner_id"], "files") / item["stored"]).unlink(missing_ok=True)
    local_path = LIBRARY / token / item["name"]
    local_path.unlink(missing_ok=True)
    if local_path.parent.is_dir() and not any(local_path.parent.iterdir()):
        local_path.parent.rmdir()
    (account_directory(item["owner_id"], "previews") / (item["stored"] + ".gif")).unlink(missing_ok=True)
    flash("File deleted. Its share link no longer works.")
    return redirect(folder_url(request.form.get("current_folder")))


@app.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("index"))


@app.errorhandler(RequestEntityTooLarge)
def too_large(error):
    return error.description, 413


@app.after_request
def headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    if request.path.startswith("/static/"):
        response.headers["Cache-Control"] = "public, max-age=86400"
    elif request.endpoint in ("preview_by_id", "named_preview", "media") and response.status_code in (200, 206) and response.mimetype != "text/html":
        response.headers["Cache-Control"] = "public, max-age=3600"
    else:
        response.headers["Cache-Control"] = "private, no-store, max-age=0"
    return response

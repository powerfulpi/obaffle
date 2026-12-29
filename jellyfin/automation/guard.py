"""Poll completed downloads and atomically publish only validated copies."""

import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import requests

from media_scan import Unsafe, filetype, inspect_file, signature, version

HERE = Path(__file__).resolve().parent
ROOT = Path("/srv2/MediaArchive/Managed")
PRIVATE = ROOT.parent / "MediaGuard"
APPROVED = ROOT / "approved"
BASE = "http://127.0.0.1:8080/api/v2/"
MAPPINGS = {"qbittorrent": "torrents", "sabnzbd": "usenet/complete"}
CATEGORIES = {"movies", "tv", "music"}
os.umask(0o077)


def secret(name):
    return (HERE / "state" / name).read_text().strip()


def setup():
    if not os.path.ismount("/srv2"):
        raise OSError("Missing media disk")
    for d in (
        PRIVATE / "work",
        PRIVATE / "quarantine",
        PRIVATE / "reports",
        *(APPROVED / x for x in MAPPINGS.values()),
    ):
        d.mkdir(mode=0o700, parents=True, exist_ok=True)
    for sub in MAPPINGS.values():
        for category in CATEGORIES:
            (APPROVED / sub / category).mkdir(mode=0o700, exist_ok=True)
    for d in (
        PRIVATE,
        APPROVED,
        PRIVATE / "work",
        PRIVATE / "quarantine",
        PRIVATE / "reports",
    ):
        d.chmod(0o700)


def qbit():
    client = requests.Session()
    client.trust_env = False
    client.headers["Referer"] = "http://127.0.0.1:8080/"
    r = client.post(
        BASE + "auth/login",
        data={"username": "admin", "password": secret("qbittorrent-password")},
        timeout=10,
    )
    if not client.cookies or not r.ok:
        raise OSError("qBittorrent login failed")
    return client


def torrents():
    with qbit() as client:
        try:
            r = client.get(BASE + "torrents/info", timeout=15)
            r.raise_for_status()
            for t in r.json():
                if (
                    t["category"] in CATEGORIES
                    and t["progress"] == 1
                    and t["state"]
                    in {
                        "uploading",
                        "stalledUP",
                        "pausedUP",
                        "stoppedUP",
                        "queuedUP",
                        "forcedUP",
                    }
                ):
                    yield t["hash"], t["content_path"]
        finally:
            client.post(BASE + "auth/logout", timeout=8)


def usenet():
    start = 0
    while True:
        r = requests.post(
            "http://127.0.0.1:8081/api",
            data={
                "mode": "history",
                "start": start,
                "limit": 100,
                "apikey": secret("sabnzbd-key"),
                "output": "json",
            },
            timeout=20,
        )
        r.raise_for_status()
        history = r.json()["history"]
        for entry in history["slots"]:
            if entry["status"] == "Completed" and entry["category"] in CATEGORIES:
                yield entry["nzo_id"], entry["storage"]
        start += len(history["slots"])
        if not history["slots"] or start >= int(history["noofslots"]):
            return


def source_path(client, raw):
    prefix = Path("/data") / MAPPINGS[client]
    path = Path(raw)
    if ".." in path.parts or not path.is_relative_to(prefix) or path == prefix:
        raise Unsafe("unexpected download path")
    rel = path.relative_to("/data")
    if path.relative_to(prefix).as_posix() in CATEGORIES | {"incomplete"}:
        raise Unsafe("shared download directory")
    source = ROOT / rel
    if source.resolve() != source:
        raise Unsafe("linked path")
    return source


def inventory(source):
    info = {}

    def visit(path):
        st = path.lstat()
        if stat.S_ISDIR(st.st_mode):
            for child in path.iterdir():
                visit(child)
        elif stat.S_ISREG(st.st_mode):
            info[path] = signature(st)
        else:
            raise Unsafe("link or special file", path.name)

    visit(source)
    return info


def publish(source, destination):
    if destination.exists():
        raise Unsafe("existing approved destination")
    files = inventory(source)
    if not files:
        raise OSError("Empty download")
    count = 0
    large = 0
    size = 0
    with tempfile.TemporaryDirectory(dir=PRIVATE / "work") as tmp:
        copy = Path(tmp) / "item"
        for item in files:
            try:
                kind = filetype(item)
                target = copy / item.relative_to(source)
                target.parent.mkdir(parents=True, exist_ok=True)
                length, segmented = inspect_file(item, target)
            except Unsafe as reason:
                reason.filename = item.name
                raise
            size += length
            large += int(segmented)
            if kind == "metadata":
                target.unlink()  # Only the private scratch copy.
            elif kind == "media":
                count += 1
        if not count:
            raise Unsafe("no recognized media")
        if inventory(source) != files:
            raise OSError("Download changed during scan")
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.exists():
            raise Unsafe("existing approved destination")
        copy.rename(destination)
    return {
        "status": "approved",
        "files": len(files),
        "bytes": size,
        "segmented": large,
    }


def record(path, value):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(value, indent=2) + "\n")
    temp.replace(path)


def hold(source, key):
    # Never follow links, unlink a user's download, or put a rejected item
    # in a library. Preserve an independent restricted copy for inspection.
    dest = PRIVATE / "quarantine" / key
    if dest.exists() or source is None:
        return
    files = inventory(source)
    with tempfile.TemporaryDirectory(dir=PRIVATE / "work") as tmp:
        for f in files:
            out = Path(tmp) / ("item" if f == source else f.relative_to(source))
            out.parent.mkdir(parents=True, exist_ok=True)
            with (
                os.fdopen(
                    os.open(f, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb"
                ) as src,
                out.open("xb") as dst,
            ):
                if not stat.S_ISREG(os.fstat(src.fileno()).st_mode):
                    raise Unsafe("special file")
                shutil.copyfileobj(src, dst, 1024 * 1024)
        Path(tmp).rename(dest)


def process(client, uid, raw):
    key = hashlib.sha256((client + "\0" + uid + "\0" + raw).encode()).hexdigest()[:20]
    report = PRIVATE / "reports" / (key + ".json")
    if report.exists():
        old = json.loads(report.read_text())
        if old.get("pending"):
            isolate(report, old)
        return
    try:
        source = source_path(client, raw)
        if not source.exists():
            return
        result = publish(source, APPROVED / source.relative_to(ROOT))
    except Unsafe as reason:
        result = {"status": "blocked", "reason": str(reason), "pending": True}
        if reason.filename:
            result["flagged_file"] = reason.filename
    result.update(client=client, path=raw, job=uid, time=time.time())
    record(report, result)
    print(
        key, result["status"], "segmented files", result.get("segmented", 0), flush=True
    )
    if result.get("pending"):
        isolate(report, result)


def isolate(report, result):
    # Persist each step so an interrupted pause or copy can be retried.
    if result["client"] == "qbittorrent" and not result.get("stopped"):
        with qbit() as qb:
            try:
                qb.post(
                    BASE + "torrents/stop", data={"hashes": result["job"]}, timeout=10
                ).raise_for_status()
            finally:
                qb.post(BASE + "auth/logout", timeout=8)
        result["stopped"] = True
        record(report, result)
    try:
        source = source_path(result["client"], result["path"])
        hold(source, report.stem)
        result["quarantined"] = True
    except (Unsafe, FileNotFoundError):
        # Never follow unsafe paths, links or devices to make a copy.
        result["quarantined"] = False
    result["pending"] = False
    record(report, result)


def poll():
    setup()
    version()
    failures = []
    for client, feed in [("qbittorrent", torrents), ("sabnzbd", usenet)]:
        try:
            for uid, raw in list(feed()):
                try:
                    process(client, uid, raw)
                except (
                    OSError,
                    ValueError,
                    KeyError,
                    TypeError,
                    subprocess.SubprocessError,
                ) as exc:
                    failures.append(client + " " + type(exc).__name__)
        except (
            OSError,
            ValueError,
            KeyError,
            TypeError,
            subprocess.SubprocessError,
        ) as exc:
            failures.append(client + " " + type(exc).__name__)
    if failures:
        print("Scan pending:", failures[:3], flush=True)
        raise OSError("Incomplete cycle")


if __name__ == "__main__":
    import fcntl

    lock = (HERE / "state/guard.lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        poll()
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        subprocess.SubprocessError,
    ) as exc:
        print("Guard waiting:", type(exc).__name__, flush=True)
        sys.exit(1)

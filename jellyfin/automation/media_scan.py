"""Local ClamAV scanning. Only explicit clean replies permit publication."""

import os
import socket
import stat
import struct
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

# Below the installed clamd stream and file limits. Overlap avoids simple
# boundary splits but cannot reproduce whole-container analysis.
WINDOW = 24 * 1024**2
OVERLAP = 256 * 1024
MEDIA = {
    "mkv",
    "mk3d",
    "mp4",
    "m4v",
    "avi",
    "mov",
    "webm",
    "mpg",
    "mpeg",
    "ts",
    "m2ts",
    "ogv",
    "wmv",
    "flac",
    "mp3",
    "m4a",
    "aac",
    "opus",
    "wav",
    "ogg",
    "alac",
    "wma",
    "aiff",
}
SUBS = {"srt", "ass", "ssa", "vtt"}
SIDE = {
    "txt",
    "nfo",
    "jpg",
    "jpeg",
    "png",
    "webp",
    "xml",
    "sqlite",
    "sfv",
    "md5",
    "sha1",
    "cue",
    "log",
    "db",
    "info",
    "gif",
    "ds_store",
}
BLOCK = {
    "exe",
    "com",
    "scr",
    "bat",
    "cmd",
    "msi",
    "msp",
    "ps1",
    "psm1",
    "sh",
    "bash",
    "zsh",
    "app",
    "appimage",
    "dmg",
    "pkg",
    "deb",
    "rpm",
    "run",
    "bin",
    "dll",
    "sys",
    "js",
    "jse",
    "vbs",
    "vbe",
    "wsf",
    "wsh",
    "hta",
    "lnk",
    "url",
    "desktop",
    "jar",
    "py",
    "pl",
    "php",
    "rb",
    "reg",
    "inf",
    "scf",
    "pif",
    "cpl",
    "iso",
    "img",
    "zip",
    "rar",
    "7z",
    "gz",
    "tar",
    "html",
    "htm",
    "svg",
    "chm",
    "shortcut",
    "torrent",
    "nzb",
}


class Unsafe(Exception):
    def __init__(self, reason, filename=None):
        super().__init__(reason)
        self.filename = filename


def command(msg, data=None):
    with socket.create_connection(("127.0.0.1", 3310), timeout=5) as sock:
        sock.settimeout(145)
        sock.sendall(b"z" + msg + b"\0")
        if data is not None:
            for offset in range(0, len(data), 1024 * 1024):
                chunk = memoryview(data)[offset : offset + 1024 * 1024]
                sock.sendall(struct.pack("!I", len(chunk)))
                sock.sendall(chunk)
            sock.sendall(bytes(4))
        answer = b""
        while len(answer) < 4096:
            part = sock.recv(4096)
            if not part:
                break
            answer += part
            if answer.endswith(b"\0"):
                return answer[:-1]
        raise OSError("No complete response from ClamAV")


def version():
    answer = command(b"VERSION").decode()
    stamp = datetime.strptime(answer.split("/")[-1], "%a %b %d %H:%M:%S %Y").replace(
        tzinfo=timezone.utc
    )
    if datetime.now(timezone.utc) - stamp > timedelta(days=7):
        raise OSError("Stale signatures")
    return answer


def scan_chunk(data):
    result = command(b"INSTREAM", data)
    if result.endswith(b" FOUND"):
        raise Unsafe("ClamAV detection")
    if result != b"stream: OK":
        raise OSError("Unconfirmed scan")


def filetype(path):
    ext = path.suffix.lower()[1:]
    parts = path.name.casefold().rstrip(" .").split(".")[1:]
    if BLOCK.intersection(parts[-2:]) or any(
        c in path.name for c in "\u202e\u202d\n\r"
    ):
        raise Unsafe("blocked filename")
    if ext in MEDIA:
        return "media"
    if ext in SUBS:
        return "subtitle"
    if ext in SIDE or path.name == ".DS_Store":
        return "metadata"
    raise Unsafe("unrecognized file type")


def validate(path, kind):
    mime = subprocess.check_output(
        ["file", "-b", "--mime-type", "--", str(path)],
        timeout=15,
        stderr=subprocess.DEVNULL,
    ).strip()
    if kind == "media" and not (
        mime.startswith((b"video/", b"audio/"))
        or mime in (b"application/ogg", b"application/mp4")
    ):
        raise Unsafe("media type mismatch")
    if kind == "subtitle" and not (
        mime.startswith(b"text/")
        or mime in (b"application/x-subrip", b"application/x-subtitle")
    ):
        raise Unsafe("subtitle type mismatch")


def signature(st):
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def inspect_file(source, target=None):
    kind = filetype(source)
    fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode):
            raise Unsafe("special file")
        total = 0
        overlap = b""
        pending = None
        # Keep at most two windows in flight and never publish before both finish.
        with (
            target.open("xb") if target else open(os.devnull, "wb") as out,
            ThreadPoolExecutor(max_workers=2) as workers,
        ):
            while data := f.read(WINDOW - len(overlap)):
                if total == 0 and data.startswith(
                    (b"MZ", b"\x7fELF", b"#!", b"PK\x03\x04", b"Rar!")
                ):
                    raise Unsafe("executable or archive header")
                check = workers.submit(scan_chunk, overlap + data)
                if pending is not None:
                    pending.result()
                pending = check
                out.write(data)
                total += len(data)
                overlap = data[-OVERLAP:]
            if pending is not None:
                pending.result()
        if total != before.st_size or signature(before) != signature(os.fstat(fd)):
            raise OSError("File changed during scan")
        if kind != "metadata":
            validate(target or source, kind)
    return total, total > WINDOW

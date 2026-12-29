"""Report new Media Guard blocks to the local ChatGPT watch without opening media."""

import argparse
import fcntl
import json
import os
import re
from pathlib import Path

import guard


def label(value):
    # Filenames are untrusted. Limit the text and preserve the extension.
    name = Path(value).name
    name = "".join(char if char.isprintable() else "?" for char in name)
    return name if len(name) <= 160 else name[:120] + "..." + name[-36:]


def check(private, mark=()):
    reports = private / "reports"
    state = private / "chatgpt-seen.json"
    if not reports.is_dir():
        raise OSError("Media Guard reports unavailable")
    with (private / "chatgpt-watch.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        seen = json.loads(state.read_text()) if state.exists() else {}
        alerts = []
        for path in sorted(reports.iterdir()):
            if not re.fullmatch(r"[0-9a-f]{20}\.json", path.name) or path.is_symlink():
                continue
            data = json.loads(path.read_text())
            if data["status"] != "blocked" or seen.get(path.stem) == data["time"]:
                continue
            if path.stem in mark:
                seen[path.stem] = data["time"]
                continue
            isolation = "quarantined" if data.get("quarantined") else "blocked without copy"
            alerts.append(
                {
                    "id": path.stem,
                    "item": label(data["path"]),
                    "file": label(data.get("flagged_file", "")),
                    "reason": data["reason"],
                    "isolation": "pending" if data.get("pending") else isolation,
                }
            )
        if mark:
            guard.record(state, seen)
        return alerts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seen", nargs="+", metavar="REPORT_ID", default=[])
    args = parser.parse_args()
    if not os.path.ismount("/srv2"):
        parser.error("Media disk unavailable")
    if any(not re.fullmatch(r"[0-9a-f]{20}", key) for key in args.seen):
        parser.error("Invalid Media Guard report ID")
    alerts = check(guard.PRIVATE, args.seen)
    if not args.seen:
        print(json.dumps(alerts))

"""Read-only checks of the scanner, timer, import mappings and downloader filters."""

import json
import subprocess
from collections import Counter

from connect import kinds, secret, session
from guard import BASE, PRIVATE, qbit
from install_guard import mappings
from media_scan import BLOCK, scan_chunk, version


def main():
    print(version())
    scan_chunk(b"Obaffle media scanner health check")
    for cmd in ["is-enabled", "is-active"]:
        subprocess.run(
            ["systemctl", "--user", cmd, "--quiet", "media-guard.timer"], check=True
        )
    service = subprocess.check_output(
        [
            "systemctl",
            "--user",
            "show",
            "media-guard.service",
            "-p",
            "Result",
            "--value",
        ],
        text=True,
    ).strip()
    if service != "success":
        raise SystemExit("Check journalctl --user -u media-guard.service")
    for app in kinds:
        mappings(app)
    with qbit() as client:
        try:
            prefs = client.get(BASE + "app/preferences", timeout=10).json()
            if not prefs["excluded_file_names_enabled"] or not {
                "*." + suffix for suffix in BLOCK
            }.issubset(prefs["excluded_file_names"].splitlines()):
                raise SystemExit("Check qBittorrent exclusions")
        finally:
            client.post(BASE + "auth/logout", timeout=8)
    cfg = session.post(
        "http://127.0.0.1:8081/api",
        data={
            "mode": "get_config",
            "section": "misc",
            "apikey": secret("sabnzbd-key"),
            "output": "json",
        },
        timeout=10,
    ).json()["config"]["misc"]
    if int(cfg["action_on_unwanted_extensions"]) != 1 or not {
        "exe",
        "scr",
        "bat",
        "ps1",
        "msi",
    }.issubset(cfg["unwanted_extensions"]):
        raise SystemExit("Check SABnzbd unwanted extensions")
    print("Guard timer and download filters active")
    reports = Counter()
    for report in (PRIVATE / "reports").glob("*.json"):
        result = json.loads(report.read_text())
        reports[result["status"]] += 1
        reports["segmented files"] += result.get("segmented", 0)
    print("Reports", dict(reports))


if __name__ == "__main__":
    main()

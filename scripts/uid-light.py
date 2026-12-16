#!/usr/bin/env python3
"""Drive the ProLiant UID light from systemd and SSH session state."""

import argparse
import os
import signal
import sqlite3
import subprocess
import threading
import time
from pathlib import Path

FLASH_INTERVALS = {"transition": 0.5, "ssh": 1}
MINECRAFT_LIFECYCLE = r"\[Server thread/INFO\].*(Done \([^)]+\)! For help|Stopping server)"


def command(*args):
    return subprocess.run(args, capture_output=True, text=True, timeout=3)


def session_has_terminal(leader):
    if not leader or not leader.isdecimal():
        return False
    try:
        groups = Path(f"/proc/{leader}/cgroup").read_text().splitlines()
        group = next((line[3:] for line in groups if line.startswith("0::/")), None)
        if group is None:
            return False
        processes = (Path("/sys/fs/cgroup") / group.lstrip("/") / "cgroup.procs").read_text()
    except FileNotFoundError:
        return False
    for pid in processes.split():
        try:
            # A controlling terminal distinguishes an interactive SSH shell
            # from forwarding and other background connections.
            stat = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
            if stat[4] != "0":
                return True
        except FileNotFoundError:
            continue
    return False


def ssh_active():
    sessions = command("loginctl", "list-sessions", "--no-legend", "--no-pager")
    sessions.check_returncode()
    for row in sessions.stdout.splitlines():
        if not row.strip():
            continue
        session = row.split()[0]
        result = command("loginctl", "show-session", "-p", "Remote", "-p", "Service",
                         "-p", "State", "-p", "Leader", "--", session)
        # A session may disappear between listing and querying it.
        if result.returncode and "no session" in result.stderr.lower():
            continue
        result.check_returncode()
        properties = dict(line.split("=", 1) for line in result.stdout.splitlines())
        if (properties.get("Remote") == "yes"
                and properties.get("Service") in {"sshd", "sshd-session"}
                and properties.get("State") in {"active", "online"}
                and session_has_terminal(properties.get("Leader"))):
            return True
    return False


def minecraft_ready(invocation):
    if not invocation:
        return False
    result = command("journalctl", f"_SYSTEMD_INVOCATION_ID={invocation}",
                     "--grep", MINECRAFT_LIFECYCLE, "-n", "1", "-o", "cat", "--no-pager")
    if result.returncode != 1 or result.stderr:
        result.check_returncode()
    return "For help" in result.stdout


def atm10_restart_pending(panel_db):
    # The panel implements restart as separate stop and start calls. Check its
    # job during the inactive gap when systemd may have no pending unit job.
    if not panel_db.is_file():
        return False
    try:
        with sqlite3.connect(panel_db.absolute().as_uri() + "?mode=ro", uri=True,
                             timeout=0.1) as db:
            return db.execute(
                "SELECT 1 FROM jobs WHERE server = 'atm10' AND action = 'restart' "
                "AND status = 'running' AND updated > ? LIMIT 1",
                (time.time() - 360,),
            ).fetchone() is not None
    except sqlite3.OperationalError:
        return False


def status_mode(unit, user, atm10_panel_db=None):
    manager = ["--user", f"--machine={user}@.host"] if user else []
    result = command("systemctl", *manager, "show", "-p", "ActiveState", "-p", "Job",
                     "-p", "InvocationID", "--", unit)
    result.check_returncode()
    properties = dict(line.split("=", 1) for line in result.stdout.splitlines())
    state = properties["ActiveState"]
    if state in {"activating", "deactivating", "reloading", "refreshing"} or properties.get("Job"):
        return "transition"
    if atm10_panel_db is not None:
        if state == "active" and not minecraft_ready(properties.get("InvocationID")):
            return "transition"
        if state == "inactive" and atm10_restart_pending(atm10_panel_db):
            return "transition"
    if ssh_active():
        return "ssh"
    return "solid" if state == "active" else "off"


def set_light(on):
    result = command("/usr/bin/ipmitool", "-I", "open", "chassis", "identify",
                     "force" if on else "0")
    if result.returncode:
        raise SystemExit(result.stderr.strip() or "IPMI UID command failed")


def watch(unit, user, stopped, atm10_panel_db=None):
    previous_mode = None
    light_on = None
    next_toggle = 0
    while not stopped.is_set():
        mode = status_mode(unit, user, atm10_panel_db)
        interval = FLASH_INTERVALS.get(mode)
        now = time.monotonic()
        desired = mode == "solid"
        if interval is not None:
            desired = light_on
            if mode != previous_mode or now >= next_toggle:
                desired = mode != previous_mode or not light_on
                next_toggle = now + interval
        if desired != light_on:
            set_light(desired)
            light_on = desired
        previous_mode = mode
        stopped.wait(max(0, min(0.5, next_toggle - time.monotonic())) if interval else 0.5)
    if light_on:
        set_light(False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("unit", help="systemd service to monitor")
    parser.add_argument("--user", default=os.environ.get("UID_LIGHT_USER") or None,
                        help="account owning the service when it is a user unit")
    parser.add_argument("--atm10-panel-db", type=Path, default=os.environ.get("UID_LIGHT_ATM10_PANEL_DB"),
                        help="enable ATM10 readiness and restart checks using this panel database")
    parser.add_argument("--check", action="store_true", help="print the mode without touching IPMI")
    args = parser.parse_args()

    try:
        if args.check:
            print(status_mode(args.unit, args.user, args.atm10_panel_db))
        else:
            stopped = threading.Event()
            for sig in (signal.SIGTERM, signal.SIGINT):
                signal.signal(sig, lambda *_: stopped.set())
            watch(args.unit, args.user, stopped, args.atm10_panel_db)
    except subprocess.CalledProcessError as error:
        parser.exit(1, error.stderr.strip() + "\n" if error.stderr else f"{error}\n")
    except (OSError, subprocess.TimeoutExpired) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()

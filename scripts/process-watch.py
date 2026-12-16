#!/usr/bin/env python3
"""Watch selected Linux services and processes and publish state changes to ntfy."""

import argparse
import json
import os
import secrets
import subprocess
import sys
import time
from pathlib import Path
from urllib import error, request


CONFIG = Path.home() / ".config/obaffle-process-watch/config.json"
STATE = Path.home() / ".local/state/obaffle-process-watch/state.json"
INTERVAL = 15


def save_json(path, value):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", encoding="utf-8") as output:
        json.dump(value, output, indent=2)
        output.write("\n")
    os.chmod(temporary, 0o600)
    temporary.replace(path)


def load_json(path, default):
    try:
        with path.open(encoding="utf-8") as source:
            return json.load(source)
    except FileNotFoundError:
        return default


def config():
    return load_json(CONFIG, {"ntfy_url": "", "targets": []})


def target_id(target):
    return f"{target['kind']}:{target['scope']}:{target['value']}"


def process_alive(match):
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit() or int(entry.name) == os.getpid():
            continue
        try:
            if entry.stat().st_uid != os.getuid():
                continue
            command = (entry / "cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace")
            if match in command:
                return True
        except (OSError, ProcessLookupError):
            continue
    return False


def target_status(target):
    if target["kind"] == "process":
        return "up" if process_alive(target["value"]) else "down"
    command = ["systemctl"]
    if target["scope"] == "user":
        command.append("--user")
    command.extend(["is-active", target["value"]])
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=5, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"
    state = result.stdout.strip()
    if state == "active":
        return "up"
    if state in {"inactive", "failed", "activating", "deactivating"}:
        return "down"
    return "unknown"


def notify(url, target, status):
    name = target["name"]
    message = f"{name} is {'DOWN' if status == 'down' else 'back UP'} on {os.uname().nodename}"
    body = message.encode("utf-8")
    headers = {"Title": "Process alert", "Priority": "high" if status == "down" else "default"}
    req = request.Request(url, data=body, headers=headers, method="POST")
    with request.urlopen(req, timeout=10) as response:
        response.read()
    print(message, flush=True)


def test_notification(url):
    message = f"Process watcher test from {os.uname().nodename}"
    req = request.Request(url, data=message.encode("utf-8"), headers={"Title": "Process alert test"}, method="POST")
    with request.urlopen(req, timeout=10) as response:
        response.read()
    print(message)


def check_once(settings, state):
    changed = False
    for target in settings["targets"]:
        key = target_id(target)
        current = target_status(target)
        if current == "unknown":
            print(f"Could not check {target['name']}", file=sys.stderr, flush=True)
            continue
        previous = state.get(key, {"status": "up", "failures": 0})
        failures = previous.get("failures", 0) + 1 if current == "down" else 0
        confirmed = "down" if failures >= 2 else "up"
        old_status = previous.get("status", "up")
        if confirmed != old_status:
            if not settings.get("ntfy_url"):
                print("Set an ntfy URL with 'init' before monitoring", file=sys.stderr, flush=True)
                continue
            try:
                notify(settings["ntfy_url"], target, confirmed)
            except (OSError, error.URLError) as exc:
                print(f"Alert delivery failed for {target['name']}: {exc}", file=sys.stderr, flush=True)
                continue
        updated = {"status": confirmed, "failures": failures}
        if state.get(key) != updated:
            state[key] = updated
            changed = True
    if changed:
        save_json(STATE, state)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init", help="create a private ntfy topic and show the phone subscription URL")
    add_service = commands.add_parser("add-service", help="watch a systemd service")
    add_service.add_argument("name", help="unit name, for example radio.service")
    add_service.add_argument("--system", action="store_true", help="use the system manager instead of your user manager")
    add_process = commands.add_parser("add-process", help="watch a process by a unique command-line fragment")
    add_process.add_argument("match", help="substring of the process command line")
    add_process.add_argument("--name", help="label shown in alerts")
    remove = commands.add_parser("remove", help="remove a watched target by its list number")
    remove.add_argument("number", type=int)
    commands.add_parser("list", help="show watched targets and their current status")
    commands.add_parser("run", help="check continuously; intended for systemd")
    commands.add_parser("check", help="run one check")
    commands.add_parser("test", help="send a test phone notification")
    args = parser.parse_args()
    settings = config()

    if args.command == "init":
        if not settings.get("ntfy_url"):
            settings["ntfy_url"] = "https://ntfy.sh/obaffle-" + secrets.token_urlsafe(24)
            save_json(CONFIG, settings)
        print("Subscribe to this topic in the ntfy phone app:")
        print(settings["ntfy_url"])
        return
    if args.command in {"add-service", "add-process"}:
        if args.command == "add-service":
            name = args.name if args.name.endswith(".service") else args.name + ".service"
            target = {"kind": "service", "scope": "system" if args.system else "user", "value": name, "name": name}
        else:
            if not args.match.strip():
                parser.error("process match cannot be empty")
            target = {"kind": "process", "scope": "user", "value": args.match, "name": args.name or args.match}
        if target_id(target) in {target_id(item) for item in settings["targets"]}:
            parser.error("target is already watched")
        settings["targets"].append(target)
        save_json(CONFIG, settings)
        print(f"Watching {target['name']} ({target_status(target)})")
        return
    if args.command == "remove":
        if not 1 <= args.number <= len(settings["targets"]):
            parser.error("target number is not in the list")
        target = settings["targets"].pop(args.number - 1)
        save_json(CONFIG, settings)
        state = load_json(STATE, {})
        state.pop(target_id(target), None)
        save_json(STATE, state)
        print(f"Removed {target['name']}")
        return
    if args.command == "list":
        for number, target in enumerate(settings["targets"], 1):
            print(f"{number}. {target['name']}: {target_status(target)} ({target_id(target)})")
        if not settings["targets"]:
            print("No targets selected. Use add-service or add-process.")
        return
    if args.command == "test":
        if not settings.get("ntfy_url"):
            parser.error("run init first")
        test_notification(settings["ntfy_url"])
        return
    if args.command == "run":
        while True:
            check_once(config(), load_json(STATE, {}))
            time.sleep(INTERVAL)
    if args.command == "check":
        check_once(settings, load_json(STATE, {}))


if __name__ == "__main__":
    main()

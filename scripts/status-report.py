#!/usr/bin/env python3
"""Live, bounded status summary for an interactive Obaffle login."""

import getpass
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime
from pathlib import Path


def run(*args):
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=1.5).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def service(name, user=False):
    args = ["systemctl"] + (["--user"] if user else []) + ["is-active", name]
    return "up" if run(*args) == "active" else "down"


def fetch_json(port, path):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=1) as response:
            return json.load(response)
    except (OSError, ValueError):
        return None


def http_up(port):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=1):
            return True
    except urllib.error.HTTPError as error:
        return error.code < 500
    except OSError:
        return False


def duration(seconds):
    seconds = int(seconds)
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes = rem // 60
    return " ".join(f"{n}{unit}" for n, unit in ((days, "d"), (hours, "h"), (minutes, "m")) if n) or "<1m"


def track_time(seconds):
    minutes, seconds = divmod(max(0, int(seconds)), 60)
    return f"{minutes}:{seconds:02d}"


def radio_detail(state):
    current = state.get("now_playing")
    if not isinstance(current, str) or not current.startswith("music/"):
        return "No song playing"
    track_id = current.removeprefix("music/")
    label = state.get("labels", {}).get(track_id) or Path(track_id).stem.replace("_", " ")
    started = state.get("since")
    elapsed = track_time(time.time() - started) if isinstance(started, (int, float)) else "—"
    track = Path(__file__).resolve().parent.parent / "radio" / current
    total = run("ffprobe", "-v", "error", "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1", str(track)) if track.is_file() else ""
    try:
        length = f" / {track_time(float(total))}"
    except ValueError:
        length = ""
    timing = f"{elapsed}{length}"
    return f"{label[:max(1, 45 - len(timing))]} · {timing}"


def mib(value):
    return f"{value / 1048576:.1f} GiB"


COLOR = sys.stdout.isatty() and os.environ.get("TERM") not in (None, "", "dumb") and "NO_COLOR" not in os.environ
WIDTH = 78


def style(value, code):
    return f"\033[{code}m{value}\033[0m" if COLOR else value


def frame(value=""):
    visible = len(re.sub(r"\033\[[0-9;]*m", "", value))
    print(style("  │", "36") + " " + value + " " * max(0, WIDTH - visible - 1) + style("│", "36"))


def section(title):
    frame(style(f" {title.upper()} ", "1;36") + style("─" * (WIDTH - len(title) - 3), "36"))


def line(name, state, detail=""):
    badge = style("● UP  ", "1;32") if state == "up" else style("● DOWN", "1;31")
    frame(f"  {name:<18} {badge}  {style(detail, '2')}")


# Local listeners for this host's Obaffle user services.
LOGIN_SERVICES = (
    ("Bot control center", "obaffle-bots.service", 3001),
    ("Phone + tunnel", "phone-host.service", 3003),
    ("RadiObama", "radio.service", 3004),
    ("Drop Zone", "drop-zone.service", 3005),
    ("Trivia", "trivia.service", 3006),
    ("RSVP", "rsvp.service", 3007),
    ("Castle chess", "chess.service", 3008),
    ("Server panel", "server-panel.service", 3010),
    ("Shantry status", "shantry-status.service", 3011),
    ("Minecraft website", "shantry-minecraft-landing.service", 3012),
    ("you", "tubedrop.service", 8765),
)
LOGIN_NAME_WIDTH = 38
WIREGUARD_UNIT = "wg-quick@wg0.service"


def wireguard_up():
    return bool(run("ip", "-o", "link", "show", "dev", "wg0", "up", "type", "wireguard"))


def minecraft_servers():
    data = Path(os.environ.get("PANEL_DATA") or Path.home() / ".local/share/obaffle-panel")
    database = (data / "panel.sqlite3").resolve().as_uri()
    try:
        with closing(sqlite3.connect(database + "?mode=ro", uri=True, timeout=0.2)) as db:
            row = db.execute("SELECT value FROM settings WHERE key = 'servers'").fetchone()
            return json.loads(row[0]) if row else []
    except (sqlite3.Error, ValueError):
        return None


def unit_states(names, user=True):
    if not names:
        return {}
    args = ["systemctl", "--user"] if user else ["systemctl"]
    output = run(*args, "show", "--property=Id,ActiveState,ActiveEnterTimestampMonotonic",
                 "--", *sorted(set(names)))
    return {
        fields["Id"]: fields
        for block in output.split("\n\n")
        if "Id" in (fields := dict(row.split("=", 1) for row in block.splitlines() if "=" in row))
    }


def listening(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


def login_row(name, state, uptime="—"):
    color = {"Online": "32", "Running": "32", "Offline": "31",
             "Unreachable": "31", "Failed": "31"}.get(state, "33")
    name = "".join(char for char in name if char.isprintable())
    if len(name) > LOGIN_NAME_WIDTH:
        name = name[:LOGIN_NAME_WIDTH - 1] + "…"
    print(f"  {name:<{LOGIN_NAME_WIDTH}} {style(f'{state:<14}', color)} {uptime}")


def login_unit(name, unit, probe):
    state = unit.get("ActiveState", "unknown")
    started = int(unit.get("ActiveEnterTimestampMonotonic", "0"))
    uptime = "—"
    if state == "active":
        if started:
            uptime = duration(max(0, time.monotonic() - started / 1_000_000))
        state = "Online" if probe else "Unreachable"
    else:
        state = {"inactive": "Offline", "activating": "Starting",
                 "deactivating": "Stopping"}.get(state, state.capitalize())
    return name, state, uptime


def login_greeting(rows, inventory_available, animate):
    issues = [name for name, state, _ in rows if state not in {"Online", "Running", "Not installed"}]
    if not inventory_available:
        issues.append("Minecraft inventory unavailable")
    message = f"Welcome, {getpass.getuser()}. "
    if issues:
        message += "Issues detected: " + ", ".join(issues) + "."
    else:
        message += "All systems are operational."
    message = "".join(char for char in message if char.isprintable())
    if animate and sys.stdout.isatty() and os.environ.get("TERM") not in (None, "", "dumb"):
        print("  ", end="")
        delay = min(0.018, 0.9 / len(message))
        for char in message:
            print(char, end="", flush=True)
            time.sleep(delay)
        print()
    else:
        print(f"  {message}")


def login_report(animate=False):
    banner = (
        "   __               __   _____                   __    __  _  __",
        "  / /  ___  _______/ /  / ___/______  ___  ___  / /__ / / (_)/ /_ ___",
        " / /__/ _ \\/ __/ _  /  / (_ / __/ _ `/ _ \\/ _ `/ / -_) _ \\/ / __/(_-<",
        "/____/\\___/_/  \\_,_/   \\___/_/  \\_,_/_//_/\\_, /_/\\__/_.__/_/\\__//___/",
        "                                         /___/",
    )
    width = max(map(len, banner))
    tiles = "◆◇ " * ((width + 2) // 3)
    print("\n  " + style("╔═" + tiles[:width] + "═╗", "33"))
    for row in banner:
        print("  " + style("║ ", "33") + style(row.ljust(width), "1;33") + style(" ║", "33"))
    print("  " + style("╚═" + tiles[:width] + "═╝", "33"))
    host_uptime = Path("/proc/uptime").read_text().split()[0]
    print(f"  {socket.gethostname()}  ·  Host uptime {duration(float(host_uptime))}\n", flush=True)
    configured = minecraft_servers()
    servers = configured or []
    user_names = [name for _, name, _ in LOGIN_SERVICES]
    user_names.extend(s["unit"] for s in servers if s.get("unit") and s.get("scope") != "system")
    system_names = [s["unit"] for s in servers if s.get("unit") and s.get("scope") == "system"]
    system_names.append(WIREGUARD_UNIT)
    with ThreadPoolExecutor(max_workers=16) as pool:
        users = pool.submit(unit_states, user_names)
        systems = pool.submit(unit_states, system_names, False)
        bots = pool.submit(fetch_json, 3001, "/api/state")
        vpn = pool.submit(wireguard_up)
        web = [pool.submit(http_up, port) for _, _, port in LOGIN_SERVICES]
        games = [pool.submit(listening, s["port"]) if s.get("installed") and s.get("port")
                 else None for s in servers]

        user_units = users.result()
        system_units = systems.result()
        service_rows = [login_unit(label, user_units.get(name, {}), probe.result())
                        for (label, name, _), probe in zip(LOGIN_SERVICES, web)]
        service_rows.append(login_unit("WireGuard VPN", system_units.get(WIREGUARD_UNIT, {}), vpn.result()))

        by_id = {bot["id"]: bot for bot in (bots.result() or {}).get("bots", [])}
        for bot_id, label in (("obama", "Obama bot"), ("waffle", "Waffle bot")):
            bot = by_id.get(bot_id, {})
            state = bot.get("state", "unknown")
            started = bot.get("startedAt")
            uptime = duration(max(0, time.time() - datetime.fromisoformat(started).timestamp())) \
                if state == "running" and started else "—"
            state = {"running": "Running", "stopped": "Offline"}.get(state, state.capitalize())
            service_rows.append((label, state, uptime))

        game_rows = []
        for server, probe in zip(servers, games):
            label = server.get("name") or server["id"]
            if not server.get("installed"):
                game_rows.append((label, "Not installed", "—"))
                continue
            units = system_units if server.get("scope") == "system" else user_units
            game_rows.append(login_unit(label, units.get(server.get("unit"), {}),
                                        probe is not None and probe.result()))

    print(f"  {'SERVICE':<{LOGIN_NAME_WIDTH}} {'LOCAL STATUS':<14} UPTIME")
    for row in service_rows:
        login_row(*row)
    print(f"\n  {style('Minecraft', '1;36')}  ·  local game port")
    if configured is None:
        print("  Server inventory unavailable")
    elif not servers:
        print("  No servers configured")
    for row in game_rows:
        login_row(*row)
    print("\n  Run obaffle-status to refresh.\n")
    login_greeting(service_rows + game_rows, configured is not None, animate)
    print()


def bar(ratio, cells=13):
    filled = max(0, min(cells, round(ratio * cells)))
    color = "1;31" if ratio >= .9 else "1;33" if ratio >= .75 else "1;32"
    return style("█" * filled, color) + style("░" * (cells - filled), "2")


def main():
    print("\n" + style("  ╭" + "─" * WIDTH + "╮", "36"))
    frame(style("  ◈  O B A F F L E", "1;36") + "   /   SERVER STATUS")
    frame(f"  {socket.gethostname()}  •  {datetime.now().astimezone():%Y-%m-%d %H:%M %Z}")
    print(style("  ├" + "─" * WIDTH + "┤", "36"))
    try:
        host_uptime = duration(float(open("/proc/uptime", encoding="utf-8").read().split()[0]))
    except (OSError, ValueError):
        host_uptime = "unknown"
    load = os.getloadavg()
    mem = {}
    try:
        with open("/proc/meminfo", encoding="utf-8") as source:
            for row in source:
                key, _, value = row.partition(":")
                mem[key] = int(value.strip().split()[0])
    except (OSError, ValueError):
        pass
    disk = shutil.disk_usage("/")
    section("Host")
    frame(f"  Uptime  {style(host_uptime, '1')}     Load  {load[0]:.2f} / {load[1]:.2f} / {load[2]:.2f}  ({os.cpu_count()} cores)")
    if mem:
        used = mem["MemTotal"] - mem["MemAvailable"]
        frame(f"  RAM     {bar(used / mem['MemTotal'])}  {mib(used)} / {mib(mem['MemTotal'])}    Swap {mib(mem['SwapTotal'] - mem['SwapFree'])}")
    frame(f"  Disk /  {bar(disk.used / disk.total)}  {disk.used / 2**30:.1f} / {disk.total / 2**30:.1f} GiB  ({disk.used / disk.total:.0%})")
    frame()

    bots = fetch_json(3001, "/api/state") or {}
    bot_states = {bot.get("id"): bot.get("state") for bot in bots.get("bots", [])}
    discord = fetch_json(3000, "/api/stats") or {}
    section("Obaffle")
    line("Control center", "up" if bots.get("bots") else "down", "localhost:3001")
    line("Obama", "up" if bot_states.get("obama") == "running" else "down",
         f"Discord {'online' if discord.get('online') else 'unverified'} · "
         f"{discord.get('pingMs', '—')} ms  · "
         f"{''}Bot uptime {duration(discord['uptimeMs'] / 1000) if discord.get('uptimeMs') is not None else '—'}")
    line("Waffle", "up" if bot_states.get("waffle") == "running" else "down")
    frame()
    section("Other services")
    radio = fetch_json(3004, "/status")
    line("Radio", "up" if radio is not None else "down",
         radio_detail(radio) if radio is not None else "localhost:3004")
    line("Phone + tunnel", service("phone-host.service", user=True), "systemd service")
    line("Home Assistant", "up" if http_up(8123) else "down", "http://localhost:8123")
    line("WireGuard VPN", "up" if service(WIREGUARD_UNIT) == "up" and wireguard_up() else "down", "wg0")
    line("SSH", service("ssh.service"))
    line("Docker engine", service("docker.service"))
    print(style("  ├" + "─" * WIDTH + "┤", "36"))
    frame("  Run obaffle-status to refresh")
    print(style("  ╰" + "─" * WIDTH + "╯", "36") + "\n")


if __name__ == "__main__":
    if sys.argv[1:] in (["--login"], ["--login", "--animate"]):
        login_report(animate="--animate" in sys.argv)
    else:
        main()

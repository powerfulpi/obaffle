"""Bounded systemd queries and console access. No shell interpolation."""
import json
import os
import re
import socket
import subprocess
import time
from pathlib import Path


def run(args, timeout=15, check=True):
    result = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    if check and result.returncode:
        raise RuntimeError((result.stderr or result.stdout or 'Command failed').strip()[-1500:])
    return result.stdout.strip()


def unit_args(server):
    return ['systemctl'] + (['--user'] if server.get('scope', 'user') == 'user' else [])


def status(server):
    if not server.get('unit'):
        return 'not-installed'
    try:
        text = run(unit_args(server) + ['show', server['unit'], '--property=ActiveState', '--value'])
        return text or 'unknown'
    except (RuntimeError, OSError, subprocess.TimeoutExpired):
        return 'unknown'


def ready(server):
    """Minecraft readiness, rather than only the systemd wrapper being alive."""
    log = Path(server['directory']) / 'logs/latest.log'
    try:
        with log.open('rb') as f:
            f.seek(max(0, log.stat().st_size - 256_000))
            data = f.read().decode('utf-8', 'replace')
        return bool(re.search(r'Done \([^)]+\)!', data))
    except OSError:
        return False


def console(server, command):
    if not isinstance(command, str) or not command.strip() or len(command) > 2000 or any(ord(c) < 32 for c in command):
        raise ValueError('Enter one console command, up to 2000 characters.')
    if status(server) != 'active':
        raise ValueError('The server must be running to send a command.')
    if server.get('managed'):
        sock = socket.socket(socket.AF_UNIX)
        try:
            sock.settimeout(5)
            sock.connect(server['socket'])
            sock.sendall((command + '\n').encode())
            response = sock.recv(4096).decode()
            if not response.startswith('OK'):
                raise RuntimeError(response)
        finally:
            sock.close()
    elif server.get('tmux_socket') and server.get('tmux_target'):
        base = ['tmux', '-L', server['tmux_socket'], 'send-keys', '-t', server['tmux_target']]
        run(base + ['-l', '--', command])
        run(base + ['Enter'])
    else:
        raise ValueError('Configure a managed server or a tmux console before sending commands.')


def stop(server):
    current = status(server)
    if current in {'inactive', 'failed', 'not-installed'}:
        return
    if current == 'unknown':
        raise RuntimeError('Cannot confirm the server state; refusing to copy live world files.')
    # Managed units handle SIGTERM by sending "stop" and waiting. Imported units
    # must have a graceful ExecStop; validate this before using their stop action.
    if not server.get('managed'):
        hook = run(unit_args(server) + ['show', server['unit'], '--property=ExecStop', '--value'])
        if not hook:
            raise RuntimeError('This service needs a graceful ExecStop before it can be stopped or backed up.')
    run(unit_args(server) + ['stop', server['unit']], timeout=330)
    if status(server) not in {'inactive', 'failed'}:
        raise RuntimeError('Server did not stop; backup/update cancelled.')
    # A systemd timeout can kill Java. Do not call that a clean save.
    result = run(unit_args(server) + ['show', server['unit'], '--property=Result', '--value'])
    hook_result = run(unit_args(server) + ['show', server['unit'], '--property=ExecStop', '--value']) if not server.get('managed') else ''
    clean_hook = result == 'exit-code' and bool(re.search(r'code=exited\s*;\s*status=0(?:\s|\s*;)', hook_result))
    if result not in {'success', ''} and not clean_hook:
        raise RuntimeError('Server did not shut down cleanly (' + result + '); inspect its log before continuing.')
    if clean_hook:
        # Some tmux wrappers deliberately exit 1 whenever their session ends.
        # A successful graceful ExecStop distinguishes an intentional shutdown.
        run(unit_args(server) + ['reset-failed', server['unit']])


def start(server, wait=False):
    if status(server) == 'active' and ready(server):
        return
    run(unit_args(server) + ['start', server['unit']], timeout=30)
    if wait:
        started = time.time()
        while time.time() - started < server.get('startup_timeout', 900):
            if status(server) == 'failed':
                raise RuntimeError('Server startup failed. The previous installation and backup are available for rollback.')
            log = Path(server['directory']) / 'logs/latest.log'
            if log.exists() and log.stat().st_mtime >= started - 3 and ready(server):
                return
            time.sleep(3)
        raise RuntimeError('Startup was not confirmed before the timeout; inspect the console or restore the backup.')


def logs(server):
    if not server.get('unit'):
        return 'No server installed yet. Check Updates to prepare ATM10.'
    args = ['journalctl'] + (['--user'] if server.get('scope', 'user') == 'user' else [])
    journal = run(args + ['-u', server['unit'], '-n', '30', '--no-pager', '-o', 'cat'], timeout=8, check=False)[-8000:]
    path = Path(server['directory']) / 'logs/latest.log'
    if path.is_file():
        with path.open('rb') as source:
            source.seek(max(0, path.stat().st_size - 22000))
            output = source.read().decode(errors='replace')
        return journal + '\n\n--- Minecraft latest.log ---\n' + output
    return journal


def discover():
    result = []
    for scope in ['user', 'system']:
        base = ['systemctl'] + (['--user'] if scope == 'user' else [])
        try:
            units = json.loads(run(base + ['list-units', '--type=service', '--all', '--output=json']))
            result.extend({'name': u['unit'], 'scope': scope, 'status': u['active'], 'description': u.get('description', '')} for u in units)
        except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired):
            pass
    return result


def process_match(fragment):
    for item in Path('/proc').iterdir():
        if not item.name.isdigit() or int(item.name) == os.getpid():
            continue
        try:
            if item.stat().st_uid == os.getuid():
                cmd = (item / 'cmdline').read_bytes().replace(b'\0', b' ').decode(errors='replace')
                if fragment in cmd:
                    return True
        except OSError:
            pass
    return False


def watch_status(watch):
    if watch['kind'] == 'process':
        return 'up' if process_match(watch['value']) else 'down'
    state = status({'unit': watch['value'], 'scope': watch['scope']})
    return 'up' if state == 'active' else 'unknown' if state == 'unknown' else 'down'

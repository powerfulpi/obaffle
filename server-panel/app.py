"""Obaffle server panel: authenticated local controls and an installable web app."""
import argparse
import fcntl
import json
import os
import re
import secrets
import threading
import time
from functools import wraps
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlsplit

from flask import Flask, jsonify, redirect, request, session, send_from_directory
from werkzeug.exceptions import HTTPException
from werkzeug.security import check_password_hash, generate_password_hash

import appearance
import backups
import metrics
import notifications
import obama
import preload
import system
from manager import Manager
from storage import Store

PUBLIC_URL = os.environ.get('PANEL_PUBLIC_URL', 'http://localhost:3010').rstrip('/')
STATIC = Path(__file__).parent / 'static'


def bootstrap(store):
    if not store.get('secret'):
        store.put('secret', secrets.token_hex(32))
    if not store.get('password_hash'):
        password = secrets.token_urlsafe(18)
        store.put('password_hash', generate_password_hash(password))
        path = store.root / 'admin-password.txt'
        path.write_text(password + '\n')
        os.chmod(path, 0o600)
    notifications.public_key(store)
    if store.get('servers') is None:
        existing = Path('/home/aidensmith/Documents/Codex/2026-10-08/what-are-some-cool-things-to/outputs/minecraft-server')
        servers = []
        servers.append({'id': 'atm10', 'name': 'All the Mods 10', 'pack': 'atm10', 'version': 'Not installed',
                        'directory': str(store.root / 'servers/atm10/current'), 'unit': 'obaffle-mc-atm10.service',
                        'managed': True, 'installed': False, 'scope': 'user', 'port': 25566,
                        'socket': str(store.root / 'servers/atm10/console.sock'), 'start_script': 'startserver.sh',
                        'java_home': str(store.root / 'runtime/java21') if (store.root / 'runtime/java21/bin/java').exists() else
                                     str(existing / 'runtime') if (existing / 'runtime/bin/java').exists() else '',
                        'min_memory': 2, 'max_memory': 8, 'preserve': [], 'startup_timeout': 900})
        store.put('servers', servers)
    if store.get('watches') is None:
        previous = Path.home() / '.config/obaffle-process-watch/config.json'
        old = json.loads(previous.read_text()) if previous.exists() else {}
        store.put('watches', [dict(t, id=secrets.token_hex(6), muted_until=0) for t in old.get('targets', [])])
        store.put('ntfy_url', old.get('ntfy_url', ''))


def create_app(store=None):
    store = store or Store()
    bootstrap(store)
    manager = Manager(store)

    def low_tps(server, tps):
        notifications.enqueue(store, 'Low Minecraft TPS',
                              f"{server['name']} has been below {metrics.TPS_LIMIT} TPS for "
                              f"{metrics.TPS_DURATION // 60} minutes. Latest reading is {tps:.2f} TPS.", 'low-tps')

    observations = metrics.Metrics(on_low_tps=low_tps)
    atm10_preload = preload.Preload()
    app = Flask(__name__, static_folder=None)
    app.config.update(SECRET_KEY=store.get('secret'), MAX_CONTENT_LENGTH=64 * 1024,
                      SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Strict',
                      SESSION_COOKIE_SECURE=PUBLIC_URL.startswith('https:'),
                      PERMANENT_SESSION_LIFETIME=timedelta(days=7))
    app.extensions.update(store=store, manager=manager, atm10_preload=atm10_preload, observations=observations)
    attempts = []
    login_lock = threading.Lock()
    updates_lock = threading.Lock()

    def debug_mode():
        return bool(store.get('minecraft_debug_mode', False))

    def control_guard(handler):
        @wraps(handler)
        def wrapped(*args, **kwargs):
            with manager.control_lock:
                return handler(*args, **kwargs)
        return wrapped

    @app.before_request
    def auth():
        if request.method not in {'GET', 'HEAD', 'POST'}:
            return jsonify(error='Method not allowed'), 405
        if request.path == '/obama' or request.path.startswith('/obama/'):
            if not session.get('authenticated') or session.get('epoch', 0) != store.get('auth_epoch', 0):
                if request.method == 'GET' and request.path in {'/obama', '/obama/'}:
                    return redirect('/?open=obama')
                return jsonify(error='Sign in to continue'), 401
            if request.method == 'POST' and (
                request.headers.get('Origin') not in {PUBLIC_URL, 'http://localhost:3010', 'http://127.0.0.1:3010'}
                or not request.headers.get('X-Bot-Control')
            ):
                return jsonify(error='Session verification failed'), 403
            return
        if request.method == 'POST':
            origin = request.headers.get('Origin')
            local = {'http://localhost:3010', 'http://127.0.0.1:3010'}
            if origin and origin.rstrip('/') not in {PUBLIC_URL, *local}:
                return jsonify(error='Origin rejected'), 403
            if not request.is_json:
                return jsonify(error='JSON request required'), 415
        if request.path.startswith('/api/') and request.path not in {'/api/login', '/api/session'}:
            if not session.get('authenticated') or session.get('epoch', 0) != store.get('auth_epoch', 0):
                return jsonify(error='Sign in to continue'), 401
            if request.method == 'POST' and not secrets.compare_digest(request.headers.get('X-CSRF-Token', ''), session.get('csrf', 'invalid')):
                return jsonify(error='Session verification failed; reload the page'), 403

    @app.after_request
    def headers(response):
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Referrer-Policy'] = 'no-referrer'
        if request.path != '/obama/overview/' or response.status_code != 200:
            response.headers['X-Frame-Options'] = 'DENY'
        response.headers.setdefault('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; worker-src 'self'; manifest-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'")
        response.headers['Cache-Control'] = 'no-store'
        if PUBLIC_URL.startswith('https:'):
            response.headers['Strict-Transport-Security'] = 'max-age=31536000'
        return response

    @app.errorhandler(Exception)
    def error(exc):
        if isinstance(exc, HTTPException):
            return jsonify(error=exc.description), exc.code
        if isinstance(exc, (ValueError, KeyError, FileNotFoundError)):
            return jsonify(error=str(exc)), 400
        store.event('error', 'Request failed: ' + type(exc).__name__)
        return jsonify(error='The operation failed. Check the service log or operation history.'), 500

    @app.get('/')
    def index():
        return send_from_directory(STATIC, 'index.html')

    @app.get('/obama')
    def obama_redirect():
        return redirect('/obama/')

    @app.route('/obama/', defaults={'path': ''})
    @app.route('/obama/<path:path>', methods=['GET', 'POST'])
    def obama_control(path):
        return obama.proxy(path)

    @app.get('/<path:name>')
    def static(name):
        return send_from_directory(STATIC, name)

    @app.get('/api/session')
    def get_session():
        authenticated = bool(session.get('authenticated') and session.get('epoch', 0) == store.get('auth_epoch', 0))
        return jsonify(authenticated=authenticated, csrf=session.get('csrf') if authenticated else None, debug_mode=debug_mode() if authenticated else False)

    @app.post('/api/login')
    def login():
        now = time.time()
        with login_lock:
            attempts[:] = [t for t in attempts if t > now - 300]
            if len(attempts) >= 15:
                return jsonify(error='Too many attempts. Wait five minutes.'), 429
            attempts.append(now)
        password = request.json.get('password', '')
        if not isinstance(password, str) or not check_password_hash(store.get('password_hash'), password):
            return jsonify(error='Incorrect password'), 401
        with login_lock:
            attempts.clear()
        session.clear()
        session.update(authenticated=True, csrf=secrets.token_urlsafe(24), epoch=store.get('auth_epoch', 0))
        session.permanent = True
        store.event('login', 'Administrator signed in')
        return jsonify(csrf=session['csrf'], debug_mode=debug_mode())

    @app.post('/api/logout')
    def logout():
        session.clear()
        return jsonify(ok=True)

    @app.get('/api/state')
    def state():
        debugging = debug_mode()
        servers = []
        for original in store.get('servers', []):
            server = dict(original)
            server['has_icon'] = bool(server.pop('panel_icon', None)) or (
                Path(server['directory']) / 'server-icon.png').is_file()
            if manager.install_missing(server):
                server['status'] = 'install-missing'
            elif debugging:
                server['status'] = 'debug'
            else:
                server['status'] = system.status(server) if server.get('installed') else 'not-installed'
            server['backup_mod'] = backups.bundled(server)
            if not debugging and server['id'] == 'atm10' and server.get('installed') and server['status'] != 'install-missing':
                server['preload'] = atm10_preload.snapshot(server)
            servers.append(server)
        watches = [dict(w, status=system.watch_status(w)) for w in store.get('watches', [])]
        release = store.get('release')
        if release:
            release = {k: v for k, v in release.items() if k != 'download'}
        with store.connect() as db:
            pending = db.execute('SELECT COUNT(*) FROM deliveries').fetchone()[0]
        return jsonify(servers=servers, watches=watches, jobs=store.jobs(), events=store.events(), debug_mode=debugging,
                       backups=backups.listing(manager.backup_root, servers), release=release,
                       release_check=store.get('release_check', {}), notifications={
                           'public_key': notifications.public_key(store), 'subscribers': len(store.get('subscriptions', [])),
                           'ntfy_url': store.get('ntfy_url', ''), 'ntfy_delivery': store.get('ntfy_delivery', {}), 'pending': pending},
                       settings={'curseforge_key_set': bool(store.get('curseforge_key')), 'public_url': PUBLIC_URL})

    @app.get('/api/discover')
    def discover():
        return jsonify(services=system.discover())

    @app.get('/api/servers/<server_id>/logs')
    def logs(server_id):
        server = manager.server(server_id)
        if debug_mode():
            return jsonify(output='')
        output = system.logs(server)
        installer = Path(server['directory']).parent / 'installer.log'
        if server.get('managed') and installer.exists():
            with installer.open('rb') as f:
                f.seek(max(0, installer.stat().st_size - 10000))
                output = '--- Latest installer output ---\n' + f.read().decode(errors='replace') + '\n\n--- Live server output ---\n' + output
        return jsonify(output=output)

    @app.post('/api/servers/<server_id>/metrics')
    @control_guard
    def server_metrics(server_id):
        server = manager.server(server_id)
        if debug_mode() or not server.get('installed') or manager.install_missing(server):
            return jsonify({})
        return jsonify(observations.snapshot(server, allow_commands=not manager.active_job()))

    @app.post('/api/servers/<server_id>/action')
    def action(server_id):
        manager.server(server_id)
        if debug_mode():
            return jsonify(error='Server controls are disabled during debug mode. Contact Aiden.'), 403
        data = request.json
        action = data.get('action')
        if action in {'install', 'update', 'restore', 'stop', 'restart', 'backup'} and data.get('confirm') is not True:
            raise ValueError('Confirm this operation before continuing.')
        if action == 'restore':
            backups.read_backup(manager.backup_root, server_id, data.get('backup_id', ''))
        return jsonify(job=manager.submit(server_id, action, data)), 202

    @app.post('/api/servers/<server_id>/command')
    @control_guard
    def command(server_id):
        if debug_mode():
            return jsonify(error='Server controls are disabled during debug mode. Contact Aiden.'), 403
        if manager.active_job():
            raise ValueError('Wait for the current operation to finish before sending a command.')
        command = request.json.get('command', '')
        if command.strip().lstrip('/').split(' ', 1)[0].lower() == 'stop':
            raise ValueError('Use the Stop button so the dashboard can track the shutdown.')
        system.console(manager.server(server_id), command)
        store.event('command', f'Console command sent to {server_id}: {command.split()[0]}')
        return jsonify(message='Command sent. Its response appears in the console output.')

    @app.post('/api/servers/atm10/preload')
    @control_guard
    def start_preload():
        if debug_mode():
            return jsonify(error='Server controls are disabled during debug mode. Contact Aiden.'), 403
        if manager.active_job():
            raise ValueError('Wait for the current server operation to finish.')
        server = manager.server('atm10')
        if not server.get('installed') or manager.install_missing(server):
            raise ValueError('Install ATM10 before preloading chunks.')
        atm10_preload.start(server, request.json.get('radius'))
        store.event('preload', 'Requested an ATM10 Overworld preload.')
        return jsonify(message='Preload requested. Progress will appear when NeoForge starts.'), 202

    @app.post('/api/servers/atm10/preload/pause')
    @control_guard
    def pause_preload():
        if debug_mode():
            return jsonify(error='Server controls are disabled during debug mode. Contact Aiden.'), 403
        if manager.active_job():
            raise ValueError('Wait for the current server operation to finish.')
        atm10_preload.pause(manager.server('atm10'))
        store.event('preload', 'Requested a pause of the ATM10 Overworld preload.')
        return jsonify(message='Pause requested. Wait for the preload to show Stopped before joining.'), 202

    @app.post('/api/servers/<server_id>/reset-install')
    def reset_install(server_id):
        if debug_mode():
            return jsonify(error='Server controls are disabled during debug mode. Contact Aiden.'), 403
        if request.json.get('confirm') is not True:
            raise ValueError('Confirm the setup reset before continuing.')
        manager.reset_install(server_id)
        return jsonify(ok=True)

    @app.post('/api/servers/<server_id>/settings')
    @control_guard
    def server_settings(server_id):
        if manager.active_job():
            raise ValueError('Wait for the current operation to finish before changing settings.')
        server = manager.server(server_id)
        data = request.json
        if 'name' in data:
            name = data['name']
            if not isinstance(name, str) or not name.strip() or not name.isprintable():
                raise ValueError('Enter a server name on one line.')
            server['name'] = name.strip()[:100]
            server['panel_motd'] = True
        if 'icon' in data:
            server['panel_icon'] = appearance.validate_icon(data['icon'])
        if 'preserve' in data:
            extra = data['preserve']
            if not isinstance(extra, list) or len(extra) > 30 or any(not isinstance(p, str) for p in extra):
                raise ValueError('Preserve paths must be a list of up to 30 relative paths.')
            # Pack directories must be replaced; users may preserve selected custom files.
            for path in extra:
                p = Path(path)
                if p.is_absolute() or '..' in p.parts or path in {'', '.', 'mods', 'libraries', 'config', 'kubejs', 'defaultconfigs'}:
                    raise ValueError('Choose individual custom files or subdirectories; do not preserve entire pack-owned directories.')
            server['preserve'] = extra
        if server.get('managed'):
            if 'java_home' in data:
                server['java_home'] = str(data['java_home'])
                if not Path(server['java_home']).is_absolute():
                    raise ValueError('Java home must be an absolute directory.')
            for key in ['min_memory', 'max_memory']:
                if key in data:
                    server[key] = int(data[key])
            if not 1 <= server['min_memory'] <= server['max_memory'] <= 256:
                raise ValueError('Memory must be between 1 and 256 GiB, with minimum no greater than maximum.')
            # Memory settings are for the first install. Preserve custom JVM args on updates.
        root = Path(server['directory'])
        if root.is_dir() and (root / 'server.properties').is_file():
            appearance.apply(server, root)
        manager.save_server(server)
        if server.get('managed') and server.get('installed'):
            manager.write_unit(server)
        store.event('settings', 'Updated settings for ' + server_id)
        return jsonify(ok=True)

    @app.post('/api/servers/register')
    @control_guard
    def register():
        if manager.active_job():
            raise ValueError('Wait for the current operation to finish.')
        data = request.json
        unit = str(data.get('unit', ''))
        if not re.fullmatch(r'[a-zA-Z0-9@_.:-]+\.service', unit):
            raise ValueError('Enter a systemd service name ending in .service.')
        scope = data.get('scope', 'user')
        if scope not in {'user', 'system'}:
            raise ValueError('Invalid service scope.')
        root = Path(str(data.get('directory', ''))).expanduser()
        if not root.is_absolute() or not (root / 'server.properties').is_file() or root.is_symlink():
            raise ValueError('Choose an existing Minecraft directory containing server.properties.')
        root = root.resolve()
        if root == Path.home() or root == Path('/') or store.root.is_relative_to(root) or root.is_relative_to(store.root):
            raise ValueError('Choose a separate server directory.')
        servers = store.get('servers', [])
        if any(s['unit'] == unit or Path(s['directory']).resolve() == root for s in servers):
            raise ValueError('This server is already registered.')
        server = {'id': secrets.token_hex(6), 'name': str(data.get('name', unit))[:100], 'unit': unit,
                  'scope': scope, 'directory': str(root), 'managed': False, 'installed': True,
                  'pack': 'custom', 'version': str(data.get('version', 'Custom'))[:60], 'preserve': [],
                  'tmux_socket': str(data.get('tmux_socket', ''))[:80], 'tmux_target': str(data.get('tmux_target', ''))[:80]}
        store.mutate('servers', [], lambda items: items + [server])
        store.event('settings', 'Registered server ' + server['name'])
        return jsonify(server=server)

    @app.post('/api/watches')
    def watches():
        data = request.json
        operation = data.get('operation', 'add')
        if operation in {'add', 'note'}:
            note = data.get('note', '')
            if not isinstance(note, str) or len(note) > 1000:
                raise ValueError('Enter a note of up to 1,000 characters.')
            note = note.strip()
        if operation == 'add':
            kind, scope, value = data.get('kind'), data.get('scope', 'user'), str(data.get('value', '')).strip()
            if kind not in {'service', 'process'} or scope not in {'user', 'system'} or not value or len(value) > 500:
                raise ValueError('Choose a service or a distinctive process command fragment.')
            if kind == 'service' and not re.fullmatch(r'[a-zA-Z0-9@_.:-]+\.service', value):
                raise ValueError('Enter a service name ending in .service.')
            watch = {'id': secrets.token_hex(6), 'kind': kind, 'scope': scope, 'value': value,
                     'name': str(data.get('name') or value)[:120], 'muted_until': 0, 'note': note}
            def add(items):
                if any((w['kind'], w['scope'], w['value']) == (kind, scope, value) for w in items):
                    raise ValueError('This target is already being watched.')
                return items + [watch]
            store.mutate('watches', [], add)
        elif operation in {'remove', 'mute', 'unmute', 'note'}:
            def change(items):
                for item in items:
                    if item['id'] == data.get('id'):
                        if operation == 'remove':
                            return [w for w in items if w['id'] != item['id']]
                        if operation == 'note':
                            item['note'] = note
                        else:
                            item['muted_until'] = time.time() + 3600 if operation == 'mute' else 0
                        return items
                raise ValueError('Unknown watch.')
            store.mutate('watches', [], change)
        else:
            raise ValueError('Unknown watch operation.')
        store.event('watch', 'Process watch ' + operation)
        return jsonify(ok=True)

    @app.post('/api/updates/check')
    def check_updates():
        if not updates_lock.acquire(blocking=False):
            return jsonify(message='An update check is already running.'), 202
        def check():
            try:
                manager.check_updates()
            except Exception:
                pass
            finally:
                updates_lock.release()
        threading.Thread(target=check, daemon=True).start()
        return jsonify(message='Checking CurseForge for a stable server release.'), 202

    @app.post('/api/push/subscribe')
    def subscribe():
        subscription = request.json
        notifications.validate_subscription(subscription)
        store.mutate('subscriptions', [], lambda subs: [s for s in subs if s['endpoint'] != subscription['endpoint']] + [subscription])
        return jsonify(ok=True)

    @app.post('/api/push/unsubscribe')
    def unsubscribe():
        endpoint = request.json.get('endpoint')
        store.mutate('subscriptions', [], lambda subs: [s for s in subs if s['endpoint'] != endpoint])
        return jsonify(ok=True)

    @app.post('/api/notifications/test')
    def test_notification():
        channel = request.json.get('channel')
        if channel not in (None, 'ntfy'):
            raise ValueError('Unknown notification channel.')
        if channel == 'ntfy' and not store.get('ntfy_url'):
            raise ValueError('Save an ntfy topic URL first.')
        notifications.enqueue(store, 'Obaffle is connected', 'Phone notifications are ready. Your servers are one tap away.', 'test', channel=channel)
        return jsonify(message='Test queued for your enabled notification channels.')

    @app.post('/api/settings')
    def settings():
        data = request.json
        if 'ntfy_url' in data:
            url = str(data['ntfy_url']).strip()
            parsed = urlsplit(url)
            if url and (parsed.scheme != 'https' or parsed.netloc != 'ntfy.sh' or not re.fullmatch(r'/[A-Za-z0-9_-]+', parsed.path)):
                raise ValueError('Use an https://ntfy.sh/topic URL, or leave it empty to disable ntfy.')
            store.put('ntfy_url', url)
        if 'curseforge_key' in data:
            store.put('curseforge_key', str(data['curseforge_key']).strip())
        if data.get('new_password'):
            if not check_password_hash(store.get('password_hash'), str(data.get('current_password', ''))):
                raise ValueError('Current password is incorrect.')
            if len(data['new_password']) < 12:
                raise ValueError('Use a password with at least 12 characters.')
            store.put('password_hash', generate_password_hash(data['new_password']))
            store.put('auth_epoch', store.get('auth_epoch', 0) + 1)
            (store.root / 'admin-password.txt').unlink(missing_ok=True)
            session.clear()
        store.event('settings', 'Updated panel settings')
        return jsonify(ok=True)

    return app


def monitor_once(store, manager):
    states = store.get('watch_states', {})
    active = manager.active_job()
    maintenance_unit = manager.server(active['server']).get('unit') if active else None
    for watch in store.get('watches', []):
        if watch.get('muted_until', 0) > time.time() or (maintenance_unit and watch['value'] == maintenance_unit):
            continue
        current = system.watch_status(watch)
        old = states.get(watch['id'], {'status': 'up', 'failures': 0})
        if current == 'unknown':
            continue
        failures = min(2, old['failures'] + 1) if current == 'down' else 0
        confirmed = 'down' if failures >= 2 else 'up'
        if old['status'] != confirmed:
            notifications.enqueue(store, 'Process ' + ('down' if confirmed == 'down' else 'recovered'),
                                  watch['name'] + (' is down.' if confirmed == 'down' else ' is back up.'), 'process')
        states[watch['id']] = {'status': confirmed, 'failures': failures}
    keep = {w['id'] for w in store.get('watches', [])}
    store.put('watch_states', {k: v for k, v in states.items() if k in keep})


def monitor_tps(app):
    store, manager = app.extensions['store'], app.extensions['manager']
    observations = app.extensions['observations']
    with manager.control_lock:
        if store.get('minecraft_debug_mode', False) or manager.active_job():
            observations.samples.clear()
            return
        for server in store.get('servers', []):
            if not server.get('installed') or manager.install_missing(server):
                observations.samples.pop(server['id'], None)
                continue
            observations.snapshot(server, allow_commands=True, background=True)


def background(app):
    store, manager = app.extensions['store'], app.extensions['manager']
    # Old jobs are explicitly marked interrupted, never replayed across restarts.
    with store.connect() as db:
        db.execute("UPDATE jobs SET status='failed',stage='Interrupted by panel restart',detail=detail || ' Inspect server state and available backups before retrying.' WHERE status='running'")
    # Reconcile an atomic release activation if a panel restart happened between
    # switching the directory and committing its version to SQLite.
    for server in store.get('servers', []):
        metadata = Path(server['directory']) / '.obaffle-release.json'
        if server.get('managed') and metadata.is_file():
            record = json.loads(metadata.read_text())
            server.update(version=record['version'], file_id=record['file_id'], installed=True)
            manager.save_server(server)
            manager.write_unit(server)

    def loop(task, interval):
        while True:
            try:
                task()
            except Exception as exc:
                print('Background task failed:', type(exc).__name__, flush=True)
            time.sleep(interval)

    def pause_preload_for_players():
        if store.get('minecraft_debug_mode', False):
            return
        server = manager.server('atm10')
        if server.get('installed') and Path(server['socket']).is_socket():
            app.extensions['atm10_preload'].pause_for_players(server)

    threading.Thread(target=loop, args=(pause_preload_for_players, .25), daemon=True).start()
    threading.Thread(target=loop, args=(lambda: monitor_once(store, manager), 15), daemon=True).start()
    threading.Thread(target=loop, args=(lambda: monitor_tps(app), metrics.QUERY_INTERVAL), daemon=True).start()
    threading.Thread(target=loop, args=(lambda: notifications.deliver(store, PUBLIC_URL), 5), daemon=True).start()
    threading.Thread(target=loop, args=(manager.check_updates, 6 * 3600), daemon=True).start()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--init', action='store_true')
    parser.add_argument('--reset-password', action='store_true')
    args = parser.parse_args()
    store = Store()
    if args.reset_password:
        password = secrets.token_urlsafe(18)
        store.put('password_hash', generate_password_hash(password))
        store.put('auth_epoch', store.get('auth_epoch', 0) + 1)
        (store.root / 'admin-password.txt').write_text(password + '\n')
        os.chmod(store.root / 'admin-password.txt', 0o600)
    app = create_app(store)
    if args.init or args.reset_password:
        print('Panel initialized. Password file:', store.root / 'admin-password.txt')
    else:
        lock = (store.root / 'panel.lock').open('w')
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        background(app)
        from waitress import serve
        serve(app, host='127.0.0.1', port=int(os.environ.get('PANEL_PORT', '3010')), threads=8)

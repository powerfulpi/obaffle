"""Serialized administrative jobs with separate release, backup and live paths."""
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

import appearance
import backups
import notifications
import releases
import system


class Manager:
    def __init__(self, store):
        self.store = store
        self.control_lock = threading.RLock()
        self.backup_root = store.root / 'backups'
        self.backup_root.mkdir(exist_ok=True)

    def server(self, server_id):
        for server in self.store.get('servers', []):
            if server['id'] == server_id:
                return server
        raise ValueError('Unknown server.')

    def save_server(self, server):
        self.store.mutate('servers', [], lambda servers: [server if s['id'] == server['id'] else s for s in servers])

    def install_missing(self, server):
        return (server.get('managed') and server.get('pack') == 'atm10'
                and server.get('installed') and not Path(server['directory']).exists())

    def reset_install(self, server_id):
        with self.control_lock:
            if self.active_job():
                raise ValueError('Wait for the current operation to finish before resetting setup.')
            server = self.server(server_id)
            if not self.install_missing(server):
                raise ValueError('Setup can only be reset for a managed ATM10 installation with missing files.')
            if system.status(server) not in {'inactive', 'failed'}:
                raise ValueError('Make sure the Minecraft service is stopped before resetting setup.')
            server.update(installed=False, version='Not installed')
            server.pop('file_id', None)
            self.save_server(server)
            self.store.event('settings', 'Reset missing installation for ' + server_id)

    def active_job(self):
        with self.store.connect() as db:
            row = db.execute("SELECT * FROM jobs WHERE status='running' LIMIT 1").fetchone()
            return dict(row) if row else None

    def submit(self, server_id, action, options=None):
        self.server(server_id)
        if action not in {'start', 'stop', 'restart', 'backup', 'restore', 'install', 'update', 'mod-backup'}:
            raise ValueError('Unknown server action.')
        job = uuid.uuid4().hex
        with self.control_lock:
            with self.store.connect() as db:
                db.execute('BEGIN IMMEDIATE')
                if db.execute("SELECT id FROM jobs WHERE status='running'").fetchone():
                    raise ValueError('Another operation is in progress. Wait for it to finish.')
                db.execute('INSERT INTO jobs VALUES (?,?,?,?,?,?,?,?)',
                           (job, server_id, action, 'running', 'Queued', '', time.time(), time.time()))
        self.store.event('action', f'{action} requested for {server_id}')
        threading.Thread(target=self.execute, args=(job, server_id, action, options or {}), daemon=True).start()
        return job

    def execute(self, job, server_id, action, options):
        server = self.server(server_id)
        try:
            if action in {'start', 'stop', 'restart'}:
                self.store.job_update(job, stage=action.capitalize() + ' in progress')
                if action in {'stop', 'restart'}:
                    system.stop(server)
                if action in {'start', 'restart'}:
                    system.start(server, wait=True)
            elif action == 'backup':
                self.manual_backup(server, job)
            elif action == 'restore':
                self.restore(server, options['backup_id'], job)
            elif action in {'update', 'install'}:
                self.install(server, options, job)
            elif action == 'mod-backup':
                if not backups.bundled(server)['simplebackups']:
                    raise ValueError('SimpleBackups is not installed on this server.')
                system.console(server, 'simplebackups backup start')
                self.store.job_update(job, stage='Backup requested; check console for mod completion')
            if action == 'mod-backup':
                self.store.job_update(job, status='complete', stage='Request sent; check console for completion')
                notifications.enqueue(self.store, 'Backup request sent', f"{server['name']}: SimpleBackups was asked to save. Check the console to confirm completion.", 'job')
            else:
                self.store.job_update(job, status='complete', stage='Complete')
                notifications.enqueue(self.store, 'Server operation complete', f"{server['name']}: {action} completed.", 'job')
        except Exception as exc:
            self.store.job_update(job, status='failed', stage='Needs attention', detail=str(exc)[-2500:])
            notifications.enqueue(self.store, 'Server operation needs attention', f"{server['name']}: {action} failed. Open the dashboard for details.", 'job-error')

    def manual_backup(self, server, job):
        was_running = system.status(server) == 'active'
        self.store.job_update(job, stage='Saving and stopping the server')
        system.stop(server)
        try:
            self.store.job_update(job, stage='Copying and verifying a complete snapshot')
            result = backups.snapshot(server, self.backup_root, 'manual')
            self.store.job_update(job, detail='Backup: ' + result['id'])
        finally:
            if was_running:
                self.store.job_update(job, stage='Starting the server again')
                system.start(server, wait=True)

    def switch(self, server, directory):
        current = Path(server['directory'])
        temporary = current.with_name('current-next-' + uuid.uuid4().hex[:8])
        temporary.symlink_to(directory, target_is_directory=True)
        temporary.replace(current)

    def restore(self, server, backup_id, job):
        self.store.job_update(job, stage='Checking backup integrity')
        record, source = backups.read_backup(self.backup_root, server['id'], backup_id, verify=True)
        needed = backups.size(source)
        if Path(server['directory']).exists():
            needed += backups.size(Path(server['directory']).resolve())
        backups.check_space(self.store.root, needed * 2)
        was_running = system.status(server) == 'active'
        self.store.job_update(job, stage='Saving and stopping the server')
        system.stop(server)
        try:
            if Path(server['directory']).exists():
                safety = backups.snapshot(server, self.backup_root, 'before-restore')
                self.store.job_update(job, detail='Safety backup: ' + safety['id'])
            root = Path(server['directory'])
            parent = root.parent / 'releases' if server.get('managed') else root.parent
            parent.mkdir(exist_ok=True)
            stage = parent / ('restored-' + uuid.uuid4().hex)
            self.store.job_update(job, stage='Copying the selected snapshot')
            shutil.copytree(source, stage)
            if backups.manifest(stage) != record['files']:
                raise ValueError('Restored copy did not pass verification.')
            appearance.apply(server, stage)
            if server.get('managed'):
                self.switch(server, stage)
            else:
                previous = root.with_name(root.name + '.before-restore-' + uuid.uuid4().hex[:8])
                root.rename(previous)
                try:
                    stage.rename(root)
                except BaseException:
                    previous.rename(root)
                    raise
            server['version'], server['file_id'] = record['version'], record.get('file_id')
            self.save_server(server)
        except Exception:
            # An untouched old installation can still be brought back online.
            if was_running:
                system.start(server)
            raise
        if was_running:
            self.store.job_update(job, stage='Checking restored server startup')
            system.start(server, wait=True)

    def install(self, server, options, job):
        if server.get('pack') != 'atm10' or not server.get('managed'):
            raise ValueError('Automated pack updates are available for managed ATM10 servers.')
        release = self.store.get('release', {})
        if not release or release.get('file_id') != options.get('file_id'):
            raise ValueError('The selected release changed. Review the update again.')
        current = Path(server['directory'])
        fresh = not current.exists()
        if fresh and options.get('accept_eula') is not True:
            raise ValueError('Read and accept the Minecraft EULA before installing a server.')
        if not fresh and release['file_id'] == server.get('file_id'):
            raise ValueError('This release is already installed.')
        java = Path(server.get('java_home', '')) / 'bin/java'
        if not java.is_file():
            raise ValueError('Set a Java 21 home directory in the server settings before installing ATM10.')
        result = subprocess.run([str(java), '-version'], capture_output=True, text=True, timeout=10)
        match = re.search(r'version "(\d+)', result.stderr + result.stdout)
        if not match or int(match[1]) < 21:
            raise ValueError('ATM10 requires Java 21 or newer.')
        parent = current.parent
        versions = parent / 'releases'
        versions.mkdir(parents=True, exist_ok=True)
        old_size = backups.size(current.resolve()) if not fresh else 0
        backups.check_space(parent, release['size'] * 4 + old_size * 3)
        target = versions / f"{backups.safe_name(release['version'])}-{uuid.uuid4().hex[:8]}"
        archive = parent / ('download-' + uuid.uuid4().hex + '.zip')
        was_running = system.status(server) == 'active'
        stopped, switched = False, False
        try:
            releases.download(release, archive, lambda text: self.store.job_update(job, stage=text))
            self.store.job_update(job, stage='Validating and extracting server pack')
            releases.extract(archive, target)
            self.store.job_update(job, stage='Installing the server loader in the new directory')
            env = dict(os.environ, ATM10_JAVA=str(java), ATM10_RESTART='false', ATM10_INSTALL_ONLY='true',
                       JAVA_HOME=str(java.parent.parent), PATH=str(java.parent) + os.pathsep + os.environ.get('PATH', ''))
            with (parent / 'installer.log').open('w') as output:
                process = subprocess.Popen(['/bin/bash', 'startserver.sh'], cwd=target, env=env,
                                           stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
                                           start_new_session=True)
                try:
                    code = process.wait(timeout=1200)
                except subprocess.TimeoutExpired:
                    import signal
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
                    raise RuntimeError('Loader setup timed out. See the installer log.')
            if code:
                raise RuntimeError('Loader setup failed. See the installer log in the console.')
            if not fresh:
                self.store.job_update(job, stage='Saving and stopping the current server')
                system.stop(server)
                stopped = True
                self.store.job_update(job, stage='Creating a complete backup of the previous version')
                backup = backups.snapshot(server, self.backup_root, 'before-update')
                self.store.job_update(job, detail='Previous version backup: ' + backup['id'])
                self.store.job_update(job, stage='Copying world and selected customizations to the new release')
                # Copy from the verified snapshot, never move files out of it.
                _, source = backups.read_backup(self.backup_root, server['id'], backup['id'])
                backups.carry(source, target, server.get('preserve', []))
            else:
                (target / 'eula.txt').write_text('eula=true\n')
                props = target / 'server.properties'
                content = props.read_text() if props.exists() else ''
                content = re.sub(r'(?m)^server-port=.*\n?', '', content)
                props.write_text(content + f"\nserver-port={server.get('port', 25566)}\n")
                (target / 'user_jvm_args.txt').write_text(f"-Xms{server.get('min_memory', 2)}G\n-Xmx{server.get('max_memory', 8)}G\n")
            self.store.job_update(job, stage='Activating the prepared release')
            appearance.apply(server, target, set_motd=fresh)
            (target / '.obaffle-release.json').write_text(json.dumps({'version': release['version'], 'file_id': release['file_id']}))
            self.switch(server, target)
            switched = True
            server['version'], server['file_id'] = release['version'], release['file_id']
            server['installed'] = True
            if fresh:
                server['panel_motd'] = True
            self.save_server(server)
            self.write_unit(server)
            self.store.job_update(job, stage='Starting Minecraft and checking readiness')
            system.start(server, wait=True)
        except Exception:
            if stopped and not switched and was_running:
                system.start(server)
            raise
        finally:
            archive.unlink(missing_ok=True)

    def write_unit(self, server):
        directory = Path(server['directory']).parent
        directory.mkdir(parents=True, exist_ok=True)
        definition = directory / 'runner.json'
        definition.write_text(json.dumps(server))
        os.chmod(definition, 0o600)
        unit = Path.home() / '.config/systemd/user' / server['unit']
        # Unit paths are generated from the private data directory, not request text.
        runner = Path(__file__).with_name('runner.py')
        unit.write_text(f'''[Unit]
Description=Obaffle Minecraft {server['id']}
After=network-online.target

[Service]
Type=simple
ExecStart="{sys.executable}" "{runner}" "{definition}"
KillMode=mixed
TimeoutStopSec=300
Restart=no
NoNewPrivileges=true

[Install]
WantedBy=default.target
''')
        system.run(['systemctl', '--user', 'daemon-reload'])

    def check_updates(self):
        try:
            value = releases.latest(self.store.get('curseforge_key', ''))
            self.store.put('release', value)
            self.store.put('release_check', {'at': time.time(), 'error': ''})
            if value['file_id'] != self.store.get('release_notified'):
                servers = self.store.get('servers', [])
                if any(s.get('pack') == 'atm10' and s.get('file_id') != value['file_id'] for s in servers):
                    notifications.enqueue(self.store, 'ATM10 update available', f"ATM10 {value['version']} is available. Review its release notes in the dashboard.", 'update')
                self.store.put('release_notified', value['file_id'])
            return value
        except Exception as exc:
            self.store.put('release_check', {'at': time.time(), 'error': f'Could not check CurseForge: {type(exc).__name__}. Try again or configure an API key.'})
            raise

import io
import json
import os
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import app
import backups
import notifications
import releases
import system
from manager import Manager
from storage import Store


class PanelTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.store = Store(self.root / 'panel')

    def tearDown(self):
        self.temp.cleanup()

    def test_atm10_preload_reuses_saved_coverage_and_tracks_live_run(self):
        application = app.create_app(self.store)
        server = application.extensions['manager'].server('atm10')
        directory = Path(server['directory'])
        log = directory / 'logs/latest.log'
        log.parent.mkdir(parents=True)
        region = directory / 'world/region'
        region.mkdir(parents=True)
        (region / 'r.0.0.mca').write_bytes(b'\x00\x00\x02\x01' + bytes(4092))
        (region / 'r.16.0.mca').write_bytes(b'\x00\x00\x02\x01' + bytes(4092))
        server['installed'] = True
        application.extensions['manager'].save_server(server)
        client = application.test_client()
        with client.session_transaction() as session:
            session.update(authenticated=True, csrf='test')
        headers = {'X-CSRF-Token': 'test'}

        def report(message):
            with log.open('a') as output:
                output.write(f'[09Dec2026 12:00:00.000] [Server thread/INFO] '
                             f'[net.minecraft.server.MinecraftServer/]: {message}\n')

        confirm_stop = True

        def console(_server, command):
            if command == 'list':
                report('There are 0 of a max of 20 players online: ')
            elif 'generate start' in command:
                report('Generating 4225 chunks, in an area of 65x65 chunks (1040x1040 blocks).')
            elif command == 'neoforge generate stop':
                if confirm_stop:
                    report('Generation stopped! 1200 out of 4225 chunks generated. (28.4%)')
            else:
                report('Generation status! 1200 out of 4225 chunks generated. (28.4%)')

        with patch.object(system, 'console', side_effect=console) as send, patch.object(system, 'status', return_value='active'):
            endpoint = '/api/servers/atm10/preload'
            self.assertEqual(client.post(endpoint, json={'radius': 32}).status_code, 403)
            self.assertEqual(client.post(endpoint, json={'radius': 32.5}, headers=headers).status_code, 400)
            self.assertEqual(client.post(endpoint, json={'radius': 32}, headers=headers).status_code, 202)
            self.assertEqual(client.post(endpoint, json={'radius': 64}, headers=headers).status_code, 400)
            send.assert_any_call(server, 'execute in minecraft:overworld run neoforge generate start 0 64 0 32 false')
            report('Generation status! 1200 out of 4225 chunks generated. (28.4%)')
            result = next(s['preload'] for s in client.get('/api/state').json['servers'] if s['id'] == 'atm10')
            self.assertEqual((result['phase'], result['processed'], result['total']), ('running', 1200, 4225))
            self.assertEqual(result['options'][0]['missing'], 4224)
            self.assertEqual(result['options'][-1], {'radius': 512, 'total': 1050625, 'missing': 1050623})
            self.assertEqual(client.post(endpoint + '/pause', json={}).status_code, 403)
            self.assertEqual(client.post(endpoint + '/pause', json={}, headers=headers).status_code, 202)
            send.assert_any_call(server, 'neoforge generate stop')
            result = next(s['preload'] for s in client.get('/api/state').json['servers'] if s['id'] == 'atm10')
            self.assertEqual((result['phase'], result['processed']), ('stopped', 1200))
            self.assertEqual(client.post(endpoint + '/pause', json={}, headers=headers).status_code, 400)
            self.assertEqual(client.post(endpoint, json={'radius': 32}, headers=headers).status_code, 202)
            report('Generation Done!')
            result = next(s['preload'] for s in client.get('/api/state').json['servers'] if s['id'] == 'atm10')
            self.assertEqual((result['phase'], result['processed']), ('complete', 4225))
            self.assertEqual(client.post(endpoint, json={'radius': 544}, headers=headers).status_code, 400)
            self.assertEqual(client.post(endpoint, json={'radius': 512}, headers=headers).status_code, 202)
            send.assert_any_call(server, 'execute in minecraft:overworld run neoforge generate start 0 64 0 512 false')
            with log.open('a') as output:
                output.write('[09Dec2026 12:00:01.000] [User Authenticator #1/INFO] '
                             '[net.minecraft.server.network.ServerLoginPacketListenerImpl/]: '
                             'UUID of player TestPlayer is 00000000-0000-0000-0000-000000000001\n')
            send.reset_mock()
            guard = application.extensions['atm10_preload']
            confirm_stop = False
            guard.pause_for_players(server)
            guard.pending_until = 0
            guard.pause_for_players(server)
            self.assertTrue(guard.snapshot(dict(server, status='active'))['pause_delayed'])
            send.assert_called_once_with(server, 'neoforge generate stop')
            report('Generation stopped! 1200 out of 4225 chunks generated. (28.4%)')
            guard.pause_for_players(server)
            self.assertEqual(guard.phase, 'stopped')

    def test_authentication_csrf_and_origin(self):
        application = app.create_app(self.store)
        application.config['TESTING'] = True
        client = application.test_client()
        self.assertEqual(client.get('/api/state').status_code, 401)
        self.assertEqual(client.post('/api/login', data='password=a').status_code, 415)
        password = (self.store.root / 'admin-password.txt').read_text().strip()
        self.assertEqual(client.post('/api/login', json={'password': password}, headers={'Origin': 'https://evil.example'}).status_code, 403)
        login = client.post('/api/login', json={'password': password})
        self.assertEqual(login.status_code, 200)
        self.assertEqual(client.post('/api/watches', json={}).status_code, 403)
        headers = {'X-CSRF-Token': login.json['csrf']}
        response = client.post('/api/watches', json={'kind':'service','scope':'user','value':'radio.service'}, headers=headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(client.post('/api/watches', json={'kind':'service','scope':'user','value':'radio.service; rm -rf /'}, headers=headers).status_code, 400)
        self.assertEqual(len(self.store.get('watches')), 1)

    def test_zip_traversal_and_symlink_rejected(self):
        for index, name in enumerate(['../escape', '/absolute', 'mods/../../escape']):
            archive = self.root / f'pack{index}.zip'
            with zipfile.ZipFile(archive, 'w') as pack:
                pack.writestr(name, 'bad')
            with self.assertRaises(ValueError):
                releases.extract(archive, self.root / f'unpack{index}')
        archive = self.root / 'link.zip'
        with zipfile.ZipFile(archive, 'w') as pack:
            link = zipfile.ZipInfo('mods/link')
            link.external_attr = (stat.S_IFLNK | 0o777) << 16
            pack.writestr(link, '/etc/passwd')
        with self.assertRaises(ValueError):
            releases.extract(archive, self.root / 'unpack-link')
        self.assertFalse((self.root / 'escape').exists())

    def fixture(self):
        base = self.store.root / 'servers/atm10'
        old = base / 'releases/old'
        old.mkdir(parents=True)
        (old / 'world-custom').mkdir()
        (old / 'world-custom/level.dat').write_bytes(b'original world')
        (old / 'server-icon.png').write_bytes(b'original icon')
        (old / 'server.properties').write_text('level-name=world-custom\nserver-port=25566\n')
        (old / 'config').mkdir()
        (old / 'config/default.toml').write_text('old pack default')
        (old / 'config/custom.toml').write_text('my customization')
        (old / '.obaffle-release.json').write_text(json.dumps({'version':'1.0','file_id':100}))
        current = base / 'current'
        current.symlink_to(old)
        java = self.root / 'java/bin/java'
        java.parent.mkdir(parents=True)
        java.write_text('#!/bin/sh\necho \'openjdk version "21.0.1"\' >&2\n')
        java.chmod(0o700)
        server = {'id':'atm10','name':'Fixture','directory':str(current),'unit':'fixture.service','managed':True,
                  'installed':True,'pack':'atm10','version':'1.0','file_id':100,'java_home':str(java.parent.parent),
                  'preserve':['config/custom.toml'], 'socket':str(base / 'console.sock')}
        self.store.put('servers', [server])
        release = {'file_id':200,'version':'2.0','size':1024,'download':'https://example.invalid'}
        self.store.put('release', release)
        archive = self.root / 'fixture.zip'
        with zipfile.ZipFile(archive, 'w') as pack:
            pack.writestr('startserver.sh', '#!/bin/sh\ntest "$ATM10_INSTALL_ONLY" = true || exit 1\nmkdir -p libraries\n')
            pack.writestr('mods/new-mod.jar', 'new mod')
            pack.writestr('config/default.toml', 'new pack default')
            pack.writestr('config/custom.toml', 'new custom default')
            pack.writestr('server-icon.png', 'new pack icon')
        return server, archive, old

    def test_update_keeps_independent_backup_and_restore_saves_current_state(self):
        server, archive, old = self.fixture()
        manager = Manager(self.store)
        def download(release, dest, progress):
            shutil.copyfile(archive, dest)
        with patch('manager.releases.download', side_effect=download), patch('manager.system.status', return_value='active'), \
             patch('manager.system.stop') as stop, patch('manager.system.start'), patch.object(manager, 'write_unit'):
            manager.install(server, {'file_id':200}, 'test')
            self.assertEqual(stop.call_count, 1)
            current = Path(server['directory'])
            self.assertNotEqual(current.resolve(), old)
            self.assertEqual((current / 'config/default.toml').read_text(), 'new pack default')
            self.assertEqual((current / 'config/custom.toml').read_text(), 'my customization')
            self.assertEqual((current / 'world-custom/level.dat').read_bytes(), b'original world')
            self.assertEqual((current / 'server-icon.png').read_bytes(), b'original icon')
            saved = backups.listing(manager.backup_root, [server])
            self.assertEqual(len(saved), 1)
            self.assertTrue(saved[0]['id'].startswith('1.0-'))
            record, snapshot = backups.read_backup(manager.backup_root, server['id'], saved[0]['id'], verify=True)
            (current / 'world-custom/level.dat').write_bytes(b'new adventures')
            self.assertEqual((snapshot / 'world-custom/level.dat').read_bytes(), b'original world')
            manager.restore(server, saved[0]['id'], 'restore')
            self.assertEqual((current / 'world-custom/level.dat').read_bytes(), b'original world')
            all_backups = backups.listing(manager.backup_root, [server])
            safety = next(b for b in all_backups if b['reason'] == 'before-restore')
            _, safety_files = backups.read_backup(manager.backup_root, server['id'], safety['id'], verify=True)
            self.assertEqual((safety_files / 'world-custom/level.dat').read_bytes(), b'new adventures')
            self.assertEqual(self.store.get('servers')[0]['version'], '1.0')

    def test_failed_download_does_not_stop_or_mutate_server(self):
        server, _, old = self.fixture()
        manager = Manager(self.store)
        with patch('manager.releases.download', side_effect=OSError('download failed')), \
             patch('manager.system.status', return_value='active'), patch('manager.system.stop') as stop:
            with self.assertRaises(OSError):
                manager.install(server, {'file_id':200}, 'test')
        stop.assert_not_called()
        self.assertEqual(Path(server['directory']).resolve(), old)
        self.assertEqual(self.store.get('servers')[0]['version'], '1.0')

    def test_corrupt_backup_rejected_before_stop(self):
        server, _, _ = self.fixture()
        manager = Manager(self.store)
        saved = backups.snapshot(server, manager.backup_root, 'test')
        _, root = backups.read_backup(manager.backup_root, server['id'], saved['id'])
        (root / 'world-custom/level.dat').write_bytes(b'corrupted')
        with patch('manager.system.stop') as stop:
            with self.assertRaisesRegex(ValueError, 'verification failed'):
                manager.restore(server, saved['id'], 'test')
            stop.assert_not_called()

    def test_concurrent_jobs_and_pinned_update_approval(self):
        server, _, _ = self.fixture()
        manager = Manager(self.store)
        with self.assertRaisesRegex(ValueError, 'changed'):
            manager.install(server, {'file_id':201}, 'test')
        with patch('manager.threading.Thread'):
            manager.submit('atm10', 'backup')
            with self.assertRaisesRegex(ValueError, 'in progress'):
                manager.submit('atm10', 'stop')

    def test_monitor_debounce_recovery_and_muting(self):
        self.store.put('watches', [{'id':'one','kind':'service','scope':'user','value':'test.service','name':'Test','muted_until':0}])
        manager = Manager(self.store)
        with patch('app.system.watch_status', side_effect=['down','up','down','down','down','up']), \
             patch('app.notifications.enqueue') as alert:
            for _ in range(6):
                app.monitor_once(self.store, manager)
            self.assertEqual(alert.call_count, 2)
            self.assertEqual(alert.call_args_list[0].args[2], 'Test is down.')
            self.assertEqual(alert.call_args_list[1].args[2], 'Test is back up.')
        self.store.mutate('watches', [], lambda watches: [dict(watches[0], muted_until=time.time()+3600)])
        with patch('app.system.watch_status') as check:
            app.monitor_once(self.store, manager)
            check.assert_not_called()

    def test_background_tps_delivers_once_after_five_minutes_and_rearms(self):
        application = app.create_app(self.store)
        manager = application.extensions['manager']
        server = dict(manager.server('atm10'), installed=True)
        manager.save_server(server)
        self.store.put('ntfy_url', 'https://ntfy.sh/test-fixture')
        self.store.put('subscriptions', [{'endpoint': 'https://fcm.googleapis.com/fake'}])
        log = Path(server['directory']) / 'logs/latest.log'
        log.parent.mkdir(parents=True)
        log.touch()

        def poll(second, tps=None):
            clock.return_value = second
            if tps is not None:
                with log.open('a') as stream:
                    stream.write(f'[12:00] [Server thread/INFO]: Overall: {tps} TPS\n')
            app.monitor_tps(application)

        with patch('metrics.time.monotonic') as clock, patch('system.console') as send, \
             patch('system.run', return_value='ActiveState=active\nInvocationID=abc') as unit:
            self.store.put('minecraft_debug_mode', True)
            poll(0)
            self.store.put('minecraft_debug_mode', False)
            with patch.object(manager, 'active_job', return_value={'server': 'atm10'}):
                poll(15)
            unit.assert_not_called()
            poll(30)
            # A missed sample must break the streak, even with a low result still in the log.
            for second in range(45, 240, 15):
                poll(second, 12)
            poll(240)
            for second in range(255, 555, 15):
                poll(second, 17.5)
            self.assertEqual(self.store.events(), [])
            poll(555, 17.5)
            self.assertEqual(len(self.store.events()), 1)
            for second in range(570, 900, 15):
                poll(second, 12)
            self.assertEqual(len(self.store.events()), 1)
            event = self.store.events()[0]
            self.assertEqual(event['kind'], 'low-tps')
            self.assertIn('All the Mods 10', event['message'])
            self.assertIn('17.50 TPS', event['message'])
            with self.store.connect() as db:
                rows = db.execute('SELECT payload FROM deliveries').fetchall()
            self.assertEqual(len(rows), 2)
            for row in rows:
                self.assertEqual(json.loads(row['payload'])['tag'], 'low-tps')
            poll(900, 18)
            for second in range(915, 1216, 15):
                poll(second, 17)
            self.assertEqual(len(self.store.events()), 2)
            self.assertTrue(all(c.args[1] == 'neoforge tps' for c in send.call_args_list))

    def test_notification_failure_is_durable_and_retried(self):
        self.store.put('ntfy_url', 'https://ntfy.sh/test-fixture')
        notifications.enqueue(self.store, 'Test', 'Delivery test')
        with patch('notifications.request.urlopen', side_effect=OSError('offline')):
            notifications.deliver(self.store, 'https://panel.example')
        with self.store.connect() as db:
            row = db.execute('SELECT * FROM deliveries').fetchone()
            self.assertEqual(row['attempts'], 1)
            db.execute('UPDATE deliveries SET next_try=0')
        with patch('notifications.request.urlopen'):
            notifications.deliver(self.store, 'https://panel.example')
        with self.store.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM deliveries').fetchone()[0], 0)

    def test_jedediah_keeps_the_exact_target_and_truthful_event(self):
        self.assertIn('Home Minecraft is fucking down', notifications.jedediah('', 'Home Minecraft is down.', 'process'))
        self.assertIn('Home Minecraft is back up', notifications.jedediah('', 'Home Minecraft is back up.', 'process'))
        self.assertIn('ATM10 8.6', notifications.jedediah('', 'ATM10 8.6 is available.', 'update'))
        self.assertIn('test', notifications.jedediah('', '', 'test'))
        self.assertIn('backup failed', notifications.jedediah('', 'Home Minecraft: backup failed.', 'job-error'))

    def test_ntfy_test_channel_title_and_delivery_status(self):
        self.store.put('ntfy_url', 'https://ntfy.sh/test-fixture')
        self.store.put('subscriptions', [{'endpoint':'https://fcm.googleapis.com/fake'}])
        notifications.enqueue(self.store, 'Test', 'Original audit text', 'test', channel='ntfy')
        with self.store.connect() as db:
            rows=db.execute('SELECT * FROM deliveries').fetchall()
            self.assertEqual(len(rows),1)
            self.assertEqual(rows[0]['channel'],'ntfy')
            self.assertEqual(json.loads(rows[0]['payload'])['title'],'Jedediah')
        with patch('notifications.request.urlopen') as send:
            notifications.deliver(self.store,'https://panel.example')
            self.assertEqual(send.call_args.args[0].get_header('Title'),'Jedediah')
        self.assertEqual(self.store.get('ntfy_delivery')['status'],'accepted')
        self.assertTrue(any(e['message']=='Original audit text' for e in self.store.events()))

    def test_imported_wrapper_clean_stop_resets_expected_failure(self):
        server={'unit':'example.service','scope':'user','managed':False}
        responses=['graceful hook', '', 'exit-code', '{ code=exited ; status=0 ; }', '']
        with patch('system.status',side_effect=['active','failed']), patch('system.run',side_effect=responses) as run:
            system.stop(server)
        self.assertEqual(run.call_args.args[0],['systemctl','--user','reset-failed','example.service'])

    def test_stop_timeout_never_counts_as_a_clean_save(self):
        with patch('system.status',side_effect=['active','failed']), patch('system.run',side_effect=['','timeout']):
            with self.assertRaisesRegex(RuntimeError,'did not shut down cleanly'):
                system.stop({'unit':'example.service','managed':True})

    def test_runner_console_and_graceful_shutdown(self):
        root = self.root / 'managed'
        root.mkdir()
        (root / 'start.sh').write_text(f'#!/bin/sh\nexec "{sys.executable}" -u fake.py\n')
        (root / 'fake.py').write_text('import sys\nprint("ready",flush=True)\nfor line in sys.stdin:\n print("received:"+line.strip(),flush=True)\n if line.strip()=="stop":break\n')
        definition = self.root / 'runner.json'
        path = self.root / 'console.sock'
        definition.write_text(json.dumps({'directory':str(root),'start_script':'start.sh','socket':str(path)}))
        process = subprocess.Popen([sys.executable,str(Path(__file__).with_name('runner.py')),str(definition)],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        try:
            deadline=time.time()+5
            while not path.exists() and time.time()<deadline:
                time.sleep(.05)
            with socket.socket(socket.AF_UNIX) as connection:
                connection.settimeout(3)
                connection.connect(str(path))
                connection.sendall(b'list\n')
                self.assertTrue(connection.recv(4096).startswith(b'OK'))
            process.send_signal(signal.SIGTERM)
            output,error=process.communicate(timeout=5)
            self.assertEqual(process.returncode,0,error)
            self.assertIn('received:list',output)
            self.assertIn('received:stop',output)
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate()


if __name__ == '__main__':
    unittest.main()

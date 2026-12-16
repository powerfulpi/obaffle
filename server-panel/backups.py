"""Independent full snapshots, checked before publication and restore."""
import hashlib
import json
import os
import re
import shutil
import time
import uuid
from pathlib import Path


def safe_name(value):
    return re.sub(r'[^a-zA-Z0-9._-]', '-', str(value))[:70] or 'unknown'


def files(root):
    root = Path(root)
    for directory, dirs, names in os.walk(root, followlinks=False):
        for name in dirs + names:
            path = Path(directory) / name
            if path.is_symlink():
                raise ValueError(f'Symlink in server data requires manual review: {path.relative_to(root)}')
        for name in names:
            path = Path(directory) / name
            if not path.is_file():
                raise ValueError('Server data contains a special file; backup cancelled.')
            yield path


def size(root):
    return sum(p.stat().st_size for p in files(root))


def manifest(root):
    result = {}
    for path in files(root):
        digest = hashlib.sha256()
        with path.open('rb') as source:
            while block := source.read(1024 * 1024):
                digest.update(block)
        result[str(path.relative_to(root))] = {'size': path.stat().st_size, 'sha256': digest.hexdigest()}
    return result


def check_space(parent, needed):
    if shutil.disk_usage(parent).free < needed + 512 * 1024**2:
        raise ValueError('Not enough free disk space for a separate backup and installation.')


def snapshot(server, backup_root, reason):
    source = Path(server['directory']).resolve(strict=True)
    parent = Path(backup_root) / server['id']
    parent.mkdir(parents=True, exist_ok=True)
    if parent.resolve().is_relative_to(source):
        raise ValueError('Backup location must be outside the server directory.')
    amount = size(source)
    check_space(parent, amount)
    label = f"{safe_name(server.get('version', 'unknown'))}-{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}-{uuid.uuid4().hex[:6]}"
    stage = parent / ('.' + label)
    destination = parent / label
    try:
        shutil.copytree(source, stage / 'files', symlinks=True)
        hashes = manifest(stage / 'files')
        record = {'id': label, 'server': server['id'], 'version': server.get('version', 'unknown'),
                  'file_id': server.get('file_id'), 'created': time.time(), 'reason': reason,
                  'size': amount, 'files': hashes, 'source': str(source)}
        (stage / 'manifest.json').write_text(json.dumps(record))
        stage.rename(destination)
        return record
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise


def read_backup(root, server_id, backup_id, verify=False):
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,150}', backup_id):
        raise ValueError('Invalid backup ID.')
    path = Path(root) / server_id / backup_id
    record = json.loads((path / 'manifest.json').read_text())
    if record['server'] != server_id:
        raise ValueError('Backup belongs to a different server.')
    if verify and manifest(path / 'files') != record['files']:
        raise ValueError('Backup verification failed; nothing was restored.')
    return record, path / 'files'


def listing(root, servers):
    result = []
    for server in servers:
        parent = Path(root) / server['id']
        for path in parent.glob('*/manifest.json'):
            if path.parent.name.startswith('.'):
                continue
            try:
                record = json.loads(path.read_text())
                record.pop('files', None)
                result.append(record)
            except (OSError, ValueError):
                continue
    return sorted(result, key=lambda x: x['created'], reverse=True)


def bundled(server):
    root = Path(server['directory'])
    jars = list((root / 'mods').glob('*[Bb]ackup*.jar'))
    result = []
    for folder in ['simplebackups', 'backups']:
        base = root / folder
        if not base.exists() or base.is_symlink():
            continue
        for p in base.glob('*.zip'):
            if p.is_file() and not p.is_symlink():
                result.append({'name': p.name, 'path': str(p.relative_to(root)), 'size': p.stat().st_size, 'created': p.stat().st_mtime})
    return {'installed': [p.name for p in jars], 'archives': sorted(result, key=lambda x: x['created'], reverse=True)[:100],
            'simplebackups': any('simplebackup' in p.name.lower() for p in jars)}


def preserve_paths(source, extras=()):
    properties = {}
    p = Path(source) / 'server.properties'
    if p.exists():
        for line in p.read_text().splitlines():
            if '=' in line and not line.startswith('#'):
                key, value = line.split('=', 1)
                properties[key.strip()] = value.strip()
    world = properties.get('level-name', 'world')
    paths = [world, world + '_nether', world + '_the_end', 'local', 'journeymap', 'server-icon.png',
             'server.properties', 'eula.txt', 'ops.json', 'whitelist.json', 'banned-ips.json',
             'banned-players.json', 'usercache.json', 'user_jvm_args.txt', *extras]
    for name in paths:
        p = Path(name)
        if p.is_absolute() or '..' in p.parts or not name or name == '.':
            raise ValueError('World and custom preserve paths must stay inside the server directory.')
    # Avoid nested copy conflicts (e.g. preserving both config and a config file).
    return sorted({p for p in paths if not any(p != q and Path(p).is_relative_to(q) for q in paths)})


def carry(source, destination, extras=()):
    for name in preserve_paths(source, extras):
        src, dst = Path(source) / name, Path(destination) / name
        if not src.exists():
            continue
        if src.is_symlink():
            raise ValueError('Cannot preserve symbolic links.')
        if dst.exists():
            shutil.rmtree(dst) if dst.is_dir() else dst.unlink()
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.is_dir():
            list(files(src))
            shutil.copytree(src, dst)
        else:
            shutil.copy2(src, dst)

"""ATM10 releases from CurseForge; pin approvals to a specific server file."""
import hashlib
import html
import json
import re
import stat
import zipfile
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from urllib import request, parse

PROJECT = 925200
PUBLIC = f'https://www.curseforge.com/api/v1/mods/{PROJECT}/files'
OFFICIAL = f'https://api.curseforge.com/v1/mods/{PROJECT}/files'
MAX_ARCHIVE = 4 * 1024**3
MAX_EXPANDED = 12 * 1024**3


def allowed_url(url):
    parts = parse.urlsplit(url)
    host = parts.hostname or ''
    return parts.scheme == 'https' and not parts.username and parts.port in (None, 443) and (
        host in {'www.curseforge.com', 'api.curseforge.com'} or host.endswith('.forgecdn.net'))


class SafeRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not allowed_url(newurl):
            raise ValueError('Release download redirected outside CurseForge.')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_json(url, key=''):
    headers = {'User-Agent': 'ObafflePanel/1.0', 'Accept': 'application/json'}
    if key:
        headers['x-api-key'] = key
    with request.urlopen(request.Request(url, headers=headers), timeout=25) as response:
        return json.loads(response.read(3_000_000))


class TextOnly(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)

    def handle_endtag(self, tag):
        if tag in {'p', 'li', 'div', 'h1', 'h2', 'h3', 'br'}:
            self.parts.append('\n')


def latest(key=''):
    base = OFFICIAL if key else PUBLIC
    raw = fetch_json(base + '?pageIndex=0&pageSize=50', key)
    files = raw['data']
    candidates = [f for f in files if f.get('releaseType') == 1 and
                  not f.get('isEarlyAccessContent') and (f.get('serverPackFileId') or f.get('hasServerPack'))]
    if not candidates:
        raise RuntimeError('No stable ATM10 release with server files was returned. Try again later or configure a CurseForge API key.')
    client = max(candidates, key=lambda f: int(f['id']))
    if key:
        server = fetch_json(f"{base}/{client['serverPackFileId']}", key)['data']
        if not server.get('isServerPack'):
            raise ValueError('CurseForge did not identify this file as a server pack.')
        download = server.get('downloadUrl') or fetch_json(f"{base}/{server['id']}/download-url", key)['data']
        notes = fetch_json(f"{base}/{client['id']}/changelog", key)['data']
    else:
        extras = fetch_json(f"{base}/{client['id']}/additional-files")['data']
        servers = [f for f in extras if not f.get('isCompatibleWithClient', True) and
                   f.get('fileName', '').lower().endswith('.zip') and 'server' in f.get('fileName', '').lower()]
        if not servers:
            raise RuntimeError('CurseForge did not return a matching server archive.')
        server = max(servers, key=lambda f: int(f['id']))
        if server.get('parentProjectFileId') != client['id']:
            raise ValueError('Server archive does not belong to the selected client release.')
        download = f"{base}/{server['id']}/download"
        notes = fetch_json(f"{base}/{client['id']}/change-log").get('changelogBody', '')
    parser = TextOnly()
    parser.feed(notes.replace('\\n', '\n').replace('\\"', '"'))
    name = server['fileName']
    version = re.sub(r'(?i)^serverfiles[-_ ]*|\.zip$', '', name)
    return {'file_id': server['id'], 'client_id': client['id'], 'version': version,
            'name': client['displayName'], 'filename': name, 'size': server['fileLength'],
            'published': server.get('fileDate', server.get('dateCreated')),
            'url': f"https://www.curseforge.com/minecraft/modpacks/all-the-mods-10/files/{client['id']}",
            'notes': html.unescape(''.join(parser.parts)).strip(), 'download': download,
            'hashes': server.get('hashes', []), 'source': 'CurseForge API' if key else 'CurseForge website API'}


def download(release, destination, progress=lambda message: None):
    url = release['download']
    if not allowed_url(url) or not 0 < release['size'] <= MAX_ARCHIVE:
        raise ValueError('Invalid release download URL or archive size.')
    opener = request.build_opener(SafeRedirect())
    sha1, md5 = hashlib.sha1(), hashlib.md5()
    count = 0
    last = -1
    try:
        with opener.open(request.Request(url, headers={'User-Agent': 'ObafflePanel/1.0'}), timeout=60) as response:
            with Path(destination).open('xb') as output:
                while chunk := response.read(1024 * 1024):
                    count += len(chunk)
                    if count > release['size'] or count > MAX_ARCHIVE:
                        raise ValueError('Download exceeded its expected size.')
                    output.write(chunk)
                    sha1.update(chunk)
                    md5.update(chunk)
                    pct = int(count / release['size'] * 100)
                    if pct // 10 != last:
                        progress(f'Downloading server pack: {pct}%')
                        last = pct // 10
        if count != release['size']:
            raise ValueError('Incomplete server pack download.')
        for item in release.get('hashes', []):
            digest = {1: sha1, 2: md5}.get(item['algo'])
            if digest and digest.hexdigest().lower() != item['value'].lower():
                raise ValueError('Server pack checksum mismatch.')
    except BaseException:
        Path(destination).unlink(missing_ok=True)
        raise


def extract(archive, destination):
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=False)
    with zipfile.ZipFile(archive) as source:
        members = source.infolist()
        if len(members) > 100_000 or sum(x.file_size for x in members) > MAX_EXPANDED:
            raise ValueError('Server archive exceeds extraction limits.')
        seen = set()
        for entry in members:
            name = PurePosixPath(entry.filename)
            mode = entry.external_attr >> 16
            if name.is_absolute() or '..' in name.parts or '\\' in entry.filename or ':' in entry.filename or stat.S_ISLNK(mode):
                raise ValueError('Unsafe path in server archive.')
            if entry.filename in seen:
                raise ValueError('Duplicate archive path.')
            seen.add(entry.filename)
            source.extract(entry, destination)
    if not (destination / 'startserver.sh').is_file() or not (destination / 'mods').is_dir():
        raise ValueError('Archive does not have the expected ATM10 server layout.')

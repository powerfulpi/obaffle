"""Seed private configuration only on first install."""
import base64
import hashlib
import os
from pathlib import Path
import secrets

os.umask(0o077)
state = Path('state')
root = Path('/srv2/MediaArchive/Managed')
if not os.path.ismount('/srv2') or os.getuid() != 1000:
    raise SystemExit('Run as aidensmith with /srv2 mounted')
for app in 'radarr sonarr lidarr prowlarr jackett sabnzbd qbittorrent/qBittorrent seerr'.split():
    (state/app).mkdir(parents=True, exist_ok=True)
for group in ('media', 'torrents', 'usenet/complete'):
    for kind in ('movies','tv','music'):
        (root/group/kind).mkdir(parents=True, exist_ok=True)
for group in ('usenet/incomplete','torrents/incomplete'):
    (root/group).mkdir(parents=True, exist_ok=True)

def secret(name):
    path = state/name
    if not path.exists():
        with path.open('x') as f:
            f.write(secrets.token_hex(16))
    return path.read_text().strip()

for app in ('portainer','radarr','sonarr','lidarr','prowlarr'):
    secret(app+'-password')
qb = state/'qbittorrent/qBittorrent/qBittorrent.conf'
if not qb.exists():
    salt = os.urandom(16)
    key = hashlib.pbkdf2_hmac('sha512', secret('qbittorrent-password').encode(),salt,100000)
    value = ':'.join(base64.b64encode(b).decode() for b in (salt,key))
    with qb.open('x') as f:
        f.write(r'''[BitTorrent]
Session\DefaultSavePath=/data/torrents
Session\TempPath=/data/torrents/incomplete
Session\TempPathEnabled=true

[Preferences]
WebUI\Address=*
WebUI\ServerDomains="localhost;127.0.0.1;qbittorrent"
WebUI\Username=admin
WebUI\Password_PBKDF2="@ByteArray('''+value+''')"
''')
sab = state/'sabnzbd/sabnzbd.ini'
if not sab.exists():
    with sab.open('x') as f:
        f.write(f'''[misc]
host = 0.0.0.0
port = 8080
host_whitelist = sabnzbd, localhost, 127.0.0.1
username = admin
password = {secret("sabnzbd-password")}
api_key = {secret("sabnzbd-key")}
download_dir = /data/usenet/incomplete
complete_dir = /data/usenet/complete
[categories]
''')
        for i,kind in enumerate(('movies','tv','music')):
            f.write(f'[[{kind}]]\nname = {kind}\ndir = {kind}\norder = {i}\n')

"""Interactively rotate the eight media dashboard credentials on this host."""
import argparse
import fcntl
import getpass
import json
import os
from pathlib import Path
import sys
import warnings

from connect import api, keys, kinds, state, ET, secret, requests

ARRS = (*kinds, 'prowlarr')
QB = 'http://127.0.0.1:8080'
SAB = 'http://127.0.0.1:8081'
JACKETT = 'http://127.0.0.1:9117'
PORTAINER = 'https://192.168.1.222:9443'
CA = Path.home() / 'obaffle/home-launcher/dist/home-lan-ca.crt'


def browser(base, verify=True):
    session = requests.Session()
    session.trust_env = False
    session.verify = verify
    session.headers.update(Origin=base, Referer=base + '/')
    return session


def call(session, method, url, **kwargs):
    response = session.request(method, url, timeout=30, **kwargs)
    if not response.ok:
        raise RuntimeError(f'HTTP {response.status_code}')
    return response


def qb_login(password):
    session = browser(QB)
    response = call(session, 'POST', QB + '/api/v2/auth/login',
                    data={'username': 'admin', 'password': password})
    if response.status_code != 204 and response.text.strip() != 'Ok.':
        raise RuntimeError('qBittorrent login failed')
    call(session, 'GET', QB + '/api/v2/app/version')
    return session


def jackett_login(password):
    session = browser(JACKETT)
    call(session, 'GET', JACKETT + '/UI/Login')
    call(session, 'POST', JACKETT + '/UI/Dashboard', data={'password': password})
    response = call(session, 'GET', JACKETT + '/api/v2.0/server/config')
    if not response.headers.get('Content-Type', '').startswith('application/json'):
        raise RuntimeError('Jackett login failed')
    return session


def sab_login(password):
    session = browser(SAB)
    call(session, 'GET', SAB + '/login')
    call(session, 'POST', SAB + '/login',
         data={'username': 'admin', 'password': password})
    if 'sabnzbd_user' not in session.cookies:
        raise RuntimeError('SABnzbd login failed')
    return session


def sab_api(mode, **fields):
    session = browser(SAB)
    response = call(session, 'POST', SAB + '/api', data={
        'mode': mode, 'apikey': secret('sabnzbd-key'), 'output': 'json', **fields
    })
    result = response.json()
    if 'error' in result or result.get('status') is False:
        raise RuntimeError('SABnzbd refused configuration request')
    return result


def portainer_login(password):
    session = browser(PORTAINER, str(CA))
    response = call(session, 'POST', PORTAINER + '/api/auth',
                    json={'Username': 'admin', 'Password': password})
    session.headers['Authorization'] = 'Bearer ' + response.json()['jwt']
    account = call(session, 'GET', PORTAINER + '/api/users/me').json()
    return session, account['Id']


def arr_login(app, password, username):
    from connect import ports
    base = f'http://127.0.0.1:{ports[app]}'
    session = browser(base)
    call(session, 'POST', base + '/login?returnUrl=%2F',
         data={'username': username, 'password': password}, allow_redirects=False)
    if not session.cookies:
        raise RuntimeError(f'{app} login failed')
    response = call(session, 'GET', base + '/', allow_redirects=False)
    if response.status_code != 200:
        raise RuntimeError(f'{app} login failed')


def save_password(app, password):
    # These private files also provide runtime credentials to Media Guard and
    # the Portainer initial-password bind mount. Keep their existing inodes.
    path = state / (app + '-password')
    os.chmod(path, 0o600)
    with path.open('w') as handle:
        handle.write(password)
        handle.flush()
        os.fsync(handle.fileno())


def update_clients(implementation, password):
    for app in kinds:
        clients = api(app, 'downloadclient')
        for client in clients:
            if client['implementation'].casefold() != implementation.casefold():
                continue
            fields = {field['name']: field for field in client['fields']}
            if fields['host']['value'] != implementation.lower():
                continue
            fields['password']['value'] = password
            api(app, f"downloadclient/{client['id']}", client, 'PUT')
            api(app, 'downloadclient/test', client)


def preflight():
    for app in ARRS:
        keys[app] = ET.parse(state / app / 'config.xml').findtext('ApiKey')
        config = api(app, 'config/host')
        arr_login(app, secret(app + '-password'), config['username'])
    qb_login(secret('qbittorrent-password'))
    sab_login(secret('sabnzbd-password'))
    sab_api('get_config', section='misc', keyword='username')
    jackett_login(secret('jackett-password'))
    portainer_login(secret('portainer-password'))


def rotate(password):
    # Update and check the downloader connections immediately after rotation.
    app = 'qbittorrent'
    print('Updating qBittorrent…', flush=True)
    session = qb_login(secret(app + '-password'))
    call(session, 'POST', QB + '/api/v2/app/setPreferences',
         data={'json': json.dumps({'web_ui_password': password})})
    qb_login(password)
    save_password(app, password)
    update_clients('QBittorrent', password)
    print('qBittorrent and its Arr connections updated.', flush=True)

    app = 'sabnzbd'
    print('Updating SABnzbd…', flush=True)
    sab_api('set_config', section='misc', keyword='password', value=password)
    sab_login(password)
    save_password(app, password)
    update_clients('Sabnzbd', password)
    print('SABnzbd and its Arr connections updated.', flush=True)

    for app in ARRS:
        print(f'Updating {app}…', flush=True)
        config = api(app, 'config/host')
        config.update(password=password, passwordConfirmation=password)
        api(app, f"config/host/{config['id']}", config, 'PUT')
        arr_login(app, password, config['username'])
        save_password(app, password)
        print(f'{app} updated.', flush=True)

    app = 'jackett'
    print('Updating Jackett…', flush=True)
    session = jackett_login(secret(app + '-password'))
    call(session, 'POST', JACKETT + '/api/v2.0/server/AdminPassword', json=password)
    jackett_login(password)
    save_password(app, password)
    print('Jackett updated.', flush=True)

    app = 'portainer'
    print('Updating Portainer…', flush=True)
    old = secret(app + '-password')
    session, account_id = portainer_login(old)
    call(session, 'PUT', f'{PORTAINER}/api/users/{account_id}/passwd',
         json={'Password': old, 'NewPassword': password})
    portainer_login(password)
    save_password(app, password)
    print('Portainer updated.', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='verify existing credentials without changing passwords')
    args = parser.parse_args()
    if not args.check:
        if not sys.stdin.isatty():
            raise SystemExit('Run this command in an interactive terminal.')
        warnings.simplefilter('error', getpass.GetPassWarning)
        password = getpass.getpass('New media dashboard password: ')
        confirmation = getpass.getpass('Confirm password: ')
        if password != confirmation or len(password) < 12 or len(password.encode()) > 72 or password != password.strip():
            raise SystemExit('Passwords must match, contain at least 12 characters and at most 72 UTF-8 bytes, with no outer whitespace.')
    with (state / 'guard.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        preflight()
        print('All eight existing dashboard sign-ins verified.', flush=True)
        if not args.check:
            rotate(password)
            print('All eight dashboard passwords updated.', flush=True)


if __name__ == '__main__':
    try:
        main()
    except (Exception, KeyboardInterrupt) as error:
        # Request exceptions can expose sensitive URLs or response details.
        print(f'Password operation stopped ({type(error).__name__}). Check the last completed step before retrying.', file=sys.stderr)
        sys.exit(1)

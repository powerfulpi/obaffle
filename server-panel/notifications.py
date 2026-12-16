"""Durable Web Push and ntfy delivery with independent retries."""
import base64
import json
import os
import time
from urllib import parse, request

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from pywebpush import webpush, WebPushException


def public_key(store):
    path = store.root / 'vapid.pem'
    if not path.exists():
        key = ec.generate_private_key(ec.SECP256R1())
        path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                          serialization.NoEncryption()))
        os.chmod(path, 0o600)
    key = serialization.load_pem_private_key(path.read_bytes(), password=None)
    raw = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return base64.urlsafe_b64encode(raw).decode().rstrip('=')


def validate_subscription(subscription):
    endpoint = subscription.get('endpoint', '')
    parts = parse.urlsplit(endpoint)
    host = parts.hostname or ''
    if parts.scheme != 'https' or parts.username or parts.port not in (None, 443) or not (
        host == 'fcm.googleapis.com' or host.endswith('.push.services.mozilla.com') or
        host == 'updates.push.services.mozilla.com' or host.endswith('.push.apple.com') or
        host.endswith('.notify.windows.com')):
        raise ValueError('Unsupported push service endpoint.')
    for name, expected in [('auth', 16), ('p256dh', 65)]:
        value = subscription.get('keys', {}).get(name, '')
        if len(base64.urlsafe_b64decode(value + '=' * (-len(value) % 4))) != expected:
            raise ValueError('Invalid push subscription key.')


def jedediah(title, body, kind):
    if kind == 'process' and body.endswith(' is down.'):
        return f"yo bro, {body[:-9]} is fucking down. you need to check that shit like now bro."
    if kind == 'process' and body.endswith(' is back up.'):
        return f"yo bro {body[:-12]} is back up. we're so fucking back."
    if kind == 'test':
        return "yo bro it's Jedediah. this is a test text from your server room. if you can read this, my shit is getting through."
    if kind == 'update':
        return f"yo bro, {body} go have a look when you get a sec. i'm not installing shit until you say yes."
    if kind == 'job-error':
        return f"bro we've got a fucking problem. {body} go check it out."
    if kind == 'job':
        return f"yo bro, {body} just keeping you in the loop."
    return f"yo bro, {body} — Jedediah"


def enqueue(store, title, body, kind='notification', channel=None):
    store.event(kind, body)
    channels = ['push:' + x['endpoint'] for x in store.get('subscriptions', [])]
    if store.get('ntfy_url'):
        channels.append('ntfy')
    if channel == 'ntfy':
        channels = [c for c in channels if c == 'ntfy']
    payload = json.dumps({'title': 'Jedediah', 'body': jedediah(title, body, kind), 'url': '/', 'tag': kind})
    now = time.time()
    with store.connect() as db:
        for channel in channels:
            db.execute('INSERT INTO deliveries(channel,payload,created) VALUES (?,?,?)', (channel, payload, now))


def deliver(store, public_url):
    with store.connect() as db:
        rows = db.execute('SELECT * FROM deliveries WHERE next_try<=? ORDER BY id LIMIT 8', (time.time(),)).fetchall()
    for row in rows:
        done = False
        try:
            if row['channel'] == 'ntfy':
                url = store.get('ntfy_url', '')
                if url:
                    payload = json.loads(row['payload'])
                    req = request.Request(url, data=payload['body'].encode(), method='POST',
                                          headers={'Title': payload['title'], 'Click': public_url})
                    with request.urlopen(req, timeout=12) as response:
                        response.read(4096)
                    store.put('ntfy_delivery', {'at': time.time(), 'status': 'accepted'})
            else:
                subscription = next((s for s in store.get('subscriptions', []) if 'push:' + s['endpoint'] == row['channel']), None)
                if subscription:
                    webpush(subscription_info=subscription, data=row['payload'],
                            vapid_private_key=str(store.root / 'vapid.pem'),
                            vapid_claims={'sub': public_url}, ttl=86400, timeout=12)
            done = True
        except WebPushException as exc:
            if exc.response is not None and exc.response.status_code in (404, 410):
                store.mutate('subscriptions', [], lambda subs: [s for s in subs if 'push:' + s['endpoint'] != row['channel']])
                done = True
        except Exception as exc:
            # Never log endpoint tokens or private topic URLs.
            if row['channel'] == 'ntfy':
                store.put('ntfy_delivery', {'at': time.time(), 'status': 'retrying',
                                          'error': type(exc).__name__})
        with store.connect() as db:
            if done:
                db.execute('DELETE FROM deliveries WHERE id=?', (row['id'],))
            elif time.time() - row['created'] > 2 * 86400:
                db.execute('DELETE FROM deliveries WHERE id=?', (row['id'],))
                db.execute('INSERT INTO events(at,kind,message) VALUES (?,?,?)', (time.time(), 'delivery-error',
                           'An alert expired after two days of failed delivery. Check notification settings.'))
            else:
                db.execute('UPDATE deliveries SET attempts=attempts+1,next_try=? WHERE id=?',
                           (time.time() + min(3600, 15 * 2**min(row['attempts'], 8)), row['id']))

"""Authenticated access to the loopback-only Obama control center."""
import re
import threading
import time
from http.client import HTTPConnection, HTTPException
from pathlib import Path

from flask import Response, abort, jsonify, request, send_from_directory

ASSETS = Path(__file__).resolve().parent.parent / 'Obama/control-center/public'
ACTION = re.compile(r'api/bots/(obama|waffle)/(start|stop|restart)')
STREAMS = threading.BoundedSemaphore(3)


def proxy(path):
    method = request.method
    port = 3001
    streaming = method == 'GET' and path == 'api/events'
    headers = {}
    if method == 'POST':
        if not ACTION.fullmatch(path):
            abort(404)
        headers['X-Bot-Control'] = request.headers.get('X-Bot-Control', '')
    elif path in {'', 'app.js', 'style.css'}:
        response = send_from_directory(ASSETS, path or 'index2.html')
        if not path:
            response.headers['Content-Security-Policy'] = (
                "default-src 'self'; img-src 'self' data:; frame-src 'self'; "
                "frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
            )
        return response
    elif path in {'overview/', 'overview/api/stats'}:
        port = 3000
        path = path.removeprefix('overview/')
    elif not streaming:
        abort(404)

    if streaming and not STREAMS.acquire(blocking=False):
        return Response('retry: 5000\n\n', content_type='text/event-stream')

    connection = HTTPConnection('127.0.0.1', port, timeout=20 if streaming or method == 'POST' else 5)

    def close():
        connection.close()
        if streaming:
            STREAMS.release()

    try:
        connection.request(method, '/' + path, headers=headers)
        upstream = connection.getresponse()
        content_type = upstream.getheader('Content-Type', 'application/octet-stream')
        if streaming and upstream.status == 200:
            def events():
                # Reconnect regularly so Waitress can reclaim idle browser streams.
                deadline = time.monotonic() + 60
                try:
                    while time.monotonic() < deadline:
                        chunk = upstream.read1(16 * 1024)
                        if not chunk:
                            break
                        yield chunk
                except (OSError, HTTPException):
                    return

            response = Response(events(), content_type=content_type)
            response.call_on_close(close)
            response.headers['X-Accel-Buffering'] = 'no'
            return response
        body = upstream.read()
        response = Response(body, status=upstream.status, content_type=content_type)
        if port == 3000 and not path and upstream.status == 200:
            body = body.replace(b"fetch('/api/stats'", b"fetch('api/stats'")
            response.set_data(body)
            response.headers['Content-Security-Policy'] = (
                "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                "connect-src 'self'; base-uri 'none'; frame-ancestors 'self'; form-action 'none'"
            )
        close()
        return response
    except (OSError, HTTPException):
        close()
        return jsonify(error='The Obama control center is unavailable.'), 502

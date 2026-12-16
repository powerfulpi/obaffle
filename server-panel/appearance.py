"""Minecraft Java multiplayer list settings."""
import base64
import io
import re
from pathlib import Path
from tempfile import NamedTemporaryFile

from PIL import Image


def validate_icon(encoded):
    try:
        with Image.open(io.BytesIO(base64.b64decode(encoded, validate=True)), formats=['PNG']) as icon:
            if icon.size != (64, 64) or getattr(icon, 'is_animated', False):
                raise ValueError
            output = io.BytesIO()
            icon.convert('RGBA').save(output, 'PNG')
            return base64.b64encode(output.getvalue()).decode('ascii')
    except (OSError, TypeError, ValueError, Image.DecompressionBombError):
        raise ValueError('Choose a static 64 × 64 PNG for the Minecraft server icon.') from None


def write_file(path, content):
    with NamedTemporaryFile(dir=path.parent, delete=False) as temporary:
        try:
            temporary.write(content)
            temporary.close()
            Path(temporary.name).replace(path)
        finally:
            Path(temporary.name).unlink(missing_ok=True)


def apply(server, root, *, set_motd=False):
    properties = root / 'server.properties'
    if set_motd or server.get('panel_motd'):
        content = properties.read_bytes() if properties.exists() else b''
        # Keep the other settings byte-for-byte, including their encoding.
        name = server['name'].encode('utf-16-be')
        motd = ''.join(
            chr(code) if 33 <= code <= 126 and code != 92 else f'\\u{code:04x}'
            for code in (int.from_bytes(name[i:i + 2], 'big') for i in range(0, len(name), 2))
        ).encode('ascii')
        # Put the panel's value last so it takes precedence over older definitions.
        previous = rb'\n\n# Obaffle multiplayer description\nmotd=[^\n]*\n\Z'
        content = re.sub(previous, b'', content)
        content += b'\n\n# Obaffle multiplayer description\nmotd=' + motd + b'\n'
        write_file(properties, content)
    if server.get('panel_icon'):
        write_file(root / 'server-icon.png', base64.b64decode(server['panel_icon']))

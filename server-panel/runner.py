"""A systemd-owned Minecraft process with a private local console socket."""
import json
import os
import signal
import socket
import subprocess
import sys
import threading
from pathlib import Path


def main():
    definition = json.loads(Path(sys.argv[1]).read_text())
    root = Path(definition['directory']).resolve(strict=True)
    script = root / definition['start_script']
    # Do not split a command string or invoke shell=True. Pack scripts are approved
    # server artifacts and deliberately executed by bash.
    env = os.environ.copy()
    env['ATM10_RESTART'] = 'false'
    if definition.get('java_home'):
        env['JAVA_HOME'] = definition['java_home']
        env['PATH'] = str(Path(env['JAVA_HOME']) / 'bin') + os.pathsep + env['PATH']
        env['ATM10_JAVA'] = str(Path(env['JAVA_HOME']) / 'bin/java')
    process = subprocess.Popen(['/bin/bash', str(script)], cwd=root, env=env,
                               stdin=subprocess.PIPE, text=True, start_new_session=True)
    lock = threading.Lock()
    stopping = threading.Event()

    def send(command):
        with lock:
            if process.poll() is not None:
                raise RuntimeError('Server process has exited')
            process.stdin.write(command + '\n')
            process.stdin.flush()

    def stop(*_):
        if not stopping.is_set():
            stopping.set()
            try:
                send('stop')
            except (OSError, RuntimeError):
                pass

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    path = Path(definition['socket'])
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.unlink(missing_ok=True)
    listener = socket.socket(socket.AF_UNIX)
    listener.bind(str(path))
    os.chmod(path, 0o600)
    listener.listen(4)
    listener.settimeout(1)

    def listen():
        while process.poll() is None:
            try:
                conn, _ = listener.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                conn.settimeout(3)
                try:
                    data = bytearray()
                    while b'\n' not in data and len(data) < 2048:
                        piece = conn.recv(2048 - len(data))
                        if not piece:
                            break
                        data.extend(piece)
                    command = data.decode().strip()
                    if not command or any(ord(c) < 32 for c in command):
                        raise ValueError('Invalid command')
                    send(command)
                    conn.sendall(b'OK: command sent; response appears in console output')
                except (OSError, ValueError, RuntimeError) as exc:
                    try:
                        conn.sendall(str(exc).encode())
                    except OSError:
                        pass

    threading.Thread(target=listen, daemon=True).start()
    code = process.wait()
    listener.close()
    path.unlink(missing_ok=True)
    return code


if __name__ == '__main__':
    sys.exit(main())

"""Track NeoForge preload jobs and estimate coverage from Anvil region headers."""
import os
import re
import struct
import threading
import time
from pathlib import Path

import system


MAX_RADIUS = 512
MESSAGE = re.compile(rb'^\[.*?\] \[Server thread/INFO\] \[net\.minecraft\.server\.MinecraftServer/\]: (.*)')
LOGIN = re.compile(rb'^\[.*?\] \[[^\]]+/INFO\] \[net\.minecraft\.server\.network\.ServerLoginPacketListenerImpl/\]: UUID of player ')
ACTIVE_PHASES = {'starting', 'running', 'unconfirmed', 'pausing'}
START = re.compile(rb'Generating (\d+) chunks, in an area of')
PROGRESS = re.compile(rb'Generation (status|stopped)! (\d+) out of (\d+) chunks generated')
PLAYERS = re.compile(rb'There are (\d+) of a max of \d+ players online')


def saved_chunks(world):
    """Count occupied region slots at each distance from the preload center (0, 0)."""
    rings = [0] * (MAX_RADIUS + 1)
    for path in (world / 'region').glob('r.*.*.mca'):
        match = re.fullmatch(r'r\.(-?\d+)\.(-?\d+)\.mca', path.name)
        if not match:
            continue
        x, z = (int(value) * 32 for value in match.groups())
        if not (-MAX_RADIUS - 31 <= x <= MAX_RADIUS and -MAX_RADIUS - 31 <= z <= MAX_RADIUS):
            continue
        try:
            with path.open('rb') as source:
                header = source.read(4096)
        except FileNotFoundError:
            continue
        if len(header) != 4096:
            continue
        for index, (location,) in enumerate(struct.iter_unpack('>I', header)):
            if (location >> 8) < 2 or not (location & 255):
                continue
            radius = max(abs(x + index % 32), abs(z + index // 32))
            if radius <= MAX_RADIUS:
                rings[radius] += 1
    return rings


class Preload:
    def __init__(self):
        self.lock = threading.Lock()
        self.log_identity = None
        self.offset = 0
        self.phase = 'idle'
        self.total = self.processed = 0
        self.players = None
        self.player_connecting = False
        self.next_poll = self.pending_until = 0
        self.coverage_world = None
        self.coverage_expires = 0
        self.rings = []

    def read_log(self, server):
        path = Path(server['directory']) / 'logs/latest.log'
        try:
            source = path.open('rb')
        except FileNotFoundError:
            self.log_identity = None
            return
        with source:
            stat = os.fstat(source.fileno())
            identity = (stat.st_dev, stat.st_ino)
            if identity != self.log_identity or stat.st_size < self.offset:
                self.log_identity = identity
                self.offset = 0
                self.phase = 'idle'
                self.total = self.processed = 0
                self.players = None
                self.player_connecting = False
                self.pending_until = self.next_poll = 0
            source.seek(self.offset)
            for line in source:
                if not line.endswith(b'\n'):
                    break
                self.offset += len(line)
                match = MESSAGE.match(line)
                if match:
                    self.read_message(match[1])
                elif LOGIN.match(line):
                    self.player_connecting = True

    def read_message(self, message):
        if match := START.match(message):
            if self.phase not in ACTIVE_PHASES:
                self.player_connecting = False
            if self.phase != 'pausing':
                self.phase = 'running'
            self.total, self.processed = int(match[1]), 0
        elif match := PROGRESS.match(message):
            if match[1] == b'stopped':
                self.phase = 'stopped'
                self.coverage_expires = 0
            elif self.phase != 'pausing':
                self.phase = 'running'
            self.processed, self.total = int(match[2]), int(match[3])
        elif message == b'Generation Done!':
            self.phase, self.processed = 'complete', self.total
            self.coverage_expires = 0
        elif message.startswith(b'Generation experienced '):
            self.phase = 'failed'
        elif message.startswith(b'No pregeneration currently running.') and self.phase in {'running', 'starting', 'unconfirmed', 'pausing'}:
            self.phase = 'stopped' if self.phase in {'running', 'pausing'} else 'idle'
            self.coverage_expires = 0
            if self.phase == 'idle':
                self.total = self.processed = 0
        elif match := PLAYERS.match(message):
            self.players = int(match[1])
        elif message.endswith(b' joined the game'):
            self.players = None
            self.player_connecting = True

    def pause_for_players(self, server):
        with self.lock:
            self.read_log(server)
            if not self.player_connecting or self.phase not in ACTIVE_PHASES:
                return
            if self.phase == 'pausing':
                return
            self.request_pause(server)

    def coverage(self, server):
        directory = Path(server['directory']).resolve()
        if directory != self.coverage_world or time.monotonic() >= self.coverage_expires:
            properties = directory / 'server.properties'
            level = 'world'
            if properties.is_file():
                for line in properties.read_text(errors='replace').splitlines():
                    if line.startswith('level-name='):
                        level = line.partition('=')[2].strip() or 'world'
            self.rings = saved_chunks(directory / level)
            self.coverage_world = directory
            self.coverage_expires = time.monotonic() + 15
        return self.rings

    def snapshot(self, server):
        with self.lock:
            self.read_log(server)
            online = server['status'] == 'active'
            now = time.monotonic()
            if self.phase == 'starting' and now >= self.pending_until:
                self.phase = 'unconfirmed'
            active = self.phase in ACTIVE_PHASES
            if online and active and self.phase != 'pausing' and now >= self.next_poll:
                self.next_poll = now + 15
                try:
                    system.console(server, 'neoforge generate status')
                except (OSError, RuntimeError, ValueError):
                    pass
            rings = self.coverage(server)
            saved, covered = 0, None
            options = []
            for radius, count in enumerate(rings):
                saved += count
                total = (radius * 2 + 1) ** 2
                if saved == total:
                    covered = radius
                if radius >= 32 and radius % 32 == 0 and saved < total:
                    options.append({'radius': radius, 'total': total, 'missing': total - saved})
            return dict(phase='stopped' if active and not online else self.phase,
                        pause_delayed=online and self.phase == 'pausing' and now >= self.pending_until,
                        processed=self.processed, total=self.total, covered_radius=covered, options=options)

    def start(self, server, radius):
        if type(radius) is not int or not 32 <= radius <= MAX_RADIUS or radius % 32:
            raise ValueError('Choose one of the available preload sizes.')
        with self.lock:
            self.read_log(server)
            if self.phase in ACTIVE_PHASES:
                raise ValueError('Wait for the current preload to finish or for its status to be confirmed.')
            if sum(self.coverage(server)[:radius + 1]) == (radius * 2 + 1) ** 2:
                raise ValueError('That area already has saved chunks. Choose a larger size.')
            self.players = None
            self.player_connecting = False
            system.console(server, 'list')
            deadline = time.monotonic() + 4
            while self.players is None and time.monotonic() < deadline:
                time.sleep(.1)
                self.read_log(server)
            if self.players != 0 or self.player_connecting:
                raise ValueError('Start preloading when the server is online and empty.')
            system.console(server, f'execute in minecraft:overworld run neoforge generate start 0 64 0 {radius} false')
            self.phase, self.total, self.processed = 'starting', (radius * 2 + 1) ** 2, 0
            self.pending_until = time.monotonic() + 20
            self.next_poll = time.monotonic() + 2

    def pause(self, server):
        with self.lock:
            self.read_log(server)
            if self.phase != 'running':
                raise ValueError('There is no running preload to pause.')
            self.request_pause(server)

    def request_pause(self, server):
        system.console(server, 'neoforge generate stop')
        self.phase = 'pausing'
        now = time.monotonic()
        self.pending_until = now + 20
        self.next_poll = now + 2

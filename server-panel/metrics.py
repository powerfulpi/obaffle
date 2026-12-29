"""Shared dashboard and background observations, serialized by control_lock."""
import os
import re
import subprocess
import time
from pathlib import Path

import system

PLAYERS = re.compile(r'There are (\d{1,9}) of a max of (\d{1,9}) players online')
OVERALL = re.compile(
    r'(?:Overall: |Overall.*?Mean TPS: |TPS from last 1m.*?: \*?)(\d{1,6}(?:[.,]\d{1,6})?)'
)
UNSET = 2**64 - 1
TPS_LIMIT = 18
TPS_DURATION = 5 * 60
QUERY_INTERVAL = 15


def parse_log(data):
    result = {}
    for line in data.splitlines():
        if '[Server thread/INFO]' not in line:
            continue
        message = re.sub(r'§.', '', line.split(']: ', 1)[-1])
        if match := PLAYERS.match(message):
            result.update(players=int(match[1]), capacity=int(match[2]))
        if match := OVERALL.match(message):
            result['tps'] = float(match[1].replace(',', '.'))
    return result


class Metrics:
    def __init__(self, on_low_tps=None):
        self.samples = {}
        self.on_low_tps = on_low_tps

    def observe_tps(self, server, sample, tps, now):
        if tps is None or tps >= TPS_LIMIT:
            sample.pop('low_since', None)
            if tps is not None:
                sample.pop('alerted', None)
            return
        since = sample.setdefault('low_since', now)
        if now - since >= TPS_DURATION and not sample.get('alerted') and self.on_low_tps:
            self.on_low_tps(server, tps)
            sample['alerted'] = True

    def snapshot(self, server, allow_commands, *, background=False):
        key = server['id']
        now = time.monotonic()
        try:
            output = system.run(system.unit_args(server) + [
                'show', server['unit'], '--property=ActiveState,InvocationID,MemoryCurrent,CPUUsageNSec'
            ], timeout=3)
        except (OSError, RuntimeError, subprocess.TimeoutExpired):
            output = ''
        props = dict(line.split('=', 1) for line in output.splitlines() if '=' in line)
        if props.get('ActiveState') != 'active':
            self.samples.pop(key, None)
            return {}
        sample = self.samples.setdefault(key, {})
        if sample.get('run') != props.get('InvocationID'):
            sample.clear()
            sample['run'] = props.get('InvocationID')
        result = {}
        memory = props.get('MemoryCurrent', '')
        if memory.isdigit() and int(memory) < UNSET:
            result['memory'] = int(memory)
        cpu = props.get('CPUUsageNSec', '')
        if cpu.isdigit() and int(cpu) < UNSET:
            previous, start = sample.get('cpu', (0, now))
            elapsed = now - start
            if 1 <= elapsed <= 30 and int(cpu) >= previous:
                sample['percent'] = round((int(cpu) - previous) / 1e7 / elapsed, 1)
            elif elapsed > 30 or int(cpu) < previous:
                sample.pop('percent', None)
            if elapsed >= 1 or 'cpu' not in sample:
                sample['cpu'] = int(cpu), now
            if 'percent' in sample:
                result['cpu'] = sample['percent']

        # Read only output written since our last query. Never wait for a tick.
        if not (server.get('managed') or (server.get('tmux_socket') and server.get('tmux_target'))):
            return result
        if not background:
            sample['viewed'] = now
        if not allow_commands:
            sample.pop('sent', None)
            sample.pop('low_since', None)
            return result
        age = now - sample.get('sent', float('-inf'))
        try:
            with (Path(server['directory']) / 'logs/latest.log').open('rb') as log:
                stat = os.fstat(log.fileno())
                if (age <= 2 * QUERY_INTERVAL and sample.get('inode') == stat.st_ino
                        and stat.st_size >= sample['offset']):
                    log.seek(max(sample['offset'], stat.st_size - 256_000))
                    result.update(parse_log(log.read(256_000).decode(errors='replace')))
        except OSError:
            sample.pop('low_since', None)
            sample.pop('sent', None)
            return result

        # Consume each query once, even if several browsers read the same log.
        if age >= QUERY_INTERVAL:
            self.observe_tps(server, sample, result.get('tps'), now)
            sample.update(sent=now, inode=stat.st_ino, offset=stat.st_size)
            try:
                if now - sample.get('viewed', float('-inf')) <= QUERY_INTERVAL:
                    system.console(server, 'list')
                system.console(server, 'neoforge tps' if server['pack'] == 'atm10' else 'tps')
            except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired):
                sample.pop('inode', None)
                sample.pop('low_since', None)
        return result

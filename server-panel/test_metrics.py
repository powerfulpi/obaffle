import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

from metrics import Metrics, parse_log


class MetricsTest(unittest.TestCase):
    @patch('metrics.system.console')
    @patch('metrics.system.run')
    @patch('metrics.time.monotonic')
    def test_dashboards_share_tps_queries_and_restart_breaks_streak(self, clock, run, console):
        with tempfile.TemporaryDirectory() as directory:
            server = dict(id='custom', unit='mc.service', pack='custom', directory=directory,
                          tmux_socket='mc', tmux_target='mc')
            log = Path(directory) / 'logs/latest.log'
            log.parent.mkdir()
            log.touch()
            alert = Mock()
            metrics = Metrics(on_low_tps=alert)
            for second in range(0, 481, 15):
                run.return_value = 'ActiveState=active\nInvocationID=' + ('a' if second < 240 else 'b')
                clock.return_value = second
                metrics.snapshot(server, True, background=True)
                with log.open('a') as stream:
                    stream.write('[12:00] [Server thread/INFO]: TPS from last 1m, 5m, 15m: 15, 19, 20\n')
                for offset in (1, 5, 10):
                    clock.return_value = second + offset
                    self.assertEqual(metrics.snapshot(server, True)['tps'], 15)
            self.assertEqual(console.call_args_list.count(call(server, 'tps')), 33)
            alert.assert_not_called()

    def test_log_formats(self):
        self.assertEqual(parse_log('[12:00] [Server thread/INFO]: TPS from last 1m, 5m, 15m: *19.9, 20, 20'),
                         {'tps': 19.9})
        self.assertEqual(parse_log('[12:00] [Server thread/INFO]: <Alex> Overall: 20 TPS'), {})

    @patch('metrics.system.console')
    @patch('metrics.system.run')
    @patch('metrics.time.monotonic')
    def test_active_service_samples(self, clock, run, console):
        with tempfile.TemporaryDirectory() as directory:
            server = dict(id='atm10', unit='mc.service', managed=True, pack='atm10', directory=directory)
            log = Path(directory) / 'logs/latest.log'
            log.parent.mkdir()
            prefix = '[12:00] [Server thread/INFO] [net.minecraft.server.MinecraftServer/]: '
            log.write_text(prefix + 'Overall: 1.0 TPS (1000 ms/tick)\n')
            metrics = Metrics()
            clock.return_value = 100
            props = 'ActiveState=active\nInvocationID=abc\nMemoryCurrent=1024\nCPUUsageNSec='
            run.return_value = props + '1000000000'
            self.assertEqual(metrics.snapshot(server, True), {'memory': 1024})
            self.assertEqual(console.call_args_list, [call(server, 'list'), call(server, 'neoforge tps')])
            with log.open('a') as stream:
                stream.write(prefix + 'There are 0 of a max of 20 players online: \n')
                stream.write(prefix + 'Overall: 19.875 TPS (50.31 ms/tick)\n')
            clock.return_value = 105
            run.return_value = props + '8500000000'
            self.assertEqual(metrics.snapshot(server, True),
                             dict(cpu=150, memory=1024, players=0, capacity=20, tps=19.875))
            self.assertEqual(console.call_count, 2)
            clock.return_value = 140
            self.assertEqual(metrics.snapshot(server, False), {'memory': 1024})
            self.assertEqual(console.call_count, 2)
            run.return_value = props.replace('abc', 'def') + '9900000000'
            clock.return_value = 145
            self.assertEqual(metrics.snapshot(server, True), {'memory': 1024})
            run.return_value = 'ActiveState=inactive'
            self.assertEqual(metrics.snapshot(server, True), {})

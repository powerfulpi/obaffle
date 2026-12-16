import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest import mock


SPEC = importlib.util.spec_from_file_location("process_watch", Path(__file__).with_name("process-watch.py"))
WATCH = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(WATCH)


class WatchTransitionsTest(unittest.TestCase):
    def test_down_recovery_and_failed_delivery_retry(self):
        target = {"kind": "service", "scope": "user", "value": "example.service", "name": "Example"}
        settings = {"ntfy_url": "https://example.invalid/topic", "targets": [target]}
        with tempfile.TemporaryDirectory() as directory:
            with mock.patch.object(WATCH, "STATE", Path(directory) / "state.json"):
                state = {}
                with mock.patch.object(WATCH, "target_status", side_effect=["up", "down", "down", "down", "up"]):
                    with mock.patch.object(WATCH, "notify", side_effect=[OSError("network down"), None, None]) as send:
                        WATCH.check_once(settings, state)
                        WATCH.check_once(settings, state)
                        self.assertEqual(send.call_count, 0)
                        WATCH.check_once(settings, state)
                        self.assertEqual(state[WATCH.target_id(target)]["status"], "up")
                        WATCH.check_once(settings, state)
                        self.assertEqual(state[WATCH.target_id(target)]["status"], "down")
                        WATCH.check_once(settings, state)
                        self.assertEqual(state[WATCH.target_id(target)]["status"], "up")
                        self.assertEqual([call.args[2] for call in send.call_args_list], ["down", "down", "up"])
                self.assertEqual(WATCH.load_json(WATCH.STATE, {}), state)


if __name__ == "__main__":
    unittest.main()

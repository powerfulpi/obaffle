import curses
import shutil
import struct
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).parent))
import disc_burner as app


class AudioTests(unittest.TestCase):
    def setUp(self):
        self.gui = app.App.__new__(app.App)
        self.gui.screen = Mock()
        self.gui.draw = Mock()
        self.gui.verify_audio = Mock()
        self.gui.focus = self.gui.queue_index = 0
        self.gui.items = [app.Item(Path(name), name) for name in ("a", "b", "c")]

    def test_reorder_follows_selection_and_stops_at_ends(self):
        self.gui.screen.getch.side_effect = [
            ord("]"), 9, curses.KEY_DOWN, ord("]"), ord("]"), ord("["), ord("["), ord("["), ord("q")
        ]
        self.gui.main()
        self.assertEqual([item.name for item in self.gui.items], ["b", "a", "c"])
        self.assertEqual(self.gui.queue_index, 0)

    def test_reject_folder_before_drive_selection(self):
        self.gui.items = [app.Item(Path.cwd(), "folder")]
        self.gui.select_drive = Mock()
        self.gui.burn_audio()
        self.gui.select_drive.assert_not_called()
        self.assertIn("Track 1", self.gui.message)

    @unittest.skipUnless(shutil.which("ffmpeg"), "requires FFmpeg")
    @patch.object(app.audio, "wodim_path", return_value="wodim")
    @patch.object(app.audio, "blank_disc_capacity", return_value=600)
    def test_intersample_peaks_and_correction_notice(self, capacity, wodim):
        with tempfile.TemporaryDirectory() as directory:
            self.gui.items = []
            # The second signal exceeds full scale only between samples.
            for name, amplitude in [("Safe.wav", 10000), ("Hot.wav", 28000)]:
                source = Path(directory) / name
                pattern = struct.pack("<8h", *([amplitude] * 4 + [-amplitude] * 4))
                with wave.open(str(source), "wb") as track:
                    track.setparams((2, 2, 44100, 0, "NONE", ""))
                    track.writeframes(pattern * 44100)
                self.gui.add(source)

            def check_before_confirmation(prompt):
                self.gui.show_log.assert_called_once()
                lines, title = self.gui.show_log.call_args.args
                self.assertIn("PEAK PROTECTION", title)
                self.assertEqual(len(lines), 1)
                self.assertRegex(lines[0], r"02\. Reduced by [1-9]\.\d dB  Hot.wav")
                self.assertIn("1 of 2", self.gui.message)
                return "BURN"

            def inspect_image(command, title, *, cwd):
                with wave.open(str(cwd / "disc.wav")) as disc:
                    self.assertIn("speed=16", command)
                    self.assertEqual(disc.getnframes(), 8 * 44100)
                    self.assertEqual(struct.unpack("<h", disc.readframes(1)[:2])[0], 10000)
                    disc.setpos(4 * 44100)
                    sample = struct.unpack("<h", disc.readframes(1)[:2])[0]
                    self.assertTrue(0 < sample < 22000)
                return True

            self.gui.select_drive = Mock(return_value="/dev/sr7")
            self.gui.show_log = Mock()
            self.gui.prompt = lambda prompt: "16" if prompt.startswith("Speed") else check_before_confirmation(prompt)
            self.gui.run_process = Mock(side_effect=inspect_image)
            self.gui.burn_audio()
            self.gui.run_process.assert_called_once()

    @unittest.skipUnless(shutil.which("ffmpeg"), "requires FFmpeg")
    @patch.object(app.audio, "wodim_path", return_value="wodim")
    @patch.object(app.audio, "blank_disc_capacity", return_value=600)
    def test_audio_order_confirmation_and_capacity(self, capacity, wodim):
        with tempfile.TemporaryDirectory() as directory:
            self.gui.items = []
            for name in ("First.wav", "Second.wav"):
                source = Path(directory) / f"storage-{len(self.gui.items)}"
                with wave.open(str(source), "wb") as track:
                    track.setparams((1, 2, 44100, 0, "NONE", ""))
                    track.writeframes(bytes(44100 * 4 * 2))
                link = Path(directory) / name
                link.symlink_to(source)
                self.gui.add(link)
                self.assertEqual(self.gui.items[-1], app.Item(source, name))

            def inspect_image(command, title, *, cwd):
                self.assertIn("dev=/dev/sr7", command)
                self.assertIn("fs=2m", command)
                cue = (cwd / "disc.cue").read_text()
                self.assertLess(cue.index('TITLE "Second"'), cue.index('TITLE "First"'))
                self.assertIn("INDEX 01 00:04:00", cue)
                return True

            self.gui.select_drive = Mock(return_value="/dev/sr7")
            self.gui.run_process = Mock(side_effect=inspect_image)

            def cancel(prompt):
                if prompt.startswith("Speed"):
                    return ""
                self.assertIn("no correction needed", self.gui.message)
                return None

            self.gui.prompt = Mock(side_effect=cancel)
            self.gui.screen.getch.side_effect = [9, ord("]"), ord("A"), ord("q")]
            self.gui.main()
            self.gui.run_process.assert_not_called()
            self.assertIn("0:08", self.gui.prompt.call_args.args[0])
            self.gui.draw.assert_called()
            self.gui.prompt.side_effect = ["", "BURN", "", "BURN"]
            self.gui.burn_audio()
            self.gui.run_process.assert_called_once()
            self.gui.verify_audio.assert_called_once()
            self.assertEqual(capacity.call_count, 3)
            capacity.side_effect = [600, 599]
            self.gui.show_log = Mock()
            self.gui.burn_audio()
            self.gui.run_process.assert_called_once()
            self.assertIn("capacity", self.gui.message)

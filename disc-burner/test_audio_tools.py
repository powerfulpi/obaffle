import json
import random
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).parent))
import audio_tools as tools
import disc_burner as app


class AudioToolsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.starts = [0, 4 * tools.RATE, 8 * tools.RATE]
        self.pcm = random.Random(42).randbytes(self.starts[-1] * 4)
        self.image = self.work / "disc.wav"
        self.raw = self.work / "readback.pcm"
        with wave.open(str(self.image), "wb") as wav:
            wav.setparams((2, 2, 44100, 0, "NONE", ""))
            wav.writeframes(self.pcm)

    def test_track_preview_from_timestamp_and_no_overwrite(self):
        out = self.work / "clip.wav"
        tools.preview(self.image, self.starts, 2, tools.timestamp("0:01"), out)
        with wave.open(str(out)) as wav:
            self.assertEqual(wav.readframes(wav.getnframes()), self.pcm[5 * tools.RATE * 4:])
        with self.assertRaises(FileExistsError):
            tools.preview(self.image, self.starts, 1, 0, out)
        for track, seconds in [(0, 0), (3, 0), (1, 4)]:
            with self.assertRaises(ValueError):
                tools.preview(self.image, self.starts, track, seconds, out)

    def test_drive_offset_and_repeatable_glitch(self):
        for shift in (48, -48):
            shifted = (bytes(shift) + self.pcm[:-shift] if shift > 0
                       else self.pcm[-shift:] + bytes(-shift))
            self.raw.write_bytes(shifted)
            self.assertIn("12 unchecked", tools.compare(self.image, self.raw, self.starts))
            index = 5 * tools.RATE * 4 + shift
            corrupt = bytearray(shifted)
            corrupt[index] ^= 1
            self.raw.write_bytes(corrupt)
            with self.assertRaisesRegex(ValueError, "Track 02 at 0:01.000"):
                tools.compare(self.image, self.raw, self.starts)

    @patch.object(tools.subprocess, "run")
    def test_verify_checks_layout_and_read_length(self, probe):
        tracks = [{"start_time": 0, "end_time": 4}, {"start_time": 4, "end_time": 8}]
        probe.return_value = Mock(returncode=0, stdout=json.dumps({"chapters": tracks}))

        def read(command):
            self.assertIn("libcdio", command)
            self.assertIn("/dev/sr7", command)
            self.raw.write_bytes(self.pcm)
            return True

        self.assertIn("all audio samples match", tools.verify("/dev/sr7", self.work, self.starts, read))
        self.raw.write_bytes(self.pcm[:-4])
        with self.assertRaisesRegex(ValueError, "Length mismatch"):
            tools.compare(self.image, self.raw, self.starts)
        with self.assertRaisesRegex(ValueError, "cancelled"):
            tools.verify("/dev/sr7", self.work, self.starts, lambda cmd: False)
        with self.assertRaisesRegex(ValueError, "timing differs"):
            tools.verify("/dev/sr7", self.work, [0, 123, self.starts[-1]], read)

    @patch.object(tools, "verify", side_effect=ValueError("Track 02 differs"))
    def test_finalization_distinct_from_failed_verification(self, verify):
        gui = app.App.__new__(app.App)
        gui.draw = gui.show_log = Mock()
        gui.verify_audio("/dev/sr7", self.work, self.starts, True)
        self.assertIn("CD finalized", gui.message)
        self.assertIn("Not verified", gui.message)
        self.assertIn("Track 02 differs", gui.message)

"""No downloads, real user files or notifications are needed for these tests."""

import json
import unittest
import wave
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import guard
import media_scan
import review_flags


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        for key, val in [
            ("ROOT", root / "raw"),
            ("PRIVATE", root / "private"),
            ("APPROVED", root / "approved"),
        ]:
            self.enterContext(patch.object(guard, key, val))
        # No panel subprocess, even for a rejection or a scanner outage.
        run = guard.subprocess.run

        def file_only(args, **kwargs):
            self.assertEqual(args[0], "file")
            return run(args, **kwargs)

        self.enterContext(patch("guard.subprocess.run", side_effect=file_only))
        for name in ("quarantine", "reports", "work"):
            (guard.PRIVATE / name).mkdir(parents=True)
        self.file = guard.ROOT / "usenet/complete/music/sample.wav"
        self.file.parent.mkdir(parents=True)
        self.output = guard.APPROVED / self.file.relative_to(guard.ROOT)
        with wave.open(str(self.file), "wb") as f:
            f.setparams((1, 2, 8000, 0, "NONE", ""))
            f.writeframes(bytes(2048))

    def run_guard(self):
        guard.process("sabnzbd", "fixture", "/data/usenet/complete/music/sample.wav")

    def test_pass(self):
        with patch.object(media_scan, "scan_chunk") as scan:
            self.run_guard()
            self.run_guard()
            scan.assert_called_once()
        self.assertEqual(self.file.read_bytes(), self.output.read_bytes())
        self.assertFalse(self.file.samefile(self.output))

    def test_outage(self):
        with (
            patch.object(media_scan, "scan_chunk", side_effect=OSError),
            self.assertRaises(OSError),
        ):
            self.run_guard()
        self.assertFalse(self.output.exists())
        self.assertFalse(list((guard.PRIVATE / "reports").iterdir()))
        self.assertEqual(review_flags.check(guard.PRIVATE), [])

    def test_review_only_reports_new_blocks(self):
        with patch.object(media_scan, "scan_chunk"):
            self.run_guard()
            self.assertEqual(review_flags.check(guard.PRIVATE), [])
            source = self.file.parent / "movie"
            source.mkdir()
            (source / "Korean.smi").write_text("subtitle fixture")
            guard.process("sabnzbd", "movie", "/data/usenet/complete/music/movie")
        alert, = review_flags.check(guard.PRIVATE)
        self.assertEqual(alert["item"], "movie")
        self.assertEqual(alert["file"], "Korean.smi")
        self.assertEqual(alert["reason"], "unrecognized file type")
        self.assertEqual(alert["isolation"], "quarantined")
        self.assertNotIn("/data/", json.dumps(alert))
        report = guard.PRIVATE / "reports" / (alert["id"] + ".json")
        original = report.read_bytes()
        review_flags.check(guard.PRIVATE, [alert["id"]])
        self.assertEqual(review_flags.check(guard.PRIVATE), [])
        self.assertEqual(report.read_bytes(), original)
        changed = json.loads(original)
        changed["time"] += 10
        changed["pending"] = True
        guard.record(report, changed)
        self.assertEqual(review_flags.check(guard.PRIVATE)[0]["isolation"], "pending")

    def test_blocked(self):
        self.file.write_bytes(b"MZ harmless fixture")
        self.run_guard()
        self.assertFalse(self.output.exists())
        self.assertTrue(self.file.exists())
        report = json.loads(next((guard.PRIVATE / "reports").glob("*.json")).read_text())
        self.assertEqual(report["status"], "blocked")
        self.assertTrue(report["quarantined"])
        self.assertFalse(report["pending"])
        self.assertNotIn("alerted", report)
        self.assertEqual(report["flagged_file"], self.file.name)
        self.assertEqual(
            next((guard.PRIVATE / "quarantine").glob("*/item")).read_bytes(),
            self.file.read_bytes(),
        )

    def test_traversal(self):
        for path in [
            "/etc/passwd",
            "/data/torrents/../media",
            "/data/torrents",
            "/data/torrents/movies",
        ]:
            with self.assertRaises(guard.Unsafe):
                guard.source_path("qbittorrent", path)

    def test_partial_release(self):
        self.file.with_name("bad.PS1").write_text("fixture")
        with patch.object(media_scan, "scan_chunk"), self.assertRaises(guard.Unsafe):
            guard.publish(self.file.parent, self.output.parent)
        self.assertFalse(self.output.parent.exists())

    def test_retry_after_quarantine_failure(self):
        self.file.write_bytes(b"MZ harmless fixture")
        with patch.object(guard, "hold", side_effect=OSError), self.assertRaises(OSError):
            self.run_guard()
        self.run_guard()
        self.assertFalse(self.output.exists())
        self.assertTrue(list((guard.PRIVATE / "quarantine").glob("*/item")))

    def test_link(self):
        self.file.with_name("link.wav").symlink_to(self.file)
        with self.assertRaises(guard.Unsafe):
            guard.inventory(self.file.parent)

    def test_late_detection(self):
        with (
            patch.object(media_scan, "WINDOW", 1024),
            patch.object(media_scan, "OVERLAP", 100),
            patch.object(
                media_scan, "scan_chunk", side_effect=[None, guard.Unsafe("test"), None]
            ),
        ):
            self.run_guard()
        self.assertFalse(self.output.exists())
        self.assertTrue(list((guard.PRIVATE / "quarantine").glob("*/item")))


if __name__ == "__main__":
    unittest.main()

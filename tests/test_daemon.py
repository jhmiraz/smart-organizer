"""Run: .venv/bin/python -m unittest discover tests"""
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path

from smart_organizer.daemon import watch

INTERVAL = 0.2
DATA = b"x" * 5000


class WatcherTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()  # under /tmp: inotify may not fire on /mnt mounts
        self.dir = Path(self._tmp.name).resolve()
        self.ready = []  # (path, size at report time)
        self.lock = threading.Lock()

        def on_ready(p):
            with self.lock:
                self.ready.append((p, p.stat().st_size))

        self.observer = watch([self.dir], on_ready, INTERVAL)
        time.sleep(0.1)

    def tearDown(self):
        self.observer.stop()
        self.observer.join()
        self._tmp.cleanup()

    def settle(self, expected, timeout=5):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and len(self.ready) < expected:
            time.sleep(0.05)
        time.sleep(INTERVAL * 4)  # catch duplicates arriving late
        return self.ready

    def slow_write(self, path, chunks=4):
        with open(path, "wb") as f:
            for _ in range(chunks):
                f.write(DATA)
                f.flush()
                time.sleep(INTERVAL * 0.6)

    def test_chrome_pattern(self):
        self.slow_write(self.dir / "Unconfirmed 123.crdownload")
        os.rename(self.dir / "Unconfirmed 123.crdownload", self.dir / "report.pdf.crdownload")
        os.rename(self.dir / "report.pdf.crdownload", self.dir / "report.pdf")
        self.assertEqual(self.settle(1), [(self.dir / "report.pdf", len(DATA) * 4)])

    def test_firefox_pattern(self):
        final = self.dir / "bill.pdf"
        final.touch()  # empty placeholder next to the .part
        part = self.dir / "bill.pdf.part"
        self.slow_write(part, chunks=8)  # longer than the stability interval
        os.replace(part, final)
        self.assertEqual(self.settle(1), [(final, len(DATA) * 8)])

    def test_move_in_from_elsewhere(self):
        with tempfile.TemporaryDirectory() as other:
            src = Path(other) / "photo.png"
            src.write_bytes(DATA)
            os.rename(src, self.dir / "photo.png")
        self.assertEqual(self.settle(1), [(self.dir / "photo.png", len(DATA))])

    def test_subfolder_ignored(self):
        (self.dir / "Bills").mkdir()
        (self.dir / "Bills" / "done.pdf").write_bytes(DATA)
        os.rename(self.dir / "Bills" / "done.pdf", self.dir / "Bills" / "renamed.pdf")
        self.assertEqual(self.settle(0), [])

    def test_hidden_and_temp_ignored(self):
        for name in [".goutputstream-ABC", ".~lock.doc.odt#", "~$report.docx", "x.tmp", "y.part"]:
            (self.dir / name).write_bytes(DATA)
        self.assertEqual(self.settle(0), [])


if __name__ == "__main__":
    unittest.main()

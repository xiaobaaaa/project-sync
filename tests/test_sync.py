"""Run against temporary local directories. No credentials, live mounts or user state."""
import importlib
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "app"), str(ROOT / "tools")]
import routing
import setup as bootstrap


class Profile(unittest.TestCase):
    def test_bad_paths(self):
        for name in ("", "../file", ".hidden/keys", "dir/../file", "a//b", "/abs"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                routing.relative(name)

    def test_configuration(self):
        cfg = json.loads((ROOT / "config.example.json").read_text())
        routing.validate_profile(cfg)
        cfg["mapping"]["Desktop/project/notes/archive"] = "private/another"
        with self.assertRaises(ValueError):
            routing.validate_profile(cfg)

    def test_destination_collision(self):
        cfg = json.loads((ROOT / "config.example.json").read_text())
        cfg["mapping"]["Documents/second"] = "Private/Notes"
        with self.assertRaises(ValueError):
            routing.validate_profile(cfg)


class Sync(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name).resolve()
        state = home / "state"
        self.key = "Desktop/project/notes"
        self.src = home / self.key
        self.src.mkdir(parents=True)
        volume = home / "volume"
        self.dst = volume / "test-workspace"
        self.dst.mkdir(parents=True)
        self.local = self.src / "sample.txt"
        self.remote = self.dst / "private/notes/sample.txt"
        self.rel = self.key + "/sample.txt"
        self.dbpath = state / "files.sqlite"
        for module in (routing, bootstrap):
            for name, value in (("H", home), ("R", state), ("validate_profile", lambda cfg: volume),
                                ("mount_source", lambda path: "//test/share")):
                ctx = patch.object(module, name, value)
                ctx.start()
                self.addCleanup(ctx.stop)
        settings = bootstrap.prepare(dict(mount=str(volume), destination=self.dst.name,
                                           mapping={self.key: "private/notes"}))
        bootstrap.initialize(settings)
        for module in ("agent", "worker"):
            sys.modules.pop(module, None)
        self.a = importlib.import_module("agent")
        self.worker = importlib.import_module("worker")
        self.assertEqual(self.a.N, self.dst)
        self.assertEqual(self.a.H, home)
        self.assertEqual(self.a.R, state)
        # The scanner reads the macOS mount table. This fixture has no nested mounts.
        ctx = patch.object(self.a.sp, "check_output", return_value="")
        ctx.start()
        self.addCleanup(ctx.stop)
        self.open()
        self.addCleanup(lambda: self.db.close())

    def open(self):
        self.db = sqlite3.connect(self.dbpath)
        self.w = self.worker.Worker(self.db)
        self.e = self.w.e
        self.w.scan(self.key)

    def restart(self):
        self.db.close()
        self.open()

    def write(self, data):
        self.local.write_bytes(data)
        self.w.scan(self.key)
        self.assertIn(self.rel, self.e.pending)

    def initial(self):
        self.write(b"first")
        self.assertEqual(self.e.process(self.rel), "created")

    def interrupt(self, point):
        def stop(step, path):
            if step == point:
                raise ConnectionResetError(step)
        self.e.point = stop
        with self.assertRaises(ConnectionResetError):
            self.e.process(self.rel)

    def test_restart_and_resume(self):
        self.initial()
        new = b"n" * (1024 * 1024 + 9)
        self.write(new)
        self.interrupt("new-block")
        self.assertEqual(self.remote.read_bytes(), b"first")
        self.restart()
        self.e.process(self.rel)
        self.assertEqual(self.remote.read_bytes(), new)
        history = list(self.a.M.glob("version-*/sample.txt"))
        self.assertEqual([f.read_bytes() for f in history], [b"first"])
        self.assertIn("prefix-verified", (self.a.R / "events.jsonl").read_text())

    def test_latest_input_before_retry(self):
        self.initial()
        self.write(b"intermediate")
        self.interrupt("new-staged")
        self.write(b"changed after interruption")
        self.restart()
        self.e.process(self.rel)
        self.assertEqual(self.remote.read_bytes(), self.local.read_bytes())

    def test_lost_receipt(self):
        self.initial()
        self.write(b"second")
        self.interrupt("published")
        self.restart()
        self.e.process(self.rel)
        self.assertEqual(self.e.recovered, 1)
        self.assertEqual(len(list(self.a.M.glob("version-*"))), 1)
        self.assertFalse(self.e.pending)

    def test_corrupt_staging(self):
        self.initial()
        self.write(b"new data")
        def break_stage(step, path):
            if step == "new-staged":
                path.write_bytes(b"damaged!")
        self.e.point = break_stage
        self.w.process_one(self.rel)
        self.assertIn(self.rel, self.w.held)
        self.assertEqual(self.remote.read_bytes(), b"first")
        self.restart()
        self.e.process(self.rel)
        self.assertEqual(self.remote.read_bytes(), b"new data")

    def test_conflict(self):
        self.initial()
        self.write(b"my edit")
        self.remote.write_bytes(b"their edit")
        self.assertEqual(self.e.process(self.rel), "conflict")
        self.assertEqual(self.remote.read_bytes(), b"their edit")
        conflict = self.db.execute("SELECT remote FROM files").fetchone()[0]
        self.assertEqual((self.dst / conflict).read_bytes(), b"my edit")

    def test_local_deletion(self):
        self.initial()
        self.local.unlink()
        self.w.scan(self.key)
        self.assertFalse(self.e.pending)
        self.assertEqual(self.remote.read_bytes(), b"first")

    def test_wrong_marker(self):
        self.initial()
        self.write(b"do not publish")
        (self.a.M / "sync.id").write_text("wrong")
        self.w.process_one(self.rel)
        self.assertIn(self.rel, self.w.held)
        self.assertEqual(self.remote.read_bytes(), b"first")

    def test_not_online(self):
        self.write(b"new")
        with patch.object(self.a, "mount_source", return_value=None):
            self.w.tick()
            self.assertEqual(json.loads((self.a.R / "status.json").read_text())["mode"], "离线待传")
        self.restart()
        self.e.process(self.rel)
        self.assertEqual(self.remote.read_bytes(), b"new")

    def test_excludes(self):
        (self.src / ".env").write_text("ignored")
        (self.src / "part.tmp").write_text("ignored")
        (self.src / "link").symlink_to(self.dbpath)
        self.assertFalse(self.a.inspect(self.key))


if __name__ == "__main__":
    unittest.main(verbosity=2)

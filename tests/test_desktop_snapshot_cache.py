import hashlib
import json
import multiprocessing
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "manager"))
import desktop_snapshot_cache as cache_module
from desktop_numbering import validate_snapshot
from desktop_snapshot_cache import shared_snapshot


class SharedSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.home = self.root / "codex"
        self.home.mkdir()
        self.state = self.home / ".codex-global-state.json"
        self.state.write_text('{"local-projects":{},"electron-ui":1}')
        self.auth = self.home / "auth.json"
        self.auth.write_text('{"tokens":"private-account-one"}')
        self.policy = self.root / "policy.json"
        self.policy.write_text('{"version":1}')
        self.bun, self.exporter = self.root / "bun", self.root / "exporter.ts"
        self.bun.write_text("binary")
        self.exporter.write_text("exporter")
        self.cache = self.root / "cache/snapshot.json"
        self.load = Mock(side_effect=self.snapshot)

    def snapshot(self):
        return {"version": 1, "codexHome": str(self.home), "nativeCount": 0, "entries": [],
                "policyDigest": hashlib.sha256(self.policy.read_bytes()).hexdigest()}

    def read(self, load=None):
        return shared_snapshot(self.cache, self.bun, self.exporter, self.home, self.policy,
                               self.load if load is None else load, validate_snapshot)

    def test_reuse_is_private_and_does_not_refresh_expiry_or_write_files(self):
        with patch.object(cache_module.time, "monotonic", return_value=100):
            first = self.read()
        before = self.cache.stat()
        with patch.object(cache_module.time, "monotonic", return_value=114.9):
            self.assertEqual(self.read(), first)
        self.assertEqual(self.load.call_count, 1)
        self.assertEqual(before.st_mtime_ns, self.cache.stat().st_mtime_ns)
        self.assertEqual(before.st_mode & 0o777, 0o600)
        self.assertNotIn("private-account", self.cache.read_text())
        with patch.object(cache_module.time, "monotonic", return_value=115):
            self.read()
        self.assertEqual(self.load.call_count, 2)

    def test_each_policy_account_membership_or_runtime_change_bypasses_cache(self):
        self.read()
        for target, value in ((self.policy, '{"version":2}'), (self.auth, '{"tokens":"another-account"}'),
                              (self.state, '{"local-projects":{"new":{}}}'),
                              (self.exporter, "new exporter"), (self.bun, "new binary"),
                              (self.root / "runtime.json", '{"runtime":"new"}')):
            with self.subTest(target=target.name):
                count = self.load.call_count
                target.write_text(value)
                self.read()
                self.assertEqual(self.load.call_count, count + 1)

    def test_transient_ui_changes_do_not_restart_cli_export(self):
        self.read()
        self.state.write_text('{"local-projects":{},"electron-ui":2}')
        self.read()
        self.assertEqual(self.load.call_count, 1)

    def test_cache_cannot_cross_homes(self):
        self.read()
        other = self.root / "other-home"
        other.mkdir()
        (other / ".codex-global-state.json").write_bytes(self.state.read_bytes())
        (other / "auth.json").write_bytes(self.auth.read_bytes())
        self.home = other
        self.assertEqual(self.read()["codexHome"], str(other))
        self.assertEqual(self.load.call_count, 2)

    def test_failed_refresh_does_not_revalidate_or_return_old_snapshot(self):
        with patch.object(cache_module.time, "monotonic", return_value=100):
            self.read()
        before = self.cache.read_bytes()
        failure = Mock(side_effect=RuntimeError("export unavailable"))
        with patch.object(cache_module.time, "monotonic", return_value=116):
            with self.assertRaisesRegex(RuntimeError, "export unavailable"):
                self.read(failure)
        self.assertEqual(self.cache.read_bytes(), before)

    def test_new_conversation_is_loaded_after_the_short_reuse_window(self):
        with patch.object(cache_module.time, "monotonic", return_value=100):
            self.read()
        updated = self.snapshot()
        updated["nativeCount"] = 1
        updated["entries"] = [{"threadId": "11111111-1111-4111-8111-111111111111", "number": 1,
                               "title": "1. New conversation", "cwd": "/workspace",
                               "projectId": "project", "origin": "codex"}]
        self.load.side_effect = None
        self.load.return_value = updated
        with patch.object(cache_module.time, "monotonic", return_value=114):
            self.assertEqual(self.read()["entries"], [])
        with patch.object(cache_module.time, "monotonic", return_value=115):
            self.assertEqual(self.read(), updated)

    def test_policy_change_during_cache_read_rejects_the_cached_result(self):
        self.read()
        original_key = cache_module._key
        calls = 0

        def key(*arguments):
            nonlocal calls
            calls += 1
            if calls == 2:
                self.policy.write_text('{"version":2}')
            return original_key(*arguments)

        with patch.object(cache_module, "_key", side_effect=key):
            with self.assertRaisesRegex(ValueError, "inputs changed while reading"):
                self.read()

    def test_changed_inputs_during_export_are_not_published(self):
        def unstable():
            snapshot = self.snapshot()
            self.auth.write_text('{"tokens":"changed-during-export"}')
            return snapshot
        with self.assertRaisesRegex(ValueError, "inputs changed during export"):
            self.read(unstable)
        self.assertFalse(self.cache.exists())

    def test_corrupt_invalid_or_public_cache_is_rebuilt(self):
        self.read()
        for kind in ("malformed", "invalid", "public", "future"):
            with self.subTest(kind=kind):
                count = self.load.call_count
                value = json.loads(self.cache.read_text())
                if kind == "malformed":
                    self.cache.write_text("broken")
                elif kind == "invalid":
                    value["snapshot"]["nativeCount"] = 1
                    self.cache.write_text(json.dumps(value))
                elif kind == "future":
                    value["started"] = time.monotonic() + 100
                    self.cache.write_text(json.dumps(value))
                else:
                    self.cache.chmod(0o644)
                self.read()
                self.assertEqual(self.load.call_count, count + 1)
                self.assertEqual(self.cache.stat().st_mode & 0o777, 0o600)

    def test_symlink_cache_is_replaced_without_touching_target(self):
        self.cache.parent.mkdir()
        original = self.root / "preserved.json"
        original.write_text("do not modify")
        self.cache.symlink_to(original)
        self.read()
        self.assertFalse(self.cache.is_symlink())
        self.assertEqual(original.read_text(), "do not modify")

    def test_two_processes_export_only_once(self):
        context = multiprocessing.get_context("fork")
        barrier = context.Barrier(2)
        count = context.Value("i", 0)
        output = context.Queue()

        def worker():
            def load():
                with count.get_lock():
                    count.value += 1
                time.sleep(0.1)
                return self.snapshot()
            barrier.wait(timeout=5)
            output.put(self.read(load))

        workers = [context.Process(target=worker) for _ in range(2)]
        try:
            for worker in workers:
                worker.start()
            for _ in workers:
                self.assertEqual(output.get(timeout=5), self.snapshot())
            for worker in workers:
                worker.join(timeout=5)
                self.assertEqual(worker.exitcode, 0)
            self.assertEqual(count.value, 1)
        finally:
            for worker in workers:
                if worker.is_alive():
                    worker.terminate()
                worker.join(timeout=5)
            output.close()


if __name__ == "__main__":
    unittest.main()

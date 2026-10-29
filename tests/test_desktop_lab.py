import hashlib
import json
import struct
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "manager"))
from desktop_lab import Asar, HOOK, HOOK_PATCH, SELECTOR, SELECTOR_PATCH, SORT, SORT_PATCH, patch_lab, patch_primary


class DesktopLabTests(unittest.TestCase):
    def test_version_and_anchor_guards(self):
        text = SELECTOR + HOOK + SORT
        changed = patch_primary(text)
        for expected in (HOOK_PATCH, SELECTOR_PATCH, SORT_PATCH):
            self.assertIn(expected, changed)
        for value in (text + SELECTOR, text.replace(HOOK, "changed"), changed):
            with self.assertRaises(ValueError):
                patch_primary(value)

    def test_production_path_without_marker_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ValueError):
                patch_lab(Path(directory))

    def test_asar_repack_preserves_unmodified_members_and_integrity(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            body = b"firstsecond"
            header = {"files": {"a": {"offset": "0", "size": 5}, "b": {"offset": "5", "size": 6}}}
            encoded = json.dumps(header).encode()
            payload = struct.pack("<I", len(encoded)) + encoded
            payload += b"\0" * (-len(payload) % 4)
            pickle = struct.pack("<I", len(payload)) + payload
            source = folder / "old.asar"
            source.write_bytes(struct.pack("<II", 4, len(pickle)) + pickle + body)
            target = folder / "new.asar"
            Asar(source).rewrite(target, {"a": b"longer first", "sub/new": b"new file"})
            result = Asar(target)
            self.assertEqual(result.read("a"), b"longer first")
            self.assertEqual(result.read("b"), b"second")
            self.assertEqual(result.read("sub/new"), b"new file")
            for name in ("a", "sub/new"):
                self.assertEqual(result.entry(name)["integrity"]["hash"], hashlib.sha256(result.read(name)).hexdigest())


if __name__ == "__main__":
    unittest.main()

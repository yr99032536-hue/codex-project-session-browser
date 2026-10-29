import base64
import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "manager"))
import desktop_app_manager as manager
from desktop_deployment import discover_recipe
from desktop_lab import HOOK, LOADED, SELECTOR, SORT
from desktop_renderer_index import account_scope, relevant_state


class FakeArchive:
    def __init__(self, compatible=True):
        self.primary = "webview/assets/app-primary-newhash.js"
        self.main = ".vite/build/main-newhash.js"
        self.header = {"files": {"webview": {"files": {"assets": {"files": {"app-primary-newhash.js": {}}}}},
                                 ".vite": {"files": {"build": {"files": {"main-newhash.js": {}}}}}}}
        self.contents = {self.primary: (SELECTOR + HOOK + (SORT if compatible else "changed")).encode(), self.main: LOADED.encode()}

    def read(self, member):
        return self.contents[member]


class DesktopAppDeploymentTests(unittest.TestCase):
    def test_compatible_asset_hash_change_is_discovered_without_fixed_filenames(self):
        archive = FakeArchive()
        self.assertEqual(discover_recipe(archive), (archive.primary, archive.main))
        with self.assertRaises(ValueError):
            discover_recipe(FakeArchive(False))

    def test_a_host_only_package_update_invalidates_the_old_patched_runtime(self):
        with tempfile.TemporaryDirectory() as temporary:
            root, source = Path(temporary) / "managed", Path(temporary) / "official"
            app = root / "runtimes/current/app"
            for directory in (source / "resources", app / "resources"):
                directory.mkdir(parents=True)
            for name in ("resources/app.asar", "ChatGPT", "resources/codex", "resources/codex-code-mode-host", "version"):
                (source / name).write_text("original")
            (app / "resources/app.asar").write_text("patched")
            (app / "resources/codex-code-mode-host").write_text("matching host")
            with patch.object(manager, "ROOT", root), patch.object(manager, "SOURCE", source), patch.object(manager, "bundle_digest", return_value="bundle"):
                manifest = {"status": "ready", "app": str(app), "sourceIdentity": manager.source_identity(),
                            "bundleDigest": "bundle", "runtimeFingerprint": manager.fingerprint(app / "resources/app.asar")}
                self.assertTrue(manager.ready_manifest(manifest))
                (source / "resources/codex-code-mode-host").write_text("updated official host")
                self.assertFalse(manager.ready_manifest(manifest))

    def test_relevant_membership_is_checked_without_transient_ui_state_starvation(self):
        state = {"local-projects": {"p": {}}, "thread-project-assignments": {"thread": "p"}, "electron-ui": 1}
        changed = copy.deepcopy(state)
        changed["electron-ui"] = 2
        self.assertEqual(relevant_state(state), relevant_state(changed))
        changed["thread-project-assignments"]["thread"] = "other"
        self.assertNotEqual(relevant_state(state), relevant_state(changed))

    def test_account_scope_is_bound_to_the_native_home_and_active_account(self):
        claims = {"https://api.openai.com/auth": {"chatgpt_account_id": "account", "chatgpt_user_id": "user"}}
        encoded = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
        auth = {"tokens": {"access_token": f"fixture.{encoded}.fixture", "account_id": "account"}}
        self.assertEqual(account_scope(auth, Path("/test/home")),
                         {"codexHome": "/test/home", "accountId": "account", "userId": "user"})
        auth["tokens"]["account_id"] = "another"
        with self.assertRaises(ValueError):
            account_scope(auth, Path("/test/home"))


if __name__ == "__main__":
    unittest.main()

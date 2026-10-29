import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path


SOURCE = Path(__file__).resolve().parents[1]
CALLER = "11111111-1111-4111-8111-111111111111"
OTHER_CALLER = "22222222-2222-4222-8222-222222222222"
OLD_SERVICE = "codex-project-session-browser-numbering.service"
NEW_SERVICE = "codex-project-session-browser-desktop-numbering.service"


class DesktopNumberingInstallTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="desktop-numbering-install-")
        self.addCleanup(self.directory.cleanup)
        self.home = Path(self.directory.name) / "fake home"
        self.home.mkdir()
        self.bin = self.home / "test-bin"
        self.bin.mkdir()
        self.log = self.home / "systemctl.calls"
        self.runtime = self.home / ".local/share/gjc-shared-session"
        self.runtime.mkdir(parents=True)
        self.picker = self.home / ".local/share/codex-project-picker"
        self.config = self.home / ".config/codex-project-session-browser"
        self.units = self.home / ".config/systemd/user"
        self.environment = self.config / "desktop-numbering.env"
        self.policy = self.home / ".gjc/catalogue-projects.json"
        self.policy.parent.mkdir()
        self.policy.write_text('{"version":1,"assignments":[]}\n')
        (self.runtime / "runtime.json").write_text("{}\n")
        (self.runtime / "shared-codex-route.ts").write_text("export {};\n")
        self.executable(self.runtime / "bun", "#!/bin/sh\nexit 99\n")
        self.executable(self.bin / "systemctl",
                        '#!/bin/sh\nprintf \'%s\\n\' "$*" >> "$SYSTEMCTL_LOG"\n')
        self.env = dict(os.environ, HOME=str(self.home), PATH=f"{self.bin}:/usr/bin:/bin",
                        SYSTEMCTL_LOG=str(self.log))
        self.env.pop("CODEX_THREAD_ID", None)
        self.env.pop("CODEX_PROJECT_SESSION_BROWSER_ROOT", None)
        self.env.pop("CODEX_HOME", None)

    def executable(self, path, source):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source)
        path.chmod(0o700)

    def run_installer(self, *arguments, script="install-desktop-numbering.sh", caller=None):
        environment = dict(self.env)
        if caller is not None:
            environment["CODEX_THREAD_ID"] = caller
        return subprocess.run(["/bin/bash", str(SOURCE / script), *arguments], env=environment,
                              cwd=self.home, capture_output=True, text=True, timeout=10)

    def calls(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def snapshot_home(self):
        return {str(path.relative_to(self.home)): (path.read_bytes(), stat.S_IMODE(path.stat().st_mode))
                for path in self.home.rglob("*") if path.is_file()}

    def assert_installed(self):
        self.assertEqual((self.picker / "manager/desktop_snapshot_cache.py").read_bytes(),
                         (SOURCE / "manager/desktop_snapshot_cache.py").read_bytes())
        self.assertEqual((self.picker / "manager/desktop_numbering.py").read_bytes(),
                         (SOURCE / "manager/desktop_numbering.py").read_bytes())
        self.assertEqual((self.runtime / "export-resume-numbering.ts").read_bytes(),
                         (SOURCE / "manager/export-resume-numbering.ts").read_bytes())
        self.assertEqual((self.units / NEW_SERVICE).read_bytes(),
                         (SOURCE / "systemd" / NEW_SERVICE).read_bytes())
        self.assertEqual(stat.S_IMODE(self.environment.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.config.stat().st_mode), 0o700)

    def test_installs_private_configuration_and_replaces_old_service_with_safe_service(self):
        result = self.run_installer("--caller-thread-id", CALLER)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_installed()
        self.assertEqual(self.environment.read_text(), f"CALLER_THREAD_ID={CALLER}\n")
        self.assertEqual(self.calls(), [f"--user disable --now {OLD_SERVICE}",
                                        "--user daemon-reload",
                                        f"--user enable --now {NEW_SERVICE}",
                                        f"--user restart {NEW_SERVICE}",
                                        f"--user status {NEW_SERVICE} --no-pager"])
        unit = (self.units / NEW_SERVICE).read_text()
        self.assertIn(f"Conflicts={OLD_SERVICE}", unit)
        self.assertIn("${CALLER_THREAD_ID}", unit)

    def test_invalid_caller_uuid_makes_no_changes_even_with_valid_environment_caller(self):
        self.config.mkdir(parents=True)
        self.environment.write_text(f"CALLER_THREAD_ID={CALLER}\n")
        self.environment.chmod(0o600)
        before = self.snapshot_home()
        result = self.run_installer("--caller-thread-id", "invalid UUID", caller=OTHER_CALLER)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(self.snapshot_home(), before)
        self.assertEqual(self.calls(), [])
        self.assertFalse(self.picker.exists())
        self.assertFalse(self.units.exists())

    def test_missing_caller_uuid_does_not_install_or_touch_systemctl(self):
        before = self.snapshot_home()
        result = self.run_installer()
        self.assertEqual(result.returncode, 2)
        self.assertEqual(self.snapshot_home(), before)
        self.assertEqual(self.calls(), [])

    def test_reinstallation_reuses_existing_private_caller_configuration(self):
        first = self.run_installer("--caller-thread-id", CALLER)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(stat.S_IMODE(self.environment.stat().st_mode), 0o600)
        before = self.environment.read_bytes()
        self.log.unlink()
        second = self.run_installer()
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assert_installed()
        self.assertEqual(self.environment.read_bytes(), before)
        self.assertIn(f"--user restart {NEW_SERVICE}", self.calls())

    def test_environment_caller_is_supported_and_explicit_argument_has_precedence(self):
        result = self.run_installer(caller=CALLER)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.environment.read_text(), f"CALLER_THREAD_ID={CALLER}\n")
        result = self.run_installer("--caller-thread-id", OTHER_CALLER, caller=CALLER)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.environment.read_text(), f"CALLER_THREAD_ID={OTHER_CALLER}\n")

    def test_missing_managed_runtime_prerequisite_does_not_change_configuration(self):
        (self.runtime / "shared-codex-route.ts").unlink()
        before = self.snapshot_home()
        result = self.run_installer("--caller-thread-id", CALLER)
        self.assertEqual(result.returncode, 1)
        self.assertIn("No settings changed", result.stderr)
        self.assertEqual(self.snapshot_home(), before)
        self.assertEqual(self.calls(), [])

    def test_legacy_installer_delegates_without_overwriting_previous_allocator_modules(self):
        previous = self.home / ".local/share/codex-project-session-browser"
        self.executable(previous / "bin/codex-current", "#!/bin/sh\nexit 98\n")
        preserved = []
        for manager in (previous / "manager", self.picker / "manager"):
            manager.mkdir(parents=True, exist_ok=True)
            for name in ("session_numbering.py", "codex_rpc.py"):
                path = manager / name
                path.write_text(f"Existing customized {name}; do not replace.\n")
                preserved.append(path)
        self.units.mkdir(parents=True)
        previous_unit = self.units / OLD_SERVICE
        previous_unit.write_text("Existing old service definition; do not replace.\n")
        preserved.append(previous_unit)
        before = {path: path.read_bytes() for path in preserved}
        result = self.run_installer("--caller-thread-id", CALLER, script="install-session-numbering.sh")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_installed()
        self.assertEqual({path: path.read_bytes() for path in preserved}, before)
        self.assertIn(f"--user disable --now {OLD_SERVICE}", self.calls())
        self.assertIn(f"--user enable --now {NEW_SERVICE}", self.calls())
        self.assertNotIn(f"--user enable --now {OLD_SERVICE}", self.calls())
        self.assertNotIn(f"--user restart {OLD_SERVICE}", self.calls())

    def test_legacy_delegation_does_not_fallback_when_safe_installer_prerequisite_is_missing(self):
        (self.runtime / "shared-codex-route.ts").unlink()
        before = self.snapshot_home()
        result = self.run_installer("--caller-thread-id", CALLER, script="install-session-numbering.sh")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.snapshot_home(), before)
        self.assertEqual(self.calls(), [])


if __name__ == "__main__":
    unittest.main()

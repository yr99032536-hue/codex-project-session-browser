import base64
import datetime
import json
import os
import secrets
import shutil
import sqlite3
import subprocess
import threading
import time
from pathlib import Path

from desktop_deployment import patch_runtime


def prepare(directory, app_template=None):
    source = Path.home() / ".codex"
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    (directory / "REAL_PROJECT_VERIFY.json").write_text(json.dumps({"realProfileSnapshot": True, "refreshTokenCopied": False}))
    for name in ("home", "codex-home", "user-data", "run", "config", "data", "state", "cache"):
        (directory / name).mkdir(exist_ok=True, mode=0o700)
    home = directory / "codex-home"
    for name in (".codex-global-state.json", "session_index.jsonl"):
        shutil.copy2(source / name, home / name)
    for name in ("project-chatgpt-pairing", "project-chatgpt-provisioning"):
        if (source / name).is_dir():
            shutil.copytree(source / name, home / name, dirs_exist_ok=True,
                            ignore=shutil.ignore_patterns("*.lock", "*.lock.*"))
    auth = json.loads((source / "auth.json").read_text())
    auth["tokens"]["refresh_token"] = ""
    auth["last_refresh"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    encoded = auth["tokens"]["access_token"].split(".")[1]
    if json.loads(base64.urlsafe_b64decode(encoded + "==="))["exp"] < time.time() + 600:
        raise ValueError("Access token is too close to expiry for a read-only verification")
    with (home / "auth.json").open("w") as handle:
        os.chmod(home / "auth.json", 0o600)
        json.dump(auth, handle)
    (home / "config.toml").write_text("[features]\nremote_control = false\n")
    with sqlite3.connect(f"{(source / 'state_5.sqlite').as_uri()}?mode=ro", uri=True) as original:
        with sqlite3.connect(home / "state_5.sqlite") as copy:
            original.backup(copy)
    shutil.copy2(Path.home() / ".gjc/catalogue-projects.json", directory / "policy.json")
    index = json.loads((Path.home() / ".local/share/codex-project-picker/desktop-numbering-index.json").read_text())
    index["scope"]["codexHome"] = "/mnt/codex-home"
    index["generatedAt"] = int(time.time() * 1000)
    (directory / "index.json").write_text(json.dumps(index, ensure_ascii=False))
    os.chmod(directory / "index.json", 0o600)
    if app_template:
        if (directory / "app").exists():
            raise ValueError("Candidate verification requires a new test directory")
        subprocess.run(["cp", "-a", "--reflink=auto", str(app_template), str(directory / "app")], check=True)
        report = {"prepatchedCandidate": True}
    else:
        if not (directory / "app").exists():
            subprocess.run(["cp", "-a", "--reflink=auto", "/usr/lib/chatgpt", str(directory / "app")], check=True)
        else:
            shutil.copyfile("/usr/lib/chatgpt/resources/app.asar", directory / "app/resources/app.asar")
        report = patch_runtime(directory / "app")
    (directory / "patch-report.json").write_text(json.dumps(report))


def run(directory):
    number = next(n for n in range(170, 190) if not Path(f"/tmp/.X11-unix/X{n}").exists()
                  and not Path(f"/tmp/.X{n}-lock").exists())
    authority = directory / "xephyr.Xauthority"
    authority.touch(mode=0o600, exist_ok=True)
    subprocess.run(["xauth", "-f", str(authority), "add", f":{number}", ".", secrets.token_hex(16)],
                   capture_output=True, check=True)
    parent_env = {key: os.environ[key] for key in ("DISPLAY", "XAUTHORITY", "HOME", "PATH") if key in os.environ}
    env = {"PATH": "/usr/bin:/bin", "HOME": "/mnt/home", "CODEX_HOME": "/mnt/codex-home", "LANG": "C.UTF-8",
           "CODEX_ELECTRON_USER_DATA_PATH": "/mnt/user-data", "DISPLAY": f":{number}", "XAUTHORITY": "/mnt/xephyr.Xauthority",
           "XDG_CONFIG_HOME": "/mnt/config", "XDG_DATA_HOME": "/mnt/data", "XDG_STATE_HOME": "/mnt/state",
           "XDG_CACHE_HOME": "/mnt/cache", "XDG_RUNTIME_DIR": "/mnt/run", "CODEX_DESKTOP_NUMBERING_VERIFY_DIR": "/mnt",
           "CODEX_DESKTOP_NUMBERING_INDEX": "/mnt/index.json", "CODEX_DESKTOP_NUMBERING_POLICY": "/mnt/policy.json"}
    command = ["bwrap", "--unshare-all", "--share-net", "--die-with-parent", "--new-session", "--ro-bind", "/", "/",
               "--tmpfs", "/home", "--tmpfs", "/tmp", "--tmpfs", "/run", "--bind", str(directory), "/mnt",
               "--proc", "/proc", "--dev", "/dev", "--dir", "/tmp/.X11-unix", "--ro-bind", f"/tmp/.X11-unix/X{number}",
               f"/tmp/.X11-unix/X{number}", "--dir", str(Path.home() / ".codex")]
    for name in ("sessions", "archived_sessions", "rollout-migrations"):
        command += ["--ro-bind", str(Path.home() / ".codex" / name), str(Path.home() / ".codex" / name)]
    if Path("/run/systemd/resolve").is_dir():
        command += ["--ro-bind", "/run/systemd/resolve", "/run/systemd/resolve"]
    command += ["--chdir", "/mnt/home", "/mnt/app/ChatGPT", "--user-data-dir=/mnt/user-data", "--disable-gpu"]
    stop = threading.Event()

    def refresh():
        while not stop.wait(10):
            index = json.loads((directory / "index.json").read_text())
            index["generatedAt"] = int(time.time() * 1000)
            temporary = directory / ".index.next"
            temporary.write_text(json.dumps(index, ensure_ascii=False))
            os.chmod(temporary, 0o600)
            os.replace(temporary, directory / "index.json")

    thread = threading.Thread(target=refresh, daemon=True)
    thread.start()
    with (directory / "xephyr.log").open("w") as display_log:
        display = subprocess.Popen(["Xephyr", f":{number}", "-screen", "1440x1050", "-nolisten", "tcp", "-no-host-grab",
                                    "-auth", str(authority), "-title", "Codex actual project verification"],
                                   env=parent_env, stdout=display_log, stderr=subprocess.STDOUT)
        try:
            for _ in range(50):
                if Path(f"/tmp/.X11-unix/X{number}").exists():
                    break
                time.sleep(0.05)
            subprocess.run(["xdotool", "search", "--pid", str(display.pid), "windowminimize"],
                           env=parent_env, capture_output=True, timeout=3)
            with (directory / "app.log").open("w") as log:
                process = subprocess.Popen(command, env=env, stdout=log, stderr=subprocess.STDOUT)
                try:
                    code = process.wait(timeout=100)
                except subprocess.TimeoutExpired:
                    process.terminate()
                    process.wait(timeout=5)
                    raise
        finally:
            stop.set()
            thread.join(timeout=2)
            display.terminate()
            display.wait(timeout=5)
    return code


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    prepare(args.directory)
    raise SystemExit(run(args.directory))

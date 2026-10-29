import argparse
import fcntl
import hashlib
import json
import os
import shutil
import subprocess
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

from desktop_deployment import discover_recipe, patch_runtime, verify_candidate
from desktop_lab import Asar, digest
from desktop_real_project_test import prepare, run
from desktop_renderer_index import export_once


ROOT = Path.home() / ".local/share/codex-desktop-numbering"
SOURCE = Path("/usr/lib/chatgpt")


def fingerprint(path):
    value = path.stat()
    return [value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns]


def source_identity():
    return {name: fingerprint(SOURCE / name) for name in (
        "resources/app.asar", "ChatGPT", "resources/codex", "resources/codex-code-mode-host", "version")}


def atomic_json(path, value):
    temporary = path.with_name(f".{path.name}.{uuid.uuid4()}.next")
    try:
        with temporary.open("x") as handle:
            os.chmod(temporary, 0o600)
            json.dump(value, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def bundle_digest():
    result = hashlib.sha256()
    for name in ("desktop_numeric_sort.mjs", "desktop_numbering_host.cjs", "desktop_numbering_verifier.cjs",
                 "desktop_deployment.py", "desktop_app_manager.py"):
        result.update((Path(__file__).parent / name).read_bytes())
    return result.hexdigest()


def load_manifest():
    try:
        return json.loads((ROOT / "current.json").read_text())
    except (OSError, ValueError):
        return None


def ready_manifest(manifest):
    if not manifest or manifest.get("status") != "ready":
        return False
    app = Path(manifest.get("app", ""))
    if not app.is_relative_to(ROOT / "runtimes") or not (app / "resources/codex-code-mode-host").is_file():
        return False
    try:
        return (manifest.get("sourceIdentity") == source_identity() and
                manifest.get("bundleDigest") == bundle_digest() and
                manifest.get("runtimeFingerprint") == fingerprint(app / "resources/app.asar"))
    except OSError:
        return False


def export_index(caller):
    root = Path.home() / ".local/share/codex-project-picker"
    arguments = SimpleNamespace(codex_home=Path.home() / ".codex", policy=Path.home() / ".gjc/catalogue-projects.json",
        bun=Path.home() / ".local/share/gjc-shared-session/bun",
        exporter=Path.home() / ".local/share/gjc-shared-session/export-resume-numbering.ts",
        title_state=root / "desktop-numbering-titles.json", caller_thread_id=caller,
        output=root / "desktop-numbering-index.json")
    return export_once(arguments)


def reconcile(caller, verified_directory=None):
    ROOT.mkdir(parents=True, exist_ok=True, mode=0o700)
    (ROOT / "runtimes").mkdir(exist_ok=True, mode=0o700)
    (ROOT / "verifications").mkdir(exist_ok=True, mode=0o700)
    with (ROOT / "manager.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if ready_manifest(load_manifest()):
            return {"status": "ready", "changed": False}
        source_fingerprint = fingerprint(SOURCE / "resources/app.asar")
        identity = source_identity()
        source_digest = digest(SOURCE / "resources/app.asar")
        discover_recipe(Asar(SOURCE / "resources/app.asar"))
        version = json.loads(Asar(SOURCE / "resources/app.asar").read("package.json"))["version"]
        identity_tag = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()[:8]
        runtime = ROOT / "runtimes" / f"{version}-{source_digest[:12]}-{bundle_digest()[:12]}-{identity_tag}"
        if runtime.exists():
            runtime = runtime.with_name(f"{runtime.name}-retry-{uuid.uuid4().hex[:8]}")
        staging = runtime.with_name(f".stage-{uuid.uuid4()}")
        staging.mkdir(mode=0o700)
        try:
            export_index(caller)
            if verified_directory:
                verification = json.loads((verified_directory / "verification.json").read_text())
                patch = json.loads((verified_directory / "patch-report.json").read_text())
                if not verification.get("passed") or patch.get("baseline") != source_digest:
                    raise ValueError("Real project verification did not pass for the installed app")
                subprocess.run(["cp", "-a", "--reflink=auto", str(verified_directory / "app"), str(staging / "app")], check=True)
                if digest(staging / "app/resources/app.asar") != patch["patched"]:
                    raise ValueError("Verified app copy changed during promotion")
                verify_candidate(Asar(SOURCE / "resources/app.asar"), Asar(staging / "app/resources/app.asar"))
            else:
                subprocess.run(["cp", "-a", "--reflink=auto", str(SOURCE), str(staging / "app")], check=True)
                patch = patch_runtime(staging / "app")
                verified_directory = ROOT / "verifications" / f"{version}-{uuid.uuid4()}"
                prepare(verified_directory, staging / "app")
                if run(verified_directory) != 0:
                    raise ValueError("Updated app failed real project sidebar verification")
                verification = json.loads((verified_directory / "verification.json").read_text())
                if not verification.get("passed"):
                    raise ValueError("Updated app did not preserve the expected CLI ordering")
            if identity != source_identity() or source_digest != digest(SOURCE / "resources/app.asar"):
                raise ValueError("App package changed during verification; deferring deployment")
            atomic_json(staging / "verification.json", verification)
            atomic_json(staging / "patch-report.json", patch)
            os.replace(staging, runtime)
            app = runtime / "app"
            manifest = {"status": "ready", "version": version, "app": str(app), "sourceDigest": source_digest,
                "sourceFingerprint": source_fingerprint, "runtimeFingerprint": fingerprint(app / "resources/app.asar"),
                "sourceIdentity": identity,
                "patchedDigest": patch["patched"], "bundleDigest": bundle_digest(), "verifiedAt": int(time.time()),
                "verification": str(runtime / "verification.json"), "activation": "next normal app launch; running tasks are never terminated"}
            atomic_json(ROOT / "current.json", manifest)
            atomic_json(ROOT / "status.json", {"status": "ready", "version": version, "preparedAt": int(time.time())})
            if verified_directory.is_relative_to(ROOT / "verifications"):
                for name in ("app", "home", "codex-home", "user-data", "config", "data", "cache", "state", "run"):
                    target = verified_directory / name
                    if target.is_dir() and not target.is_symlink():
                        shutil.rmtree(target)
            return {"status": "ready", "changed": True, "version": version, "app": str(app)}
        finally:
            if staging.exists():
                shutil.rmtree(staging)


def launch(arguments):
    manifest = load_manifest()
    try:
        ready = ready_manifest(manifest)
    except (OSError, ValueError):
        ready = False
    if ready:
        executable = Path(manifest["app"]) / "ChatGPT"
    else:
        environment = Path.home() / ".config/codex-project-session-browser/desktop-app-numbering.env"
        settings = {line.partition("=")[0]: line.partition("=")[2].strip('"')
                    for line in environment.read_text().splitlines() if "=" in line}
        try:
            reconcile(settings["CALLER_THREAD_ID"])
        except BlockingIOError:
            for _ in range(120):
                if ready_manifest(load_manifest()):
                    break
                time.sleep(1)
        except Exception:
            subprocess.run(["systemctl", "--user", "start", "--no-block", "codex-desktop-numbering-reconcile.service"], capture_output=True)
        manifest = load_manifest()
        executable = Path(manifest["app"]) / "ChatGPT" if ready_manifest(manifest) else Path("/usr/bin/chatgpt")
    os.execv(executable, [str(executable), *arguments])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("reconcile", "launch", "status"))
    parser.add_argument("--caller-thread-id", default=os.environ.get("CALLER_THREAD_ID"))
    parser.add_argument("--verified-directory", type=Path)
    args, rest = parser.parse_known_args()
    if args.action == "launch":
        launch(rest)
    elif args.action == "status":
        print(json.dumps(load_manifest()))
    else:
        try:
            if not args.caller_thread_id:
                raise ValueError("A caller identity is required for read-only project verification")
            print(json.dumps(reconcile(args.caller_thread_id, args.verified_directory)))
        except BlockingIOError:
            print(json.dumps({"status": "already_running"}))
        except Exception as error:
            ROOT.mkdir(parents=True, exist_ok=True, mode=0o700)
            try:
                previous=json.loads((ROOT / "status.json").read_text())
            except (OSError, ValueError):
                previous={}
            try:
                identity=source_identity()
            except OSError:
                identity={"packageUnavailable":True}
            signature=hashlib.sha256((str(identity)+str(error)).encode()).hexdigest()
            atomic_json(ROOT / "status.json", {"status": "deferred", "error": str(error), "time": int(time.time()),
                "fallback": "official app", "runningAppRestarted": False, "noticeSignature": signature})
            if previous.get("noticeSignature") != signature:
                subprocess.run(["notify-send", "Codex 번호 정렬 재적용 보류", "새 앱의 호환성 검증을 통과하지 못했습니다. 공식 앱은 계속 실행할 수 있습니다."], capture_output=True)
            raise

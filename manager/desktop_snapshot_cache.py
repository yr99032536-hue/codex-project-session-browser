"""Share short-lived CLI metadata exports between the desktop workers."""

import fcntl
import hashlib
import json
import os
import stat
import time
import uuid
from contextlib import contextmanager
from pathlib import Path


MAX_BYTES = 8 * 1024 * 1024
MAX_AGE = 15


def _fingerprint(path):
    try:
        value = path.stat()
        return [value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns]
    except FileNotFoundError:
        return None


def _key(bun, exporter, codex_home, policy):
    state = json.loads((codex_home / ".codex-global-state.json").read_bytes())
    membership = {key: state.get(key) for key in (
        "local-projects", "thread-project-assignments", "projectless-thread-ids",
        "app-server-project-id-by-legacy-project-id-by-host")}
    policy_digest = hashlib.sha256(policy.read_bytes()).hexdigest()
    auth = codex_home / "auth.json"
    identity = {
        "version": 1, "codexHome": str(codex_home.resolve()), "cwd": str(Path.cwd()),
        "policyPath": str(policy.resolve()), "policyDigest": policy_digest,
        "membership": membership,
        "authDigest": hashlib.sha256(auth.read_bytes()).hexdigest() if auth.exists() else None,
        "boot": Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
        "files": {str(path.resolve()): _fingerprint(path) for path in (
            bun, exporter, exporter.parent / "runtime.json", exporter.parent / "shared-codex-route.ts",
            exporter.parent / "shared-runtime-manager.ts", exporter.parent / "resume-organization.ts")},
    }
    return hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest(), policy_digest


@contextmanager
def _private_file(path, flags):
    descriptor = os.open(path, flags | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        details = os.fstat(descriptor)
        if (not stat.S_ISREG(details.st_mode) or details.st_uid != os.getuid()
                or details.st_mode & 0o077 or details.st_size > MAX_BYTES):
            raise ValueError("Numbering cache is not a private regular file")
        yield descriptor
    finally:
        os.close(descriptor)


def _read(path):
    try:
        with _private_file(path, os.O_RDONLY) as descriptor:
            with os.fdopen(os.dup(descriptor), "rb") as handle:
                return json.loads(handle.read(MAX_BYTES + 1))
    except (OSError, ValueError):
        return None


def _save(path, value):
    temporary = path.with_name(f".{path.name}.{uuid.uuid4()}.next")
    try:
        with _private_file(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL) as descriptor:
            with os.fdopen(os.dup(descriptor), "w") as handle:
                json.dump(value, handle, ensure_ascii=False)
                handle.flush()
                os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def shared_snapshot(cache, bun, exporter, codex_home, policy, load, validate):
    """Serialize exports; never extend freshness when reusing a snapshot.

    Conversation metadata is still re-read by consumers before any title change.
    New catalogue rows become visible on the next export after at most 15 seconds
    of reuse. Policy, account, project and managed runtime changes bypass reuse.
    """
    cache.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with _private_file(cache.with_suffix(".lock"), os.O_RDWR | os.O_CREAT) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        key, policy_digest = _key(bun, exporter, codex_home, policy)
        cached = _read(cache)
        if isinstance(cached, dict) and cached.get("key") == key:
            started = cached.get("started")
            if isinstance(started, (int, float)) and 0 <= time.monotonic() - started < MAX_AGE:
                snapshot = cached.get("snapshot")
                try:
                    validate(snapshot, codex_home)
                    if snapshot["policyDigest"] != policy_digest:
                        raise ValueError("Cached policy changed")
                except (ValueError, TypeError, KeyError, AttributeError):
                    pass
                else:
                    if _key(bun, exporter, codex_home, policy)[0] != key:
                        raise ValueError("Numbering inputs changed while reading the cache")
                    return snapshot
        started = time.monotonic()
        snapshot = load()
        validate(snapshot, codex_home)
        if snapshot["policyDigest"] != policy_digest or _key(bun, exporter, codex_home, policy)[0] != key:
            raise ValueError("Numbering inputs changed during export; retry")
        _save(cache, {"key": key, "started": started, "snapshot": snapshot})
        return snapshot

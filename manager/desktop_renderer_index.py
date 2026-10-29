import argparse
import base64
import fcntl
import hashlib
import json
import os
import time
import uuid
from pathlib import Path

from desktop_numbering import (AppTools, IDENTITY, desired_title, pipe_candidates,
                               read_desktop_metadata, read_title_state, remember_title_bases,
                               snapshot_from_cli, validate_snapshot)
from desktop_ordering import plan_project_orders


def relevant_state(state):
    keys = ("local-projects", "thread-project-assignments", "projectless-thread-ids",
            "app-server-project-id-by-legacy-project-id-by-host")
    return {key: value for key, value in state.items() if key in keys or "pinned" in key or "section" in key}


def save_private_json(path, value):
    temporary = path.with_name(f".{path.name}.{uuid.uuid4()}.next")
    try:
        with temporary.open("x") as handle:
            os.chmod(temporary, 0o600)
            json.dump(value, handle, ensure_ascii=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def save_sidebar_if_changed(path, value):
    try:
        details = path.lstat()
        if (details.st_uid == os.getuid() and details.st_mode & 0o777 == 0o600
                and not path.is_symlink() and json.loads(path.read_text()) == value):
            return
    except (OSError, ValueError):
        pass
    save_private_json(path, value)


def account_scope(auth, codex_home):
    tokens = auth.get("tokens", {})
    encoded = tokens.get("access_token", "").split(".")
    if len(encoded) != 3:
        raise ValueError("A signed-in local account is required for desktop ordering")
    claims = json.loads(base64.urlsafe_b64decode(encoded[1] + "==="))
    identity = claims.get("https://api.openai.com/auth", {})
    account = tokens.get("account_id")
    user = identity.get("chatgpt_user_id")
    if not account or identity.get("chatgpt_account_id") != account or not user:
        raise ValueError("Desktop account identity is unavailable")
    return {"codexHome": str(codex_home), "accountId": account, "userId": user}


def build_renderer_index(snapshot, listing, sidebar, state, codex_home, *, now=None, scope=None):
    validate_snapshot(snapshot, codex_home)
    plans = plan_project_orders(snapshot, listing, sidebar)
    entries = {entry["threadId"]: entry for entry in snapshot["entries"]}
    rows = {row["id"]: row for row in listing["threads"]}
    result = []
    for project, identifiers in plans.items():
        if not IDENTITY.fullmatch(project):
            continue
        backing = state.get("local-projects", {}).get(project, {}).get("chatGptBacking", {})
        if scope and any(backing.get(key) != scope[key] for key in ("accountId", "userId")):
            continue
        linked = backing.get("projectId")
        if not isinstance(linked, str) or not linked.startswith("g-p-"):
            continue
        for identifier in identifiers:
            entry, row = entries[identifier], rows[identifier]
            if row["title"] != desired_title(entry, row):
                continue
            result.append({"threadId": identifier, "localProjectId": project,
                           "linkedProjectId": linked, "number": entry["number"], "title": row["title"]})
    return {"version": 1, "policyDigest": snapshot["policyDigest"],
            "generatedAt": int(time.time() * 1000) if now is None else now, "entries": result,
            **({"scope": scope} if scope else {})}


def export_once(args):
    before = (args.codex_home / ".codex-global-state.json").read_bytes()
    state = json.loads(before)
    policy_before = args.policy.read_bytes()
    auth_before = (args.codex_home / "auth.json").read_bytes()
    scope = account_scope(json.loads(auth_before), args.codex_home)
    snapshot = snapshot_from_cli(args.bun, args.exporter, args.codex_home,
                                 cache=args.output.with_name("desktop-numbering-snapshot.json"), policy=args.policy)
    if hashlib.sha256(policy_before).hexdigest() != snapshot["policyDigest"]:
        raise ValueError("CLI policy changed during renderer index export")
    identifiers = [entry["threadId"] for entry in snapshot["entries"]]
    listing = remember_title_bases(read_desktop_metadata(args.codex_home, identifiers),
                                   read_title_state(args.title_state, args.codex_home))
    failures = []
    live_sidebar = False
    for pipe in pipe_candidates():
        try:
            with AppTools(pipe, args.caller_thread_id) as app:
                sidebar = app.call("list_threads", {"limit": 1})
                live_sidebar = True
                break
        except (OSError, ValueError, RuntimeError) as error:
            failures.append(str(error))
    else:
        cache_file = args.output.with_name("desktop-numbering-sidebar.json")
        cache = json.loads(cache_file.read_text()) if cache_file.is_file() else {}
        if cache.get("scope") != scope or cache.get("state") != relevant_state(state):
            raise ValueError(f"No current desktop sidebar metadata: {failures}")
        sidebar = cache["sidebar"]
    result = build_renderer_index(snapshot, listing, sidebar, state, args.codex_home, scope=scope)
    if (args.policy.read_bytes() != policy_before or
            relevant_state(json.loads((args.codex_home / ".codex-global-state.json").read_bytes())) != relevant_state(state)
            or (args.codex_home / "auth.json").read_bytes() != auth_before):
        raise ValueError("Desktop or CLI metadata changed; retry renderer index export")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    save_private_json(args.output, result)
    if live_sidebar:
        save_sidebar_if_changed(args.output.with_name("desktop-numbering-sidebar.json"),
                                {"scope": scope, "state": relevant_state(state), "sidebar": sidebar})
    return {"entries": len(result["entries"]), "projects": len({entry["localProjectId"] for entry in result["entries"]}),
            "policyDigest": result["policyDigest"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Read-only CLI/desktop allowlist export; does not change conversations")
    parser.add_argument("--codex-home", type=Path, default=Path.home() / ".codex")
    parser.add_argument("--policy", type=Path, default=Path.home() / ".gjc/catalogue-projects.json")
    parser.add_argument("--bun", type=Path, default=Path.home() / ".local/share/gjc-shared-session/bun")
    parser.add_argument("--exporter", type=Path, default=Path.home() / ".local/share/gjc-shared-session/export-resume-numbering.ts")
    parser.add_argument("--title-state", type=Path, default=Path.home() / ".local/share/codex-project-picker/desktop-numbering-titles.json")
    parser.add_argument("--caller-thread-id", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--watch", action="store_true")
    parser.add_argument("--interval", type=float, default=15)
    arguments = parser.parse_args()
    if arguments.watch:
        arguments.output.parent.mkdir(parents=True, exist_ok=True)
        with arguments.output.with_suffix(".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            previous = None
            while True:
                try:
                    status = json.dumps(export_once(arguments), sort_keys=True)
                except Exception as error:
                    status = json.dumps({"deferred": str(error)}, sort_keys=True)
                if status != previous:
                    print(status, flush=True)
                previous = status
                time.sleep(max(arguments.interval, 5))
    else:
        print(json.dumps(export_once(arguments)))

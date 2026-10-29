import argparse
import fcntl
import hashlib
import json
import os
import re
import socket
import sqlite3
import stat
import struct
import subprocess
import time
import uuid
from contextlib import closing
from pathlib import Path

from desktop_ordering import plan_project_orders, relative_moves
from desktop_snapshot_cache import shared_snapshot


PREFIX = re.compile(r"^([1-9][0-9]*)\.(?:\s+|(?=[^\d\s]))(.*)$", re.DOTALL)
IDENTITY = re.compile(r"^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$")
MAX_FRAME = 8 * 1024 * 1024


class AppTools:
    def __init__(self, pipe: Path, caller: str):
        self.pipe = pipe
        self.caller = caller
        self.sequence = 0
        self.connection = None
        self.tools = {}

    def __enter__(self):
        details = self.pipe.lstat()
        if not stat.S_ISSOCK(details.st_mode) or details.st_uid != os.getuid() or details.st_mode & 0o077:
            raise ValueError("App tool socket is not private to the current user")
        self.connection = socket.socket(socket.AF_UNIX)
        self.connection.settimeout(45)
        try:
            self.connection.connect(str(self.pipe))
            result = self.request("tools/list", {"threadStartKind": "all"})
            self.tools = {tool["name"]: tool for tool in result["tools"]}
            for name in ("set_thread_title", "list_threads"):
                if self.tools.get(name, {}).get("namespace") != "codex_app":
                    raise ValueError(f"App does not expose the supported {name} tool")
            return self
        except BaseException:
            self.connection.close()
            raise

    def __exit__(self, *_):
        if self.connection:
            self.connection.close()

    def receive(self, count):
        result = bytearray()
        while len(result) < count:
            chunk = self.connection.recv(count - len(result))
            if not chunk:
                raise ConnectionError("App tool connection closed")
            result.extend(chunk)
        return bytes(result)

    def request(self, method, params):
        self.sequence += 1
        payload = json.dumps({"jsonrpc": "2.0", "id": self.sequence,
                              "method": method, "params": params}).encode()
        if len(payload) > MAX_FRAME:
            raise ValueError("App tool request is too large")
        self.connection.sendall(struct.pack("<I", len(payload)) + payload)
        length = struct.unpack("<I", self.receive(4))[0]
        if not 0 < length <= MAX_FRAME:
            raise ValueError("Invalid app tool frame")
        response = json.loads(self.receive(length))
        if response.get("id") != self.sequence or response.get("jsonrpc") != "2.0":
            raise ValueError("App tool response identity changed")
        if "error" in response:
            raise RuntimeError(str(response["error"]))
        return response["result"]

    def call(self, name, arguments):
        if name not in {"set_thread_title", "list_threads", "move_thread_to_project", "update_sidebar_preferences"}:
            raise ValueError("Only title changes and guarded project ordering are allowed")
        result = self.request("tools/call", {
            "arguments": arguments, "callerSource": "codex", "hostId": "local",
            "namespace": "codex_app", "threadId": self.caller,
            "tool": name, "callId": f"numbering-{uuid.uuid4()}",
            "turnId": f"numbering-{uuid.uuid4()}",
        })
        if result.get("success") is not True:
            raise RuntimeError(f"App rejected {name}: {result.get('contentItems')}")
        texts = [item["text"] for item in result.get("contentItems", []) if item.get("type") == "inputText"]
        if not texts:
            raise ValueError("App did not return metadata")
        if name == "set_thread_title":
            return {"content": texts}
        return json.loads(texts[0])


def validate_snapshot(snapshot, codex_home):
    if snapshot.get("version") != 1 or snapshot.get("codexHome") != str(codex_home):
        raise ValueError("Numbering snapshot belongs to another version or home")
    if not re.fullmatch(r"[0-9a-f]{64}", snapshot.get("policyDigest", "")):
        raise ValueError("Numbering snapshot has no policy digest")
    entries = snapshot.get("entries")
    if not isinstance(entries, list) or snapshot.get("nativeCount") != len(entries):
        raise ValueError("Incomplete native numbering snapshot")
    seen = set()
    numbers = set()
    for entry in entries:
        identifier = entry.get("threadId", "")
        number = entry.get("number")
        project = entry.get("projectId")
        if (not IDENTITY.fullmatch(identifier) or identifier in seen or
                entry.get("origin") not in {"codex", "shared"} or
                isinstance(number, bool) or not isinstance(number, int) or number < 1 or
                not isinstance(project, str) or not project or
                not Path(entry.get("cwd", "")).is_absolute()):
            raise ValueError("Invalid native numbering entry")
        match = PREFIX.match(entry.get("title", ""))
        if not match or int(match[1]) != number:
            raise ValueError("Numbering snapshot title and number disagree")
        if (project, number) in numbers:
            raise ValueError("Duplicate native conversation number")
        seen.add(identifier)
        numbers.add((project, number))
    return entries


def title_base(current):
    title = current.get("title")
    if not isinstance(title, str) or not title.strip():
        return None
    if isinstance(current.get("numberingBaseTitle"), str):
        return current["numberingBaseTitle"]
    match = PREFIX.match(title.strip())
    return match[2] if match else title.strip()


def desired_title(entry, current):
    base = title_base(current)
    return f"{entry['number']}.{base}" if base else None


def read_title_state(file, codex_home):
    if not file.exists():
        return {"version": 1, "codexHome": str(codex_home), "titles": {}}
    state = json.loads(file.read_text())
    if (not isinstance(state, dict) or state.get("version") != 1 or state.get("codexHome") != str(codex_home)
            or not isinstance(state.get("titles"), dict)):
        raise ValueError("Title formatting state belongs to another version or home")
    for identifier, entry in state["titles"].items():
        if not IDENTITY.fullmatch(identifier) or not isinstance(entry, dict):
            raise ValueError("Invalid title formatting identity")
        if not all(isinstance(entry.get(field), str) and entry[field] for field in ("before", "after", "base")):
            raise ValueError("Invalid title formatting entry")
    return state


def remember_title_bases(listing, state):
    for row in listing.get("threads", []) + listing.get("pinnedThreads", []):
        if not isinstance(row.get("title"), str):
            continue
        previous = state["titles"].get(row["id"])
        if not previous:
            continue
        if row["title"] in (previous["before"], previous["after"]):
            row["numberingBaseTitle"] = previous["base"]
        elif row["title"].startswith(previous["after"].partition(".")[0] + "."):
            row["numberingBaseTitle"] = row["title"].partition(".")[2].lstrip()
    return listing


def save_title_intent(file, state, identifier, current, target):
    state["titles"][identifier] = {"before": current["title"], "after": target, "base": title_base(current)}
    temporary = file.with_name(f".{file.name}.{uuid.uuid4()}.tmp")
    try:
        with temporary.open("x") as handle:
            os.chmod(temporary, 0o600)
            json.dump(state, handle, ensure_ascii=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, file)
        descriptor = os.open(file.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    finally:
        temporary.unlink(missing_ok=True)


def plan_changes(snapshot, listing, codex_home):
    entries = validate_snapshot(snapshot, codex_home)
    if "local" in listing.get("unavailableHosts", []) or listing.get("unavailableSources"):
        raise ValueError("App metadata sources are unavailable")
    rows = listing.get("pinnedThreads", []) + listing.get("threads", [])
    if not isinstance(rows, list):
        raise ValueError("Invalid app conversation list")
    current = {row["id"]: row for row in rows
               if row.get("kind") == "codex" and row.get("hostId") == "local"}
    changes = []
    for entry in entries:
        row = current.get(entry["threadId"])
        if not row or row.get("projectId") != entry["projectId"]:
            continue
        if row.get("cwd") != entry["cwd"]:
            continue
        title = desired_title(entry, row)
        if title and title != row["title"]:
            changes.append((entry["threadId"], title))
    return changes


def desktop_project(identifier, thread, state):
    projects = state.get("local-projects", {})
    assignment = state.get("thread-project-assignments", {}).get(identifier)
    if isinstance(assignment, dict):
        project = assignment.get("projectId")
        return project if assignment.get("projectKind") == "local" and project in projects else None
    if identifier in state.get("projectless-thread-ids", []):
        return None
    native = thread.get("project_id")
    if native:
        matches = {legacy for mapping in state.get("app-server-project-id-by-legacy-project-id-by-host", {}).values()
                   for legacy, mapped in mapping.items() if mapped == native and legacy in projects}
        if len(matches) == 1:
            return matches.pop()
        return native if native in projects else None
    matches = [identifier for identifier, project in projects.items() if thread["cwd"] in project.get("rootPaths", [])]
    return matches[0] if len(matches) == 1 else None


def read_desktop_metadata(codex_home, identifiers):
    state = json.loads((codex_home / ".codex-global-state.json").read_text())
    names = {}
    index = codex_home / "session_index.jsonl"
    if index.exists():
        for line in index.read_text().splitlines():
            try:
                value = json.loads(line)
                if isinstance(value.get("thread_name"), str):
                    names[value["id"]] = value["thread_name"]
            except (ValueError, KeyError, AttributeError):
                continue
    databases = sorted(codex_home.glob("state_[0-9]*.sqlite"), key=lambda candidate: int(candidate.stem.split("_")[-1]))
    if not databases:
        raise ValueError("Native conversation metadata is unavailable")
    rows = []
    with closing(sqlite3.connect(f"{databases[-1].as_uri()}?mode=ro", uri=True)) as database:
        database.row_factory = sqlite3.Row
        available = {column[1] for column in database.execute("PRAGMA table_info(threads)")}
        if not {"id", "rollout_path", "cwd", "archived"} <= available:
            raise ValueError("Native conversation metadata schema changed")
        columns = ", ".join(column for column in (
            "id", "rollout_path", "cwd", "archived", "name", "title", "preview", "history_mode", "project_id"
        ) if column in available)
        for identifier in identifiers:
            record = database.execute(f"SELECT {columns} FROM threads WHERE id=? AND archived=0", (identifier,)).fetchone()
            if record is None:
                continue
            thread = dict(record)
            rollout = Path(thread["rollout_path"])
            compressed = rollout.with_suffix(".jsonl.zst") if rollout.suffix == ".jsonl" else rollout
            if not rollout.is_file() and not compressed.is_file():
                continue
            name = thread.get("name")
            if thread.get("history_mode", "legacy") == "legacy":
                name = names.get(identifier, name)
            title = name or thread.get("title") or thread.get("preview") or ""
            rows.append({"id": identifier, "kind": "codex", "hostId": "local", "cwd": thread["cwd"],
                         "projectId": desktop_project(identifier, thread, state), "title": title})
    return {"threads": rows, "pinnedThreads": []}


def snapshot_from_cli(bun, exporter, codex_home, *, cache=None, policy=None):
    if cache is not None:
        if policy is None:
            raise ValueError("A CLI policy is required for a shared numbering snapshot")
        return shared_snapshot(cache, bun, exporter, codex_home, policy,
                               lambda: snapshot_from_cli(bun, exporter, codex_home), validate_snapshot)
    result = subprocess.run([str(bun), "--no-install", str(exporter)],
                            env=dict(os.environ, CODEX_HOME=str(codex_home)),
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
    if result.returncode:
        raise RuntimeError(f"CLI numbering export failed: {result.stderr.decode()[-1000:]}")
    if len(result.stdout) > MAX_FRAME:
        raise ValueError("CLI numbering export is too large")
    snapshot = json.loads(result.stdout)
    validate_snapshot(snapshot, codex_home)
    return snapshot


def pipe_candidates():
    configured = os.environ.get("CODEX_APP_TOOLS_PIPE_PATH")
    candidates = ([Path(configured)] if configured else [])
    for directory in (Path("/tmp/codex-app-tools"), Path("/tmp/codex-browser-use")):
        private = []
        for candidate in directory.glob("*.sock"):
            try:
                details = candidate.lstat()
                if stat.S_ISSOCK(details.st_mode) and details.st_uid == os.getuid() and not details.st_mode & 0o077:
                    private.append((details.st_mtime_ns, candidate))
            except OSError:
                continue
        candidates += [candidate for _, candidate in sorted(private, reverse=True)]
    return list(dict.fromkeys(candidates))


def read_project_orders(codex_home, projects):
    state = json.loads((codex_home / ".codex-global-state.json").read_text())
    if not isinstance(state, dict):
        raise ValueError("Invalid app project order state")
    orders = state.get("sidebar-project-thread-orders", {})
    if not isinstance(orders, dict):
        raise ValueError("Invalid saved project order metadata")
    local_projects = state.get("local-projects", {})
    if not isinstance(local_projects, dict):
        raise ValueError("Invalid local project metadata")
    result = {}
    for project in projects:
        metadata = local_projects.get(project, {})
        if isinstance(metadata, dict) and metadata.get("chatGptBacking"):
            raise ValueError("Visible ChatGPT-linked project ordering is not exposed by this app; title synchronization remains active")
        entry = orders.get(project, {"threadIds": []})
        if not isinstance(entry, dict) or not isinstance(entry.get("threadIds"), list):
            raise ValueError("Invalid saved conversation order")
        order = entry["threadIds"]
        if any(not isinstance(identifier, str) or not identifier for identifier in order) or len(set(order)) != len(order):
            raise ValueError("Invalid or duplicate saved conversation identity")
        result[project] = order
    return result


def manual_sort_enabled(sidebar):
    return sidebar.get("sidebarPreferences", {}).get("sorting", {}).get("chats") == "manual"


def require_ordering_tools(app):
    for name in ("move_thread_to_project", "update_sidebar_preferences"):
        if app.tools.get(name, {}).get("namespace") != "codex_app":
            raise ValueError(f"App does not expose the supported {name} tool")
    properties = app.tools["move_thread_to_project"].get("inputSchema", {}).get("properties", {})
    if properties.get("beforeThreadId", {}).get("type") != "string":
        raise ValueError("App does not support same-project relative ordering")


def assert_policy_unchanged(args, snapshot):
    if hashlib.sha256(args.policy.read_bytes()).hexdigest() != snapshot["policyDigest"]:
        raise ValueError("CLI organization changed; deferring project ordering")


def apply_project_orders(args, app, snapshot, *, dry_run=False):
    require_ordering_tools(app)
    assert_policy_unchanged(args, snapshot)
    identifiers = [entry["threadId"] for entry in snapshot["entries"]]
    sidebar = app.call("list_threads", {"limit": 1})
    listing = read_desktop_metadata(args.codex_home, identifiers)
    plans = plan_project_orders(snapshot, listing, sidebar)
    current = read_project_orders(args.codex_home, plans)
    count = sum(len(relative_moves(desired, current[project])) for project, desired in plans.items())
    if dry_run:
        return {"orderMovesPlanned": count, "manualSortRequired": not manual_sort_enabled(sidebar)}
    if not plans:
        return {"orderedProjects": 0, "orderMoves": 0}
    if not manual_sort_enabled(sidebar):
        assert_policy_unchanged(args, snapshot)
        app.call("update_sidebar_preferences", {"sorting": {"chats": "manual"}})
        sidebar = app.call("list_threads", {"limit": 1})
        if not manual_sort_enabled(sidebar):
            raise ValueError("App did not enable manual project ordering")
        if plan_project_orders(snapshot, read_desktop_metadata(args.codex_home, identifiers), sidebar) != plans:
            raise ValueError("Project membership changed while enabling ordering")
    applied = 0
    for project, desired in plans.items():
        for source, anchor in relative_moves(desired, current[project]):
            assert_policy_unchanged(args, snapshot)
            sidebar = app.call("list_threads", {"limit": 1})
            if not manual_sort_enabled(sidebar):
                raise ValueError("App sorting changed during ordering")
            before = read_desktop_metadata(args.codex_home, identifiers)
            if plan_project_orders(snapshot, before, sidebar).get(project) != desired:
                raise ValueError("Project membership, pinned state or section changed during ordering")
            if not relative_moves(desired, read_project_orders(args.codex_home, [project])[project]):
                break
            app.call("move_thread_to_project", {
                "source": "codex", "hostId": "local", "threadId": source,
                "projectId": project, "beforeThreadId": anchor,
            })
            after = read_desktop_metadata(args.codex_home, [source, anchor])
            originals = {row["id"]: row for row in before["threads"]}
            observed = {row["id"]: row for row in after["threads"]}
            if any(identifier not in observed or any(
                    observed[identifier].get(field) != originals[identifier].get(field)
                    for field in ("kind", "hostId", "projectId", "cwd")) for identifier in (source, anchor)):
                raise ValueError("Project ordering unexpectedly changed task membership; further updates are blocked")
            applied += 1
        deadline = time.monotonic() + 3
        while relative_moves(desired, read_project_orders(args.codex_home, [project])[project]):
            if time.monotonic() >= deadline:
                raise ValueError("App has not persisted the requested order; deferring verification")
            time.sleep(0.05)
    return {"orderedProjects": len(plans), "orderMoves": applied}


def sync_once(args):
    failures = []
    for pipe in pipe_candidates():
        try:
            with AppTools(pipe, args.caller_thread_id) as app:
                root = getattr(args, "root", args.policy.parent)
                snapshot = snapshot_from_cli(args.bun, args.exporter, args.codex_home,
                                             cache=root / "desktop-numbering-snapshot.json", policy=args.policy)
                identifiers = [entry["threadId"] for entry in snapshot["entries"]]
                state_file = getattr(args, "root", args.policy.parent) / "desktop-numbering-titles.json"
                title_state = read_title_state(state_file, args.codex_home)
                listing = remember_title_bases(read_desktop_metadata(args.codex_home, identifiers), title_state)
                changes = plan_changes(snapshot, listing, args.codex_home)
                if args.dry_run:
                    result = {"planned": len(changes), "applied": 0, "automaticDesktopOrder": False}
                    if getattr(args, "sort_projects", False):
                        result.update(apply_project_orders(args, app, snapshot, dry_run=True))
                    return result
                applied = 0
                for identifier, title in changes:
                    digest = hashlib.sha256(args.policy.read_bytes()).hexdigest()
                    if digest != snapshot["policyDigest"]:
                        raise ValueError("CLI organization changed; deferring remaining title updates")
                    latest = remember_title_bases(read_desktop_metadata(args.codex_home, identifiers), title_state)
                    fresh = dict(plan_changes(snapshot, latest, args.codex_home))
                    if fresh.get(identifier) != title:
                        continue
                    current = next(row for row in latest["threads"] + latest.get("pinnedThreads", []) if row["id"] == identifier)
                    save_title_intent(state_file, title_state, identifier, current, title)
                    app.call("set_thread_title", {"source": "codex", "threadId": identifier, "title": title})
                    applied += 1
                result = {"planned": len(changes), "applied": applied, "automaticDesktopOrder": False}
                if getattr(args, "sort_projects", False):
                    try:
                        result.update(apply_project_orders(args, app, snapshot))
                        result["automaticDesktopOrder"] = True
                    except (OSError, ValueError, RuntimeError, KeyError, sqlite3.Error) as error:
                        result["orderingDeferred"] = str(error)
                return result
        except (OSError, ValueError, RuntimeError, KeyError, sqlite3.Error, subprocess.TimeoutExpired) as error:
            failures.append(str(error))
    raise RuntimeError("Waiting for a compatible running desktop app: " + "; ".join(failures[:2]))


def main():
    parser = argparse.ArgumentParser(description="Mirror existing CLI numbers into desktop titles without another counter")
    root = Path.home() / ".local/share/codex-project-picker"
    managed = Path.home() / ".local/share/gjc-shared-session"
    parser.add_argument("--root", type=Path, default=root)
    parser.add_argument("--codex-home", type=Path, default=Path.home() / ".codex")
    parser.add_argument("--policy", type=Path, default=Path.home() / ".gjc/catalogue-projects.json")
    parser.add_argument("--bun", type=Path, default=managed / "bun")
    parser.add_argument("--exporter", type=Path, default=managed / "export-resume-numbering.ts")
    parser.add_argument("--caller-thread-id", required=True)
    parser.add_argument("--interval", type=float, default=15)
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--sort-projects", action="store_true")
    args = parser.parse_args()
    if args.interval < 3 or not IDENTITY.fullmatch(args.caller_thread_id):
        parser.error("Use a valid calling thread UUID and an interval of at least three seconds")
    args.codex_home = args.codex_home.resolve()
    args.root.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (args.root / "desktop-numbering.lock").open("a") as lock:
        os.chmod(lock.name, 0o600)
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        previous = None
        while True:
            try:
                result = sync_once(args)
                status = json.dumps(result, sort_keys=True)
                if result["applied"] or status != previous or args.once or args.dry_run:
                    print(status, flush=True)
                previous = status
            except (OSError, ValueError, RuntimeError, KeyError, sqlite3.Error, subprocess.TimeoutExpired) as error:
                status = str(error)
                if status != previous:
                    print(status, flush=True)
                previous = status
                if args.once or args.dry_run:
                    return 1
            if args.once or args.dry_run:
                return 0
            time.sleep(args.interval)


if __name__ == "__main__":
    raise SystemExit(main())

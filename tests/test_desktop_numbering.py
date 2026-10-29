import copy
import hashlib
import json
import os
import socket
import sqlite3
import stat
import struct
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "manager"))
import desktop_numbering
from desktop_numbering import (AppTools, desired_title, desktop_project, plan_changes,
                               pipe_candidates, read_desktop_metadata, read_title_state,
                               remember_title_bases, save_title_intent, sync_once, title_base,
                               validate_snapshot)


FIRST = "11111111-1111-4111-8111-111111111111"
SECOND = "22222222-2222-4222-8222-222222222222"
CALLER = "33333333-3333-4333-8333-333333333333"
HOME = Path("/test/codex-home")
PROJECT = "desktop-project"
WORKSPACE = "/test/workspace"


def entry(identifier=FIRST, number=1, **overrides):
    return {"threadId": identifier, "number": number, "title": f"{number}. CLI display title",
            "projectId": PROJECT, "cwd": WORKSPACE, "origin": "codex", **overrides}


def snapshot(*entries, **overrides):
    return {"version": 1, "codexHome": str(HOME), "policyDigest": "a" * 64,
            "nativeCount": len(entries), "entries": list(entries), **overrides}


def row(identifier=FIRST, title="Current desktop title", **overrides):
    return {"id": identifier, "title": title, "kind": "codex", "hostId": "local",
            "projectId": PROJECT, "cwd": WORKSPACE, **overrides}


def listing(*rows, pinned=(), **overrides):
    return {"threads": list(rows), "pinnedThreads": list(pinned),
            "unavailableHosts": [], "unavailableSources": [], **overrides}


def response(result=None, identifier=1, **overrides):
    return {"jsonrpc": "2.0", "id": identifier, "result": result, **overrides}


def frame(value):
    payload = json.dumps(value).encode()
    return struct.pack("<I", len(payload)) + payload


class FramedSocket:
    def __init__(self, incoming=b"", fragment_size=3):
        self.incoming = incoming
        self.fragment_size = fragment_size
        self.sent = bytearray()
        self.closed = False
        self.timeout = None
        self.address = None

    def recv(self, count):
        size = min(count, self.fragment_size)
        result, self.incoming = self.incoming[:size], self.incoming[size:]
        return result

    def sendall(self, payload):
        self.sent.extend(payload)

    def settimeout(self, timeout):
        self.timeout = timeout

    def connect(self, address):
        self.address = address

    def close(self):
        self.closed = True

    def requests(self):
        pending = bytes(self.sent)
        result = []
        while pending:
            size = struct.unpack("<I", pending[:4])[0]
            result.append(json.loads(pending[4:4 + size]))
            pending = pending[4 + size:]
        return result


class SnapshotTests(unittest.TestCase):
    def test_accepts_native_and_shared_entries_without_allocating_numbers(self):
        exported = snapshot(entry(), entry(SECOND, 9, origin="shared"))
        original = copy.deepcopy(exported)
        self.assertIs(validate_snapshot(exported, HOME), exported["entries"])
        self.assertEqual(exported, original)

    def test_rejects_another_home_or_schema_version(self):
        for overrides in ({"codexHome": "/different/home"}, {"version": 2}):
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                validate_snapshot(snapshot(entry(), **overrides), HOME)

    def test_requires_policy_digest_and_complete_native_count(self):
        for overrides in ({"policyDigest": ""}, {"policyDigest": "A" * 64},
                          {"nativeCount": 2}, {"entries": {}}, {"policyDigest": "short"}):
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                validate_snapshot(snapshot(entry(), **overrides), HOME)

    def test_rejects_synthetic_gjc_and_invalid_native_identities(self):
        for overrides in ({"origin": "gjc"}, {"origin": "synthetic"},
                          {"threadId": "gjc:synthetic"}, {"threadId": ""}):
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                validate_snapshot(snapshot(entry(**overrides)), HOME)

    def test_rejects_duplicate_thread_or_project_numbers(self):
        for exported in (snapshot(entry(), entry(FIRST, 2)),
                         snapshot(entry(), entry(SECOND, 1))):
            with self.subTest(exported=exported), self.assertRaises(ValueError):
                validate_snapshot(exported, HOME)

    def test_allows_same_number_in_different_projects(self):
        exported = snapshot(entry(), entry(SECOND, projectId="other-project"))
        self.assertEqual(len(validate_snapshot(exported, HOME)), 2)

    def test_rejects_nonpositive_or_noninteger_numbers(self):
        for number in (0, -1, True, 1.5, "1", None):
            with self.subTest(number=number), self.assertRaises(ValueError):
                validate_snapshot(snapshot(entry(number=number)), HOME)

    def test_rejects_projectless_relative_cwd_and_disagreeing_titles(self):
        for overrides in ({"projectId": ""}, {"projectId": None},
                          {"cwd": "relative/workspace"}, {"cwd": ""},
                          {"title": "2. Wrong number"}, {"title": "Unnumbered"}):
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                validate_snapshot(snapshot(entry(**overrides)), HOME)


class TitleAndPlanTests(unittest.TestCase):
    def test_preserves_latest_desktop_base_instead_of_cli_display_name(self):
        exported = entry(number=8, title="8. Old CLI display label")
        self.assertEqual(desired_title(exported, row(title="  Latest desktop title  ")),
                         "8.Latest desktop title")

    def test_replaces_only_existing_number_prefix(self):
        self.assertEqual(desired_title(entry(number=4), row(title="19. 사용자 지정 · 제목  keep spacing")),
                         "4.사용자 지정 · 제목  keep spacing")

    def test_preserves_decimal_version_at_start_of_title(self):
        self.assertEqual(desired_title(entry(number=4), row(title="2.5 version migration")),
                         "4.2.5 version migration")

    def test_replaces_legacy_compact_number_prefixes(self):
        for title, base in (("24.project", "project"), ("24.프로젝트", "프로젝트")):
            with self.subTest(title=title):
                self.assertEqual(desired_title(entry(number=4), row(title=title)), f"4.{base}")

    def test_skips_missing_blank_or_nonstring_desktop_titles(self):
        for title in (None, "", " \n ", 123):
            with self.subTest(title=title):
                self.assertIsNone(desired_title(entry(), row(title=title)))

    def test_plan_is_idempotent_and_does_not_change_inputs(self):
        exported = snapshot(entry())
        current = listing(row())
        before = copy.deepcopy((exported, current))
        self.assertEqual(plan_changes(exported, current, HOME), [(FIRST, "1.Current desktop title")])
        self.assertEqual((exported, current), before)
        self.assertEqual(plan_changes(exported, listing(row(title="1.Current desktop title")), HOME), [])

    def test_includes_pinned_threads_without_touching_other_conversations(self):
        current = listing(row(SECOND, "Unrelated"), pinned=[row()])
        self.assertEqual(plan_changes(snapshot(entry()), current, HOME),
                         [(FIRST, "1.Current desktop title")])

    def test_skips_other_hosts_sources_projects_workspaces_and_absent_rows(self):
        mismatches = ({"hostId": "remote"}, {"kind": "chatgpt"},
                      {"projectId": "different-project"}, {"projectId": None},
                      {"cwd": "/different/workspace"})
        for mismatch in mismatches:
            with self.subTest(mismatch=mismatch):
                self.assertEqual(plan_changes(snapshot(entry()), listing(row(**mismatch)), HOME), [])
        self.assertEqual(plan_changes(snapshot(entry()), listing(), HOME), [])

    def test_unavailable_local_metadata_fails_closed(self):
        for overrides in ({"unavailableHosts": ["local"]}, {"unavailableSources": ["codex"]}):
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                plan_changes(snapshot(entry()), listing(row(), **overrides), HOME)

    def test_an_unavailable_remote_host_does_not_block_local_titles(self):
        self.assertEqual(plan_changes(snapshot(entry()), listing(row(), unavailableHosts=["remote"]), HOME),
                         [(FIRST, "1.Current desktop title")])


class TitleStateTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.file = self.root / "desktop-numbering-titles.json"

    def state(self):
        return {"version": 1, "codexHome": str(HOME), "titles": {}}

    def remembered(self, before="3DGS project", after="4.3DGS project", base="3DGS project"):
        state = self.state()
        state["titles"][FIRST] = {"before": before, "after": after, "base": base}
        return state

    def test_missing_state_returns_empty_metadata_without_creating_a_file(self):
        self.assertEqual(read_title_state(self.file, HOME), self.state())
        self.assertFalse(self.file.exists())

    def test_rejects_another_home_version_or_malformed_state(self):
        states = (["not a state"], None, "not a state",
                  {**self.state(), "codexHome": "/different/home"},
                  {**self.state(), "version": 2}, {**self.state(), "titles": []},
                  {**self.state(), "titles": {"not-a-uuid": {}}},
                  {**self.state(), "titles": {FIRST: "not an entry"}},
                  {**self.state(), "titles": {FIRST: {"before": "Title", "after": "4.Title", "base": ""}}})
        for state in states:
            with self.subTest(state=state):
                self.file.write_text(json.dumps(state))
                with self.assertRaises(ValueError):
                    read_title_state(self.file, HOME)
        self.file.write_text("malformed JSON")
        with self.assertRaises(ValueError):
            read_title_state(self.file, HOME)

    def test_pending_intent_preserves_numeric_base_before_and_after_api_on_restart(self):
        for base in ("3DGS project", "2.5 version migration"):
            for observed in (base, f"4.{base}"):
                with self.subTest(base=base, observed=observed):
                    save_title_intent(self.file, self.state(), FIRST, row(title=base), f"4.{base}")
                    reloaded = read_title_state(self.file, HOME)
                    current = remember_title_bases(listing(row(title=observed)), reloaded)["threads"][0]
                    self.assertEqual(title_base(current), base)
                    self.assertEqual(desired_title(entry(number=4), current), f"4.{base}")
                    self.assertEqual(desired_title(entry(number=9), current), f"9.{base}")

    def test_remembered_base_covers_pinned_items_without_reinterpreting_digit_prefix(self):
        current = remember_title_bases(listing(pinned=[row(title="4.3DGS project")]), self.remembered())
        self.assertEqual(current["pinnedThreads"][0]["numberingBaseTitle"], "3DGS project")
        self.assertEqual(desired_title(entry(number=4), current["pinnedThreads"][0]), "4.3DGS project")

    def test_user_renames_with_or_without_number_prefix_replace_cached_base(self):
        for title, expected in (("4.3DGS user rename", "3DGS user rename"),
                                ("4.새 사용자 제목", "새 사용자 제목"),
                                ("Plain user rename", "Plain user rename"),
                                ("2.5 version renamed", "2.5 version renamed")):
            with self.subTest(title=title):
                current = remember_title_bases(listing(row(title=title)), self.remembered())["threads"][0]
                self.assertEqual(title_base(current), expected)
                self.assertEqual(desired_title(entry(number=8), current), f"8.{expected}")

    def test_atomic_intent_replaces_only_after_private_complete_state_is_fsynced(self):
        original = self.state()
        self.file.write_text(json.dumps(original))
        self.file.chmod(0o644)
        before = self.file.read_bytes()
        replace = os.replace

        def replace_complete(temporary, destination):
            self.assertEqual(destination, self.file)
            self.assertEqual(self.file.read_bytes(), before)
            self.assertEqual(stat.S_IMODE(temporary.stat().st_mode), 0o600)
            pending = json.loads(temporary.read_text())
            self.assertEqual(pending["titles"][FIRST],
                             {"before": "3DGS project", "after": "4.3DGS project", "base": "3DGS project"})
            replace(temporary, destination)

        with patch.object(desktop_numbering.os, "replace", side_effect=replace_complete) as replaced, \
                patch.object(desktop_numbering.os, "fsync", wraps=os.fsync) as synced:
            save_title_intent(self.file, original, FIRST, row(title="3DGS project"), "4.3DGS project")
        replaced.assert_called_once()
        self.assertGreaterEqual(synced.call_count, 2)
        self.assertEqual(stat.S_IMODE(self.file.stat().st_mode), 0o600)
        self.assertEqual(list(self.root.glob(".*.tmp")), [])

    def test_failed_atomic_replace_keeps_original_file_and_removes_temporary_intent(self):
        self.file.write_text(json.dumps(self.state()))
        before = self.file.read_bytes()
        with patch.object(desktop_numbering.os, "replace", side_effect=OSError("Fixture replace failure")):
            with self.assertRaises(OSError):
                save_title_intent(self.file, self.state(), FIRST, row(title="3DGS project"), "4.3DGS project")
        self.assertEqual(self.file.read_bytes(), before)
        self.assertEqual(list(self.root.glob(".*.tmp")), [])


class AppToolsTests(unittest.TestCase):
    def client(self, incoming=b""):
        client = AppTools(Path("/unused/private.sock"), CALLER)
        client.connection = FramedSocket(incoming)
        return client

    def test_little_endian_transport_reassembles_fragmented_frames(self):
        client = self.client(frame(response({"metadata": "only"})))
        self.assertEqual(client.request("tools/list", {"threadStartKind": "all"}), {"metadata": "only"})
        self.assertEqual(client.connection.requests(),
                         [{"jsonrpc": "2.0", "id": 1, "method": "tools/list",
                           "params": {"threadStartKind": "all"}}])

    def test_rejects_invalid_response_identity_and_jsonrpc_version(self):
        for values in ({"identifier": 2}, {"jsonrpc": "1.0"}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                self.client(frame(response({}, **values))).request("tools/list", {})

    def test_rejects_zero_or_oversized_inbound_frames(self):
        for size in (0, desktop_numbering.MAX_FRAME + 1):
            with self.subTest(size=size), self.assertRaises(ValueError):
                self.client(struct.pack("<I", size)).request("tools/list", {})

    def test_rejects_oversized_outbound_frame_without_sending(self):
        client = self.client()
        with patch.object(desktop_numbering, "MAX_FRAME", 20), self.assertRaises(ValueError):
            client.request("tools/list", {"payload": "too large"})
        self.assertEqual(client.connection.sent, b"")

    def test_closed_or_error_response_fails(self):
        with self.assertRaises(ConnectionError):
            self.client(b"\x01\x00").request("tools/list", {})
        incoming = frame(response(error={"code": -32603, "message": "Rejected"}))
        with self.assertRaisesRegex(RuntimeError, "Rejected"):
            self.client(incoming).request("tools/list", {})

    def test_list_threads_returns_json_metadata_and_local_caller_context(self):
        current = listing(row())
        incoming = frame(response({"success": True,
                                   "contentItems": [{"type": "inputText", "text": json.dumps(current)}]}))
        client = self.client(incoming)
        self.assertEqual(client.call("list_threads", {"limit": 2000}), current)
        request = client.connection.requests()[0]
        self.assertEqual(request["method"], "tools/call")
        self.assertEqual(request["params"]["namespace"], "codex_app")
        self.assertEqual(request["params"]["callerSource"], "codex")
        self.assertEqual(request["params"]["hostId"], "local")
        self.assertEqual(request["params"]["threadId"], CALLER)
        self.assertEqual(request["params"]["arguments"], {"limit": 2000})

    def test_successful_plain_text_title_response_does_not_need_json(self):
        incoming = frame(response({"success": True,
                                   "contentItems": [{"type": "inputText", "text": "Renamed the conversation."}]}))
        client = self.client(incoming)
        client.call("set_thread_title", {"source": "codex", "threadId": FIRST, "title": "1. Title"})
        self.assertEqual(client.connection.requests()[0]["params"]["tool"], "set_thread_title")

    def test_rejected_title_and_missing_list_metadata_fail(self):
        for result in ({"success": False, "contentItems": []},
                       {"success": True, "contentItems": []}):
            with self.subTest(result=result), self.assertRaises((ValueError, RuntimeError)):
                self.client(frame(response(result))).call("list_threads", {})

    def test_disallows_other_tool_calls_before_transport(self):
        client = self.client()
        for name in ("set_thread_archived", "create_sidebar_section", "reorder_section"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                client.call(name, {})
        self.assertEqual(client.connection.sent, b"")

    def test_context_requires_private_owned_socket_and_supported_namespaces(self):
        tools = [{"name": name, "namespace": "codex_app"}
                 for name in ("list_threads", "set_thread_title")]
        transport = FramedSocket(frame(response({"tools": tools})))
        pipe = Mock()
        pipe.lstat.return_value = SimpleNamespace(st_mode=stat.S_IFSOCK | 0o600, st_uid=os.getuid())
        with patch.object(desktop_numbering.socket, "socket", return_value=transport):
            with AppTools(pipe, CALLER) as client:
                self.assertEqual(set(client.tools), {"list_threads", "set_thread_title"})
            self.assertTrue(transport.closed)

    def test_context_rejects_insecure_or_foreign_socket_without_connecting(self):
        for mode, owner in ((stat.S_IFSOCK | 0o666, os.getuid()),
                            (stat.S_IFSOCK | 0o775, os.getuid()),
                            (stat.S_IFREG | 0o600, os.getuid()),
                            (stat.S_IFLNK | 0o777, os.getuid()),
                            (stat.S_IFSOCK | 0o600, os.getuid() + 1)):
            pipe = Mock()
            pipe.lstat.return_value = SimpleNamespace(st_mode=mode, st_uid=owner)
            with self.subTest(mode=mode, owner=owner):
                with patch.object(desktop_numbering.socket, "socket") as constructor:
                    with self.assertRaises(ValueError):
                        AppTools(pipe, CALLER).__enter__()
                    constructor.assert_not_called()

    def test_context_closes_socket_when_required_namespace_is_missing(self):
        transport = FramedSocket(frame(response({"tools": [{"name": "list_threads", "namespace": "other"}]})))
        pipe = Mock()
        pipe.lstat.return_value = SimpleNamespace(st_mode=stat.S_IFSOCK | 0o600, st_uid=os.getuid())
        with patch.object(desktop_numbering.socket, "socket", return_value=transport):
            with self.assertRaises(ValueError):
                AppTools(pipe, CALLER).__enter__()
        self.assertTrue(transport.closed)


class PipeDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="dn-")
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.app_directory = self.root / "codex-app-tools"
        self.browser_directory = self.root / "codex-browser-use"
        self.app_directory.mkdir(mode=0o700)
        self.browser_directory.mkdir(mode=0o700)
        original_glob = Path.glob

        def fixture_glob(path, pattern):
            directories = {"/tmp/codex-app-tools": self.app_directory,
                           "/tmp/codex-browser-use": self.browser_directory}
            if str(path) not in directories:
                raise AssertionError(f"Unexpected real socket discovery: {path}")
            return original_glob(directories[str(path)], pattern)

        self.environment = patch.dict(os.environ, {}, clear=True)
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.discovery = patch.object(desktop_numbering.Path, "glob", fixture_glob)
        self.discovery.start()
        self.addCleanup(self.discovery.stop)

    def listener(self, path, mode=0o600):
        listener = socket.socket(socket.AF_UNIX)
        self.addCleanup(listener.close)
        listener.bind(str(path))
        path.chmod(mode)
        listener.listen(1)
        return listener

    def test_finds_private_app_tools_socket_without_an_inherited_environment_path(self):
        app_path = self.app_directory / f"{FIRST}.sock"
        browser_path = self.browser_directory / f"{SECOND}.sock"
        self.listener(app_path)
        self.listener(browser_path)
        os.utime(app_path, ns=(1, 1))
        os.utime(browser_path, ns=(2, 2))
        self.assertNotIn("CODEX_APP_TOOLS_PIPE_PATH", os.environ)
        self.assertEqual(pipe_candidates(), [app_path, browser_path])

    def test_rescans_service_environment_without_caching_previous_app_uuid(self):
        original = self.app_directory / f"{FIRST}.sock"
        first_listener = self.listener(original)
        self.assertEqual(pipe_candidates(), [original])
        first_listener.close()
        original.unlink()
        replacement = self.app_directory / f"{SECOND}.sock"
        self.listener(replacement)
        self.assertNotIn("CODEX_APP_TOOLS_PIPE_PATH", os.environ)
        self.assertEqual(pipe_candidates(), [replacement])
        self.assertEqual(pipe_candidates(), [replacement])

    def test_preserves_configured_path_priority_without_duplicate_discovery(self):
        app_path = self.app_directory / f"{FIRST}.sock"
        browser_path = self.browser_directory / f"{SECOND}.sock"
        self.listener(app_path)
        self.listener(browser_path)
        os.environ["CODEX_APP_TOOLS_PIPE_PATH"] = str(browser_path)
        self.assertEqual(pipe_candidates(), [browser_path, app_path])

    def test_discovery_rejects_0775_sockets_foreign_owners_symlinks_and_regular_files(self):
        private = self.app_directory / "private.sock"
        insecure = self.app_directory / "insecure.sock"
        foreign = self.app_directory / "foreign.sock"
        target = self.root / "symlink-target.sock"
        self.listener(private)
        self.listener(insecure, mode=0o775)
        self.listener(foreign)
        self.listener(target)
        (self.app_directory / "linked.sock").symlink_to(target)
        (self.app_directory / "regular.sock").write_text("Not a socket")
        original_lstat = Path.lstat

        def fixture_lstat(path):
            details = original_lstat(path)
            if path == foreign:
                return SimpleNamespace(st_mode=details.st_mode, st_uid=os.getuid() + 1,
                                       st_mtime_ns=details.st_mtime_ns)
            return details

        with patch.object(desktop_numbering.Path, "lstat", fixture_lstat):
            self.assertEqual(pipe_candidates(), [private])

    def test_stale_configured_socket_failure_falls_back_to_new_private_app_socket(self):
        stale_path = self.browser_directory / f"{FIRST}.sock"
        stale_listener = self.listener(stale_path)
        stale_listener.close()
        app_path = self.app_directory / f"{SECOND}.sock"
        listener = self.listener(app_path)
        listener.settimeout(2)
        os.environ["CODEX_APP_TOOLS_PIPE_PATH"] = str(stale_path)
        requests = []
        errors = []

        def serve():
            try:
                connection, _ = listener.accept()
                with connection:
                    connection.settimeout(2)

                    def receive(count):
                        pending = bytearray()
                        while len(pending) < count:
                            chunk = connection.recv(count - len(pending))
                            if not chunk:
                                raise ConnectionError("Fixture client disconnected")
                            pending.extend(chunk)
                        return pending

                    length = struct.unpack("<I", receive(4))[0]
                    request = json.loads(receive(length))
                    requests.append(request)
                    tools = [{"name": name, "namespace": "codex_app"}
                             for name in ("set_thread_title", "list_threads")]
                    connection.sendall(frame(response({"tools": tools}, identifier=request["id"])))
            except Exception as error:
                errors.append(error)

        worker = threading.Thread(target=serve, daemon=True)
        worker.start()
        args = SimpleNamespace(caller_thread_id=CALLER, bun=self.root / "unused-bun",
                               exporter=self.root / "unused-exporter.ts", codex_home=HOME,
                               dry_run=False, policy=self.root / "unused-policy.json")
        try:
            with patch.object(desktop_numbering, "snapshot_from_cli", return_value=snapshot()), \
                    patch.object(desktop_numbering, "read_desktop_metadata", return_value=listing()):
                result = sync_once(args)
        finally:
            worker.join(timeout=3)
        self.assertFalse(worker.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(result, {"planned": 0, "applied": 0, "automaticDesktopOrder": False})
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0]["method"], "tools/list")
        self.assertEqual(requests[0]["params"], {"threadStartKind": "all"})


class DesktopProjectTests(unittest.TestCase):
    def state(self, **overrides):
        return {"local-projects": {PROJECT: {"rootPaths": [WORKSPACE, "/test/second-root"]},
                                   "other-project": {"rootPaths": ["/other/workspace"]}},
                **overrides}

    def test_explicit_local_assignment_precedes_cwd_and_native_project(self):
        state = self.state(**{"thread-project-assignments": {
            FIRST: {"projectKind": "local", "projectId": "other-project"}}})
        self.assertEqual(desktop_project(FIRST, {"cwd": WORKSPACE, "project_id": PROJECT}, state),
                         "other-project")

    def test_explicit_invalid_or_nonlocal_assignment_does_not_fallback(self):
        for assignment in ({"projectKind": "local", "projectId": "missing"},
                           {"projectKind": "chatgpt", "projectId": PROJECT}):
            with self.subTest(assignment=assignment):
                state = self.state(**{"thread-project-assignments": {FIRST: assignment}})
                self.assertIsNone(desktop_project(FIRST, {"cwd": WORKSPACE}, state))

    def test_projectless_override_prevents_path_and_native_inference(self):
        state = self.state(**{"projectless-thread-ids": [FIRST]})
        self.assertIsNone(desktop_project(FIRST, {"cwd": WORKSPACE, "project_id": PROJECT}, state))

    def test_resolves_every_root_of_a_project_but_not_ambiguous_shared_roots(self):
        state = self.state()
        for workspace in (WORKSPACE, "/test/second-root"):
            with self.subTest(workspace=workspace):
                self.assertEqual(desktop_project(FIRST, {"cwd": workspace}, state), PROJECT)
        state["local-projects"]["other-project"]["rootPaths"].append(WORKSPACE)
        self.assertIsNone(desktop_project(FIRST, {"cwd": WORKSPACE}, state))

    def test_maps_native_project_id_to_unique_legacy_desktop_id(self):
        state = self.state(**{"app-server-project-id-by-legacy-project-id-by-host": {
            "local": {PROJECT: "native-project"}}})
        self.assertEqual(desktop_project(FIRST, {"cwd": "/unrelated", "project_id": "native-project"}, state),
                         PROJECT)

    def test_ambiguous_native_mapping_does_not_guess_a_legacy_project(self):
        state = self.state(**{"app-server-project-id-by-legacy-project-id-by-host": {
            "local": {PROJECT: "native-project"}, "remote": {"other-project": "native-project"}}})
        self.assertIsNone(desktop_project(FIRST, {"cwd": WORKSPACE, "project_id": "native-project"}, state))

    def test_direct_native_project_is_supported_but_unknown_native_id_does_not_regroup(self):
        self.assertEqual(desktop_project(FIRST, {"cwd": "/unrelated", "project_id": PROJECT}, self.state()), PROJECT)
        self.assertIsNone(desktop_project(FIRST, {"cwd": WORKSPACE, "project_id": "unknown"}, self.state()))
        self.assertIsNone(desktop_project(FIRST, {"cwd": "/unrelated"}, self.state()))


class DesktopMetadataTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.home = Path(self.directory.name)
        self.state = self.home / ".codex-global-state.json"
        self.state.write_text(json.dumps({"local-projects": {PROJECT: {"rootPaths": [WORKSPACE]}}}))
        self.index = self.home / "session_index.jsonl"
        self.index.write_text("")
        self.database = self.home / "state_5.sqlite"
        self.create_database(self.database)

    def create_database(self, path):
        connection = sqlite3.connect(path)
        try:
            connection.execute("CREATE TABLE threads (id TEXT PRIMARY KEY, archived INTEGER, rollout_path TEXT, "
                               "cwd TEXT, name TEXT, title TEXT, preview TEXT, history_mode TEXT, project_id TEXT)")
            connection.commit()
        finally:
            connection.close()

    def add_thread(self, identifier=FIRST, *, database=None, **overrides):
        rollout = self.home / f"{identifier}.jsonl"
        rollout.write_bytes(b"Fixture history must not be parsed or rewritten.\n")
        values = {"id": identifier, "archived": 0, "rollout_path": str(rollout),
                  "cwd": WORKSPACE, "name": "Database name", "title": "Generated title",
                  "preview": "Generated preview", "history_mode": "legacy", "project_id": None,
                  **overrides}
        connection = sqlite3.connect(database or self.database)
        try:
            connection.execute("INSERT INTO threads VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", tuple(values.values()))
            connection.commit()
        finally:
            connection.close()
        return rollout

    def test_legacy_index_last_valid_name_precedes_stale_database_name(self):
        self.add_thread()
        self.index.write_text("\n".join((json.dumps({"id": FIRST, "thread_name": "Older index name"}),
                                          "malformed record", "[]",
                                          json.dumps({"id": FIRST, "thread_name": "Latest index name"}),
                                          '{"incomplete":')))
        result = read_desktop_metadata(self.home, [FIRST])
        self.assertEqual(result, {"threads": [row(title="Latest index name")], "pinnedThreads": []})

    def test_paginated_database_name_ignores_stale_legacy_index(self):
        self.add_thread(history_mode="paginated", name="Current paginated name")
        self.index.write_text(json.dumps({"id": FIRST, "thread_name": "Stale legacy name"}))
        self.assertEqual(read_desktop_metadata(self.home, [FIRST])["threads"][0]["title"],
                         "Current paginated name")

    def test_unnamed_threads_fallback_to_title_then_preview_without_opening_rollout(self):
        self.add_thread(name=None, title="First generated title")
        self.add_thread(SECOND, name=None, title=None, preview="Second generated preview")
        result = read_desktop_metadata(self.home, [FIRST, SECOND])
        self.assertEqual([item["title"] for item in result["threads"]],
                         ["First generated title", "Second generated preview"])

    def test_archived_missing_rollout_absent_and_unrequested_threads_are_excluded(self):
        self.add_thread(archived=1)
        missing = self.add_thread(SECOND)
        missing.unlink()
        self.add_thread(CALLER)
        self.assertEqual(read_desktop_metadata(self.home, [FIRST, SECOND, "absent"])["threads"], [])

    def test_compressed_only_rollout_is_listed_and_planned_without_opening_or_decoding_history(self):
        rollout = self.add_thread(name="Compressed-only desktop title", history_mode="paginated")
        compressed = rollout.with_suffix(".jsonl.zst")
        compressed.write_bytes(b"Fixture is deliberately not valid Zstandard data.\x00\xff\n")
        rollout.unlink()
        paths = (self.database, self.state, self.index, compressed)
        before = {path: path.read_bytes() for path in paths}
        original_open = Path.open

        def metadata_only_open(path, *arguments, **options):
            self.assertNotIn(path, (rollout, compressed), "History content must not be opened")
            return original_open(path, *arguments, **options)

        with patch.object(desktop_numbering.Path, "open", metadata_only_open), \
                patch.object(desktop_numbering.subprocess, "run", side_effect=AssertionError("No decoder may run")) as decoder:
            current = read_desktop_metadata(self.home, [FIRST])
            self.assertEqual(current["threads"], [row(title="Compressed-only desktop title")])
            exported = snapshot(entry(number=4), codexHome=str(self.home))
            self.assertEqual(plan_changes(exported, current, self.home),
                             [(FIRST, "4.Compressed-only desktop title")])
        decoder.assert_not_called()
        self.assertFalse(rollout.exists())
        self.assertEqual({path: path.read_bytes() for path in paths}, before)

    def test_database_path_already_pointing_to_compressed_rollout_is_supported(self):
        compressed = self.home / f"{FIRST}.jsonl.zst"
        compressed.write_bytes(b"Another opaque compressed-history fixture")
        rollout = self.add_thread(rollout_path=str(compressed), name="Direct compressed path")
        rollout.unlink()
        before = compressed.read_bytes()
        self.assertEqual(read_desktop_metadata(self.home, [FIRST])["threads"],
                         [row(title="Direct compressed path")])
        self.assertEqual(compressed.read_bytes(), before)

    def test_missing_uncompressed_and_compressed_rollouts_remain_excluded(self):
        rollout = self.add_thread()
        compressed = rollout.with_suffix(".jsonl.zst")
        rollout.unlink()
        self.assertFalse(rollout.exists())
        self.assertFalse(compressed.exists())
        self.assertEqual(read_desktop_metadata(self.home, [FIRST])["threads"], [])
        compressed.mkdir()
        self.assertEqual(read_desktop_metadata(self.home, [FIRST])["threads"], [])

    def test_uses_numeric_latest_state_database(self):
        self.add_thread(name="Old schema name")
        latest = self.home / "state_10.sqlite"
        self.create_database(latest)
        self.add_thread(database=latest, name="Latest schema name")
        self.assertEqual(read_desktop_metadata(self.home, [FIRST])["threads"][0]["title"],
                         "Latest schema name")

    def test_sqlite_connection_is_read_only_and_all_source_bytes_stay_unchanged(self):
        rollout = self.add_thread()
        database = sqlite3.connect(self.database)
        try:
            database.execute("ALTER TABLE threads ADD COLUMN first_user_message TEXT DEFAULT 'Private fixture content'")
            database.commit()
        finally:
            database.close()
        paths = (self.database, self.state, self.index, rollout)
        before = {path: path.read_bytes() for path in paths}
        original_connect = sqlite3.connect
        statements = []

        def connect(address, **options):
            self.assertTrue(address.endswith("?mode=ro"))
            self.assertIs(options.get("uri"), True)
            connection = original_connect(address, **options)
            connection.set_trace_callback(statements.append)
            return connection

        with patch.object(desktop_numbering.sqlite3, "connect", side_effect=connect) as connection:
            self.assertEqual(len(read_desktop_metadata(self.home, [FIRST])["threads"]), 1)
        connection.assert_called_once()
        self.assertTrue(statements)
        self.assertTrue(all(statement.lstrip().upper().startswith("SELECT ") or
                            statement == "PRAGMA table_info(threads)" for statement in statements))
        queries = [statement for statement in statements if statement.lstrip().upper().startswith("SELECT ")]
        self.assertTrue(queries)
        self.assertTrue(all("SELECT *" not in statement.upper() and "first_user_message" not in statement
                            for statement in queries))
        self.assertEqual({path: path.read_bytes() for path in paths}, before)

    def test_reads_more_than_fifty_requested_native_threads_without_sidebar_list_limit(self):
        identifiers = [f"{index:08x}-1111-4111-8111-111111111111" for index in range(60)]
        for identifier in identifiers:
            self.add_thread(identifier)
        self.assertEqual([item["id"] for item in read_desktop_metadata(self.home, identifiers)["threads"]],
                         identifiers)

    def test_legacy_schema_without_optional_columns_uses_index_name_and_root_assignment(self):
        older = self.home / "state_10.sqlite"
        database = sqlite3.connect(older)
        rollout = self.home / "old-rollout.jsonl"
        rollout.touch()
        try:
            database.execute("CREATE TABLE threads (id, rollout_path, cwd, archived)")
            database.execute("INSERT INTO threads VALUES (?, ?, ?, 0)", (FIRST, str(rollout), WORKSPACE))
            database.commit()
        finally:
            database.close()
        self.index.write_text(json.dumps({"id": FIRST, "thread_name": "Older schema index title"}))
        self.assertEqual(read_desktop_metadata(self.home, [FIRST])["threads"],
                         [row(title="Older schema index title")])

    def test_missing_required_database_columns_fail_closed(self):
        changed = self.home / "state_10.sqlite"
        database = sqlite3.connect(changed)
        try:
            database.execute("CREATE TABLE threads (id)")
            database.commit()
        finally:
            database.close()
        with self.assertRaisesRegex(ValueError, "schema changed"):
            read_desktop_metadata(self.home, [FIRST])

    def test_missing_database_fails_without_creating_a_new_database(self):
        self.database.unlink()
        with self.assertRaises(ValueError):
            read_desktop_metadata(self.home, [FIRST])
        self.assertEqual(list(self.home.glob("state_*.sqlite")), [])

    def test_invalid_desktop_state_fails_without_regrouping_or_rewriting(self):
        self.add_thread()
        self.state.write_text("not valid JSON")
        before = self.state.read_bytes()
        with self.assertRaises(ValueError):
            read_desktop_metadata(self.home, [FIRST])
        self.assertEqual(self.state.read_bytes(), before)

    def test_projectless_member_stays_projectless_in_metadata(self):
        self.add_thread()
        state = json.loads(self.state.read_text())
        state["projectless-thread-ids"] = [FIRST]
        self.state.write_text(json.dumps(state))
        self.assertIsNone(read_desktop_metadata(self.home, [FIRST])["threads"][0]["projectId"])


class SyncTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.policy = Path(self.directory.name) / "policy.json"
        self.policy.write_bytes(b'{"version":1}')
        self.digest = hashlib.sha256(self.policy.read_bytes()).hexdigest()
        self.args = SimpleNamespace(caller_thread_id=CALLER, bun=Path("/fake/bun"),
                                    exporter=Path("/fake/exporter.ts"), codex_home=HOME,
                                    policy=self.policy, dry_run=False)
        self.app = MagicMock()
        self.app.__enter__.return_value = self.app
        self.metadata = Mock()

    def run_sync(self, exported):
        with patch.object(desktop_numbering, "pipe_candidates", return_value=[Path("/fake/app.sock")]), \
                patch.object(desktop_numbering, "AppTools", return_value=self.app), \
                patch.object(desktop_numbering, "read_desktop_metadata", self.metadata), \
                patch.object(desktop_numbering, "snapshot_from_cli", return_value=exported):
            return sync_once(self.args)

    def exported(self, *entries, **overrides):
        return snapshot(*entries, policyDigest=self.digest, **overrides)

    def setters(self):
        return [call for call in self.app.call.call_args_list if call.args[0] == "set_thread_title"]

    def test_dry_run_lists_metadata_but_does_not_set_titles_or_sidebar_preferences(self):
        self.args.dry_run = True
        self.metadata.return_value = listing(row())
        self.assertEqual(self.run_sync(self.exported(entry())),
                         {"planned": 1, "applied": 0, "automaticDesktopOrder": False})
        self.metadata.assert_called_once_with(HOME, [FIRST])
        self.app.call.assert_not_called()
        self.assertFalse((self.policy.parent / "desktop-numbering-titles.json").exists())

    def test_policy_digest_change_before_first_write_stops_all_changes(self):
        self.metadata.return_value = listing(row())
        exported = self.exported(entry())
        self.policy.write_bytes(b'{"version":2}')
        with self.assertRaisesRegex(RuntimeError, "organization changed"):
            self.run_sync(exported)
        self.assertEqual(self.setters(), [])

    def test_policy_digest_change_after_first_write_stops_remaining_changes(self):
        exported = self.exported(entry(), entry(SECOND, 2))
        current = listing(row(), row(SECOND, "Second title"))
        self.metadata.return_value = current

        def call(name, arguments):
            if name == "set_thread_title":
                self.policy.write_bytes(b'{"version":2}')
                return "Renamed"
            return current

        self.app.call.side_effect = call
        with self.assertRaisesRegex(RuntimeError, "organization changed"):
            self.run_sync(exported)
        self.assertEqual(len(self.setters()), 1)
        self.assertEqual(self.setters()[0].args[1]["threadId"], FIRST)

    def test_revalidates_recent_user_rename_before_writing(self):
        self.metadata.side_effect = [listing(row()), listing(row(title="Fresh user rename"))]
        self.assertEqual(self.run_sync(self.exported(entry())),
                         {"planned": 1, "applied": 0, "automaticDesktopOrder": False})
        self.assertEqual(self.setters(), [])

    def test_revalidates_project_and_workspace_before_writing(self):
        for changed in (row(projectId="moved"), row(cwd="/moved/workspace")):
            with self.subTest(changed=changed):
                self.app.reset_mock()
                self.metadata.side_effect = [listing(row()), listing(changed)]
                self.assertEqual(self.run_sync(self.exported(entry()))["applied"], 0)
                self.assertEqual(self.setters(), [])

    def test_applies_only_requested_title_and_repeated_sync_is_idempotent(self):
        current = listing(row())

        def call(name, arguments):
            if name == "set_thread_title":
                current["threads"][0]["title"] = arguments["title"]
                return "Renamed"
            return copy.deepcopy(current)

        self.app.call.side_effect = call
        self.metadata.side_effect = lambda *_: copy.deepcopy(current)
        self.assertEqual(self.run_sync(self.exported(entry()))["applied"], 1)
        self.assertEqual(self.run_sync(self.exported(entry()))["applied"], 0)
        self.assertEqual(len(self.setters()), 1)
        self.assertEqual(self.setters()[0].args,
                         ("set_thread_title", {"source": "codex", "threadId": FIRST,
                                               "title": "1.Current desktop title"}))
        self.assertEqual({call.args[0] for call in self.app.call.call_args_list},
                         {"set_thread_title"})

    def test_numeric_bases_survive_success_failure_lost_ack_and_restart_without_duplicate_prefix(self):
        state_file = self.policy.parent / "desktop-numbering-titles.json"
        for base in ("3DGS project", "2.5 version migration"):
            for outcome in ("success", "failure", "lost-ack"):
                with self.subTest(base=base, outcome=outcome):
                    state_file.unlink(missing_ok=True)
                    self.app.reset_mock()
                    self.metadata.reset_mock(side_effect=True)
                    current = listing(row(title=base))
                    self.metadata.side_effect = lambda *_: copy.deepcopy(current)
                    attempts = []

                    def call(name, arguments):
                        self.assertEqual(name, "set_thread_title")
                        self.assertEqual(arguments["title"], f"1.{base}")
                        persisted = read_title_state(state_file, HOME)["titles"][FIRST]
                        self.assertEqual(persisted["base"], base)
                        self.assertEqual(persisted["after"], arguments["title"])
                        self.assertEqual(stat.S_IMODE(state_file.stat().st_mode), 0o600)
                        attempts.append(arguments["title"])
                        if outcome != "failure" or len(attempts) > 1:
                            current["threads"][0]["title"] = arguments["title"]
                        if outcome != "success" and len(attempts) == 1:
                            raise RuntimeError(f"Fixture {outcome}")
                        return {"content": ["Renamed"]}

                    self.app.call.side_effect = call
                    if outcome == "success":
                        self.assertEqual(self.run_sync(self.exported(entry()))["applied"], 1)
                    else:
                        with self.assertRaisesRegex(RuntimeError, f"Fixture {outcome}"):
                            self.run_sync(self.exported(entry()))
                    restarted = self.run_sync(self.exported(entry()))
                    self.assertEqual(restarted["applied"], 1 if outcome == "failure" else 0)
                    self.assertEqual(current["threads"][0]["title"], f"1.{base}")
                    self.assertEqual(read_title_state(state_file, HOME)["titles"][FIRST]["base"], base)
                    self.assertEqual(self.run_sync(self.exported(entry()))["applied"], 0)
                    self.assertEqual(len(attempts), 2 if outcome == "failure" else 1)

    def test_intent_write_failure_prevents_any_app_title_api_call(self):
        self.metadata.return_value = listing(row(title="3DGS project"))
        with patch.object(desktop_numbering.os, "replace", side_effect=OSError("Fixture persistence failure")):
            with self.assertRaisesRegex(RuntimeError, "Fixture persistence failure"):
                self.run_sync(self.exported(entry()))
        self.assertEqual(self.setters(), [])
        self.assertFalse((self.policy.parent / "desktop-numbering-titles.json").exists())


if __name__ == "__main__":
    unittest.main()

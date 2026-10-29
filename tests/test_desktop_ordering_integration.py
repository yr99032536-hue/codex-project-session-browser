import copy
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "manager"))
import desktop_numbering
from desktop_numbering import apply_project_orders, read_project_orders


FIRST = "11111111-1111-4111-8111-111111111111"
SECOND = "22222222-2222-4222-8222-222222222222"
THIRD = "33333333-3333-4333-8333-333333333333"
FOURTH = "44444444-4444-4444-8444-444444444444"
PROJECT = "desktop-project-alpha"
HOME = Path("/unused/codex-home")
WORKSPACE = "/unused/project-workspace"


class OrderingAppFixture:
    def __init__(self, identifiers=(FIRST, SECOND, THIRD), *, manual=True):
        self.rows = {identifier: {"id": identifier, "title": f"Existing {index}",
                                  "kind": "codex", "hostId": "local", "projectId": PROJECT,
                                  "cwd": WORKSPACE, "archived": False}
                     for index, identifier in enumerate(identifiers, 1)}
        self.orders = {PROJECT: list(reversed(identifiers))}
        self.sidebar = {"pinnedThreads": [], "sections": [{"sectionId": "projects", "itemKeys": []}],
                        "unavailableHosts": [], "unavailableSources": [],
                        "sidebarPreferences": {"sorting": {"chats": "manual" if manual else "updated_at"}}}
        self.tools = {
            "move_thread_to_project": {"namespace": "codex_app", "inputSchema": {
                "properties": {"beforeThreadId": {"type": "string"}}}},
            "update_sidebar_preferences": {"namespace": "codex_app"},
        }
        self.calls = []
        self.list_count = 0
        self.metadata_count = 0
        self.on_list = None
        self.on_metadata = None
        self.on_move = None
        self.persist_moves = True
        self.persist_preferences = True

    def call(self, name, arguments):
        self.calls.append((name, copy.deepcopy(arguments)))
        if name == "list_threads":
            if arguments != {"limit": 1}:
                raise AssertionError("Sidebar metadata must use the supported one-thread limit")
            self.list_count += 1
            if self.on_list:
                self.on_list(self.list_count)
            return copy.deepcopy(self.sidebar)
        if name == "update_sidebar_preferences":
            if arguments != {"sorting": {"chats": "manual"}}:
                raise AssertionError("Only the shared chat sort preference may change")
            if self.persist_preferences:
                self.sidebar["sidebarPreferences"]["sorting"]["chats"] = "manual"
            return {"success": True}
        if name == "move_thread_to_project":
            expected = {"source", "hostId", "threadId", "projectId", "beforeThreadId"}
            if set(arguments) != expected or arguments["source"] != "codex" or arguments["hostId"] != "local":
                raise AssertionError("Ordering must use a local, relative, same-project move only")
            source, anchor = arguments["threadId"], arguments["beforeThreadId"]
            project = arguments["projectId"]
            if self.rows[source]["projectId"] != project or self.rows[anchor]["projectId"] != project:
                raise AssertionError("Fixture refuses project reassignment")
            if self.persist_moves:
                remaining = [identifier for identifier in self.orders[project] if identifier != source]
                if anchor not in remaining:
                    remaining.append(anchor)
                remaining.insert(remaining.index(anchor), source)
                self.orders[project] = remaining
            if self.on_move:
                self.on_move(source, anchor)
            return {"success": True}
        raise AssertionError(f"Unexpected app mutation or metadata request: {name}")

    def metadata(self, codex_home, identifiers):
        if codex_home != HOME:
            raise AssertionError("Unexpected metadata home")
        self.metadata_count += 1
        if self.on_metadata:
            self.on_metadata(self.metadata_count)
        return {"threads": [copy.deepcopy(self.rows[identifier]) for identifier in identifiers
                            if identifier in self.rows and not self.rows[identifier].get("archived")],
                "pinnedThreads": []}

    def saved_orders(self, codex_home, projects):
        if codex_home != HOME:
            raise AssertionError("Unexpected saved-order home")
        return {project: list(self.orders.get(project, [])) for project in projects}

    def writes(self, name=None):
        return [(method, arguments) for method, arguments in self.calls
                if method != "list_threads" and (name is None or method == name)]


class DesktopOrderingIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="desktop-ordering-test-")
        self.addCleanup(self.directory.cleanup)
        self.policy = Path(self.directory.name) / "policy.json"
        self.policy.write_bytes(b'{"version":1,"fixture":true}\n')
        self.args = SimpleNamespace(codex_home=HOME, policy=self.policy)
        self.app = OrderingAppFixture()

    def snapshot(self, identifiers=(FIRST, SECOND, THIRD)):
        entries = [{"threadId": identifier, "origin": "shared" if index == 2 else "codex",
                    "projectId": PROJECT, "cwd": WORKSPACE, "number": index,
                    "title": f"{index}. Common CLI title"}
                   for index, identifier in enumerate(identifiers, 1)]
        return {"version": 1, "codexHome": str(HOME), "nativeCount": len(entries),
                "policyDigest": hashlib.sha256(self.policy.read_bytes()).hexdigest(), "entries": entries}

    def apply(self, snapshot=None, *, dry_run=False):
        exported = self.snapshot() if snapshot is None else snapshot
        with patch.object(desktop_numbering, "read_desktop_metadata", side_effect=self.app.metadata), \
                patch.object(desktop_numbering, "read_project_orders", side_effect=self.app.saved_orders):
            return apply_project_orders(self.args, self.app, exported, dry_run=dry_run)

    def test_only_same_project_local_relative_moves_are_sent_and_snapshot_is_preserved(self):
        exported = self.snapshot()
        before = copy.deepcopy(exported)
        result = self.apply(exported)
        self.assertEqual(result, {"orderedProjects": 1, "orderMoves": 2})
        self.assertEqual(self.app.orders[PROJECT], [FIRST, SECOND, THIRD])
        self.assertEqual(self.app.writes(), [
            ("move_thread_to_project", {"source": "codex", "hostId": "local", "threadId": SECOND,
                                        "projectId": PROJECT, "beforeThreadId": THIRD}),
            ("move_thread_to_project", {"source": "codex", "hostId": "local", "threadId": FIRST,
                                        "projectId": PROJECT, "beforeThreadId": SECOND}),
        ])
        self.assertEqual(exported, before)

    def test_already_ordered_managed_subsequence_causes_no_write_calls_on_repeated_runs(self):
        self.app.orders[PROJECT] = ["archived-id", FIRST, "unmanaged-id", SECOND, THIRD]
        for _ in range(2):
            self.assertEqual(self.apply(), {"orderedProjects": 1, "orderMoves": 0})
        self.assertEqual(self.app.writes(), [])

    def test_manual_sort_is_enabled_through_supported_api_once_and_then_left_unchanged(self):
        self.app = OrderingAppFixture(manual=False)
        self.assertEqual(self.apply()["orderMoves"], 2)
        self.assertEqual(self.apply()["orderMoves"], 0)
        self.assertEqual(self.app.writes("update_sidebar_preferences"),
                         [("update_sidebar_preferences", {"sorting": {"chats": "manual"}})])
        writes = [name for name, _ in self.app.writes()]
        self.assertEqual(writes[0], "update_sidebar_preferences")

    def test_already_stored_order_still_requires_manual_sort_but_no_moves(self):
        self.app = OrderingAppFixture(manual=False)
        self.app.orders[PROJECT] = [FIRST, SECOND, THIRD]
        self.assertEqual(self.apply(), {"orderedProjects": 1, "orderMoves": 0})
        self.assertEqual(self.app.writes(), [("update_sidebar_preferences", {"sorting": {"chats": "manual"}})])

    def test_unacknowledged_manual_sort_setting_blocks_conversation_moves(self):
        self.app = OrderingAppFixture(manual=False)
        self.app.persist_preferences = False
        with self.assertRaisesRegex(ValueError, "did not enable manual"):
            self.apply()
        self.assertEqual(self.app.writes("move_thread_to_project"), [])

    def test_new_numbered_conversation_is_added_to_common_order_on_next_run(self):
        self.app = OrderingAppFixture((FIRST, SECOND))
        self.apply(self.snapshot((FIRST, SECOND)))
        self.app.rows[THIRD] = {**self.app.rows[FIRST], "id": THIRD, "title": "New conversation"}
        self.app.orders[PROJECT].insert(0, THIRD)
        self.assertEqual(self.apply()["orderMoves"], 2)
        self.assertEqual(self.app.orders[PROJECT], [FIRST, SECOND, THIRD])
        before = len(self.app.writes())
        self.assertEqual(self.apply()["orderMoves"], 0)
        self.assertEqual(len(self.app.writes()), before)

    def test_dry_run_does_not_change_preferences_orders_policy_or_create_files(self):
        self.app = OrderingAppFixture(manual=False)
        before = copy.deepcopy((self.app.sidebar, self.app.orders))
        policy = self.policy.read_bytes()
        result = self.apply(dry_run=True)
        self.assertEqual(result, {"orderMovesPlanned": 2, "manualSortRequired": True})
        self.assertEqual((self.app.sidebar, self.app.orders), before)
        self.assertEqual(self.app.writes(), [])
        self.assertEqual(self.policy.read_bytes(), policy)
        self.assertEqual(list(self.policy.parent.iterdir()), [self.policy])

    def test_pinned_and_custom_section_tasks_are_never_sources_or_anchors(self):
        self.app = OrderingAppFixture((FIRST, SECOND, THIRD, FOURTH))
        self.app.sidebar["pinnedThreads"] = [copy.deepcopy(self.app.rows[SECOND])]
        self.app.sidebar["sections"].append({"sectionId": "custom-section", "itemKeys": [
            f"codex:thread:local:{THIRD}"]})
        self.assertEqual(self.apply(self.snapshot((FIRST, SECOND, THIRD, FOURTH)))["orderMoves"], 1)
        moves = self.app.writes("move_thread_to_project")
        self.assertEqual([(arguments["threadId"], arguments["beforeThreadId"]) for _, arguments in moves],
                         [(FIRST, FOURTH)])
        self.assertIn(SECOND, self.app.orders[PROJECT])
        self.assertIn(THIRD, self.app.orders[PROJECT])
        self.assertEqual(self.app.sidebar["pinnedThreads"][0]["id"], SECOND)
        self.assertEqual(self.app.sidebar["sections"][-1]["itemKeys"], [f"codex:thread:local:{THIRD}"])

    def test_pin_or_custom_section_change_during_ordering_blocks_writes(self):
        for protection in ("pinned", "custom"):
            with self.subTest(protection=protection):
                self.app = OrderingAppFixture()

                def change(count):
                    if count == 2:
                        if protection == "pinned":
                            self.app.sidebar["pinnedThreads"] = [copy.deepcopy(self.app.rows[SECOND])]
                        else:
                            self.app.sidebar["sections"].append({"sectionId": "new-custom", "itemKeys": [
                                f"codex:thread:local:{SECOND}"]})

                self.app.on_list = change
                with self.assertRaisesRegex(ValueError, "pinned state or section changed"):
                    self.apply()
                self.assertEqual(self.app.writes(), [])

    def test_metadata_change_before_first_move_blocks_writes(self):
        for field, value in (("cwd", "/different/workspace"), ("projectId", "different-project"),
                             ("hostId", "remote"), ("kind", "chatgpt")):
            with self.subTest(field=field):
                self.app = OrderingAppFixture()

                def change(count):
                    if count == 2:
                        self.app.rows[SECOND][field] = value

                self.app.on_metadata = change
                with self.assertRaisesRegex(ValueError, "membership.*changed"):
                    self.apply()
                self.assertEqual(self.app.writes(), [])

    def test_policy_digest_mismatch_before_start_blocks_every_app_call(self):
        exported = self.snapshot()
        self.policy.write_bytes(b'{"version":2}')
        with self.assertRaisesRegex(ValueError, "CLI organization changed"):
            self.apply(exported)
        self.assertEqual(self.app.calls, [])

    def test_policy_change_after_initial_read_blocks_conversation_moves(self):
        def change(count):
            if count == 1:
                self.policy.write_bytes(b'{"version":2}')

        exported = self.snapshot()
        self.app.on_list = change
        with self.assertRaisesRegex(ValueError, "CLI organization changed"):
            self.apply(exported)
        self.assertEqual(self.app.writes(), [])

    def test_policy_change_during_listing_also_blocks_manual_sort_preference_write(self):
        self.app = OrderingAppFixture(manual=False)

        def change(count):
            if count == 1:
                self.policy.write_bytes(b'{"version":2}')

        exported = self.snapshot()
        self.app.on_list = change
        with self.assertRaisesRegex(ValueError, "CLI organization changed"):
            self.apply(exported)
        self.assertEqual(self.app.writes(), [])

    def test_post_move_membership_change_stops_all_remaining_moves(self):
        self.app.on_move = lambda source, anchor: self.app.rows[source].update(projectId="unexpected-project")
        with self.assertRaisesRegex(ValueError, "unexpectedly changed task membership"):
            self.apply()
        self.assertEqual(len(self.app.writes("move_thread_to_project")), 1)
        self.assertEqual(self.app.writes()[0][1]["threadId"], SECOND)

    def test_manual_sort_change_after_first_move_stops_all_remaining_moves(self):
        def change(count):
            if count == 3:
                self.app.sidebar["sidebarPreferences"]["sorting"]["chats"] = "updated_at"

        self.app.on_list = change
        with self.assertRaisesRegex(ValueError, "App sorting changed"):
            self.apply()
        self.assertEqual(len(self.app.writes("move_thread_to_project")), 1)

    def test_missing_relative_ordering_capability_causes_no_app_writes(self):
        variants = ({}, {"beforeThreadId": {"type": "number"}}, {"beforeThreadId": {"type": ["string", "null"]}})
        for properties in variants:
            with self.subTest(properties=properties):
                self.app = OrderingAppFixture()
                self.app.tools["move_thread_to_project"]["inputSchema"]["properties"] = properties
                with self.assertRaisesRegex(ValueError, "relative ordering"):
                    self.apply()
                self.assertEqual(self.app.calls, [])

    def test_untrusted_tool_namespace_is_rejected_before_any_app_call(self):
        for name in ("move_thread_to_project", "update_sidebar_preferences"):
            with self.subTest(name=name):
                self.app = OrderingAppFixture()
                self.app.tools[name]["namespace"] = "unrelated_app"
                with self.assertRaisesRegex(ValueError, "supported"):
                    self.apply()
                self.assertEqual(self.app.calls, [])

    def test_unmanaged_archived_order_ids_and_their_relative_order_are_preserved(self):
        self.app.orders[PROJECT] = ["archived-id", THIRD, "unmanaged-id", SECOND, FIRST]
        self.apply()
        self.assertEqual(self.app.orders[PROJECT], ["archived-id", FIRST, SECOND, THIRD, "unmanaged-id"])
        touched = {arguments[key] for _, arguments in self.app.writes("move_thread_to_project")
                   for key in ("threadId", "beforeThreadId")}
        self.assertEqual(touched, {FIRST, SECOND, THIRD})

    def test_failed_server_persistence_defers_verification_without_waiting_or_unbounded_moves(self):
        self.app.persist_moves = False
        with patch.object(desktop_numbering.time, "monotonic", side_effect=[0, 10]), \
                patch.object(desktop_numbering.time, "sleep") as sleep:
            with self.assertRaisesRegex(ValueError, "not persisted.*deferring verification"):
                self.apply()
        sleep.assert_not_called()
        self.assertEqual(len(self.app.writes("move_thread_to_project")), 2)
        self.assertEqual(self.app.orders[PROJECT], [THIRD, SECOND, FIRST])

    def test_incomplete_protection_metadata_fails_closed_without_setting_preferences(self):
        self.app = OrderingAppFixture(manual=False)
        self.app.sidebar.pop("sections")
        with self.assertRaisesRegex(ValueError, "sections"):
            self.apply()
        self.assertEqual(self.app.writes(), [])

    def test_no_eligible_pair_does_not_change_global_sorting_or_move_protected_task(self):
        self.app = OrderingAppFixture((FIRST, SECOND), manual=False)
        self.app.sidebar["pinnedThreads"] = [copy.deepcopy(self.app.rows[SECOND])]
        self.assertEqual(self.apply(self.snapshot((FIRST, SECOND))), {"orderedProjects": 0, "orderMoves": 0})
        self.assertEqual(self.app.writes(), [])
        self.assertEqual(self.app.sidebar["sidebarPreferences"]["sorting"]["chats"], "updated_at")

    def test_membership_change_while_enabling_manual_sort_blocks_all_moves(self):
        self.app = OrderingAppFixture(manual=False)

        def change(count):
            if count == 2:
                self.app.rows[SECOND]["cwd"] = "/changed/workspace"

        self.app.on_metadata = change
        with self.assertRaisesRegex(ValueError, "membership changed while enabling"):
            self.apply()
        self.assertEqual(self.app.writes("move_thread_to_project"), [])
        self.assertEqual(len(self.app.writes("update_sidebar_preferences")), 1)


class SavedProjectOrderReadTests(unittest.TestCase):
    def test_linked_projects_are_not_reported_sorted_from_their_invisible_native_counterpart(self):
        for linked_present in (False, True):
            with self.subTest(linked_present=linked_present):
                state = {
                    "local-projects": {PROJECT: {"chatGptBacking": {
                        "accountId": "account", "userId": "user", "projectId": "g-p-project"}}},
                    "sidebar-project-thread-orders": {PROJECT: {"threadIds": [FIRST, SECOND]}},
                }
                if linked_present:
                    state["sidebar-project-thread-orders"]['linked:["account","user","g-p-project"]'] = {
                        "threadIds": [f"codex:thread:local:{SECOND}", f"codex:thread:local:{FIRST}"]}
                with patch.object(desktop_numbering.Path, "read_text", return_value=json.dumps(state)):
                    with self.assertRaisesRegex(ValueError, "ChatGPT-linked"):
                        read_project_orders(HOME, [PROJECT])

    def test_reads_only_requested_legacy_keys_without_reading_linked_or_unrelated_orders(self):
        state = {"sidebar-project-thread-orders": {PROJECT: {"threadIds": [FIRST, SECOND]},
                                                   "other": {"threadIds": ["untouched"]},
                                                   'linked:["account","user","g-p-project"]': {"threadIds": ["cloud-key"]}}}
        with patch.object(desktop_numbering.Path, "read_text", return_value=json.dumps(state)) as read:
            self.assertEqual(read_project_orders(HOME, [PROJECT, "new-project"]),
                             {PROJECT: [FIRST, SECOND], "new-project": []})
        read.assert_called_once_with()
        self.assertEqual(state["sidebar-project-thread-orders"]["other"]["threadIds"], ["untouched"])

    def test_rejects_malformed_or_duplicate_saved_orders_without_writing_files(self):
        for order in (None, {}, {"threadIds": "not a list"}, {"threadIds": [FIRST, FIRST]},
                      {"threadIds": [FIRST, ""]}, {"threadIds": [FIRST, 2]}):
            with self.subTest(order=order):
                state = {"sidebar-project-thread-orders": {PROJECT: order}}
                with patch.object(desktop_numbering.Path, "read_text", return_value=json.dumps(state)):
                    with self.assertRaises(ValueError):
                        read_project_orders(HOME, [PROJECT])


if __name__ == "__main__":
    unittest.main()

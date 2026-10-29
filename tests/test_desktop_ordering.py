import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "manager"))
from desktop_ordering import plan_project_orders, relative_moves


FIRST = "11111111-1111-4111-8111-111111111111"
SECOND = "22222222-2222-4222-8222-222222222222"
THIRD = "33333333-3333-4333-8333-333333333333"
FOURTH = "44444444-4444-4444-8444-444444444444"
PROJECT = "local-project"
OTHER_PROJECT = "other-project"
CWD = "/test/workspace"


def entry(identifier, number, **overrides):
    return {"threadId": identifier, "number": number, "projectId": PROJECT,
            "cwd": CWD, "origin": "codex", **overrides}


def snapshot(*entries, **overrides):
    return {"version": 1, "nativeCount": len(entries), "entries": list(entries), **overrides}


def row(identifier, **overrides):
    return {"id": identifier, "kind": "codex", "hostId": "local", "projectId": PROJECT,
            "cwd": CWD, "title": "Current title is not an ordering authority", **overrides}


def listing(*rows, pinned=()):
    return {"threads": list(rows), "pinnedThreads": list(pinned)}


def sidebar(pinned=(), sections=(), **overrides):
    return {"pinnedThreads": list(pinned), "sections": list(sections),
            "unavailableHosts": [], "unavailableSources": [], **overrides}


def section(identifier, *items):
    return {"sectionId": identifier, "itemKeys": list(items)}


class ProjectOrderTests(unittest.TestCase):
    def test_uses_numeric_cli_order_not_desktop_titles_or_row_order(self):
        exported = snapshot(entry(FIRST, 10), entry(SECOND, 2), entry(THIRD, 1))
        current = listing(row(FIRST, title="1. Wrong desktop order"), row(SECOND), row(THIRD))
        self.assertEqual(plan_project_orders(exported, current, sidebar()),
                         {PROJECT: [THIRD, SECOND, FIRST]})

    def test_new_conversation_with_next_cli_number_goes_last(self):
        exported = snapshot(entry(THIRD, 3), entry(SECOND, 2), entry(FIRST, 1))
        current = listing(row(THIRD), row(FIRST), row(SECOND))
        self.assertEqual(plan_project_orders(exported, current, sidebar()),
                         {PROJECT: [FIRST, SECOND, THIRD]})

    def test_pinned_and_custom_tasks_are_never_included(self):
        exported = snapshot(entry(FIRST, 1), entry(SECOND, 2), entry(THIRD, 3), entry(FOURTH, 4))
        current = listing(row(FIRST), row(SECOND), row(THIRD), row(FOURTH))
        app = sidebar(pinned=[row(FIRST)], sections=[
            section("custom-project", f"codex:thread:local:{SECOND}"),
            section("chats", f"codex:thread:local:{THIRD}"),
        ])
        self.assertEqual(plan_project_orders(exported, current, app), {PROJECT: [THIRD, FOURTH]})

    def test_pinned_section_and_metadata_listing_pins_are_also_protected(self):
        exported = snapshot(entry(FIRST, 1), entry(SECOND, 2), entry(THIRD, 3))
        current = listing(row(SECOND), row(THIRD), pinned=[row(FIRST)])
        app = sidebar(sections=[section("pinned", f"codex:thread:local:{SECOND}")])
        self.assertEqual(plan_project_orders(exported, current, app), {})

    def test_builtin_sections_do_not_exclude_normal_project_tasks(self):
        exported = snapshot(entry(FIRST, 1), entry(SECOND, 2))
        app = sidebar(sections=[section(identifier, f"codex:thread:local:{FIRST}")
                                for identifier in ["threads", "projects", "chats", "agents", "orbit"]])
        self.assertEqual(plan_project_orders(exported, listing(row(FIRST), row(SECOND)), app),
                         {PROJECT: [FIRST, SECOND]})

    def test_project_items_inside_custom_sections_do_not_protect_unrelated_tasks(self):
        exported = snapshot(entry(FIRST, 1), entry(SECOND, 2))
        app = sidebar(sections=[section("custom", f"codex:project:{FIRST}")])
        self.assertEqual(plan_project_orders(exported, listing(row(FIRST), row(SECOND)), app),
                         {PROJECT: [FIRST, SECOND]})

    def test_chatgpt_remote_and_wrong_origin_tasks_are_excluded(self):
        for overrides, exported_overrides in [({"kind": "chatgpt"}, {}), ({"hostId": "durable"}, {}),
                                                ({}, {"origin": "gjc"})]:
            with self.subTest(overrides=overrides, exported_overrides=exported_overrides):
                exported = snapshot(entry(FIRST, 1, **exported_overrides), entry(SECOND, 2), entry(THIRD, 3))
                current = listing(row(FIRST, **overrides), row(SECOND), row(THIRD))
                self.assertEqual(plan_project_orders(exported, current, sidebar()), {PROJECT: [SECOND, THIRD]})

    def test_project_or_workspace_moved_after_export_is_excluded(self):
        for overrides in [{"projectId": OTHER_PROJECT}, {"projectId": None}, {"cwd": "/different/workspace"}]:
            with self.subTest(overrides=overrides):
                exported = snapshot(entry(FIRST, 1), entry(SECOND, 2), entry(THIRD, 3))
                current = listing(row(FIRST, **overrides), row(SECOND), row(THIRD))
                self.assertEqual(plan_project_orders(exported, current, sidebar()), {PROJECT: [SECOND, THIRD]})

    def test_deleted_missing_and_archived_members_are_not_restored(self):
        exported = snapshot(entry(FIRST, 1), entry(SECOND, 2), entry(THIRD, 3), entry(FOURTH, 4))
        current = listing(row(SECOND, archived=True), row(THIRD), row(FOURTH))
        self.assertEqual(plan_project_orders(exported, current, sidebar()), {PROJECT: [THIRD, FOURTH]})

    def test_projects_are_independent_and_singletons_are_excluded(self):
        exported = snapshot(entry(FIRST, 1), entry(SECOND, 2), entry(THIRD, 1, projectId=OTHER_PROJECT))
        current = listing(row(FIRST), row(SECOND), row(THIRD, projectId=OTHER_PROJECT))
        self.assertEqual(plan_project_orders(exported, current, sidebar()), {PROJECT: [FIRST, SECOND]})

    def test_duplicate_snapshot_identity_and_project_number_fail_closed(self):
        for entries in [(entry(FIRST, 1), entry(FIRST, 2)), (entry(FIRST, 1), entry(SECOND, 1))]:
            with self.subTest(entries=entries), self.assertRaises(ValueError):
                plan_project_orders(snapshot(*entries), listing(row(FIRST), row(SECOND)), sidebar())

    def test_duplicate_native_identity_is_ambiguous(self):
        with self.assertRaises(ValueError):
            plan_project_orders(snapshot(entry(FIRST, 1)), listing(row(FIRST), row(FIRST)), sidebar())

    def test_invalid_numbers_and_incomplete_snapshots_are_rejected(self):
        for exported in [snapshot(entry(FIRST, True)), snapshot(entry(FIRST, 0)),
                         snapshot(entry(FIRST, 2**53)), snapshot(entry(FIRST, 1), version=2),
                         snapshot(entry(FIRST, 1), nativeCount=2)]:
            with self.subTest(exported=exported), self.assertRaises(ValueError):
                plan_project_orders(exported, listing(row(FIRST)), sidebar())

    def test_missing_sidebar_inventory_and_unavailable_sources_fail_closed(self):
        for app in [{}, {"pinnedThreads": []}, {"sections": []},
                    sidebar(unavailableHosts=["local"]), sidebar(unavailableHosts=[{"hostId": "local"}]),
                    sidebar(unavailableSources=["chatgpt"]), sidebar(sections=[{"sectionId": "custom"}])]:
            with self.subTest(app=app), self.assertRaises(ValueError):
                plan_project_orders(snapshot(entry(FIRST, 1)), listing(row(FIRST)), app)

    def test_unavailable_remote_host_does_not_block_local_project(self):
        exported = snapshot(entry(FIRST, 1), entry(SECOND, 2))
        self.assertEqual(plan_project_orders(exported, listing(row(FIRST), row(SECOND)),
                                            sidebar(unavailableHosts=["durable"])), {PROJECT: [FIRST, SECOND]})

    def test_inputs_are_unchanged(self):
        exported = snapshot(entry(FIRST, 2), entry(SECOND, 1))
        current = listing(row(FIRST), row(SECOND))
        app = sidebar(sections=[section("projects", f"codex:project:{PROJECT}")])
        originals = copy.deepcopy((exported, current, app))
        plan_project_orders(exported, current, app)
        self.assertEqual((exported, current, app), originals)


class RelativeMoveTests(unittest.TestCase):
    def test_reverse_chain_never_uses_an_append_operation(self):
        self.assertEqual(relative_moves([FIRST, SECOND, THIRD, FOURTH]),
                         [(THIRD, FOURTH), (SECOND, THIRD), (FIRST, SECOND)])

    def test_matching_filtered_current_order_requires_no_operations(self):
        self.assertEqual(relative_moves([FIRST, SECOND], [THIRD, FIRST, FOURTH, SECOND]), [])

    def test_reverse_chain_restores_order_without_changing_other_relative_positions(self):
        desired = [FIRST, SECOND, THIRD]
        current = [FOURTH, THIRD, SECOND, FIRST]
        for identifier, before in relative_moves(desired, current):
            current.remove(identifier)
            current.insert(current.index(before), identifier)
        self.assertEqual([identifier for identifier in current if identifier in desired], desired)
        self.assertEqual(current[0], FOURTH)

    def test_new_member_missing_from_saved_order_still_gets_a_relative_plan(self):
        self.assertEqual(relative_moves([FIRST, SECOND, THIRD], [FIRST, SECOND]),
                         [(SECOND, THIRD), (FIRST, SECOND)])

    def test_empty_and_single_member_orders_need_no_move(self):
        self.assertEqual(relative_moves([]), [])
        self.assertEqual(relative_moves([FIRST]), [])

    def test_duplicate_and_invalid_orders_are_rejected(self):
        for desired, current in [([FIRST, FIRST], None), ([FIRST], [SECOND, SECOND]),
                                 (FIRST, None), ([None], None)]:
            with self.subTest(desired=desired, current=current), self.assertRaises(ValueError):
                relative_moves(desired, current)

    def test_order_arguments_are_unchanged(self):
        desired, current = [FIRST, SECOND, THIRD], [THIRD, SECOND, FIRST]
        original = copy.deepcopy((desired, current))
        relative_moves(desired, current)
        self.assertEqual((desired, current), original)


if __name__ == "__main__":
    unittest.main()

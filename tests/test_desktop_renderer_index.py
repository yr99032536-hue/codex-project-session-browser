import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "manager"))
from desktop_renderer_index import build_renderer_index, save_sidebar_if_changed


HOME = Path("/isolated/codex")
PROJECT = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee"
FIRST = "11111111-1111-4111-8111-111111111111"
SECOND = "22222222-2222-4222-8222-222222222222"
THIRD = "33333333-3333-4333-8333-333333333333"


def fixture():
    entries, rows = [], []
    for number, identifier in enumerate((FIRST, SECOND, THIRD), 1):
        entries.append({"threadId": identifier, "number": number, "title": f"{number}. CLI title",
                        "projectId": PROJECT, "cwd": "/workspace", "origin": "codex"})
        rows.append({"id": identifier, "title": f"{number}.Title {number}", "numberingBaseTitle": f"Title {number}",
                     "kind": "codex", "hostId": "local", "projectId": PROJECT, "cwd": "/workspace"})
    snapshot = {"version": 1, "codexHome": str(HOME), "policyDigest": "a" * 64, "nativeCount": 3, "entries": entries}
    listing = {"threads": rows, "pinnedThreads": []}
    sidebar = {"pinnedThreads": [], "sections": [], "unavailableHosts": [], "unavailableSources": []}
    state = {"local-projects": {PROJECT: {"chatGptBacking": {"projectId": "g-p-test"}}}}
    return snapshot, listing, sidebar, state


class RendererIndexTests(unittest.TestCase):
    def test_identical_sidebar_metadata_is_not_rewritten(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sidebar.json"
            value = {"scope": "account", "sidebar": {"sections": []}}
            save_sidebar_if_changed(path, value)
            before = path.stat()
            save_sidebar_if_changed(path, value)
            self.assertEqual(path.stat().st_mtime_ns, before.st_mtime_ns)
            self.assertEqual(path.stat().st_ino, before.st_ino)
            value["sidebar"]["sections"] = [{"sectionId": "changed"}]
            save_sidebar_if_changed(path, value)
            self.assertEqual(json.loads(path.read_text()), value)
            path.chmod(0o644)
            save_sidebar_if_changed(path, value)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_shared_cli_numbers_and_exact_desktop_names_without_mutating_inputs(self):
        values = fixture()
        original = copy.deepcopy(values)
        result = build_renderer_index(*values, HOME, now=123)
        self.assertEqual([row["number"] for row in result["entries"]], [1, 2, 3])
        self.assertEqual(result["entries"][0]["title"], "1.Title 1")
        self.assertEqual(result["generatedAt"], 123)
        self.assertEqual(values, original)

    def test_pending_title_synchronization_is_not_misclassified(self):
        values = fixture()
        values[1]["threads"][1]["title"] = "New title not numbered yet"
        result = build_renderer_index(*values, HOME)
        self.assertEqual([row["threadId"] for row in result["entries"]], [FIRST, THIRD])

    def test_pinned_and_custom_section_items_excluded(self):
        for protected in ("pinned", "custom"):
            with self.subTest(protected=protected):
                values = fixture()
                if protected == "pinned":
                    values[2]["pinnedThreads"] = [{"id": SECOND}]
                else:
                    values[2]["sections"] = [{"sectionId": "private", "itemKeys": [f"codex:thread:local:{SECOND}"]}]
                result = build_renderer_index(*values, HOME)
                self.assertEqual([row["threadId"] for row in result["entries"]], [FIRST, THIRD])

    def test_conflicting_cli_membership_and_unlinked_projects_excluded(self):
        values = fixture()
        values[1]["threads"][1]["projectId"] = "another-project"
        values[1]["threads"][2]["cwd"] = "/another-cwd"
        self.assertEqual(build_renderer_index(*values, HOME)["entries"], [])
        values = fixture()
        values[3]["local-projects"][PROJECT] = {}
        self.assertEqual(build_renderer_index(*values, HOME)["entries"], [])


if __name__ == "__main__":
    unittest.main()

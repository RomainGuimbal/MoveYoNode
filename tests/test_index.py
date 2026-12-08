"""Tests for the streaming scanner and the reference index.
It must agree with BAT or refuse; a stale entry could hide a user.
"""

from pathlib import Path

import bpy
from blender_asset_tracer.blendfile import open_cached

import move_yo_node
from move_yo_node import bat_utils, fast_scan, preferences
from tests import MynTestCase, build_fixtures


def bat_summary(path) -> tuple[set[str], set[Path], set[str]]:
    """The same answer as ``fast_scan.read_summary``, read with BAT."""
    with open_cached(Path(path)) as bfile:
        groups = bat_utils.node_groups_in_blend(bfile)
        linked = bat_utils.libraries_in_blend(bfile)
        used = bat_utils.used_datablocks_in_blend(bfile)
    return (
        {g["name"] for g in groups if not g["linked"]},
        {Path(path) for path in linked},
        used,
    )


class IndexTestCase(MynTestCase):
    """Isolates the module-level index between tests, as a new session would."""

    def setUp(self):
        super().setUp()
        move_yo_node._index_cache.clear()
        move_yo_node._index_folder = None
        move_yo_node._index_dirty = False
        self.addCleanup(self._forget_index)

    def _forget_index(self):
        move_yo_node._index_cache.clear()
        move_yo_node._index_folder = None
        move_yo_node._index_dirty = False
        self.index_path().unlink(missing_ok=True)

    def project(self) -> Path:
        """The project folder as the add-on sees it, resolved like it resolves it."""
        return preferences.project_directory()

    def index_path(self) -> Path:
        return move_yo_node._index_path(self.project())

    def project_paths(self) -> set[Path]:
        return {path.resolve() for path in (self.lib, self.main)}

    def cached_paths(self) -> set[Path]:
        return {path.resolve() for path in move_yo_node._index_cache}


class TestFastScan(IndexTestCase):
    def test_agrees_with_bat_on_every_file(self):
        for path in (self.lib, self.main):
            with self.subTest(path=path.name):
                self.assertEqual(fast_scan.read_summary(path), bat_summary(path))

    def test_reads_stored_names_of_the_library(self):
        stored, linked, used = fast_scan.read_summary(self.lib)
        self.assertEqual(stored, {"BaseGroup", "LeafGroup", "MidGroup", "TopGroup"})
        self.assertEqual(linked, set())
        self.assertEqual(used, set())

    def test_reads_the_library_a_project_file_links(self):
        stored, linked, used = fast_scan.read_summary(self.main)
        self.assertEqual(stored, {"LocalGroup"})
        self.assertEqual({path.name for path in linked}, {self.lib.name})
        # Used, not merely reachable: MidGroup and BaseGroup sit behind it.
        self.assertEqual(used, {"TopGroup"})

    def test_resolves_a_relative_library_path(self):
        _, linked, _ = fast_scan.read_summary(self.main)
        self.assertEqual({path.resolve() for path in linked}, {self.lib.resolve()})

    def test_unreadable_file_is_refused(self):
        bogus = self.tmpdir / "SP Broken.blend"
        bogus.write_bytes(b"not a blend file")
        self.assertIsNone(fast_scan.read_summary(bogus))

    def test_truncated_file_is_refused(self):
        """A half-written .blend must not be reported as storing nothing."""
        truncated = self.tmpdir / "SP Truncated.blend"
        truncated.write_bytes(self.lib.read_bytes()[:100])
        self.assertIsNone(fast_scan.read_summary(truncated))

    def test_one_layout_covers_every_file_of_a_build(self):
        for path in (self.lib, self.main):
            fast_scan.read_summary(path)
        self.assertEqual(len(fast_scan._layouts), 1)


class TestFileIndex(IndexTestCase):
    def test_reads_a_file_once(self):
        move_yo_node._file_index(self.lib)

        calls = []
        original = fast_scan.read_summary
        fast_scan.read_summary = lambda path: calls.append(path) or original(path)
        self.addCleanup(setattr, fast_scan, "read_summary", original)

        stored, _ = move_yo_node._file_index(self.lib)
        self.assertEqual(stored, {"BaseGroup", "LeafGroup", "MidGroup", "TopGroup"})
        self.assertEqual(calls, [])

    def test_rewritten_file_is_read_again(self):
        move_yo_node._file_index(self.lib)

        bpy.ops.wm.read_factory_settings(use_empty=True)
        build_fixtures._new_group("OnlyGroup")
        build_fixtures._save(self.lib)

        stored, _ = move_yo_node._file_index(self.lib)
        self.assertEqual(stored, {"OnlyGroup"})

    def test_saved_index_is_loaded_by_a_later_session(self):
        move_yo_node.group_references()
        self.assertTrue(self.index_path().exists())

        move_yo_node._index_cache.clear()
        move_yo_node._load_index(self.project())
        self.assertEqual(self.cached_paths(), self.project_paths())

    def test_index_entry_is_dropped_when_the_file_changes(self):
        move_yo_node.group_references()
        with open(self.lib, "ab") as handle:
            handle.write(b"\0")

        move_yo_node._index_cache.clear()
        move_yo_node._load_index(self.project())
        self.assertNotIn(self.lib.resolve(), self.cached_paths())
        self.assertEqual(len(self.cached_paths()), 1)

    def test_index_of_another_folder_is_ignored(self):
        move_yo_node.group_references()

        move_yo_node._index_cache.clear()
        move_yo_node._load_index(self.project() / "elsewhere")
        self.assertEqual(move_yo_node._index_cache, {})


class TestReferenceIndex(IndexTestCase):
    def test_every_file_that_references_a_group_is_reported(self):
        # The library stores TopGroup, MidGroup uses it, the project links it.
        refs = move_yo_node.group_references()
        self.assertEqual(
            {path.name for path in refs["TopGroup"]},
            {self.lib.name, self.main.name},
        )

    def test_a_file_that_links_a_group_of_another_file_references_it(self):
        user = build_fixtures.build_user(self.main, ["LocalGroup"])
        refs = move_yo_node.group_references()
        self.assertEqual(
            {path.name for path in refs["LocalGroup"]},
            {self.main.name, user.name},
        )

    def test_unreadable_file_is_reported_not_dropped(self):
        broken = self.tmpdir / "SP Broken.blend"
        broken.write_bytes(b"not a blend file")

        refs = move_yo_node.group_references()
        self.assertEqual(
            {path.name for path in refs[move_yo_node.UNREADABLE]}, {broken.name}
        )
        self.assertIn(
            broken.name,
            {path.name for path in move_yo_node.referencing_files("TopGroup")},
        )


class TestLibraryOutsideTheProject(IndexTestCase):
    """The library is scanned wherever it lives, not only in the project folder."""

    def setUp(self):
        super().setUp()
        self.library_folder = self.tmpdir / "Library"
        self.library = self.store_library_outside(self.library_folder)

    def test_the_library_is_scanned_outside_the_project_folder(self):
        folder = {path.resolve() for path in move_yo_node.all_blend_files()}
        scanned = {path.resolve() for path in move_yo_node._scanned_files()}

        self.assertNotIn(self.library.resolve(), folder)
        self.assertIn(self.library.resolve(), scanned)

    def test_the_library_is_still_read(self):
        refs = move_yo_node.group_references()

        self.assertEqual(
            {path.name for path in refs["TopGroup"]},
            {self.library.name, self.main.name},
            "the users of the group the library stores were not found",
        )

    def test_the_library_is_written_to_the_index(self):
        move_yo_node.group_references()
        self.assertIn(self.library.resolve(), self.cached_paths())

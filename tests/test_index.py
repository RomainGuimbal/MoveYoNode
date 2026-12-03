"""Tests for the streaming scanner and the reference index.

The scanner is an optimisation, so it must agree with BAT on every file it
accepts and refuse — never guess — on anything it does not understand. The index
in front of it is what makes the second operation in a session cheap; a stale
entry is the one way it could make a move miss a follower, so its invalidation
rules are tested here too.
"""

from pathlib import Path

import bpy
from blender_asset_tracer.blendfile import open_cached

import move_yo_node
from move_yo_node import bat_utils, fast_scan, preferences
from tests import MynTestCase, build_fixtures


def bat_summary(path) -> tuple[set[str], set[Path]]:
    """The same answer as ``fast_scan.read_summary``, read with BAT."""
    with open_cached(Path(path)) as bfile:
        groups = bat_utils.node_groups_in_blend(bfile)
        linked = bat_utils.libraries_in_blend(bfile)
    return (
        {g["name"] for g in groups if not g["linked"]},
        {Path(path) for path in linked},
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
        return {path.resolve() for path in self.paths.values()}

    def cached_paths(self) -> set[Path]:
        return {path.resolve() for path in move_yo_node._index_cache}


class TestFastScan(IndexTestCase):
    def test_agrees_with_bat_on_every_file(self):
        for level, path in self.paths.items():
            with self.subTest(level=level):
                self.assertEqual(fast_scan.read_summary(path), bat_summary(path))

    def test_reads_stored_names_of_level_zero(self):
        stored, linked = fast_scan.read_summary(self.paths[0])
        self.assertEqual(stored, {"BaseGroup", "LeafGroup"})
        self.assertEqual(linked, set())

    def test_reads_library_of_level_one(self):
        stored, linked = fast_scan.read_summary(self.paths[1])
        self.assertEqual(stored, {"MidGroup"})
        self.assertEqual({path.name for path in linked}, {self.paths[0].name})

    def test_resolves_a_relative_library_path(self):
        _, linked = fast_scan.read_summary(self.paths[1])
        self.assertEqual(
            {path.resolve() for path in linked}, {self.paths[0].resolve()}
        )

    def test_unreadable_file_is_refused(self):
        bogus = self.tmpdir / "SP Level 9.blend"
        bogus.write_bytes(b"not a blend file")
        self.assertIsNone(fast_scan.read_summary(bogus))

    def test_truncated_file_is_refused(self):
        """A half-written .blend must not be reported as storing nothing."""
        truncated = self.tmpdir / "SP Level 8.blend"
        truncated.write_bytes(self.paths[1].read_bytes()[:100])
        self.assertIsNone(fast_scan.read_summary(truncated))

    def test_one_layout_covers_every_file_of_a_build(self):
        for path in self.paths.values():
            fast_scan.read_summary(path)
        self.assertEqual(len(fast_scan._layouts), 1)


class TestFileIndex(IndexTestCase):
    def test_reads_a_file_once(self):
        move_yo_node._file_index(self.paths[0])

        calls = []
        original = fast_scan.read_summary
        fast_scan.read_summary = lambda path: calls.append(path) or original(path)
        self.addCleanup(setattr, fast_scan, "read_summary", original)

        stored, _ = move_yo_node._file_index(self.paths[0])
        self.assertEqual(stored, {"BaseGroup", "LeafGroup"})
        self.assertEqual(calls, [])

    def test_rewritten_file_is_read_again(self):
        move_yo_node._file_index(self.paths[0])

        bpy.ops.wm.read_factory_settings(use_empty=True)
        build_fixtures._new_group("OnlyGroup")
        build_fixtures._save(self.paths[0])

        stored, _ = move_yo_node._file_index(self.paths[0])
        self.assertEqual(stored, {"OnlyGroup"})

    def test_saved_index_is_loaded_by_a_later_session(self):
        move_yo_node.group_references()
        self.assertTrue(self.index_path().exists())

        move_yo_node._index_cache.clear()
        move_yo_node._load_index(self.project())
        self.assertEqual(
            {path.resolve() for path in move_yo_node._index_cache},
            self.project_paths(),
        )

    def test_index_entry_is_dropped_when_the_file_changes(self):
        move_yo_node.group_references()
        with open(self.paths[0], "ab") as handle:
            handle.write(b"\0")

        move_yo_node._index_cache.clear()
        move_yo_node._load_index(self.project())
        self.assertNotIn(self.paths[0].resolve(), self.cached_paths())
        self.assertEqual(len(self.cached_paths()), 3)

    def test_index_of_another_folder_is_ignored(self):
        move_yo_node.group_references()

        move_yo_node._index_cache.clear()
        move_yo_node._load_index(self.project() / "elsewhere")
        self.assertEqual(move_yo_node._index_cache, {})


class TestReferenceIndex(IndexTestCase):
    def test_every_file_that_references_a_group_is_reported(self):
        # Level 2 links the file that stores MidGroup; level 3 links level 2,
        # which stores its own group, so it does not reference MidGroup
        # directly — its link resolves through level 2's library.
        refs = move_yo_node.group_references(above_level=0)
        self.assertEqual(
            {path.name for path in refs["MidGroup"]},
            {self.paths[1].name, self.paths[2].name},
        )

    def test_candidate_files_skip_levels_below_the_group(self):
        names = {path.name for path in move_yo_node.candidate_files(above_level=2)}
        self.assertNotIn(self.paths[0].name, names)
        self.assertNotIn(self.paths[1].name, names)
        self.assertIn(self.paths[2].name, names)
        self.assertIn(self.paths[3].name, names)

    def test_narrowing_does_not_drop_a_follower_above_the_group(self):
        # Narrowing to the group's own level keeps every file that can link it.
        refs = move_yo_node.group_references(above_level=1)
        self.assertEqual(
            {path.name for path in refs["MidGroup"]},
            {self.paths[1].name, self.paths[2].name},
        )

    def test_candidate_files_keep_a_file_without_a_level(self):
        stray = self.tmpdir / "SP Assets.blend"
        stray.write_bytes(self.paths[0].read_bytes())
        self.addCleanup(stray.unlink)
        names = {path.name for path in move_yo_node.candidate_files(above_level=2)}
        self.assertIn(stray.name, names)

    def test_unreadable_file_is_reported_not_dropped(self):
        broken = self.tmpdir / "SP Level 9.blend"
        broken.write_bytes(b"not a blend file")

        refs = move_yo_node.group_references()
        self.assertEqual(
            {path.name for path in refs[move_yo_node.UNREADABLE]}, {broken.name}
        )
        self.assertIn(
            broken.name,
            {path.name for path in move_yo_node.referencing_files("MidGroup")},
        )

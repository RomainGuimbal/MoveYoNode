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

    def cached_paths(self) -> set[Path]:
        return {path.resolve() for path in move_yo_node._index_cache}


class TestFastScan(IndexTestCase):
    def test_agrees_with_bat_on_every_file(self):
        for path in (self.lib, self.main):
            with self.subTest(path=path.name):
                self.assertEqual(fast_scan.read_summary(path), bat_summary(path))

    def test_unreadable_file_is_refused(self):
        bogus = self.tmpdir / "SP Broken.blend"
        bogus.write_bytes(b"not a blend file")
        self.assertIsNone(fast_scan.read_summary(bogus))

    def test_truncated_file_is_refused(self):
        """A half-written .blend must not be reported as storing nothing."""
        truncated = self.tmpdir / "SP Truncated.blend"
        truncated.write_bytes(self.lib.read_bytes()[:100])
        self.assertIsNone(fast_scan.read_summary(truncated))


class TestFileIndex(IndexTestCase):
    def test_rewritten_file_is_read_again(self):
        move_yo_node._file_index(self.lib)

        bpy.ops.wm.read_factory_settings(use_empty=True)
        build_fixtures._new_group("OnlyGroup")
        build_fixtures._save(self.lib)

        stored, _ = move_yo_node._file_index(self.lib)
        self.assertEqual(stored, {"OnlyGroup"})


class TestReferenceIndex(IndexTestCase):
    def test_every_file_that_references_a_group_is_reported(self):
        # The library stores TopGroup, MidGroup uses it, the project links it.
        refs = move_yo_node.group_references()
        self.assertEqual(
            {path.name for path in refs["TopGroup"]},
            {self.lib.name, self.main.name},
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

    def test_the_library_is_still_read(self):
        refs = move_yo_node.group_references()

        self.assertEqual(
            {path.name for path in refs["TopGroup"]},
            {self.library.name, self.main.name},
            "the users of the group the library stores were not found",
        )
        self.assertIn(self.library.resolve(), self.cached_paths())

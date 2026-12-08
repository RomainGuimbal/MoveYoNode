"""Tests for moving a node group into the node library file.
Assertions read the bytes on disk, not the session: the move runs elsewhere.
"""

import unittest
from pathlib import Path

import bpy

from move_yo_node import (
    _move_group_script,
    _script_succeeded,
    file_contains_node_group,
    move_ng_to_lib,
)
from tests import MynTestCase, build_fixtures


class TestFileContainsNodeGroup(MynTestCase):
    def test_finds_local_group(self):
        self.assertTrue(file_contains_node_group(self.lib, "BaseGroup"))

    def test_missing_group_not_found_in_plain_file(self):
        """A file with no libraries and no matching NT block must report False."""
        self.assertFalse(file_contains_node_group(self.lib, "DoesNotExist"))

    def test_file_with_library_reference_is_kept(self):
        """Files that link from another file are never filtered out."""
        self.assertTrue(file_contains_node_group(self.main, "TopGroup"))


class TestMoveToLib(MynTestCase):
    def test_move_from_the_library_is_refused(self):
        """A move whose target already stores the group changes nothing."""
        self.open_file(self.lib)
        self.assertFalse(move_ng_to_lib("TopGroup"))
        self.assertIn("TopGroup", self.disk_groups(self.lib))

    def test_move_unknown_group_fails(self):
        self.open_file(self.main)
        self.assertFalse(move_ng_to_lib("NoSuchGroup"))

    def test_move_refuses_a_group_using_a_local_group(self):
        """A child with no home of its own would be copied into the library.
        Appending would carry that local child in too, so the parent is refused.
        """
        self.open_file(self.main)
        helper = bpy.data.node_groups.new("Helper", "GeometryNodeTree")
        parent = bpy.data.node_groups.new("LocalParent", "GeometryNodeTree")
        parent.nodes.new("GeometryNodeGroup").node_tree = helper
        # Nothing uses it, and a datablock with no user is not written on save.
        parent.use_fake_user = True
        bpy.ops.wm.save_mainfile()

        self.assertFalse(move_ng_to_lib("LocalParent"))
        self.assertNotIn("LocalParent", self.disk_groups(self.lib))
        self.assertIn("LocalParent", self.disk_groups(self.main))

    def test_store_stage_refuses_a_local_dependency(self):
        """The generated script refuses the same case, whatever the checks above."""
        self.open_file(self.main)
        helper = bpy.data.node_groups.new("Helper", "GeometryNodeTree")
        parent = bpy.data.node_groups.new("LocalParent", "GeometryNodeTree")
        parent.nodes.new("GeometryNodeGroup").node_tree = helper
        bpy.ops.wm.save_mainfile()

        script = _move_group_script(str(self.main), str(self.lib), "LocalParent")
        self.assertFalse(_script_succeeded(script, "[moved] True"))
        self.assertNotIn("LocalParent", self.disk_groups(self.lib))

    def test_move_stores_the_group_in_the_library(self):
        self.open_file(self.main)
        self.assertTrue(move_ng_to_lib("LocalGroup"))

        groups = self.disk_groups(self.lib)
        self.assertIn("LocalGroup", groups)
        self.assertIsNone(groups["LocalGroup"], "the library stored a link, not a group")
        self.assertNotIn("LocalGroup", self.disk_groups(self.main))

    def test_move_keeps_the_library_contents(self):
        """Storing a group must not wipe what the library already holds."""
        self.open_file(self.main)
        self.assertTrue(move_ng_to_lib("LocalGroup"))

        groups = self.disk_groups(self.lib)
        for name in ("BaseGroup", "LeafGroup", "MidGroup", "TopGroup"):
            self.assertIn(name, groups, f"the library lost {name}")

    def test_move_leaves_the_source_linking_the_library(self):
        self.open_file(self.main)
        self.assertTrue(move_ng_to_lib("LocalGroup"))

        self.assertIn(str(self.lib.resolve()), self.disk_libraries(self.main))

    def test_move_repoints_the_files_that_used_it(self):
        """The user file linked the group from here; it follows the library."""
        user = build_fixtures.build_user(self.main, ["LocalGroup"])
        self.open_file(self.main)
        self.assertIn(str(self.main.resolve()), self.disk_libraries(user))

        self.assertTrue(move_ng_to_lib("LocalGroup"))

        self.assertIn(str(self.lib.resolve()), self.disk_libraries(user))
        self.assertNotIn(
            str(self.main.resolve()),
            self.disk_libraries(user),
            "the user file still links the file the group left",
        )

    def test_move_reloads_the_session_from_the_source(self):
        """The rewrite happens in another process, so the session reloads it."""
        self.open_file(self.main)
        self.assertTrue(move_ng_to_lib("LocalGroup"))

        self.assertEqual(
            str(Path(bpy.data.filepath).resolve()), str(self.main.resolve())
        )
        self.assertFalse(
            any(
                ng.name == "LocalGroup" and ng.library is None
                for ng in bpy.data.node_groups
            ),
            "the session still holds the local copy",
        )


class TestMoveToLibraryElsewhere(MynTestCase):
    """The library is a file of its own, not necessarily a neighbour."""

    def setUp(self):
        super().setUp()
        self.store_library_outside(self.tmpdir / "Library")

    def test_move_stores_the_group_in_the_library_elsewhere(self):
        self.open_file(self.main)
        self.assertTrue(move_ng_to_lib("LocalGroup"))

        self.assertIn("LocalGroup", self.disk_groups(self.lib))
        self.assertNotIn("LocalGroup", self.disk_groups(self.main))
        self.assertIn(str(self.lib.resolve()), self.disk_libraries(self.main))

    def test_move_repoints_users_at_the_library_elsewhere(self):
        """The user file follows the group to the folder the library moved to."""
        user = build_fixtures.build_user(self.main, ["LocalGroup"])
        self.open_file(self.main)

        self.assertTrue(move_ng_to_lib("LocalGroup"))

        self.assertIn(str(self.lib.resolve()), self.disk_libraries(user))
        self.assertNotIn(
            str(self.main.resolve()),
            self.disk_libraries(user),
            "the user file still links the file the group left",
        )


if __name__ == "__main__":
    unittest.main()

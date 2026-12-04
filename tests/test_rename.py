"""Tests for renaming a node group across the project."""

import bpy

from move_yo_node import (
    file_contains_node_group,
    remap_name_in_files,
    rename_node_group,
)
from tests import MynTestCase


class TestRenameNodeGroup(MynTestCase):
    def test_rename_local_group(self):
        self.open_file(self.lib)
        self.assertTrue(rename_node_group("BaseGroup", "RenamedBase", bpy.data.filepath))
        self.assertIsNone(bpy.data.node_groups.get("BaseGroup"))
        self.assertIsNotNone(bpy.data.node_groups.get("RenamedBase"))

    def test_rename_rejects_empty_name(self):
        self.open_file(self.lib)
        self.assertFalse(rename_node_group("BaseGroup", "", bpy.data.filepath))
        self.assertIsNotNone(bpy.data.node_groups.get("BaseGroup"))

    def test_rename_rejects_same_name(self):
        self.open_file(self.lib)
        self.assertFalse(rename_node_group("BaseGroup", "BaseGroup", bpy.data.filepath))

    def test_rename_unknown_group_fails(self):
        self.open_file(self.lib)
        self.assertFalse(rename_node_group("NoSuchGroup", "Whatever", bpy.data.filepath))

    def test_rename_from_a_file_that_only_links_is_refused(self):
        """A file that merely links the group cannot be its rename target."""
        self.open_file(self.main)
        self.assertFalse(rename_node_group("TopGroup", "RenamedTop", bpy.data.filepath))
        self.assertIsNotNone(bpy.data.node_groups.get("TopGroup"))

    def test_rename_reaches_the_files_that_link_it(self):
        """Renaming in the library must rename it in the file that links it too."""
        self.open_file(self.lib)
        self.assertTrue(rename_node_group("TopGroup", "RenamedTop", str(self.lib)))

        self.open_file(self.main)
        self.assertIsNotNone(bpy.data.node_groups.get("RenamedTop"))
        self.assertIsNone(bpy.data.node_groups.get("TopGroup"))

    def test_rename_keeps_group_node_connection(self):
        """The group node in the child must still point at a valid tree."""
        self.open_file(self.lib)
        self.assertTrue(rename_node_group("TopGroup", "RenamedTop", str(self.lib)))

        self.open_file(self.main)
        node = self.group_node("LocalGroup", "TopGroupNode")
        self.assertIsNotNone(node.node_tree)
        self.assertEqual(node.node_tree.name, "RenamedTop")


class TestRemapNameInFiles(MynTestCase):
    def test_remap_skips_current_file(self):
        """The current file is renamed by the caller, not by remap_name_in_files."""
        self.open_file(self.lib)
        remap_name_in_files("TopGroup", "RenamedTop", str(self.lib))
        # The library is the current file, so it is untouched by the remap pass.
        self.assertIsNotNone(bpy.data.node_groups.get("TopGroup"))

    def test_remap_leaves_the_library_alone(self):
        self.open_file(self.main)
        remap_name_in_files("TopGroup", "RenamedTop", str(self.main))
        self.assertTrue(file_contains_node_group(self.lib, "TopGroup"))


class TestRenameOperator(MynTestCase):
    def test_operator_is_registered(self):
        self.assertTrue(hasattr(bpy.types, "NODE_OT_myn_rename_node_group"))

    def test_operator_poll_requires_node_editor(self):
        op = bpy.types.NODE_OT_myn_rename_node_group
        self.assertFalse(op.poll(bpy.context))

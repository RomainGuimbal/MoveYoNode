"""Tests for the width a group node is given, measured from its name."""

import bpy

from move_yo_node import fit_group_node_widths, group_node_width
from tests import MynTestCase


class TestGroupNodeWidth(MynTestCase):
    def test_width_follows_the_measured_formula(self):
        """4.8 x length + 62, rounded up: 9 chars ask for 105.2, so 110."""
        self.assertEqual(group_node_width("BaseGroup"), 110)
        self.assertEqual(group_node_width("x" * 41), 260)
        # 4.8 x 10 + 62 is exactly 110: rounding up must leave it alone.
        self.assertEqual(group_node_width("x" * 10), 110)
        self.assertEqual(group_node_width(""), 70)


class TestFitGroupNodeWidths(MynTestCase):
    def test_every_local_geometry_group_takes_its_name_width(self):
        self.open_file(self.lib)
        self.assertTrue(fit_group_node_widths() > 0)
        local = [ng for ng in bpy.data.node_groups if not ng.library]
        for ng in local:
            self.assertEqual(ng.default_group_node_width, group_node_width(ng.name))
        self.assertEqual(fit_group_node_widths(), 0, "a second run changed something")

    def test_a_linked_group_keeps_the_width_its_library_gives_it(self):
        """The library owns a linked tree: fitting here must not write into it."""
        self.open_file(self.main)
        linked = bpy.data.node_groups["TopGroup"]
        self.assertIsNotNone(linked.library)
        before = linked.default_group_node_width
        fit_group_node_widths()
        self.assertEqual(linked.default_group_node_width, before)

    def test_a_non_geometry_tree_is_left_alone(self):
        self.open_file(self.lib)
        shader = bpy.data.node_groups.new("ShaderGroup", "ShaderNodeTree")
        before = shader.default_group_node_width
        fit_group_node_widths()
        self.assertEqual(shader.default_group_node_width, before)

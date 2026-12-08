"""Tests for the width a group node is given, measured from its name."""

import bpy

from move_yo_node import fit_group_node_widths, group_node_width
from tests import MynTestCase


class TestGroupNodeWidth(MynTestCase):
    def test_width_follows_the_measured_formula(self):
        """4.8 x length + 62, rounded up: 9 chars ask for 105.2, so 110."""
        self.assertEqual(group_node_width("BaseGroup"), 110)

    def test_width_rounds_up_to_the_nearest_ten(self):
        """258.8 is not a round value: the node gets the next ten."""
        self.assertEqual(group_node_width("x" * 41), 260)
        self.assertEqual(group_node_width("x" * 30), 210)

    def test_width_of_an_empty_name_is_the_base_rounded_up(self):
        self.assertEqual(group_node_width(""), 70)

    def test_a_round_result_is_not_bumped(self):
        """4.8 x 10 + 62 is exactly 110: rounding up must leave it alone."""
        self.assertEqual(group_node_width("x" * 10), 110)


class TestFitGroupNodeWidths(MynTestCase):
    def test_every_local_geometry_group_takes_its_name_width(self):
        self.open_file(self.lib)
        fit_group_node_widths()
        local = [ng for ng in bpy.data.node_groups if not ng.library]
        self.assertTrue(local)
        for ng in local:
            self.assertEqual(ng.default_group_node_width, group_node_width(ng.name))

    def test_a_linked_group_keeps_the_width_its_library_gives_it(self):
        """The library owns a linked tree: fitting here must not write into it."""
        self.open_file(self.main)
        linked = bpy.data.node_groups["TopGroup"]
        self.assertIsNotNone(linked.library)
        before = linked.default_group_node_width
        fit_group_node_widths()
        self.assertEqual(linked.default_group_node_width, before)

    def test_second_run_has_nothing_left_to_change(self):
        self.open_file(self.lib)
        self.assertTrue(fit_group_node_widths() > 0)
        self.assertEqual(fit_group_node_widths(), 0)

    def test_a_non_geometry_tree_is_left_alone(self):
        self.open_file(self.lib)
        shader = bpy.data.node_groups.new("ShaderGroup", "ShaderNodeTree")
        before = shader.default_group_node_width
        fit_group_node_widths()
        self.assertEqual(shader.default_group_node_width, before)


class TestFitWidthsOperator(MynTestCase):
    def test_operator_is_registered(self):
        self.assertTrue(hasattr(bpy.types, "NODE_OT_myn_fit_local_group_node_widths"))

    def test_operator_fits_the_open_file(self):
        self.open_file(self.lib)
        self.assertEqual(bpy.ops.node.myn_fit_local_group_node_widths(), {"FINISHED"})
        for ng in bpy.data.node_groups:
            if ng.type == "GEOMETRY" and not ng.library:
                self.assertEqual(ng.default_group_node_width, group_node_width(ng.name))

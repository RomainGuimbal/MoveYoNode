"""Tests for find_users() — the socket-usage analysis."""

import bpy

from move_yo_node import find_users, socket_names
from tests import MynTestCase


def _add_group_node(parent, child, name):
    node = parent.nodes.new("GeometryNodeGroup")
    node.node_tree = child
    node.name = name
    return node


class TestFindUsers(MynTestCase):
    def setUp(self):
        super().setUp()
        self.open_file(self.lib)
        # A consumer group that uses BaseGroup and wires its output onward.
        self.consumer = bpy.data.node_groups.new("Consumer", "GeometryNodeTree")
        self.consumer.interface.new_socket(
            "Geometry", in_out="INPUT", socket_type="NodeSocketGeometry"
        )
        self.consumer.interface.new_socket(
            "Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry"
        )
        self.group_node = _add_group_node(
            self.consumer, bpy.data.node_groups["BaseGroup"], "BaseNode"
        )
        out = self.consumer.nodes.new("NodeGroupOutput")
        self.consumer.links.new(self.group_node.outputs[0], out.inputs[0])

    def test_finds_direct_user(self):
        users = find_users("BaseGroup", 0, "OUTPUT")
        self.assertIn("Consumer", users)
        self.assertNotIn("BaseGroup", users, "the group reported itself")
        info = users["Consumer"]["nodes"][0]
        self.assertEqual(len(users["Consumer"]["nodes"]), 1)
        self.assertTrue(info["socket_found"])
        self.assertTrue(info["connected"])
        self.assertEqual(len(info["links"]), 1)

    def test_socket_by_name(self):
        users = find_users("BaseGroup", "Geometry", "OUTPUT")
        info = users["Consumer"]["nodes"][0]
        self.assertEqual(info["socket_name"], "Geometry")

    def test_unknown_group_raises(self):
        with self.assertRaises(ValueError):
            find_users("NoSuchGroup", 0, "OUTPUT")
        with self.assertRaises(ValueError):
            find_users("BaseGroup", 0, "SIDEWAYS")


class TestSocketNames(MynTestCase):
    """The dropdown is filled from here; find_users() looks the names up again."""

    def setUp(self):
        super().setUp()
        self.open_file(self.lib)

    def test_lists_each_side_in_interface_order(self):
        ng = bpy.data.node_groups.new("Sided", "GeometryNodeTree")
        ng.interface.new_socket(
            "Geometry", in_out="INPUT", socket_type="NodeSocketGeometry"
        )
        ng.interface.new_socket("Factor", in_out="INPUT", socket_type="NodeSocketFloat")
        ng.interface.new_socket("Result", in_out="OUTPUT", socket_type="NodeSocketFloat")
        self.assertEqual(socket_names(ng, "INPUT"), ["Geometry", "Factor"])
        self.assertEqual(socket_names(ng, "OUTPUT"), ["Result"])

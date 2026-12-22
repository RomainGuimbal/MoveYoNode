"""Tests for the modifier-renaming operator."""

import bpy

from tests import MynTestCase


class TestRenameModifiers(MynTestCase):
    def setUp(self):
        super().setUp()
        self.open_file(self.lib)
        self.ng = bpy.data.node_groups["BaseGroup"]

    def _object_with_modifier(self, name, ng, mod_name="GeometryNodes"):
        mesh = bpy.data.meshes.new(f"{name}Mesh")
        obj = bpy.data.objects.new(name, mesh)
        bpy.context.scene.collection.objects.link(obj)
        mod = obj.modifiers.new(mod_name, "NODES")
        mod.node_group = ng
        return obj, mod

    def test_renames_modifier_to_group_name(self):
        obj, mod = self._object_with_modifier("Obj", self.ng)
        other, other_mod = self._object_with_modifier("Other", self.ng)
        bpy.ops.object.myn_rename_gn_modifiers_to_group_name()
        self.assertEqual(mod.name, "BaseGroup")
        self.assertEqual(other_mod.name, "BaseGroup")

    def test_ignores_modifiers_that_are_not_renamed(self):
        """Only a node modifier holding a group takes a new name."""
        mesh = bpy.data.meshes.new("PlainMesh")
        obj = bpy.data.objects.new("Plain", mesh)
        bpy.context.scene.collection.objects.link(obj)
        subdiv = obj.modifiers.new("Subdiv", "SUBSURF")
        empty = obj.modifiers.new("EmptyGN", "NODES")
        bpy.ops.object.myn_rename_gn_modifiers_to_group_name()
        self.assertEqual(subdiv.name, "Subdiv")
        self.assertEqual(empty.name, "EmptyGN")

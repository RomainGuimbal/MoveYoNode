# """Tests for the single-library transition.
# Groups a file stores move to the library, and assertions read the bytes on
# disk, as the work runs in a background Blender process.
# """

# import unittest

# import bpy

# from move_yo_node.migration import migrate_file_to_lib, suffixed_pairs
# from tests import MynTestCase, build_fixtures

# GROUPS = {"LeafGroup", "MidGroup", "TopGroup", "ShaderGroup"}


# def socket_order(tree, node_name: str) -> list[str]:
#     """Names of the nodes feeding a multi-input socket, in the order it shows.
#     Links are laid out by the id each carries, not the order they were made.
#     """
#     into = tree.nodes[node_name].inputs[0]
#     links = sorted(
#         (link for link in tree.links if link.to_socket == into),
#         key=lambda link: link.multi_input_sort_id,
#     )
#     return [link.from_node.name for link in links]


# class MigrationTestCase(MynTestCase):
#     """A file holding every kind of node group user, and no library yet."""

#     build_project = False

#     def setUp(self):
#         super().setUp()
#         self.transition = build_fixtures.build_transition(self.tmpdir, self.prefix)
#         self.source = self.transition["main"]
#         self.lib = self.transition["lib"]

#     def migrate(self) -> None:
#         self.assertTrue(
#             migrate_file_to_lib(self.source, self.lib), "the migration failed"
#         )

#     def open_source(self) -> None:
#         bpy.ops.wm.open_mainfile(filepath=str(self.source))

#     def open_lib(self) -> None:
#         bpy.ops.wm.open_mainfile(filepath=str(self.lib))


# class TestLibraryContents(MigrationTestCase):
#     def test_every_local_group_lands_in_the_library(self):
#         self.migrate()

#         self.assertEqual(set(self.disk_groups(self.lib)), GROUPS)
#         for name, library in self.disk_groups(self.lib).items():
#             self.assertIsNone(library, f"{name} is not stored in the library")

#     def test_the_internal_chain_still_resolves(self):
#         self.migrate()
#         self.open_lib()

#         node = bpy.data.node_groups["TopGroup"].nodes["MidGroupNode"]
#         self.assertIsNotNone(node.node_tree, "the chain broke in the library")
#         self.assertEqual(node.node_tree, bpy.data.node_groups["MidGroup"])
#         leaf_node = node.node_tree.nodes["LeafGroupNode"]
#         self.assertEqual(leaf_node.node_tree, bpy.data.node_groups["LeafGroup"])

#     def test_the_internal_chain_keeps_its_noodles(self):
#         """A dependency appended with its parent keeps its wiring, once."""
#         self.migrate()
#         self.open_lib()

#         top = bpy.data.node_groups["TopGroup"]
#         wired = {(l.from_node.name, l.to_node.name) for l in top.links}
#         self.assertEqual(
#             wired,
#             {("Group Input", "MidGroupNode"), ("MidGroupNode", "Group Output")},
#             "the chain lost its wiring",
#         )
#         mid = bpy.data.node_groups["MidGroup"]
#         self.assertEqual(len(mid.links), 2, "the links were made a second time")


# class TestSourceFile(MigrationTestCase):
#     def test_the_source_keeps_no_local_group(self):
#         """A converted file stores no node group block at all: they are links."""
#         self.migrate()
#         self.open_source()

#         local = [ng.name for ng in bpy.data.node_groups if not ng.library]
#         self.assertEqual(local, [], "the file still stores some groups")
#         self.assertEqual(self.disk_groups(self.source), {})

#     def test_the_modifier_keeps_its_node_group(self):
#         self.migrate()
#         self.open_source()

#         modifier = bpy.data.objects["Driven"].modifiers["Geometry Nodes"]
#         self.assertIsNotNone(modifier.node_group)
#         self.assertEqual(modifier.node_group.name, "TopGroup")
#         self.assertIsNotNone(modifier.node_group.library)


# class TestRefusals(MigrationTestCase):
#     def test_a_name_the_library_uses_is_refused(self):
#         """The library copy is not known to be the same group, so nothing is written."""
#         bpy.ops.wm.read_factory_settings(use_empty=True)
#         other = bpy.data.node_groups.new("LeafGroup", "GeometryNodeTree")
#         other.nodes.new("GeometryNodeSetPosition")
#         other.use_fake_user = True
#         bpy.ops.wm.save_as_mainfile(filepath=str(self.lib))
#         lib_before = self.disk_groups(self.lib)

#         self.assertFalse(migrate_file_to_lib(self.source, self.lib))

#         self.assertEqual(self.disk_groups(self.lib), lib_before)
#         self.assertIn(
#             "LeafGroup",
#             self.disk_groups(self.source),
#             "the refused run wrote the source anyway",
#         )

#     def test_a_missing_source_is_refused(self):
#         self.assertFalse(migrate_file_to_lib(self.tmpdir / "no such file.blend"))

#     def test_the_library_is_not_migrated_into_itself(self):
#         self.assertFalse(migrate_file_to_lib(self.lib, self.lib))


# class TestSuffixedNames(MigrationTestCase):
#     """A file storing both `X` and its own `X.001` is refused, not converted.
#     Blender bumps the number instead of nesting: no pass keeps such a pair apart.
#     """

#     def add_suffixed_pair(self) -> None:
#         self.open_source()
#         for name, node in (
#             ("Dup", "GeometryNodeSetPosition"),
#             ("Dup.001", "GeometryNodeTransform"),
#         ):
#             group = bpy.data.node_groups.new(name, "GeometryNodeTree")
#             group.nodes.new(node)
#             group.use_fake_user = True
#         bpy.ops.wm.save_as_mainfile(filepath=str(self.source))

#     def test_the_pair_is_refused(self):
#         self.add_suffixed_pair()
#         source_before = self.disk_groups(self.source)

#         self.assertFalse(migrate_file_to_lib(self.source, self.lib))

#         self.assertFalse(self.lib.exists(), "the refused run created the library")
#         self.assertEqual(self.disk_groups(self.source), source_before)

#     def test_the_pairs_are_the_names_one_is_named_after(self):
#         self.assertEqual(
#             suffixed_pairs({"Dup", "Dup.001", "Dup.002", "Other"}),
#             [("Dup", "Dup.001"), ("Dup", "Dup.002")],
#         )
#         self.assertEqual(suffixed_pairs({"A", "B", "AB"}), [])


# class TestDependencyAlreadyStored(MynTestCase):
#     """A group whose child the library already stores.
#     The copy arrives with the child dropped, so it is repointed by name.
#     """

#     build_project = False

#     def setUp(self):
#         super().setUp()
#         self.lib = self.tmpdir / f"{self.prefix} NodeLib.blend"
#         self.source = self.tmpdir / f"{self.prefix} Main.blend"

#         # The library already holds the primitive.
#         bpy.ops.wm.read_factory_settings(use_empty=True)
#         leaf = bpy.data.node_groups.new("LeafGroup", "GeometryNodeTree")
#         leaf.interface.new_socket(
#             "Geometry", in_out="INPUT", socket_type="NodeSocketGeometry"
#         )
#         leaf.interface.new_socket(
#             "Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry"
#         )
#         leaf.interface.new_socket(
#             "Amount", in_out="INPUT", socket_type="NodeSocketFloat"
#         )
#         leaf.nodes.new("GeometryNodeSetPosition")
#         leaf.use_fake_user = True
#         bpy.ops.wm.save_as_mainfile(filepath=str(self.lib))

#         # The file links it and stores a group using it, so it has a user.
#         bpy.ops.wm.read_factory_settings(use_empty=True)
#         with bpy.data.libraries.load(
#             str(self.lib), link=True, relative=True
#         ) as (_, data_to):
#             data_to.node_groups = ["LeafGroup"]
#         mid = bpy.data.node_groups.new("MidGroup", "GeometryNodeTree")
#         mid.interface.new_socket(
#             "Geometry", in_out="INPUT", socket_type="NodeSocketGeometry"
#         )
#         mid.interface.new_socket(
#             "Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry"
#         )
#         node = mid.nodes.new("GeometryNodeGroup")
#         node.node_tree = bpy.data.node_groups["LeafGroup"]
#         node.name = "LeafGroupNode"
#         node.inputs["Amount"].default_value = 7.25
#         build_fixtures._wire_group(mid, node)
#         mesh = bpy.data.meshes.new("Quad")
#         mesh.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], [], [(0, 1, 2, 3)])
#         driven = bpy.data.objects.new("Driven", mesh)
#         bpy.context.scene.collection.objects.link(driven)
#         driven.modifiers.new("Geometry Nodes", "NODES").node_group = mid
#         bpy.ops.wm.save_as_mainfile(filepath=str(self.source))

#     def migrate(self) -> None:
#         self.assertTrue(
#             migrate_file_to_lib(self.source, self.lib), "the migration failed"
#         )

#     def test_the_library_copy_keeps_its_child(self):
#         """Handing the node its child rebuilds its sockets, resetting them."""
#         self.migrate()
#         bpy.ops.wm.open_mainfile(filepath=str(self.lib))

#         mid = bpy.data.node_groups["MidGroup"]
#         self.assertIsNone(mid.library, "the group did not become local")
#         child = mid.nodes["LeafGroupNode"].node_tree
#         self.assertIsNotNone(child, "the group node lost the group it used")
#         self.assertEqual(child, bpy.data.node_groups["LeafGroup"])
#         self.assertIsNone(child.library, "the child is still a link")
#         node = mid.nodes["LeafGroupNode"]
#         self.assertAlmostEqual(
#             node.inputs["Amount"].default_value,
#             7.25,
#             msg="the value the node held went with its sockets",
#         )


# class TestMultiInputOrder(MynTestCase):
#     """A multi-input socket orders its links by an id each link carries.
#     Ids survive the append; a link made again lands at the end, so order slips.
#     """

#     build_project = False

#     def setUp(self):
#         super().setUp()
#         self.lib = self.tmpdir / f"{self.prefix} NodeLib.blend"
#         self.source = self.tmpdir / f"{self.prefix} Main.blend"

#         # The library holds it, so every group node here loses its child too.
#         bpy.ops.wm.read_factory_settings(use_empty=True)
#         leaf = bpy.data.node_groups.new("LeafGroup", "GeometryNodeTree")
#         leaf.interface.new_socket(
#             "Geometry", in_out="INPUT", socket_type="NodeSocketGeometry"
#         )
#         leaf.interface.new_socket(
#             "Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry"
#         )
#         leaf.nodes.new("GeometryNodeSetPosition")
#         leaf.use_fake_user = True
#         bpy.ops.wm.save_as_mainfile(filepath=str(self.lib))

#         bpy.ops.wm.read_factory_settings(use_empty=True)
#         with bpy.data.libraries.load(
#             str(self.lib), link=True, relative=True
#         ) as (_, data_to):
#             data_to.node_groups = ["LeafGroup"]
#         mid = bpy.data.node_groups.new("MidGroup", "GeometryNodeTree")
#         mid.interface.new_socket(
#             "Geometry", in_out="INPUT", socket_type="NodeSocketGeometry"
#         )
#         mid.interface.new_socket(
#             "Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry"
#         )
#         mid.use_fake_user = True

#         join = mid.nodes.new("GeometryNodeJoinGeometry")
#         join.name = "Join"
#         ordered = mid.nodes.new("GeometryNodeJoinGeometry")
#         ordered.name = "Ordered"
#         ordered.location = (0, 400)
#         mover = mid.nodes.new("GeometryNodeTransform")
#         mover.name = "Mover"

#         leaves = {}
#         for name in ("LeafA", "LeafB", "LeafC"):
#             node = mid.nodes.new("GeometryNodeGroup")
#             node.node_tree = bpy.data.node_groups["LeafGroup"]
#             node.name = name
#             leaves[name] = node

#         # A plain link first, then group nodes round it: that link is kept.
#         for tail in (leaves["LeafA"], mover, leaves["LeafB"], leaves["LeafC"]):
#             mid.links.new(tail.outputs[0], join.inputs[0])

#         # Two swapped group nodes: only the recorded id keeps their order.
#         into = ordered.inputs[0]
#         for name in ("LeafA", "LeafB", "LeafC"):
#             mid.links.new(leaves[name].outputs[0], into)
#         first, last = (
#             next(
#                 link
#                 for link in mid.links
#                 if link.to_socket == into and link.from_node.name == name
#             )
#             for name in ("LeafA", "LeafC")
#         )
#         first.swap_multi_input_sort_id(last)

#         # An object drives the group, so it has a user to follow the link.
#         mesh = bpy.data.meshes.new("Quad")
#         mesh.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], [], [(0, 1, 2, 3)])
#         driven = bpy.data.objects.new("Driven", mesh)
#         bpy.context.scene.collection.objects.link(driven)
#         driven.modifiers.new("Geometry Nodes", "NODES").node_group = mid

#         bpy.ops.wm.save_as_mainfile(filepath=str(self.source))

#     def migrate(self) -> None:
#         self.assertTrue(
#             migrate_file_to_lib(self.source, self.lib), "the migration failed"
#         )

#     def test_a_plain_link_beside_rebuilt_ones_keeps_its_place(self):
#         """The surviving link keeps its id, the made-again ones used to follow it."""
#         self.migrate()
#         bpy.ops.wm.open_mainfile(filepath=str(self.lib))

#         self.assertEqual(
#             socket_order(bpy.data.node_groups["MidGroup"], "Join"),
#             ["LeafA", "Mover", "LeafB", "LeafC"],
#             "the socket came back reordered",
#         )


# class TestFollowers(MigrationTestCase):
#     """The files that use the groups *through* the converted file follow them.
#     Their links are repointed, or the group nodes they feed lose their tree.
#     """

#     def setUp(self):
#         super().setUp()
#         self.user = build_fixtures.build_user(
#             self.source, ["TopGroup", "ShaderGroup"], self.prefix
#         )

#     def test_the_user_file_links_the_library(self):
#         """The group it linked has moved, so the user links the library instead."""
#         self.migrate()

#         self.assertEqual(self.disk_libraries(self.user), {str(self.lib.resolve())})
#         self.assertNotIn(str(self.source.resolve()), self.disk_libraries(self.user))


# if __name__ == "__main__":
#     unittest.main()

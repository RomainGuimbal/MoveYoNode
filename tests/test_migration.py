"""Tests for the single-library transition.

The transition takes every node group a file stores locally and puts it in the
library file, leaving the file linking them from there. Assertions about the
result are made against the bytes on disk, because the work happens in a
background Blender process; assertions that need a live session reopen the file
first.
"""

import io
import unittest
from contextlib import redirect_stdout

import bpy

from move_yo_node import preferences
from move_yo_node.migration import migrate_file_to_lib, suffixed_pairs
from tests import MynTestCase, build_fixtures

GROUPS = {"LeafGroup", "MidGroup", "TopGroup", "ShaderGroup"}


def socket_order(tree, node_name: str) -> list[str]:
    """Names of the nodes feeding a multi-input socket, in the order it shows.

    A multi-input socket lays its links out by the id each one carries, so the
    order is not the order the links appear in nor the order they were made.
    """
    into = tree.nodes[node_name].inputs[0]
    links = sorted(
        (link for link in tree.links if link.to_socket == into),
        key=lambda link: link.multi_input_sort_id,
    )
    return [link.from_node.name for link in links]



class MigrationTestCase(MynTestCase):
    """A file holding every kind of node group user, and no library yet."""

    build_project = False

    def setUp(self):
        super().setUp()
        self.transition = build_fixtures.build_transition(self.tmpdir, self.prefix)
        self.source = self.transition["main"]
        self.lib = self.transition["lib"]

    def migrate(self) -> None:
        self.assertTrue(
            migrate_file_to_lib(self.source, self.lib), "the migration failed"
        )

    def open_source(self) -> None:
        bpy.ops.wm.open_mainfile(filepath=str(self.source))

    def open_lib(self) -> None:
        bpy.ops.wm.open_mainfile(filepath=str(self.lib))


class TestLibraryContents(MigrationTestCase):
    def test_creates_the_library(self):
        self.assertFalse(self.lib.exists(), "the fixture must not ship a library")

        self.migrate()

        self.assertTrue(self.lib.is_file())

    def test_every_local_group_lands_in_the_library(self):
        self.migrate()

        self.assertEqual(set(self.disk_groups(self.lib)), GROUPS)
        for name, library in self.disk_groups(self.lib).items():
            self.assertIsNone(library, f"{name} is not stored in the library")

    def test_the_library_stores_each_group_once(self):
        """A dependency copied under a suffixed name would be a second home."""
        self.migrate()

        self.assertEqual(len(self.disk_groups(self.lib)), len(GROUPS))

    def test_the_dependencies_stay_inside_the_library(self):
        """The library links nothing: the groups it holds use each other."""
        self.migrate()

        self.assertEqual(self.disk_libraries(self.lib), set())

    def test_the_internal_chain_still_resolves(self):
        self.migrate()
        self.open_lib()

        node = bpy.data.node_groups["TopGroup"].nodes["MidGroupNode"]
        self.assertIsNotNone(node.node_tree, "the chain broke in the library")
        self.assertEqual(node.node_tree, bpy.data.node_groups["MidGroup"])
        leaf_node = node.node_tree.nodes["LeafGroupNode"]
        self.assertEqual(leaf_node.node_tree, bpy.data.node_groups["LeafGroup"])

    def test_the_internal_chain_keeps_its_noodles(self):
        """A dependency appended with its parent keeps its wiring, once."""
        self.migrate()
        self.open_lib()

        top = bpy.data.node_groups["TopGroup"]
        wired = {(l.from_node.name, l.to_node.name) for l in top.links}
        self.assertEqual(
            wired,
            {("Group Input", "MidGroupNode"), ("MidGroupNode", "Group Output")},
            "the chain lost its wiring",
        )
        mid = bpy.data.node_groups["MidGroup"]
        self.assertEqual(len(mid.links), 2, "the links were made a second time")

    def test_the_chain_keeps_its_input_values(self):
        """The append carries the trees whole; no socket is rebuilt here."""
        self.migrate()
        self.open_lib()

        mid_node = bpy.data.node_groups["TopGroup"].nodes["MidGroupNode"]
        self.assertAlmostEqual(mid_node.inputs["Scale"].default_value, 2.5)
        leaf_node = bpy.data.node_groups["MidGroup"].nodes["LeafGroupNode"]
        self.assertAlmostEqual(leaf_node.inputs["Amount"].default_value, 7.25)

    def test_the_shader_group_moves_too(self):
        self.migrate()

        self.assertIn("ShaderGroup", self.disk_groups(self.lib))
        self.assertIsNone(self.disk_groups(self.lib)["ShaderGroup"])

    def test_the_library_holds_the_groups_alone(self):
        """Objects and materials stay in the file; only node groups move."""
        self.migrate()
        self.open_lib()

        self.assertEqual(set(bpy.data.objects), set())
        self.assertEqual(set(bpy.data.materials), set())


class TestSourceFile(MigrationTestCase):
    def test_the_source_keeps_no_local_group(self):
        """A converted file stores no node group block at all: they are links."""
        self.migrate()
        self.open_source()

        local = [ng.name for ng in bpy.data.node_groups if not ng.library]
        self.assertEqual(local, [], "the file still stores some groups")
        self.assertEqual(self.disk_groups(self.source), {})

    def test_the_source_links_the_library(self):
        self.migrate()

        self.assertEqual(self.disk_libraries(self.source), {str(self.lib.resolve())})

    def test_the_source_keeps_its_objects(self):
        self.migrate()
        self.open_source()

        self.assertIn("Driven", bpy.data.objects)
        self.assertIn("Plain", bpy.data.objects)

    def test_the_group_nodes_resolve_from_the_library(self):
        self.migrate()
        self.open_source()

        top = bpy.data.node_groups["TopGroup"]
        self.assertIsNotNone(top.library, "the group is still local to the file")
        self.assertEqual(bpy.path.abspath(top.library.filepath), str(self.lib.resolve()))
        self.assertEqual(top.name, "TopGroup", "the linked name was suffixed")
        node = bpy.data.node_groups["TopGroup"].nodes["MidGroupNode"]
        self.assertIsNotNone(node.node_tree, "the group node lost its tree")

    def test_the_modifier_keeps_its_node_group(self):
        self.migrate()
        self.open_source()

        modifier = bpy.data.objects["Driven"].modifiers["Geometry Nodes"]
        self.assertIsNotNone(modifier.node_group)
        self.assertEqual(modifier.node_group.name, "TopGroup")
        self.assertIsNotNone(modifier.node_group.library)

    def test_the_material_group_node_keeps_its_tree(self):
        self.migrate()
        self.open_source()

        material = bpy.data.materials["Shader"]
        group_nodes = [n for n in material.node_tree.nodes if n.type == "GROUP"]
        self.assertEqual(len(group_nodes), 1)
        self.assertIsNotNone(group_nodes[0].node_tree)
        self.assertEqual(group_nodes[0].node_tree.name, "ShaderGroup")


class TestRepeatedRuns(MigrationTestCase):
    def test_a_second_run_changes_nothing(self):
        self.migrate()
        lib_before = self.disk_groups(self.lib)
        source_before = self.disk_groups(self.source)

        self.assertTrue(migrate_file_to_lib(self.source, self.lib))

        self.assertEqual(self.disk_groups(self.lib), lib_before)
        self.assertEqual(self.disk_groups(self.source), source_before)

    def test_a_file_without_local_groups_does_nothing(self):
        """Nothing to move must not create an empty library either."""
        empty = self.tmpdir / f"{self.prefix} Main empty.blend"
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.wm.save_as_mainfile(filepath=str(empty))

        self.assertTrue(migrate_file_to_lib(empty, self.lib))

        self.assertFalse(self.lib.exists())


class TestRefusals(MigrationTestCase):
    def test_a_name_the_library_uses_is_refused(self):
        """The library copy is not known to be the same group, so nothing is written."""
        bpy.ops.wm.read_factory_settings(use_empty=True)
        other = bpy.data.node_groups.new("LeafGroup", "GeometryNodeTree")
        other.nodes.new("GeometryNodeSetPosition")
        other.use_fake_user = True
        bpy.ops.wm.save_as_mainfile(filepath=str(self.lib))
        lib_before = self.disk_groups(self.lib)

        self.assertFalse(migrate_file_to_lib(self.source, self.lib))

        self.assertEqual(self.disk_groups(self.lib), lib_before)
        self.assertIn(
            "LeafGroup",
            self.disk_groups(self.source),
            "the refused run wrote the source anyway",
        )
        self.assertIsNone(self.disk_groups(self.source)["LeafGroup"])

    def test_a_missing_source_is_refused(self):
        self.assertFalse(migrate_file_to_lib(self.tmpdir / "no such file.blend"))

    def test_the_library_is_not_migrated_into_itself(self):
        self.assertFalse(migrate_file_to_lib(self.lib, self.lib))

    def test_the_default_library_lives_where_the_preferences_point(self):
        """Called without a target, the library is the one the preferences name."""
        self.assertTrue(migrate_file_to_lib(self.source))

        self.assertEqual(preferences.lib_file_path().resolve(), self.lib.resolve())
        self.assertIn("LeafGroup", self.disk_groups(self.lib))


class TestSuffixedNames(MigrationTestCase):
    """A file storing both `X` and its own `X.001` is refused, not converted.

    Storing a group appends it, and an append copies every dependency that is
    still local alongside it; those copies are merged back onto the group they
    came from by name, a copy of `X` arriving as `X.001`. Blender bumps the
    number instead of nesting it, so the copy of a group *named* `X.001`
    arrives as `X.002`, inside the pattern of `X`. No pass keeps such a pair
    apart, so the run stops with a message instead of folding two groups
    together or dying on a datablock it already removed.
    """

    def add_suffixed_pair(self) -> None:
        self.open_source()
        for name, node in (
            ("Dup", "GeometryNodeSetPosition"),
            ("Dup.001", "GeometryNodeTransform"),
        ):
            group = bpy.data.node_groups.new(name, "GeometryNodeTree")
            group.nodes.new(node)
            group.use_fake_user = True
        bpy.ops.wm.save_as_mainfile(filepath=str(self.source))

    def test_the_pair_is_refused(self):
        self.add_suffixed_pair()

        self.assertFalse(migrate_file_to_lib(self.source, self.lib))

    def test_nothing_is_written(self):
        self.add_suffixed_pair()
        source_before = self.disk_groups(self.source)

        migrate_file_to_lib(self.source, self.lib)

        self.assertFalse(self.lib.exists(), "the refused run created the library")
        self.assertEqual(self.disk_groups(self.source), source_before)

    def test_the_message_names_the_pair_and_the_fix(self):
        self.add_suffixed_pair()

        output = io.StringIO()
        with redirect_stdout(output):
            migrate_file_to_lib(self.source, self.lib)

        printed = output.getvalue()
        self.assertIn("'Dup' and 'Dup.001'", printed)
        self.assertIn("rename one of them", printed)
        self.assertIn("nothing was written", printed)

    def test_the_pairs_are_the_names_one_is_named_after(self):
        self.assertEqual(
            suffixed_pairs({"Dup", "Dup.001", "Dup.002", "Other"}),
            [("Dup", "Dup.001"), ("Dup", "Dup.002")],
        )
        self.assertEqual(suffixed_pairs({"A", "B", "AB"}), [])


class TestDependencyAlreadyStored(MynTestCase):
    """A group whose child the library already stores.

    The source can only reach that child through a link into the library, and a
    file cannot link a datablock from itself, so the copy arrives with the child
    dropped. The name is the only thing that survives the transfer, and
    re-pointing the copy at the library's own datablock is what keeps the group
    usable. This is the ordinary case: the file was linked to the library long
    before it is converted, so its dependencies are already stored.
    """

    build_project = False

    def setUp(self):
        super().setUp()
        self.lib = self.tmpdir / f"{self.prefix} NodeLib.blend"
        self.source = self.tmpdir / f"{self.prefix} Main.blend"

        # The library already holds the primitive.
        bpy.ops.wm.read_factory_settings(use_empty=True)
        leaf = bpy.data.node_groups.new("LeafGroup", "GeometryNodeTree")
        leaf.interface.new_socket(
            "Geometry", in_out="INPUT", socket_type="NodeSocketGeometry"
        )
        leaf.interface.new_socket(
            "Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry"
        )
        leaf.interface.new_socket(
            "Amount", in_out="INPUT", socket_type="NodeSocketFloat"
        )
        leaf.nodes.new("GeometryNodeSetPosition")
        leaf.use_fake_user = True
        bpy.ops.wm.save_as_mainfile(filepath=str(self.lib))

        # The file being converted links it from the library, and stores a group
        # that uses it plus an object, so the group has a user to follow.
        bpy.ops.wm.read_factory_settings(use_empty=True)
        with bpy.data.libraries.load(
            str(self.lib), link=True, relative=True
        ) as (_, data_to):
            data_to.node_groups = ["LeafGroup"]
        mid = bpy.data.node_groups.new("MidGroup", "GeometryNodeTree")
        mid.interface.new_socket(
            "Geometry", in_out="INPUT", socket_type="NodeSocketGeometry"
        )
        mid.interface.new_socket(
            "Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry"
        )
        node = mid.nodes.new("GeometryNodeGroup")
        node.node_tree = bpy.data.node_groups["LeafGroup"]
        node.name = "LeafGroupNode"
        node.inputs["Amount"].default_value = 7.25
        build_fixtures._wire_group(mid, node)
        mesh = bpy.data.meshes.new("Quad")
        mesh.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], [], [(0, 1, 2, 3)])
        driven = bpy.data.objects.new("Driven", mesh)
        bpy.context.scene.collection.objects.link(driven)
        driven.modifiers.new("Geometry Nodes", "NODES").node_group = mid
        bpy.ops.wm.save_as_mainfile(filepath=str(self.source))

    def migrate(self) -> None:
        self.assertTrue(
            migrate_file_to_lib(self.source, self.lib), "the migration failed"
        )

    def test_the_library_copy_keeps_its_child(self):
        self.migrate()
        bpy.ops.wm.open_mainfile(filepath=str(self.lib))

        mid = bpy.data.node_groups["MidGroup"]
        self.assertIsNone(mid.library, "the group did not become local")
        child = mid.nodes["LeafGroupNode"].node_tree
        self.assertIsNotNone(child, "the group node lost the group it used")
        self.assertEqual(child, bpy.data.node_groups["LeafGroup"])
        self.assertIsNone(child.library, "the child is still a link")

    def test_the_library_copy_keeps_the_values_on_its_child(self):
        """Handing the node its child rebuilds its sockets, resetting them."""
        self.migrate()
        bpy.ops.wm.open_mainfile(filepath=str(self.lib))

        node = bpy.data.node_groups["MidGroup"].nodes["LeafGroupNode"]
        self.assertAlmostEqual(
            node.inputs["Amount"].default_value,
            7.25,
            msg="the value the node held went with its sockets",
        )

    def test_the_library_copy_keeps_the_noodles_on_its_child(self):
        """The link goes with the tree, so a group node without one is orphaned."""
        self.migrate()
        bpy.ops.wm.open_mainfile(filepath=str(self.lib))

        mid = bpy.data.node_groups["MidGroup"]
        wired = {(l.from_node.name, l.to_node.name) for l in mid.links}
        self.assertEqual(
            wired,
            {("Group Input", "LeafGroupNode"), ("LeafGroupNode", "Group Output")},
            "the group node is left floating",
        )

    def test_the_library_stores_the_child_once(self):
        self.migrate()

        self.assertEqual(set(self.disk_groups(self.lib)), {"LeafGroup", "MidGroup"})

    def test_the_source_resolves_through_the_library(self):
        self.migrate()
        bpy.ops.wm.open_mainfile(filepath=str(self.source))

        mid = bpy.data.node_groups["MidGroup"]
        self.assertIsNotNone(mid.library, "the group is still local to the file")
        child = mid.nodes["LeafGroupNode"].node_tree
        self.assertIsNotNone(child, "the group node lost the group it used")
        self.assertEqual(child.name, "LeafGroup")

    def test_the_modifier_still_drives_the_group(self):
        self.migrate()
        bpy.ops.wm.open_mainfile(filepath=str(self.source))

        modifier = bpy.data.objects["Driven"].modifiers["Geometry Nodes"]
        self.assertIsNotNone(modifier.node_group)
        self.assertEqual(modifier.node_group.name, "MidGroup")


class TestViewerNode(MynTestCase):
    """A link ending on a Viewer is the node editor's, not the file's.

    Blender builds a Viewer's sockets on demand and refuses to have them added
    through the API, so they cannot be reconnected the way a group node's links
    are, and they do not need to be: the editor rebuilds what it shows. One such
    link used to refuse the whole run, which left the file unmigrated.
    """

    build_project = False

    def setUp(self):
        super().setUp()
        self.lib = self.tmpdir / f"{self.prefix} NodeLib.blend"
        self.source = self.tmpdir / f"{self.prefix} Main.blend"

        # The library already holds the primitive, so the group node in the file
        # reaches it through a link and loses its child on the way in.
        bpy.ops.wm.read_factory_settings(use_empty=True)
        leaf = bpy.data.node_groups.new("LeafGroup", "GeometryNodeTree")
        leaf.interface.new_socket(
            "Geometry", in_out="INPUT", socket_type="NodeSocketGeometry"
        )
        leaf.interface.new_socket(
            "Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry"
        )
        leaf.nodes.new("GeometryNodeSetPosition")
        leaf.use_fake_user = True
        bpy.ops.wm.save_as_mainfile(filepath=str(self.lib))

        bpy.ops.wm.read_factory_settings(use_empty=True)
        with bpy.data.libraries.load(
            str(self.lib), link=True, relative=True
        ) as (_, data_to):
            data_to.node_groups = ["LeafGroup"]
        mid = bpy.data.node_groups.new("MidGroup", "GeometryNodeTree")
        mid.interface.new_socket(
            "Geometry", in_out="INPUT", socket_type="NodeSocketGeometry"
        )
        mid.interface.new_socket(
            "Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry"
        )
        node = mid.nodes.new("GeometryNodeGroup")
        node.node_tree = bpy.data.node_groups["LeafGroup"]
        node.name = "LeafGroupNode"
        build_fixtures._wire_group(mid, node)
        viewer = mid.nodes.new("GeometryNodeViewer")
        mid.links.new(node.outputs[0], viewer.inputs[0])
        mid.use_fake_user = True
        bpy.ops.wm.save_as_mainfile(filepath=str(self.source))

    def test_the_viewer_does_not_stop_the_run(self):
        self.assertTrue(
            migrate_file_to_lib(self.source, self.lib), "the migration failed"
        )
        bpy.ops.wm.open_mainfile(filepath=str(self.lib))

        mid = bpy.data.node_groups["MidGroup"]
        self.assertIsNotNone(
            mid.nodes["LeafGroupNode"].node_tree, "the group node lost its child"
        )
        self.assertEqual(set(self.disk_groups(self.lib)), {"LeafGroup", "MidGroup"})

    def test_the_other_noodles_are_still_made_again(self):
        """Leaving the Viewer out must not switch the re-wiring off."""
        self.assertTrue(
            migrate_file_to_lib(self.source, self.lib), "the migration failed"
        )
        bpy.ops.wm.open_mainfile(filepath=str(self.lib))

        mid = bpy.data.node_groups["MidGroup"]
        wired = {
            (l.from_node.name, l.to_node.name)
            for l in mid.links
            if l.to_node.type != "VIEWER"
        }
        self.assertEqual(
            wired,
            {("Group Input", "LeafGroupNode"), ("LeafGroupNode", "Group Output")},
            "the links around the group node were lost",
        )


class TestMultiInputOrder(MynTestCase):
    """A multi-input socket orders its links by an id each link carries.

    The append keeps that id on the links that survive the transfer, and a link
    made again lands at the end, so a socket that both kept and lost links used
    to come back reordered. Join Geometry is where it shows: the group nodes on
    it lose their child and are wired again, a plain node beside them does not.
    """

    build_project = False

    def setUp(self):
        super().setUp()
        self.lib = self.tmpdir / f"{self.prefix} NodeLib.blend"
        self.source = self.tmpdir / f"{self.prefix} Main.blend"

        # The library already holds the primitive, so every group node in the
        # file reaches it through a link and loses its child on the way in.
        bpy.ops.wm.read_factory_settings(use_empty=True)
        leaf = bpy.data.node_groups.new("LeafGroup", "GeometryNodeTree")
        leaf.interface.new_socket(
            "Geometry", in_out="INPUT", socket_type="NodeSocketGeometry"
        )
        leaf.interface.new_socket(
            "Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry"
        )
        leaf.nodes.new("GeometryNodeSetPosition")
        leaf.use_fake_user = True
        bpy.ops.wm.save_as_mainfile(filepath=str(self.lib))

        bpy.ops.wm.read_factory_settings(use_empty=True)
        with bpy.data.libraries.load(
            str(self.lib), link=True, relative=True
        ) as (_, data_to):
            data_to.node_groups = ["LeafGroup"]
        mid = bpy.data.node_groups.new("MidGroup", "GeometryNodeTree")
        mid.interface.new_socket(
            "Geometry", in_out="INPUT", socket_type="NodeSocketGeometry"
        )
        mid.interface.new_socket(
            "Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry"
        )
        mid.use_fake_user = True

        join = mid.nodes.new("GeometryNodeJoinGeometry")
        join.name = "Join"
        ordered = mid.nodes.new("GeometryNodeJoinGeometry")
        ordered.name = "Ordered"
        ordered.location = (0, 400)
        mover = mid.nodes.new("GeometryNodeTransform")
        mover.name = "Mover"

        leaves = {}
        for name in ("LeafA", "LeafB", "LeafC"):
            node = mid.nodes.new("GeometryNodeGroup")
            node.node_tree = bpy.data.node_groups["LeafGroup"]
            node.name = name
            leaves[name] = node

        # A plain link first, then group nodes around and after it: the socket
        # keeps that one link and has the other three made again.
        for tail in (leaves["LeafA"], mover, leaves["LeafB"], leaves["LeafC"]):
            mid.links.new(tail.outputs[0], join.inputs[0])

        # Group nodes alone, then two of them swapped: the order the socket
        # shows is not the order the links were made in, and every link is
        # rebuilt, so nothing but the recorded order can keep it.
        into = ordered.inputs[0]
        for name in ("LeafA", "LeafB", "LeafC"):
            mid.links.new(leaves[name].outputs[0], into)
        first, last = (
            next(
                link
                for link in mid.links
                if link.to_socket == into and link.from_node.name == name
            )
            for name in ("LeafA", "LeafC")
        )
        first.swap_multi_input_sort_id(last)

        # An object drives the group, so it has a user to follow the link and
        # the converted file still resolves it afterwards.
        mesh = bpy.data.meshes.new("Quad")
        mesh.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], [], [(0, 1, 2, 3)])
        driven = bpy.data.objects.new("Driven", mesh)
        bpy.context.scene.collection.objects.link(driven)
        driven.modifiers.new("Geometry Nodes", "NODES").node_group = mid

        bpy.ops.wm.save_as_mainfile(filepath=str(self.source))

    def migrate(self) -> None:
        self.assertTrue(
            migrate_file_to_lib(self.source, self.lib), "the migration failed"
        )

    def test_a_plain_link_beside_rebuilt_ones_keeps_its_place(self):
        """The surviving link keeps its id, the made-again ones used to follow it."""
        self.migrate()
        bpy.ops.wm.open_mainfile(filepath=str(self.lib))

        self.assertEqual(
            socket_order(bpy.data.node_groups["MidGroup"], "Join"),
            ["LeafA", "Mover", "LeafB", "LeafC"],
            "the socket came back reordered",
        )

    def test_a_socket_of_rebuilt_links_keeps_its_order(self):
        self.migrate()
        bpy.ops.wm.open_mainfile(filepath=str(self.lib))

        self.assertEqual(
            socket_order(bpy.data.node_groups["MidGroup"], "Ordered"),
            ["LeafC", "LeafB", "LeafA"],
            "the socket came back in the order the links were made",
        )

    def test_the_converted_file_keeps_the_order(self):
        """The handover only moves the users onto the link, so the order stays."""
        self.migrate()
        bpy.ops.wm.open_mainfile(filepath=str(self.source))

        mid = bpy.data.node_groups["MidGroup"]
        self.assertEqual(
            socket_order(mid, "Join"), ["LeafA", "Mover", "LeafB", "LeafC"]
        )
        self.assertEqual(socket_order(mid, "Ordered"), ["LeafC", "LeafB", "LeafA"])


class TestAdoption(MigrationTestCase):
    """A library that links a group from the file being converted takes it over.

    This is what makes the order of the conversion free: a group moved into the
    library keeps using whatever it used, wherever that lived, and the file that
    held the dependency is converted later.
    """

    def setUp(self):
        super().setUp()
        # A library that already uses LeafGroup, linked from the file it will
        # end up storing: the case the conversion has to recognise as its own.
        bpy.ops.wm.read_factory_settings(use_empty=True)
        with bpy.data.libraries.load(
            str(self.source), link=True, relative=True
        ) as (_, data_to):
            data_to.node_groups = ["LeafGroup"]
        wrapper = bpy.data.node_groups.new("Wrapper", "GeometryNodeTree")
        wrapper.use_fake_user = True
        wrapper.nodes.new("GeometryNodeGroup").node_tree = bpy.data.node_groups[
            "LeafGroup"
        ]
        bpy.ops.wm.save_as_mainfile(filepath=str(self.lib))

    def test_the_linked_group_becomes_local(self):
        self.migrate()

        self.assertIsNone(
            self.disk_groups(self.lib)["LeafGroup"],
            "the library still links the group it was supposed to store",
        )

    def test_the_library_keeps_no_link_to_the_converted_file(self):
        self.migrate()

        self.assertEqual(self.disk_libraries(self.lib), set())

    def test_the_users_inside_the_library_follow_the_copy(self):
        self.migrate()
        self.open_lib()

        leaf = bpy.data.node_groups["LeafGroup"]
        self.assertIsNone(leaf.library)
        node = bpy.data.node_groups["Wrapper"].nodes[0]
        self.assertEqual(node.node_tree, leaf, "Wrapper still points at the link")

    def test_the_converted_file_links_the_library(self):
        self.migrate()
        self.open_source()

        self.assertEqual(self.disk_libraries(self.source), {str(self.lib.resolve())})
        leaf = bpy.data.node_groups["LeafGroup"]
        self.assertIsNotNone(leaf.library, "the group is still local to the file")


class TestFollowers(MigrationTestCase):
    """The files that use the groups *through* the converted file follow them.

    A group is not used only by the file that stores it. The other files link it
    from there, so converting the source moves the groups out from under them:
    those links have to be repointed at the library, or the group nodes they
    feed come back without a tree.
    """

    def setUp(self):
        super().setUp()
        self.user = build_fixtures.build_user(
            self.source, ["TopGroup", "ShaderGroup"], self.prefix
        )

    def open_user(self) -> None:
        bpy.ops.wm.open_mainfile(filepath=str(self.user))

    def test_the_user_file_links_the_library(self):
        self.migrate()

        self.assertEqual(
            self.disk_libraries(self.user), {str(self.lib.resolve())}
        )

    def test_the_user_file_stops_linking_the_converted_file(self):
        self.migrate()

        self.assertNotIn(
            str(self.source.resolve()), self.disk_libraries(self.user)
        )

    def test_the_modifier_keeps_its_node_group(self):
        self.migrate()
        self.open_user()

        modifier = bpy.data.objects["UserDriven"].modifiers["Geometry Nodes"]
        self.assertIsNotNone(modifier.node_group, "the file lost its group")
        self.assertEqual(modifier.node_group.name, "TopGroup")
        self.assertEqual(
            bpy.path.abspath(modifier.node_group.library.filepath),
            str(self.lib.resolve()),
        )

    def test_the_material_group_node_keeps_its_tree(self):
        self.migrate()
        self.open_user()

        material = bpy.data.materials["UserShader"]
        group_nodes = [n for n in material.node_tree.nodes if n.type == "GROUP"]
        self.assertEqual(len(group_nodes), 1)
        self.assertIsNotNone(group_nodes[0].node_tree)
        self.assertEqual(group_nodes[0].node_tree.name, "ShaderGroup")
        self.assertIsNotNone(group_nodes[0].node_tree.library)

    def test_the_chain_inside_the_user_file_resolves(self):
        """The group it links uses another group: both have to arrive."""
        self.migrate()
        self.open_user()

        node = bpy.data.node_groups["TopGroup"].nodes["MidGroupNode"]
        self.assertIsNotNone(node.node_tree, "the chain broke")
        self.assertEqual(node.node_tree.name, "MidGroup")

    def test_a_file_holding_its_own_copy_is_left_alone(self):
        """A local group of the same name is not known to be the migrated one.

        Such a file references the group through the converted file, but the
        datablock it holds is its own: replacing it with the link would hand it
        a different tree under the name it kept.
        """
        other = self.tmpdir / f"{self.prefix} Local.blend"
        bpy.ops.wm.read_factory_settings(use_empty=True)
        with bpy.data.libraries.load(
            str(self.source), link=True, relative=True
        ) as (_, data_to):
            data_to.node_groups = ["ShaderGroup"]
        # A linked group nothing uses is dropped on save, and this file has to
        # keep linking one group from the converted file.
        material = bpy.data.materials.new("LocalShader")
        material.node_tree.nodes.new("ShaderNodeGroup").node_tree = data_to.node_groups[
            0
        ]
        material.node_tree.nodes.new("ShaderNodeOutputMaterial")
        mesh = bpy.data.meshes.new("LocalQuad")
        mesh.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], [], [(0, 1, 2, 3)])
        mesh.materials.append(material)
        bpy.context.scene.collection.objects.link(
            bpy.data.objects.new("LocalPlain", mesh)
        )
        mine = bpy.data.node_groups.new("TopGroup", "GeometryNodeTree")
        mine.use_fake_user = True
        mine.nodes.new("GeometryNodeSetPosition").name = "MineOnly"
        bpy.ops.wm.save_as_mainfile(filepath=str(other))
        # The migration never rewrites the file the session has open: that file
        # is the one it converts, so it is what stays open.
        self.open_source()

        self.migrate()

        bpy.ops.wm.open_mainfile(filepath=str(other))
        top = bpy.data.node_groups["TopGroup"]
        self.assertIsNone(top.library, "the local group was replaced by a link")
        self.assertIn("MineOnly", top.nodes)
        # The group that file really linked still follows the migration.
        shader = bpy.data.node_groups["ShaderGroup"]
        self.assertIsNotNone(shader.library, "the linked group did not follow")
        self.assertEqual(
            bpy.path.abspath(shader.library.filepath), str(self.lib.resolve())
        )


class TestRegistration(MynTestCase):
    build_project = False

    def test_the_operator_is_registered(self):
        from move_yo_node import migration

        self.assertEqual(
            migration.MYN_OT_migrate_file_to_lib.bl_idname,
            "node.myn_migrate_file_to_lib",
        )
        # The class object is not exposed on bpy.types in 5.x; the operator is
        # what the user actually calls, so that is what the test checks.
        self.assertTrue(
            hasattr(bpy.ops.node, "myn_migrate_file_to_lib"),
            "the operator was never registered",
        )


if __name__ == "__main__":
    unittest.main()

"""Tests for pushing a node group this file stores into the library file.
A push runs in a background Blender process, so what was stored is read from
disk. Both heavy cases are about the group's neighbours in the library.
"""

import contextlib
import io
import types
import unittest

import bpy

from move_yo_node.push import MYN_OT_push_node_group, modifier_group, push_ng_to_lib
from tests import MynTestCase, build_fixtures


def _group(name: str, marker: str | None = None):
    """A geometry group, optionally holding one node that names it."""
    ng = bpy.data.node_groups.new(name, "GeometryNodeTree")
    ng.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    ng.use_fake_user = True
    if marker is not None:
        ng.nodes.new("GeometryNodeSetPosition").name = marker
    return ng


def _tree_nodes(ng) -> set[str]:
    return {node.name for node in ng.nodes}


class _Layout:
    """Stands in for a UILayout: a dialog cannot be drawn outside a window."""

    def __init__(self):
        self.calls = []

    def column(self):
        return self

    def label(self, **kwargs):
        self.calls.append(("label", kwargs.get("text", "")))

    def separator(self):
        self.calls.append("separator")

    def prop(self, owner, name):
        self.calls.append(("prop", name))


class TestPushToLib(MynTestCase):
    """The ordinary push: a local group whose child the library already stores."""

    def push(self, name: str, overwrite: bool = False) -> bool:
        self.open_file(self.main)
        return push_ng_to_lib(name, overwrite=overwrite)

    def open_lib(self):
        self.open_file(self.lib)

    def test_the_group_lands_in_the_library(self):
        self.assertTrue(self.push("LocalGroup"))

        groups = self.disk_groups(self.lib)
        self.assertIn("LocalGroup", groups)
        self.assertIsNone(
            groups["LocalGroup"], "the library stored a link, not the group"
        )
        for name in ("BaseGroup", "LeafGroup", "MidGroup", "TopGroup"):
            self.assertIn(name, groups, f"the library lost {name}")

    def test_the_source_links_the_library_and_drops_its_copy(self):
        self.assertTrue(self.push("LocalGroup"))

        self.assertIn(str(self.lib.resolve()), self.disk_libraries(self.main))
        self.assertNotIn("LocalGroup", self.disk_groups(self.main))

    def test_the_copy_uses_the_library_group_and_not_a_second_copy(self):
        self.assertTrue(self.push("LocalGroup"))
        self.open_lib()

        pushed = bpy.data.node_groups["LocalGroup"]
        child = pushed.nodes["TopGroupNode"].node_tree
        self.assertIsNotNone(child, "the group node lost the group it used")
        self.assertEqual(child, bpy.data.node_groups["TopGroup"])
        self.assertIsNone(child.library, "the child is still a link")
        grandchild = child.nodes["MidGroupNode"].node_tree
        self.assertEqual(grandchild, bpy.data.node_groups["MidGroup"])

    def test_an_unknown_group_is_refused(self):
        self.assertFalse(self.push("NoSuchGroup"))

    def test_a_group_the_file_links_is_refused(self):
        """Pushing a link would give a group that has a home a second one."""
        self.assertFalse(self.push("TopGroup"))
        self.assertNotIn(
            "TopGroup.001", self.disk_groups(self.lib), "the library was written"
        )

    def test_a_group_using_a_local_group_is_refused(self):
        """The append would copy that child into the library, a second home."""
        self.open_file(self.main)
        helper = _group("Helper")
        parent = _group("LocalParent")
        parent.nodes.new("GeometryNodeGroup").node_tree = helper
        bpy.ops.wm.save_mainfile()

        self.assertFalse(push_ng_to_lib("LocalParent"))
        self.assertNotIn("LocalParent", self.disk_groups(self.lib))
        self.assertIn("LocalParent", self.disk_groups(self.main))

    def test_the_files_that_used_the_group_follow_it(self):
        user = build_fixtures.build_user(self.main, ["LocalGroup"])
        self.assertIn(str(self.main.resolve()), self.disk_libraries(user))

        self.assertTrue(self.push("LocalGroup"))

        self.assertIn(str(self.lib.resolve()), self.disk_libraries(user))
        self.assertNotIn(
            str(self.main.resolve()),
            self.disk_libraries(user),
            "the user file still links the file the group left",
        )


class TestPushUnderATakenName(MynTestCase):
    """The library already stores a group under the pushed name, and uses it."""

    build_project = False

    def setUp(self):
        super().setUp()
        self.lib = self.tmpdir / f"{self.prefix} NodeLib.blend"
        self.source = self.tmpdir / f"{self.prefix} Main.blend"

        bpy.ops.wm.read_factory_settings(use_empty=True)
        shared = _group("Shared", marker="LibOnly")
        parent = _group("Parent")
        node = parent.nodes.new("GeometryNodeGroup")
        node.node_tree = shared
        node.name = "SharedNode"
        build_fixtures._wire_group(parent, node)
        bpy.ops.wm.save_as_mainfile(filepath=str(self.lib))

        bpy.ops.wm.read_factory_settings(use_empty=True)
        # Driven, so the link the push leaves has a user and stays in the file.
        pushed = _group("Shared", marker="PushedOnly")
        build_fixtures._driven_object("Driven", pushed)
        bpy.ops.wm.save_as_mainfile(filepath=str(self.source))

    def push(self, overwrite: bool) -> bool:
        self.open_file(self.source)
        return push_ng_to_lib("Shared", overwrite=overwrite)

    def open_lib(self):
        self.open_file(self.lib)

    def test_without_overwrite_nothing_is_written(self):
        self.assertFalse(self.push(overwrite=False))

        self.assertEqual(set(self.disk_groups(self.lib)), {"Shared", "Parent"})

    def test_with_overwrite_the_library_group_is_replaced(self):
        self.assertTrue(self.push(overwrite=True))
        self.open_lib()

        stored = bpy.data.node_groups["Shared"]
        self.assertIsNone(stored.library)
        self.assertEqual(_tree_nodes(stored), {"PushedOnly"})
        # ``Parent`` used the group that was just replaced, so it follows it.
        parent = bpy.data.node_groups["Parent"]
        self.assertEqual(
            parent.nodes["SharedNode"].node_tree,
            stored,
            "the library lost the user of the group it replaced",
        )


class TestPushKeepsWhatTheChildCarried(MynTestCase):
    """The library stores the child: its values and noodles survive.
    Handing a node its tree rebuilds its sockets, losing values and links.
    """

    build_project = False

    def setUp(self):
        super().setUp()
        self.lib = self.tmpdir / f"{self.prefix} NodeLib.blend"
        self.source = self.tmpdir / f"{self.prefix} Main.blend"

        bpy.ops.wm.read_factory_settings(use_empty=True)
        leaf = _group("LeafGroup")
        leaf.interface.new_socket("Amount", in_out="INPUT", socket_type="NodeSocketFloat")
        bpy.ops.wm.save_as_mainfile(filepath=str(self.lib))

        bpy.ops.wm.read_factory_settings(use_empty=True)
        with bpy.data.libraries.load(
            str(self.lib), link=True, relative=True
        ) as (_, data_to):
            data_to.node_groups = ["LeafGroup"]
        linked = bpy.data.node_groups["LeafGroup"]

        mid = _group("MidGroup")
        node = mid.nodes.new("GeometryNodeGroup")
        node.node_tree = linked
        node.name = "LeafGroupNode"
        node.inputs["Amount"].default_value = 7.25
        build_fixtures._wire_group(mid, node)
        bpy.ops.wm.save_as_mainfile(filepath=str(self.source))

    def push(self, name: str) -> None:
        self.open_file(self.source)
        self.assertTrue(push_ng_to_lib(name), "the push failed")

    def open_lib(self):
        self.open_file(self.lib)

    def test_the_copy_resolves_its_child_from_the_library(self):
        """The child comes back whole: its value and the noodles on its node."""
        self.push("MidGroup")
        self.open_lib()

        mid = bpy.data.node_groups["MidGroup"]
        node = mid.nodes["LeafGroupNode"]
        self.assertEqual(node.node_tree, bpy.data.node_groups["LeafGroup"])
        self.assertIsNone(node.node_tree.library, "the child is still a link")
        self.assertAlmostEqual(
            node.inputs["Amount"].default_value,
            7.25,
            msg="the value the node held went with its sockets",
        )
        wired = {(link.from_node.name, link.to_node.name) for link in mid.links}
        self.assertEqual(
            wired,
            {("Group Input", "LeafGroupNode"), ("LeafGroupNode", "Group Output")},
            "the group node is left floating",
        )


class TestPushOperator(MynTestCase):
    """The operator is the entry point: it asks before anything is written."""

    def test_the_dialog_offers_overwrite(self):
        """The tick cannot wait for a clash: nothing would lead the user to it."""
        self.open_file(self.main)
        group = bpy.data.node_groups["LocalGroup"]
        for note in ("", "SP NodeLib.blend already stores 'LocalGroup'."):
            drawn = _Layout()
            opener = _Layout()
            opener.layout, opener.ng, opener.note = drawn, group, note
            MYN_OT_push_node_group.draw(opener, None)
            self.assertIn(
                ("prop", "overwrite"),
                drawn.calls,
                "the dialog leaves the overwrite option out",
            )


class _StandIn:
    """Stands in for the operator: invoke needs a report and the library state."""

    #: The real method, so the dialog is told what it is told in Blender.
    _library_state = MYN_OT_push_node_group._library_state

    def __init__(self):
        self.ng = None
        self.note = ""
        self.reported = []

    def report(self, level, message):
        self.reported.append((level, message))


class _WindowManager:
    """Records whether the operator asked before anything was written."""

    def __init__(self):
        self.asked = False

    def invoke_props_dialog(self, operator):
        self.asked = True
        return {"RUNNING_MODAL"}


def _context(area_type, space=None, obj=None):
    """A context shaped like the one an operator is run from, and nothing more."""
    return types.SimpleNamespace(
        area=None if area_type is None else types.SimpleNamespace(type=area_type),
        space_data=space,
        object=obj,
        window_manager=_WindowManager(),
    )


def _modifier_tab(obj=None):
    """A context shaped like the properties editor's modifier tab."""
    space = types.SimpleNamespace(context="MODIFIER", edit_tree=None)
    return _context("PROPERTIES", space=space, obj=obj)


class TestPushFromModifierTab(MynTestCase):
    """The modifier tab is the other way in: the active modifier is the target."""

    def setUp(self):
        super().setUp()
        self.open_file(self.main)
        obj = bpy.data.objects.new("Driven", bpy.data.meshes.new("DrivenMesh"))
        bpy.context.scene.collection.objects.link(obj)
        self.obj = obj

    # ── helpers ──────────────────────────────────────────────────────────

    def add(self, name, type_name, ng=None):
        modifier = self.obj.modifiers.new(name, type_name)
        if ng is not None:
            modifier.node_group = ng
        return modifier

    def skip(self, context=None):
        """Run the operator's invoke against the context, capturing its prints."""
        context = context or _modifier_tab(self.obj)
        op = _StandIn()
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            result = MYN_OT_push_node_group.invoke(op, context, None)
        return result, op, printed.getvalue(), context

    def warning(self, obj=None):
        """The skip warning modifier_group prints for the object in context."""
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            ng = modifier_group(types.SimpleNamespace(object=obj or self.obj))
        return ng, printed.getvalue()

    # ── what the tab makes the target ────────────────────────────────────

    def test_invoke_pushes_the_group_of_the_active_modifier(self):
        group = bpy.data.node_groups["LocalGroup"]
        self.add("Geometry Nodes", "NODES", group)

        result, op, _, context = self.skip()

        self.assertEqual(result, {"RUNNING_MODAL"})
        self.assertEqual(op.ng, group)
        self.assertTrue(context.window_manager.asked, "the dialog was not opened")

    def test_invoke_refuses_a_group_the_file_links(self):
        """A linked group has a home already: the push would give it a second."""
        self.add("Geometry Nodes", "NODES", bpy.data.node_groups["TopGroup"])

        result, op, _, _ = self.skip()

        self.assertEqual(result, {"CANCELLED"})
        self.assertIn("not stored in this file", op.reported[0][1])

    # ── what is skipped, and how ─────────────────────────────────────────

    def test_a_modifier_that_is_not_a_node_modifier_is_skipped(self):
        self.add("Subdivision", "SUBSURF")

        ng, printed = self.warning()

        self.assertIsNone(ng)
        self.assertIn("not a Geometry Nodes modifier", printed)

    def test_invoke_asks_nothing_when_it_skips(self):
        self.add("Subdivision", "SUBSURF")

        result, op, printed, context = self.skip()

        self.assertEqual(result, {"CANCELLED"})
        self.assertIsNone(op.ng)
        self.assertEqual(op.reported, [], "a skip is a warning, not an error")
        self.assertFalse(context.window_manager.asked, "the dialog was opened")


if __name__ == "__main__":
    unittest.main()

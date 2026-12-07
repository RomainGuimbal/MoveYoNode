"""Tests for pushing a node group this file stores into the library file.

A push runs in a background Blender process, so what was stored is read back
from the bytes on disk; the assertions that need a live tree reopen the file the
group now lives in.

Two cases carry the weight here, and both are about what a group's neighbours in
the library keep pointing at: the library storing a group the pushed group uses,
which arrives without its child, and the library already storing a group under
the pushed name, whose own users have to follow the copy.
"""

import contextlib
import io
import types
import unittest

import bpy

from move_yo_node import _script_succeeded
from move_yo_node.push import (
    PUSHED,
    MYN_OT_push_node_group,
    _push_script,
    modifier_group,
    push_ng_to_lib,
)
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

    def test_the_library_keeps_what_it_already_stored(self):
        self.assertTrue(self.push("LocalGroup"))

        groups = self.disk_groups(self.lib)
        for name in ("BaseGroup", "LeafGroup", "MidGroup", "TopGroup"):
            self.assertIn(name, groups, f"the library lost {name}")

    def test_the_source_links_the_library_and_drops_its_copy(self):
        self.assertTrue(self.push("LocalGroup"))

        self.assertIn(str(self.lib.resolve()), self.disk_libraries(self.main))
        self.assertNotIn("LocalGroup", self.disk_groups(self.main))

    def test_the_group_keeps_its_name(self):
        """A name still taken makes Blender suffix the copy pushed into the lib."""
        self.assertTrue(self.push("LocalGroup"))

        self.assertEqual(
            [n for n in self.disk_groups(self.lib) if n.startswith("LocalGroup")],
            ["LocalGroup"],
            "the library stores the group under a suffixed name",
        )

    def test_the_copy_uses_the_library_group_and_not_a_second_copy(self):
        self.assertTrue(self.push("LocalGroup"))
        self.open_lib()

        pushed = bpy.data.node_groups["LocalGroup"]
        child = pushed.nodes["TopGroupNode"].node_tree
        self.assertIsNotNone(child, "the group node lost the group it used")
        self.assertEqual(child, bpy.data.node_groups["TopGroup"])
        self.assertIsNone(child.library, "the child is still a link")

    def test_the_child_keeps_its_own_child(self):
        """The chain the child uses resolves inside the library, at any depth."""
        self.assertTrue(self.push("LocalGroup"))
        self.open_lib()

        pushed = bpy.data.node_groups["LocalGroup"]
        child = pushed.nodes["TopGroupNode"].node_tree
        grandchild = child.nodes["MidGroupNode"].node_tree
        self.assertIsNotNone(grandchild, "the chain stops one level down")
        self.assertEqual(grandchild, bpy.data.node_groups["MidGroup"])

    def test_an_unknown_group_is_refused(self):
        self.assertFalse(self.push("NoSuchGroup"))

    def test_a_group_the_file_links_is_refused(self):
        """Pushing a link would give a group that has a home a second one."""
        self.assertFalse(self.push("TopGroup"))
        self.assertNotIn(
            "TopGroup.001", self.disk_groups(self.lib), "the library was written"
        )

    def test_the_library_itself_is_refused(self):
        self.open_file(self.lib)
        self.assertFalse(push_ng_to_lib("BaseGroup"))

    def test_a_group_node_pointing_at_no_group_is_refused(self):
        self.open_file(self.main)
        parent = bpy.data.node_groups.new("DanglingParent", "GeometryNodeTree")
        parent.nodes.new("GeometryNodeGroup")
        parent.use_fake_user = True
        bpy.ops.wm.save_mainfile()

        self.assertFalse(push_ng_to_lib("DanglingParent"))
        self.assertNotIn("DanglingParent", self.disk_groups(self.lib))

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

    def test_the_script_refuses_a_local_child_too(self):
        """Run on its own: a push driven from elsewhere must refuse the same.

        The checks in Python have been passed over by calling the script
        directly, which is what a caller that does its own filtering would do.
        """
        self.open_file(self.main)
        helper = _group("Helper")
        parent = _group("LocalParent")
        parent.nodes.new("GeometryNodeGroup").node_tree = helper
        bpy.ops.wm.save_mainfile()

        script = _push_script(str(self.main), str(self.lib), "LocalParent", False)
        self.assertFalse(_script_succeeded(script, PUSHED))
        self.assertNotIn("LocalParent", self.disk_groups(self.lib))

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
    """The library already stores a group under the pushed name, and uses it.

    ``Parent`` in the library uses ``Shared``; the file being pushed stores its
    own ``Shared``. Replacing it means the library's own users have to end up on
    the copy, which is what ``overwrite`` is for.
    """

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
        # Driven, so the link the push leaves behind has a user: without one,
        # neither the group nor the library link stays in the file.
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

    def test_without_overwrite_the_library_group_stays(self):
        self.assertFalse(self.push(overwrite=False))
        self.open_lib()

        node = bpy.data.node_groups["Parent"].nodes["SharedNode"]
        self.assertEqual(_tree_nodes(node.node_tree), {"LibOnly"})

    def test_with_overwrite_the_library_group_is_replaced(self):
        self.assertTrue(self.push(overwrite=True))
        self.open_lib()

        stored = bpy.data.node_groups["Shared"]
        self.assertIsNone(stored.library)
        self.assertEqual(_tree_nodes(stored), {"PushedOnly"})

    def test_with_overwrite_the_librarys_own_users_follow_the_copy(self):
        """``Parent`` is the case: it used the group that was just replaced."""
        self.assertTrue(self.push(overwrite=True))
        self.open_lib()

        parent = bpy.data.node_groups["Parent"]
        self.assertEqual(
            parent.nodes["SharedNode"].node_tree,
            bpy.data.node_groups["Shared"],
            "the library lost the user of the group it replaced",
        )

    def test_with_overwrite_the_library_stores_one_copy(self):
        self.assertTrue(self.push(overwrite=True))

        self.assertEqual(set(self.disk_groups(self.lib)), {"Shared", "Parent"})

    def test_with_overwrite_the_source_links_the_library_group(self):
        self.assertTrue(self.push(overwrite=True))

        self.assertIn(str(self.lib.resolve()), self.disk_libraries(self.source))
        self.assertNotIn("Shared", self.disk_groups(self.source))


class TestPushKeepsWhatTheChildCarried(MynTestCase):
    """The library stores the child: its values, noodles and link order survive.

    Handing a group node its child rebuilds its sockets from the child's
    interface, which resets every input on it, and the links that touched it go
    with the sockets they were on. All of that has to come back for the pushed
    group to be the group that was pushed.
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

        # Two group nodes feeding one Join Geometry: the links into a multi-input
        # socket are lost with the sockets of the trees that were dropped, and
        # their order is an id per link, not the order they are made in.
        joined = _group("JoinedGroup")
        join = joined.nodes.new("GeometryNodeJoinGeometry")
        join.name = "Join"
        for name in ("First", "Second"):
            child = joined.nodes.new("GeometryNodeGroup")
            child.node_tree = linked
            child.name = name
            joined.links.new(child.outputs[0], join.inputs[0])
        build_fixtures._wire_group(joined, join)
        bpy.ops.wm.save_as_mainfile(filepath=str(self.source))

    def push(self, name: str) -> None:
        self.open_file(self.source)
        self.assertTrue(push_ng_to_lib(name), "the push failed")

    def open_lib(self):
        self.open_file(self.lib)

    def order(self, tree_name: str, node_name: str) -> list[str]:
        tree = bpy.data.node_groups[tree_name]
        into = tree.nodes[node_name].inputs[0]
        links = sorted(
            (link for link in tree.links if link.to_socket == into),
            key=lambda link: link.multi_input_sort_id,
        )
        return [link.from_node.name for link in links]

    def test_the_copy_resolves_its_child_from_the_library(self):
        self.push("MidGroup")
        self.open_lib()

        mid = bpy.data.node_groups["MidGroup"]
        child = mid.nodes["LeafGroupNode"].node_tree
        self.assertIsNotNone(child, "the group node lost the group it used")
        self.assertEqual(child, bpy.data.node_groups["LeafGroup"])
        self.assertIsNone(child.library, "the child is still a link")

    def test_the_value_on_the_child_comes_back(self):
        self.push("MidGroup")
        self.open_lib()

        node = bpy.data.node_groups["MidGroup"].nodes["LeafGroupNode"]
        self.assertAlmostEqual(
            node.inputs["Amount"].default_value,
            7.25,
            msg="the value the node held went with its sockets",
        )

    def test_the_noodles_on_the_child_come_back(self):
        self.push("MidGroup")
        self.open_lib()

        mid = bpy.data.node_groups["MidGroup"]
        wired = {(link.from_node.name, link.to_node.name) for link in mid.links}
        self.assertEqual(
            wired,
            {("Group Input", "LeafGroupNode"), ("LeafGroupNode", "Group Output")},
            "the group node is left floating",
        )

    def test_the_order_of_a_multi_input_socket_survives(self):
        self.open_file(self.source)
        before = self.order("JoinedGroup", "Join")
        self.assertGreater(len(before), 1, "the fixture no longer builds the case")

        self.push("JoinedGroup")
        self.open_lib()

        self.assertEqual(
            self.order("JoinedGroup", "Join"),
            before,
            "the links into the join came back in another order",
        )

    def test_the_join_keeps_one_link_per_node(self):
        self.open_file(self.source)
        before = self.order("JoinedGroup", "Join")

        self.push("JoinedGroup")
        self.open_lib()

        after = self.order("JoinedGroup", "Join")
        self.assertEqual(len(after), len(before), "a rebuilt link was made twice")
        self.assertEqual(
            sorted(after), sorted(before), "the join lost or gained a tail node"
        )
        self.assertEqual(len(set(after)), len(after), "a node feeds the join twice")

    def test_the_library_stores_each_group_once(self):
        self.push("JoinedGroup")

        self.assertEqual(
            set(self.disk_groups(self.lib)), {"LeafGroup", "JoinedGroup"}
        )


class TestPushOperator(MynTestCase):
    """The operator is the entry point: it asks before anything is written."""

    def test_it_is_registered(self):
        self.assertTrue(hasattr(bpy.types, "NODE_OT_myn_push_node_group"))

    def test_it_is_addressed_by_id(self):
        self.assertEqual(
            bpy.types.NODE_OT_myn_push_node_group.bl_idname, "node.myn_push_node_group"
        )

    def test_it_carries_the_overwrite_option(self):
        # A Python operator's own properties are RNA of the operator type, not
        # attributes of the registered class.
        props = bpy.ops.node.myn_push_node_group.get_rna_type().properties
        self.assertIn("overwrite", props)
        self.assertEqual(props["overwrite"].default, False)

    def test_it_asks_with_a_dialog(self):
        self.assertTrue(hasattr(bpy.types.NODE_OT_myn_push_node_group, "invoke"))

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

    def test_it_cannot_be_undone(self):
        """The files are rewritten by another process: there is nothing to undo."""
        self.assertEqual(
            bpy.types.NODE_OT_myn_push_node_group.bl_options, {"REGISTER"}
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
    """The modifier tab is the other way in: the active modifier is the target.

    Nothing of this add-on is drawn in that tab, so the operator is looked up
    from the search menu or a keymap while the tab is on screen. Whichever
    modifier is active there is the one it pushes, and a modifier that drives
    no geometry tree is skipped with a warning on the console — no error, and
    nothing written.
    """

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
        """Run the operator's invoke against the context, capturing its prints.

        Returns what invoke returned, the stand-in it reported to, what it
        printed, and the context — whose window manager records whether the
        dialog was asked for.
        """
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

    # ── where the operator can run ───────────────────────────────────────

    def test_poll_accepts_the_node_editor(self):
        space = types.SimpleNamespace(edit_tree=None)
        self.assertTrue(MYN_OT_push_node_group.poll(_context("NODE_EDITOR", space)))

    def test_poll_accepts_the_modifier_tab(self):
        self.assertTrue(MYN_OT_push_node_group.poll(_modifier_tab(self.obj)))

    def test_poll_refuses_the_other_properties_tabs(self):
        space = types.SimpleNamespace(context="OBJECT")
        self.assertFalse(
            MYN_OT_push_node_group.poll(_context("PROPERTIES", space, self.obj))
        )

    def test_poll_refuses_an_area_with_no_modifier_to_read(self):
        self.assertFalse(MYN_OT_push_node_group.poll(_context("CONSOLE")))
        self.assertFalse(MYN_OT_push_node_group.poll(_context(None)))

    # ── what the tab makes the target ────────────────────────────────────

    def test_the_active_modifier_is_the_target(self):
        group = bpy.data.node_groups["LocalGroup"]
        self.add("Geometry Nodes", "NODES", group)

        self.assertEqual(modifier_group(types.SimpleNamespace(object=self.obj)), group)

    def test_only_the_active_modifier_is_the_target(self):
        first = bpy.data.node_groups["LocalGroup"]
        second = bpy.data.node_groups.new("OtherGroup", "GeometryNodeTree")
        self.add("First", "NODES", first)
        self.add("Second", "NODES", second)
        self.obj.modifiers.active = self.obj.modifiers["Second"]

        pushed, _ = self.warning()

        self.assertEqual(pushed, second)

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
        self.assertIn("skipped", printed)
        self.assertIn("not a Geometry Nodes modifier", printed)

    def test_a_node_modifier_with_no_group_is_skipped(self):
        self.add("Geometry Nodes", "NODES")

        ng, printed = self.warning()

        self.assertIsNone(ng)
        self.assertIn("drives no node group", printed)

    def test_a_node_modifier_holding_a_shader_tree_is_skipped(self):
        """A NODES modifier takes any tree; only a geometry one is pushed."""
        shader = bpy.data.node_groups.new("ShaderTree", "ShaderNodeTree")
        self.add("Geometry Nodes", "NODES", shader)

        ng, printed = self.warning()

        self.assertIsNone(ng)
        self.assertIn("a shader tree", printed)

    def test_an_object_with_no_modifier_is_skipped(self):
        ng, printed = self.warning()

        self.assertIsNone(ng)
        self.assertIn("has no active modifier", printed)

    def test_no_active_object_is_skipped(self):
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            ng = modifier_group(types.SimpleNamespace(object=None))

        self.assertIsNone(ng)
        self.assertIn("no active object", printed.getvalue())

    def test_invoke_asks_nothing_when_it_skips(self):
        self.add("Subdivision", "SUBSURF")

        result, op, printed, context = self.skip()

        self.assertEqual(result, {"CANCELLED"})
        self.assertIsNone(op.ng)
        self.assertEqual(op.reported, [], "a skip is a warning, not an error")
        self.assertFalse(context.window_manager.asked, "the dialog was opened")
        self.assertIn("skipped", printed)

    def test_invoke_still_asks_for_a_group_node_in_the_node_editor(self):
        """The node editor keeps its own answer: nothing selected, nothing done."""
        space = types.SimpleNamespace(edit_tree=bpy.data.node_groups["LocalGroup"])

        result, op, _, _ = self.skip(_context("NODE_EDITOR", space))

        self.assertEqual(result, {"CANCELLED"})
        self.assertIn("Select a group node first", op.reported[0][1])


if __name__ == "__main__":
    unittest.main()

"""Sidebar panel in the node editor gathering every operator of the add-on.

One place to run them from: the panel lists what section 3 of the spec calls
user-facing, with each operator's own label, so the search menu and the sidebar
read the same. Nothing here decides what an operation does — the panel only
draws buttons, and every operator keeps its own ``poll`` and ``invoke``, so a
keymap entry or the search menu behaves exactly as before.

The operators that read the group node selected in the editor are greyed out
until there is one, which replaces the error they would otherwise report after
the click. Their section's ``enabled`` flag is the only state this module owns.
"""

import bpy

# Sidebar tab the panel lives under in the node editor.
PANEL_CATEGORY = "MYN"

# Operators acting on the group node selected in the node editor. Their invoke
# reports "Select a group node first" when there is none; the panel greys them
# out instead, before the user has to find that out by clicking.
GROUP_OPERATORS = (
    "node.myn_move_node_group",
    "node.myn_rename_node_group",
    "node.myn_push_node_group",
    "nodes.myn_find_nodegroup_socket_users",
    "node.myn_node_group_report",
)

# Operators acting on the open file or on every object rather than on a
# selection. Their own poll says when they can run, so they are always drawn
# enabled.
ALWAYS_OPERATORS = (
    "node.myn_migrate_file_to_lib",
    "node.add_local_geometry_node_groups",
    "object.myn_rename_gn_modifiers_to_group_name",
)


class MYN_PT_operators(bpy.types.Panel):
    """Every operator of the add-on, in the node editor's N panel."""

    bl_label = "Move yo' Node"
    bl_idname = "MYN_PT_operators"
    bl_space_type = "NODE_EDITOR"
    bl_region_type = "UI"
    bl_category = PANEL_CATEGORY

    def draw(self, context):
        # Imported here: __init__ builds this module before its own helpers
        # exist, so the reuse of its group-node lookup has to wait for the call.
        from . import _active_group_node

        layout = self.layout

        selection = layout.column()
        selection.enabled = _active_group_node(context) is not None
        for idname in GROUP_OPERATORS:
            selection.operator(idname)

        layout.separator()
        always = layout.column()
        for idname in ALWAYS_OPERATORS:
            always.operator(idname)


classes = [MYN_PT_operators]


def register():
    for c in classes:
        bpy.utils.register_class(c)


def unregister():
    for c in classes[::-1]:
        bpy.utils.unregister_class(c)

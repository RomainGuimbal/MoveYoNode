"""Sidebar panel in the node editor gathering every operator of the add-on.

One place to run them from: the panel lists what section 3 of the spec calls
user-facing, as buttons short enough for the sidebar's column. Nothing here
decides what an operation does — the panel only draws buttons, and every
operator keeps its own ``poll`` and ``invoke``, so a keymap entry or the search
menu (which keeps the long labels) behaves exactly as before.

The operators that read the group node selected in the editor are greyed out
until there is one, which replaces the error they would otherwise report after
the click. Their section's ``enabled`` flag is the only state this module owns.
"""

import bpy

# Sidebar tab the panel lives under in the node editor.
PANEL_CATEGORY = "MYN"

# The operator's own label is written for the search menu, where it has a line
# of its own ("MYN - Find Node Group Socket Users"); the sidebar has a narrow
# column, so each button gets a short label here. Blender's convention: an
# ellipsis when the operator opens a dialog, none when it acts at once.
#
# Operators acting on the group node selected in the node editor. Their invoke
# reports "Select a group node first" when there is none; the panel greys them
# out instead, before the user has to find that out by clicking.
GROUP_OPERATORS = (
    ("node.myn_move_node_group", "Move to Lib"),
    ("node.myn_rename_node_group", "Rename"),
    ("node.myn_push_node_group", "Push to Lib"),
    ("nodes.myn_find_nodegroup_socket_users", "Socket Users"),
    ("node.myn_node_group_report", "Report"),
)

# Operators acting on the open file or on every object rather than on a
# selection. Their own poll says when they can run, so they are always drawn
# enabled.
ALWAYS_OPERATORS = (
    ("node.myn_migrate_file_to_lib", "Migrate File…"),
    ("node.add_local_geometry_node_groups", "Add Local Groups"),
    ("node.myn_sync_local_geometry_node_groups", "Sync Local Groups"),
    ("object.myn_rename_gn_modifiers_to_group_name", "Rename Modifiers"),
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
        for idname, label in GROUP_OPERATORS:
            selection.operator(idname, text=label)

        layout.separator()
        always = layout.column()
        for idname, label in ALWAYS_OPERATORS:
            always.operator(idname, text=label)


classes = [MYN_PT_operators]


def register():
    for c in classes:
        bpy.utils.register_class(c)


def unregister():
    for c in classes[::-1]:
        bpy.utils.unregister_class(c)

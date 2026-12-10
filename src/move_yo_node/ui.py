"""Sidebar panel in the node editor gathering every operator of the add-on.

Nothing here decides what an operation does: the panel only draws buttons, and
each operator keeps its own ``poll`` and ``invoke``, so the keymap and the
search menu behave as before. Operators that read the selected group node are
greyed out until there is one, so the click cannot report an error.
"""

import bpy

# Sidebar tab the panel lives under in the node editor.
PANEL_CATEGORY = "MYN"

# Short labels, because the operator's own label is written for the search menu
# and has a line to itself; an ellipsis marks one that opens a dialog.
GROUP_OPERATORS = (
    ("node.myn_move_node_group", "Move to Lib"),
    ("node.myn_rename_node_group", "Rename"),
    ("node.myn_push_node_group", "Push to Lib"),
    ("nodes.myn_find_nodegroup_socket_users", "Socket Users"),
    ("node.myn_node_group_report", "Report"),
)

# File-wide operators: their own poll says when they can run, so drawn enabled.
ALWAYS_OPERATORS = (
    ("node.myn_link_lib_node_groups", "Import Lib"),
    ("node.myn_migrate_file_to_lib", "Migrate File…"),
    ("node.add_local_geometry_node_groups", "Add Local Groups"),
    ("node.myn_sync_local_geometry_node_groups", "Sync Local Groups"),
    ("node.myn_fit_local_group_node_widths", "Fit Group Widths"),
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
        # Imported here: __init__ builds this module before its helpers exist.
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

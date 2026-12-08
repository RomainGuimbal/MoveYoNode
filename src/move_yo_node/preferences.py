"""Addon preferences for move_yo_node: every path it touches is a preference,
never a module global. ``Settings`` mirrors the registered preferences, since
RNA structs cannot be instantiated outside the registry, and that is what keeps
the path helpers testable.
"""

from dataclasses import dataclass
from pathlib import Path

import bpy

ADDON_ID = __package__ or "move_yo_node"

# The node library the whole project links its groups from.
LIB_FILE_WORD = "NodeLib"


@dataclass
class Settings:
    """Plain, instantiable mirror of the addon preferences."""

    project_directory: str = ""
    lib_file: str = ""


_settings = Settings()


def settings() -> Settings:
    """Current settings, synced from the registered preferences when available."""
    prefs = registered_preferences()
    if prefs is not None:
        _settings.project_directory = prefs.project_directory
        _settings.lib_file = prefs.lib_file
    return _settings


def registered_preferences(context=None):
    """The live AddonPreferences, or None when the addon is not installed."""
    context = context or bpy.context
    addon = context.preferences.addons.get(ADDON_ID)
    return addon.preferences if addon is not None else None


class MYN_AddonPreferences(bpy.types.AddonPreferences):
    bl_idname = ADDON_ID

    project_directory: bpy.props.StringProperty(
        name="Project Directory",
        description=(
            "Folder containing the .blend files of the project. "
            "Leave empty to use the folder of the current .blend file"
        ),
        default="",
        subtype="DIR_PATH",
    )

    lib_file: bpy.props.StringProperty(
        name="Node Library",
        description=(
            "The .blend file storing the project's node groups. Leave empty to "
            f"use '{LIB_FILE_WORD}.blend' beside the project files"
        ),
        default="",
        subtype="FILE_PATH",
    )

    def draw(self, context):
        layout = self.layout
        col = layout.column()
        col.prop(self, "project_directory")
        col.prop(self, "lib_file")
        if not self.lib_file.strip():
            col.label(text=f"Library: {lib_file_path(context)}", icon="INFO")


def project_directory(context=None):
    """Resolve the folder holding the project files; empty means the folder of
    the current .blend file.
    """
    cfg = settings()
    if cfg.project_directory.strip():
        return Path(bpy.path.abspath(cfg.project_directory)).resolve()

    if bpy.data.filepath:
        return Path(bpy.data.filepath).resolve().parent

    return Path.cwd()


def blender_binary() -> str:
    """Blender used for background work: the one this session already runs on,
    since another build would write files this session cannot read back.
    """
    return bpy.app.binary_path


def lib_file_path(context=None) -> Path:
    """Path of the single node library file: the preference names it directly
    instead of a folder and a naming rule, so it may sit outside the project
    directory. Empty means the default beside the project files, so a project
    that was never configured still has a library to create.
    """
    cfg = settings()
    if cfg.lib_file.strip():
        return Path(bpy.path.abspath(cfg.lib_file)).resolve()
    return project_directory(context) / f"{LIB_FILE_WORD}.blend"


classes = [MYN_AddonPreferences]


def register():
    for c in classes:
        bpy.utils.register_class(c)


def unregister():
    for c in classes[::-1]:
        bpy.utils.unregister_class(c)

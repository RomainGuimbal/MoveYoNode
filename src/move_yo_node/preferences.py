"""Addon preferences for move_yo_node: every path it touches is a preference,
never a module global. ``Settings`` mirrors the registered preferences, since
RNA structs cannot be instantiated outside the registry, and that is what keeps
the path helpers testable.
"""

from dataclasses import dataclass
from pathlib import Path

import bpy

ADDON_ID = __package__ or "move_yo_node"


@dataclass
class Settings:
    """Plain, instantiable mirror of the addon preferences."""

    project_directory: str = ""
    lib_file: str = "NodeLib.blend"


_settings = Settings()


def settings() -> Settings:
    """Current settings, synced from the registered preferences when available."""
    addon = bpy.context.preferences.addons.get(ADDON_ID)
    prefs = addon.preferences if addon is not None else None
    if prefs is not None:
        _settings.project_directory = prefs.project_directory
        _settings.lib_file = prefs.lib_file
    return _settings


class MYN_AddonPreferences(bpy.types.AddonPreferences):
    bl_idname = ADDON_ID

    project_directory: bpy.props.StringProperty(
        name="Working Directory",
        description=(
            "Folder containing the .blend files where your nodes are created and tested"
        ),
        default="",
        subtype="DIR_PATH",
    )

    lib_file: bpy.props.StringProperty(
        name="Node Library",
        description=("The .blend file storing the project's node groups"),
        default=Settings.lib_file,
        subtype="FILE_PATH",
    )

    def draw(self, context):
        layout = self.layout
        col = layout.column()
        col.prop(self, "project_directory")
        col.prop(self, "lib_file")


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


def lib_file_path(context=None) -> Path:
    """Path of the single node library file: the preference names it directly
    instead of a folder and a naming rule, so it may sit outside the project
    directory. A bare name resolves beside the project files, which is where a
    project that never picked one still has a library to create.
    """
    chosen = Path(settings().lib_file)
    if chosen.is_absolute():
        return chosen.resolve()
    return project_directory(context) / chosen


classes = [MYN_AddonPreferences]


def register():
    for c in classes:
        bpy.utils.register_class(c)


def unregister():
    for c in classes[::-1]:
        bpy.utils.unregister_class(c)

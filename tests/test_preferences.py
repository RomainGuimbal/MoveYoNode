"""Tests for the preferences-backed path helpers."""

import bpy

from move_yo_node import preferences
from tests import MynTestCase


class TestPreferencesPaths(MynTestCase):
    def test_project_directory_from_preference(self):
        self.assertEqual(preferences.project_directory(), self.tmpdir)

    def test_lib_file_path_is_the_selected_file(self):
        """The preference names the library itself, not a folder and a name."""
        self.assertEqual(preferences.lib_file_path(), self.lib.resolve())
        self.assertTrue(preferences.lib_file_path().is_file())

    def test_background_work_uses_the_running_binary(self):
        """The running Blender, or `blender` on PATH when bpy is only a module."""
        from move_yo_node import _blender_command

        command = _blender_command("--python", "script.py")
        self.assertEqual(command[0], bpy.app.binary_path or "blender")
        self.assertIn("--factory-startup", command)

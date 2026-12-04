"""Tests for the preferences-backed path helpers."""

import bpy

from move_yo_node import preferences
from tests import MynTestCase


class TestPreferencesPaths(MynTestCase):
    def test_project_directory_from_preference(self):
        self.assertEqual(preferences.project_directory(), self.tmpdir)

    def test_project_directory_falls_back_to_the_open_file(self):
        cfg = preferences.settings()
        cfg.project_directory = ""
        self.assertEqual(preferences.project_directory(), self.main.parent)

    def test_lib_file_path(self):
        path = preferences.lib_file_path()
        self.assertEqual(path, self.tmpdir / "SP NodeLib.blend")
        self.assertTrue(path.is_file())

    def test_lib_file_path_follows_the_prefix(self):
        cfg = preferences.settings()
        cfg.file_prefix = "ASSET"
        self.assertEqual(preferences.lib_file_path(), self.tmpdir / "ASSET NodeLib.blend")

    def test_background_work_uses_the_running_binary(self):
        from move_yo_node import _blender_command

        command = _blender_command("--python", "script.py")
        self.assertEqual(command[0], bpy.app.binary_path)
        self.assertIn("--factory-startup", command)

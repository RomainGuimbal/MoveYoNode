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

    def test_lib_file_path_is_the_selected_file(self):
        """The preference names the library itself, not a folder and a name."""
        self.assertEqual(preferences.lib_file_path(), self.lib.resolve())
        self.assertTrue(preferences.lib_file_path().is_file())

    def test_lib_file_path_can_be_outside_the_project(self):
        """Where the library sits is its own business; the scanned folder stays."""
        cfg = preferences.settings()
        chosen = self.tmpdir / "Library" / "Shared NodeLib.blend"
        cfg.lib_file = str(chosen)

        self.assertEqual(preferences.lib_file_path(), chosen)
        self.assertEqual(
            preferences.project_directory(),
            self.tmpdir,
            "moving the library must not move the folder that is scanned",
        )

    def test_lib_file_path_defaults_beside_the_project_files(self):
        """A project that never picked a library still has one to create."""
        cfg = preferences.settings()
        cfg.lib_file = ""

        self.assertEqual(
            preferences.lib_file_path(),
            self.tmpdir / f"{preferences.LIB_FILE_WORD}.blend",
        )

    def test_background_work_uses_the_running_binary(self):
        from move_yo_node import _blender_command

        command = _blender_command("--python", "script.py")
        self.assertEqual(command[0], bpy.app.binary_path)
        self.assertIn("--factory-startup", command)

"""Test harness for move_yo_node, whose tests need bpy and so run in Blender.
Every process here uses ``--factory-startup``: preferences are never written.
"""

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

import bpy

# Both paths below are derived from __file__, so no absolute path is written.
TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parent
SRC_DIR = REPO_ROOT / "src"
for entry in (REPO_ROOT, SRC_DIR):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

# Make the bundled BAT wheel importable, mirroring what the addon manifest does.
WHEELS = sorted((SRC_DIR / "move_yo_node" / "wheels").glob("*.whl"))
for wheel in WHEELS:
    if str(wheel) not in sys.path:
        sys.path.insert(0, str(wheel))

import move_yo_node  # noqa: E402
from move_yo_node import bat_utils, preferences  # noqa: E402
from . import build_fixtures  # noqa: E402


_registered = False


def ensure_registered():
    """Register the addon once per Blender process."""
    global _registered
    if _registered:
        return
    move_yo_node.register()
    _registered = True


class MynTestCase(unittest.TestCase):
    """Base class giving each test an isolated project directory."""

    prefix = "SP"

    #: Whether ``setUp`` builds the library project; the transition tests don't.
    build_project = True

    def setUp(self):
        ensure_registered()
        self.tmpdir = Path(tempfile.mkdtemp(prefix="myn_test_"))
        self.addCleanup(shutil.rmtree, self.tmpdir, True)

        if self.build_project:
            self.fixtures = build_fixtures.build(self.tmpdir, self.prefix)
            self.lib = self.fixtures["lib"]
            self.main = self.fixtures["main"]
        else:
            self.fixtures = None

        cfg = preferences.settings()
        self._saved = {
            "project_directory": cfg.project_directory,
            "lib_file": cfg.lib_file,
        }
        cfg.project_directory = str(self.tmpdir)
        # The preference names that file; no other setting depends on the name.
        cfg.lib_file = str(self.tmpdir / f"{self.prefix} {preferences.LIB_FILE_WORD}.blend")
        self.addCleanup(self._restore_prefs)

    def _restore_prefs(self):
        cfg = preferences.settings()
        for key, value in self._saved.items():
            setattr(cfg, key, value)

    # ── helpers ──────────────────────────────────────────────────────────

    def open_file(self, path):
        bpy.ops.wm.open_mainfile(filepath=str(path))

    def local_groups(self) -> set[str]:
        """Names of node groups stored locally in the open file."""
        return {ng.name for ng in bpy.data.node_groups if not ng.library}

    def linked_groups(self) -> dict[str, str]:
        """Map of linked group name -> absolute library path in the open file."""
        return {
            ng.name: bpy.path.abspath(ng.library.filepath)
            for ng in bpy.data.node_groups
            if ng.library
        }

    def group_node(self, tree_name: str, node_name: str):
        tree = bpy.data.node_groups[tree_name]
        return tree.nodes[node_name]

    def disk_groups(self, path) -> dict[str, str | None]:
        """Node groups a .blend on disk really stores, read with BAT, not the
        session: name -> library path, None when the group is local to the file.
        """
        from blender_asset_tracer.blendfile import open_cached

        with open_cached(Path(path)) as bfile:
            return {g["name"]: g["library"] for g in bat_utils.node_groups_in_blend(bfile)}

    def disk_libraries(self, path) -> set[str]:
        """Library paths a .blend on disk links from."""
        from blender_asset_tracer.blendfile import open_cached

        with open_cached(Path(path)) as bfile:
            return set(bat_utils.libraries_in_blend(bfile))

    def store_library_outside(self, folder) -> Path:
        """Store the library in `folder`, away from the files that link it.
        Moved while the main file is open, so the session repoints its library
        path before the save; the preference then names it where it now is.
        """
        self.open_file(self.main)
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        moved = Path(shutil.move(str(self.lib), str(folder / self.lib.name)))
        bpy.data.libraries[0].filepath = bpy.path.relpath(str(moved))
        bpy.ops.wm.save_mainfile()
        preferences.settings().lib_file = str(moved)
        self.lib = moved
        return moved


def load_tests(loader, standard_tests, pattern):
    """Discover every test_*.py in this package."""
    suite = unittest.TestSuite()
    for test_file in sorted(TESTS_DIR.glob("test_*.py")):
        module_name = f"tests.{test_file.stem}"
        suite.addTests(loader.loadTestsFromName(module_name))
    return suite

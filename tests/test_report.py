"""Tests for the BAT-backed file inspection helpers and the node group report."""

from pathlib import Path

from blender_asset_tracer.blendfile import open_cached

from move_yo_node import bat_utils, node_report
from tests import MynTestCase


class TestBatUtils(MynTestCase):
    def test_local_node_group_name_strips_nt_prefix(self):
        with open_cached(self.lib) as bfile:
            names = {bat_utils.local_node_group_name(b) for b in bfile.find_blocks_from_code(b"NT")}
        self.assertIn("BaseGroup", names)
        self.assertIn("LeafGroup", names)

    def test_local_groups_are_not_linked(self):
        with open_cached(self.lib) as bfile:
            infos = bat_utils.node_groups_in_blend(bfile)
        by_name = {i["name"]: i for i in infos}
        self.assertFalse(by_name["BaseGroup"]["linked"])
        self.assertIsNone(by_name["BaseGroup"]["library"])

    def test_the_library_links_nothing(self):
        with open_cached(self.lib) as bfile:
            self.assertEqual(bat_utils.libraries_in_blend(bfile), [])

    def test_the_main_file_links_the_library(self):
        with open_cached(self.main) as bfile:
            libs = bat_utils.libraries_in_blend(bfile)
        self.assertEqual(len(libs), 1)
        self.assertEqual(Path(libs[0]).name, "SP NodeLib.blend")

    def test_the_main_file_stores_only_its_own_group(self):
        """Linked groups are not NT blocks, so only LocalGroup is listed."""
        with open_cached(self.main) as bfile:
            names = {i["name"] for i in bat_utils.node_groups_in_blend(bfile)}
        self.assertIn("LocalGroup", names)
        self.assertNotIn("TopGroup", names)

    def test_safe_get_returns_default_on_missing_field(self):
        with open_cached(self.lib) as bfile:
            block = next(iter(bfile.find_blocks_from_code(b"NT")))
            self.assertIsNone(bat_utils.safe_get(block, b"no_such_field"))
            self.assertEqual(bat_utils.safe_get(block, b"no_such_field", 7), 7)

    def test_decode_handles_bytes_and_none(self):
        self.assertEqual(bat_utils.decode(b"abc"), "abc")
        self.assertIsNone(bat_utils.decode(None))
        self.assertEqual(bat_utils.decode(5), "5")


class TestNodeReportAnalysis(MynTestCase):
    def test_finds_local_target(self):
        result = node_report._analyze_blend_file(self.lib, "BaseGroup")
        self.assertIsNone(result["error"])
        self.assertTrue(result["local_target"])
        self.assertFalse(result["linked_target"])

    def test_missing_target_reports_nothing(self):
        result = node_report._analyze_blend_file(self.lib, "NoSuchGroup")
        self.assertFalse(result["local_target"])
        self.assertFalse(result["linked_target"])

    def test_variant_names_are_detected(self):
        result = node_report._analyze_blend_file(self.lib, "Base")
        self.assertIn("BaseGroup", result["variants"])

    def test_local_target_produces_warning(self):
        result = node_report._analyze_blend_file(self.lib, "BaseGroup")
        self.assertTrue(any("local node group" in w for w in result["warnings"]))

    def test_unreadable_file_reports_error(self):
        bogus = self.tmpdir / "SP Broken.blend"
        bogus.write_bytes(b"not a blend file")
        result = node_report._analyze_blend_file(bogus, "BaseGroup")
        self.assertIsNotNone(result["error"])

    def test_report_operator_is_registered(self):
        import bpy

        self.assertTrue(hasattr(bpy.types, "NODE_OT_myn_node_group_report"))

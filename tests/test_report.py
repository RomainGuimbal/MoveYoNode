"""Tests for the BAT-backed file inspection helpers and the node group report."""

from pathlib import Path

import bpy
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
        self.assertTrue(hasattr(bpy.types, "NODE_OT_myn_node_group_report"))


class TestBuildReport(MynTestCase):
    """The report is Markdown, the form a comment node renders."""

    def _report(self, target_name, current_path):
        results = [
            node_report._analyze_blend_file(path, target_name)
            for path in sorted(self.tmpdir.glob("*.blend"))
        ]
        return node_report.build_report(
            target_name,
            self.tmpdir,
            results,
            ["Linked from `SP NodeLib.blend`"],
            current_path,
        )

    def test_title_and_target_head_the_report(self):
        text = self._report("TopGroup", self.main.resolve())
        self.assertEqual(text.splitlines()[0], "# MYN Node Group Report")
        self.assertIn("**TopGroup** - 2 .blend file(s) scanned", text)

    def test_every_scanned_file_gets_a_heading(self):
        text = self._report("TopGroup", self.main.resolve())
        self.assertIn("### `SP NodeLib.blend`", text)
        self.assertIn("### `SP Main.blend`", text)

    def test_linked_copies_name_their_library(self):
        results = [
            {
                "path": self.main.resolve(),
                "filename": "SP Main.blend",
                "error": None,
                "linked_target": True,
                "local_target": False,
                "sources": ["SP NodeLib.blend"],
                "variant_descriptions": [],
                "warnings": [],
            }
        ]
        text = node_report.build_report(
            "TopGroup", self.tmpdir, results, ["Linked from `SP NodeLib.blend`"], self.lib
        )
        self.assertIn("Links it -> `SP NodeLib.blend`", text)

    def test_summary_counts_the_scan(self):
        text = self._report("BaseGroup", self.main.resolve())
        self.assertIn("## Summary", text)
        self.assertIn("Files with a local target copy: **1**", text)
        self.assertIn("Files with warnings: **1**", text)
        self.assertIn("Current file links target: **no**", text)

    def test_no_console_layout_left(self):
        text = self._report("TopGroup", self.main.resolve())
        self.assertNotIn("=" * 72, text)

    def test_errors_and_other_linked_copies_are_reported(self):
        results = [
            {
                "path": self.tmpdir / "SP Main.blend",
                "filename": "SP Main.blend",
                "error": None,
                "linked_target": True,
                "local_target": False,
                "sources": ["SP NodeLib.blend"],
                "variant_descriptions": [],
                "warnings": [],
            },
            {
                "path": self.tmpdir / "SP Broken.blend",
                "filename": "SP Broken.blend",
                "error": "ValueError: not a blend file",
                "linked_target": False,
                "local_target": False,
                "sources": [],
                "variant_descriptions": [],
                "warnings": [],
            },
        ]
        text = node_report.build_report(
            "TopGroup", self.tmpdir, results, ["Node group not found"], self.lib.resolve()
        )
        self.assertIn("**ERROR** ValueError: not a blend file", text)
        self.assertIn("Current file links target: **no**", text)
        self.assertIn("## Where the linked copies come from", text)
        self.assertIn("`SP Main.blend` -> `SP NodeLib.blend`", text)


class TestReportComment(MynTestCase):
    """The report lands in a comment node beside the active group node."""

    def setUp(self):
        super().setUp()
        self.tree = bpy.data.node_groups["LocalGroup"]
        self.anchor = self.tree.nodes["TopGroupNode"]

    def comment_nodes(self):
        return [n for n in self.tree.nodes if n.bl_idname == "NodeComment"]

    def test_creates_a_comment_beside_the_anchor(self):
        comment = node_report.report_comment(self.tree, "# Report", self.anchor)
        self.assertEqual(comment.bl_idname, "NodeComment")
        self.assertEqual(comment.text, "# Report")
        self.assertEqual(comment.label, node_report.REPORT_LABEL)
        self.assertEqual(comment.location.y, self.anchor.location.y)
        self.assertGreater(
            comment.location.x, self.anchor.location.x + self.anchor.width
        )

    def test_the_comment_keeps_the_default_background(self):
        comment = node_report.report_comment(self.tree, "# Report", self.anchor)
        self.assertFalse(comment.use_custom_color)

    def test_the_comment_height_is_left_to_blender(self):
        long_text = "\n".join(f"- line {i}" for i in range(120))
        comment = node_report.report_comment(self.tree, long_text, self.anchor)
        self.assertEqual(comment.height, self.tree.nodes.new("NodeComment").height)

    def test_a_second_run_rewrites_the_same_comment(self):
        first = node_report.report_comment(self.tree, "# First", self.anchor)
        second = node_report.report_comment(self.tree, "# Second", self.anchor)
        self.assertEqual(first.name, second.name)
        self.assertEqual(second.text, "# Second")
        self.assertEqual(len(self.comment_nodes()), 1)

    def test_the_anchor_stays_the_active_node(self):
        self.tree.nodes.active = self.anchor
        node_report.report_comment(self.tree, "# Report", self.anchor)
        self.assertEqual(self.tree.nodes.active.name, self.anchor.name)

    def test_width_stays_within_bounds(self):
        self.assertEqual(
            node_report._comment_width("x"), node_report.COMMENT_WIDTH_MIN
        )
        self.assertEqual(
            node_report._comment_width("y" * 5000), node_report.COMMENT_WIDTH_MAX
        )

    def test_width_follows_the_longest_line(self):
        narrow = node_report._comment_width("short")
        wide = node_report._comment_width("w" * 80)
        self.assertGreater(wide, narrow)

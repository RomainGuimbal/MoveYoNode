"""Tests for the BAT-backed file inspection helpers and the node group report."""

from pathlib import Path

import bpy
from blender_asset_tracer.blendfile import open_cached

from move_yo_node import bat_utils, node_report
from tests import MynTestCase, build_fixtures

# What the report knows about the open session when the group is not loaded.
NO_SESSION = {"found": False, "library": None, "name": ""}


def _match(kind, storage, name="Target"):
    """One group found in a file, as _analyze_blend_file records it."""
    return {"kind": kind, "storage": storage, "name": name}


def _file_result(path, filename, matches=(), error=None, library_only=False):
    """One entry of a scan, as _analyze_blend_file returns it."""
    return {
        "path": path,
        "filename": filename,
        "error": error,
        "library_only": library_only,
        "matches": list(matches),
    }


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

    def test_local_target_is_an_exact_local_match(self):
        result = node_report._analyze_blend_file(self.lib, "BaseGroup")
        self.assertEqual(result["matches"], [_match("exact", "local", "BaseGroup")])

    def test_a_linked_target_is_an_exact_linked_match(self):
        """The file that links the group stores no block of its own for it."""
        result = node_report._analyze_blend_file(self.main, "TopGroup")
        self.assertIsNone(result["error"])
        self.assertTrue(result["linked_target"])
        self.assertFalse(result["local_target"])
        self.assertEqual(result["matches"], [_match("exact", "linked", "TopGroup")])

    def test_a_group_reached_through_another_file_is_not_a_match(self):
        """Direct links only: the user links LocalGroup, never TopGroup."""
        user = build_fixtures.build_user(self.main, ["LocalGroup"])
        result = node_report._analyze_blend_file(user, "TopGroup")
        self.assertIsNone(result["error"])
        self.assertEqual(result["matches"], [])

    def test_a_variant_is_a_similar_match(self):
        result = node_report._analyze_blend_file(self.lib, "Base")
        self.assertEqual(result["matches"], [_match("similar", "local", "BaseGroup")])

    def test_a_file_linking_the_library_is_library_only(self):
        """Main.blend links the library, so it can reach BaseGroup without it."""
        result = node_report._analyze_blend_file(self.main, "BaseGroup")
        self.assertEqual(result["matches"], [])
        self.assertTrue(result["library_only"])

    def test_unreadable_file_reports_error(self):
        bogus = self.tmpdir / "SP Broken.blend"
        bogus.write_bytes(b"not a blend file")
        result = node_report._analyze_blend_file(bogus, "BaseGroup")
        self.assertIsNotNone(result["error"])

    def test_report_operator_is_registered(self):
        self.assertTrue(hasattr(bpy.types, "NODE_OT_myn_node_group_report"))


class TestBuildReport(MynTestCase):
    """The report is Markdown, the form a comment node renders."""

    def _report(self, target_name, current_path, session=NO_SESSION):
        results = [
            node_report._analyze_blend_file(path, target_name)
            for path in sorted(self.tmpdir.glob("*.blend"))
        ]
        return node_report.build_report(target_name, results, current_path, session)

    def test_title_names_the_target(self):
        text = self._report("TopGroup", self.main.resolve())
        self.assertEqual(text.splitlines()[0], '# "TopGroup"')

    def test_the_scanned_count_is_in_the_summary(self):
        text = self._report("TopGroup", self.main.resolve())
        self.assertTrue(text.rstrip().endswith("2 files scanned"))

    def test_a_file_is_a_plain_heading(self):
        text = self._report("BaseGroup", self.main.resolve())
        self.assertIn("## SP NodeLib.blend", text)
        self.assertNotIn("### ", text)

    def test_a_file_that_links_the_group_is_reported(self):
        """The miss this scan had: only the file storing the group showed up."""
        text = self._report("TopGroup", self.main.resolve())
        self.assertIn("## SP NodeLib.blend", text)
        self.assertIn("## SP Main.blend", text)
        self.assertIn('- `exact` `linked` `current session`', text)
        self.assertIn("Linked : **1**", text)

    def test_a_link_reached_through_another_file_is_left_out(self):
        build_fixtures.build_user(self.main, ["LocalGroup"])
        text = self._report("TopGroup", self.main.resolve())
        self.assertNotIn("SP User.blend", text)

    def test_a_file_that_only_links_the_library_is_counted_not_listed(self):
        """Linking the library reaches BaseGroup, but Main points at TopGroup."""
        text = self._report("BaseGroup", self.main.resolve())
        self.assertNotIn("## SP Main.blend", text)
        self.assertIn("Unused library links : **1**", text)

    def test_a_scan_that_finds_nothing_lists_no_file(self):
        text = self._report("NoSuchGroup", self.main.resolve())
        self.assertNotIn("## SP NodeLib.blend", text)
        self.assertNotIn("## Files", text)
        self.assertIn("## Summary", text)

    def test_an_exact_local_match_is_a_tag_bullet(self):
        text = self._report("BaseGroup", self.main.resolve())
        self.assertIn("\n- `exact` `local`\n", text)

    def test_a_similar_match_quotes_the_group_name(self):
        text = self._report("Base", self.main.resolve())
        self.assertIn('- `similar` `local` "BaseGroup"', text)

    def test_the_summary_counts_both_kinds(self):
        results = [
            _file_result(
                self.tmpdir / "SP Main.blend",
                "SP Main.blend",
                [_match("exact", "linked"), _match("similar", "local", "TopGroupOld")],
            )
        ]
        text = node_report.build_report(
            "TopGroup", results, self.lib.resolve(), NO_SESSION
        )
        self.assertIn("Linked : **1**", text)
        self.assertIn("Similar : **1**", text)

    def test_the_current_file_takes_the_session_storage(self):
        results = [_file_result(self.main.resolve(), "SP Main.blend")]
        text = node_report.build_report(
            "TopGroup",
            results,
            self.main.resolve(),
            {"found": True, "library": "//SP NodeLib.blend", "name": "TopGroup"},
        )
        self.assertIn("## SP Main.blend", text)
        self.assertIn("- `exact` `linked` `current session`", text)

    def test_the_session_is_not_used_for_other_files(self):
        results = [_file_result(self.lib.resolve(), "SP NodeLib.blend")]
        text = node_report.build_report(
            "TopGroup",
            results,
            self.main.resolve(),
            {"found": True, "library": None, "name": "TopGroup"},
        )
        self.assertNotIn("SP NodeLib.blend", text)

    def test_the_session_fills_a_file_the_scan_cannot_see(self):
        """A linked group is not stored in the file that links it."""
        results = [_file_result(self.main.resolve(), "SP Main.blend")]
        text = node_report.build_report(
            "TopGroup",
            results,
            self.main.resolve(),
            {"found": True, "library": None, "name": "TopGroup"},
        )
        self.assertIn("- `exact` `local` `current session`", text)

    def test_a_missing_session_copy_adds_nothing(self):
        results = [_file_result(self.main.resolve(), "SP Main.blend")]
        text = node_report.build_report(
            "TopGroup", results, self.main.resolve(), NO_SESSION
        )
        self.assertNotIn("SP Main.blend", text)
        self.assertIn("Linked : **0**", text)

    def test_an_unreadable_file_is_an_error_bullet(self):
        results = [
            _file_result(
                self.tmpdir / "SP Broken.blend",
                "SP Broken.blend",
                error="ValueError: not a blend file",
            )
        ]
        text = node_report.build_report(
            "TopGroup", results, self.lib.resolve(), NO_SESSION
        )
        self.assertIn("## SP Broken.blend", text)
        self.assertIn('- `error` "ValueError: not a blend file"', text)

    def test_no_console_layout_left(self):
        text = self._report("TopGroup", self.main.resolve())
        self.assertNotIn("=" * 72, text)

    def test_nothing_else_is_reported(self):
        text = self._report("Base", self.main.resolve())
        self.assertNotIn("Folder:", text)
        self.assertNotIn("WARNING", text)
        self.assertNotIn("Current session", text)
        self.assertNotIn("Where the linked copies come from", text)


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

    def test_a_framed_anchor_takes_the_comment_into_its_frame(self):
        frame = self.tree.nodes.new("NodeFrame")
        frame.location = (1000.0, 500.0)
        self.anchor.parent = frame
        self.anchor.location = (0.0, 0.0)

        comment = node_report.report_comment(self.tree, "# Report", self.anchor)

        self.assertEqual(comment.parent.name, frame.name)
        self.assertEqual(comment.location.x, self.anchor.width + node_report.COMMENT_GAP)
        self.assertEqual(
            comment.location_absolute.x,
            frame.location.x + comment.location.x,
        )

    def test_a_second_run_moves_the_comment_beside_the_anchor(self):
        node_report.report_comment(self.tree, "# First", self.anchor)
        self.anchor.location = (
            self.anchor.location.x + 400,
            self.anchor.location.y - 200,
        )
        comment = node_report.report_comment(self.tree, "# Second", self.anchor)
        self.assertEqual(comment.location.y, self.anchor.location.y)
        self.assertEqual(
            comment.location.x,
            self.anchor.location.x + self.anchor.width + node_report.COMMENT_GAP,
        )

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

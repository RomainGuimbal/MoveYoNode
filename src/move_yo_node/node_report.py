import bpy
from pathlib import Path
from . import preferences
from .bat_utils import node_groups_in_blend

REPORT_LABEL = "MYN Report"

# Gap between the scanned group node and its report, in node-editor units.
COMMENT_GAP = 60.0

# Width guess for a comment holding report lines, kept within readable bounds.
# The node wraps long lines and its height follows the text, so only the width
# is set.
COMMENT_PX_PER_CHAR = 7.4
COMMENT_WIDTH_MIN = 320.0
COMMENT_WIDTH_MAX = 900.0


# ---------------------------------------------------------------------------
# Report analysis
# ---------------------------------------------------------------------------


def _analyze_blend_file(path, target_name):
    from blender_asset_tracer import blendfile

    path = path.resolve()

    try:
        with blendfile.BlendFile(path) as bfile:
            infos = node_groups_in_blend(bfile)
    except Exception as exc:
        return {
            "path": path,
            "filename": path.name,
            "error": f"{type(exc).__name__}: {exc}",
            "infos": [],
            "linked_target": False,
            "local_target": False,
            "sources": [],
            "variants": [],
            "warnings": [],
        }

    target_lower = target_name.lower()

    target_entries = [i for i in infos if i["name"] == target_name]
    linked_targets = [i for i in target_entries if i["linked"]]
    local_targets = [i for i in target_entries if not i["linked"]]

    # Any other group whose name contains the target name.
    variant_entries = [
        i
        for i in infos
        if i["name"] != target_name and target_lower in i["name"].lower()
    ]

    variant_names = sorted({i["name"] for i in variant_entries})

    # Build human-readable variant descriptions.
    variant_descriptions = []
    for variant_name in variant_names:
        entries = [i for i in variant_entries if i["name"] == variant_name]
        flags = []

        if any(not i["linked"] for i in entries):
            flags.append("local")

        linked_libs = sorted(
            {i["library"] for i in entries if i["linked"] and i["library"]}
        )
        if linked_libs:
            flags.append("linked: " + ", ".join(linked_libs))

        variant_descriptions.append(
            f"{variant_name} ({'; '.join(flags) if flags else 'unknown'})"
        )

    warnings = []

    if len(target_entries) > 1:
        warnings.append(
            f"target name appears {len(target_entries)} times "
            f"(possible duplicate node groups)"
        )

    if local_targets and linked_targets:
        warnings.append("both a local and a linked node group use the target name")
    elif local_targets:
        warnings.append(
            "contains a local node group with the target name " "(not a linked copy)"
        )

    if len(linked_targets) > 1:
        warnings.append(
            f"target is linked {len(linked_targets)} times "
            f"(possible duplicate links)"
        )

    if linked_targets and any(not i["library"] for i in linked_targets):
        warnings.append(
            "linked target found but its source library could not be resolved"
        )

    if variant_descriptions:
        warnings.append(
            "similar node group name(s): " + "; ".join(variant_descriptions)
        )

    sources = sorted({i["library"] or "<unresolved>" for i in linked_targets})

    return {
        "path": path,
        "filename": path.name,
        "error": None,
        "infos": infos,
        "linked_target": bool(linked_targets),
        "local_target": bool(local_targets),
        "sources": sources,
        "variants": variant_names,
        "variant_descriptions": variant_descriptions,
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# Report text
# ---------------------------------------------------------------------------


def build_report(target_name, folder, results, session_lines, current_path):
    """Render a scan as Markdown, the form a comment node shows.

    Rules and aligned columns are gone: the comment node renders Markdown in a
    proportional font and wraps its own text, so headings, bold and backticks
    carry the structure that padding used to.
    """
    linked_files = [r for r in results if r.get("linked_target")]
    local_files = [r for r in results if r.get("local_target")]
    warning_files = [r for r in results if r.get("warnings")]
    error_files = [r for r in results if r.get("error")]

    current_result = next(
        (r for r in results if r["path"] == current_path),
        None,
    )
    current_links_target = bool(
        current_result and current_result.get("linked_target")
    )

    lines = [
        "# MYN Node Group Report",
        f"**{target_name}** - {len(results)} .blend file(s) scanned",
        "",
        f"Folder: `{folder}`",
        "",
        "## Current session",
        *session_lines,
    ]

    # Files that say nothing about the target are left out: a list where most
    # headings carry no finding buries the ones that do. Their count is still in
    # the header above.
    files = []
    for result in results:
        findings = []

        if result["error"]:
            findings.append(f"**ERROR** {result['error']}")
        else:
            if result["linked_target"]:
                if result["sources"]:
                    for source in result["sources"]:
                        findings.append(f"Links it -> `{source}`")
                else:
                    findings.append(
                        "Links it, from a library that cannot be resolved"
                    )

            if result["local_target"]:
                findings.append("Local copy of the target")

            for description in result["variant_descriptions"]:
                findings.append(f"Similar group: `{description}`")

            for warning in result["warnings"]:
                findings.append(f"**WARNING** {warning}")

        if findings:
            files.extend(["", f"### {result['filename']}", *findings])

    if files:
        lines.extend(["", "## Files", *files])

    lines.extend(
        [
            "",
            "## Summary",
            f"Files linking target: **{len(linked_files)}**",
            f"Files with a local target copy: **{len(local_files)}**",
            f"Files with warnings: **{len(warning_files)}**",
            f"Files with errors: **{len(error_files)}**",
            f"Current file links target: **{'yes' if current_links_target else 'no'}**",
        ]
    )

    # Explicitly answer: if another file links it but current does not,
    # where does that linked copy come from?
    other_linked = [r for r in linked_files if r["path"] != current_path]

    if other_linked and not current_links_target:
        lines.extend(["", "## Where the linked copies come from"])
        for result in other_linked:
            if result["sources"]:
                for source in result["sources"]:
                    lines.append(f"`{result['filename']}` -> `{source}`")
            else:
                lines.append(f"`{result['filename']}` -> unresolved library")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Comment node holding the report
# ---------------------------------------------------------------------------


def _comment_width(text):
    """Width that fits the longest line, within readable bounds."""
    longest = max((len(line) for line in text.splitlines()), default=0)
    return min(
        max(longest * COMMENT_PX_PER_CHAR + 24, COMMENT_WIDTH_MIN),
        COMMENT_WIDTH_MAX,
    )


def report_comment(tree, text, anchor):
    """The report comment of ``tree``, rewritten when one already exists.

    Created to the right of ``anchor`` and top-aligned with it, so it sits
    beside the node it describes. Only text, width and location are set: the
    background stays Blender's default one and the height follows the text on
    its own.
    """
    for node in tree.nodes:
        if node.bl_idname == "NodeComment" and node.label == REPORT_LABEL:
            node.text = text
            node.width = _comment_width(text)
            return node

    comment = tree.nodes.new("NodeComment")
    comment.label = REPORT_LABEL
    comment.location = (
        anchor.location.x + anchor.width + COMMENT_GAP,
        anchor.location.y,
    )
    comment.width = _comment_width(text)
    comment.text = text
    return comment


# ---------------------------------------------------------------------------
# Operator
# ---------------------------------------------------------------------------


class MYN_OT_node_group_report(bpy.types.Operator):
    """Scan every .blend file in the current folder for a node group"""

    bl_idname = "node.myn_node_group_report"
    bl_label = "MYN - Node Group Report"
    bl_options = {"REGISTER"}

    @classmethod
    def poll(cls, context):
        return bool(bpy.data.filepath) and context.area is not None and context.area.type == "NODE_EDITOR"

    def execute(self, context):
        node = context.space_data.edit_tree.nodes.active
        if node is None or node.type != "GROUP" or node.node_tree is None:
            self.report({"ERROR"}, "Select a group node first")
            return {"CANCELLED"}
        node_group_name = node.node_tree.name

        try:
            from blender_asset_tracer import blendfile  # noqa: F401
        except ImportError:
            self.report(
                {"ERROR"},
                "Blender Asset Tracer is not installed. Install it in Blender's "
                "Python with: pip install blender-asset-tracer",
            )
            return {"CANCELLED"}

        target_name = node_group_name.strip()
        if not target_name:
            return {"CANCELLED"}

        current_path = Path(bpy.data.filepath).resolve()
        folder = preferences.project_directory(context)

        blend_files = sorted(folder.glob("*.blend"))
        results = [_analyze_blend_file(path, target_name) for path in blend_files]

        # Current Blender session info
        current_ng = bpy.data.node_groups.get(target_name)
        session_lines = []
        if current_ng is None:
            session_lines.append("Node group not found in the current session")
        else:
            if current_ng.library:
                session_lines.append(f"Linked from `{current_ng.library.filepath}`")
            else:
                session_lines.append("Local node group (not linked)")

        report = build_report(
            target_name, folder, results, session_lines, current_path
        )
        comment = report_comment(node.id_data, report, node)

        self.report(
            {"INFO"},
            f"Scanned {len(results)} file(s). "
            f"Report written to comment '{comment.name}'.",
        )
        return {"FINISHED"}


classes = [MYN_OT_node_group_report]


def register():
    for c in classes:
        bpy.utils.register_class(c)


def unregister():
    for c in classes[::-1]:
        bpy.utils.unregister_class(c)

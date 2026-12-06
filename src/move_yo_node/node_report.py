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
            "variants": [],
            "matches": [],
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

    # One entry per group found, so a file holding two copies of the name reads
    # as two lines instead of a sentence about duplicates.
    matches = [
        {
            "kind": "exact",
            "storage": "linked" if info["linked"] else "local",
            "name": target_name,
        }
        for info in target_entries
    ]

    for variant_name in variant_names:
        entries = [i for i in variant_entries if i["name"] == variant_name]
        storages = []
        if any(not i["linked"] for i in entries):
            storages.append("local")
        if any(i["linked"] for i in entries):
            storages.append("linked")
        for storage in storages:
            matches.append(
                {"kind": "similar", "storage": storage, "name": variant_name}
            )

    matches.sort(
        key=lambda match: (
            match["kind"] != "exact",
            match["name"],
            match["storage"] != "local",
        )
    )

    return {
        "path": path,
        "filename": path.name,
        "error": None,
        "infos": infos,
        "linked_target": bool(linked_targets),
        "local_target": bool(local_targets),
        "variants": variant_names,
        "matches": matches,
    }


# ---------------------------------------------------------------------------
# Report text
# ---------------------------------------------------------------------------


def _entry_line(match, is_current):
    """One matched group: ``- `exact` `local` `current session```."""
    parts = [f"`{match['kind']}`", f"`{match['storage']}`"]
    if match["kind"] == "similar":
        name = match["name"]
        parts.append(f'"{name}"')
    if is_current:
        parts.append("`current session`")
    return "- " + " ".join(parts)


def _with_session(entries, session):
    """Add the open file's own entry, which the scan cannot always see.

    A linked group is not stored in the file that links it, so reading that
    file's blocks finds nothing. The session knows the group is there and
    whether it comes from a library, so its answer is used for the open file.
    """
    if not session["found"]:
        return entries

    storage = "linked" if session["library"] else "local"
    if any(m["kind"] == "exact" and m["storage"] == storage for m in entries):
        return entries

    return [
        {"kind": "exact", "storage": storage, "name": session["name"]},
        *entries,
    ]


def build_report(target_name, results, current_path, session):
    """Render a scan as Markdown, the form a comment node shows.

    A heading per file, a bullet per group found in it, and a two-line summary.
    Files that say nothing about the target are left out: a list where most
    headings carry nothing buries the ones that do, and their count is still on
    the second line.
    """
    lines = [
        f'# "{target_name}"',
        f"{len(results)} .blend file(s) scanned",
    ]

    linked_count = 0
    similar_count = 0

    for result in results:
        is_current = result["path"] == current_path

        if result["error"]:
            message = result["error"]
            lines.extend(["", f"## {result['filename']}", f'- `error` "{message}"'])
            continue

        entries = result["matches"]
        if is_current:
            entries = _with_session(entries, session)

        if not entries:
            continue

        lines.extend(["", f"## {result['filename']}"])
        for match in entries:
            lines.append(_entry_line(match, is_current))

            if match["kind"] == "similar":
                similar_count += 1
            elif match["storage"] == "linked":
                linked_count += 1

    lines.extend(
        [
            "",
            "## Summary",
            f"Linked : **{linked_count}**",
            f"Similar : **{similar_count}**",
        ]
    )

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

        # The session's own copy, which the scan of the open file cannot always
        # see: a linked group is not stored in the file that links it.
        current_ng = bpy.data.node_groups.get(target_name)
        session = {
            "found": current_ng is not None,
            "library": (
                current_ng.library.filepath
                if current_ng is not None and current_ng.library
                else None
            ),
            "name": target_name,
        }

        report = build_report(target_name, results, current_path, session)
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

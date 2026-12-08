import bpy
from pathlib import Path

REPORT_LABEL = "MYN Report"

# Gap between the scanned group node and its report, in node-editor units.
COMMENT_GAP = 60.0

# Width guess per character: only the width is set, as height follows the text.
COMMENT_PX_PER_CHAR = 7.4
COMMENT_WIDTH_MIN = 320.0
COMMENT_WIDTH_MAX = 900.0


# Report analysis


def _index(path):
    """What one .blend stores and which libraries it links, as the addon reads it.

    Imported here: ``__init__`` defines ``_file_index`` after this module.
    """
    from . import _file_index

    return _file_index(path)


def _stored_names(path, stored_by_file):
    """Names one file stores, remembered for the rest of the scan.

    An unreadable library stores nothing; one outside the folder is read here.
    """
    if path not in stored_by_file:
        try:
            stored_by_file[path] = _index(path)[0]
        except Exception:
            stored_by_file[path] = set()
    return stored_by_file[path]


def _references(path, stored_by_file):
    """Every group name one file references, and how it gets it: ``local`` when
    the file stores it, ``linked`` when a library it links does, one hop only
    so indirect links stay out of the report.
    """
    stored, linked = _index(path)
    stored_by_file[path] = stored

    storages = {}
    for name in stored:
        storages.setdefault(name, set()).add("local")
    for library in linked:
        for name in _stored_names(library, stored_by_file):
            storages.setdefault(name, set()).add("linked")
    return storages


def _analyze_blend_file(path, target_name, stored_by_file=None):
    """What one file says about `target_name`; `stored_by_file` carries the
    names already read, so a library is read once however many files link it.
    """
    path = path.resolve()
    if stored_by_file is None:
        stored_by_file = {}

    try:
        storages = _references(path, stored_by_file)
    except Exception as exc:
        return {
            "path": path,
            "filename": path.name,
            "error": f"{type(exc).__name__}: {exc}",
            "linked_target": False,
            "local_target": False,
            "variants": [],
            "matches": [],
        }

    target_lower = target_name.lower()

    # Any other group whose name contains the target name.
    variant_names = sorted(
        name
        for name in storages
        if name != target_name and target_lower in name.lower()
    )

    # One entry per group found, so duplicates read as two lines.
    matches = [
        {"kind": "exact", "storage": storage, "name": target_name}
        for storage in ("local", "linked")
        if storage in storages.get(target_name, ())
    ]

    for variant_name in variant_names:
        for storage in ("local", "linked"):
            if storage in storages[variant_name]:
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
        "linked_target": "linked" in storages.get(target_name, ()),
        "local_target": "local" in storages.get(target_name, ()),
        "variants": variant_names,
        "matches": matches,
    }


# Report text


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
    """Add the open file's own entry when the scan does not have it yet.

    The scan reads disk, so an unsaved group of this session is missing.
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
    """Render a scan as Markdown, the form a comment node shows; silent files
    are left out so they cannot bury the ones that say something about it.
    """
    lines = [
        f'# "{target_name}"'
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
            f"{len(results)} files scanned",
        ]
    )

    return "\n".join(lines)


# Comment node holding the report


def _comment_width(text):
    """Width that fits the longest line, within readable bounds."""
    longest = max((len(line) for line in text.splitlines()), default=0)
    return min(
        max(longest * COMMENT_PX_PER_CHAR + 24, COMMENT_WIDTH_MIN),
        COMMENT_WIDTH_MAX,
    )


def report_comment(tree, text, anchor):
    """The report comment of ``tree``, rewritten when one already exists.

    A tree holds one report, so an existing one is moved beside ``anchor`` too.
    Only text, width and location are set, never the background or height. The
    parent is set before the location, which a parent set later rewrites.
    """
    location = (
        anchor.location.x + anchor.width + COMMENT_GAP,
        anchor.location.y,
    )

    for node in tree.nodes:
        if node.bl_idname == "NodeComment" and node.label == REPORT_LABEL:
            node.parent = anchor.parent
            node.text = text
            node.width = _comment_width(text)
            node.location = location
            return node

    comment = tree.nodes.new("NodeComment")
    comment.label = REPORT_LABEL
    comment.parent = anchor.parent
    comment.location = location
    comment.width = _comment_width(text)
    comment.text = text
    return comment


# Operator


class MYN_OT_node_group_report(bpy.types.Operator):
    """Scan every .blend file of the project for a node group"""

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

        # Imported here: __init__ defines the file list after importing us.
        from . import _scanned_files

        blend_files = _scanned_files(context)
        # One index for the whole folder, so a shared library is read once.
        stored_by_file = {}
        results = [
            _analyze_blend_file(path, target_name, stored_by_file)
            for path in blend_files
        ]

        # The session's own copy, for a group it holds and has not saved yet.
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

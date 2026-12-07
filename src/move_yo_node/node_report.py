import bpy
from pathlib import Path
from . import preferences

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


def _index(path):
    """What one .blend stores and which libraries it links, as the addon reads it.

    Imported here because ``__init__`` imports this module before it defines
    ``_file_index``.
    """
    from . import _file_index

    return _file_index(path)


def _stored_names(path, stored_by_file):
    """Names one file stores, remembered for the rest of the scan.

    A library outside the project folder is read here, on the one occasion a
    file links it, and a library that cannot be read stores nothing as far as
    this scan is concerned.
    """
    if path not in stored_by_file:
        try:
            stored_by_file[path] = _index(path)[0]
        except Exception:
            stored_by_file[path] = set()
    return stored_by_file[path]


def _references(path, stored_by_file):
    """Every group name one file references, and how it gets it.

    A linked group leaves no block of its own in the file that links it: the
    file only records the library it links from. So a name is ``local`` when
    the file stores it, and ``linked`` when a library this file links itself
    stores it — one hop, never two. A group a linked library reaches through a
    third file is a reference from that library, not from this one, which is
    what keeps indirect links out of the report.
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
    """What one file says about `target_name`.

    `stored_by_file` carries the names the rest of the scan has already read,
    so a library is read once however many files link it. Left out, this file
    and the libraries it links are read on the spot.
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

    # One entry per group found, so a file holding two copies of the name reads
    # as two lines instead of a sentence about duplicates.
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
    """Add the open file's own entry when the scan does not have it yet.

    The scan reads what is on disk, so a group this session holds and has not
    saved is missing from it. The session knows the group is there and whether
    it comes from a library, so its answer is used for the open file.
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
    beside the node it describes. A tree holds one report, so an existing
    comment is moved beside ``anchor`` as well: otherwise it would stay beside
    whichever node was reported first. Only text, width and location are set:
    the background stays Blender's default one and the height follows the text
    on its own.

    The comment joins whatever frame holds ``anchor``: a location is read in the
    parent's space, so a node in a frame reports its offset inside that frame,
    and a comment left loose in the tree would be placed by that offset as if it
    were absolute. Set before ``location``: assigning a parent afterwards keeps
    the node's absolute position and rewrites its location to match.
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
        # One index for the whole folder: a library linked by several files is
        # read once, and a file the scan has already read costs nothing here.
        stored_by_file = {}
        results = [
            _analyze_blend_file(path, target_name, stored_by_file)
            for path in blend_files
        ]

        # The session's own copy, for a group this session holds and has not
        # saved: the scan reads the files on disk, where that group is not yet.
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

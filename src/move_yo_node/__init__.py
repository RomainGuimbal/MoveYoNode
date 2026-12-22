"""move_yo_node — manage the node groups of a project of .blend files.

One file, the node library, stores the project's groups; every other .blend
links them. The library is a preference: it need not sit beside those files.
"""

import hashlib
import json
import math
import os
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import bpy

from . import bat_utils, fast_scan, migration, node_report, preferences, push, ui

# ─────────────────────────── ANSI COLORS ─────────────────────────────────── #
RED = "\033[91m"
BLUE = "\033[94m"
RESET = "\033[0m"
# ──────────────────────────────────────────────────────────────────────────── #


def blue(text: str) -> str:
    return f"{BLUE}{text}{RESET}"


# ─────────────────────────── FILE HELPERS ────────────────────────────────── #


def resolve_library_path(ng: bpy.types.NodeTree) -> str | None:
    """Absolute path of the library a node group is linked from, or None."""
    if not ng.library:
        return None
    return bpy.path.abspath(ng.library.filepath)


def file_contains_node_group(filepath, ng_name: str) -> bool:
    """True if the file stores the group or links a library that stores it.

    An unparsed file answers True: skipping it would leave a stale link.
    """
    return Path(filepath) in referencing_files(ng_name)


# ─────────────────────────── BLENDER SUBPROCESS ──────────────────────────── #


def _blender_executable() -> str:
    """The Blender a background script runs in: the running one, else `PATH`'s.

    ``bpy.app.binary_path`` is empty when ``bpy`` was imported as a module
    instead of run as Blender, so the bare name keeps the spawn working there.
    """
    return bpy.app.binary_path or "blender"


def _blender_command(*args) -> list[str]:
    """Build a Blender command line that never touches the user's preferences."""
    return [
        _blender_executable(),
        "--background",
        "--factory-startup",
        # A script that does not compile must fail loudly: it exits 0 otherwise.
        "--python-exit-code",
        "1",
        *args,
    ]


def _run_blender_script(script: str, echo_prefix: str = "[") -> subprocess.CompletedProcess:
    """Run a Python script in a throwaway Blender process."""
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as tmp:
        tmp.write(script)
        script_path = tmp.name
    try:
        result = subprocess.run(
            _blender_command("--python", script_path),
            capture_output=True,
            text=True,
        )
        for line in result.stdout.splitlines():
            if line.startswith(echo_prefix):
                print(line)
        if result.returncode != 0:
            print(f"{RED}[BLENDER ERROR]{RESET} {result.stderr.strip()}")
        return result
    finally:
        os.remove(script_path)


def _move_group_script(source_path, target_filepath, ng_name):
    """Script that takes the group out of `source_path`, which ends up linking it.

    The target *appends*, keeping the moved group's own group nodes linked;
    forcing the chain local leaves them pointing at nothing. The old home then
    links, ``user_remap``s, then drops its copy: removing first frees the
    datablock under the nodes pointing at it. Each stage saves at its end.
    """
    return (
        "import bpy, os, traceback\n"
        f"source = {str(source_path)!r}\n"
        f"target = {str(target_filepath)!r}\n"
        f"name = {ng_name!r}\n"
        "def store():\n"
        "    if os.path.isfile(target):\n"
        "        bpy.ops.wm.open_mainfile(filepath=target)\n"
        "    else:\n"
        "        bpy.ops.wm.read_factory_settings(use_empty=True)\n"
        "    existing = bpy.data.node_groups.get(name)\n"
        "    if existing is not None and existing.library is None:\n"
        "        print('[ERROR]', target, 'already stores', name)\n"
        "        return False\n"
        "    local_before = {ng.name for ng in bpy.data.node_groups if ng.library is None}\n"
        "    with bpy.data.libraries.load(source, link=False, relative=True) as (_, data_to):\n"
        "        data_to.node_groups = [name]\n"
        "    appended = data_to.node_groups[0]\n"
        "    if appended is None:\n"
        "        print('[ERROR]', name, 'is not stored in', source)\n"
        "        return False\n"
        # An append drags still-local dependencies in: refuse before the save.
        "    pointer = appended.as_pointer()\n"
        "    dragged = [ng.name for ng in bpy.data.node_groups if ng.library is None"
        " and ng.as_pointer() != pointer and ng.name not in local_before]\n"
        "    if dragged:\n"
        "        print('[ERROR] appending', name, 'made', dragged, 'local in', target)\n"
        "        return False\n"
        "    if existing is not None:\n"
        "        existing.user_remap(appended)\n"
        "        bpy.data.node_groups.remove(existing)\n"
        "        appended.name = name\n"
        "    appended.use_fake_user = True\n"
        "    bpy.data.orphans_purge(do_recursive=True)\n"
        "    bpy.ops.wm.save_as_mainfile(filepath=target, check_existing=False)\n"
        "    print('[Stored]', name, '->', target)\n"
        "    return True\n"
        "def handover():\n"
        "    bpy.ops.wm.open_mainfile(filepath=source)\n"
        "    local = bpy.data.node_groups.get(name)\n"
        "    if local is None or local.library is not None:\n"
        "        print('[ERROR]', name, 'is not stored in', source)\n"
        "        return False\n"
        "    with bpy.data.libraries.load(target, link=True, relative=True) as (_, data_to):\n"
        "        data_to.node_groups = [name]\n"
        "    linked = data_to.node_groups[0]\n"
        "    if linked is None:\n"
        "        print('[ERROR]', name, 'is not stored in', target)\n"
        "        return False\n"
        "    local.user_remap(linked)\n"
        "    local.use_fake_user = False\n"
        "    bpy.data.node_groups.remove(local)\n"
        "    bpy.ops.wm.save_mainfile(filepath=source)\n"
        "    print('[Moved]', name, '->', target)\n"
        "    return True\n"
        "try:\n"
        "    print('[moved]', bool(store() and handover()))\n"
        "except Exception as e:\n"
        "    print('[ERROR] move failed: %s' % e)\n"
        "    traceback.print_exc()\n"
        "    print('[moved] False')\n"
    )


def _script_succeeded(script: str, marker: str) -> bool:
    """Run a script in background Blender and check for its success marker."""
    return marker in _run_blender_script(script).stdout


def link_node_group(target_filepath, ng_name: str):
    """Link a node group from a file into the current session."""
    with bpy.data.libraries.load(str(target_filepath), link=True, relative=True) as (
        _,
        data_to,
    ):
        data_to.node_groups = [ng_name]
    return data_to.node_groups[0]


def link_lib_groups() -> list[str]:
    """Link every group the library stores, skipping the ones already here.

    A name the session already holds is left alone: linking it again would land
    a second copy as ``name.001`` instead of the group the nodes point at.
    """
    library = str(preferences.lib_file_path())
    with bpy.data.libraries.load(library, link=True, relative=True) as (
        data_from,
        data_to,
    ):
        data_to.node_groups = [
            name for name in data_from.node_groups if name not in bpy.data.node_groups
        ]
    return [ng.name for ng in data_to.node_groups if ng is not None]


# ─────────────────────────── REMAPPING ───────────────────────────────────── #


def _remap_script(files, ng_name, parent_file, new_name=None):
    """Script that relinks (and optionally renames) a group in several files.

    The replacement is loaded *before* the stale datablock is touched, or the
    nodes lose their tree and ``StructRNA ... has been removed`` follows. A
    file already resolving the group from `parent_file` is skipped.
    """
    return (
        "import bpy, os, traceback\n"
        f"files = {[str(f) for f in files]!r}\n"
        f"ng_name = {ng_name!r}\n"
        f"new_name = {new_name!r}\n"
        f"parent_file = {parent_file!r}\n"
        "want = os.path.normcase(bpy.path.abspath(parent_file))\n"
        "for f in files:\n"
        "    try:\n"
        "        bpy.ops.wm.open_mainfile(filepath=f)\n"
        "        target_name = new_name or ng_name\n"
        "        existing = bpy.data.node_groups.get(ng_name)\n"
        "        if existing is None:\n"
        "            print('[Skip]', f, ': no node group named', ng_name)\n"
        "            continue\n"
        "        here = existing.library\n"
        "        if new_name is None and here is not None:\n"
        "            if os.path.normcase(bpy.path.abspath(here.filepath)) == want:\n"
        "                print('[Skip]', f, ': already links from the right place')\n"
        "                continue\n"
        "        with bpy.data.libraries.load(parent_file, link=True, relative=True) as (_, data_to):\n"
        "            data_to.node_groups = [target_name]\n"
        "        linked = data_to.node_groups[0]\n"
        "        if linked is None:\n"
        "            print('[ERROR]', f, ': could not link', target_name)\n"
        "            continue\n"
        "        # Redirect the users while the old datablock is still alive.\n"
        "        if existing is not linked:\n"
        "            existing.user_remap(linked)\n"
        "        bpy.data.orphans_purge(do_recursive=True)\n"
        "        bpy.ops.wm.save_mainfile(filepath=f)\n"
        "        print('[Relinked]', f)\n"
        "    except Exception as e:\n"
        "        print('[ERROR]', f, ':', e)\n"
        "        traceback.print_exc()\n"
    )


# More concurrent Blender processes than this only compete for the same disk.
MAX_WORKERS = 8


def _size(path) -> int:
    """Size in bytes, or 0 for a file that has just disappeared."""
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _run_in_parallel(files, script_factory, max_workers=None):
    """Split files across a few Blender processes and run them concurrently.

    Startup costs half a second each, so the batch spreads over the cores.
    """
    if not files:
        return
    sizes = {f: _size(f) for f in files}
    workers = max_workers or min(MAX_WORKERS, os.cpu_count() or 2, len(files))

    chunks: list[list[Path]] = [[] for _ in range(workers)]
    for path in sorted(files, key=lambda p: sizes[p], reverse=True):
        min(chunks, key=lambda c: sum(sizes[p] for p in c)).append(path)
    chunks = [c for c in chunks if c]

    with ThreadPoolExecutor(max_workers=len(chunks)) as ex:
        list(ex.map(lambda c: _run_blender_script(script_factory(c)), chunks))


def all_blend_files(context=None) -> list[Path]:
    """Every .blend file in the project directory, sorted by name."""
    directory = preferences.project_directory(context)
    return sorted(directory.glob("*.blend"), key=lambda p: p.name)


def _scanned_files(context=None) -> list[Path]:
    """Every .blend the reference index reads.

    The library is added when it lives outside the project directory: it stores
    the groups the project files link, so leaving it out reports no user.
    """
    files = [path.resolve() for path in all_blend_files(context)]
    library = preferences.lib_file_path(context).resolve()
    if library.is_file() and library not in files:
        files.append(library)
    return files


# Key under which group_references() reports files it could not parse.
UNREADABLE = "\0unreadable"

# What one file contributes to the index, kept between calls: reading is slow.
_index_cache: dict[Path, tuple[tuple[int, int], set[str], set[Path], set[str]]] = {}

# The same index in the temp folder, so a new session does not scan again.
_INDEX_VERSION = 3
_index_folder: Path | None = None
_index_dirty = False


def _bat_open_cached():
    """BAT's shared blend-file opener, or None when BAT cannot be imported."""
    try:
        from blender_asset_tracer.blendfile import open_cached
    except ImportError:
        return None
    return open_cached


def _index_path(directory: Path) -> Path:
    """File holding one project's index between sessions.

    Named after a hash of the folder: two projects never share an index.
    """
    digest = hashlib.sha256(str(directory).casefold().encode("utf-8")).hexdigest()
    return Path(tempfile.gettempdir()) / "move_yo_node" / f"index-{digest[:16]}.json"


def _load_index(directory: Path) -> None:
    """Seed the cache from the index a previous session left behind.

    An entry is taken over when its ``(mtime, size)`` still match; anything
    else (another version, a truncated write, a moved project) is dropped.
    """
    try:
        saved = json.loads(_index_path(directory).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if not isinstance(saved, dict) or saved.get("version") != _INDEX_VERSION:
        return
    if saved.get("folder") != str(directory):
        return
    files = saved.get("files")
    if not isinstance(files, dict):
        return

    for name, entry in files.items():
        try:
            mtime, size, stored, linked, used = entry
            path = Path(name)
            stat = path.stat()
        except (OSError, TypeError, ValueError):
            continue
        if (stat.st_mtime_ns, stat.st_size) != (mtime, size):
            continue
        _index_cache[path] = (
            (mtime, size),
            set(stored),
            {Path(path) for path in linked},
            set(used),
        )


def _save_index(directory: Path) -> None:
    """Write the cache back, dropping every entry that no longer describes disk.

    Not part of any result: a lost index only costs the next session a rescan.
    """
    files = {}
    for path in list(_index_cache):
        try:
            stat = path.stat()
        except OSError:
            del _index_cache[path]
            continue
        key, stored, linked, used = _index_cache[path]
        if (stat.st_mtime_ns, stat.st_size) != key:
            del _index_cache[path]
            continue
        files[str(path)] = [
            key[0],
            key[1],
            sorted(stored),
            sorted(str(path) for path in linked),
            sorted(used),
        ]

    payload = json.dumps(
        {"version": _INDEX_VERSION, "folder": str(directory), "files": files}
    )
    target = _index_path(directory)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        # Written beside the target and moved in: no one reads half an index.
        handover = target.with_suffix(f".{os.getpid()}.tmp")
        handover.write_text(payload, encoding="utf-8")
        handover.replace(target)
    except OSError as exc:
        print(f"[index] could not be saved: {exc}")


def _file_record(path):
    """Everything the index keeps of one .blend: the groups it stores, the
    libraries it links, and the datablocks of those libraries it uses.

    A linked datablock lives in its library, so a file holds no block for it:
    what it holds is one ID block naming each one it points at, which is the
    only place a file says which groups of a library it actually uses.
    """
    global _index_dirty

    stat = path.stat()
    key = (stat.st_mtime_ns, stat.st_size)
    cached = _index_cache.get(path)
    if cached is not None and cached[0] == key:
        return cached[1:]

    summary = fast_scan.read_summary(path)
    if summary is None:
        open_cached = _bat_open_cached()
        if open_cached is None:
            raise RuntimeError("neither fast_scan nor BAT could read it")
        with open_cached(path) as bfile:
            groups = bat_utils.node_groups_in_blend(bfile)
            summary = (
                {g["name"] for g in groups if not g["linked"]},
                {Path(lib) for lib in bat_utils.libraries_in_blend(bfile)},
                bat_utils.used_datablocks_in_blend(bfile),
            )

    stored, linked, used = summary
    _index_cache[path] = (key, stored, linked, used)
    _index_dirty = True
    return stored, linked, used


def _file_index(path):
    """The groups a .blend stores and the libraries it links.

    Every library a file links counts, whether the file uses that group or not:
    a move relinks a candidate it need not have touched rather than trust a
    reference it could not see.
    """
    stored, linked, _ = _file_record(path)
    return stored, linked


def group_references(context=None) -> dict[str, set[Path]]:
    """Map every node group name to the files that reference it.

    A file linking a library that stores the group counts as a reference, so a
    linked group appears on disk. Unreadable files land under ``UNREADABLE``.
    """
    global _index_dirty, _index_folder

    directory = preferences.project_directory(context)
    if _index_folder != directory:
        # Another project: what is cached describes files that are not these.
        _index_cache.clear()
        _load_index(directory)
        _index_folder = directory

    files = _scanned_files(context)

    def read(path):
        try:
            return path, _file_index(path), None
        except Exception as exc:
            return path, None, exc

    # Decompression releases the interpreter, so the reads can overlap.
    workers = max(1, min(MAX_WORKERS, os.cpu_count() or 1, len(files)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(read, files))

    stored: dict[Path, set[str]] = {}
    linked: dict[Path, set[Path]] = {}
    unreadable: set[Path] = set()
    for path, summary, error in results:
        if summary is None:
            print(f"{RED}[INDEX ERROR] {path}: {error}{RESET}")
            unreadable.add(path)
        else:
            stored[path], linked[path] = summary

    if _index_dirty:
        _index_dirty = False
        _save_index(directory)

    refs: dict[str, set[Path]] = {}
    for path, names in stored.items():
        for name in names:
            refs.setdefault(name, set()).add(path)

    # A file referencing a library that stores the group references the group.
    for path, libraries in linked.items():
        for library in libraries:
            for name in stored.get(library, ()):
                refs.setdefault(name, set()).add(path)

    if unreadable:
        refs[UNREADABLE] = unreadable
    return refs


def referencing_files(ng_name: str, context=None) -> set[Path]:
    """Files that reference `ng_name`, including any that could not be read."""
    refs = group_references(context)
    return refs.get(ng_name, set()) | refs.get(UNREADABLE, set())


def remap_in_followers(parent_file, ng_name, previous_file=None, files=None):
    """Relink every other file that references the group to its new location.

    `files` is gathered before the move: re-reading would miss its users.
    """
    current = Path(bpy.data.filepath).resolve() if bpy.data.filepath else None
    target = Path(str(parent_file)).resolve() if parent_file else None
    previous = Path(str(previous_file)).resolve() if previous_file else None

    candidates = files if files is not None else referencing_files(ng_name)
    files_with_ng = [
        f
        for f in candidates
        if f.resolve() not in (current, target, previous)
    ]
    if not files_with_ng:
        return

    _run_in_parallel(
        files_with_ng,
        lambda chunk: _remap_script(chunk, ng_name, str(parent_file)),
    )


def move_ng_to_lib(ng_name: str) -> bool:
    """Move a node group into the node library file.

    The library appends before the old home replaces its copy with a link, so a
    failure leaves both copies rather than none. A group already there, or a
    dependency living in no file, is refused before anything is written.
    """
    target = preferences.lib_file_path().resolve()

    moved_ng = bpy.data.node_groups.get(ng_name)
    if moved_ng is None:
        return False

    # Where the group is stored: the library it links from, else this file.
    stored_in = resolve_library_path(moved_ng)
    current = Path(bpy.data.filepath).resolve() if bpy.data.filepath else None
    home = Path(stored_in).resolve() if stored_in else current
    if home is None:
        print(f"{RED}[Move] {ng_name} is not stored in any file{RESET}")
        return False
    if home == target:
        print(f"{RED}[Move] {ng_name} is already stored in {target.name}{RESET}")
        return False

    # A dependency stored in no file has no tree to keep: refuse, write nothing.
    for node in moved_ng.nodes:
        if node.type != "GROUP":
            continue
        child = node.node_tree
        if child is None:
            print(
                f"{RED}[Move] {ng_name}: '{node.name}' points at no group{RESET}"
            )
            return False
        if child.library is None:
            print(
                f"{RED}[Move] {ng_name}: '{node.name}' uses '{child.name}', "
                f"which is not stored in any file{RESET}"
            )
            return False

    # Gathered while the old location exists; home, current and target aside.
    followers = [
        f
        for f in referencing_files(ng_name)
        if f.resolve() not in (home, current, target)
    ]

    # Flush first: another process overwrites this open file without asking.
    if current in (home, target):
        bpy.ops.wm.save_mainfile()

    if not _script_succeeded(
        _move_group_script(str(home), str(target), ng_name), "[moved] True"
    ):
        return False

    if current in (home, target):
        # Reload: patching the stale datablock would undo the rewrite.
        bpy.ops.wm.open_mainfile(filepath=str(current))
    elif current is not None:
        linked_ng = link_node_group(str(target), ng_name)
        if linked_ng is None:
            return False
        moved_ng.user_remap(linked_ng)
        bpy.data.orphans_purge(do_recursive=True)
        bpy.ops.wm.save_mainfile()

    remap_in_followers(str(target), ng_name, previous_file=str(home), files=followers)
    return True


# ─────────────────────────── RENAME ──────────────────────────────────────── #


def _rename_group_script(filepath, old_name: str, new_name: str) -> str:
    """Script that renames the group in the file that stores it.

    The home has to carry the new name before any other file looks it up there.
    """
    return (
        "import bpy, traceback\n"
        f"path = {str(filepath)!r}\n"
        f"old_name = {old_name!r}\n"
        f"new_name = {new_name!r}\n"
        "try:\n"
        "    bpy.ops.wm.open_mainfile(filepath=path)\n"
        "    ng = bpy.data.node_groups.get(old_name)\n"
        "    if ng is None or ng.library is not None:\n"
        "        print('[ERROR]', old_name, 'is not stored in', path)\n"
        "        print('[renamed] False')\n"
        "    else:\n"
        "        ng.name = new_name\n"
        "        bpy.ops.wm.save_mainfile(filepath=path)\n"
        "        print('[Renamed]', old_name, '->', new_name, 'in', path)\n"
        "        print('[renamed] True')\n"
        "except Exception as e:\n"
        "    print('[ERROR] rename failed, nothing written: %s' % e)\n"
        "    traceback.print_exc()\n"
        "    print('[renamed] False')\n"
    )


def remap_name_in_files(ng_name: str, new_name: str, parent_file: str, files=None):
    """Rename a node group in every file that references it, apart from `parent_file`.

    `files` is gathered while the old name existed: re-reading would miss it.
    """
    current = Path(bpy.data.filepath).resolve() if bpy.data.filepath else None
    parent = Path(str(parent_file)).resolve() if parent_file else None

    candidates = files if files is not None else referencing_files(ng_name)
    files_with_ng = [f for f in candidates if f.resolve() not in (current, parent)]
    if not files_with_ng:
        return

    _run_in_parallel(
        files_with_ng,
        lambda chunk: _remap_script(chunk, ng_name, parent_file, new_name=new_name),
    )


def rename_node_group(ng_name: str, new_name: str, parent_file: str) -> bool:
    """Rename a node group and update every file that references it.

    The home carries the new name before the others relink, or they miss it.
    """
    renamed_ng = bpy.data.node_groups.get(ng_name)
    if renamed_ng is None or not new_name or new_name == ng_name:
        return False

    stored_in = resolve_library_path(renamed_ng)
    current = Path(bpy.data.filepath).resolve() if bpy.data.filepath else None
    home = Path(stored_in).resolve() if stored_in else current
    target = Path(str(parent_file)).resolve() if parent_file else home
    if home is None or home != target:
        # Renaming from a file that merely links the group edits the wrong file.
        print(f"{RED}[Rename] {ng_name} is not stored in {parent_file}{RESET}")
        return False

    followers = [
        f
        for f in referencing_files(ng_name)
        if f.resolve() not in (home, current)
    ]

    if current == home:
        # The home is the open file: rename here, so the operator can undo it.
        renamed_ng.name = new_name
        bpy.ops.wm.save_mainfile()
    else:
        if not _script_succeeded(
            _rename_group_script(str(home), ng_name, new_name), "[renamed] True"
        ):
            return False
        if current is not None:
            # Linked under the old name: move the users over here and save.
            linked_ng = link_node_group(str(home), new_name)
            if linked_ng is None:
                return False
            renamed_ng.user_remap(linked_ng)
            bpy.data.orphans_purge(do_recursive=True)
            bpy.ops.wm.save_mainfile()

    remap_name_in_files(ng_name, new_name, str(home), files=followers)
    return True


def _set_cursor(mode: str) -> None:
    """Set the mouse cursor on the window that is current right now.

    A move may reload the file this session has open, dropping the window the
    operator came from, so it is looked up fresh; no window, no change.
    """
    window = bpy.context.window
    if window is not None:
        window.cursor_set(mode)


# ─────────────────────────── OPERATORS ───────────────────────────────────── #


class MYN_OT_move_node_group(bpy.types.Operator):
    bl_idname = "node.myn_move_node_group"
    bl_label = "MYN - Move Node Group"
    bl_description = "Move the selected group into the node library file"
    bl_options = {"REGISTER", "UNDO"}

    ng = None

    @classmethod
    def poll(cls, context):
        return context.area is not None and context.area.type == "NODE_EDITOR"

    def execute(self, context):
        _set_cursor("WAIT")
        try:
            ok = move_ng_to_lib(self.ng.name)
        finally:
            _set_cursor("DEFAULT")
        if ok:
            self.report({"INFO"}, "Node group moved successfully")
        else:
            self.report({"ERROR"}, "Node group move failed")
        return {"FINISHED"}

    def invoke(self, context, event):
        node = context.space_data.edit_tree.nodes.active
        if node is None or node.type != "GROUP" or node.node_tree is None:
            self.report({"ERROR"}, "Select a group node first")
            return {"CANCELLED"}
        self.ng = node.node_tree
        return self.execute(context)


# Above every other rule: a name carrying none of the markers below is
# off-convention and is gathered in one block of its own, first in layout,
# whatever its flags or tag say. The ``SP - `` prefix is a marker too, but it
# labels nothing: a name carrying it is simply inside the convention, left to
# the flags and the tag to filter. Hand-edited like the rest.
CONVENTION_PREFIX = "SP - "
OFF_CONVENTION = "OTHER"

# One frame per category: a hand-edited convention, the longest prefix wins.
FRAMED_PREFIXES = ("PROTO", "OLD")

# Then the tree's flags, in order: a marked group keeps its name's category.
FLAGGED_CATEGORIES = (("is_modifier", "MODIFIER"), ("is_tool", "TOOL"))

# Last of all, the color tag the tree carries in the group selector: the eight
# a Geometry tree accepts, written down because ``bl_rna`` lists every tree
# type's tags at once (``DISTORT``, ``MATTE``... none of them a Geometry tree's).
# The ninth value, ``NONE``, is no category: such a group stays unlabelled.
COLOR_TAGS = (
    "ATTRIBUTE",
    "COLOR",
    "CONVERTER",
    "GEOMETRY",
    "INPUT",
    "OUTPUT",
    "TEXTURE",
    "VECTOR",
)

# Every labelled category, in layout order. Frames carry these as labels.
CATEGORIES = (
    (OFF_CONVENTION,)
    + FRAMED_PREFIXES
    + tuple(label for _, label in FLAGGED_CATEGORIES)
    + COLOR_TAGS
)


def _category(ng) -> str | None:
    """The category a local group belongs to, or None for the unlabelled one.

    A name carrying none of the markers is off-convention before anything else
    is read; the prefixes come next, then the flags, then the color tag.
    ``getattr`` covers a tree without the flags, and one whose tag this add-on
    does not know, which lands in the unlabelled block like an untagged one.
    """
    if not ng.name.startswith(FRAMED_PREFIXES + (CONVENTION_PREFIX,)):
        return OFF_CONVENTION
    matched = [p for p in FRAMED_PREFIXES if ng.name.startswith(p)]
    if matched:
        return max(matched, key=len)
    for flag, label in FLAGGED_CATEGORIES:
        if getattr(ng, flag, False):
            return label
    tag = getattr(ng, "color_tag", "NONE")
    return tag if tag in COLOR_TAGS else None


class MYN_OT_AddLocalGeometryNodeGroups(bpy.types.Operator):
    bl_idname = "node.add_local_geometry_node_groups"
    bl_label = "MYN - Add Local Geometry Node Groups"
    bl_options = {"REGISTER", "UNDO"}

    """Add all local Geometry Nodes groups to the active node tree."""

    def execute(self, context):
        area = next((a for a in context.screen.areas if a.type == "NODE_EDITOR"), None)
        if not area:
            self.report({"ERROR"}, "No Node Editor open")
            return {"CANCELLED"}

        space = area.spaces.active
        node_tree = space.node_tree
        if not node_tree or node_tree.type != "GEOMETRY":
            self.report({"ERROR"}, "No active Geometry Node tree in the editor")
            return {"CANCELLED"}

        cursor = space.cursor_location
        local_groups = [
            ng
            for ng in bpy.data.node_groups
            if ng.type == "GEOMETRY" and ng != node_tree and not ng.library
        ]

        if not local_groups:
            self.report({"INFO"}, "No other local Geometry Node groups found")
            return {"FINISHED"}

        # One loose grid: there is no index for the categories to sort into yet.
        grid_width = 30
        column = 160
        row_height = 500

        for i, ng in enumerate(local_groups):
            node = node_tree.nodes.new("GeometryNodeGroup")
            node.node_tree = ng
            row, col = divmod(i, grid_width)
            node.location = (cursor.x + col * column, cursor.y - row * row_height)

        return {"FINISHED"}


def _is_child(node, frame) -> bool:
    """True when `node` sits inside `frame`.

    Compared by pointer, not with ``is``: Blender hands out a fresh wrapper per
    access, so two of them naming one frame are not the same object.
    """
    if frame is None:
        return False
    parent = node.parent
    return parent is not None and parent.as_pointer() == frame.as_pointer()


def _node_width(node) -> float:
    """The width a node takes in a layout.

    A node's ``width`` only settles once the editor has drawn it, and reports
    the bare default until then, while the group it points at carries the width
    a new node of it gets. The wider of the two is what the user sees.
    """
    group = getattr(node, "node_tree", None)
    if group is None:
        return node.width
    return max(node.width, group.default_group_node_width)


# Measured: a group node shows 4.8 more units of name per character, on top of
# 62, and the property is an int rounded up to the nearest 10.
WIDTH_PER_CHAR = 4.8
WIDTH_BASE = 62
WIDTH_STEP = 10


def group_node_width(name: str) -> int:
    """The width a group node needs to show `name`, rounded up to a round 10."""
    return math.ceil((WIDTH_PER_CHAR * len(name) + WIDTH_BASE) / WIDTH_STEP) * WIDTH_STEP


def fit_group_node_widths() -> int:
    """Widen every local Geometry tree to its own name; how many were changed.

    A linked tree is the library's to write, and Blender clamps the value to
    60..700 itself, so the count is the only thing the caller has to report.
    """
    changed = 0
    for ng in bpy.data.node_groups:
        if ng.type != "GEOMETRY" or ng.library is not None:
            continue
        width = group_node_width(ng.name)
        if ng.default_group_node_width != width:
            ng.default_group_node_width = width
            changed += 1
    return changed


def place_nodes(node_tree: bpy.types.NodeTree, placements: list) -> None:
    """Move many nodes at once, from ``(node, x, y)`` triples.

    Every ``node.location = ...`` costs a share of the whole tree, so a layout
    that moves n nodes pays it n times and the tree goes quadratic: 800 nodes
    take 1.6 ms each that way. ``foreach_set`` pays it once, for every node.
    """
    if not placements:
        return

    order = {node.as_pointer(): index for index, node in enumerate(node_tree.nodes)}
    flat = [0.0] * (2 * len(order))
    node_tree.nodes.foreach_get("location", flat)
    for node, x, y in placements:
        index = order.get(node.as_pointer())
        if index is None:
            continue
        flat[2 * index] = x
        flat[2 * index + 1] = y
    node_tree.nodes.foreach_set("location", flat)


class MYN_OT_sync_local_geometry_node_groups(bpy.types.Operator):
    bl_idname = "node.myn_sync_local_geometry_node_groups"
    bl_label = "MYN - Sync Local Geometry Node Groups"
    bl_options = {"REGISTER", "UNDO"}

    """Add the local Geometry Nodes groups the active tree is missing.

    Where the add operator drops every group loose in one grid, this one keeps
    the categories: it reads what the open tree already holds and fills only the
    gaps, inside the frame of each group's category. A local group with no node
    in the tree gets one, and that frame's nodes are laid out again in
    alphabetical order so a new name lands where it belongs instead of at the
    end of the row.

    A group node found loose, or parked in another category's frame, is moved
    into its own frame rather than duplicated. A node sitting in a frame that is
    not one of the category frames is left where the user put it: those frames
    belong to a graph, not to the index, so their contents are the user's, not
    ours.
    """

    def execute(self, context):
        area = next((a for a in context.screen.areas if a.type == "NODE_EDITOR"), None)
        if not area:
            self.report({"ERROR"}, "No Node Editor open")
            return {"CANCELLED"}

        space = area.spaces.active
        node_tree = space.node_tree
        if not node_tree or node_tree.type != "GEOMETRY":
            self.report({"ERROR"}, "No active Geometry Node tree in the editor")
            return {"CANCELLED"}

        cursor = space.cursor_location
        local_groups = [
            ng
            for ng in bpy.data.node_groups
            if ng.type == "GEOMETRY" and ng != node_tree and not ng.library
        ]
        if not local_groups:
            self.report({"INFO"}, "No other local Geometry Node groups found")
            return {"FINISHED"}

        # Sorted here, not in the tree, so layout and sizes share one order.
        blocks: dict[str | None, list] = {label: [] for label in CATEGORIES}
        blocks[None] = []
        for ng in local_groups:
            blocks[_category(ng)].append(ng)
        for members in blocks.values():
            members.sort(key=lambda ng: ng.name.casefold())

        # Frames are found by label, the first of a label only: duplicates stay.
        frames: dict[str | None, bpy.types.Node] = {}
        for node in node_tree.nodes:
            if node.type != "FRAME":
                continue
            if node.label and node.label in CATEGORIES:
                frames.setdefault(node.label, node)
            elif not node.label:
                frames.setdefault(None, node)
        block_frames = {frame.as_pointer() for frame in frames.values()}

        # Keyed by the group it points at: a group is never added twice.
        existing: dict[int, list] = {}
        for node in node_tree.nodes:
            if node.type == "GROUP" and node.node_tree is not None:
                existing.setdefault(node.node_tree.as_pointer(), []).append(node)

        # Frames size to their children, so the next block starts past them.
        # Inside a frame the nodes flow like words in a text: each takes the
        # width its group asks for, and the run wraps once the row is full. A
        # row is as tall as its tallest node, and never less than one line: a
        # node Blender has not measured yet reports far less than its drawn
        # height.
        row_length = 1800
        line_height = 400
        node_gap = 40
        row_gap = 60
        padding = 40
        gap = 80

        # A new block goes past the widest frame there, never on top of one.
        left = cursor.x
        for frame in frames.values():
            left = max(left, frame.location.x + frame.width + gap)

        added = 0
        moved = 0
        untouched = 0

        # Existing frames first: this run resizes them, so later ones clear it.
        order = [c for c in blocks if frames.get(c) is not None]
        order += [c for c in blocks if frames.get(c) is None]

        for category in order:
            members = blocks[category]
            if not members:
                continue

            frame = frames.get(category)
            placed: list = []
            missing: list = []
            for ng in members:
                nodes = existing.get(ng.as_pointer(), [])
                if not nodes:
                    missing.append(ng)
                    continue

                # Ours: those already here, and those with no home to respect.
                targets = [
                    node
                    for node in nodes
                    if _is_child(node, frame)
                    or node.parent is None
                    or node.parent.as_pointer() in block_frames
                ]
                untouched += len(nodes) - len(targets)
                placed.extend(targets)

            # Every member sits in a frame of the user's: create nothing.
            if not placed and not missing:
                continue

            if frame is None:
                # Past every frame on screen, resized included: never on top.
                left = max(
                    [left]
                    + [
                        node.location.x + node.width + gap
                        for node in node_tree.nodes
                        if node.type == "FRAME"
                    ]
                )
                frame = node_tree.nodes.new("NodeFrame")
                if category is not None:
                    frame.label = category
                frame.location = (left, cursor.y)
                frames[category] = frame
                block_frames.add(frame.as_pointer())

            for ng in missing:
                node = node_tree.nodes.new("GeometryNodeGroup")
                node.node_tree = ng
                existing[ng.as_pointer()] = [node]
                placed.append(node)
                added += 1

            for node in placed:
                if not _is_child(node, frame):
                    node.parent = frame
                    moved += 1

            # Alphabetical; duplicates keep the order they were found in.
            # A node too wide for what is left of the row starts the next one,
            # and it is widened to the slot it takes, so the frame fits it.
            placed.sort(key=lambda node: node.node_tree.name.casefold())
            x = 0.0
            y = 0.0
            row_height = 0.0
            placements: list = []
            for node in placed:
                width = _node_width(node)
                node.width = width
                if x and x + width > row_length:
                    x = 0.0
                    y -= max(row_height, line_height) + row_gap
                    row_height = 0.0
                placements.append((node, x, y))
                x += width + node_gap
                row_height = max(row_height, node.height)

            # One batched write, read back by the frame measuring below.
            place_nodes(node_tree, placements)

            # Written after the children: a frame refits itself around them.
            width = height = 0.0
            for node in node_tree.nodes:
                if not _is_child(node, frame):
                    continue
                occupied = node.location.x + _node_width(node)
                width = max(width, occupied + padding)
                height = max(
                    height,
                    -node.location.y + max(node.height, line_height) + padding,
                )
            frame.width = width
            frame.height = height
            left = max(left, frame.location.x + frame.width + gap)

        message = f"Added {added} group node(s), moved {moved}"
        if untouched:
            message += f", left {untouched} in place"
        self.report({"INFO"}, message)
        return {"FINISHED"}


class MYN_OT_fit_local_group_node_widths(bpy.types.Operator):
    bl_idname = "node.myn_fit_local_group_node_widths"
    bl_label = "MYN - Fit Local Group Node Widths"
    bl_options = {"REGISTER", "UNDO"}

    """Widen each local Geometry Nodes group node to fit its own name.

    The width lives on the tree, not on the nodes, so every node instancing it
    follows. Names are the only input: a group stored in a library keeps the
    width its library gives it.
    """

    def execute(self, context):
        local_groups = [
            ng for ng in bpy.data.node_groups if ng.type == "GEOMETRY" and not ng.library
        ]
        if not local_groups:
            self.report({"INFO"}, "No local Geometry Node groups found")
            return {"FINISHED"}

        changed = fit_group_node_widths()
        self.report({"INFO"}, f"Fitted {changed} of {len(local_groups)} group width(s)")
        return {"FINISHED"}


class MYN_OT_rename_node_group(bpy.types.Operator):
    bl_idname = "node.myn_rename_node_group"
    bl_label = "MYN - Rename Node Group"
    bl_options = {"REGISTER", "UNDO"}

    new_name: bpy.props.StringProperty(name="New Name", description="", default="")

    ng = None

    @classmethod
    def poll(cls, context):
        return context.area is not None and context.area.type == "NODE_EDITOR"

    def execute(self, context):
        _set_cursor("WAIT")
        try:
            # The rename happens in the file that stores the group, not here.
            home = resolve_library_path(self.ng) or bpy.data.filepath
            ok = rename_node_group(self.ng.name, self.new_name, home)
        finally:
            _set_cursor("DEFAULT")
        if ok:
            self.report({"INFO"}, "Node group renamed successfully")
        else:
            self.report({"ERROR"}, "Node group rename failed")
        return {"FINISHED"}

    def draw(self, context):
        self.layout.label(text=f"Current Name: {self.ng.name}")
        self.layout.prop(self, "new_name", text="New Name")

    def invoke(self, context, event):
        node = context.space_data.edit_tree.nodes.active
        if node is None or node.type != "GROUP" or node.node_tree is None:
            self.report({"INFO"}, "Select a node group to rename")
            return {"CANCELLED"}
        self.ng = node.node_tree
        self.new_name = self.ng.name
        return context.window_manager.invoke_props_dialog(self)


SOCKET_SIDES = ("INPUT", "OUTPUT")


def _socket_side(socket_side: str) -> str:
    """Normalize a socket side, or raise ValueError naming the two valid ones."""
    side = socket_side.upper()
    if side not in SOCKET_SIDES:
        raise ValueError("socket_side must be 'INPUT' or 'OUTPUT'")
    return side


def _iter_interface_sockets(items):
    """Every socket in an interface, walking into the panels that hold them."""
    for item in items:
        if getattr(item, "item_type", "SOCKET") == "SOCKET":
            yield item
        else:
            yield from _iter_interface_sockets(getattr(item, "interface_items", ()))


def socket_names(ng: bpy.types.NodeTree, socket_side: str) -> list[str]:
    """Names of a group's interface sockets on one side, in interface order.

    ``find_users`` looks the sockets up on the node by these names.
    """
    side = _socket_side(socket_side)
    interface = getattr(ng, "interface", None)
    if interface is None:
        return []

    names: list[str] = []
    for socket in _iter_interface_sockets(interface.items_tree):
        if socket.in_out == side and socket.name not in names:
            names.append(socket.name)
    return names


def find_users(target_group_name: str, target_socket, socket_side: str) -> dict:
    """Collect every group that uses `target_group_name` on the given socket.

    Pure analysis: opening windows is the caller's job, so it works headless.
    """
    side = _socket_side(socket_side)

    target_ng = bpy.data.node_groups.get(target_group_name)
    if target_ng is None:
        raise ValueError(f"Node group '{target_group_name}' not found")

    users: dict = {}
    for ng in bpy.data.node_groups:
        if ng is target_ng or not hasattr(ng, "nodes"):
            continue
        for node in ng.nodes:
            if node.type != "GROUP" or node.node_tree is not target_ng:
                continue

            if ng.name not in users:
                users[ng.name] = {"ng": ng, "nodes": []}

            sockets = node.inputs if side == "INPUT" else node.outputs
            matched = None
            if isinstance(target_socket, int):
                if 0 <= target_socket < len(sockets):
                    matched = sockets[target_socket]
            else:
                matched = sockets.get(target_socket)

            info = {
                "node_name": node.name,
                "node_label": node.label,
                "socket_found": matched is not None,
                "connected": False,
                "socket_name": None,
                "links": [],
            }
            if matched is not None:
                info["socket_name"] = matched.name
                info["connected"] = matched.is_linked
                for link in matched.links:
                    if side == "INPUT":
                        info["links"].append(
                            f"{link.from_node.name!r} -> socket '{link.from_socket.name}'"
                        )
                    else:
                        info["links"].append(
                            f"-> {link.to_node.name!r} socket '{link.to_socket.name}'"
                        )
            users[ng.name]["nodes"].append(info)
    return users


def report_users(users: dict, target_group_name: str, target_socket, socket_side: str):
    """Print a human-readable report of find_users() output."""
    side = socket_side.upper()
    total = sum(len(v["nodes"]) for v in users.values())
    print("=" * 60)
    print(f"Target node group : '{target_group_name}'")
    print(f"Socket side       : {side}")
    print(f"Socket filter     : {target_socket!r}")
    print("=" * 60)
    print(f"\n> Node groups that USE '{target_group_name}': {len(users)} ({total} instance(s))")
    for name, data in users.items():
        print(f"   - {name}  [{len(data['nodes'])} instance(s)]")

    connected = [
        (name, ni)
        for name, data in users.items()
        for ni in data["nodes"]
        if ni["connected"]
    ]
    groups = len({name for name, _ in connected})
    print(f"\n> Instances connected to {side} socket {target_socket!r}: {len(connected)} across {groups} group(s)")

    for name, data in users.items():
        print(f"\n  [{name}] ({len(data['nodes'])})")
        for ni in data["nodes"]:
            if not ni["socket_found"]:
                tag = "socket not found"
            elif ni["connected"]:
                tag = blue("LINKED")
            else:
                continue
            label = f" (label: '{ni['node_label']}')" if ni["node_label"] else ""
            print(f"    node: '{ni['node_name']}'{label}  -  {tag}")
            for lnk in ni["links"]:
                print(f"         {lnk}")
    print("\n" + "=" * 60)


def open_pinned_windows(users: dict):
    """Open a pinned Geometry Nodes window per connected parent group (GUI only)."""
    connected = {
        name: data
        for name, data in users.items()
        if any(ni["connected"] for ni in data["nodes"])
    }
    if not connected:
        return

    wm = bpy.context.window_manager
    original = bpy.context.window
    created = []
    for name, data in connected.items():
        before = list(wm.windows)
        with bpy.context.temp_override(window=original, screen=original.screen):
            bpy.ops.wm.window_new()
        new_win = next((w for w in wm.windows if w not in before), None)
        if not new_win:
            continue
        new_win.screen.areas[0].type = "NODE_EDITOR"
        created.append((new_win, name, data["ng"]))

    for new_win, name, ng in created:
        space = new_win.screen.areas[0].spaces.active
        if space and space.type == "NODE_EDITOR":
            # The editor must match the tree: a shader parent is not geometry.
            space.tree_type = ng.bl_idname
            space.pin = True
            space.node_tree = ng


def _active_group_node(context):
    """The group node active in the node editor, or None when there is none."""
    space = getattr(context, "space_data", None)
    tree = getattr(space, "edit_tree", None)
    if tree is None or tree.nodes.active is None:
        return None
    node = tree.nodes.active
    if node.type != "GROUP" or node.node_tree is None:
        return None
    return node


# Dropdown value with nothing to offer: an item list cannot be drawn empty.
NOT_LISTED = "-"


def _node_group_items(self, context):
    """Every node group in the session, for the group dropdown."""
    items = [
        (ng.name, ng.name, ng.library.filepath if ng.library else "Local group")
        for ng in bpy.data.node_groups
        if hasattr(ng, "nodes")
    ]
    return items or [(NOT_LISTED, "No node group", "")]


def _socket_items(self, context):
    """The chosen group's sockets on the chosen side, for the socket dropdown."""
    ng = bpy.data.node_groups.get(self.target_group_name)
    if ng is None:
        return [(NOT_LISTED, "No socket", "")]
    names = socket_names(ng, self.socket_side)
    return [(name, name, "") for name in names] or [(NOT_LISTED, "No socket", "")]


def _select_first_available_socket(self):
    """Point the socket dropdown at its first item."""
    self.target_socket = _socket_items(self, None)[0][0]


def _reselect_socket(self, context):
    """Keep the socket dropdown on a socket the new group or side offers."""
    _select_first_available_socket(self)


class MYN_OT_find_nodegroup_socket_users(bpy.types.Operator):
    bl_idname = "nodes.myn_find_nodegroup_socket_users"
    bl_label = "MYN - Find Node Group Socket Users"
    bl_description = (
        "Find every node group that uses the selected node group and has a "
        "connection on the selected socket, then open pinned GN windows"
    )

    target_group_name: bpy.props.EnumProperty(
        name="Node Group",
        description="Node group whose users are reported",
        items=_node_group_items,
        update=_reselect_socket,
    )
    socket_side: bpy.props.EnumProperty(
        name="Socket Side",
        items=[("INPUT", "Input", ""), ("OUTPUT", "Output", "")],
        default="OUTPUT",
        update=_reselect_socket,
    )
    target_socket: bpy.props.EnumProperty(
        name="Socket",
        description="Socket of the node group to look for",
        items=_socket_items,
    )

    def execute(self, context):
        ng = bpy.data.node_groups.get(self.target_group_name)
        if ng is None:
            self.report({"ERROR"}, "Select a node group")
            return {"CANCELLED"}
        # A dropdown keeps a value that the current side may no longer offer.
        if self.target_socket not in socket_names(ng, self.socket_side):
            self.report(
                {"ERROR"},
                f"Select an {self.socket_side.lower()} socket of '{ng.name}'",
            )
            return {"CANCELLED"}

        try:
            users = find_users(ng.name, self.target_socket, self.socket_side)
        except ValueError as e:
            self.report({"ERROR"}, str(e))
            return {"CANCELLED"}
        report_users(users, ng.name, self.target_socket, self.socket_side)
        if not bpy.app.background:
            open_pinned_windows(users)
        return {"FINISHED"}

    def invoke(self, context, event):
        # Start on the active group node: this runs from the node editor.
        names = [item[0] for item in _node_group_items(self, context)]
        node = _active_group_node(context)
        active = node.node_tree.name if node is not None else None
        self.target_group_name = active if active in names else names[0]
        _select_first_available_socket(self)
        return context.window_manager.invoke_props_dialog(self)


class MYN_OT_rename_gn_modifiers_to_group_name(bpy.types.Operator):
    bl_idname = "object.myn_rename_gn_modifiers_to_group_name"
    bl_label = "Rename Modifiers to Node Group Name"

    def execute(self, context):
        for obj in bpy.data.objects:
            for mod in obj.modifiers:
                if mod.type == "NODES" and mod.node_group:
                    mod.name = mod.node_group.name
        return {"FINISHED"}


class MYN_OT_link_lib_node_groups(bpy.types.Operator):
    bl_idname = "node.myn_link_lib_node_groups"
    bl_label = "MYN - Link All Library Node Groups"
    bl_description = "Link every node group the node library stores into this file"
    bl_options = {"REGISTER"}

    def execute(self, context):
        library = preferences.lib_file_path(context)
        if not library.is_file():
            self.report({"ERROR"}, f"No node library at {library}")
            return {"CANCELLED"}
        # Linking the library from itself would land a copy of every group.
        if bpy.data.filepath and Path(bpy.data.filepath).resolve() == library.resolve():
            self.report({"ERROR"}, "This file is the node library")
            return {"CANCELLED"}

        linked = link_lib_groups()
        if linked:
            self.report({"INFO"}, f"Linked {len(linked)} node group(s)")
        else:
            self.report({"INFO"}, "Every node group of the library is already here")
        return {"FINISHED"}


classes = [
    MYN_OT_move_node_group,
    MYN_OT_AddLocalGeometryNodeGroups,
    MYN_OT_sync_local_geometry_node_groups,
    MYN_OT_fit_local_group_node_widths,
    MYN_OT_rename_node_group,
    MYN_OT_find_nodegroup_socket_users,
    MYN_OT_rename_gn_modifiers_to_group_name,
    MYN_OT_link_lib_node_groups,
]


def register():
    preferences.register()
    for c in classes:
        bpy.utils.register_class(c)
    node_report.register()
    migration.register()
    push.register()
    # Last: the panel draws buttons for the operators above.
    ui.register()


def unregister():
    ui.unregister()
    push.unregister()
    migration.unregister()
    node_report.unregister()
    for c in classes[::-1]:
        bpy.utils.unregister_class(c)
    preferences.unregister()


if __package__ == "__main__":
    register()

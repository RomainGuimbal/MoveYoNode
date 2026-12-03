"""Transition from the level hierarchy to a single node library file.

The level system asked the user to keep every group at the right height in a
stack of level files. The project is moving to one library file instead: it
stores every node group, and every other .blend links the groups it uses from
there. This module holds the one-way step that takes a file there — every group
it stores locally moves into the library, and the file is left linking them.

Nothing here reads a level or a level file name. When the last file has been
converted, the level machinery in ``__init__`` has no user left.
"""

import re
from pathlib import Path

import bpy

from . import preferences

# Marker the background script prints once the two stages are done. Its absence
# is a failure: a generated script that raises never reaches the marker, and
# Blender exits 0 for that on its own.
MIGRATED = "[migrated] True"


def lib_file_path(context=None) -> Path:
    """The library every converted file links its node groups from."""
    return preferences.lib_file_path(context)


def suffixed_pairs(names) -> list[tuple[str, str]]:
    """Pairs of names a conversion cannot keep apart: ``X`` and ``X.<digits>``.

    Storing a group appends it, and an append copies every dependency that is
    still local in the source along with it. Those copies are merged back onto
    the group they were copied from by name, as a copy of ``X`` arrives as
    ``X.001``. Blender builds that suffix by taking the base name and bumping
    the number, so the copy of a group *named* ``X.001`` arrives as ``X.002``:
    inside the pattern of ``X``. A file that stores both names therefore has no
    conversion that keeps them distinct, so it is refused before anything is
    written instead of being folded together halfway through.
    """
    ordered = sorted(names)
    pairs = []
    for base in ordered:
        pattern = re.compile(r"\A" + re.escape(base) + r"(?:\.\d+)?\Z")
        for other in ordered:
            if other != base and pattern.match(other):
                pairs.append((base, other))
    return pairs


def _migrate_script(source_path, lib_path) -> str:
    """Script that empties a file of its node groups and links them from the library.

    Two stages, in this order, and the order is what protects the data:

    1. ``store`` opens the source to learn which groups it keeps locally and how
       they use each other, then opens (or creates) the library and appends
       them. The append goes layer by layer, leaves first: a group whose
       dependencies are already in the library reuses them, where one flat
       append can copy a dependency a second time under a suffixed name. Any
       copy that appears anyway is remapped onto the one the append returned for
       the requested name, so the library ends up storing each group once.
       Nothing is written when the library already uses one of the names: two
       datablocks with one name is what a single library cannot hold, and the
       library copy is not known to be the same group. One name is not a clash:
       a group the library links from the file being converted is the same
       group, so the local copy replaces that link instead.
       A group node whose child was a link *into this library* arrives with the
       child dropped, because a file cannot link a datablock from itself, and the
       links that touched that node go with it: a group node without a tree has
       no sockets. The source names those children and those links before the
       library is opened, and the copies get them back by name and by socket
       identifier; a name or a socket that resolves nowhere stops the stage
       before it saves anything. Handing a node a tree rebuilds its sockets from
       the child's interface, which resets every input value on it, so the values
       the node held are recorded with its neighbours and written back onto the
       sockets that carry the same identifier. Those values are the ones a socket
       holds on its own — numbers, text, menu identifiers, the small float
       vectors; a geometry socket holds nothing and an ID socket would point into
       the file being emptied, so neither is carried over. A value the copy cannot
       take stops the stage the same way a socket name it cannot find does.
       A multi-input socket — Join Geometry and the like — orders its links by an
       id each link carries, and a link made again lands at the end. The links
       that survived the transfer keep their id, so a socket that kept one link
       and had its neighbours rebuilt would come back reordered. The order is
       recorded with the links, and a socket whose order no longer matches is
       emptied and filled again in the recorded order.
    2. ``handover`` reopens the source, links every migrated name back, moves the
       users onto the link while the local copy is still alive, then drops the
       local copy and saves. The names are freed by renaming the local copies
       before the link is created: a name still taken makes Blender suffix the
       linked datablock, and the file is supposed to keep the names it had.

    Both stages share one process because a Blender startup is a real cost, and
    it is the order of the saves that matters, not the process boundary: the
    library is written first, so a failure in the second stage leaves the groups
    stored in both files instead of losing the only copy. Each stage saves once,
    at its end, so a stage that raises has written nothing.

    Repointing the files that used to link the source is left to the caller,
    once both stages have succeeded: nothing has to follow a group that did not
    move.
    """
    return (
        "import bpy, os, re, traceback\n"
        f"source = {str(source_path)!r}\n"
        f"lib = {str(lib_path)!r}\n"
        "moved = []\n"
        "def local_trees():\n"
        "    return {ng.name: ng for ng in bpy.data.node_groups if ng.library is None}\n"
        "def local_deps(ng, names):\n"
        "    deps = set()\n"
        "    for node in ng.nodes:\n"
        "        tree = getattr(node, 'node_tree', None)\n"
        "        if tree is not None and tree.library is None and tree.name in names:\n"
        "            deps.add(tree.name)\n"
        "    return deps\n"
        "def layers(names, deps):\n"
        # Blender refuses a group that uses itself, so the dependencies between
        # local groups always order; a cycle would mean the file is corrupt.
        "    remaining = {n: set(deps[n]) & set(names) for n in names}\n"
        "    out = []\n"
        "    while remaining:\n"
        "        ready = sorted(n for n, d in remaining.items() if not d)\n"
        "        if not ready:\n"
        "            raise RuntimeError('node groups use each other: %s' % sorted(remaining))\n"
        "        out.append(ready)\n"
        "        for n in ready:\n"
        "            del remaining[n]\n"
        "        for d in remaining.values():\n"
        "            d.difference_update(ready)\n"
        "    return out\n"
        # A group node hands its input values to the child's interface, and
        # only the values it holds itself: a geometry or virtual socket holds
        # nothing, and an ID socket points at a datablock of the source that
        # the library has no business storing. Numbers, text, menu identifiers
        # and the small float vectors (vector, colour, rotation) survive as
        # plain Python, which is what makes them restorable after the transfer.
        "def socket_values(node):\n"
        "    kept = {}\n"
        "    for sock in node.inputs:\n"
        "        try:\n"
        "            value = sock.default_value\n"
        "        except AttributeError:\n"
        "            continue\n"
        "        if isinstance(value, (bool, int, float, str)):\n"
        "            kept[sock.identifier] = value\n"
        "        else:\n"
        "            try:\n"
        "                kept[sock.identifier] = tuple(float(v) for v in value)\n"
        "            except (TypeError, ValueError):\n"
        "                continue\n"
        "    return kept\n"
        "def store():\n"
        "    global moved\n"
        "    bpy.ops.wm.open_mainfile(filepath=source)\n"
        "    trees = local_trees()\n"
        "    if not trees:\n"
        "        print('[Nothing]', source, 'stores no local node group')\n"
        "        return True\n"
        "    names = sorted(trees)\n"
        "    deps = {name: local_deps(ng, trees) for name, ng in trees.items()}\n"
        # A group node whose tree is a link into the library itself cannot keep
        # that pointer: a file cannot link a datablock from itself, so the copy
        # arrives with the child dropped. The names are all that survives the
        # transfer, so they are read here, while the source is the open file.
        "    children = {}\n"
        # The links that touched a group node go with its tree: a group node
        # without one has no sockets, so every noodle on it is dropped. They are
        # recorded here too, by node and socket identifier, and made again once
        # the child is back. A Viewer is the exception: its sockets are the node
        # editor's own, so the links that end on one are left out of the record.
        "    wiring = {}\n"
        # Assigning the tree rebuilds the node's sockets from the child's
        # interface, which resets every input on it: the values the user typed
        # are lost with the sockets they were typed on. They are recorded here
        # as well, keyed the way the links are, and put back once the child is.
        "    values = {}\n"
        # A multi-input socket orders its links by an id each link carries, and
        # a link made again lands at the end. The links that survive the
        # transfer keep their id, so a socket that lost a link and kept another
        # can come back with the two swapped. The order is recorded here, per
        # socket, and put back once the links are all there again.
        "    multi = {}\n"
        "    for name, ng in trees.items():\n"
        "        for node in ng.nodes:\n"
        "            tree = getattr(node, 'node_tree', None)\n"
        "            if tree is not None:\n"
        "                children.setdefault(name, []).append((node.name, tree.name))\n"
        "                kept = socket_values(node)\n"
        "                if kept:\n"
        "                    values.setdefault(name, {})[node.name] = kept\n"
        "            for sock in node.inputs:\n"
        "                if not getattr(sock, 'is_multi_input', False):\n"
        "                    continue\n"
        "                into = sorted(\n"
        "                    (l for l in ng.links if l.to_socket == sock),\n"
        "                    key=lambda l: l.multi_input_sort_id,\n"
        "                )\n"
        "                if into:\n"
        "                    multi[(name, node.name, sock.identifier)] = [\n"
        "                        (l.from_node.name, l.from_socket.identifier)\n"
        "                        for l in into\n"
        "                    ]\n"
        "        for link in ng.links:\n"
        "            if link.to_node.type == 'VIEWER':\n"
        "                continue\n"
        "            wiring.setdefault(name, []).append((\n"
        "                link.from_node.name, link.from_socket.identifier,\n"
        "                link.to_node.name, link.to_socket.identifier,\n"
        "            ))\n"
        "    if os.path.isfile(lib):\n"
        "        bpy.ops.wm.open_mainfile(filepath=lib)\n"
        "    else:\n"
        "        bpy.ops.wm.read_factory_settings(use_empty=True)\n"
        "    taken = {ng.name: ng for ng in bpy.data.node_groups}\n"
        # A group the library links from the file being converted is the same
        # group: the library is about to store it itself, so the link into that
        # file is what the append replaces. Any other name in the way is a real
        # clash and stops the run before it writes anything.
        "    here = os.path.normcase(os.path.normpath(source))\n"
        "    adopted = {}\n"
        "    for name, ng in taken.items():\n"
        "        if name not in names or ng.library is None:\n"
        "            continue\n"
        "        linked_from = os.path.normcase(\n"
        "            os.path.normpath(bpy.path.abspath(ng.library.filepath))\n"
        "        )\n"
        "        if linked_from == here:\n"
        "            adopted[name] = ng\n"
        "    clash = [n for n in names if n in taken and n not in adopted]\n"
        "    adopted_libs = {ng.library for ng in adopted.values()}\n"
        "    if clash:\n"
        "        print('[ERROR]', lib, 'already uses', clash)\n"
        "        print('[ERROR] nothing was written: rename them, then run again')\n"
        "        return False\n"
        "    order = [n for layer in layers(names, deps) for n in layer]\n"
        "    appended = []\n"
        "    for layer in layers(names, deps):\n"
        # The list handed to data_to is filled in place with the datablocks, so
        # it is a copy: the names have to stay names.
        "        wanted = list(layer)\n"
        "        with bpy.data.libraries.load(source, link=False, relative=True) as (_, data_to):\n"
        "            data_to.node_groups = wanted\n"
        "        got = list(data_to.node_groups)\n"
        "        missing = [n for n, ng in zip(wanted, got) if ng is None] or wanted[len(got):]\n"
        "        if missing:\n"
        "            print('[ERROR] could not append', missing, 'from', source)\n"
        "            return False\n"
        "        appended.extend(got)\n"
        "    moved = order\n"
        "    canonical = dict(zip(order, appended))\n"
        # The child a group node used to point at is gone when that child was a
        # link into this library. It is put back by name: the library's own
        # datablock when it stores one, the copy appended in this run when the
        # child came along, a link into a third file when that is where it lives.
        "    lost = []\n"
        "    rebuilt = []\n"
        "    for name, kept in canonical.items():\n"
        "        for node_name, child_name in children.get(name, []):\n"
        "            node = kept.nodes.get(node_name)\n"
        "            if node is None or getattr(node, 'node_tree', None) is not None:\n"
        "                continue\n"
        "            child = canonical.get(child_name) or bpy.data.node_groups.get(child_name)\n"
        "            if child is None:\n"
        "                lost.append((name, node_name, child_name))\n"
        "                continue\n"
        "            node.node_tree = child\n"
        "            rebuilt.append((name, node_name))\n"
        "    if lost:\n"
        "        for name, node_name, child_name in lost:\n"
        "            print('[ERROR]', name, '.', node_name, 'lost the group it used:', child_name)\n"
        "        print('[ERROR] nothing was written: the run cannot rebuild those groups')\n"
        "        return False\n"
        # Assigning the tree rebuilt the node's sockets from the child's
        # interface, which reset every input on it. The values recorded from the
        # source go back the same way the links do, by socket identifier: the
        # node just took the child's interface, so the socket that carried a
        # value is still the one with that identifier.
        "    unwritten = []\n"
        "    for name, node_name in rebuilt:\n"
        "        node = canonical[name].nodes.get(node_name)\n"
        "        for identifier, value in values.get(name, {}).get(node_name, {}).items():\n"
        "            if node is None:\n"
        "                unwritten.append((name, node_name, identifier, 'the node is gone'))\n"
        "                continue\n"
        "            sock = next((s for s in node.inputs if s.identifier == identifier), None)\n"
        "            if sock is None:\n"
        "                unwritten.append((name, node_name, identifier, 'the socket is gone'))\n"
        "                continue\n"
        "            try:\n"
        "                sock.default_value = value\n"
        "            except (TypeError, ValueError) as e:\n"
        "                unwritten.append((name, node_name, identifier, e))\n"
        "    if unwritten:\n"
        "        for name, node_name, identifier, why in unwritten:\n"
        "            print('[ERROR]', name, '.', node_name, '.', identifier, 'lost its value:', why)\n"
        "        print('[ERROR] nothing was written: the run cannot restore those values')\n"
        "        return False\n"
        # The noodles that went with those trees come back the same way, matched
        # by socket identifier: the copy kept the child's interface, so the
        # socket a link arrived on is still the one with that identifier. A link
        # that survived the transfer is already there and is not made twice.
        "    unwired = []\n"
        "    for name, kept in canonical.items():\n"
        "        for from_node, from_socket, to_node, to_socket in wiring.get(name, []):\n"
        "            tail = kept.nodes.get(from_node)\n"
        "            head = kept.nodes.get(to_node)\n"
        "            out = next((s for s in tail.outputs if s.identifier == from_socket), None) if tail else None\n"
        "            into = next((s for s in head.inputs if s.identifier == to_socket), None) if head else None\n"
        "            if out is None or into is None:\n"
        "                unwired.append((name, from_node + '.' + from_socket, to_node + '.' + to_socket))\n"
        "                continue\n"
        "            if any(l.from_socket == out and l.to_socket == into for l in kept.links):\n"
        "                continue\n"
        "            kept.links.new(out, into)\n"
        "    if unwired:\n"
        "        for name, tail, head in unwired:\n"
        "            print('[ERROR]', name, ': cannot reconnect', tail, 'to', head)\n"
        "        print('[ERROR] nothing was written: the run cannot rebuild those groups')\n"
        "        return False\n"
        # The id a link carries is read-only, so the order cannot be written onto
        # a socket: it is emptied and filled again in the recorded order, which
        # hands the links ids in that order. A socket whose order already matches
        # is left alone, and one that no longer resolves stops the stage the way
        # a link that cannot be made again does.
        "    unordered = []\n"
        "    for (name, node_name, identifier), wanted in multi.items():\n"
        "        kept = canonical.get(name)\n"
        "        head = kept.nodes.get(node_name) if kept is not None else None\n"
        "        into = next((s for s in head.inputs if s.identifier == identifier), None) if head else None\n"
        "        if into is None:\n"
        "            unordered.append((name, node_name + '.' + identifier))\n"
        "            continue\n"
        "        now = sorted(\n"
        "            (l for l in kept.links if l.to_socket == into),\n"
        "            key=lambda l: l.multi_input_sort_id,\n"
        "        )\n"
        "        if [(l.from_node.name, l.from_socket.identifier) for l in now] == wanted:\n"
        "            continue\n"
        "        tails = []\n"
        "        for from_node, from_socket in wanted:\n"
        "            tail = kept.nodes.get(from_node)\n"
        "            out = next((s for s in tail.outputs if s.identifier == from_socket), None) if tail else None\n"
        "            if out is None:\n"
        "                unordered.append((name, from_node + '.' + from_socket))\n"
        "                break\n"
        "            tails.append(out)\n"
        "        if len(tails) < len(wanted):\n"
        "            continue\n"
        "        for link in [l for l in kept.links if l.to_socket == into]:\n"
        "            kept.links.remove(link)\n"
        "        for out in tails:\n"
        "            kept.links.new(out, into)\n"
        "    if unordered:\n"
        "        for name, where in unordered:\n"
        "            print('[ERROR]', name, ': cannot restore the order of the links into', where)\n"
        "        print('[ERROR] nothing was written: the run cannot rebuild those groups')\n"
        "        return False\n"
        "    for name, kept in canonical.items():\n"
        # The link the library had into the converted file is replaced by the
        # copy, so the users inside the library follow too.
        "        stale = adopted.get(name)\n"
        "        if stale is not None:\n"
        "            stale.user_remap(kept)\n"
        "            bpy.data.node_groups.remove(stale)\n"
        # A dependency the append copied instead of reusing arrives under a
        # suffixed name: that is a second home for one group, so the copy the
        # append returned for the name it was asked for absorbs it. Names the
        # library already used are left alone: those datablocks are not ours.
        "        pattern = re.compile(r'^' + re.escape(name) + r'(\\.\\d+)?$')\n"
        "        for stray in list(bpy.data.node_groups):\n"
        "            if stray is kept or stray.library is not None:\n"
        "                continue\n"
        "            if stray.name in taken or not pattern.match(stray.name):\n"
        "                continue\n"
        "            stray.user_remap(kept)\n"
        "            bpy.data.node_groups.remove(stray)\n"
        "        kept.name = name\n"
        "        kept.use_fake_user = True\n"
        # The link into the converted file is gone once its last user moved;
        # the Library datablock would stay behind and make the library look
        # like it still depends on that file.
        "    for library in adopted_libs:\n"
        "        if not library.users:\n"
        "            bpy.data.libraries.remove(library)\n"
        "    bpy.data.orphans_purge(do_recursive=True)\n"
        "    bpy.ops.wm.save_as_mainfile(filepath=lib, check_existing=False)\n"
        "    print('[Stored]', len(canonical), 'node group(s) into', lib)\n"
        "    return True\n"
        "def handover():\n"
        "    bpy.ops.wm.open_mainfile(filepath=source)\n"
        "    here = [ng for ng in bpy.data.node_groups if ng.library is None and ng.name in moved]\n"
        "    if not here:\n"
        "        print('[Nothing]', source, 'stores none of the migrated groups')\n"
        "        return True\n"
        "    pairs = []\n"
        "    for ng in here:\n"
        "        pairs.append((ng, ng.name))\n"
        "        ng.name = ng.name + '.myn_moved'\n"
        "    wanted = [name for _, name in pairs]\n"
        # Same trap as the append: data_to fills the list it is given in place.
        "    with bpy.data.libraries.load(lib, link=True, relative=True) as (_, data_to):\n"
        "        data_to.node_groups = list(wanted)\n"
        "    loaded = list(data_to.node_groups)\n"
        "    missing = [n for n, ng in zip(wanted, loaded) if ng is None] or wanted[len(loaded):]\n"
        "    if missing:\n"
        "        print('[ERROR] could not link', missing, 'from', lib)\n"
        "        return False\n"
        "    linked = dict(zip(wanted, loaded))\n"
        # The users move while both datablocks are alive. Removing first frees
        # the tree under the group nodes that point at it and loses them.
        "    for ng, name in pairs:\n"
        "        ng.user_remap(linked[name])\n"
        "    for ng, name in pairs:\n"
        "        ng.use_fake_user = False\n"
        "        bpy.data.node_groups.remove(ng)\n"
        "    bpy.data.orphans_purge(do_recursive=True)\n"
        "    bpy.ops.wm.save_mainfile(filepath=source)\n"
        "    print('[Moved]', len(pairs), 'node group(s) out of', source)\n"
        "    return True\n"
        "try:\n"
        "    print('[migrated]', bool(store() and handover()))\n"
        "except Exception as e:\n"
        "    print('[ERROR] migration failed: %s' % e)\n"
        # The store stage merges appended copies by name; a file whose groups
        # are named X and X.<number> is refused before the run, so reaching this
        # is something else. It is still the message that makes sense of it.
        "    if isinstance(e, ReferenceError):\n"
        "        print('[ERROR] a node group was removed while the run still had')\n"
        "        print('[ERROR] to use it: check for a group named after another')\n"
        # The runner only relays the lines it can recognise, so the traceback is
        # marked like the rest: the operator sends the user to the console.
        "    for line in traceback.format_exc().splitlines():\n"
        "        print('[ERROR]', line)\n"
        "    print('[migrated] False')\n"
    )


def _relink_script(files, names_by_file, old_home, new_home) -> str:
    """Script that repoints several files at the library, each file touched once.

    A converted file can hold a hundred groups, and every file that used them
    has to follow. Doing that one group at a time would reopen and rewrite each
    follower once per group — the work grows with the product of the two counts,
    which for a project of any size is minutes spent re-reading the same files.
    So one pass per file: opened once, every group it links from the converted
    file relinked, one library read, one save.

    A group is repointed only when the file really links it *from* `old_home`.
    A name the file does not have is nothing to do; a name it stores itself, or
    links from a third file, is not known to be the group that moved, so it is
    reported and left alone rather than replaced by the library's copy.
    """
    wanted = {
        str(Path(str(f)).resolve()): list(names) for f, names in names_by_file.items()
    }
    return (
        "import bpy, os, traceback\n"
        f"files = {[str(f) for f in files]!r}\n"
        f"wanted = {wanted!r}\n"
        f"old_home = {str(old_home)!r}\n"
        f"new_home = {str(new_home)!r}\n"
        "want_old = os.path.normcase(bpy.path.abspath(old_home))\n"
        "for f in files:\n"
        "    try:\n"
        "        bpy.ops.wm.open_mainfile(filepath=f)\n"
        "        todo = []\n"
        "        for name in wanted.get(f, []):\n"
        "            existing = bpy.data.node_groups.get(name)\n"
        "            if existing is None:\n"
        "                continue\n"
        "            here = existing.library\n"
        "            origin = here.filepath if here is not None else None\n"
        # Anything but a link to the converted file is a datablock this pass
        # cannot identify: skip it instead of handing the file a different tree.
        "            if origin is None or os.path.normcase(bpy.path.abspath(origin)) != want_old:\n"
        "                print('[Skip]', f, name, ': it does not link it from', old_home)\n"
        "                continue\n"
        "            todo.append((name, existing))\n"
        "        if not todo:\n"
        "            continue\n"
        # One read of the library for the whole file, same as one save.
        "        wanted_names = [name for name, _ in todo]\n"
        "        with bpy.data.libraries.load(new_home, link=True, relative=True) as (_, data_to):\n"
        "            data_to.node_groups = list(wanted_names)\n"
        "        linked = list(data_to.node_groups)\n"
        "        missing = [n for n, ng in zip(wanted_names, linked) if ng is None]\n"
        "        missing = missing or wanted_names[len(linked):]\n"
        "        if missing:\n"
        "            print('[ERROR]', f, ': could not link', missing, 'from', new_home)\n"
        "            continue\n"
        # The users move while both datablocks are alive: removing the old one
        # first frees the tree under the nodes that point at it and loses them.
        "        for (name, existing), replacement in zip(todo, linked):\n"
        "            existing.user_remap(replacement)\n"
        "        bpy.data.orphans_purge(do_recursive=True)\n"
        "        bpy.ops.wm.save_mainfile(filepath=f)\n"
        "        print('[Relinked]', f, ':', len(todo), 'node group(s)')\n"
        "    except Exception as e:\n"
        "        print('[ERROR]', f, ':', e)\n"
        "        traceback.print_exc()\n"
    )


def migrate_file_to_lib(source_path, lib_path=None) -> bool:
    """Move every node group a file stores into the node library.

    The file keeps its objects, scenes and everything else it held; only its
    node groups leave, and it links them back from the library, so the group
    nodes, modifiers and materials that used them still resolve.

    A file that stores no node group is a no-op, which is also the state a
    converted file is in: running the operator twice on the same file does
    nothing the second time. A name the library already uses is refused before
    anything is written, because the library copy is not known to be the same
    group and a single library cannot hold two. A group the library links from
    the file being converted is the one exception: the local copy is that same
    group, so it replaces the link, and files can be converted in any order.
    A file that stores both a name and its own suffixed copy — ``X`` beside
    ``X.001`` — is refused as well: the store stage names the copies it merges
    that way, so such a pair has no conversion that keeps both groups.

    Converting one file changes where the groups live for every file that was
    linking them *from* it, so those files are repointed too. The list is
    gathered before the migration runs, while the source still stores the
    groups: afterwards a link into it no longer says which groups it held. A
    follower is only rewritten when it links the group from the source; one
    that keeps its own copy of the name, or links it from a third file, is
    reported and left alone, because that datablock is not known to be the
    group that moved. Each follower is opened and saved once, however many
    groups it takes over: a file converted with a hundred groups must not cost
    a hundred reads of the same file.
    """
    # Imported here because __init__ imports this module before it defines them.
    from . import (
        RED,
        RESET,
        UNREADABLE,
        _file_index,
        _run_in_parallel,
        _script_succeeded,
        group_references,
    )

    source = Path(str(source_path)).resolve()
    lib = Path(str(lib_path)).resolve() if lib_path else lib_file_path().resolve()

    if source == lib:
        print(f"{RED}[Migrate] {source.name} is the node library itself{RESET}")
        return False
    if not source.is_file():
        print(f"{RED}[Migrate] {source} does not exist{RESET}")
        return False

    # Every group the source stores, and which files reference each of them
    # through the source. A file the index could not read comes along: the
    # rewrite leaves it alone unless it links the group from the source anyway.
    stored, _ = _file_index(source)

    # A name and its own suffixed copy cannot be told apart by the store stage,
    # so the run is refused here, before a process is started or a file opened.
    pairs = suffixed_pairs(stored)
    if pairs:
        for base, other in pairs:
            print(
                f"{RED}[Migrate] {source.name} stores '{base}' and '{other}': "
                f"one is named after the other{RESET}"
            )
        print(
            f"{RED}[Migrate] rename one of them, then run again: nothing was "
            f"written{RESET}"
        )
        return False

    candidates = group_references()
    unreadable = candidates.get(UNREADABLE, set())
    names_by_file: dict[Path, list[str]] = {}
    for name in sorted(stored):
        for f in {g.resolve() for g in candidates.get(name, set()) | unreadable}:
            if f not in (source, lib):
                names_by_file.setdefault(f, []).append(name)

    if not _script_succeeded(_migrate_script(source, lib), MIGRATED):
        return False

    if names_by_file:
        _run_in_parallel(
            list(names_by_file),
            lambda chunk: _relink_script(
                chunk, {f: names_by_file[f] for f in chunk}, source, lib
            ),
        )
    return True


# ─────────────────────────── OPERATOR ────────────────────────────────────── #


class MYN_OT_migrate_file_to_lib(bpy.types.Operator):
    bl_idname = "node.myn_migrate_file_to_lib"
    bl_label = "MYN - Migrate File to Node Lib"
    bl_description = (
        "Move every node group this file stores into the node library file and "
        "link them back from there"
    )
    bl_options = {"REGISTER"}

    # Filled by invoke so the dialog can say what it is about to do. Plain
    # attributes: nothing here belongs in a .blend or in the undo stack.
    count = 0
    target = ""

    @classmethod
    def poll(cls, context):
        return bool(bpy.data.filepath)

    def invoke(self, context, event):
        self.count = len([ng for ng in bpy.data.node_groups if ng.library is None])
        self.target = lib_file_path(context).name
        if not self.count:
            self.report({"INFO"}, "This file stores no local node group")
            return {"CANCELLED"}
        return context.window_manager.invoke_props_dialog(self)

    def draw(self, context):
        col = self.layout.column()
        col.label(text=f"{self.count} local node group(s) move to:")
        col.label(text=self.target)
        col.label(text="This file links them back from there.")

    def execute(self, context):
        from . import _set_cursor

        source = Path(bpy.data.filepath).resolve()
        lib = lib_file_path(context).resolve()

        # The script rewrites the open file from another process: flush this
        # session's work before it runs, and reload the result afterwards,
        # because the datablocks in memory are the ones it just replaced.
        _set_cursor("WAIT")
        try:
            bpy.ops.wm.save_mainfile()
            ok = migrate_file_to_lib(source, lib)
        finally:
            _set_cursor("DEFAULT")
        bpy.ops.wm.open_mainfile(filepath=str(source))

        if ok:
            self.report({"INFO"}, f"Node groups moved to {lib.name}")
        else:
            self.report({"ERROR"}, "Migration failed, see the console")
        return {"FINISHED"}


classes = [MYN_OT_migrate_file_to_lib]


def register():
    for c in classes:
        bpy.utils.register_class(c)


def unregister():
    for c in classes[::-1]:
        bpy.utils.unregister_class(c)

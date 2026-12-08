"""Push a node group this file stores into the node library file.

Pushing publishes: the open file's group becomes the library's copy, and the
file links it back. A group already stored under that name hands its users to
the replacement; a child the library stores is re-pointed at the library's own
copy with its values and noodles, so a chain of any depth survives the push.

Nothing here is undoable: the library and the source are rewritten by a
background Blender process, so the operator is ``REGISTER`` only.
"""

from pathlib import Path

import bpy

from . import preferences

# Marker the background script prints once both stages are done. Its absence is
# a failure: Blender exits 0 for a generated script that raised.
PUSHED = "[pushed] True"


def lib_file_path(context=None) -> Path:
    """The library every pushed group is stored in."""
    return preferences.lib_file_path(context)


def local_children(ng) -> list[tuple[str, object]]:
    """Group node name and child tree for every node of `ng` that uses a group.

    The child may be ``None``, which would store a group that does nothing.
    """
    return [
        (node.name, node.node_tree)
        for node in ng.nodes
        if node.type == "GROUP" or getattr(node, "node_tree", None) is not None
    ]


def _push_script(source_path, lib_path, ng_name, overwrite) -> str:
    """Script that stores the group in the library and links it back here.

    ``store`` runs before ``handover``: the library is written first, so a
    failure in the second stage leaves the group in both files instead of
    losing the only copy. Each stage saves once, at its end, so a stage that
    raises has written nothing.
    """
    return (
        "import bpy, os, re, traceback\n"
        f"source = {str(source_path)!r}\n"
        f"lib = {str(lib_path)!r}\n"
        f"name = {ng_name!r}\n"
        f"overwrite = {bool(overwrite)!r}\n"
        # A group node passes on only the values it holds itself: a geometry
        # socket holds none, an ID socket points into the source file.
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
        # Read while the source is open: what the append will not carry over.
        # A multi-input socket orders its links by an id, not by when they were
        # made. A Viewer's sockets are the editor's own, so its links stay.
        "def collect(ng):\n"
        "    children = []\n"
        "    values = {}\n"
        "    wiring = []\n"
        "    multi = {}\n"
        "    for node in ng.nodes:\n"
        "        tree = getattr(node, 'node_tree', None)\n"
        "        if tree is not None:\n"
        "            children.append((node.name, tree.name, tree.library is None))\n"
        "            kept = socket_values(node)\n"
        "            if kept:\n"
        "                values[node.name] = kept\n"
        "        for sock in node.inputs:\n"
        "            if not getattr(sock, 'is_multi_input', False):\n"
        "                continue\n"
        "            into = sorted(\n"
        "                (l for l in ng.links if l.to_socket == sock),\n"
        "                key=lambda l: l.multi_input_sort_id,\n"
        "            )\n"
        "            if into:\n"
        "                multi[(node.name, sock.identifier)] = [\n"
        "                    (l.from_node.name, l.from_socket.identifier) for l in into\n"
        "                ]\n"
        "    for link in ng.links:\n"
        "        if link.to_node.type == 'VIEWER':\n"
        "            continue\n"
        "        wiring.append((\n"
        "            link.from_node.name, link.from_socket.identifier,\n"
        "            link.to_node.name, link.to_socket.identifier,\n"
        "        ))\n"
        "    return children, values, wiring, multi\n"
        "def store():\n"
        "    bpy.ops.wm.open_mainfile(filepath=source)\n"
        "    pushed = bpy.data.node_groups.get(name)\n"
        "    if pushed is None or pushed.library is not None:\n"
        "        print('[ERROR]', name, 'is not stored in', source)\n"
        "        return False\n"
        "    children, values, wiring, multi = collect(pushed)\n"
        "    if os.path.isfile(lib):\n"
        "        bpy.ops.wm.open_mainfile(filepath=lib)\n"
        "    else:\n"
        "        bpy.ops.wm.read_factory_settings(use_empty=True)\n"
        "    taken = {ng.name: ng for ng in bpy.data.node_groups}\n"
        "    existing = taken.get(name)\n"
        # A group the library links from the file being pushed is that same
        # group: the append replaces the link. Any other origin is refused.
        "    here = os.path.normcase(os.path.normpath(source))\n"
        "    adopted_libs = set()\n"
        "    if existing is not None and existing.library is not None:\n"
        "        origin = os.path.normcase(\n"
        "            os.path.normpath(bpy.path.abspath(existing.library.filepath))\n"
        "        )\n"
        "        if origin != here:\n"
        "            print('[ERROR]', lib, 'links', name, 'from', existing.library.filepath)\n"
        "            print('[ERROR] pushing it would store a second copy: nothing was written')\n"
        "            return False\n"
        "        adopted_libs.add(existing.library)\n"
        "    elif existing is not None and not overwrite:\n"
        "        print('[ERROR]', lib, 'already stores', name)\n"
        "        print('[ERROR] tick Overwrite to replace it, then push again')\n"
        "        print('[ERROR] nothing was written')\n"
        "        return False\n"
        "    local_before = {ng.name for ng in bpy.data.node_groups if ng.library is None}\n"
        # data_to is filled in place, so hand it a copy: the name stays a name.
        "    with bpy.data.libraries.load(source, link=False, relative=True) as (_, data_to):\n"
        "        data_to.node_groups = [name]\n"
        "    kept = data_to.node_groups[0]\n"
        "    if kept is None:\n"
        "        print('[ERROR]', name, 'is not stored in', source)\n"
        "        return False\n"
        # An append copies dependencies still local in the source; a copy of a
        # stored group merges back onto it, and any other copy aborts the push.
        "    copied = [\n"
        "        ng for ng in bpy.data.node_groups\n"
        "        if ng.library is None and ng is not kept and ng.name not in local_before\n"
        "    ]\n"
        # A copy arrives with a suffixed name: the name continues the original.
        "    def original(ng):\n"
        "        for candidate in (ng.name, re.sub(r'\\.\\d+$', '', ng.name)):\n"
        "            if candidate in taken:\n"
        "                return taken[candidate]\n"
        "        return None\n"
        "    dragged = [ng.name for ng in copied if original(ng) is None]\n"
        "    if dragged:\n"
        "        print('[ERROR] appending', name, 'made', dragged, 'local in', lib)\n"
        "        print('[ERROR] push those groups first: nothing was written')\n"
        "        return False\n"
        "    for stray in copied:\n"
        "        stray.user_remap(original(stray))\n"
        "        bpy.data.node_groups.remove(stray)\n"
        # A child that was a link into this library arrives dropped, because a
        # file cannot link a datablock from itself, and the pushed file cannot
        # give it back; any other child returns by name, here or elsewhere.
        "    lost = []\n"
        "    rebuilt = []\n"
        "    for node_name, child_name, was_local in children:\n"
        "        if was_local:\n"
        "            lost.append((node_name, child_name, 'stored in the file being pushed'))\n"
        "            continue\n"
        "        node = kept.nodes.get(node_name)\n"
        "        if node is None or getattr(node, 'node_tree', None) is not None:\n"
        "            continue\n"
        "        child = bpy.data.node_groups.get(child_name)\n"
        "        if child is None or child == kept:\n"
        "            lost.append((node_name, child_name, 'not stored here'))\n"
        "            continue\n"
        "        node.node_tree = child\n"
        "        rebuilt.append(node_name)\n"
        "    if lost:\n"
        "        for node_name, child_name, why in lost:\n"
        "            print('[ERROR]', name, '.', node_name, 'lost the group it used:', child_name, why)\n"
        "        print('[ERROR] nothing was written: push that group first')\n"
        "        return False\n"
        # Assigning the tree reset every input; values return by identifier.
        "    unwritten = []\n"
        "    for node_name in rebuilt:\n"
        "        node = kept.nodes.get(node_name)\n"
        "        for identifier, value in values.get(node_name, {}).items():\n"
        "            if node is None:\n"
        "                unwritten.append((node_name, identifier, 'the node is gone'))\n"
        "                continue\n"
        "            sock = next((s for s in node.inputs if s.identifier == identifier), None)\n"
        "            if sock is None:\n"
        "                unwritten.append((node_name, identifier, 'the socket is gone'))\n"
        "                continue\n"
        "            try:\n"
        "                sock.default_value = value\n"
        "            except (TypeError, ValueError) as e:\n"
        "                unwritten.append((node_name, identifier, e))\n"
        "    if unwritten:\n"
        "        for node_name, identifier, why in unwritten:\n"
        "            print('[ERROR]', name, '.', node_name, '.', identifier, 'lost its value:', why)\n"
        "        print('[ERROR] nothing was written: the push cannot restore those values')\n"
        "        return False\n"
        # Noodles come back by identifier; survivors are not made twice.
        "    unwired = []\n"
        "    for from_node, from_socket, to_node, to_socket in wiring:\n"
        "        tail = kept.nodes.get(from_node)\n"
        "        head = kept.nodes.get(to_node)\n"
        "        out = next((s for s in tail.outputs if s.identifier == from_socket), None) if tail else None\n"
        "        into = next((s for s in head.inputs if s.identifier == to_socket), None) if head else None\n"
        "        if out is None or into is None:\n"
        "            unwired.append((from_node + '.' + from_socket, to_node + '.' + to_socket))\n"
        "            continue\n"
        "        if any(l.from_socket == out and l.to_socket == into for l in kept.links):\n"
        "            continue\n"
        "        kept.links.new(out, into)\n"
        "    if unwired:\n"
        "        for tail, head in unwired:\n"
        "            print('[ERROR]', name, ': cannot reconnect', tail, 'to', head)\n"
        "        print('[ERROR] nothing was written: the push cannot rebuild those noodles')\n"
        "        return False\n"
        # A link's id is read-only: the socket is refilled in recorded order.
        "    unordered = []\n"
        "    for (node_name, identifier), wanted in multi.items():\n"
        "        head = kept.nodes.get(node_name)\n"
        "        into = next((s for s in head.inputs if s.identifier == identifier), None) if head else None\n"
        "        if into is None:\n"
        "            unordered.append(node_name + '.' + identifier)\n"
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
        "                unordered.append(from_node + '.' + from_socket)\n"
        "                break\n"
        "            tails.append(out)\n"
        "        if len(tails) < len(wanted):\n"
        "            continue\n"
        "        for link in [l for l in kept.links if l.to_socket == into]:\n"
        "            kept.links.remove(link)\n"
        "        for out in tails:\n"
        "            kept.links.new(out, into)\n"
        "    if unordered:\n"
        "        for where in unordered:\n"
        "            print('[ERROR]', name, ': cannot restore the order of the links into', where)\n"
        "        print('[ERROR] nothing was written: the push cannot rebuild those groups')\n"
        "        return False\n"
        # Users move to the copy while it lives: it then takes the name back.
        "    if existing is not None:\n"
        "        existing.user_remap(kept)\n"
        "        bpy.data.node_groups.remove(existing)\n"
        "        existing = None\n"
        "    kept.name = name\n"
        "    kept.use_fake_user = True\n"
        # A stale Library datablock leaves the library looking dependent on it.
        "    for library in adopted_libs:\n"
        "        if not library.users:\n"
        "            bpy.data.libraries.remove(library)\n"
        "    bpy.data.orphans_purge(do_recursive=True)\n"
        "    bpy.ops.wm.save_as_mainfile(filepath=lib, check_existing=False)\n"
        "    print('[Stored]', name, '->', lib)\n"
        "    return True\n"
        "def handover():\n"
        "    bpy.ops.wm.open_mainfile(filepath=source)\n"
        "    local = bpy.data.node_groups.get(name)\n"
        "    if local is None or local.library is not None:\n"
        "        print('[Nothing]', source, 'does not store', name)\n"
        "        return True\n"
        # The name is freed first: a taken name makes Blender suffix the link.
        "    local.name = name + '.myn_pushed'\n"
        "    with bpy.data.libraries.load(lib, link=True, relative=True) as (_, data_to):\n"
        "        data_to.node_groups = [name]\n"
        "    linked = data_to.node_groups[0]\n"
        "    if linked is None:\n"
        "        print('[ERROR] could not link', name, 'from', lib)\n"
        "        return False\n"
        "    local.user_remap(linked)\n"
        "    local.use_fake_user = False\n"
        "    bpy.data.node_groups.remove(local)\n"
        "    bpy.data.orphans_purge(do_recursive=True)\n"
        "    bpy.ops.wm.save_mainfile(filepath=source)\n"
        "    print('[Pushed]', name, 'out of', source)\n"
        "    return True\n"
        "try:\n"
        "    print('[pushed]', bool(store() and handover()))\n"
        "except Exception as e:\n"
        "    print('[ERROR] push failed: %s' % e)\n"
        # The runner only relays the lines it can recognise, so the traceback is
        # marked like the rest: the operator sends the user to the console.
        "    for line in traceback.format_exc().splitlines():\n"
        "        print('[ERROR]', line)\n"
        "    print('[pushed] False')\n"
    )


def push_ng_to_lib(ng_name: str, overwrite: bool = False) -> bool:
    """Store a group this file keeps locally in the node library.

    The group leaves this file, which links it back from the library. A group
    not stored here is refused: linking it from another file gives it a second
    home. A group node pointing at no group, or at a child still local to this
    file, is refused before anything is written: the append would copy that
    child; push the child first, or run the migration.

    `overwrite` replaces the datablock the library stores under this name, its
    users following the copy; without it such a clash is refused.
    """
    # Imported here because __init__ imports this module before it defines them.
    from . import (
        RED,
        RESET,
        _file_index,
        _script_succeeded,
        referencing_files,
        remap_in_followers,
    )

    pushed = bpy.data.node_groups.get(ng_name)
    if pushed is None:
        return False
    if pushed.library is not None:
        print(
            f"{RED}[Push] {ng_name} is linked from {pushed.library.filepath}, "
            f"not stored in this file: nothing to push{RESET}"
        )
        return False

    source = Path(bpy.data.filepath).resolve() if bpy.data.filepath else None
    lib = lib_file_path().resolve()
    if source is None:
        print(f"{RED}[Push] save the file first: nothing knows where it lives{RESET}")
        return False
    if source == lib:
        print(f"{RED}[Push] {lib.name} is the node library itself{RESET}")
        return False

    # The pushed group keeps using whatever its group nodes point at; a child
    # stored here would be copied into the library instead of staying here.
    for node_name, child in local_children(pushed):
        if child is None:
            print(f"{RED}[Push] {ng_name}: '{node_name}' points at no group{RESET}")
            return False
        if child.library is None:
            print(
                f"{RED}[Push] {ng_name}: '{node_name}' uses '{child.name}', "
                f"which is stored in this file: push it first{RESET}"
            )
            return False

    # A name the library already stores is what `overwrite` is about; the script
    # checks the same thing, this only spares the user a Blender startup.
    if lib.is_file():
        try:
            stored, _ = _file_index(lib)
        except Exception:
            stored = set()
        if ng_name in stored and not overwrite:
            print(
                f"{RED}[Push] {lib.name} already stores {ng_name}: tick Overwrite "
                f"to replace it{RESET}"
            )
            return False

    # Read before the push: a link into the group no longer names its groups.
    followers = referencing_files(ng_name)

    if not _script_succeeded(
        _push_script(source, lib, ng_name, overwrite), PUSHED
    ):
        return False

    # The files that linked the group from this one follow it to the library.
    remap_in_followers(lib, ng_name, source, files=followers)
    return True


# ─────────────────────────── OPERATOR ────────────────────────────────────── #


def _skip(why: str) -> None:
    """Report a call with nothing to push: a warning on the console, not an error.

    The modifier tab hands the call to any modifier, so a wrong one is skipped.
    """
    from . import BLUE, RESET

    print(f"{BLUE}[Push] skipped: {why}{RESET}")


def modifier_group(context) -> bpy.types.NodeTree | None:
    """The group the object's active modifier drives, or None.

    This is the modifier tab's answer to the node editor's active group node;
    anything else is skipped, not refused. A ``NODES`` modifier accepts any
    tree, a shader tree included, so the tree says whether this is geometry.
    """
    obj = context.object
    if obj is None:
        _skip("no active object")
        return None
    modifier = obj.modifiers.active
    if modifier is None:
        _skip(f"{obj.name} has no active modifier")
        return None
    if modifier.type != "NODES":
        _skip(f"'{modifier.name}' is not a Geometry Nodes modifier")
        return None
    ng = modifier.node_group
    if ng is None:
        _skip(f"'{modifier.name}' drives no node group")
        return None
    if ng.type != "GEOMETRY":
        _skip(f"'{modifier.name}' drives '{ng.name}', a {ng.type.lower()} tree")
        return None
    return ng


class MYN_OT_push_node_group(bpy.types.Operator):
    bl_idname = "node.myn_push_node_group"
    bl_label = "MYN - Push Node Group to Lib"
    bl_description = (
        "Store the group selected in the node editor, or the one the active "
        "modifier drives, in the node library file, replacing the group it "
        "already stores under that name when asked, and link it back from there"
    )
    bl_options = {"REGISTER"}

    overwrite: bpy.props.BoolProperty(
        name="Overwrite",
        description=(
            "Replace the group the library already stores under this name; the "
            "library's own groups that used it follow the copy"
        ),
        default=False,
    )

    # Filled by invoke so the dialog can say what it is about to do. Plain
    # attributes: nothing here belongs in a .blend or in the undo stack.
    ng = None
    note = ""

    @classmethod
    def poll(cls, context):
        if context.area is None or not bpy.data.filepath:
            return False
        if context.area.type == "NODE_EDITOR":
            return True
        # The modifier tab shows one modifier at a time and the operator takes
        # that modifier's group; the other tabs have no such modifier to read.
        return (
            context.area.type == "PROPERTIES"
            and context.space_data.context == "MODIFIER"
        )

    def _library_state(self) -> str:
        """What the library holds under the group's name, for the dialog."""
        lib = lib_file_path()
        if not lib.is_file():
            return f"{lib.name} does not exist yet: it is created here."
        from . import _file_index

        try:
            stored, _ = _file_index(lib)
        except Exception:
            return ""
        if self.ng.name in stored:
            return f"{lib.name} already stores '{self.ng.name}'."
        return ""

    def invoke(self, context, event):
        if context.area.type == "NODE_EDITOR":
            node = context.space_data.edit_tree.nodes.active
            if node is None or node.type != "GROUP" or node.node_tree is None:
                self.report({"ERROR"}, "Select a group node first")
                return {"CANCELLED"}
            self.ng = node.node_tree
        else:
            # Run from the modifier tab: the modifier on screen is the target.
            self.ng = modifier_group(context)
            if self.ng is None:
                return {"CANCELLED"}
        if self.ng.library is not None:
            self.report(
                {"ERROR"}, f"'{self.ng.name}' is not stored in this file"
            )
            return {"CANCELLED"}
        self.note = self._library_state()
        return context.window_manager.invoke_props_dialog(self)

    def draw(self, context):
        col = self.layout.column()
        col.label(text=f"Group: {self.ng.name}")
        col.label(text=f"From:  {Path(bpy.data.filepath).name}")
        col.label(text=f"To:    {lib_file_path().name}")
        if self.note:
            col.separator()
            col.label(text=self.note, icon="ERROR")
        col.separator()
        # Always drawn: a tick hidden until a refusal is one nobody finds.
        col.prop(self, "overwrite")
        col.separator()
        col.label(text="This file links the group back from the library.")

    def execute(self, context):
        from . import _set_cursor

        name = self.ng.name
        source = Path(bpy.data.filepath).resolve()

        _set_cursor("WAIT")
        try:
            # The push appends what is on disk in another process, so save
            # this session's work first or push another version than shown.
            bpy.ops.wm.save_mainfile()
            ok = push_ng_to_lib(name, overwrite=self.overwrite)
        finally:
            _set_cursor("DEFAULT")

        if not ok:
            self.report({"ERROR"}, "Push failed, see the console")
            return {"FINISHED"}

        # The source was rewritten from another process: the datablocks in
        # memory are the ones it just replaced, so reload rather than patch.
        bpy.ops.wm.open_mainfile(filepath=str(source))
        self.report({"INFO"}, f"'{name}' pushed to {lib_file_path().name}")
        return {"FINISHED"}


classes = [MYN_OT_push_node_group]


def register():
    for c in classes:
        bpy.utils.register_class(c)


def unregister():
    for c in classes[::-1]:
        bpy.utils.unregister_class(c)

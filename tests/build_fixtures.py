"""Build the .blend project the MoveYoNode test suite runs against.

The project is the shape the add-on is built for: one library file stores every
node group, and the other files link the groups they use from it.

    SP NodeLib.blend  BaseGroup, LeafGroup, MidGroup -> BaseGroup,
                      TopGroup -> MidGroup               (all stored here)
    SP Main.blend     LocalGroup -> links TopGroup from the library,
                      plus an object driven by that linked group

Those two are what ``build`` writes. ``build_transition`` writes the file the
single-library transition starts from, and ``build_user`` writes a file that
uses groups another file stores, which the callers that need a third file ask
for.

Run inside Blender:
    blender --background --factory-startup --python tests/build_fixtures.py -- <outdir>
"""

import sys
from pathlib import Path

import bpy


def _new_group(name: str) -> bpy.types.NodeTree:
    ng = bpy.data.node_groups.new(name, "GeometryNodeTree")
    ng.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    ng.use_fake_user = True
    return ng


def _add_group_node(parent: bpy.types.NodeTree, child: bpy.types.NodeTree, name: str):
    node = parent.nodes.new("GeometryNodeGroup")
    node.node_tree = child
    node.name = name
    return node


def _wire_group(parent: bpy.types.NodeTree, group_node):
    """Run the tree's geometry through the group node, in and out.

    Without a noodle a group node that loses its child is only invisible, and a
    transition that drops the wiring still looks right. Every group in the
    transition fixture is wired for that reason.
    """
    enter = parent.nodes.new("NodeGroupInput")
    leave = parent.nodes.new("NodeGroupOutput")
    parent.links.new(enter.outputs[0], group_node.inputs[0])
    parent.links.new(group_node.outputs[0], leave.inputs[0])
    return group_node


def _save(path: Path):
    bpy.ops.wm.save_as_mainfile(filepath=str(path))


def _link(path: Path, names: list[str]) -> list:
    with bpy.data.libraries.load(str(path), link=True, recursive=False) as (_, data_to):
        data_to.node_groups = names
    return data_to.node_groups


def _driven_object(name: str, node_group) -> bpy.types.Object:
    """An object whose Geometry Nodes modifier uses `node_group`."""
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], [], [(0, 1, 2, 3)])
    driven = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(driven)
    driven.modifiers.new("Geometry Nodes", "NODES").node_group = node_group
    return driven


def build(outdir: Path, prefix: str = "SP") -> dict:
    """Create the library and one project file that uses it."""
    outdir.mkdir(parents=True, exist_ok=True)
    lib = outdir / f"{prefix} NodeLib.blend"
    main = outdir / f"{prefix} Main.blend"

    # ── The library: every group, using each other in a chain ─────────────
    bpy.ops.wm.read_factory_settings(use_empty=True)
    base = _new_group("BaseGroup")
    _new_group("LeafGroup")
    mid = _new_group("MidGroup")
    _add_group_node(mid, base, "BaseGroupNode")
    top = _new_group("TopGroup")
    _add_group_node(top, mid, "MidGroupNode")
    _save(lib)

    # ── The file the sessions start from: stores one group, links the
    # library's, and uses the linked one from outside the node editor ─────
    bpy.ops.wm.read_factory_settings(use_empty=True)
    top_linked = _link(lib, ["TopGroup"])[0]
    local = _new_group("LocalGroup")
    _add_group_node(local, top_linked, "TopGroupNode")
    _driven_object("Driven", top_linked)
    _save(main)

    bpy.ops.wm.open_mainfile(filepath=str(main))
    return {"lib": lib, "main": main, "outdir": outdir}


def build_transition(outdir: Path, prefix: str = "SP") -> dict:
    """Build the pair of files the single-library transition starts from.

    ``<prefix> Main.blend`` stores three geometry groups that use each other in
    a chain, a shader group used by a material, one object driven by the top
    geometry group and one plain object. ``<prefix> NodeLib.blend`` does not
    exist yet: creating it is what the transition does.
    """
    outdir.mkdir(parents=True, exist_ok=True)
    main = outdir / f"{prefix} Main.blend"
    lib = outdir / f"{prefix} NodeLib.blend"

    bpy.ops.wm.read_factory_settings(use_empty=True)

    # A chain, so the groups have to reach the library in dependency order.
    # Each group node also holds a value, because handing a node its tree
    # rebuilds its sockets: a transition that drops and restores a child has to
    # put the values back, and only a value tells that apart.
    leaf = _new_group("LeafGroup")
    leaf.interface.new_socket(
        "Amount", in_out="INPUT", socket_type="NodeSocketFloat"
    )
    mid = _new_group("MidGroup")
    mid.interface.new_socket("Scale", in_out="INPUT", socket_type="NodeSocketFloat")
    leaf_node = _wire_group(mid, _add_group_node(mid, leaf, "LeafGroupNode"))
    leaf_node.inputs["Amount"].default_value = 7.25
    top = _new_group("TopGroup")
    mid_node = _wire_group(top, _add_group_node(top, mid, "MidGroupNode"))
    mid_node.inputs["Scale"].default_value = 2.5

    # A shader group, so the transition is not geometry-only.
    shader = bpy.data.node_groups.new("ShaderGroup", "ShaderNodeTree")
    shader.interface.new_socket("Color", in_out="OUTPUT", socket_type="NodeSocketColor")
    material = bpy.data.materials.new("Shader")
    material.node_tree.nodes.new("ShaderNodeGroup").node_tree = shader
    material.node_tree.nodes.new("ShaderNodeOutputMaterial")

    # Users of the groups that live outside the node editor.
    mesh = bpy.data.meshes.new("Quad")
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], [], [(0, 1, 2, 3)])
    driven = bpy.data.objects.new("Driven", mesh)
    bpy.context.scene.collection.objects.link(driven)
    driven.modifiers.new("Geometry Nodes", "NODES").node_group = top
    # An unsaved material takes its node group with it, so the mesh has to use it.
    mesh.materials.append(material)
    plain = bpy.data.objects.new("Plain", None)
    bpy.context.scene.collection.objects.link(plain)

    _save(main)
    return {"main": main, "lib": lib, "outdir": outdir}


def build_user(source: Path, names: list[str], prefix: str = "SP") -> Path:
    """Build the file that uses groups `source` stores, through it.

    ``<prefix> User.blend`` links `names` *from* `source` and uses them: an
    object driven by the geometry group and, when one of the names is a shader
    group, a material whose group node is that one. When `source` stops storing
    them, this file is the one that has to be repointed — its links would
    otherwise keep pointing at a file that no longer has them.

    `source` is reopened before returning, because the operation that follows
    converts the file the session has open. Leaving this one open would hide
    the very case the callers are about.
    """
    user = source.parent / f"{prefix} User.blend"

    bpy.ops.wm.read_factory_settings(use_empty=True)
    linked = _link(source, names)
    geometry = next(ng for ng in linked if ng.bl_idname == "GeometryNodeTree")
    shader = next((ng for ng in linked if ng.bl_idname == "ShaderNodeTree"), None)

    mesh = bpy.data.meshes.new("UserQuad")
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], [], [(0, 1, 2, 3)])
    driven = bpy.data.objects.new("UserDriven", mesh)
    bpy.context.scene.collection.objects.link(driven)
    driven.modifiers.new("Geometry Nodes", "NODES").node_group = geometry

    # An unsaved material takes its node group with it, so the mesh has to use it.
    if shader is not None:
        material = bpy.data.materials.new("UserShader")
        material.node_tree.nodes.new("ShaderNodeGroup").node_tree = shader
        material.node_tree.nodes.new("ShaderNodeOutputMaterial")
        mesh.materials.append(material)

    _save(user)
    bpy.ops.wm.open_mainfile(filepath=str(source))
    return user


def main():
    argv = sys.argv
    args = argv[argv.index("--") + 1 :] if "--" in argv else []
    outdir = Path(args[0]) if args else Path.cwd() / "fixtures"
    info = build(outdir)
    for key in ("lib", "main"):
        path = info[key]
        print(f"[FIXTURE] {key}: {path} exists={path.is_file()}")


if __name__ == "__main__":
    main()

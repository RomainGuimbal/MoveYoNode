"""Build a multi-level .blend hierarchy for the MoveYoNode test suite.

The hierarchy mirrors a real project:

    SP Level 0.blend   BaseGroup, LeafGroup          (primitives, no deps)
    SP Level 1.blend   MidGroup  -> links BaseGroup
    SP Level 2.blend   TopGroup  -> links MidGroup
    SP Level 3.blend   SceneGroup -> links TopGroup

Each level links from the level below, so a group can only be moved up once
everything it depends on has been moved first.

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


def build(outdir: Path, prefix: str = "SP", suffix: str = "Level") -> dict:
    """Create the level files and return a description of what was built."""
    outdir.mkdir(parents=True, exist_ok=True)
    paths = {lvl: outdir / f"{prefix} {suffix} {lvl}.blend" for lvl in range(4)}

    # ── Level 0: primitives, no dependencies ──────────────────────────────
    bpy.ops.wm.read_factory_settings(use_empty=True)
    _new_group("BaseGroup")
    _new_group("LeafGroup")
    _save(paths[0])

    # ── Level 1: links BaseGroup ──────────────────────────────────────────
    bpy.ops.wm.read_factory_settings(use_empty=True)
    base = _link(paths[0], ["BaseGroup"])[0]
    mid = _new_group("MidGroup")
    _add_group_node(mid, base, "BaseGroupNode")
    _save(paths[1])

    # ── Level 2: links MidGroup ───────────────────────────────────────────
    bpy.ops.wm.read_factory_settings(use_empty=True)
    mid_linked = _link(paths[1], ["MidGroup"])[0]
    top = _new_group("TopGroup")
    _add_group_node(top, mid_linked, "MidGroupNode")
    _save(paths[2])

    # ── Level 3: links TopGroup ───────────────────────────────────────────
    bpy.ops.wm.read_factory_settings(use_empty=True)
    top_linked = _link(paths[2], ["TopGroup"])[0]
    scene = _new_group("SceneGroup")
    _add_group_node(scene, top_linked, "TopGroupNode")
    _save(paths[3])

    return {"paths": paths, "outdir": outdir}


def build_transition(outdir: Path, prefix: str = "SP", suffix: str = "Level") -> dict:
    """Build the pair of files the single-library transition starts from.

    ``<prefix> Scene.blend`` stores three geometry groups that use each other in
    a chain, a shader group used by a material, one object driven by the top
    geometry group and one plain object. ``<prefix> NodeLib.blend`` does not
    exist yet: creating it is what the transition does.
    """
    outdir.mkdir(parents=True, exist_ok=True)
    scene = outdir / f"{prefix} Scene.blend"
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

    _save(scene)
    return {"scene": scene, "lib": lib, "outdir": outdir}


def build_follower(scene: Path, prefix: str = "SP") -> dict:
    """Build the file that uses the groups of the scene file, through it.

    ``<prefix> Follower.blend`` links TopGroup and ShaderGroup *from the scene*
    and uses them: an object driven by the linked TopGroup and a material whose
    group node is the linked ShaderGroup. Converting the scene moves both groups
    into the library, so this file is the one that has to be repointed — its
    links would otherwise keep pointing at a file that no longer stores them.

    The scene is reopened before returning, because the migration never rewrites
    the file the session has open (that one it converts itself). Leaving the
    follower open would hide the very case the tests are about.
    """
    follower = scene.parent / f"{prefix} Follower.blend"

    bpy.ops.wm.read_factory_settings(use_empty=True)
    top, shader = _link(scene, ["TopGroup", "ShaderGroup"])

    mesh = bpy.data.meshes.new("FollowerQuad")
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], [], [(0, 1, 2, 3)])
    driven = bpy.data.objects.new("FollowerDriven", mesh)
    bpy.context.scene.collection.objects.link(driven)
    driven.modifiers.new("Geometry Nodes", "NODES").node_group = top

    # An unsaved material takes its node group with it, so the mesh has to use it.
    material = bpy.data.materials.new("FollowerShader")
    material.node_tree.nodes.new("ShaderNodeGroup").node_tree = shader
    material.node_tree.nodes.new("ShaderNodeOutputMaterial")
    mesh.materials.append(material)

    _save(follower)
    bpy.ops.wm.open_mainfile(filepath=str(scene))
    return {"scene": scene, "follower": follower, "outdir": scene.parent}


def main():
    argv = sys.argv
    args = argv[argv.index("--") + 1 :] if "--" in argv else []
    outdir = Path(args[0]) if args else Path.cwd() / "fixtures"
    info = build(outdir)
    for lvl, path in info["paths"].items():
        print(f"[FIXTURE] level {lvl}: {path} exists={path.is_file()}")


if __name__ == "__main__":
    main()

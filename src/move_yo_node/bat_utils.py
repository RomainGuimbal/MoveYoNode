from pathlib import Path

# ---------------------------------------------------------------------------
# Low-level BAT helpers
# ---------------------------------------------------------------------------

def safe_get(block, path, default=None):
    """Read a field from a BAT BlendFileBlock without raising on missing fields."""
    try:
        return block.get(path, default)
    except Exception:
        return default


def safe_pointer(block, path):
    """Dereference a pointer without raising."""
    try:
        return block.get_pointer(path, None)
    except Exception:
        return None


def decode(value):
    if value is None:
        return None
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return str(value)


def strip_id_code(name):
    """Drop the two-letter ID code Blender prefixes to every datablock name."""
    if name and name.startswith("NT"):
        return name[2:]
    return name


def local_node_group_name(block):
    """Name of a local bNodeTree / NT block, without the 'NT' ID code prefix."""
    raw = safe_get(block, b"id_name")
    if not raw:
        raw = safe_get(block, (b"id", b"name"))
    return strip_id_code(decode(raw))


def library_filepath(parent, name):
    """
    Absolute path of a library reference, resolved against the linking file.

    Blender writes the path either relative to the .blend ("//SP Level 0.blend")
    or absolute; the relative form is what keeps a project folder working after
    it is moved, so both have to be honoured.
    """
    try:
        if name.startswith("//"):
            return str((Path(parent) / name[2:]).resolve())

        p = Path(name)
        if not p.is_absolute():
            p = (Path(parent) / p).resolve()
        return str(p)
    except Exception:
        return name


def library_path(block):
    """
    Return the source library path for a linked datablock, or None if local.

    bNodeTree has no top-level 'lib' field; the library pointer lives in the
    embedded ID struct, so it must be read as (b"id", b"lib").
    """
    lib = safe_pointer(block, (b"id", b"lib"))
    if lib is None:
        return None

    lib_name = decode(safe_get(lib, b"name"))
    if not lib_name:
        return "<library block without filepath>"

    return library_filepath(block.bfile.filepath.parent, lib_name)


def node_groups_in_blend(bfile):
    """
    Collect all node group datablocks in one .blend file.

    Returns a list of dicts:
        name, linked, library

    Linked node groups are not stored as NT blocks in the referencing file, so
    the libraries they come from are reported separately under the name of the
    library file. Callers that need "does this file reference group X" should
    check the library list rather than expecting an NT block.
    """
    infos = []

    for block in bfile.find_blocks_from_code(b"NT"):
        name = local_node_group_name(block)
        if not name:
            continue

        lib = library_path(block)
        infos.append(
            {
                "name": name,
                "linked": bool(lib),
                "library": lib,
            }
        )

    seen = set()
    unique = []
    for info in infos:
        key = (info["name"], info["linked"], info["library"])
        if key in seen:
            continue
        seen.add(key)
        unique.append(info)

    return unique


def libraries_in_blend(bfile):
    """Paths of every library a .blend file links from."""
    paths = []
    for block in bfile.find_blocks_from_code(b"LI"):
        name = decode(safe_get(block, b"name"))
        if not name:
            continue
        paths.append(library_filepath(bfile.filepath.parent, name))
    return paths
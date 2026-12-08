from pathlib import Path

# Low-level BAT helpers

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
    """Absolute path of a library reference, resolved against the linking file:
    Blender writes it relative ("//NodeLib.blend") or absolute, and both
    forms have to be honoured, as a project folder must survive being moved.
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
    """Source library path of a linked datablock, or None if it is local;
    bNodeTree has no top-level 'lib'; the pointer sits in (b"id", b"lib").
    """
    lib = safe_pointer(block, (b"id", b"lib"))
    if lib is None:
        return None

    lib_name = decode(safe_get(lib, b"name"))
    if not lib_name:
        return "<library block without filepath>"

    return library_filepath(block.bfile.filepath.parent, lib_name)


def node_groups_in_blend(bfile):
    """Collect every node group datablock of one .blend as name/linked/library
    dicts; a linked group leaves no NT block in the file that links it.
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


def used_datablocks_in_blend(bfile):
    """Names of the linked datablocks a .blend file points at.

    A linked datablock is stored in its library, so the file holds no block of
    its own for it: only an ID block naming it, written once per datablock the
    file uses directly. That block is the one place the file says which groups
    of the library it uses, as opposed to merely linking it.
    """
    names = set()
    for block in bfile.find_blocks_from_code(b"ID"):
        name = decode(safe_get(block, b"name") or safe_get(block, (b"id", b"name")))
        if name:
            names.add(strip_id_code(name))
    return names
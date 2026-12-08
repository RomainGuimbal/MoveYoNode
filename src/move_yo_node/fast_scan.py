"""Read a .blend's node groups, libraries and linked datablocks without BAT's
temporary copy, in one pass; unrecognised input returns None, never an empty
result.
"""

import gzip
import hashlib
import struct
from pathlib import Path

from . import bat_utils

# Blender 4.2 and later write zstd, older files gzip, the rest plain .blend.
_ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"
_GZIP_MAGIC = b"\x1f\x8b"
_FILE_MAGIC = b"BLENDER"

# Large pieces keep the loop count low without holding the whole file.
_CHUNK = 1 << 20

# One layout per distinct DNA, shared by every file of that Blender build.
_layouts: dict[tuple, "_Layout"] = {}

# Files reported unreadable, so a broken .blend warns once per session.
_reported: set[Path] = set()


class _Unreadable(Exception):
    """This file needs BAT: the bytes do not look like a .blend we can walk."""


class _Layout:
    """One Blender build's DNA structs, with the offsets read from them."""

    def __init__(self, structs, pointer_size: int, endian: bytes):
        self.structs = structs
        self.pointer_size = pointer_size
        # struct prefixes are bytes; int.from_bytes wants the same order spelled out
        byteorder = endian.decode() if isinstance(endian, bytes) else endian
        self.endian = "little" if byteorder == "<" else "big"
        self._fields: dict[tuple, tuple[int, int, bool]] = {}

    def _field(self, sdna_index: int, path) -> tuple[int, int, bool]:
        """(offset, size, is pointer) of a field, relative to the block payload."""
        key = (sdna_index, path)
        if key in self._fields:
            return self._fields[key]
        try:
            struct_ = self.structs[sdna_index]
            field, offset = struct_.field_from_path(self.pointer_size, path)
        except (AttributeError, IndexError, KeyError, TypeError) as exc:
            raise _Unreadable(f"no {path!r} field in struct {sdna_index}: {exc}")
        found = (offset, field.size, field.name.is_pointer)
        self._fields[key] = found
        return found

    def _text(self, sdna_index: int, payload: bytes, path) -> str:
        offset, size, _ = self._field(sdna_index, path)
        if offset + size > len(payload):
            raise _Unreadable("block shorter than the struct it holds")
        return bat_utils.decode(payload[offset:offset + size].split(b"\0", 1)[0])

    def group_name(self, sdna_index: int, payload: bytes) -> str:
        """Name of the tree an NT block holds, without Blender's ID code."""
        return bat_utils.strip_id_code(self._text(sdna_index, payload, (b"id", b"name")))

    def is_linked(self, sdna_index: int, payload: bytes) -> bool:
        """True when the tree is a link rather than a tree stored in this file."""
        offset, size, is_pointer = self._field(sdna_index, (b"id", b"lib"))
        if not is_pointer:
            raise _Unreadable("'lib' is not a pointer")
        if offset + size > len(payload):
            raise _Unreadable("block shorter than the struct it holds")
        return int.from_bytes(payload[offset:offset + size], self.endian) != 0

    def library_name(self, sdna_index: int, payload: bytes) -> str:
        """Path an LI block links from, as Blender wrote it in the file."""
        for path in (b"name", (b"id", b"name")):
            try:
                return self._text(sdna_index, payload, path)
            except _Unreadable:
                continue
        raise _Unreadable("no name field on a library block")

    def used_name(self, sdna_index: int, payload: bytes) -> str:
        """Name of a linked datablock the file points at, without its ID code."""
        for path in (b"name", (b"id", b"name")):
            try:
                return bat_utils.strip_id_code(self._text(sdna_index, payload, path))
            except _Unreadable:
                continue
        raise _Unreadable("no name field on an ID block")


def read_summary(path) -> tuple[set[str], set[Path], set[str]] | None:
    """What one .blend stores, which libraries it links, and which datablocks of
    those libraries it uses, or None when this module cannot read the file and
    the caller must read it with BAT.
    """
    path = Path(path)
    try:
        return _scan(path)
    except _Unreadable:
        return None
    except Exception as exc:
        # A half-written or exotic file, not a reason to stop: BAT gets it.
        if path not in _reported:
            _reported.add(path)
            print(f"[scan] {path.name}: {exc!r}; reading it with BAT instead")
        return None


def _scan(path: Path) -> tuple[set[str], set[Path], set[str]]:
    """Walk one file once and read the blocks the index needs."""
    dna = None
    groups = []  # (struct index, payload) of every NT block
    libraries = []  # (struct index, payload) of every LI block
    used = []  # (struct index, payload) of every ID block

    with open(path, "rb") as raw:
        stream = _stream(raw)
        pointer_size, endian, format_one = _file_header(stream)
        header, order = _block_header(pointer_size, endian, format_one)
        while True:
            fields = header.unpack(_read_exact(stream, header.size))
            # Two-letter codes are NUL-padded to four bytes in this format.
            code = fields[order[0]].split(b"\0", 1)[0]
            size = fields[order[2]]
            if code == b"ENDB":
                break
            if code == b"DNA1":
                dna = _read_exact(stream, size)
            elif code == b"NT":
                groups.append((fields[order[1]], _read_exact(stream, size)))
            elif code == b"LI":
                libraries.append((fields[order[1]], _read_exact(stream, size)))
            elif code == b"ID":
                used.append((fields[order[1]], _read_exact(stream, size)))
            else:
                _skip_exact(stream, size)

    if dna is None:
        raise _Unreadable("no DNA1 block")
    if not groups and not libraries and not used:
        return set(), set(), set()

    layout = _layout(path, dna, pointer_size, endian)

    stored = set()
    for sdna_index, payload in groups:
        if layout.is_linked(sdna_index, payload):
            continue
        name = layout.group_name(sdna_index, payload)
        if name:
            stored.add(name)

    linked = set()
    for sdna_index, payload in libraries:
        name = layout.library_name(sdna_index, payload)
        if name:
            linked.add(Path(bat_utils.library_filepath(path.parent, name)))

    # Blender stores a linked datablock in its library, not here: what the file
    # holds is one ID block naming each datablock of that library it points at.
    in_use = set()
    for sdna_index, payload in used:
        name = layout.used_name(sdna_index, payload)
        if name:
            in_use.add(name)
    return stored, linked, in_use


def _layout(path: Path, dna: bytes, pointer_size: int, endian: bytes) -> _Layout:
    """The layout for this DNA, parsed by BAT the first time it is seen."""
    key = (pointer_size, endian, hashlib.blake2b(dna, digest_size=16).digest())
    layout = _layouts.get(key)
    if layout is not None:
        return layout

    from blender_asset_tracer.blendfile import open_cached

    with open_cached(path) as bfile:
        structs = list(bfile.structs)
    if not structs:
        raise _Unreadable("BAT found no DNA structs")

    layout = _Layout(structs, pointer_size, endian)
    _layouts[key] = layout
    return layout


def _stream(raw):
    """Wrap an open file in the decompressor its first bytes ask for."""
    start = raw.read(17)
    raw.seek(0)
    if start.startswith(_ZSTD_MAGIC):
        import zstandard

        # A .blend holds several frames; stop at the first and lose the rest.
        return zstandard.ZstdDecompressor().stream_reader(raw, read_across_frames=True)
    if start.startswith(_GZIP_MAGIC):
        return gzip.GzipFile(fileobj=raw)
    return raw


def _file_header(stream) -> tuple[int, bytes, bool]:
    """(pointer size, endianness, has the 17-byte header) of this file."""
    start = _read_exact(stream, 12)
    if start[:7] != _FILE_MAGIC:
        raise _Unreadable(f"not a .blend file: {start[:7]!r}")

    marker = start[7:8]
    if marker in (b"_", b"-"):
        # Legacy header: pointer size and endianness, then three version digits.
        endian = b"<" if start[8:9] == b"v" else b">"
        return (4 if marker == b"_" else 8), endian, False

    if start[7:12] != b"17-01":
        raise _Unreadable(f"unknown file header {start[7:12]!r}")
    endian = b"<" if _read_exact(stream, 1) == b"v" else b">"
    _read_exact(stream, 4)  # Blender version, not needed here
    return 8, endian, True


def _block_header(pointer_size: int, endian: bytes, format_one: bool):
    """Struct of one block header and where code/sdna/size/count sit in it: the
    formats differ in field order, so a wrong slot drifts into garbage later.
    """
    if format_one:
        return struct.Struct(endian + b"4siQqq"), (0, 1, 3, 4)
    if pointer_size == 4:
        return struct.Struct(endian + b"4siIii"), (0, 3, 1, 4)
    return struct.Struct(endian + b"4siQii"), (0, 3, 1, 4)


def _read_exact(stream, size: int) -> bytes:
    """Read exactly `size` bytes: a short read means a broken file."""
    pieces = []
    while size:
        piece = stream.read(min(size, _CHUNK))
        if not piece:
            raise _Unreadable("unexpected end of file")
        pieces.append(piece)
        size -= len(piece)
    return b"".join(pieces)


def _skip_exact(stream, size: int) -> None:
    """Discard `size` bytes, read rather than seeked past: seeking a compressed
    stream forward would decompress it from the start.
    """
    while size:
        piece = stream.read(min(size, _CHUNK))
        if not piece:
            raise _Unreadable("unexpected end of file")
        size -= len(piece)

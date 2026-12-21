"""Reader/writer for the JUCE ``ValueTree`` binary stream format.

What it is
----------
OpenStudio stores each NAM Rack library preset (``%APPDATA%\\OpenStudio\\Presets\\
OpenStudio_NAM_Rack\\<name>.ospreset``) as the raw output of JUCE's
``ValueTree::writeToStream``. It is *not* JSON. The root tree type is
``OpenStudioNAMRack`` (see OpenStudio ``Source/BuiltInEffects2.cpp``,
``OpenStudioNAMRack::getStateInformation``).

How it works (JUCE 9.0.1, the version OpenStudio pins)
------------------------------------------------------
``ValueTree``::

    writeString(type)                    UTF-8 bytes + NUL
    writeCompressedInt(numProperties)
    for each property: writeString(name); var::writeToStream(value)
    writeCompressedInt(numChildren)
    for each child: <ValueTree recursively>

``writeCompressedInt(v)``: one header byte holding the number of
little-endian magnitude bytes that follow (bit 0x80 set when negative),
then those bytes. Zero is the single byte ``0x00``.

``var::writeToStream``: ``writeCompressedInt(size)`` followed by ``size``
bytes, the first of which is a type marker:

====  ==========  =====================================
 1    int         int32 little-endian (size 5)
 2    bool true   (size 1)
 3    bool false  (size 1)
 4    double      float64 little-endian (size 9)
 5    string      UTF-8 bytes + NUL (size len+2)
 6    int64       int64 little-endian (size 9)
 7    array       compressedInt(count) + vars
 8    binary      raw bytes
 9    undefined   (size 1)
====  ==========  =====================================

A void var is written as size ``0``.

This module round-trips byte-for-byte: property order, int vs int64 vs
double types, and unknown markers are all preserved so that a preset can be
edited without disturbing fields we do not understand.
"""
from __future__ import annotations

import io
import struct
from dataclasses import dataclass, field
from typing import Any, BinaryIO

__all__ = [
    "ValueTree",
    "JuceInt64",
    "JuceUndefined",
    "UnknownVar",
    "ValueTreeError",
    "read_value_tree",
    "write_value_tree",
]

MARKER_INT = 1
MARKER_BOOL_TRUE = 2
MARKER_BOOL_FALSE = 3
MARKER_DOUBLE = 4
MARKER_STRING = 5
MARKER_INT64 = 6
MARKER_ARRAY = 7
MARKER_BINARY = 8
MARKER_UNDEFINED = 9

# Guards against hostile or corrupt files. OpenStudio itself rejects EQ
# presets larger than 4 MB; a NAM Rack preset is a few kilobytes.
MAX_PAYLOAD_BYTES = 8 * 1024 * 1024
MAX_DEPTH = 64


class ValueTreeError(ValueError):
    """Raised when bytes are not a well-formed JUCE ValueTree stream."""


class JuceInt64(int):
    """An ``int`` that must be written back with the int64 marker."""


class _UndefinedType:
    _instance: "_UndefinedType | None" = None

    def __new__(cls) -> "_UndefinedType":
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __repr__(self) -> str:
        return "JuceUndefined"


JuceUndefined = _UndefinedType()


@dataclass(frozen=True)
class UnknownVar:
    """A var with a marker this module does not know; kept verbatim."""

    marker: int
    data: bytes


@dataclass
class ValueTree:
    """In-memory ValueTree. ``properties`` keeps insertion order."""

    type: str
    properties: dict[str, Any] = field(default_factory=dict)
    children: list["ValueTree"] = field(default_factory=list)

    def get(self, name: str, default: Any = None) -> Any:
        return self.properties.get(name, default)

    def set(self, name: str, value: Any) -> None:
        """Set a property, keeping its position (and numeric type) if present."""
        if name in self.properties:
            old = self.properties[name]
            if isinstance(old, float) and isinstance(value, (int, float)) and not isinstance(value, bool):
                value = float(value)
        self.properties[name] = value


# ---------------------------------------------------------------- reading
class _Reader:
    def __init__(self, data: bytes) -> None:
        self._s = io.BytesIO(data)
        self._n = len(data)

    def remaining(self) -> int:
        return self._n - self._s.tell()

    def read(self, count: int) -> bytes:
        if count < 0 or count > self.remaining():
            raise ValueTreeError("Unexpected end of ValueTree data")
        return self._s.read(count)

    def byte(self) -> int:
        return self.read(1)[0]

    def compressed_int(self) -> int:
        header = self.byte()
        if header == 0:
            return 0
        num_bytes = header & 0x7F
        if num_bytes > 4:
            raise ValueTreeError("Corrupt compressed int")
        raw = self.read(num_bytes) + b"\x00" * (4 - num_bytes)
        value = struct.unpack("<I", raw)[0]
        # JUCE casts to int; magnitudes above INT_MAX are not produced by it.
        if value > 0x7FFFFFFF:
            raise ValueTreeError("Compressed int out of range")
        return -value if header & 0x80 else value

    def string(self) -> str:
        buf = bytearray()
        while True:
            b = self.byte()
            if b == 0:
                break
            buf.append(b)
        return buf.decode("utf-8", errors="strict")


def _read_var(r: _Reader, depth: int) -> Any:
    size = r.compressed_int()
    if size <= 0:
        return None
    marker = r.byte()
    body = size - 1
    if marker == MARKER_INT:
        _expect(body, 4)
        return struct.unpack("<i", r.read(4))[0]
    if marker == MARKER_INT64:
        _expect(body, 8)
        return JuceInt64(struct.unpack("<q", r.read(8))[0])
    if marker == MARKER_BOOL_TRUE:
        _expect(body, 0)
        return True
    if marker == MARKER_BOOL_FALSE:
        _expect(body, 0)
        return False
    if marker == MARKER_DOUBLE:
        _expect(body, 8)
        return struct.unpack("<d", r.read(8))[0]
    if marker == MARKER_STRING:
        raw = r.read(body)
        if raw.endswith(b"\x00"):
            raw = raw[:-1]
        return raw.decode("utf-8")
    if marker == MARKER_BINARY:
        return bytes(r.read(body))
    if marker == MARKER_UNDEFINED:
        _expect(body, 0)
        return JuceUndefined
    if marker == MARKER_ARRAY:
        if depth > MAX_DEPTH:
            raise ValueTreeError("Array nesting too deep")
        start = r.remaining()
        count = r.compressed_int()
        if count < 0:
            raise ValueTreeError("Negative array length")
        items = [_read_var(r, depth + 1) for _ in range(count)]
        if start - r.remaining() != body:
            raise ValueTreeError("Array size does not match its contents")
        return items
    return UnknownVar(marker, r.read(body))


def _expect(actual: int, wanted: int) -> None:
    if actual != wanted:
        raise ValueTreeError(f"Unexpected var payload size {actual}, expected {wanted}")


def _read_tree(r: _Reader, depth: int) -> ValueTree | None:
    if depth > MAX_DEPTH:
        raise ValueTreeError("ValueTree nesting too deep")
    type_name = r.string()
    if not type_name:
        # JUCE writes an empty type followed by two zero counts for a null child.
        r.compressed_int()
        r.compressed_int()
        return None
    tree = ValueTree(type_name)
    num_props = r.compressed_int()
    if num_props < 0:
        raise ValueTreeError("Negative property count")
    for _ in range(num_props):
        name = r.string()
        if not name:
            raise ValueTreeError("Empty property name")
        tree.properties[name] = _read_var(r, depth)
    num_children = r.compressed_int()
    if num_children < 0:
        raise ValueTreeError("Negative child count")
    for _ in range(num_children):
        child = _read_tree(r, depth + 1)
        if child is not None:
            tree.children.append(child)
    return tree


def read_value_tree(data: bytes, *, allow_trailing: bool = False) -> ValueTree:
    """Parse ``data`` as a JUCE ValueTree. Raises :class:`ValueTreeError`."""
    if not data:
        raise ValueTreeError("Empty data")
    if len(data) > MAX_PAYLOAD_BYTES:
        raise ValueTreeError("ValueTree payload is too large")
    r = _Reader(data)
    try:
        tree = _read_tree(r, 0)
    except (UnicodeDecodeError, struct.error) as exc:
        raise ValueTreeError(str(exc)) from exc
    if tree is None:
        raise ValueTreeError("ValueTree has an empty type")
    if r.remaining() and not allow_trailing:
        raise ValueTreeError(f"{r.remaining()} unexpected trailing bytes")
    return tree


# ---------------------------------------------------------------- writing
def _compressed_int(value: int) -> bytes:
    magnitude = -value if value < 0 else value
    if magnitude > 0xFFFFFFFF:
        raise ValueTreeError("compressed int out of range")
    out = bytearray()
    while magnitude > 0:
        out.append(magnitude & 0xFF)
        magnitude >>= 8
    header = len(out) | (0x80 if value < 0 else 0)
    return bytes([header]) + bytes(out)


def _cstring(text: str) -> bytes:
    raw = text.encode("utf-8")
    if b"\x00" in raw:
        raise ValueTreeError("Strings may not contain NUL characters")
    return raw + b"\x00"


def _write_var(out: BinaryIO, value: Any) -> None:
    if value is None:
        out.write(_compressed_int(0))
    elif value is JuceUndefined:
        out.write(_compressed_int(1) + bytes([MARKER_UNDEFINED]))
    elif isinstance(value, bool):
        out.write(_compressed_int(1) + bytes([MARKER_BOOL_TRUE if value else MARKER_BOOL_FALSE]))
    elif isinstance(value, JuceInt64):
        out.write(_compressed_int(9) + bytes([MARKER_INT64]) + struct.pack("<q", int(value)))
    elif isinstance(value, int):
        if -(2**31) <= value < 2**31:
            out.write(_compressed_int(5) + bytes([MARKER_INT]) + struct.pack("<i", value))
        else:
            out.write(_compressed_int(9) + bytes([MARKER_INT64]) + struct.pack("<q", value))
    elif isinstance(value, float):
        out.write(_compressed_int(9) + bytes([MARKER_DOUBLE]) + struct.pack("<d", value))
    elif isinstance(value, str):
        raw = _cstring(value)
        out.write(_compressed_int(len(raw) + 1) + bytes([MARKER_STRING]) + raw)
    elif isinstance(value, (bytes, bytearray)):
        out.write(_compressed_int(len(value) + 1) + bytes([MARKER_BINARY]) + bytes(value))
    elif isinstance(value, list):
        buf = io.BytesIO()
        buf.write(_compressed_int(len(value)))
        for item in value:
            _write_var(buf, item)
        body = buf.getvalue()
        out.write(_compressed_int(len(body) + 1) + bytes([MARKER_ARRAY]) + body)
    elif isinstance(value, UnknownVar):
        out.write(_compressed_int(len(value.data) + 1) + bytes([value.marker]) + value.data)
    else:
        raise ValueTreeError(f"Unsupported property type {type(value).__name__}")


def _write_tree(out: BinaryIO, tree: ValueTree) -> None:
    out.write(_cstring(tree.type))
    out.write(_compressed_int(len(tree.properties)))
    for name, value in tree.properties.items():
        out.write(_cstring(name))
        _write_var(out, value)
    out.write(_compressed_int(len(tree.children)))
    for child in tree.children:
        _write_tree(out, child)


def write_value_tree(tree: ValueTree) -> bytes:
    """Serialize ``tree`` exactly as JUCE ``ValueTree::writeToStream`` would."""
    if not tree.type:
        raise ValueTreeError("ValueTree type must not be empty")
    buf = io.BytesIO()
    _write_tree(buf, tree)
    return buf.getvalue()

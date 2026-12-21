"""JUCE ``MemoryBlock`` base-64 text encoding (not RFC 4648 base64).

What it is
----------
OpenStudio's per-preset **Export** bundle stores the library file bytes in
``state.dataBase64`` using JUCE ``MemoryBlock::toBase64Encoding``. A real
OpenStudio 0.1.09 export on Windows (2026-12-11) looked like
``"17800.OAWYtMEc0QVZu4T..."``. OpenStudio rejected a bundle carrying standard
base64 there ("Preset data could not be imported").

How it works (JUCE juce_MemoryBlock.cpp)
----------------------------------------
Text is ``"<byte count>." + chars``. The bytes are read as one little-endian
bit string. Character ``i`` encodes bits ``[6i, 6i+6)`` using the alphabet
``".ABC...XYZabc...xyz0123456789+"``. There are ``ceil(8 * size / 6)`` characters.
"""
from __future__ import annotations

import re

ALPHABET = ".ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+"
_INDEX = {c: i for i, c in enumerate(ALPHABET)}
_PATTERN = re.compile(r"^(\d+)\.([.A-Za-z0-9+]*)$")


def encode(data: bytes) -> str:
    size = len(data)
    value = int.from_bytes(data, "little")
    n_chars = (size * 8 + 5) // 6
    chars = [ALPHABET[(value >> (6 * i)) & 0x3F] for i in range(n_chars)]
    return f"{size}." + "".join(chars)


def looks_like_juce(text: str) -> bool:
    return bool(_PATTERN.match(text or ""))


def decode(text: str) -> bytes:
    m = _PATTERN.match(text or "")
    if not m:
        raise ValueError("not JUCE MemoryBlock base-64 text")
    size, chars = int(m.group(1)), m.group(2)
    if len(chars) != (size * 8 + 5) // 6:
        raise ValueError("JUCE base-64 length does not match the declared size")
    value = 0
    for i, c in enumerate(chars):
        value |= _INDEX[c] << (6 * i)
    return (value & ((1 << (8 * size)) - 1)).to_bytes(size, "little")

"""Unit tests for the JUCE ValueTree codec (pure Python, any OS)."""
import struct

import pytest

from integrations.juce_valuetree import (
    JuceInt64, JuceUndefined, UnknownVar, ValueTree, ValueTreeError,
    _compressed_int, read_value_tree, write_value_tree,
)


def test_compressed_int_matches_juce_rules():
    assert _compressed_int(0) == b"\x00"
    assert _compressed_int(5) == b"\x01\x05"
    assert _compressed_int(300) == b"\x02\x2c\x01"
    assert _compressed_int(-300) == b"\x82\x2c\x01"


def test_hand_built_bytes_decode():
    # Tree "A" with x=int 1, no children - bytes written by hand from the JUCE spec.
    data = b"A\x00" + b"\x01\x01" + b"x\x00" + b"\x01\x05" + b"\x01" + struct.pack("<i", 1) + b"\x00"
    tree = read_value_tree(data)
    assert tree.type == "A" and tree.properties == {"x": 1}
    assert write_value_tree(tree) == data


def test_all_types_round_trip_byte_exact():
    t = ValueTree("Root", {
        "i": -7, "i64": JuceInt64(2**40), "d": 1.25, "s": "héllo", "t": True, "f": False,
        "b": b"\x00\x01", "arr": [1, "two", 3.0, [True]], "void": None, "undef": JuceUndefined,
        "odd": UnknownVar(42, b"xyz"),
    }, [ValueTree("Child", {"k": 1.0}), ValueTree("Child2")])
    data = write_value_tree(t)
    back = read_value_tree(data)
    assert write_value_tree(back) == data
    assert back.properties["i64"] == 2**40 and isinstance(back.properties["i64"], JuceInt64)
    assert back.properties["s"] == "héllo"
    assert [c.type for c in back.children] == ["Child", "Child2"]


@pytest.mark.parametrize("bad", [b"", b"A", b"A\x00\x05", b"A\x00\x01x\x00\x09\x04\x00", b"A\x00\x00\x00junk"])
def test_corrupt_data_rejected(bad):
    with pytest.raises(ValueTreeError):
        read_value_tree(bad)


def test_set_keeps_double_type():
    t = ValueTree("R", {"eq65Db": 0.0})
    t.set("eq65Db", 3)
    assert isinstance(t.properties["eq65Db"], float)

import os
import struct

import pytest

from video_unscrambler.core import apply_pattern, find_key, scramble, strip_trailer, xor_bytes


def test_xor_roundtrip():
    data = os.urandom(1000)
    assert xor_bytes(xor_bytes(data, 0x25), 0x25) == data
    assert xor_bytes(data, 0) == data


def test_find_key():
    header = b"\x00\x00\x00\x20ftypisom"
    assert find_key(header) == 0
    assert find_key(xor_bytes(header, 0x25)) == 0x25
    assert find_key(b"not an mp4 file") is None


def test_strip_trailer():
    body = os.urandom(5000)
    scrambled = scramble(body, 0x25, 1000, 400)
    stripped, tlen = strip_trailer(scrambled)
    assert tlen == 68 and len(stripped) == len(body)
    assert strip_trailer(body) == (body, 0)


def test_trailer_layout_matches_app():
    tail = scramble(b"x" * 100, 0x25, 50, 10)[-68:]
    assert tail[4:8] == b"bdve"
    assert tail[-8:-4] == b"size" and struct.unpack(">I", tail[-4:])[0] == 68


def test_apply_pattern_blocks():
    raw = bytes(range(10)) * 3
    x = xor_bytes(raw, 0xFF)
    out = apply_pattern(raw, x, period=10, block=4)
    for i in range(len(raw)):
        assert out[i] == (x[i] if i % 10 < 4 else raw[i])


def test_apply_pattern_validates():
    with pytest.raises(ValueError):
        apply_pattern(b"abc", b"abc", 10, 0)

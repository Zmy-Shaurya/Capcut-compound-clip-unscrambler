"""Low-level primitives: XOR key, the app's trailer, and the block pattern."""
import struct

#: (period, block) pairs seen in the wild, tried before auto-detection.
#: Bytes [j*period, j*period + block) are scrambled; the rest are untouched.
KNOWN_PATTERNS = [
    (441333, 204514),  # key 0x25
    (703652, 665541),  # key 0x2D (CapCut project resource)
]

TRAILER_TAG = b"bdve"


def xor_bytes(data, key):
    """XOR every byte of ``data`` with a single-byte ``key``."""
    if key == 0:
        return bytes(data)
    return bytes(data).translate(bytes(b ^ key for b in range(256)))


def strip_trailer(data):
    """Remove the app's ``bdve``/``crpt``/``size`` trailer.

    Layout at the very end of the file::

        [u32 size]'bdve' ... [u32 size]'crpt' ... [u32 12]'size'[u32 trailer_len]

    Returns ``(data_without_trailer, trailer_len)``; ``trailer_len`` is 0 if none.
    """
    if len(data) > 24 and data[-8:-4] == b"size":
        tlen = struct.unpack(">I", data[-4:])[0]
        if 12 <= tlen < min(len(data), 1 << 20) and data[-tlen + 4:-tlen + 8] == TRAILER_TAG:
            return data[:-tlen], tlen
    return data, 0


def find_key(data):
    """Recover the XOR key from the (scrambled) ``ftyp`` box at offset 4.

    Returns 0 if the header is already plain, or ``None`` if this isn't an MP4.
    """
    if len(data) < 8:
        return None
    if data[4:8] == b"ftyp":
        return 0
    key = data[4] ^ ord("f")
    if bytes(b ^ key for b in data[4:8]) == b"ftyp":
        return key
    return None


def is_scrambled(pos, period, block, phase=0):
    """True if byte ``pos`` lies inside a scrambled block."""
    return (pos - phase) % period < block


def apply_pattern(raw, xored, period, block, phase=0):
    """Take bytes from ``xored`` wherever ``(pos - phase) % period < block``, the rest from ``raw``.

    In other words, scrambled blocks of ``block`` bytes start at ``phase + j*period``.
    """
    if not 0 < block <= period:
        raise ValueError("need 0 < block <= period")
    out = bytearray(raw)
    n = len(raw)
    start = (phase % period) - period
    while start < n:
        a, b = max(start, 0), min(start + block, n)
        if b > a:
            out[a:b] = xored[a:b]
        start += period
    return out


def scramble(data, key, period, block, phase=0, trailer=True):
    """Inverse operation (same as the app does). Used for tests and demos."""
    out = apply_pattern(data, xor_bytes(data, key), period, block, phase)
    if trailer:
        body = struct.pack(">I4s", 56, TRAILER_TAG) + b"\0" * 48
        out += body + struct.pack(">I4sI", 12, b"size", len(body) + 12)
    return bytes(out)

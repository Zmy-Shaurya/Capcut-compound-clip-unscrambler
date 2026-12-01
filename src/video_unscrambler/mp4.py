"""Just enough ISO-BMFF / MP4 parsing to locate every audio/video sample."""
import struct

TOP_LEVEL = {b"ftyp", b"free", b"skip", b"wide", b"mdat", b"moov", b"uuid",
             b"meta", b"pdin", b"moof", b"mfra"}


def walk_top(buf):
    """Top-level boxes as ``(offset, size, type, header_len)``."""
    atoms, off = [], 0
    while off + 8 <= len(buf):
        size, typ = struct.unpack(">I4s", buf[off:off + 8])
        hdr = 8
        if size == 1:
            size = struct.unpack(">Q", buf[off + 8:off + 16])[0]
            hdr = 16
        elif size == 0:
            size = len(buf) - off
        if size < hdr or off + size > len(buf):
            break
        atoms.append((off, size, typ, hdr))
        off += size
    return atoms


def children(buf, start, end):
    out, off = [], start
    while off + 8 <= end:
        size, typ = struct.unpack(">I4s", buf[off:off + 8])
        if size < 8 or off + size > end:
            break
        out.append((off, size, typ))
        off += size
    return out


def find_child(buf, start, end, path):
    for off, size, typ in children(buf, start, end):
        if typ == path[0]:
            if len(path) == 1:
                return off, size
            return find_child(buf, off + 8, off + size, path[1:])
    return None


def locate_moov(raw, xored):
    """Find the ``moov`` box, reading each top-level header from whichever copy is valid."""
    off, n = 0, len(raw)
    while off + 8 <= n:
        found = None
        for src in (xored, raw):
            size, typ = struct.unpack(">I4s", src[off:off + 8])
            if typ in TOP_LEVEL:
                if size == 1:
                    size = struct.unpack(">Q", src[off + 8:off + 16])[0]
                if size == 0:
                    size = n - off
                if 8 <= size <= n - off:
                    found = (size, typ)
                    break
        if not found:
            return None
        size, typ = found
        if typ == b"moov":
            return off, size
        off += size
    return None


def _nal_length_size(stsd_box):
    i = stsd_box.find(b"avcC")
    if i >= 0 and i + 8 < len(stsd_box):
        return (stsd_box[i + 8] & 3) + 1
    i = stsd_box.find(b"hvcC")
    if i >= 0 and i + 25 < len(stsd_box):
        return (stsd_box[i + 25] & 3) + 1
    return 4


def parse_tracks(buf, moov_off, moov_size):
    """Return ``[{"kind": "vide"|"soun"|..., "nal_len": int, "samples": [(offset, size), ...]}]``."""
    tracks = []
    for off, size, typ in children(buf, moov_off + 8, moov_off + moov_size):
        if typ != b"trak":
            continue
        mdia = find_child(buf, off + 8, off + size, [b"mdia"])
        if not mdia:
            continue
        hdlr = find_child(buf, mdia[0] + 8, mdia[0] + mdia[1], [b"hdlr"])
        kind = buf[hdlr[0] + 16:hdlr[0] + 20].decode("latin1") if hdlr else "?"
        stbl = find_child(buf, mdia[0] + 8, mdia[0] + mdia[1], [b"minf", b"stbl"])
        if not stbl:
            continue
        so, ss = stbl

        def get(t):
            return find_child(buf, so + 8, so + ss, [t])

        stsd, stsz, stsc, stco, co64 = get(b"stsd"), get(b"stsz"), get(b"stsc"), get(b"stco"), get(b"co64")
        if not (stsz and stsc and (stco or co64)):
            continue
        nal_len = _nal_length_size(buf[stsd[0]:stsd[0] + stsd[1]]) if stsd else 4

        if co64:
            n = struct.unpack(">I", buf[co64[0] + 12:co64[0] + 16])[0]
            chunks = struct.unpack(">%dQ" % n, buf[co64[0] + 16:co64[0] + 16 + 8 * n])
        else:
            n = struct.unpack(">I", buf[stco[0] + 12:stco[0] + 16])[0]
            chunks = struct.unpack(">%dI" % n, buf[stco[0] + 16:stco[0] + 16 + 4 * n])
        uniform, count = struct.unpack(">II", buf[stsz[0] + 12:stsz[0] + 20])
        sizes = (struct.unpack(">%dI" % count, buf[stsz[0] + 20:stsz[0] + 20 + 4 * count])
                 if uniform == 0 else [uniform] * count)
        nsc = struct.unpack(">I", buf[stsc[0] + 12:stsc[0] + 16])[0]
        entries = [struct.unpack(">III", buf[stsc[0] + 16 + 12 * i:stsc[0] + 28 + 12 * i]) for i in range(nsc)]

        samples, si, ei = [], 0, 0
        for ci, chunk in enumerate(chunks):
            while ei + 1 < len(entries) and entries[ei + 1][0] <= ci + 1:
                ei += 1
            per_chunk = entries[ei][1] if entries else 1
            o = chunk
            for _ in range(per_chunk):
                if si >= len(sizes):
                    break
                samples.append((o, sizes[si]))
                o += sizes[si]
                si += 1
        tracks.append({"kind": kind, "nal_len": nal_len, "samples": samples})
    return tracks


def nal_chain(buf, offset, size, length_size):
    """Offsets of the NAL length fields if the sample splits cleanly into NAL units, else ``None``."""
    p, out, end = offset, [], offset + size
    while p < end:
        if p + length_size > end:
            return None
        n = int.from_bytes(buf[p:p + length_size], "big")
        if n == 0 or p + length_size + n > end:
            return None
        out.append(p)
        p += length_size + n
    return out


def nal_chain_mixed(raw, xored, offset, size, length_size, max_switches=2):
    """Parse a sample whose bytes may switch between plain and scrambled part-way through.

    Returns ``[(field_offset, scrambled)]`` for every NAL length field, using the parse with the
    fewest switches, or ``None`` if no parse with at most ``max_switches`` switches exists.
    """
    end = offset + size
    best = None
    for first in (False, True):
        p, st, out, switches = offset, first, [], 0
        while p < end:
            ok = False
            for attempt in (st, not st):
                if attempt != st and switches >= max_switches:
                    break
                src = xored if attempt else raw
                if p + length_size > end:
                    break
                n = int.from_bytes(src[p:p + length_size], "big")
                if n and p + length_size + n <= end:
                    if attempt != st:
                        switches += 1
                        st = attempt
                    out.append((p, st))
                    p += length_size + n
                    ok = True
                    break
            if not ok:
                out = None
                break
        if out is not None and (best is None or switches < best[0]):
            best = (switches, out)
    return best[1] if best else None


_CONTAINERS = {b"moov", b"trak", b"mdia", b"minf", b"stbl", b"dinf", b"edts", b"mvex", b"udta", b"tref"}
_SAMPLE_ENTRY_SKIP = {b"avc1": 78, b"avc3": 78, b"hvc1": 78, b"hev1": 78, b"mp4a": 28}


def _printable(t):
    return all(32 <= c < 127 for c in t)


def box_tree_ok(buf, start, end, depth=0):
    """True if [start, end) is a clean sequence of boxes, recursing into known containers."""
    off = start
    while off < end:
        if off + 8 > end:
            return False
        size, typ = struct.unpack(">I4s", buf[off:off + 8])
        if size < 8 or off + size > end or not _printable(typ):
            return False
        if depth < 8:
            if typ in _CONTAINERS and typ != b"udta":
                if not box_tree_ok(buf, off + 8, off + size, depth + 1):
                    return False
            elif typ == b"stsd":
                if not box_tree_ok(buf, off + 16, off + size, depth + 1):
                    return False
            elif typ in _SAMPLE_ENTRY_SKIP:
                if not box_tree_ok(buf, off + 8 + _SAMPLE_ENTRY_SKIP[typ], off + size, depth + 1):
                    return False
            elif typ == b"avcC":
                if size < 15 or buf[off + 8] != 1 or (buf[off + 13] & 0xE0) != 0xE0:
                    return False
                if buf[off + 13] & 0x1F and (buf[off + 16] & 0x1F) != 7:  # first SPS NAL type
                    return False
        off += size
    return off == end

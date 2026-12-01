"""High-level API: unscramble bytes or files."""
import os
import shutil
import subprocess
from dataclasses import dataclass
from typing import Optional

from .core import apply_pattern, find_key, strip_trailer, xor_bytes
from .detect import detect_pattern
from .mp4 import locate_moov, nal_chain, parse_tracks, walk_top


class UnscrambleError(Exception):
    """The input can't be restored (not scrambled, not an MP4, pattern not found...)."""


@dataclass
class Result:
    data: bytes
    key: int
    trailer_len: int
    period: int
    block: int
    phase: int
    how: str


# ------------------------------------------------------------------ reading the index
def _valid_index(buf, tracks, n):
    from .mp4 import box_tree_ok
    if not box_tree_ok(buf, 0, len(buf)):
        return False
    return _valid_tracks(tracks, n)


def _valid_tracks(tracks, n):
    if not tracks or not any(t["kind"] == "vide" and t["samples"] for t in tracks):
        return False
    return all(0 < o and o + s <= n for t in tracks for o, s in t["samples"][:50] + t["samples"][-50:])


def read_index(raw, xored, loc):
    """Parse the moov box even if it is scrambled, plain, or switches part-way through.

    Returns ``(tracks, fixup, split)``: ``fixup = (offset, moov_bytes)`` and, when a block edge
    falls inside the index, ``split = (offset, to_scrambled, [valid switch offsets])`` so the exact
    switch point can be chosen later from the detected block edges.
    """
    off, size = loc
    n = len(raw)
    for src in (xored, raw):
        try:
            tracks = parse_tracks(src[off:off + size], 0, size)
        except Exception:
            tracks = None
        if _valid_index(bytes(src[off:off + size]), tracks, n):
            return tracks, (off, bytes(src[off:off + size])), None
    a_raw, a_x = bytes(raw[off:off + size]), bytes(xored[off:off + size])
    for first, second, to_scrambled in ((a_raw, a_x, True), (a_x, a_raw, False)):
        valid, tracks0 = [], None
        for k in range(8, size):
            buf = first[:k] + second[k:]
            try:
                tracks = parse_tracks(buf, 0, size)
            except Exception:
                continue
            if _valid_index(buf, tracks, n):
                valid.append(k)
                tracks0 = tracks0 or tracks
        if valid:
            k = valid[len(valid) // 2]
            return tracks0, (off, first[:k] + second[k:]), (off, to_scrambled, valid)
    return None, None, None


def choose_split(raw, xored, split, cands):
    """Pick the index switch point that lines up with the most candidate block edges."""
    off, to_scrambled, valid = split
    best = None
    for k in valid:
        pos = off + k
        hits = 0
        for c in cands:
            ranges = c.phases if to_scrambled else c.end_phases
            r = pos % c.period
            hits += any(a <= r <= b for a, b in ranges)
        if best is None or hits > best[0]:
            best = (hits, [k])
        elif hits == best[0]:
            best[1].append(k)
    return best[1][len(best[1]) // 2]


def header_fixups(raw, xored):
    """Correct bytes for every top-level box header (and small boxes like ftyp/free), whichever
    copy (plain or scrambled) they are readable in. Keeps test builds openable by decoders."""
    import struct
    from .mp4 import TOP_LEVEL
    out, off, n = [], 0, len(raw)
    while off + 8 <= n:
        found = None
        for src in (xored, raw):
            size, typ = struct.unpack(">I4s", src[off:off + 8])
            if typ in TOP_LEVEL:
                hdr = 8
                if size == 1:
                    size, hdr = struct.unpack(">Q", src[off + 8:off + 16])[0], 16
                elif size == 0:
                    size = n - off
                if hdr <= size <= n - off:
                    found = (size, typ, hdr, src)
                    break
        if not found:
            break
        size, typ, hdr, src = found
        keep = size if (typ in (b"ftyp", b"free", b"skip", b"wide") and size <= 4096) else hdr
        if typ != b"moov":
            out.append((off, bytes(src[off:off + keep])))
        off += size
    return out


def _nal_score(raw_like, tracks):
    good = 0
    for t in tracks:
        if t["kind"] != "vide":
            continue
        for o, s in t["samples"][::7]:
            if nal_chain(raw_like, o, s, t["nal_len"]):
                good += 1
    return good


def find_key_by_content(data, log):
    """Fallback when the header isn't scrambled: try every key against the frame structure."""
    best = None
    for key in range(1, 256):
        xored = xor_bytes(data, key)
        loc = locate_moov(data, xored)
        if not loc:
            continue
        tracks, _, _ = read_index(data, xored, loc)
        if not tracks:
            continue
        score = _nal_score(xored, tracks)
        if best is None or score > best[0]:
            best = (score, key)
    if best and best[0] > 0:
        log("   key found from frame structure: 0x%02X" % best[1])
        return best[1]
    return None


# ------------------------------------------------------------------ main API
def unscramble_bytes(data, force_auto=False, refine=True, log=print, workers=None):
    """Restore a scrambled MP4 held in memory. Raises :class:`UnscrambleError`."""
    data, tlen = strip_trailer(data)
    key = find_key(data)
    header_scrambled = bool(key)
    if not key:
        if key is None and data[4:8] != b"ftyp" and not tlen:
            raise UnscrambleError("not a recognised scrambled MP4 (no ftyp header found)")
        if key == 0 and not tlen:
            raise UnscrambleError("this file isn't scrambled - it should already play")
        key = find_key_by_content(data, log)
        if key is None:
            raise UnscrambleError("couldn't find the scramble key")
        header_scrambled = data[4:8] != b"ftyp"
    log("   key = 0x%02X, trailer = %d bytes" % (key, tlen))

    raw, xored = data, xor_bytes(data, key)
    loc = locate_moov(raw, xored)
    if not loc:
        raise UnscrambleError("couldn't find the video index (moov)")
    tracks, fixup, split = read_index(raw, xored, loc)
    if not tracks:
        raise UnscrambleError("couldn't read the video index (moov)")
    fixups = header_fixups(raw, xored) + [fixup]  # only used for test builds, never the output

    def refine_index(cands):
        """Called once candidates exist: fix the index switch point from the block edges."""
        if not split:
            return fixups
        k = choose_split(raw, xored, split, cands)
        off, to_scrambled, _ = split
        first, second = (raw, xored) if to_scrambled else (xored, raw)
        size = loc[1]
        return fixups[:-1] + [(off, bytes(first[off:off + k]) + bytes(second[off + k:off + size]))]

    found = detect_pattern(raw, xored, tracks, force_auto, refine, log,
                           header_scrambled=header_scrambled, workers=workers, fixups=refine_index)
    if not found:
        raise UnscrambleError("couldn't work out the scrambling pattern")
    period, block, phase, how = found
    fixed = apply_pattern(raw, xored, period, block, phase)
    if not any(t == b"moov" for _, _, t, _ in walk_top(fixed)):
        log("   Warning: the rebuilt file's structure looks off.")
    return Result(bytes(fixed), key, tlen, period, block, phase, how)


# ------------------------------------------------------------------ verification / output
def decode_errors(path) -> Optional[int]:
    """Decode errors in a file (ffmpeg if installed, else PyAV), or ``None`` if neither exists."""
    ff = shutil.which("ffmpeg")
    if ff:
        r = subprocess.run([ff, "-v", "error", "-i", path, "-f", "null", "-"],
                           capture_output=True, text=True)
        return len([line for line in r.stderr.splitlines() if line.strip()])
    try:
        from .refine import full_decode_errors
    except ImportError:
        return None
    with open(path, "rb") as f:
        return full_decode_errors(f.read())


def ffmpeg_faststart(path) -> bool:
    """Move the index to the front (plays sooner on phones / web). No-op without ffmpeg."""
    ff = shutil.which("ffmpeg")
    if not ff:
        return False
    tmp = path + ".tmp.mp4"
    r = subprocess.run([ff, "-v", "error", "-y", "-i", path, "-map", "0", "-c", "copy",
                        "-movflags", "+faststart", tmp], capture_output=True)
    if r.returncode == 0 and os.path.exists(tmp) and os.path.getsize(tmp) > 0:
        os.replace(tmp, path)
        return True
    if os.path.exists(tmp):
        os.remove(tmp)
    return False


def output_path(path, out_dir=None, suffix="_fixed"):
    base = os.path.splitext(os.path.basename(path))[0]
    folder = out_dir or os.path.dirname(os.path.abspath(path))
    return os.path.join(folder, base + suffix + ".mp4")


def fix_file(path, out_dir=None, force_auto=False, refine=True, log=print, workers=None):
    """Restore one file.

    Writes ``<name>_fixed.mp4`` only when the result decodes with zero errors; otherwise
    ``<name>_PARTIAL.mp4``. Returns ``(output_path, status)`` with status ``"fixed"``,
    ``"unverified"`` (no decoder available to check), ``"partial"``, or ``(None, "failed")``.
    """
    log("\n>> %s" % path)
    with open(path, "rb") as f:
        data = f.read()
    try:
        res = unscramble_bytes(data, force_auto, refine, log, workers)
    except UnscrambleError as e:
        log("   %s. Skipped." % str(e).capitalize())
        return None, "failed"
    log("   pattern: %d scrambled bytes every %d, starting at %d (%s)"
        % (res.block, res.period, res.phase, res.how))

    tmp = output_path(path, out_dir, "_unscrambling")
    os.makedirs(os.path.dirname(tmp), exist_ok=True)
    with open(tmp, "wb") as f:
        f.write(res.data)
    errs = decode_errors(tmp)
    if errs == 0 or errs is None:
        ffmpeg_faststart(tmp)
        out, status = output_path(path, out_dir, "_fixed"), "fixed" if errs == 0 else "unverified"
    else:
        out, status = output_path(path, out_dir, "_PARTIAL"), "partial"
    os.replace(tmp, out)

    if status == "fixed":
        log("   FIXED: %s  (verified: decodes with 0 errors)" % out)
    elif status == "unverified":
        log("   Saved: %s  (could not verify - install ffmpeg or PyAV to check it)" % out)
    else:
        log("   PARTIAL: %s  (%d decode errors - NOT fully fixed)" % (out, errs))
        if res.how == "estimated":
            log("   -> install PyAV for exact detection:  pip install av numpy   then run again.")
        else:
            log("   -> please share this file so the tool can be improved.")
    return out, status

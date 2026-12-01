"""Privacy-safe diagnostic report for a scrambled file.

The report describes the file's *structure* only (key, trailer, box layout, track summary,
where scrambled and plain regions switch, candidate patterns). It contains no picture or
sound data, so it can be shared in a GitHub issue instead of a private video.
"""
import hashlib
import json
import os

from . import __version__
from .core import KNOWN_PATTERNS, find_key, strip_trailer, xor_bytes
from .detect import candidates, consistent, flips, known_points
from .mp4 import locate_moov, walk_top


def diagnose(path):
    from .fixer import find_key_by_content, read_index

    with open(path, "rb") as f:
        data = f.read()
    report = {
        "tool_version": __version__,
        "file_name": os.path.basename(path),
        "file_size": len(data),
        "sha256_first_1MB": hashlib.sha256(data[:1 << 20]).hexdigest(),
        "first_16_bytes_hex": data[:16].hex(" "),
    }
    body, tlen = strip_trailer(data)
    report["trailer"] = {"length": tlen, "hex": data[-tlen:].hex(" ") if tlen else None,
                         "last_16_bytes_hex": data[-16:].hex(" ")}

    key = find_key(body)
    report["key_from_header"] = None if key is None else "0x%02X" % key
    if key == 0 and not tlen:
        report["verdict"] = "not scrambled: this file has a normal MP4 header and should already play"
        return report
    header_scrambled = bool(key)
    if not key:
        found = find_key_by_content(body, lambda *a: None) if (key == 0 and tlen) or key is None else None
        report["key_from_frames"] = None if found is None else "0x%02X" % found
        key = found
        header_scrambled = False
    if not key:
        report["verdict"] = "no single-byte XOR key found (not this scheme, or not scrambled)"
        return report

    raw, xored = body, xor_bytes(body, key)
    report["boxes_after_xor"] = [{"offset": o, "size": s, "type": t.decode("latin1")}
                                 for o, s, t, _ in walk_top(xored)][:20]
    loc = locate_moov(raw, xored)
    report["moov"] = None if not loc else {"offset": loc[0], "size": loc[1]}
    if not loc:
        report["verdict"] = "key found but the index (moov) could not be located"
        return report
    tracks, _, split = read_index(raw, xored, loc)
    report["moov_split_by_block_edge"] = bool(split)
    if not tracks:
        report["verdict"] = "key found but the index (moov) could not be parsed"
        return report
    report["tracks"] = [{"kind": t["kind"], "samples": len(t["samples"]), "nal_length_size": t["nal_len"]}
                        for t in tracks]

    pts = known_points(raw, xored, tracks, header_scrambled)
    starts, ends = flips(pts)
    report["structure"] = {
        "known_points": len(pts),
        "scrambled_points": sum(1 for p in pts if p[2]),
        "block_start_intervals": [list(i) for i in sorted(starts)[:60]],
        "block_end_intervals": [list(i) for i in sorted(ends)[:60]],
    }
    report["known_patterns_that_fit"] = [{"period": T, "block": B} for T, B in KNOWN_PATTERNS
                                         if consistent(pts, T, B, 0)]
    cands = candidates(pts, len(raw))
    report["candidate_periods"] = {
        "count": len(cands),
        "examples": [{"period": c.period, "start_residues": c.phases, "end_residues": c.end_phases}
                     for c in cands[:10]],
    }
    if report["known_patterns_that_fit"]:
        report["verdict"] = "matches a known pattern: run the tool normally"
    elif cands:
        report["verdict"] = "same scheme, new pattern: run the tool (PyAV installed) to detect it exactly"
    else:
        report["verdict"] = ("key found but no periodic block pattern fits: a new variant "
                             "(see docs/AI-HANDOFF-GUIDE.md section 10)")
    return report


def write_report(path, out_dir=None, log=print):
    report = diagnose(path)
    base = os.path.splitext(os.path.basename(path))[0]
    folder = out_dir or os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    out = os.path.join(folder, base + "_report.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    log("\n>> %s\n   %s\n   Report: %s  (structure only, no video content: safe to share)"
        % (path, report.get("verdict", ""), out))
    return out

"""Work out the scramble pattern from the video's own structure.

Model: scrambled blocks of ``block`` bytes start at ``phase + j*period``. Equivalently, block
*starts* sit at ``phase (mod period)`` and block *ends* at ``end_phase = phase + block (mod period)``.
Nothing is assumed about the three numbers: they are measured from the file.
"""
from dataclasses import dataclass, field
from typing import List, Tuple

from .core import KNOWN_PATTERNS, is_scrambled
from .mp4 import nal_chain, nal_chain_mixed

MIN_PERIOD = 1024


# ------------------------------------------------------------------ known points
def known_points(raw, xored, tracks, header_scrambled=True):
    """Byte ranges whose state we can tell from H.264/H.265 NAL length fields.

    Returns sorted ``[(offset, length, scrambled: bool)]``. Samples that switch state part-way
    through are parsed too (``nal_chain_mixed``), which pins edges inside large frames.
    """
    pts = [(0, 8, header_scrambled)]
    for t in tracks:
        if t["kind"] != "vide":
            continue
        L = t["nal_len"]
        for o, s in t["samples"]:
            plain, scrambled = nal_chain(raw, o, s, L), nal_chain(xored, o, s, L)
            if plain and not scrambled:
                pts += [(p, L, False) for p in plain]
            elif scrambled and not plain:
                pts += [(p, L, True) for p in scrambled]
            elif not plain and not scrambled:
                mixed = nal_chain_mixed(raw, xored, o, s, L)
                if mixed:
                    pts += [(p, L, st) for p, st in mixed]
    pts.sort()
    return pts


def flips(pts):
    """Intervals ``(lo, hi)`` that must contain a block start (plain->scrambled) or end."""
    starts, ends = [], []
    for i in range(1, len(pts)):
        a, b = pts[i - 1], pts[i]
        if a[2] != b[2]:
            (starts if b[2] else ends).append((a[0] + a[1], b[0]))
    return starts, ends


def consistent(pts, period, block, phase):
    return all(is_scrambled(p, period, block, phase) == st and
               is_scrambled(p + ln - 1, period, block, phase) == st for p, ln, st in pts)


# ------------------------------------------------------------------ modular arcs
def _arc(lo, hi, T):
    """Residues mod T of the integer interval [lo, hi], as a list of (a, b) ranges."""
    if hi - lo + 1 >= T:
        return [(0, T - 1)]
    a, b = lo % T, hi % T
    return [(a, b)] if a <= b else [(a, T - 1), (0, b)]


def _intersect(x, y):
    out = []
    for a1, b1 in x:
        for a2, b2 in y:
            a, b = max(a1, a2), min(b1, b2)
            if a <= b:
                out.append((a, b))
    return out


def residues(intervals, T):
    """Residues r (mod T) such that every interval contains a number = r (mod T)."""
    acc = [(0, T - 1)]
    for lo, hi in intervals:
        acc = _intersect(acc, _arc(lo, hi, T))
        if not acc:
            return []
    return acc


def _periods_from(intervals, n):
    """Periods implied by the two tightest intervals of one kind (their distance = m * period)."""
    if len(intervals) < 2:
        return None
    a, b = sorted(sorted(intervals, key=lambda r: r[1] - r[0])[:2])
    dlo, dhi = b[0] - a[1], b[1] - a[0]
    out = set()
    m = 1
    while dhi // m >= MIN_PERIOD:
        out.update(range(max(MIN_PERIOD, -(-dlo // m)), min(n, dhi // m) + 1))
        m += 1
    return out


@dataclass
class Candidate:
    period: int
    phases: List[Tuple[int, int]]       # residue ranges for block starts
    end_phases: List[Tuple[int, int]]   # residue ranges for block ends

    def width(self, which):
        return sum(b - a + 1 for a, b in (self.phases if which == "start" else self.end_phases))


def circular_fit(pts, T):
    """Lay every point on a circle of circumference T: scrambled points must form one arc.

    Returns ``(start_ranges, end_ranges)`` of residues, or ``None`` if the period is impossible.
    """
    res = sorted((p % T, (p + ln - 1) % T, st) for p, ln, st in pts)
    m = len(res)
    if all(r[2] == res[0][2] for r in res):
        return None
    changes = [i for i in range(m) if res[i][2] != res[i - 1][2]]
    if len(changes) != 2:
        return None
    starts, ends = [], []
    for i in changes:
        prev, cur = res[i - 1], res[i]
        lo = prev[1] + 1                     # just after the previous point ends
        hi = cur[0] + (T if cur[0] < lo else 0)
        if hi < lo:
            return None
        (starts if cur[2] else ends).append((lo, hi))
    return _arc(*starts[0], T), _arc(*ends[0], T)


def candidates(pts, n, limit=2000000):
    """Every period consistent with all known points, with residue ranges for starts and ends."""
    starts, ends = flips(pts)
    if not starts and not ends:
        return []
    ps, pe = _periods_from(starts, n), _periods_from(ends, n)
    if ps is None and pe is None:
        return []
    periods = ps if pe is None else pe if ps is None else (ps & pe)
    periods = sorted(periods)[:limit]
    tight_s = sorted(starts, key=lambda r: r[1] - r[0])[:4]
    tight_e = sorted(ends, key=lambda r: r[1] - r[0])[:4]
    out = []
    for T in periods:
        if (tight_s and not residues(tight_s, T)) or (tight_e and not residues(tight_e, T)):
            continue
        fit = circular_fit(pts, T)
        if not fit:
            continue
        ph = _intersect(fit[0], residues(starts, T)) if starts else fit[0]
        eph = _intersect(fit[1], residues(ends, T)) if ends else fit[1]
        if ph and eph:
            out.append(Candidate(T, ph, eph))
    return out


def pick_middle(c):
    """A single best-guess (period, block, phase) from a candidate (used without PyAV)."""
    def mid(ranges):
        a, b = max(ranges, key=lambda r: r[1] - r[0])
        return (a + b) // 2
    phase, end = mid(c.phases), mid(c.end_phases)
    block = (end - phase) % c.period or c.period
    return c.period, block, phase


# ------------------------------------------------------------------ main entry
def detect_pattern(raw, xored, tracks, force_auto=False, refine=True, log=print,
                   header_scrambled=True, workers=None, fixups=()):
    """Return ``(period, block, phase, how)`` or ``None``."""
    pts = known_points(raw, xored, tracks, header_scrambled)
    if not force_auto:
        for T, B in KNOWN_PATTERNS:
            if consistent(pts, T, B, 0):
                return T, B, 0, "known pattern"
        log("   New scramble pattern - detecting it...")

    n = len(raw)
    cands = candidates(pts, n)
    if not cands:
        return None
    log("   %d possible period(s) from the video structure" % len(cands))

    try:
        import av  # noqa: F401
        import numpy  # noqa: F401
        have_av = True
    except ImportError:
        have_av = False

    if not (refine and have_av):
        if refine and not have_av:
            log("   (PyAV not installed - estimating. Install it with:  pip install av numpy)")
        T, B, ph = pick_middle(cands[len(cands) // 2])
        return T, B, ph, "estimated"

    if callable(fixups):
        fixups = fixups(cands)
    from .refine import exact_search
    return exact_search(raw, xored, tracks, pts, cands, log, workers=workers, fixups=fixups)

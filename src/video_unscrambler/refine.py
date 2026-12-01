"""Exact pattern detection by test-decoding audio and video frames (needs PyAV).

The per-frame decode test is not perfect on its own (a frame decoded with only a few
frames of context can raise a couple of spurious errors), so it is only ever used to
*compare* candidate patterns against each other. The final choice is confirmed with a
full decode of the whole file.
"""
import bisect
import os
import tempfile
import time

import av
import av.logging

from .core import apply_pattern
from .detect import candidates as find_candidates


def build(raw, xored, period, block, phase, fixups=()):
    out = apply_pattern(raw, xored, period, block, phase)
    for off, data in fixups:
        out[off:off + len(data)] = data
    return out


def _quiet():
    av.logging.set_level(av.logging.PANIC)


def _loud():
    av.logging.set_level(av.logging.ERROR)


def _open_bytes(data):
    """Open in-memory MP4 bytes with PyAV (via a temp file). Returns (container, path)."""
    fd, path = tempfile.mkstemp(suffix=".mp4")
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    return av.open(path), path


def full_decode_errors(data, stop_after=None):
    """Decode every packet of every stream; return the number of decoder errors."""
    _loud()
    c, path = _open_bytes(data)
    errors = 0
    try:
        with av.logging.Capture() as logs:
            for pkt in c.demux():
                if not pkt.size:
                    continue
                try:
                    pkt.decode()
                except Exception:
                    errors += 1
                if stop_after is not None and errors + len(logs) > stop_after:
                    break
        errors += sum(1 for lvl, _, _ in logs if lvl <= av.logging.ERROR)
    finally:
        c.close()
        os.remove(path)
    return errors


# ------------------------------------------------------------------ audio
class AudioProbe:
    """Classify audio frames as plain / scrambled by test-decoding them."""

    def __init__(self, raw, xored, tracks, readable):
        self.raw, self.xored = raw, xored
        audio = [t for t in tracks if t["kind"] == "soun"]
        self.samples = sorted(audio[0]["samples"]) if audio else []
        self.ok = bool(self.samples)
        if not self.ok:
            return
        _quiet()
        c, path = _open_bytes(readable)
        try:
            if not c.streams.audio:
                self.ok = False
                return
            cc = c.streams.audio[0].codec_context
            self.codec, self.extradata = cc.name, cc.extradata
        finally:
            c.close()
            os.remove(path)

    def _ctx(self):
        cc = av.CodecContext.create(self.codec, "r")
        if self.extradata:
            cc.extradata = self.extradata
        cc.open()
        return cc

    def decode(self, frames):
        cc, out = self._ctx(), []
        for f in frames:
            try:
                out += [fr.to_ndarray() for fr in cc.decode(av.Packet(bytes(f)))]
            except Exception:
                out.append(None)
        return out

    def decodes(self, data):
        return self.decode([data])[0] is not None

    def classify(self):
        """Returns ``(points, straddlers)``.

        points: ``[(offset, size, scrambled)]`` for frames that decode one way only.
        straddlers: indexes of frames that decode neither way (they contain a block edge).
        """
        _quiet()
        self.state, points, straddlers = [], [], []
        for i, (o, s) in enumerate(self.samples):
            p, x = self.decodes(self.raw[o:o + s]), self.decodes(self.xored[o:o + s])
            st = None if p == x else x
            self.state.append(st)
            if st is not None:
                points.append((o, s, st))
            elif not p:
                straddlers.append(i)
        return points, straddlers

    def edge_positions(self, i):
        """Exact candidate edge positions inside straddling frame ``i`` (quietest splits)."""
        import numpy as np

        o, s = self.samples[i]
        good = lambda j: (self.xored if self.state[j] else self.raw)[self.samples[j][0]:
                                                                    sum(self.samples[j])]
        prev = [good(j) for j in range(max(0, i - 6), i) if self.state[j] is not None]
        nxt = [good(j) for j in range(i + 1, min(len(self.samples), i + 3)) if self.state[j] is not None]
        results = []
        for to_scrambled in (True, False):
            first, second = (self.raw, self.xored) if to_scrambled else (self.xored, self.raw)
            for k in range(1, s):
                frame = first[o:o + k] + second[o + k:o + s]
                out = self.decode(prev + [frame] + nxt)
                if any(q is None for q in out) or len(out) <= len(prev):
                    continue
                tgt = out[len(prev)]
                noise = float(np.abs(np.diff(tgt, axis=-1)).mean()) if tgt.size > 1 else 0.0
                results.append((noise, o + k, to_scrambled))
        if not results:
            return []
        results.sort()
        floor = results[0][0]
        return [(pos, sc) for n, pos, sc in results if n <= floor * 3 + 1e-6][:12]


# ------------------------------------------------------------------ video
class Refiner:
    """Score candidate patterns by test-decoding the video frames that contain block edges."""

    def __init__(self, raw, xored, tracks, period, block, phase=0, fixups=(), context=4):
        self.context = context
        self.raw, self.xored = raw, xored
        self.base = build(raw, xored, period, block, phase, fixups)
        video = next(t for t in tracks if t["kind"] == "vide")
        self.samples = video["samples"]
        _quiet()
        c, path = _open_bytes(self.base)
        try:
            stream = c.streams.video[0]
            self.extradata = stream.codec_context.extradata
            self.codec = stream.codec_context.name
            keyframes, self.pts = set(), {}
            for p in c.demux(stream):
                if p.size:
                    self.pts[p.pos] = (p.pts, p.dts)
                    if p.is_keyframe:
                        keyframes.add(p.pos)
        finally:
            c.close()
            os.remove(path)
        _loud()
        self.keys = [i for i, (o, _) in enumerate(self.samples) if o in keyframes] or [0]
        self.starts = sorted((o, i) for i, (o, _) in enumerate(self.samples))
        self.cache = {}

    def sample_at(self, pos):
        k = bisect.bisect_right(self.starts, (pos, 1 << 30)) - 1
        if k < 0:
            return None
        o, i = self.starts[k]
        return i if o < pos < o + self.samples[i][1] else None

    def artifact(self, pos, to_scrambled):
        """How much the frame containing ``pos`` differs from the previous picture (lower = cleaner)."""
        import numpy as np
        i = self.sample_at(pos)
        if i is None:
            return 0.0
        k = max([kk for kk in self.keys if kk <= i] or [0])
        ctx = list(range(k, i))[-max(self.context, 8):] if i > k else []
        if ctx and ctx[0] != k:
            ctx = [k] + ctx
        before, after = (self.raw, self.xored) if to_scrambled else (self.xored, self.raw)
        o, s = self.samples[i]
        target = bytes(before[o:pos]) + bytes(after[pos:o + s])
        cc = av.CodecContext.create(self.codec, "r")
        cc.extradata = self.extradata
        cc.open()
        frames = []

        def feed(data, pos_):
            pk = av.Packet(data)
            pts, dts = self.pts.get(pos_, (None, None))
            pk.pts, pk.dts = pts, dts
            try:
                frames.extend(cc.decode(pk))
            except Exception:
                pass

        _quiet()
        for j in ctx:
            oo, ss = self.samples[j]
            feed(bytes(self.base[oo:oo + ss]), oo)
        feed(target, o)
        try:
            frames.extend(cc.decode(None))
        except Exception:
            pass
        _loud()
        tpts = self.pts.get(o, (None, None))[0]
        tgt = [f for f in frames if f.pts == tpts]
        prev = [f for f in frames if f.pts is not None and tpts is not None and f.pts < tpts]
        if not tgt or not prev:
            return 0.0

        def luma(f):
            pl = f.planes[0]
            a = np.frombuffer(bytes(pl), np.uint8).reshape(-1, pl.line_size)[:f.height, :f.width]
            return a[::2, ::2].astype(np.int16)

        p = max(prev, key=lambda f: f.pts)
        return float(np.abs(luma(tgt[0]) - luma(p)).mean())

    def errors(self, pos, to_scrambled):
        """Decoder errors for the frame containing ``pos`` if the switch happens exactly there."""
        key = (pos, to_scrambled)
        if key in self.cache:
            return self.cache[key]
        i = self.sample_at(pos)
        if i is None:
            self.cache[key] = 0
            return 0
        k = max([kk for kk in self.keys if kk <= i] or [0])
        ctx = list(range(k, i))[-self.context:] if i > k else []
        if ctx and ctx[0] != k:
            ctx = [k] + ctx
        before, after = (self.raw, self.xored) if to_scrambled else (self.xored, self.raw)
        o, s = self.samples[i]
        cut = pos - o
        target = bytes(before[o:o + cut]) + bytes(after[o + cut:o + s])

        cc = av.CodecContext.create(self.codec, "r")
        cc.extradata = self.extradata
        cc.options = {"skip_loop_filter": "all"}
        cc.open()
        _loud()
        with av.logging.Capture() as logs:
            for j in ctx:
                oo, ss = self.samples[j]
                try:
                    cc.decode(av.Packet(bytes(self.base[oo:oo + ss])))
                except Exception:
                    pass
            n0 = len(logs)
            try:
                cc.decode(av.Packet(target))
                cc.decode(None)
            except Exception:
                logs.append((0, "", "exception"))
        self.cache[key] = len(logs) - n0
        return self.cache[key]



# ------------------------------------------------------------------ parallel frame tests
_W = None


def _worker_init(args):
    global _W
    _quiet()
    _W = Refiner(*args)


def _worker_errors(item):
    return _W.errors(*item)


class Tester:
    """Runs frame tests, in parallel on all CPU cores when there are enough of them."""

    def __init__(self, raw, xored, tracks, period, block, phase, fixups, workers=None):
        self.args = (raw, xored, tracks, period, block, phase, tuple(fixups))
        self.local = Refiner(*self.args)
        if workers is None:
            workers = int(os.environ.get("VU_WORKERS", 0)) or min(8, max(1, (os.cpu_count() or 2) - 1))
        self.workers, self.pool, self.cache = workers, None, {}

    def run(self, items):
        todo = sorted({it for it in items if it not in self.cache})
        if self.workers > 1 and len(todo) >= 24:
            if self.pool is None:
                import multiprocessing as mp
                method = "spawn" if os.name == "nt" or os.environ.get("VU_SPAWN") else None
                self.pool = mp.get_context(method).Pool(self.workers, _worker_init, (self.args,))
            res = self.pool.map(_worker_errors, todo, chunksize=max(1, len(todo) // (self.workers * 4)))
        else:
            res = [self.local.errors(*it) for it in todo]
        self.cache.update(zip(todo, res))
        return [self.cache[it] for it in items]

    def close(self):
        if self.pool is not None:
            self.pool.terminate()
            self.pool = None


def search_edges(tester, options, kind, n, log, margin=4):
    """Score residues for one edge kind ('start' or 'end'): options are (period, residue).

    Every option is tested at its edges block after block; options that fall clearly behind the
    best one are dropped early. Returns ``{(period, residue): total_errors}`` for survivors.
    """
    alive = list(options)
    totals = dict.fromkeys(alive, 0)
    to_scrambled = kind == "start"
    rounds = n // min(T for T, _ in alive) + 1
    t0 = time.time()
    for j in range(rounds + 1):
        items, owners = [], []
        for o in alive:
            pos = o[1] + j * o[0]
            if 0 < pos < n:
                items.append((pos, to_scrambled))
                owners.append(o)
        for o, e in zip(owners, tester.run(items)):
            totals[o] += e
        best = min(totals[o] for o in alive)
        alive = [o for o in alive if totals[o] <= best + margin]
        if time.time() - t0 > 15:
            log("     block %ss: %d option(s) left (%d/%d)" % (kind, len(alive), j, rounds))
            t0 = time.time()
    return {o: totals[o] for o in alive}


def _expand(cands, which, exact, cap):
    """(period, residue) options; ``exact`` = edge positions known to the byte (from audio)."""
    out = []
    for c in cands:
        ranges = c.phases if which == "start" else c.end_phases
        if exact:
            rs = {p % c.period for p in exact}
            rs = [r for r in rs if any(a <= r <= b for a, b in ranges)]
        else:
            rs = [r for a, b in ranges for r in range(a, b + 1)]
        out += [(c.period, r) for r in rs]
    if len(out) > cap:  # too wide to test everything: keep the periods with the narrowest ranges
        widths = sorted(cands, key=lambda c: c.width(which))
        keep = {c.period for c in widths[:max(1, len(widths) * cap // len(out))]}
        out = [o for o in out if o[0] in keep][:cap]
    return out


def _edges(T, r, n):
    return [r + j * T for j in range(n // T + 2) if 0 < r + j * T < n]


def _coarse_to_fine(ref, T, tied, to_scrambled, n, keep, samples=12, max_edges=8):
    """Pick the residues whose edge frames look cleanest, zooming in on the best region."""
    tied = sorted(tied)
    probe = [p for p in _edges(T, tied[len(tied) // 2], n) if ref.sample_at(p) is not None][:max_edges]
    offsets = [p - tied[len(tied) // 2] for p in probe]
    cache = {}

    def score(r):
        if r not in cache:
            cache[r] = sum(ref.artifact(r + d, to_scrambled) for d in offsets)
        return cache[r]

    lo, hi = 0, len(tied) - 1
    while True:
        step = max(1, (hi - lo) // samples)
        idx = list(range(lo, hi + 1, step))
        for i in idx:
            score(tied[i])
        best_i = min(idx, key=lambda i: cache[tied[i]])
        if step == 1:
            break
        lo, hi = max(0, best_i - step), min(len(tied) - 1, best_i + step)
    return [r for r, _ in sorted(cache.items(), key=lambda kv: kv[1])[:keep]]


def _shortlist(raw, xored, tracks, scores, fixups, n, per_kind=3):
    """Up to ``per_kind`` starts and ends per period. Large ties are broken by picture quality."""
    out = {}
    periods = {T for T, _ in scores["start"]} & {T for T, _ in scores["end"]}
    for T in periods:
        picks = {}
        for kind in ("start", "end"):
            rs = sorted((v, r) for (t, r), v in scores[kind].items() if t == T)
            low = rs[0][0]
            tied = [r for v, r in rs if v <= low]
            if len(tied) > per_kind:
                other = sorted((v, r) for (t, r), v in scores["end" if kind == "start" else "start"].items()
                               if t == T)[0][1]
                mid = tied[len(tied) // 2]
                ph_guess, en_guess = (mid, other) if kind == "start" else (other, mid)
                ref = Refiner(raw, xored, tracks, T, (en_guess - ph_guess) % T or T, ph_guess, fixups)
                picks[kind] = _coarse_to_fine(ref, T, tied, kind == "start", n, per_kind)
            else:
                picks[kind] = tied[:per_kind] + [r for v, r in rs if v > low][:per_kind - len(tied)]
        out[T] = picks
    combos = []
    for T, pk in out.items():
        for ph in pk["start"]:
            for en in pk["end"]:
                B = (en - ph) % T
                if B:
                    combos.append((T, B, ph))
    return combos


def _rerank_and_verify(raw, xored, tracks, combos, n, log, verify=6):
    ranked = []
    for T, B, ph in combos:
        try:
            ref = Refiner(raw, xored, tracks, T, B, ph)
        except Exception:
            continue
        errs = sum(ref.errors(p, True) for p in _edges(T, ph, n))
        errs += sum(ref.errors(p, False) for p in _edges(T, (ph + B) % T, n))
        ranked.append((errs, T, B, ph))
    ranked.sort()
    if len(ranked) > 1:
        log("   re-ranked %d combination(s); best has %d frame error(s)" % (len(ranked), ranked[0][0]))
    best = None
    for _, T, B, ph in ranked[:verify]:
        errs = full_decode_errors(build(raw, xored, T, B, ph), stop_after=best[0] if best else None)
        if best is None or errs < best[0]:
            best = (errs, T, B, ph)
        if errs == 0:
            break
    return best


def exact_search(raw, xored, tracks, pts, cands, log, workers=None, fixups=(), cap=40000,
                 use_hints=True, keep_margin=2):
    from .detect import pick_middle
    n = len(raw)
    t_start = time.time()
    T0, B0, P0 = pick_middle(cands[len(cands) // 2])
    readable = bytes(build(raw, xored, T0, B0, P0, fixups))

    # 1. audio: classify frames, and locate edges to the byte inside straddling frames
    probe = AudioProbe(raw, xored, tracks, readable)
    exact = {"start": set(), "end": set()}
    if probe.ok:
        apts, straddlers = probe.classify()
        better = find_candidates(sorted(pts + apts), n)
        if better:
            cands = better
        for i in (straddlers[:10] if use_hints else []):
            edges = probe.edge_positions(i)
            kinds = {sc for _, sc in edges}
            if len(kinds) == 1:
                exact["start" if kinds.pop() else "end"].update(p for p, _ in edges)
        log("   audio: %d frames classified, %d edge(s) located exactly"
            % (len(apts), len(exact["start"]) + len(exact["end"])))
    log("   %d possible period(s) left" % len(cands))

    tester = Tester(raw, xored, tracks, T0, B0, P0, fixups, workers)
    try:
        # 2. score block starts and block ends separately (they don't affect each other)
        def options(kind, cs):
            opts = _expand(cs, kind, exact[kind], cap)
            if not opts and exact[kind]:  # audio hint didn't fit any period: ignore it
                opts = _expand(cs, kind, set(), cap)
            return opts

        # the edge kind with fewer options goes first; it usually settles the period,
        # so the other kind only needs testing for the periods that survive
        first = min(("start", "end"), key=lambda k: len(options(k, cands)))
        second = "end" if first == "start" else "start"
        scores = {}
        opts = options(first, cands)
        log("   testing %d block-%s option(s) on %d core(s)..." % (len(opts), first, tester.workers))
        scores[first] = search_edges(tester, opts, first, n, log)
        best_per_T = {}
        for (T, _), v in scores[first].items():
            best_per_T[T] = min(v, best_per_T.get(T, v))
        floor = min(best_per_T.values())
        keep = sorted(best_per_T, key=best_per_T.get)
        keep = {T for T in keep if best_per_T[T] <= floor + keep_margin} or set(keep[:3])
        opts = options(second, [c for c in cands if c.period in keep])
        log("   %d period(s) left; testing %d block-%s option(s)..." % (len(keep), len(opts), second))
        scores[second] = search_edges(tester, opts, second, n, log)
    finally:
        tester.close()

    # 3. shortlist: per period, the best-scoring starts and ends; ties broken by picture quality
    shortlist = _shortlist(raw, xored, tracks, scores, fixups, n)

    # 4. re-rank each combination with a decoder fed by *its own* pattern, then fully decode
    best = _rerank_and_verify(raw, xored, tracks, shortlist, n, log)
    if best is None:
        return None
    errs, T, B, ph = best
    log("   search took %.0f s" % (time.time() - t_start))
    if errs and use_hints:
        log("   not perfect yet (%d errors) - searching again more broadly..." % errs)
        again = exact_search(raw, xored, tracks, pts, cands, log, workers, fixups, cap,
                             use_hints=False, keep_margin=8)
        if again and again[3] == "auto-detected":
            return again
    return T, B, ph, "auto-detected" if errs == 0 else "best match, %d decode errors left" % errs

# Restoring Scrambled MP4 Videos — Handoff Guide for an AI

As of 1 Dec 2026 · written for the `video-unscrambler` project

## 1. Purpose and how to use this guide

A scrambled MP4 from a vault-style app or CapCut is not damaged: every byte is still there. Some byte ranges have been XORed with a one-byte key, and a small tag has been appended. Undo the XOR in exactly the right ranges, drop the tag, and you get the original file back bit for bit, with no re-encoding.

This guide is for an AI (or a developer) handed a new file that won't open. It records what was learned from two real files restored in November 2026, how the pattern was found, and what went wrong along the way. Read sections 2 to 4 to recognise the problem, use section 5 to diagnose a new file by hand, and sections 6 to 8 to find an unknown pattern exactly.

**Golden rules**

- Never modify the original file. Work on a copy and write a new output file.
- The key and the block pattern **change from file to file**. Never assume the numbers from an earlier file.
- "Opens and plays" is not proof. The result must decode with **zero errors** (`ffmpeg -v error -i out.mp4 -f null -` prints nothing). Watch it once too: a few wrong bytes near the end of a frame can slip past the decoder.
- An existing tool does all of this: `video-unscrambler` (section 9). Try it first; this guide explains what it does and how to go further when it can't.

## 2. Symptoms: how to recognise a scrambled file

- No player opens it (Windows, VLC, phones). `file video.mp4` reports just `data`. `ffprobe` fails with "moov atom not found" or "Invalid data".
- The size is normal for a video of that length, so the data hasn't been lost.
- The first bytes look almost, but not quite, like an MP4 header. Example from file 1:

```text
25 25 25 05 43 51 5c 55 4c 56 4a 48 ...   %%%.CQ\ULVJH
```

A real MP4 starts `00 00 00 20 66 74 79 70` (a 32-byte `ftyp` box). Here every byte is that value XOR `0x25`. A run of the same byte where zeros should be (`25 25 25`) is the giveaway for a one-byte XOR key.

- The last 68 bytes contain readable ASCII tags: `bdve`, `crpt` and `size`, which ordinary MP4s never have:

```text
00000044 'bdve'
  00000030 'crpt' 00000001 00000003 <32-byte blob>
  0000000c 'size' 00000044            <- total trailer length = 68
```

- File names seen: long UUID-style names such as `b01852ba-84F6A62E-712F-417c-8CA8-985F85A41B60_video.mp4`. One came from CapCut's project folder: `C:\Users\<user>\AppData\Local\CapCut\User Data\Projects\com.lveditor.draft\<id>\Resources\combination\`.

## 3. The scrambling scheme

The file is a normal MP4 in which fixed-size blocks, repeating at a fixed spacing, are XORed with a one-byte key; then a 68-byte trailer is added. Four unknowns describe it:

```text
offset 0          B                T             T+B              2T
|#################|................|#################|.............|####...  | trailer |
 scrambled block    plain gap        scrambled block   plain gap               68 bytes
 (every byte XOR key)  (copy unchanged)                              bdve/crpt/size: strip it

first block starts at `phase` (0 in both files). Drawn to file 1's proportions
(B = 46% of T); in file 2, B was 95% of T.
```

| Symbol | Meaning | Example (file 1) |
| --- | --- | --- |
| `key` | the byte every scrambled byte was XORed with | `0x25` |
| `T` (period) | distance from the start of one scrambled block to the next | 441,333 bytes |
| `B` (block) | length of each scrambled block | 204,514 bytes |
| `phase` | offset of the first block start | 0 |

Byte `pos` (counting from 0, trailer removed) is scrambled exactly when:

```text
(pos - phase) mod T  <  B
```

To restore it: `out[pos] = data[pos] XOR key` for scrambled bytes; every other byte is copied as is. XOR is its own inverse, so the same function scrambles and unscrambles.

Facts worth knowing:

- Both real files had `phase = 0`, so the first block covers the MP4 header. That is why players can't even recognise the file type. Don't rely on it for a new file.
- `T` and `B` are not round numbers (not 256 KiB etc.) and were not found anywhere in the trailer as plain integers. They look derived per file, probably from the 32-byte `crpt` blob through some hidden calculation. Treat them as unknowns to measure.
- The trailer is metadata only. Strip it: its total length is the last 4 bytes, big-endian (`0x44` = 68), and the trailer starts with a box of type `bdve`.
- Because every byte inside a block uses the same key, a scrambled region of zeros shows up as runs of the key byte. Plain regions look like normal MP4 data.

## 4. Case files: the two real videos restored

Both files used the same scheme with completely different numbers, which is the main lesson: measure every parameter.

| | File 1 | File 2 |
| --- | --- | --- |
| Source | vault / hide app (exported, UUID name) | CapCut project resource folder |
| Size | 20,784,796 bytes (incl. 68-byte trailer) | 20,646,891 bytes (incl. 68-byte trailer) |
| Content | 25 s, 1920×1080 H.264, AAC stereo | 25 s, 1920×1080 H.264, AAC stereo |
| Index (`moov`) | at the end of the file | at the end of the file |
| `key` | `0x25` | `0x2D` |
| `T` (period) | 441,333 | 703,652 |
| `B` (scrambled block) | 204,514 (46% of each period) | 665,541 (95% of each period) |
| Plain gap per period | 236,819 | 38,111 |
| `phase` | 0 | 0 |
| Number of blocks | 48 | 30 |
| Exact detection time (2 CPU cores, from scratch) | about 4 min | 13 s |
| Result | bit-exact, 0 decode errors | bit-exact, 0 decode errors |

Why file 2 was faster: 8 block edges happened to fall inside small audio frames, which give an edge's position to within a few bytes (section 7). File 1 had fewer such lucky edges, so many more candidate positions had to be test-decoded.

Why file 2 was harder to estimate without decoding: it is 95% scrambled, so the plain gaps are small and there are few clean edges to measure from. A guess from structure alone was about 150 bytes off per block and gave 45 decode errors, which showed up as visible glitches.

## 5. Diagnosing a new file, step by step

Do these in order; each step tells you whether you're dealing with the same family of scrambling.

1. **Look at the first and last bytes.** `xxd video.mp4 | head -4` and `tail -c 128 video.mp4 | xxd`. Expect a near-MP4 header and the `bdve`/`crpt`/`size` trailer (section 2).
2. **Find the key from the header.** Bytes 4 to 7 of an MP4 are always `ftyp`, so `key = data[4] XOR ord('f')`. Check that `data[5..7] XOR key == b'typ'`. If bytes 4 to 7 already read `ftyp` but there is a trailer, the header isn't scrambled (phase is not 0): find the key by trying all 255 values against the frame structure (step 6, picking the key that makes the most frames parse).
3. **Strip the trailer.** Read the last 4 bytes as a big-endian length `L`; if bytes `[-L+4 : -L+8]` are `bdve`, drop the last `L` bytes.
4. **XOR everything as a test.** Write `data XOR key` to a scratch file and walk its top-level boxes: you should see `ftyp`, `free`, `mdat`, `moov` with sane sizes. `ffprobe` on it should now show the streams. This proves the key, but the file will not decode cleanly.
5. **Read the error.** Decoding the fully-XORed file gives errors like `Invalid NAL unit size (623191341 > 46897)`. `623191341 = 0x2525252D`: a plain `00 00 00 08` length field that was XORed by mistake. So some regions were never scrambled: you need the block map, not a whole-file XOR.
6. **Map scrambled vs plain regions.** Parse the sample tables in `moov` (`stco`/`co64`, `stsz`, `stsc`) to get every frame's offset and size. For each H.264/H.265 frame, walk its chain of 4-byte NAL lengths in both the raw bytes and the XORed bytes; the version that tiles the frame exactly tells you the state of those length fields. Classify AAC audio frames by test-decoding each one both ways. Sort these known points by offset and look for switches between plain and scrambled.
7. **Spot the period.** Switch positions repeat at a fixed spacing. Starts and ends of scrambled blocks each form their own arithmetic sequence with the same step `T`. Section 6 turns this into exact candidate numbers.
8. **Pin every edge to the byte, build, verify** (sections 7 and 11).

Useful commands:

```bash
# count decode errors (0 lines = clean)
ffmpeg -v error -i out.mp4 -f null - 2>&1 | wc -l
# compare two files packet by packet (identical output = same video)
ffmpeg -v error -i a.mp4 -map 0 -c copy -f framemd5 - > a.md5
# phone-friendly copy: move the index to the front, no re-encode
ffmpeg -i out.mp4 -map 0 -c copy -movflags +faststart out_fast.mp4
```

## 6. Finding candidate patterns from structure (no decoding)

This stage takes about 5 seconds on a 20 MB file and cuts the possibilities from millions to a few dozen periods, each with a narrow range for where blocks start and end.

**Known points.** A known point is `(offset, length, scrambled?)`: a byte range whose state is certain.

- *Video:* each frame (sample) is a chain of `[4-byte length][NAL unit]` records that must tile it exactly. Read the length size from `avcC` (byte 4 of its payload, low 2 bits, +1) or `hvcC`; it is almost always 4. If the chain parses only in the raw bytes, its length fields are plain; only in the XORed bytes, scrambled.
- *Mixed frames:* if it parses neither way, a block edge falls inside the frame. Parse it again allowing the reading to switch between raw and XORed (at most two switches): this classifies each length field and pins the edge between two of them.
- *Audio:* decode each AAC frame alone, raw and XORed (needs PyAV). One way works = known point. Neither works = an edge falls inside it, which is very valuable (section 7).
- *Header:* bytes 0 to 7 are scrambled if the key came from the header, plain otherwise.

**Flips.** Sort the points. Between a plain point and the next scrambled point lies a block *start*; between scrambled and plain, a block *end*. Each flip is an interval `(lo, hi)` that must contain the edge.

**Candidate periods.** Take the two tightest start intervals: the distance between them is a whole number of periods, so `T` lies in `[dlo/m, dhi/m]` for m = 1, 2, 3, and so on. Do the same for ends and intersect. Then drop every `T` for which the start intervals, taken modulo `T`, have no common value (same for ends).

**Circle test (the strongest filter).** For a candidate `T`, place every known point at `offset mod T` on a circle. Under the model, scrambled points must form one unbroken arc and plain points the rest: going round the circle, the state may change exactly twice. If it changes more, `T` is impossible. The two change points also give the residue ranges for block starts (the phase) and block ends (`phase + B`).

A mistake to avoid: don't assume a minimum period from the longest run of same-state points. Two scrambled points can have an unobserved plain gap between them. This shortcut silently excluded the true period of file 1.

Without PyAV you can stop here and take the middle of each range. That is fast, but expect it to be hundreds of bytes off and leave glitches, as happened with file 2. Label such output as partial.

## 7. Pinning the edges to the exact byte (PyAV)

An edge usually falls inside a large compressed frame, where the structure can't show the exact byte. Test-decoding settles it. You need Python with `pip install av numpy`.

1. **Audio edges first (cheapest, most precise).** For each AAC frame that decodes neither way, try every split point `k` inside it: bytes before `k` in one state, after `k` in the other. Decode it with its 6 neighbouring frames in front, and keep the splits whose decoded audio is smooth (low mean absolute difference between consecutive samples). The quietest splits cluster within a few bytes of the true edge. In file 1 this gave 3,089,329 to 3,089,338 for an edge at 3,089,331.
2. **Use the exact edges as constraints.** An exact start position `p` forces `phase ≡ p (mod T)`; an exact end forces `phase + B ≡ p (mod T)`. This can cut thousands of options to a handful.
3. **Score starts and ends separately.** A block start depends only on `(T, phase)` and an end only on `(T, end)`, so they can be scored independently: options are added, not multiplied. Score whichever kind has fewer options first. It usually settles `T`, so the other kind only needs testing for the surviving periods.
4. **Frame test.** For a candidate edge at `pos`, take the video frame containing `pos`, build it with the switch exactly at `pos`, and decode it after its keyframe plus about 4 preceding frames. Count decoder errors (capture libav's log at ERROR level). Sum over every edge of the option, block after block, and drop options whose total falls more than about 4 behind the best.
5. **Re-rank with self-consistent context.** The context frames themselves come from a guessed pattern, so a wrong guess adds noise. For the top few combinations, rebuild the context from *that* combination's own pattern and score again.
6. **Verify with a full decode.** Build the whole file for the best few combinations and decode everything. Accept only zero errors. If none is clean, search again without the audio hints and with wider margins before giving up.

**Parallelism.** Frame tests are independent, so run them on all CPU cores (Python `multiprocessing`). On Windows the start method is *spawn*: the module that calls `main()` needs an `if __name__ == "__main__":` guard. Two cores nearly halved the time (464 s to 253 s for file 1).

## 8. Pitfalls and lessons learned

Each of these cost real time on the two files. Avoid them.

| Pitfall | What happened | Do this instead |
| --- | --- | --- |
| Reusing the last file's pattern | File 2's key and pattern differed entirely; the stored pattern simply didn't fit | Always check the pattern against the known points; treat stored ones as a fast-path guess only |
| Estimating without decoding | Middle-of-range guess was about 150 bytes off per block: 45 decode errors, visible glitches | Pin edges with PyAV; never label an estimate as fixed |
| Reading error positions from a remuxed file | `-movflags +faststart` moves data, so packet offsets no longer matched the source file and errors seemed to sit inside blocks | Locate errors on a file built from the pattern *before* any remux |
| Trusting single-frame error counts | A frame decoded with little context reports a couple of errors even when correct (missing references) | Use them only to compare options; confirm with self-consistent re-ranking and a full decode |
| "0 errors" taken as proof | In a stress test, a pattern 309 bytes off per block still decoded with 0 errors: wrong bytes near the end of a frame can pass the decoder's checks | Also compare pictures (an edge frame against its previous frame); watch the result once |
| Index (`moov`) split by an edge | When `moov` sits at the front, an edge can fall inside it; a parse that only checked sample tables accepted a corrupted index | Validate the whole box tree (types printable, sizes add up, `avcC` sane) and choose the split that matches the predicted edges |
| Minimum-period shortcut | "Period must exceed longest scrambled run + longest plain run" excluded the truth, because runs can hide unobserved gaps | Rely on the circle test instead |
| Too few blocks | On 2 MB test clips with about 7 blocks, 3 of 21 random patterns were detected slightly wrong | Expect less certainty on short files; check the output by eye |
| Full combinatorial search | Testing every (start, end) pair was far too slow (15+ minutes, timed out) | Score starts and ends separately, prune early, run in parallel |

The general lesson: the decoder is a good comparator but an imperfect judge. Combine structure (exact), audio (precise), video decode errors (relative) and a final full decode, and keep originals until the output has been watched.

## 9. The existing tool: video-unscrambler v2.0

Everything in sections 5 to 7 is implemented in a Python package kept at `D:\video-unscrambler` (GitHub: [`Zmy-Shaurya/Capcut-compound-clip-unscrambler`](https://github.com/Zmy-Shaurya/Capcut-compound-clip-unscrambler)). Try it before writing anything new.

**Run it**

```bash
pip install av numpy            # needed for exact detection
python -m video_unscrambler video.mp4                 # from the src/ folder
python -m video_unscrambler "D:\folder" --out "D:\fixed"
# Windows: drag files onto scripts\windows\Fix Video (drag files here).bat
```

| Option | Effect |
| --- | --- |
| `--auto` | ignore stored patterns, detect from scratch |
| `--no-refine` | structure-only estimate, no decoding (fast, usually partial) |
| `-j N` | CPU cores to use (default: all but one) |
| `-o DIR` | output folder (default: next to the original) |
| `--diagnose` | no fixing: writes `name_report.json` with the file's structure (key, trailer, boxes, block-edge intervals, candidate periods); safe to share |

**Output:** `name_fixed.mp4` only when the result decodes with 0 errors; otherwise `name_PARTIAL.mp4` and a message. The log prints the key, period, block and phase found, so a new pattern can be recorded.

**Code map** (`src/video_unscrambler/`)

| File | What it does |
| --- | --- |
| `core.py` | XOR, trailer stripping, key from header, `apply_pattern(raw, xored, T, B, phase)`, stored patterns |
| `mp4.py` | box walking, sample tables, NAL chain parsing (plain, scrambled, mixed), index validation |
| `detect.py` | known points, flips, candidate periods, circle test |
| `refine.py` | audio probe and edge splits, frame tests, parallel search, re-ranking, full-decode check |
| `fixer.py` | key fallback, reading a split index, verification, `_fixed` / `_PARTIAL` naming |
| `cli.py` | command line |

**Known limits:** very short files with only a few blocks can be detected slightly wrong (3 of 21 random stress tests on 2 MB clips). It does not handle multi-byte keys, uneven block spacing, or real encryption (section 10).

## 10. If the new file is different

First run `--diagnose` and read its verdict, then run the tool with `--auto`. If it reports `_PARTIAL` or "couldn't work out the scrambling pattern", find which assumption broke. Each row below is a variant not seen yet, how to recognise it, and how to adapt.

| Variant | How to recognise it | How to adapt |
| --- | --- | --- |
| Same scheme, new numbers | Key found from header, structure scan finds candidates | Nothing: the tool handles it. Record the new key/T/B/phase |
| Header not scrambled (phase ≠ 0) | Bytes 4 to 7 already read `ftyp`, trailer present, file still won't decode | Find the key by trying all 255 against the NAL chains (tool does this) |
| Multi-byte (repeating) key | Header XOR `ftyp` gives 2 or 4 *different* key bytes; zeros show a repeating 2 or 4-byte pattern | XOR with `key[(pos - block_start) % len]` or `key[pos % len]`; test both alignments on the NAL chains |
| Uneven block spacing | No period passes the circle test, but flips are clearly visible | Drop the periodic model: locate each flip on its own (audio splits, frame tests within each flip interval) and build a per-file block map |
| Different or no trailer | Last bytes aren't `bdve`/`crpt`/`size` | Find where `moov` (or `mdat`) ends using the XORed box walk; anything after the last box is trailer |
| Other containers (MOV, M4A, 3GP) | Brands like `qt  ` or `M4A ` in `ftyp` | Same box format; the tool's parser should work. Audio-only files need a different detector (no NAL chains): use AAC frame classification alone |
| HEVC / H.265 video | `hvc1` or `hev1` sample entry | Supported: NAL length size comes from `hvcC` |
| Real encryption (AES etc.) | XOR-ing with any single byte never yields `ftyp`; data looks uniformly random everywhere; no structure in any region | Not recoverable without the key. Recover the original from the app instead (export or share "as original", or use the app's own export) |

If the source is CapCut, the simplest fix may be to export the video from CapCut itself. Its project `Resources` folder holds scrambled copies meant only for CapCut.

## 11. Verification checklist and reference code

A restored file counts as done only when all of these hold:

- [ ] `ffmpeg -v error -i out.mp4 -f null -` prints nothing (0 errors, video and audio)
- [ ] `ffprobe` shows the expected duration, resolution and both streams
- [ ] Frames grabbed from start, middle and end look clean (`ffmpeg -i out.mp4 -vf "select='eq(n,45)+eq(n,300)+eq(n,600)',tile=3x1" -frames:v 1 check.jpg`)
- [ ] The video was watched once, end to end, before the original was deleted
- [ ] The key, T, B and phase are recorded, so the pattern can be reused for a re-run

Minimal restore code, once the four numbers are known (Python, standard library only):

```python
import struct

def restore(path_in, path_out, key, T, B, phase=0):
    data = open(path_in, "rb").read()
    # 1. strip the bdve/crpt/size trailer (last 4 bytes = its length)
    if data[-8:-4] == b"size":
        tlen = struct.unpack(">I", data[-4:])[0]
        if data[-tlen + 4:-tlen + 8] == b"bdve":
            data = data[:-tlen]
    # 2. XOR only the scrambled blocks: (pos - phase) % T < B
    xored = data.translate(bytes(b ^ key for b in range(256)))
    out = bytearray(data)
    start = (phase % T) - T
    while start < len(data):
        a, b = max(start, 0), min(start + B, len(data))
        if b > a:
            out[a:b] = xored[a:b]
        start += T
    open(path_out, "wb").write(out)

# file 1: restore("in.mp4", "out.mp4", 0x25, 441333, 204514)
# file 2: restore("in.mp4", "out.mp4", 0x2D, 703652, 665541)
```

Key from the header, and the NAL-chain test used to classify frames:

```python
def key_from_header(data):
    k = data[4] ^ ord("f")
    return k if bytes(x ^ k for x in data[4:8]) == b"ftyp" else None

def nal_chain_ok(buf, offset, size, L=4):
    p, end = offset, offset + size
    while p < end:
        n = int.from_bytes(buf[p:p + L], "big")
        if n == 0 or p + L + n > end:
            return False
        p += L + n
    return True   # frame tiles exactly: these length fields are in this state
```

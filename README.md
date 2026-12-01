# video-unscrambler

[![tests](https://github.com/Zmy-Shaurya/Capcut-compound-clip-unscrambler/actions/workflows/tests.yml/badge.svg)](https://github.com/Zmy-Shaurya/Capcut-compound-clip-unscrambler/actions/workflows/tests.yml)
![python](https://img.shields.io/badge/python-3.10%2B-blue)
![license](https://img.shields.io/badge/license-MIT-green)

Restore MP4 videos that **won't open** because an app scrambled them. Seen so far: vault / "hide
photos & videos" apps, and CapCut's project folder (`AppData\Local\CapCut\...\Resources`).

Such files look like random data to every player: `file video.mp4` says just `data`, and
Windows, VLC and phones refuse to play them. The footage is still all there, though.
It has only been XOR-scrambled in blocks. This tool undoes that, with no re-encoding and no
quality loss.

## Quick start

**Windows:** drag videos (or a whole folder) onto
[`scripts/windows/Fix Video (drag files here).bat`](scripts/windows/). A fixed copy appears
next to each one as `name_fixed.mp4`. Originals are never modified.

**Any OS:**

```bash
pip install .                      # or: pip install ".[refine]"  (see below)
video-unscrambler video.mp4
video-unscrambler "D:\Videos\scrambled" --out "D:\Videos\fixed"
```

Or without installing: `python -m video_unscrambler ...` from the `src/` folder.

| Option | What it does |
|---|---|
| `-o, --out DIR` | Write fixed files to `DIR` instead of next to the originals |
| `--auto` | Ignore the known pattern and detect it from scratch |
| `--no-refine` | Don't test-decode: fast estimate, usually `_PARTIAL` |
| `-j N` | CPU cores to use (default: all but one) |
| `--diagnose` | Don't fix: write `name_report.json` (structure only, safe to share in an issue) |

## Requirements

- **Python 3.10+.** The core tool has no dependencies.
- *Optional:* **ffmpeg** on `PATH`. Each output is then checked to decode with 0 errors
  and remuxed with `+faststart` so it starts instantly on phones and the web.
- **Recommended:** **PyAV** (`pip install ".[refine]"`, or `pip install av numpy`). The key and block
  pattern change from file to file, and PyAV lets the tool find each new pattern *exactly*
  (usually in under a minute). Without it the pattern is only estimated and some frames may glitch.

## How the scrambling works

```
offset 0         B               T              T+B             2T
|################|...............|################|...............|#####...
 scrambled block  untouched bytes  scrambled block  untouched ...
 (every byte XOR key)

... end of file:  [ 'bdve' [ 'crpt' 32-byte blob ] [ 'size' 68 ] ]  <- 68-byte trailer
```

- Every byte inside a scrambled block is XORed with a one-byte key.
- Blocks of `B` bytes repeat every `T` bytes, starting at some offset. **All three numbers, and
  the key, change from file to file** (seen: `0x25 / 204,514 / 441,333`, `0x2D / 665,541 / 703,652`).
- Because the first block usually covers the MP4 header, players can't even recognise the file.

### How the tool finds the pattern

1. **Key:** read from the scrambled `ftyp` header, or, if the header isn't scrambled, found by
   trying all 255 keys against the frame structure.
2. **Structure scan (no decoding, ~5 s):** every H.264/H.265 frame is a chain of length-prefixed
   NAL units, and every AAC frame either decodes or doesn't. Each one shows whether its bytes are
   scrambled. On a circle of circumference `T`, all scrambled points must form a single arc; only
   a few dozen periods pass that test, each with a narrow range for block starts and ends.
3. **Exact search (PyAV):** audio frames that straddle a block edge give that edge to the byte.
   The remaining options are scored by test-decoding the video frames that contain block edges,
   in parallel on all CPU cores. Starts and ends are scored separately.
4. **Verification:** the best candidates are fully decoded. A file is only called fixed when
   it decodes with **zero errors**.

Typical time: 10 seconds to a few minutes per video, depending on how many block edges land
in audio frames. See [docs/how-it-works.md](docs/how-it-works.md) for details.

### Output

| File | Meaning |
|---|---|
| `name_fixed.mp4` | Restored and verified: decodes with 0 errors (see Limits for tiny files) |
| `name_PARTIAL.mp4` | Best effort, still has decode errors (e.g. PyAV missing). Never labelled as fixed |

### Limits

- Works on any key, period, block length and start offset of this XOR-block scheme. Verified
  exactly on real 20 MB phone/CapCut videos with 30-50 scrambled blocks.
- **Very short files with only a few blocks** (e.g. a 2 MB clip with 7 blocks) give the tool
  little to measure. It may then pick a pattern that is a few hundred bytes off. These results
  are usually labelled `_PARTIAL`, but in rare cases a small error near the end of a frame
  slips past the decoder's checks. **Watch the result once** before deleting the original.
- It cannot undo real encryption (e.g. AES with a secret key). If an app switches to that, no
  tool can recover the video without the key, and this one will say it couldn't find a pattern.

## Use as a library

```python
from video_unscrambler import unscramble_bytes, fix_file

fix_file("video.mp4")                     # writes video_fixed.mp4
res = unscramble_bytes(open("video.mp4", "rb").read())
print(res.key, res.period, res.block, res.phase)   # 37 441333 204514 0
```

## Project layout

```
src/video_unscrambler/
    core.py      XOR key, trailer, block pattern
    mp4.py       minimal MP4 box / sample-table parser
    detect.py    structure scan: candidate periods / edge ranges, no decoding
    refine.py    exact search by test-decoding audio + video frames, multi-core (PyAV)
    fixer.py     high-level API: unscramble_bytes(), fix_file()
    diagnose.py  privacy-safe structure report (--diagnose)
    cli.py       command-line interface
scripts/windows/ drag-and-drop launcher
tests/           pytest suite (generates its own synthetic clips with ffmpeg)
docs/            technical write-up
```

## Documentation

| File | For |
| --- | --- |
| [docs/how-it-works.md](docs/how-it-works.md) | short technical write-up |
| [docs/AI-HANDOFF-GUIDE.md](docs/AI-HANDOFF-GUIDE.md) | full guide for a person or AI fixing a file with a new pattern |
| [AGENTS.md](AGENTS.md) | rules and code map for AI coding agents |
| [CONTRIBUTING.md](CONTRIBUTING.md) | reporting new patterns, adding them, running tests |

## Development

```bash
pip install -e ".[dev,refine]"
pytest
```

Tests generate a synthetic clip with ffmpeg and scramble it themselves. No real footage is
stored in the repo, so please don't commit personal videos (`*.mp4` is git-ignored).

## Contributing a new pattern

If a file isn't fixed, run `--diagnose` and open an issue with the report: it has no video content.
See [CONTRIBUTING.md](CONTRIBUTING.md).

## Disclaimer

Intended for recovering **your own** videos. It isn't affiliated with any app.

## License

[MIT](LICENSE)

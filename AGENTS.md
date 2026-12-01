# AGENTS.md: instructions for AI coding agents

You are working on **video-unscrambler**, a tool that restores MP4 videos scrambled by vault-style
apps and CapCut (XOR-scrambled blocks plus a 68-byte `bdve`/`crpt`/`size` trailer).

## Read first

1. [`docs/AI-HANDOFF-GUIDE.md`](docs/AI-HANDOFF-GUIDE.md): the scheme, both solved case files,
   the detection method, every pitfall hit so far, and what to do when a file is different.
2. [`docs/how-it-works.md`](docs/how-it-works.md): shorter technical write-up.

## Hard rules

- **Never modify a user's original video.** Always write a new file (`<name>_fixed.mp4` / `<name>_PARTIAL.mp4`).
- **Never commit real videos** (`*.mp4`, `*.mov` are git-ignored). Tests generate synthetic clips with ffmpeg.
- **Never assume a pattern from an earlier file.** Key, period, block length and phase change per file.
- **"0 decode errors" is necessary, not sufficient.** Only call a file fixed when it decodes cleanly *and*
  you have looked at frames from it. Never weaken the `_fixed` / `_PARTIAL` labelling rule.
- Keep the core dependency-free (standard library). PyAV + numpy are optional (`[refine]` extra).

## Layout

| Path | Purpose |
| --- | --- |
| `src/video_unscrambler/core.py` | XOR, trailer, key from header, `apply_pattern`, `KNOWN_PATTERNS` |
| `src/video_unscrambler/mp4.py` | MP4 box / sample-table parsing, NAL chains, index validation |
| `src/video_unscrambler/detect.py` | known points, flips, candidate periods, circle test |
| `src/video_unscrambler/refine.py` | exact search with PyAV: audio edges, frame tests, multi-core, re-ranking, full-decode check |
| `src/video_unscrambler/fixer.py` | high-level API, key fallback, split index, verification, output naming |
| `src/video_unscrambler/diagnose.py` | privacy-safe JSON report (`--diagnose`) |
| `src/video_unscrambler/cli.py` | command line |
| `scripts/windows/` | drag-and-drop launcher |
| `tests/` | pytest suite; `test_random_patterns.py` is the slow stress test |

## Commands

```bash
pip install -e ".[dev,refine]"                       # dev setup
pytest tests/test_core.py tests/test_unscramble.py   # quick suite (~2 min)
pytest                                               # everything incl. random-pattern stress tests (slow)
python -m video_unscrambler --diagnose FILE          # structure report, no fixing
python -m video_unscrambler --auto -j 4 FILE         # detect from scratch on 4 cores
```

## When a user brings a new file

1. Run `--diagnose` and read the verdict.
2. Run the tool normally (PyAV installed). If it prints `FIXED ... 0 errors`, grab frames and look at them.
3. If it is `_PARTIAL` or fails, follow section 10 of the handoff guide to find which assumption broke.
4. When a new pattern is confirmed, add `(period, block)` to `KNOWN_PATTERNS` with a comment
   (key, source app) and record it in the case-file table of the handoff guide.

## Known open problems

- Short files with few blocks can be detected slightly wrong (3 of 21 stress tests, marked `xfail`).
- Not supported yet: multi-byte keys, uneven block spacing. Real encryption (AES) is out of scope.

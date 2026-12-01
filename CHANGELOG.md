# Changelog

## 2.1.1 - 2026-12-01
- CI: Python 3.9 is gone from GitHub's Ubuntu 26.04 runners (end of life). Now tests 3.10 and 3.13,
  installs ffmpeg with apt / choco; the project requires Python 3.10+.
- Links point to the real repo, `Zmy-Shaurya/Capcut-compound-clip-unscrambler`.

## 2.1.0 - 2026-12-01
- `--diagnose`: writes a privacy-safe `<name>_report.json` (structure only) to share in issues.
- Docs for people and AI agents: `docs/AI-HANDOFF-GUIDE.md`, `AGENTS.md`, `CLAUDE.md`, `CONTRIBUTING.md`.
- GitHub issue templates (new pattern, bug) and a pull-request checklist; `requirements.txt`.
- CI runs the quick test suite (the random-pattern stress tests are slow; run them locally).

## 2.0.0 - 2026-11-24
- **Any block pattern**: period, block length *and* start offset are all measured from the file;
  nothing is assumed (earlier versions assumed blocks start at byte 0).
- Key is recovered from the frames when the header itself isn't scrambled.
- Frames and the index that switch state part-way through are parsed too.
- New consistency check (all scrambled points must form one arc per period) cuts candidates
  from thousands to dozens in seconds, without decoding anything.
- Starts and ends of blocks are searched separately; the side with fewer options goes first.
- Frame tests run on all CPU cores (`-j N` to choose).
- **Fail-safe output**: `_fixed.mp4` only when the result decodes with zero errors, otherwise
  `_PARTIAL.mp4` with a clear message. A broader second search runs before giving up.
- Stress tests with random keys / periods / block lengths / offsets, and clips without audio.
- Known limitation: very short clips with only a few blocks can be detected slightly wrong
  (3 of 21 stress cases); those tests are marked as expected failures.

## 1.1.0 - 2026-11-24
- Patterns vary per file (key, period and block length all change), so auto-detection is now the main path.
- Exact detection with PyAV now also test-decodes audio frames, and finds block edges to the byte
  inside audio frames that straddle them, which shrinks the search dramatically (16 s instead of 15+ min).
- Candidates are compared against each other, and the winner is confirmed by a full decode of the file.
- Added a second known pattern (CapCut project resources, key 0x2D).

## 1.0.0 - 2026-11-24
- First release: restores MP4s scrambled with block-XOR + `bdve`/`crpt` trailer.
- Known pattern: key 0x25, 204,514 scrambled bytes every 441,333.
- Automatic detection of new patterns, with exact PyAV-based fine-tuning.
- Windows drag-and-drop launcher, CLI and Python API.

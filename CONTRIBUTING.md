# Contributing

Thanks for helping. The most valuable contribution is **a file the tool can't fix yet**, described
without sharing the video itself.

## Report a new scramble pattern

1. Run the diagnose mode. It writes `<name>_report.json` next to the file:

   ```bash
   python -m video_unscrambler --diagnose path/to/video.mp4
   ```

   The report holds only the file's structure (key, trailer bytes, box layout, track summary,
   where scrambled and plain regions switch). It contains no picture or sound, so it is safe to share.
2. Open an issue with the **New scramble pattern** template and attach the report.
3. Say which app the file came from, and what the tool printed when you tried to fix it.

Please **don't upload personal videos** to issues.

## Add a confirmed pattern

When the tool reports `FIXED ... (verified: decodes with 0 errors)` with a new `period` and
`block`, add them to `KNOWN_PATTERNS` in `src/video_unscrambler/core.py` with a comment naming the
key and the source app, add a row to the case-file table in `docs/AI-HANDOFF-GUIDE.md`, and note it in
`CHANGELOG.md`.

## Development

```bash
pip install -e ".[dev,refine]"
pytest tests/test_core.py tests/test_unscramble.py   # quick (~2 min)
pytest                                               # full, incl. slow random-pattern stress tests
```

Tests need `ffmpeg` on PATH; they generate their own synthetic clips. Before opening a pull request:

- the quick suite passes
- no real videos are added (`*.mp4` is git-ignored for a reason)
- behaviour changes are described in `CHANGELOG.md`
- the rule "`_fixed` only at 0 decode errors" is kept

See [AGENTS.md](AGENTS.md) for the code map and [docs/AI-HANDOFF-GUIDE.md](docs/AI-HANDOFF-GUIDE.md)
for how detection works.

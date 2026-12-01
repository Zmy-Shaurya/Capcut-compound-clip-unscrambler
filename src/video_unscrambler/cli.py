"""Command-line interface:  video-unscrambler FILE_OR_FOLDER [...]"""
import argparse
import functools
import os
import sys

from . import __version__
from .fixer import fix_file

VIDEO_EXTS = (".mp4", ".mov", ".m4v")


def collect(paths):
    files = []
    for p in paths:
        if os.path.isdir(p):
            files += [os.path.join(p, f) for f in sorted(os.listdir(p))
                      if f.lower().endswith(VIDEO_EXTS)
                      and not f.lower().endswith(("_fixed.mp4", "_partial.mp4", "_unscrambling.mp4"))]
        elif os.path.isfile(p):
            files.append(p)
        else:
            print("Not found: %s" % p)
    return files


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="video-unscrambler",
        description="Restore MP4 videos scrambled by vault / 'hide files' apps.")
    ap.add_argument("paths", nargs="+", metavar="FILE_OR_FOLDER",
                    help="scrambled videos, or folders containing them")
    ap.add_argument("-o", "--out", metavar="DIR",
                    help="write fixed files here (default: next to each original)")
    ap.add_argument("--auto", action="store_true",
                    help="ignore the known patterns and detect from scratch")
    ap.add_argument("--no-refine", action="store_true",
                    help="don't test-decode (fast estimate; may leave glitches)")
    ap.add_argument("-j", "--workers", type=int, metavar="N",
                    help="CPU cores to use for detection (default: all but one)")
    ap.add_argument("--diagnose", action="store_true",
                    help="don't fix: write <name>_report.json (structure only, safe to share)")
    ap.add_argument("-V", "--version", action="version", version="%(prog)s " + __version__)
    args = ap.parse_args(argv)

    log = functools.partial(print, flush=True)
    files = collect(args.paths)
    if args.diagnose:
        from .diagnose import write_report
        for f in files:
            write_report(f, args.out, log)
        return 0
    status = [fix_file(f, args.out, args.auto, not args.no_refine, log, args.workers)[1] for f in files]
    fixed = status.count("fixed") + status.count("unverified")
    partial, failed = status.count("partial"), status.count("failed")
    log("\nDone: %d fixed, %d partial, %d failed (of %d)." % (fixed, partial, failed, len(files)))
    return 0 if fixed == len(files) else 1 if fixed or partial else 2


if __name__ == "__main__":
    sys.exit(main())

"""Restore MP4 videos scrambled by vault / "hide files" apps."""
__version__ = "2.1.0"

from .core import KNOWN_PATTERNS, scramble  # noqa: E402
from .fixer import Result, UnscrambleError, fix_file, unscramble_bytes  # noqa: E402

__all__ = ["KNOWN_PATTERNS", "Result", "UnscrambleError", "fix_file", "scramble",
           "unscramble_bytes", "__version__"]

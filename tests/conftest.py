import shutil
import subprocess

import pytest

FFMPEG = shutil.which("ffmpeg")


def _make_clip(path, audio=True, seconds=6):
    cmd = [FFMPEG, "-v", "error", "-y",
           "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=%d" % seconds]
    if audio:
        cmd += ["-f", "lavfi", "-i", "sine=frequency=440:duration=%d" % seconds]
    cmd += ["-c:v", "libx264", "-b:v", "3M", "-g", "60", "-pix_fmt", "yuv420p"]
    cmd += ["-c:a", "aac", "-shortest"] if audio else []
    subprocess.run(cmd + [str(path)], check=True)
    return path.read_bytes()


@pytest.fixture(scope="session")
def sample_mp4(tmp_path_factory):
    """A small synthetic H.264 + AAC clip (no real footage is ever committed)."""
    if not FFMPEG:
        pytest.skip("ffmpeg not installed")
    return _make_clip(tmp_path_factory.mktemp("media") / "sample.mp4")


@pytest.fixture(scope="session")
def silent_mp4(tmp_path_factory):
    """Same, but without an audio track (detection must work from video alone)."""
    if not FFMPEG:
        pytest.skip("ffmpeg not installed")
    return _make_clip(tmp_path_factory.mktemp("media") / "silent.mp4", audio=False)


def frame_hashes(path):
    """Per-packet MD5s of every stream, so two files can be compared exactly."""
    out = subprocess.run([FFMPEG, "-v", "error", "-i", str(path), "-map", "0", "-c", "copy",
                          "-f", "framemd5", "-"], capture_output=True, text=True, check=True).stdout
    return [line for line in out.splitlines() if not line.startswith("#")]

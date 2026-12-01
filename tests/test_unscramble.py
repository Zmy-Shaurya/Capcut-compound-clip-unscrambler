import pytest

from video_unscrambler import KNOWN_PATTERNS, UnscrambleError, fix_file, scramble, unscramble_bytes
from video_unscrambler.cli import main

from .conftest import frame_hashes


def quiet(*_a, **_k):
    pass


def test_known_pattern_exact(sample_mp4):
    period, block = KNOWN_PATTERNS[0]
    res = unscramble_bytes(scramble(sample_mp4, 0x25, period, block), log=quiet)
    assert res.how == "known pattern"
    assert (res.period, res.block, res.key, res.trailer_len) == (period, block, 0x25, 68)
    assert res.data == sample_mp4


def test_new_pattern_detected(sample_mp4):
    """A pattern the tool has never seen: different key, period and block length."""
    pytest.importorskip("av")
    res = unscramble_bytes(scramble(sample_mp4, 0x5A, 60013, 27011), log=quiet, workers=1)
    assert res.how == "auto-detected"
    assert (res.period, res.block) == (60013, 27011)
    assert res.data == sample_mp4


def test_unscrambled_file_rejected(sample_mp4):
    with pytest.raises(UnscrambleError):
        unscramble_bytes(sample_mp4, log=quiet)


def test_not_mp4_rejected():
    with pytest.raises(UnscrambleError):
        unscramble_bytes(b"\x00" * 4096, log=quiet)


def test_partial_output_is_labelled(sample_mp4, tmp_path):
    """Without exact detection, a result that doesn't decode cleanly must not be called fixed."""
    src = tmp_path / "clip.mp4"
    src.write_bytes(scramble(sample_mp4, 0x33, 50021, 30011))
    out, status = fix_file(str(src), str(tmp_path / "out"), refine=False, log=quiet)
    assert status in ("fixed", "partial")
    assert out.endswith("_fixed.mp4" if status == "fixed" else "_PARTIAL.mp4")
    if status == "fixed":
        assert frame_hashes(out) == frame_hashes_bytes(sample_mp4, tmp_path)


def frame_hashes_bytes(data, tmp_path):
    p = tmp_path / "ref.mp4"
    p.write_bytes(data)
    return frame_hashes(p)


def test_cli_folder(sample_mp4, tmp_path):
    period, block = KNOWN_PATTERNS[0]
    src = tmp_path / "in"
    src.mkdir()
    (src / "clip.mp4").write_bytes(scramble(sample_mp4, 0x25, period, block))
    (tmp_path / "orig.mp4").write_bytes(sample_mp4)
    assert main([str(src), "--out", str(tmp_path / "out")]) == 0
    fixed = tmp_path / "out" / "clip_fixed.mp4"
    assert fixed.exists()
    assert frame_hashes(fixed) == frame_hashes(tmp_path / "orig.mp4")


def test_diagnose_report(sample_mp4, tmp_path):
    import json

    from video_unscrambler.diagnose import write_report
    src = tmp_path / "clip.mp4"
    period, block = KNOWN_PATTERNS[0]
    src.write_bytes(scramble(sample_mp4, 0x25, period, block))
    report = json.loads(open(write_report(str(src), log=quiet)).read())
    assert report["key_from_header"] == "0x25"
    assert report["trailer"]["length"] == 68
    assert "matches a known pattern" in report["verdict"]
    (tmp_path / "plain.mp4").write_bytes(sample_mp4)
    plain = json.loads(open(write_report(str(tmp_path / "plain.mp4"), log=quiet)).read())
    assert plain["verdict"].startswith("not scrambled")

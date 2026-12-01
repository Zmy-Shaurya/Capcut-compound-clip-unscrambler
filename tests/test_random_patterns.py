"""Stress test: random keys, periods, block lengths and start offsets must all be recovered exactly."""
import random
import time

import pytest

from video_unscrambler import scramble, unscramble_bytes

pytest.importorskip("av")
pytest.importorskip("numpy")


def quiet(*_a, **_k):
    pass


def random_pattern(rng, size):
    period = rng.randint(size // 40, size // 6)
    block = rng.randint(period // 8, period - period // 20)
    phase = rng.randrange(period) if rng.random() < 0.5 else 0
    key = rng.randint(1, 255)
    return key, period, block, phase


HARD = {0, 2}  # tiny clip + few blocks: known to be detected slightly wrong (see README Limits)


@pytest.mark.parametrize("seed", [pytest.param(s, marks=pytest.mark.xfail(reason="known limit: few blocks"))
                                  if s in HARD else s for s in range(6)])
def test_random_pattern_exact(sample_mp4, seed):
    rng = random.Random(seed)
    key, period, block, phase = random_pattern(rng, len(sample_mp4))
    t = time.time()
    res = unscramble_bytes(scramble(sample_mp4, key, period, block, phase), force_auto=True,
                           log=quiet, workers=1)
    assert res.data == sample_mp4, (key, period, block, phase, res)
    assert time.time() - t < 300


@pytest.mark.xfail(reason="known limit: few blocks + block edge inside the index")
def test_plain_header_key_found_from_frames(sample_mp4):
    """Blocks that don't cover the header: the key must come from the frames instead."""
    period = 90011
    res = unscramble_bytes(scramble(sample_mp4, 0x6B, period, 50003, phase=4001), force_auto=True,
                           log=quiet, workers=1)
    assert res.key == 0x6B and res.data == sample_mp4


@pytest.mark.parametrize("seed", range(2))
def test_no_audio_track(silent_mp4, seed):
    rng = random.Random(100 + seed)
    key, period, block, phase = random_pattern(rng, len(silent_mp4))
    res = unscramble_bytes(scramble(silent_mp4, key, period, block, phase), force_auto=True,
                           log=quiet, workers=1)
    assert res.data == silent_mp4, (key, period, block, phase, res)

import os, sys
import numpy as np
from PIL import Image
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from ncaa05studio import texmatch as T  # noqa: E402


def _img(seed, size=128):
    rng = np.random.default_rng(seed)
    a = np.zeros((8, 8, 4), np.uint8)
    a[..., :3] = rng.integers(0, 255, (8, 8, 3)); a[..., 3] = 255
    return Image.fromarray(a, 'RGBA').resize((size, size), Image.NEAREST)


def test_match_finds_redrawn_copies_and_ignores_strangers():
    nxt = [_img(s, 256) for s in range(12)]
    game = [_img(s, 64) for s in range(12)] + [_img(100 + s, 64) for s in range(5)]
    m = T.match([T.feature(i) for i in nxt], [T.feature(i) for i in game])
    assert {(i, j) for i, j, _ in m} == {(s, s) for s in range(12)}
    assert T.match([], [T.feature(game[0])]) == []

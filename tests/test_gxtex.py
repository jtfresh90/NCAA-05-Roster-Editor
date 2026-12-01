"""GameCube texture codec tests (synthetic images)."""
import os, sys
import numpy as np
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from ncaa05studio.core import gxtex as G  # noqa: E402

rng = np.random.default_rng(5)


def img(w, h, alpha=True):
    a = rng.integers(0, 256, (h, w, 4), dtype=np.uint8)
    if not alpha:
        a[..., 3] = 255
    return a


def gradient(w, h):
    y, x = np.mgrid[0:h, 0:w]
    a = np.stack([x * 255 // max(w - 1, 1), y * 255 // max(h - 1, 1), (x + y) * 255 // max(w + h - 2, 1),
                  np.full_like(x, 255)], -1)
    return a.astype(np.uint8)


def test_sizes():
    assert G.data_size(G.CMPR, 128, 128) == 8192
    assert G.data_size(G.C4, 256, 128) == 16384
    assert G.data_size(G.RGBA8, 4, 4) == 64
    assert G.mip_chain_size(G.CMPR, 128, 128, 4) == 8192 + 2048 + 512 + 128


def test_lossless_formats_roundtrip():
    # decode(encode(decode(x))) == decode(x) for every direct format at odd sizes too
    for fmt in (G.I4, G.I8, G.IA4, G.IA8, G.RGB565, G.RGB5A3, G.RGBA8):
        for w, h in ((16, 8), (13, 7), (64, 32)):
            raw = rng.integers(0, 256, G.data_size(fmt, w, h), dtype=np.uint8).tobytes()
            d1 = G.decode(raw, fmt, w, h)
            d2 = G.decode(G.encode(d1, fmt), fmt, w, h)
            tol = 0
            assert d1.shape == (h, w, 4) and np.abs(d1.astype(int) - d2.astype(int)).max() <= tol, G.NAMES[fmt]


def test_rgba8_exact():
    a = img(12, 8)
    assert np.array_equal(G.decode(G.encode(a, G.RGBA8), G.RGBA8, 12, 8), a)


def test_tiling_order_rgb565():
    # first tile holds pixels (0..3, 0..3); second tile is (4..7, 0..3)
    a = np.zeros((4, 8, 4), np.uint8); a[..., 3] = 255; a[:, 4:, 0] = 255
    raw = G.encode(a, G.RGB565)
    v = np.frombuffer(raw, '>u2')
    assert (v[:16] == 0).all() and (v[16:] == 0xF800).all()


def test_palette_roundtrip():
    for fmt in (G.C4, G.C8):
        a = gradient(32, 16)
        data, pal = G.encode(a, fmt)
        out = G.decode(data, fmt, 32, 16, pal, G.TLUT_RGB5A3)
        assert np.abs(out.astype(int) - a.astype(int)).mean() < (25 if fmt == G.C4 else 6)
        assert len(pal) == (32 if fmt == G.C4 else 512)


def test_cmpr_quality_and_alpha():
    a = gradient(64, 64)
    out = G.decode(G.encode(a, G.CMPR), G.CMPR, 64, 64)
    assert np.abs(out[..., :3].astype(int) - a[..., :3].astype(int)).mean() < 6
    b = gradient(16, 16); b[:8, :8, 3] = 0
    out = G.decode(G.encode(b, G.CMPR), G.CMPR, 16, 16)
    assert (out[:8, :8, 3] == 0).all() and (out[8:, 8:, 3] == 255).all()


def test_cmpr_decode_block():
    # one 8x8 tile: 4 sub-blocks; sub-block 0 = solid red (c0=F800 > c1=0, all index 0)
    blk = bytes([0xF8, 0x00, 0x00, 0x00, 0, 0, 0, 0])
    raw = blk + bytes([0x00, 0x1F, 0x00, 0x00, 0, 0, 0, 0]) + blk + blk
    out = G.decode(raw, G.CMPR, 8, 8)
    assert tuple(out[0, 0]) == (255, 0, 0, 255) and tuple(out[0, 4]) == (0, 0, 255, 255)
    assert tuple(out[4, 0]) == (255, 0, 0, 255)

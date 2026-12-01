"""Codec 5 decoder (checked against the helmet pack's compressed/raw pairs) and MMAP bundles."""
import os, sys
import numpy as np
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from ncaa05studio.core.eacomp import decompress  # noqa: E402
from ncaa05studio.core.mmap import MMap, Texture, Image, Palette  # noqa: E402
from ncaa05studio.core import gxtex as G  # noqa: E402

PACK = os.path.join(os.path.dirname(__file__), '..', 'helmets', 'pack')


def test_codec5_matches_game_pairs():
    for i in (9, 10):
        raw = open(os.path.join(PACK, 'entry%04d.bin' % i), 'rb').read()
        comp = open(os.path.join(PACK, 'entry%04d.lzh1' % i), 'rb').read()
        assert decompress(comp, len(raw)) == raw


def _bundle():
    rng = np.random.default_rng(1)
    a = rng.integers(0, 256, (64, 64, 4), dtype=np.uint8)
    data, pal = G.encode(a, G.C8)
    small, _ = G.encode(a[::2, ::2], G.C8, palette_colors=G.palette_to_rgba(pal, G.TLUT_RGB5A3))
    head = b'MMAP' + bytes([0, 2, 0, 0, 0, 1, 2, 3]) + bytes(0x1C)
    m = MMap.__new__(MMap)
    m.head = head; m.extra_header = head[4:12]; m.tail = b'\0' * 16
    m.textures = [Texture('TORSO', [Image(64, 64, G.C8, data), Image(32, 32, G.C8, small)], [Palette(G.TLUT_RGB5A3, pal)]),
                  Texture('NUM0', [Image(16, 32, G.CMPR, G.encode(a[:32, :16], G.CMPR))], [])]
    return m


def test_mmap_roundtrip():
    m = _bundle()
    blob = m.to_bytes()
    m2 = MMap(blob)
    assert m2.names() == ['TORSO', 'NUM0']
    assert m2['TORSO'].describe() == 'TORSO 64x64 C8, 2 level(s), 1 palette(s)'
    assert np.array_equal(m2['TORSO'].decode(), m['TORSO'].decode())
    assert m2.to_bytes() == blob

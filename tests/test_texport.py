import os, sys
import numpy as np
from PIL import Image as PImage
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.dirname(__file__))
from ncaa05studio import texmatch as T, texport  # noqa: E402
from ncaa05studio.core import gxtex as G  # noqa: E402
from ncaa05studio.core.gcm import make_test_image  # noqa: E402
from ncaa05studio.core.mmap import MMap, Texture, Image, Palette  # noqa: E402
from ncaa05studio.core.terf import Terf  # noqa: E402
from ncaa05studio.core.iso9660 import open_disc  # noqa: E402
from test_studio import _terf  # noqa: E402


def art(seed, size):
    rng = np.random.default_rng(seed)
    a = np.zeros((8, 8, 4), np.uint8); a[..., :3] = rng.integers(0, 255, (8, 8, 3)); a[..., 3] = 255
    return PImage.fromarray(a, 'RGBA').resize((size, size), PImage.NEAREST)


def bundle(arts):
    from test_uniforms import make_bundle
    m = make_bundle(); texs = []
    for k, im in enumerate(arts):
        a = np.asarray(im.convert('RGBA'))
        data = G.encode_mips(a, G.RGBA8, 1)
        texs.append(Texture('T%d' % k, [Image(a.shape[1], a.shape[0], G.RGBA8, data)], []))
    m.textures = texs
    return MMap(m.to_bytes())


def test_blocked_equals_plain():
    f = [T.feature(art(s, 64)) for s in range(30)]
    g = [T.feature(art(s, 32)) for s in range(30)] + [T.feature(art(99 + s, 32)) for s in range(10)]
    assert {(i, j) for i, j, _ in T.match(f, g)} == {(i, j) for i, j, _ in T.match_blocked(f, g, block=7)}


def test_texport_dry_and_real(tmp_path):
    game = [art(s, 64) for s in range(6)]
    ents = [b''] * 3
    ents[1] = bundle(game).to_bytes()
    iso = str(tmp_path / 'x.iso')
    make_test_image(iso, {'UIS_TRPH.DAT': _terf(ents, 32, 0)})
    root = tmp_path / 'next' / 'general' / 'trophies'; root.mkdir(parents=True)
    for s in range(6):        # NEXT's versions: same picture, different art detail (here: inverted corner pixel)
        im = art(s, 256); im.putpixel((0, 0), (0, 0, 0, 255)); im.save(root / ('%d.png' % s))
    (tmp_path / 'next' / 'general' / 'gear').mkdir()
    art(1, 64).save(tmp_path / 'next' / 'general' / 'gear' / 'x.png')
    out = str(tmp_path / 'out')
    rep = texport.run(iso, str(tmp_path / 'next'), out, mode='mutual', dry_run=True, archives=['UIS_TRPH.DAT'], log=lambda *a: None,
                      reader=lambda t, i: t.entry(i))
    assert rep['matches'] == 6 and rep['next_images'] == 6 and not os.path.exists(os.path.join(out, 'UIS_TRPH.DAT'))
    rep = texport.run(iso, str(tmp_path / 'next'), out, mode='mutual', archives=['UIS_TRPH.DAT'], log=lambda *a: None,
                      reader=lambda t, i: t.entry(i))
    assert rep['replaced'] == 6 and rep['archives'] == ['UIS_TRPH.DAT']
    t2 = Terf(open(os.path.join(out, 'UIS_TRPH.DAT'), 'rb').read())
    m = MMap(t2.entry(1))
    assert m.textures[2].decode(0).shape[:2] == (64, 64)

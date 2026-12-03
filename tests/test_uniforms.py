"""Uniform map and the NEXT -> NCAA 05 uniform port (helmet, numbers, facemask, pride sticker)."""
import os
import sys
import numpy as np
from PIL import Image as PImage

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.dirname(__file__))
from ncaa05studio.core import gxtex as G  # noqa: E402
from ncaa05studio.core.mmap import MMap, Texture, Image, Palette  # noqa: E402
from ncaa05studio.core.terf import Terf  # noqa: E402
from ncaa05studio import uniforms as U  # noqa: E402
from ncaa05studio.next_textures import NextTextureCatalog  # noqa: E402
from test_studio import _terf  # noqa: E402


def test_uniform_map_is_consistent():
    seen = {}
    for tg, ents in U.UNIFORM_SETS.items():
        assert ents == list(range(ents[0], ents[-1] + 1))
        for e in ents:
            assert e not in seen, (e, tg, seen.get(e))
            seen[e] = tg
    regional = {e for v in U.REGIONAL_SETS.values() for e in v}
    assert set(seen) | regional | {50, 51} == set(range(38, 583))
    assert U.entry_team(38) == 1 and U.entry_team(283) == 48 and U.entry_team(582) == 212


def _c8(w, h, color, levels=1, npal=1, fmt=G.C8):
    a = np.zeros((h, w, 4), np.uint8); a[...] = color
    if fmt == G.C8:
        data, pal = G.encode_mips(a, G.C8, levels)
    else:
        data, pal = G.encode_mips(a, G.C4, levels)
    imgs, pos = [], 0
    for lv in range(levels):
        n = G.data_size(fmt, max(1, w >> lv), max(1, h >> lv))
        imgs.append(Image(max(1, w >> lv), max(1, h >> lv), fmt, data[pos:pos + n])); pos += n
    return imgs, [Palette(G.TLUT_RGB5A3, pal) for _ in range(npal)]


def make_bundle(jersey=(250, 250, 250, 255)):
    head = b'MMAP' + bytes([0, 2, 0, 0, 0, 1, 2, 3]) + bytes(0x1C)
    m = MMap.__new__(MMap)
    m.head = head; m.extra_header = head[4:12]; m.tail = b'\0' * 16
    tex = []
    for name, w, h, lv, npal, fmt, col in [('TORSO', 64, 64, 2, 1, G.C8, jersey), ('HELMET', 256, 128, 4, 1, G.C8, (0, 90, 60, 255)),
                                           ('FMASK', 32, 32, 2, 1, G.C8, (128, 128, 128, 255)),
                                           ('FMASKL', 32, 32, 1, 1, G.C8, (255, 255, 255, 255)),
                                           ('PRIDE', 32, 32, 1, 1, G.C8, (0, 0, 0, 0))] + \
            [('NUM%d' % d, 64, 128, 3, 3 if d == 0 else 1, G.C4, (0, 90, 60, 255)) for d in range(10)]:
        imgs, pals = _c8(w, h, col, lv, npal, fmt)
        tex.append(Texture(name, imgs, pals))
    m.textures = tex
    return MMap(m.to_bytes())


def write_next_folder(root, team='FBS/Ohio'):
    base = os.path.join(root, 'textures', 'SLUS-21214', 'replacements', 'uniforms', *team.split('/'))
    rows = ['TEAM NAME,SLOT,TYPE,TEXTURE,FILENAME']
    for slot, color in (('home', (0, 120, 80, 255)), ('away', (255, 255, 255, 255))):
        d = os.path.join(base, slot); os.makedirs(d, exist_ok=True)
        parts = {'helmet.png': (1024, 512, (200, 30, 30, 255)), 'num07.png': (512, 512, color),
                 'num89.png': (256, 256, color), 'Facemask_Far.png': (256, 256, (90, 90, 90, 255))}
        for i, (part, (w, h, c)) in enumerate(parts.items()):
            fn = '%016x-%016x-0000%04x.png' % (i + 1, (i + 1) * 7 + len(slot), 0x5554)
            a = np.zeros((h, w, 4), np.uint8)
            a[h // 4:3 * h // 4, w // 8:7 * w // 8] = c
            PImage.fromarray(a, 'RGBA').save(os.path.join(d, fn))
            rows.append('ohio,%s,UNIFORM,%s,%s' % (slot.upper(), part, fn))
        with open(os.path.join(d, 'textures-ohio-%s.csv' % slot), 'w') as fh:
            fh.write('\n'.join(rows[:1] + [r for r in rows[1:] if (',%s,' % slot.upper()) in r]) + '\n')
    return os.path.join(root, 'textures')


def test_port_bundle_keeps_layout_and_changes_art(tmp_path):
    m = make_bundle()
    assert U.side(m) == 'away'
    before = {t.name: t.describe() for t in m.textures}
    num = PImage.new('RGBA', (512, 512), (0, 0, 0, 0))
    num.paste((200, 0, 0, 255), (10, 10, 100, 200))
    parts = {'helmet': PImage.new('RGBA', (1024, 512), (200, 30, 30, 255)), 'num07': num,
             'num89': PImage.new('RGBA', (256, 256), (200, 0, 0, 255)),
             'pridesticker': PImage.new('RGBA', (128, 128), (0, 0, 0, 0))}
    done = U.port_bundle(m, parts)
    assert 'HELMET' in done and 'NUM9' in done and 'PRIDE' not in done     # empty pride sticker is skipped
    m2 = MMap(m.to_bytes())
    assert {t.name: t.describe() for t in m2.textures} == before
    h = m2['HELMET'].decode(0)
    assert abs(int(h[64, 128, 0]) - 200) < 12 and h[64, 128, 1] < 50
    assert m2['NUM0'].decode(0, 0)[20, 20, 0] > 150          # digit 0 cell got the red block
    assert m2['NUM0'].decode(0, 1)[20, 20, 0] > 150          # identical variant palettes follow palette 0


def test_port_pladata_end_to_end(tmp_path):
    home, away = make_bundle((0, 90, 60, 255)), make_bundle()
    entries = [b''] * 382
    entries[380], entries[381] = away.to_bytes(), home.to_bytes()
    terf = Terf(_terf(entries, align=32, codec=0))
    cat = NextTextureCatalog.from_folder(write_next_folder(str(tmp_path)))
    tm = cat.match_team({69: ['Ohio']})
    assert tm == {'FBS/Ohio': 69}
    rep = U.port_pladata(terf, cat, tm, log=lambda *a: None, entry_reader=lambda t, i: t.entry(i))
    assert rep['teams'] == 1 and rep['bundles'] == 2
    t2 = Terf(terf.to_bytes())
    a, h = MMap(t2.entry(380)), MMap(t2.entry(381))
    assert a['HELMET'].decode(0)[64, 128, 0] > 180
    assert a['NUM0'].decode(0)[64, 32, :3].min() > 230         # away numbers from the white 'away' sheet
    assert h['NUM0'].decode(0)[64, 32, 1] > 100 and h['NUM0'].decode(0)[64, 32, 0] < 40


def test_port_body_uses_06_art_and_blanks_decals():
    from PIL import Image as P
    m = make_bundle()
    for n, (w, h) in (('TORSO', (64, 64)), ('SHOULDER', (64, 16)), ('HIPS', (64, 16)), ('THIGH', (32, 32)),
                      ('DECAL', (32, 32))):
        imgs, pals = _c8(w, h, (200, 200, 200, 255), 1, 1)
        m.textures.append(Texture(n, imgs, pals))
    m = MMap(m.to_bytes())
    jersey = P.new('RGBA', (512, 512), (0, 90, 60, 255)); pants = P.new('RGBA', (512, 512), (240, 240, 240, 255))
    done = U.port_body(m, jersey, pants)
    assert done == ['TORSO', 'SHOULDER', 'HIPS', 'THIGH', 'DECAL']
    m = MMap(m.to_bytes())
    t = m['TORSO'].decode(0)
    assert abs(int(t[32, 32, 1]) - 90) < 16 and t[32, 32, 0] < 30       # exact 06 colour, no 05 shading mixed in
    assert m['DECAL'].decode(0)[..., 3].max() == 0                       # decals blank
    assert m['HIPS'].decode(0)[8, 32, 0] > 200

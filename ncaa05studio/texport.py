"""Port NEXT's non-uniform art (stadium art, logos, trophies, faces, broadcast, bowls ...) into NCAA 05 archives.

NEXT names these images by PS2 hash only, so texmatch pairs each one with the NCAA 05 texture it looks like.
Replacements keep the original texture's size, format, mip count and palette count, and are written in place
(stadium models keep their length). Use dry_run=True first: the report holds a contact sheet of every pair,
sorted by distance, to judge the threshold.
"""
import csv
import io
import os

import numpy as np

from . import texmatch
from .core.iso9660 import open_disc
from .core.mmap import MMap
from .core.terf import Terf
from .uniforms import _fit, _set_texture

ARCHIVES = ['STADIUMS.DAT', 'STADATA.DAT', 'STAD_CR.DAT', 'LOADDATA.DAT', 'FANDATA.DAT', 'ICONS.DAT',
            'COACFACE.DAT', 'PLYRFACE.DAT'] + ['UIS_%s.DAT' % n for n in (
                'ALL CLBG CLRS COMN CRSC FE FONT IG LIBS MAGT MMBG PDST POPS RCIC SMAP STAD TMLO TRPH TXTS UGBG MCFL'.split())]

SKIP_DIRS = ('uniforms', 'controller', 'user-customs')
SKIP_PARTS = ('_original',)
# gear folders whose layout EA kept between 05 and 06 (helmet shells/marking overlays, visors); the rest of gear
# (gloves, sleeves, undershirts, pads...) wraps the 06 body model and is skipped.
GEAR_OK = ('helmets', 'helmet-glossy', 'visors')


def next_images(root):
    """[(relative path, kind)] of NEXT art worth matching (everything except uniforms and 06-body gear)."""
    out = []
    for base, dirs, files in os.walk(root):
        rel = os.path.relpath(base, root).replace('\\', '/')
        parts = rel.split('/')
        if parts[0] in SKIP_DIRS or any(p in SKIP_PARTS for p in parts):
            dirs[:] = []
            continue
        if parts[-2:-1] == ['gear'] and parts[-1] not in GEAR_OK or (parts[-1] == 'gear' and rel != '.'):
            if parts[-1] == 'gear':
                dirs[:] = [d for d in dirs if d in GEAR_OK]
                continue
            dirs[:] = []
            continue
        for f in files:
            if f.lower().endswith('.png'):
                out.append((rel + '/' + f if rel != '.' else f, parts[0] + '/' + (parts[1] if len(parts) > 1 else '')))
    return sorted(out)


def find_bundles(raw):
    """[(offset, MMap)] for the texture bundle(s) inside a decoded archive entry (plain MMAP or inside a model)."""
    if raw[:4] == b'MMAP':
        offs = [0]
    else:
        o = raw.find(b'MMAP', 0, min(len(raw), 4 << 20))
        offs = [o] if o >= 0 else []
    out = []
    for o in offs:
        try:
            mm = MMap(raw[o:])
            if len(mm.to_bytes()) == len(raw) - o:       # rebuilds to the same length -> safe to patch in place
                out.append((o, mm))
        except Exception:
            pass
    return out


def PImage_open(path):
    from PIL import Image
    return Image.open(path)


def _small(arr, n=96):
    from PIL import Image
    im = Image.fromarray(np.asarray(arr, np.uint8)).convert('RGBA'); im.thumbnail((n, n))
    return im


def collect_game(disc, archives, log=print, reader=None):
    """Index every texture of the given archives: dicts with archive/entry/offset/index and the feature."""
    from .probe import entry_bytes
    reader = reader or entry_bytes
    cands, terfs = [], {}
    for name in archives:
        try:
            data = disc.read(name)
        except Exception:
            log('  %s: not on this disc' % name)
            continue
        try:
            terf = Terf(data)
        except Exception as e:
            log('  %s: not a TERF archive (%s)' % (name, e))
            continue
        terfs[name] = terf
        n0 = len(cands)
        for i in range(len(terf.comps)):
            try:
                raw = reader(terf, i)
            except Exception:
                continue
            for off, mm in find_bundles(raw):
                for ti, t in enumerate(mm.textures):
                    if t.width < 16 or t.height < 16 or not t.images:
                        continue
                    try:
                        lvl = 0
                        while lvl + 1 < len(t.images) and t.images[lvl].width > 256:
                            lvl += 1                                 # decode a mip, not the 2048 base (memory)
                        arr = t.decode(lvl, 0) if t.palettes else t.decode(lvl)
                        thumb = np.asarray(_small(arr))
                    except Exception:
                        continue
                    cands.append({'archive': name, 'entry': i, 'off': off, 'tex': ti, 'name': t.name,
                                  'w': t.width, 'h': t.height, 'feat': texmatch.feature(arr), 'thumb': thumb})
        log('  %s: %d textures' % (name, len(cands) - n0))
    return cands, terfs


def run(iso, next_root, out_dir, max_dist=0.18, dry_run=False, archives=None, log=print, reader=None, sheets=True,
        mode='game-best', max_sheets=12):
    from PIL import Image
    os.makedirs(out_dir, exist_ok=True)
    disc = open_disc(iso) if isinstance(iso, str) else iso
    log('Indexing NEXT art ...')
    imgs = next_images(next_root)
    feats, keep = [], []
    for rel, kind in imgs:
        try:
            im = Image.open(os.path.join(next_root, rel)); im.load()
            f = texmatch.feature(im)
            full = im.size
            im = _small(im, 256)
        except Exception:
            continue
        keep.append((rel, kind, im, full)); feats.append(f)
    log('%d NEXT images.' % len(keep))
    log('Indexing NCAA 05 textures ...')
    cands, terfs = collect_game(disc, archives or ARCHIVES, log, reader)
    log('%d game textures. Matching ...' % len(cands))
    gf = [c['feat'] for c in cands]
    pairs = (texmatch.best_for_game(feats, gf, max_dist) if mode == 'game-best'
             else texmatch.match_blocked(feats, gf, max_dist=max_dist))
    pairs.sort(key=lambda p: p[2])
    log('%d matches.' % len(pairs))
    with open(os.path.join(out_dir, 'matches.csv'), 'w', newline='') as fh:
        w = csv.writer(fh); w.writerow(['distance', 'next_image', 'kind', 'archive', 'entry', 'texture', 'size'])
        for i, j, d in pairs:
            c = cands[j]; w.writerow(['%.3f' % d, keep[i][0], keep[i][1], c['archive'], c['entry'], c['name'], '%dx%d' % (c['w'], c['h'])])
    if sheets:
        _sheets(out_dir, pairs[:max_sheets * 60], keep, cands, per=60)
    report = {'next_images': len(keep), 'game_textures': len(cands), 'matches': len(pairs), 'replaced': 0, 'archives': []}
    if dry_run or not pairs:
        return report
    # apply: group by (archive, entry)
    from .probe import entry_bytes
    reader = reader or entry_bytes
    by_entry = {}
    for i, j, d in pairs:
        c = cands[j]; by_entry.setdefault((c['archive'], c['entry']), []).append((i, c))
    changed = set()
    for (arc, ent), items in by_entry.items():
        terf = terfs[arc]
        raw = reader(terf, ent)
        bundles = dict(find_bundles(raw))
        for i, c in items:
            mm = bundles.get(c['off'])
            if mm is None:
                continue
            t = mm.textures[c['tex']]
            rgba = _fit(PImage_open(os.path.join(next_root, keep[i][0])).convert('RGBA'), t.width, t.height)
            _set_texture(t, rgba)
            report['replaced'] += 1
        new = bytearray(raw)
        for off, mm in bundles.items():
            b = mm.to_bytes(); new[off:off + len(b)] = b
        terf.replace(ent, bytes(new), codec=0)
        changed.add(arc)
    for arc in sorted(changed):
        with open(os.path.join(out_dir, arc), 'wb') as fh:
            fh.write(terfs[arc].to_bytes())
        report['archives'].append(arc)
        log('wrote %s' % arc)
    return report


def _sheets(out_dir, pairs, keep, cands, per=60, thumb=64):
    from PIL import Image, ImageDraw
    for s in range(0, len(pairs), per):
        part = pairs[s:s + per]
        sh = Image.new('RGB', (6 * 2 * (thumb + 6), (len(part) + 5) // 6 * (thumb + 16)), (40, 40, 40))
        dr = ImageDraw.Draw(sh)
        for k, (i, j, d) in enumerate(part):
            x = (k % 6) * 2 * (thumb + 6); y = (k // 6) * (thumb + 16)
            for q, im in enumerate((keep[i][2], Image.fromarray(cands[j]['thumb']))):
                im = im.convert('RGBA'); im = im.copy(); im.thumbnail((thumb, thumb))
                bg = Image.new('RGB', im.size, (90, 90, 90)); bg.paste(im, mask=im.split()[3])
                sh.paste(bg, (x + q * (thumb + 6), y + 12))
            dr.text((x, y), '%d d=%.2f %s' % (s + k, d, cands[j]['name'][:10]), fill=(255, 255, 0))
        sh.save(os.path.join(out_dir, 'pairs_%03d.jpg' % (s // per)), quality=60)

"""Write a small diagnostic zip about a disc's archives (file table, TERF directories, entry headers, samples).

Used to work out how NCAA 05 stores textures without sending whole archives around. The zip stays under
`budget` bytes (default 9 MB, below Google Drive's 10 MB connector limit). It never includes main.dol.
"""
import json
import re
import zipfile

from .core.gcm import Disc
from .core.iso9660 import open_disc
from .core.terf import rle21_decode

PRIORITY = re.compile(r'UNI|TEAM|HELM|JERS|PANT|NUMB|NUM|PLA|PLY|TEX|GEAR|FACE|LOGO|STAD', re.I)


def probe(iso_path, out_zip, budget=9 * 1024 * 1024, log=print):
    d = open_disc(iso_path)
    zf = zipfile.ZipFile(out_zip, 'w', zipfile.ZIP_DEFLATED, compresslevel=9)
    used = 0

    def put(name, data):
        nonlocal used
        zf.writestr(name, data)
        used = sum(i.compress_size for i in zf.infolist())
        return used

    lines = ['%s  %s%s' % (d.game_id, d.title, '  (NKit)' if d.nkit else '')]
    for p, e in sorted(d.files.items(), key=lambda kv: kv[1].offset):
        lines.append('%10d  0x%09x  %s' % (e.size, e.offset, p))
    put('files.txt', '\n'.join(lines) + '\n')
    report = {}
    order = sorted(d.files, key=lambda p: (not PRIORITY.search(p), d.files[p].size))
    samples = []
    with open(iso_path, 'rb') as fh:
        for p in order:
            e = d.files[p]
            fh.seek(e.offset)
            head = fh.read(min(e.size, 0x10000))
            info = {'size': e.size, 'head': head[:256].hex()}
            if head[:4] == b'TERF':
                if head.find(b'DATA') < 0:      # big directory: read further until the DATA tag
                    fh.seek(e.offset); head = fh.read(min(e.size, 0x200000))
                info['terf'] = _terf_summary(fh, e, head)
                samples.append((p, info['terf']))
            report[p] = info
    put('archives.json', json.dumps(report, indent=1))
    # full decoded samples from texture-looking archives first, smallest entries first, within budget
    with open(iso_path, 'rb') as fh:
        for p, terf in samples:
            ents = [x for x in terf['entries'] if 0 < x['stored'] <= 2 * 1024 * 1024]
            want = 8 if PRIORITY.search(p) else 3
            pick = [ents[int(k * (len(ents) - 1) / max(1, want - 1))] for k in range(want)] if ents else []
            pick = list({x['index']: x for x in pick}.values())
            for x in pick:
                if used > budget * 0.9:
                    break
                if x['stored'] == 0 or x['stored'] > 2 * 1024 * 1024:
                    continue
                fh.seek(d.files[p].offset + terf['data_at'] + x['offset'])
                stored = fh.read(x['stored'])
                name = '%s/entry%04d' % (p.replace('/', '_'), x['index'])
                if x['codec'] == 1:
                    put(name + '.bin', rle21_decode(stored, x['raw']))
                elif x['codec'] == 0:
                    put(name + '.bin', stored)
                else:
                    put(name + '.codec%d' % x['codec'], stored)
                if used > budget:
                    break
            if used > budget * 0.9:
                log('budget reached'); break
    zf.close()
    return out_zip


def _terf_summary(fh, e, head):
    import struct
    n = struct.unpack_from('>H', head, 14)[0]
    align = struct.unpack_from('>H', head, 12)[0]
    dir1, comp, data = head.find(b'DIR1'), head.find(b'COMP'), head.find(b'DATA')
    if comp > data:
        comp = -1
    ents = []
    for i in range(n):
        o, s = struct.unpack_from('>II', head, dir1 + 8 + 8 * i)
        c, raw = struct.unpack_from('>II', head, comp + 8 + 8 * i) if comp >= 0 else (0, s)
        item = {'index': i, 'offset': o, 'stored': s, 'codec': c, 'raw': raw}
        if s:
            fh.seek(e.offset + data + o)
            first = fh.read(min(s, 96))
            if c == 1:
                try:
                    first = rle21_decode(first)[:64]
                except Exception:
                    pass
            item['first'] = first[:64].hex()
        ents.append(item)
    return {'entries': ents, 'count': n, 'align': align, 'data_at': data, 'header': head[:0x40].hex()}


def _terf_entries(d, name):
    """(Terf over the archive's bytes) - reads the whole archive file from the disc."""
    from .core.terf import Terf
    return Terf(d.read(name))


def entry_bytes(terf, i):
    """Decoded bytes of a TERF entry, including codec 5."""
    from .core.eacomp import decompress
    c, raw = terf.comps[i]
    s = terf.stored(i)
    if c == 5:
        return decompress(s, raw)
    return terf.entry(i)


def uniform_index(iso_path, out_zip, archive='PLADATA.DAT', budget=9 * 1024 * 1024, log=print):
    """List every MMAP bundle in an archive (CSV) and add small thumbnail sheets of the uniform sets."""
    import csv, io
    from PIL import Image, ImageDraw
    from .core.mmap import MMap
    d = open_disc(iso_path)
    t = _terf_entries(d, archive)
    big = t.E == '>'
    rows, sets = [], []
    for i in range(t.n):
        if not t.dirs[i][1]:
            continue
        try:
            b = entry_bytes(t, i)
        except Exception as e:  # noqa: BLE001
            rows.append([i, t.comps[i][0], 'error', str(e)]); continue
        kind = b[:4].decode('latin-1', 'replace')
        desc = ''
        if b[:4] == b'MMAP' and not big:
            desc = ';'.join(_ps2_mmap_names(b))
        elif b[:4] == b'MMAP':
            m = MMap(b)
            desc = ';'.join('%s:%dx%d:%d' % (x.name, x.width, x.height, x.fmt) for x in m.textures if x.images)
            if any(x.name.startswith(('TORSO', 'HELMET', 'HIP')) for x in m.textures):
                sets.append((i, m))
        elif b[:4] == b'TMdl':
            import re
            desc = ';'.join(sorted({s.decode() for s in re.findall(rb'[A-Za-z_][A-Za-z0-9_]{3,15}', b[:2048])})[:12])
        rows.append([i, t.comps[i][0], kind, desc])
        if log and i % 200 == 0:
            log('%s: %d/%d' % (archive, i, t.n))
    zf = zipfile.ZipFile(out_zip, 'w', zipfile.ZIP_DEFLATED)
    buf = io.StringIO(); w = csv.writer(buf); w.writerow(['entry', 'codec', 'kind', 'contents']); w.writerows(rows)
    zf.writestr(archive + '_index.csv', buf.getvalue())
    # thumbnail sheets: 24 uniform sets per JPEG, HELMET + TORSO + one hip/pants texture, 96px each
    per = 24
    for s in range(0, len(sets), per):
        chunk = sets[s:s + per]
        sheet = Image.new('RGB', (3 * 100 + 70, len(chunk) * 100), (50, 50, 50))
        dr = ImageDraw.Draw(sheet)
        for r, (i, m) in enumerate(chunk):
            dr.text((4, r * 100 + 40), '#%d' % i, fill=(255, 255, 0))
            names = m.names()
            pick = [n for n in ('HELMET', 'TORSO', 'TORSOSLEEVE') if n in names][:2]
            pick += [n for n in names if n.startswith('HIP')][:1]
            for c, n in enumerate(pick[:3]):
                try:
                    im = Image.fromarray(m[n].decode(), 'RGBA'); im.thumbnail((96, 96))
                    bg = Image.new('RGB', im.size, (50, 50, 50)); bg.paste(im, (0, 0), im)
                    sheet.paste(bg, (70 + c * 100, r * 100 + 2))
                except Exception:  # noqa: BLE001
                    pass
        out = io.BytesIO(); sheet.save(out, 'JPEG', quality=70)
        zf.writestr('uniform_sets_%03d.jpg' % (s // per), out.getvalue())
        if sum(x.compress_size for x in zf.infolist()) > budget:
            log('thumbnail budget reached'); break
    zf.close()
    return len(rows), len(sets)


def _ps2_mmap_names(b):
    import struct
    ntex, nimg = struct.unpack_from('<HH', b, 0x0C)
    _, o_img, _, o_foot = struct.unpack_from('<IIII', b, 0x14)
    out = []
    rec = o_foot + 16 * ntex
    for k in range(ntex):
        name = b[o_foot + 16 * k:o_foot + 16 * k + 16].split(b'\0')[0].decode('latin-1')
        npv, lv, fi = struct.unpack_from('<HHH', b, rec + 12 * k)
        if lv and fi < nimg:
            w, h, fmt = struct.unpack_from('<HHH', b, o_img + 16 * fi)
            out.append('%s:%dx%d:%d' % (name, w, h, fmt))
        else:
            out.append(name)
    return out


def archive_get(iso_path, archive, entries, out_zip):
    """Copy chosen TERF entries (decoded) into a zip."""
    d = open_disc(iso_path)
    t = _terf_entries(d, archive)
    with zipfile.ZipFile(out_zip, 'w', zipfile.ZIP_DEFLATED) as zf:
        for i in entries:
            zf.writestr('%s_%04d.bin' % (archive, i), entry_bytes(t, i))
    return out_zip

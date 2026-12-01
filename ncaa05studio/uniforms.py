"""Uniform textures: which PLADATA.DAT entries belong to which team, and porting NCAA NEXT uniform art into them.

NCAA 05 (GameCube) keeps one MMAP bundle per uniform in PLADATA.DAT. Entries 38-582 are the current teams'
uniforms, sorted by EA's internal team code (roughly alphabetical); entries from 583 on are historic teams.
The game picks a team's uniforms through the TEAM field TMFL; the table below gives the same answer by TGID.
It was built by reading every bundle (helmet art and the school name on the jersey) and checked against
the TMFL order of the original teams, which it follows exactly.

Teams added in NCAA 05 that EA gave no uniforms of their own (most of the Southland and Ohio Valley, Elon,
Montana State, Towson, FAU, FIU) are not listed: the game draws them with shared art, so there is nothing
to replace.

Parts ported directly (their texture layout is the same in NCAA 06 and NCAA 05):
  HELMET (256x128), NUM0-NUM9 (64x128 digits, from NEXT num07/num89 sheets), FMASK / FMASKL (facemask
  shading and bars), PRIDE (helmet sticker). Jerseys and pants use a different layout in NCAA 06 and are
  handled separately (3D transfer).
"""
import numpy as np

from .core import gxtex
from .core.mmap import MMap

# TGID -> PLADATA entries (first..last), NCAA 05 GameCube (GCUE69).
_SETS = """
1:38-41 2:42-43 116:44-45 3:46-47 118:48-49 117:52-55 188:56-57 4:58-61 6:62-65 119:66-67 7:68-69 8:70-73 9:74-75
5:76-79 10:80-83 11:84-87 120:88-91 12:92-93 13:94-95 14:96-97 121:98-99 15:100-101 16:102-103 17:104-107 194:108-109
20:110-113 189:114-115 21:116-120 19:121-124 22:125-130 23:131-134 122:135-136 123:137-138 124:149-150 177:151-152
125:153-156 24:157-160 25:161-164 221:165-166 26:167-170 197:171-172 126:173-176 27:177-182 28:183-186 29:187-190
192:191-192 31:193-196 30:197-198 193:199-200 127:201-204 128:205-206 129:207-208 32:209-212 178:213-214 33:215-216
130:217-221 198:222-223 34:224-227 35:228-231 205:232-233 36:234-235 206:236-237 38:238-241 37:242-243 131:244-247
179:248-249 39:250-253 40:254-255 42:256-259 41:260-263 43:264-266 44:267-270 45:271-272 180:273-274 46:275-278
47:279-280 181:281-282 48:283-286 49:287-292 50:293-296 51:297-298 52:299-300 53:301-304 54:305-306 56:307-310
55:311-314 132:315-316 199:317-318 133:319-322 220:323-324 201:325-326 57:327-330 135:331-334 62:335-338 63:339-342
58:343-346 59:347-350 182:351-352 60:353-356 66:357-360 207:361-362 61:363-366 134:367-368 183:369-370 67:371-372
68:373-375 64:376-377 70:378-379 69:380-381 71:382-383 72:384-385 73:386-388 74:389-394 75:395-396 76:397-398
136:399-400 77:401-404 202:405-406 137:407-408 138:409-410 78:411-414 184:415-416 79:417-420 185:421-422 80:423-426
203:427-428 82:429-432 84:433-436 139:437-438 81:439-440 208:441-442 85:443-446 83:447-448 140:449-450 87:451-454
209:455-456 88:457-459 89:460-461 90:462-465 91:466-469 93:470-473 92:474-475 141:476-477 95:478-479 143:480-481
96:482-485 97:486-489 94:490-493 98:494-497 18:498-499 99:500-501 100:502-505 86:506-507 65:508-511 101:512-513
102:514-515 144:516-519 104:520-523 103:524-527 105:528-529 106:530-535 108:536-538 186:539-540 107:541-542
109:543-546 110:547-550 111:551-552 204:553-554 195:555-556 210:557-558 114:559-562 211:563-564 113:565-566
187:567-568 196:569-570 112:571-574 115:575-578 142:579-580 212:581-582
"""
UNIFORM_SETS = {}
for _item in _SETS.split():
    _tg, _r = _item.split(':')
    _a, _b = map(int, _r.split('-'))
    UNIFORM_SETS[int(_tg)] = list(range(_a, _b + 1))

# 1AA regional all-star designs (East, Midwest, Northwest, Southeast, West), not used by the TEAM table
REGIONAL_SETS = {160: [139, 140], 163: [141, 142], 162: [143, 144], 164: [145, 146], 161: [147, 148]}

PORTED_PARTS = ('HELMET', 'NUM', 'FMASK', 'FMASKL', 'PRIDE')


def entry_team(entry):
    for tg, ents in UNIFORM_SETS.items():
        if entry in ents:
            return tg
    return None


# --------------------------------------------------------------------------------------------- helpers
def _rgba(png_or_image):
    from PIL import Image
    import io
    im = png_or_image if hasattr(png_or_image, 'convert') else Image.open(io.BytesIO(png_or_image))
    return im.convert('RGBA')


def _fit(im, w, h):
    from PIL import Image
    return np.array(im.resize((w, h), Image.LANCZOS), np.uint8)


def side(bundle):
    """'away' when the jersey (TORSO) is mostly white, else 'home'."""
    try:
        t = bundle['TORSO']
    except KeyError:
        return 'home'
    lvl = min(2, len(t.images) - 1)
    a = t.decode(lvl, 0).astype(np.float32)
    luma = (a[..., 0] * 0.299 + a[..., 1] * 0.587 + a[..., 2] * 0.114).mean()
    return 'away' if luma > 170 else 'home'


def _set_texture(tex, rgba):
    """Re-encode texture `tex` from an RGBA array of its base size: same format, mip count and palette
    count. For several palettes (colour variants) the new image is quantized with palette 0, and every other
    palette is rebuilt by mapping each new colour to the closest colour of the old palette 0 and taking that
    slot's colour from the old variant."""
    fmt, levels = tex.fmt, len(tex.images)
    if fmt in (gxtex.C4, gxtex.C8):
        tl = tex.palettes[0].fmt if tex.palettes else gxtex.TLUT_RGB5A3
        data, pal = gxtex.encode_mips(rgba, fmt, levels, tlut_fmt=tl)
        old0 = gxtex.palette_to_rgba(tex.palettes[0].data, tl).astype(np.int32) if tex.palettes else None
        new0 = gxtex.palette_to_rgba(pal, tl)
        new_pals = [pal]
        for p in tex.palettes[1:]:
            oldp = gxtex.palette_to_rgba(p.data, p.fmt)
            if np.abs(oldp.astype(np.int32) - old0).max() <= 8:      # variant identical to palette 0
                new_pals.append(pal)
                continue
            vis = oldp[oldp[:, 3] > 0, :3].astype(np.float32)
            if len(vis) and vis.std(0).max() < 10:                    # one flat colour: use the new art's colour
                src = np.asarray(rgba)
                solid = src[src[..., 3] > 200, :3]
                flat = new0.copy()
                if len(solid):
                    flat[:, :3] = np.median(solid, 0).astype(np.uint8)
                new_pals.append(gxtex.rgba_to_palette(flat, p.fmt))
                continue
            n = new0.astype(np.int32)
            # transparency must match first; colour only among entries of the same opacity
            d = ((n[:, None, :3] - old0[None, :, :3]) ** 2).sum(-1) + 64 * (n[:, None, 3] - old0[None, :, 3]) ** 2
            nearest = d.argmin(1)
            mapped = oldp[nearest].copy()
            mapped[:, 3] = new0[:, 3]
            new_pals.append(gxtex.rgba_to_palette(mapped, p.fmt))
    else:
        data = gxtex.encode_mips(rgba, fmt, levels)
        new_pals = None
    pos = 0
    for im in tex.images:
        n = gxtex.data_size(fmt, im.width, im.height)
        im.data = data[pos:pos + n]
        pos += n
    if new_pals is not None:
        for p, raw in zip(tex.palettes, new_pals):
            p.data = raw[:len(p.data)] if len(raw) >= len(p.data) else raw + b'\0' * (len(p.data) - len(raw))


def digit_cells(num07, num89):
    """Ten RGBA images (PIL) for digits 0-9 from NEXT/NCAA 06 number sheets: num07 = 0-7 in a 4x2 grid,
    num89 = 8 and 9 side by side."""
    out = []
    w, h = num07.size
    cw, ch = w // 4, h // 2
    for d in range(8):
        x, y = (d % 4) * cw, (d // 4) * ch
        out.append(num07.crop((x, y, x + cw, y + ch)))
    if num89 is not None:
        w, h = num89.size
        for d in range(2):
            out.append(num89.crop((d * w // 2, 0, (d + 1) * w // 2, h)))
    return out


def _has_art(im):
    a = np.asarray(im.convert('RGBA'))[..., 3]
    return (a > 16).mean() > 0.002


def port_bundle(bundle, parts):
    """Replace textures of one uniform MMAP. parts: NEXT part name -> PIL image (helmet, num07, num89,
    Facemask_Near, Facemask_Far, pridesticker). Returns the names of the replaced textures."""
    done = []
    names = set(bundle.names())

    def put(name, im):
        t = bundle[name]
        _set_texture(t, _fit(im, t.width, t.height))
        done.append(name)

    if 'helmet' in parts and 'HELMET' in names:
        put('HELMET', parts['helmet'])
    if 'num07' in parts:
        digits = digit_cells(parts['num07'], parts.get('num89'))
        for d, im in enumerate(digits):
            if 'NUM%d' % d in names:
                put('NUM%d' % d, im)
    if 'Facemask_Near' in parts and 'FMASK' in names:
        put('FMASK', parts['Facemask_Near'])
    if 'Facemask_Far' in parts and 'FMASKL' in names:
        put('FMASKL', parts['Facemask_Far'])
    if 'pridesticker' in parts and 'PRIDE' in names and _has_art(parts['pridesticker']):
        put('PRIDE', parts['pridesticker'])
    return done


NEEDED = ('helmet', 'num07', 'num89', 'Facemask_Near', 'Facemask_Far', 'pridesticker')


def team_parts(catalog, team, slot):
    """{part: PIL image} for one NEXT team folder and slot ('home'/'away'), falling back to the other slot."""
    t = catalog.entries.get(team, {})
    order = [slot, 'away' if slot == 'home' else 'home', 'all']
    out = {}
    for part in NEEDED:
        for s in order:
            e = t.get(s, {}).get(part)
            if e is None:
                continue
            try:
                out[part] = _rgba(catalog.read_png(e))
                break
            except (OSError, ValueError):
                continue
    return out


def port_pladata(terf, catalog, team_map, log=print, teams=None, entry_reader=None):
    """Port NEXT uniform art into a PLADATA.DAT Terf (entries replaced in place, stored uncompressed).
    team_map: {NEXT team folder: TGID}. teams: optional set of TGIDs to limit the work.
    entry_reader(terf, i) -> decoded entry bytes (handles codec 5). Returns a report dict."""
    if entry_reader is None:
        from .probe import entry_bytes as entry_reader
    by_tgid = {}
    for team, tg in team_map.items():
        by_tgid.setdefault(tg, team)
    report = {'teams': 0, 'bundles': 0, 'textures': 0, 'skipped': []}
    for tg in sorted(UNIFORM_SETS):
        if teams is not None and tg not in teams:
            continue
        team = by_tgid.get(tg)
        if team is None:
            report['skipped'].append(tg)
            continue
        cache = {}
        n_before = report['bundles']
        for e in UNIFORM_SETS[tg]:
            if e >= len(terf.comps):
                continue
            mm = MMap(entry_reader(terf, e))
            s = side(mm)
            if s not in cache:
                cache[s] = team_parts(catalog, team, s)
            parts = cache[s]
            if not parts:
                continue
            done = port_bundle(mm, parts)
            if done:
                terf.replace(e, mm.to_bytes(), codec=0)
                report['bundles'] += 1
                report['textures'] += len(done)
        if report['bundles'] > n_before:
            report['teams'] += 1
            log('%s -> TGID %d: %d uniform(s)' % (team, tg, report['bundles'] - n_before))
    return report

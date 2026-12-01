"""GameCube (GX) texture formats: decode to RGBA and encode from RGBA (numpy arrays, shape (h, w, 4), uint8).

Formats and tile sizes (width x height of one tile; textures are stored tile by tile, row-major):
  0 I4      8x8   4 bpp intensity            8 C4      8x8   4-bit palette index
  1 I8      8x4   8 bpp intensity            9 C8      8x4   8-bit palette index
  2 IA4     8x4   4-bit alpha, 4-bit I      10 C14X2   4x4   14-bit palette index
  3 IA8     4x4   8-bit alpha, 8-bit I      14 CMPR    8x8   four 4x4 DXT1 blocks (big-endian RGB565)
  4 RGB565  4x4
  5 RGB5A3  4x4   top bit 1: RGB555; 0: A3 RGB444
  6 RGBA8   4x4   64 bytes per tile: 16 AR pairs then 16 GB pairs
Palette (TLUT) formats: 0 IA8, 1 RGB565, 2 RGB5A3 - big-endian u16 entries.
Sizes are padded up to whole tiles.
"""
import numpy as np

I4, I8, IA4, IA8, RGB565, RGB5A3, RGBA8, C4, C8, C14X2, CMPR = 0, 1, 2, 3, 4, 5, 6, 8, 9, 10, 14
NAMES = {I4: 'I4', I8: 'I8', IA4: 'IA4', IA8: 'IA8', RGB565: 'RGB565', RGB5A3: 'RGB5A3', RGBA8: 'RGBA8',
         C4: 'C4', C8: 'C8', C14X2: 'C14X2', CMPR: 'CMPR'}
TILE = {I4: (8, 8), I8: (8, 4), IA4: (8, 4), IA8: (4, 4), RGB565: (4, 4), RGB5A3: (4, 4), RGBA8: (4, 4),
        C4: (8, 8), C8: (8, 4), C14X2: (4, 4), CMPR: (8, 8)}
BPP = {I4: 4, I8: 8, IA4: 8, IA8: 16, RGB565: 16, RGB5A3: 16, RGBA8: 32, C4: 4, C8: 8, C14X2: 16, CMPR: 4}
TLUT_IA8, TLUT_RGB565, TLUT_RGB5A3 = 0, 1, 2


def padded(fmt, w, h):
    tw, th = TILE[fmt]
    return (w + tw - 1) // tw * tw, (h + th - 1) // th * th


def data_size(fmt, w, h):
    pw, ph = padded(fmt, w, h)
    return pw * ph * BPP[fmt] // 8


def mip_chain_size(fmt, w, h, levels):
    total = 0
    for _ in range(levels):
        total += data_size(fmt, w, h)
        w, h = max(1, w // 2), max(1, h // 2)
    return total


# ------------------------------------------------------------------------------------------ tiling
def _untile(values, fmt, w, h, per_px=1):
    """values: flat array in storage order (one entry per pixel, or per_px entries) -> (ph, pw[, per_px])."""
    tw, th = TILE[fmt]
    pw, ph = padded(fmt, w, h)
    shape = (ph // th, pw // tw, th, tw) + ((per_px,) if per_px > 1 else ())
    a = values.reshape(shape)
    a = a.swapaxes(1, 2)
    return a.reshape((ph, pw) + ((per_px,) if per_px > 1 else ()))


def _tile(img, fmt):
    """(ph, pw[, c]) -> flat storage order."""
    tw, th = TILE[fmt]
    ph, pw = img.shape[:2]
    extra = img.shape[2:]
    a = img.reshape((ph // th, th, pw // tw, tw) + extra).swapaxes(1, 2)
    return a.reshape((-1,) + extra)


def _pad_image(rgba, fmt):
    h, w = rgba.shape[:2]
    pw, ph = padded(fmt, w, h)
    if (pw, ph) == (w, h):
        return rgba
    out = np.zeros((ph, pw, 4), np.uint8)
    out[:h, :w] = rgba
    out[:h, w:] = rgba[:, -1:]           # edge-extend to keep filtering clean
    out[h:, :] = out[h - 1:h, :]
    return out


# ------------------------------------------------------------------------------------- color helpers
def _u16(raw):
    return np.frombuffer(raw, '>u2').astype(np.uint32)


def _rgb565_to_rgba(v):
    r = (v >> 11) & 31; g = (v >> 5) & 63; b = v & 31
    out = np.empty(v.shape + (4,), np.uint8)
    out[..., 0] = (r << 3) | (r >> 2); out[..., 1] = (g << 2) | (g >> 4); out[..., 2] = (b << 3) | (b >> 2)
    out[..., 3] = 255
    return out


def _rgb5a3_to_rgba(v):
    out = np.empty(v.shape + (4,), np.uint8)
    op = (v & 0x8000) != 0
    r5 = (v >> 10) & 31; g5 = (v >> 5) & 31; b5 = v & 31
    a3 = (v >> 12) & 7; r4 = (v >> 8) & 15; g4 = (v >> 4) & 15; b4 = v & 15
    out[..., 0] = np.where(op, (r5 << 3) | (r5 >> 2), r4 * 17)
    out[..., 1] = np.where(op, (g5 << 3) | (g5 >> 2), g4 * 17)
    out[..., 2] = np.where(op, (b5 << 3) | (b5 >> 2), b4 * 17)
    out[..., 3] = np.where(op, 255, (a3 << 5) | (a3 << 2) | (a3 >> 1))
    return out


def _ia8_to_rgba(v):
    a = (v >> 8) & 255; i = v & 255
    out = np.empty(v.shape + (4,), np.uint8)
    out[..., 0] = out[..., 1] = out[..., 2] = i; out[..., 3] = a
    return out


def _rgba_to_rgb565(p):
    p = p.astype(np.uint32)
    return ((p[..., 0] * 31 + 127) // 255 << 11) | ((p[..., 1] * 63 + 127) // 255 << 5) | ((p[..., 2] * 31 + 127) // 255)


def _rgba_to_rgb5a3(p):
    """Opaque pixels use whichever mode (RGB555, or A3=7 + RGB444) reproduces them more closely."""
    p = p.astype(np.uint32)
    v_op = 0x8000 | ((p[..., 0] * 31 + 127) // 255 << 10) | ((p[..., 1] * 31 + 127) // 255 << 5) | ((p[..., 2] * 31 + 127) // 255)
    v_tr = (((p[..., 3] * 7 + 127) // 255) << 12) | (((p[..., 0] * 15 + 127) // 255) << 8) | \
           (((p[..., 1] * 15 + 127) // 255) << 4) | ((p[..., 2] * 15 + 127) // 255)
    opaque = p[..., 3] >= 0xE0
    v_tr7 = (v_tr & 0x0FFF) | 0x7000
    err = lambda v: np.abs(_rgb5a3_to_rgba(v).astype(np.int32) - p.astype(np.int32)).sum(-1)
    use_444 = opaque & (err(v_tr7) < err(v_op))
    return np.where(use_444, v_tr7, np.where(opaque, v_op, v_tr))


def _luma(p):
    p = p.astype(np.uint32)
    return ((p[..., 0] * 77 + p[..., 1] * 150 + p[..., 2] * 29 + 128) >> 8).astype(np.uint32)


def palette_to_rgba(raw, tlut_fmt):
    v = _u16(raw)
    if tlut_fmt == TLUT_IA8:
        return _ia8_to_rgba(v)
    if tlut_fmt == TLUT_RGB565:
        return _rgb565_to_rgba(v)
    return _rgb5a3_to_rgba(v)


def rgba_to_palette(colors, tlut_fmt):
    c = np.asarray(colors, np.uint8)
    if tlut_fmt == TLUT_IA8:
        v = (c[..., 3].astype(np.uint32) << 8) | _luma(c)
    elif tlut_fmt == TLUT_RGB565:
        v = _rgba_to_rgb565(c)
    else:
        v = _rgba_to_rgb5a3(c)
    return v.astype('>u2').tobytes()


# ------------------------------------------------------------------------------------------- decode
def decode(raw, fmt, w, h, palette=None, tlut_fmt=TLUT_RGB5A3):
    """Decode one image (one mip level). palette: raw TLUT bytes for C4/C8/C14X2."""
    pw, ph = padded(fmt, w, h)
    need = data_size(fmt, w, h)
    raw = bytes(raw[:need]).ljust(need, b'\0')
    b = np.frombuffer(raw, np.uint8)
    if fmt == I4:
        n = np.empty(b.size * 2, np.uint8); n[0::2] = b >> 4; n[1::2] = b & 15
        i = _untile(n * 17, fmt, w, h)
        out = np.stack([i, i, i, i], -1)
    elif fmt == I8:
        i = _untile(b, fmt, w, h); out = np.stack([i, i, i, i], -1)
    elif fmt == IA4:
        a = (b >> 4) * 17; i = (b & 15) * 17
        a = _untile(a, fmt, w, h); i = _untile(i, fmt, w, h)
        out = np.stack([i, i, i, a], -1).astype(np.uint8)
    elif fmt == IA8:
        out = _untile(_ia8_to_rgba(_u16(raw)).reshape(-1, 4), fmt, w, h, 4)
    elif fmt == RGB565:
        out = _untile(_rgb565_to_rgba(_u16(raw)).reshape(-1, 4), fmt, w, h, 4)
    elif fmt == RGB5A3:
        out = _untile(_rgb5a3_to_rgba(_u16(raw)).reshape(-1, 4), fmt, w, h, 4)
    elif fmt == RGBA8:
        t = b.reshape(-1, 2, 16, 2)                  # tile, (AR|GB), pixel, byte
        px = np.stack([t[:, 0, :, 1], t[:, 1, :, 0], t[:, 1, :, 1], t[:, 0, :, 0]], -1).reshape(-1, 4)
        out = _untile(px, fmt, w, h, 4)
    elif fmt in (C4, C8, C14X2):
        if palette is None:
            raise ValueError('%s needs a palette' % NAMES[fmt])
        pal = palette_to_rgba(palette, tlut_fmt)
        if fmt == C4:
            idx = np.empty(b.size * 2, np.uint32); idx[0::2] = b >> 4; idx[1::2] = b & 15
        elif fmt == C8:
            idx = b.astype(np.uint32)
        else:
            idx = _u16(raw) & 0x3FFF
        idx = np.minimum(idx, len(pal) - 1)
        out = _untile(pal[idx], fmt, w, h, 4)
    elif fmt == CMPR:
        out = _decode_cmpr(b, w, h)
    else:
        raise ValueError('unsupported texture format %d' % fmt)
    return np.ascontiguousarray(out[:h, :w].astype(np.uint8))


def _decode_cmpr(b, w, h):
    pw, ph = padded(CMPR, w, h)
    blocks = b.reshape(-1, 8)                               # 4 sub-blocks per 8x8 tile, row-major 2x2
    c0 = (blocks[:, 0].astype(np.uint32) << 8) | blocks[:, 1]
    c1 = (blocks[:, 2].astype(np.uint32) << 8) | blocks[:, 3]
    p0 = _rgb565_to_rgba(c0).astype(np.int32); p1 = _rgb565_to_rgba(c1).astype(np.int32)
    four = c0 > c1
    # GameCube hardware blends 5/8 + 3/8 (as Dolphin emulates), not exact thirds
    p2 = np.where(four[:, None], (5 * p0 + 3 * p1) >> 3, (p0 + p1) // 2)
    p3 = np.where(four[:, None], (3 * p0 + 5 * p1) >> 3, (p0 + p1) // 2)
    p2[:, 3] = 255
    p3[:, 3] = np.where(four, 255, 0)
    pal = np.stack([p0, p1, p2, p3], 1)                      # (blocks, 4, 4)
    bits = blocks[:, 4:8]
    idx = np.stack([(bits >> s) & 3 for s in (6, 4, 2, 0)], -1).reshape(-1, 16)   # row-major 4x4
    px = np.take_along_axis(pal, idx[:, :, None].repeat(4, 2), 1)              # (blocks, 16, 4)
    px = px.reshape(-1, 2, 2, 4, 4, 4)            # tile, subrow, subcol, y, x, c
    tiles_x = pw // 8
    px = px.reshape(ph // 8, tiles_x, 2, 2, 4, 4, 4).transpose(0, 2, 4, 1, 3, 5, 6)
    return px.reshape(ph, pw, 4).astype(np.uint8)


# ------------------------------------------------------------------------------------------- encode
def encode(rgba, fmt, palette_colors=None, tlut_fmt=TLUT_RGB5A3):
    """Encode an RGBA image. For C4/C8 returns (data, palette_bytes); otherwise data bytes."""
    rgba = np.asarray(rgba, np.uint8)
    if rgba.ndim == 2:
        rgba = np.stack([rgba] * 3 + [np.full_like(rgba, 255)], -1)
    img = _pad_image(rgba, fmt)
    if fmt == I4:
        v = (_luma(img) * 15 + 127) // 255
        t = _tile(v, fmt).astype(np.uint8)
        return ((t[0::2] << 4) | t[1::2]).tobytes()
    if fmt == I8:
        return _tile(_luma(img), fmt).astype(np.uint8).tobytes()
    if fmt == IA4:
        a = (img[..., 3].astype(np.uint32) * 15 + 127) // 255; i = (_luma(img) * 15 + 127) // 255
        return _tile((a << 4) | i, fmt).astype(np.uint8).tobytes()
    if fmt == IA8:
        v = (img[..., 3].astype(np.uint32) << 8) | _luma(img)
        return _tile(v, fmt).astype('>u2').tobytes()
    if fmt == RGB565:
        return _tile(_rgba_to_rgb565(img), fmt).astype('>u2').tobytes()
    if fmt == RGB5A3:
        return _tile(_rgba_to_rgb5a3(img), fmt).astype('>u2').tobytes()
    if fmt == RGBA8:
        t = _tile(img, fmt).reshape(-1, 16, 4)
        ar = np.stack([t[..., 3], t[..., 0]], -1).reshape(-1, 32)
        gb = np.stack([t[..., 1], t[..., 2]], -1).reshape(-1, 32)
        return np.concatenate([ar, gb], 1).astype(np.uint8).tobytes()
    if fmt in (C4, C8):
        n = 16 if fmt == C4 else 256
        idx, pal = quantize(img, n, palette_colors)
        t = _tile(idx, fmt).astype(np.uint8)
        data = ((t[0::2] << 4) | t[1::2]).tobytes() if fmt == C4 else t.tobytes()
        pal = np.vstack([pal, np.zeros((n - len(pal), 4), np.uint8)]) if len(pal) < n else pal[:n]
        return data, rgba_to_palette(pal, tlut_fmt)
    if fmt == CMPR:
        return _encode_cmpr(img)
    raise ValueError('cannot encode format %d' % fmt)


def quantize(img, n, palette_colors=None):
    """Return (index image, palette RGBA array). Uses Pillow's quantizer (alpha-aware)."""
    from PIL import Image
    h, w = img.shape[:2]
    if palette_colors is not None:
        pal = np.asarray(palette_colors, np.int32)
        d = ((img.reshape(-1, 1, 4).astype(np.int32) - pal[None]) ** 2).sum(-1)
        return d.argmin(1).reshape(h, w).astype(np.uint32), pal.astype(np.uint8)
    im = Image.fromarray(img, 'RGBA')
    q = im.quantize(colors=n, method=Image.FASTOCTREE, dither=Image.NONE)
    pal = np.array(q.getpalette('RGBA')[:4 * n], np.uint8).reshape(-1, 4)
    return np.array(q, np.uint32), pal


def _encode_cmpr(img):
    ph, pw = img.shape[:2]
    # (tiles_y, tiles_x, subrow, subcol, 4, 4, 4) -> blocks in storage order
    t = img.reshape(ph // 8, 2, 4, pw // 8, 2, 4, 4).transpose(0, 3, 1, 4, 2, 5, 6).reshape(-1, 16, 4)
    rgb = t[..., :3].astype(np.float32); alpha = t[..., 3]
    transparent = alpha < 128
    has_t = transparent.any(1)
    out = np.zeros((len(t), 8), np.uint8)
    # principal-axis endpoints (opaque pixels only)
    w8 = (~transparent).astype(np.float32)[..., None]
    cnt = np.maximum(w8.sum(1), 1)
    mean = (rgb * w8).sum(1) / cnt
    d = (rgb - mean[:, None]) * w8
    cov = np.einsum('bpi,bpj->bij', d, d)
    axis = np.ones((len(t), 3), np.float32)
    for _ in range(8):
        axis = np.einsum('bij,bj->bi', cov, axis)
        axis /= np.maximum(np.linalg.norm(axis, axis=1, keepdims=True), 1e-6)
    proj = np.einsum('bpi,bi->bp', rgb - mean[:, None], axis)
    proj = np.where(transparent, np.nan, proj)
    lo = np.nanmin(np.where(np.isnan(proj).all(1, keepdims=True), 0, proj), 1)
    hi = np.nanmax(np.where(np.isnan(proj).all(1, keepdims=True), 0, proj), 1)
    e0 = np.clip(mean + axis * hi[:, None], 0, 255); e1 = np.clip(mean + axis * lo[:, None], 0, 255)
    c0 = _rgba_to_rgb565(np.concatenate([e0, np.full((len(t), 1), 255)], 1).astype(np.uint8))
    c1 = _rgba_to_rgb565(np.concatenate([e1, np.full((len(t), 1), 255)], 1).astype(np.uint8))
    # 4-color blocks need c0 > c1; 3-color+transparent blocks need c0 <= c1
    swap = np.where(has_t, c0 > c1, c0 < c1)
    c0, c1 = np.where(swap, c1, c0), np.where(swap, c0, c1)
    same = (c0 == c1) & ~has_t
    c1 = np.where(same & (c0 > 0), c0 - 1, c1)
    c0 = np.where(same & (c0 == 0), 1, c0)
    p0 = _rgb565_to_rgba(c0).astype(np.int32)[:, :3]; p1 = _rgb565_to_rgba(c1).astype(np.int32)[:, :3]
    four = c0 > c1
    p2 = np.where(four[:, None], (5 * p0 + 3 * p1) >> 3, (p0 + p1) // 2)
    p3 = np.where(four[:, None], (3 * p0 + 5 * p1) >> 3, 0)
    pal = np.stack([p0, p1, p2, p3], 1).astype(np.float32)          # (b, 4, 3)
    dist = ((rgb[:, :, None, :] - pal[:, None, :, :]) ** 2).sum(-1)   # (b, 16, 4)
    dist[~four, :, 3] = np.inf
    idx = dist.argmin(-1)
    idx = np.where(transparent & ~four[:, None], 3, idx)
    out[:, 0] = c0 >> 8; out[:, 1] = c0 & 255; out[:, 2] = c1 >> 8; out[:, 3] = c1 & 255
    rows = idx.reshape(-1, 4, 4)
    out[:, 4:8] = ((rows[..., 0] << 6) | (rows[..., 1] << 4) | (rows[..., 2] << 2) | rows[..., 3]).astype(np.uint8)
    return out.tobytes()


def encode_mips(rgba, fmt, levels, **kw):
    """Encode a mip chain (base + levels-1 halvings), Pillow Lanczos downscaling."""
    from PIL import Image
    im = Image.fromarray(np.asarray(rgba, np.uint8), 'RGBA')
    out = b''; pal = None
    w, h = im.size
    for _ in range(levels):
        lvl = np.array(im.resize((w, h), Image.LANCZOS) if im.size != (w, h) else im)
        r = encode(lvl, fmt, palette_colors=pal, **kw) if fmt in (C4, C8) else encode(lvl, fmt, **kw)
        if fmt in (C4, C8):
            data, pal_bytes = r
            if pal is None:
                pal = palette_to_rgba(pal_bytes, kw.get('tlut_fmt', TLUT_RGB5A3)); first_pal = pal_bytes
            out += data
        else:
            out += r
        w, h = max(1, w // 2), max(1, h // 2)
    return (out, first_pal) if fmt in (C4, C8) else out

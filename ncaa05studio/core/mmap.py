"""EA 'MMAP' texture bundles (NCAA 05 GameCube: uniforms in PLADATA.DAT, faces, stadium art, UI).

  0x00 'MMAP'  u16 2, u16 0, bytes 00 01 02 03
  0x0C u16 texture count, u16 image count
  0x10 u16 palette count, u16 0
  0x14 u32 end of the texture-name block, u32 image table offset (0x28; 0 when there are no images), u32 palette table offset (0 = none),
       u32 footer offset, u32 0
  image table: 16 bytes each - u16 width, u16 height, u16 GX format, u16 0, u32 data size, u32 data offset
  palette table: 12 bytes each - u16 flag (0/1, kept as found), u16 TLUT format (0 IA8, 1 RGB565, 2 RGB5A3), u16 0, u16 byte size,
       u32 data offset
  footer: texture names, 16 bytes each; then 12 bytes per texture - u16 palette count, u16 mip levels,
       u16 first image, u16 0, u16 first palette, u16 0; then the bundle's trailing bytes (kept as they are)
A texture = `levels` consecutive images (mip chain) and `palette count` consecutive palettes (colour variants).
"""
import struct

from . import gxtex

MAGIC = b'MMAP'


class MMapError(Exception):
    pass


class Image:
    __slots__ = ('width', 'height', 'fmt', 'data')

    def __init__(self, width, height, fmt, data):
        self.width, self.height, self.fmt, self.data = width, height, fmt, data


class Palette:
    __slots__ = ('fmt', 'data', 'flag')

    def __init__(self, fmt, data, flag=1):
        self.fmt, self.data, self.flag = fmt, data, flag


class Texture:
    __slots__ = ('name', 'images', 'palettes')

    def __init__(self, name, images, palettes):
        self.name, self.images, self.palettes = name, images, palettes

    @property
    def width(self):
        return self.images[0].width

    @property
    def height(self):
        return self.images[0].height

    @property
    def fmt(self):
        return self.images[0].fmt

    def decode(self, level=0, palette=0):
        im = self.images[level]
        pal = self.palettes[palette] if self.palettes else None
        return gxtex.decode(im.data, im.fmt, im.width, im.height,
                            pal.data if pal else None, pal.fmt if pal else gxtex.TLUT_RGB5A3)

    def describe(self):
        return '%s %dx%d %s, %d level(s), %d palette(s)' % (
            self.name, self.width, self.height, gxtex.NAMES.get(self.fmt, self.fmt), len(self.images), len(self.palettes))


class MMap:
    def __init__(self, data):
        b = bytes(data)
        if b[:4] != MAGIC:
            raise MMapError('not an MMAP bundle')
        self.head = b[:0x28]
        ntex, nimg = struct.unpack_from('>HH', b, 0x0C)
        npal = struct.unpack_from('>H', b, 0x10)[0]
        _, o_img, o_pal, o_foot = struct.unpack_from('>IIII', b, 0x14)
        imgs = []
        for i in range(nimg):
            w, h, fmt, _z, size, off = struct.unpack_from('>HHHHII', b, o_img + 16 * i)
            imgs.append(Image(w, h, fmt, b[off:off + size]))
        pals = []
        for i in range(npal if o_pal else 0):
            flag, fmt, _z, size, off = struct.unpack_from('>HHHHI', b, o_pal + 12 * i)
            pals.append(Palette(fmt, b[off:off + size], flag))
        names = [b[o_foot + 16 * i:o_foot + 16 * i + 16].split(b'\0')[0].decode('latin-1') for i in range(ntex)]
        rec = o_foot + 16 * ntex
        self.textures = []
        for i in range(ntex):
            npv, levels, first_img, _z, first_pal, _z2 = struct.unpack_from('>HHHHHH', b, rec + 12 * i)
            self.textures.append(Texture(names[i], imgs[first_img:first_img + levels],
                                         pals[first_pal:first_pal + npv] if pals else []))
        self.tail = b[rec + 12 * ntex:]
        self.extra_header = b[0x04:0x0C]

    def __getitem__(self, name):
        for t in self.textures:
            if t.name == name:
                return t
        raise KeyError(name)

    def names(self):
        return [t.name for t in self.textures]

    def to_bytes(self):
        """Rebuild the bundle (sizes may change). Layout: header, image table, image data, palette table,
        palette data, footer."""
        imgs, pals, recs = [], [], []
        for t in self.textures:
            recs.append((len(t.palettes), len(t.images), len(imgs), len(pals)))
            imgs.extend(t.images); pals.extend(t.palettes)
        o_img = 0x28 if imgs else 0
        pos = 0x28 + 16 * len(imgs)
        if imgs:
            pos = (pos + 31) & ~31
        img_table = bytearray(); img_data = bytearray(); data_start = pos
        for im in imgs:
            pos = (pos + 31) & ~31
            img_data.extend(b'\0' * (pos - data_start - len(img_data)))
            img_table += struct.pack('>HHHHII', im.width, im.height, im.fmt, 0, len(im.data), pos)
            img_data += im.data; pos += len(im.data)
        o_pal = 0
        pal_table = bytearray(); pal_data = bytearray()
        if pals:
            o_pal = (pos + 3) & ~3 if imgs else 0x28
            pos = o_pal + 12 * len(pals)
            pal_start = (pos + 31) & ~31
            pos = pal_start
            for p in pals:
                pos = (pos + 31) & ~31
                pal_data.extend(b'\0' * (pos - pal_start - len(pal_data)))
                pal_table += struct.pack('>HHHHI', p.flag, p.fmt, 0, len(p.data), pos)
                pal_data += p.data; pos += len(p.data)
        o_foot = (pos + 31) & ~31
        foot = bytearray()
        for t in self.textures:
            foot += t.name.encode('latin-1')[:15].ljust(16, b'\0')
        for npv, levels, first_img, first_pal in recs:
            foot += struct.pack('>HHHHHH', npv, levels, first_img, 0, first_pal, 0)
        foot += self.tail
        out = bytearray(o_foot + len(foot))
        out[0:4] = MAGIC; out[4:0x0C] = self.extra_header
        struct.pack_into('>HHHH', out, 0x0C, len(self.textures), len(imgs), len(pals), 0)
        struct.pack_into('>IIIII', out, 0x14, o_foot + 16 * len(self.textures), o_img, o_pal, o_foot, 0)
        if imgs:
            out[o_img:o_img + len(img_table)] = img_table
        out[data_start:data_start + len(img_data)] = img_data
        if pals:
            out[o_pal:o_pal + len(pal_table)] = pal_table
            out[pal_start:pal_start + len(pal_data)] = pal_data
        out[o_foot:] = foot
        return bytes(out)

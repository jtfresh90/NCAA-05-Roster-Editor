"""EA TERF archives (the .DAT files on the NCAA 05 GameCube disc) and their codec-1 compression.

  'TERF' u32 header size, u16?, u8 ?, u8 ?, u16 ?, u16 entry count (at 0x0E)
  'DIR1' u32 size, then (u32 offset, u32 stored size) per entry; offsets are relative to the DATA tag
  'COMP' u32 size, then (u32 codec, u32 raw size) per entry            (absent in some archives)
  'DATA' u32 size, entry data, each entry aligned to the u16 at 0x0C (4 or 0x40)

Codec 0 = stored. Codec 1 = byte RLE with escape 0x21: '21 vv cc' expands to cc copies of vv; every literal
0x21 and every run of 4+ equal bytes is escaped; runs are capped at 255. Other codecs (e.g. LZH1 in model
archives) are passed through untouched.
"""
import struct

__all__ = ['rle21_decode', 'rle21_encode', 'Terf', 'TerfError']


class TerfError(Exception):
    pass


def rle21_decode(src, expected=None):
    out = bytearray(); i = 0; n = len(src)
    while i < n:
        b = src[i]
        if b == 0x21:
            if i + 2 >= n:
                break
            out += bytes((src[i + 1],)) * src[i + 2]; i += 3
        else:
            out.append(b); i += 1
    if expected is not None:
        if len(out) < expected:
            raise TerfError('RLE stream decoded to %d bytes, expected %d' % (len(out), expected))
        del out[expected:]
    return bytes(out)


def rle21_encode(src):
    out = bytearray(); i = 0; n = len(src)
    while i < n:
        v = src[i]; j = i
        while j < n and src[j] == v and j - i < 255:
            j += 1
        if v == 0x21 or j - i >= 4:
            out += bytes((0x21, v, j - i))
        else:
            out += src[i:j]
        i = j
    return bytes(out)


class Terf:
    def __init__(self, data, endian=None):
        d = self.d = bytes(data)
        if d[:4] != b'TERF':
            raise TerfError('not a TERF archive')
        if endian is None:   # PS2 archives store the header size (0x10/0x40/0x80) little-endian at offset 4
            endian = '<' if struct.unpack_from('<I', d, 4)[0] < 0x10000 else '>'
        self.E = E = endian
        self.align = struct.unpack_from(E + 'H', d, 12)[0] or 0x40
        self.n = struct.unpack_from(E + 'H', d, 14)[0]
        self.dir1, self.comp_off, self.data = d.find(b'DIR1'), d.find(b'COMP'), d.find(b'DATA')
        if self.comp_off > self.data:
            self.comp_off = -1
        self.dirs = [struct.unpack_from(E + 'II', d, self.dir1 + 8 + 8 * i) for i in range(self.n)]
        if self.comp_off >= 0:
            self.comps = [struct.unpack_from(E + 'II', d, self.comp_off + 8 + 8 * i) for i in range(self.n)]
        else:
            self.comps = [(0, s) for _, s in self.dirs]
        self._replace = {}

    def stored(self, i):
        o, s = self.dirs[i]
        return self.d[self.data + o:self.data + o + s]

    def codec(self, i):
        return self.comps[i][0]

    def entry(self, i):
        """Decoded bytes of entry i (codec 0 or 1)."""
        if i in self._replace:
            return self._replace[i][3]
        c, raw = self.comps[i]
        s = self.stored(i)
        if c == 0:
            return s
        if c == 1:
            return rle21_decode(s, raw)
        raise TerfError('entry %d uses codec %d, which this tool does not decode' % (i, c))

    def replace(self, i, raw, codec=None):
        """Stage new decoded bytes for entry i. codec None keeps the entry's codec (0 or 1)."""
        c = self.comps[i][0] if codec is None else codec
        if c == 0:
            stored = bytes(raw)
        elif c == 1:
            stored = rle21_encode(raw)
        else:
            raise TerfError('cannot encode codec %d' % c)
        self._replace[i] = (c, stored, len(raw), bytes(raw))

    def to_bytes(self):
        if self.E != '>':
            raise TerfError('writing PS2 archives is not supported')
        d = self.d
        dirs = list(self.dirs); comps = list(self.comps)
        head = bytearray(d[:self.data + 8]); body = bytearray()
        a = self.align; mask = a - 1
        pos = 8
        for i in sorted(range(self.n), key=lambda i: (self.dirs[i][0], i)):
            o, s = self.dirs[i]
            if i in self._replace:
                c, blob, usize, _ = self._replace[i]; comps[i] = (c, usize)
            elif s == 0:
                pos = (pos + mask) & ~mask; dirs[i] = (pos, 0); pos += 1
                continue
            else:
                blob = d[self.data + o:self.data + o + s]
            pos = (pos + mask) & ~mask
            dirs[i] = (pos, len(blob))
            need = pos - 8
            if len(body) < need:
                body.extend(b'\0' * (need - len(body)))
            body[need:need + len(blob)] = blob
            pos += len(blob)
        end = (pos + mask) & ~mask          # file ends at the alignment after the last (possibly empty) slot
        body.extend(b'\0' * (end - 8 - len(body)))
        for i in range(self.n):
            struct.pack_into('>II', head, self.dir1 + 8 + 8 * i, *dirs[i])
            if self.comp_off >= 0:
                struct.pack_into('>II', head, self.comp_off + 8 + 8 * i, *comps[i])
        out = head + body
        struct.pack_into('>I', out, self.data + 4, len(out) - self.data)
        return bytes(out)

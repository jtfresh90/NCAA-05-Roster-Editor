"""GameCube disc images (.iso/.gcm) and Dolphin's extracted-disc folders.

  0x0000 boot.bin (0x440): game id at 0; u32 at 0x420 main.dol offset, 0x424 FST offset, 0x428 FST size
  0x0440 bi2.bin (0x2000)
  0x2440 apploader: 0x20-byte header (u32 code size at 0x14, u32 trailer size at 0x18), code, trailer
  FST: 12-byte entries (u8 is_dir, u24 name offset, u32 file offset | parent, u32 size | next index),
       entry 0 is the root and its third word is the entry count; the string table follows the entries.

Two ways to ship edited files:
  * build_image(): copy the image and write each changed file in place when it fits, otherwise append it at
    the end of the image (32 KiB aligned) and point the FST at the new copy. The image may grow past the size of
    a real disc; that is fine for Dolphin.
  * extract(): write Dolphin's extracted-disc layout (sys/ + files/). Dolphin boots it from sys/main.dol and
    builds the file table itself, so files can be any size.
"""
import os
import shutil
import struct

APPEND_ALIGN = 0x8000


class DiscError(Exception):
    pass


class FstEntry:
    __slots__ = ('index', 'is_dir', 'name', 'path', 'offset', 'size')

    def __init__(self, index, is_dir, name, path, offset, size):
        self.index, self.is_dir, self.name, self.path, self.offset, self.size = index, is_dir, name, path, offset, size


class Disc:
    def __init__(self, path):
        self.path = path
        with open(path, 'rb') as fh:
            self.boot = fh.read(0x440)
            self.bi2 = fh.read(0x2000)
            if len(self.boot) < 0x440:
                raise DiscError('file is too small to be a GameCube disc image')
            fh.seek(0x2440)
            ahead = fh.read(0x20)
            code, trailer = struct.unpack_from('>II', ahead, 0x14)
            fh.seek(0x2440)
            self.apploader = fh.read(0x20 + code + trailer)
            fh.seek(0x200)
            self.nkit = fh.read(4) == b'NKIT'
        self.game_id = self.boot[:6].decode('latin-1', 'replace')
        self.title = self.boot[0x20:0x60].split(b'\0')[0].decode('latin-1', 'replace')
        self.dol_offset, self.fst_offset, self.fst_size = struct.unpack_from('>III', self.boot, 0x420)
        with open(path, 'rb') as fh:
            fh.seek(self.fst_offset)
            self.fst = bytearray(fh.read(self.fst_size))
            fh.seek(self.dol_offset)
            head = fh.read(0x100)
            offs = struct.unpack_from('>18I', head, 0)
            sizes = struct.unpack_from('>18I', head, 0x90)
            dol_len = max(o + s for o, s in zip(offs, sizes) if s)
            fh.seek(self.dol_offset)
            self.dol = fh.read(dol_len)
        self.entries = self._parse_fst()
        self.files = {e.path: e for e in self.entries if not e.is_dir}

    def _parse_fst(self):
        f = self.fst
        count = struct.unpack_from('>I', f, 8)[0]
        strings = count * 12
        out = [FstEntry(0, True, '', '', 0, count)]
        stack = [(count, '')]   # (end index, path prefix)
        for i in range(1, count):
            while stack and i >= stack[-1][0]:
                stack.pop()
            w0, a, b = struct.unpack_from('>III', f, i * 12)
            is_dir = (w0 >> 24) != 0
            nameoff = w0 & 0xFFFFFF
            end = f.index(b'\0', strings + nameoff)
            name = f[strings + nameoff:end].decode('latin-1')
            prefix = stack[-1][1] if stack else ''
            path = prefix + name
            out.append(FstEntry(i, is_dir, name, path, a, b))
            if is_dir:
                stack.append((b, path + '/'))
        return out

    def find(self, name):
        """Look a file up by full path or by bare file name (case-insensitive)."""
        if name in self.files:
            return self.files[name]
        low = name.lower().lstrip('/')
        hits = [e for p, e in self.files.items() if p.lower() == low or e.name.lower() == low]
        if len(hits) == 1:
            return hits[0]
        raise DiscError('%s: %s on the disc' % (name, 'not found' if not hits else 'more than one match'))

    def read(self, name):
        e = self.find(name)
        with open(self.path, 'rb') as fh:
            fh.seek(e.offset)
            return fh.read(e.size)

    # ------------------------------------------------------------------------------------------- writing
    def build_image(self, out_path, replacements, progress=None):
        """replacements: {disc path or file name: bytes}. Returns {path: 'in place' | 'appended'}."""
        if os.path.abspath(out_path) == os.path.abspath(self.path):
            raise DiscError('write to a new file; the original image is never modified')
        plan = {self.find(k).path: v for k, v in replacements.items()}
        tmp = out_path + '.tmp'
        shutil.copyfile(self.path, tmp)
        result = {}
        fst = bytearray(self.fst)
        with open(tmp, 'r+b') as fh:
            fh.seek(0, 2)
            end = fh.tell()
            for path, data in plan.items():
                e = self.files[path]
                if len(data) <= e.size:
                    fh.seek(e.offset); fh.write(data)
                    offset = e.offset; result[path] = 'in place'
                else:
                    end = (end + APPEND_ALIGN - 1) // APPEND_ALIGN * APPEND_ALIGN
                    fh.seek(end); fh.write(data)
                    offset = end; end += len(data); result[path] = 'appended'
                struct.pack_into('>II', fst, e.index * 12 + 4, offset, len(data))
                if progress:
                    progress(path)
            fh.seek(self.fst_offset); fh.write(fst)
            if fh.tell() < end:
                fh.seek(end - 1)
                if not fh.read(1):
                    fh.seek(end - 1); fh.write(b'\0')
        os.replace(tmp, out_path)
        return result

    def extract(self, out_dir, replacements=None, progress=None):
        """Write Dolphin's extracted-disc layout: out_dir/sys/{boot.bin,bi2.bin,apploader.img,main.dol}, files/."""
        replacements = {self.find(k).path: v for k, v in (replacements or {}).items()}
        sysd = os.path.join(out_dir, 'sys'); filesd = os.path.join(out_dir, 'files')
        os.makedirs(sysd, exist_ok=True); os.makedirs(filesd, exist_ok=True)
        for name, data in (('boot.bin', self.boot), ('bi2.bin', self.bi2),
                           ('apploader.img', self.apploader), ('main.dol', self.dol)):
            with open(os.path.join(sysd, name), 'wb') as fh:
                fh.write(data)
        with open(self.path, 'rb') as src:
            for e in self.entries:
                if e.index == 0:
                    continue
                target = os.path.join(filesd, *e.path.split('/'))
                if e.is_dir:
                    os.makedirs(target, exist_ok=True); continue
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with open(target, 'wb') as out:
                    if e.path in replacements:
                        out.write(replacements[e.path])
                    else:
                        src.seek(e.offset); left = e.size
                        while left:
                            chunk = src.read(min(left, 1 << 20))
                            if not chunk:
                                raise DiscError('image ends inside %s' % e.path)
                            out.write(chunk); left -= len(chunk)
                if progress:
                    progress(e.path)
        return out_dir


def make_test_image(path, files, game_id=b'GCUE69'):
    """Build a small, valid GameCube image (used by the tests). files: {'DATA/X.DAT': bytes, ...}."""
    boot = bytearray(0x440); boot[:6] = game_id; boot[0x20:0x30] = b'TEST IMAGE'.ljust(16, b'\0')
    bi2 = bytes(0x2000)
    code = b'\x60\x00\x00\x00' * 8
    app = bytearray(0x20); app[:10] = b'2004/01/01'; struct.pack_into('>III', app, 0x10, 0x81200000, len(code), 0)
    app = bytes(app) + code
    dol = bytearray(0x100); struct.pack_into('>I', dol, 0, 0x100); struct.pack_into('>I', dol, 0x48, 0x80003100)
    struct.pack_into('>I', dol, 0x90, 0x20); dol += b'\x4e\x80\x00\x20' * 8
    # directory tree
    tree = {}
    for p in files:
        parts = p.split('/'); node = tree
        for d in parts[:-1]:
            node = node.setdefault(d, {})
        node[parts[-1]] = files[p]
    entries, strings = [], bytearray()

    def add(name, node, parent):
        off = len(strings); strings.extend(name.encode() + b'\0')
        if isinstance(node, dict):
            idx = len(entries); entries.append([1, off, parent, 0])
            for k in sorted(node):
                add(k, node[k], idx)
            entries[idx][3] = len(entries)
        else:
            entries.append([0, off, 0, node])
    entries.append([1, 0, 0, 0]); strings.extend(b'\0')
    for k in sorted(tree):
        add(k, tree[k], 0)
    entries[0][3] = len(entries)
    dol_off = 0x2440 + len(app); dol_off = (dol_off + 0xFF) & ~0xFF
    fst_off = (dol_off + len(dol) + 0xFF) & ~0xFF
    fst_size = len(entries) * 12 + len(strings)
    pos = (fst_off + fst_size + 0x7FFF) & ~0x7FFF
    blobs = []
    for e in entries:
        if not e[0]:
            data = e[3]; e[2] = pos; e[3] = len(data); blobs.append((pos, data)); pos = (pos + len(data) + 0x7FFF) & ~0x7FFF
    fst = bytearray()
    for is_dir, off, a, b in entries:
        fst += struct.pack('>III', (is_dir << 24) | off, a, b)
    fst += strings
    struct.pack_into('>IIII', boot, 0x420, dol_off, fst_off, fst_size, fst_size)
    img = bytearray(pos)
    img[0:0x440] = boot; img[0x440:0x2440] = bi2; img[0x2440:0x2440 + len(app)] = app
    img[dol_off:dol_off + len(dol)] = dol; img[fst_off:fst_off + fst_size] = fst
    for off, data in blobs:
        img[off:off + len(data)] = data
    with open(path, 'wb') as fh:
        fh.write(img)
    return path

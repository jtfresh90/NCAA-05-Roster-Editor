"""Read-only ISO 9660 (PlayStation 2 DVD images), with the same interface as gcm.Disc for reading files."""
import struct

from .gcm import DiscError, FstEntry

SECTOR = 2048


class IsoDisc:
    platform = 'ps2'

    def __init__(self, path):
        self.path = path
        with open(path, 'rb') as fh:
            fh.seek(16 * SECTOR)
            pvd = fh.read(SECTOR)
            if pvd[1:6] != b'CD001':
                raise DiscError('not an ISO 9660 image')
            self.title = pvd[40:72].decode('latin-1').strip()
            self.game_id = self.title
            root = pvd[156:156 + 34]
            self.files = {}
            self.entries = []
            self._walk(fh, root, '')
        self.nkit = False

    def _walk(self, fh, rec, prefix, depth=0):
        extent, size = struct.unpack_from('<I', rec, 2)[0], struct.unpack_from('<I', rec, 10)[0]
        if depth > 16:
            return
        fh.seek(extent * SECTOR)
        data = fh.read(size)
        pos = 0
        while pos < len(data):
            n = data[pos]
            if n == 0:                                   # records do not cross sector ends
                pos = (pos // SECTOR + 1) * SECTOR
                continue
            r = data[pos:pos + n]
            name_len = r[32]
            name = r[33:33 + name_len]
            flags = r[25]
            pos += n
            if name in (b'\x00', b'\x01'):
                continue
            name = name.decode('latin-1').split(';')[0]
            path = prefix + name
            if flags & 2:
                self._walk(fh, r, path + '/', depth + 1)
            else:
                e = FstEntry(len(self.entries), False, name, path,
                             struct.unpack_from('<I', r, 2)[0] * SECTOR, struct.unpack_from('<I', r, 10)[0])
                self.entries.append(e)
                self.files[path] = e

    def find(self, name):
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


def open_disc(path):
    """GameCube image (.iso/.gcm, incl. NKit) or PS2 ISO 9660 image."""
    from .gcm import Disc
    with open(path, 'rb') as fh:
        fh.seek(16 * SECTOR)
        if fh.read(6)[1:6] == b'CD001':
            return IsoDisc(path)
    return Disc(path)

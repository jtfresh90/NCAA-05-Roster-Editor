"""EA "DB" databases as used by NCAA Football 2005 (GameCube) and its PS2 siblings.

Layout (all integers in the file's byte order: big-endian on GameCube, little-endian on PS2):

  0x00  'DB' 00 08            magic + version
  0x04  u8 endian flag (1 = big-endian), 3 bytes 0
  0x08  u32 total size of the DB in bytes (including the 4-byte trailer)
  0x0C  u32 0
  0x10  u32 table count N
  0x14  u32 CRC of bytes 0x00..0x13
  0x18  N x (char[4] name, u32 offset)   name byte-reversed on big-endian; offset relative to 0x18 + 8N
  ...   one block per table:
        +0x00 u32 CRC of the previous region (table directory for the first table,
                  else the previous table's descriptors + records region)
        +0x04 u32 unknown (2 or 6)
        +0x08 u32 record length in bytes
        +0x0C u32 record length in bits
        +0x10 u32 0
        +0x14 u16 max records, +0x16 u16 current records
        +0x18 u32 unknown (0xFFFF)
        +0x1C u8 field count, u8 index count, u16 0, u32 0
        +0x24 u32 CRC of header bytes +0x04..+0x23
        +0x28 field descriptors, 16 bytes each: u32 type, u32 bit offset, char[4] name, u32 bit count
        then the records region (max records x record length) up to the next table block
  end-4 u32 CRC of the last table's descriptors + records region

CRC: CRC-32, polynomial 0x04C11DB7, MSB-first, init 0xFFFFFFFF, no final XOR.
Records are bit-packed: MSB-first on big-endian files, LSB-first on little-endian files.
Field types: 0 string, 1 binary, 2 signed int, 3 unsigned int, 4 float.
"""
import struct

__all__ = ['crc32_ea', 'Field', 'Table', 'Database', 'DBError']

_CRC_TABLE = []
for _i in range(256):
    _c = _i << 24
    for _ in range(8):
        _c = ((_c << 1) ^ 0x04C11DB7) & 0xFFFFFFFF if _c & 0x80000000 else (_c << 1) & 0xFFFFFFFF
    _CRC_TABLE.append(_c)


def crc32_ea(data, crc=0xFFFFFFFF):
    t = _CRC_TABLE
    for b in data:
        crc = ((crc << 8) & 0xFFFFFFFF) ^ t[((crc >> 24) ^ b) & 0xFF]
    return crc


class DBError(Exception):
    pass


class Field:
    __slots__ = ('name', 'type', 'offset', 'bits', 'big')

    def __init__(self, name, ftype, offset, bits, big):
        self.name, self.type, self.offset, self.bits, self.big = name, ftype, offset, bits, big

    @property
    def max(self):
        return (1 << self.bits) - 1

    def read(self, rec):
        if self.type == 0:
            s = self.offset // 8
            return bytes(rec[s:s + self.bits // 8]).split(b'\0')[0].decode('latin-1')
        if self.type == 1:
            s = self.offset // 8
            return bytes(rec[s:s + self.bits // 8])
        off, n = self.offset, self.bits
        s0, e0 = off >> 3, (off + n + 7) >> 3
        if self.big:
            v = (int.from_bytes(rec[s0:e0], 'big') >> (e0 * 8 - off - n)) & ((1 << n) - 1)
        else:
            v = (int.from_bytes(rec[s0:e0], 'little') >> (off - s0 * 8)) & ((1 << n) - 1)
        if self.type == 2 and v >> (n - 1):
            v -= 1 << n
        return v

    def write(self, rec, value):
        if self.type == 0:
            s = self.offset // 8; size = self.bits // 8
            raw = value.encode('latin-1')[:size] if isinstance(value, str) else bytes(value)[:size]   # may fill the field
            rec[s:s + size] = raw + b'\0' * (size - len(raw))
            return
        if self.type == 1:
            s = self.offset // 8; size = self.bits // 8
            rec[s:s + size] = bytes(value)[:size].ljust(size, b'\0')
            return
        n = self.bits
        v = int(value)
        if self.type == 2:
            lo, hi = -(1 << (n - 1)), (1 << (n - 1)) - 1
            if not lo <= v <= hi:
                raise DBError('%s: %d out of range %d..%d' % (self.name, v, lo, hi))
            v &= (1 << n) - 1
        elif not 0 <= v <= self.max:
            raise DBError('%s: %d out of range 0..%d' % (self.name, v, self.max))
        off = self.offset
        s0, e0 = off >> 3, (off + n + 7) >> 3
        mask = (1 << n) - 1
        if self.big:
            shift = e0 * 8 - off - n
            cur = int.from_bytes(rec[s0:e0], 'big')
            cur = (cur & ~(mask << shift)) | (v << shift)
            rec[s0:e0] = cur.to_bytes(e0 - s0, 'big')
        else:
            shift = off - s0 * 8
            cur = int.from_bytes(rec[s0:e0], 'little')
            cur = (cur & ~(mask << shift)) | (v << shift)
            rec[s0:e0] = cur.to_bytes(e0 - s0, 'little')

    def __repr__(self):
        return 'Field(%s type=%d off=%d bits=%d)' % (self.name, self.type, self.offset, self.bits)


class Table:
    """One table. `records` holds the current records as bytearrays; edit freely, then Database.to_bytes()."""

    def __init__(self, db, name, raw_name, block):
        self.db, self.name, self.raw_name = db, name, raw_name
        E = db.endian
        (self._prior, self.unk_a, self.record_len, self.record_bits, _z, self.max_records,
         count, self.unk_b, nfields, self.index_count, _z2, _z3, self._hcrc) = struct.unpack_from(
            E + 'IIIIIHHIBBHII', block, 0)
        self.header = bytes(block[:0x28])
        self.fields = []
        for j in range(nfields):
            ftype, off, fname, bits = struct.unpack_from(E + 'II4sI', block, 0x28 + 16 * j)
            fname = fname.decode('latin-1')
            if db.big:
                fname = fname[::-1]
            self.fields.append(Field(fname, ftype, off, bits, db.big))
        self.by_name = {f.name: f for f in self.fields}
        self.descriptors = bytes(block[0x28:0x28 + 16 * nfields])
        region = block[0x28 + 16 * nfields:]
        self.region_size = len(region)
        self.region = bytes(region)          # original bytes, reused as filler past the current records
        L = self.record_len
        self.records = [bytearray(region[i * L:(i + 1) * L]) for i in range(count)]

    # convenience -------------------------------------------------------------------------------------------
    def __len__(self):
        return len(self.records)

    def field(self, name):
        try:
            return self.by_name[name]
        except KeyError:
            raise DBError('table %s has no field %s' % (self.name, name))

    def get(self, i, name):
        return self.field(name).read(self.records[i])

    def set(self, i, name, value):
        self.field(name).write(self.records[i], value)

    def row(self, i):
        rec = self.records[i]
        return {f.name: f.read(rec) for f in self.fields}

    def rows(self):
        return [self.row(i) for i in range(len(self.records))]

    def new_record(self, values=None, template=None):
        rec = bytearray(template) if template is not None else bytearray(self.record_len)
        for k, v in (values or {}).items():
            if k in self.by_name:
                self.by_name[k].write(rec, v)
        return rec

    def capacity(self):
        return min(self.max_records, self.region_size // self.record_len) if self.record_len else 0

    def __repr__(self):
        return 'Table(%s %d/%d records, %d fields)' % (self.name, len(self.records), self.max_records, len(self.fields))


class Database:
    def __init__(self, blob):
        blob = bytes(blob)
        if blob[:2] != b'DB':
            raise DBError('not an EA DB (missing "DB" magic)')
        self.big = blob[4] == 1 or struct.unpack_from('<I', blob, 16)[0] > 0xFFFF
        self.endian = E = '>' if self.big else '<'
        self.size = struct.unpack_from(E + 'I', blob, 8)[0]
        if self.size > len(blob):
            raise DBError('DB claims %d bytes but only %d are present' % (self.size, len(blob)))
        blob = blob[:self.size]
        self.head = blob[:0x14]
        n = struct.unpack_from(E + 'I', blob, 16)[0]
        base = 0x18 + 8 * n
        entries = [struct.unpack_from(E + '4sI', blob, 0x18 + 8 * i) for i in range(n)]
        self.directory = blob[0x18:base]
        order = sorted(range(n), key=lambda i: entries[i][1])
        self.tables = {}
        self._order = []
        for k, i in enumerate(order):
            raw, off = entries[i]
            start = base + off
            end = base + entries[order[k + 1]][1] if k + 1 < n else self.size - 4
            name = raw.decode('latin-1')
            if self.big:
                name = name[::-1]
            t = Table(self, name, raw, blob[start:end])
            t._start = start
            self.tables[name] = t
            self._order.append(name)
        self._orig = blob

    def __getitem__(self, name):
        return self.tables[name]

    def __contains__(self, name):
        return name in self.tables

    # checksums -------------------------------------------------------------------------------------------
    def verify(self, blob=None):
        """Return a list of (what, ok) for every CRC in the blob (default: the original bytes)."""
        if not self.big:
            raise DBError('checksum layout is only verified for big-endian (GameCube) databases')
        b = self._orig if blob is None else blob
        E = self.endian
        out = [('header', crc32_ea(b[:0x14]) == struct.unpack_from(E + 'I', b, 0x14)[0])]
        ts = [self.tables[n] for n in self._order]
        prev_start, prev_end = 0x18, 0x18 + len(self.directory)
        for k, t in enumerate(ts):
            s = t._start
            out.append((t.name + ' prior', crc32_ea(b[prev_start:prev_end]) == struct.unpack_from(E + 'I', b, s)[0]))
            out.append((t.name + ' header', crc32_ea(b[s + 4:s + 0x24]) == struct.unpack_from(E + 'I', b, s + 0x24)[0]))
            prev_start = s + 0x28
            prev_end = ts[k + 1]._start if k + 1 < len(ts) else len(b) - 4
        out.append(('trailer', crc32_ea(b[prev_start:prev_end]) == struct.unpack_from(E + 'I', b, len(b) - 4)[0]))
        return out

    # writing ---------------------------------------------------------------------------------------------
    def to_bytes(self):
        if not self.big:
            raise DBError('writing is only supported for big-endian (GameCube) databases')
        E = self.endian
        out = bytearray(self._orig)
        for name in self._order:
            t = self.tables[name]
            n = len(t.records)
            if n > t.capacity():
                raise DBError('table %s: %d records exceeds capacity %d' % (name, n, t.capacity()))
            s = t._start
            struct.pack_into(E + 'H', out, s + 0x16, n)
            data = s + 0x28 + len(t.descriptors)
            region = bytearray(t.region)
            for i, rec in enumerate(t.records):
                if len(rec) != t.record_len:
                    raise DBError('table %s record %d has %d bytes, expected %d' % (name, i, len(rec), t.record_len))
                region[i * t.record_len:(i + 1) * t.record_len] = rec
            # clear the slot right after the last record when the table shrank, so stale copies stay inert
            if n < len(t.region) // max(t.record_len, 1):
                orig_n = struct.unpack_from(E + 'H', self._orig, s + 0x16)[0]
                for i in range(n, min(orig_n, t.region_size // t.record_len)):
                    region[i * t.record_len:(i + 1) * t.record_len] = bytes(t.record_len)
            out[data:data + t.region_size] = region
        self._fix_crcs(out)
        return bytes(out)

    def _fix_crcs(self, out):
        E = self.endian
        struct.pack_into(E + 'I', out, 0x14, crc32_ea(out[:0x14]))
        ts = [self.tables[n] for n in self._order]
        prev_start, prev_end = 0x18, 0x18 + len(self.directory)
        for k, t in enumerate(ts):
            s = t._start
            struct.pack_into(E + 'I', out, s, crc32_ea(out[prev_start:prev_end]))
            struct.pack_into(E + 'I', out, s + 0x24, crc32_ea(out[s + 4:s + 0x24]))
            prev_start = s + 0x28
            prev_end = ts[k + 1]._start if k + 1 < len(ts) else len(out) - 4
        struct.pack_into(E + 'I', out, len(out) - 4, crc32_ea(out[prev_start:prev_end]))


def find_databases(data, endian=None, min_tables=1, max_tables=255):
    """Yield (offset, Database) for every parseable DB inside a larger blob."""
    import re
    for m in re.finditer(b'DB\x00\x08', data):
        o = m.start()
        for E in ([endian] if endian else ['>', '<']):
            n = struct.unpack_from(E + 'I', data, o + 16)[0] if o + 20 <= len(data) else 0
            size = struct.unpack_from(E + 'I', data, o + 8)[0] if o + 12 <= len(data) else 0
            if min_tables <= n <= max_tables and 0 < size <= len(data) - o:
                try:
                    yield o, Database(data[o:o + size])
                except Exception:
                    pass
                break


def fix_checksums_in(buf, offset=0):
    """Recompute every CRC of the big-endian DB that starts at buf[offset] (buf: bytearray, edited in place).
    For tools that patch record bytes directly; returns buf."""
    size = struct.unpack_from('>I', buf, offset + 8)[0]
    region = bytearray(buf[offset:offset + size])
    Database(bytes(region))._fix_crcs(region)
    buf[offset:offset + size] = region
    return buf

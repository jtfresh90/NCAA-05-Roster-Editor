"""GameCube memory-card saves (.gci, and .gcs = 0x110-byte GameShark header + GCI) holding an EA DB."""
import struct
from .eadb import Database, DBError

GCS_HEADER = 0x110


class SaveFile:
    def __init__(self, data):
        data = bytes(data)
        self.prefix = b''
        if data[:6] == b'GCSAVE':
            self.prefix, data = data[:GCS_HEADER], data[GCS_HEADER:]
        self.gci = bytearray(data)
        self.game_id = bytes(self.gci[:6]).decode('latin-1', 'replace')
        self.filename = bytes(self.gci[8:0x28]).split(b'\0')[0].decode('latin-1', 'replace')
        self.db_offset = self.gci.find(b'DB\x00\x08', 0x40)
        if self.db_offset < 0:
            raise DBError('no EA database found in this save')
        size = struct.unpack_from('>I', self.gci, self.db_offset + 8)[0]
        self.db = Database(self.gci[self.db_offset:self.db_offset + size])

    @classmethod
    def load(cls, path):
        with open(path, 'rb') as fh:
            return cls(fh.read())

    def to_bytes(self):
        out = bytearray(self.gci)
        blob = self.db.to_bytes()
        out[self.db_offset:self.db_offset + len(blob)] = blob
        return self.prefix + bytes(out)

    def save(self, path):
        data = self.to_bytes()
        with open(path, 'wb') as fh:
            fh.write(data)
        return data

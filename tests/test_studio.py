"""Tests for ncaa05studio using synthetic data only (no game files are needed or shipped).

Run:  python -m pytest tests
"""
import os
import random
import struct
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.dirname(__file__))

from ncaa05studio.core.eadb import Database, crc32_ea, Field, fix_checksums_in, DBError  # noqa: E402
from ncaa05studio.core.terf import Terf, rle21_decode, rle21_encode  # noqa: E402
from ncaa05studio.core.savefile import SaveFile  # noqa: E402
from ncaa05studio.core.gcm import Disc, make_test_image  # noqa: E402
from ncaa05studio.core.text import RatingScale  # noqa: E402
from ncaa05studio.roster import Roster, POS_CODE  # noqa: E402
from ncaa05studio.textroster import export_text, apply_text  # noqa: E402
from ncaa05_schema import SCHEMA  # noqa: E402


# ------------------------------------------------------------------------------------------- fixtures
def build_db(tables):
    """tables: [(name, spec, [record bytes])] -> big-endian DB bytes with valid CRCs."""
    n = len(tables)
    blocks = []
    for name, spec, recs in tables:
        desc = b''.join(struct.pack('>II4sI', t, o, nm.encode()[::-1], b) for nm, t, o, b in spec['fields'])
        hdr = struct.pack('>IIIIIHHIBBHII', 0, spec['unk_a'], spec['record_len'], spec['record_bits'], 0,
                          spec['max_records'], len(recs), spec['unk_b'], len(spec['fields']), 0, 0, 0, 0)
        region = bytearray(spec['max_records'] * spec['record_len'])
        for i, r in enumerate(recs):
            region[i * spec['record_len']:(i + 1) * spec['record_len']] = r
        blocks.append(hdr + desc + bytes(region))
    base = 0x18 + 8 * n
    directory = b''; off = 0
    for (name, _, _), blk in zip(tables, blocks):
        directory += struct.pack('>4sI', name.encode()[::-1], off); off += len(blk)
    size = base + off + 4
    head = b'DB\x00\x08\x01\x00\x00\x00' + struct.pack('>IIII', size, 0, n, 0)
    buf = bytearray(head + directory + b''.join(blocks) + b'\0\0\0\0')
    fix_checksums_in(buf, 0)
    return bytes(buf)


def make_roster_db(players_per_team=(5, 4)):
    """Two teams (TGID 3 and 70) with a few named players each."""
    play_spec, dcht_spec, tdyn_spec = SCHEMA['PLAY'], SCHEMA['DCHT'], SCHEMA['TDYN']
    pf = {n: Field(n, t, o, b, True) for n, t, o, b in play_spec['fields']}
    df = {n: Field(n, t, o, b, True) for n, t, o, b in dcht_spec['fields']}
    yf = {n: Field(n, t, o, b, True) for n, t, o, b in tdyn_spec['fields']}
    plays, depth, teams = [], [], []
    letters = 'abcdefghij'
    for tg, count in zip((3, 70), players_per_team):
        for k in range(count):
            rec = bytearray(play_spec['record_len'])
            pf['PGID'].write(rec, tg * 70 + k)
            pos = [0, 0, 1, 3, 19][k % 5]
            pf['PPOS'].write(rec, pos); pf['POVR'].write(rec, 20 - k); pf['PSPD'].write(rec, 10 + k)
            pf['PHGT'].write(rec, 72 + k); pf['PWGT'].write(rec, 40 + k); pf['PJEN'].write(rec, 10 + k)
            for i, ch in enumerate('Pl' + letters[k], 1):
                pf['PF%02d' % i].write(rec, (ord(ch) - 96) if ch.islower() else (ord(ch) - 64 + 26))
            for i, ch in enumerate('Team' + letters[tg % 10], 1):
                pf['PL%02d' % i].write(rec, (ord(ch) - 96) if ch.islower() else (ord(ch) - 64 + 26))
            plays.append(bytes(rec))
            d = bytearray(4); df['PGID'].write(d, tg * 70 + k); df['PPOS'].write(d, pos)
            df['ddep'].write(d, sum(1 for j in range(k) if [0, 0, 1, 3, 19][j % 5] == pos)); depth.append(bytes(d))
        y = bytearray(tdyn_spec['record_len']); yf['TOID'].write(y, tg); yf['OCAP'].write(y, tg * 70); yf['DCAP'].write(y, tg * 70)
        teams.append(bytes(y))
    small = lambda s, n: dict(s, max_records=n)
    return build_db([('DCHT', small(dcht_spec, 40), depth), ('PLAY', small(play_spec, 20), plays),
                     ('TDYN', small(tdyn_spec, 2), teams)])


TEAMS = {3: {'school': 'Alabama'}, 70: {'school': 'Ohio State'}}


# ---------------------------------------------------------------------------------------------- tests
def test_crc_known_value():
    # CRC-32/MPEG-2 check value ('123456789' -> 0x0376E6E7) is the same algorithm: init FFFFFFFF, no xor-out
    assert crc32_ea(b'123456789') == 0x0376E6E7


def test_db_roundtrip_and_checksums():
    blob = make_roster_db()
    db = Database(blob)
    assert all(ok for _, ok in db.verify())
    assert db.to_bytes() == blob
    db['PLAY'].set(0, 'PSPD', 31)
    out = db.to_bytes()
    assert out != blob and all(ok for _, ok in Database(out).verify())
    with pytest.raises(DBError):
        db['PLAY'].set(0, 'PSPD', 32)


def test_field_bit_access_random():
    rnd = random.Random(7)
    for _ in range(2000):
        big = rnd.random() < 0.5; n = rnd.randint(1, 20); off = rnd.randint(0, 100)
        f = Field('X', 3, off, n, big); rec = bytearray(rnd.randbytes(20)); before = bytes(rec)
        v = rnd.randint(0, (1 << n) - 1); f.write(rec, v)
        assert f.read(rec) == v
        for b in range(160):   # no bit outside the field changes
            if off <= b < off + n:
                continue
            bit = (lambda r: (r[b >> 3] >> (7 - (b & 7))) & 1) if big else (lambda r: (r[b >> 3] >> (b & 7)) & 1)
            assert bit(rec) == bit(before)


def test_rle_roundtrip():
    rnd = random.Random(3)
    for _ in range(300):
        data = bytes(rnd.choice([0, 0, 0, 0x21, 5, rnd.randint(0, 255)]) for _ in range(rnd.randint(0, 900)))
        assert rle21_decode(rle21_encode(data), len(data)) == data
    assert rle21_encode(b'\x21') == b'\x21\x21\x01'
    assert rle21_encode(b'\0' * 300) == b'\x21\x00\xff\x21\x00\x2d'


def _terf(entries, align=4, codec=1):
    n = len(entries)
    dir1 = b'DIR1' + struct.pack('>I', 8 + 8 * n); comp = b'COMP' + struct.pack('>I', 8 + 8 * n)
    stored = [rle21_encode(e) if codec == 1 else e for e in entries]
    pos = 8; offs = []
    for s in stored:
        pos = (pos + align - 1) & ~(align - 1); offs.append(pos); pos += len(s)
    end = (pos + align - 1) & ~(align - 1)
    for o, s, e in zip(offs, stored, entries):
        dir1 += struct.pack('>II', o, len(s)); comp += struct.pack('>II', codec, len(e))
    head = b'TERF' + struct.pack('>I', 0x10) + b'\x02\x02\x01\x05' + struct.pack('>HH', align, n) + dir1 + comp
    data = bytearray(end - 8)
    for o, s in zip(offs, stored):
        data[o - 8:o - 8 + len(s)] = s
    return head + b'DATA' + struct.pack('>I', end) + bytes(data)


def test_terf_roundtrip_and_replace():
    entries = [make_roster_db(), b'hello' * 50, b'\0' * 1000]
    raw = _terf(entries)
    t = Terf(raw)
    assert [t.entry(i) for i in range(3)] == entries
    assert t.to_bytes() == raw
    t.replace(1, b'bigger entry ' * 100)
    t2 = Terf(t.to_bytes())
    assert t2.entry(1) == b'bigger entry ' * 100 and t2.entry(0) == entries[0] and t2.entry(2) == entries[2]


def test_savefile_gci_and_gcs():
    gci = bytearray(0x880) + make_roster_db()
    gci[:6] = b'GCUE69'
    s = SaveFile(bytes(gci)); assert s.game_id == 'GCUE69' and s.to_bytes() == bytes(gci)
    gcs = b'GCSAVE' + bytes(0x110 - 6) + bytes(gci)
    assert SaveFile(gcs).to_bytes() == gcs


def test_disc_build_and_extract(tmp_path):
    src = str(tmp_path / 'in.iso')
    make_test_image(src, {'TEMPLATE.DAT': b'A' * 5000, 'LEAGUE.DAT': b'B' * 3000, 'sub/X.DAT': b'C' * 10})
    d = Disc(src)
    assert d.read('sub/x.dat') == b'C' * 10
    res = d.build_image(str(tmp_path / 'out.iso'), {'TEMPLATE.DAT': b'Z' * 100, 'LEAGUE.DAT': b'Y' * 90000})
    assert res == {'TEMPLATE.DAT': 'in place', 'LEAGUE.DAT': 'appended'}
    d2 = Disc(str(tmp_path / 'out.iso'))
    assert d2.read('TEMPLATE.DAT') == b'Z' * 100 and d2.read('LEAGUE.DAT') == b'Y' * 90000 and d2.read('sub/X.DAT') == b'C' * 10
    d.extract(str(tmp_path / 'dir'), {'LEAGUE.DAT': b'new'})
    assert open(tmp_path / 'dir' / 'files' / 'LEAGUE.DAT', 'rb').read() == b'new'
    assert os.path.exists(tmp_path / 'dir' / 'sys' / 'main.dol')


def test_rating_scale():
    s = RatingScale()
    assert s.display(19) == 87 and s.stored(87) == 19 and s.stored(99) == 31 and s.stored(41) == 0


def test_text_roundtrip_is_identical():
    db = Database(make_roster_db()); before = db.to_bytes()
    r = Roster(db, TEAMS)
    rep = apply_text(r, export_text(r))
    assert not rep.errors and db.to_bytes() == before


def test_text_edit_add_remove_and_depth():
    db = Database(make_roster_db())
    r = Roster(db, TEAMS)
    lines = export_text(r, teams=[3]).splitlines()
    key = next(l for l in lines if l.startswith('Key='))
    players = [l for l in lines if l and not l.startswith(('#', 'Key=', 'Team'))]
    cols = key[4:].split(',')
    qbs = [p for p in players if p.startswith('QB,')]
    others = [p for p in players if not p.startswith('QB,')][1:]          # drop one player
    new = qbs[0].split(','); new[cols.index('fname')] = 'Rookie'; new[cols.index('PGID')] = '0'
    new[cols.index('Speed')] = '99'
    text = '\n'.join([key, 'Team = Alabama', qbs[1], qbs[0]] + others + [','.join(new),
                      'LookupAndModify', 'Alabama,Pla,Teamd,OVR=90'])
    rep = apply_text(r, text)
    assert not rep.errors, rep.errors
    assert rep.added == 1 and rep.removed == 1
    team = r.ordered_team(3)
    names = [r.name(x)[0] for x in team]
    assert 'Rookie' in names
    rookie = next(x for x in team if r.name(x)[0] == 'Rookie')
    assert r.scale.display(r.get(rookie, 'PSPD')) == 99
    starter = [pg for pg, pos, d in r.depth_entries() if pos == POS_CODE['QB'] and d == 0 and pg // 70 == 3]
    assert starter and r.name(r.by_pgid()[starter[0]])[0] == qbs[1].split(',')[1]
    out = Database(db.to_bytes())
    assert all(ok for _, ok in out.verify())


def test_text_errors_change_nothing():
    db = Database(make_roster_db()); before = db.to_bytes()
    r = Roster(db, TEAMS)
    for bad in ['Team = Nowhere\nQB,a', 'Key=Position,fname,lname,Speed\nTeam = Alabama\nQB,B4d,Name,80',
                'Key=Position,fname,lname,Speed\nTeam = Alabama\nXX,Ok,Name,120']:
        rep = apply_text(r, bad)
        assert rep.errors and db.to_bytes() == before

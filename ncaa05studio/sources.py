"""Where a roster or league lives: a memory-card save, TEMPLATE.DAT, or LEAGUE.DAT (from the disc)."""
import os

from .core.eadb import Database, DBError
from .core.savefile import SaveFile
from .core.terf import Terf

ROSTER_TABLES = {'DCHT', 'PLAY', 'TDYN'}


class TemplateRoster:
    """The default roster inside TEMPLATE.DAT (the largest DCHT/PLAY/TDYN database in the archive)."""

    def __init__(self, data):
        self.terf = Terf(data)
        best = None
        for i in range(self.terf.n):
            try:
                e = self.terf.entry(i)
            except Exception:
                continue
            if e[:2] != b'DB':
                continue
            db = Database(e)
            if set(db.tables) == ROSTER_TABLES and db.big:
                if best is None or len(db['PLAY']) > len(best[1]['PLAY']):
                    best = (i, db)
        if best is None:
            raise DBError('no default roster found in this TEMPLATE.DAT')
        self.entry, self.db = best
        self.label = 'TEMPLATE.DAT default roster'

    def to_bytes(self):
        self.terf.replace(self.entry, self.db.to_bytes())
        return self.terf.to_bytes()


class SaveRoster:
    def __init__(self, data):
        self.save = SaveFile(data)
        self.db = self.save.db
        self.label = 'roster save %s' % self.save.filename

    def to_bytes(self):
        return self.save.to_bytes()


class LeagueFile:
    """LEAGUE.DAT: entry 0 is the league database (CONF, TEAM, STAD, COCH, BOWL, PRLU, ...)."""

    def __init__(self, data):
        self.terf = Terf(data)
        self.db = Database(self.terf.entry(0))
        if 'TEAM' not in self.db:
            raise DBError('LEAGUE.DAT entry 0 has no TEAM table')
        self.label = 'LEAGUE.DAT'

    def to_bytes(self):
        self.terf.replace(0, self.db.to_bytes())
        return self.terf.to_bytes()

    def rating_table(self):
        if 'PRLU' in self.db and len(self.db['PRLU']):
            return [self.db['PRLU'].get(i, 'LURT') for i in range(len(self.db['PRLU']))]
        return None

    def team_info(self):
        """{tgid: {'school','mascot','abbrev','conference','type'}} like the bundled CSV."""
        conf = {r['CGID']: r['CNAM'].strip() for r in self.db['CONF'].rows()}
        out = {}
        for r in self.db['TEAM'].rows():
            out[r['TGID']] = {'tgid': r['TGID'], 'school': r['TDNA'], 'mascot': r['TMNA'], 'abbrev': r['TSNA'],
                              'conference': conf.get(r['CGID'], str(r['CGID'])), 'type': r['TTYP']}
        return out


def open_roster(path):
    """Open a .gci/.gcs save or a TEMPLATE.DAT and return an object with .db, .label and .to_bytes()."""
    with open(path, 'rb') as fh:
        data = fh.read()
    if data[:4] == b'TERF':
        return TemplateRoster(data)
    return SaveRoster(data)


def open_league(path):
    with open(path, 'rb') as fh:
        return LeagueFile(fh.read())


def write_file(path, data):
    tmp = path + '.tmp'
    with open(tmp, 'wb') as fh:
        fh.write(data)
    os.replace(tmp, path)

"""Roster model over the three-table roster database (DCHT, PLAY, TDYN).

The same database layout is used by the roster save (.gci) and by the default roster stored in TEMPLATE.DAT
on the disc. A player belongs to team PGID // 70 (so a team holds at most 70 players).
"""
import csv
import os
from collections import Counter, defaultdict

from .core.text import read_name, write_name, RatingScale

POSITIONS = ['QB', 'HB', 'FB', 'WR', 'TE', 'LT', 'LG', 'C', 'RG', 'RT', 'LE', 'RE', 'DT',
             'LOLB', 'MLB', 'ROLB', 'CB', 'FS', 'SS', 'K', 'P']
SPECIAL = {21: 'KR', 22: 'PR', 23: 'KOS', 24: 'LS'}
POS_CODE = {p: i for i, p in enumerate(POSITIONS)}
OFFENSE = set(range(0, 10))
TEAM_SIZE = 70

# depth-chart slots the game's own default roster fills per position
DEPTH = {0: 3, 1: 3, 2: 2, 3: 6, 4: 3, 5: 2, 6: 2, 7: 2, 8: 2, 9: 2, 10: 2, 11: 2, 12: 4,
         13: 2, 14: 2, 15: 2, 16: 4, 17: 2, 18: 2, 19: 1, 20: 1}
SPECIAL_DEPTH = {21: 2, 22: 1, 23: 1, 24: 1}
# who backs up a position when the team has too few players there
FALLBACK = {0: [], 1: [2, 3], 2: [1, 4], 3: [4, 16, 1], 4: [2, 3, 5, 9], 5: [9, 6, 8], 6: [8, 7, 5, 9],
            7: [6, 8], 8: [6, 7, 9, 5], 9: [5, 8, 6], 10: [11, 12], 11: [10, 12], 12: [10, 11],
            13: [15, 14], 14: [13, 15], 15: [13, 14], 16: [17, 18, 3], 17: [18, 16], 18: [17, 16],
            19: [20], 20: [19]}

YEARS = ['FR', 'SO', 'JR', 'SR']
# plausible weights by position, for Check
WEIGHT_RANGE = {0: (170, 265), 1: (165, 260), 2: (200, 280), 3: (160, 245), 4: (210, 290), 5: (260, 400),
                6: (260, 400), 7: (260, 400), 8: (260, 400), 9: (260, 400), 10: (220, 330), 11: (220, 330),
                12: (250, 380), 13: (200, 275), 14: (205, 280), 15: (200, 275), 16: (160, 225), 17: (170, 235),
                18: (170, 240), 19: (160, 250), 20: (160, 260)}

_DATA = os.path.join(os.path.dirname(__file__), 'data')


def load_team_names(path=None):
    path = path or os.path.join(_DATA, 'ncaa05_teams.csv')
    out = {}
    with open(path, newline='', encoding='utf-8') as fh:
        for r in csv.DictReader(fh):
            out[int(r['tgid'])] = r
    return out


class Roster:
    def __init__(self, db, team_info=None, scale=None):
        self.db = db
        self.play, self.dcht, self.tdyn = db['PLAY'], db['DCHT'], db['TDYN']
        self.team_info = team_info if team_info is not None else load_team_names()
        self.scale = scale or RatingScale()
        self.f = self.play.by_name

    # basic access -----------------------------------------------------------------------------------------
    def pgid(self, rec):
        return self.f['PGID'].read(rec)

    def get(self, rec, code):
        return self.f[code].read(rec)

    def set(self, rec, code, value):
        self.f[code].write(rec, value)

    def name(self, rec):
        return (read_name(self.play, rec, 'PF', 10), read_name(self.play, rec, 'PL', 13))

    def set_name(self, rec, first, last):
        write_name(self.play, rec, 'PF', 10, first)
        write_name(self.play, rec, 'PL', 13, last)

    def team_name(self, tgid):
        info = self.team_info.get(tgid)
        return info['school'] if info else 'Team %d' % tgid

    def team_by_name(self, name):
        name = name.strip().lower()
        for tg in self.team_ids():
            if self.team_name(tg).lower() == name:
                return tg
        if name.startswith('#') and name[1:].isdigit():
            return int(name[1:])
        return None

    def team_ids(self):
        ids = {self.tdyn.get(i, 'TOID') for i in range(len(self.tdyn))}
        ids |= {self.pgid(r) // TEAM_SIZE for r in self.play.records}
        return sorted(ids)

    def by_pgid(self):
        return {self.pgid(r): r for r in self.play.records}

    def team_records(self, tgid):
        return [r for r in self.play.records if self.pgid(r) // TEAM_SIZE == tgid]

    # depth chart ------------------------------------------------------------------------------------------
    def depth_entries(self):
        g = self.dcht.by_name
        return [(g['PGID'].read(r), g['PPOS'].read(r), g['ddep'].read(r)) for r in self.dcht.records]

    def groups(self):
        """{tgid: [records]} in one pass."""
        out = defaultdict(list)
        pf = self.f['PGID']
        for r in self.play.records:
            out[pf.read(r) // TEAM_SIZE].append(r)
        return out

    def depth_map(self):
        depth = {}
        for pg, pos, d in self.depth_entries():
            if pos < 21:
                depth.setdefault((pg, pos), d)
        return depth

    def ordered_team(self, tgid, recs=None, depth=None):
        """Team players in listing order: by position, then depth-chart order, then overall."""
        recs = self.team_records(tgid) if recs is None else recs
        depth = self.depth_map() if depth is None else depth
        def key(r):
            pos = self.get(r, 'PPOS')
            return (pos, depth.get((self.pgid(r), pos), 99), -self.get(r, 'POVR'), self.pgid(r))
        return sorted(recs, key=key)

    def set_depth_entries(self, entries):
        g = self.dcht.by_name
        recs = []
        for pg, pos, d in entries:
            rec = bytearray(self.dcht.record_len)
            g['PGID'].write(rec, pg); g['PPOS'].write(rec, pos); g['ddep'].write(rec, d)
            recs.append(rec)
        if len(recs) > self.dcht.capacity():
            raise ValueError('depth chart needs %d entries; the table holds %d' % (len(recs), self.dcht.capacity()))
        self.dcht.records = recs

    def auto_depth(self, tgid, order=None, keep_special=True):
        """Rebuild one team's depth chart. `order` (list of records) sets priority inside each position,
        else the current listing order is used."""
        order = order if order is not None else self.ordered_team(tgid)
        bypos = defaultdict(list)
        for r in order:
            bypos[self.get(r, 'PPOS')].append(r)
        new = []
        starters = set()
        for pos, n in DEPTH.items():
            chosen = list(bypos.get(pos, []))[:n]
            for fb in FALLBACK[pos]:
                if len(chosen) >= n:
                    break
                for r in sorted(bypos.get(fb, []), key=lambda r: -self.get(r, 'POVR')):
                    if r not in chosen and len(chosen) < n:
                        chosen.append(r)
            for d, r in enumerate(chosen):
                new.append((self.pgid(r), pos, d))
                if d == 0:
                    starters.add(self.pgid(r))
        valid = {self.pgid(r) for r in order}
        old_special = [(pg, pos, d) for pg, pos, d in self.depth_entries()
                       if pg // TEAM_SIZE == tgid and pos >= 21 and pg in valid]
        if keep_special and {p for _, p, _ in old_special} >= set(SPECIAL_DEPTH):
            new += old_special
        else:
            new += self._special_teams(order, starters)
        others = [e for e in self.depth_entries() if e[0] // TEAM_SIZE != tgid]
        self.set_depth_entries(others + new)

    def _special_teams(self, order, starters):
        spd = lambda r: (-self.get(r, 'PSPD'), -self.get(r, 'PACC'), self.pgid(r))
        returners = sorted([r for r in order if self.get(r, 'PPOS') in (1, 3, 16) and self.pgid(r) not in starters], key=spd)
        if len(returners) < 2:
            returners += sorted([r for r in order if self.get(r, 'PPOS') in (1, 3, 16) and r not in returners], key=spd)
        out = [(self.pgid(r), 21, d) for d, r in enumerate(returners[:2])]
        pr = sorted([r for r in order if self.get(r, 'PPOS') in (3, 16)], key=spd) or returners
        if pr:
            out.append((self.pgid(pr[0]), 22, 0))
        kickers = [r for r in order if self.get(r, 'PPOS') == 19] or [r for r in order if self.get(r, 'PPOS') == 20]
        if kickers:
            out.append((self.pgid(max(kickers, key=lambda r: self.get(r, 'PKPR'))), 23, 0))
        centers = [r for r in order if self.get(r, 'PPOS') == 7]
        if centers:
            ls = [r for r in centers if self.pgid(r) not in starters] or centers
            out.append((self.pgid(ls[0]), 24, 0))
        return out

    def fix_captains(self, tgid):
        recs = self.team_records(tgid)
        if not recs:
            return
        valid = {self.pgid(r) for r in recs}
        for i in range(len(self.tdyn)):
            if self.tdyn.get(i, 'TOID') != tgid:
                continue
            for code, side in (('OCAP', True), ('DCAP', False)):
                if self.tdyn.get(i, code) in valid:
                    continue
                pool = [r for r in recs if (self.get(r, 'PPOS') in OFFENSE) == side] or recs
                self.tdyn.set(i, code, self.pgid(max(pool, key=lambda r: self.get(r, 'POVR'))))

    def remove_invalid_depth(self):
        valid = {self.pgid(r) for r in self.play.records}
        ents = self.depth_entries()
        keep = [e for e in ents if e[0] in valid]
        if len(keep) != len(ents):
            self.set_depth_entries(keep)

    # adding / removing players ----------------------------------------------------------------------------
    def free_pgid(self, tgid, used=None):
        used = used if used is not None else {self.pgid(r) for r in self.play.records}
        for pg in range(tgid * TEAM_SIZE, tgid * TEAM_SIZE + TEAM_SIZE):
            if pg not in used and pg > 0:
                return pg
        raise ValueError('%s already has %d players (the most a team can hold)' % (self.team_name(tgid), TEAM_SIZE))

    # checks -----------------------------------------------------------------------------------------------
    def check(self):
        """Return a list of human-readable problems."""
        issues = []
        ents = self.depth_entries()
        groups = self.groups()
        for tg in self.team_ids():
            recs = groups.get(tg, [])
            tn = self.team_name(tg)
            if len(recs) > TEAM_SIZE:
                issues.append('%s: %d players (max %d)' % (tn, len(recs), TEAM_SIZE))
            jerseys = Counter(self.get(r, 'PJEN') for r in recs)
            for j, c in jerseys.items():
                if c > 2:
                    issues.append('%s: jersey #%d is worn by %d players' % (tn, j, c))
            have = {(pos, d) for pg, pos, d in ents if pg // TEAM_SIZE == tg}
            for pos in DEPTH:   # NCAA 05's own rosters leave some special-teams slots (KOS, LS) empty
                if (pos, 0) not in have:
                    issues.append('%s: no starter at %s' % (tn, POSITIONS[pos]))
            for r in recs:
                first, last = self.name(r)
                h = self.get(r, 'PHGT'); wt = self.get(r, 'PWGT') + 160; pos = self.get(r, 'PPOS')
                if not 64 <= h <= 84:
                    issues.append('%s: %s %s height %d inches looks wrong' % (tn, first, last, h))
                lo, hi = WEIGHT_RANGE.get(pos, (160, 415))
                if not lo <= wt <= hi:
                    issues.append('%s: %s %s (%s) weighs %d lb - check it' % (tn, first, last, POSITIONS[pos], wt))
        return issues

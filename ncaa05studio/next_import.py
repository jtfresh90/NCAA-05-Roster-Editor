"""Import rosters from NCAA NEXT (PS2 NCAA 06 mod) into an NCAA 05 GameCube roster.

Source: TEMPLATE.DAT from the NEXT ISO installer (mod/DATA/TEMPLATE.DAT). It holds the NEXT default rosters as
little-endian DCHT/PLAY/TDYN databases with the same 86 PLAY fields as NCAA 05, but 6-bit ratings
(rating = 40 + value) where NCAA 05 uses 5-bit ratings on its 32-step table. Team IDs (TGID) and player IDs
(PGID = TGID * 70 + n) are shared by both games, so every NCAA 05 team is matched to the NEXT team with the
same TGID.

NEXT 27 raised rosters to 85 players (PGID = TGID * 85 + n) and added six team-history fields. NCAA 05 keeps
PGID = TGID * 70 + n and 8,190 players in all (68 a team across 119 teams), so each NEXT 27 team is cut to its
most important players (everyone on NEXT's depth
chart first, then by overall) and renumbered; depth charts and captains follow the new numbers.
"""
from collections import defaultdict

from .core.eadb import find_databases
from .core.text import RatingScale
from .roster import TEAM_SIZE, OFFENSE

RATINGS = {'PTHA', 'PSTA', 'PKAC', 'PACC', 'PSPD', 'PCTH', 'PAGI', 'PINJ', 'PTAK', 'PPBK', 'PRBK', 'PBTK',
           'PTHP', 'PJMP', 'PCAR', 'PKPR', 'PSTR', 'POVR', 'PAWR'}
KEEP = {'PRST', 'RCHD'}
# (median height in, median weight lb, lb per inch) by position, measured on NEXT 26's rosters. Used only to
# replace a weight that is implausible for the position (NEXT 27 v17.0 ships ~2,000 of those).
BODY = {0: (74, 209, 4.2), 1: (71, 204, 5.0), 2: (72, 227, 5.9), 3: (73, 190, 4.1), 4: (76, 240, 3.9),
        5: (78, 308, 3.0), 6: (76, 310, 3.2), 7: (75, 302, 2.3), 8: (76, 310, 3.5), 9: (78, 310, 3.7),
        10: (76, 260, 2.0), 11: (75, 250, 2.0), 12: (75, 296, 2.2), 13: (74, 225, 5.4), 14: (74, 230, 2.1),
        15: (74, 225, 2.5), 16: (72, 185, 2.1), 17: (72, 195, 2.3), 18: (72, 199, 2.9), 19: (72, 190, 3.8),
        20: (74, 206, 4.1)}  # NCAA 05-only meaning or width; kept from a same-position NCAA 05 player


class NextData:
    def __init__(self, template_bytes):
        self.players = defaultdict(list)   # tgid -> [dict]
        self.depth = defaultdict(list)     # tgid -> [(pgid, pos, depth)]   (NEXT numbering)
        self.team = {}                     # tgid -> TDYN dict              (NEXT numbering)
        self.per_team = TEAM_SIZE
        self.last_len = 10
        done = set()
        for _, db in find_databases(template_bytes, '<', 3, 3):   # stored uncompressed in the PS2 archive
            if set(db.tables) != {'DCHT', 'PLAY', 'TDYN'}:
                continue
            P, D, Y = db['PLAY'], db['DCHT'], db['TDYN']
            toids = {Y.get(i, 'TOID') for i in range(len(Y))}
            pgids = [P.get(i, 'PGID') for i in range(len(P))]
            size = max((85, 70), key=lambda n: sum(1 for g in pgids if g // n in toids))
            self.per_team = max(self.per_team, size)
            letters = [f for f in ('PL11', 'PL12', 'PL13') if P.by_name.get(f) and P.by_name[f].bits >= 6]
            last_len = 13 if len(letters) == 3 else 10
            self.last_len = max(self.last_len, last_len)
            seen = set()
            for i in range(len(P)):
                row = P.row(i)
                tg = row['PGID'] // size
                if row['PGID'] and tg not in done:
                    row['_team_size'] = size; row['_last_len'] = last_len
                    self.players[tg].append(row); seen.add(tg)
            for i in range(len(D)):
                pg = D.get(i, 'PGID')
                if pg // size in seen:
                    self.depth[pg // size].append((pg, D.get(i, 'PPOS'), D.get(i, 'ddep')))
            for i in range(len(Y)):
                r = Y.row(i)
                if r['TOID'] in seen:
                    self.team.setdefault(r['TOID'], r)
            done |= seen
        if not self.players:
            raise ValueError('no NEXT rosters found; use TEMPLATE.DAT from the NEXT ISO installer (mod/DATA)')

    def pick(self, tg, limit=TEAM_SIZE):
        """The players to keep for a team: depth-chart players first (by best depth), then by overall."""
        src = self.players.get(tg, [])
        if len(src) <= limit:
            return sorted(src, key=lambda p: p['PGID'])
        best = {}
        for pg, pos, d in self.depth.get(tg, []):
            best[pg] = min(best.get(pg, 9), d)
        ranked = sorted(src, key=lambda p: (best.get(p['PGID'], 9), -p['POVR']))
        return sorted(ranked[:limit], key=lambda p: p['PGID'])


def _to05(v6, scale):
    return scale.stored(40 + v6)


def plausible_weight(pos, height, weight):
    from .roster import WEIGHT_RANGE
    lo, hi = WEIGHT_RANGE.get(pos, (160, 415))
    if lo <= weight <= hi:
        return weight, False
    mh, mw, slope = BODY.get(pos, (74, 220, 3.0))
    est = int(round(mw + (height - mh) * slope))
    return max(lo, min(hi, est)), True


def import_next(roster, next_data, teams=None, log=None, fix_weights=True):
    """Replace every matching team in `roster` with its NEXT roster. Returns a list of report rows.
    fix_weights: replace weights that are implausible for the position with a height-based estimate."""
    scale = roster.scale if isinstance(roster.scale, RatingScale) else RatingScale()
    f = roster.play.by_name
    report = []
    targets = teams or roster.team_ids()
    new_depth = {}
    # the PLAY table has a fixed capacity (8,190 in the roster save); share it across the imported teams
    others = sum(1 for r in roster.play.records if roster.pgid(r) // TEAM_SIZE not in targets)
    limit = min(TEAM_SIZE, (roster.play.capacity() - others) // max(1, len(targets)))
    other_depth = sum(1 for e in roster.depth_entries() if e[0] // TEAM_SIZE not in targets)
    depth_budget = (roster.dcht.capacity() - other_depth) // max(1, len(targets))
    for tg in targets:
        src = next_data.pick(tg, limit)
        old = roster.team_records(tg)
        if not src:
            report.append((tg, roster.team_name(tg), len(old), 0, 'no NEXT roster - kept'))
            continue
        cut = len(next_data.players[tg]) - len(src)
        by_pos = defaultdict(list)
        for r in old:
            by_pos[roster.get(r, 'PPOS')].append(r)
        fallback = old[0] if old else bytes(roster.play.record_len)
        out = []; remap = {}; fixed = 0
        for k, p in enumerate(src):
            tpl = (by_pos.get(p['PPOS']) or [fallback])[0]
            rec = bytearray(tpl)
            for code, fld in f.items():
                if code in KEEP or code not in p or code.startswith(('PF', 'PL')) and code[2:].isdigit():
                    continue
                v = p[code]
                if code in RATINGS:
                    v = _to05(v, scale)
                fld.write(rec, max(0, min(v, fld.max)) if fld.type == 3 else v)
            if fix_weights:
                w, changed = plausible_weight(p['PPOS'], p['PHGT'], p['PWGT'] + 160)
                if changed:
                    f['PWGT'].write(rec, w - 160); fixed += 1
            new_pg = tg * TEAM_SIZE + k
            if new_pg == 0:
                new_pg = tg * TEAM_SIZE + len(src)
            remap[p['PGID']] = new_pg
            roster.set(rec, 'PGID', new_pg)
            roster.set_name(rec, _name(p, 'PF', 10), _name(p, 'PL', p.get('_last_len', 10)))
            out.append(rec)
        # swap the team's records for the NEXT ones, keeping other teams' records where they are
        recs = [r for r in roster.play.records if roster.pgid(r) // TEAM_SIZE != tg]
        at = next((k for k, r in enumerate(roster.play.records) if roster.pgid(r) // TEAM_SIZE == tg), len(recs))
        recs[at:at] = out
        if len(recs) > roster.play.capacity():
            raise ValueError('roster would exceed %d players' % roster.play.capacity())
        roster.play.records = recs
        valid = {roster.pgid(r) for r in out}
        new_depth[tg] = _renumber_depth(next_data.depth.get(tg, []), remap, depth_budget)
        # team ratings and captains
        nt = next_data.team.get(tg)
        for i in range(len(roster.tdyn)):
            if roster.tdyn.get(i, 'TOID') != tg or nt is None:
                continue
            for code, fld in roster.tdyn.by_name.items():
                if code == 'TOID' or code not in nt:
                    continue
                if code in ('OCAP', 'DCAP'):
                    if nt[code] in remap:
                        roster.tdyn.set(i, code, remap[nt[code]])
                    continue
                roster.tdyn.set(i, code, max(0, min(nt[code], fld.max)))
        report.append((tg, roster.team_name(tg), len(old), len(out),
                       'imported' + ('; %d cut to fit %d' % (cut, limit) if cut else '')
                       + ('; %d weights repaired' % fixed if fixed else '')))
        if log:
            log('%s: %d players' % (roster.team_name(tg), len(out)))
    # depth charts: NEXT's own for imported teams, untouched for the rest
    keep = [e for e in roster.depth_entries() if e[0] // TEAM_SIZE not in new_depth]
    roster.set_depth_entries(keep + [e for tg in sorted(new_depth) for e in new_depth[tg]])
    for tg in new_depth:
        have = {(pos, d) for pg, pos, d in new_depth[tg]}
        if any((pos, 0) not in have for pos in range(25)):
            roster.auto_depth(tg, keep_special=False)
        roster.fix_captains(tg)
    return report


def _renumber_depth(entries, remap, budget=None):
    """Map NEXT depth entries onto the new numbers, close the gaps left by cut players, and keep at most
    `budget` entries (dropping the deepest backups first)."""
    out = []
    bypos = defaultdict(list)
    for pg, pos, d in sorted(entries, key=lambda e: (e[1], e[2])):
        if pg in remap:
            bypos[pos].append(remap[pg])
    for pos, pgs in bypos.items():
        for d, pg in enumerate(pgs[:8]):
            out.append((pg, pos, d))
    if budget is not None and len(out) > budget:
        out = sorted(out, key=lambda e: (e[2], e[1]))[:budget]
        out.sort(key=lambda e: (e[1], e[2]))
    return out


_ALPHA = {0: ''}
for _i in range(26):
    _ALPHA[1 + _i] = chr(97 + _i); _ALPHA[27 + _i] = chr(65 + _i)
_ALPHA.update({53: '-', 54: "'", 55: '.', 56: ' '})


def _name(p, prefix, n):
    s = ''
    for i in range(1, n + 1):
        v = p.get('%s%02d' % (prefix, i), 0)
        if not v:
            break
        s += _ALPHA.get(v, '')
    return s


def next_league_text(next_league_bytes, league):
    """League text (see league.py) that renames NCAA 05's conferences and teams to NEXT's and moves NCAA 05's
    Division I-A teams into their NEXT conferences. Teams that are I-AA in NCAA 05 keep their conference: the
    roster save only has 119 I-A team slots, so new FBS programs cannot be promoted from here."""
    from .league import conferences
    dbs = [db for _, db in find_databases(next_league_bytes, '<', 20, 40) if 'TEAM' in db and 'CONF' in db]
    if not dbs:
        raise ValueError('no league database found; use LEAGUE.DAT from the NEXT ISO installer (mod/DATA)')
    nl = dbs[0]
    nconf = conferences(nl)
    oconf = conferences(league.db)
    nteams = {r['TGID']: r for r in nl['TEAM'].rows()}
    lines = ['# Generated from NCAA NEXT LEAGUE.DAT. Review, then Apply.',
             '# Conference ids match between the two games; names are trimmed to fit.']
    width = league.db['CONF'].by_name['CNAM'].bits // 8
    for cg in sorted(oconf):
        if cg in nconf and nconf[cg] and nconf[cg] != oconf[cg]:
            lines.append('Conference = %d,%s' % (cg, nconf[cg][:width]))
    lines.append('Key=TGID,School,Mascot,Abbrev,Conference')
    T = league.db['TEAM']
    lim = {c: T.by_name[c].bits // 8 for c in ('TDNA', 'TMNA', 'TSNA')}
    for r in sorted(T.rows(), key=lambda r: r['TGID']):
        n = nteams.get(r['TGID'])
        if n is None or r['TTYP'] not in (0, 1):
            continue
        cg = n['CGID'] if r['TTYP'] == 0 and n['TTYP'] == 0 and n['CGID'] in oconf else r['CGID']
        vals = [str(r['TGID']), n['TDNA'][:lim['TDNA']], n['TMNA'][:lim['TMNA']], n['TSNA'][:lim['TSNA']], str(cg)]
        if any(',' in v for v in vals):
            continue
        lines.append(','.join(vals))
    return '\n'.join(lines) + '\n'

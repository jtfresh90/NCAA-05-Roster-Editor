"""Text roster format in the style of BAD-AL's NFL2K5Tool.

    Key=Position,fname,lname,Jersey,...,PGID
    Team = Alabama    Players:66
    QB,Ty,Simpson,15,...,213
    ...

* A Team block lists every player on that team, one line each. Line order inside a position sets the depth
  chart (top line = starter). Removing a line removes the player; adding a line (PGID blank or 0) adds one.
* With PGID in the Key, players are matched by PGID; without it, lines map onto the team's players in the
  order they were listed (exactly how NFL2K5Tool works).
* Only the columns named in Key are written, so a short Key changes only those attributes.
* Commands (on their own line): AutoUpdateDepthChart, AutoUpdateSpecialTeams, LookupAndModify.
  After LookupAndModify, lines look like:  Alabama,Ty,Simpson,Speed=90,OVR=88
* Ratings are shown 40-99. NCAA 05 stores them on a 32-step scale (40,44,48,...,84,85,...,99), so a value is
  rounded to the nearest step when applied.
"""
import io

from .core.text import bad_name_chars, name_fields
from .roster import POSITIONS, POS_CODE, YEARS, TEAM_SIZE

RATING_CODES = {'PTHA', 'PSTA', 'PKAC', 'PACC', 'PSPD', 'PCTH', 'PAGI', 'PINJ', 'PTAK', 'PPBK', 'PRBK',
                'PBTK', 'PTHP', 'PJMP', 'PCAR', 'PKPR', 'PSTR', 'POVR', 'PAWR'}

# friendly column name -> field code (kind is derived)
FRIENDLY = [
    ('Position', 'PPOS'), ('fname', None), ('lname', None), ('Jersey', 'PJEN'), ('Year', 'PYER'),
    ('Redshirt', 'PRSD'), ('Height', 'PHGT'), ('Weight', 'PWGT'), ('OVR', 'POVR'), ('Speed', 'PSPD'),
    ('Acceleration', 'PACC'), ('Agility', 'PAGI'), ('Strength', 'PSTR'), ('Awareness', 'PAWR'),
    ('Jumping', 'PJMP'), ('Catching', 'PCTH'), ('Carrying', 'PCAR'), ('BreakTackle', 'PBTK'),
    ('ThrowPower', 'PTHP'), ('ThrowAccuracy', 'PTHA'), ('KickPower', 'PKPR'), ('KickAccuracy', 'PKAC'),
    ('PassBlock', 'PPBK'), ('RunBlock', 'PRBK'), ('Tackle', 'PTAK'), ('Stamina', 'PSTA'), ('Injury', 'PINJ'),
    ('Importance', 'PIMP'), ('Potential', 'PPOE'), ('Tendency', 'PTEN'), ('Hand', 'PHAN'), ('Hair', 'PHED'),
    ('HairColor', 'PHCL'), ('EyeBlack', 'PEYE'), ('NasalStrip', 'PBRE'), ('NeckPad', 'PNEK'), ('Visor', 'PVIS'),
    ('LeftShoe', 'PLSH'), ('RightShoe', 'PRSH'),
]
FRIENDLY_CODE = dict(FRIENDLY)
NAME_LETTERS = {'PF%02d' % i for i in range(1, 11)} | {'PL%02d' % i for i in range(1, 14)}
COMMANDS = {'autoupdatedepthchart', 'autoupdatespecialteams', 'lookupandmodify'}


class ApplyError(Exception):
    pass


def default_key(roster):
    """Friendly columns, then every other PLAY field by code (nothing is left out), PGID last."""
    shown = {c for _, c in FRIENDLY if c}
    rest = [f.name for f in roster.play.fields
            if f.name not in shown and f.name not in NAME_LETTERS and f.name not in ('PGID', 'RCHD')]
    return [n for n, _ in FRIENDLY] + rest + ['RCHD', 'PGID']


def _column(roster, col):
    """Resolve a Key column to (canonical name, code)."""
    for n, c in FRIENDLY:
        if n.lower() == col.lower():
            return n, c
    code = col.upper()
    if code in roster.play.by_name:
        return code, code
    raise ApplyError('unknown column "%s" in Key' % col)


def format_value(roster, rec, name, code):
    if name == 'fname':
        return roster.name(rec)[0]
    if name == 'lname':
        return roster.name(rec)[1]
    v = roster.get(rec, code)
    if code == 'PPOS':
        return POSITIONS[v] if v < len(POSITIONS) else str(v)
    if code == 'PYER':
        return YEARS[v] if v < 4 else str(v)
    if code == 'PHGT':
        return "%d'%d\"" % divmod(v, 12)
    if code == 'PWGT':
        return str(v + 160)
    if code in RATING_CODES:
        return str(roster.scale.display(v))
    return str(v)


def parse_value(roster, name, code, text):
    text = text.strip()
    if code == 'PPOS':
        if text.upper() in POS_CODE:
            return POS_CODE[text.upper()]
        if text.isdigit() and int(text) < len(POSITIONS):
            return int(text)
        raise ValueError('unknown position "%s"' % text)
    if code == 'PYER':
        if text.upper() in YEARS:
            return YEARS.index(text.upper())
        return int(text)
    if code == 'PHGT':
        t = text.replace('"', '').replace('’', "'")
        if "'" in t:
            ft, inch = t.split("'", 1)
            return int(ft) * 12 + int(inch or 0)
        return int(t)
    if code == 'PWGT':
        w = int(text) - 160
        if w < 0:
            raise ValueError('weight %s is below 160, the lightest the game stores' % text)
        return w
    if code in RATING_CODES:
        r = int(text)
        if not 0 <= r <= 99:
            raise ValueError('rating %d is outside 0-99' % r)
        return roster.scale.stored(r)
    return int(text)


# ------------------------------------------------------------------------------------------------ export
def export_text(roster, key=None, teams=None):
    key = key or default_key(roster)
    cols = [_column(roster, c) for c in key]
    out = io.StringIO()
    out.write('# NCAA 05 Mod Studio roster text. Edit, then Apply. One line per player; inside a position the\n')
    out.write('# top line is the starter. Delete a line to drop a player; add a line with PGID 0 to add one.\n')
    out.write('# Ratings show 40-99 and round to the game\'s 32 steps when applied.\n')
    out.write('Key=' + ','.join(n for n, _ in cols) + '\n')
    groups, depth = roster.groups(), roster.depth_map()
    for tg in (teams or roster.team_ids()):
        recs = roster.ordered_team(tg, groups.get(tg, []), depth)
        out.write('\nTeam = %s    Players:%d\n' % (roster.team_name(tg), len(recs)))
        for r in recs:
            out.write(','.join(format_value(roster, r, n, c) for n, c in cols) + '\n')
    return out.getvalue()


# ------------------------------------------------------------------------------------------------ apply
class ApplyReport:
    def __init__(self):
        self.errors, self.teams, self.added, self.removed, self.changed, self.lookups = [], [], 0, 0, 0, 0

    def summary(self):
        if self.errors:
            return '%d problem(s); nothing was applied.' % len(self.errors)
        parts = ['%d team(s) updated' % len(self.teams)]
        if self.added: parts.append('%d player(s) added' % self.added)
        if self.removed: parts.append('%d removed' % self.removed)
        if self.lookups: parts.append('%d lookup edit(s)' % self.lookups)
        return ', '.join(parts) + '.'


def _set_columns(roster, rec, cols, values, lineno, errors):
    for (name, code), raw in zip(cols, values):
        try:
            if name in ('fname', 'lname'):
                raw = raw.strip('\r\n')
                prefix, count = ('PF', 10) if name == 'fname' else ('PL', 13)
                limit = len(name_fields(roster.play, prefix, count))
                bad = bad_name_chars(raw)
                if bad:
                    raise ValueError('"%s" has characters the game cannot show: %s' % (raw, ' '.join(bad)))
                if len(raw) > limit:
                    raise ValueError('"%s" is longer than %d letters' % (raw, limit))
                first, last = roster.name(rec)
                roster.set_name(rec, raw if name == 'fname' else first, raw if name == 'lname' else last)
            elif code == 'PGID':
                continue
            else:
                if raw.strip() == '':
                    continue
                roster.set(rec, code, parse_value(roster, name, code, raw))
        except Exception as e:  # noqa: BLE001 - every problem is reported with its line
            errors.append('line %d, %s: %s' % (lineno, name, e))


def _template(roster, existing, cols, values):
    """Starting bytes for a new player: a teammate at the same position (middle of the depth chart)."""
    pos = None
    for (name, code), raw in zip(cols, values):
        if code == 'PPOS':
            try:
                pos = parse_value(roster, name, code, raw)
            except ValueError:
                pass
    same = [r for r in existing if roster.get(r, 'PPOS') == pos] or existing
    if not same:
        return bytes(roster.play.record_len)
    same = sorted(same, key=lambda r: roster.get(r, 'POVR'))
    return same[len(same) // 2]


def apply_text(roster, text):
    """Apply edited text to the roster. All-or-nothing: on any error nothing changes."""
    rep = ApplyReport()
    key = default_key(roster)
    cols = [_column(roster, c) for c in key]
    blocks = []          # (tgid, [(lineno, values)])
    lookups = []         # (lineno, team, first, last, {col: value})
    mode = None
    do_depth = do_special = False
    current = None
    for lineno, line in enumerate(text.splitlines(), 1):
        s = line.strip()
        if not s or s.startswith('#'):
            continue
        low = s.lower()
        if low.startswith('key='):
            try:
                cols = [_column(roster, c.strip()) for c in s[4:].split(',') if c.strip()]
            except ApplyError as e:
                rep.errors.append('line %d: %s' % (lineno, e))
            continue
        if low in COMMANDS:
            if low == 'autoupdatedepthchart': do_depth = True
            elif low == 'autoupdatespecialteams': do_special = True
            else: mode = 'lookup'; current = None
            continue
        if low.startswith('team') and '=' in s.split(',')[0]:
            name = s.split('=', 1)[1].split('Players:')[0].strip()
            tg = roster.team_by_name(name)
            if tg is None:
                rep.errors.append('line %d: no team named "%s"' % (lineno, name)); current = None
            else:
                current = (tg, []); blocks.append(current)
            mode = None
            continue
        values = line.split(',')
        if mode == 'lookup':
            if len(values) < 3:
                rep.errors.append('line %d: lookup lines are Team,fname,lname,Attr=value,...' % lineno); continue
            lookups.append((lineno, values[0], values[1], values[2], values[3:]))
            continue
        if current is None:
            rep.errors.append('line %d: player line outside a Team block' % lineno); continue
        if len(values) != len(cols):
            rep.errors.append('line %d: %d values but the Key has %d columns' % (lineno, len(values), len(cols))); continue
        current[1].append((lineno, values))
    if rep.errors:
        return rep

    # stage every change on copies; commit only when everything validated
    staged = {}
    used = {roster.pgid(r) for r in roster.play.records}
    groups, depth = roster.groups(), roster.depth_map()
    names = [n for n, _ in cols]
    pg_i = names.index('PGID') if 'PGID' in names else None
    for tg, rows in blocks:
        if tg in staged:
            rep.errors.append('%s is listed twice' % roster.team_name(tg)); continue
        if len(rows) > TEAM_SIZE:
            rep.errors.append('%s: %d players listed; a team holds at most %d' % (roster.team_name(tg), len(rows), TEAM_SIZE)); continue
        existing = roster.ordered_team(tg, groups.get(tg, []), depth)
        by_pg = {roster.pgid(r): r for r in existing}
        team_used = set(); out = []; added = 0
        for k, (lineno, values) in enumerate(rows):
            src = None
            if pg_i is not None:
                v = values[pg_i].strip()
                if v and v != '0':
                    if not v.isdigit() or int(v) not in by_pg:
                        rep.errors.append('line %d: PGID %s is not a %s player' % (lineno, v, roster.team_name(tg))); continue
                    src = by_pg[int(v)]
            elif k < len(existing):
                src = existing[k]
            if src is not None and roster.pgid(src) in team_used:
                rep.errors.append('line %d: PGID %d appears twice' % (lineno, roster.pgid(src))); continue
            if src is not None:
                rec = bytearray(src)
            else:
                rec = bytearray(_template(roster, existing, cols, values))
                try:
                    pg = roster.free_pgid(tg, used)
                except ValueError as e:
                    rep.errors.append('line %d: %s' % (lineno, e)); continue
                used.add(pg); roster.set(rec, 'PGID', pg); roster.set_name(rec, '', ''); added += 1
            team_used.add(roster.pgid(rec))
            _set_columns(roster, rec, cols, values, lineno, rep.errors)
            out.append(rec)
        before = [(roster.pgid(r), roster.get(r, 'PPOS')) for r in existing]
        after = [(roster.pgid(r), roster.get(r, 'PPOS')) for r in out]
        staged[tg] = (out, len(existing) - (len(out) - added), added, before != after)
    staged_lookups = []
    for lineno, team, first, last, pairs in lookups:
        tg = roster.team_by_name(team)
        if tg is None:
            rep.errors.append('line %d: no team named "%s"' % (lineno, team)); continue
        pool = staged[tg][0] if tg in staged else roster.team_records(tg)
        hits = [r for r in pool if [x.lower() for x in roster.name(r)] == [first.strip().lower(), last.strip().lower()]]
        if len(hits) != 1:
            rep.errors.append('line %d: %d players named %s %s at %s' % (lineno, len(hits), first, last, team)); continue
        for p in pairs:
            if '=' not in p:
                rep.errors.append('line %d: "%s" is not Attr=value' % (lineno, p)); continue
            a, v = p.split('=', 1)
            try:
                col = _column(roster, a.strip())
            except ApplyError as e:
                rep.errors.append('line %d: %s' % (lineno, e)); continue
            staged_lookups.append((lineno, hits[0], col, v))
    for lineno, rec, col, v in staged_lookups:
        probe = bytearray(rec)
        _set_columns(roster, probe, [col], [v], lineno, rep.errors)
    total = len(roster.play.records) + sum(v[2] for v in staged.values()) - sum(
        max(0, v[1]) for v in staged.values())
    if total > roster.play.capacity():
        rep.errors.append('the roster would hold %d players; the save holds at most %d' % (total, roster.play.capacity()))
    if rep.errors:
        return rep

    # commit
    fresh = {tg: {roster.pgid(r): r for r in v[0]} for tg, v in staged.items()}
    new_recs = []; last = {}
    for r in roster.play.records:
        pg = roster.pgid(r); tg = pg // TEAM_SIZE
        if tg in fresh:
            if pg in fresh[tg]:
                new_recs.append(fresh[tg].pop(pg)); last[tg] = len(new_recs)
        else:
            new_recs.append(r)
    for tg in sorted(fresh, key=lambda t: -last.get(t, 1 << 30)):   # insert from the back so indexes hold
        extra = [r for r in staged[tg][0] if roster.pgid(r) in fresh[tg]]
        at = last.get(tg, len(new_recs))
        new_recs[at:at] = extra
    roster.play.records = new_recs
    for tg, (out, removed, added, _) in staged.items():
        rep.teams.append(tg); rep.added += added; rep.removed += max(0, removed)
    for lineno, rec, col, v in staged_lookups:
        _set_columns(roster, rec, [col], [v], lineno, rep.errors)
        rep.lookups += 1
    roster.remove_invalid_depth()
    for tg, (out, _, _, reordered) in staged.items():
        if reordered or do_depth or do_special:
            roster.auto_depth(tg, order=out, keep_special=not do_special)
        roster.fix_captains(tg)
    if do_depth or do_special:
        for tg in roster.team_ids():
            if tg not in staged:
                roster.auto_depth(tg, keep_special=not do_special)
    return rep

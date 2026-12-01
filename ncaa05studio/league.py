"""Team and conference editing for LEAGUE.DAT, as text in the same style as the roster text.

    Conference = 11,SEC
    Key=TGID,School,Mascot,Abbrev,Conference,Division,Type,Prestige
    3,Alabama,Crimson Tide,Bama,SEC,5,0,5

Moving a team to another conference changes its CGID. NCAA 05 builds dynasty schedules from per-conference
schedule templates in TEMPLATE.DAT, so a realigned conference may need schedule work before dynasty mode
behaves; play-now and exhibition games are not affected.
"""
import io

TEAM_COLS = [('TGID', 'TGID'), ('School', 'TDNA'), ('Mascot', 'TMNA'), ('Abbrev', 'TSNA'),
             ('Conference', 'CGID'), ('Division', 'DGID'), ('Type', 'TTYP'), ('Prestige', 'TMPR')]
TYPE_NOTE = '# Type: 0 = Division I-A, 1 = I-AA; other values are historic/fantasy/generic teams.'


def conferences(db):
    return {r['CGID']: r['CNAM'].strip() for r in db['CONF'].rows()}


def export_league_text(league, include_all=False):
    db = league.db
    conf = conferences(db)
    out = io.StringIO()
    out.write('# NCAA 05 Mod Studio league text (LEAGUE.DAT). Edit names, conferences and prestige, then Apply.\n')
    out.write('# Text limits: School 22, Mascot 18, Abbrev 7, conference name 20 characters.\n' + TYPE_NOTE + '\n\n')
    for cg in sorted(conf):
        out.write('Conference = %d,%s\n' % (cg, conf[cg]))
    out.write('\nKey=' + ','.join(n for n, _ in TEAM_COLS) + '\n')
    t = db['TEAM']
    for r in sorted(t.rows(), key=lambda r: r['TGID']):
        if not include_all and r['TTYP'] not in (0, 1):
            continue
        vals = []
        for n, c in TEAM_COLS:
            v = r[c]
            vals.append(conf.get(v, str(v)) if c == 'CGID' else str(v))
        out.write(','.join(vals) + '\n')
    return out.getvalue()


def apply_league_text(league, text):
    """Returns (errors, changes). All-or-nothing."""
    db = league.db
    t, c = db['TEAM'], db['CONF']
    errors, staged_conf, staged_team = [], {}, {}
    cols = TEAM_COLS
    conf_rows = {c.get(i, 'CGID'): i for i in range(len(c))}
    for lineno, line in enumerate(text.splitlines(), 1):
        s = line.strip('\r\n')
        if not s.strip() or s.lstrip().startswith('#'):
            continue
        if s.lower().startswith('conference') and '=' in s:
            body = s.split('=', 1)[1]
            if ',' not in body:
                errors.append('line %d: write Conference = <id>,<name>' % lineno); continue
            cid, name = body.split(',', 1)
            try:
                cid = int(cid)
            except ValueError:
                errors.append('line %d: conference id "%s" is not a number' % (lineno, cid)); continue
            if cid not in conf_rows:
                errors.append('line %d: there is no conference %d' % (lineno, cid)); continue
            staged_conf[cid] = name.strip()
            continue
        if s.lower().startswith('key='):
            names = [x.strip().lower() for x in s[4:].split(',')]
            lookup = {n.lower(): (n, f) for n, f in TEAM_COLS}
            bad = [x for x in names if x not in lookup]
            if bad or 'tgid' not in names:
                errors.append('line %d: Key must include TGID and only %s' % (lineno, ', '.join(n for n, _ in TEAM_COLS)))
            else:
                cols = [lookup[x] for x in names]
            continue
        vals = s.split(',')
        if len(vals) != len(cols):
            errors.append('line %d: %d values but the Key has %d columns' % (lineno, len(vals), len(cols))); continue
        staged_team[lineno] = dict(zip([f for _, f in cols], vals))
    conf_names = dict(conferences(db)); conf_names.update(staged_conf)
    by_name = {v.lower(): k for k, v in conf_names.items()}
    team_rows = {t.get(i, 'TGID'): i for i in range(len(t))}
    plan = []
    for lineno, row in staged_team.items():
        try:
            tg = int(row['TGID'])
        except ValueError:
            errors.append('line %d: TGID "%s" is not a number' % (lineno, row['TGID'])); continue
        if tg not in team_rows:
            errors.append('line %d: there is no team %d' % (lineno, tg)); continue
        for f, v in row.items():
            if f == 'TGID':
                continue
            fld = t.by_name[f]
            if fld.type == 0:
                limit = fld.bits // 8
                if len(v) > limit:
                    errors.append('line %d: "%s" is longer than %d characters' % (lineno, v, limit)); continue
                try:
                    v.encode('latin-1')
                except UnicodeEncodeError:
                    errors.append('line %d: "%s" has characters the game cannot store' % (lineno, v)); continue
                plan.append((team_rows[tg], f, v))
            elif f == 'CGID':
                key = v.strip().lower()
                if key in by_name:
                    plan.append((team_rows[tg], f, by_name[key]))
                elif key.isdigit() and int(key) in conf_names:
                    plan.append((team_rows[tg], f, int(key)))
                else:
                    errors.append('line %d: no conference called "%s"' % (lineno, v))
            else:
                try:
                    n = int(v)
                    if not 0 <= n <= fld.max:
                        raise ValueError
                except ValueError:
                    errors.append('line %d: %s must be a number 0-%d' % (lineno, f, fld.max)); continue
                plan.append((team_rows[tg], f, n))
    cn = c.by_name['CNAM']
    for cid, name in staged_conf.items():
        if len(name) > cn.bits // 8:
            errors.append('conference "%s" is longer than %d characters' % (name, cn.bits // 8))
    if errors:
        return errors, 0
    changes = 0
    for i, f, v in plan:
        if t.get(i, f) != v:
            t.set(i, f, v); changes += 1
    for cid, name in staged_conf.items():
        if c.get(conf_rows[cid], 'CNAM').strip() != name:
            c.set(conf_rows[cid], 'CNAM', name); changes += 1
    return [], changes

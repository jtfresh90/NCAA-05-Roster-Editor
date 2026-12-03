"""Command line for NCAA 05 Mod Studio.  Run:  python -m ncaa05studio <command> --help"""
import argparse
import sys

from .core.gcm import Disc
from .league import export_league_text, apply_league_text
from .next_import import NextData, import_next, next_league_text
from .roster import Roster
from .sources import open_roster, open_league, write_file, LeagueFile, TemplateRoster
from .textroster import export_text, apply_text


def _roster(src, league=None):
    info = None
    scale = None
    if league:
        lf = open_league(league)
        info = lf.team_info()
        from .core.text import RatingScale
        scale = RatingScale(lf.rating_table())
    return Roster(src.db, info, scale)


def main(argv=None):
    ap = argparse.ArgumentParser(prog='ncaa05studio', description='NCAA Football 2005 (GameCube) mod tools')
    sub = ap.add_subparsers(dest='cmd', required=True)

    p = sub.add_parser('roster-export', help='roster save / TEMPLATE.DAT -> text')
    p.add_argument('source'); p.add_argument('-o', '--out'); p.add_argument('--league', help='LEAGUE.DAT for team names')
    p = sub.add_parser('roster-apply', help='apply roster text and write a new file')
    p.add_argument('source'); p.add_argument('text'); p.add_argument('-o', '--out', required=True); p.add_argument('--league')
    p = sub.add_parser('roster-check', help='list roster problems')
    p.add_argument('source'); p.add_argument('--league')
    p = sub.add_parser('import-next', help='import NCAA NEXT rosters (NEXT TEMPLATE.DAT) into a roster')
    p.add_argument('source'); p.add_argument('next_template'); p.add_argument('-o', '--out', required=True)
    p.add_argument('--keep-weights', action='store_true', help='keep NEXT weights even when implausible')
    p = sub.add_parser('league-export', help='LEAGUE.DAT -> text'); p.add_argument('league'); p.add_argument('-o', '--out')
    p.add_argument('--all', action='store_true', help='include historic/fantasy/generic teams')
    p = sub.add_parser('league-apply', help='apply league text and write a new LEAGUE.DAT')
    p.add_argument('league'); p.add_argument('text'); p.add_argument('-o', '--out', required=True)
    p = sub.add_parser('next-league', help='league text that brings NEXT names/conferences into NCAA 05')
    p.add_argument('league'); p.add_argument('next_league'); p.add_argument('-o', '--out')
    p = sub.add_parser('disc-info', help='show a disc image and its files'); p.add_argument('iso')
    p = sub.add_parser('disc-get', help='copy one file out of a disc image (also main.dol / boot.bin on GameCube)')
    p.add_argument('iso'); p.add_argument('name'); p.add_argument('-o', '--out', required=True)
    p = sub.add_parser('texture-probe', help='write a small zip describing the disc\'s archives (for texture research)')
    p.add_argument('iso'); p.add_argument('-o', '--out', default='ncaa05_probe.zip')
    p = sub.add_parser('uniform-index', help='list every entry of an archive (GameCube or PS2 disc), with uniform thumbnails (zip)')
    p.add_argument('iso'); p.add_argument('-o', '--out', default='ncaa05_uniform_index.zip')
    p.add_argument('--archive', default='PLADATA.DAT')
    p = sub.add_parser('archive-get', help='copy chosen archive entries (decompressed) into a zip')
    p.add_argument('iso'); p.add_argument('archive'); p.add_argument('entries', nargs='+', type=int)
    p.add_argument('-o', '--out', default='ncaa05_entries.zip')
    p = sub.add_parser('uniforms', help='port NCAA NEXT helmets, numbers, facemasks and pride stickers into PLADATA.DAT')
    p.add_argument('iso', help='NCAA 05 GameCube disc image')
    p.add_argument('next', help='NEXT textures folder (PCSX2 .../SLUS-21214/replacements or the NEXT repo/installer folder)')
    p.add_argument('-o', '--out', required=True, help='new PLADATA.DAT')
    p.add_argument('--next-league', help='NEXT LEAGUE.DAT (from import-next/next-league) so renamed schools match')
    p.add_argument('--teams', help='comma-separated TGIDs to limit the port')
    p = sub.add_parser('textures', help='port NEXT stadium/logo/trophy/face/broadcast/bowl art (matched by look)')
    p.add_argument('iso'); p.add_argument('next', help='NEXT textures folder')
    p.add_argument('-o', '--out', required=True, help='output folder: patched archives + matches.csv + pairs_*.jpg')
    p.add_argument('--max-dist', type=float, default=0.18)
    p.add_argument('--dry-run', action='store_true', help='only write the match report')
    p.add_argument('--mode', choices=('game-best', 'mutual'), default='game-best')
    p.add_argument('--archives', help='comma-separated archive names (default: all UI, face, load and stadium archives)')
    p = sub.add_parser('build', help='write a modded disc image or Dolphin folder')
    p.add_argument('iso'); p.add_argument('out')
    p.add_argument('--file', action='append', default=[], metavar='DISCNAME=PATH', help='e.g. TEMPLATE.DAT=my/TEMPLATE.DAT')
    p.add_argument('--folder', action='store_true', help='write Dolphin\'s extracted-disc folder instead of an image')
    a = ap.parse_args(argv)

    if a.cmd == 'roster-export':
        r = _roster(open_roster(a.source), a.league)
        txt = export_text(r)
        if a.out:
            open(a.out, 'w', encoding='utf-8').write(txt)
        else:
            sys.stdout.write(txt)
    elif a.cmd == 'roster-apply':
        src = open_roster(a.source); r = _roster(src, a.league)
        rep = apply_text(r, open(a.text, encoding='utf-8').read())
        for e in rep.errors:
            print(e, file=sys.stderr)
        print(rep.summary())
        if rep.errors:
            return 1
        write_file(a.out, src.to_bytes())
    elif a.cmd == 'roster-check':
        issues = _roster(open_roster(a.source), a.league).check()
        print('\n'.join(issues) if issues else 'No problems found.')
    elif a.cmd == 'import-next':
        src = open_roster(a.source); r = Roster(src.db)
        rep = import_next(r, NextData(open(a.next_template, 'rb').read()), fix_weights=not a.keep_weights)
        for tg, name, before, after, note in rep:
            print('%-20s %3d -> %3d  %s' % (name, before, after, note))
        write_file(a.out, src.to_bytes())
    elif a.cmd == 'league-export':
        txt = export_league_text(open_league(a.league), a.all)
        open(a.out, 'w', encoding='utf-8').write(txt) if a.out else sys.stdout.write(txt)
    elif a.cmd == 'league-apply':
        lf = open_league(a.league)
        errors, n = apply_league_text(lf, open(a.text, encoding='utf-8').read())
        for e in errors:
            print(e, file=sys.stderr)
        if errors:
            return 1
        write_file(a.out, lf.to_bytes()); print('%d change(s) written.' % n)
    elif a.cmd == 'next-league':
        txt = next_league_text(open(a.next_league, 'rb').read(), open_league(a.league))
        open(a.out, 'w', encoding='utf-8').write(txt) if a.out else sys.stdout.write(txt)
    elif a.cmd == 'disc-info':
        from .core.iso9660 import open_disc
        d = open_disc(a.iso)
        print('%s  %s%s' % (d.game_id, d.title, '  (NKit image)' if d.nkit else ''))
        for p, e in sorted(d.files.items()):
            print('%12d  %s' % (e.size, p))
    elif a.cmd == 'disc-get':
        from .core.iso9660 import open_disc
        d = open_disc(a.iso)
        sysfiles = {'main.dol': 'dol', 'boot.bin': 'boot', 'bi2.bin': 'bi2', 'apploader.img': 'apploader'}
        if a.name.lower() in sysfiles and hasattr(d, sysfiles[a.name.lower()]):
            write_file(a.out, getattr(d, sysfiles[a.name.lower()]))
        else:
            write_file(a.out, d.read(a.name))
    elif a.cmd == 'texture-probe':
        from .probe import probe
        probe(a.iso, a.out)
        import os
        print('Wrote %s (%.1f MB). Upload it to Google Drive (e.g. the "NCAA 05 for Claude" folder).' % (a.out, os.path.getsize(a.out) / 1048576))
    elif a.cmd == 'uniform-index':
        from .probe import uniform_index
        n, sets = uniform_index(a.iso, a.out, a.archive)
        import os
        print('%d entries, %d uniform sets -> %s (%.1f MB). Upload it to the "NCAA 05 for Claude" folder.' % (
            n, sets, a.out, os.path.getsize(a.out) / 1048576))
    elif a.cmd == 'archive-get':
        from .probe import archive_get
        archive_get(a.iso, a.archive, a.entries, a.out)
        import os
        print('Wrote %s (%.1f MB).' % (a.out, os.path.getsize(a.out) / 1048576))
    elif a.cmd == 'uniforms':
        from .uniform_port import run_uniform_port
        rep = run_uniform_port(a.iso, a.next, a.out, a.next_league,
                               {int(x) for x in a.teams.split(',')} if a.teams else None)
        print('%d team(s), %d uniform(s), %d texture(s) replaced -> %s' % (rep['teams'], rep['bundles'], rep['textures'], a.out))
        if rep['skipped']:
            print('No NEXT art found for TGID(s): ' + ', '.join(map(str, rep['skipped'])))
    elif a.cmd == 'textures':
        from .texport import run as texrun
        rep = texrun(a.iso, a.next, a.out, a.max_dist, a.dry_run, a.archives.split(',') if a.archives else None, mode=a.mode)
        print(rep)
    elif a.cmd == 'build':
        d = Disc(a.iso)
        rep = {}
        for item in a.file:
            name, path = item.split('=', 1)
            rep[name] = open(path, 'rb').read()
        if a.folder:
            d.extract(a.out, rep); print('Dolphin folder written: open %s/sys/main.dol in Dolphin.' % a.out)
        else:
            for path, how in d.build_image(a.out, rep).items():
                print('%s: %s' % (path, how))
    return 0


if __name__ == '__main__':
    sys.exit(main())

"""Glue for the uniform port: disc -> PLADATA.DAT Terf, NEXT texture catalog, school-name matching."""
from .core.iso9660 import open_disc
from .core.terf import Terf
from .next_textures import NextTextureCatalog
from .sources import LeagueFile, write_file
from .uniforms import port_pladata


def school_names(league_05, league_next=None):
    """{tgid: [names]} - NEXT school first (it decides whose art goes into that TGID), then NCAA 05's."""
    out = {}
    for src in (league_next, league_05):
        if src is None:
            continue
        for tg, info in src.team_info().items():
            out.setdefault(tg, [])
            for k in ('school', 'name'):
                v = info.get(k) if isinstance(info, dict) else None
                if v and v not in out[tg]:
                    out[tg].append(v)
    return out


def load_catalog(next_src, log=print):
    return NextTextureCatalog.from_folder(next_src)


def run_uniform_port(iso, next_src, out, next_league=None, teams=None, log=print):
    lgn = LeagueFile(open(next_league, 'rb').read()) if next_league else None
    return port_from_disc(open_disc(iso), next_src, out, lgn, teams, log)


def port_from_disc(d, next_src, out, league_next=None, teams=None, log=print):
    """d: open GameCube Disc. league_next: LeagueFile with the NEXT school names (optional)."""
    log('Reading LEAGUE.DAT and PLADATA.DAT from the disc ...')
    lg05 = LeagueFile(d.read('LEAGUE.DAT'))
    lgn = league_next
    terf = Terf(d.read('PLADATA.DAT'))
    log('Indexing NEXT uniform textures ...')
    cat = load_catalog(next_src, log)
    team_map = cat.match_team(school_names(lg05, lgn))
    log('%d NEXT uniform folders matched to NCAA 05 teams.' % len(team_map))
    rep = port_pladata(terf, cat, team_map, log, teams)
    log('Writing %s ...' % out)
    write_file(out, terf.to_bytes())
    return rep

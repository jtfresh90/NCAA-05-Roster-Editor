"""Catalog of NCAA NEXT uniform textures.

NEXT ships its art as PCSX2 replacement PNGs under textures/SLUS-21214/replacements/. Every uniform folder has a
CSV (TEAM NAME, SLOT, TYPE, TEXTURE, FILENAME) naming each PNG's part, e.g. jersey.png, pants.png, helmet.png,
num07.png / num89.png (number sheets), Sock.png, Shoe.png, Facemask_Near.png... (42 part names in all).
PNG names are '<texture hash>-<palette hash>-<TEX0 bits>.png'; the TEX0 bits give the original PS2 size and
pixel format (psm = bits 0-5, width = 1 << bits 6-9, height = 1 << bits 10-13).

Sources: a local NEXT textures folder (what the NEXT texture downloader installs into PCSX2's textures folder),
or the GitHub repository (files fetched one by one, only those you use).
"""
import csv
import io
import os
import re
import urllib.request
from collections import defaultdict

REPO = 'ncaanext/ncaa-next-27'
BRANCH = 'main'
PREFIX = 'textures/SLUS-21214/replacements/'

# the parts that make up a uniform in NCAA 05 terms
CORE_PARTS = ['jersey', 'pants', 'helmet', 'num07', 'num89', 'num07shadow', 'num89shadow', 'num07helmet',
              'num89helmet', 'num07ss', 'num89ss', 'Sock', 'Shoe', 'Facemask_Near', 'Facemask_Far', 'Chinstrap',
              'pridesticker', 'glove']


def part_name(texture):
    return re.sub(r'^\d+-', '', texture.strip()).rsplit('.', 1)[0]


def ps2_info(filename):
    """(width, height, psm) from a PCSX2 replacement name."""
    try:
        t = int(os.path.basename(filename).rsplit('.', 1)[0].split('-')[2], 16)
    except (IndexError, ValueError):
        return None
    return 1 << ((t >> 6) & 15), 1 << ((t >> 10) & 15), t & 63


class TextureEntry:
    __slots__ = ('team', 'slot', 'type', 'part', 'path')

    def __init__(self, team, slot, kind, part, path):
        self.team, self.slot, self.type, self.part, self.path = team, slot, kind, part, path

    def __repr__(self):
        return '<%s %s %s>' % (self.team, self.slot, self.part)


class NextTextureCatalog:
    """entries[team][slot][part] -> TextureEntry; `path` is relative to the replacements folder."""

    def __init__(self):
        self.entries = defaultdict(lambda: defaultdict(dict))
        self.root = None            # local replacements folder, or None for GitHub

    # building ---------------------------------------------------------------------------------------
    def add_csv(self, rel_csv_path, text):
        """rel_csv_path: path of the CSV relative to the replacements folder."""
        parts = rel_csv_path.replace('\\', '/').split('/')
        if len(parts) < 4 or parts[0] != 'uniforms':
            return 0
        team = '%s/%s' % (parts[1], parts[2])
        folder = '/'.join(parts[:-1])
        if folder.endswith('/csv-texture-names'):
            folder = folder[:-len('/csv-texture-names')]
        n = 0
        text = text.lstrip('﻿')
        first = text.split('\n', 1)[0]
        delim = '\t' if first.count('\t') > first.count(',') else ','   # some NEXT CSVs are tab-separated
        for row in csv.DictReader(io.StringIO(text), delimiter=delim):
            tex, fn = (row.get('TEXTURE') or '').strip(), (row.get('FILENAME') or '').strip()
            if not tex or not fn:
                continue
            slot = (row.get('SLOT') or '').strip().lower() or 'all'
            part = part_name(tex)
            sub = _find_png(folder, part, fn)
            self.entries[team][slot][part] = TextureEntry(team, slot, (row.get('TYPE') or '').strip().lower(), part, sub)
            n += 1
        return n

    @classmethod
    def from_folder(cls, root):
        """root: a NEXT 'replacements' folder (or any folder above one)."""
        cat = cls()
        for base, _, files in os.walk(root):
            if 'uniforms' in base.replace('\\', '/').split('/'):
                rep = base.replace('\\', '/')
                cat.root = rep[:rep.index('/uniforms')] if '/uniforms' in rep else rep
                break
        if cat.root is None:
            raise FileNotFoundError('no uniforms folder under %s' % root)
        for base, _, files in os.walk(os.path.join(cat.root, 'uniforms')):
            for f in files:
                if f.lower().endswith('.csv'):
                    full = os.path.join(base, f)
                    rel = os.path.relpath(full, cat.root).replace('\\', '/')
                    with open(full, encoding='utf-8', errors='replace') as fh:
                        cat.add_csv(rel, fh.read())
        cat._index_local()
        pngs = []
        for base, _, files in os.walk(os.path.join(cat.root, 'uniforms')):
            for f in files:
                if f.lower().endswith('.png'):
                    pngs.append(os.path.relpath(os.path.join(base, f), cat.root).replace('\\', '/'))
        infer_missing(cat, pngs)
        return cat

    def _index_local(self):
        """Resolve each entry to an actual PNG on disk (folders vary between uniforms)."""
        by_name = defaultdict(list)
        for base, _, files in os.walk(os.path.join(self.root, 'uniforms')):
            for f in files:
                if f.lower().endswith('.png'):
                    by_name[f.lower()].append(os.path.relpath(os.path.join(base, f), self.root).replace('\\', '/'))
        for team in self.entries.values():
            for slot in team.values():
                for e in slot.values():
                    if not os.path.exists(os.path.join(self.root, e.path)):
                        hits = [h for h in by_name.get(os.path.basename(e.path).lower(), [])
                                if h.startswith('/'.join(e.path.split('/')[:3]))]
                        if hits:
                            e.path = hits[0]

    @classmethod
    def from_listing(cls, files, read_text):
        """files: repository paths; read_text(path) -> CSV text. Used with the GitHub tree."""
        cat = cls()
        pngs = set(); by_name = defaultdict(list)
        for f in files:
            if f.startswith(PREFIX) and f.lower().endswith('.png'):
                rel = f[len(PREFIX):]
                pngs.add(rel); by_name[os.path.basename(rel).lower()].append(rel)
        for f in files:
            if f.startswith(PREFIX + 'uniforms/') and f.lower().endswith('.csv'):
                cat.add_csv(f[len(PREFIX):], read_text(f))
        for team in cat.entries.values():
            for slot in team.values():
                for e in slot.values():
                    if e.path not in pngs:
                        team_dir = '/'.join(e.path.split('/')[:3])
                        hits = [p for p in by_name.get(os.path.basename(e.path).lower(), []) if p.startswith(team_dir)]
                        if hits:
                            same = [h for h in hits if h.startswith(e.path.rsplit('/', 1)[0])]
                            e.path = sorted(same or hits, key=len)[0]
        return cat

    # use ---------------------------------------------------------------------------------------------
    def teams(self):
        return sorted(self.entries)

    def read_png(self, entry):
        if self.root:
            with open(os.path.join(self.root, entry.path), 'rb') as fh:
                return fh.read()
        url = 'https://raw.githubusercontent.com/%s/%s/%s%s' % (REPO, BRANCH, PREFIX, urllib.request.quote(entry.path))
        with urllib.request.urlopen(url, timeout=60) as r:
            return r.read()

    def match_team(self, school_names):
        """Map NEXT team folders to TGIDs. school_names: {tgid: school name (and/or NEXT name)}."""
        norm = lambda s: re.sub(r'[^a-z0-9]', '', s.lower().replace('state', 'st').replace('university', ''))
        aliases = {'miamiu': 'miamioh', 'fau': 'floridaatlantic', 'appst': 'appalachianst', 'jaxst': 'jacksonvillest',
                   'darthmouth': 'dartmouth', 'prarieview': 'prairieviewam', 'prarieviewam': 'prairieviewam',
                   'prairieview': 'prairieviewam', 'tenntech': 'tennesseetech', 'tennmartin': 'tennesseemartin',
                   'ewu': 'easternwashington', 'northernaz': 'northernarizona', 'ncat': 'ncatst',
                   'williammary': 'williammary', 'southeastern': 'southeasternlouisiana', 'kennesawst': 'kennesawst'}
        index = {}
        for tg, name in school_names.items():
            for n in ([name] if isinstance(name, str) else name):
                k = norm(n)
                index.setdefault(aliases.get(k, k), tg)
        out = {}
        for team in self.teams():
            k = norm(team.split('/', 1)[1])
            tg = index.get(aliases.get(k, k))
            if tg is not None:
                out[team] = tg
        return out


def _find_png(folder, part, filename):
    """Best guess of where a PNG sits relative to its uniform folder (some parts live in sub-folders)."""
    sub = {'num07shadow': 'num07-shadow', 'num89shadow': 'num89-shadow', 'num07helmet': 'nums-helmet',
           'num89helmet': 'nums-helmet', 'pridesticker': 'pride-sticker'}.get(part)
    return '%s/%s%s' % (folder, (sub + '/') if sub else '', filename)


def _key(filename):
    """(palette hash, TEX0 bits) - shared by the same part across teams."""
    parts = os.path.basename(filename).rsplit('.', 1)[0].split('-')
    return (parts[1], parts[2]) if len(parts) == 3 else None


def infer_missing(cat, png_paths, min_share=0.8, min_count=3):
    """Fill uniforms that ship PNGs without a CSV: learn (palette hash, TEX0) -> part from the CSV uniforms,
    then label PNGs in folders that have no CSV entries. Returns the number of entries added."""
    from collections import Counter
    votes = defaultdict(Counter)
    for team in cat.entries.values():
        for slot, parts in team.items():
            for part, e in parts.items():
                k = _key(e.path)
                if k:
                    votes[k][part] += 1
    rules = {}
    for k, c in votes.items():
        part, n = c.most_common(1)[0]
        if n >= min_count and n / sum(c.values()) >= min_share:
            rules[k] = part
    covered = defaultdict(set)    # team -> slots with CSV entries
    for t, slots in cat.entries.items():
        for s, parts in slots.items():
            if parts:
                covered[t].add(s)
    added = 0
    for rel in png_paths:
        bits = rel.split('/')
        if len(bits) < 5 or bits[0] != 'uniforms' or bits[3].startswith('_'):
            continue
        team = '%s/%s' % (bits[1], bits[2])
        slot = bits[3].lower().replace(' ', '')
        slot = {'alt1': 'alt01', 'alt2': 'alt02', 'alt3': 'alt03', 'alt4': 'alt04', 'alt5': 'alt05', 'alt6': 'alt06',
                'alt7': 'alt07', 'alt8': 'alt08', 'alt9': 'alt09'}.get(slot, slot)
        if slot in covered.get(team, ()):
            continue
        part = rules.get(_key(rel))
        if part and part not in cat.entries[team][slot]:
            cat.entries[team][slot][part] = TextureEntry(team, slot, 'inferred', part, rel)
            added += 1
    return added

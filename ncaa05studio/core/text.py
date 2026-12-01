"""Player-name letters and rating lookups shared by NCAA 05 (GC) and NCAA 06 (PS2)."""

# 6-bit name alphabet: 0 = end, 1-26 a-z, 27-52 A-Z, 53 '-', 54 "'", 55 '.', 56 ' '
_ALPHA = {0: ''}
for _i in range(26):
    _ALPHA[1 + _i] = chr(97 + _i)
    _ALPHA[27 + _i] = chr(65 + _i)
_ALPHA.update({53: '-', 54: "'", 55: '.', 56: ' '})
CHAR_CODE = {v: k for k, v in _ALPHA.items() if v}
FIRST_LEN, LAST_LEN = 10, 13


def name_fields(table, prefix, count):
    """The letter fields actually usable as letters (6 bits wide) in order."""
    out = []
    for i in range(1, count + 1):
        f = table.by_name.get('%s%02d' % (prefix, i))
        if f is None or f.bits < 6:
            break
        out.append(f)
    return out


def read_name(table, rec, prefix, count):
    s = ''
    for f in name_fields(table, prefix, count):
        v = f.read(rec)
        if v == 0:
            break
        s += _ALPHA.get(v, '?')
    return s


def bad_name_chars(name):
    return sorted({c for c in name if c not in CHAR_CODE})


def write_name(table, rec, prefix, count, name):
    fields = name_fields(table, prefix, count)
    if len(name) > len(fields):
        raise ValueError('"%s" is longer than %d letters' % (name, len(fields)))
    bad = bad_name_chars(name)
    if bad:
        raise ValueError('"%s" has characters the game cannot show: %s' % (name, ' '.join(bad)))
    for k, f in enumerate(fields):
        f.write(rec, CHAR_CODE[name[k]] if k < len(name) else 0)


# Rating lookup (PRLU): the stored value indexes this table. NCAA 05 uses 5-bit ratings and this 32-step table
# (also the PRLU table in LEAGUE.DAT); NCAA 06 / NEXT use 6-bit ratings where rating = 40 + value.
PRLU_05 = [40, 44, 48, 52, 56, 59, 62, 65, 68, 70, 72, 74, 76, 78, 80, 82,
           84, 85, 86, 87, 88, 89, 90, 91, 92, 93, 94, 95, 96, 97, 98, 99]


class RatingScale:
    def __init__(self, table=None):
        self.table = list(table or PRLU_05)

    def display(self, stored):
        stored = max(0, min(int(stored), len(self.table) - 1))
        return self.table[stored]

    def stored(self, rating):
        """Nearest stored value for a 0-99 rating (ties go to the higher value)."""
        rating = int(rating)
        return min(range(len(self.table)), key=lambda i: (abs(self.table[i] - rating), -i))

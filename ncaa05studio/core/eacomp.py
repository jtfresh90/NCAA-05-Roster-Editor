"""TERF codec 5: EA Tiburon's Huffman + LZ compression (GameCube NCAA/Madden model and stadium archives).

Format (as documented by Aluigi's ea_madden decoder and RayneDuarte's clean-room description; this is an
independent implementation):
  * bitstream read MSB-first
  * each block: 1-bit mode (0), then 0x11D four-bit code lengths for the main tree and 0x1E for the
    distance tree (nibbles are not byte-aligned)
  * canonical codes, with the generator's one-step shift: next[L+1] = (next[L] + count[L]) << 1, count[0] = 0
  * main symbols: 0x00-0xFF literal, 0x100 end of block (a new block header follows), 0x101-0x11C match length
  * length codes 0-7 = 3-10; then Deflate-style extra bits; distance codes 0-3 = 1-4, then extra bits
  * 32 KiB window
Writing back uses codec 0 (stored), which the game accepts in the same archives.
"""

LEN_EXTRA = [0] * 8 + [1] * 4 + [2] * 4 + [3] * 4 + [4] * 4 + [5] * 3 + [0]
LEN_BASE = [3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 15, 17, 19, 23, 27, 31, 35, 43, 51, 59, 67, 83, 99, 115,
            131, 163, 195, 227]
DIST_EXTRA = [0, 0, 0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6, 7, 7, 8, 8, 9, 9, 10, 10, 11, 11, 12, 12, 13, 13]
DIST_BASE = [1, 2, 3, 4, 5, 7, 9, 13, 17, 25, 33, 49, 65, 97, 129, 193, 257, 385, 513, 769, 1025, 1537,
             2049, 3073, 4097, 6145, 8193, 12289, 16385, 24577]
MAIN_SYMBOLS, DIST_SYMBOLS = 0x11D, 0x1E


class EACompError(Exception):
    pass


def _build(lengths):
    """Lookup table: index = next `maxb` bits -> (symbol, length). Codes are MSB-first, canonical."""
    count = [0] * 17
    for L in lengths:
        if L:
            count[L] += 1
    maxb = max(lengths) if any(lengths) else 0
    nxt = [0] * 17
    code = 0
    for i in range(15):
        code = (code + count[i]) << 1
        nxt[i + 1] = code
    table = [None] * (1 << maxb) if maxb else []
    for sym, L in enumerate(lengths):
        if not L:
            continue
        c = nxt[L] & ((1 << L) - 1); nxt[L] += 1
        start = c << (maxb - L)
        entry = (sym, L)
        for k in range(start, start + (1 << (maxb - L))):
            table[k] = entry
    return table, maxb


def decompress(src, raw_size):
    src = bytes(src) + b'\0' * 8
    n = len(src) - 8
    out = bytearray()
    buf = 0; cnt = 0; i = 0          # bit buffer: `cnt` valid bits, MSB-first, refilled a byte at a time

    while len(out) < raw_size:
        if i > n + 1:
            raise EACompError('stream ended after %d of %d bytes' % (len(out), raw_size))
        # --- block header (slow path is fine: 1 + 315 * 4 bits)
        while cnt < 25:
            buf = (buf << 8) | src[i]; i += 1; cnt += 8
        cnt -= 1
        if (buf >> cnt) & 1:
            raise EACompError('unsupported block mode 1 at byte %d' % i)
        lens = []
        for _ in range(MAIN_SYMBOLS + DIST_SYMBOLS):
            if cnt < 4:
                buf = ((buf << 8) | src[i]) & 0xFFFFFFFFFFFF; i += 1; cnt += 8
            cnt -= 4
            lens.append((buf >> cnt) & 15)
        mt, mb = _build(lens[:MAIN_SYMBOLS])
        dt, db = _build(lens[MAIN_SYMBOLS:])
        if not mb:
            raise EACompError('empty main tree')
        mmask = (1 << mb) - 1; dmask = (1 << db) - 1
        while True:
            while cnt < 32:
                buf = ((buf << 8) | src[i]) & 0xFFFFFFFFFFFFFF; i += 1; cnt += 8
            ent = mt[(buf >> (cnt - mb)) & mmask]
            if ent is None:
                raise EACompError('bad code near byte %d' % i)
            sym, L = ent; cnt -= L
            if sym < 0x100:
                out.append(sym)
                continue
            if sym == 0x100:
                break
            lc = sym - 0x101
            if lc < 8:
                length = lc + 3
            else:
                e = LEN_EXTRA[lc]; cnt -= e
                length = LEN_BASE[lc] + ((buf >> cnt) & ((1 << e) - 1))
            while cnt < 32:
                buf = ((buf << 8) | src[i]) & 0xFFFFFFFFFFFFFF; i += 1; cnt += 8
            ent = dt[(buf >> (cnt - db)) & dmask]
            if ent is None:
                raise EACompError('bad distance code near byte %d' % i)
            dc, L = ent; cnt -= L
            if dc < 4:
                d = dc + 1
            else:
                e = DIST_EXTRA[dc]
                while cnt < e:
                    buf = ((buf << 8) | src[i]) & 0xFFFFFFFFFFFFFF; i += 1; cnt += 8
                cnt -= e
                d = DIST_BASE[dc] + ((buf >> cnt) & ((1 << e) - 1))
            start = len(out) - d
            if start < 0:                        # window starts zero-filled
                pad = min(length, -start); out.extend(bytes(pad)); length -= pad; start = len(out) - d
            if d >= length:
                out += out[start:start + length]
            else:
                chunk = out[start:]
                while length > 0:
                    take = min(length, len(chunk)); out += chunk[:take]; length -= take
            if len(out) >= raw_size:
                break
    return bytes(out[:raw_size])

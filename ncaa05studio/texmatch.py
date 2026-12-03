"""Match NEXT's unlabelled replacement images to NCAA 05 textures by look.

NEXT's non-uniform art (trophies, logos, banners, faces, ...) is named only by PS2 hash, so nothing says which
NCAA 05 texture an image replaces. Both games draw the same things (the Heisman, the SEC logo, a team's end-zone
wordmark), so a picture and its replacement look alike even when the art was redrawn. A match is accepted when
the two images are each other's best match (mutual nearest) and the distance is under a threshold; everything
else is left alone.
"""
import io

import numpy as np

SIZE = 24


def _flat(rgba):
    """RGBA uint8 array -> float RGB composited on mid-grey."""
    a = rgba[..., 3:4].astype(np.float32) / 255
    return rgba[..., :3].astype(np.float32) * a + 128 * (1 - a), a[..., 0]


def feature(img):
    """Feature vector of a PIL image or RGBA array: small colour thumbnail + alpha + aspect."""
    from PIL import Image
    if not hasattr(img, 'convert'):
        img = Image.fromarray(np.asarray(img, np.uint8), 'RGBA')
    img = img.convert('RGBA')
    w, h = img.size
    small = np.asarray(img.resize((SIZE, SIZE), Image.BILINEAR), np.uint8)
    rgb, alpha = _flat(small)
    rgb = rgb / 255
    # remove overall brightness so that a recoloured/relit copy still matches
    rgb = rgb - rgb.mean()
    v = np.concatenate([rgb.ravel() * 1.0, alpha.ravel() * 0.6])
    return v.astype(np.float32), w / max(h, 1)


def distance_matrix(a, b, aspect_weight=0.6):
    fa = np.stack([x[0] for x in a]); fb = np.stack([x[0] for x in b])
    d = (fa ** 2).sum(1)[:, None] + (fb ** 2).sum(1)[None, :] - 2 * fa @ fb.T
    d = np.sqrt(np.maximum(d, 0) / fa.shape[1])
    ra = np.array([x[1] for x in a])[:, None]; rb = np.array([x[1] for x in b])[None, :]
    d += aspect_weight * np.abs(np.log(ra / rb))
    return d


def match(next_feats, game_feats, max_dist=0.22, margin=0.03):
    """[(i_next, j_game, dist)] for mutual best matches under max_dist whose runner-up is `margin` worse."""
    if not next_feats or not game_feats:
        return []
    d = distance_matrix(next_feats, game_feats)
    out = []
    bi = d.argmin(1); bj = d.argmin(0)
    for i, j in enumerate(bi):
        if bj[j] != i or d[i, j] > max_dist:
            continue
        row = np.sort(d[i])
        col = np.sort(d[:, j])
        if (len(row) > 1 and row[1] - row[0] < margin) or (len(col) > 1 and col[1] - col[0] < margin):
            continue
        out.append((i, int(j), float(d[i, j])))
    return out


def match_blocked(next_feats, game_feats, max_dist=0.22, margin=0.03, block=400, max_log_aspect=0.4):
    """Same rule as match() for big sets: only keeps the two best candidates per row/column while streaming
    blocks, so memory stays small. Returns [(i_next, j_game, dist)]."""
    n, g = len(next_feats), len(game_feats)
    if not n or not g:
        return []
    fb = np.stack([x[0] for x in game_feats]); rb = np.array([x[1] for x in game_feats])
    row_best = np.full((n, 2), np.inf, np.float32); row_arg = np.zeros(n, np.int64)
    col_best = np.full((2, g), np.inf, np.float32); col_arg = np.zeros(g, np.int64)
    for s in range(0, n, block):
        a = next_feats[s:s + block]
        fa = np.stack([x[0] for x in a]); ra = np.array([x[1] for x in a])
        d = (fa ** 2).sum(1)[:, None] + (fb ** 2).sum(1)[None, :] - 2 * fa @ fb.T
        d = np.sqrt(np.maximum(d, 0) / fa.shape[1])
        la = np.abs(np.log(ra[:, None] / rb[None, :]))
        d = d + 0.6 * la
        d[la > max_log_aspect] = np.inf
        part = np.partition(d, 1, axis=1)[:, :2] if g > 1 else np.concatenate([d, np.full_like(d, np.inf)], 1)
        part.sort(axis=1)
        row_best[s:s + len(a)] = part
        row_arg[s:s + len(a)] = d.argmin(1)
        # column stats
        cmin = d.min(0); carg = d.argmin(0)
        better = cmin < col_best[0]
        # runner-up: previous best or second best in this block
        if len(a) > 1:
            c2 = np.partition(d, 1, axis=0)[1]
        else:
            c2 = np.full(g, np.inf, np.float32)
        new_second = np.minimum(np.where(better, col_best[0], col_best[1]), np.where(better, c2, cmin))
        col_best[1] = new_second
        col_best[0] = np.where(better, cmin, col_best[0])
        col_arg = np.where(better, carg + s, col_arg)
    out = []
    for i in range(n):
        j = int(row_arg[i]); d0 = row_best[i, 0]
        if not np.isfinite(d0) or d0 > max_dist or col_arg[j] != i:
            continue
        if row_best[i, 1] - d0 < margin or col_best[1, j] - col_best[0, j] < margin:
            continue
        out.append((i, j, float(d0)))
    return out


def best_for_game(next_feats, game_feats, max_dist=0.22, block=300, max_log_aspect=0.4):
    """For every game texture, the closest NEXT image (several game textures may take the same image, and
    NEXT variants of one picture do not block each other). Returns [(i_next, j_game, dist)] under max_dist."""
    n, g = len(next_feats), len(game_feats)
    if not n or not g:
        return []
    fb = np.stack([x[0] for x in game_feats]); rb = np.array([x[1] for x in game_feats])
    best = np.full(g, np.inf, np.float32); arg = np.zeros(g, np.int64)
    for s in range(0, n, block):
        a = next_feats[s:s + block]
        fa = np.stack([x[0] for x in a]); ra = np.array([x[1] for x in a])
        d = (fa ** 2).sum(1)[:, None] + (fb ** 2).sum(1)[None, :] - 2 * fa @ fb.T
        d = np.sqrt(np.maximum(d, 0) / fa.shape[1]) + 0.6 * np.abs(np.log(ra[:, None] / rb[None, :]))
        d[np.abs(np.log(ra[:, None] / rb[None, :])) > max_log_aspect] = np.inf
        m = d.min(0); k = d.argmin(0)
        better = m < best
        best = np.where(better, m, best); arg = np.where(better, k + s, arg)
    return [(int(arg[j]), j, float(best[j])) for j in range(g) if best[j] <= max_dist]

#!/usr/bin/env python3
"""Lay the whole library out as a map, with similar titles side by side.

    .venv/bin/python tools/build_map.py

(Needs numpy, scikit-learn and umap-learn:
 python3 -m venv .venv && .venv/bin/pip install numpy scikit-learn umap-learn)

How it works:

1. Every title becomes a sparse profile of what it is: genres, moods, the
   directors and cast it shares with other titles, original language,
   country, era, and film-or-series. Each block is TF-IDF weighted, so a
   rare director says more than "Drama" does, then scaled by how much that
   kind of evidence should count.
2. Truncated SVD compresses the profiles to 64 dimensions; the 12 nearest
   neighbours of each title in that space power "More like this".
3. UMAP projects the same vectors to two dimensions, keeping neighbourhoods
   intact, which is the map.
4. HDBSCAN finds the dense clumps the map actually contains (rather than
   slicing it into even chunks); stray points join their nearest clump. Each
   region is named from the features most over-represented in it, shown with
   its most typical well-known titles, and coloured by its angle around the
   centre so neighbouring regions get neighbouring hues.

Everything comes from data/titles.json, which is CC0, so data/map.json is
CC0 as well and is committed. The layout is seeded and reproducible.
"""
import json
import math
import pathlib
from collections import Counter

import numpy as np
from scipy import sparse
from sklearn.cluster import HDBSCAN
from sklearn.decomposition import TruncatedSVD
from sklearn.feature_extraction.text import TfidfTransformer
from sklearn.neighbors import NearestNeighbors
from sklearn.preprocessing import normalize
import umap

ROOT = pathlib.Path(__file__).resolve().parent.parent
SEED = 7
NEIGHBOURS = 12
MIN_REGION = 90       # smallest clump worth naming
GRID = 4095          # coordinates are stored as integers 0..GRID

# How much each kind of evidence counts towards "these two are alike".
WEIGHTS = {"genre": 3.0, "tag": 2.2, "director": 2.4, "cast": 1.3, "lang": 2.0,
           "country": 1.1, "era": 0.9, "kind": 1.6}

LANG_NAMES = {"ko": "Korean", "ja": "Japanese", "hi": "Hindi", "fr": "French", "es": "Spanish", "de": "German",
              "it": "Italian", "zh": "Chinese", "yue": "Cantonese", "tr": "Turkish", "ta": "Tamil", "te": "Telugu",
              "ml": "Malayalam", "fa": "Persian", "ru": "Russian", "pt": "Portuguese", "th": "Thai", "ar": "Arabic",
              "da": "Danish", "sv": "Swedish", "no": "Norwegian", "pl": "Polish", "nl": "Dutch", "tl": "Filipino",
              "id": "Indonesian", "bn": "Bengali", "mr": "Marathi", "kn": "Kannada", "he": "Hebrew", "fi": "Finnish"}
NICE_TAGS = {"sci-fi": "science fiction", "superhero": "superhero", "kids": "children's", "anime": "anime", "true-story": "true stories",
             "romantic": "romance", "funny": "comedy", "scary": "horror", "tense": "thriller", "whodunit": "mystery",
             "period": "period", "family-friendly": "family", "biopic": "biopics", "sitcom": "sitcoms", "war": "war",
             "teen": "teen", "music": "music", "sports": "sport", "animated": "animation", "fantasy": "fantasy",
             "dystopian": "dystopian", "spy": "spy", "heist": "heist", "zombies": "zombies", "gangster": "gangster",
             "legal": "legal", "medical": "medical", "political": "political", "space": "space", "slasher": "slasher",
             "christmas": "Christmas", "lgbtq": "LGBTQ", "western": "western", "reality": "reality TV",
             "limited-series": "limited series", "coming-of-age": "coming-of-age", "noir": "noir", "satire": "satire"}


def block(rows_of_ids, width, weight, tfidf=True):
    """One evidence block as a sparse matrix, TF-IDF weighted and scaled."""
    data, ri, ci = [], [], []
    for r, ids in enumerate(rows_of_ids):
        for c in set(ids):
            ri.append(r); ci.append(c); data.append(1.0)
    m = sparse.csr_matrix((data, (ri, ci)), shape=(len(rows_of_ids), max(width, 1)))
    if tfidf:
        m = TfidfTransformer(sublinear_tf=True).fit_transform(m)
    m = normalize(m)
    return m * weight


def main():
    lib = json.loads((ROOT / "data" / "titles.json").read_text())
    rows, d = lib["rows"], lib["dict"]
    n = len(rows)
    print(f"{n:,} titles")

    # Only people credited on several titles can link titles together.
    credits = Counter()
    for r in rows:
        credits.update(set(r[9]) | set(r[10]))
    people = {p for p, k in credits.items() if k >= 3}

    lang_ix = {l: i for i, l in enumerate(d["l"])}
    years = [r[4] for r in rows]
    y0 = min(years)
    era = [[(y - y0) // 3] for y in years]                       # three-year bands
    era_w = max(e[0] for e in era) + 1

    blocks = [
        block([r[8] for r in rows], len(d["g"]), WEIGHTS["genre"], tfidf=False),
        block([r[16] for r in rows], len(d["t"]), WEIGHTS["tag"]),
        block([[p for p in r[9] if p in people] for r in rows], len(d["n"]), WEIGHTS["director"]),
        block([[p for p in r[10] if p in people] for r in rows], len(d["n"]), WEIGHTS["cast"]),
        block([[r[11]] if r[11] is not None else [] for r in rows], len(d["l"]), WEIGHTS["lang"], tfidf=False),
        block([r[12] for r in rows], len(d["c"]), WEIGHTS["country"]),
        block(era, era_w, WEIGHTS["era"], tfidf=False),
        block([[r[2]] for r in rows], 2, WEIGHTS["kind"], tfidf=False),
    ]
    X = normalize(sparse.hstack(blocks).tocsr())
    print(f"profile matrix {X.shape[0]:,} × {X.shape[1]:,}, {X.nnz:,} non-zeros")

    Z = normalize(TruncatedSVD(n_components=64, random_state=SEED).fit_transform(X))

    # ---- neighbours, for "More like this"
    # Found in the full profile, not the 64-dimension compression, which blurs
    # away individual directors and actors. The closest 40 are then re-ranked
    # with a light preference for well-reviewed and well-known titles, so a
    # neighbour is something worth recommending, not only something alike.
    def prior(r):
        q, w = 0.0, 0.0
        if r[13] is not None: q += max(-1, min(1, (r[13] - 75) / 22)) * 0.55; w += 0.55
        if r[14] is not None: q += max(-1, min(1, (r[14] - 65) / 24)) * 0.45; w += 0.45
        awards = (r[17] if len(r) > 17 and r[17] else 0) + 0.35 * (r[18] if len(r) > 18 and r[18] else 0)
        prestige = min(1.0, math.log1p(awards) / math.log1p(30))
        reach = max(0.0, min(1.0, (math.log(max(1, r[15])) - math.log(10)) / (math.log(150) - math.log(10))))
        quality = (q / w) * 0.8 + prestige * 0.2 if w else prestige * 0.9 - 0.3
        return 0.09 * quality + 0.06 * reach
    priors = np.array([prior(r) for r in rows])
    neighbours = []
    XT = X.T.tocsc()
    for start in range(0, n, 1000):
        sims = (X[start:start + 1000] @ XT).toarray()
        for off, row in enumerate(sims):
            i = start + off
            row[i] = -1
            top = np.argpartition(-row, 40)[:40]
            score = row[top] + priors[top]
            neighbours.append([int(j) for j in top[np.argsort(-score)][:NEIGHBOURS]])

    # ---- the map
    # min_dist is generous so a neighbourhood spreads out enough to read
    # rather than piling a thousand titles onto one spot.
    xy = umap.UMAP(n_neighbors=24, min_dist=0.35, spread=1.4, metric="cosine", random_state=SEED).fit_transform(Z)
    # Frame the central 99% of titles and pin the few far outliers to the edge,
    # so a handful of oddities don't shrink everything else.
    lo, hi = np.percentile(xy, 0.5, axis=0), np.percentile(xy, 99.5, axis=0)
    pad = (hi - lo) * 0.03
    lo, hi = lo - pad, hi + pad
    xy = np.clip(xy, lo, hi)
    span = (hi - lo).max()
    q = np.round((xy - lo) / span * GRID).astype(int)           # keep the aspect ratio

    # ---- regions and their names
    hd = HDBSCAN(min_cluster_size=MIN_REGION, min_samples=20).fit(q.astype(float))
    labels = hd.labels_.copy()
    core = labels >= 0
    if (~core).any():                                       # strays join their nearest clump
        nn2 = NearestNeighbors(n_neighbors=1).fit(q[core])
        _, near = nn2.kneighbors(q[~core])
        labels[~core] = labels[core][near[:, 0]]
    REGIONS = int(labels.max()) + 1
    print(f"{REGIONS} regions ({(~core).sum():,} stray titles assigned to their nearest)")
    centre = q.mean(0)

    def shares(members, getter):
        c = Counter()
        for i in members:
            for v in set(getter(rows[i])):
                c[v] += 1
        return {k: v / len(members) for k, v in c.items()}

    everyone = range(n)
    g_all = shares(everyone, lambda r: [d["g"][x] for x in r[8]])
    t_all = shares(everyone, lambda r: [d["t"][x] for x in r[16]])
    l_all = shares(everyone, lambda r: [d["l"][r[11]]] if r[11] is not None else [])

    regions = []
    for k in range(REGIONS):
        members = [i for i in range(n) if labels[i] == k]
        cx, cy = np.median(q[members], axis=0)
        g = shares(members, lambda r: [d["g"][x] for x in r[8]])
        t = shares(members, lambda r: [d["t"][x] for x in r[16]])
        l = shares(members, lambda r: [d["l"][r[11]]] if r[11] is not None else [])
        series = sum(rows[i][2] for i in members) / len(members)
        # distinctiveness: share in the region × how over-represented it is
        score = lambda s, base: sorted(((v * math.log(v / max(base.get(key, 1e-6), 1e-6)), key) for key, v in s.items() if v >= 0.16), reverse=True)
        words = []
        lang = max(l.items(), key=lambda kv: kv[1]) if l else (None, 0)
        if lang[0] and lang[0] != "en" and lang[1] >= 0.45 and lang[0] in LANG_NAMES:
            words.append(LANG_NAMES[lang[0]])
        terms = [(s, key.lower(), "g") for s, key in score(g, g_all)] + [(s, NICE_TAGS[key], "t") for s, key in score(t, t_all) if key in NICE_TAGS]
        terms.sort(reverse=True)
        for _, word, _ in terms:
            if word == "anime" and lang[0] != "ja":
                continue                                # Korean dramas tagged "manga" are not anime
            if word.lower() not in [w.lower() for w in words] and len(words) < 3:
                words.append(word)
        if not words:
            words = [max(g.items(), key=lambda kv: kv[1])[0].lower()] if g else ["mixed"]
        kind = "series" if series >= 0.7 else "films" if series <= 0.15 else ""
        name = " · ".join(words[:3])
        if kind and kind not in name and not name.endswith("series"):
            name += f" {kind}"
        hue = (math.degrees(math.atan2(cy - centre[1], cx - centre[0])) + 360) % 360
        dist = {i: float(np.hypot(*(q[i] - (cx, cy)))) for i in members}
        typical = sorted(members, key=lambda i: dist[i])[: max(10, len(members) // 2)]
        top = sorted(typical, key=lambda i: -rows[i][15])[:3]       # well-known and typical
        regions.append({"x": int(cx), "y": int(cy), "n": len(members), "hue": round(hue),
                        "name": name[0].upper() + name[1:], "top": top})

    out = {"v": 1, "grid": GRID,
           "xy": [int(v) for v in q.flatten()],
           "r": [int(v) for v in labels],
           "regions": regions,
           "nb": [j for row in neighbours for j in row], "k": NEIGHBOURS}
    path = ROOT / "data" / "map.json"
    path.write_text(json.dumps(out, separators=(",", ":")))
    import gzip
    raw = path.read_bytes()
    print(f"data/map.json {len(raw) / 1e6:.2f} MB raw / {len(gzip.compress(raw, 6)) / 1e6:.2f} MB gzipped")
    for r in sorted(regions, key=lambda r: -r["n"])[:REGIONS]:
        print(f"  {r['n']:5}  {r['name']:42} e.g. {', '.join(rows[i][3] for i in r['top'])}")


if __name__ == "__main__":
    main()

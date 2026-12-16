#!/usr/bin/env python3
"""Fetch the current Golden Globe nominations into data/awards.json.

    python3 tools/fetch_awards.py [page]      # default: 84th_Golden_Globe_Awards

Reads the nominees from the English Wikipedia page for the ceremony (its
wikitext, pinned to the revision fetched) and resolves every nominated title
to its Wikidata item, the same id the library uses, so the app can show each
nominee with its poster, fit and ratings.

What is stored is a list of facts (category, nominated title, nominated
person), credited to Wikipedia and linked to the revision it came from.
Nominees the library does not hold yet are listed in "missing" so the data
build can pull them in regardless of the usual popularity floor.
"""
import json
import pathlib
import re
import sys
import urllib.parse
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
UA = "TwoSeats/1.0 (+https://github.com/alisoltani7596/two-seats) awards build"
PAGE = sys.argv[1] if len(sys.argv) > 1 else "84th_Golden_Globe_Awards"
SKIP = re.compile(r"podcast|stand-up", re.I)     # not films or series in this library's sense


def api(base, params):
    url = base + "?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=60) as r:
        return json.load(r)


def links(text):
    """[[Target|Label]] / [[Target]] → [(target, label, italic?)] in order."""
    out = []
    for m in re.finditer(r"(''+)?\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|([^\]]+))?\]\]", text):
        target, label = m.group(2).strip(), (m.group(3) or m.group(2)).strip()
        out.append((target, re.sub(r"''+", "", label), bool(m.group(1))))
    return out


def plain(text):
    """Wikitext to reading text: links to their labels, no quote markup or refs."""
    text = re.sub(r"<ref[^>]*/>|<ref[^>]*>.*?</ref>", "", text)
    text = re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]+)\]\]", r"\1", text)
    text = re.sub(r"\{\{[^}]*\}\}", "", text)
    return re.sub(r"\s+", " ", re.sub(r"''+", "", text)).strip()


def parse(wikitext):
    cats, section = [], None
    # split before each level-3 heading ("===Film===") and before each category
    for chunk in re.split(r"(?m)^(?====[^=])|(?=\{\{Award category\|)", wikitext):
        h = re.match(r"===\s*([^=]+?)\s*===", chunk)
        if h:
            section = h.group(1).lower()
            continue
        if not chunk.startswith("{{Award category|") or section not in ("film", "television"):
            continue
        head = re.match(r"\{\{Award category\|[^|]*\|(.+?)\}\}", chunk)
        if not head:
            continue
        name = links(head.group(1))[-1][1] if links(head.group(1)) else re.sub(r"[\[\]]", "", head.group(1))
        if SKIP.search(name):
            continue
        nominees = []
        for line in chunk.splitlines()[1:]:
            if line.startswith("|") or line.startswith("{{Award category"):
                break
            if not line.startswith("*"):
                continue
            work = next((l for l in links(line) if l[2]), None)  # the italic link is the film or series
            if not work:
                continue
            body = line.lstrip("*").strip()
            cut = body.find("''[[")
            # "Name – ''Work'' as Role": the nominee is the text before the dash
            who = plain(re.sub(r"\s*[–—-]\s*$", "", body[:cut])) if cut > 0 else ""
            after = plain(body[body.find("]]''", cut) + 4:]) if cut >= 0 else ""
            role = re.match(r"as\s+(.+)", after)
            nominees.append({"article": work[0], "title": work[1], "person": who or None,
                             "role": role.group(1).strip() if role else None,
                             "winner": "'''" in line})
        if nominees:
            cats.append({"name": name, "kind": "film" if section == "film" else "tv", "nominees": nominees})
    return cats


def main():
    d = api("https://en.wikipedia.org/w/api.php", {"action": "parse", "page": PAGE, "prop": "wikitext|revid|displaytitle",
                                                   "format": "json", "formatversion": 2, "redirects": 1})["parse"]
    cats = parse(d["wikitext"])
    if len(cats) < 10 or sum(len(c["nominees"]) for c in cats) < 50:
        # The page layout changed or was vandalised: keep the committed file.
        sys.exit(f"only {len(cats)} categories parsed from {PAGE}; data/awards.json left as it was")
    # article → Wikidata item via Wikipedia's page props (follows redirects and normalises titles)
    arts = sorted({n["article"] for c in cats for n in c["nominees"]})
    qid = {}
    for i in range(0, len(arts), 50):
        r = api("https://en.wikipedia.org/w/api.php", {"action": "query", "titles": "|".join(arts[i:i + 50]), "prop": "pageprops",
                                                       "ppprop": "wikibase_item", "redirects": 1, "format": "json", "formatversion": 2})["query"]
        alias = {}
        for k in ("normalized", "redirects"):
            for m in r.get(k, []):
                alias[m["to"]] = alias.get(m["from"], m["from"])
        for pg in r.get("pages", []):
            q = pg.get("pageprops", {}).get("wikibase_item")
            if q:
                qid[pg["title"]] = int(q[1:])
                t = pg["title"]
                while t in alias:                     # credit every spelling that led here
                    t = alias[t]; qid[t] = int(q[1:])
    norm = lambda a: a.replace("_", " ")
    have = {r[0] for r in json.loads((ROOT / "data" / "titles.json").read_text())["rows"]}
    missing = set()
    for c in cats:
        for n in c["nominees"]:
            a = norm(n["article"])
            n["qid"] = qid.get(a) or qid.get(a[0].upper() + a[1:])
            if n["qid"] and n["qid"] not in have:
                missing.add(n["qid"])
            del n["article"]
    doc = {"v": 1, "ceremony": re.sub(r"<[^>]+>", "", d["displaytitle"]),
           "short": "Golden Globes 2027", "nominated": "2026-12-07", "date": "2027-01-10",
           "source": f"https://en.wikipedia.org/w/index.php?oldid={d['revid']}", "categories": cats,
           "missing": sorted(missing)}
    (ROOT / "data" / "awards.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1))
    total = sum(len(c["nominees"]) for c in cats)
    unresolved = [n["title"] for c in cats for n in c["nominees"] if not n["qid"]]
    print(f"{doc['ceremony']}: {len(cats)} categories, {total} nominations, "
          f"{len({n['qid'] for c in cats for n in c['nominees'] if n['qid']})} distinct titles; "
          f"{len(missing)} not yet in the library; unresolved: {unresolved or 'none'}")


if __name__ == "__main__":
    main()

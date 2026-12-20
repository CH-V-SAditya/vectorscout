"""Build VectorScout's starter concept dictionary from Wikidata and Wikipedia.

    uv run python scripts/build_concepts.py            # writes src/vectorscout/knowledge/data/concepts.json.gz
    uv run python scripts/build_concepts.py --report   # also lists every term that did not resolve

A maintenance tool, run by hand when the dictionary should be refreshed; the
app never runs it. It sends about 80 polite, serial requests: about 9 minutes
without VECTORSCOUT_CONTACT (Wikimedia allows 10 a minute then), under one
minute with it:

1. Core terms (scripts/concept_terms.txt) are resolved as Wikipedia titles,
   50 per request, following redirects to their Wikidata item. Terms that
   are not titles fall back to Wikidata search with a domain check.
2. Breadth: items under the main AI fields in Wikidata's subclass / part-of
   tree (one SPARQL query per field), kept only with an AI-related
   description and an English Wikipedia article.
3. Labels, descriptions and aliases from Wikidata (50 items per request);
   redirects to each article from Wikipedia (synonyms and common misspellings).

Wikidata content is CC0; redirect titles are short names, not article text.
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import re
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx
from rapidfuzz import fuzz

ROOT = Path(__file__).resolve().parents[1]
TERMS = ROOT / "scripts" / "concept_terms.txt"
OUT = ROOT / "src" / "vectorscout" / "knowledge" / "data" / "concepts.json.gz"
# Wikimedia (2026): 10 requests/min without contact details in the user agent, 200/min with them.
CONTACT = os.environ.get("VECTORSCOUT_CONTACT")
UA = f"VectorScout/0.1.0 (dictionary build script{'; ' + CONTACT if CONTACT else ''}) httpx/{httpx.__version__}"
WIKIPEDIA = "https://en.wikipedia.org/w/api.php"
WIKIDATA = "https://www.wikidata.org/w/api.php"
SPARQL = "https://query.wikidata.org/sparql"
PAUSE_S = 0.5 if CONTACT else 6.5

# Main AI fields whose subclass / part-of trees give breadth.
FIELD_ROOTS = ["Q2539", "Q30642", "Q844240", "Q192776", "Q197536", "Q830687", "Q334384", "Q115305900",
               "Q85810444"]
TREE_QUERY = """
SELECT DISTINCT ?item WHERE {{
  {{ ?item (wdt:P279|wdt:P361)+ wd:{root} . }}
  UNION {{ ?item wdt:P31 ?mid . ?mid (wdt:P279|wdt:P361)* wd:{root} . }}
  ?article schema:about ?item ; schema:isPartOf <https://en.wikipedia.org/> .
}}
"""
DOMAIN_RE = re.compile(
    r"machine learning|artificial intelligence|\bAI\b|neural|deep learning|language model|transformer|"
    r"natural language|computer vision|reinforcement|learning algorithm|statistic|probabilit|"
    r"optimi[sz]ation|algorithm|classifier|classification|regression|clustering|embedding|"
    r"speech recognition|machine translation|chatbot|generative|image (?:recognition|generation|processing)|"
    r"data (?:mining|science|set)|mathematic|linear algebra|matrix|tensor|calculus|graph theory|"
    r"computer science|computing|programming|software library|framework|benchmark|metric|"
    r"information (?:theory|retrieval)|signal processing|robot|agent|inference|model\b",
    re.IGNORECASE,
)
# Kinds of items that are never concepts, even when linked to an AI field.
EXCLUDE_KINDS = {"Q5", "Q4830453", "Q43229", "Q783794", "Q891723", "Q7725634", "Q571", "Q11424", "Q7889",
                 "Q482994", "Q134556", "Q13442814", "Q5398426", "Q17537576", "Q7397", "Q35127", "Q1047113"}
# human, business, organization, company, public company, literary work, book, film, video game, album,
# single, scholarly article, TV series, creative work, software (generic apps), website, specialty
PARENTHETICAL = re.compile(r"\s*\([^)]*\)\s*$")


class Client:
    def __init__(self) -> None:
        self.http = httpx.Client(headers={"User-Agent": UA}, timeout=90, follow_redirects=True)
        self.requests = 0

    def get(self, url: str, params: dict) -> dict:
        for attempt in range(4):
            time.sleep(PAUSE_S)
            self.requests += 1
            resp = self.http.get(url, params={**params, "format": "json", "maxlag": 5})
            if resp.status_code in (429, 503) or "maxlag" in resp.text[:200]:
                time.sleep(int(resp.headers.get("Retry-After", 5 * (attempt + 1))))
                continue
            resp.raise_for_status()
            return resp.json()
        raise RuntimeError(f"gave up on {url}")

    def sparql(self, query: str) -> list[str]:
        for attempt in range(3):
            time.sleep(PAUSE_S + 10 * attempt)
            self.requests += 1
            resp = self.http.post(SPARQL, data={"query": query},
                                  headers={"Accept": "application/sparql-results+json"})
            if resp.status_code == 200:
                return [b["item"]["value"].rsplit("/", 1)[1] for b in resp.json()["results"]["bindings"]]
            print(f"  SPARQL answered {resp.status_code}", file=sys.stderr)
        return []


def read_terms() -> list[tuple[str, str | None]]:
    out = []
    for line in TERMS.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        term, _, qid = (part.strip() for part in line.partition("="))
        out.append((term, qid or None))
    return out


def batches(items: list, n: int = 50):
    for i in range(0, len(items), n):
        yield items[i:i + n]


def same_name(a: str, b: str) -> bool:
    """Loosely the same name: "Seq2seq" and "seq2seq" are; "Dropout" and "Dilution (neural networks)" are not."""
    a, b = (PARENTHETICAL.sub("", x).lower().replace("-", " ") for x in (a, b))
    return fuzz.ratio(a, b) >= 85


def titles_to_items(client: Client, titles: list[str]) -> dict[str, tuple[str, str]]:
    """Wikipedia title (as given) → (Wikidata ID, article title), following redirects; skips disambiguation pages.

    A redirect to an article with a clearly different name means Wikipedia covers the term inside a broader
    article ("chain-of-thought prompting" → "Prompt engineering"); such terms are left out here.
    """
    found: dict[str, tuple[str, str]] = {}
    for group in batches(titles):
        data = client.get(WIKIPEDIA, {"action": "query", "titles": "|".join(group), "redirects": 1,
                                      "prop": "pageprops", "ppprop": "wikibase_item|disambiguation"})
        q = data.get("query", {})
        rename, redirected = {}, set()
        for step in q.get("normalized", []):
            rename[step["from"]] = step["to"]
        for step in q.get("redirects", []):
            rename[step["from"]] = step["to"]
            redirected.add(step["from"])
        pages = {p["title"]: p for p in q.get("pages", {}).values()}
        for title in group:
            final, hops = title, []
            for _ in range(3):
                hops.append(final)
                final = rename.get(final, final)
            if any(h in redirected for h in hops) and not same_name(title, final):
                continue
            page = pages.get(final)
            props = (page or {}).get("pageprops", {})
            if page and "wikibase_item" in props and "disambiguation" not in props:
                found[title] = (props["wikibase_item"], final)
    return found


def search_item(client: Client, term: str) -> str | None:
    """The Wikidata item named like the term (label or alias) with an AI-related description."""
    query = PARENTHETICAL.sub("", term)
    data = client.get(WIKIDATA, {"action": "wbsearchentities", "search": query, "language": "en",
                                 "type": "item", "limit": 7})
    for hit in data.get("search", []):
        named = same_name(query, hit.get("match", {}).get("text", "")) or same_name(query, hit.get("label", ""))
        if named and DOMAIN_RE.search(hit.get("description", "")):
            return hit["id"]
    return None


def get_entities(client: Client, ids: list[str]) -> dict[str, dict]:
    out = {}
    for group in batches(ids):
        data = client.get(WIKIDATA, {"action": "wbgetentities", "ids": "|".join(group),
                                     "props": "labels|descriptions|aliases|sitelinks|claims",
                                     "languages": "en", "sitefilter": "enwiki"})
        out.update({k: v for k, v in data.get("entities", {}).items() if "missing" not in v})
    return out


def claim_ids(entity: dict, prop: str) -> set[str]:
    ids = set()
    for claim in entity.get("claims", {}).get(prop, []):
        value = claim.get("mainsnak", {}).get("datavalue", {}).get("value")
        if isinstance(value, dict) and "id" in value:
            ids.add(value["id"])
    return ids


def redirects(client: Client, titles: list[str]) -> dict[str, list[str]]:
    """Article title → titles redirecting to the whole article (redirects to a section are other concepts)."""
    out: dict[str, list[str]] = {t: [] for t in titles}
    for group in batches(titles):
        params = {"action": "query", "titles": "|".join(group), "prop": "redirects", "rdprop": "title|fragment",
                  "rdnamespace": 0, "rdlimit": "max"}
        while True:
            data = client.get(WIKIPEDIA, params)
            for page in data.get("query", {}).get("pages", {}).values():
                for rd in page.get("redirects", []):
                    if "fragment" not in rd and page.get("title") in out:
                        out[page["title"]].append(rd["title"])
            if "continue" not in data:
                break
            params = {**params, **data["continue"]}
    return out


def clean_alias(text: str) -> str | None:
    text = " ".join(text.replace("_", " ").split())
    if "(disambiguation)" in text.lower():
        return None
    text = PARENTHETICAL.sub("", text).strip()
    if not (2 <= len(text) <= 80) or text.isdigit():
        return None
    if not re.search(r"[A-Za-z]", text) or re.search(r"[^\x00-\u024F\u2010-\u2015'’]", text):
        return None  # Latin script only: other scripts never appear in the English sources
    return text


def build(report: bool) -> None:
    client = Client()
    terms = read_terms()
    print(f"{len(terms)} core terms")

    pinned = {t: q for t, q in terms if q}
    by_title = titles_to_items(client, [t for t, q in terms if not q])
    core: dict[str, str] = {**pinned, **{t: q for t, (q, _) in by_title.items()}}
    unresolved = [t for t, _ in terms if t not in core]
    for term in list(unresolved):
        qid = search_item(client, term)
        if qid:
            core[term] = qid
            unresolved.remove(term)
    print(f"resolved {len(core)}; unresolved {len(unresolved)}")

    tree: set[str] = set()
    for root in FIELD_ROOTS:
        ids = client.sparql(TREE_QUERY.format(root=root))
        print(f"  {root}: {len(ids)} items under the field")
        tree.update(ids)

    core_ids = set(core.values())
    entities = get_entities(client, sorted(core_ids | tree))
    kept: dict[str, dict] = {}
    dropped: list[str] = []
    for qid, e in entities.items():
        title = e.get("sitelinks", {}).get("enwiki", {}).get("title")
        description = e.get("descriptions", {}).get("en", {}).get("value", "")
        label = e.get("labels", {}).get("en", {}).get("value")
        kinds = claim_ids(e, "P31")
        if (not title and qid not in core_ids) or not label or "Q5" in kinds:
            dropped.append(f"{qid} {label!r}: no article/label, or a person")
            continue
        if qid not in core_ids and (kinds & EXCLUDE_KINDS or not DOMAIN_RE.search(description)):
            dropped.append(f"{qid} {label!r} ({description[:50]}): not a concept")
            continue
        kept[qid] = {"label": label, "description": description, "title": title, "core": qid in core_ids,
                     "aliases": [a["value"] for a in e.get("aliases", {}).get("en", [])]}
    print(f"kept {len(kept)} concepts ({sum(c['core'] for c in kept.values())} core); dropped {len(dropped)}")

    rd = redirects(client, sorted({c["title"] for c in kept.values() if c["title"]}))
    # A name that is some concept's own label or Wikidata alias, or a core term resolved elsewhere, is
    # never a redirect alias of another concept ("chain-of-thought prompting" is not prompt engineering).
    owned: dict[str, str] = {}
    for qid, c in kept.items():
        for name in (c["label"], *c["aliases"]):
            owned.setdefault(name.lower(), qid)
    for term in [t for t, _ in terms]:
        owned.setdefault(PARENTHETICAL.sub("", term).lower(), core.get(term, "?"))
    concepts = []
    for qid, c in sorted(kept.items(), key=lambda kv: int(kv[0][1:])):
        seen: set[str] = set()
        aliases: list[list[str]] = []
        for text, origin in ([(c["label"], "label"), (c["title"] or c["label"], "label")]
                             + [(a, "wikidata_alias") for a in c["aliases"]]
                             + [(r, "wikipedia_redirect") for r in rd.get(c["title"], [])
                                if owned.get(PARENTHETICAL.sub("", r).lower(), qid) == qid]):
            alias = clean_alias(text)
            if alias and alias.lower() not in seen:
                seen.add(alias.lower())
                aliases.append([alias, origin])
        concepts.append({"id": qid, "label": c["label"], "description": c["description"],
                         "wikipedia_title": c["title"], "core": c["core"], "aliases": aliases})

    payload = {
        "version": datetime.now(UTC).strftime("%Y-%m-%d"),
        "sources": "Wikidata (CC0) labels, descriptions, aliases; English Wikipedia redirect titles",
        "concepts": concepts,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(OUT, "wt", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, separators=(",", ":"))
    n_alias = sum(len(c["aliases"]) for c in concepts)
    print(f"wrote {OUT.relative_to(ROOT)}: {len(concepts)} concepts, {n_alias} aliases, "
          f"{OUT.stat().st_size // 1024} KB; {client.requests} requests")
    if report:
        print("\nUnresolved terms:", *unresolved, sep="\n  ")
        core_by_term = {t: q for t, q in core.items()}
        print("\nCore terms and their items:")
        for term, qid in core_by_term.items():
            c = kept.get(qid)
            print(f"  {term} -> {qid} {c['label'] if c else '(dropped)'} | {(c or {}).get('description', '')[:60]}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--report", action="store_true", help="list unresolved terms and each term's item")
    build(parser.parse_args().report)

"""Build the evidence for VectorScout's bundled prerequisite graph from Wikidata and Wikipedia.

    uv run --env-file .env python scripts/build_graph.py     # writes src/vectorscout/knowledge/data/graph.json.gz
    uv run --env-file .env python scripts/build_graph.py --leads-only   # keeps links and statements, redoes leads

A maintenance tool, run by hand after scripts/build_concepts.py; the app never
runs it. It stores *evidence*, not decisions: the app scores the evidence
(knowledge/graph/scoring.py), so the scoring can change without a rebuild.
About 300 polite, serial requests: about 35 minutes without
VECTORSCOUT_CONTACT (Wikimedia allows 10 a minute then), 3 minutes with it.

For every concept in the bundled dictionary that has a Wikipedia article:

1. Wikidata statements that point at another bundled concept: subclass of,
   instance of, part of, has part, based on, uses, facet of; and the year it
   was invented or first described (inception, time of discovery).
2. Wikipedia: which bundled concepts its article links to (all links, for
   RefD), and which of those it names in its lead section.

Only Wikidata statements (CC0) and link targets are stored, never article text.
"""

from __future__ import annotations

import gzip
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_concepts import WIKIDATA, WIKIPEDIA, Client, batches  # noqa: E402

from vectorscout.knowledge.dictionary import load_seed  # noqa: E402
from vectorscout.knowledge.graph.candidates import claims_from_entity, link_targets, map_links  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "src" / "vectorscout" / "knowledge" / "data" / "graph.json.gz"
INTRO_BATCH = 20  # the extracts API returns at most 20 intros per request


def claims(client: Client, ids: list[str], known: set[str]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for group in batches(ids):
        data = client.get(WIKIDATA, {"action": "wbgetentities", "ids": "|".join(group), "props": "claims"})
        for qid, entity in data.get("entities", {}).items():
            stated, year = claims_from_entity(entity, known)
            out[qid] = {"claims": {k: list(v) for k, v in stated.items()}, "year": year}
    return out


def article_links(client: Client, titles: list[str]) -> dict[str, list[str]]:
    """Article title → titles it links to (main namespace), following continuation."""
    out: dict[str, list[str]] = {t: [] for t in titles}
    for group in batches(titles):
        params = {"action": "query", "titles": "|".join(group), "prop": "links", "plnamespace": 0,
                  "pllimit": "max"}
        while True:
            data = client.get(WIKIPEDIA, params)
            for page in data.get("query", {}).get("pages", {}).values():
                if page.get("title") in out:
                    out[page["title"]] += [link["title"] for link in page.get("links", [])]
            if "continue" not in data:
                break
            params = {**params, **data["continue"]}
        print(f"  links: {sum(len(v) for v in out.values())} so far ({client.requests} requests)")
    return out


def intros(client: Client, titles: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for group in batches(titles, INTRO_BATCH):
        data = client.get(WIKIPEDIA, {"action": "query", "titles": "|".join(group), "prop": "extracts",
                                      "exintro": 1, "explaintext": 1, "exlimit": INTRO_BATCH})
        for page in data.get("query", {}).get("pages", {}).values():
            out[page.get("title", "")] = page.get("extract", "")
    return out


def build(leads_only: bool = False) -> None:
    version, concepts = load_seed()
    by_title = {c.wikipedia_url.rsplit("/", 1)[1].replace("_", " "): c for c in concepts if c.wikipedia_url}
    known = {c.id for c in concepts}
    # Every name a link can use for a concept: its article title, label and redirects; a name shared by two
    # concepts is left out. The same names as a live build in the app (knowledge/graph/store.py).
    link_names = {c.id: [title, *(a for a, _, origin in c.aliases if origin in ("label", "wikipedia_redirect"))]
                  for title, c in by_title.items()}
    targets = link_targets(link_names)
    names = {c.id: [title, *(a for a, _, _ in c.aliases)] for title, c in by_title.items()}  # to find in a lead

    client = Client()
    if leads_only:  # reuse the stored statements and links; fetch only the lead sections again
        with gzip.open(OUT, "rt", encoding="utf-8") as fh:
            previous = {c["id"]: c for c in json.load(fh)["concepts"]}
        stated = {k: {"claims": v["claims"], "year": v["year"]} for k, v in previous.items()}
        title_of = {c.id: t for t, c in by_title.items()}
        links = {title_of[k]: [title_of[i] for i in v["links"] if i in title_of]
                 for k, v in previous.items() if k in title_of}
    else:
        print(f"{len(by_title)} articles; Wikidata statements")
        stated = claims(client, sorted(known), known)
        print("Wikipedia links")
        links = article_links(client, sorted(by_title))
    print("Wikipedia lead sections")
    lead_text = intros(client, sorted(by_title))

    out = []
    for title, c in sorted(by_title.items(), key=lambda kv: int(kv[1].id[1:])):
        linked, lead = map_links(c.id, links.get(title, []), lead_text.get(title, ""), targets, names)
        info = stated.get(c.id, {"claims": {}, "year": None})
        out.append({"id": c.id, "claims": info["claims"], "year": info["year"], "links": sorted(linked),
                    "lead": sorted(lead)})
    payload = {
        "version": datetime.now(UTC).strftime("%Y-%m-%d"),
        "seed_version": version,
        "sources": "Wikidata (CC0) statements between bundled concepts; English Wikipedia link targets",
        "concepts": out,
    }
    with gzip.open(OUT, "wt", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, separators=(",", ":"))
    n_links = sum(len(c["links"]) for c in out)
    n_lead = sum(len(c["lead"]) for c in out)
    n_claims = sum(len(v) for c in out for v in c["claims"].values())
    print(f"wrote {OUT.relative_to(ROOT)}: {len(out)} concepts, {n_claims} statements, {n_links} links "
          f"({n_lead} in leads), {sum(1 for c in out if c['year'])} dated; {OUT.stat().st_size // 1024} KB; "
          f"{client.requests} requests")


if __name__ == "__main__":
    build(leads_only="--leads-only" in sys.argv)

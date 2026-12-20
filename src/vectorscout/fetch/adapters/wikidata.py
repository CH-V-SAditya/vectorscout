"""Wikidata adapter: find the item for a concept name (docs/API_FLOW.md §5).

Two requests per name: `wbsearchentities` (labels and aliases matching the
name) and `wbgetentities` for the top hits (English label, description,
aliases, English Wikipedia title, and the instance-of / subclass-of /
part-of links used for the domain check). Results are stored for good by the
caller; a name is looked up once.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from vectorscout.fetch.adapters.base import AdapterError

API_URL = "https://www.wikidata.org/w/api.php"
HOST = "www.wikidata.org"
SEARCH_LIMIT = 5
LINK_PROPERTIES = ("P31", "P279", "P361")  # instance of, subclass of, part of


@dataclass
class WikidataItem:
    id: str
    label: str
    description: str = ""
    aliases: list[str] = field(default_factory=list)
    wikipedia_title: str | None = None
    links: set[str] = field(default_factory=set)  # items it is an instance / subclass / part of
    matched: str = ""  # the label or alias that matched the search


def search_params(name: str) -> dict[str, str | int]:
    return {"action": "wbsearchentities", "search": name, "language": "en", "uselang": "en", "type": "item",
            "limit": SEARCH_LIMIT, "format": "json"}


def entity_params(ids: list[str]) -> dict[str, str]:
    return {"action": "wbgetentities", "ids": "|".join(ids), "props": "labels|descriptions|aliases|sitelinks|claims",
            "languages": "en", "sitefilter": "enwiki", "format": "json"}


def _json(text: str) -> dict:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise AdapterError(f"Wikidata returned invalid JSON: {exc.msg}") from exc
    if "error" in data:
        raise AdapterError(f"Wikidata error: {data['error'].get('info', data['error'])}")
    return data


def parse_search(text: str) -> list[tuple[str, str]]:
    """(item ID, matched text) in Wikidata's order."""
    return [(hit["id"], hit.get("match", {}).get("text") or hit.get("label", ""))
            for hit in _json(text).get("search", []) if hit.get("id", "").startswith("Q")]


def parse_entities(text: str, matched: dict[str, str] | None = None) -> list[WikidataItem]:
    items = []
    for qid, e in _json(text).get("entities", {}).items():
        if "missing" in e or not qid.startswith("Q"):
            continue
        label = e.get("labels", {}).get("en", {}).get("value")
        if not label:
            continue
        links = set()
        for prop in LINK_PROPERTIES:
            for claim in e.get("claims", {}).get(prop, []):
                value = claim.get("mainsnak", {}).get("datavalue", {}).get("value")
                if isinstance(value, dict) and str(value.get("id", "")).startswith("Q"):
                    links.add(value["id"])
        items.append(WikidataItem(
            id=qid, label=label, description=e.get("descriptions", {}).get("en", {}).get("value", ""),
            aliases=[a["value"] for a in e.get("aliases", {}).get("en", [])],
            wikipedia_title=e.get("sitelinks", {}).get("enwiki", {}).get("title"), links=links,
            matched=(matched or {}).get(qid, ""),
        ))
    order = list(matched or {})
    items.sort(key=lambda i: order.index(i.id) if i.id in order else len(order))
    return items


def claims_params(ids: list[str]) -> dict[str, str]:
    """Statements only (for the prerequisite graph, P5)."""
    return {"action": "wbgetentities", "ids": "|".join(ids), "props": "claims", "format": "json"}


def parse_claims(text: str) -> dict[str, dict]:
    """Item ID → raw entity JSON (its `claims`)."""
    return {qid: e for qid, e in _json(text).get("entities", {}).items() if "missing" not in e}

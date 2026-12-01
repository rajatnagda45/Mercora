"""Ranking, deduplication, scoring, and reply formatting for product results.

Extracted from product_agent.py so the ranker LLM node and the pure-Python
helpers (score, dedup, format) can be read and tested in isolation.
"""

import re
from typing import List, Literal

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from app.agents.state import ProductState
from app.catalog.runtime import get_catalog
from app.core import config
from app.core.llm import call_llm
from app.core.logger import get_logger
from app.core.prompt_loader import load_prompt
from app.tools.product_tools import search_products

logger = get_logger("app.agents.product_rank")

_COLOUR_WORDS = re.compile(
    r"\b(?:black|white|silver|green|blue|red|grey|gray|gold|golden|pink|purple|rose"
    r"|beige|brown|orange|yellow|navy|teal|maroon)\b"
)


def _title_key(p: dict) -> str:
    """Normalized title for pre-ranking dedup — does NOT strip colours so the ranker sees distinct
    colour variants as candidates (keeps cassette keys stable across colour-word changes)."""
    return re.sub(r"[^a-z0-9]+", " ", (p.get("title") or p.get("name") or "").lower()).strip()


def _display_key(p: dict) -> str:
    """Normalized title for post-ranking display dedup — strips colour words so colour variants of
    the same model collapse to one card (matches the eval runner's COLOUR_WORDS check)."""
    raw = (p.get("title") or p.get("name") or "").lower()
    return re.sub(r"[^a-z0-9]+", " ", _COLOUR_WORDS.sub(" ", raw)).strip()


def _group_key(p: dict) -> str:
    """The key used to collapse colour/size variants of the same model into one card.
    Uses the DB-assigned variant_group_id when available, otherwise falls back to the
    colour-stripped display key — same logic as the eval runner's COLOUR_WORDS check."""
    return p.get("variant_group_id") or _display_key(p)


def _dedup_by_title(products: list) -> list:
    """Remove exact-title duplicates AND variant-group duplicates before the LLM ranker sees
    candidates. Keeps the first representative of each group by title order."""
    seen_title: set = set()
    seen_group: set = set()
    out = []
    for p in products:
        tk = _title_key(p)
        gk = _group_key(p)
        if tk in seen_title or gk in seen_group:
            continue
        seen_title.add(tk)
        seen_group.add(gk)
        out.append(p)
    return out


def _dedup_for_display(products: list) -> list:
    """Remove colour/size variants from reply candidates using the group key."""
    seen: set = set()
    out = []
    for p in products:
        k = _group_key(p)
        if k not in seen:
            seen.add(k)
            out.append(p)
    return out


class Ranking(BaseModel):
    """1-based indices of the listed products."""

    same_kind: List[int] = Field(default_factory=list, description="the kind of product asked for, any brand/spec")
    exact: List[int] = Field(default_factory=list, description="of those, also matching brand, features and specs")


def score(product: dict, prefs: dict) -> float:
    """Three factors: rating, how well the price uses the budget, and match on brand and features."""
    rating = (product.get("rating") or 0) / 5
    budget = prefs.get("max_price")
    if budget:
        ratio = (product.get("price") or 0) / budget
        price_fit = 0.0 if ratio > 1 else (1.0 if ratio >= 0.5 else 0.5)
    else:
        price_fit = 0.5
    text = f"{product.get('name', '')} {product.get('brand', '')} {product.get('type', '')}".lower()
    wanted = [w.lower() for w in [prefs.get("brand"), *(prefs.get("features") or [])] if w]
    match = sum(w in text for w in wanted) / len(wanted) if wanted else 0.5
    return round(0.5 * rating + 0.25 * price_fit + 0.25 * match, 3)


def rank_products(state: ProductState) -> dict:
    """LLM node: drop candidates that aren't what the shopper asked for, then order the rest."""
    from app.agents.product_agent import search_filters  # local import avoids circular dep at module load

    candidates = (state.get("search_results") or [])[:10]
    if not candidates:
        return {"ranked_products": []}
    prefs = state.get("preferences") or {}
    if config.PRODUCT_RANKER == "off":
        return {
            "ranked_products": _dedup_for_display([{**p, "llm_tier": 0, "score": score(p, prefs)} for p in candidates])[
                :5
            ]
        }
    deduped = _dedup_by_title(candidates)
    if len(deduped) == 1:
        return {
            "ranked_products": _dedup_for_display([{**deduped[0], "llm_tier": 0, "score": score(deduped[0], prefs)}])
        }
    listing = "\n".join(
        f"{i}. {p['name'][:60]} | ₹{p['price']} | {p['rating']}★ | {p.get('brand') or 'N/A'}"
        for i, p in enumerate(deduped, 1)
    )
    ranking = call_llm(
        "product",
        "rank_products",
        [
            SystemMessage(content=load_prompt("product_ranking")),
            HumanMessage(content=f'User request: "{state.get("user_message", "")}"\n\nProducts:\n{listing}'),
        ],
        schema=Ranking,
    )
    if ranking is None:
        ranking = Ranking(same_kind=list(range(1, min(5, len(deduped)) + 1)))

    exact = [i for i in ranking.exact if i in ranking.same_kind or not ranking.same_kind]
    picked, seen = [], set()
    for tier, indices in ((0, exact), (1, ranking.same_kind)):
        for i in indices:
            if 1 <= i <= len(deduped) and i not in seen:
                seen.add(i)
                picked.append({**deduped[i - 1], "llm_tier": tier, "score": score(deduped[i - 1], prefs)})
    picked.sort(key=lambda p: (p["llm_tier"], -p["score"]))
    if not picked and state.get("relaxed_filters"):
        wanted = search_filters(prefs)["product_type"]
        same_type = [p for p in deduped if wanted and p.get("type") == wanted]
        picked = [{**p, "llm_tier": 1, "score": score(p, prefs)} for p in same_type]
    return {"ranked_products": _dedup_for_display(picked)[:5]}


def order_by_score(state: ProductState) -> dict:
    """Ranking without the model, after a chip removal: the filters are the shopper's own, so every
    result already is what they asked for; order them by rating, budget fit and feature match."""
    prefs = state.get("preferences") or {}
    scored = [{**p, "llm_tier": 0, "score": score(p, prefs)} for p in (state.get("search_results") or [])[:10]]
    return {"ranked_products": _dedup_for_display(sorted(scored, key=lambda p: -p["score"]))[:5]}


def route_after_search(state: ProductState) -> Literal["rank", "score"]:
    return "score" if state.get("filter_edit") else "rank"


def route_after_rank(state: ProductState) -> Literal["recommend", "no_results"]:
    return "recommend" if state.get("ranked_products") else "no_results"


def _label(prefs: dict) -> str:
    return prefs.get("product") or (prefs.get("features") or [None])[0] or "products"


def _stocks_brand(prefs: dict) -> bool:
    """Do we sell this brand in this product type at all, ignoring every other filter?"""
    from app.agents.product_agent import search_filters

    product_type = search_filters(prefs)["product_type"]
    return bool(search_products(brand=prefs["brand"], product_type=product_type, limit=1))


def _brand_note(prefs: dict, shown: list) -> str:
    """Say plainly when the brand asked for isn't in the results."""
    brand = prefs.get("brand")
    resolved = get_catalog().resolve_brand(brand) if brand else None
    names = {brand.lower(), resolved[1].lower()} if resolved else {(brand or "").lower()}
    if not brand or any((p.get("brand") or "").lower() in names for p in shown):
        return ""
    label = _label(prefs)
    if _stocks_brand(prefs):
        return (
            f"I couldn't find {brand} {label} within your filters, so here are the closest options from other brands:\n"
        )
    return f"We don't carry {brand} {label}, so here are the closest options from other brands:\n"


def differences(prefs: dict, shown: list, relaxed: list) -> list:
    """How the shown products differ from the request, read off the products themselves, so a note
    is true by construction: a budget note only when a shown product is over it, and so on. Features
    can't be read off a product reliably, so they're named only when the search had to drop them."""
    notes = []
    budget = prefs.get("max_price")
    if budget and any((p.get("price") or 0) > budget for p in shown):
        notes.append(f"Some of these are over your ₹{budget:,} budget.")
    floor = prefs.get("min_price")
    if floor and any((p.get("price") or 0) < floor for p in shown):
        notes.append(f"Some of these cost less than ₹{floor:,}.")
    stars = prefs.get("min_rating")
    if stars and any((p.get("rating") or 0) < stars for p in shown):
        notes.append(f"Some of these are rated below {stars:g}★.")
    features = prefs.get("features") or []
    if features and ({"attributes", "keywords"} & set(relaxed)):
        notes.append(f"The details don't confirm {', '.join(features)} for these.")
    return notes


def _brand_diverse(products: list, prefs: dict) -> list:
    """When no specific brand was requested, pick the top 3 from different brands.
    Keeps the ranked order: iterate in rank order, pick the first of each brand, then append the rest.
    Does not reorder when a brand was requested (the shopper chose that brand)."""
    if prefs.get("brand") or len(products) <= 3:
        return products
    top3, rest = [], []
    seen_brands: set = set()
    for p in products:
        brand = (p.get("brand") or "").lower()
        if len(top3) < 3 and brand not in seen_brands:
            top3.append(p)
            seen_brands.add(brand)
        else:
            rest.append(p)
    return top3 + rest


def format_recommendations(state: ProductState) -> dict:
    prefs = state.get("preferences") or {}
    ranked = state.get("ranked_products") or []
    top3 = _brand_diverse(ranked[:5], prefs)[:3]
    relaxed = state.get("relaxed_filters") or []
    notes = [n for n in [_brand_note(prefs, top3).strip(), *differences(prefs, top3, relaxed)] if n]
    lines = ["\n".join(notes) + "\n" if notes else "Here's what I found:\n"]
    for i, p in enumerate(top3, 1):
        rating = f"{p['rating']:.1f}/5" if p.get("rating") is not None else "Not rated"
        lines.append(f"{i}. **{p.get('title') or p['name']}** — {p.get('brand') or 'Unknown brand'}")
        lines.append(f"   ₹{p['price']:,} · {rating}")
        lines.append("")
    shown = [{k: p.get(k) for k in ("product_id", "title", "brand", "price")} for p in top3]
    return {"final_response": "\n".join(lines), "shown_products": shown}


def respond_no_results(state: ProductState) -> dict:
    prefs = state.get("preferences") or {}
    label = _label(prefs)
    reply = f"I couldn't find any {label} matching your request."
    if prefs.get("brand") and not _stocks_brand(prefs):
        reply = f"We don't carry {prefs['brand']} {label}. " + reply
    return {"final_response": reply + " Try a different budget, brand or product."}

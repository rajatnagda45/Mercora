"""Preference schema, merge logic, and product grounding.

Extracted from product_agent.py so the LLM-extraction node and the catalog
grounding logic can be read and tested in isolation.
"""

import difflib
import re
from typing import List, Optional

from pydantic import BaseModel, Field, field_validator

from app.catalog.runtime import fold_brand, get_catalog
from app.catalog.schema import norm
from app.core import config
from app.core.logger import get_logger, get_request_id
from app.search import hybrid

logger = get_logger("app.agents.product_prefs")


class ProductSearch(BaseModel):
    """What this message changes in the shopper's search filters. Code merges it into the previous ones."""

    product: Optional[str] = Field(None, description="the product: a type or kind from the list, or the shopper's word")
    features: List[str] = Field(default_factory=list, description="features and specs asked for")
    brand: Optional[str] = None
    max_price: Optional[int] = Field(None, description="rupees")
    min_price: Optional[int] = Field(None, description="rupees")
    min_rating: Optional[float] = Field(None, description="out of 5")
    not_carried: Optional[str] = Field(None, description="what they asked for, if we don't sell that kind of thing")
    clear: List[str] = Field(
        default_factory=list, description="filters the shopper drops: features, brand, prices, rating"
    )

    @field_validator("product", "brand", "not_carried", mode="before")
    @classmethod
    def _text_or_none(cls, value):
        if not isinstance(value, str):
            return None
        text = re.split(r"[\n<]", value.strip(), maxsplit=1)[0]
        return text.strip().strip("\"'").strip() or None

    @field_validator("features", "clear", mode="before")
    @classmethod
    def _list(cls, value):
        return [k.strip() for k in value if isinstance(k, str) and k.strip()] if isinstance(value, list) else []


def search_schema():
    return ProductSearch


EMPTY_PREFERENCES = {
    "product": None,
    "features": [],
    "brand": None,
    "max_price": None,
    "min_price": None,
    "min_rating": None,
}

# Filters a shopper can drop, by name ("any brand" → clear brand). The product itself is replaced, not dropped.
FILTER_FIELDS = ("features", "brand", "max_price", "min_price", "min_rating")


def _different_product(old: Optional[str], new: str) -> bool:
    """A product of another type ("earphones" after "smartwatch") starts a new search."""
    if not old:
        return False
    catalog = get_catalog()
    (a, _), (b, _) = catalog.resolve_product(old), catalog.resolve_product(new)
    if a is not None and b is not None:
        return a.name != b.name
    return norm(old) != norm(new)


def merge_preferences(previous: dict, patch: dict) -> dict:
    """The conversation's filters, kept by code: the model only reports what the new message changes.

    A different product starts fresh (the old brand, prices and features go, unless restated); `clear`
    drops filters; new features are added to the ones already asked for.
    """
    merged = {**EMPTY_PREFERENCES, **{k: v for k, v in (previous or {}).items() if k in EMPTY_PREFERENCES}}
    product = patch.get("product")
    if product and _different_product(merged["product"], product):
        merged = dict(EMPTY_PREFERENCES)
    if product:
        merged["product"] = product
    for name in patch.get("clear") or []:
        if name in FILTER_FIELDS:
            merged[name] = [] if name == "features" else None
    for name in ("brand", "max_price", "min_price", "min_rating"):
        if patch.get(name) is not None:
            merged[name] = patch[name]
    have = list(merged["features"] or [])
    merged["features"] = have + [f for f in patch.get("features") or [] if norm(f) not in {norm(h) for h in have}]
    return merged


def active_filters(prefs: dict) -> list:
    """The filters shown as chips under the reply. Every chip but the product can be removed."""
    if prefs.get("product"):
        ptype, _ = get_catalog().resolve_product(prefs["product"])
        category = get_catalog().resolve_category(prefs["product"]) if ptype is None else None
        if category:
            chips = [{"field": "category", "label": category, "removable": False}]
        else:
            chips = [{"field": "product", "label": prefs["product"], "removable": False}]
    else:
        chips = []
    chips += [{"field": "features", "value": f, "label": f, "removable": True} for f in prefs.get("features") or []]
    if prefs.get("brand"):
        chips.append({"field": "brand", "label": prefs["brand"], "removable": True})
    if prefs.get("max_price"):
        chips.append({"field": "max_price", "label": f"under ₹{prefs['max_price']:,}", "removable": True})
    if prefs.get("min_price"):
        chips.append({"field": "min_price", "label": f"over ₹{prefs['min_price']:,}", "removable": True})
    if prefs.get("min_rating"):
        chips.append({"field": "min_rating", "label": f"{prefs['min_rating']:g}★ and up", "removable": True})
    return chips


def ground_product(patch: dict, message: str, previous: dict) -> dict:
    """Check the model's product against the words the shopper actually used; the catalog decides.

    - A first message whose product the model missed ("breville electric kettle" -> only a brand) gets
      the product the message names, including one we don't sell ("iphone 15").
    - A bare type where the message names one of its kinds ("cooking appliance" for "sandwich maker")
      keeps the kind, so the search is as specific as the shopper was.
    - A single bare word not in the catalog where the model hallucinated a different product is treated
      as not_carried: "table" → not_carried="table" even if the model said "laptop stand".
      Typos are exempt: "headfones" → "headphones" scores ≥ 0.7 similarity and is kept.
    """
    catalog = get_catalog()
    named, kind, word = catalog.product_in(message)
    if named is None:
        msg_word = message.strip().lower()
        extracted = (patch.get("product") or "").lower()
        if msg_word and " " not in msg_word and extracted and msg_word not in extracted:
            best_ratio = max(difflib.SequenceMatcher(None, msg_word, w).ratio() for w in extracted.split())
            if best_ratio < 0.7:
                return {**patch, "product": None, "not_carried": msg_word}
        return patch
    product = patch.get("product")
    if not product and not patch.get("not_carried") and not previous.get("product"):
        return {**patch, "product": word}
    ptype, pkind = catalog.resolve_product(product)
    if ptype is not None and ptype.name == named.name and kind and not pkind:
        return {**patch, "product": kind}
    return patch


def closest_in_catalog(word: Optional[str], message: str) -> Optional[dict]:
    """Before "we don't carry X" for something the catalog has no word for: is there a product that
    means the same? Only with hybrid search on; the threshold is tuned on the dev queries."""
    if config.PRODUCT_SEARCH != "hybrid":
        return None
    matches = [m for m in (hybrid.catalog_match(word), hybrid.catalog_match(message)) if m]
    best = max(matches, key=lambda m: m["similarity"], default=None)
    logger.info(f"request_id={get_request_id()} | not_carried check | {word!r} | closest={best}")
    return best if best and best["similarity"] >= config.NOT_CARRIED_MIN_SIM else None


# A budget ("under 2000", "₹1500"); order ids like ORD-2005 are not prices.
PRICE_WORDS = re.compile(
    r"\b(?:under|below|above|over|less than|more than|budget|rs\.?)\b|₹|(?<![\w-])\d{3,}\b", re.IGNORECASE
)
# Pointing at the list on screen: "the first one", "which of these", "is it waterproof".
LIST_REFERENCE = re.compile(
    r"\b(?:first|second|third|1st|2nd|3rd|these|those|them|it|its|this one|that one|which one|which of)\b",
    re.IGNORECASE,
)


def names_a_search(message: str) -> bool:
    """Is this a new or refined search rather than a question about the cards on screen?

    A brand or a budget always means a search ("what about Bajaj" shows Bajaj products, not the
    Bajaj card). Otherwise a reference to the list means a question ("battery life of the third
    one"), and a product word without one means a search ("philips air purifier").
    """
    message = message or ""
    catalog = get_catalog()
    words = re.findall(r"[a-z0-9+-]+", norm(message))
    phrases = words + [f"{a} {b}" for a, b in zip(words, words[1:])]
    if PRICE_WORDS.search(message) or any(fold_brand(p) in catalog.brands for p in phrases if len(fold_brand(p)) >= 2):
        return True
    if LIST_REFERENCE.search(message):
        return False
    return catalog.product_in(message)[0] is not None


def asks_about_shown(message: str, model_says: bool, shown) -> bool:
    """A question about the cards on screen rather than a search: the message points at the list
    with a reference word ("first one", "these", "it") and names no search. model_says is kept
    for API compatibility but ignored — the model gives false positives (e.g. "table" after mice)."""
    if not shown or names_a_search(message):
        return False
    return bool(LIST_REFERENCE.search(message or ""))

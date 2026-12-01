"""Product agent: search loop, graph nodes, and graph builder.

Preferences schema  → app/agents/product_prefs.py
Ranking/formatting  → app/agents/product_rank.py
Q&A loop            → app/agents/product_qa.py
"""

import json
from typing import Literal, Optional

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.graph import END, START, StateGraph

from app.agents.product_prefs import (  # noqa: F401 — re-exported for external callers
    EMPTY_PREFERENCES,
    FILTER_FIELDS,
    LIST_REFERENCE,
    PRICE_WORDS,
    ProductSearch,
    active_filters,
    asks_about_shown,
    closest_in_catalog,
    ground_product,
    merge_preferences,
    names_a_search,
    search_schema,
)
from app.agents.product_qa import product_qa_graph
from app.agents.product_rank import (  # noqa: F401 — re-exported for external callers
    Ranking,
    _dedup_by_title,
    _dedup_for_display,
    format_recommendations,
    order_by_score,
    rank_products,
    respond_no_results,
    route_after_rank,
    route_after_search,
    score,
)
from app.agents.state import ProductInput, ProductOutput, ProductState, SearchInput, SearchOutput, SearchState
from app.catalog.features import features_to_filters, match_attributes
from app.catalog.runtime import catalog_blurb, get_catalog
from app.core import config
from app.core.llm import call_llm
from app.core.logger import get_logger, get_request_id
from app.core.prompt_loader import load_prompt
from app.search import hybrid
from app.tools.product_tools import search_products

logger = get_logger("app.agents.product_agent")

CATALOG_BLURB = catalog_blurb()

# Keep the private alias so product_rank can import it without a cycle at module load time.
_closest_in_catalog = closest_in_catalog


def extract_preferences(state: ProductState) -> dict:
    """LLM node: previous filters + new message → what changed; code merges it into the filters."""
    previous = {k: v for k, v in (state.get("preferences") or {}).items() if k in EMPTY_PREFERENCES and v}
    message = state.get("user_message", "")
    catalog = get_catalog()
    parsed = call_llm(
        "product",
        "extract_preferences",
        [
            SystemMessage(content=load_prompt("product_extraction", types=catalog.type_lines())),
            HumanMessage(content=f"So far: {json.dumps(previous)} | Message: {message}"),
        ],
        schema=ProductSearch,
    )
    out = ground_product(parsed.model_dump() if parsed is not None else {}, message, previous)

    ptype, _ = catalog.resolve_product(out.get("product"))
    claimed, _ = catalog.resolve_product(out.get("not_carried"))
    not_carried = None
    for word, found in ((out.get("product"), ptype), (out.get("not_carried"), claimed)):
        if found is not None and not found.served:
            not_carried = {"item": word, "suggestion": found.suggestion}
            break
    if not_carried is None and out.get("not_carried") and ptype is None and claimed is None:
        not_carried = {"item": out["not_carried"], "suggestion": None}
    if claimed is not None and claimed.served and not out.get("product"):
        out["product"] = out["not_carried"]
    nothing_asked = not any(out.get(k) for k in ("product", "features", "brand")) and not previous.get("product")
    if not_carried is None and nothing_asked and not out.get("not_carried"):
        match = closest_in_catalog(None, message)
        if match is not None:
            out["product"] = match["word"]
    if not_carried is not None and not_carried["suggestion"] is None:
        match = closest_in_catalog(out.get("not_carried"), message)
        if match is not None:
            not_carried = None
            out["product"], out["not_carried"] = match["word"], None
    preferences = merge_preferences(state.get("preferences") or {}, out)
    logger.info(
        f"request_id={get_request_id()} | EXTRACTED: {json.dumps(out)} | MERGED: {json.dumps(preferences)}"
        f" | not_carried={not_carried}"
    )
    return {
        "preferences": preferences,
        "not_carried": not_carried,
        "relaxed_filters": [],
        "active_filters": [] if not_carried else active_filters(preferences),
    }


def apply_filter_edit(state: ProductState) -> dict:
    """A chip was removed: drop that filter and search again. No model call."""
    edit = state.get("filter_edit") or {}
    prefs = {**EMPTY_PREFERENCES, **(state.get("preferences") or {})}
    field = edit.get("field")
    if field == "features":
        prefs["features"] = [f for f in prefs.get("features") or [] if f != edit.get("value")]
    elif field in FILTER_FIELDS:
        prefs[field] = None
    else:
        logger.info(f"request_id={get_request_id()} | filter edit ignored | {edit}")
    return {"preferences": prefs, "not_carried": None, "relaxed_filters": [], "active_filters": active_filters(prefs)}


def route_entry(state: ProductState) -> Literal["edit", "qa", "extract"]:
    if state.get("filter_edit"):
        return "edit"
    if state.get("about_shown") and state.get("shown_products"):
        return "qa"
    return "extract"


def ask_for_preferences(state: ProductState) -> dict:
    logger.info(f"request_id={get_request_id()} | Asking for preferences")
    return {"final_response": f"What are you looking for? Here's what we carry:\n\n{CATALOG_BLURB}"}


def respond_unavailable(state: ProductState) -> dict:
    """Deterministic reply for a kind of product we don't sell. Clears preferences so the refused
    type never leaks into the next search turn."""
    info = state.get("not_carried") or {}
    item = info.get("item") or "that"
    suggestion = info.get("suggestion")
    reply = f"Sorry, we don't carry {item}."
    if suggestion:
        reply += f" Would you like to see our {suggestion} range instead?"
    else:
        reply += f" Here's what we do carry:\n\n{CATALOG_BLURB}"
    pending = (
        {
            "type": "offer",
            "search": {"product": suggestion},
            "text": f"Would you like to see our {suggestion} range instead?",
        }
        if suggestion
        else None
    )
    return {
        "final_response": reply,
        "preferences": EMPTY_PREFERENCES,
        "active_filters": [],
        "relaxed_filters": [],
        "pending_question": pending,
    }


def route_after_extraction(state: ProductState) -> Literal["search", "ask", "unavailable"]:
    if state.get("not_carried"):
        return "unavailable"
    prefs = state.get("preferences") or {}
    has_signal = any(prefs.get(k) for k in ("product", "features", "brand"))
    return "search" if has_signal else "ask"


# ── Search loop ───────────────────────────────────────────────────────────────


def _use_hybrid() -> bool:
    return config.PRODUCT_SEARCH == "hybrid" and hybrid.hybrid_available()


def search_filters(prefs: dict, message: str = "") -> dict:
    """Shopper preferences → search_products arguments, using the catalog (no model call).

    The product word picks the type (and kind); feature words that name an attribute value become
    attribute filters; anything else is matched against product names. An unknown product word is
    searched by name across every served type.
    """
    ptype, kind = get_catalog().resolve_product(prefs.get("product"))
    attributes, keywords = features_to_filters(ptype, prefs.get("features") or [])
    category = None
    if ptype is not None:
        attributes = {**match_attributes(ptype, prefs["product"]), **attributes}
        if kind:
            attributes["kind"] = kind
    elif prefs.get("product"):
        category = get_catalog().resolve_category(prefs["product"])
        if not category and not _use_hybrid():
            keywords = [prefs["product"], *keywords]
    words = [prefs.get("product") or "", *(prefs.get("features") or [])]
    if config.HYBRID_QUERY == "prefs+message":
        words.append(message)
    return {
        "query": " ".join(w for w in words if w).strip(),
        "product_type": ptype.name if ptype else None,
        "category": category,
        "attributes": attributes,
        "brand": prefs.get("brand"),
        "max_price": prefs.get("max_price"),
        "min_price": prefs.get("min_price"),
        "min_rating": prefs.get("min_rating"),
        "keywords": keywords,
    }


RELAXATION_ORDER = ["price", "brand", "attributes", "keywords"]


def plan_search(state: SearchState) -> dict:
    """Working filters for this turn. The loop loosens these, never the shopper's preferences."""
    filters = search_filters(state.get("preferences") or {}, state.get("user_message") or "")
    return {"search_filters": filters, "relaxed_filters": []}


def search(state: SearchState) -> dict:
    filters = state["search_filters"]
    if _use_hybrid():
        results = hybrid.hybrid_search(**filters, limit=10)
    else:
        results = search_products(**{k: v for k, v in filters.items() if k != "query"}, limit=10)
    logger.info(
        f"request_id={get_request_id()} | search | {filters} | found={len(results)}"
        f" | relaxed={state.get('relaxed_filters')}"
    )
    return {"search_results": results}


def next_relaxation(filters: dict, relaxed: list) -> Optional[str]:
    """The next filter to loosen: later in RELAXATION_ORDER than the last one, and actually set."""
    start = RELAXATION_ORDER.index(relaxed[-1]) + 1 if relaxed else 0
    for name in RELAXATION_ORDER[start:]:
        if filters.get("max_price" if name == "price" else name):
            return name
    return None


def found_what_was_asked(results: list, filters: dict) -> bool:
    """A search succeeded if it found the requested type. Hybrid search also returns other types
    (the type is a vote, not a gate), and those alone must not stop the loop from loosening the
    brand or price: "sony headphones under 500" would otherwise end on a Sony cable."""
    wanted = filters.get("product_type")
    return any(r.get("type") == wanted for r in results) if wanted else bool(results)


def route_after_loosen_check(state: SearchState) -> Literal["loosen", "done"]:
    if found_what_was_asked(state.get("search_results") or [], state["search_filters"]):
        return "done"
    return "loosen" if next_relaxation(state["search_filters"], state.get("relaxed_filters") or []) else "done"


def loosen(state: SearchState) -> dict:
    """Price goes up 25%; brand, attributes or keywords are dropped."""
    filters = dict(state["search_filters"])
    relaxed = state.get("relaxed_filters") or []
    name = next_relaxation(filters, relaxed)
    if name == "price":
        filters["max_price"] = int(filters["max_price"] * 1.25)
    else:
        filters[name] = {} if name == "attributes" else [] if name == "keywords" else None
    return {"search_filters": filters, "relaxed_filters": [*relaxed, name]}


def build_search_loop():
    """At most 1 + len(RELAXATION_ORDER) searches: each loosen step moves further down the order."""
    graph = StateGraph(SearchState, input_schema=SearchInput, output_schema=SearchOutput)
    graph.add_node("plan_search", plan_search)
    graph.add_node("search", search)
    graph.add_node("loosen", loosen)
    graph.set_entry_point("plan_search")
    graph.add_edge("plan_search", "search")
    graph.add_conditional_edges("search", route_after_loosen_check, {"loosen": "loosen", "done": END})
    graph.add_edge("loosen", "search")
    return graph.compile()


find_products = build_search_loop()


# ── Main product agent graph ──────────────────────────────────────────────────


def build_product_agent_graph():
    graph = StateGraph(ProductState, input_schema=ProductInput, output_schema=ProductOutput)
    graph.add_node("extract_preferences", extract_preferences)
    graph.add_node("apply_filter_edit", apply_filter_edit)
    graph.add_node("order_by_score", order_by_score)
    graph.add_node("ask_for_preferences", ask_for_preferences)
    graph.add_node("respond_unavailable", respond_unavailable)
    graph.add_node("find_products", find_products)
    graph.add_node("rank_products", rank_products)
    graph.add_node("format_recommendations", format_recommendations)
    graph.add_node("respond_no_results", respond_no_results)
    graph.add_node("answer_question", product_qa_graph)

    graph.add_conditional_edges(
        START, route_entry, {"edit": "apply_filter_edit", "qa": "answer_question", "extract": "extract_preferences"}
    )
    after_filters = {"search": "find_products", "ask": "ask_for_preferences", "unavailable": "respond_unavailable"}
    graph.add_conditional_edges("extract_preferences", route_after_extraction, after_filters)
    graph.add_conditional_edges("apply_filter_edit", route_after_extraction, after_filters)
    graph.add_conditional_edges(
        "find_products", route_after_search, {"rank": "rank_products", "score": "order_by_score"}
    )
    after_rank = {"recommend": "format_recommendations", "no_results": "respond_no_results"}
    graph.add_conditional_edges("rank_products", route_after_rank, after_rank)
    graph.add_conditional_edges("order_by_score", route_after_rank, after_rank)
    terminal = ("ask_for_preferences", "respond_unavailable", "format_recommendations", "respond_no_results")
    for node in (*terminal, "answer_question"):
        graph.add_edge(node, END)
    return graph.compile()


product_agent_graph = build_product_agent_graph()

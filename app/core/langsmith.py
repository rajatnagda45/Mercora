"""LangSmith singleton client and per-turn automated feedback."""

import threading

_LANGSMITH_CLIENT = None
_LANGSMITH_CLIENT_LOCK = threading.Lock()


def _get_langsmith_client():
    global _LANGSMITH_CLIENT
    if _LANGSMITH_CLIENT is None:
        with _LANGSMITH_CLIENT_LOCK:
            if _LANGSMITH_CLIENT is None:
                try:
                    import os
                    from langsmith import Client

                    lc_key = os.getenv("LANGCHAIN_API_KEY") or os.getenv("LANGSMITH_API_KEY")
                    if lc_key:
                        _LANGSMITH_CLIENT = Client(api_key=lc_key)
                except Exception:
                    pass
    return _LANGSMITH_CLIENT


def _submit_turn_feedback(run_id: str, user_message: str, response_text: str) -> None:
    """Submit lightweight per-turn feedback scores to LangSmith.

    Runs in a daemon thread so it never blocks the HTTP response.

    Dimensions:
      - response_quality : 1.0 if response is non-trivial and error-free, else 0.0
      - relevance        : 1.0 if agent gave a substantive reply, 0.5 if generic fallback
      - conciseness      : 1.0 if ≤ 800 chars, decays linearly above that
    """
    try:
        client = _get_langsmith_client()
        if not client or not run_id:
            return

        text = response_text.strip()
        text_lower = text.lower()

        error_phrases = ["something went wrong", "internal server error", "traceback", "http 500"]
        quality = 0.0 if len(text) < 20 or any(e in text_lower for e in error_phrases) else 1.0

        generic_fallbacks = [
            "i didn't quite understand",
            "are you looking for a product",
        ]
        relevance = 0.5 if any(f in text_lower for f in generic_fallbacks) else 1.0

        conciseness = max(0.0, min(1.0, 1.0 - (len(text) - 800) / 2200)) if len(text) > 800 else 1.0

        for key, score in [
            ("response_quality", quality),
            ("relevance", relevance),
            ("conciseness", conciseness),
        ]:
            client.create_feedback(run_id=run_id, key=key, score=round(score, 4))

    except Exception:
        pass  # feedback is non-critical

"""Lightweight sanitization applied to every user message before it enters a prompt.

Removes ASCII control characters (null bytes, BEL, DEL, etc.) and truncates messages that
exceed MAX_LENGTH. Changes are logged and counted so anomalous inputs are visible.
"""

import re

from app.core.logger import get_logger, get_request_id
from app.core.metrics import input_sanitized_total

logger = get_logger("app.core.sanitize")

MAX_LENGTH = 2000
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def sanitize_user_input(text: str) -> str:
    """Strip control characters and truncate; return the cleaned text."""
    if not isinstance(text, str):
        return ""
    cleaned = _CTRL_RE.sub("", text)
    truncated = cleaned[:MAX_LENGTH]
    if truncated != text:
        logger.warning(
            f"request_id={get_request_id()} | INPUT_SANITIZED"
            f" | original_len={len(text)} | cleaned_len={len(truncated)}"
        )
        input_sanitized_total.inc()
    return truncated

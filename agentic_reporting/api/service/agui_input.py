"""What an AG-UI request holds: the question, and the extra properties the page forwards."""

from __future__ import annotations

from typing import Any

NO_USER_MESSAGE = {"error": "bad_request", "message": "messages: send a user message."}
AGUI_MISSING = {"error": "not_set_up", "message": "AG-UI is not installed here."}


def last_user_text(inp: Any) -> str | None:
    """The question in an AG-UI ``RunAgentInput``: the text of the last user message (its text
    parts joined). None when there is no user message. Its meaning is checked by the core."""
    for m in reversed(inp.messages or []):
        if getattr(m, "role", None) != "user":
            continue
        content = getattr(m, "content", "")
        if isinstance(content, str):
            return content
        return " ".join(p.text for p in content if getattr(p, "type", None) == "text")
    return None


def forwarded_prop(inp: Any, key: str) -> Any:
    """One of the AG-UI input's ``forwardedProps``, or None."""
    props = inp.forwarded_props
    return props.get(key) if isinstance(props, dict) else None


def wants_progress(inp: Any) -> bool:
    """The page opted in to live investigation progress: ``forwardedProps.progress = "1"``."""
    return forwarded_prop(inp, "progress") in ("1", 1, True)

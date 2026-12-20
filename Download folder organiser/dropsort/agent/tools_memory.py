"""Agent tools for Sunny Phase 3 memory: remember, forget, list."""

from __future__ import annotations

import re
from typing import Any, Dict, Optional

from dropsort.agent.memory import KIND_LABELS, memory_for
from dropsort.agent.rules_nlu import AgentIntent, normalize
from dropsort.agent.tools import ToolResult, ToolSpec


TOOL_SPECS_MEMORY = {
    s.name: s
    for s in (
        ToolSpec(
            "memory_remember",
            "Save a personal fact the user asked Sunny to remember (people, folders, projects, preferences, routines).",
            {"text": {"type": "string", "description": "What to remember, e.g. 'my accountant is Priya'"}},
            ("text",),
        ),
        ToolSpec(
            "memory_forget",
            "Forget one remembered fact matching a query, or forget everything if clear_all is true.",
            {
                "query": {"type": "string", "description": "What to forget, e.g. 'accountant'"},
                "clear_all": {"type": "boolean", "description": "Forget everything"},
            },
            risky=True,
        ),
        ToolSpec("memory_list", "List what Sunny remembers about the user."),
    )
}


def parse_memory(cmd: str) -> Optional[AgentIntent]:
    """Parse remember / forget / list-memory commands. ``cmd`` is already normalized."""
    c = (cmd or "").strip()
    if not c:
        return None

    # List
    if re.match(
        r"^(?:what do you (?:remember|know)(?: about me)?|what(?: s| is)? (?:on )?your memory|"
        r"show (?:my )?memory|list (?:my )?memor(?:y|ies)|what have you (?:saved|stored|remembered)|"
        r"do you remember (?:anything|me))\??$",
        c,
    ):
        return AgentIntent("memory_list")

    # Forget everything
    if re.match(
        r"^(?:forget(?:\s+about)?\s+(?:everything|all(?: of it)?|all (?:my )?memor(?:y|ies))|"
        r"clear (?:my )?memor(?:y|ies)|wipe (?:my )?memor(?:y|ies)|reset (?:my )?memor(?:y|ies))$",
        c,
    ):
        return AgentIntent("memory_forget", args={"clear_all": True, "query": ""})

    # "forget it / that / this" alone = cancel / never mind (handled by small_talk), not memory
    if re.match(r"^forget(?:\s+about)?\s+(?:it|that|this)$", c):
        return None

    # Forget specific ("forget my accountant", "forget about the Acme project")
    m = re.match(
        r"^(?:forget(?:\s+about)?|don'?t remember|do not remember|remove(?:\s+from memory)?)\s+"
        r"(?:that\s+|the\s+|my\s+)?(?P<body>.+)$",
        c,
    )
    if m:
        body = m.group("body").strip()
        if body in ("it", "that", "this"):
            return None
        return AgentIntent("memory_forget", args={"query": body, "clear_all": False})

    # Remember a named sheet formula explicitly
    m = re.match(
        r"^(?:remember(?:\s+that)?|please remember(?:\s+that)?|save(?:\s+this)?(?:\s+formula)?(?:\s+as)?|"
        r"teach(?:\s+me)?(?:\s+that)?)\s+"
        r"(?:the\s+)?(?:formula\s+)?(?:called\s+|named\s+)?(?P<name>[\w][\w\s\-']{0,40}?)\s+"
        r"(?:is|means|equals|=|:)\s+(?P<body>.+)$",
        c,
    )
    if m and re.search(
        r"\b(?:minus|plus|times|divided by|subtract|add|multiply|divide|-|\+|\*|/)\b",
        m.group("body"),
        re.I,
    ):
        name = m.group("name").strip()
        body = m.group("body").strip()
        return AgentIntent("memory_remember", args={"text": f"{name} is {body}"})

    # Remember
    m = re.match(
        r"^(?:remember(?:\s+that)?|please remember(?:\s+that)?|note that|keep in mind(?:\s+that)?|"
        r"don'?t forget(?:\s+that)?|save (?:this|that)(?:\s+fact)?)\s+(?P<body>.+)$",
        c,
    )
    if m:
        return AgentIntent("memory_remember", args={"text": m.group("body").strip()})

    # "my accountant is Priya" as soft remember only when clearly a definition — handled via remember phrasing
    return None


def run_memory_remember(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    text = str((intent.args or {}).get("text") or intent.query or "").strip()
    if not text:
        return ToolResult("What should I remember?", ok=False, suggestions=[("Examples", "help")])
    store = memory_for(host)
    item, err = store.remember_text(text, source="explicit")
    if err or item is None:
        return ToolResult(err or "Couldn't save that.", ok=False)

    def _undo() -> str:
        store.forget_id(item.id)
        return f"Forgot “{item.label}”."

    kind = KIND_LABELS.get(item.kind, item.kind)
    session._last_memory_id = item.id  # type: ignore[attr-defined]
    return ToolResult(
        f"Got it — saved under {kind}.\n“{item.label}”",
        undo=_undo,
        suggestions=[("What do you remember?", "what do you remember"), ("Undo", "undo that")],
    )


def run_memory_forget(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    store = memory_for(host)
    args = intent.args or {}
    if args.get("clear_all"):
        gone = store.forget_all()
        if not gone:
            return ToolResult("There's nothing saved to forget.")

        def _undo_all() -> str:
            n = store.undo_forget_all()
            return f"Restored {n} memor{'y' if n == 1 else 'ies'}."

        return ToolResult(
            f"Forgot everything ({len(gone)}). Say “undo that” if that was a mistake.",
            undo=_undo_all,
            suggestions=[("Undo", "undo that")],
        )

    if args.get("last"):
        mid = getattr(session, "_last_memory_id", None)
        if mid:
            item = store.forget_id(int(mid))
            if item:

                def _undo_one() -> str:
                    store.restore(item.id)
                    return f"Restored “{item.label}”."

                return ToolResult(f"Forgot “{item.label}”.", undo=_undo_one, suggestions=[("Undo", "undo that")])
        return ToolResult("I'm not sure which memory you mean. Say “forget my accountant” or “what do you remember”.", ok=False)

    query = str(args.get("query") or "").strip()
    if not query:
        return ToolResult("What should I forget? For example: “forget my accountant”.", ok=False)

    forgotten = store.forget_query(query)
    if not forgotten:
        return ToolResult(f"I couldn't find a memory matching “{query}”.", ok=False)

    ids = [m.id for m in forgotten]

    def _undo_many() -> str:
        for i in ids:
            store.restore(i)
        return f"Restored {len(ids)} memor{'y' if len(ids) == 1 else 'ies'}."

    if len(forgotten) == 1:
        return ToolResult(
            f"Forgot “{forgotten[0].label}”.",
            undo=_undo_many,
            suggestions=[("Undo", "undo that"), ("What do you remember?", "what do you remember")],
        )
    lines = "\n".join(f"  • {m.label}" for m in forgotten[:8])
    return ToolResult(
        f"Forgot {len(forgotten)} memories:\n{lines}",
        undo=_undo_many,
        suggestions=[("Undo", "undo that")],
    )


def run_memory_list(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    store = memory_for(host)
    return ToolResult(
        store.format_list(),
        suggestions=[("Forget everything", "forget everything")] if store.list_active() else [],
    )


HANDLERS_MEMORY: Dict[str, Any] = {
    "memory_remember": run_memory_remember,
    "memory_forget": run_memory_forget,
    "memory_list": run_memory_list,
}

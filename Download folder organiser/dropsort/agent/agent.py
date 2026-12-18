"""AgentSession: the DropSort agent's brain loop.

text ──► wake/follow-up gating ──► rules NLU ──(low confidence)──► Ollama tools
     ──► confirm if risky ──► run tool ──► reply (+ remember results for "open it"/"undo that")
"""

from __future__ import annotations

import re
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable, Deque, Dict, List, Optional, Tuple

from dropsort.agent import rules_nlu
from dropsort.agent.rules_nlu import AgentIntent
from dropsort.agent.tools import (
    HANDLERS as _CORE_HANDLERS,
    ToolResult,
    always_confirm,
    is_risky,
    preview_create_rule,
    preview_move_files,
)
from dropsort.agent.tools_files import HANDLERS_FILES, PREVIEWS_FILES, remember_alias, watch_matches
from dropsort.agent.tools_folders import HANDLERS_FOLDERS

HANDLERS = {**_CORE_HANDLERS, **HANDLERS_FILES, **HANDLERS_FOLDERS}

# Steps of a multi-step request: "sort now, then tell me what you did"
_STEP_SPLIT = re.compile(r"\s*(?:,\s*)?\b(?:and then|then|after that|afterwards|and also)\b\s*,?\s*|\s*;\s*")

# Plain UI actions the agent can learn spoken phrases for
UI_COMMANDS = {"pause", "resume", "organize", "undo", "ai organize", "open"}

CONFIRM_CHIPS = [("Confirm", "yes"), ("Cancel", "no")]


@dataclass
class _Pending:
    intent: AgentIntent
    expires_at: float
    plan: List[AgentIntent] = field(default_factory=list)  # multi-step plan awaiting one "yes"


class AgentSession:
    """Stateful conversation with the DropSort agent (one per main window)."""

    def __init__(
        self,
        host: Any,
        *,
        clock: Callable[[], float] = time.monotonic,
        llm: Optional[Callable[..., Optional[AgentIntent]]] = None,
        summarizer: Optional[Callable[[str, str], Optional[str]]] = None,
        converse: Optional[Callable[..., Optional[str]]] = None,
    ) -> None:
        self.host = host
        self._clock = clock
        self._llm = llm
        self.summarizer = summarizer
        self.converse = converse
        self.watches: List[Dict[str, Any]] = []
        self._last_unknown: Optional[Tuple[float, str]] = None
        self.followup_until = 0.0  # kept for compatibility; voice needs "drop" (see listen_once_until)
        # After a bare "drop" (or the hotkey) the next utterance is for us, even without the wake word.
        self.listen_once_until = 0.0
        self.pending: Optional[_Pending] = None
        self.last_records: List[Any] = []
        self.last_paths: List[Any] = []  # files found on disk that DropSort never sorted
        self.last_query = ""
        self._undo_stack: Deque[Tuple[float, Callable[[], str]]] = deque(maxlen=5)
        self.history: Deque[Tuple[str, str]] = deque(maxlen=6)
        self.last_result: Optional[ToolResult] = None

    # ------------------------------------------------------------------ config helpers
    @property
    def _cfg(self) -> Any:
        return getattr(self.host, "config", None)

    def _followup_seconds(self) -> float:
        return float(getattr(self._cfg, "voice_followup_seconds", 8) or 0)

    def _confirm_risky(self) -> bool:
        return bool(getattr(self._cfg, "agent_confirm_risky", True))

    def categories(self) -> List[str]:
        cats: List[str] = []
        store = getattr(self.host, "store", None)
        cfg = self._cfg
        try:
            if store is not None:
                cats.extend(store.get_category_counts().keys())
        except Exception:
            pass
        if cfg is not None:
            for attr in ("custom_keyword_rules", "category_map", "categories"):
                val = getattr(cfg, attr, None)
                if isinstance(val, dict):
                    cats.extend(str(k) for k in val.keys())
            pdfs = getattr(cfg, "pdfs_folder", "")
            for sub in (getattr(cfg, "pdf_rules", {}) or {}).keys():
                cats.append(f"{pdfs}/{sub}" if pdfs else str(sub))
        seen, out = set(), []
        for c in cats:
            if c and c.lower() not in seen:
                seen.add(c.lower())
                out.append(c)
        return out

    def aliases(self) -> Dict[str, str]:
        al = getattr(self._cfg, "agent_phrase_aliases", None)
        return dict(al) if isinstance(al, dict) else {}

    # ------------------------------------------------------------------ watches ("tell me when …")
    def add_watch(self, query: str, file_type: str = "", ttl_hours: float = 24.0) -> None:
        self.watches.append({"query": query, "file_type": file_type, "until": time.time() + ttl_hours * 3600})

    def check_new_file(self, record: Any) -> Optional[str]:
        """Called for every newly sorted file; returns an announcement if a watch matched."""
        now = time.time()
        self.watches = [w for w in self.watches if w["until"] > now]
        for w in list(self.watches):
            if watch_matches(w, record):
                self.watches.remove(w)
                self.last_records = [record]
                where = f"{record.category} / {record.subcategory}" if record.subcategory else record.category
                msg = f"{record.filename}\nArrived in {where}."
                self.history.append(("(watch matched)", msg))
                return msg
        return None

    # ------------------------------------------------------------------ learning phrases from UI clicks
    def learn_from_ui(self, command: str) -> Optional[str]:
        """If the user just said something I didn't understand and then clicked a button, learn it."""
        if command not in UI_COMMANDS or self._last_unknown is None:
            return None
        ts, phrase = self._last_unknown
        self._last_unknown = None
        if self._clock() - ts > 45 or not phrase or len(phrase.split()) > 6:
            return None
        remember_alias(self.host, phrase, command)
        return f"Shortcut saved. “{phrase}” now means: {command}."

    def in_followup(self) -> bool:
        """Voice without "drop" is accepted only right after a bare "drop"/hotkey, or to answer a question."""
        now = self._clock()
        return now < self.listen_once_until or (self.pending is not None and now <= self.pending.expires_at)

    def awaiting_answer(self) -> bool:
        return self.pending is not None and self._clock() <= self.pending.expires_at

    def open_followup(self) -> None:
        """Listen for one request without the wake word (after "drop" on its own, or the hotkey)."""
        secs = max(8.0, float(self._followup_seconds() or 0))
        self.listen_once_until = self._clock() + secs

    def offer(self, intent: AgentIntent, question: str, ttl: float = 120.0) -> None:
        """Proactively ask the user something; a later "yes" runs ``intent``."""
        self.pending = _Pending(intent, self._clock() + ttl)
        self.followup_until = max(self.followup_until, self._clock() + ttl)
        self.history.append(("(agent suggestion)", question))

    def pop_agent_undo(self) -> Optional[Callable[[], str]]:
        """Most recent agent-made change, if it happened in the last 10 minutes."""
        while self._undo_stack:
            ts, fn = self._undo_stack.pop()
            if self._clock() - ts <= 600:
                return fn
        return None

    def _state_summary(self) -> str:
        h = self.host
        try:
            pending = len(h._filtered_plans(h._all_plans))
            running = bool(h.watcher.is_running)
            return f"auto-sort {'running' if running else 'paused'}, {pending} pending files"
        except Exception:
            return ""

    # ------------------------------------------------------------------ main entry
    def understand(self, raw_text: str, from_voice: bool) -> AgentIntent:
        cats = self.categories()
        al = self.aliases()
        intent = rules_nlu.parse(raw_text, require_wake_word=False, categories=cats, aliases=al)
        if from_voice:
            gated = rules_nlu.parse(raw_text, require_wake_word=True, categories=cats, aliases=al)
            if gated.action != "ignored":
                intent = gated
            elif self._clock() < self.listen_once_until:
                pass  # you said "drop" (or pressed the hotkey) and paused: this is the request
            elif self.awaiting_answer() and intent.action in ("confirm", "cancel"):
                pass  # a bare "yes" / "no" to the question DropSort just asked
            else:
                return AgentIntent("ignored", confidence=0.0)  # no "drop": not for us

        if intent.action == "unknown" and self._llm is not None:
            text = raw_text
            if intent.had_wake:
                _hw, text = rules_nlu.split_wake(rules_nlu.normalize(raw_text), anywhere=from_voice)
            llm_intent = self._llm(
                text or raw_text,
                categories=cats,
                state_summary=self._state_summary(),
                history=list(self.history),
            )
            asked_help = bool(re.search(r"\b(help|examples?|commands?|what can you do|what can i say)\b", (text or raw_text).lower()))
            if llm_intent is not None and llm_intent.action == "help" and not asked_help:
                llm_intent = None  # the model's "chit-chat" answer: let the conversational fallback reply instead
            if llm_intent is not None and llm_intent.action not in ("unknown", "ignored"):
                llm_intent.had_wake = intent.had_wake
                intent = llm_intent
        return intent

    # ------------------------------------------------------------------ never a dead end
    _FALLBACK_NOISE = re.compile(
        r"\b(?:i|we|my|our|me|you|lost|lose|need|want|looking|look|where|get|give|have|got|any|some|something|thing|"
        r"stuff|what|how|is|are|was|the|a|an|to|for|about|with|can|could|would|please|help|find|search|show|that|this|"
        r"it|its|of|on|in|at|do|does|did|just|again|there|here|still|somewhere|again|one|file|files|document)\b"
    )
    _CATALOG = (
        "find the stripe invoice", "where is the car image", "open the latest pdf", "how many files do we have",
        "how many pending files", "how many folders in downloads", "which folder is the biggest", "list my folders",
        "what did you sort today", "what did you sort this week", "sort now", "pause for 30 minutes", "resume", "undo that",
        "how much space can i free", "clear out duplicates", "zip this month's invoices", "summarize the contract",
        "what's the total on this month's invoices", "move today's screenshots to archive", "mute", "unmute", "status",
        "tell me when the bank statement arrives", "help",
    )

    def _smart_fallback(self, intent: AgentIntent, raw_text: str, phrase: str) -> Tuple[AgentIntent, ToolResult]:
        """Instead of 'not a command': search with the meaningful words, then chat (local AI), then suggest."""
        words = " ".join(self._FALLBACK_NOISE.sub(" ", rules_nlu.strip_slot_words(phrase)).split())
        ftype = rules_nlu.parse_file_type(phrase)
        for fw in rules_nlu.FILE_TYPES.get(ftype, {}).get("words", ()):  # type: ignore[union-attr]
            words = re.sub(rf"\b{re.escape(str(fw))}\b", " ", words)
        words = " ".join(words.split())
        if (words or ftype) and len(words.split()) <= 4:
            search = AgentIntent("search", query=words, args={"query": words, "file_type": ftype, "days": 0, "period_label": ""})
            res = self._execute(search, raw_text, record_history=False)
            if res.ok:
                self.last_query = words
                return search, self._finish(raw_text, res)

        if self.converse is not None:
            try:
                text = self.converse(phrase or raw_text, facts=self._facts(), history=list(self.history))
            except Exception:
                text = None
            if text:
                offer, chips = self._real_offer()
                return AgentIntent("chat", source="llm"), self._finish(
                    raw_text, ToolResult(f"{text}\n{offer}", speak=f"{text} {offer}", suggestions=chips)
                )

        import difflib

        close = difflib.get_close_matches(phrase, self._CATALOG, n=2, cutoff=0.55)
        shown = phrase if len(phrase) <= 40 else phrase[:38] + "…"
        if close:
            reply = f"I'm not sure what you mean by “{shown}”.\nDid you mean “{close[0]}”?"
            chips = [(c[:1].upper() + c[1:], c) for c in close]
            return intent, self._finish(raw_text, ToolResult(reply, speak=f"Did you mean, {close[0]}?", ok=False, suggestions=chips))
        reply = (
            f"I'm not sure how to help with “{shown}”.\n"
            "I can find, open, count, move or summarize your files, and pause or resume sorting."
        )
        return intent, self._finish(
            raw_text, ToolResult(reply, speak="Sorry, I'm not sure how to help with that.", ok=False, suggestions=[("Examples", "help")])
        )

    def _real_offer(self) -> Tuple[str, List[Tuple[str, str]]]:
        """Something DropSort can actually do right now, based on its state (never model-generated)."""
        try:
            pending = len(self.host._filtered_plans(self.host._all_plans))
        except Exception:
            pending = 0
        if pending:
            n = f"{pending} file" if pending == 1 else f"{pending} files"
            return f"Meanwhile, {n} {'is' if pending == 1 else 'are'} waiting to be sorted.", [("Sort Now", "sort now"), ("Examples", "help")]
        return "I can find, open, count or tidy up your files whenever you need.", [("This Week", "what did you sort this week"), ("Examples", "help")]

    def _facts(self) -> str:
        bits = [self._state_summary()]
        try:
            counts = self.host.store.get_category_counts()
            if counts:
                top = sorted(counts.items(), key=lambda kv: -kv[1])[:4]
                bits.append(f"{sum(counts.values())} files organized; top folders: " + ", ".join(f"{c} ({n})" for c, n in top))
        except Exception:
            pass
        return "; ".join(b for b in bits if b)

    def _split_steps(self, raw_text: str, from_voice: bool) -> Optional[List[AgentIntent]]:
        """'sort now, then tell me what you sorted' -> [organize, recent_activity] (all must be understood)."""
        norm_raw = raw_text.strip()
        if not _STEP_SPLIT.search(norm_raw.lower()):
            return None
        had_wake = False
        text = norm_raw
        if from_voice:
            had_wake, text = rules_nlu.split_wake(rules_nlu.normalize(norm_raw), anywhere=True)
            if not had_wake and not self.in_followup():
                return None
        parts = [p for p in _STEP_SPLIT.split(text.lower()) if p and p.strip()]
        if len(parts) < 2:
            return None
        cats, al = self.categories(), self.aliases()
        steps = [rules_nlu.parse(p, categories=cats, aliases=al) for p in parts]
        bad = {"unknown", "ignored", "confirm", "cancel", "activate", "teach_alias"}
        if any(s.action in bad for s in steps):
            return None
        return steps

    def _run_plan(self, steps: List[AgentIntent], raw_text: str) -> ToolResult:
        replies: List[str] = []
        speaks: List[str] = []
        ok = True
        last: Optional[ToolResult] = None
        for st in steps:
            if st.action in PREVIEWS_FILES or st.action == "move_files":
                prev = PREVIEWS_FILES.get(st.action, preview_move_files)
                _q, recs = prev(self.host, st, self)
                st.args["_records"] = recs
            res = self._execute(st, raw_text, record_history=False)
            last = res
            replies.append(res.reply)
            speaks.append(res.speak if res.speak is not None else res.reply)
            ok = ok and res.ok
            if not res.ok:
                break
        sugg = last.suggestions if last is not None else []
        return self._finish(raw_text, ToolResult("\n".join(r for r in replies if r), speak=" Then, ".join(s for s in speaks if s), ok=ok, suggestions=sugg))

    def handle(self, raw_text: str, from_voice: bool = False) -> Tuple[AgentIntent, Optional[ToolResult]]:
        """Understand and execute. Returns (intent, result); result is None when nothing ran."""
        steps = self._split_steps(raw_text, from_voice)
        if steps:
            self.listen_once_until = 0.0
            self.pending = None
            needs_yes = [s for s in steps if always_confirm(s.action) or (is_risky(s.action) and self._confirm_risky())]
            if needs_yes:
                names = "\n".join(f"{i}. {_step_label(s)[:1].upper()}{_step_label(s)[1:]}" for i, s in enumerate(steps, 1))
                question = f"Run these steps?\n{names}"
                self.pending = _Pending(AgentIntent("plan"), self._clock() + 60.0, plan=steps)
                self.followup_until = max(self.followup_until, self._clock() + 60.0)
                spoken = "Run these steps: " + ", then ".join(_step_label(s) for s in steps) + "?"
                return AgentIntent("confirm_needed", reply=question), self._finish(raw_text, ToolResult(question, speak=spoken, suggestions=CONFIRM_CHIPS))
            return AgentIntent("plan", args={"steps": [s.action for s in steps]}), self._run_plan(steps, raw_text)

        intent = self.understand(raw_text, from_voice)
        if intent.action == "ignored":
            return intent, None

        # "drop" on its own opens the mic for the next request; anything else uses it up
        if intent.action == "activate":
            self.open_followup()
        else:
            self.listen_once_until = 0.0

        # ---- confirmations
        if intent.action in ("confirm", "cancel"):
            pend = self.pending
            self.pending = None
            if pend is None or self._clock() > pend.expires_at:
                if intent.action == "cancel":
                    return intent, self._finish(raw_text, ToolResult("Cancelled.", speak=""))
                return intent, self._finish(raw_text, ToolResult("Nothing is waiting for confirmation."))
            if intent.action == "cancel":
                return intent, self._finish(raw_text, ToolResult("Cancelled. Nothing was changed."))
            if pend.plan:
                return AgentIntent("plan", args={"steps": [s.action for s in pend.plan]}), self._run_plan(pend.plan, raw_text)
            return pend.intent, self._execute(pend.intent, raw_text)

        # A new command replaces any stale question
        self.pending = None

        if intent.action == "activate":
            return intent, self._finish(raw_text, ToolResult(intent.reply or rules_nlu.ACTIVATE_REPLY, speak=""))
        if intent.action == "unknown":
            phrase = rules_nlu.normalize(raw_text)
            if intent.had_wake:
                phrase = rules_nlu.split_wake(phrase, anywhere=from_voice)[1]
            self._last_unknown = (self._clock(), phrase)
            return self._smart_fallback(intent, raw_text, phrase)

        if always_confirm(intent.action) or (is_risky(intent.action) and self._confirm_risky()):
            question = ""
            if intent.action == "move_files" or intent.action in PREVIEWS_FILES:
                prev = PREVIEWS_FILES.get(intent.action) or preview_move_files
                question, recs = prev(self.host, intent, self)
                intent.args["_records"] = recs
                if not recs:
                    return intent, self._execute(intent, raw_text)  # reports "couldn't find any…"
            elif intent.action == "create_rule":
                question = preview_create_rule(self.host, intent, self)
            if question:
                self.pending = _Pending(intent, self._clock() + 45.0)
                self.followup_until = max(self.followup_until, self._clock() + 45.0)
                return AgentIntent("confirm_needed", reply=question, args=intent.args), self._finish(
                    raw_text, ToolResult(question, speak=question, suggestions=CONFIRM_CHIPS)
                )

        return intent, self._execute(intent, raw_text)

    def _execute(self, intent: AgentIntent, raw_text: str, record_history: bool = True) -> ToolResult:
        handler = HANDLERS.get(intent.action)
        if handler is None:
            return self._finish(raw_text, ToolResult(rules_nlu.UNKNOWN_REPLY, ok=False))
        try:
            result = handler(self.host, intent, self)
        except Exception as exc:  # never let a tool crash the UI
            result = ToolResult(f"That didn't work: {exc}", ok=False)
        if result.records:
            self.last_records = list(result.records)
            self.last_paths = []
        if intent.action == "search":
            self.last_query = str((intent.args or {}).get("query") or intent.query or "")
        if result.undo is not None:
            self._undo_stack.append((self._clock(), result.undo))
        return self._finish(raw_text, result) if record_history else result

    def _finish(self, raw_text: str, result: ToolResult) -> ToolResult:
        self.history.append((raw_text, result.reply))
        self.last_result = result
        return result


def _step_label(intent: AgentIntent) -> str:
    a = intent.args or {}
    labels = {
        "organize": "sort pending files",
        "recent_activity": "tell you what I sorted",
        "space_report": "check disk space",
        "trash_duplicates": "trash duplicate copies",
        "trash_files": "trash " + str(a.get("file_type") or a.get("query") or "matching files"),
        "bundle_files": "collect " + str(a.get("query") or a.get("file_type") or "files") + (" into a zip" if a.get("zip") else ""),
        "move_files": "move files to " + str(a.get("category") or "?"),
        "pause": "pause auto-sort",
        "resume": "resume auto-sort",
        "undo": "undo the last action",
        "open_window": "open DropSort",
        "duplicates": "show duplicates",
        "pending_review": "show what needs review",
        "status": "report status",
    }
    return labels.get(intent.action, intent.action.replace("_", " "))

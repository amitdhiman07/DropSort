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
    TOOL_SPECS,
    ToolResult,
    always_confirm,
    is_risky,
    preview_create_rule,
    preview_move_files,
)
from dropsort.agent.tools_docs import HANDLERS_DOCS, PREVIEWS_DOCS, fill_slot, next_question
from dropsort.agent.tools_edit import HANDLERS_EDIT, PREVIEWS_EDIT
from dropsort.agent.tools_trash import HANDLERS_TRASH, PREVIEWS_TRASH
from dropsort.agent.tools_change import HANDLERS_CHANGE, PREVIEWS_CHANGE, change_question, resolve_target, route_change
from dropsort.agent.tools_mail import HANDLERS_MAIL
from dropsort.agent.tools_life import HANDLERS_LIFE, LIFE_DIALOG_ACTIONS, fill_life, life_question
from dropsort.agent.tools_files import HANDLERS_FILES, remember_alias, watch_matches
from dropsort.agent.tools_files import PREVIEWS_FILES as _PREVIEWS_FILES
from dropsort.agent.tools_folders import HANDLERS_FOLDERS
from dropsort.agent.tools_memory import HANDLERS_MEMORY, TOOL_SPECS_MEMORY
from dropsort.agent.tools_assistant import HANDLERS_ASSISTANT, TOOL_SPECS_ASSISTANT
from dropsort.agent.tools_launch import HANDLERS_LAUNCH, TOOL_SPECS_LAUNCH
from dropsort.agent.tools_more import HANDLERS_MORE, TOOL_SPECS_MORE
from dropsort.agent.tools_ahead import HANDLERS_AHEAD, TOOL_SPECS_AHEAD
from dropsort.agent.tools_step import HANDLERS_STEP, TOOL_SPECS_STEP
from dropsort.agent.tools_extra import HANDLERS_EXTRA, TOOL_SPECS_EXTRA
from dropsort.agent.tools_later import HANDLERS_LATER, TOOL_SPECS_LATER
from dropsort.agent.tools_think import HANDLERS_THINK, TOOL_SPECS_THINK
from dropsort.agent.tools_build import HANDLERS_BUILD, TOOL_SPECS_BUILD
from dropsort.agent.tools_batch import HANDLERS_BATCH, TOOL_SPECS_BATCH
from dropsort.agent.tools_next import HANDLERS_NEXT, TOOL_SPECS_NEXT
from dropsort.agent.tools_screen import HANDLERS_SCREEN, TOOL_SPECS_SCREEN
from dropsort.agent.tools_browse import (
    HANDLERS_BROWSE,
    BROWSERS,
    TOOL_SPECS_BROWSE,
    WEB_DIALOG_ACTIONS,
    browse_question,
    fill_browse,
    parse_followup,
    parse_topic,
    preview_browse,
)

TOOL_SPECS.update(TOOL_SPECS_MEMORY)
TOOL_SPECS.update(TOOL_SPECS_ASSISTANT)
TOOL_SPECS.update(TOOL_SPECS_LAUNCH)
TOOL_SPECS.update(TOOL_SPECS_BROWSE)
TOOL_SPECS.update(TOOL_SPECS_SCREEN)
TOOL_SPECS.update(TOOL_SPECS_MORE)
TOOL_SPECS.update(TOOL_SPECS_NEXT)
TOOL_SPECS.update(TOOL_SPECS_BATCH)
TOOL_SPECS.update(TOOL_SPECS_AHEAD)
TOOL_SPECS.update(TOOL_SPECS_STEP)
TOOL_SPECS.update(TOOL_SPECS_EXTRA)
TOOL_SPECS.update(TOOL_SPECS_LATER)
TOOL_SPECS.update(TOOL_SPECS_THINK)
TOOL_SPECS.update(TOOL_SPECS_BUILD)

def _run_improve_status(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    from dropsort.agent.improve import improve_for

    report = improve_for(host).report()
    return ToolResult(report.detail, speak=report.detail)


HANDLERS = {**_CORE_HANDLERS, **HANDLERS_FILES, **HANDLERS_FOLDERS, **HANDLERS_EDIT, **HANDLERS_DOCS, **HANDLERS_TRASH, **HANDLERS_CHANGE,
            **HANDLERS_MAIL, **HANDLERS_LIFE, **HANDLERS_MEMORY, **HANDLERS_ASSISTANT, **HANDLERS_LAUNCH, **HANDLERS_BROWSE,
            **HANDLERS_SCREEN, **HANDLERS_MORE, **HANDLERS_NEXT, **HANDLERS_BATCH, **HANDLERS_AHEAD, **HANDLERS_STEP, **HANDLERS_EXTRA, **HANDLERS_LATER, **HANDLERS_THINK, **HANDLERS_BUILD, "improve_status": _run_improve_status}
PREVIEWS_FILES = {**_PREVIEWS_FILES, **PREVIEWS_EDIT, **PREVIEWS_DOCS, **PREVIEWS_TRASH, **PREVIEWS_CHANGE}  # every edit is previewed and confirmed

# Plan steps that touch the app's windows: run on the UI thread when the plan runs in the background
PLAN_UI_TOOLS = frozenset({"pause", "resume", "organize", "ai_organize", "open_window", "hide_agent", "show_results",
                           "show_pending", "undo", "trash_files", "trash_duplicates", "rename_file", "move_files",
                           "create_rule", "mute_replies", "unmute_replies", "doc_open_editor", "duplicates", "pending_review",
                           "timer_start", "timer_status", "timer_cancel"})

# Without a wake word these never count as a follow-up: chatter, small talk, a stray "yes"
_NOT_FOLLOWUPS = frozenset({"unknown", "small_talk", "ignored", "confirm", "cancel", "activate", "chat", "help", "hide_agent"})

# Requests that interrupt a conversation instead of being taken as its answer
_DIALOG_BREAKERS = frozenset({"pause", "resume", "undo", "organize", "status", "help", "hide_agent", "create_document",
                              "open_window", "mute_replies", "unmute_replies", "stop_speaking"})

# Tools that only read the database and the disk (no Qt widgets), so they may run on a worker
# thread. "unknown" is the smart fallback: search, then a short local-AI reply.
BACKGROUND_SAFE = frozenset(
    {"unknown", "search", "count_files", "folder_info", "open_file", "ask_total", "summarize", "space_report",
     "sheet_info", "sheet_stats", "sheet_calc", "dialog_answer", "create_document", "doc_change", "doc_revise", "file_revise",
     "memory_remember", "memory_list", "memory_forget", "assistant_brief",
     "launch_thing", "close_thing", "minimize_thing", "maximize_thing", "hide_thing", "look_screen", "click_screen", "point_screen", "type_screen", "press_key", "scroll_screen", "nav_screen", "reload_screen", "tab_screen", "switch_screen", "read_screen", "edit_screen", "view_screen", "media_screen", "drag_screen", "find_page", "window_thing", "screenshot_thing", "system_thing",      "mail_check", "mail_reply", "music_thing", "page_think", "fill_form", "compare_files", "improve_status",
     "mac_next", "browser_next", "screen_next", "file_next", "alarm_set", "call_person", "spotlight_find", "learned_recall", "summary_download", "summary_note", "page_ask", "pdf_read", "image_read", "doc_read",
     "article_code", "redo_thing", "page_aloud", "desktop_thing", "calculate_thing", "ip_address", "translate_selection", "print_document", "copy_desktop", "airdrop_file",
     "window_close", "clipboard_clear", "screenshot_ahead", "window_display", "eject_disk", "keyboard_light", "folder_make", "file_copy", "downloads_today", "open_site", "browser_ahead", "mail_ahead", "messages_unread", "meeting_cancel", "article_quiz", "quiz_answer", "article_code_save", "error_explain", "currency_convert", "time_until", "password_make",
     "quit_front", "display_off", "open_launchpad", "notification_center", "hidden_files", "stopwatch", "radio_status", "cpu_users", "rename_ask", "where_file", "compress_file", "copy_documents", "downloads_yesterday", "save_image", "image_ocr", "image_rotate", "page_title", "page_html", "text_bigger", "mail_blank", "mail_delete", "message_ask", "meeting_move", "selection_note", "code_explain", "article_steps", "code_run", "days_until", "define_word", "translate_text", "coin_flip",
     "dnd_until", "battery_health", "memory_free", "macos_version", "charger_status", "mic_mute", "finder_restart", "open_spotlight", "media_bare", "video_extra", "browser_extra", "page_download", "pdf_split", "pdf_compress", "largest_file", "word_count", "file_append", "say_again", "speech_rate", "time_in", "day_of", "die_roll", "random_number", "unit_convert", "spell_word", "synonym_word", "selection_case",
     "mac_name", "mac_uptime", "memory_users", "usb_devices", "airpods_status", "display_wake", "force_quit", "log_out", "finder_window", "emoji_picker", "app_switcher", "activity_monitor", "wifi_settings", "downloads_recent", "downloads_reveal", "download_rename", "alarm_cancel", "pomodoro", "text_smaller", "speak_selection", "music_extra", "browser_later", "record_stop", "dictation_start", "image_edit", "pdf_merge_these", "pdf_lock", "mail_search", "mail_mark_all", "note_latest", "note_delete_last", "reminder_delete", "open_preview", "image_translate", "show_dock", "show_sunny", "count_to", "open_place", "date_ask", "meeting_cancel_next", "mail_forward", "mail_flag", "tip_calc", "think_task", "build_app", "open_built", "revise_built", "choose_design",
     # talking to Reminders / Calendar / Notes can take a second or two: never on the UI thread
     "reminder_add", "reminder_list", "reminder_done", "calendar_list", "calendar_free", "event_add", "note_add", "note_find"}
)
# Confirm-first tools whose *preview* is slow (local AI writes the content) but touches no UI
BACKGROUND_PREVIEW = frozenset({"create_document", "dialog_answer", "doc_change", "doc_revise", "file_revise"})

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


@dataclass
class _Dialog:
    """A request being completed in conversation: which detail is being asked for."""

    intent: AgentIntent
    slot: str
    question: str
    expires_at: float


@dataclass
class _AppContext:
    """The app Sunny opened last, so "youtube" after "open chrome" is understood."""

    app: str
    browser: str = ""  # set when the app is a browser
    site: str = ""
    at: float = 0.0
    searched: bool = False  # a search is already open there


class AgentSession:
    APP_CONTEXT_SECONDS = 300.0  # how long "drop youtube" still means "in the Chrome you opened"
    TOPIC_SECONDS = 12.0  # how long a bare topic ("ufc") is accepted, once, after opening a site like YouTube
    APP_FOLLOWUP_SECONDS = 25.0  # how long a bare "youtube" (no wake word) is accepted after opening something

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
        # Right after Sunny answers, a follow-up *request* ("edit it", "add React") needs no wake word.
        self.conversation_until = 0.0
        self.app_context: Optional[_AppContext] = None
        self.app_followup_until = 0.0
        self.topic_until = 0.0
        self._speech_began = 0.0  # when the sentence now being spoken started (0 = nobody is talking)
        self.dialog: Optional[_Dialog] = None
        self.pending: Optional[_Pending] = None
        self.last_records: List[Any] = []
        self.last_paths: List[Any] = []  # files found on disk that DropSort never sorted
        self.last_screen: Optional[dict] = None
        self.design_ask: Optional[dict] = None
        self.last_query = ""
        self._undo_stack: Deque[Tuple[float, Callable[[], str]]] = deque(maxlen=5)
        self.history: Deque[Tuple[str, str]] = deque(maxlen=16)
        self.last_result: Optional[ToolResult] = None
        self.last_summary: Optional[dict] = None
        self.last_article: Optional[dict] = None
        self._last_fail: Optional[Tuple[float, str, str]] = None
        self._correction_of = ""
        self._last_outcome_id = 0
        self._last_typed: Optional[Tuple[float, str, str]] = None
        self._last_scroll = ""
        self._outcome_fresh = False
        self._awaiting_fix = False
        self._load_chat_history()

    def _load_chat_history(self) -> None:
        """Warm the in-memory transcript from the local chat log (stays on this Mac)."""
        try:
            from dropsort.agent.memory import memory_for

            for user, assistant in memory_for(self.host).recent_chat(limit=16):
                if user or assistant:
                    self.history.append((user, assistant))
        except Exception:
            pass

    def _persist_chat(self, user: str, assistant: str) -> None:
        try:
            from dropsort.agent.memory import memory_for

            store = memory_for(self.host)
            if user:
                store.append_chat("user", user)
            if assistant:
                store.append_chat("assistant", assistant)
        except Exception:
            pass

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
        now, heard = self._clock(), self._heard_at()
        return (heard < self.listen_once_until or heard < self.conversation_until
                or (self.pending is not None and now <= self.pending.expires_at) or self.in_dialog())

    def note_speech(self, text: str) -> None:
        """Live caption: remember when a sentence began, so one started in time isn't cut off by the clock."""
        if not text:
            self._speech_began = 0.0
        elif not self._speech_began or self._clock() - self._speech_began > 15.0:
            self._speech_began = self._clock()

    def _heard_at(self) -> float:
        """When the current sentence started (now, if unknown or too long ago to trust)."""
        now = self._clock()
        return self._speech_began if self._speech_began and now - self._speech_began <= 15.0 else now

    def in_app_followup(self) -> bool:
        """Just opened an app or site: a bare "youtube" / "slack" carries on without the wake word."""
        return self._heard_at() < self.app_followup_until

    def _app_followup(self, raw_text: str, from_voice: bool) -> Optional[AgentIntent]:
        ctx = self.app_context
        if ctx is None or self._clock() - ctx.at > self.APP_CONTEXT_SECONDS:
            return None
        norm = rules_nlu.normalize(raw_text)
        had_wake, cmd = rules_nlu.split_wake(norm, anywhere=from_voice)
        if from_voice and not (had_wake or self.in_followup() or self.in_app_followup()):
            return None
        if not cmd:
            return None
        said = rules_nlu.normalize(cmd)
        opened = {rules_nlu.normalize(name) for name in (ctx.app, ctx.browser) if name}
        if "google chrome" in opened or "chrome" in opened:
            opened.update({"chrome", "google chrome"})
        if said in opened:
            return AgentIntent("ignored", confidence=0.0, had_wake=had_wake)
        intent = parse_followup(cmd, ctx.browser, ctx.site)
        if intent is None and ctx.site:
            # Without the wake word only one bare topic is taken, soon after the site opened, so people
            # talking nearby can't set off one search after another.
            strict = from_voice and not had_wake
            if not strict or self._heard_at() < self.topic_until:
                intent = parse_topic(cmd, ctx.browser, ctx.site, strict)
        if intent is not None and intent.args.get("query"):
            known = rules_nlu.parse(cmd, categories=self.categories(), aliases=self.aliases())
            watching = known.action == "resume" and re.search(r"\bwatch\s+\w", cmd)  # "watch ufc" isn't "watch my folder"
            if known.action not in ("unknown", "search", "open_file", "browse_web") and not watching:
                return None  # "status", "show me everything": DropSort's own commands win
            intent.args["query"] = rules_nlu.restore_case(raw_text, str(intent.args["query"]))
        if intent is not None:
            intent.had_wake = had_wake
        return intent

    def _remember_app(self, intent: AgentIntent) -> None:
        a = intent.args or {}
        if intent.action == "browse_web":
            browser = str(a.get("browser") or "Google Chrome")
            self.app_context = _AppContext(browser, browser, str(a.get("site") or "youtube"), self._clock(), bool(a.get("query")))
        elif intent.action == "launch_thing" and a.get("kind") in ("app", "apps"):
            apps = [str(t) for t in (a.get("targets") or [a.get("target")]) if t]
            browser = next((x for x in apps if x in BROWSERS), "")
            self.app_context = _AppContext(browser or (apps[-1] if apps else ""), browser, "", self._clock())
        elif intent.action == "close_thing" and self.app_context is not None:
            if self.app_context.app in (a.get("targets") or [a.get("target")]):
                self.app_context = None
                self.app_followup_until = 0.0

    def followups_enabled(self) -> bool:
        return bool(getattr(self._cfg, "voice_followup_enabled", True))

    def open_conversation(self, seconds: Optional[float] = None) -> None:
        """Keep the conversation open briefly after an answer (called when Sunny has finished speaking)."""
        if self.followups_enabled():
            secs = float(seconds if seconds is not None else self._followup_seconds() or 8)
            self._speech_began = 0.0
            self.conversation_until = max(self.conversation_until, self._clock() + secs)
            ctx = self.app_context
            if ctx is not None and self._clock() - ctx.at < 20.0:  # this answer was about opening something
                self.app_followup_until = self._clock() + self.APP_FOLLOWUP_SECONDS
                self.topic_until = self._clock() + self.TOPIC_SECONDS if ctx.site and not ctx.searched else 0.0

    def close_conversation(self) -> None:
        self.conversation_until = 0.0
        self.app_followup_until = 0.0
        self.topic_until = 0.0

    def awaiting_answer(self) -> bool:
        return self.pending is not None and self._clock() <= self.pending.expires_at

    def in_dialog(self) -> bool:
        if self.dialog is not None and self._clock() > self.dialog.expires_at:
            self.dialog = None
        return self.dialog is not None

    def open_followup(self) -> None:
        """Listen for one request without the wake word (after "drop" on its own, or the hotkey)."""
        secs = max(8.0, float(self._followup_seconds() or 0))
        self.listen_once_until = self._clock() + secs

    def offer(self, intent: AgentIntent, question: str, ttl: float = 120.0) -> None:
        """Proactively ask the user something; a later "yes" runs ``intent``."""
        self.pending = _Pending(intent, self._clock() + ttl)
        self.followup_until = max(self.followup_until, self._clock() + ttl)
        self.history.append(("(agent suggestion)", question))

    def add_undo(self, fn: Callable[[], str]) -> None:
        """Make "undo" reverse something that finished later (e.g. a document written in the background)."""
        self._undo_stack.append((self._clock(), fn))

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
    def understand(self, raw_text: str, from_voice: bool, use_llm: bool = True) -> AgentIntent:
        """Rules first (instant); with ``use_llm`` also ask local Ollama when the rules don't understand."""
        intent = self._understand_rules(raw_text, from_voice)
        if use_llm:
            intent = self.refine_with_llm(intent, raw_text, from_voice)
        if intent.action != "ignored":
            intent = self._apply_lesson(intent, raw_text)
        return intent

    def _apply_lesson(self, intent: AgentIntent, raw_text: str) -> AgentIntent:
        """Reuse a correction the user already taught, unless this is a yes, no, or wake."""
        if intent.action in ("confirm", "cancel", "activate", "improve_status"):
            return intent
        try:
            from dropsort.agent.improve import command_phrase, improve_for

            phrase = command_phrase(raw_text)
            lesson = improve_for(self.host).lesson_for(phrase)
        except Exception:
            return intent
        if lesson is None:
            return intent
        learned = AgentIntent(lesson.action, args=dict(lesson.args), had_wake=intent.had_wake, source="lesson")
        learned.args["_learned_phrase"] = phrase
        return learned

    def _correction_intent(self, raw_text: str, from_voice: bool) -> Optional[AgentIntent]:
        """After a miss, 'no, click like' is the correction, not a new unrelated request."""
        if self._last_fail is None or self._clock() - self._last_fail[0] > 90:
            return None
        from dropsort.agent.improve import correction_body

        body = correction_body(raw_text)
        if not body:
            return None
        intent = rules_nlu.parse(body, require_wake_word=False, categories=self.categories(), aliases=self.aliases())
        if intent.action in ("ignored", "confirm", "cancel"):
            return None
        intent.had_wake = from_voice
        self._correction_of = self._last_fail[1]
        return intent

    def _recent_type(self) -> bool:
        return self._last_typed is not None and self._clock() - self._last_typed[0] <= 60.0

    def _understand_rules(self, raw_text: str, from_voice: bool) -> AgentIntent:
        if self._recent_type():
            from dropsort.agent.screen_type import parse_type_correction

            fixed = parse_type_correction(raw_text, recent=True)
            if fixed is not None and from_voice:
                heard = self._heard_at()
                addressed = (
                    heard < self.listen_once_until
                    or heard < self.conversation_until
                    or self.awaiting_answer()
                    or rules_nlu.has_leading_wake(raw_text)
                )
                if not addressed:
                    fixed = None
            if fixed is not None:
                if not fixed.args.get("field") and self._last_typed is not None:
                    fixed.args["field"] = self._last_typed[2]
                fixed.had_wake = from_voice
                return fixed
        if self.awaiting_answer():
            if self.pending is not None and self.pending.intent.action == "create_document":
                from dropsort.agent.tools_docs import WATCH_RE

                said = rules_nlu.split_wake(rules_nlu.normalize(raw_text), anywhere=from_voice)[1] or rules_nlu.normalize(raw_text)
                if WATCH_RE.match(said):  # "show me", "watch it live": yes, and let me see it being written
                    return AgentIntent("confirm", args={"watch": True}, had_wake=True)
            yn = rules_nlu.yes_no(raw_text)
            if yn:  # "yeah go ahead", "not now", "hold on" answer the open question
                return AgentIntent("confirm" if yn == "yes" else "cancel", had_wake=True)
        if self.in_dialog():
            ans = self._dialog_reading(raw_text, from_voice)
            if ans is not None:
                return ans
        followup = self._app_followup(raw_text, from_voice)
        if followup is not None:
            return followup
        corrected = self._correction_intent(raw_text, from_voice)
        if corrected is not None:
            return corrected
        cats = self.categories()
        al = self.aliases()
        heard = self._heard_at()
        intent = rules_nlu.parse(raw_text, require_wake_word=False, categories=cats, aliases=al)
        if from_voice:
            gated = rules_nlu.parse(raw_text, require_wake_word=True, categories=cats, aliases=al)
            if gated.action != "ignored":
                intent = gated
            elif heard < self.listen_once_until:
                pass  # you said "drop" (or pressed the hotkey) and paused: this is the request
            elif heard < self.conversation_until and intent.action not in _NOT_FOLLOWUPS:
                pass  # a follow-up to what Sunny just did ("edit it", "add React"): real requests only
            elif self.awaiting_answer() and intent.action in ("confirm", "cancel"):
                pass  # a bare "yes" / "no" to the question DropSort just asked
            else:
                return AgentIntent("ignored", confidence=0.0)  # no "drop": not for us
        return intent

    def refine_with_llm(self, intent: AgentIntent, raw_text: str, from_voice: bool) -> AgentIntent:
        """Slow (network to local Ollama): safe to call from a worker thread; touches no UI."""
        cats = self.categories()
        if intent.action == "unknown" and rules_nlu.is_conversational(raw_text):
            return intent  # chit-chat goes straight to a conversational reply, never a file action
        if intent.action == "unknown" and self._llm is not None:
            text = raw_text
            if intent.had_wake:
                _hw, text = rules_nlu.split_wake(rules_nlu.normalize(raw_text), anywhere=from_voice)
            summary = self._state_summary()
            ctx = self.app_context
            if ctx is not None and self._clock() - ctx.at <= self.APP_CONTEXT_SECONDS:
                now_open = f"the website {ctx.site} is open in {ctx.browser}" if ctx.site else f"{ctx.app} was just opened"
                summary = f"{summary}; {now_open}" if summary else now_open
            mem = self.memory_context(text or raw_text)
            if mem:
                summary = f"{summary}\n{mem}" if summary else mem
            llm_intent = self._llm(
                text or raw_text,
                categories=cats,
                state_summary=summary,
                history=list(self.history),
            )
            asked_help = bool(re.search(r"\b(help|examples?|commands?|what can you do|what can i say)\b", (text or raw_text).lower()))
            if llm_intent is not None and llm_intent.action == "help" and not asked_help:
                llm_intent = None  # the model's "chit-chat" answer: let the conversational fallback reply instead
            if llm_intent is not None and llm_intent.action not in ("unknown", "ignored"):
                llm_intent.had_wake = intent.had_wake
                if llm_intent.action == "browse_web" and not llm_intent.args.get("browser"):
                    llm_intent.args["browser"] = (ctx.browser if ctx is not None else "") or "Google Chrome"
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
        "open chrome", "close chrome", "brief me",
    )

    def _smart_fallback(self, intent: AgentIntent, raw_text: str, phrase: str) -> Tuple[AgentIntent, ToolResult]:
        """Instead of 'not a command': search with the meaningful words, then chat (local AI), then suggest."""
        from dropsort.agent.tools_think import classify_think, looks_like_think

        ask = raw_text or phrase
        if looks_like_think(ask) or looks_like_think(phrase):
            kind = classify_think(ask) or classify_think(phrase) or "solve"
            thought = AgentIntent("think_task", args={"kind": kind, "question": ask})
            return thought, self._execute(thought, raw_text)

        if rules_nlu.is_conversational(phrase):
            words = ""  # talking to DropSort, not about files: never answer with a file
        else:
            words = " ".join(self._FALLBACK_NOISE.sub(" ", rules_nlu.strip_slot_words(phrase)).split())
        ftype = rules_nlu.parse_file_type(phrase)
        for fw in rules_nlu.FILE_TYPES.get(ftype, {}).get("words", ()):  # type: ignore[union-attr]
            words = re.sub(rf"\b{re.escape(str(fw))}\b", " ", words)
        words = " ".join(words.split())
        if (words or (ftype and not rules_nlu.is_conversational(phrase))) and len(words.split()) <= 4:
            search = AgentIntent("search", query=words, args={"query": words, "file_type": ftype, "days": 0, "period_label": ""})
            res = self._execute(search, raw_text, record_history=False)
            if res.ok:
                self.last_query = words
                finished = self._finish(raw_text, res)
                self._note_outcome(raw_text, search, finished)
                return search, finished

        if self.converse is not None:
            try:
                text = self.converse(phrase or raw_text, facts=self._facts(phrase or raw_text), history=list(self.history))
            except Exception:
                text = None
            if text:
                try:
                    from dropsort.agent.learned import learned_for
                    from dropsort.agent.llm_nlu import needs_smart_answer

                    if needs_smart_answer(phrase or raw_text):
                        learned_for(self.host).remember(phrase or raw_text, phrase or raw_text, text[:500])
                except Exception:
                    pass
                if len(text) > 160 or "\n" in text:
                    speak = " ".join(text.split())
                    if len(speak) > 180:
                        speak = speak[:177].rsplit(" ", 1)[0] + "."
                    return AgentIntent("chat", source="llm"), self._finish(
                        raw_text, ToolResult(text, speak=speak, suggestions=[("Examples", "help")])
                    )
                offer, chips = self._real_offer()
                return AgentIntent("chat", source="llm"), self._finish(
                    raw_text, ToolResult(f"{text}\n{offer}", speak=f"{text} {offer}", suggestions=chips)
                )

        if rules_nlu.is_conversational(phrase):
            offer, chips = self._real_offer()
            reply = f"I'm happiest talking about your files.\n{offer}"
            return AgentIntent("chat"), self._finish(raw_text, ToolResult(reply, suggestions=chips))

        import difflib

        close = difflib.get_close_matches(phrase, self._CATALOG, n=2, cutoff=0.55)
        shown = phrase if len(phrase) <= 40 else phrase[:38] + "…"
        if close:
            reply = f"I'm not sure what you mean by “{shown}”.\nDid you mean “{close[0]}”?"
            chips = [(c[:1].upper() + c[1:], c) for c in close]
            result = self._finish(raw_text, ToolResult(reply, speak=f"Did you mean, {close[0]}?", ok=False, suggestions=chips))
            self._note_outcome(raw_text, intent, result)
            return intent, result
        reply = (
            f"I'm not sure how to help with “{shown}”.\n"
            "I can find, open, count, move or summarize your files, and pause or resume sorting."
        )
        result = self._finish(
            raw_text, ToolResult(reply, speak="Sorry, I'm not sure how to help with that.", ok=False, suggestions=[("Examples", "help")])
        )
        self._note_outcome(raw_text, intent, result)
        return intent, result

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

    def _facts(self, question: str = "") -> str:
        bits = [self._state_summary()]
        try:
            counts = self.host.store.get_category_counts()
            if counts:
                top = sorted(counts.items(), key=lambda kv: -kv[1])[:4]
                bits.append(f"{sum(counts.values())} files organized; top folders: " + ", ".join(f"{c} ({n})" for c, n in top))
        except Exception:
            pass
        try:
            from dropsort.agent.memory import memory_for

            mem = memory_for(self.host).summary_for("", limit=5)
            if mem:
                bits.append(mem.replace("\n", " | "))
        except Exception:
            pass
        try:
            from dropsort.agent.learned import learned_for

            learned = learned_for(self.host).context_for(question)
            if learned:
                bits.append(learned.replace("\n", " | "))
        except Exception:
            pass
        return "; ".join(b for b in bits if b)

    def memory_context(self, text: str = "") -> str:
        """Short relevant memories for local AI / tool routing (local only)."""
        try:
            from dropsort.agent.memory import memory_for

            remembered = memory_for(self.host).summary_for(text, limit=6)
        except Exception:
            remembered = ""
        try:
            from dropsort.agent.learned import learned_for

            learned = learned_for(self.host).context_for(text)
        except Exception:
            learned = ""
        return "\n".join(part for part in (remembered, learned) if part)

    # ------------------------------------------------------------------ conversations
    def _dialog_reading(self, raw_text: str, from_voice: bool) -> Optional[AgentIntent]:
        """While a question is open, the next sentence is its answer, unless it's a clear new command."""
        norm = rules_nlu.normalize(raw_text)
        had_wake, text = rules_nlu.split_wake(norm, anywhere=from_voice)
        probe = rules_nlu.parse(raw_text, require_wake_word=False, categories=self.categories(), aliases=self.aliases())
        if probe.action == "cancel" or re.match(r"^(?:cancel|stop|never ?mind|forget it|abort|no thanks|quit)$", text):
            return AgentIntent("cancel", had_wake=had_wake)
        if probe.action in _DIALOG_BREAKERS and not (probe.action == "create_document" and self.dialog.slot == "purpose"):
            self.dialog = None
            return None  # a new request: let the normal rules take it
        return AgentIntent("dialog_answer", args={"text": text or raw_text.strip(), "raw": raw_text}, had_wake=True)

    def _ask_next(self, intent: AgentIntent, raw_text: str) -> Optional[Tuple[AgentIntent, ToolResult]]:
        if intent.action == "doc_change":
            q = change_question(self.host, intent.args, self)
        elif intent.action in LIFE_DIALOG_ACTIONS:
            q = life_question(intent.args, intent.action)
        elif intent.action in WEB_DIALOG_ACTIONS:
            q = browse_question(intent.args)
        else:
            q = next_question(intent.args)
        if q is None:
            return None
        slot, question, chips = q
        self.dialog = _Dialog(intent, slot, question, self._clock() + 90.0)
        chips = list(chips) + ([("Cancel", "cancel")] if not any(c[1] == "cancel" for c in chips) else [])
        return AgentIntent("question", reply=question), self._finish(raw_text, ToolResult(question, suggestions=chips))

    def _continue_dialog(self, answer: AgentIntent, raw_text: str) -> Tuple[AgentIntent, ToolResult]:
        dlg = self.dialog
        if dlg is None:
            return answer, self._finish(raw_text, ToolResult("Let's start again. What would you like to create?", ok=False))
        if dlg.intent.action in LIFE_DIALOG_ACTIONS:
            problem = fill_life(dlg.intent.args, dlg.slot, str(answer.args.get("raw") or raw_text))
        elif dlg.intent.action in WEB_DIALOG_ACTIONS:
            problem = fill_browse(dlg.intent.args, dlg.slot, str(answer.args.get("raw") or raw_text))
            if problem == "__cancel__":
                self.dialog = None
                return answer, self._finish(raw_text, ToolResult("Okay, cancelled.", speak="Cancelled."))
        elif dlg.slot == "instruction":
            said = str(answer.args.get("raw") or raw_text)
            said = re.sub(r"^\s*(?:(?:hey|ok|okay)\s+)?(?:drop|sunny)[,\s]+", "", said, flags=re.I).strip()
            dlg.intent.args["instruction"] = said
            problem = "" if said else "What should I change?"
        else:
            problem = fill_slot(dlg.intent.args, dlg.slot, str(answer.args.get("text") or ""), str(answer.args.get("raw") or raw_text))
        if problem:
            dlg.expires_at = self._clock() + 90.0
            return AgentIntent("question", reply=problem), self._finish(raw_text, ToolResult(problem, suggestions=[("Cancel", "cancel")]))
        asked = self._ask_next(dlg.intent, raw_text)
        if asked is not None:
            return asked
        self.dialog = None
        return self.handle(raw_text, intent=dlg.intent)

    def _split_steps(self, raw_text: str, from_voice: bool) -> Optional[List[AgentIntent]]:
        """'sort now, then tell me what you sorted' -> [organize, recent_activity] (all must be understood)."""
        from dropsort.agent import planner
        from dropsort.agent.tools_browse import parse_browse

        norm_raw = raw_text.strip()
        # "open chrome then youtube …" is one browse flow, not a multi-step plan
        if parse_browse(rules_nlu.normalize(norm_raw), raw=norm_raw) is not None:
            return None
        if not (_STEP_SPLIT.search(norm_raw.lower()) or planner.looks_multi_step(norm_raw)):
            return None
        had_wake = False
        text = norm_raw
        if from_voice:
            had_wake, text = rules_nlu.split_wake(rules_nlu.normalize(norm_raw), anywhere=True)
            if not had_wake and not self.in_followup():
                return None
        parts = [p for p in _STEP_SPLIT.split(text.lower()) if p and p.strip()]
        cats, al = self.categories(), self.aliases()
        if len(parts) >= 2:
            steps = [rules_nlu.parse(p, categories=cats, aliases=al) for p in parts]
            bad = {"unknown", "ignored", "confirm", "cancel", "activate", "teach_alias", "small_talk"}
            if not any(s.action in bad for s in steps):
                return steps
        if planner.looks_multi_step(text):
            return planner.rule_steps(text, cats, al)  # "find invoices and zip them"
        return None

    def _run_plan(self, steps: List[AgentIntent], raw_text: str) -> ToolResult:
        """Run a plan's steps in order. Results flow through the conversation context ("them" = the last
        step's files). Stops at the first failure; one "undo" reverses every step that changed something."""
        import threading

        from dropsort.agent.planner import step_label

        replies: List[str] = []
        speaks: List[str] = []
        ok = True
        last: Optional[ToolResult] = None
        undo_mark = len(self._undo_stack)
        on_ui = getattr(self.host, "run_on_ui", None)
        progress = getattr(self.host, "agent_progress", None)
        in_worker = threading.current_thread() is not threading.main_thread()
        done = 0
        for i, st in enumerate(steps, 1):
            label = step_label(st)
            if callable(progress) and len(steps) > 1:
                progress(f"Step {i} of {len(steps)}: {label[:1].lower() + label[1:]}…")
            if st.action == "create_document":
                st.args["_sync"] = True  # the next step needs the file: write it now, not in the background
            if st.action in PREVIEWS_FILES or st.action == "move_files":
                prev = PREVIEWS_FILES.get(st.action, preview_move_files)
                _q, recs = prev(self.host, st, self)
                st.args["_records"] = recs

            def run_step(st=st):
                return self._execute(st, raw_text, record_history=False)

            res = on_ui(run_step) if (in_worker and callable(on_ui) and st.action in PLAN_UI_TOOLS) else run_step()
            last = res
            if res.reply:
                lines = res.reply.splitlines()
                first = lines[0]
                if first.endswith(":") and len(lines) > 1:  # "3 files. Most recent:" + the file
                    first = f"{first} {lines[1]}"
                replies.append(res.reply if len(steps) == 1 else f"{i}. {first}")
            speaks.append(res.speak if res.speak is not None else res.reply)
            if not res.ok:
                ok = False
                if len(steps) > 1:
                    replies.append(f"Stopped at step {i}: {res.reply.splitlines()[0] if res.reply else label}."
                                   + (f" Steps 1–{done} are done." if done > 1 else (" Step 1 is done." if done == 1 else "")))
                break
            done += 1
        # every change the plan made, undone together by one "undo"
        new_undos = [fn for _t, fn in list(self._undo_stack)[undo_mark:]]
        if len(new_undos) > 1:
            for _ in new_undos:
                self._undo_stack.pop()

            def undo_all() -> str:
                msgs = [fn() for fn in reversed(new_undos)]
                return "Undid the whole plan.\n" + "\n".join(m.splitlines()[0] for m in msgs if m)

            self._undo_stack.append((self._clock(), undo_all))
        sugg = last.suggestions if last is not None else []
        head = "" if len(steps) == 1 else ("Done. " if ok else "")
        text = "\n".join(r for r in replies if r)
        result = self._finish(raw_text, ToolResult((head + text) if head else text, speak=" Then, ".join(s for s in speaks if s), ok=ok, suggestions=sugg))
        self._note_outcome(raw_text, AgentIntent("plan"), result)
        return result

    def _spelling_question(self, intent: AgentIntent) -> Optional[Tuple[AgentIntent, ToolResult]]:
        """'open doker' -> ask before opening, instead of guessing or failing."""
        verbs = {"launch_thing": "open", "close_thing": "close", "minimize_thing": "minimize", "maximize_thing": "maximize"}
        verb = verbs.get(intent.action)
        if verb is None:
            return None
        args = intent.args or {}
        if args.get("kind") not in (None, "", "app"):
            return None
        if args.get("targets"):
            return None
        said = str(args.get("said") or args.get("target") or "").strip()
        if not said or said.lower() in {"this", "it", "that"}:
            return None
        from dropsort.agent.tools_launch import suggest_app_names

        matches = suggest_app_names(said)
        if not matches:
            return None
        corrected = AgentIntent(intent.action, args=dict(args))
        corrected.args["target"] = matches[0]
        corrected.args["said"] = matches[0]
        corrected.args["_spelling_ok"] = True
        if len(matches) == 1:
            question = f"Did you mean {matches[0]}? I can {verb} it."
            chips = [(f"Yes, {matches[0]}", "yes"), ("No", "no")]
        else:
            question = f"Did you mean {matches[0]} or {matches[1]}?"
            chips = [(name, f"{verb} {name}") for name in matches] + [("No", "no")]
        self.pending = _Pending(corrected, self._clock() + 45.0)
        self.followup_until = max(self.followup_until, self._clock() + 45.0)
        return AgentIntent("confirm_needed", reply=question, args=corrected.args), self._finish(
            "", ToolResult(question, speak=question, suggestions=chips)
        )

    def plan_question(self, steps: List[AgentIntent]) -> Tuple[str, str]:
        from dropsort.agent.planner import step_label

        labels = [step_label(s) for s in steps]
        question = f"I'll do {len(steps)} things:\n" + "\n".join(f"{i}. {lab}" for i, lab in enumerate(labels, 1)) + "\nGo ahead?"
        spoken = f"I'll do {len(steps)} things: " + ", then ".join(lab[:1].lower() + lab[1:] for lab in labels) + ". Shall I go ahead?"
        return question, spoken

    def ai_plan(self, raw_text: str, from_voice: bool = False) -> Tuple[AgentIntent, Optional[ToolResult]]:
        """Worker-thread: let the local model plan a multi-part request, then ask before running it."""
        from dropsort.agent import planner

        text = raw_text
        if from_voice:
            had_wake, text = rules_nlu.split_wake(rules_nlu.normalize(raw_text), anywhere=True)
            if not had_wake and not self.in_followup():
                return AgentIntent("ignored", confidence=0.0), None
        steps = planner.plan_with_ai(self.host, text or raw_text, self.categories(), self._state_summary())
        if not steps:
            intent = self.understand(raw_text, from_voice)  # no plan: treat it as one request
            return self.handle(raw_text, from_voice, intent=intent)
        if len(steps) == 1:
            return self.handle(raw_text, from_voice, intent=steps[0])
        self.listen_once_until = 0.0
        self.pending = _Pending(AgentIntent("plan"), self._clock() + 90.0, plan=steps)
        question, spoken = self.plan_question(steps)
        return AgentIntent("confirm_needed", reply=question), self._finish(raw_text, ToolResult(question, speak=spoken, suggestions=CONFIRM_CHIPS))

    def is_plan(self, raw_text: str) -> bool:
        from dropsort.agent.planner import looks_multi_step
        from dropsort.agent.tools_browse import parse_browse
        from dropsort.agent.tools_launch import parse_close, parse_launch

        text = raw_text.strip()
        norm = rules_nlu.normalize(text)
        # Single-tool flows that contain "then"/"and" must not go to the AI planner
        if parse_browse(norm, raw=text) is not None:
            return False
        if parse_close(norm, raw=text) is not None:
            return False
        if parse_launch(norm, raw=text) is not None:
            return False
        return bool(_STEP_SPLIT.search(text.lower())) or looks_multi_step(text)

    def resolve_in_background(
        self, intent: AgentIntent, raw_text: str, from_voice: bool
    ) -> Tuple[AgentIntent, Optional[ToolResult]]:
        """Worker-thread half of a request: ask Ollama if needed, then run the tool if it never touches UI.

        Returns (intent, result). ``result`` is None when the tool must run on the UI thread
        (call ``handle(raw_text, from_voice, intent=intent)`` there)."""
        intent = self.refine_with_llm(intent, raw_text, from_voice)
        if intent.action in BACKGROUND_SAFE and (intent.action in BACKGROUND_PREVIEW or not (
            always_confirm(intent.action) or (is_risky(intent.action) and self._confirm_risky())
        )):
            return self.handle(raw_text, from_voice, intent=intent)
        return intent, None

    def handle(
        self, raw_text: str, from_voice: bool = False, intent: Optional[AgentIntent] = None
    ) -> Tuple[AgentIntent, Optional[ToolResult]]:
        """Understand and execute. Returns (intent, result); result is None when nothing ran.

        Pass ``intent`` when it was already understood (e.g. on a worker thread)."""
        self._outcome_fresh = False
        steps = self._split_steps(raw_text, from_voice) if intent is None else None
        if steps:
            self.listen_once_until = 0.0
            self.pending = None
            needs_yes = [s for s in steps if always_confirm(s.action) or (is_risky(s.action) and self._confirm_risky())]
            if needs_yes:
                question, spoken = self.plan_question(steps)
                self.pending = _Pending(AgentIntent("plan"), self._clock() + 90.0, plan=steps)
                self.followup_until = max(self.followup_until, self._clock() + 60.0)
                return AgentIntent("confirm_needed", reply=question), self._finish(raw_text, ToolResult(question, speak=spoken, suggestions=CONFIRM_CHIPS))
            return AgentIntent("plan", args={"steps": [s.action for s in steps]}), self._run_plan(steps, raw_text)

        if self.design_ask is None:
            from dropsort.agent.tools_build import _load_design_ask

            self.design_ask = _load_design_ask(self.host)
        if self.design_ask is not None and (intent is None or intent.action not in {"confirm", "cancel"}):
            from dropsort.agent.tools_build import design_choice

            picked = design_choice(raw_text, self.design_ask)
            if picked == "cancel":
                self.design_ask = None
                from dropsort.agent.tools_build import _clear_design_ask

                _clear_design_ask(self.host)
                return AgentIntent("cancel"), self._finish(raw_text, ToolResult("Cancelled. Nothing was changed."))
            if picked:
                ask = self.design_ask
                self.design_ask = None
                intent = AgentIntent("choose_design", args={"choice": picked, "ask": ask})
            elif picked == "":
                question = str(self.design_ask.get("question") or "Which direction should I use?")
                chips = list(self.design_ask.get("chips") or [])
                images = [str(path) for path in list(self.design_ask.get("images") or [])]
                return AgentIntent("choose_design"), self._finish(
                    raw_text,
                    ToolResult(question, speak="Which direction should I use?", suggestions=chips, images=images),
                )
        if intent is None:
            intent = self.understand(raw_text, from_voice)
        if (
            intent.action == "browser_next"
            and (intent.args or {}).get("action") == "download"
            and self.last_summary
        ):
            intent = AgentIntent("summary_download", had_wake=intent.had_wake, source=intent.source)
        if intent.action == "page_think":
            args = dict(intent.args or {})
            args.setdefault("request", raw_text)
            if (args.get("action") or "summarize") == "summarize" and not args.get("focus"):
                from dropsort.agent.tools_more import summary_focus

                focus = summary_focus(raw_text)
                if focus != "full":
                    args["focus"] = focus
            intent = AgentIntent(
                "page_think",
                args=args,
                had_wake=intent.had_wake,
                source=intent.source,
            )
        if intent.action == "ignored":
            return intent, None
        if intent.action not in {"confirm", "cancel", "confirm_needed", "choose_design"}:
            from dropsort.agent.tools_build import followup_edit

            edited = followup_edit(raw_text, self.host, self)
            if edited is not None:
                intent = edited

        # "drop" on its own opens the mic for the next request; anything else uses it up
        if intent.action == "activate":
            self.open_followup()
        else:
            self.listen_once_until = 0.0

        # ---- conversations ("What's it for?" -> answer)
        if intent.action == "dialog_answer":
            return self._continue_dialog(intent, raw_text)
        if intent.action == "cancel" and self.in_dialog():
            self.dialog = None
            return intent, self._finish(raw_text, ToolResult("Okay, cancelled. Nothing was created.", speak="Cancelled."))
        if intent.action == "create_document":
            self.dialog = None
            asked = self._ask_next(intent, raw_text)
            if asked is not None:
                return asked
            # nothing left to ask: falls through to the confirm-first preview below
        if intent.action in LIFE_DIALOG_ACTIONS or intent.action in WEB_DIALOG_ACTIONS:
            # reminders need a time; YouTube needs a video name (unless home-only)
            self.dialog = None
            asked = self._ask_next(intent, raw_text)
            if asked is not None:
                return asked
        if intent.action == "doc_change":
            # "I want to make a change in it": which file, then what to change, then the tool that does it
            self.dialog = None
            if not intent.args.get("path"):
                path, problem = resolve_target(self.host, intent.args, self)
                if path is None and str(intent.args.get("target") or "") not in ("", "it"):
                    # "edit line items": not a file name; it's about the document in front of us
                    path, _p2 = resolve_target(self.host, {"target": "it"}, self)
                if path is None:
                    return intent, self._finish(raw_text, ToolResult(problem, ok=False))
                intent.args["path"] = str(path)
            asked = self._ask_next(intent, raw_text)
            if asked is not None:
                return asked
            intent = route_change(self.host, intent.args, self, self.categories(), self.aliases())

        # ---- confirmations
        if (
            self.pending is not None
            and self.pending.intent.action == "press_key"
            and intent.action == "press_key"
            and str((intent.args or {}).get("key") or "") == "return"
        ):
            intent = AgentIntent("confirm")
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
            if intent.args.get("watch"):
                pend.intent.args["_watch"] = True
            executed, result = pend.intent, self._execute(pend.intent, raw_text)
            if executed.action == "press_key" and result.ok:
                self._last_typed = None
            return executed, result

        # A destructive click waits for yes, the same way a risky file action does.
        from dropsort.agent.tools_screen import click_needs_confirm

        if click_needs_confirm(intent):
            target = str((intent.args or {}).get("target") or "that")
            question = f"Click {target}? That can close, send, or remove something."
            self.pending = _Pending(intent, self._clock() + 45.0)
            self.followup_until = max(self.followup_until, self._clock() + 45.0)
            return AgentIntent("confirm_needed", reply=question, args=intent.args), self._finish(
                raw_text, ToolResult(question, speak=question, suggestions=CONFIRM_CHIPS)
            )

        from dropsort.agent.tools_screen import drag_needs_confirm, tab_needs_confirm

        if drag_needs_confirm(intent):
            dest = str((intent.args or {}).get("dest") or "that")
            question = f"Drag that to {dest}? That can remove or send something."
            self.pending = _Pending(intent, self._clock() + 45.0)
            self.followup_until = max(self.followup_until, self._clock() + 45.0)
            return AgentIntent("confirm_needed", reply=question, args=intent.args), self._finish(
                raw_text, ToolResult(question, speak=question, suggestions=CONFIRM_CHIPS)
            )

        from dropsort.agent.tools_more import more_needs_confirm

        more_question = more_needs_confirm(intent)
        if not more_question:
            from dropsort.agent.tools_next import next_needs_confirm

            more_question = next_needs_confirm(intent)
        if not more_question:
            from dropsort.agent.tools_batch import batch_needs_confirm

            more_question = batch_needs_confirm(intent)
        if not more_question:
            from dropsort.agent.tools_ahead import ahead_needs_confirm

            more_question = ahead_needs_confirm(intent)
        if not more_question:
            from dropsort.agent.tools_step import step_needs_confirm

            more_question = step_needs_confirm(intent)
        if not more_question:
            from dropsort.agent.tools_later import later_needs_confirm

            more_question = later_needs_confirm(intent)
        if not more_question:
            from dropsort.agent.tools_build import build_needs_confirm

            more_question = build_needs_confirm(intent)
        if intent.action == "summary_note" and not self.last_summary:
            more_question = None
        if more_question:
            self.pending = _Pending(intent, self._clock() + 45.0)
            self.followup_until = max(self.followup_until, self._clock() + 45.0)
            return AgentIntent("confirm_needed", reply=more_question, args=intent.args), self._finish(
                raw_text, ToolResult(more_question, speak=more_question, suggestions=CONFIRM_CHIPS)
            )

        if intent.action == "send_email":
            question = "Send this email?"
            self.pending = _Pending(intent, self._clock() + 45.0)
            self.followup_until = max(self.followup_until, self._clock() + 45.0)
            return AgentIntent("confirm_needed", reply=question, args=intent.args), self._finish(
                raw_text, ToolResult(question, speak=question, suggestions=CONFIRM_CHIPS)
            )

        if tab_needs_confirm(intent):
            question = "Close this tab?"
            self.pending = _Pending(intent, self._clock() + 45.0)
            self.followup_until = max(self.followup_until, self._clock() + 45.0)
            return AgentIntent("confirm_needed", reply=question, args=intent.args), self._finish(
                raw_text, ToolResult(question, speak=question, suggestions=CONFIRM_CHIPS)
            )

        from dropsort.agent.screen_type import key_needs_confirm

        if key_needs_confirm(intent):
            key = str((intent.args or {}).get("key") or "")
            if key == "delete":
                question = "Press Delete? That can remove text."
            else:
                question = "Press Enter? That can send or submit."
            self.pending = _Pending(intent, self._clock() + 45.0)
            self.followup_until = max(self.followup_until, self._clock() + 45.0)
            chips = [("Press Enter", "yes"), ("Leave it", "no")] if key == "return" else CONFIRM_CHIPS
            return AgentIntent("confirm_needed", reply=question, args=intent.args), self._finish(
                raw_text, ToolResult(question, speak=question, suggestions=chips)
            )

        spelling = self._spelling_question(intent)
        if spelling is not None:
            return spelling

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

        # "open chrome" … "youtube" … "ufc": carrying on in the browser you just opened, so no need to ask
        carry_on = intent.action == "browse_web" and bool(intent.args.get("_followup"))
        if not carry_on and (always_confirm(intent.action) or (is_risky(intent.action) and self._confirm_risky())):
            question = ""
            if intent.action == "move_files" or intent.action in PREVIEWS_FILES:
                prev = PREVIEWS_FILES.get(intent.action) or preview_move_files
                question, recs = prev(self.host, intent, self)
                intent.args["_records"] = recs
                if not recs:
                    return intent, self._execute(intent, raw_text)  # reports "couldn't find any…"
            elif intent.action == "create_rule":
                question = preview_create_rule(self.host, intent, self)
            elif intent.action == "browse_web":
                question = preview_browse(self.host, intent, self)
            if question:
                self.pending = _Pending(intent, self._clock() + 45.0)
                self.followup_until = max(self.followup_until, self._clock() + 45.0)
                return AgentIntent("confirm_needed", reply=question, args=intent.args), self._finish(
                    raw_text, ToolResult(question, speak=question, suggestions=list(intent.args.get("_chips") or CONFIRM_CHIPS))
                )

        intent, result = intent, self._execute(intent, raw_text)
        if (
            not result.ok
            and intent.action not in {"think_task", "unknown", "search"}
            and re.search(r"\b(?:don't know how|do not know how|not sure how to)\b", result.reply or "", re.I)
        ):
            from dropsort.agent.tools_think import classify_think, looks_like_think

            if looks_like_think(raw_text):
                thought = AgentIntent(
                    "think_task",
                    args={"kind": classify_think(raw_text) or "solve", "question": raw_text},
                )
                return thought, self._execute(thought, raw_text)
        if (
            intent.action == "type_screen"
            and result.ok
            and self.pending is not None
            and self.pending.intent.action == "press_key"
        ):
            # The typed text is in. The card now asks, and the chips are the answer.
            intent = AgentIntent("confirm_needed", reply=result.reply)
        return intent, result

    def _execute(self, intent: AgentIntent, raw_text: str, record_history: bool = True) -> ToolResult:
        handler = HANDLERS.get(intent.action)
        if handler is None:
            return self._finish(raw_text, ToolResult(rules_nlu.UNKNOWN_REPLY, ok=False))
        try:
            result = handler(self.host, intent, self)
        except Exception as exc:  # never let a tool crash the UI
            result = ToolResult(f"That didn't work: {exc}", ok=False)
        if intent.action == "scroll_screen" and result.ok:
            moved = str((intent.args or {}).get("direction") or "")
            if moved in {"down", "up"}:
                self._last_scroll = moved
        if intent.action == "type_screen" and result.ok:
            self._last_typed = (
                self._clock(),
                str((intent.args or {}).get("text") or ""),
                str((intent.args or {}).get("field") or ""),
            )
            question = f"{result.reply} Press Enter, or leave it?"
            self.pending = _Pending(
                AgentIntent(
                    "press_key",
                    args={
                        "key": "return",
                        "field": str((intent.args or {}).get("field") or ""),
                        "text": str((intent.args or {}).get("text") or ""),
                    },
                ),
                self._clock() + 45.0,
            )
            self.followup_until = max(self.followup_until, self._clock() + 45.0)
            result = ToolResult(
                question,
                speak=question,
                suggestions=[("Press Enter", "yes"), ("Leave it", "no")],
            )
        if result.records:
            self.last_records = list(result.records)
            self.last_paths = []
        if result.ok:
            self._remember_app(intent)
        if intent.action == "search":
            self.last_query = str((intent.args or {}).get("query") or intent.query or "")
        if result.undo is not None:
            self._undo_stack.append((self._clock(), result.undo))
        if record_history:
            finished = self._finish(raw_text, result)
            self._note_outcome(raw_text, intent, finished)
            return finished
        return result

    def _note_outcome(self, raw_text: str, intent: AgentIntent, result: ToolResult) -> None:
        """Keep a scored try, and save a correction when the next related request works."""
        if intent.action in {"improve_status", "help", "small_talk", "chat", "activate", "confirm", "cancel", "confirm_needed", "question"}:
            return
        try:
            from dropsort.agent.improve import command_phrase, improve_for, related_retry

            phrase = command_phrase(raw_text)
            if self._correction_of:
                phrase_for_lesson = self._correction_of
            else:
                phrase_for_lesson = ""
            store = improve_for(self.host)
            learned = intent.source == "lesson"
            self._last_outcome_id = store.record(phrase, intent.action, bool(result.ok), learned=learned)
            self._outcome_fresh = bool(self._last_outcome_id)
            if learned:
                store.note_lesson_result(str((intent.args or {}).get("_learned_phrase") or phrase), bool(result.ok))
            if result.ok and phrase_for_lesson and intent.action not in {"unknown", "plan"}:
                store.save_lesson(phrase_for_lesson, intent.action, intent.args)
                self._last_fail = None
            elif result.ok and self._last_fail is not None and self._clock() - self._last_fail[0] <= 90:
                failed_phrase, failed_action = self._last_fail[1], self._last_fail[2]
                same_miss = failed_action == intent.action and (
                    self._awaiting_fix or related_retry(failed_phrase, phrase)
                )
                if same_miss and failed_phrase != "scroll":
                    store.save_lesson(failed_phrase, intent.action, intent.args)
                self._last_fail = None
                self._awaiting_fix = False
            elif not result.ok:
                self._last_fail = (self._clock(), phrase_for_lesson or phrase, intent.action)
            else:
                self._last_fail = None
            self._correction_of = ""
        except Exception:
            self._correction_of = ""

    def note_feedback(self, worked: bool) -> ToolResult:
        """Thumbs up or down on the last reply. This is what tells Sunny whether she succeeded."""
        from dropsort.agent.improve import improve_for

        store = improve_for(self.host)
        rated = store.rate(self._last_outcome_id, bool(worked))
        if rated is None:
            return ToolResult("There is no reply to rate yet.", ok=False)
        try:
            from dropsort.agent.learned import learned_for

            if not worked and rated.action in {"read_screen", "page_think", "summarize", "learned_recall"}:
                learned_for(self.host).mark_last_weak()
            if not worked and rated.action in {"think_task", "code_explain", "error_explain", "page_think"}:
                learned_for(self.host).mark_matching_weak(rated.phrase)
        except Exception:
            pass
        if worked:
            self._awaiting_fix = False
            if self._last_fail is not None and self._last_fail[1] == rated.phrase:
                self._last_fail = None
            if rated.learned:
                store.note_lesson_result(rated.phrase, True)
            reply = "Thanks. I’ll count that as done."
            return ToolResult(reply, speak=reply)
        self._last_fail = (self._clock(), rated.phrase, rated.action)
        self._awaiting_fix = True
        if rated.learned:
            store.note_lesson_result(rated.phrase, False)
        reply = "Got it, that missed. What should I have done?"
        return ToolResult(reply, speak=reply, suggestions=[])

    def _finish(self, raw_text: str, result: ToolResult) -> ToolResult:
        self.history.append((raw_text, result.reply))
        self.last_result = result
        # Skip noisy system lines from durable chat
        if raw_text and not raw_text.startswith("("):
            self._persist_chat(raw_text, result.reply or "")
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

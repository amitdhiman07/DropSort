"""Sunny looks at the window in front and says what is there.

This step only sees. It does not click, type, or watch unless asked.
"""

from __future__ import annotations

import os
import re
import time
from typing import Any, List, Optional, Sequence, Tuple

from dropsort.agent.rules_nlu import AgentIntent
from dropsort.agent.screen_click import (
    PERMISSION_REPLY as CLICK_PERMISSION,
    Control,
    accessibility_trusted,
    control_label,
    destructive_target,
    list_controls,
    match_control,
    nearby_names,
    normalize_label,
    press_control,
    release_controls,
    control_checked,
)
from dropsort.agent.screen_look import describe_window, discard_capture, front_window, look_once, window_label
from dropsort.agent.tools import ToolResult, ToolSpec

TOOL_SPECS_SCREEN = {
    "look_screen": ToolSpec(
        "look_screen",
        "Look at the window in front of the user and describe what is on screen. Use this when they ask what is on their screen or what you can see.",
    ),
    "click_screen": ToolSpec(
        "click_screen",
        "Click one named button, link, or control in the window in front. Use this only when the user asks to click, press, or tap something on screen.",
        {"target": {"type": "string", "description": "Visible name of the control to click, such as Subscribe or Search"}},
        ("target",),
    ),
    "type_screen": ToolSpec(
        "type_screen",
        "Type text into a field in the window in front. Use this only when the user asks to type. Optional field is the visible name of the text box.",
        {
            "text": {"type": "string", "description": "The text to type"},
            "field": {"type": "string", "description": "Visible name of the field, such as Search"},
        },
        ("text",),
    ),
    "press_key": ToolSpec(
        "press_key",
        "Press Return, Tab, Escape, or Delete in the window in front. Use this only when the user asks to press that key.",
        {"key": {"type": "string", "description": "One of: return, tab, escape, delete"}},
        ("key",),
    ),
    "point_screen": ToolSpec(
        "point_screen",
        "Point at one named button, link, or control in the window in front, without clicking. Use this when the user asks where something is on screen, or to show, mark, or highlight it.",
        {"target": {"type": "string", "description": "Visible name of the control to point at, such as Subscribe or Like"}},
        ("target",),
    ),
    "switch_screen": ToolSpec(
        "switch_screen",
        "Bring an already open app to the front. Use this when the user asks to switch to Chrome, Safari, or another open app.",
        {"target": {"type": "string", "description": "App to bring forward, such as Chrome"}},
        ("target",),
    ),
    "tab_screen": ToolSpec(
        "tab_screen",
        "Open a new tab or close the current tab in the window in front. Use this when the user asks for a new tab or to close this tab.",
        {"action": {"type": "string", "description": "One of: new, close"}},
        ("action",),
    ),
    "reload_screen": ToolSpec(
        "reload_screen",
        "Reload the page in the window in front. Use this when the user asks to reload or refresh the page.",
    ),
    "nav_screen": ToolSpec(
        "nav_screen",
        "Go back or forward in the window in front. Use this when the user asks to go back, go forward, or return to the previous page.",
        {"direction": {"type": "string", "description": "One of: back, forward"}},
        ("direction",),
    ),
    "scroll_screen": ToolSpec(
        "scroll_screen",
        "Scroll the window in front. Use this only when the user asks to scroll, page down, page up, or go to the top or bottom.",
        {
            "direction": {"type": "string", "description": "One of: down, up, top, bottom"},
            "amount": {"type": "string", "description": "One of: step, page, edge"},
            "times": {"type": "integer", "description": "How many times to scroll, from 1 to 8"},
        },
        ("direction",),
    ),
    "read_screen": ToolSpec(
        "read_screen",
        "Read the text on the page in front. Use this when the user asks to read this page or read the page.",
    ),
    "edit_screen": ToolSpec(
        "edit_screen",
        "Select all or copy in the window in front. Use this when the user asks to select all or copy that.",
        {"action": {"type": "string", "description": "One of: select_all, copy"}},
        ("action",),
    ),
    "view_screen": ToolSpec(
        "view_screen",
        "Zoom in, zoom out, or enter or leave full screen in the window in front.",
        {"action": {"type": "string", "description": "One of: zoom_in, zoom_out, fullscreen, exit_fullscreen"}},
        ("action",),
    ),
    "media_screen": ToolSpec(
        "media_screen",
        "Play, pause, mute, or unmute the video in the window in front.",
        {"action": {"type": "string", "description": "One of: play, pause, mute, unmute"}},
        ("action",),
    ),
    "drag_screen": ToolSpec(
        "drag_screen",
        "Drag one named control onto another in the window in front.",
        {
            "source": {"type": "string", "description": "What to drag, or this for the focused item"},
            "dest": {"type": "string", "description": "Where to drop it"},
        },
        ("source", "dest"),
    ),
}

_LOOK = re.compile(
    r"^(?:"
    r"what(?: s| is)? on (?:my |the |your )?(?:screen|display)|"
    r"what on (?:my |the |your )?(?:screen|display)|"
    r"whats on (?:my |the |your )?(?:screen|display)|"
    r"what am i looking at|"
    r"what do you see(?: on (?:my |the )?screen)?|"
    r"what can you see|"
    r"see (?:my |the )?screen|"
    r"see what(?: s| is)? on (?:my |the )?screen|"
    r"see what on (?:my |the )?screen|"
    r"look at (?:my |the |this )?(?:screen|window|display)|"
    r"describe (?:my |the |this )?(?:screen|window)|"
    r"read (?:my |the )?screen|"
    r"show me (?:my |the )?screen|"
    r"what window is (?:open|in front)|"
    r"which (?:app|window) is (?:open|in front)|"
    r"what(?: s| is)? in front(?: of me)?|"
    r"what in front(?: of me)?|"
    r"what(?: s| is)? this window"
    r")$"
)


def parse_look(cmd: str) -> Optional[AgentIntent]:
    if _LOOK.match((cmd or "").strip()):
        return AgentIntent("look_screen")
    return None


_CLICK = re.compile(
    r"^(?:please\s+)?(?:click|press|tap|hit)\s+(?:on\s+)?(?:the\s+)?(.+?)(?:\s+button|\s+link|\s+tab)?$"
)


_LIKE = re.compile(
    r"^(?:please\s+)?(?P<verb>like|dislike|unlike)\s+(?:this\s+|the\s+)?(?:video|one|it)?$"
)
_UNLIKE = re.compile(
    r"\b(?:unlike|remove (?:the |this )?like|take (?:the |this )?like off)\b"
)


def parse_like(cmd: str) -> Optional[AgentIntent]:
    text = " ".join((cmd or "").strip().split())
    if not text:
        return None
    # "click on like button to unlike it" is an unlike, not a search for that whole label.
    if _UNLIKE.search(text) and not re.search(r"\bdislike\b", text):
        return AgentIntent("click_screen", args={"target": "unlike"})
    match = _LIKE.match(text)
    if not match:
        return None
    return AgentIntent("click_screen", args={"target": match.group("verb")})


_POINT = re.compile(
    r"^(?:please\s+)?(?:"
    r"(?:point (?:at|to)|hover(?: over)?|highlight|mark)\s+(?:on\s+)?(?:the\s+)?(?P<named>.+?)"
    r"|(?:show me|where is|where s|find)\s+(?:the\s+)?(?P<button>.+?)\s+(?:button|link|tab|icon|control)"
    r"|(?:show me|where is|where s)\s+(?:the\s+)?(?P<known>like|dislike|subscribe|search|share|play|pause|next|previous|back|home|menu)"
    r")(?:\s+button)?$"
)
_POINT_SKIP = re.compile(
    r"\b(?:file|files|folder|folders|invoice|invoices|pdf|download|downloads|document|screenshot|photo|image)\b"
)


def parse_point(cmd: str) -> Optional[AgentIntent]:
    match = _POINT.match(" ".join((cmd or "").strip().split()))
    if not match:
        return None
    target = match.group("named") or match.group("button") or match.group("known") or ""
    target = re.sub(r"\s+(?:button|link|tab|icon|control)$", "", target).strip(" .")
    if not target or target in {"it", "that", "this", "here", "there"} or _POINT_SKIP.search(target):
        return None
    return AgentIntent("point_screen", args={"target": target})


_NAV = re.compile(
    r"^(?:please\s+)?(?:"
    r"(?:go|navigate|move)\s+(?P<dir>back|forward)"
    r"|(?:browser|page)\s+(?P<page>back|forward)"
    r"|(?P<hist>previous page|last page|next page)"
    r")(?:\s+in\s+(?:the\s+)?(?:browser|chrome|safari|page|window))?$"
)


_RELOAD = re.compile(
    r"^(?:please\s+)?(?:reload|refresh)(?:\s+(?:the\s+)?(?:page|screen|window|tab|browser|chrome|safari))?$"
)


_SAVE_PAGE = re.compile(
    r"^(?:please\s+)?save\s+(?:this|the)\s+(?:video|page|post|article)(?:\s+(?:for later|to watch later))?$"
)


def parse_save_page(cmd: str) -> Optional[AgentIntent]:
    """'Save this video' clicks Save on the page. It is not a memory."""
    if _SAVE_PAGE.match(" ".join((cmd or "").strip().split())):
        return AgentIntent("click_screen", args={"target": "save"})
    return None


_TAB = re.compile(
    r"^(?:please\s+)?(?:"
    r"(?:open\s+)?(?:a\s+)?new tab"
    r"|(?P<close>close)\s+(?:this\s+|the\s+|current\s+)?tab"
    r"|(?P<next>next tab|tab to the right)"
    r"|(?P<prev>previous tab|last tab|tab to the left)"
    r")$"
)


_SWITCH = re.compile(
    r"^(?:please\s+)?(?:"
    r"switch to|bring|focus|go to"
    r")\s+(?:the\s+)?(?P<app>.+?)(?:\s+to the front|\s+forward)?$"
)


def parse_switch(cmd: str) -> Optional[AgentIntent]:
    text = " ".join((cmd or "").strip().split())
    match = _SWITCH.match(text)
    if not match:
        return None
    app = match.group("app").strip(" .")
    if not app or app in {"it", "that", "this", "front"}:
        return None
    # "go to youtube" and "go to downloads" are places, not a window switch.
    if text.startswith("go to ") and app.lower() in {"youtube", "downloads", "gmail", "google"}:
        return None
    return AgentIntent("switch_screen", args={"target": app})


def parse_tab(cmd: str) -> Optional[AgentIntent]:
    match = _TAB.match(" ".join((cmd or "").strip().split()))
    if not match:
        return None
    if match.group("close"):
        action = "close"
    elif match.group("next"):
        action = "next"
    elif match.group("prev"):
        action = "previous"
    else:
        action = "new"
    return AgentIntent("tab_screen", args={"action": action})


_READ = re.compile(
    r"^(?:please\s+)?(?:read|read out|read aloud)\s+(?:this|the|that)\s+(?:page|article|post|window|code|function|file)$"
)
_EDIT = re.compile(
    r"^(?:please\s+)?(?:"
    r"(?P<select>select all|select everything|select all the text)"
    r"|(?P<copy>copy(?: that| this| it| the selection| the text)?)"
    r"|(?P<paste>paste(?: that| this| it)?)"
    r"|(?P<cut>cut(?: that| this| it| the selection| the text)?)"
    r")$"
)
_VIEW = re.compile(
    r"^(?:please\s+)?(?:"
    r"(?P<zin>zoom in(?: on (?:the\s+)?(?:page|screen|window))?)"
    r"|(?P<zout>zoom out(?: on (?:the\s+)?(?:page|screen|window))?)"
    r"|(?P<full>full screen|fullscreen|enter full screen|go full screen)"
    r"|(?P<exit>exit full screen|leave full screen|exit fullscreen)"
    r")$"
)
_MEDIA = re.compile(
    r"^(?:please\s+)?(?:"
    r"(?P<pause>pause|stop)\s+(?:this\s+|the\s+)?(?:video|movie|clip)"
    r"|(?P<play>play|resume)\s+(?:this\s+|the\s+)?(?:video|movie|clip)"
    r"|(?P<mute>mute)\s+(?:this\s+|the\s+)?(?:video|movie|clip|sound)"
    r"|(?P<unmute>unmute)\s+(?:this\s+|the\s+)?(?:video|movie|clip|sound)"
    r")$"
)
_DRAG = re.compile(
    r"^(?:please\s+)?drag\s+(?:the\s+)?(?P<source>.+?)\s+(?:to|onto|into)\s+(?:the\s+)?(?P<dest>.+)$"
)


_READ_AND_SUMMARIZE = re.compile(
    r"^(?:please\s+)?read\s+(?:this|the|that)\s+(?:page|article|post|window|code|function|file)"
    r"\s+and\s+(?:give me (?:the |a |only the |only a )?summary(?: of (?:the )?(?:working|how (?:it|this) works|examples))?"
    r"|summarize(?: it| this| the article| the page)?(?:\s+and)?(?:\s+only)?(?:\s+(?:the\s+)?(?:working|how (?:it|this) works|examples))?)$"
)


def parse_read(cmd: str) -> Optional[AgentIntent]:
    text = " ".join((cmd or "").strip().split())
    if _READ_AND_SUMMARIZE.match(text):
        from dropsort.agent.tools_more import summary_focus

        focus = summary_focus(text)
        args = {"action": "summarize", "request": text}
        if focus != "full":
            args["focus"] = focus
        return AgentIntent("page_think", args=args)
    if _READ.match(text):
        return AgentIntent("read_screen")
    return None


def parse_edit(cmd: str) -> Optional[AgentIntent]:
    match = _EDIT.match(" ".join((cmd or "").strip().split()))
    if not match:
        return None
    if match.group("select"):
        action = "select_all"
    elif match.group("paste"):
        action = "paste"
    elif match.group("cut"):
        action = "cut"
    else:
        action = "copy"
    return AgentIntent("edit_screen", args={"action": action})


def parse_view(cmd: str) -> Optional[AgentIntent]:
    match = _VIEW.match(" ".join((cmd or "").strip().split()))
    if not match:
        return None
    if match.group("zin"):
        action = "zoom_in"
    elif match.group("zout"):
        action = "zoom_out"
    elif match.group("exit"):
        action = "exit_fullscreen"
    else:
        action = "fullscreen"
    return AgentIntent("view_screen", args={"action": action})


def parse_media(cmd: str) -> Optional[AgentIntent]:
    match = _MEDIA.match(" ".join((cmd or "").strip().split()))
    if not match:
        return None
    if match.group("pause"):
        action = "pause"
    elif match.group("play"):
        action = "play"
    elif match.group("unmute"):
        action = "unmute"
    else:
        action = "mute"
    return AgentIntent("media_screen", args={"action": action})


def parse_drag(cmd: str) -> Optional[AgentIntent]:
    match = _DRAG.match(" ".join((cmd or "").strip().split()))
    if not match:
        return None
    source = match.group("source").strip(" .")
    dest = match.group("dest").strip(" .")
    if not source or not dest or source in {"a", "the"}:
        return None
    return AgentIntent("drag_screen", args={"source": source, "dest": dest})


def drag_needs_confirm(intent: AgentIntent) -> bool:
    dest = str((intent.args or {}).get("dest") or "")
    return intent.action == "drag_screen" and destructive_target(dest)


def tab_needs_confirm(intent: AgentIntent) -> bool:
    return intent.action == "tab_screen" and str((intent.args or {}).get("action") or "") == "close"


def parse_reload(cmd: str) -> Optional[AgentIntent]:
    if _RELOAD.match(" ".join((cmd or "").strip().split())):
        return AgentIntent("reload_screen")
    return None


def parse_nav(cmd: str) -> Optional[AgentIntent]:
    match = _NAV.match(" ".join((cmd or "").strip().split()))
    if not match:
        return None
    word = match.group("dir") or match.group("page") or match.group("hist") or ""
    direction = "forward" if word in {"forward", "next page"} else "back"
    return AgentIntent("nav_screen", args={"direction": direction})


def parse_click(cmd: str) -> Optional[AgentIntent]:
    match = _CLICK.match((cmd or "").strip())
    if not match:
        return None
    target = " ".join(match.group(1).split()).strip(" .")
    if not target or target in {"it", "that", "this", "here", "there"}:
        return None
    return AgentIntent("click_screen", args={"target": target})


def click_needs_confirm(intent: AgentIntent) -> bool:
    return intent.action == "click_screen" and destructive_target(str((intent.args or {}).get("target") or ""))


def run_look_screen(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    window, image, error = look_once()
    try:
        if error:
            label = window_label(window) if window is not None else ""
            reply = error if not label or label in error else f"{label}. {error}"
            return ToolResult(reply, ok=False, speak=reply)
        assert window is not None and image is not None
        label = window_label(window)
        if session is not None:
            session.last_screen = {"app": window.app, "title": window.title, "label": label}
        description = describe_window(getattr(host, "config", None), image, window)
        if description:
            reply = f"{label}.\n{description}"
            if session is not None and isinstance(session.last_screen, dict):
                session.last_screen["description"] = description
        else:
            reply = f"{label} is in front. I can see the window, and I don't have a description of it yet."
        # The card keeps the full description. Speech stays short so the next request is not buried in it.
        speak = f"{window.app}." if window.app else "I looked."
        chips = next_screen_steps(window, lead=[("Look again", "what's on my screen")])
        return ToolResult(reply, speak=speak, suggestions=chips)
    finally:
        discard_capture(image)


def run_point_screen(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    stopped = _begin_action()
    if stopped is not None:
        return stopped
    target = " ".join(str((intent.args or {}).get("target") or "").split())
    if not target:
        return ToolResult("Tell me what to point at.", ok=False)
    if sys_platform_not_mac():
        return ToolResult("Pointing on screen works on this Mac.", ok=False)
    if not accessibility_trusted():
        accessibility_trusted(prompt=True)
        if not accessibility_trusted():
            return ToolResult(CLICK_PERMISSION, ok=False, speak=CLICK_PERMISSION)
    window = front_window()
    if window is None:
        return ToolResult("I couldn't find a window in front to point at.", ok=False)
    controls = list_controls(window.pid, window.title)
    try:
        like_word = normalize_target(target)
        look_for = "like" if like_word in {"like", "unlike"} else target
        chosen = _match_reaction(controls, "unlike" if like_word == "unlike" else like_word, look_for)
        if chosen is None:
            release_controls(controls)
            time.sleep(0.45)
            controls = list_controls(window.pid, window.title)
            chosen = _match_reaction(controls, "unlike" if like_word == "unlike" else like_word, look_for)
        if chosen is None:
            spot = _vision_spot(host, window, look_for)
            if spot is not None:
                play = getattr(host, "play_agent_point", None)
                if callable(play):
                    try:
                        play(spot[0], spot[1])
                    except Exception:
                        pass
                reply = f"{target} is here in {window.app}."
                return ToolResult(reply, speak="Here.", suggestions=[("Click " + target, "click " + target)])
            hints = nearby_names(controls, query=look_for)
            extra = (" I can see " + ", ".join(hints) + ".") if hints else ""
            reply = f"I couldn't find {target} in {window.app}.{extra}"
            return ToolResult(reply, ok=False, speak=reply, suggestions=[("What's on my screen", "what's on my screen")])
        _show_agent_point(host, chosen)
        label = _offer_name(chosen)
        reply = f"{label} is here in {window.app}."
        return ToolResult(
            reply,
            speak="Here.",
            suggestions=[("Click " + label, "click " + label), ("What's on my screen", "what's on my screen")],
        )
    finally:
        release_controls(controls)


def _begin_action() -> Optional[ToolResult]:
    from dropsort.agent.screen_guard import TAKEOVER_REPLY, begin, taken_over

    begin()
    if taken_over():
        return ToolResult(TAKEOVER_REPLY, ok=False, speak=TAKEOVER_REPLY)
    return None


def _halted() -> Optional[ToolResult]:
    from dropsort.agent.screen_guard import TAKEOVER_REPLY, taken_over

    if taken_over():
        return ToolResult(TAKEOVER_REPLY, ok=False, speak=TAKEOVER_REPLY)
    return None


def _vision_spot(host: Any, window, target: str) -> Optional[Tuple[float, float]]:
    """Place a control from the picture when Accessibility has no name for it."""
    from dropsort.agent.screen_look import discard_capture, locate_control, look_once

    _found, image, error = look_once()
    try:
        if error or image is None or _found is None:
            return None
        return locate_control(getattr(host, "config", None), image, _found, target)
    finally:
        discard_capture(image)


def run_click_screen(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    stopped = _begin_action()
    if stopped is not None:
        return stopped
    target = " ".join(str((intent.args or {}).get("target") or "").split())
    if not target:
        return ToolResult("Tell me what to click.", ok=False)
    if sys_platform_not_mac():
        return ToolResult("Clicking on screen works on this Mac.", ok=False)
    if not accessibility_trusted():
        accessibility_trusted(prompt=True)
        if not accessibility_trusted():
            return ToolResult(CLICK_PERMISSION, ok=False, speak=CLICK_PERMISSION)
    window = front_window()
    if window is None:
        return ToolResult("I couldn't find a window in front to click.", ok=False)
    controls = list_controls(window.pid, window.title)
    try:
        like_word = normalize_target(target)
        look_for = "like" if like_word == "unlike" else target
        chosen = _match_reaction(controls, like_word, look_for)
        if chosen is None:
            # Web pages can fill in their controls a moment after accessibility is turned on.
            release_controls(controls)
            time.sleep(0.45)
            controls = list_controls(window.pid, window.title)
            chosen = _match_reaction(controls, like_word, look_for)
        if chosen is None:
            halted = _halted()
            if halted is not None:
                return halted
            spot = _vision_spot(host, window, look_for)
            if spot is not None:
                from dropsort.agent.screen_click import click_at

                play = getattr(host, "play_agent_click", None)
                if callable(play):
                    try:
                        play(spot[0], spot[1])
                    except Exception:
                        pass
                if click_at(spot[0], spot[1]):
                    reply = f"Clicked {target} in {window.app}."
                    return ToolResult(reply, speak=reply, suggestions=[("What's on my screen", "what's on my screen")])
            hints = nearby_names(controls, query=look_for)
            extra = (" I can see " + ", ".join(hints) + ".") if hints else ""
            missing = "the Like button" if like_word == "unlike" else target
            reply = f"I couldn't find {missing} in {window.app}.{extra}"
            offers = click_offers(
                [control for control in controls if " ".join((control.name or "").split()) in hints],
                limit=3,
            )
            if not offers:
                offers = [("What's on my screen", "what's on my screen")]
            return ToolResult(reply, ok=False, speak=reply, suggestions=offers)
        halted = _halted()
        if halted is not None:
            return halted
        _show_agent_click(host, chosen)
        if like_word in {"like", "dislike"} and chosen.checked is True:
            reply = "Already liked." if like_word == "like" else "Already disliked."
            return ToolResult(
                reply,
                speak=reply,
                suggestions=next_from_controls(controls, skip=chosen.name),
            )
        if like_word == "unlike" and chosen.checked is False:
            reply = "This video isn't liked."
            return ToolResult(reply, speak=reply, suggestions=next_from_controls(controls, skip=chosen.name))
        if not press_control(chosen):
            reply = f"I found {chosen.name} in {window.app}, and the click didn't work."
            return ToolResult(
                reply,
                ok=False,
                speak=reply,
                suggestions=[("What's on my screen", "what's on my screen")],
            )
        if like_word in {"like", "dislike", "unlike"} and chosen.handle:
            time.sleep(0.25)
            after = control_checked(chosen.handle)
            if like_word == "unlike" and after is True:
                reply = "I pressed Like, and the video is still liked."
                return ToolResult(
                    reply,
                    ok=False,
                    speak=reply,
                    suggestions=[("What's on my screen", "what's on my screen")],
                )
            if like_word in {"like", "dislike"} and after is False:
                reply = "I pressed Like, and the video still isn't liked."
                if like_word == "dislike":
                    reply = "I pressed Dislike, and it didn't stick."
                return ToolResult(
                    reply,
                    ok=False,
                    speak=reply,
                    suggestions=[("What's on my screen", "what's on my screen")],
                )
        if like_word == "like":
            reply = "Liked the video."
        elif like_word == "dislike":
            reply = "Disliked the video."
        elif like_word == "unlike":
            reply = "Unliked the video."
        else:
            short = chosen.name if len(chosen.name) <= 32 else target
            reply = f"Clicked {short} in {window.app}."
        return ToolResult(reply, speak=reply, suggestions=next_from_controls(controls, skip=_offer_name(chosen)))
    finally:
        release_controls(controls)


def normalize_target(target: str) -> str:
    return " ".join((target or "").lower().split())


def _match_reaction(controls, like_word: str, look_for: str):
    """Find Like, Dislike, or the Like button that is currently on."""
    chosen = match_control(controls, look_for)
    if chosen is not None or like_word != "unlike":
        return chosen
    return match_control(controls, "unlike")


def _show_agent_point(host: Any, control: Any) -> None:
    """Let Sunny's pointer travel to the control and hold a mark, without clicking."""
    play = getattr(host, "play_agent_point", None)
    if not callable(play) or control.width < 2 or control.height < 2:
        return
    try:
        play(control.x + control.width / 2.0, control.y + control.height / 2.0)
    except Exception:
        return


def _show_agent_click(host: Any, control: Any) -> None:
    """Let Sunny's pointer travel to the control before it is pressed."""
    play = getattr(host, "play_agent_click", None)
    if not callable(play) or control.width < 2 or control.height < 2:
        return
    try:
        play(control.x + control.width / 2.0, control.y + control.height / 2.0)
    except Exception:
        return


def run_type_screen(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    stopped = _begin_action()
    if stopped is not None:
        return stopped
    from dropsort.agent.screen_type import field_center, type_into_front

    text = str((intent.args or {}).get("text") or "")
    field = " ".join(str((intent.args or {}).get("field") or "").split())
    if not text.strip():
        return ToolResult("What should I type?", ok=False, speak="What should I type?")
    if len(text) > 400:
        return ToolResult("That is too long to type in one go.", ok=False)
    if sys_platform_not_mac():
        return ToolResult("Typing on screen works on this Mac.", ok=False)

    def show(control) -> None:
        spot = field_center(control)
        play = getattr(host, "play_agent_click", None)
        if spot is None or not callable(play):
            return
        play(spot[0], spot[1])

    replace = bool((intent.args or {}).get("replace"))
    ok, reply = type_into_front(text, field, before=show, replace=replace)
    chips = [] if ok else [("What's on my screen", "what's on my screen")]
    return ToolResult(reply, ok=ok, speak=reply, suggestions=chips)


def run_press_key(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    stopped = _begin_action()
    if stopped is not None:
        return stopped
    from dropsort.agent.screen_type import press_front_key

    key = str((intent.args or {}).get("key") or "")
    field = str((intent.args or {}).get("field") or "")
    expect = str((intent.args or {}).get("text") or "")
    ok, reply = press_front_key(key, field=field, expect=expect)
    chips = []
    if ok:
        chips = next_screen_steps(front_window(), lead=[("What's on my screen", "what's on my screen")])
    elif reply:
        chips = [("What's on my screen", "what's on my screen")]
    return ToolResult(reply, ok=ok, speak=reply, suggestions=chips)


_SKIP_OFFER = {
    "back",
    "forward",
    "reload",
    "refresh",
    "home",
    "minimize",
    "zoom",
    "close",
    "menu",
}
_PREFER_OFFER = ("search", "like", "subscribe", "play", "pause", "next")


def _offer_name(control: Control) -> str:
    """Short name a suggestion chip can say. YouTube Like is often labeled with the count."""
    name = " ".join((control.name or "").split())
    blob = control_label(control)
    if re.search(r"\bdislike\b", blob):
        return "Dislike"
    if re.search(r"\blike\b", blob):
        return "Like"
    return name


def click_offers(controls: Sequence[Control], *, skip: str = "", limit: int = 2) -> List[Tuple[str, str]]:
    """Safe next clicks from controls already read. Destructive names stay off the card."""
    skip_key = normalize_label(skip)
    ranked: List[Tuple[int, str]] = []
    seen = set()
    for control in controls:
        if not getattr(control, "enabled", True):
            continue
        label = _offer_name(control)
        key = normalize_label(label)
        if not key or key in seen or key == skip_key or key in _SKIP_OFFER:
            continue
        if destructive_target(label) or destructive_target(control.name or ""):
            continue
        if len(label) > 22:
            continue
        seen.add(key)
        rank = 0 if any(word == key or word in key.split() for word in _PREFER_OFFER) else 1
        ranked.append((rank, label))
    ranked.sort(key=lambda item: item[0])
    return [(f"Click {label}", f"click {label}") for _rank, label in ranked[:limit]]


def next_from_controls(controls: Sequence[Control], *, skip: str = "") -> List[Tuple[str, str]]:
    chips: List[Tuple[str, str]] = [("What's on my screen", "what's on my screen")]
    chips.extend(click_offers(controls, skip=skip, limit=2))
    return chips[:3]


def next_screen_steps(window, *, skip: str = "", lead: Optional[List[Tuple[str, str]]] = None) -> List[Tuple[str, str]]:
    """Offer the next screen step. A failed read just leaves the lead chip."""
    chips = list(lead or [])
    if window is None or len(chips) >= 3:
        return chips[:3]
    controls = []
    try:
        controls = list_controls(window.pid, window.title)
        chips.extend(click_offers(controls, skip=skip, limit=3 - len(chips)))
    except Exception:
        pass
    finally:
        release_controls(controls)
    return chips[:3]


def run_scroll_screen(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    from dropsort.agent.screen_scroll import scroll_front

    direction = str((intent.args or {}).get("direction") or "")
    amount = str((intent.args or {}).get("amount") or "step")
    if not direction:
        # Bare "scroll" continues the last direction. Asking again left the page stuck.
        direction = str(getattr(session, "_last_scroll", "") or "down")
        intent.args["direction"] = direction
    if sys_platform_not_mac():
        return ToolResult("Scrolling works on this Mac.", ok=False)
    times = 1
    try:
        times = max(1, min(8, int((intent.args or {}).get("times") or 1)))
    except (TypeError, ValueError):
        times = 1
    if amount == "edge":
        times = 1
    done = 0
    reply = ""
    ok = False
    stopped = _begin_action()
    if stopped is not None:
        return stopped
    for _ in range(times):
        halted = _halted()
        if halted is not None:
            return halted
        ok, reply = scroll_front(direction, amount)
        if not ok:
            break
        done += 1
    if done and times > 1:
        reply = _scroll_count_reply(direction, done, reply)
        ok = True
    elif done == 0:
        ok = False
    chips = []
    if ok:
        if direction in {"down", "bottom"}:
            chips = [("Scroll down", "scroll down"), ("What's on my screen", "what's on my screen")]
        else:
            chips = [("Scroll up", "scroll up"), ("What's on my screen", "what's on my screen")]
    elif reply:
        chips = [("What's on my screen", "what's on my screen")]
    # The card can name the scroll. The spoken line stays free of that word, so the
    # microphone does not hear "Scrolled" as "Scroll" and start the same move again.
    if ok and direction in {"down", "up"}:
        speak = f"Moved {direction}."
    elif ok:
        speak = "Moved."
    else:
        speak = "The page didn't move."
    return ToolResult(reply, ok=ok, speak=speak, suggestions=chips)


def _scroll_count_reply(direction: str, done: int, last_reply: str) -> str:
    words = {
        2: "twice",
        3: "three times",
        4: "four times",
        5: "five times",
        6: "six times",
        7: "seven times",
        8: "eight times",
    }
    said = words.get(done, f"{done} times")
    app = ""
    marker = " in "
    if marker in last_reply:
        app = last_reply.rsplit(marker, 1)[-1].rstrip(".")
    where = f" in {app}" if app else ""
    if done < 2:
        return last_reply
    return f"Scrolled {direction} {said}{where}."


def run_switch_screen(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    stopped = _begin_action()
    if stopped is not None:
        return stopped
    target = " ".join(str((intent.args or {}).get("target") or "").split())
    if not target:
        return ToolResult("Which app should I bring forward?", ok=False)
    if sys_platform_not_mac():
        return ToolResult("Switching apps works on this Mac.", ok=False)
    from dropsort.agent.tools_launch import _activate_pid, _app_path_for, _running_pid

    bundle = _app_path_for(target)
    name = bundle.stem if bundle is not None else target
    pid = _running_pid(name) or _running_pid(target)
    if pid <= 0:
        reply = f"{name} isn't open."
        return ToolResult(
            reply,
            ok=False,
            speak=reply,
            suggestions=[(f"Open {name}", f"open {target}"), ("What's on my screen", "what's on my screen")],
        )
    front = front_window()
    if front is not None and front.pid == pid:
        reply = f"{front.app or name} is already in front."
        return ToolResult(reply, speak=reply, suggestions=[("What's on my screen", "what's on my screen")])
    _activate_pid(pid)
    time.sleep(0.35)
    after = front_window()
    if after is not None and after.pid == pid:
        reply = f"{after.app or name} is in front."
        return ToolResult(reply, speak=reply, suggestions=[("What's on my screen", "what's on my screen")])
    reply = f"I couldn't bring {name} to the front."
    return ToolResult(reply, ok=False, speak=reply, suggestions=[("What's on my screen", "what's on my screen")])


def run_tab_screen(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    stopped = _begin_action()
    if stopped is not None:
        return stopped
    action = str((intent.args or {}).get("action") or "new").lower()
    if action not in {"new", "close", "next", "previous"}:
        action = "new"
    if sys_platform_not_mac():
        return ToolResult("Tabs work on this Mac.", ok=False)
    if not accessibility_trusted():
        accessibility_trusted(prompt=True)
        if not accessibility_trusted():
            return ToolResult(CLICK_PERMISSION, ok=False, speak=CLICK_PERMISSION)
    window = front_window()
    if window is None:
        return ToolResult("I couldn't find a window in front for that tab.", ok=False)
    before_title = window.title or ""
    before = _nav_capture(window)
    sent = _tab_shortcut(window.pid, action)
    time.sleep(0.55)
    after_window = front_window()
    after_title = (after_window.title or "") if after_window is not None else ""
    shifted = _nav_changed(window, before, before_title, after_title)
    if sent and shifted is True:
        if action == "new":
            reply = f"Opened a new tab in {window.app}."
            speak = "New tab."
            chips = [("What's on my screen", "what's on my screen"), ("Close this tab", "close this tab")]
        elif action == "close":
            reply = f"Closed the tab in {window.app}."
            speak = "Closed the tab."
            chips = [("What's on my screen", "what's on my screen"), ("New tab", "new tab")]
        elif action == "next":
            reply = f"Next tab in {window.app}."
            speak = "Next tab."
            chips = [("Next tab", "next tab"), ("What's on my screen", "what's on my screen")]
        else:
            reply = f"Previous tab in {window.app}."
            speak = "Previous tab."
            chips = [("Previous tab", "previous tab"), ("What's on my screen", "what's on my screen")]
        return ToolResult(reply, speak=speak, suggestions=chips)
    failed = {
        "new": "The tab didn't open.",
        "close": "The tab didn't close.",
        "next": "The tab didn't change.",
        "previous": "The tab didn't change.",
    }
    reply = failed.get(action, "The tab didn't change.")
    return ToolResult(reply, ok=False, speak=reply, suggestions=[("What's on my screen", "what's on my screen")])


def _tab_shortcut(pid: int, action: str) -> bool:
    if action == "next":
        return _chord(pid, 30, command=True, shift=True)  # ]
    if action == "previous":
        return _chord(pid, 33, command=True, shift=True)  # [
    return _chord(pid, 17 if action == "new" else 13, command=True)  # T and W


def _chord(pid: int, code: int, *, command: bool = False, shift: bool = False, control: bool = False) -> bool:
    from dropsort.agent.screen_type import _activate_pid, _keyboard, _send_raw_key

    _activate_pid(pid)
    cg = _keyboard()
    if control and not _send_raw_key(cg, 59, True, pid, shift=False, command=command, control=True):
        return False
    if command and not _send_raw_key(cg, 55, True, pid, shift=shift, command=True, control=control):
        return False
    if shift and not _send_raw_key(cg, 56, True, pid, shift=True, command=command, control=control):
        return False
    if not _send_raw_key(cg, code, True, pid, shift=shift, command=command, control=control):
        return False
    if not _send_raw_key(cg, code, False, pid, shift=shift, command=command, control=control):
        return False
    if shift and not _send_raw_key(cg, 56, False, pid, shift=False, command=command, control=control):
        return False
    if command and not _send_raw_key(cg, 55, False, pid, shift=False, command=False, control=control):
        return False
    if control and not _send_raw_key(cg, 59, False, pid, shift=False, command=False, control=False):
        return False
    return True


def run_reload_screen(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    stopped = _begin_action()
    if stopped is not None:
        return stopped
    if sys_platform_not_mac():
        return ToolResult("Reloading the page works on this Mac.", ok=False)
    if not accessibility_trusted():
        accessibility_trusted(prompt=True)
        if not accessibility_trusted():
            return ToolResult(CLICK_PERMISSION, ok=False, speak=CLICK_PERMISSION)
    window = front_window()
    if window is None:
        return ToolResult("I couldn't find a window in front to reload.", ok=False)
    before_title = window.title or ""
    before = _nav_capture(window)
    controls = list_controls(window.pid, window.title)
    sent = False
    try:
        chosen = match_control(controls, "reload")
        if chosen is not None:
            _show_agent_click(host, chosen)
            sent = press_control(chosen)
        if not sent:
            sent = _reload_shortcut(window.pid)
    finally:
        release_controls(controls)
    time.sleep(0.7)
    after_window = front_window()
    after_title = (after_window.title or "") if after_window is not None else ""
    shifted = _nav_changed(window, before, before_title, after_title)
    if sent and shifted is True:
        reply = f"Reloaded {window.app}."
        return ToolResult(
            reply,
            speak="Reloaded.",
            suggestions=[("What's on my screen", "what's on my screen"), ("Go back", "go back")],
        )
    reply = "The page didn't reload."
    return ToolResult(reply, ok=False, speak=reply, suggestions=[("What's on my screen", "what's on my screen")])


def _reload_shortcut(pid: int) -> bool:
    from dropsort.agent.screen_type import _activate_pid, _keyboard, _send_raw_key

    _activate_pid(pid)
    cg = _keyboard()
    if not _send_raw_key(cg, 55, True, pid, shift=False, command=True):
        return False
    if not _send_raw_key(cg, 15, True, pid, shift=False, command=True):
        return False
    if not _send_raw_key(cg, 15, False, pid, shift=False, command=True):
        return False
    return _send_raw_key(cg, 55, False, pid, shift=False, command=False)


def run_nav_screen(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    stopped = _begin_action()
    if stopped is not None:
        return stopped
    direction = str((intent.args or {}).get("direction") or "back").lower()
    if direction not in {"back", "forward"}:
        direction = "back"
    if sys_platform_not_mac():
        return ToolResult("Going back works on this Mac.", ok=False)
    if not accessibility_trusted():
        accessibility_trusted(prompt=True)
        if not accessibility_trusted():
            return ToolResult(CLICK_PERMISSION, ok=False, speak=CLICK_PERMISSION)
    window = front_window()
    if window is None:
        return ToolResult("I couldn't find a window in front to go back in.", ok=False)
    before_title = window.title or ""
    before = _nav_capture(window)
    controls = list_controls(window.pid, window.title)
    moved = False
    try:
        chosen = match_control(controls, direction)
        if chosen is not None:
            _show_agent_click(host, chosen)
            moved = press_control(chosen)
        if not moved:
            moved = _history_shortcut(window.pid, direction)
    finally:
        release_controls(controls)
    time.sleep(0.45)
    after_window = front_window()
    after_title = (after_window.title or "") if after_window is not None else ""
    shifted = _nav_changed(window, before, before_title, after_title)
    verb = "back" if direction == "back" else "forward"
    if shifted is True:
        reply = f"Went {verb} in {window.app}."
        return ToolResult(
            reply,
            speak=f"Went {verb}.",
            suggestions=[("Go back", "go back"), ("What's on my screen", "what's on my screen")],
        )
    reply = f"The page didn't go {verb}."
    return ToolResult(reply, ok=False, speak=reply, suggestions=[("What's on my screen", "what's on my screen")])


def _nav_capture(window):
    try:
        from dropsort.agent.screen_look import capture_window
        import tempfile
        from pathlib import Path

        fd, raw = tempfile.mkstemp(prefix="dropsort_nav_", suffix=".png")
        os.close(fd)
        path = Path(raw)
        if capture_window(window, path):
            return path
        path.unlink(missing_ok=True)
    except Exception:
        return None
    return None


def _nav_changed(window, before, before_title: str, after_title: str) -> Optional[bool]:
    if after_title and before_title and after_title != before_title:
        _nav_discard(before)
        return True
    if before is None:
        return None if not after_title or after_title == before_title else True
    try:
        from dropsort.agent.screen_look import capture_window
        from dropsort.agent.screen_scroll import _images_shifted

        after = before.with_name(before.stem + "_after.png")
        if not capture_window(window, after):
            return None
        return _images_shifted(before, after)
    except Exception:
        return None
    finally:
        _nav_discard(before)
        try:
            if before is not None:
                before.with_name(before.stem + "_after.png").unlink(missing_ok=True)
        except Exception:
            pass


def _nav_discard(path) -> None:
    if path is None:
        return
    try:
        path.unlink(missing_ok=True)
    except Exception:
        pass


def _history_shortcut(pid: int, direction: str) -> bool:
    from dropsort.agent.screen_type import _activate_pid, _keyboard, _send_raw_key

    _activate_pid(pid)
    cg = _keyboard()
    code = 33 if direction == "back" else 30  # [ and ]
    if not _send_raw_key(cg, 55, True, pid, shift=False, command=True):
        return False
    if not _send_raw_key(cg, code, True, pid, shift=False, command=True):
        return False
    if not _send_raw_key(cg, code, False, pid, shift=False, command=True):
        return False
    return _send_raw_key(cg, 55, False, pid, shift=False, command=False)


def sys_platform_not_mac() -> bool:
    import sys

    return sys.platform != "darwin"


def _front_ready(verb: str):
    if sys_platform_not_mac():
        return None, ToolResult(f"{verb} works on this Mac.", ok=False)
    if not accessibility_trusted():
        accessibility_trusted(prompt=True)
        if not accessibility_trusted():
            return None, ToolResult(CLICK_PERMISSION, ok=False, speak=CLICK_PERMISSION)
    window = front_window()
    if window is None:
        return None, ToolResult("I couldn't find a window in front.", ok=False)
    return window, None


def _thin_read(text: str) -> bool:
    cleaned = " ".join((text or "").split())
    if len(cleaned) < 80:
        return True
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    if len(lines) <= 2 and re.search(r"(?:https?://|[\w-]+\.[\w.-]+/)", cleaned) and len(cleaned) < 220:
        return True
    return False


def _browser_article(app: str) -> str:
    import subprocess

    scripts = {
        "Google Chrome": 'tell application "Google Chrome" to execute active tab of front window javascript "document.body ? document.body.innerText : \'\'"',
        "Brave Browser": 'tell application "Brave Browser" to execute active tab of front window javascript "document.body ? document.body.innerText : \'\'"',
        "Microsoft Edge": 'tell application "Microsoft Edge" to execute active tab of front window javascript "document.body ? document.body.innerText : \'\'"',
        "Safari": 'tell application "Safari" to do JavaScript "document.body ? document.body.innerText : \'\'" in current tab of front window',
    }
    script = scripts.get(app or "")
    if not script:
        return ""
    try:
        res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=20)
    except Exception:
        return ""
    if res.returncode != 0:
        return ""
    return (res.stdout or "").strip()


def front_article_text(host: Any, window: Any) -> str:
    """Read the article in front. Browser pages use the page text, not only the address bar."""
    from dropsort.agent.screen_click import page_text
    from dropsort.agent.screen_look import describe_window, discard_capture, look_once
    from dropsort.agent.screen_scroll import scroll_front

    text = _browser_article(getattr(window, "app", "") or "")
    if not _thin_read(text):
        return text
    chunks = []
    seen = set()
    current = page_text(window.pid, window.title, limit=6000)
    if current and not _thin_read(current):
        chunks.append(current)
        seen.add(current)
    for _step in range(10):
        moved, _reply = scroll_front("down", "page")
        if not moved:
            break
        time.sleep(0.15)
        piece = page_text(window.pid, window.title, limit=6000)
        if not piece or piece in seen or _thin_read(piece):
            if piece in seen:
                break
            continue
        seen.add(piece)
        chunks.append(piece)
    if chunks:
        scroll_front("top", "edge")
        return "\n".join(chunks)
    if len(current or "") >= 40 and not _thin_read(current):
        return current
    _found, image, error = look_once()
    try:
        if not error and image is not None and _found is not None:
            described = describe_window(getattr(host, "config", None), image, _found)
            if described and not _thin_read(described):
                return described
    finally:
        discard_capture(image)
    return ""


def run_read_screen(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    window, problem = _front_ready("Reading the page")
    if problem is not None:
        return problem
    text = front_article_text(host, window)
    if text and session is not None:
        session.last_article = {"title": window.title or window.app, "text": text}
    if not text:
        reply = f"I didn't read the article in {window.app}. I only saw the address, not the article."
        return ToolResult(reply, ok=False, speak=reply, suggestions=[("What's on my screen", "what's on my screen")])
    try:
        from dropsort.agent.learned import remember_reading

        remember_reading(host, f"{window.app} {window.title}", window.title or window.app, text)
    except Exception:
        pass
    reply = f"{window.app}.\n{text}"
    return ToolResult(
        reply,
        speak=f"I read the page in {window.app}.",
        suggestions=[("What's on my screen", "what's on my screen"), ("Scroll down", "scroll down")],
    )


def run_edit_screen(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    stopped = _begin_action()
    if stopped is not None:
        return stopped
    action = str((intent.args or {}).get("action") or "copy")
    window, problem = _front_ready("Copying")
    if problem is not None:
        return problem
    codes = {"select_all": 0, "copy": 8, "paste": 9, "cut": 7}
    code = codes.get(action, 8)
    if not _chord(window.pid, code, command=True):
        reply = "That didn't go through."
        return ToolResult(reply, ok=False, speak=reply)
    reply = {"select_all": "Selected all.", "copy": "Copied.", "paste": "Pasted.", "cut": "Cut."}.get(action, "Copied.")
    chips = [("Copy that", "copy that")] if action == "select_all" else [("What's on my screen", "what's on my screen")]
    if action == "copy":
        chips = [("Paste that", "paste that"), ("What's on my screen", "what's on my screen")]
    return ToolResult(reply, speak=reply, suggestions=chips)


def run_view_screen(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    stopped = _begin_action()
    if stopped is not None:
        return stopped
    action = str((intent.args or {}).get("action") or "zoom_in")
    window, problem = _front_ready("Zooming")
    if problem is not None:
        return problem
    if action == "zoom_in":
        sent = _chord(window.pid, 24, command=True)  # =
        reply, speak = "Zoomed in.", "Zoomed in."
    elif action == "zoom_out":
        sent = _chord(window.pid, 27, command=True)  # -
        reply, speak = "Zoomed out.", "Zoomed out."
    elif action == "exit_fullscreen":
        sent = _chord(window.pid, 3, command=True, control=True)  # F
        reply, speak = "Left full screen.", "Left full screen."
    else:
        sent = _chord(window.pid, 3, command=True, control=True)
        reply, speak = "Full screen.", "Full screen."
    if not sent:
        reply = "That didn't go through."
        return ToolResult(reply, ok=False, speak=reply)
    return ToolResult(f"{reply[:-1]} in {window.app}.", speak=speak, suggestions=[("What's on my screen", "what's on my screen")])


def run_media_screen(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    stopped = _begin_action()
    if stopped is not None:
        return stopped
    action = str((intent.args or {}).get("action") or "pause")
    window, problem = _front_ready("That video control")
    if problem is not None:
        return problem
    controls = list_controls(window.pid, window.title)
    pressed = False
    try:
        names = {
            "pause": ("pause", "pause video"),
            "play": ("play", "play video"),
            "mute": ("mute", "mute video"),
            "unmute": ("unmute", "unmute video"),
        }.get(action, (action,))
        chosen = None
        for name in names:
            chosen = match_control(controls, name)
            if chosen is not None:
                break
        if chosen is None and action == "unmute":
            chosen = match_control(controls, "mute")
        if chosen is None and action == "play" and match_control(controls, "pause") is not None:
            reply = "Already playing."
            return ToolResult(reply, speak=reply, suggestions=[("Pause the video", "pause the video")])
        if chosen is None and action == "pause" and match_control(controls, "play") is not None:
            reply = "Already paused."
            return ToolResult(reply, speak=reply, suggestions=[("Play the video", "play the video")])
        if chosen is not None:
            halted = _halted()
            if halted is not None:
                return halted
            _show_agent_click(host, chosen)
            pressed = press_control(chosen)
    finally:
        release_controls(controls)
    if not pressed:
        # YouTube uses K or Space to play and pause, and M to mute.
        key = 46 if action in {"mute", "unmute"} else 40
        pressed = _chord(window.pid, key)
    said = {
        "pause": "Paused the video.",
        "play": "Playing the video.",
        "mute": "Muted the video.",
        "unmute": "Unmuted the video.",
    }.get(action, "Done.")
    if not pressed:
        reply = "The video didn't respond."
        return ToolResult(reply, ok=False, speak=reply, suggestions=[("What's on my screen", "what's on my screen")])
    follow = "pause the video" if action == "play" else "play the video"
    return ToolResult(said, speak=said, suggestions=[(follow.capitalize(), follow), ("What's on my screen", "what's on my screen")])


def _spot_for(host: Any, window, controls, name: str) -> Optional[Tuple[float, float]]:
    if name in {"this", "it", "that"}:
        from dropsort.agent.screen_click import focused_point

        focused = focused_point(window.pid, window.title)
        if focused is not None:
            return focused
    chosen = match_control(controls, name)
    if chosen is not None and chosen.width >= 2 and chosen.height >= 2:
        return chosen.x + chosen.width / 2.0, chosen.y + chosen.height / 2.0
    return _vision_spot(host, window, name)


def run_drag_screen(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    from dropsort.agent.screen_click import drag_between

    stopped = _begin_action()
    if stopped is not None:
        return stopped
    source = " ".join(str((intent.args or {}).get("source") or "").split())
    dest = " ".join(str((intent.args or {}).get("dest") or "").split())
    if not source or not dest:
        return ToolResult("Tell me what to drag, and where.", ok=False)
    window, problem = _front_ready("Dragging")
    if problem is not None:
        return problem
    controls = list_controls(window.pid, window.title)
    try:
        start = _spot_for(host, window, controls, source)
        end = _spot_for(host, window, controls, dest)
    finally:
        release_controls(controls)
    if start is None or end is None:
        missing = source if start is None else dest
        reply = f"I couldn't find {missing} in {window.app}."
        return ToolResult(reply, ok=False, speak=reply, suggestions=[("What's on my screen", "what's on my screen")])
    halted = _halted()
    if halted is not None:
        return halted
    play = getattr(host, "play_agent_click", None)
    if callable(play):
        try:
            play(end[0], end[1])
        except Exception:
            pass
    if not drag_between(start, end):
        reply = "The drag didn't work."
        return ToolResult(reply, ok=False, speak=reply)
    reply = f"Dragged {source} to {dest} in {window.app}."
    return ToolResult(reply, speak="Dragged.", suggestions=[("What's on my screen", "what's on my screen")])


HANDLERS_SCREEN = {
    "look_screen": run_look_screen,
    "click_screen": run_click_screen,
    "point_screen": run_point_screen,
    "type_screen": run_type_screen,
    "press_key": run_press_key,
    "scroll_screen": run_scroll_screen,
    "nav_screen": run_nav_screen,
    "reload_screen": run_reload_screen,
    "tab_screen": run_tab_screen,
    "switch_screen": run_switch_screen,
    "read_screen": run_read_screen,
    "edit_screen": run_edit_screen,
    "view_screen": run_view_screen,
    "media_screen": run_media_screen,
    "drag_screen": run_drag_screen,
}

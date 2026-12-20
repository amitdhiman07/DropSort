"""Optional local-LLM understanding via Ollama native tool-calling.

Only used when the rules parser can't understand a command and the user allowed
the configured Ollama endpoint. Everything stays on the machine.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
import urllib.request
from typing import Any, Dict, List, Optional, Sequence, Tuple

from dropsort.agent.rules_nlu import AgentIntent, match_destination
from dropsort.agent.tools import TOOL_SPECS, ollama_tool_schemas

SYSTEM_PROMPT = (
    "You are the DropSort desktop folder agent. You control a file organizer that auto-sorts the "
    "user's Downloads into category folders. Map the user's request to exactly ONE tool call. "
    "Use period_days for time ranges (today=1, yesterday=2, last week=7). "
    "Use file_type one of: pdf, screenshot, image, video, audio, archive, installer, spreadsheet, document, presentation. "
    "Questions about folders (how many folders, which folder is biggest, what is inside a folder) use folder_info; "
    "'where is X' or 'which folder has X' use search with the file words as query. "
    "To watch, look up or search something on the web use browse_web with the topic as query. "
    "To say what is on the user's screen use look_screen. "
    "To click a named button or link in the window in front use click_screen with target. "
    "To show where a control is, without clicking, use point_screen with target. "
    "To type text in the window in front use type_screen with text, and field when they name the box. "
    "To press Return, Tab, Escape, or Delete use press_key with key. "
    "To scroll the window in front use scroll_screen with direction down, up, top, or bottom. "
    "To go back or forward in the window in front use nav_screen with direction back or forward. "
    "To reload the page in front use reload_screen. "
    "To open a new tab, close the current tab, or move to the next or previous tab use tab_screen with action new, close, next, or previous. "
    "To read the page in front use read_screen. "
    "To select all or copy use edit_screen with action select_all or copy. "
    "To zoom or use full screen use view_screen with action zoom_in, zoom_out, fullscreen, or exit_fullscreen. "
    "To play, pause, mute, or unmute the video use media_screen with action play, pause, mute, or unmute. "
    "To drag one control onto another use drag_screen with source and dest. "
    "To send the open Mail draft use send_email. "
    "To paste or cut use edit_screen with action paste or cut. "
    "To find text on the page use find_page with query. "
    "To hide an app use hide_thing with target. "
    "To move or resize the window use window_thing with action left, right, bigger, smaller, or center. "
    "To save a screenshot use screenshot_thing. "
    "To change volume, brightness, Wi-Fi, battery, or lock use system_thing with action volume, brightness, wifi, battery, or lock. For brightness, value is up or down and steps is how many notches, such as 1 for by one. "
    "To check Mail use mail_check. To reply to the email in front use mail_reply. "
    "To send a Messages text use send_message with to and body. "
    "To control Music use music_thing with action play, pause, next, previous, or now. "
    "To summarize, translate, or explain the page use page_think with action summarize, translate, or explain. "
    "To fill a field use fill_form with field and text. "
    "To compare two files use compare_files with left and right. "
    "To put a file back from the Trash use restore_trash. "
    "To run a command in Terminal use terminal_run with command. "
    "To change Bluetooth, dark mode, Night Shift, Low Power Mode, sleep, restart, shut down, the Wi-Fi name, open apps, Mission Control, or the current volume or brightness use mac_next with action. "
    "To print, save a PDF, download, copy a link, bookmark, reopen a tab, close other tabs, or use the address bar use browser_next with action. "
    "To record the screen, read the selection, or read the clipboard use screen_next with action. "
    "To unzip, sign a PDF, or merge PDFs use file_next with action and query. "
    "To set an alarm use alarm_set with when. To call someone use call_person with who. "
    "To search this Mac with Spotlight use spotlight_find with query. "
    "To say what Sunny learned from earlier reading use learned_recall. "
    "To save the last summary, with its image and flow chart, use summary_download. "
    "To save the last summary to Notes use summary_note. Always ask before saving it. "
    "To answer a question about the article or summary just read use page_ask with question. "
    "To read or summarize a PDF use pdf_read with action read or summarize. "
    "To read or summarize an image or screenshot use image_read with action read or summarize. "
    "To read or summarize a Word, text, or markdown document use doc_read with action read or summarize. "
    "To write code from the article just read use article_code. "
    "To redo the last edit use redo_thing. To read the page aloud use page_aloud. "
    "To show the desktop, change desktop, or split the screen use desktop_thing with action show, next, previous, or split. "
    "To calculate a short expression use calculate_thing with expression. To say this Mac's IP address use ip_address. "
    "To translate the selected text use translate_selection with lang. "
    "To print a document use print_document. Always ask before printing. "
    "To copy a file to the Desktop use copy_desktop. To AirDrop a file use airdrop_file. Always ask before AirDrop. "
    "To close the window in front use window_close. Always ask before closing it. "
    "To clear the clipboard use clipboard_clear. To screenshot the whole screen or a selection use screenshot_ahead with mode screen or selection. "
    "To move the window to the other display use window_display. To eject a disk use eject_disk. "
    "To change keyboard brightness use keyboard_light with value up, down, or set and level. "
    "To create a folder use folder_make with name. To copy a file beside itself or to Downloads use file_copy with dest beside or downloads. "
    "To say what was downloaded today use downloads_today. To open a website use open_site with url. "
    "To open a new browser window or reader mode use browser_ahead with action new_window or reader. "
    "To check unread mail, mark mail read, or archive mail use mail_ahead with action unread, read, or archive. Always ask before archive. "
    "To check unread Messages use messages_unread. To cancel a meeting use meeting_cancel with when. Always ask before canceling. "
    "To quiz the article just read use article_quiz. To show that quiz answer use quiz_answer. "
    "To save the code from the article use article_code_save. To explain or debug the error in front use error_explain with mode explain or debug. "
    "To convert currency use currency_convert with amount, source, and target. To say how long until a time use time_until with when. "
    "To generate a password use password_make. "
    "To set volume or brightness to a number use system_thing with action volume or brightness, value set, and level. "
    "To quit the app in front use quit_front. Always ask first. To turn the display off use display_off. "
    "To open Launchpad use open_launchpad. To open Notification Center use notification_center. To show hidden files use hidden_files. "
    "To start or stop a stopwatch use stopwatch with action start or stop. To say if Bluetooth or Wi-Fi is on use radio_status. "
    "To say what is using the CPU use cpu_users. To ask for a new file name use rename_ask. To say where a file is use where_file. "
    "To zip a file use compress_file. To copy a file to Documents use copy_documents. To say yesterday's downloads use downloads_yesterday. "
    "To save the image in front use save_image. To read text in an image use image_ocr. To rotate an image use image_rotate. "
    "To say the page title use page_title. To save the page as HTML use page_html. To make the text bigger use text_bigger. "
    "To open a blank email use mail_blank. To delete the selected email use mail_delete. Always ask first. "
    "To ask what to say in a message use message_ask with who. To move a meeting use meeting_move with when. Always ask first. "
    "To save the selection to Notes use selection_note. Always ask first. "
    "To say what code does use code_explain. To extract article steps use article_steps. To run Python code use code_run. Always ask first. "
    "To count days until a weekday use days_until with when. To define a word use define_word. To translate a phrase use translate_text. To flip a coin use coin_flip. "
    "To keep Do Not Disturb on until a time use dnd_until with when. To say battery health use battery_health. To say free memory use memory_free. To say the macOS version use macos_version. To say if the charger is connected use charger_status. "
    "To mute or unmute the microphone use mic_mute with value mute or unmute. To restart Finder use finder_restart. To open Spotlight use open_spotlight. "
    "To play, go next, or skip 10 seconds use media_bare with action play, next, or skip. To turn captions on or play the next video use video_extra with action captions or next. "
    "To open history or bookmarks, or find the next or previous match, use browser_extra with action history, bookmarks, find_next, or find_previous. "
    "To download the page use page_download. To split a PDF use pdf_split. To compress a PDF use pdf_compress. To say the largest download use largest_file. To count words in a file use word_count. To append text to a file use file_append with text and name. "
    "To repeat the last reply use say_again. To speak slower or faster use speech_rate with value slower or faster. To say the time in a city use time_in with city. To say the date of a day use day_of with when. "
    "To roll a die use die_roll. To pick a random number use random_number with low and high. To convert km, miles, kg, or pounds use unit_convert with amount, source, and target. "
    "To spell a word use spell_word with word. To say a synonym use synonym_word with word. To uppercase or lowercase the selection use selection_case with value upper or lower. "
    "To say this Mac's name use mac_name. To say how long it has been on use mac_uptime. To say what is using memory use memory_users. To list USB devices use usb_devices. To say if AirPods are connected use airpods_status. "
    "To wake the display use display_wake. To force quit the app in front use force_quit. Always ask first. To log out use log_out. Always ask first. "
    "To open a Finder window use finder_window. To open the emoji picker use emoji_picker. To open the app switcher use app_switcher. To open Activity Monitor use activity_monitor. To open Wi-Fi settings use wifi_settings. "
    "To say recent downloads use downloads_recent. To reveal Downloads use downloads_reveal. To rename the latest download use download_rename. To cancel the alarm use alarm_cancel. To start a 25 minute focus session use pomodoro. "
    "To make the text smaller use text_smaller. To speak the selection use speak_selection. To shuffle or repeat Music use music_extra with action shuffle or repeat. "
    "To open a private window, reset zoom, or hard reload use browser_later with action private, reset_zoom, or hard_reload. To stop a screen recording use record_stop. To start dictation use dictation_start. "
    "To crop, resize, or convert an image use image_edit with action crop, resize, pdf, or jpeg. To merge the newest PDFs use pdf_merge_these. To password protect a PDF use pdf_lock. "
    "To search Mail use mail_search with query. To mark all Mail read use mail_mark_all. To read the latest note use note_latest. To delete the last note use note_delete_last. Always ask first. To delete a reminder use reminder_delete with query. Always ask first. "
    "To open a file in Preview use open_preview. To translate an image use image_translate. To show the Dock use show_dock. To show Sunny use show_sunny. To count up use count_to with n. To open Desktop, Calculator, or Clock use open_place with place. "
    "To say the date use date_ask with when today, tomorrow, or yesterday. To cancel the next meeting use meeting_cancel_next. Always ask first. To forward or flag the email use mail_forward or mail_flag. To say a 15 percent tip use tip_calc with amount. "
    "To solve a development, maths, science, or reasoning task, or to research a task and then solve it, use think_task with kind dev, math, science, solve, or research and question. "
    "To create a working HTML or Python app file use build_app with kind html or python and request. Always ask first. "
    "To bring an already open app to the front use switch_screen with target. "
    "times is how many scrolls, when they say twice or three times. "
    "If the state says a website is open, a short topic is most likely a search on that site (browse_web). "
    "If the request is chit-chat or impossible, call the 'help' tool. "
    "Answer only with the tool call: never write any other text."
)


def _post_json(url: str, payload: Dict[str, object], timeout: float) -> Dict[str, object]:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _intent_from_call(name: str, args: Dict[str, object], categories: Sequence[str]) -> Optional[AgentIntent]:
    """Validate a tool call against the registry and convert to an AgentIntent."""
    name = (name or "").strip().lower()
    legacy = {"search": "search", "activate": "activate"}
    if name not in TOOL_SPECS and name not in legacy:
        return None
    args = dict(args or {})

    def _f(key: str) -> float:
        try:
            return max(0.0, float(args.get(key) or 0))
        except (TypeError, ValueError):
            return 0.0

    def _s(key: str) -> str:
        return str(args.get(key) or "").strip()

    if name == "pause":
        mins = int(_f("minutes"))
        return AgentIntent("pause", arg_seconds=mins * 60, reply=_s("reply"), source="llm")
    if name == "search":
        from dropsort.agent.rules_nlu import clean_query

        q = clean_query(_s("query"), _s("file_type")) or _s("query")
        if not q:
            return None
        return AgentIntent(
            "search",
            query=q,
            args={"query": q, "days": _f("period_days"), "file_type": _s("file_type"), "period_label": ""},
            source="llm",
        )
    if name == "recent_activity":
        d = _f("period_days") or 1
        return AgentIntent("recent_activity", args={"days": d, "label": "today" if d <= 1 else f"in the last {int(d)} days"}, source="llm")
    if name == "open_last":
        return AgentIntent("open_last", args={"query": _s("query"), "file_type": _s("file_type"), "reveal": bool(args.get("reveal"))}, source="llm")
    if name == "move_files":
        dest = _s("destination")
        if not dest:
            return None
        cat, sub, existing = match_destination(dest, categories)
        return AgentIntent(
            "move_files",
            args={
                "days": _f("period_days"),
                "period_label": "",
                "file_type": _s("file_type"),
                "query": _s("query"),
                "category": cat,
                "subcategory": sub,
                "existing": existing,
                "use_last_result": bool(args.get("use_last_result")),
            },
            source="llm",
        )
    if name == "create_rule":
        kw, dest = _s("keyword"), _s("destination")
        if not kw or not dest:
            return None
        cat, sub, existing = match_destination(dest, categories)
        return AgentIntent("create_rule", args={"keyword": kw.lower(), "category": cat, "subcategory": sub, "existing": existing}, source="llm")
    if name == "open_file" and not (_s("query") or _s("file_type")):
        return None
    if name in ("ask_total", "summarize", "bundle_files", "trash_files", "rename_file", "open_with", "share_file", "watch_for", "open_file"):
        from dropsort.agent.rules_nlu import APP_NAMES, parse_month_window

        out: Dict[str, object] = {
            "query": _s("query"),
            "file_type": _s("file_type"),
            "days": _f("period_days"),
            "period_label": "",
            "start": "",
            "end": "",
            "older_than_days": int(_f("older_than_days")),
        }
        if _s("month"):
            st, en, lab = parse_month_window("in " + _s("month"))
            out.update(start=st, end=en, period_label=lab)
        if name == "bundle_files":
            out.update(zip=bool(args.get("zip")), name=_s("name"))
        if name == "rename_file":
            if not _s("new_name"):
                return None
            out["new_name"] = _s("new_name")
        if name == "open_with":
            app = _s("app")
            if not app:
                return None
            out["app"] = APP_NAMES.get(app.lower(), app)
        if out["query"] and name not in ("rename_file",):
            from dropsort.agent.rules_nlu import clean_query, parse_file_type

            if not out["file_type"]:
                out["file_type"] = parse_file_type(str(out["query"]))
            out["query"] = clean_query(str(out["query"]), str(out["file_type"]))
        if name == "open_file" and not (out["query"] or out["file_type"]):
            return None
        if name == "trash_files" and not (out["query"] or out["file_type"] or out["older_than_days"]):
            return None  # never let the model trash "everything"
        if name == "ask_total" and not out["query"]:
            out["keywords"] = ["invoice", "receipt", "bill", "statement"]
        return AgentIntent(name, args=out, source="llm")
    if name == "create_document":
        from dropsort.agent.tools_docs import FORMATS, KINDS

        kind = _s("kind").lower()
        if kind not in KINDS:
            kind = "document"
        out4: Dict[str, object] = {"kind": kind}
        for key in ("purpose", "name"):
            if _s(key):
                out4[key] = _s(key)
        if _s("format").lower() in FORMATS:
            out4["format"] = FORMATS[_s("format").lower()]
        if args.get("from_results"):
            out4.update(kind="tracker", from_results=True)
        return AgentIntent("create_document", args=out4, source="llm")
    if name in ("reminder_add", "event_add", "reminder_list", "calendar_list", "calendar_free", "reminder_done",
                "timer_start", "timer_status", "timer_cancel", "note_add", "note_find"):
        from dropsort.agent.tools_life import _window
        from dropsort.agent.when import parse_when

        when = _s("when")
        if name in ("reminder_add", "event_add"):
            if not _s("title"):
                return None
            out6: Dict[str, object] = {"title": _s("title")[:1].upper() + _s("title")[1:]}
            w = parse_when(when) if when else None
            if w is not None and w.at is not None:
                out6.update(at=w.at.isoformat(), has_time=w.has_time, in_past=w.in_past)
            if name == "event_add":
                out6["minutes"] = int(_f("minutes") or (w.duration.total_seconds() // 60 if w and w.duration else 60))
            return AgentIntent(name, args=out6, source="llm")
        if name in ("reminder_list", "calendar_list"):
            start, end, label = _window(when, default_today=(name == "calendar_list"))
            return AgentIntent(name, args={"start": start.isoformat() if start else "", "end": end.isoformat() if end else "", "label": label}, source="llm")
        if name == "calendar_free":
            w = parse_when(when or "today")
            at = w.at or datetime.now()
            start, end = (at, at + timedelta(hours=1)) if w.has_time else (at.replace(hour=0, minute=0), at.replace(hour=0, minute=0) + timedelta(days=1))
            return AgentIntent(name, args={"start": start.isoformat(), "end": end.isoformat(), "has_time": w.has_time}, source="llm")
        if name == "timer_start":
            mins = _f("minutes")
            return AgentIntent(name, args={"seconds": int(mins * 60), "label": _s("label")}, source="llm") if mins > 0 else None
        if name == "reminder_done" and not _s("query"):
            return None
        return AgentIntent(name, args={k: _s(k) for k in ("query", "body", "label") if _s(k)}, source="llm")
    if name == "draft_email":
        return AgentIntent("draft_email", args={"to": _s("to"), "about": _s("about"), "body": _s("body"),
                                                "attach_results": bool(args.get("attach_results"))}, source="llm")
    if name in ("doc_add_item", "doc_remove_item", "doc_check_item"):
        if not _s("item"):
            return None
        out5: Dict[str, object] = {"item": _s("item"), "target": _s("target")}
        if name == "doc_check_item":
            out5["done"] = bool(args.get("done", True))
        return AgentIntent(name, args=out5, source="llm")
    if name == "browse_web":
        from dropsort.agent.tools_browse import SITES, _BROWSER_ALIASES

        site, query = _s("site").lower() or "google", _s("query")
        if site not in SITES:
            site = "google"
        if not query and not _s("site"):
            return None
        browser = re.sub(r"\s+browser$", "", _s("browser").lower())
        return AgentIntent("browse_web", args={"browser": _BROWSER_ALIASES.get(browser, ""), "site": site, "query": query,
                                               "home_only": not query}, source="llm")
    if name == "point_screen":
        if not _s("target"):
            return None
        return AgentIntent("point_screen", args={"target": _s("target")}, source="llm")
    if name == "click_screen":
        if not _s("target"):
            return None
        return AgentIntent("click_screen", args={"target": _s("target")}, source="llm")
    if name == "type_screen":
        if not _s("text"):
            return None
        return AgentIntent("type_screen", args={"text": _s("text"), "field": _s("field")}, source="llm")
    if name == "press_key":
        key = _s("key").lower()
        if key in {"enter", "return"}:
            key = "return"
        if key not in {"return", "tab", "escape", "delete", "backspace"}:
            return None
        if key == "backspace":
            key = "delete"
        return AgentIntent("press_key", args={"key": key}, source="llm")
    if name == "reload_screen":
        return AgentIntent("reload_screen", source="llm")
    if name == "switch_screen":
        if not _s("target"):
            return None
        return AgentIntent("switch_screen", args={"target": _s("target")}, source="llm")
    if name == "tab_screen":
        action = _s("action").lower() or "new"
        if action not in {"new", "close", "next", "previous"}:
            return None
        return AgentIntent("tab_screen", args={"action": action}, source="llm")
    if name == "read_screen":
        return AgentIntent("read_screen", source="llm")
    if name == "edit_screen":
        action = _s("action").lower() or "copy"
        if action not in {"select_all", "copy", "paste", "cut"}:
            return None
        return AgentIntent("edit_screen", args={"action": action}, source="llm")
    if name == "view_screen":
        action = _s("action").lower()
        if action not in {"zoom_in", "zoom_out", "fullscreen", "exit_fullscreen"}:
            return None
        return AgentIntent("view_screen", args={"action": action}, source="llm")
    if name == "media_screen":
        action = _s("action").lower()
        if action not in {"play", "pause", "mute", "unmute"}:
            return None
        return AgentIntent("media_screen", args={"action": action}, source="llm")
    if name == "drag_screen":
        if not _s("source") or not _s("dest"):
            return None
        return AgentIntent("drag_screen", args={"source": _s("source"), "dest": _s("dest")}, source="llm")
    if name == "system_thing":
        action = _s("action").lower()
        if action not in {"volume", "brightness", "wifi", "dnd", "battery", "lock"}:
            return None
        sys_args = {"action": action, "value": _s("value")}
        if _s("value") == "set" and action in {"volume", "brightness"}:
            try:
                sys_args["level"] = max(0, min(100, int(args.get("level"))))
            except (TypeError, ValueError):
                return None
        if action == "brightness" and sys_args.get("value") != "set":
            direction = _s("value").lower()
            if direction in {"up", "increase", "raise", "brighter", "higher"}:
                sys_args["value"] = "up"
            elif direction in {"down", "reduce", "lower", "decrease", "dimmer", "dim"}:
                sys_args["value"] = "down"
            else:
                return None
            try:
                sys_args["steps"] = max(1, min(8, int(args.get("steps") or 1)))
            except (TypeError, ValueError):
                sys_args["steps"] = 1
        return AgentIntent("system_thing", args=sys_args, source="llm")
    if name in {
        "mac_next", "browser_next", "screen_next", "file_next", "alarm_set",
        "call_person", "spotlight_find", "learned_recall", "summary_download", "summary_note", "page_ask", "pdf_read", "image_read", "doc_read",
        "article_code", "redo_thing", "page_aloud", "desktop_thing", "calculate_thing", "ip_address",
        "translate_selection", "print_document", "copy_desktop", "airdrop_file",
        "window_close", "clipboard_clear", "screenshot_ahead", "window_display", "eject_disk",
        "keyboard_light", "folder_make", "file_copy", "downloads_today", "open_site", "browser_ahead",
        "mail_ahead", "messages_unread", "meeting_cancel", "article_quiz", "quiz_answer",
        "article_code_save", "error_explain", "currency_convert", "time_until", "password_make",
        "quit_front", "display_off", "open_launchpad", "notification_center", "hidden_files", "stopwatch",
        "radio_status", "cpu_users", "rename_ask", "where_file", "compress_file", "copy_documents",
        "downloads_yesterday", "save_image", "image_ocr", "image_rotate", "page_title", "page_html",
        "text_bigger", "mail_blank", "mail_delete", "message_ask", "meeting_move", "selection_note",
        "code_explain", "article_steps", "code_run", "days_until", "define_word", "translate_text", "coin_flip",
        "dnd_until", "battery_health", "memory_free", "macos_version", "charger_status", "mic_mute", "finder_restart",
        "open_spotlight", "media_bare", "video_extra", "browser_extra", "page_download", "pdf_split", "pdf_compress",
        "largest_file", "word_count", "file_append", "say_again", "speech_rate", "time_in", "day_of", "die_roll",
        "random_number", "unit_convert", "spell_word", "synonym_word", "selection_case",
        "mac_name", "mac_uptime", "memory_users", "usb_devices", "airpods_status", "display_wake", "force_quit",
        "log_out", "finder_window", "emoji_picker", "app_switcher", "activity_monitor", "wifi_settings",
        "downloads_recent", "downloads_reveal", "download_rename", "alarm_cancel", "pomodoro", "text_smaller",
        "speak_selection", "music_extra", "browser_later", "record_stop", "dictation_start", "image_edit",
        "pdf_merge_these", "pdf_lock", "mail_search", "mail_mark_all", "note_latest", "note_delete_last",
        "reminder_delete", "open_preview", "image_translate", "show_dock", "show_sunny", "count_to", "open_place",
        "date_ask", "meeting_cancel_next", "mail_forward", "mail_flag", "tip_calc", "think_task", "build_app", "open_built", "revise_built", "choose_design",
    }:
        passed = {key: args[key] for key in args if isinstance(args.get(key), (str, int, float, bool))}
        if name in {"mac_next", "browser_next", "screen_next", "file_next"} and not passed.get("action"):
            return None
        if name == "alarm_set" and not passed.get("when"):
            return None
        if name == "call_person" and not passed.get("who"):
            return None
        if name == "spotlight_find" and not passed.get("query"):
            return None
        if name == "page_ask" and not passed.get("question"):
            return None
        if name == "pdf_read" and not passed.get("action"):
            return None
        if name == "image_read" and not passed.get("action"):
            return None
        if name == "doc_read" and not passed.get("action"):
            return None
        if name == "desktop_thing" and not passed.get("action"):
            return None
        if name == "calculate_thing" and not passed.get("expression"):
            return None
        return AgentIntent(name, args=passed, source="llm")
    if name == "send_email":
        return AgentIntent("send_email", source="llm")
    if name == "nav_screen":
        direction = _s("direction").lower() or "back"
        if direction not in {"back", "forward"}:
            return None
        return AgentIntent("nav_screen", args={"direction": direction}, source="llm")
    if name == "scroll_screen":
        direction = _s("direction").lower()
        if direction not in {"down", "up", "top", "bottom"}:
            return None
        amount = _s("amount").lower() or ("edge" if direction in {"top", "bottom"} else "step")
        if amount not in {"step", "page", "edge"}:
            amount = "step"
        try:
            times = int(args.get("times") or 1)
        except (TypeError, ValueError):
            times = 1
        scroll_args = {"direction": direction, "amount": amount}
        if times > 1 and amount != "edge":
            scroll_args["times"] = max(2, min(8, times))
        return AgentIntent("scroll_screen", args=scroll_args, source="llm")
    if name in ("launch_thing", "close_thing"):
        if not _s("target"):
            return None
        out7: Dict[str, object] = {"target": _s("target")}
        if name == "launch_thing":
            out7["kind"] = _s("kind") if _s("kind") in ("app", "place", "url", "path") else "auto"
        return AgentIntent(name, args=out7, source="llm")
    if name.startswith("sheet_") or name == "edit_replace":
        from dropsort.agent.rules_nlu import _file_ref, normalize as _norm

        out3: Dict[str, object] = {"query": _file_ref(_norm(_s("query")))}
        for key in ("column", "new_name", "value", "find", "replace", "kind", "format", "sheet"):
            if _s(key):
                out3[key] = _s(key)
        op = _s("op")
        if op:
            out3["op"] = op
        if "descending" in args:
            out3["descending"] = bool(args.get("descending"))
        spec = TOOL_SPECS[name]
        if any(not out3.get(r) for r in spec.required):
            return None  # missing a required detail: let the rules / fallback answer instead
        return AgentIntent(name, args=out3, source="llm")
    if name in ("folder_info", "open_folder"):
        kind = _s("kind") or ("contents" if _s("folder") and name == "folder_info" else "count")
        if name == "open_folder" and not _s("folder"):
            return None
        return AgentIntent(name, args={"kind": kind, "place": _s("folder")}, source="llm")
    if name == "count_files":
        from dropsort.agent.rules_nlu import parse_month_window

        out2: Dict[str, object] = {
            "query": _s("query"), "file_type": _s("file_type"), "days": _f("period_days"),
            "period_label": "", "start": "", "end": "", "category": "", "subcategory": None, "place": "",
        }
        if _s("month"):
            st, en, lab = parse_month_window("in " + _s("month"))
            out2.update(start=st, end=en, period_label=lab)
        if _s("folder"):
            cat, sub, existing = match_destination(_s("folder"), categories)
            if existing:
                out2.update(category=cat, subcategory=sub)
            else:
                out2["place"] = _s("folder")
        return AgentIntent("count_files", args=out2, source="llm")
    return AgentIntent(name, reply=_s("reply"), source="llm")


def parse_with_ollama(
    raw_text: str,
    *,
    url: str,
    model: str,
    categories: Sequence[str] = (),
    state_summary: str = "",
    history: Sequence[Tuple[str, str]] = (),
    timeout: float = 8.0,
) -> Optional[AgentIntent]:
    """Ask local Ollama to pick a tool. Returns None on any failure or invalid answer."""
    messages: List[Dict[str, str]] = [{"role": "system", "content": SYSTEM_PROMPT}]
    ctx = []
    if state_summary:
        ctx.append(f"Current state: {state_summary}")
    if categories:
        ctx.append("Existing folders: " + ", ".join(list(categories)[:40]))
    if ctx:
        messages.append({"role": "system", "content": "\n".join(ctx)})
    for user_msg, agent_reply in list(history)[-3:]:
        messages.append({"role": "user", "content": user_msg})
        messages.append({"role": "assistant", "content": agent_reply})
    messages.append({"role": "user", "content": raw_text.strip()})

    payload = {
        "model": model,
        "messages": messages,
        # The system prompt and tool list come first and never change, so Ollama reuses its cache of them
        # (0.3 s instead of ~16 s to read ~3,800 tokens); only the short request at the end is new.
        "tools": ollama_tool_schemas(),
        "stream": False,
        "think": False,
        "keep_alive": "30m",
        # A tool call is ~15-40 tokens; the cap stops a model from rambling for 20 seconds first.
        # num_ctx: the instructions + ~65 tool descriptions are ~5,000 tokens. Ollama's default context is smaller
        # and silently cuts the prompt, so the model can't see the tools and chats instead of calling one.
        "options": {"temperature": 0.0, "num_predict": 120, "num_ctx": 8192},
    }
    try:
        data = _post_json(url.rstrip("/") + "/api/chat", payload, timeout)
    except Exception:
        return None

    msg = data.get("message") if isinstance(data, dict) else None
    if isinstance(msg, dict):
        for call in msg.get("tool_calls") or []:
            fn = (call or {}).get("function") or {}
            fargs = fn.get("arguments") or {}
            if isinstance(fargs, str):
                try:
                    fargs = json.loads(fargs)
                except Exception:
                    fargs = {}
            intent = _intent_from_call(str(fn.get("name") or ""), fargs, categories)
            if intent is not None:
                return intent
        content = str(msg.get("content") or "")
    else:
        # Older /api/generate style or models without tool support that answer in JSON
        content = str(data.get("response") or "") if isinstance(data, dict) else ""

    try:
        parsed = json.loads(content or "{}")
    except Exception:
        return None
    if not isinstance(parsed, dict):
        return None
    action = str(parsed.get("action") or parsed.get("tool") or "")
    args = parsed.get("arguments") if isinstance(parsed.get("arguments"), dict) else parsed
    intent = _intent_from_call(action, dict(args), categories)
    if intent is not None and action == "search" and not intent.query:
        return None
    return intent


_SMART_ASK = re.compile(
    r"(?:"
    r"\b(?:code|coding|python|javascript|typescript|java|rust|swift|sql|function|bug|debug|"
    r"implement|refactor|algorithm|compile|stack ?trace)\b|"
    r"\b(?:math|maths|equation|calculate|solve|integral|derivative|algebra|geometry|"
    r"physics|chemistry|biology|science|formula)\b|"
    r"\b(?:explain|why|how does|how do|what is|what's|whats|define|compare|difference between)\b|"
    r"\b(?:write|draft|essay|proposal|letter|document|paragraph|rewrite|proofread)\b|"
    r"\b(?:think|reason|solution|problem|prove|analyse|analyze|plan|research|look up)\b|"
    r"\b(?:scan|ocr|screenshot|read this|what does this)\b"
    r")",
    re.I,
)


def needs_smart_answer(text: str) -> bool:
    """True when the request needs the stronger model: coding, study, writing, or a long question."""
    cleaned = " ".join((text or "").split())
    if not cleaned:
        return False
    if len(cleaned.split()) >= 12:
        return True
    return bool(_SMART_ASK.search(cleaned))


def _strip_thinking(text: str) -> str:
    cleaned = re.sub(r"<think>.*?</think>", "", text or "", flags=re.I | re.S)
    cleaned = re.sub(r"<\|channel>thought\n.*?<channel\|>", "", cleaned, flags=re.S)
    cleaned = re.sub(
        r"<\|start\|>assistant<\|channel\|>analysis.*?<\|channel\|>final<\|message\|>",
        "",
        cleaned,
        flags=re.S,
    )
    return cleaned.strip()


def answer_with_ollama(
    text: str,
    *,
    url: str,
    model: str,
    facts: str = "",
    history: Sequence[Tuple[str, str]] = (),
    timeout: float = 180.0,
    think: Any = True,
    predict: int = 900,
    context: int = 4096,
) -> Optional[str]:
    """A real local answer for coding, writing, maths, science, and problem solving."""
    past = "\n".join(f"User: {u}\nSunny: {a}" for u, a in list(history)[-4:])
    fact_block = f"Known facts (use only if relevant, never invent):\n{facts}\n\n" if (facts or "").strip() else ""
    system = (
        "You are Sunny, a local assistant on this Mac. Answer the user directly and usefully. "
        "For coding, give the fix and a short explanation. For maths and science, show the working and the result. "
        "For writing, produce the document text. For a problem, give a clear solution and the next step. "
        "Stay on the conversation so far. Do not claim you changed files unless the user asked you to explain a change. "
        "No emoji."
    )
    user = f"{fact_block}{past}\nUser: {text.strip()}\nSunny:"
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user.strip()},
        ],
        "stream": False,
        "think": think if isinstance(think, str) else bool(think),
        "keep_alive": "5m",
        "options": {"temperature": 0.3, "num_predict": int(predict), "num_ctx": int(context)},
    }
    try:
        data = _post_json(url.rstrip("/") + "/api/chat", payload, timeout)
    except Exception:
        return None
    msg = data.get("message") if isinstance(data, dict) else None
    content = ""
    if isinstance(msg, dict):
        content = str(msg.get("content") or "")
    if not content and isinstance(data, dict):
        content = str(data.get("response") or "")
    out = _strip_thinking(content)
    return out or None


def think_setting_for(model: str, wanted: bool):
    from dropsort.agent.model_pick import think_setting

    return think_setting(model, wanted)


def summarize_with_ollama(text: str, filename: str, *, url: str, model: str, timeout: float = 25.0) -> Optional[str]:
    """2–3 sentence summary of a document's text using local Ollama; None on failure."""
    prompt = (
        "Summarize this document for a busy person in at most 3 short sentences. "
        "Mention what it is, who it involves, key amounts and dates. No preamble.\n\n"
        f"File name: {filename}\n\n{text[:6000]}"
    )
    payload = {
        "model": model,
        "prompt": prompt,
        "stream": False,
        "think": think_setting_for(model, False),
        "keep_alive": "10m",
        "options": {"temperature": 0.2},
    }
    try:
        data = _post_json(url.rstrip("/") + "/api/generate", payload, timeout)
    except Exception:
        return None
    out = str(data.get("response") or "").strip() if isinstance(data, dict) else ""
    out = _strip_thinking(out)
    return out or None


def converse_with_ollama(
    text: str,
    *,
    facts: str = "",
    history: Sequence[Tuple[str, str]] = (),
    url: str,
    model: str,
    timeout: float = 12.0,
) -> Optional[str]:
    """ONE short natural sentence responding to off-script requests. The app adds a real offer itself,
    so the model never gets to describe (or invent) DropSort's abilities."""
    past = "\n".join(f"User: {u}\nDropSort: {a}" for u, a in list(history)[-2:])
    fact_block = f"Known facts (use only if relevant, never invent):\n{facts}\n\n" if (facts or "").strip() else ""
    prompt = (
        "You are Sunny, DropSort's friendly assistant that organizes files on the user's computer. "
        "Respond to the user with ONE short, warm sentence (under 14 words) in plain text. "
        "Do not offer help, do not suggest anything, do not ask questions. No emoji, no exclamation marks. "
        "Never say 'I'm not capable' or 'as an AI'. Never invent facts.\n"
        f"{fact_block}"
        "Examples:\n"
        "User: what's the weather like\nDropSort: I can't check the weather from here.\n"
        "User: tell me a joke\nDropSort: Jokes aren't really my strong suit.\n"
        "User: order me a pizza\nDropSort: Ordering food is outside what I do.\n"
        "User: do you like your job\nDropSort: I do, tidy folders make me happy.\n"
        "User: you're slow\nDropSort: Sorry about that, I'll keep it quick.\n\n"
        f"{past}\nUser: {text}\nDropSort:"
    )
    payload = {
        "model": model,
        "prompt": prompt,
        "stream": False,
        "think": False,
        "keep_alive": "10m",
        "options": {"temperature": 0.3, "num_predict": 40},
    }
    try:
        data = _post_json(url.rstrip("/") + "/api/generate", payload, timeout)
    except Exception:
        return None
    out = str(data.get("response") or "").strip() if isinstance(data, dict) else ""
    return tidy_chat_sentence(out)


def tidy_chat_sentence(out: str) -> Optional[str]:
    """Keep only the first sentence, drop any offer the model slipped in, soften stock phrasing."""
    out = out.split("\nUser:")[0].strip().strip('"').replace("!", ".")
    out = re.split(r"(?<=[.?])\s", out, maxsplit=1)[0].strip()
    out = re.sub(r",?\s+(?:but|though|however)\s+I\s+(?:can|could)\b.*$", ".", out, flags=re.I)
    out = re.sub(r"^(?:I'?m|I am) not (?:capable of|able to|designed to|programmed to)\b.*$", "That's outside what I do.", out, flags=re.I)
    out = re.sub(r"\bAs an AI[^,.]*[,.]\s*", "", out, flags=re.I).strip()
    if not out or re.match(r"^(?:I can(?!'t|not| ?not\b)|I could|Would you|Do you|Shall I|Let me)\b", out, flags=re.I) or len(out) > 140:
        return None
    if not out.endswith((".", "?")):
        out += "."
    return out[:1].upper() + out[1:]

"""Create a working HTML or Python app when the user asks Sunny to build one."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Optional

from dropsort.agent.rules_nlu import AgentIntent
from dropsort.agent.tools import ToolResult, ToolSpec

TOOL_SPECS_BUILD = {
    "build_app": ToolSpec(
        "build_app",
        "Create a working HTML or Python app file. Always ask first.",
        {"kind": {"type": "string"}, "request": {"type": "string"}},
        ("request",),
        risky=True,
        always_confirm=True,
    ),
    "open_built": ToolSpec(
        "open_built",
        "Open an HTML or Python file Sunny just created.",
        {"name": {"type": "string"}},
        ("name",),
    ),
    "revise_built": ToolSpec(
        "revise_built",
        "Change the website or app Sunny just created. Always ask first.",
        {"request": {"type": "string"}, "path": {"type": "string"}},
        ("request",),
        risky=True,
        always_confirm=True,
    ),
    "choose_design": ToolSpec(
        "choose_design",
        "Use the website direction the user picked after research.",
        {"choice": {"type": "string"}},
        ("choice",),
    ),
}

_BUILD = re.compile(
    r"^(?:please\s+)?(?:can you\s+|could you\s+)?(?:create|make|build|write|generate)\s+"
    r"(?:me\s+)?(?:a\s+|an\s+)?(?P<rest>.+)$"
)


def parse_open_built(cmd: str, raw: str = "") -> Optional[AgentIntent]:
    source = (raw or cmd or "").strip()
    match = re.match(r"^(?:please\s+)?open\s+(?:the\s+)?(?P<name>[^\s]+\.(?:html|htm|py))$", source, flags=re.I)
    if not match:
        return None
    return AgentIntent("open_built", args={"name": Path(match.group("name")).name})


def parse_build(cmd: str, raw: str = "") -> Optional[AgentIntent]:
    text = " ".join((cmd or "").strip().split())
    match = _BUILD.match(text)
    if not match:
        return None
    rest = match.group("rest")
    if re.search(r"\b(?:todo list|to do list|checklist|shopping list)\b", rest) and not re.search(
        r"\b(?:html|web|app)\b", rest
    ):
        return None
    html_ask = bool(re.search(r"\b(?:html|web ?page|web app|website)\b", rest))
    app_ask = bool(re.search(r"\bapp\b", rest))
    python_ask = bool(re.search(r"\bpython\b", rest) and app_ask)
    if not (html_ask or app_ask or python_ask):
        return None
    if re.search(r"\b(?:folder|document|word|spreadsheet)\b", rest):
        return None
    kind = "python" if python_ask and not html_ask else "html"
    return AgentIntent("build_app", args={"kind": kind, "request": " ".join((raw or cmd).split())})


def followup_edit(raw: str, host: Any, session: Any) -> Optional[AgentIntent]:
    path = screen_file(host, session) or last_created(host, session)
    if path is None or path.suffix.lower() not in {".html", ".htm", ".py"}:
        return None
    text = " ".join((raw or "").lower().split())
    if not text or text in {"yes", "no", "confirm", "cancel"}:
        return None
    if not re.search(
        r"\b(?:css|stylesheet|styles?|motion|animation|animate|animated|interactive|javascript|hover|transition|layout|responsive|font|fonts|colour|color|background|button|buttons|navbar|modal)\b"
        r"|\bmake (?:it|this|the (?:page|site|website|app)) (?:look |feel )?(?:better|nicer|modern|interactive|like)\b"
        r"|\b(?:free images?|real (?:car )?site|homepage)\b"
        r"|\b(?:change|update|improve|restyle) (?:it|this|the (?:page|site|website|app|design))\b",
        text,
    ):
        return None
    return AgentIntent("revise_built", args={"request": " ".join((raw or "").split()), "path": str(path)})


def build_needs_confirm(intent: AgentIntent) -> Optional[str]:
    if intent.action == "revise_built":
        name = Path(str((intent.args or {}).get("path") or "the file")).name
        return f"Update {name}?"
    if intent.action != "build_app":
        return None
    name = _filename(intent)
    return f"Create {name} in Downloads?"


def run_build_app(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    args = intent.args or {}
    request = str(args.get("request") or "").strip()
    kind = str(args.get("kind") or "html")
    if not request:
        return ToolResult("What should I build?", ok=False)
    if kind == "html" and _asks_design(request) and not (args.get("choice")):
        return _ask_design(host, session, intent, request, "")
    if args.get("choice"):
        request = request + " Chosen direction: " + str(args.get("choice"))
    _say(host, "Researching how this kind of site looks.")
    body, sources, researched = _app_source(host, kind, request)
    _say(host, "Coding the page.")
    body = _finish_page(host, body, request, kind, str(args.get("choice") or ""))
    if not body:
        return ToolResult("I couldn't build that app yet.", ok=False)
    folder = Path(str(getattr(host, "downloads_dir", "") or getattr(host, "app_dir", "") or (Path.home() / "Downloads")))
    if os.environ.get("PYTEST_CURRENT_TEST") and not getattr(host, "downloads_dir", None) and not getattr(host, "app_dir", None):
        return ToolResult("I couldn't build that app yet.", ok=False)
    dest = _unique(folder / _filename(intent))
    choice = str(args.get("choice") or "")
    try:
        folder.mkdir(parents=True, exist_ok=True)
        _say(host, "Reviewing the page.")
        body = _finish_page(host, body, request, kind, choice)
        _say(host, "Finalizing " + dest.name + ".")
        dest.write_text(body if body.endswith("\n") else body + "\n", encoding="utf-8")
    except OSError:
        return ToolResult("I couldn't save that app.", ok=False)
    if session is not None:
        session.last_paths = [dest]
    _remember_created(host, dest)
    opened = _open_created(host, dest)
    look, shot = "", ""
    if kind == "html":
        body, look, shot = _review_opened(host, dest, body, request, choice, "html")
    if opened:
        said = f"Created and opened {dest.name}.\nIt is in Downloads."
    else:
        said = f"Created {dest.name} in Downloads.\nSay open {dest.name} to use it."
    if look:
        said += "\nLook: " + " ".join(look.split())[:240]
    said += "\n" + _task_footer(host, model=_task_model(host), sources=sources, researched=researched)
    return ToolResult(
        said,
        speak=f"Created {dest.name}.",
        suggestions=[("Open", f"open {dest.name}")],
        undo=lambda path=dest: _remove(path),
        images=[shot] if shot and Path(shot).is_file() else [],
    )


def run_revise_built(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    args = intent.args or {}
    path = Path(str(args.get("path") or ""))
    request = str(args.get("request") or "").strip()
    if not path.exists() or not request:
        return ToolResult("I couldn't find the file to update.", ok=False)
    try:
        original = path.read_text(encoding="utf-8")
    except OSError:
        return ToolResult(f"I couldn't read {path.name}.", ok=False)
    if path.suffix.lower() in {".html", ".htm"} and _asks_design(request + " " + path.name, original) and not args.get("choice"):
        return _ask_design(host, session, intent, request, original)
    if args.get("choice"):
        request = request + " Chosen direction: " + str(args.get("choice"))
    _say(host, f"Looking at {path.name}, the file on screen.")
    updated, model, sources = _revise_source(host, session, path, original, request)
    updated = _clean_saved(updated, path.suffix)
    if not _safe_revision(original, updated, request, path.suffix):
        _say(host, f"Finishing {path.name} and adding the CSS.")
        updated = _repair_page(original, request)
        model = model or _task_model(host)
    if not _safe_revision(original, updated, request, path.suffix):
        return ToolResult(f"I couldn't update {path.name} without breaking it. The file was left as it was.", ok=False)
    _say(host, "Reviewing the page.")
    choice = str(args.get("choice") or "")
    updated = _finish_page(
        host,
        updated,
        request + " " + original[:200],
        "python" if path.suffix == ".py" else "html",
        choice,
    )
    _say(host, "Finalizing " + path.name + ".")
    if not _safe_revision(original, updated, request, path.suffix):
        return ToolResult(f"I couldn't update {path.name} without breaking it. The file was left as it was.", ok=False)
    try:
        path.write_text(updated if updated.endswith("\n") else updated + "\n", encoding="utf-8")
    except OSError:
        return ToolResult(f"I couldn't save {path.name}.", ok=False)
    if session is not None:
        session.last_paths = [path]
    _remember_created(host, path)
    opened = _open_created(host, path)
    look, shot = "", ""
    if path.suffix.lower() in {".html", ".htm"}:
        updated, look, shot = _review_opened(
            host,
            path,
            updated,
            request + " " + original[:200],
            choice,
            "html",
            original=original,
            suffix=path.suffix,
        )
    try:
        from dropsort.agent.tools_think import _remember_solution

        _remember_solution(host, request, f"Updated {path.name} for: {request}")
    except Exception:
        pass
    if opened:
        said = f"Updated and opened {path.name}.\n"
    else:
        said = f"Updated {path.name}.\nSay open {path.name} to see it.\n"
    if look:
        said += "Look: " + " ".join(look.split())[:240] + "\n"
    said += _task_footer(host, model=model, sources=sources, researched=True)
    return ToolResult(
        said,
        speak=f"Updated {path.name}.",
        suggestions=[("Open", f"open {path.name}")],
        undo=lambda target=path, before=original: _restore(target, before),
        images=[shot] if shot and Path(shot).is_file() else [],
    )


def run_open_built(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    name = Path(str((intent.args or {}).get("name") or "")).name
    if not name:
        return ToolResult("Which file should I open?", ok=False)
    found = _find_created(host, session, name)
    if found is None:
        return ToolResult(f"I couldn't find {name} in Downloads.", ok=False)
    if not _open_created(host, found):
        return ToolResult(f"I couldn't open {found.name}.", ok=False)
    said = f"Opened {found.name}."
    return ToolResult(said, speak=said)


def _filename(intent: AgentIntent) -> str:
    args = intent.args or {}
    request = str(args.get("request") or "").lower()
    kind = str(args.get("kind") or "html")
    if "todo" in request or "to do" in request:
        stem = "todo"
    elif "calculator" in request:
        stem = "calculator"
    else:
        stem = "sunny-app"
    return stem + (".py" if kind == "python" else ".html")


def _unique(dest: Path) -> Path:
    if not dest.exists():
        return dest
    n = 2
    while True:
        candidate = dest.with_name(f"{dest.stem} {n}{dest.suffix}")
        if not candidate.exists():
            return candidate
        n += 1


def screen_file(host: Any, session: Any = None) -> Optional[Path]:
    injected = getattr(host, "screen_file", None)
    if injected:
        path = Path(str(injected))
        return path if path.exists() else None
    if os.environ.get("PYTEST_CURRENT_TEST") and not getattr(host, "allow_screen", False):
        return None
    title = ""
    app = ""
    seen = getattr(session, "last_screen", None) or {}
    title = str(seen.get("title") or "")
    app = str(seen.get("app") or "")
    try:
        from dropsort.agent.screen_look import front_window

        window = front_window()
        if window is not None:
            title = window.title or title
            app = window.app or app
    except Exception:
        pass
    url = ""
    if app in {"Google Chrome", "Safari", "Brave Browser", "Microsoft Edge"}:
        try:
            from dropsort.agent.tools_more import _page_address

            url = _page_address(app)
        except Exception:
            url = ""
    if url.startswith("file:"):
        from urllib.parse import unquote, urlparse

        path = Path(unquote(urlparse(url).path))
        if path.suffix.lower() in {".html", ".htm", ".py"} and path.exists():
            return path
    folder = Path(str(getattr(host, "downloads_dir", "") or (Path.home() / "Downloads")))
    wanted = " ".join(title.lower().split())
    if not wanted:
        return None
    for path in sorted(folder.glob("*.html"), key=lambda item: item.stat().st_mtime, reverse=True):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        match = re.search(r"<title>(.*?)</title>", text, flags=re.I | re.S)
        page_title = " ".join((match.group(1) if match else "").lower().split())
        if page_title and page_title in wanted:
            return path
    return None


def _say(host: Any, text: str) -> None:
    fn = getattr(host, "progress", None) or getattr(host, "agent_progress", None)
    if callable(fn):
        try:
            fn(text)
        except Exception:
            pass


def _repair_page(original: str, request: str) -> str:
    text = re.sub(r"^```(?:html)?\s*", "", (original or "").strip(), flags=re.I)
    text = re.sub(r"\s*```$", "", text).strip()
    title_match = re.search(r"<title>(.*?)</title>", text, flags=re.I | re.S)
    title = " ".join((title_match.group(1) if title_match else "Page").split()) or "Page"
    low = (request or "").lower()
    css = _css_for(title, low)
    if "</html>" in text.lower() and "<body" in text.lower():
        if "</style>" in text.lower():
            return re.sub(r"</style>", css + "\n</style>", text, count=1, flags=re.I)
        if "</head>" in text.lower():
            return re.sub(r"</head>", "<style>\n" + css + "\n</style>\n</head>", text, count=1, flags=re.I)
        return text
    if "car" in title.lower() or "car" in text.lower() or "car" in (request or "").lower():
        return _showcase_page(title if "car" in title.lower() else "Car Showcase", "photo")
    cars = "car" in title.lower() or "car" in text.lower()
    filters = ["All", "Sedan", "SUV", "Sports", "Electric"] if cars else ["All"]
    cards = (
        [("Sedan", "Sedan 1"), ("SUV", "SUV 1"), ("Sports", "Sports 1"), ("Electric", "Electric 1")]
        if cars
        else [("All", title)]
    )
    buttons = "".join(
        f'<button type="button" data-filter="{name}" class="{"active" if name == "All" else ""}">{name}</button>'
        for name in filters
    )
    card_html = "".join(
        f'<article class="card" data-kind="{kind}"><h3>{label}</h3><p>{kind}</p></article>'
        for kind, label in cards
    )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{title}</title>
  <style>
{css}
  </style>
</head>
<body>
  <header><h1>{title}</h1></header>
  <nav>{buttons}</nav>
  <main class="grid">{card_html}</main>
  <script>
    const buttons = document.querySelectorAll("nav button");
    const cards = document.querySelectorAll(".card");
    buttons.forEach((button) => {{
      button.addEventListener("click", () => {{
        buttons.forEach((item) => item.classList.remove("active"));
        button.classList.add("active");
        const kind = button.dataset.filter;
        cards.forEach((card) => {{
          card.hidden = kind !== "All" && card.dataset.kind !== kind;
        }});
      }});
    }});
  </script>
</body>
</html>
"""


def _finish_page(host: Any, body: str, request: str, kind: str, choice: str = "") -> str:
    text = body or ""
    if kind != "html":
        return text
    if text and not _weak_page(text, request) and (not choice or _page_passes(text, choice, request)):
        if choice:
            _learn_choice(host, request, choice)
        else:
            _learn_layout(host, request)
        return text
    needs_rebuild = bool(choice) or "car" in (request + " " + text).lower() or _missing_local_image(text) or _weak_page(text, request)
    if not needs_rebuild:
        return text
    _say(host, "Rebuilding from the chosen brief." if choice else "Rebuilding the page from the research.")
    rebuilt = _rebuild_from_brief(host, text, request, choice)
    if rebuilt and not _weak_page(rebuilt, request) and (not choice or _page_passes(rebuilt, choice, request)):
        if choice:
            _learn_choice(host, request, choice)
        else:
            _learn_layout(host, request)
        return rebuilt
    if choice or "car" in (request + " " + text).lower() or _missing_local_image(text):
        finished = _page_from_brief(request + " " + text, choice or "photo")
        if choice:
            _learn_choice(host, request, choice)
        else:
            _learn_layout(host, request)
        return finished
    return text


def _page_passes(html: str, choice: str, request: str) -> bool:
    if _weak_page(html, request):
        return False
    low = (html or "").lower()
    if choice == "dark" and "#121212" not in low and "background:#121212" not in low and "background: #121212" not in low:
        return "dark" in low or "#111" in low or "#101418" in low
    if choice == "simple" and "hero" in low and "search" not in low:
        return False
    return True


def _weak_page(html: str, request: str) -> bool:
    low = (html or "").lower()
    if "</html>" not in low or "<style" not in low or "<script" not in low:
        return True
    if _missing_local_image(html):
        return True
    topic = (request + " " + html).lower()
    if "car" in topic and ("sporty 1" in low or low.count("https://") < 3 or "search" not in low):
        return True
    return False


def _missing_local_image(html: str) -> bool:
    return bool(re.search(r"""src=["'](?!https?:|data:)[^"']+\.(?:jpg|jpeg|png|webp|gif)["']""", html or "", flags=re.I))


def _learn_layout(host: Any, request: str) -> None:
    try:
        from dropsort.agent.learned import learned_for

        learned_for(host).remember(
            "design: " + (request or "website")[:80],
            (request or "website")[:80],
            "A finished site needs a header, search, category navigation, a hero, cards with free photos, and working filters.",
        )
    except Exception:
        pass


def _asks_design(request: str, original: str = "") -> bool:
    text = (request + " " + original).lower()
    if "todo" in text and "car" not in text:
        return False
    return bool(re.search(r"\b(?:website|web page|homepage|car|css|showcase|site)\b", text))


def _ask_design(host: Any, session: Any, intent: AgentIntent, request: str, original: str) -> ToolResult:
    screen = ""
    if session is not None and isinstance(getattr(session, "last_screen", None), dict):
        screen = str(session.last_screen.get("description") or session.last_screen.get("label") or "")
    if screen:
        request = request + "\nOn screen: " + screen[:400]
        original = original or screen
    _say(host, "Researching how this kind of site looks.")
    sources, notes = _design_research(host, request, original)
    brief = _brief_from_notes(notes)
    last = _last_choice(host)
    options = [
        ("photo", "Photo homepage", "Search, a hero photo, and cards."),
        ("simple", "Simple showcase", "A lighter page with filters, free photos, and cards."),
        ("dark", "Dark gallery", "A darker gallery with large photos and the same filters."),
    ]
    lines = ["I researched a few directions for this.", "Which direction should I use?", ""]
    if brief:
        lines.extend(["Brief", brief, ""])
    if last:
        lines.extend(["Last time you chose " + last + ".", ""])
    for index, (_key, label, detail) in enumerate(options, 1):
        lines.extend([f"{index}. {label}", detail, ""])
    if sources:
        lines.append("Researched")
        lines.extend(sources[:3])
    elif notes:
        lines.append("I used the notes I already learned.")
    else:
        lines.append("Research: no pages came back, so these are the directions I can build.")
    question = "\n".join(lines)
    chips = [(label, label) for _key, label, _detail in options] + [("Cancel", "cancel")]
    if session is not None:
        session.design_ask = {
            "action": intent.action,
            "args": {**dict(intent.args or {}), "request": request},
            "options": options,
            "question": question,
            "chips": chips,
            "sources": sources,
            "notes": notes,
            "brief": brief,
        }
        _save_design_ask(host, session.design_ask)
    images = [str(path) for path in list(getattr(host, "research_images", []) or []) if Path(str(path)).is_file()]
    if session is not None and session.design_ask is not None:
        session.design_ask["images"] = images
        _save_design_ask(host, session.design_ask)
    return ToolResult(question, speak="Which direction should I use?", suggestions=chips, images=images)


def design_choice(raw: str, ask: dict) -> Optional[str]:
    text = " ".join((raw or "").lower().split())
    text = re.sub(r"\b(?:hey sunny|sunny|drop)\b", " ", text)
    text = " ".join(text.split())
    if text in {"cancel", "no", "stop", "never mind"}:
        return "cancel"
    options = list(ask.get("options") or [])
    if text in {"1", "first", "the first one", "photo", "photo homepage", "homepage", "start with homepage"}:
        return "photo"
    if text in {"2", "second", "the second one", "simple", "simple showcase"}:
        return "simple"
    if text in {"3", "third", "the third one", "dark", "dark gallery"}:
        return "dark"
    if "homepage" in text and "simple" not in text and "dark" not in text:
        return "photo"
    for key, label, _detail in options:
        if label.lower() in text or key in text:
            return key
    if text in {"yes", "ok", "okay"}:
        return ""
    from dropsort.agent.rules_nlu import parse

    action = parse(raw).action
    if action not in {"unknown", "chat", "confirm", "cancel"}:
        return None
    return ""


def run_choose_design(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    args = intent.args or {}
    ask = args.get("ask") or {}
    choice = str(args.get("choice") or "")
    stored = AgentIntent(str(ask.get("action") or ""), args=dict(ask.get("args") or {}))
    stored.args["choice"] = choice
    brief = str(ask.get("brief") or "")
    notes = str(ask.get("notes") or "")
    if brief or notes:
        stored.args["request"] = (
            str(stored.args.get("request") or "")
            + "\nChosen brief:\n"
            + (brief + "\n" + notes)[:1800]
        )
    _clear_design_ask(host)
    if stored.action == "build_app":
        return run_build_app(host, stored, session)
    if stored.action == "revise_built":
        return run_revise_built(host, stored, session)
    return ToolResult("Which direction should I use?", ok=False)


def _brief_from_notes(notes: str) -> str:
    junk = (
        "unlimited downloads",
        "one subscription",
        "stock video",
        "security verification",
        "checking your browser",
        "cloudflare",
        "sign in",
        "cookie",
        "all included",
        "millions of assets",
        "get started for free",
        "professional website design",
        "close mobile menu",
        "open mobile menu",
        "close search",
    )
    sentences = []
    for raw in re.split(r"(?<=[.!?])\s+|\n+", notes or ""):
        sentence = " ".join(raw.split())
        low = sentence.lower()
        if len(sentence) < 24 or any(word in low for word in junk):
            continue
        menu = sum(word in low for word in ("twitter", "facebook", "instagram", "linkedin", "youtube", "github", "rss"))
        if menu >= 2:
            continue
        sentences.append(sentence)
    useful = [
        sentence
        for sentence in sentences
        if re.search(r"\b(?:hero|search|card|filter|photo|gallery|navigation|layout|homepage)\b", sentence, flags=re.I)
    ]
    chosen = useful or sentences
    if not chosen:
        return "A clear header, search, category filters, a large photo, and cards."
    text = " ".join(chosen[:2])
    bits = []
    for word in ("hero", "search", "card", "filter", "photo", "gallery", "navigation"):
        if word in (notes or "").lower() and word not in bits:
            bits.append(word)
    if bits and not useful:
        return text[:180] + " Useful parts: " + ", ".join(bits) + "."
    return text[:220]


def _design_ask_path(host: Any) -> Optional[Path]:
    memory = getattr(host, "memory_store", None)
    db_path = getattr(memory, "db_path", None)
    if not db_path:
        return None
    return Path(db_path).parent / "sunny_design_ask.json"


def _save_design_ask(host: Any, ask: dict) -> None:
    path = _design_ask_path(host)
    if path is None:
        return
    try:
        import json

        path.write_text(json.dumps(ask), encoding="utf-8")
    except OSError:
        pass


def _load_design_ask(host: Any) -> Optional[dict]:
    path = _design_ask_path(host)
    if path is None or not path.exists():
        return None
    try:
        import json

        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("question") else None


def _clear_design_ask(host: Any) -> None:
    path = _design_ask_path(host)
    if path is None:
        return
    try:
        path.unlink()
    except OSError:
        pass


def _last_choice(host: Any) -> str:
    try:
        from dropsort.agent.learned import learned_for

        note = learned_for(host).context_for("design choice") or ""
    except Exception:
        note = ""
    for label in ("Photo homepage", "Simple showcase", "Dark gallery"):
        if label.lower() in note.lower():
            return label
    return ""


def _learn_choice(host: Any, request: str, choice: str) -> None:
    label = {"photo": "Photo homepage", "simple": "Simple showcase", "dark": "Dark gallery"}.get(choice, choice)
    try:
        from dropsort.agent.learned import learned_for

        learned_for(host).remember("design choice", "design choice", "Last design choice: " + label)
        learned_for(host).remember(
            "design: " + (request or "website")[:80],
            (request or "website")[:80],
            "The user chose " + label + ". Brief: " + (request or "")[:240],
        )
    except Exception:
        pass
    _learn_layout(host, request)


def _page_from_brief(request: str, choice: str = "") -> str:
    low = (request or "").lower()
    style = choice if choice in {"photo", "simple", "dark"} else "photo"
    if style == "photo" and ("dark gallery" in low or "chosen direction: dark" in low):
        style = "dark"
    if style == "photo" and ("simple showcase" in low or "chosen direction: simple" in low):
        style = "simple"
    title = "Car Showcase" if "car" in low else "Showcase"
    page = _showcase_page(title, style)
    brief = ""
    match = re.search(r"Chosen brief:\s*(.+)", request or "", flags=re.I | re.S)
    if match:
        brief = " ".join(match.group(1).split())
        brief = re.split(r"\s+(?:Chosen direction:|On screen:|```)", brief, maxsplit=1)[0]
        brief = brief[:140]
    if brief and style != "simple" and "<" not in brief and "```" not in brief:
        page = page.replace(
            "Browse sedans, SUVs, sports cars, and electric cars. Photos are free images from Wikimedia Commons.",
            brief,
        )
    return page


def _rebuild_from_brief(host: Any, failed: str, request: str, choice: str) -> str:
    injected = getattr(host, "rebuild_page", None)
    if callable(injected):
        return str(injected(request, failed, choice) or "")
    if isinstance(injected, str) and injected.strip():
        return injected
    if os.environ.get("PYTEST_CURRENT_TEST") and not getattr(host, "allow_build", False):
        return ""
    try:
        from dropsort.agent.tools_docs import _ai
        from dropsort.agent.llm_nlu import answer_with_ollama
        from dropsort.agent.model_pick import think_setting

        url, model = _ai(host)
        if not url or not model:
            return ""
        prompt = (
            "Rebuild this HTML page from the chosen brief. "
            "Return one complete HTML file only, ending with </html>. Do not wrap it in markdown. "
            "Keep search, cards, free photo URLs, CSS, and working filters. "
            "Match the chosen direction and the brief. Do not copy a brand.\n\n"
            "Chosen direction: " + (choice or "photo") + "\n"
            "Request and brief:\n" + (request or "")[:2200] + "\n"
        )
        if failed:
            prompt += "\nPage that did not pass:\n" + failed[:4000]
        answer = answer_with_ollama(
            prompt, url=url, model=model, think=think_setting(model, True), predict=4000, context=8192
        ) or ""
    except Exception:
        return ""
    return _extract_code(answer, "html")


def _review_opened(
    host: Any,
    path: Path,
    body: str,
    request: str,
    choice: str,
    kind: str,
    original: str = "",
    suffix: str = ".html",
) -> tuple:
    _say(host, "Looking at the opened page.")
    look, shot = _look_opened_page(host, path)
    if not look or _look_matches(look, choice, request):
        return body, look, shot
    _say(host, "The opened page does not match the brief. Rebuilding from the brief.")
    rebuilt = _rebuild_from_brief(host, body, request + "\nThe opened page looked like: " + look, choice)
    if not rebuilt or _weak_page(rebuilt, request) or (choice and not _page_passes(rebuilt, choice, request)):
        rebuilt = _page_from_brief(request + "\nThe opened page looked like: " + look, choice or "photo")
    if original and not _safe_revision(original, rebuilt, request, suffix):
        return body, look, shot
    try:
        path.write_text(rebuilt if rebuilt.endswith("\n") else rebuilt + "\n", encoding="utf-8")
    except OSError:
        return body, look, shot
    look_again, shot_again = _look_opened_page(host, path)
    return rebuilt, look_again or look, shot_again or shot


def _look_opened_page(host: Any, path: Path) -> tuple:
    injected = getattr(host, "page_look", None)
    if callable(injected):
        shot = str(getattr(host, "page_shot", "") or "")
        return str(injected(path) or ""), shot
    if isinstance(injected, str):
        return injected, str(getattr(host, "page_shot", "") or "")
    if os.environ.get("PYTEST_CURRENT_TEST") and not getattr(host, "allow_review", False):
        return "", ""
    if not path.exists():
        return "", ""
    try:
        from dropsort.agent.tools_think import _chrome_screenshot, _preview_dir

        shot = _preview_dir(host) / (path.stem.replace(" ", "-") + "-review.png")
        if not _chrome_screenshot(path.resolve().as_uri(), shot):
            return "", ""
    except Exception:
        return "", ""
    look = ""
    config = getattr(host, "config", None)
    if config is not None:
        try:
            from dropsort.agent.screen_look import read_image

            look = read_image(config, shot)
        except Exception:
            look = ""
    return look, str(shot)


def _look_matches(look: str, choice: str, request: str) -> bool:
    low = (look or "").lower()
    if not low:
        return True
    if any(word in low for word in ("blank", "missing image", "broken image", "sporty 1", "cannot display", "error page")):
        return False
    if choice == "dark" and any(word in low for word in ("white background", "light background", "bright page")):
        return False
    if "car" in (request or "").lower() and "no photo" in low:
        return False
    return True


def _showcase_page(title: str, style: str = "photo") -> str:
    photos = {
        "sedan": "https://thumb.wikimedia.org/wikipedia/commons/thumb/2/21/BMW_5-Series_E39_Sedan_%28Toronto_Spring_%2712_Classic_Car_Auction%29.jpg/960px-BMW_5-Series_E39_Sedan_%28Toronto_Spring_%2712_Classic_Car_Auction%29.jpg",
        "suv": "https://thumb.wikimedia.org/wikipedia/commons/thumb/4/4b/2020_MG_ZS_SUV_bodykit_in_Brunei_%28front_view%29.jpg/960px-2020_MG_ZS_SUV_bodykit_in_Brunei_%28front_view%29.jpg",
        "sports": "https://thumb.wikimedia.org/wikipedia/commons/thumb/5/52/Porsche_911%2C_70_Years_Porsche_Sports_Car%2C_Berlin_%281X7A3904%29.jpg/960px-Porsche_911%2C_70_Years_Porsche_Sports_Car%2C_Berlin_%281X7A3904%29.jpg",
        "electric": "https://thumb.wikimedia.org/wikipedia/commons/thumb/6/6b/Electric_Car_recharging.jpg/960px-Electric_Car_recharging.jpg",
    }
    cards = [
        ("Sedan", "City sedan", "A calm daily car with a wide cabin.", photos["sedan"]),
        ("SUV", "Trail SUV", "Higher seating and space for weekend trips.", photos["suv"]),
        ("Sports", "Roadster", "A low stance and a quicker steering feel.", photos["sports"]),
        ("Electric", "Charge EV", "Quiet running and a simple charging stop.", photos["electric"]),
    ]
    card_html = "".join(
        f'<article class="card" data-kind="{kind}" data-title="{name}" data-desc="{desc}">'
        f'<img src="{src}" alt="{name}"><div><small>{kind}</small><h3>{name}</h3><p>{desc}</p></div></article>'
        for kind, name, desc, src in cards
    )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{title}</title>
  <style>
    :root {{ --ink:{'#f4f1ea' if style == 'dark' else '#1c1c1c'}; --muted:{'#b7b1a6' if style == 'dark' else '#6b6b6b'}; --line:{'#2a2a2a' if style == 'dark' else '#ececec'}; --red:#c81e1e; --bg:{'#121212' if style == 'dark' else '#f7f7f5'}; }}
    * {{ box-sizing: border-box; }}
    body {{ margin: 0; font-family: -apple-system, BlinkMacSystemFont, sans-serif; background: var(--bg); color: var(--ink); }}
    header {{ display: flex; justify-content: space-between; align-items: center; gap: 1rem; padding: 1rem 1.4rem; background: {'#1a1a1a' if style == 'dark' else '#fff'}; border-bottom: 1px solid var(--line); }}
    .brand {{ font-weight: 800; letter-spacing: .04em; }}
    header input {{ width: min(280px, 42vw); border: 1px solid var(--line); border-radius: 999px; padding: .55rem .8rem; }}
    nav {{ display: flex; gap: .4rem; flex-wrap: wrap; padding: .7rem 1.4rem; background: {'#1a1a1a' if style == 'dark' else '#fff'}; }}
    nav button {{ border: 0; background: transparent; padding: .45rem .7rem; border-radius: 999px; cursor: pointer; }}
    nav button.active, nav button:hover {{ background: var(--red); color: #fff; }}
    .hero {{ display: grid; grid-template-columns: 1.6fr .8fr; gap: 1rem; padding: 1.2rem 1.4rem; }}
    .hero img {{ width: 100%; height: 320px; object-fit: cover; border-radius: 18px; }}
    .hero aside {{ background: {'#1c1c1c' if style == 'dark' else '#fff'}; border-radius: 18px; padding: 1rem; }}
    .grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(210px, 1fr)); gap: 1rem; padding: 0 1.4rem 1.4rem; }}
    .card {{ background: {'#1c1c1c' if style == 'dark' else '#fff'}; border-radius: 16px; overflow: hidden; cursor: pointer; transition: transform .2s ease, box-shadow .2s ease; }}
    .card:hover {{ transform: translateY(-4px); box-shadow: 0 12px 24px rgba(0,0,0,.08); }}
    .card img {{ width: 100%; height: 140px; object-fit: cover; display: block; }}
    .card div {{ padding: .8rem; }}
    .card h3, .card p {{ margin: .2rem 0; }}
    .card p, footer {{ color: var(--muted); }}
    .modal {{ display: none; position: fixed; inset: 0; background: rgba(0,0,0,.55); place-items: center; }}
    .modal.show {{ display: grid; }}
    .modal article {{ background: {'#1c1c1c' if style == 'dark' else '#fff'}; width: min(520px, 92vw); border-radius: 16px; overflow: hidden; }}
    .modal img {{ width: 100%; height: 240px; object-fit: cover; }}
    footer {{ padding: 0 1.4rem 1.4rem; font-size: .85rem; }}
    @media (max-width: 800px) {{ .hero {{ grid-template-columns: 1fr; }} }}
  </style>
</head>
<body>
  <header>
    <div class="brand">{title}</div>
    <input id="search" type="search" placeholder="Search cars">
  </header>
  <nav>
    <button class="active" data-filter="All">All</button>
    <button data-filter="Sedan">Sedan</button>
    <button data-filter="SUV">SUV</button>
    <button data-filter="Sports">Sports</button>
    <button data-filter="Electric">Electric</button>
  </nav>
  {'' if style == 'simple' else f'''<section class="hero">
    <img src="{photos["sports"]}" alt="Featured car">
    <aside>
      <h1>Find the right car</h1>
      <p>Browse sedans, SUVs, sports cars, and electric cars. Photos are free images from Wikimedia Commons.</p>
    </aside>
  </section>'''}
  <main class="grid">{card_html}</main>
  <div class="modal" id="modal"><article><img id="modalImg" alt=""><div style="padding:1rem"><h3 id="modalTitle"></h3><p id="modalDesc"></p></div></article></div>
  <footer>Photos from Wikimedia Commons, free to use.</footer>
  <script>
    const buttons = document.querySelectorAll("nav button");
    const cards = document.querySelectorAll(".card");
    const search = document.getElementById("search");
    function apply() {{
      const kind = document.querySelector("nav button.active").dataset.filter;
      const q = search.value.trim().toLowerCase();
      cards.forEach((card) => {{
        const hay = (card.dataset.title + " " + card.dataset.desc + " " + card.dataset.kind).toLowerCase();
        card.hidden = (kind !== "All" && card.dataset.kind !== kind) || (q && !hay.includes(q));
      }});
    }}
    buttons.forEach((button) => button.addEventListener("click", () => {{
      buttons.forEach((item) => item.classList.remove("active"));
      button.classList.add("active");
      apply();
    }}));
    search.addEventListener("input", apply);
    const modal = document.getElementById("modal");
    cards.forEach((card) => card.addEventListener("click", () => {{
      document.getElementById("modalImg").src = card.querySelector("img").src;
      document.getElementById("modalTitle").textContent = card.dataset.title;
      document.getElementById("modalDesc").textContent = card.dataset.desc;
      modal.classList.add("show");
    }}));
    modal.addEventListener("click", () => modal.classList.remove("show"));
  </script>
</body>
</html>
"""


def _css_for(title: str, request: str) -> str:
    dark = "dark" in request or "car" in title.lower()
    bg = "#101418" if dark else "#f6f4ef"
    ink = "#f4f1ea" if dark else "#1d1d1f"
    card = "#1b232c" if dark else "#ffffff"
    accent = "#d7a441" if dark else "#2457d6"
    return f"""    body {{ margin: 0; font-family: -apple-system, sans-serif; background: {bg}; color: {ink}; }}
    header {{ padding: 1.4rem 1.2rem 0.6rem; }}
    h1 {{ margin: 0; font-size: 2rem; }}
    nav {{ display: flex; gap: 0.5rem; padding: 0.8rem 1.2rem; flex-wrap: wrap; }}
    nav button {{ border: 0; border-radius: 999px; padding: 0.45rem 0.8rem; background: {card}; color: {ink}; cursor: pointer; }}
    nav button.active, nav button:hover {{ background: {accent}; color: #111; }}
    .grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(180px, 1fr)); gap: 1rem; padding: 1.2rem; }}
    .card {{ background: {card}; border-radius: 16px; padding: 1rem; transition: transform .2s ease, box-shadow .2s ease; }}
    .card:hover {{ transform: translateY(-4px); box-shadow: 0 10px 24px rgba(0,0,0,.18); }}
    .card h3 {{ margin: 0 0 0.3rem; }}"""


def last_created(host: Any, session: Any = None) -> Optional[Path]:
    for path in list(getattr(session, "last_paths", None) or []):
        found = Path(path)
        if found.exists():
            return found
    saved = _created_pointer(host)
    if saved is not None and saved.exists():
        return saved
    folder = Path(str(getattr(host, "downloads_dir", "") or (Path.home() / "Downloads")))
    newest = None
    newest_mtime = -1.0
    named = ["sunny-app.html", "todo.html", "calculator.html", "todo.py"]
    named.extend(sorted(path.name for path in folder.glob("sunny-app*.html")))
    for name in named:
        path = folder / name
        try:
            mtime = path.stat().st_mtime
        except OSError:
            continue
        if mtime > newest_mtime:
            newest = path
            newest_mtime = mtime
    return newest


def _remember_created(host: Any, path: Path) -> None:
    pointer = _created_pointer_path(host)
    if pointer is None:
        return
    try:
        pointer.write_text(str(path), encoding="utf-8")
    except OSError:
        pass


def _created_pointer(host: Any) -> Optional[Path]:
    pointer = _created_pointer_path(host)
    if pointer is None or not pointer.exists():
        return None
    try:
        text = pointer.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return Path(text) if text else None


def _created_pointer_path(host: Any) -> Optional[Path]:
    memory = getattr(host, "memory_store", None)
    db_path = getattr(memory, "db_path", None)
    if not db_path:
        return None
    return Path(db_path).parent / "sunny_last_created.txt"


def _find_created(host: Any, session: Any, name: str) -> Optional[Path]:
    candidates = []
    for path in list(getattr(session, "last_paths", None) or []):
        candidates.append(Path(path))
    folder = Path(str(getattr(host, "downloads_dir", "") or (Path.home() / "Downloads")))
    candidates.append(folder / name)
    for path in candidates:
        if path.name == name and path.exists():
            return path
    return None


def _revise_source(host: Any, session: Any, path: Path, original: str, request: str) -> tuple:
    injected = getattr(host, "revise_source", None)
    model = _task_model(host)
    if isinstance(injected, str) and injected.strip():
        return injected, model or "test", []
    if callable(injected):
        return str(injected(request, original) or ""), model or "test", []
    notes = ""
    sources = []
    try:
        from dropsort.agent.learned import learned_for

        notes = learned_for(host).context_for(request)
    except Exception:
        notes = ""
    _say(host, "Researching how this page should look.")
    sources, found = _design_research(host, request, original)
    if found:
        notes = (notes + "\n" + found).strip()
    _say(host, "Working from the research notes.")
    _say(host, "Implementing the layout, CSS, and images.")
    updated, model = _ask_revision(host, session, path, original, request, notes, model)
    if not _safe_revision(original, _clean_saved(updated, path.suffix), request, path.suffix) and found:
        updated, model = _ask_revision(host, session, path, original, request, notes, model)
    return updated, model, sources


def _usable_revision(updated: str, original: str, suffix: str) -> bool:
    text = (updated or "").strip()
    if not text or text == original.strip():
        return False
    if suffix.lower() == ".py":
        return "def " in text or "print(" in text
    return "<" in text


def _ask_revision(host: Any, session: Any, path: Path, original: str, request: str, notes: str, model: str) -> tuple:
    if os.environ.get("PYTEST_CURRENT_TEST") and not getattr(host, "allow_build", False):
        return "", model
    try:
        from dropsort.agent.tools_docs import _ai
        from dropsort.agent.llm_nlu import answer_with_ollama
        from dropsort.agent.model_pick import think_setting

        url, chosen = _ai(host)
        model = chosen or model
        if not url or not model:
            return "", model
        prompt = (
            f"Update this {path.suffix} file. Request: {request}\n"
            "Return the complete updated file only, ending with </html> for a page. "
            "Keep the existing layout, content, images, and JavaScript unless the request asks to remove them. "
            "Take inspiration from the research notes for look and interaction, and write original code. "
            "Do not wrap the file in markdown. Keep it working when opened in a browser. "
            "If you add CSS or motion, put it in the same file.\n"
        )
        if notes:
            prompt += "Research notes:\n" + notes[:2000] + "\n"
        prompt += "\nCurrent file:\n" + original[:12000]
        answer = answer_with_ollama(
            prompt, url=url, model=model, think=think_setting(model, True), predict=4000, context=8192
        ) or ""
    except Exception:
        return "", model
    if answer.strip().upper() == "UNSURE":
        return "", model
    return _extract_code(answer, "python" if path.suffix == ".py" else "html"), model


def _task_model(host: Any) -> str:
    named = str(getattr(host, "answer_model", "") or "")
    if named:
        return named
    try:
        from dropsort.agent.tools_docs import _ai

        _url, model = _ai(host)
        return model
    except Exception:
        return ""


def _task_footer(host: Any, model: str, sources: list, researched: bool = False) -> str:
    lines = []
    if sources:
        lines.append("Researched: " + "; ".join(str(item) for item in sources[:3]))
    elif researched:
        lines.append("Research: no pages came back for this step.")
    else:
        lines.append("Research: not needed for this step.")
    if model:
        lines.append("Model: " + model)
    try:
        from dropsort.agent.improve import improve_for

        lines.append("Learning: " + improve_for(host).report().short)
    except Exception:
        pass
    return "\n".join(lines)


def _restore(path: Path, before: str) -> str:
    try:
        path.write_text(before, encoding="utf-8")
    except OSError:
        return f"I couldn't restore {path.name}."
    return f"Restored {path.name}."


def _open_created(host: Any, path: Path) -> bool:
    if os.environ.get("PYTEST_CURRENT_TEST") and not getattr(host, "allow_open", False):
        return path.exists()
    try:
        from dropsort.platform_utils import open_file

        return bool(open_file(path))
    except Exception:
        return False


def _remove(path: Path) -> str:
    try:
        path.unlink()
    except OSError:
        return "I couldn't remove that app."
    return f"Removed {path.name}."


def _app_source(host: Any, kind: str, request: str) -> tuple:
    injected = getattr(host, "app_source", None)
    if isinstance(injected, str) and injected.strip():
        return injected, [], False
    lowered = request.lower()
    if kind == "html" and ("todo" in lowered or "to do" in lowered):
        return _TODO_HTML, [], False
    if kind == "python" and ("todo" in lowered or "to do" in lowered):
        return _TODO_PY, [], False
    if os.environ.get("PYTEST_CURRENT_TEST") and not getattr(host, "allow_build", False):
        return "", [], False
    return _generate(host, kind, request)


def _generate(host: Any, kind: str, request: str) -> tuple:
    sources, notes = _design_research(host, request, "")
    try:
        from dropsort.agent.tools_docs import _ai
        from dropsort.agent.llm_nlu import answer_with_ollama
        from dropsort.agent.model_pick import think_setting

        url, model = _ai(host)
        if not url or not model:
            return "", sources, True
        if kind == "python":
            prompt = (
                "Write one complete Python 3 file for this request. Use only the standard library. "
                "Reply with code only.\n\n" + request
            )
        else:
            prompt = (
                "Write one complete HTML file for this request, with CSS and JavaScript in the same file. "
                "It must work when opened in a browser with no server. "
                "Research how this kind of site looks and behaves, then take inspiration from those notes. "
                "Write original code. Do not copy a page or a brand. "
                "Build a real homepage: header, search, category navigation, a hero, and cards. "
                "Use free photo URLs that load in a browser. Do not point images at missing local files. "
                "Include CSS and interaction. Return the HTML only, ending with </html>. Do not wrap it in markdown.\n\n"
                + request
            )
        if notes:
            prompt += "\n\nResearch notes:\n" + notes[:2500]
        answer = answer_with_ollama(
            prompt, url=url, model=model, think=think_setting(model, True), predict=4000, context=8192
        ) or ""
    except Exception:
        return "", sources, True
    return _extract_code(answer, kind), sources, True


def _design_research(host: Any, request: str, html: str) -> tuple:
    from dropsort.agent.tools_think import _remember, _research

    query = _design_query(request, html)
    sources, notes = _research(host, query)
    if notes:
        try:
            _remember(host, query, notes)
        except Exception:
            pass
    return sources, notes


def _design_query(request: str, html: str) -> str:
    title = ""
    match = re.search(r"<title>(.*?)</title>", html or "", flags=re.I | re.S)
    if match:
        title = " ".join(match.group(1).split())
    topic = title or " ".join((request or "").split())
    low = (request or "").lower()
    if "car" in (topic + " " + low).lower():
        return "car website homepage layout with search categories hero and car photos"
    if re.search(r"\b(?:css|style|styles|look|design|font|color|colour|background)\b", low):
        return f"{topic} website CSS visual design examples"
    if re.search(r"\b(?:interactive|javascript|motion|animation|animate|hover|button)\b", low):
        return f"{topic} website interaction and animation examples"
    return f"{topic} website design layout inspiration"


def _clean_saved(text: str, suffix: str) -> str:
    kind = "python" if str(suffix).lower() == ".py" else "html"
    return _extract_code(text or "", kind)


def _safe_revision(original: str, updated: str, request: str, suffix: str) -> bool:
    text = (updated or "").strip()
    if not text or text == (original or "").strip():
        return False
    if str(suffix).lower() == ".py":
        return "def " in text or "print(" in text
    if "</html>" not in text.lower() or text.lstrip().startswith("```"):
        return False
    if "<script" in (original or "").lower() and "<script" not in text.lower():
        if not re.search(r"\b(?:remove|delete|without)\b.{0,40}\b(?:script|javascript|interaction)\b", request or "", flags=re.I):
            return False
    return True


def _extract_code(answer: str, kind: str) -> str:
    text = (answer or "").strip()
    fenced = re.search(r"```(?:html|python|py)?\s*\n(.*?)```", text, flags=re.S | re.I)
    if fenced:
        text = fenced.group(1).strip()
    else:
        text = re.sub(r"^```(?:html|python|py)?\s*", "", text, flags=re.I).strip()
        text = re.sub(r"\s*```$", "", text).strip()
    if kind == "html":
        low = text.lower()
        start = low.find("<!doctype")
        if start < 0:
            start = low.find("<html")
        end = low.rfind("</html>")
        if start < 0 or end < start:
            return ""
        return text[start : end + len("</html>")]
    if "def " not in text and "print(" not in text:
        return ""
    return text


_TODO_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Todo</title>
  <style>
    body { font-family: -apple-system, sans-serif; max-width: 32rem; margin: 3rem auto; padding: 0 1rem; color: #1d1d1f; }
    h1 { font-size: 1.6rem; }
    form { display: flex; gap: 0.5rem; }
    input[type="text"] { flex: 1; padding: 0.6rem 0.7rem; font-size: 1rem; }
    button { padding: 0.6rem 0.8rem; font-size: 1rem; }
    li { display: flex; align-items: center; gap: 0.6rem; margin: 0.45rem 0; }
    li.done span { text-decoration: line-through; color: #6e6e73; }
    li span { flex: 1; }
  </style>
</head>
<body>
  <h1>Todo</h1>
  <form id="add">
    <input id="task" type="text" placeholder="Add a task" autocomplete="off">
    <button type="submit">Add</button>
  </form>
  <ul id="list"></ul>
  <script>
    const key = "sunny-todo";
    const list = document.getElementById("list");
    const input = document.getElementById("task");
    let items = JSON.parse(localStorage.getItem(key) || "[]");
    function save() { localStorage.setItem(key, JSON.stringify(items)); }
    function draw() {
      list.innerHTML = "";
      items.forEach((item, index) => {
        const row = document.createElement("li");
        if (item.done) row.className = "done";
        const box = document.createElement("input");
        box.type = "checkbox";
        box.checked = item.done;
        box.onchange = () => { items[index].done = box.checked; save(); draw(); };
        const label = document.createElement("span");
        label.textContent = item.text;
        const remove = document.createElement("button");
        remove.type = "button";
        remove.textContent = "Delete";
        remove.onclick = () => { items.splice(index, 1); save(); draw(); };
        row.append(box, label, remove);
        list.append(row);
      });
    }
    document.getElementById("add").onsubmit = (event) => {
      event.preventDefault();
      const text = input.value.trim();
      if (!text) return;
      items.push({ text, done: false });
      input.value = "";
      save();
      draw();
    };
    draw();
  </script>
</body>
</html>
"""

_TODO_PY = '''"""A small todo app. Run: python3 todo.py"""

import json
from pathlib import Path

STORE = Path(__file__).with_name("todo-items.json")


def load():
    if not STORE.exists():
        return []
    return json.loads(STORE.read_text(encoding="utf-8"))


def save(items):
    STORE.write_text(json.dumps(items, indent=2), encoding="utf-8")


def main():
    items = load()
    print("Todo. Commands: add <task>, done <number>, list, quit")
    while True:
        line = input("> ").strip()
        if line in {"quit", "exit"}:
            break
        if line == "list" or not line:
            if not items:
                print("No tasks.")
            for index, item in enumerate(items, 1):
                mark = "x" if item["done"] else " "
                print(f"{index}. [{mark}] {item['text']}")
            continue
        if line.startswith("add "):
            items.append({"text": line[4:].strip(), "done": False})
            save(items)
            continue
        if line.startswith("done "):
            try:
                items[int(line[5:]) - 1]["done"] = True
            except (ValueError, IndexError):
                print("Use the task number.")
                continue
            save(items)
            continue
        print("Use add, done, list, or quit.")


if __name__ == "__main__":
    main()
'''

HANDLERS_BUILD = {
    "build_app": run_build_app,
    "open_built": run_open_built,
    "revise_built": run_revise_built,
    "choose_design": run_choose_design,
}

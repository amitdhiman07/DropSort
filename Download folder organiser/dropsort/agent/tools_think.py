"""Development, maths, science, solutions, and research that can look a task up and learn it."""

from __future__ import annotations

import hashlib
import html
import os
import re
import subprocess
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, List, Optional, Tuple

from dropsort.agent.rules_nlu import AgentIntent
from dropsort.agent.tools import ToolResult, ToolSpec

TOOL_SPECS_THINK = {
    "think_task": ToolSpec(
        "think_task",
        "Solve a development, maths, science, or reasoning task. Research and learn when the answer is not already known.",
        {"kind": {"type": "string"}, "question": {"type": "string"}},
        ("question",),
    ),
}

_SKIP = re.compile(
    r"\b(?:explain this code|what does this code do|debug this error|explain this error|"
    r"what does this error mean|what is this error|calculate|search the web|search mail|"
    r"search for|how do i use you|explain the (?:first|second|third|fourth|fifth|\d+)(?:st|nd|rd|th)? step)\b"
)


def parse_think(cmd: str, raw: str = "") -> Optional[AgentIntent]:
    text = " ".join((cmd or "").strip().split())
    if not text or _SKIP.search(text):
        return None
    question = " ".join((raw or cmd or "").split())
    kind = classify_think(text)
    if not kind:
        return None
    return AgentIntent("think_task", args={"kind": kind, "question": question})


def classify_think(text: str) -> str:
    asked = " ".join((text or "").lower().split())
    if not asked:
        return ""
    if re.search(r"\b(?:research|look (?:this|it|that) up|google and (?:tell|explain)|find out)\b", asked):
        return "research"
    if re.search(r"\blook up\b", asked) and not re.search(
        r"\b(?:invoice|pdf|file|folder|download|downloads|document|note|email)\b", asked
    ):
        return "research"
    if re.search(r"\b(?:solve|equation|derivative|integral|algebra|geometry|calculus)\b", asked) and re.search(r"\d|x\b|equation|derivative|integral", asked):
        return "math"
    if re.search(r"\b(?:photosynthesis|physics|chemistry|biology|science|molecule|atom|gravity|velocity)\b", asked):
        return "science"
    if re.search(
        r"\b(?:python|javascript|typescript|java|rust|swift|sql|react|node|docker|git|"
        r"traceback|stack trace|bug|debug|refactor|asyncio|race condition|syntax|"
        r"import error|merge conflict|segmentation fault|compiler|coding|source code|"
        r"function to|write a .+ (?:function|hook|class|script)|implement .+ in)\b",
        asked,
    ):
        return "dev"
    if re.search(r"^(?:help me solve|what should i do|how (?:do|can|should) i|give me a solution|think through)\b", asked):
        return "solve"
    if re.search(r"\b(?:why is|why does|how does|explain)\b", asked) and not re.search(r"\b(?:this page|this article|this pdf|my screen)\b", asked):
        return "solve"
    return ""


def looks_like_think(text: str) -> bool:
    return bool(classify_think(" ".join((text or "").lower().split())))


def run_think_task(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    args = intent.args or {}
    question = str(args.get("question") or "").strip()
    kind = str(args.get("kind") or classify_think(question) or "solve")
    if not question:
        return ToolResult("What should I work on?", ok=False)
    local = _solve_linear(question) if kind == "math" else ""
    if local:
        _remember_solution(host, question, local)
        return ToolResult(local, speak=local.split("\n")[0])
    return research_and_answer(host, session, question, kind)


def research_and_answer(
    host: Any,
    session: Any,
    question: str,
    kind: str = "solve",
    seed: str = "",
) -> ToolResult:
    """Answer from the local model, and research when that answer is missing or unsure."""
    question = (question or "").strip()
    if not question:
        return ToolResult("What should I work on?", ok=False)
    if kind != "research" and not _wants_research(question):
        known = _learned_solution(host, question)
        if known:
            reply = "I learned this earlier.\n" + known
            return ToolResult(reply, speak=known[:220])
    notes = _learned_notes(host, question)
    if seed.strip():
        notes = (notes + "\n" + seed.strip()).strip()
    researched = False
    sources: List[str] = []
    if kind == "research" or _wants_research(question):
        sources, found = _research(host, question)
        if found:
            notes = (notes + "\n" + found).strip()
            researched = True
            _remember(host, question, found)
    answer = _answer(host, session, question, kind, notes, researched=researched)
    if _unsure(answer) and not researched:
        sources, found = _research(host, _research_query_for(question, seed))
        if found:
            notes = (notes + "\n" + found).strip()
            researched = True
            _remember(host, question, found)
            answer = _answer(host, session, question, kind, notes, researched=True)
    if not answer or _unsure(answer):
        if notes and researched:
            answer = _brief_from_notes(notes)
        else:
            reply = "I couldn't work that out yet."
            return ToolResult(reply, ok=False, speak=reply)
    reply = answer.strip()
    _remember_solution(host, question, reply)
    if researched and sources:
        reply += "\nSources: " + "; ".join(sources[:3])
    speak = " ".join(reply.split())
    if len(speak) > 220:
        speak = speak[:217].rsplit(" ", 1)[0] + "."
    return ToolResult(reply, speak=speak)


def finish_coding_answer(
    host: Any,
    session: Any,
    question: str,
    local_answer: str,
    screen_text: str = "",
) -> ToolResult:
    """Keep a sure coding answer. If it is missing or unsure, research and try again."""
    cleaned = (local_answer or "").strip()
    if cleaned and not _unsure(cleaned):
        _remember_solution(host, question, cleaned)
        return ToolResult(cleaned, speak=cleaned[:280])
    solved = research_and_answer(host, session, question, "dev", seed=screen_text)
    if solved.ok:
        return solved
    if cleaned:
        return ToolResult(cleaned, speak=cleaned[:280])
    return solved


def _research_query_for(question: str, seed: str) -> str:
    base = _research_query(question)
    if not seed.strip():
        return base
    hint = " ".join(seed.split()[:18])
    return (base + " " + hint).strip()[:180]


def _wants_research(question: str) -> bool:
    return bool(re.search(r"\b(?:research|look up|google)\b", question.lower()))


def _unsure(answer: str) -> bool:
    text = " ".join((answer or "").lower().split())
    if not text or text == "unsure":
        return True
    return text.startswith("unsure") or "i don't know" in text or "i do not know" in text or "not sure" in text


def _solve_linear(question: str) -> str:
    text = (question or "").lower()
    text = re.sub(r"\b(?:please|solve|the equation|equation|what is)\b", " ", text)
    text = text.replace("plus", "+").replace("minus", "-")
    text = re.sub(r"\bequals?\b", "=", text)
    text = re.sub(r"\s+", "", text)
    match = re.search(r"([+-]?\d*)x([+-]\d+)?=([+-]?\d+)", text)
    if not match:
        return ""
    coef = _coef(match.group(1))
    offset = int(match.group(2) or 0)
    right = int(match.group(3))
    if coef == 0:
        return ""
    value = (right - offset) / coef
    if offset:
        step = f"Move {offset} to the other side, then divide by {coef}."
    else:
        step = f"Divide both sides by {coef}."
    return f"x = {_num(value)}\n{step}"


def _coef(raw: str) -> int:
    if raw in {"", "+"}:
        return 1
    if raw == "-":
        return -1
    return int(raw)


def _num(value: float) -> str:
    if abs(value - round(value)) < 1e-9:
        return str(int(round(value)))
    return f"{value:.4f}".rstrip("0").rstrip(".")


def _learned_notes(host: Any, question: str) -> str:
    try:
        from dropsort.agent.learned import learned_for

        return learned_for(host).context_for(question)
    except Exception:
        return ""


def _learned_solution(host: Any, question: str) -> str:
    try:
        from dropsort.agent.learned import learned_for

        return learned_for(host).solution_for(question) or ""
    except Exception:
        return ""


def _remember_solution(host: Any, question: str, answer: str) -> None:
    body = " ".join((answer or "").split())
    body = re.sub(r"\s*Sources:.*$", "", body).strip()
    if len(body) < 20 or _unsure(body):
        return
    try:
        from dropsort.agent.learned import learned_for

        learned_for(host).remember("solution: " + question[:140], question[:140], body[:1500])
    except Exception:
        pass


def _remember(host: Any, question: str, notes: str) -> None:
    try:
        from dropsort.agent.learned import learned_for

        learned_for(host).remember("research: " + question[:120], question[:120], notes[:1500])
    except Exception:
        pass


def _answer(host: Any, session: Any, question: str, kind: str, notes: str, researched: bool) -> str:
    injected = getattr(host, "think_answer", None)
    if callable(injected):
        return str(injected(question, kind, notes, researched) or "")
    if isinstance(injected, str):
        return injected
    if os.environ.get("PYTEST_CURRENT_TEST") and not getattr(host, "allow_think", False):
        return ""
    prompt = _prompt(question, kind, notes, researched)
    try:
        from dropsort.agent.tools_docs import _ai
        from dropsort.agent.llm_nlu import answer_with_ollama
        from dropsort.agent.model_pick import think_setting

        url, model = _ai(host)
        if not url or not model:
            return ""
        history = list(getattr(session, "history", []) or [])
        return answer_with_ollama(
            prompt,
            url=url,
            model=model,
            facts=notes,
            history=history,
            think=think_setting(model, True),
        ) or ""
    except Exception:
        return ""


def _prompt(question: str, kind: str, notes: str, researched: bool) -> str:
    role = {
        "dev": "a development task",
        "math": "a maths task",
        "science": "a science task",
        "research": "a research task",
        "solve": "a problem to think through",
    }.get(kind, "a task")
    guide = (
        f"This is {role}. Give the solution, the working, and the next step. "
        "Use the research notes when they are present. Do not invent sources. "
    )
    if not researched:
        guide += "If the notes and your knowledge are not enough, reply with exactly UNSURE. "
    return guide + "\n\nTask:\n" + question


def _research(host: Any, question: str) -> Tuple[List[str], str]:
    query = _research_query(question)
    try:
        host.research_images = []
    except Exception:
        pass
    _research_say(host, "Search: " + query)
    injected = getattr(host, "research_pages", None)
    if injected is not None:
        pages = list(injected)
        sources = []
        chunks = []
        for page in pages:
            url = str(page.get("url") or page.get("title") or "note")
            title = str(page.get("title") or "Result")
            text = str(page.get("text") or "")
            sources.append(url)
            _research_say(host, "Found: " + title + "\n" + url)
            _research_say(host, "Reading: " + url)
            kept = " ".join(text.split())[:180]
            if kept:
                _research_say(host, "Kept: " + kept)
            preview = str(page.get("image") or "")
            if preview and Path(preview).is_file():
                _remember_preview(host, preview)
                _research_say(host, "Photo: " + title)
            chunks.append(f"{title}\n{text}".strip())
        return sources, "\n\n".join(chunks).strip()
    if os.environ.get("PYTEST_CURRENT_TEST") and not getattr(host, "allow_research", False):
        _research_say(host, "Search paused in this check.")
        return [], ""
    hits = _google_hits(query)
    if not hits:
        _research_say(host, "Google had no readable results. Trying DuckDuckGo.")
        hits = _lite_hits(query)
    if not hits:
        hits = _backup_hits(query)
    if not hits:
        _research_say(host, "No search results came back.")
        return [], ""
    sources = []
    chunks = []
    for title, url, snippet in hits[:6]:
        if len(sources) >= 3:
            break
        body = _page_text(url) if url else ""
        if _blocked_page(title, snippet, body):
            _research_say(host, "Skipped: " + (title or url or "Result"))
            continue
        sources.append(url or title)
        _research_say(host, "Found: " + (title or "Result") + "\n" + (url or ""))
        _research_say(host, "Reading: " + (url or title))
        preview = _resource_preview(host, url) if url else ""
        if preview:
            _research_say(host, "Photo: " + (title or url))
        piece = "\n".join(part for part in (title, snippet, body) if part)
        kept = " ".join((snippet or body or title).split())[:180]
        if kept:
            _research_say(host, "Kept: " + kept)
        if piece:
            chunks.append(piece[:1800])
    return sources, "\n\n".join(chunks)


def _remember_preview(host: Any, path: str) -> None:
    images = list(getattr(host, "research_images", []) or [])
    if path not in images:
        images.append(path)
    try:
        host.research_images = images[:3]
    except Exception:
        pass


def _preview_dir(host: Any) -> Path:
    memory = getattr(host, "memory_store", None)
    db_path = getattr(memory, "db_path", None)
    folder = Path(db_path).parent / "research-previews" if db_path else Path(tempfile.gettempdir()) / "sunny-research-previews"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _resource_preview(host: Any, url: str) -> str:
    if os.environ.get("PYTEST_CURRENT_TEST") and not getattr(host, "allow_research", False):
        return ""
    if not url.startswith("http"):
        return ""
    folder = _preview_dir(host)
    stem = hashlib.sha1(url.encode("utf-8")).hexdigest()[:16]
    shot = folder / f"{stem}.png"
    if _chrome_screenshot(url, shot) and _preview_usable(shot):
        _remember_preview(host, str(shot))
        return str(shot)
    image_url = _preview_image_url(url)
    if not image_url:
        return ""
    suffix = ".jpg" if ".png" not in image_url.lower() else ".png"
    dest = folder / f"{stem}{suffix}"
    if _download_image(image_url, dest) and _preview_usable(dest):
        _remember_preview(host, str(dest))
        return str(dest)
    return ""


def _chrome_screenshot(url: str, dest: Path) -> bool:
    chrome = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    if not chrome.exists():
        return False
    profile = dest.parent / "chrome-profile"
    try:
        subprocess.run(
            [
                str(chrome),
                "--headless=new",
                "--disable-gpu",
                "--hide-scrollbars",
                f"--user-data-dir={profile}",
                "--window-size=1100,720",
                "--virtual-time-budget=8000",
                "--run-all-compositor-stages-before-draw",
                f"--screenshot={dest}",
                url,
            ],
            capture_output=True,
            timeout=28,
            check=False,
        )
    except Exception:
        return False
    return dest.is_file() and dest.stat().st_size > 1000


def _blocked_page(title: str, snippet: str, body: str) -> bool:
    text = " ".join((title or "", snippet or "", body or "")).lower()
    return any(
        phrase in text
        for phrase in (
            "security verification",
            "checking your browser",
            "verify you are a human",
            "enable javascript and cookies",
            "attention required",
        )
    )


def _preview_usable(path: Path) -> bool:
    if not path.is_file() or path.stat().st_size < 8000:
        return False
    try:
        from PySide6.QtGui import QImage

        image = QImage(str(path))
    except Exception:
        return path.stat().st_size > 20000
    if image.isNull() or image.width() < 40 or image.height() < 40:
        return False
    pale = 0
    total = 0
    step_x = max(1, image.width() // 24)
    step_y = max(1, image.height() // 16)
    for y in range(0, image.height(), step_y):
        for x in range(0, image.width(), step_x):
            color = image.pixelColor(x, y)
            total += 1
            if color.red() > 245 and color.green() > 245 and color.blue() > 245:
                pale += 1
    return total > 0 and (pale / total) < 0.88


def _preview_image_url(page_url: str) -> str:
    page = _fetch(page_url, limit=120_000)
    if not page:
        return ""
    for pattern in (
        r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)',
        r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image["\']',
        r'<meta[^>]+name=["\']twitter:image["\'][^>]+content=["\']([^"\']+)',
    ):
        match = re.search(pattern, page, flags=re.I)
        if match:
            return urllib.parse.urljoin(page_url, html.unescape(match.group(1)))
    return ""


def _download_image(url: str, dest: Path) -> bool:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 SunnyResearch"})
        with urllib.request.urlopen(req, timeout=12) as resp:
            data = resp.read(2_500_000)
        if len(data) < 100:
            return False
        dest.write_bytes(data)
        return True
    except Exception:
        return False


def _research_say(host: Any, text: str) -> None:
    fn = getattr(host, "progress", None) or getattr(host, "agent_progress", None)
    if callable(fn):
        try:
            fn(text)
        except Exception:
            pass


def _research_query(question: str) -> str:
    cleaned = re.sub(r"^(?:please\s+)?(?:research|look up|google)\s+", "", question.strip(), flags=re.I)
    return cleaned or question


def _google_hits(query: str) -> List[Tuple[str, str, str]]:
    url = "https://www.google.com/search?hl=en&num=5&q=" + urllib.parse.quote_plus(query)
    page = _fetch(url)
    if not page:
        return []
    hits = []
    for match in re.finditer(r'href="/url\?q=(https?://[^"&]+)[^"]*"[^>]*>(.*?)</a>', page, flags=re.I | re.S):
        link = urllib.parse.unquote(match.group(1))
        title = _plain(match.group(2))
        if "google." in link or not title:
            continue
        hits.append((title[:160], link, ""))
        if len(hits) >= 4:
            break
    if hits:
        return hits
    for match in re.finditer(r'<a href="(https?://[^"]+)"[^>]*><h3[^>]*>(.*?)</h3>', page, flags=re.I | re.S):
        link = html.unescape(match.group(1))
        title = _plain(match.group(2))
        if "google." in link or not title:
            continue
        hits.append((title[:160], link, ""))
        if len(hits) >= 4:
            break
    return hits


def _lite_hits(query: str) -> List[Tuple[str, str, str]]:
    """Google's result page needs a browser. This public results page can be read directly."""
    url = "https://lite.duckduckgo.com/lite/?q=" + urllib.parse.quote_plus(query)
    page = _fetch(url)
    links = re.findall(
        r'href="([^"]+)"[^>]*class=[\'"]result-link[\'"][^>]*>(.*?)</a>',
        page,
        flags=re.I | re.S,
    )
    snippets = re.findall(r"class=['\"]result-snippet['\"][^>]*>(.*?)</td>", page, flags=re.I | re.S)
    hits = []
    for index, (href, title_html) in enumerate(links):
        link = _result_url(href)
        title = _plain(title_html)
        snippet = _plain(snippets[index]) if index < len(snippets) else ""
        if not title or not link.startswith("http") or "duckduckgo.com" in link:
            continue
        hits.append((title[:160], link, snippet[:400]))
        if len(hits) >= 4:
            break
    return hits


def _result_url(href: str) -> str:
    link = html.unescape(href or "")
    if link.startswith("//"):
        link = "https:" + link
    parsed = urllib.parse.urlparse(link)
    target = urllib.parse.parse_qs(parsed.query).get("uddg")
    if target:
        return urllib.parse.unquote(target[0])
    return link


def _backup_hits(query: str) -> List[Tuple[str, str, str]]:
    url = "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote_plus(query)
    page = _fetch(url)
    hits = []
    for match in re.finditer(
        r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>.*?class="result__snippet"[^>]*>(.*?)</(?:a|td|div)',
        page,
        flags=re.I | re.S,
    ):
        link = html.unescape(match.group(1))
        if "uddg=" in link:
            parsed = urllib.parse.parse_qs(urllib.parse.urlparse(link).query)
            link = urllib.parse.unquote((parsed.get("uddg") or [link])[0])
        title = _plain(match.group(2))
        snippet = _plain(match.group(3))
        if title:
            hits.append((title[:160], link, snippet[:400]))
        if len(hits) >= 4:
            break
    return hits


def _page_text(url: str) -> str:
    if not url.startswith("http"):
        return ""
    page = _fetch(url, limit=180_000)
    return _plain(page)[:2200]


def _fetch(url: str, limit: int = 250_000) -> str:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 SunnyResearch"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = resp.read(limit)
        return raw.decode("utf-8", errors="replace")
    except Exception:
        return ""


def _plain(raw: str) -> str:
    text = re.sub(r"(?is)<(script|style).*?>.*?</\1>", " ", raw or "")
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = html.unescape(text)
    return " ".join(text.split())


def _brief_from_notes(notes: str) -> str:
    lines = [line.strip() for line in notes.splitlines() if line.strip()]
    return "\n".join(lines[:8])


HANDLERS_THINK = {"think_task": run_think_task}

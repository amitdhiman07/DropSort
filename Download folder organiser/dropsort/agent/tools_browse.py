"""Confirmed web shortcuts: open a browser to YouTube (optional search).

Never types into the browser blindly — builds a YouTube URL and asks first.
"""

from __future__ import annotations

import re
import subprocess
import sys
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote_plus

from dropsort.agent.rules_nlu import FILE_WORDS, AgentIntent, normalize
from dropsort.agent.tools import ToolResult, ToolSpec
from dropsort.agent.tools_launch import _APP_ALIASES, _app_path_for, _installed_app_paths, _open_url, _safe_name


TOOL_SPECS_BROWSE = {
    s.name: s
    for s in (
        ToolSpec(
            "browse_web",
            "Open a browser to a site (YouTube, Gmail, Google, …) and optionally search YouTube or Google.",
            {
                "browser": {"type": "string", "description": "Chrome, Brave, Safari, …"},
                "site": {"type": "string", "description": "youtube, gmail, google, github, …"},
                "query": {"type": "string", "description": "Video / search text"},
                "home_only": {"type": "boolean", "description": "Open site home with no search"},
            },
            risky=True,
            always_confirm=True,
        ),
    )
}

WEB_DIALOG_ACTIONS = frozenset({"browse_web"})

_BROWSER_ALIASES = {
    "chrome": "Google Chrome",
    "google chrome": "Google Chrome",
    "brave": "Brave Browser",
    "safari": "Safari",
    "firefox": "Firefox",
    "edge": "Microsoft Edge",
    "browser": "Google Chrome",
}


# Sites Sunny knows by name: key -> (spoken name, home page)
SITES: Dict[str, Tuple[str, str]] = {
    "youtube": ("YouTube", "https://www.youtube.com/"),
    "google": ("Google", "https://www.google.com/"),
    "gmail": ("Gmail", "https://mail.google.com/"),
    "google drive": ("Google Drive", "https://drive.google.com/"),
    "google docs": ("Google Docs", "https://docs.google.com/"),
    "google sheets": ("Google Sheets", "https://sheets.google.com/"),
    "google maps": ("Google Maps", "https://www.google.com/maps"),
    "google calendar": ("Google Calendar", "https://calendar.google.com/"),
    "github": ("GitHub", "https://github.com/"),
    "netflix": ("Netflix", "https://www.netflix.com/"),
    "facebook": ("Facebook", "https://www.facebook.com/"),
    "instagram": ("Instagram", "https://www.instagram.com/"),
    "twitter": ("X", "https://x.com/"),
    "linkedin": ("LinkedIn", "https://www.linkedin.com/"),
    "reddit": ("Reddit", "https://www.reddit.com/"),
    "amazon": ("Amazon", "https://www.amazon.com/"),
    "wikipedia": ("Wikipedia", "https://www.wikipedia.org/"),
    "chatgpt": ("ChatGPT", "https://chatgpt.com/"),
}
# How speech engines and people write the same sites
_SITE_ALIASES = {
    "yt": "youtube", "you tube": "youtube", "g mail": "gmail", "git hub": "github", "linked in": "linkedin",
    "drive": "google drive", "chat gpt": "chatgpt",
}
BROWSERS = frozenset(_BROWSER_ALIASES.values())

# Sites with their own search page; anything else is searched on Google
SEARCH_URLS = {
    "youtube": "https://www.youtube.com/results?search_query=",
    "google": "https://www.google.com/search?q=",
    "google maps": "https://www.google.com/maps/search/?api=1&query=",
    "github": "https://github.com/search?q=",
    "netflix": "https://www.netflix.com/search?q=",
    "reddit": "https://www.reddit.com/search/?q=",
    "amazon": "https://www.amazon.com/s?k=",
    "wikipedia": "https://en.wikipedia.org/w/index.php?search=",
}

_SITE_WORDS = "|".join(sorted((re.escape(k) for k in (*SITES, *_SITE_ALIASES)), key=len, reverse=True))
_BROWSER_WORDS = "brave browser|microsoft edge|google chrome|" + "|".join(k for k in _BROWSER_ALIASES if k != "google chrome")
_WANT = r"(?:(?:i\s+(?:want|wanna|would like|d like|need)(?:\s+to)?|let(?:\s+(?:me|us))?|can you|could you|please|help me)\s+)*"
# "watch UFC", "i want to see UFC video", "show me some UFC"
_WANT_SEARCH = re.compile(
    rf"^{_WANT}(?P<verb>search(?:\s+for)?|look\s+(?:up|for)|google|play|watch|see|show(?:\s+me)?|find(?:\s+me)?|put\s+on|listen\s+to|hear)"
    r"\s+(?:(?:for|some|a|the|me)\s+)*(?P<q>.+)$"
)
_ON_SITE = re.compile(rf"^(?P<rest>.+?)\s+(?:on|in|from|at)\s+(?:the\s+)?(?P<site>{_SITE_WORDS})$")
# Words about the user's own files and DropSort's work: never a web search by guesswork
_OWN_FILES = re.compile(
    r"\b(?:my|files?|folders?|pdfs?|documents?|docs?|invoices?|receipts?|contracts?|statements?|downloads?|downloaded|"
    r"screenshots?|spreadsheets?|sheets?|excel|csv|xlsx?|zips?|installers?|sort|sorted|sorting|organi[sz]e|duplicates?|"
    r"pending|rename|trash|delete|reminders?|calendar|timer|notes?)\b"
)
# A bare topic is a name ("ufc", "lofi girl"), not a sentence or a filler word
_NOT_TOPIC = re.compile(
    r"\b(?:i|you|we|they|he|she|it|is|are|was|were|am|be|do|does|did|can|could|will|would|should|have|has|had|what|why|"
    r"when|where|who|how|this|that|there|here|but|because|please|wait|hello|hey|hi|hmm+|um+|uh+|oh|ok|okay|yes|no|"
    r"thanks|thank|sorry|bye|good|nice|then|come|go)\b"
)


def _browser_tail(c: str) -> Tuple[str, str]:
    """'youtube in brave browser' -> ('youtube', 'Brave Browser')."""
    m = re.match(rf"^(?P<rest>.+?)\s+(?:in|on|with|using)\s+(?:the\s+|my\s+)?(?P<br>{_BROWSER_WORDS})$", c)
    if not m:
        return c, ""
    word = m.group("br")
    return m.group("rest"), {"brave browser": "Brave Browser", "microsoft edge": "Microsoft Edge"}.get(word) or _BROWSER_ALIASES[word]


def _search(browser: str, site: str, query: str, **extra: Any) -> AgentIntent:
    return AgentIntent("browse_web", args={"browser": browser or "Google Chrome", "site": site, "query": query, "home_only": False, **extra})


def parse_site_search(cmd: str, browser: str = "") -> Optional[AgentIntent]:
    """A search that names its site: 'i want to see ufc video on youtube', 'ufc on google'."""
    c, said = _browser_tail(normalize(cmd))
    m = _ON_SITE.match(c)
    if not m:
        return None
    key = _SITE_ALIASES.get(m.group("site"), m.group("site"))
    w = _WANT_SEARCH.match(m.group("rest"))
    q = w.group("q") if w else m.group("rest")
    if key not in SEARCH_URLS or _OWN_FILES.search(q) or (not w and (_NOT_TOPIC.search(q) or re.match(r"(?:open|go|launch|start)\b", q))):
        return None
    return _search(said or browser, key, q)


def _browser_name(text: str) -> bool:
    """True for the browser itself ('chrome', 'google chrome'), which is not a search topic."""
    name = normalize(text)
    return name in _BROWSER_ALIASES or name in {normalize(v) for v in _BROWSER_ALIASES.values()}


def parse_topic(cmd: str, browser: str, site: str, strict: bool) -> Optional[AgentIntent]:
    """Just a topic while a searchable site is open: "ufc" after YouTube. ``strict`` = no wake word was said."""
    c = normalize(cmd)
    if site not in SEARCH_URLS or not c or len(c.split()) > (4 if strict else 8):
        return None
    if _browser_name(c) or _OWN_FILES.search(c) or (strict and _NOT_TOPIC.search(c)) or (not strict and _NOT_TOPIC.match(c)):
        return None
    return _search(browser, site, c, _followup=True)


def parse_followup(cmd: str, browser: str = "", site: str = "") -> Optional[AgentIntent]:
    """What a short phrase means right after an app was opened: "youtube", "open gmail", "search cats", "slack".

    ``browser`` / ``site`` are what is open now ("" when the last app wasn't a browser). Only whole
    phrases that name a known site or an installed app match, so ordinary talk is never an action."""
    c = re.sub(r"^(?:(?:and|then|now|also|next|ok|okay|please)\s+)+", "", normalize(cmd))
    c = re.sub(r"(?:\s+(?:please|now|too|as well|there|in it|in (?:the |that )?browser))+$", "", c)
    c, said = _browser_tail(c)
    browser = said or browser
    if browser:
        named = parse_site_search(c, browser)
        if named is not None:
            named.args["_followup"] = True
            return named
    m = re.match(
        r"^(?P<verb>(?:open|launch|start|show|go to|take me to|visit)\s+)?(?:up\s+)?(?:me\s+)?(?:the\s+|my\s+)?"
        r"(?P<name>.+?)(?:\s+(?:app|website|site|page|home|homepage))?$",
        c,
    )
    if not m:
        return None
    name = m.group("name")
    key = _SITE_ALIASES.get(name, name)
    if key in SITES:
        return AgentIntent(
            "browse_web",
            args={"browser": browser or "Google Chrome", "site": key, "query": "", "home_only": True, "_followup": True},
        )
    opened_now = normalize(browser)
    said_name = normalize(name)
    if opened_now and (
        said_name == opened_now
        or (opened_now == "google chrome" and said_name in {"chrome", "google chrome"})
    ):
        return None  # "google chrome" right after Chrome opened is the app name, not a search
    if browser:
        s = _WANT_SEARCH.match(c)
        # "search my invoices" is still about files, even with a browser open
        if s and not _OWN_FILES.search(s.group("q")):
            verb = s.group("verb")
            if verb == "google":
                if _browser_name(s.group("q")):
                    return None
                return _search(browser, "google", s.group("q"), _followup=True)
            if site in SEARCH_URLS:
                return _search(browser, site, s.group("q"), _followup=True)
            if re.match(r"search|look up", verb) and not FILE_WORDS.search(s.group("q")):
                return _search(browser, "google", s.group("q"), _followup=True)
    if not m.group("verb") and name not in ("settings", "preview", "browser"):
        # "open chrome" … "slack": carry on opening
        if name in _installed_app_paths() or (name in _APP_ALIASES and _app_path_for(name) is not None):
            path = _app_path_for(name)
            if path is not None:
                return AgentIntent("launch_thing", args={"target": path.stem, "kind": "app", "said": name})
    return None


def parse_browse(cmd: str, raw: str = "") -> Optional[AgentIntent]:
    """'open chrome then youtube', 'youtube lo-fi beats', 'search youtube for …'."""
    c = (cmd or "").strip()
    if not c:
        return None

    # "open youtube in brave", "open youtube brave browser"
    m = re.match(rf"^(?:(?:open|launch|start|go to)\s+)?(?:youtube|yt|you tube)\s+(?:(?:in|on|with|using)\s+)?(?:the\s+)?(?P<br>{_BROWSER_WORDS})$", c)
    if m:
        browser = _browser_tail("x in " + m.group("br"))[1]
        return AgentIntent("browse_web", args={"browser": browser, "site": "youtube", "query": "", "home_only": True})
    named = parse_site_search(c)
    if named is not None:
        return named

    # "open google chrome and search youtube" / "open chrome and search for cats"
    opened = re.match(
        r"^(?:open|launch|start)\s+"
        r"(?P<br>google chrome|chrome|brave|safari|firefox|edge|browser)\s+"
        r"(?:and|then)\s+(?:search|google|look up)(?:\s+for)?\s+(?P<q>.+)$",
        c,
        re.I,
    )
    if opened:
        query = opened.group("q").strip(" .,")
        site = "google"
        on_youtube = re.match(r"^(?:on\s+)?(?:youtube|yt|you tube)\s+(?:for\s+)?(?P<yq>.+)$", query, re.I)
        if on_youtube:
            site = "youtube"
            query = on_youtube.group("yq").strip(" .,")
        if query:
            browser = _BROWSER_ALIASES.get(opened.group("br").lower(), "Google Chrome")
            return AgentIntent(
                "browse_web",
                args={"browser": browser, "site": site, "query": query, "home_only": False},
            )

    # open [chrome|brave] then youtube [query]
    m = re.match(
        r"^(?:open|launch|start)\s+"
        r"(?:(?P<br>chrome|google chrome|brave|safari|firefox|edge|browser)\s+)?"
        r"(?:then\s+|and\s+|→\s*)?"
        r"(?:go to\s+|open\s+)?"
        r"(?:youtube|yt|you tube)"
        r"(?:\s+(?:and\s+)?(?:search(?:\s+for)?|find|play|look up|for))?"
        r"\s*(?P<q>.*)$",
        c,
        re.I,
    )
    if m and (m.group("br") or "youtube" in c or "yt" in c.split()):
        q = (m.group("q") or "").strip(" .,")
        br = (m.group("br") or "chrome").lower()
        # "open chrome then youtube" (no query) → ask for video name; plain "open youtube" → home
        chained = bool(re.search(r"\b(?:then|and)\b", c)) or bool(m.group("br"))
        args: Dict[str, Any] = {
            "browser": _BROWSER_ALIASES.get(br, "Google Chrome"),
            "site": "youtube",
            "query": q,
            "home_only": (not q) and not chained,
        }
        # Raw case for the query if present
        if q and raw:
            rm = re.search(r"(?:youtube|yt)\s+(?:and\s+)?(?:search(?:\s+for)?|find|play|for)?\s*(.+)$", raw, re.I)
            if rm and rm.group(1).strip():
                args["query"] = rm.group(1).strip(" .,")
                args["home_only"] = False
        return AgentIntent("browse_web", args=args)

    if re.fullmatch(r"youtube|yt|you tube", c, re.I):
        return AgentIntent("browse_web", args={"browser": "Google Chrome", "site": "youtube", "query": "", "home_only": True})

    # youtube <query> / yt <query>
    m = re.match(r"^(?:youtube|yt|you tube)\s+(?P<q>.+)$", c, re.I)
    if m:
        q = m.group("q").strip()
        if q in ("home", "homepage", "main page"):
            return AgentIntent("browse_web", args={"browser": "Google Chrome", "site": "youtube", "query": "", "home_only": True})
        return AgentIntent("browse_web", args={"browser": "Google Chrome", "site": "youtube", "query": q, "home_only": False})

    # search/find/play on youtube for …
    m = re.match(
        r"^(?:search|find|play|look up)\s+(?:(?:on|in)\s+)?(?:youtube|yt)\s+(?:for\s+)?(?P<q>.+)$",
        c,
        re.I,
    ) or re.match(
        r"^(?:search|find|play)\s+(?P<q>.+?)\s+(?:on|in)\s+(?:youtube|yt)$",
        c,
        re.I,
    )
    if m:
        return AgentIntent(
            "browse_web",
            args={"browser": "Google Chrome", "site": "youtube", "query": m.group("q").strip(), "home_only": False},
        )

    # just "open youtube" / "go to youtube"
    if re.match(r"^(?:open|launch|go to|show)\s+(?:the\s+)?(?:youtube|yt)(?:\s+(?:app|website|site|home))?$", c):
        return AgentIntent(
            "browse_web",
            args={"browser": "Google Chrome", "site": "youtube", "query": "", "home_only": True},
        )

    return None


def browse_question(args: Dict[str, Any]) -> Optional[Tuple[str, str, List[Tuple[str, str]]]]:
    """Ask for the video name when the user only said open chrome → youtube."""
    if args.get("home_only") and not args.get("query"):
        # They only asked to open YouTube — still confirm, but no query slot needed
        return None
    if not str(args.get("query") or "").strip() and not args.get("home_only"):
        browser = str(args.get("browser") or "Chrome")
        return (
            "query",
            f"What should I search for on YouTube in {browser}?\nType a video name, or open YouTube without searching.",
            [("Just open YouTube", "just open youtube"), ("Cancel", "cancel")],
        )
    return None


def fill_browse(args: Dict[str, Any], slot: str, answer: str) -> str:
    t = (answer or "").strip()
    n = normalize(t)
    if slot == "query":
        if re.match(r"^(?:just open(?: youtube)?|open youtube(?: home)?|home|homepage|nothing|skip|no search)$", n):
            args["home_only"] = True
            args["query"] = ""
            return ""
        if re.match(r"^(?:cancel|never ?mind|stop)$", n):
            return "__cancel__"
        if not t:
            return "Type a video name, or say “just open YouTube”."
        if not _safe_name(t):
            return "That search looks unsafe. Try a plain video name."
        args["query"] = t
        args["home_only"] = False
        return ""
    return ""


def preview_browse(host: Any, intent: AgentIntent, session: Any) -> str:
    a = intent.args or {}
    browser = str(a.get("browser") or "Google Chrome")
    q = str(a.get("query") or "").strip()
    _key, site = _site(a)
    if a.get("home_only") or not q:
        return (
            f"Open {browser} to {site} home?\n"
            "Nothing else will run until you confirm."
        )
    return (
        f"Open {browser} and search {site} for:\n"
        f"“{q}”\n"
        "Confirm to continue."
    )


def _site(args: Dict[str, Any]) -> Tuple[str, str]:
    """(key, spoken name) of the site a request is about; YouTube when it's missing or unknown."""
    key = normalize(str(args.get("site") or "youtube"))
    key = _SITE_ALIASES.get(key, key)
    if key not in SITES:
        key = "youtube"
    return key, SITES[key][0]


def _site_url(key: str, query: str = "", home_only: bool = False) -> str:
    if home_only or not query.strip():
        return SITES[key][1]
    return SEARCH_URLS.get(key, SEARCH_URLS["google"]) + quote_plus(query.strip())


def _open_browser_url(browser: str, url: str) -> Tuple[bool, str]:
    if sys.platform == "darwin":
        bundle = _app_path_for(browser)
        try:
            if bundle is not None and bundle.exists():
                res = subprocess.run(
                    ["open", "-a", str(bundle), url],
                    capture_output=True,
                    text=True,
                    timeout=8,
                )
                if res.returncode == 0:
                    return True, bundle.stem
            res = subprocess.run(
                ["open", "-a", browser, url],
                capture_output=True,
                text=True,
                timeout=8,
            )
            if res.returncode == 0:
                return True, browser
            # Last resort: default browser
            if _open_url(url):
                return True, "your browser"
            err = (res.stderr or "").strip().splitlines()[-1] if res.stderr else "Couldn't open the browser."
            return False, err[:160]
        except Exception as exc:
            return False, str(exc)[:160]
    if _open_url(url):
        return True, browser
    return False, "Couldn't open the link."


def run_browse_web(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    a = intent.args or {}
    browser = str(a.get("browser") or "Google Chrome")
    q = str(a.get("query") or "").strip()
    home_only = bool(a.get("home_only")) or not q
    if q and not _safe_name(q):
        return ToolResult("That search looks unsafe.", ok=False)
    key, site = _site(a)
    url = _site_url(key, q, home_only=home_only)
    ok, name = _open_browser_url(browser, url)
    if not ok:
        return ToolResult(f"Couldn't open {browser}. {name}", ok=False)
    if home_only:
        return ToolResult(f"Opened {site} in {name}.", speak=f"Opening {site} in {name}.")
    return ToolResult(
        f"Opened {site} in {name}.\nSearching for “{q}”.",
        speak=f"Opening {site} and searching for {q}.",
    )


HANDLERS_BROWSE: Dict[str, Any] = {
    "browse_web": run_browse_web,
}

"""Configuration management and default rules for DropSort."""

from __future__ import annotations

import json
import logging
import os
import tempfile
import time
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

from dropsort.platform_utils import get_app_data_dir, get_downloads_dir

logger = logging.getLogger(__name__)

DEFAULT_PDF_RULES: Dict[str, List[str]] = {
    "Invoices & Receipts": [
        "invoice",
        "receipt",
        "bill to",
        "amount due",
        "subtotal",
        "tax invoice",
        "payment due",
        "order summary",
        "paid in full",
        "gst",
        "vat",
        "total amount",
        "purchase order",
    ],
    "Finance & Tax": [
        "bank statement",
        "account summary",
        "balance",
        "transaction",
        "tax return",
        "form 16",
        "w-2",
        "1099",
        "routing number",
        "iban",
        "credit card statement",
        "dividend",
        "portfolio",
    ],
    "Resumes & Career": [
        "curriculum vitae",
        "resume",
        "work experience",
        "education",
        "skills",
        "references",
        "linkedin",
        "github",
        "bachelor of",
        "master of",
        "employment history",
        "offer letter",
    ],
    "Tickets & Travel": [
        "boarding pass",
        "itinerary",
        "flight",
        "e-ticket",
        "booking confirmation",
        "pnr",
        "departure",
        "arrival",
        "hotel reservation",
        "check-in",
        "seat",
        "gate",
    ],
    "Contracts & Legal": [
        "agreement",
        "terms and conditions",
        "hereby",
        "party of the first",
        "indemnify",
        "confidentiality",
        "non-disclosure",
        "governing law",
        "witnesseth",
        "signature",
        "lease",
        "warranty",
    ],
    "Books & Papers": [
        "abstract",
        "introduction",
        "references",
        "bibliography",
        "chapter 1",
        "table of contents",
        "preface",
        "isbn",
        "et al.",
        "methodology",
        "conclusion",
        "university",
    ],
    "Manuals & Guides": [
        "user manual",
        "quick start",
        "installation guide",
        "troubleshooting",
        "safety instructions",
        "specifications",
        "getting started",
        "documentation",
        "handbook",
        "operating instructions",
    ],
}

DEFAULT_CATEGORY_EXTENSIONS: Dict[str, List[str]] = {
    "Images": [
        ".png",
        ".jpg",
        ".jpeg",
        ".webp",
        ".heic",
        ".heif",
        ".gif",
        ".svg",
        ".bmp",
        ".tiff",
        ".tif",
        ".avif",
        ".ico",
        ".raw",
        ".dng",
    ],
    "Music": [
        ".mp3",
        ".wav",
        ".flac",
        ".m4a",
        ".aac",
        ".ogg",
        ".opus",
        ".wma",
        ".aiff",
        ".alac",
    ],
    "Videos": [
        ".mp4",
        ".mov",
        ".mkv",
        ".webm",
        ".avi",
        ".m4v",
        ".wmv",
        ".flv",
        ".mpg",
        ".mpeg",
    ],
    "Tools & Installers": [
        ".dmg",
        ".pkg",
        ".exe",
        ".msi",
        ".appimage",
        ".deb",
        ".rpm",
        ".apk",
        ".ipa",
        ".jar",
        ".torrent",
        ".zip",
        ".tar",
        ".gz",
        ".tgz",
        ".bz2",
        ".xz",
        ".7z",
        ".rar",
        ".iso",
        ".whl",
        ".vsix",
    ],
    "Documents": [
        ".doc",
        ".docx",
        ".xls",
        ".xlsx",
        ".ppt",
        ".pptx",
        ".pages",
        ".numbers",
        ".key",
        ".csv",
        ".txt",
        ".md",
        ".rtf",
        ".odt",
        ".ods",
        ".odp",
        ".epub",
        ".ics",
    ],
    "Code & Data": [
        ".py",
        ".js",
        ".ts",
        ".tsx",
        ".jsx",
        ".json",
        ".yaml",
        ".yml",
        ".toml",
        ".sql",
        ".sh",
        ".html",
        ".css",
        ".xml",
        ".log",
        ".tsv",
        ".ipynb",
        ".ini",
    ],
}

DEFAULT_IGNORE_EXTENSIONS: List[str] = [
    ".crdownload",
    ".download",
    ".part",
    ".tmp",
    ".partial",
    ".opdownload",
]

DEFAULT_SCREENSHOT_PATTERNS: List[str] = [
    "screenshot",
    "screen shot",
    "cleanshot",
    "snip",
    "flameshot",
    "spectacle",
    "screencapture",
    "captura",
]

DEFAULT_DOMAIN_RULES: Dict[str, str] = {
    "arxiv.org": "PDFs/Books & Papers",
    "scholar.google.com": "PDFs/Books & Papers",
    "stripe.com": "PDFs/Invoices & Receipts",
    "razorpay.com": "PDFs/Invoices & Receipts",
    "github.com": "Code & Data",
    "figma.com": "Images",
}


@dataclass
class DropSortConfig:
    """User-configurable settings for DropSort."""

    watch_dir: str = field(default_factory=lambda: str(get_downloads_dir()))
    watch_dirs: List[str] = field(default_factory=list)
    onboarding_completed: bool = False
    privacy_consent_accepted: bool = False
    user_name: str = ""
    user_avatar: str = "fox"
    coffee_count: int = 0
    coffee_date: str = field(default_factory=lambda: date.today().isoformat())
    coffee_url: str = ""
    show_popup_widget: bool = True
    floating_folder_enabled: bool = False
    floating_folder_pos: str = ""
    voice_agent_enabled: bool = False
    agent_use_apple_apps: bool = True  # macOS: reminders / calendar / notes go to Apple's apps (else kept inside DropSort)
    agent_smart_index: bool = True  # describe images / index documents with local models so the agent finds them by content
    agent_local_ai: bool = True  # agent asks local Ollama (if running) when its rules don't understand
    voice_pause_secs: float = 1.5  # silence that ends a spoken request (Settings › Wait before answering)
    agent_voice: str = ""  # macOS voice for spoken replies ("" = the most natural one installed)
    voice_replies_enabled: bool = True  # agent answers voice commands out loud (offline OS voice)
    voice_followup_seconds: int = 8  # after "drop …", accept follow-ups without the wake word
    voice_followup_enabled: bool = True  # right after an answer, a follow-up request needs no wake word (only real requests)
    agent_confirm_risky: bool = True  # ask "yes/no" before the agent moves files or adds rules
    agent_phrase_aliases: Dict[str, str] = field(default_factory=dict)  # taught phrases -> commands
    agent_docs_folder: str = ""  # where the agent creates documents ("" = remembered folder, else ~/Documents)
    agent_doc_prefs: Dict[str, Any] = field(default_factory=dict)  # learned: usual items, format and folder per kind
    agent_weekly_recap: bool = True  # Monday-morning recap from the floating agent
    agent_last_weekly_recap: str = ""  # ISO date of the last recap shown
    agent_global_hotkey: bool = True  # Ctrl+Shift+Space anywhere = talk to the agent
    auto_watch: bool = True
    auto_sort_paused: bool = False  # "Pause until resumed" survives a restart
    # When auto-sort last stopped (paused or switched off); files that arrive after this
    # are sorted as soon as it runs again. 0 = nothing to catch up.
    auto_sort_stopped_at: float = 0.0
    organize_on_startup: bool = False
    start_at_login: bool = True
    auto_check_updates: bool = True
    last_notified_update: str = ""
    safe_desktop_documents_mode: bool = True
    use_extension_registry: bool = True
    nested_category_folders: bool = True
    enabled_categories: List[str] = field(
        default_factory=lambda: [f"CAT-{i:03d}" for i in range(1, 16)]
    )
    custom_extensions: Dict[str, Dict[str, str]] = field(default_factory=dict)
    smart_pdf_rename: bool = False
    auto_clean_installers_days: int = 0
    confirm_large_batch_threshold: int = 15
    confirm_undo_batch_threshold: int = 10
    restoration_protection_mode: str = "until_manual"  # "until_manual" | "1h" | "24h" | "permanent" | "none"
    # Leave a hidden link at a sorted download's old path so the browser can still open it.
    # Hours to keep each link; 0 turns it off.
    browser_link_hours: int = 1
    history_retention_limit: int = 0  # 0 = Unlimited local history
    organization_mode: str = "smart_review"  # "automatic", "smart_review", "manual"
    analytics_active_tab: int = 0
    analytics_period_days: int = 14
    rules_active_tab: int = 0
    # Module 06 | Settings fields (authoritative single source of truth)
    settings_active_section: int = 0
    launch_in_tray: bool = False
    minimize_to_tray: bool = True
    remember_window_geometry: bool = True
    window_geometry: str = ""
    default_opening_page: int = 0  # 0..5 (Home..Settings)
    text_scale_pct: int = 100  # 90, 100, 110, 120
    display_density: str = "comfortable"  # "comfortable" | "compact"
    reduce_animations: bool = False
    confirm_large_file_mb: int = 1024  # 0 = Never ask for single huge files
    local_only_ai: bool = True
    authorized_remote_endpoints: List[str] = field(default_factory=list)
    ocr_languages: str = "eng"
    ocr_page_limit: int = 10
    quiet_hours_enabled: bool = False
    quiet_hours_start: str = "22:00"
    quiet_hours_end: str = "07:00"
    notification_events: Dict[str, bool] = field(
        default_factory=lambda: {
            "file_moved": True,
            "batch_complete": True,
            "errors": True,
            "updates": True,
        }
    )
    notification_group_batch: bool = True
    notification_include_paths: bool = False
    persistent_content_indexing: bool = True
    performance_profile: str = "balanced"  # "low_resource" | "balanced" | "high_throughput"
    worker_concurrency: int = 2
    cache_limit_mb: int = 250
    min_free_disk_mb: int = 512
    auto_backup_enabled: bool = True
    backup_retention: int = 7
    release_channel: str = "stable"  # "stable" | "beta"
    custom_shortcuts: Dict[str, str] = field(default_factory=dict)
    custom_rules: List[Dict[str, object]] = field(default_factory=list)
    rule_suggestions: List[Dict[str, object]] = field(default_factory=list)
    correction_counts: Dict[str, List[Dict[str, str]]] = field(default_factory=dict)
    dismissed_learning_patterns: List[str] = field(default_factory=list)
    learning_threshold: int = 3
    report_presets: Dict[str, Dict[str, object]] = field(default_factory=dict)
    folder_organization_modes: Dict[str, str] = field(default_factory=dict)
    ignore_filenames: List[str] = field(default_factory=list)
    temporary_ignores: Dict[str, float] = field(default_factory=dict)
    sidebar_collapsed: bool = False
    theme: str = "light"  # "light" or "dark"
    duplicate_policy: str = "rename"  # "rename" or "skip_exact"
    screenshots_folder: str = "Screenshots"
    pdfs_folder: str = "PDFs"
    pdf_fallback_folder: str = "General"
    other_folder: str = ""  # Empty means leave unmatched files in root Downloads
    use_ollama_fallback: bool = False
    ai_smart_nesting: bool = False
    ai_max_depth: int = 3
    ai_confidence_threshold: float = 0.72
    ai_smart_rename: bool = False
    ai_rename_template: str = ""
    ai_vision_enabled: bool = True
    ai_vision_model: str = ""
    ollama_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.2"  # daily model: commands, sorting, short replies
    ollama_mid_model: str = ""  # hard text when the smart model does not fit in free memory
    ollama_smart_model: str = ""  # harder work: coding, writing, maths, science, problem solving
    use_ocr_fallback: bool = True
    stability_wait_seconds: float = 0.8
    pdf_rules: Dict[str, List[str]] = field(
        default_factory=lambda: {k: list(v) for k, v in DEFAULT_PDF_RULES.items()}
    )
    custom_keyword_rules: Dict[str, List[str]] = field(default_factory=dict)
    domain_rules: Dict[str, str] = field(default_factory=lambda: dict(DEFAULT_DOMAIN_RULES))
    category_extensions: Dict[str, List[str]] = field(
        default_factory=lambda: {k: list(v) for k, v in DEFAULT_CATEGORY_EXTENSIONS.items()}
    )
    ignore_extensions: List[str] = field(default_factory=lambda: list(DEFAULT_IGNORE_EXTENSIONS))
    screenshot_patterns: List[str] = field(default_factory=lambda: list(DEFAULT_SCREENSHOT_PATTERNS))

    def __post_init__(self) -> None:
        if not self.watch_dirs:
            fallback = self.watch_dir or str(get_downloads_dir())
            self.watch_dirs = [fallback]
        self.watch_dir = self.watch_dirs[0]
        if not isinstance(self.notification_events, dict) or not self.notification_events:
            self.notification_events = {
                "file_moved": True,
                "batch_complete": True,
                "errors": True,
                "updates": True,
            }
        self.sync_daily_coffee()

    @staticmethod
    def is_loopback_url(url: str) -> bool:
        """Return True if ``url`` points strictly to loopback (localhost / 127.0.0.1 / ::1)."""
        raw = (url or "").strip()
        if not raw:
            return False
        parsed = urlparse(raw if "://" in raw else f"http://{raw}")
        host = (parsed.hostname or "").strip().lower()
        return host in {"localhost", "127.0.0.1", "::1"}

    def is_ai_endpoint_allowed(self, url: Optional[str] = None) -> Tuple[bool, str]:
        """Enforce local-only AI boundary unless endpoint is explicitly authorized (SVAL-10, SVAL-11)."""
        target = (url if url is not None else self.ollama_url).strip()
        if not target:
            return False, "No Ollama endpoint configured."
        if self.is_loopback_url(target):
            return True, "Local loopback endpoint verified."
        normalized = target.rstrip("/").lower()
        authorized = {str(u).strip().rstrip("/").lower() for u in self.authorized_remote_endpoints if str(u).strip()}
        if not self.local_only_ai and normalized in authorized:
            return True, "Explicitly authorized remote endpoint."
        if self.local_only_ai:
            return False, f"Blocked remote AI endpoint '{target}' while Local-Only AI mode is active."
        return False, f"Remote AI endpoint '{target}' requires explicit authorization before use."

    def is_in_quiet_hours(self, now_dt: Optional[datetime] = None) -> bool:
        """Return True if quiet hours are active at ``now_dt`` (supports overnight ranges like 22:00-07:00)."""
        if not self.quiet_hours_enabled:
            return False
        now_t = (now_dt or datetime.now()).time()
        try:
            sh, sm = [int(p) for p in str(self.quiet_hours_start or "22:00").split(":", 1)]
            eh, em = [int(p) for p in str(self.quiet_hours_end or "07:00").split(":", 1)]
            cur_m = now_t.hour * 60 + now_t.minute
            start_m = (sh % 24) * 60 + (sm % 60)
            end_m = (eh % 24) * 60 + (em % 60)
        except Exception:
            return False
        if start_m == end_m:
            return True
        if start_m < end_m:
            return start_m <= cur_m < end_m
        # Overnight wrap (e.g. 22:00 -> 07:00)
        return cur_m >= start_m or cur_m < end_m

    def is_notification_allowed(self, event_type: str = "file_moved", now_dt: Optional[datetime] = None) -> bool:
        """Check whether a non-critical notification should display given toggles & quiet hours."""
        if not bool(self.notification_events.get(event_type, True)):
            return False
        if event_type != "errors" and self.is_in_quiet_hours(now_dt):
            return False
        return True

    def safe_save(self, path: Path | None = None) -> Tuple[bool, str]:
        """Atomically persist config and return (ok, error_message) without discarding on failure (SVAL-45)."""
        try:
            self.save(path=path)
            return True, ""
        except Exception as exc:
            logger.error("Failed to save DropSort configuration: %s", exc)
            return False, str(exc)

    def sync_daily_coffee(self, today_iso: Optional[str] = None) -> bool:
        """Reset daily coffee counter when the local calendar day changes. Returns True if changed."""
        local_today = today_iso or date.today().isoformat()
        if not self.coffee_date:
            self.coffee_date = local_today
            return True
        if self.coffee_date != local_today:
            self.coffee_count = 0
            self.coffee_date = local_today
            return True
        return False

    def managed_root_folders(self) -> List[str]:
        """Return folder names created inside watch_dir that the watcher must never re-sort."""
        names = [self.screenshots_folder, self.pdfs_folder]
        names.extend(self.category_extensions.keys())
        names.extend(self.custom_keyword_rules.keys())
        if self.use_extension_registry:
            try:
                from dropsort.extension_registry import get_extension_registry

                names.extend(get_extension_registry().category_folder_names())
            except Exception:
                pass
        if self.other_folder:
            names.append(self.other_folder)
        return list(dict.fromkeys(names))

    def is_category_enabled(self, category_id: str) -> bool:
        return category_id in set(self.enabled_categories)

    def set_category_enabled(self, category_id: str, enabled: bool) -> None:
        cur = list(self.enabled_categories)
        if enabled and category_id not in cur:
            cur.append(category_id)
        elif not enabled and category_id in cur:
            cur.remove(category_id)
        self.enabled_categories = cur

    def add_custom_extension(
        self,
        ext: str,
        category_id_or_name: str,
        subcategory: str = "",
        allow_overwrite: bool = False,
    ) -> Tuple[bool, str]:
        """Validate and save a custom extension mapping without conflicting defaults (EXT-03, EXT-20)."""
        from dropsort.extension_registry import get_extension_registry

        reg = get_extension_registry()
        ok, norm, cid_or_err = reg.validate_custom_extension(
            ext,
            category_id_or_name,
            subcategory=subcategory,
            existing_custom=self.custom_extensions,
            allow_overwrite=allow_overwrite,
        )
        if not ok:
            return False, cid_or_err
        updated = dict(self.custom_extensions)
        updated[norm] = {
            "category_id": cid_or_err,
            "subcategory": (subcategory or "").strip(),
        }
        self.custom_extensions = updated
        return True, f"Mapped '{norm}' -> {reg.categories_by_id[cid_or_err].name}"

    def get_effective_mode(self, folder: Optional[Path] = None) -> str:
        """Return effective organization mode ('automatic', 'smart_review', 'manual') for folder."""
        valid = ("automatic", "smart_review", "manual")
        if folder is not None:
            raw_key = str(Path(folder).expanduser())
            ov = self.folder_organization_modes.get(raw_key)
            if ov in valid:
                return ov
        return self.organization_mode if self.organization_mode in valid else "smart_review"

    def set_folder_mode(self, folder: str, mode: Optional[str]) -> None:
        key = str(Path(folder).expanduser())
        updated = dict(self.folder_organization_modes)
        if not mode or mode in ("default", "global"):
            updated.pop(key, None)
        elif mode in ("automatic", "smart_review", "manual"):
            updated[key] = mode
        self.folder_organization_modes = updated

    def daily_ollama_model(self) -> str:
        """Model for everyday commands, sorting, and short replies."""
        return (self.ollama_model or "llama3.2").strip() or "llama3.2"

    def mid_ollama_model(self) -> str:
        """Model for hard text when the smart model does not fit in free memory."""
        return str(getattr(self, "ollama_mid_model", "") or "").strip()

    def smart_ollama_model(self) -> str:
        """Model for coding, writing, maths, science, and longer problem solving."""
        smart = str(getattr(self, "ollama_smart_model", "") or "").strip()
        return smart or self.daily_ollama_model()

    def is_temporarily_ignored(self, name: str, now: Optional[float] = None) -> bool:
        cur = time.time() if now is None else now
        low = (name or "").strip().lower()
        for pat, expiry in list(self.temporary_ignores.items()):
            if expiry <= cur:
                continue
            if pat.strip().lower() == low:
                return True
        return False

    def add_temporary_ignore(self, name: str, hours: float = 24.0) -> None:
        clean = (name or "").strip()
        if not clean:
            return
        updated = dict(self.temporary_ignores)
        updated[clean] = time.time() + max(0.1, float(hours)) * 3600.0
        self.temporary_ignores = updated

    def remove_ignore(self, name: str) -> bool:
        changed = False
        if name in self.ignore_filenames:
            self.ignore_filenames = [x for x in self.ignore_filenames if x != name]
            changed = True
        if name in self.temporary_ignores:
            updated = dict(self.temporary_ignores)
            updated.pop(name, None)
            self.temporary_ignores = updated
            changed = True
        return changed

    @classmethod
    def config_path(cls) -> Path:
        return get_app_data_dir() / "config.json"

    @classmethod
    def load(cls, path: Path | None = None) -> "DropSortConfig":
        target = path or cls.config_path()
        if not target.exists():
            cfg = cls()
            cfg.save(target)
            return cfg
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("config root is not a JSON object")
            defaults = asdict(cls())
            filtered = {k: v for k, v in raw.items() if k in defaults}
            defaults.update(filtered)
            return cls(**defaults)
        except Exception as exc:
            # Never silently discard user settings: keep the unreadable file aside so the
            # next save() cannot destroy the only copy of the user's rules and folders.
            backup = target.with_name(f"{target.name}.corrupt-{int(time.time())}")
            try:
                os.replace(target, backup)
                logger.warning("Unreadable config %s (%s); backed up to %s", target, exc, backup)
            except OSError as move_exc:
                logger.warning("Unreadable config %s (%s); backup failed: %s", target, exc, move_exc)
            return cls()

    def save(self, path: Path | None = None) -> None:
        """Atomically write config (temp file + fsync + replace) so a crash never truncates it."""
        target = path or self.config_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(asdict(self), indent=2)
        fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_name, target)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

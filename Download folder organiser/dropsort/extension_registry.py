"""Master File Extension Database loader, protection guard, signature resolver, and related-group planner."""

from __future__ import annotations

from dataclasses import dataclass, field
from fnmatch import fnmatch
from functools import lru_cache
import json
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

_REGISTRY_PATH = Path(__file__).resolve().parent / "data" / "extension_registry.json"

_TAX_YEAR_RE = re.compile(r"^\.tax[0-9]{4}$")
_SPLIT_ARCHIVE_Z_RE = re.compile(r"\.z[0-9]{2,}$")
_SPLIT_ARCHIVE_R_RE = re.compile(r"\.r[0-9]{2,}$")
_SPLIT_ARCHIVE_NUM_RE = re.compile(r"\.(7z|zip)\.[0-9]{3,}$")
_RAR_PART_RE = re.compile(r"^(?P<stem>.+)\.part(?P<num>[0-9]+)\.rar$", re.IGNORECASE)
_NUMBERED_PART_RE = re.compile(r"^(?P<base>.+?\.(?:7z|zip))\.(?P<num>[0-9]{3,})$", re.IGNORECASE)
_SPLIT_VOL_RE = re.compile(r"^(?P<stem>.+)\.(?P<prefix>[zr])(?P<num>[0-9]{2,})$", re.IGNORECASE)

_PROJECT_MARKER_FILES = frozenset(
    {
        ".git",
        "pyproject.toml",
        "package.json",
        "Cargo.toml",
        "pom.xml",
        "go.mod",
        "Makefile",
        "CMakeLists.txt",
        "setup.py",
        "composer.json",
    }
)

_SUBTITLE_SUFFIXES = (".srt", ".ass", ".ssa", ".vtt", ".sub", ".idx")
_PHOTO_SIDECAR_SUFFIXES = (".xmp", ".aae", ".dop", ".pp3")
_VIDEO_EXTS = frozenset(
    {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".wmv", ".flv", ".mpg", ".mpeg", ".ts", ".m2ts"}
)
_IMAGE_EXTS = frozenset(
    {
        ".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp", ".tiff", ".tif", ".dng",
        ".cr2", ".cr3", ".crw", ".nef", ".nrw", ".arw", ".raf", ".orf", ".rw2", ".rwl",
        ".pef", ".sr2", ".srf", ".mos", ".mrw", ".erf", ".kdc", ".3fr", ".fff", ".iiq", ".raw",
    }
)
_GIS_SHP_REQUIRED = frozenset({".shp", ".shx", ".dbf"})
_GIS_SHP_ALL = frozenset({".shp", ".shx", ".dbf", ".prj", ".cpg", ".sbn", ".sbx"})
_DB_EXTS = frozenset({".db", ".db3", ".sqlite", ".sqlite3", ".s3db"})
_DB_SIDECAR_TAILS = ("-wal", "-shm", "-journal")


@dataclass(frozen=True)
class CategorySpec:
    id: str
    name: str
    availability: str  # "Standard" | "Professional"
    enabled_by_default: bool
    default_folder: str
    color_hex: str
    processing_policy: str
    folder_creation: str


@dataclass(frozen=True)
class SubcategorySpec:
    id: str
    category_id: str
    name: str
    default_folder: str


@dataclass(frozen=True)
class ProtectionRule:
    id: str
    match_type: str
    pattern: str
    action: str  # "Wait" | "Skip" | "Protect" | "Review" | "Group"
    category: str
    rule: str
    enabled_by_default: bool


@dataclass(frozen=True)
class RelatedGroupSpec:
    id: str
    name: str
    patterns: Tuple[str, ...]
    logic: str
    policy: str
    category_id: str


@dataclass(frozen=True)
class AmbiguitySpec:
    id: str
    extension: str
    possible_formats: str
    candidates: str
    approved_default_category_id: str
    policy: str
    resolution_logic: str
    protection_id: str


@dataclass(frozen=True)
class ExtensionSpec:
    id: str
    extension: str
    category_id: str
    subcategory: str
    family: str
    mime: str
    encoding: str
    mapping_status: str  # "Default" | "Conditional" | "Protected"
    ambiguous: bool
    compound: bool
    signature_check: str
    policy: str
    auto_sort: str
    group_check: bool
    content_extraction: str
    ai_classification: str
    default_enabled: bool
    protection_id: str
    candidates: str
    notes: str


@dataclass(frozen=True)
class SpecialRuleSpec:
    id: str
    name: str
    match_method: str
    pattern: str
    category_id: str
    policy: str


@dataclass(frozen=True)
class ProtectionHit:
    rule_id: str
    action: str  # "Wait" | "Skip" | "Protect" | "Review" | "Group"
    category: str
    reason: str


@dataclass(frozen=True)
class RegistryResolution:
    """Outcome of resolving an extension & signature through the master database."""

    decision: str  # "sort" | "review" | "protect" | "disabled_category" | "unmatched"
    suffix: str
    category_id: str = ""
    category_name: str = ""
    subcategory: Optional[str] = None
    confidence: float = 0.0
    method: str = "extension"
    reason: str = ""
    candidates: str = ""
    protection_id: str = ""


@dataclass
class RelatedGroupMatch:
    group_id: str
    group_name: str
    category_id: str
    category_name: str
    subcategory: Optional[str]
    primary_path: Path
    members: List[Path]
    complete: bool
    protected: bool = False
    reason: str = ""


@dataclass
class RelatedGroupsScan:
    """Result of pre-scanning a watched folder for companion/multi-part file groups."""

    groups: List[RelatedGroupMatch] = field(default_factory=list)
    member_to_group: Dict[Path, RelatedGroupMatch] = field(default_factory=dict)


def normalize_suffix(ext: str) -> str:
    """Normalize a file extension into canonical lowercase form with leading dot."""
    clean = (ext or "").strip().lower()
    if not clean:
        return ""
    if not clean.startswith("."):
        clean = f".{clean}"
    return clean


class ExtensionRegistry:
    """In-memory indexed seed database built from Master File Extension Database V1.0."""

    def __init__(self, raw: Dict[str, Any]) -> None:
        self.version: str = str(raw.get("version", "1.0"))
        self.updated: str = str(raw.get("updated", ""))

        self.categories: Tuple[CategorySpec, ...] = tuple(
            CategorySpec(**item) for item in raw.get("categories", [])
        )
        self.categories_by_id: Dict[str, CategorySpec] = {c.id: c for c in self.categories}
        self.categories_by_name: Dict[str, CategorySpec] = {c.name: c for c in self.categories}
        self.standard_category_ids: Tuple[str, ...] = tuple(
            c.id for c in self.categories if c.availability == "Standard"
        )
        self.professional_category_ids: Tuple[str, ...] = tuple(
            c.id for c in self.categories if c.availability == "Professional"
        )

        self.subcategories: Tuple[SubcategorySpec, ...] = tuple(
            SubcategorySpec(**item) for item in raw.get("subcategories", [])
        )
        self.subcategories_by_cat: Dict[str, List[SubcategorySpec]] = {}
        for sub in self.subcategories:
            self.subcategories_by_cat.setdefault(sub.category_id, []).append(sub)

        self.protections: Tuple[ProtectionRule, ...] = tuple(
            ProtectionRule(**item) for item in raw.get("protections", [])
        )
        self.protections_by_id: Dict[str, ProtectionRule] = {p.id: p for p in self.protections}
        self.protected_suffixes: Dict[str, ProtectionRule] = {}
        self.protected_exact_names: Dict[str, ProtectionRule] = {}
        self.protected_globs: List[ProtectionRule] = []
        self.protected_dir_names: Dict[str, ProtectionRule] = {}
        self.project_build_dirs: Dict[str, ProtectionRule] = {}
        self.system_os_paths: Dict[str, ProtectionRule] = {}
        for rule in self.protections:
            if not rule.enabled_by_default:
                continue
            mtype = rule.match_type
            pat = rule.pattern
            if mtype == "Suffix":
                self.protected_suffixes[normalize_suffix(pat)] = rule
            elif mtype == "Exact filename":
                self.protected_exact_names[pat.lower()] = rule
            elif mtype == "Filename glob":
                self.protected_globs.append(rule)
            elif mtype == "Directory name":
                self.protected_dir_names[pat.lower()] = rule
            elif mtype == "Project directory":
                self.project_build_dirs[pat.lower()] = rule
            elif mtype == "OS path":
                self.system_os_paths[pat.lower()] = rule

        self.related_groups: Tuple[RelatedGroupSpec, ...] = tuple(
            RelatedGroupSpec(
                id=item["id"],
                name=item["name"],
                patterns=tuple(item.get("patterns", [])),
                logic=item.get("logic", ""),
                policy=item.get("policy", ""),
                category_id=item.get("category_id", ""),
            )
            for item in raw.get("related_groups", [])
        )
        self.ambiguities: Tuple[AmbiguitySpec, ...] = tuple(
            AmbiguitySpec(**item) for item in raw.get("ambiguities", [])
        )
        self.ambiguities_by_ext: Dict[str, AmbiguitySpec] = {
            normalize_suffix(a.extension): a for a in self.ambiguities
        }

        self.special_rules: Tuple[SpecialRuleSpec, ...] = tuple(
            SpecialRuleSpec(**item) for item in raw.get("special_rules", [])
        )
        self.extensions: Tuple[ExtensionSpec, ...] = tuple(
            ExtensionSpec(**item) for item in raw.get("extensions", [])
        )
        self.extensions_by_suffix: Dict[str, ExtensionSpec] = {
            normalize_suffix(e.extension): e for e in self.extensions
        }
        # Longest compound suffixes first (e.g. .backup.tar.gz -> .tar.gz -> .d.ts -> .gz)
        compounds = [e.extension for e in self.extensions if e.compound or e.extension.count(".") > 1]
        self.compound_suffixes_desc: Tuple[str, ...] = tuple(
            sorted(set(compounds), key=lambda s: (-s.count("."), -len(s), s))
        )

    def lookup_category(self, cat_id_or_name: str) -> Optional[CategorySpec]:
        if cat_id_or_name in self.categories_by_id:
            return self.categories_by_id[cat_id_or_name]
        if cat_id_or_name in self.categories_by_name:
            return self.categories_by_name[cat_id_or_name]
        low = (cat_id_or_name or "").strip().lower()
        if low == "music":
            return self.categories_by_id.get("CAT-006")
        if low in ("other", "files"):
            return self.categories_by_id.get("CAT-015")
        for c in self.categories:
            if c.name.lower() == low or c.default_folder.lower() == low:
                return c
        return None

    def longest_suffix(self, filename_or_path: Any, extra_suffixes: Sequence[str] = ()) -> str:
        """Return longest normalized suffix matching the registry (PAT-007), else final suffix."""
        name = Path(filename_or_path).name if isinstance(filename_or_path, (Path, str)) else str(filename_or_path)
        low = name.strip().lower()
        if not low or "." not in low or low.startswith(".") and low.count(".") == 1:
            return ""
        extra_compounds = sorted(
            {normalize_suffix(s) for s in extra_suffixes if s and normalize_suffix(s).count(".") > 1},
            key=lambda s: (-s.count("."), -len(s), s),
        )
        for cand in extra_compounds:
            if low.endswith(cand) and len(low) > len(cand):
                return cand
        for cand in self.compound_suffixes_desc:
            if low.endswith(cand) and len(low) > len(cand):
                return cand
        return Path(low).suffix.lower()

    def default_enabled_category_ids(self) -> List[str]:
        return [c.id for c in self.categories if c.enabled_by_default]

    def category_folder_names(self) -> List[str]:
        return [c.default_folder for c in self.categories]

    def validate_custom_extension(
        self,
        ext: str,
        category_id_or_name: str,
        subcategory: str = "",
        existing_custom: Optional[Dict[str, Dict[str, str]]] = None,
        allow_overwrite: bool = False,
    ) -> Tuple[bool, str, str]:
        """Validate a custom extension mapping (EXT-03 duplicate guard, EXT-20 custom schema)."""
        norm = normalize_suffix(ext)
        if not norm or norm == "." or any(ch in norm for ch in (" ", "/", "\\", "*", "?", "\x00")):
            return False, norm, "Invalid extension suffix format."
        cat = self.lookup_category(category_id_or_name)
        if cat is None:
            return False, norm, f"Unknown category '{category_id_or_name}'."
        if norm in self.protected_suffixes:
            return False, norm, f"Suffix '{norm}' is protected ({self.protected_suffixes[norm].category})."

        if not allow_overwrite:
            built_in = self.extensions_by_suffix.get(norm)
            if built_in and built_in.mapping_status == "Default" and built_in.category_id != cat.id:
                existing_cat = self.categories_by_id.get(built_in.category_id)
                cname = existing_cat.name if existing_cat else built_in.category_id
                return (
                    False,
                    norm,
                    f"Conflicting default: '{norm}' is already mapped to '{cname}'.",
                )
            if existing_custom and norm in existing_custom:
                prev_cid = existing_custom[norm].get("category_id", "")
                if prev_cid and prev_cid != cat.id:
                    return False, norm, f"Conflicting custom default for '{norm}' ({prev_cid})."
        return True, norm, cat.id


@lru_cache(maxsize=1)
def get_extension_registry() -> ExtensionRegistry:
    raw = json.loads(_REGISTRY_PATH.read_text(encoding="utf-8"))
    return ExtensionRegistry(raw)


def _is_inside_dev_project(dir_path: Path) -> bool:
    for parent in (dir_path.parent, dir_path.parent.parent):
        try:
            if not parent.exists():
                continue
            for marker in _PROJECT_MARKER_FILES:
                if (parent / marker).exists():
                    return True
        except OSError:
            continue
    return False


def _is_system_os_path(path: Path) -> Optional[str]:
    """Check canonical OS system locations without blocking benign folders named 'System'."""
    try:
        resolved = path.resolve()
    except OSError:
        resolved = path
    posix = resolved.as_posix().lower()
    if posix.startswith("/system/") or posix == "/system":
        return "PRO-101"
    if posix.startswith("/library/") or posix == "/library":
        return "PRO-102"
    if posix.startswith("/applications/") or posix == "/applications":
        return "PRO-100"
    if ":/windows/" in posix or posix.endswith(":/windows"):
        return "PRO-097"
    if ":/program files" in posix:
        return "PRO-098"
    if "/windows/system32" in posix:
        return "PRO-099"
    return None


def _is_cloud_placeholder(path: Path) -> bool:
    name_low = path.name.lower()
    if name_low.endswith(".icloud"):
        return True
    return False


def evaluate_protection(
    path: Path,
    *,
    ignore_globs: Sequence[str] = (),
    ignore_extensions: Sequence[str] = (),
    allow_disk_metadata: bool = True,
    allowed_roots: Optional[Sequence[Path]] = None,
    registry: Optional[ExtensionRegistry] = None,
) -> Optional[ProtectionHit]:
    """Evaluate safety/protection rules PRO-001..PRO-113 before any classification (EXT-26)."""
    reg = registry or get_extension_registry()
    name = path.name
    low = name.lower()

    # 1. Symlink / junction check (PRO-111)
    if allow_disk_metadata:
        try:
            if path.is_symlink():
                return ProtectionHit("PRO-111", "Protect", "Path safety", "Symbolic link or junction")
        except OSError:
            return ProtectionHit("PRO-111", "Protect", "Path safety", "Unreadable path state")

    # 2. Authorized scope boundary (PRO-112)
    if allowed_roots:
        try:
            cand = path.parent.resolve() if allow_disk_metadata else path.parent
            in_scope = any(
                cand == (r.resolve() if allow_disk_metadata else r)
                or (r.resolve() if allow_disk_metadata else r) in cand.parents
                for r in allowed_roots
            )
            if not in_scope:
                return ProtectionHit("PRO-112", "Protect", "Path safety", "Outside authorized watch root")
        except OSError:
            return ProtectionHit("PRO-112", "Protect", "Path safety", "Invalid path scope")

    # 3. OS system location guard (PRO-097..PRO-102)
    if allow_disk_metadata:
        sys_pid = _is_system_os_path(path)
        if sys_pid:
            rule = reg.protections_by_id[sys_pid]
            return ProtectionHit(sys_pid, rule.action, rule.category, rule.rule)

    # 4. Ancestor & bundle directory protections (PRO-028..PRO-032, PRO-082..PRO-096)
    bundle_suffixes = (".app", ".framework", ".bundle", ".plugin", ".appex")
    for ancestor in [path] + list(path.parents):
        anc_low = ancestor.name.lower()
        if not anc_low:
            continue
        for bsuf in bundle_suffixes:
            if anc_low.endswith(bsuf):
                rule = reg.protected_suffixes.get(bsuf)
                pid = rule.id if rule else "PRO-028"
                return ProtectionHit(pid, "Protect", "Application bundles", "Application bundle boundary")
        if ancestor != path:
            if anc_low in reg.protected_dir_names:
                rule = reg.protected_dir_names[anc_low]
                return ProtectionHit(rule.id, rule.action, rule.category, f"Inside protected '{ancestor.name}'")
            if anc_low in reg.project_build_dirs and allow_disk_metadata and _is_inside_dev_project(ancestor):
                rule = reg.project_build_dirs[anc_low]
                return ProtectionHit(rule.id, rule.action, rule.category, f"Inside build dir '{ancestor.name}'")
            if allow_disk_metadata:
                try:
                    if any((ancestor / vcs).is_dir() for vcs in (".git", ".svn", ".hg")):
                        return ProtectionHit(
                            "PRO-082",
                            "Protect",
                            "Project directories",
                            f"Inside version-controlled project '{ancestor.name}'",
                        )
                except OSError:
                    pass

    # 5. Generated DropSort reports (PRO-113)
    if low.startswith("dropsort_report") or low == ".dropsort_report.json":
        rule = reg.protections_by_id["PRO-113"]
        return ProtectionHit(rule.id, rule.action, rule.category, rule.rule)

    # 6. Exact filenames (desktop.ini, Thumbs.db, .DS_Store, .env*, .npmrc, .netrc)
    exact_rule = reg.protected_exact_names.get(low)
    if exact_rule:
        return ProtectionHit(exact_rule.id, exact_rule.action, exact_rule.category, exact_rule.rule)

    # 7. Filename globs (~$*, .env.*)
    for grule in reg.protected_globs:
        if fnmatch(low, grule.pattern.lower()) or fnmatch(name, grule.pattern):
            return ProtectionHit(grule.id, grule.action, grule.category, grule.rule)

    for pat in ignore_globs:
        clean_pat = pat.strip()
        if clean_pat and (fnmatch(low, clean_pat.lower()) or fnmatch(name, clean_pat)):
            return ProtectionHit("CFG-GLOB", "Skip", "Ignored pattern", f"Matches '{clean_pat}'")

    # 8. Hidden / cloud placeholders (PRO-080, PRO-110)
    if _is_cloud_placeholder(path):
        rule = reg.protections_by_id["PRO-080"]
        return ProtectionHit(rule.id, rule.action, rule.category, "Cloud placeholder")
    if name.startswith("."):
        rule = reg.protections_by_id["PRO-110"]
        return ProtectionHit(rule.id, rule.action, rule.category, rule.rule)

    # 9. Suffix protections & user ignore_extensions
    suffix = reg.longest_suffix(path)
    final_suf = path.suffix.lower()
    if final_suf in {normalize_suffix(e) for e in ignore_extensions if e.strip()} or suffix in {
        normalize_suffix(e) for e in ignore_extensions if e.strip()
    }:
        pid = reg.protected_suffixes.get(final_suf) or reg.protected_suffixes.get(suffix)
        return ProtectionHit(
            pid.id if pid else "CFG-IGN",
            pid.action if pid else "Wait",
            pid.category if pid else "Ignored extension",
            pid.rule if pid else "Ignored incomplete/temp extension",
        )

    pro_rule = reg.protected_suffixes.get(suffix) or reg.protected_suffixes.get(final_suf)
    if pro_rule:
        return ProtectionHit(pro_rule.id, pro_rule.action, pro_rule.category, pro_rule.rule)

    return None


def _read_head_bytes(path: Path, limit: int = 4096) -> bytes:
    try:
        if not path.exists() or not path.is_file():
            return b""
        with path.open("rb") as fh:
            return fh.read(limit)
    except OSError:
        return b""


def _inspect_ts_format(head: bytes) -> Optional[str]:
    """Distinguish TypeScript source text vs MPEG Transport Stream video container (AMB-059 / EXT-06)."""
    if not head:
        return None
    # MPEG-TS packets begin with 0x47 sync byte every 188 bytes
    if len(head) >= 189 and head[0] == 0x47 and head[188] == 0x47:
        return "CAT-005"
    if len(head) >= 4 and head[0] == 0x47 and b"\x00" in head[:64]:
        return "CAT-005"
    if b"\x00" not in head:
        try:
            text = head.decode("utf-8")
        except UnicodeDecodeError:
            return None
        ts_markers = (
            "import ", "export ", "interface ", "type ", "const ", "let ",
            "function ", "class ", "enum ", "=>", ": string", ": number", ": boolean",
        )
        if any(tok in text for tok in ts_markers):
            return "CAT-010"
    return None


def _inspect_obj_format(head: bytes) -> Optional[str]:
    """Distinguish Wavefront 3D .obj text vs compiled ELF/Mach-O/COFF object binary (AMB-036)."""
    if not head:
        return None
    if head.startswith((b"\x7fELF", b"\xcf\xfa\xed\xfe", b"\xfe\xed\xfa\xcf", b"MZ", b"\x4c\x01", b"\x64\x86")):
        return "review_binary"
    if b"\x00" not in head:
        try:
            text = head.decode("utf-8", errors="strict")
        except UnicodeDecodeError:
            return None
        for line in text.splitlines()[:12]:
            s = line.strip()
            if s.startswith(("v ", "vn ", "vt ", "f ", "mtllib ", "usemtl ", "o ", "g ", "# Blender", "# Wavefront")):
                return "CAT-019"
    return None


def _inspect_m_format(head: bytes) -> Optional[str]:
    """Distinguish Objective-C (#import/@interface) vs MATLAB (% / function ... end) (AMB-030)."""
    if not head or b"\x00" in head:
        return None
    text = head.decode("utf-8", errors="ignore")
    if any(tok in text for tok in ("#import", "@interface", "@implementation", "@end", "NSObject", "NSString")):
        return "CAT-010"
    if any(tok in text for tok in ("function ", "zeros(", "linspace(", "disp(", "fprintf(")):
        return "CAT-022"
    return None


def resolve_extension(
    path: Path,
    *,
    enabled_category_ids: Optional[Set[str]] = None,
    custom_mappings: Optional[Dict[str, Dict[str, str]]] = None,
    allow_disk_metadata: bool = True,
    registry: Optional[ExtensionRegistry] = None,
) -> RegistryResolution:
    """Resolve extension, special pattern, signature & ambiguity rules for a single path."""
    reg = registry or get_extension_registry()
    enabled = (
        set(enabled_category_ids)
        if enabled_category_ids is not None
        else set(reg.default_enabled_category_ids())
    )
    custom = custom_mappings or {}

    extra_custom_suffixes = tuple(custom.keys())
    suffix = reg.longest_suffix(path, extra_suffixes=extra_custom_suffixes)
    if not suffix:
        return RegistryResolution(
            decision="unmatched",
            suffix="",
            method="no-extension",
            reason="File has no extension (EXT-05)",
        )

    # 1. Special Pattern: PAT-003 ^\.tax[0-9]{4}$ (EXT-27)
    if _TAX_YEAR_RE.match(suffix):
        cat = reg.categories_by_id["CAT-017"]
        if "CAT-017" not in enabled:
            return RegistryResolution(
                decision="disabled_category",
                suffix=suffix,
                category_id="CAT-017",
                category_name=cat.name,
                subcategory="Tax software",
                method="special-pattern",
                reason=f"Tax-year file ({suffix}) requires '{cat.name}' enabled",
            )
        return RegistryResolution(
            decision="sort",
            suffix=suffix,
            category_id="CAT-017",
            category_name=cat.name,
            subcategory="Tax software",
            confidence=0.92,
            method="special-pattern",
            reason=f"Tax-year software file ({suffix})",
        )

    # 2. User custom mappings (EXT-20)
    if suffix in custom:
        entry = custom[suffix]
        cat = reg.lookup_category(entry.get("category_id", ""))
        if cat:
            if cat.id not in enabled:
                return RegistryResolution(
                    decision="disabled_category",
                    suffix=suffix,
                    category_id=cat.id,
                    category_name=cat.name,
                    subcategory=entry.get("subcategory") or None,
                    method="custom-extension",
                    reason=f"Custom rule for '{suffix}' targets disabled category '{cat.name}'",
                )
            return RegistryResolution(
                decision="sort",
                suffix=suffix,
                category_id=cat.id,
                category_name=cat.name,
                subcategory=entry.get("subcategory") or None,
                confidence=0.96,
                method="custom-extension",
                reason=f"Custom extension rule ({suffix})",
            )

    ext_spec = reg.extensions_by_suffix.get(suffix)
    amb_spec = reg.ambiguities_by_ext.get(suffix)

    # 3. Special Pattern: PAT-004 split archive volumes not in static table (e.g. .z03, .r02, .7z.002)
    if ext_spec is None and (
        _SPLIT_ARCHIVE_Z_RE.match(suffix)
        or _SPLIT_ARCHIVE_R_RE.match(suffix)
        or _SPLIT_ARCHIVE_NUM_RE.match(suffix)
    ):
        return RegistryResolution(
            decision="review",
            suffix=suffix,
            category_id="CAT-007",
            category_name="Archives",
            subcategory="Split archives",
            method="split-archive",
            reason=f"Split archive part ({suffix}) — group check required",
        )

    if ext_spec is None:
        return RegistryResolution(
            decision="unmatched",
            suffix=suffix,
            method="unmatched",
            reason=f"Unregistered extension ({suffix})",
        )

    # 4. Content mismatch guard for .pdf (EXT-15)
    if suffix == ".pdf" and allow_disk_metadata:
        head = _read_head_bytes(path, 1024)
        if head and b"%PDF-" not in head:
            return RegistryResolution(
                decision="review",
                suffix=".pdf",
                category_id="CAT-002",
                category_name="PDFs",
                subcategory="Portable Document Format",
                method="content-mismatch",
                reason="Content mismatch: '.pdf' lacks %PDF- header (Review)",
            )

    # 5. Ambiguous extensions without fixed automatic default (AMB-001..AMB-061)
    if ext_spec.mapping_status == "Conditional" or (ext_spec.ambiguous and not ext_spec.default_enabled):
        if suffix == ".ts" and allow_disk_metadata:
            detected_cid = _inspect_ts_format(_read_head_bytes(path, 2048))
            if detected_cid == "CAT-005":
                cat = reg.categories_by_id["CAT-005"]
                return RegistryResolution(
                    decision="sort" if "CAT-005" in enabled else "disabled_category",
                    suffix=".ts",
                    category_id="CAT-005",
                    category_name=cat.name,
                    subcategory="Camera and broadcast",
                    confidence=0.9,
                    method="signature",
                    reason="MPEG transport-stream video (.ts)",
                )
            if detected_cid == "CAT-010":
                cat = reg.categories_by_id["CAT-010"]
                return RegistryResolution(
                    decision="sort" if "CAT-010" in enabled else "disabled_category",
                    suffix=".ts",
                    category_id="CAT-010",
                    category_name=cat.name,
                    subcategory="JavaScript and TypeScript",
                    confidence=0.92,
                    method="signature",
                    reason="TypeScript source (.ts)",
                )
        elif suffix == ".obj" and allow_disk_metadata:
            detected = _inspect_obj_format(_read_head_bytes(path, 2048))
            if detected == "CAT-019":
                cat = reg.categories_by_id["CAT-019"]
                if "CAT-019" not in enabled:
                    return RegistryResolution(
                        decision="disabled_category",
                        suffix=".obj",
                        category_id="CAT-019",
                        category_name=cat.name,
                        subcategory="3D models",
                        method="signature",
                        reason=f"3D OBJ model requires '{cat.name}' enabled",
                    )
                return RegistryResolution(
                    decision="sort",
                    suffix=".obj",
                    category_id="CAT-019",
                    category_name=cat.name,
                    subcategory="3D models",
                    confidence=0.9,
                    method="signature",
                    reason="Wavefront 3D model (.obj)",
                )
        elif suffix == ".m" and allow_disk_metadata:
            detected_cid = _inspect_m_format(_read_head_bytes(path, 2048))
            if detected_cid:
                cat = reg.categories_by_id[detected_cid]
                sub = "Apple development" if detected_cid == "CAT-010" else "MATLAB"
                return RegistryResolution(
                    decision="sort" if detected_cid in enabled else "disabled_category",
                    suffix=".m",
                    category_id=detected_cid,
                    category_name=cat.name,
                    subcategory=sub,
                    confidence=0.88,
                    method="signature",
                    reason=f"{sub} source (.m)",
                )
        elif suffix == ".db" and allow_disk_metadata:
            head = _read_head_bytes(path, 32)
            if head.startswith(b"SQLite format 3\x00"):
                cat = reg.categories_by_id["CAT-016"]
                return RegistryResolution(
                    decision="sort" if "CAT-016" in enabled else "disabled_category",
                    suffix=".db",
                    category_id="CAT-016",
                    category_name=cat.name,
                    subcategory="SQLite",
                    confidence=0.91,
                    method="signature",
                    reason="SQLite database (.db)",
                )

        cands = (amb_spec.candidates if amb_spec else ext_spec.candidates) or ext_spec.family
        note = (amb_spec.resolution_logic if amb_spec else ext_spec.notes) or "Ambiguous format"
        return RegistryResolution(
            decision="review",
            suffix=suffix,
            category_id=amb_spec.approved_default_category_id if amb_spec else ext_spec.category_id,
            subcategory=ext_spec.subcategory or None,
            method="ambiguity-review",
            reason=f"Needs review ({suffix}): {note}",
            candidates=cands,
            protection_id=ext_spec.protection_id,
        )

    # 6. Standard Default mapping
    cat = reg.categories_by_id.get(ext_spec.category_id)
    if cat is None:
        return RegistryResolution(decision="unmatched", suffix=suffix, reason="Missing category")

    if cat.id not in enabled:
        return RegistryResolution(
            decision="disabled_category",
            suffix=suffix,
            category_id=cat.id,
            category_name=cat.name,
            subcategory=ext_spec.subcategory or None,
            method="disabled-category",
            reason=f"Category '{cat.name}' is disabled ({suffix})",
        )

    return RegistryResolution(
        decision="sort",
        suffix=suffix,
        category_id=cat.id,
        category_name=cat.name,
        subcategory=ext_spec.subcategory or None,
        confidence=0.95,
        method="extension",
        reason=f"{ext_spec.family or cat.name} ({suffix})",
    )


def detect_related_groups(
    entries: Sequence[Path],
    *,
    registry: Optional[ExtensionRegistry] = None,
) -> RelatedGroupsScan:
    """Detect multi-part archives, GIS datasets, photo/video sidecars, saved web pages & DB sidecars."""
    reg = registry or get_extension_registry()
    scan = RelatedGroupsScan()
    file_entries = [p for p in entries if not p.is_dir()]
    dir_names_low = {p.name.lower(): p for p in entries if p.is_dir()}

    by_name_low: Dict[str, Path] = {p.name.lower(): p for p in file_entries}
    assigned: Set[Path] = set()

    def _register(g: RelatedGroupMatch) -> None:
        scan.groups.append(g)
        for m in g.members:
            assigned.add(m)
            scan.member_to_group[m] = g

    # 1. GRP-010 Active database + WAL/SHM/JOURNAL protection (EXT-17)
    db_files = [p for p in file_entries if p.suffix.lower() in _DB_EXTS]
    for db_p in db_files:
        sidecars: List[Path] = []
        for tail in _DB_SIDECAR_TAILS:
            cand = by_name_low.get(f"{db_p.name.lower()}{tail}")
            if cand is not None:
                sidecars.append(cand)
        if sidecars:
            _register(
                RelatedGroupMatch(
                    group_id="GRP-010",
                    group_name="Database sidecars",
                    category_id="CAT-016",
                    category_name="Databases",
                    subcategory="SQLite",
                    primary_path=db_p,
                    members=[db_p] + sidecars,
                    complete=True,
                    protected=True,
                    reason="Active database with WAL/SHM/journal sidecar — protected",
                )
            )

    # 2. GRP-003 Numbered archives (*.7z.001 + *.7z.002..., *.zip.001 + .002...) (EXT-09)
    numbered_buckets: Dict[str, List[Tuple[int, Path]]] = {}
    for p in file_entries:
        if p in assigned:
            continue
        m = _NUMBERED_PART_RE.match(p.name)
        if m:
            base = m.group("base").lower()
            numbered_buckets.setdefault(base, []).append((int(m.group("num")), p))
    for _base, parts in numbered_buckets.items():
        parts.sort(key=lambda t: t[0])
        nums = [n for n, _ in parts]
        contiguous = len(parts) >= 2 and nums[0] == 1 and nums == list(range(1, len(nums) + 1))
        members = [p for _, p in parts]
        _register(
            RelatedGroupMatch(
                group_id="GRP-003",
                group_name="Numbered archive",
                category_id="CAT-007",
                category_name="Archives",
                subcategory="Split archives",
                primary_path=members[0],
                members=members,
                complete=contiguous,
                reason="Complete numbered split archive" if contiguous else "Incomplete numbered archive parts",
            )
        )

    # 3. GRP-001 Split ZIP (*.zip + .z01/.z02) & GRP-002 Split RAR (*.rar + .r00/.r01 or .partNN.rar)
    rar_part_buckets: Dict[str, List[Tuple[int, Path]]] = {}
    for p in file_entries:
        if p in assigned:
            continue
        m = _RAR_PART_RE.match(p.name)
        if m:
            rar_part_buckets.setdefault(m.group("stem").lower(), []).append((int(m.group("num")), p))
    for _stem, parts in rar_part_buckets.items():
        parts.sort(key=lambda t: t[0])
        nums = [n for n, _ in parts]
        contiguous = len(parts) >= 2 and nums[0] == 1 and nums == list(range(1, len(nums) + 1))
        members = [p for _, p in parts]
        _register(
            RelatedGroupMatch(
                group_id="GRP-002",
                group_name="Split RAR",
                category_id="CAT-007",
                category_name="Archives",
                subcategory="Split archives",
                primary_path=members[0],
                members=members,
                complete=contiguous,
                reason="Complete multi-part RAR archive" if contiguous else "Incomplete multi-part RAR archive",
            )
        )

    vol_buckets: Dict[Tuple[str, str], List[Tuple[int, Path]]] = {}
    for p in file_entries:
        if p in assigned:
            continue
        m = _SPLIT_VOL_RE.match(p.name)
        if m:
            vol_buckets.setdefault((m.group("stem").lower(), m.group("prefix").lower()), []).append(
                (int(m.group("num")), p)
            )
    for (stem_low, prefix), vols in vol_buckets.items():
        vols.sort(key=lambda t: t[0])
        main_ext = ".zip" if prefix == "z" else ".rar"
        gid = "GRP-001" if prefix == "z" else "GRP-002"
        gname = "Split ZIP" if prefix == "z" else "Split RAR"
        main_file = by_name_low.get(f"{stem_low}{main_ext}")
        start_num = 1 if prefix == "z" else 0
        nums = [n for n, _ in vols]
        contiguous = main_file is not None and nums == list(range(start_num, start_num + len(nums)))
        members = ([main_file] if main_file is not None else []) + [p for _, p in vols]
        _register(
            RelatedGroupMatch(
                group_id=gid,
                group_name=gname,
                category_id="CAT-007",
                category_name="Archives",
                subcategory="Split archives",
                primary_path=main_file or members[0],
                members=members,
                complete=contiguous,
                reason=f"Complete {gname}" if contiguous else f"Incomplete {gname}",
            )
        )

    # 4. GRP-004 GIS Shapefiles (*.shp + .shx + .dbf + .prj/.cpg/.sbn/.sbx) (EXT-10, EXT-24)
    shp_buckets: Dict[str, Dict[str, Path]] = {}
    for p in file_entries:
        if p in assigned:
            continue
        suf = p.suffix.lower()
        if suf in _GIS_SHP_ALL:
            # Don't grab standalone .dbf unless an accompanying .shp/.shx exists for the same stem
            shp_buckets.setdefault(p.stem.lower(), {})[suf] = p
    for stem_low, comp_map in shp_buckets.items():
        if ".shp" in comp_map or ".shx" in comp_map or (".dbf" in comp_map and len(comp_map) >= 2):
            has_core = _GIS_SHP_REQUIRED.issubset(comp_map.keys())
            members = [comp_map[s] for s in sorted(comp_map.keys())]
            primary = comp_map.get(".shp") or members[0]
            _register(
                RelatedGroupMatch(
                    group_id="GRP-004",
                    group_name="GIS shapefile",
                    category_id="CAT-020",
                    category_name="GIS & Mapping",
                    subcategory="Shapefiles",
                    primary_path=primary,
                    members=members,
                    complete=has_core,
                    reason=(
                        "Complete GIS shapefile dataset"
                        if has_core
                        else "Incomplete GIS shapefile group (missing .shp/.shx/.dbf)"
                    ),
                )
            )

    # Index primary photos & videos for sidecar/subtitle matching
    photo_by_stem: Dict[str, Path] = {}
    video_by_stem: Dict[str, Path] = {}
    for p in file_entries:
        if p in assigned:
            continue
        suf = p.suffix.lower()
        if suf in _IMAGE_EXTS and p.stem.lower() not in photo_by_stem:
            photo_by_stem[p.stem.lower()] = p
        if suf in _VIDEO_EXTS and p.stem.lower() not in video_by_stem:
            video_by_stem[p.stem.lower()] = p

    # 5. GRP-007 Photo sidecars (Image/RAW + .xmp/.aae/.dop/.pp3) (EXT-11)
    photo_sidecars: Dict[Path, List[Path]] = {}
    for p in file_entries:
        if p in assigned:
            continue
        if p.suffix.lower() in _PHOTO_SIDECAR_SUFFIXES:
            orig = photo_by_stem.get(p.stem.lower()) or photo_by_stem.get(Path(p.stem).stem.lower())
            if orig is not None:
                photo_sidecars.setdefault(orig, []).append(p)
    for orig, scs in photo_sidecars.items():
        _register(
            RelatedGroupMatch(
                group_id="GRP-007",
                group_name="Photo sidecars",
                category_id="CAT-003",
                category_name="Images",
                subcategory=None,
                primary_path=orig,
                members=[orig] + scs,
                complete=True,
                reason="Photo with sidecar metadata",
            )
        )

    # 6. GRP-006 Video subtitles (Video + .srt/.ass/.ssa/.vtt/.sub/.idx)
    video_subs: Dict[Path, List[Path]] = {}
    for p in file_entries:
        if p in assigned:
            continue
        if p.suffix.lower() in _SUBTITLE_SUFFIXES:
            stem_try = p.stem.lower()
            vid = video_by_stem.get(stem_try)
            if vid is None and "." in stem_try:
                vid = video_by_stem.get(stem_try.rsplit(".", 1)[0])
            if vid is not None:
                video_subs.setdefault(vid, []).append(p)
    for vid, subs in video_subs.items():
        _register(
            RelatedGroupMatch(
                group_id="GRP-006",
                group_name="Video subtitles",
                category_id="CAT-005",
                category_name="Videos",
                subcategory=None,
                primary_path=vid,
                members=[vid] + subs,
                complete=True,
                reason="Video with subtitle sidecar",
            )
        )

    # 7. GRP-009 Saved web page (page.html + page_files/)
    for p in file_entries:
        if p in assigned:
            continue
        if p.suffix.lower() in (".html", ".htm"):
            comp_dir = dir_names_low.get(f"{p.stem.lower()}_files")
            if comp_dir is not None:
                _register(
                    RelatedGroupMatch(
                        group_id="GRP-009",
                        group_name="Saved web page",
                        category_id="CAT-014",
                        category_name="Web Files",
                        subcategory="Saved web pages",
                        primary_path=p,
                        members=[p, comp_dir],
                        complete=True,
                        reason="Saved web page with companion assets folder",
                    )
                )

    return scan

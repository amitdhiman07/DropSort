"""Deterministic Rules Engine, 3-valued condition logic, dynamic paths, simulation, templates & learning."""

from __future__ import annotations

import fnmatch
import json
import re
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from dropsort.classifier import ClassificationResult
from dropsort.config import DropSortConfig
from dropsort.extension_registry import evaluate_protection, resolve_extension
from dropsort.platform_utils import get_download_origin_domains

# Three-valued evaluation outcomes (Page 16)
VAL_TRUE = "TRUE"
VAL_FALSE = "FALSE"
VAL_UNKNOWN = "UNKNOWN"

_INVALID_PATH_CHARS_RE = re.compile(r'[<>:"|?*\x00-\x1f]')
_UNSAFE_QUANTIFIER_RE = re.compile(r"\([^)]*[+*][^)]*\)[+*{]")

APPROVED_PATH_VARIABLES: Tuple[str, ...] = (
    "{category}",
    "{subcategory}",
    "{extension}",
    "{original_name}",
    "{year}",
    "{month}",
    "{month_name}",
    "{day}",
    "{modified_date}",
    "{source_folder}",
)


def _safe_regex_match(pattern: str, text: str) -> Optional[bool]:
    """Bounded regex match preventing catastrophic backtracking (RVAL-37)."""
    if not pattern or len(pattern) > 250 or _UNSAFE_QUANTIFIER_RE.search(pattern):
        return None
    try:
        rx = re.compile(pattern, re.IGNORECASE)
        return bool(rx.search(text[:8000]))
    except re.error:
        return None


@dataclass
class RuleCondition:
    """Single predicate evaluated with three-valued logic (TRUE / FALSE / UNKNOWN)."""

    field: str = "extension"  # extension | filename | source_folder | source_domain | size_kb | modified_days | content | metadata_present
    operator: str = "is"  # is | is_not | contains | starts_with | ends_with | wildcard | regex | gt | lt | exists | missing
    value: str = ""
    negate: bool = False

    @classmethod
    def from_dict(cls, data: Dict[str, object]) -> "RuleCondition":
        return cls(
            field=str(data.get("field", "extension")),
            operator=str(data.get("operator", "is")),
            value=str(data.get("value", "")),
            negate=bool(data.get("negate", False)),
        )


@dataclass
class ConditionGroup:
    """Nested boolean condition group supporting ALL (AND) / ANY (OR) + NOT."""

    match: str = "ALL"  # "ALL" (AND) | "ANY" (OR)
    conditions: List[RuleCondition] = field(default_factory=list)
    groups: List["ConditionGroup"] = field(default_factory=list)
    negate: bool = False

    @classmethod
    def from_dict(cls, data: Dict[str, object]) -> "ConditionGroup":
        conds = [RuleCondition.from_dict(c) for c in data.get("conditions", []) if isinstance(c, dict)]  # type: ignore[union-attr]
        sub_grps = [cls.from_dict(g) for g in data.get("groups", []) if isinstance(g, dict)]  # type: ignore[union-attr]
        return cls(
            match=str(data.get("match", "ALL")).upper() or "ALL",
            conditions=conds,
            groups=sub_grps,
            negate=bool(data.get("negate", False)),
        )

    def to_dict(self) -> Dict[str, object]:
        return {
            "match": self.match,
            "negate": self.negate,
            "conditions": [asdict(c) for c in self.conditions],
            "groups": [g.to_dict() for g in self.groups],
        }


@dataclass
class AutomationRule:
    """Structured deterministic DropSort rule with versioning, scope, priority, and actions."""

    rule_id: str
    name: str
    priority: int = 20
    enabled: bool = True
    version: int = 1
    scope_folders: List[str] = field(default_factory=list)  # [] = Global
    condition_group: ConditionGroup = field(default_factory=ConditionGroup)
    action_type: str = "move"  # "move" | "rename" | "move_and_rename" | "review" | "ignore"
    dest_template: str = "Documents"
    rename_template: str = ""
    category: str = "Documents"
    subcategory: str = ""
    policy: str = "folder_mode"  # "folder_mode" | "review" | "auto"
    tags: List[str] = field(default_factory=list)
    created_at: str = ""
    updated_at: str = ""
    versions: List[Dict[str, object]] = field(default_factory=list)
    source_template: str = ""

    @classmethod
    def from_dict(cls, data: Dict[str, object]) -> "AutomationRule":
        cg_raw = data.get("condition_group")
        cg = ConditionGroup.from_dict(cg_raw) if isinstance(cg_raw, dict) else ConditionGroup()
        return cls(
            rule_id=str(data.get("rule_id") or uuid.uuid4().hex[:10]),
            name=str(data.get("name", "Custom rule")),
            priority=int(data.get("priority", 20)),  # type: ignore[arg-type]
            enabled=bool(data.get("enabled", True)),
            version=int(data.get("version", 1)),  # type: ignore[arg-type]
            scope_folders=[str(x) for x in data.get("scope_folders", [])],  # type: ignore[attr-defined]
            condition_group=cg,
            action_type=str(data.get("action_type", "move")),
            dest_template=str(data.get("dest_template", "Documents")),
            rename_template=str(data.get("rename_template", "")),
            category=str(data.get("category", "Documents")),
            subcategory=str(data.get("subcategory", "")),
            policy=str(data.get("policy", "folder_mode")),
            tags=[str(x) for x in data.get("tags", [])],  # type: ignore[attr-defined]
            created_at=str(data.get("created_at", "")),
            updated_at=str(data.get("updated_at", "")),
            versions=list(data.get("versions", [])),  # type: ignore[arg-type]
            source_template=str(data.get("source_template", "")),
        )

    def to_dict(self) -> Dict[str, object]:
        return {
            "rule_id": self.rule_id,
            "name": self.name,
            "priority": self.priority,
            "enabled": self.enabled,
            "version": self.version,
            "scope_folders": list(self.scope_folders),
            "condition_group": self.condition_group.to_dict(),
            "action_type": self.action_type,
            "dest_template": self.dest_template,
            "rename_template": self.rename_template,
            "category": self.category,
            "subcategory": self.subcategory,
            "policy": self.policy,
            "tags": list(self.tags),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "versions": list(self.versions),
            "source_template": self.source_template,
        }

    def snapshot_version(self) -> Dict[str, object]:
        return {
            "version": self.version,
            "name": self.name,
            "priority": self.priority,
            "dest_template": self.dest_template,
            "rename_template": self.rename_template,
            "condition_group": self.condition_group.to_dict(),
            "scope_folders": list(self.scope_folders),
            "action_type": self.action_type,
            "policy": self.policy,
            "saved_at": datetime.now().isoformat(),
        }


@dataclass
class SimulationTraceStep:
    stage: str
    status: str  # "matched" | "skipped" | "blocked" | "conflict" | "unknown"
    detail: str


@dataclass
class SimulationResult:
    filename: str
    source_path: str
    outcome: str  # "ready" | "review" | "excluded" | "conflict" | "error" | "unmatched"
    proposed_dest: str
    proposed_name: str
    winning_rule: str
    reason: str
    confidence: float = 1.0
    trace: List[SimulationTraceStep] = field(default_factory=list)


# ---------------------------------------------------------------------- Condition Evaluator (3-valued)
def _eval_condition(
    cond: RuleCondition,
    path: Path,
    allow_disk_read: bool = False,
    content_cache: Optional[str] = None,
) -> str:
    fld = cond.field.lower()
    op = cond.operator.lower()
    raw_val = (cond.value or "").strip()
    val_low = raw_val.lower()
    name = path.name
    name_low = name.lower()
    ext_low = "".join(path.suffixes).lower() if path.name.lower().endswith((".tar.gz", ".tar.bz2", ".tar.xz", ".nii.gz")) else path.suffix.lower()

    res = VAL_UNKNOWN
    if fld == "extension":
        targets = [t.strip().lower() for t in raw_val.split(",") if t.strip()]
        targets = [t if t.startswith(".") else f".{t}" for t in targets]
        single_ext = path.suffix.lower()
        hit = (ext_low in targets) or (single_ext in targets)
        if op in ("is_not", "not_in"):
            res = VAL_FALSE if hit else VAL_TRUE
        else:
            res = VAL_TRUE if hit else VAL_FALSE

    elif fld == "filename":
        if op == "equals":
            res = VAL_TRUE if name_low == val_low else VAL_FALSE
        elif op == "starts_with":
            res = VAL_TRUE if name_low.startswith(val_low) else VAL_FALSE
        elif op == "ends_with":
            res = VAL_TRUE if name_low.endswith(val_low) else VAL_FALSE
        elif op == "wildcard":
            res = VAL_TRUE if fnmatch.fnmatch(name_low, val_low) else VAL_FALSE
        elif op == "regex":
            m = _safe_regex_match(raw_val, name)
            res = VAL_UNKNOWN if m is None else (VAL_TRUE if m else VAL_FALSE)
        else:  # contains (comma-separated allowed)
            tokens = [t.strip().lower() for t in raw_val.split(",") if t.strip()]
            res = VAL_TRUE if any(tok in name_low for tok in tokens) else VAL_FALSE

    elif fld == "source_folder":
        if not path.parent or str(path.parent) == ".":
            res = VAL_UNKNOWN
        else:
            parent_low = str(path.parent).lower()
            res = VAL_TRUE if val_low in parent_low else VAL_FALSE

    elif fld == "source_domain":
        if not allow_disk_read or not path.exists():
            res = VAL_UNKNOWN
        else:
            domains = get_download_origin_domains(path)
            if op == "exists":
                res = VAL_TRUE if domains else VAL_FALSE
            elif op == "missing":
                res = VAL_FALSE if domains else VAL_TRUE
            else:
                res = VAL_TRUE if any(val_low in d.lower() for d in domains) else VAL_FALSE

    elif fld == "size_kb":
        if not allow_disk_read or not path.exists():
            res = VAL_UNKNOWN
        else:
            try:
                sz_kb = path.stat().st_size / 1024.0
                num = float(raw_val)
                if op == "lt":
                    res = VAL_TRUE if sz_kb < num else VAL_FALSE
                else:
                    res = VAL_TRUE if sz_kb > num else VAL_FALSE
            except (OSError, ValueError):
                res = VAL_UNKNOWN

    elif fld == "modified_days":
        if not allow_disk_read or not path.exists():
            res = VAL_UNKNOWN
        else:
            try:
                age_days = (time.time() - path.stat().st_mtime) / 86400.0
                num = float(raw_val)
                if op == "lt":
                    res = VAL_TRUE if age_days < num else VAL_FALSE
                else:
                    res = VAL_TRUE if age_days > num else VAL_FALSE
            except (OSError, ValueError):
                res = VAL_UNKNOWN

    elif fld == "content":
        if not allow_disk_read or not path.exists():
            res = VAL_UNKNOWN
        else:
            text = content_cache if content_cache is not None else _quick_extract_text(path)
            if not text:
                res = VAL_UNKNOWN
            elif op == "regex":
                m = _safe_regex_match(raw_val, text)
                res = VAL_UNKNOWN if m is None else (VAL_TRUE if m else VAL_FALSE)
            else:
                tokens = [t.strip().lower() for t in raw_val.split(",") if t.strip()]
                low_t = text.lower()
                res = VAL_TRUE if any(tok in low_t for tok in tokens) else VAL_FALSE

    elif fld == "metadata_present":
        if not allow_disk_read or not path.exists():
            res = VAL_UNKNOWN
        else:
            text = content_cache if content_cache is not None else _quick_extract_text(path)
            has_meta = bool(text) or bool(get_download_origin_domains(path))
            if op == "missing":
                res = VAL_FALSE if has_meta else VAL_TRUE
            else:
                res = VAL_TRUE if has_meta else VAL_FALSE

    if cond.negate:
        if res == VAL_TRUE:
            return VAL_FALSE
        if res == VAL_FALSE:
            return VAL_TRUE
    return res


def evaluate_condition_group(
    group: ConditionGroup,
    path: Path,
    allow_disk_read: bool = False,
    content_cache: Optional[str] = None,
) -> str:
    """Strict Kleene 3-valued logic across conditions & nested groups (Page 16)."""
    outcomes: List[str] = []
    for cond in group.conditions:
        outcomes.append(_eval_condition(cond, path, allow_disk_read=allow_disk_read, content_cache=content_cache))
    for sub in group.groups:
        outcomes.append(evaluate_condition_group(sub, path, allow_disk_read=allow_disk_read, content_cache=content_cache))

    if not outcomes:
        return VAL_FALSE

    if group.match.upper() == "ANY":
        if VAL_TRUE in outcomes:
            res = VAL_TRUE
        elif VAL_UNKNOWN in outcomes:
            res = VAL_UNKNOWN
        else:
            res = VAL_FALSE
    else:  # ALL (AND)
        if VAL_FALSE in outcomes:
            res = VAL_FALSE
        elif VAL_UNKNOWN in outcomes:
            res = VAL_UNKNOWN
        else:
            res = VAL_TRUE

    if group.negate:
        if res == VAL_TRUE:
            return VAL_FALSE
        if res == VAL_FALSE:
            return VAL_TRUE
    return res


def _quick_extract_text(path: Path) -> str:
    """Bounded read of plain text / PDF text without executing arbitrary objects."""
    sfx = path.suffix.lower()
    if sfx == ".pdf":
        try:
            from pypdf import PdfReader
            reader = PdfReader(str(path), strict=False)
            if reader.is_encrypted:
                return ""
            chunks = [(page.extract_text() or "") for page in list(reader.pages)[:4]]
            return " ".join(chunks)[:12000]
        except Exception:
            return ""
    if sfx in (".txt", ".md", ".csv", ".json", ".log", ".xml", ".yaml", ".yml"):
        try:
            return path.read_text(encoding="utf-8", errors="ignore")[:12000]
        except OSError:
            return ""
    return ""


def _safe_segment(raw: str) -> str:
    cleaned = _INVALID_PATH_CHARS_RE.sub("", (raw or "").strip())
    cleaned = cleaned.replace("..", "").strip(". ")
    return cleaned


def resolve_dynamic_template(
    template: str,
    path: Path,
    category: str,
    subcategory: str = "",
    allow_disk_read: bool = False,
    max_depth: int = 4,
) -> Tuple[Optional[Path], Optional[str]]:
    """Resolve dynamic destination template safely using verified metadata only (Page 17)."""
    if ".." in (template or ""):
        return None, "Path traversal ('..') is blocked in destination template."

    ext_clean = path.suffix.lstrip(".").upper() or "NOEXT"
    dt = None
    if allow_disk_read and path.exists():
        try:
            dt = datetime.fromtimestamp(path.stat().st_mtime)
        except OSError:
            dt = None
    needs_date = any(tok in (template or "") for tok in ("{year}", "{month}", "{month_name}", "{day}", "{modified_date}"))
    if needs_date and dt is None:
        return None, "Date variable requires actual file modified date (unavailable)."

    replacements = {
        "{category}": _safe_segment(category) or "Documents",
        "{subcategory}": _safe_segment(subcategory),
        "{extension}": _safe_segment(ext_clean),
        "{original_name}": _safe_segment(path.stem),
        "{source_folder}": _safe_segment(path.parent.name or "Downloads"),
        "{year}": str(dt.year) if dt else "",
        "{month}": f"{dt.month:02d}" if dt else "",
        "{month_name}": dt.strftime("%B") if dt else "",
        "{day}": f"{dt.day:02d}" if dt else "",
        "{modified_date}": dt.strftime("%Y-%m-%d") if dt else "",
    }
    raw_parts = [p.strip() for p in (template or category).replace("\\", "/").split("/") if p.strip()]
    out_parts: List[str] = []
    for part in raw_parts:
        val = part
        for k, v in replacements.items():
            val = val.replace(k, v)
        if "{" in val and "}" in val:
            return None, f"Unresolved variable in destination segment '{val}'."
        safe_p = _safe_segment(val)
        if not safe_p or safe_p in (".", ".."):
            continue
        out_parts.append(safe_p)

    if not out_parts:
        return None, "Destination template resolved to an empty path."
    if len(out_parts) > max(1, int(max_depth)):
        return None, f"Resolved destination depth ({len(out_parts)}) exceeds maximum depth ({max_depth})."
    return Path(*out_parts), None


def resolve_rename_template(template: str, path: Path) -> Tuple[Optional[str], Optional[str]]:
    if not template:
        return path.name, None
    if any(ch in template for ch in ("/", "\\", "\x00")):
        return None, "Rename template cannot contain directory separators."
    dt = None
    if path.exists():
        try:
            dt = datetime.fromtimestamp(path.stat().st_mtime)
        except OSError:
            pass
    stem_out = template.replace("{original_name}", path.stem)
    if dt is not None:
        stem_out = (
            stem_out.replace("{year}", str(dt.year))
            .replace("{month}", f"{dt.month:02d}")
            .replace("{day}", f"{dt.day:02d}")
            .replace("{modified_date}", dt.strftime("%Y-%m-%d"))
        )
    elif any(tok in stem_out for tok in ("{year}", "{month}", "{day}", "{modified_date}")):
        return None, "Date variable in rename template requires existing file."
    stem_clean = _safe_segment(stem_out)
    if not stem_clean:
        return None, "Invalid renamed filename."
    if Path(stem_clean).suffix.lower() != path.suffix.lower() and path.suffix:
        return f"{stem_clean}{path.suffix}", None
    return stem_clean, None


def validate_rule(rule: AutomationRule, max_depth: int = 4) -> Tuple[bool, str]:
    if not rule.name.strip():
        return False, "Rule name cannot be empty."
    if ".." in rule.dest_template or rule.dest_template.strip().startswith(("/", "\\")):
        return False, "Destination must be relative inside the watched folder (no leading '/' or '..')."
    if _INVALID_PATH_CHARS_RE.search(rule.dest_template.replace("{", "").replace("}", "")):
        return False, "Destination template contains invalid filesystem characters."
    if rule.condition_group.conditions == [] and rule.condition_group.groups == []:
        return False, "Add at least one condition before saving."
    for c in rule.condition_group.conditions:
        if not c.value.strip() and c.operator not in ("exists", "missing"):
            return False, f"Condition for '{c.field}' requires a value."
        if c.operator == "regex" and _safe_regex_match(c.value, "sample") is None:
            return False, f"Invalid or overly complex regular expression: '{c.value}'."
    seg_cnt = len([p for p in rule.dest_template.replace("\\", "/").split("/") if p.strip()])
    if seg_cnt > max(1, max_depth):
        return False, f"Destination nesting depth ({seg_cnt}) exceeds limit ({max_depth})."
    return True, "Valid rule"


def detect_rule_conflicts(rules: Sequence[AutomationRule]) -> List[Tuple[str, str, str]]:
    """Identify pairs of active rules with identical priority/scope proposing different destinations."""
    conflicts: List[Tuple[str, str, str]] = []
    active = [r for r in rules if r.enabled]
    for i in range(len(active)):
        for j in range(i + 1, len(active)):
            a, b = active[i], active[j]
            if a.priority != b.priority:
                continue
            scope_a = {s.lower() for s in a.scope_folders}
            scope_b = {s.lower() for s in b.scope_folders}
            overlap = (not scope_a and not scope_b) or bool(scope_a & scope_b)
            if not overlap:
                continue
            dest_a = f"{a.action_type}:{a.dest_template.strip().lower()}"
            dest_b = f"{b.action_type}:{b.dest_template.strip().lower()}"
            if dest_a != dest_b:
                # Check if condition sets share overlapping extension / keyword targets
                exts_a = {c.value.lower() for c in a.condition_group.conditions if c.field == "extension"}
                exts_b = {c.value.lower() for c in b.condition_group.conditions if c.field == "extension"}
                if (exts_a and exts_b and not (exts_a & exts_b)):
                    continue
                conflicts.append((a.rule_id, b.rule_id, f"Equal priority ({a.priority}) conflict between '{a.name}' and '{b.name}'"))
    return conflicts


def evaluate_custom_rules(
    path: Path,
    config: DropSortConfig,
    allow_disk_read: bool = False,
) -> Tuple[Optional[ClassificationResult], Optional[str], Optional[str]]:
    """Evaluate folder-scoped & global custom AutomationRules using First Valid Match Wins + conflict detection."""
    raw_rules = getattr(config, "custom_rules", []) or []
    if not raw_rules:
        return None, None, None
    rules = [AutomationRule.from_dict(r) for r in raw_rules if isinstance(r, dict) and r.get("enabled", True)]
    if not rules:
        return None, None, None

    parent_norm = str(path.parent).lower() if path.parent and str(path.parent) != "." else ""
    folder_rules: List[AutomationRule] = []
    global_rules: List[AutomationRule] = []
    for r in rules:
        if r.scope_folders:
            if any(sf.lower() in parent_norm or Path(sf).name.lower() == path.parent.name.lower() for sf in r.scope_folders):
                folder_rules.append(r)
        else:
            global_rules.append(r)

    folder_rules.sort(key=lambda r: (r.priority, r.name.lower()))
    global_rules.sort(key=lambda r: (r.priority, r.name.lower()))

    for level_name, tier in (("folder", folder_rules), ("global", global_rules)):
        idx = 0
        while idx < len(tier):
            prio = tier[idx].priority
            same_prio: List[AutomationRule] = []
            while idx < len(tier) and tier[idx].priority == prio:
                same_prio.append(tier[idx])
                idx += 1

            matched_true: List[Tuple[AutomationRule, Optional[Path], Optional[str]]] = []
            unknown_hit: Optional[AutomationRule] = None

            for rule in same_prio:
                ev = evaluate_condition_group(rule.condition_group, path, allow_disk_read=allow_disk_read)
                if ev == VAL_UNKNOWN:
                    if unknown_hit is None:
                        unknown_hit = rule
                    continue
                if ev != VAL_TRUE:
                    continue

                if rule.action_type == "ignore":
                    return None, "skip", f"Excluded by custom rule '{rule.name}'"
                if rule.action_type == "review":
                    return None, "review", f"Held for Review by custom rule '{rule.name}'"

                cat_parts = [pt for pt in rule.dest_template.replace("\\", "/").split("/") if pt.strip()]
                cat_main = rule.category or (cat_parts[0] if cat_parts else "Documents")
                sub_main = rule.subcategory or ("/".join(cat_parts[1:]) if len(cat_parts) > 1 else "")
                rel_p, err = resolve_dynamic_template(
                    rule.dest_template,
                    path,
                    cat_main,
                    sub_main,
                    allow_disk_read=allow_disk_read,
                    max_depth=max(4, int(getattr(config, "ai_max_depth", 3)) + 1),
                )
                if rel_p is None:
                    return None, "review", f"Rule '{rule.name}' could not resolve destination: {err}"
                rename_out, r_err = resolve_rename_template(rule.rename_template, path)
                if r_err is not None:
                    return None, "review", f"Rule '{rule.name}' rename error: {r_err}"
                matched_true.append((rule, rel_p, rename_out))

            if len(matched_true) > 1:
                unique_dests = {f"{m[1]}::{m[2]}" for m in matched_true}
                if len(unique_dests) > 1:
                    names = ", ".join(f"'{m[0].name}'" for m in matched_true[:2])
                    return None, "conflict", f"Competing equal-priority rules ({names}) propose different destinations"
            if matched_true:
                win_rule, rel_p, rename_out = matched_true[0]
                parts = list(rel_p.parts)  # type: ignore[union-attr]
                cat = parts[0] if parts else (win_rule.category or "Documents")
                sub = "/".join(parts[1:]) if len(parts) > 1 else None
                if win_rule.policy == "review":
                    return None, "review", f"Rule '{win_rule.name}' requires manual Review approval"
                return (
                    ClassificationResult(
                        category=cat,
                        subcategory=sub,
                        relative_folder=rel_p,  # type: ignore[arg-type]
                        method="custom-rule",
                        confidence=0.98,
                        reason=f"Rule '{win_rule.name}' (v{win_rule.version}, priority {win_rule.priority}, {level_name})",
                        suggested_name=rename_out if (rename_out and rename_out != path.name) else None,
                    ),
                    None,
                    None,
                )
            if unknown_hit is not None:
                # Higher-priority rule is Unknown -> wait / send to Review instead of silently bypassing
                return None, "review", f"Rule '{unknown_hit.name}' has unavailable condition data"

    return None, None, None


# ---------------------------------------------------------------------- Dry-Run Simulator & Impact Compare
def simulate_path(
    path: Path,
    config: DropSortConfig,
    allow_disk_read: bool = False,
) -> SimulationResult:
    """Pure dry-run evaluation for Rule Tester (never modifies filesystem)."""
    from dropsort.classifier import inspect_file_route, preview_filename_route

    trace: List[SimulationTraceStep] = []
    if config.is_temporarily_ignored(path.name):
        trace.append(SimulationTraceStep("Exclusions", "blocked", "Matched temporary ignore rule"))
        return SimulationResult(path.name, str(path), "excluded", "Untouched", path.name, "Temporary Ignore", "Temporarily ignored", trace=trace)

    prot = evaluate_protection(
        path,
        ignore_globs=config.ignore_filenames,
        ignore_extensions=config.ignore_extensions,
        allow_disk_metadata=allow_disk_read,
    )
    if prot is not None:
        trace.append(SimulationTraceStep("Mandatory safety / Exclusions", "blocked", f"{prot.action}: {prot.reason}"))
        return SimulationResult(path.name, str(path), "excluded", "Untouched", path.name, prot.rule_id, prot.reason, trace=trace)
    trace.append(SimulationTraceStep("Mandatory safety / Exclusions", "matched", "Passed — no exclusions matched"))

    # Evaluate custom rules directly to get exact conflict/unknown trace
    res_rule, act_rule, rsn_rule = evaluate_custom_rules(path, config, allow_disk_read=allow_disk_read)
    if act_rule == "conflict":
        trace.append(SimulationTraceStep("Custom rules", "conflict", rsn_rule or "Rule conflict"))
        return SimulationResult(path.name, str(path), "conflict", "Needs resolution", path.name, "Conflict", rsn_rule or "Conflict", trace=trace)
    if act_rule in ("review", "skip"):
        out_state = "excluded" if act_rule == "skip" else "review"
        trace.append(SimulationTraceStep("Custom rules", "skipped", rsn_rule or act_rule))
        return SimulationResult(path.name, str(path), out_state, "Review queue", path.name, "Custom rule", rsn_rule or act_rule, trace=trace)
    if res_rule is not None:
        dest_s = str(res_rule.relative_folder).replace("\\", "/")
        trace.append(SimulationTraceStep("Custom rules", "matched", f"{res_rule.reason} → {dest_s}"))
        return SimulationResult(
            path.name,
            str(path),
            "ready",
            dest_s,
            res_rule.suggested_name or path.name,
            res_rule.reason,
            res_rule.reason,
            res_rule.confidence,
            trace=trace,
        )
    trace.append(SimulationTraceStep("Custom rules", "skipped", "No custom rule matched"))

    # Fallback to built-in rules / extension registry
    if allow_disk_read and path.exists():
        res, hold_act, hold_rsn = inspect_file_route(path, config)
    else:
        res = preview_filename_route(path.name, config)
        hold_act, hold_rsn = (None, None)
        if res is None:
            ext_r = resolve_extension(
                path,
                enabled_category_ids=set(config.enabled_categories),
                custom_mappings=config.custom_extensions,
                allow_disk_metadata=False,
            )
            if ext_r.decision in ("review", "disabled_category", "protect"):
                hold_act, hold_rsn = ext_r.decision, ext_r.reason

    if res is None:
        out_state = "review" if hold_act in ("review", "disabled_category") else ("excluded" if hold_act else "unmatched")
        trace.append(SimulationTraceStep("Default & AI engine", "skipped", hold_rsn or "No matching rule; left untouched"))
        return SimulationResult(path.name, str(path), out_state, "Review / Untouched", path.name, hold_act or "None", hold_rsn or "Left untouched", 0.0, trace=trace)

    dest_s = str(res.relative_folder).replace("\\", "/")
    trace.append(SimulationTraceStep("Default & AI engine", "matched", f"{res.method} → {dest_s}"))
    if not allow_disk_read:
        trace.append(SimulationTraceStep("Filesystem & Metadata", "unknown", "Not evaluated in filename-only test"))
    else:
        trace.append(SimulationTraceStep("Destination validation", "matched", "Path safe inside watched folder"))
    return SimulationResult(
        path.name,
        str(path),
        "ready",
        dest_s,
        res.suggested_name or path.name,
        res.method,
        res.reason,
        res.confidence,
        trace=trace,
    )


def compare_rules_snapshot(
    paths: Sequence[Path],
    before_config: DropSortConfig,
    after_config: DropSortConfig,
) -> Dict[str, object]:
    """Compare before/after rule sets against the exact same file snapshot (Page 11)."""
    changed: List[Tuple[str, str, str]] = []
    unchanged = 0
    new_conflicts = 0
    for p in paths:
        r_before = simulate_path(p, before_config, allow_disk_read=p.exists())
        r_after = simulate_path(p, after_config, allow_disk_read=p.exists())
        if r_before.proposed_dest != r_after.proposed_dest or r_before.outcome != r_after.outcome:
            changed.append((p.name, r_before.proposed_dest, r_after.proposed_dest))
            if r_after.outcome == "conflict":
                new_conflicts += 1
        else:
            unchanged += 1
    return {
        "total": len(paths),
        "changed_count": len(changed),
        "unchanged_count": unchanged,
        "new_conflicts": new_conflicts,
        "changes": changed,
    }


# ---------------------------------------------------------------------- Rule Learning & Built-In Templates
def record_correction_pattern(
    config: DropSortConfig,
    filename: str,
    extension: str,
    dest_category: str,
    dest_subcategory: Optional[str] = None,
) -> Optional[Dict[str, object]]:
    """Track consistent user corrections and propose an inactive rule suggestion once threshold reached."""
    from dropsort.classifier import suggest_keyword_from_filename

    kw = suggest_keyword_from_filename(Path(filename).stem)
    ext = (extension or Path(filename).suffix).lower()
    if not kw and not ext:
        return None
    dest = f"{dest_category}/{dest_subcategory}" if dest_subcategory else dest_category
    sig = f"{ext}:{kw}->{dest}".lower()
    if sig in [x.lower() for x in getattr(config, "dismissed_learning_patterns", [])]:
        return None

    bucket = config.correction_counts.setdefault(sig, [])
    if filename not in [b.get("filename") for b in bucket]:
        bucket.append({"filename": filename, "dest": dest, "kw": kw, "ext": ext})

    thresh = max(1, int(getattr(config, "learning_threshold", 3)))
    if len(bucket) < thresh:
        return None

    existing_sigs = {str(s.get("signature", "")).lower() for s in config.rule_suggestions}
    if sig in existing_sigs:
        return None

    title_kw = kw.title() if kw else ext.lstrip(".").upper()
    sugg = {
        "suggestion_id": uuid.uuid4().hex[:8],
        "signature": sig,
        "name": f"Route {title_kw} files to {dest}",
        "evidence": [str(b.get("filename", "")) for b in bucket],
        "extension": ext,
        "keyword": kw,
        "dest": dest,
        "category": dest_category,
        "subcategory": dest_subcategory or "",
    }
    config.rule_suggestions.append(sugg)
    return sugg


BUILTIN_RULE_TEMPLATES: List[Dict[str, object]] = [
    {
        "id": "everyday_org",
        "title": "Everyday Organization",
        "subtitle": "Downloads, media and documents",
        "rules": [
            {"name": "PDF Invoices to Finance", "extension": ".pdf", "keyword": "invoice,receipt,bill", "dest": "PDFs/Invoices & Receipts", "priority": 20},
            {"name": "Installers Cleanup Pool", "extension": ".dmg,.pkg,.exe,.msi", "keyword": "", "dest": "Tools & Installers", "priority": 40},
        ],
    },
    {
        "id": "business_office",
        "title": "Business & Office",
        "subtitle": "Agreements, emails and reports",
        "rules": [
            {"name": "Client Agreements", "extension": ".pdf,.docx", "keyword": "agreement,contract,nda", "dest": "Legal/Agreements", "priority": 15},
            {"name": "Quarterly Reports", "extension": ".pdf,.xlsx", "keyword": "report,quarterly,q1,q2,q3,q4", "dest": "Documents/Reports", "priority": 25},
        ],
    },
    {
        "id": "finance_accounting",
        "title": "Finance & Accounting",
        "subtitle": "Invoices, tax returns and receipts",
        "rules": [
            {"name": "Tax Returns", "extension": ".pdf", "keyword": "tax,1040,gst,vat,return", "dest": "Finance/Tax Returns", "priority": 10},
            {"name": "Bank Statements", "extension": ".pdf,.csv", "keyword": "statement,ledger,balance", "dest": "Finance/Statements", "priority": 20},
        ],
    },
    {
        "id": "developer_workspace",
        "title": "Developer Workspace",
        "subtitle": "Standalone scripts, configs and packages",
        "rules": [
            {"name": "SQLite & Data Dumps", "extension": ".sql,.parquet,.jsonl", "keyword": "", "dest": "Code & Data/Datasets", "priority": 30},
            {"name": "Hold Sensitive Keys", "extension": ".pem,.key", "keyword": "", "dest": "Review", "priority": 5, "action_type": "review"},
        ],
    },
    {
        "id": "photography_media",
        "title": "Photography & Media",
        "subtitle": "Photos, capture dates and RAW assets",
        "rules": [
            {"name": "Camera RAW Photos", "extension": ".cr2,.nef,.arw,.dng", "keyword": "", "dest": "Images/Camera RAW", "priority": 20},
            {"name": "Edited Exports", "extension": ".png,.jpg", "keyword": "export,final,retouch", "dest": "Images/Exports", "priority": 25},
        ],
    },
    {
        "id": "students_research",
        "title": "Students & Research",
        "subtitle": "Papers, syllabi and lecture notes",
        "rules": [
            {"name": "Research Papers", "extension": ".pdf", "keyword": "arxiv,journal,paper,abstract,study", "dest": "PDFs/Research", "priority": 18},
            {"name": "Course Notes", "extension": ".md,.docx,.pptx", "keyword": "lecture,syllabus,notes", "dest": "Documents/Study", "priority": 25},
        ],
    },
    {
        "id": "creative_pro",
        "title": "Creative Professionals",
        "subtitle": "Design files, fonts and vector assets",
        "rules": [
            {"name": "Design Files", "extension": ".fig,.sketch,.psd,.ai", "keyword": "", "dest": "Design & Creative", "priority": 25},
            {"name": "Font Packages", "extension": ".ttf,.otf,.woff2", "keyword": "", "dest": "Fonts", "priority": 30},
        ],
    },
    {
        "id": "clean_downloads",
        "title": "Clean Downloads",
        "subtitle": "Simple everyday organization",
        "rules": [
            {"name": "Spreadsheets to Excel", "extension": ".xlsx,.xls,.csv", "keyword": "", "dest": "Documents/Spreadsheets", "priority": 30},
            {"name": "Compressed Archives", "extension": ".zip,.7z,.tar.gz", "keyword": "", "dest": "Archives", "priority": 35},
        ],
    },
]


def build_rule_from_template_entry(item: Dict[str, object], template_id: str) -> AutomationRule:
    conds: List[RuleCondition] = []
    ext = str(item.get("extension", "")).strip()
    kw = str(item.get("keyword", "")).strip()
    if ext:
        conds.append(RuleCondition(field="extension", operator="is", value=ext))
    if kw:
        conds.append(RuleCondition(field="filename", operator="contains", value=kw))
    dest = str(item.get("dest", "Documents"))
    parts = dest.split("/", 1)
    return AutomationRule(
        rule_id=uuid.uuid4().hex[:10],
        name=str(item.get("name", "Template rule")),
        priority=int(item.get("priority", 30)),  # type: ignore[arg-type]
        enabled=False,  # Safe default: inactive drafts until user tests & approves (Page 12 & 24)
        version=1,
        condition_group=ConditionGroup(match="ALL", conditions=conds),
        action_type=str(item.get("action_type", "move")),
        dest_template=dest,
        category=parts[0],
        subcategory=parts[1] if len(parts) > 1 else "",
        source_template=template_id,
        created_at=datetime.now().isoformat(),
        updated_at=datetime.now().isoformat(),
    )


def export_rules_json(output_path: Path, config: DropSortConfig, rule_ids: Optional[Sequence[str]] = None) -> Path:
    raw = list(getattr(config, "custom_rules", []) or [])
    if rule_ids is not None:
        id_set = set(rule_ids)
        raw = [r for r in raw if str(r.get("rule_id")) in id_set]
    sanitized: List[Dict[str, object]] = []
    for r in raw:
        cp = dict(r)
        # Strip absolute machine paths on export (Page 24 Privacy)
        cp["scope_folders"] = [Path(s).name or s for s in cp.get("scope_folders", [])]  # type: ignore[arg-type]
        sanitized.append(cp)
    payload = {"schema": "dropsort.rules.v1", "rules": sanitized}
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return output_path


def import_rules_json(input_path: Path, config: DropSortConfig) -> Tuple[int, int, List[str]]:
    """Validate and import JSON rules as INACTIVE drafts (RU-036, RVAL-28)."""
    data = json.loads(input_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema") != "dropsort.rules.v1":
        raise ValueError("Unsupported or invalid DropSort rules file schema.")
    existing_ids = {str(r.get("rule_id")) for r in config.custom_rules}
    imported = 0
    rejected = 0
    notes: List[str] = []
    for raw in data.get("rules", []):
        if not isinstance(raw, dict):
            rejected += 1
            continue
        rule = AutomationRule.from_dict(raw)
        ok, err = validate_rule(rule, max_depth=max(4, int(config.ai_max_depth) + 1))
        if not ok:
            rejected += 1
            notes.append(f"Rejected '{rule.name}': {err}")
            continue
        rule.enabled = False  # Imported rules always start inactive until user approves (RVAL-28, RU-036)
        if rule.rule_id in existing_ids:
            rule.rule_id = uuid.uuid4().hex[:10]
        config.custom_rules.append(rule.to_dict())
        existing_ids.add(rule.rule_id)
        imported += 1
    return imported, rejected, notes


def generate_rule_from_english(
    instruction: str,
    config: DropSortConfig,
    existing_folders: Optional[List[str]] = None,
) -> Tuple[Optional[AutomationRule], str]:
    """Generate and validate a deterministic AutomationRule from a plain-English request via local Ollama."""
    from dropsort.ai_sorter import generate_automation_rule_from_prompt

    rule_dict, err = generate_automation_rule_from_prompt(
        instruction,
        config,
        existing_folders=existing_folders,
    )
    if rule_dict is None:
        return None, err
    rule = AutomationRule.from_dict(rule_dict)
    ok, val_err = validate_rule(rule, max_depth=max(4, int(config.ai_max_depth) + 1))
    if not ok:
        return None, val_err
    return rule, ""

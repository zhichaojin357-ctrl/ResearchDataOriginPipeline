from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime
from typing import Any


_TIME_PATTERN = re.compile(
    r"(?<![A-Z0-9.])(?P<hours>\d+(?:\.\d+)?)\s*(?:H|小时)"
    r"(?:\s*(?P<minutes>\d+(?:\.\d+)?)\s*(?:MIN|分钟))?",
    re.IGNORECASE,
)
_TIME_RANGE_PATTERN = re.compile(
    r"(?<![A-Z0-9.])\d+(?:\.\d+)?(?:\s*-\s*\d+(?:\.\d+)?)+\s*(?:H|小时)",
    re.IGNORECASE,
)
_DATE_TOKEN = re.compile(r"(?<!\d)\d{8}(?!\d)|(?<!\d)\d{4}(?!\d)")
_RERUN_SUFFIX = re.compile(
    r"(?:\s*[-_]\s*2|\s*[（(]\s*2\s*[)）]|\s+(?:REPEAT|RERUN|RE)|\s*重打)\s*$",
    re.IGNORECASE,
)
_BATCH_PATTERN = re.compile(r"第\s*(?P<value>[一二三四五六七八九十\d]+)\s*批", re.IGNORECASE)
_SHORT_BATCH_PATTERN = re.compile(
    r"(?:^|[^第A-Z0-9])(?P<value>[一二三四五六七八九十])\s*批(?:$|[^A-Z0-9])",
    re.IGNORECASE,
)
_BATCH_ENGLISH_PATTERN = re.compile(r"(?:^|[^A-Z0-9])BATCH\s*(?P<value>\d+)(?:$|[^A-Z0-9])", re.IGNORECASE)
_CHINESE_BATCH_NUMBERS = {
    "一": 1,
    "二": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
    "十": 10,
}


def parse_folder_date(folder_name: str, config: dict[str, Any]) -> date:
    """Parse the leading YYYYMMDD experiment date; never use filesystem times."""
    pattern = re.compile(str(config["date_rules"]["folder_date_pattern"]))
    match = pattern.search(str(folder_name))
    if not match:
        raise ValueError(f"日期文件夹未以 YYYYMMDD 开头: {folder_name}")
    return datetime.strptime(match.group("date"), "%Y%m%d").date()


def classify_light_source(
    experiment_date: date,
    config: dict[str, Any],
    *,
    folder_name: str = "",
) -> str:
    rules = config["date_rules"]
    screening = date.fromisoformat(rules["light_screening_date"])
    ordinary_306_start = date.fromisoformat(rules["ordinary_306_start"])
    ordinary_306_end = date.fromisoformat(rules["ordinary_306_end"])
    ordinary_301_start = date.fromisoformat(rules["ordinary_301_start"])
    if experiment_date < screening:
        return str(rules["before_screening_label"])
    if experiment_date == screening:
        normalized_folder = normalize_hplc_name(folder_name, strip_rerun_suffix=False)
        if any(term in normalized_folder for term in ("光源选择", "光源筛选")):
            return str(rules["screening_label"])
        return "光源日期边界待确认"
    if ordinary_306_start <= experiment_date <= ordinary_306_end:
        return str(rules["ordinary_306_label"])
    if experiment_date >= ordinary_301_start:
        return str(rules["ordinary_301_label"])
    return "光源日期边界待确认"


def normalize_hplc_name(value: str, *, strip_rerun_suffix: bool = True) -> str:
    """Normalize typography while preserving experimental numbers and conditions."""
    normalized = unicodedata.normalize("NFKC", str(value or ""))
    normalized = normalized.replace("_", "-").strip().upper()
    normalized = re.sub(r"\s+", " ", normalized)
    normalized = re.sub(r"\s*-\s*", "-", normalized)
    normalized = re.sub(r"\.(?:RSLT|SQX)$", "", normalized, flags=re.IGNORECASE)
    if strip_rerun_suffix:
        previous = None
        while normalized != previous:
            previous = normalized
            normalized = _RERUN_SUFFIX.sub("", normalized).strip(" -_")
    return normalized


def has_rerun_marker(value: str, config: dict[str, Any]) -> bool:
    raw = unicodedata.normalize("NFKC", str(value or "")).strip()
    no_extension = re.sub(r"\.(?:rslt|sqx)$", "", raw, flags=re.IGNORECASE)
    if _RERUN_SUFFIX.search(no_extension):
        return True
    folded = no_extension.casefold()
    return any(str(term).casefold() in folded for term in config["name_rules"]["rerun_words"])


def has_explicit_rerun_word(value: str, config: dict[str, Any]) -> bool:
    folded = unicodedata.normalize("NFKC", str(value or "")).casefold()
    return any(str(term).casefold() in folded for term in config["name_rules"]["rerun_words"])


def is_wash_sample(sample_name: str, config: dict[str, Any]) -> bool:
    compact = re.sub(r"[\s_\-]+", "", unicodedata.normalize("NFKC", str(sample_name))).casefold()
    for term in config["name_rules"]["wash_terms"]:
        term_compact = re.sub(r"[\s_\-]+", "", unicodedata.normalize("NFKC", str(term))).casefold()
        if term_compact and term_compact in compact:
            return True
    return False


def is_pre_reaction_sample(sample_name: str, config: dict[str, Any]) -> bool:
    normalized = normalize_hplc_name(sample_name, strip_rerun_suffix=False)
    compact = re.sub(r"[\s_\-]+", "", normalized)
    for term in config["name_rules"]["pre_reaction_terms"]:
        term_compact = re.sub(
            r"[\s_\-]+",
            "",
            normalize_hplc_name(str(term), strip_rerun_suffix=False),
        )
        if term_compact and term_compact in compact:
            return True
    return bool(re.fullmatch(r"(?:\d{4,8})?SM(?:\d{4,8})?", compact))


def extract_reaction_time_h(sample_name: str, *, pre_reaction: bool = False) -> float | None:
    if pre_reaction:
        return 0.0
    normalized = unicodedata.normalize("NFKC", str(sample_name)).upper()
    match = _TIME_PATTERN.search(normalized)
    if not match:
        return None
    hours = float(match.group("hours"))
    minutes = float(match.group("minutes") or 0.0)
    return hours + minutes / 60.0


def detect_batch_marker(*values: str) -> tuple[str, bool, list[str]]:
    """Return an explicit batch marker and surface conflicts across all contexts."""
    matches: list[int] = []
    for value in values:
        normalized = normalize_hplc_name(value, strip_rerun_suffix=False)
        for match in _BATCH_PATTERN.finditer(normalized):
            token = match.group("value")
            matches.append(int(token) if token.isdigit() else _CHINESE_BATCH_NUMBERS.get(token, 0))
        for match in _SHORT_BATCH_PATTERN.finditer(normalized):
            matches.append(_CHINESE_BATCH_NUMBERS.get(match.group("value"), 0))
        for match in _BATCH_ENGLISH_PATTERN.finditer(normalized):
            matches.append(int(match.group("value")))
        if "新批次" in normalized:
            matches.append(2)
    matches = [item for item in matches if item > 0]
    unique = sorted(set(matches))
    if not unique:
        return "默认批次", False, []
    rendered = [f"第{number}批" for number in unique]
    if len(unique) > 1:
        return "批次待确认", True, rendered
    return rendered[0], False, rendered


def _condition_key(sample_name: str) -> str:
    normalized = normalize_hplc_name(sample_name, strip_rerun_suffix=False)
    normalized = _TIME_PATTERN.sub(" ", normalized)
    normalized = _BATCH_PATTERN.sub(" ", normalized)
    normalized = _SHORT_BATCH_PATTERN.sub(" ", normalized)
    normalized = _BATCH_ENGLISH_PATTERN.sub(" ", normalized)
    normalized = _DATE_TOKEN.sub(" ", normalized)
    normalized = re.sub(
        r"(?:\bSM\b|茴香硫醚反应前|硫醚反应前|反应前|BEFORE\s+REACTION|原液)",
        " ",
        normalized,
        flags=re.IGNORECASE,
    )
    normalized = re.sub(r"\s+", " ", normalized).strip(" -_")
    return normalized or "默认反应体系"


def _repeat_condition_key(sample_name: str) -> str:
    """Comparison-only condition key without deleting a sample-number suffix."""
    return _condition_key(normalize_hplc_name(sample_name, strip_rerun_suffix=False))


def _folder_condition_key(folder_name: str) -> str:
    normalized = normalize_hplc_name(folder_name, strip_rerun_suffix=False)
    normalized = _DATE_TOKEN.sub(" ", normalized)
    normalized = _BATCH_PATTERN.sub(" ", normalized)
    normalized = _SHORT_BATCH_PATTERN.sub(" ", normalized)
    normalized = _BATCH_ENGLISH_PATTERN.sub(" ", normalized)
    normalized = re.sub(r"(?:REPEAT|RERUN|重打|第二天|次日)", " ", normalized, flags=re.IGNORECASE)
    normalized = re.sub(r"\s+", " ", normalized).strip(" -_")
    return normalized or "未描述条件"


def _sequence_condition_key(sequence_name: str, result_name: str) -> str:
    """Keep experiment descriptors while removing dates, run times and rerun labels."""
    normalized = normalize_hplc_name(result_name or sequence_name)
    normalized = _DATE_TOKEN.sub(" ", normalized)
    normalized = _TIME_RANGE_PATTERN.sub(" ", normalized)
    normalized = _TIME_PATTERN.sub(" ", normalized)
    normalized = _BATCH_PATTERN.sub(" ", normalized)
    normalized = _SHORT_BATCH_PATTERN.sub(" ", normalized)
    normalized = _BATCH_ENGLISH_PATTERN.sub(" ", normalized)
    normalized = re.sub(
        r"(?:第二天|次日|异常重打|第一次异常|REPEAT|RERUN|重打|\bSM\b)",
        " ",
        normalized,
        flags=re.IGNORECASE,
    )
    normalized = re.sub(r"\s+", " ", normalized).strip(" -_")
    return normalized or "未描述序列条件"


def _batch_condition_key(folder_name: str, sequence_name: str, result_name: str) -> str:
    """Use the dated folder description unless it is only a date/batch container."""
    folder_key = _folder_condition_key(folder_name)
    if folder_key != "未描述条件":
        return folder_key
    return _sequence_condition_key(sequence_name, result_name)


def _parse_acquisition_date(value: str) -> date:
    return datetime.fromisoformat(str(value)).date()

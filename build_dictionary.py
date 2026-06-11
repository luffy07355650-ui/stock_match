from __future__ import annotations

import csv
import re
import unicodedata
from collections import defaultdict
from pathlib import Path

from db_utils import BASE_DIR, load_stock_records


OUTPUT_PATH = BASE_DIR / "stock_dictionary.csv"

LEGAL_SUFFIXES = (
    "股份有限公司",
    "有限责任公司",
    "集团有限公司",
    "有限公司",
)
NAME_SUFFIXES = (
    "股份",
    "集团",
    "控股",
    "银行",
    "证券",
    "保险",
    "科技",
    "医药",
    "能源",
    "发展",
    "实业",
    "新材",
    "环保",
    "电气",
    "电子",
)
COUNTRY_PREFIXES = ("中国", "中华")
PUNCTUATION_RE = re.compile(r"[\s·•,，。()（）\-_/\\]+")
ST_PREFIX_RE = re.compile(r"^\*?ST", re.IGNORECASE)

TYPE_PRIORITY = {
    "ts_code": 100,
    "symbol": 100,
    "name": 95,
    "fullname": 90,
    "company_stem": 80,
    "name_clean": 70,
    "name_short": 55,
}


def normalize_text(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "").upper()
    return PUNCTUATION_RE.sub("", text)


def strip_legal_suffix(fullname: str) -> str:
    value = normalize_text(fullname)
    changed = True
    while changed:
        changed = False
        for suffix in LEGAL_SUFFIXES:
            if value.endswith(suffix) and len(value) > len(suffix) + 1:
                value = value[: -len(suffix)]
                changed = True
                break
    return value


def generated_aliases(record: dict) -> list[tuple[str, str, int]]:
    name = normalize_text(record["name"])
    aliases: list[tuple[str, str, int]] = []

    clean_name = ST_PREFIX_RE.sub("", name)
    if clean_name != name and len(clean_name) >= 2:
        aliases.append((clean_name, "name_clean", 70))

    area = normalize_text(record.get("area", ""))
    if area and name.startswith(area):
        short = name[len(area) :]
        if len(short) >= 2:
            aliases.append((short, "name_short", 55))

    for prefix in COUNTRY_PREFIXES:
        if name.startswith(prefix) and len(name) - len(prefix) >= 2:
            aliases.append((name[len(prefix) :], "name_short", 55))

    candidates = {name, clean_name}
    company_stem = strip_legal_suffix(record.get("fullname", ""))
    if company_stem:
        candidates.add(company_stem)

    # Remove one or more common corporate descriptors, retaining every useful
    # intermediate form. These aliases remain low confidence at match time.
    for candidate in list(candidates):
        current = candidate
        for _ in range(3):
            matched_suffix = next(
                (
                    suffix
                    for suffix in NAME_SUFFIXES
                    if current.endswith(suffix) and len(current) - len(suffix) >= 2
                ),
                None,
            )
            if not matched_suffix:
                break
            current = current[: -len(matched_suffix)]
            aliases.append((current, "name_short", 55))

    return aliases


def build_dictionary(output_path: Path = OUTPUT_PATH) -> dict:
    records = load_stock_records()
    best_rows: dict[tuple[str, str], dict] = {}

    def add_alias(
        record: dict,
        alias: str,
        alias_type: str,
        confidence: int,
    ) -> None:
        normalized = normalize_text(alias)
        if not normalized or (not normalized.isdigit() and len(normalized) < 2):
            return
        key = (normalized, record["ts_code"])
        row = {
            "alias": alias.strip(),
            "normalized_alias": normalized,
            "ts_code": record["ts_code"],
            "symbol": record["symbol"],
            "name": record["name"].strip(),
            "alias_type": alias_type,
            "confidence": confidence,
            "source": record["source"],
        }
        previous = best_rows.get(key)
        if previous is None or TYPE_PRIORITY[alias_type] > TYPE_PRIORITY[previous["alias_type"]]:
            best_rows[key] = row

    for record in records:
        add_alias(record, record["ts_code"], "ts_code", 100)
        add_alias(record, record["symbol"], "symbol", 100)
        add_alias(record, record["name"], "name", 95)
        if record.get("fullname"):
            add_alias(record, record["fullname"], "fullname", 90)
            stem = strip_legal_suffix(record["fullname"])
            if stem and stem != normalize_text(record["fullname"]):
                add_alias(record, stem, "company_stem", 80)
        for alias, alias_type, confidence in generated_aliases(record):
            add_alias(record, alias, alias_type, confidence)

    alias_codes: dict[str, set[str]] = defaultdict(set)
    for row in best_rows.values():
        alias_codes[row["normalized_alias"]].add(row["ts_code"])

    rows = []
    for row in best_rows.values():
        row["candidate_count"] = len(alias_codes[row["normalized_alias"]])
        row["is_ambiguous"] = int(row["candidate_count"] > 1)
        rows.append(row)

    rows.sort(
        key=lambda row: (
            -len(row["normalized_alias"]),
            row["normalized_alias"],
            -int(row["confidence"]),
            row["ts_code"],
        )
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "alias",
        "normalized_alias",
        "ts_code",
        "symbol",
        "name",
        "alias_type",
        "confidence",
        "source",
        "candidate_count",
        "is_ambiguous",
    ]
    with output_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    return {
        "stock_count": len(records),
        "dictionary_rows": len(rows),
        "ambiguous_aliases": sum(1 for codes in alias_codes.values() if len(codes) > 1),
        "output": str(output_path),
    }


if __name__ == "__main__":
    summary = build_dictionary()
    print(
        "词典构建完成："
        f"{summary['stock_count']} 个标的，"
        f"{summary['dictionary_rows']} 条映射，"
        f"{summary['ambiguous_aliases']} 个歧义别名。"
    )
    print(f"输出：{summary['output']}")

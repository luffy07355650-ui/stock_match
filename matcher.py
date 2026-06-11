from __future__ import annotations

import csv
import re
from collections import defaultdict
from pathlib import Path

from build_dictionary import OUTPUT_PATH, build_dictionary, normalize_text
from db_utils import get_latest_quotes


FINANCIAL_TERMS = tuple(
    normalize_text(term)
    for term in (
        "股价",
        "行情",
        "股票",
        "A股",
        "上市公司",
        "开盘",
        "收盘",
        "最高价",
        "最低价",
        "最新价",
        "涨跌",
        "成交",
        "成交额",
        "成交量",
        "市值",
        "代码",
        "买入",
        "卖出",
        "估值",
        "盘口",
    )
)

NEGATIVE_PHRASES = {
    "平安": tuple(
        normalize_text(term)
        for term in (
            "平安着陆",
            "一路平安",
            "祝你平安",
            "平安到达",
            "平安抵达",
            "平安回家",
            "平安夜",
        )
    ),
    "盐湖": tuple(
        normalize_text(term)
        for term in (
            "盐湖提锂",
            "盐湖资源",
            "盐湖产业",
            "盐湖技术",
            "盐湖开发",
        )
    ),
}

TYPE_PRIORITY = {
    "ts_code": 100,
    "symbol": 100,
    "name": 95,
    "fullname": 90,
    "company_stem": 80,
    "name_clean": 70,
    "name_short": 55,
    "short_code": 20,
}

SIX_DIGIT_RE = re.compile(r"(?<!\d)(\d{6})(?!\d)")
TS_CODE_RE = re.compile(r"(?<![A-Z0-9])(\d{6}\.(?:SH|SZ|BJ))(?![A-Z0-9])")
SHORT_DIGIT_RE = re.compile(r"(?<!\d)(\d{4,5})(?!\d)")

COMMON_A_SHARE_PREFIXES = (
    # Shenzhen main board / SME / ChiNext
    "000",
    "001",
    "002",
    "003",
    "300",
    "301",
    "302",
    # Shanghai main board / STAR Market
    "600",
    "601",
    "603",
    "605",
    "688",
    "689",
    # Beijing Stock Exchange: current 920 series plus broad legacy 4/8 series
    "920",
    "4",
    "8",
)


def is_possible_a_share_symbol(symbol: str) -> bool:
    """Apply a coarse A-share format/prefix filter, not a final validity check."""
    return bool(
        re.fullmatch(r"\d{6}", symbol or "")
        and symbol.startswith(COMMON_A_SHARE_PREFIXES)
    )


class StockMatcher:
    def __init__(self, dictionary_path: Path = OUTPUT_PATH):
        if not dictionary_path.exists():
            build_dictionary(dictionary_path)
        self.dictionary_path = dictionary_path
        self.alias_index: dict[str, list[dict]] = defaultdict(list)
        self.symbol_index: dict[str, dict] = {}
        self.ts_code_index: dict[str, dict] = {}
        self.aliases_by_first: dict[str, list[str]] = defaultdict(list)
        self._load_dictionary()

    def _load_dictionary(self) -> None:
        with self.dictionary_path.open("r", encoding="utf-8-sig", newline="") as handle:
            for row in csv.DictReader(handle):
                row["confidence"] = int(row["confidence"])
                row["candidate_count"] = int(row["candidate_count"])
                row["is_ambiguous"] = bool(int(row["is_ambiguous"]))
                alias = row["normalized_alias"]
                self.alias_index[alias].append(row)
                if row["alias_type"] == "symbol":
                    self.symbol_index[row["symbol"]] = row
                elif row["alias_type"] == "ts_code":
                    self.ts_code_index[row["ts_code"]] = row

        for alias in self.alias_index:
            if alias and not alias.isdigit() and "." not in alias:
                self.aliases_by_first[alias[0]].append(alias)
        for aliases in self.aliases_by_first.values():
            aliases.sort(key=lambda value: (-len(value), value))

    @staticmethod
    def _entry_result(entry: dict, matched_text: str, start: int, end: int) -> dict:
        return {
            "ts_code": entry["ts_code"],
            "symbol": entry["symbol"],
            "name": entry["name"],
            "source": entry["source"],
            "matched_text": matched_text,
            "alias_type": entry["alias_type"],
            "confidence": entry["confidence"],
            "start": start,
            "end": end,
        }

    @staticmethod
    def _has_financial_context(query_norm: str, start: int, end: int) -> bool:
        left = max(0, start - 14)
        right = min(len(query_norm), end + 14)
        local_context = query_norm[left:right]
        return any(term in local_context for term in FINANCIAL_TERMS)

    @staticmethod
    def _has_negative_context(alias: str, query_norm: str) -> bool:
        return any(phrase in query_norm for phrase in NEGATIVE_PHRASES.get(alias, ()))

    def _find_alias_groups(self, query_norm: str) -> list[dict]:
        groups: list[dict] = []
        seen: set[tuple[int, int, str]] = set()
        for start, character in enumerate(query_norm):
            for alias in self.aliases_by_first.get(character, ()):
                if not query_norm.startswith(alias, start):
                    continue
                key = (start, start + len(alias), alias)
                if key in seen:
                    continue
                seen.add(key)
                groups.append(
                    {
                        "start": start,
                        "end": start + len(alias),
                        "alias": alias,
                        "entries": self.alias_index[alias],
                        "priority": max(
                            TYPE_PRIORITY[entry["alias_type"]]
                            for entry in self.alias_index[alias]
                        ),
                    }
                )
        return groups

    @staticmethod
    def _longest_non_overlapping(groups: list[dict]) -> list[dict]:
        selected: list[dict] = []
        ordered = sorted(
            groups,
            key=lambda group: (
                -(group["end"] - group["start"]),
                -group["priority"],
                group["start"],
            ),
        )
        for group in ordered:
            overlaps = any(
                group["start"] < current["end"] and current["start"] < group["end"]
                for current in selected
            )
            if not overlaps:
                selected.append(group)
        return sorted(selected, key=lambda group: group["start"])

    def _exact_code_matches(self, query_norm: str) -> list[dict]:
        results: list[dict] = []
        occupied_symbols: set[str] = set()
        for match in TS_CODE_RE.finditer(query_norm):
            entry = self.ts_code_index.get(match.group(1))
            if entry:
                results.append(
                    self._entry_result(entry, match.group(1), match.start(), match.end())
                )
                occupied_symbols.add(entry["symbol"])
        for match in SIX_DIGIT_RE.finditer(query_norm):
            symbol = match.group(1)
            # Prefix rules are only a cheap pre-filter. A real database record
            # always wins so a future valid prefix is not accidentally rejected.
            if (
                not is_possible_a_share_symbol(symbol)
                and symbol not in self.symbol_index
            ):
                continue
            entry = self.symbol_index.get(symbol)
            if entry and entry["symbol"] not in occupied_symbols:
                results.append(
                    self._entry_result(entry, symbol, match.start(), match.end())
                )
        return results

    def _weak_short_code_candidates(self, query_norm: str) -> list[dict]:
        candidates: list[dict] = []
        for match in SHORT_DIGIT_RE.finditer(query_norm):
            if not self._has_financial_context(query_norm, match.start(), match.end()):
                continue
            suffix = match.group(1)
            entries = [
                entry
                for symbol, entry in self.symbol_index.items()
                if symbol.endswith(suffix)
            ]
            for entry in entries:
                candidate = self._entry_result(
                    entry, suffix, match.start(), match.end()
                )
                candidate["alias_type"] = "short_code"
                candidate["confidence"] = 20
                candidates.append(candidate)
        return candidates

    def match(self, query: str, version: str = "v2") -> dict:
        if version not in {"v1", "v2"}:
            raise ValueError("version must be 'v1' or 'v2'")

        query_norm = normalize_text(query)
        matches = self._exact_code_matches(query_norm)
        matched_codes = {item["ts_code"] for item in matches}
        ambiguous_groups: list[dict] = []

        groups = self._find_alias_groups(query_norm)
        if version == "v2":
            groups = self._longest_non_overlapping(groups)

        for group in groups:
            entries_by_code: dict[str, dict] = {}
            for entry in sorted(
                group["entries"],
                key=lambda item: -TYPE_PRIORITY[item["alias_type"]],
            ):
                entries_by_code.setdefault(entry["ts_code"], entry)

            if version == "v2":
                representative = max(
                    entries_by_code.values(),
                    key=lambda item: TYPE_PRIORITY[item["alias_type"]],
                )
                if representative["confidence"] < 80:
                    if self._has_negative_context(group["alias"], query_norm):
                        continue
                    if not self._has_financial_context(
                        query_norm, group["start"], group["end"]
                    ):
                        continue

            candidates = [
                self._entry_result(
                    entry,
                    group["alias"],
                    group["start"],
                    group["end"],
                )
                for entry in entries_by_code.values()
                if entry["ts_code"] not in matched_codes
            ]
            if not candidates:
                continue

            if len(candidates) > 1:
                ambiguous_groups.append(
                    {
                        "matched_text": group["alias"],
                        "candidates": sorted(
                            candidates, key=lambda item: item["ts_code"]
                        ),
                    }
                )
                continue

            match_item = candidates[0]
            matches.append(match_item)
            matched_codes.add(match_item["ts_code"])

        short_candidates = self._weak_short_code_candidates(query_norm)
        if short_candidates:
            ambiguous_groups.append(
                {
                    "matched_text": short_candidates[0]["matched_text"],
                    "candidates": short_candidates,
                    "reason": "4/5 位代码仅作为弱候选，不自动确认",
                }
            )

        # v1 may see both a formal name and its shorter alias. Collapse duplicate
        # stocks while preserving its strongest evidence.
        strongest_by_code: dict[str, dict] = {}
        for item in matches:
            current = strongest_by_code.get(item["ts_code"])
            if current is None or (
                len(item["matched_text"]),
                TYPE_PRIORITY[item["alias_type"]],
            ) > (
                len(current["matched_text"]),
                TYPE_PRIORITY[current["alias_type"]],
            ):
                strongest_by_code[item["ts_code"]] = item
        matches = sorted(strongest_by_code.values(), key=lambda item: item["start"])

        if ambiguous_groups:
            status = "ambiguous"
        elif matches:
            status = "matched"
        else:
            status = "no_match"
        return {
            "query": query,
            "normalized_query": query_norm,
            "version": version,
            "status": status,
            "matches": matches,
            "ambiguous": ambiguous_groups,
        }

    def match_with_quotes(self, query: str, version: str = "v2") -> dict:
        result = self.match(query, version=version)
        quotes = get_latest_quotes(item["ts_code"] for item in result["matches"])
        for item in result["matches"]:
            item["quote"] = quotes.get(item["ts_code"])
        return result

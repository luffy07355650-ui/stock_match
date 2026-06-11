from __future__ import annotations

import argparse
from typing import Any

from matcher import StockMatcher


METRIC_LABELS = {
    "成交额": ("amount", "成交额"),
    "成交量": ("vol", "成交量"),
    "最高价": ("high", "最高价"),
    "最低价": ("low", "最低价"),
    "开盘价": ("open", "开盘价"),
    "收盘价": ("close", "最新价"),
    "最新价": ("close", "最新价"),
    "股价": ("close", "最新价"),
}


def query_stocks(query: str, version: str = "v2") -> dict[str, Any]:
    """Python function interface for stock matching plus local quote lookup."""
    return StockMatcher().match_with_quotes(query, version=version)


def _comparison_line(query: str, result: dict) -> str | None:
    quote_matches = [item for item in result["matches"] if item.get("quote")]
    if len(quote_matches) < 2:
        return None
    metric = next(
        (value for term, value in METRIC_LABELS.items() if term in query),
        None,
    )
    if metric is None:
        return None
    field, label = metric
    winner = max(quote_matches, key=lambda item: item["quote"][field])
    return (
        f"比较：{winner['name']}的{label}更高"
        f"（{winner['quote'][field]}）。"
    )


def format_result(result: dict) -> str:
    lines = [f"状态：{result['status']}"]
    if result["matches"]:
        for item in result["matches"]:
            lines.append(
                f"匹配：{item['symbol']} {item['name']} "
                f"（依据={item['alias_type']}，来源={item['source']}）"
            )
            quote = item.get("quote")
            if quote:
                lines.append(
                    "行情："
                    f"数据时间={quote['time']}，"
                    f"昨收={quote['pre_close']}，开盘={quote['open']}，"
                    f"最高={quote['high']}，最低={quote['low']}，"
                    f"最新={quote['close']}，成交量={quote['vol']}，"
                    f"成交额={quote['amount']}"
                )
            else:
                lines.append("行情：本地行情库中未找到该标的。")

    for group in result["ambiguous"]:
        reason = group.get("reason", "别名对应多个标的")
        lines.append(f"歧义：{group['matched_text']}（{reason}）")
        for candidate in group["candidates"]:
            lines.append(
                f"候选：{candidate['symbol']} {candidate['name']} "
                f"[{candidate['ts_code']}]"
            )

    if result["status"] == "no_match":
        lines.append("未识别出高置信度股票标的。")

    comparison = _comparison_line(result["query"], result)
    if comparison:
        lines.append(comparison)
    lines.append("说明：“今天/今日”按本任务约定查询本地 2026-02-26 快照，并非实时行情。")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="本地 A 股名称/代码匹配与行情查询")
    parser.add_argument("query", help="用户查询文本")
    parser.add_argument("--version", choices=("v1", "v2"), default="v2")
    args = parser.parse_args()
    print(format_result(query_stocks(args.query, version=args.version)))


if __name__ == "__main__":
    main()


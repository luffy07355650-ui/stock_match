from __future__ import annotations

import csv
from pathlib import Path

from build_dictionary import build_dictionary
from matcher import StockMatcher, is_possible_a_share_symbol


BASE_DIR = Path(__file__).resolve().parent
TEST_CASES_PATH = BASE_DIR / "test_queries.csv"


def parse_codes(value: str) -> set[str]:
    return {code.strip() for code in value.split("|") if code.strip()}


def validate_symbol_filter(matcher: StockMatcher) -> None:
    expected = {
        "600519": True,
        "000001": True,
        "300750": True,
        "688001": True,
        "920168": True,
        "123456": False,
        "60051": False,
        "ABC519": False,
    }
    for symbol, expected_result in expected.items():
        actual = is_possible_a_share_symbol(symbol)
        if actual != expected_result:
            raise AssertionError(
                f"代码粗校验失败：{symbol} expected={expected_result} actual={actual}"
            )

    prefix_exceptions = [
        symbol
        for symbol in matcher.symbol_index
        if not is_possible_a_share_symbol(symbol)
    ]
    print(
        "代码粗校验：基础断言通过；"
        f"数据库真实代码中的前缀例外={len(prefix_exceptions)}"
        "（即使存在例外也以数据库记录为准）。"
    )


def evaluate_version(matcher: StockMatcher, version: str, output_path: Path) -> dict:
    with TEST_CASES_PATH.open("r", encoding="utf-8-sig", newline="") as handle:
        cases = list(csv.DictReader(handle))

    result_rows = []
    true_positive = false_positive = false_negative = 0
    status_correct = 0

    for case in cases:
        result = matcher.match_with_quotes(case["query"], version=version)
        expected_codes = parse_codes(case["expected_ts_codes"])
        predicted_codes = {item["ts_code"] for item in result["matches"]}
        candidate_codes = {
            item["ts_code"]
            for group in result["ambiguous"]
            for item in group["candidates"]
        }
        all_returned_codes = predicted_codes | candidate_codes

        true_positive += len(expected_codes & all_returned_codes)
        false_positive += len(all_returned_codes - expected_codes)
        false_negative += len(expected_codes - all_returned_codes)
        is_status_correct = result["status"] == case["expected_status"]
        status_correct += int(is_status_correct)
        passed = expected_codes == all_returned_codes and is_status_correct

        result_rows.append(
            {
                "id": case["id"],
                "query": case["query"],
                "category": case["category"],
                "expected_ts_codes": "|".join(sorted(expected_codes)),
                "predicted_ts_codes": "|".join(sorted(predicted_codes)),
                "candidate_ts_codes": "|".join(sorted(candidate_codes)),
                "expected_status": case["expected_status"],
                "actual_status": result["status"],
                "pass": int(passed),
                "note": case["note"],
            }
        )

    with output_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=result_rows[0].keys())
        writer.writeheader()
        writer.writerows(result_rows)

    precision = (
        true_positive / (true_positive + false_positive)
        if true_positive + false_positive
        else 1.0
    )
    recall = (
        true_positive / (true_positive + false_negative)
        if true_positive + false_negative
        else 1.0
    )
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {
        "version": version,
        "cases": len(cases),
        "passed": sum(int(row["pass"]) for row in result_rows),
        "status_accuracy": status_correct / len(cases),
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "output": output_path.name,
    }


def main() -> None:
    dictionary_summary = build_dictionary()
    print(
        f"词典：{dictionary_summary['dictionary_rows']} 条映射，"
        f"{dictionary_summary['ambiguous_aliases']} 个歧义别名。"
    )
    matcher = StockMatcher()
    validate_symbol_filter(matcher)
    summaries = [
        evaluate_version(matcher, "v1", BASE_DIR / "test_results_v1.csv"),
        evaluate_version(matcher, "v2", BASE_DIR / "test_results_v2.csv"),
    ]
    for summary in summaries:
        print(
            f"{summary['version']}: "
            f"通过 {summary['passed']}/{summary['cases']}，"
            f"状态准确率={summary['status_accuracy']:.2%}，"
            f"Precision={summary['precision']:.2%}，"
            f"Recall={summary['recall']:.2%}，"
            f"F1={summary['f1']:.2%}，"
            f"结果={summary['output']}"
        )


if __name__ == "__main__":
    main()

"""Coverage and aggregate statistics over executed test cases."""
from __future__ import annotations

from collections import Counter, defaultdict
from statistics import mean

from .. import db
from ..dataset.taxonomy import CONDITIONS, DOCUMENT_TYPES, EXTRA_CONDITIONS, REQUIRED_LANGUAGES
from ..evaluation.decision import DECISION_TABLE, STATUSES

MATCH_STATUSES = ("MATCHED", "REVIEW_REQUIRED", "UNMATCHED")


def _avg(values) -> float | None:
    v = [x for x in values if x is not None]
    return round(mean(v), 4) if v else None


def executed_rows() -> list[dict]:
    """Latest result per executed test case, joined with the test-case definition."""
    rows = db.fetch_all(
        "SELECT t.*, r.metrics_json, r.decision_json, r.match_json FROM test_cases t "
        "JOIN results r ON r.result_id = t.last_result_id ORDER BY t.test_case_id")
    out = []
    for r in rows:
        summary = (r.get("metrics_json") or {}).get("summary", {})
        fields = (r.get("metrics_json") or {}).get("fields", [])
        out.append({**{k: r[k] for k in ("test_case_id", "master_id", "scanned_file", "document_type", "language",
                                          "script", "condition", "category", "file_type", "expected_master_id",
                                          "expected_result", "actual_result", "status")},
                    "result": summary, "field_results": fields})
    return out


def compute_coverage() -> dict:
    all_cases = db.fetch_all("SELECT document_type, condition, language, status FROM test_cases")
    rows = executed_rows()
    res = [r["result"] for r in rows]

    def covered(required, observed):
        obs = set(observed)
        return {"covered": sorted(set(required) & obs), "missing": sorted(set(required) - obs),
                "ratio": f"{len(set(required) & obs)}/{len(required)}"}

    statuses = Counter(r["actual_result"] for r in rows)
    match_statuses = Counter(x.get("match_status") for x in res)
    rules = Counter((r["result"].get("decision_rule")) for r in rows)

    by_cond, by_type, by_lang, by_ftype = defaultdict(list), defaultdict(list), defaultdict(list), defaultdict(list)
    for r in rows:
        x = r["result"]
        by_cond[r["condition"]].append(x)
        by_type[r["document_type"]].append(x)
        by_lang[r["language"]].append(x)
        by_ftype[r["file_type"]].append(x)

    field_err: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for r in rows:
        if r["category"] != "positive":
            continue
        for f in r["field_results"]:
            field_err[f["key"]][1] += 1
            field_err[f["key"]][0] += 0 if f.get("exact_match") else 1
    worst_fields = sorted(({"field": k, "errors": e, "total": n, "error_rate": round(e / n, 4)}
                           for k, (e, n) in field_err.items() if n >= 2),
                          key=lambda d: (-d["error_rate"], -d["total"]))[:10]

    matrix: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for c in all_cases:
        matrix[c["document_type"]][c["condition"]] += 1
    executed_matrix: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for r in rows:
        executed_matrix[r["document_type"]][r["condition"]] += 1

    positives = [r for r in rows if r["category"] == "positive"]
    top1 = [r["result"].get("match_top1_correct") for r in positives]
    accepted = [r["result"].get("match_correct") for r in positives]
    top1_no_text = [r["result"].get("best_candidate_without_text") == r["expected_master_id"] for r in positives]
    validation = Counter(r["status"] for r in rows)
    mock = sum(1 for x in res if x.get("ocr_mode") == "MOCK_MODE")

    def group_stats(groups):
        return {k: {"n": len(v), "character_accuracy": _avg(x.get("character_accuracy") for x in v),
                    "word_accuracy": _avg(x.get("word_accuracy") for x in v),
                    "word_error_rate": _avg(x.get("word_error_rate") for x in v),
                    "field_accuracy": _avg(x.get("field_accuracy") for x in v),
                    "processing_time_ms": _avg(x.get("processing_time_ms") for x in v),
                    "match_score": _avg(x.get("match_score") for x in v),
                    "pass": sum(x.get("status") == "PASS" for x in v)} for k, v in sorted(groups.items())}

    return {
        "test_cases_total": len(all_cases),
        "test_cases_executed": len(rows),
        "ocr_mode": "MOCK_MODE" if mock and mock == len(res) else ("MIXED" if mock else ("ADOBE" if res else None)),
        "mock_results": mock,
        "document_type_coverage": covered(DOCUMENT_TYPES, (r["document_type"] for r in rows)),
        "condition_coverage": covered(CONDITIONS, (r["condition"] for r in rows)),
        "extra_conditions_executed": sorted({r["condition"] for r in rows} - set(CONDITIONS)),
        "language_coverage": covered(REQUIRED_LANGUAGES, (r["language"] for r in rows)),
        "languages_executed": sorted({r["language"] for r in rows}),
        "ocr_status_coverage": {**covered(STATUSES, statuses), "counts": dict(statuses)},
        "matching_status_coverage": {**covered(MATCH_STATUSES, match_statuses), "counts": dict(match_statuses)},
        "decision_rule_coverage": {**covered([r[0] for r in DECISION_TABLE if r[0] != "--"], rules),
                                   "counts": dict(rules)},
        "pass_fail_distribution": {s: statuses.get(s, 0) for s in STATUSES},
        "validation": {"MET": validation.get("MET", 0), "NOT_MET": validation.get("NOT_MET", 0),
                       "NOT_RUN": len(all_cases) - len(rows)},
        "matching_accuracy": {
            "positive_tests": len(positives),
            "top1_accuracy": _avg([1.0 if t else 0.0 for t in top1]),
            "accepted_and_correct": _avg([1.0 if a else 0.0 for a in accepted]),
            "top1_accuracy_without_text_signal": _avg([1.0 if t else 0.0 for t in top1_no_text]),
            "negative_tests_rejected": sum(1 for r in rows if r["category"] == "negative_unregistered"
                                           and r["result"].get("match_status") != "MATCHED"),
            "negative_tests": sum(1 for r in rows if r["category"] == "negative_unregistered"),
        },
        "by_condition": group_stats(by_cond),
        "by_document_type": group_stats(by_type),
        "by_language": group_stats(by_lang),
        "by_file_type": group_stats(by_ftype),
        "average_processing_time_ms": _avg(x.get("processing_time_ms") for x in res),
        "average_ocr_time_ms": _avg(x.get("ocr_time_ms") for x in res),
        "fields_highest_error_rate": worst_fields,
        "matrix_generated": {k: dict(v) for k, v in matrix.items()},
        "matrix_executed": {k: dict(v) for k, v in executed_matrix.items()},
        "required": {"document_types": DOCUMENT_TYPES, "conditions": {**CONDITIONS, **EXTRA_CONDITIONS},
                     "languages": list(REQUIRED_LANGUAGES)},
        "decision_table": [{"rule": r, "condition": c, "result": o} for r, c, o in DECISION_TABLE],
    }


def coverage_text(cov: dict) -> str:
    d = cov["pass_fail_distribution"]
    lines = [
        f"OCR mode: {cov['ocr_mode']}",
        f"Document type coverage: {cov['document_type_coverage']['ratio']}",
        f"Condition coverage: {cov['condition_coverage']['ratio']}"
        + (f" (+ extra: {', '.join(cov['extra_conditions_executed'])})" if cov["extra_conditions_executed"] else ""),
        f"Language coverage: {cov['language_coverage']['ratio']} (executed: {', '.join(cov['languages_executed'])})",
        f"OCR status coverage: {cov['ocr_status_coverage']['ratio']}",
        f"Matching status coverage: {cov['matching_status_coverage']['ratio']}",
        f"Decision-rule coverage: {cov['decision_rule_coverage']['ratio']}",
        f"Test cases executed: {cov['test_cases_executed']} / {cov['test_cases_total']}",
        f"Passed: {d['PASS']}", f"Warnings: {d['WARNING']}", f"Failed: {d['FAIL']}",
        f"Review required: {d['REVIEW_REQUIRED']}", f"Errors: {d['ERROR']}",
        f"Expectation met: {cov['validation']['MET']}  not met: {cov['validation']['NOT_MET']}",
    ]
    ma = cov["matching_accuracy"]
    if ma["positive_tests"]:
        lines.append(f"Matching top-1 accuracy: {ma['top1_accuracy']:.1%} (without text signal: "
                     f"{ma['top1_accuracy_without_text_signal']:.1%}); accepted & correct: {ma['accepted_and_correct']:.1%}")
    return "\n".join(lines)

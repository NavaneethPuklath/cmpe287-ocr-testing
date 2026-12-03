"""CSV / JSON / PDF report export. One CSV row per test case."""
from __future__ import annotations

import csv
import io
import json
from datetime import datetime, timezone
from pathlib import Path

from fpdf import FPDF

from ..config import get_settings
from .charts import make_charts
from .coverage import compute_coverage, coverage_text, executed_rows

CSV_COLUMNS = [
    "test_case_id", "category", "master_id", "expected_master_id", "matched_master_id", "document_type", "language",
    "condition", "detected_condition", "file_type", "expected_result", "actual_result", "status", "ocr_mode",
    "match_score", "match_status", "confidence_level", "match_top1_correct", "match_score_without_text",
    "character_accuracy", "word_accuracy", "character_error_rate", "word_error_rate", "field_accuracy",
    "field_cer", "missing_words", "incorrect_words", "extra_words", "reading_order_accuracy", "table_accuracy",
    "important_fields_failed", "processing_time_ms", "ocr_time_ms", "decision_rule", "decision_reason",
    "gt_coverage", "scanned_file",
]


def flat_rows() -> list[dict]:
    out = []
    for r in executed_rows():
        x = r["result"]
        row = {k: r.get(k) for k in ("test_case_id", "category", "master_id", "expected_master_id", "document_type",
                                     "language", "condition", "file_type", "expected_result", "actual_result",
                                     "status", "scanned_file")}
        for k in CSV_COLUMNS:
            if k not in row:
                row[k] = x.get(k)
        row["important_fields_failed"] = ";".join(x.get("important_fields_failed") or [])
        out.append(row)
    return out


def export_csv() -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=CSV_COLUMNS, extrasaction="ignore")
    w.writeheader()
    w.writerows(flat_rows())
    return buf.getvalue()


def export_json() -> str:
    return json.dumps({"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                       "coverage": compute_coverage(), "test_cases": flat_rows()}, indent=2, ensure_ascii=False)


def _latin(text) -> str:
    return str(text if text is not None else "").encode("latin-1", "replace").decode("latin-1")


def _pct(v) -> str:
    return "-" if v is None else f"{v:.1%}"


def export_pdf(charts_dir: Path | None = None) -> bytes:
    cov = compute_coverage()
    rows = flat_rows()
    charts = make_charts(cov, charts_dir or (get_settings().reports_dir / "charts"))
    pdf = FPDF(orientation="P", unit="mm", format="A4")
    pdf.set_auto_page_break(True, margin=12)
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 16)
    pdf.cell(0, 10, "CMPE 287 - OCR Testing Report", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", size=9)
    pdf.cell(0, 5, _latin(f"Generated {datetime.now(timezone.utc):%Y-%m-%d %H:%M UTC}"), new_x="LMARGIN", new_y="NEXT")
    if cov["ocr_mode"] in ("MOCK_MODE", "MIXED"):
        pdf.set_text_color(198, 40, 40)
        pdf.multi_cell(0, 5, "MOCK_MODE: OCR text in this report was simulated by MockOCRProvider, not produced by "
                             "Adobe PDF Services. Use these numbers to demonstrate the test system, not to judge Adobe.")
        pdf.set_text_color(0, 0, 0)
    pdf.ln(2)
    pdf.set_font("Helvetica", "B", 11)
    pdf.cell(0, 7, "Coverage summary", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Courier", size=8.5)
    pdf.multi_cell(0, 4.2, _latin(coverage_text(cov)))
    pdf.ln(2)
    pdf.set_font("Helvetica", "B", 11)
    pdf.cell(0, 7, "Decision table", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", size=8)
    for d in cov["decision_table"]:
        n = cov["decision_rule_coverage"]["counts"].get(d["rule"], 0)
        pdf.cell(12, 4.5, d["rule"], border=1)
        pdf.cell(110, 4.5, _latin(d["condition"]), border=1)
        pdf.cell(35, 4.5, d["result"], border=1)
        pdf.cell(20, 4.5, f"{n} hits" if d["rule"] != "--" else "", border=1, new_x="LMARGIN", new_y="NEXT")
    for name in ("accuracy_by_condition", "accuracy_by_document_type", "wer_by_language",
                 "pass_fail_distribution", "processing_time_by_file_type"):
        if pdf.get_y() > 200:
            pdf.add_page()
        pdf.image(str(charts[name]), w=150 if name == "accuracy_by_condition" else 120)
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 11)
    pdf.cell(0, 7, "Fields with the highest error rate", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", size=8)
    for f in cov["fields_highest_error_rate"]:
        pdf.cell(0, 4.5, _latin(f"{f['field']}: {f['errors']}/{f['total']} wrong ({f['error_rate']:.0%})"),
                 new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)
    pdf.set_font("Helvetica", "B", 11)
    pdf.cell(0, 7, f"Test cases ({len(rows)})", new_x="LMARGIN", new_y="NEXT")
    headers = [("Test case", 62), ("Cond.", 22), ("Type", 10), ("Match", 13), ("Char acc", 15), ("WER", 12),
               ("Field", 12), ("Result", 26), ("Exp.", 14)]
    pdf.set_font("Helvetica", "B", 7)
    for h, w in headers:
        pdf.cell(w, 5, h, border=1)
    pdf.ln()
    pdf.set_font("Helvetica", size=6.5)
    for r in rows:
        vals = [r["test_case_id"].replace("TC__", "")[:44], r["condition"], r["file_type"],
                _pct(r["match_score"]), _pct(r["character_accuracy"]), _pct(r["word_error_rate"]),
                _pct(r["field_accuracy"]), r["actual_result"], r["status"]]
        for (h, w), v in zip(headers, vals):
            pdf.cell(w, 4.2, _latin(v), border=1)
        pdf.ln()
    return bytes(pdf.output())


def write_all(out_dir: Path | None = None) -> dict[str, Path]:
    out_dir = out_dir or get_settings().reports_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = {"csv": out_dir / "test_report.csv", "json": out_dir / "test_report.json",
             "pdf": out_dir / "test_report.pdf", "coverage": out_dir / "coverage.txt"}
    paths["csv"].write_text(export_csv(), encoding="utf-8")
    paths["json"].write_text(export_json(), encoding="utf-8")
    paths["pdf"].write_bytes(export_pdf(out_dir / "charts"))
    paths["coverage"].write_text(coverage_text(compute_coverage()), encoding="utf-8")
    return paths

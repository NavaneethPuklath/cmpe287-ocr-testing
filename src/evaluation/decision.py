"""Pass/fail decision table.

Rules are evaluated top to bottom; the first rule that fires decides the status.

 #  | Condition                                              | Result
----+--------------------------------------------------------+-----------------
 R1 | OCR provider / Adobe API failed                        | ERROR
 R2 | OCR result is empty                                    | FAIL
 R3 | Wrong master matched (score >= review threshold)       | FAIL
 R4 | Match confidence below review threshold (80%)          | REVIEW_REQUIRED
 R9 | Matched master has no ground truth to compare against  | REVIEW_REQUIRED
 R5 | An important field (account, date, amount ...) wrong   | FAIL
 R6 | OCR accuracy below warning threshold (85%)             | FAIL
 R7 | OCR accuracy below pass threshold (95%)                | WARNING
 R8 | Correct master and OCR accuracy >= 95%                 | PASS
 -- | Mock OCR used                                          | label MOCK_MODE (status unchanged)

All thresholds come from config/settings.toml [decision].
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

STATUSES = ("PASS", "WARNING", "FAIL", "ERROR", "REVIEW_REQUIRED")


@dataclass
class DecisionInput:
    ocr_ok: bool
    ocr_error: str | None
    ocr_empty: bool
    match_score: float
    matched_master_id: str | None
    expected_master_id: str | None       # None when the true master is unknown (live upload)
    ocr_accuracy: float | None
    important_fields_failed: list[str]
    mock_mode: bool
    ground_truth_available: bool = True


@dataclass
class Decision:
    status: str
    rule: str
    reason: str
    mode_label: str            # "MOCK_MODE" or "ADOBE"
    display: str               # e.g. "PASS (MOCK_MODE)"

    def to_dict(self) -> dict:
        return asdict(self)


def decide(x: DecisionInput, cfg: dict) -> Decision:
    pass_acc = float(cfg.get("pass_accuracy", 0.95))
    warn_acc = float(cfg.get("warning_accuracy", 0.85))
    review = float(cfg.get("review_match_confidence", 0.80))
    label = "MOCK_MODE" if x.mock_mode else "ADOBE"

    def out(status: str, rule: str, reason: str) -> Decision:
        disp = f"{status} (MOCK_MODE)" if x.mock_mode else status
        return Decision(status, rule, reason, label, disp)

    if not x.ocr_ok:
        return out("ERROR", "R1", f"OCR provider failed: {x.ocr_error or 'unknown error'}")
    if x.ocr_empty:
        return out("FAIL", "R2", "OCR result is empty")
    wrong = (x.expected_master_id is not None and x.matched_master_id is not None
             and x.matched_master_id != x.expected_master_id)
    if wrong and x.match_score >= review:
        return out("FAIL", "R3", f"Wrong master matched: {x.matched_master_id} (expected {x.expected_master_id})")
    if x.match_score < review:
        return out("REVIEW_REQUIRED", "R4", f"Match confidence {x.match_score:.1%} is below {review:.0%}")
    if not x.ground_truth_available:
        return out("REVIEW_REQUIRED", "R9", "Matched master has no ground truth, so OCR accuracy cannot be measured")
    if x.important_fields_failed:
        return out("FAIL", "R5", "Important field(s) incorrect: " + ", ".join(x.important_fields_failed))
    acc = x.ocr_accuracy or 0.0
    if acc < warn_acc:
        return out("FAIL", "R6", f"OCR accuracy {acc:.1%} is below {warn_acc:.0%}")
    if acc < pass_acc:
        return out("WARNING", "R7", f"OCR accuracy {acc:.1%} is between {warn_acc:.0%} and {pass_acc:.0%}")
    return out("PASS", "R8", f"Correct master matched and OCR accuracy {acc:.1%} >= {pass_acc:.0%}")


DECISION_TABLE = [
    ("R1", "OCR provider / Adobe API failed", "ERROR"),
    ("R2", "OCR result is empty", "FAIL"),
    ("R3", "Wrong master document matched", "FAIL"),
    ("R4", "Match confidence below 80%", "REVIEW_REQUIRED"),
    ("R9", "Matched master has no ground truth", "REVIEW_REQUIRED"),
    ("R5", "Important field is incorrect", "FAIL"),
    ("R6", "OCR accuracy below 85%", "FAIL"),
    ("R7", "OCR accuracy between 85% and 94.99%", "WARNING"),
    ("R8", "Correct master matched and OCR accuracy >= 95%", "PASS"),
    ("--", "Mock OCR is used", "label MOCK_MODE"),
]

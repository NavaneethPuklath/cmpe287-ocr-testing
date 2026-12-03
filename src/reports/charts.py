"""Matplotlib charts for the PDF report and the reports/ folder."""
from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

STATUS_COLORS = {"PASS": "#2e7d32", "WARNING": "#f9a825", "FAIL": "#c62828", "ERROR": "#6a1b9a",
                 "REVIEW_REQUIRED": "#1565c0"}
BAR = "#3b6ea5"


def _bar(ax, labels, values, title, ylabel, pct=True):
    vals = [v if v is not None else 0 for v in values]
    ax.bar(range(len(labels)), vals, color=BAR)
    ax.set_xticks(range(len(labels)))
    ax.set_xticklabels(labels, rotation=35, ha="right", fontsize=8)
    ax.set_title(title, fontsize=10)
    ax.set_ylabel(ylabel, fontsize=8)
    if pct:
        ax.set_ylim(0, 1.05)
    for i, v in enumerate(vals):
        ax.text(i, v, f"{v:.0%}" if pct else f"{v:.0f}", ha="center", va="bottom", fontsize=7)
    ax.spines[["top", "right"]].set_visible(False)


def make_charts(cov: dict, out_dir: Path) -> dict[str, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = {}

    def save(fig, name):
        p = out_dir / f"{name}.png"
        fig.tight_layout()
        fig.savefig(p, dpi=130)
        plt.close(fig)
        paths[name] = p

    bc = cov["by_condition"]
    fig, ax = plt.subplots(figsize=(7, 3.2))
    _bar(ax, list(bc), [v["character_accuracy"] for v in bc.values()], "Character accuracy by scanning condition",
         "char. accuracy")
    save(fig, "accuracy_by_condition")

    bt = cov["by_document_type"]
    fig, ax = plt.subplots(figsize=(6, 3.2))
    _bar(ax, list(bt), [v["character_accuracy"] for v in bt.values()], "Character accuracy by document type",
         "char. accuracy")
    save(fig, "accuracy_by_document_type")

    bl = cov["by_language"]
    fig, ax = plt.subplots(figsize=(5, 3.2))
    _bar(ax, list(bl), [v["word_error_rate"] for v in bl.values()], "Word error rate by language", "WER")
    save(fig, "wer_by_language")

    dist = {k: v for k, v in cov["pass_fail_distribution"].items() if v}
    fig, ax = plt.subplots(figsize=(4.5, 3.2))
    if dist:
        ax.pie(list(dist.values()), labels=[f"{k} ({v})" for k, v in dist.items()],
               colors=[STATUS_COLORS[k] for k in dist], textprops={"fontsize": 8}, startangle=90)
    ax.set_title("Pass / fail distribution", fontsize=10)
    save(fig, "pass_fail_distribution")

    bf = cov["by_file_type"]
    fig, ax = plt.subplots(figsize=(5, 3.2))
    _bar(ax, list(bf), [v["processing_time_ms"] for v in bf.values()], "Mean processing time by file type",
         "ms", pct=False)
    save(fig, "processing_time_by_file_type")
    return paths

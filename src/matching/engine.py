"""Document matching: which registered master does a scanned document correspond to?

Signals (none of them use file names or dataset ids such as ``page_id``):

  text      character-trigram overlap between OCR text and master ground truth
  visual    blurred ink-map correlation + perceptual hash (pHash) + difference hash
  layout    ink-density grid, row/column projection profiles, text-block positions,
            page aspect ratio (page dimensions)
  pages     page-count similarity

final = w_text*text + w_visual*visual + w_layout*layout + w_page_count*pages
(weights / thresholds in config/settings.toml [matching]).
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

from ..evaluation.normalize import normalize_text
from ..imaging.features import PageFeatures, layout_similarity, text_block_position_similarity, visual_similarity


def trigrams(text: str) -> Counter:
    t = normalize_text(text).replace(" ", "_")
    return Counter(t[i:i + 3] for i in range(max(0, len(t) - 2)))


def containment(part: Counter, whole: Counter) -> float:
    total = sum(part.values())
    if not total:
        return 0.0
    return sum(min(c, whole.get(g, 0)) for g, c in part.items()) / total


def weighted_containment(part: Counter, whole: Counter, weights: dict | None) -> float:
    if weights is None:
        return containment(part, whole)
    num = den = 0.0
    for g, c in part.items():
        w = weights.get(g, 1.0)
        den += c * w
        num += min(c, whole.get(g, 0)) * w
    return num / den if den else 0.0


def rarity_weights(master_grams: list[Counter], exponent: float = 1.5) -> dict[str, float]:
    """Weight each trigram by how *distinctive* it is across the registered masters:
    w = 1 / df**exponent. Template text shared by look-alike documents (labels,
    headings) counts little; the values that make a document unique count most."""
    df: Counter = Counter()
    for g in master_grams:
        df.update(g.keys())
    return {g: 1.0 / (n ** exponent) for g, n in df.items()}


def text_similarity(ocr_text: str, master_text: str, gt_coverage: str, weights: dict | None = None,
                    ocr_grams: Counter | None = None, master_grams: Counter | None = None) -> float:
    o = ocr_grams if ocr_grams is not None else trigrams(ocr_text)
    m = master_grams if master_grams is not None else trigrams(master_text)
    if not o or not m:
        return 0.0
    recall = weighted_containment(m, o, weights)   # how much of the master's text is in the scan
    if gt_coverage == "fields_only":               # master text is a subset of the page: recall only
        return recall
    precision = weighted_containment(o, m, weights)
    return 2 * recall * precision / (recall + precision) if recall + precision else 0.0


def _rescale(x: float, floor: float, ceiling: float = 1.0) -> float:
    if ceiling <= floor:
        return x
    return max(0.0, min(1.0, (x - floor) / (ceiling - floor)))


@dataclass
class MasterCandidate:
    master_id: str
    page_count: int
    features: list[PageFeatures]
    ground_truth_text: str
    gt_coverage: str
    document_name: str = ""


def score_candidate(scan_feats: list[PageFeatures], scan_pages: int, ocr_text: str | None,
                    m: MasterCandidate, cfg: dict, weights: dict | None = None,
                    ocr_grams: Counter | None = None) -> dict:
    n = min(len(scan_feats), len(m.features))
    if n:
        vis_raw = sum(visual_similarity(scan_feats[i], m.features[i]) for i in range(n)) / n
        lay_raw = sum(layout_similarity(scan_feats[i], m.features[i]) for i in range(n)) / n
        blocks = sum(text_block_position_similarity(scan_feats[i], m.features[i]) for i in range(n)) / n
        dims = scan_feats[0].aspect and m.features[0].aspect and \
            min(scan_feats[0].aspect, m.features[0].aspect) / max(scan_feats[0].aspect, m.features[0].aspect)
    else:
        vis_raw = lay_raw = blocks = dims = 0.0
    visual = _rescale(vis_raw, cfg.get("visual_floor", 0.55), cfg.get("visual_ceiling", 0.92))
    layout = _rescale(lay_raw, cfg.get("layout_floor", 0.55), cfg.get("layout_ceiling", 0.92))
    pages = min(scan_pages, m.page_count) / max(scan_pages, m.page_count) if scan_pages and m.page_count else 0.0
    has_text = bool(ocr_text and ocr_text.strip())
    text_raw = (text_similarity(ocr_text, m.ground_truth_text, m.gt_coverage, weights, ocr_grams, _grams(m))
                if has_text else None)
    text = (_rescale(text_raw, cfg.get("text_floor", 0.40), cfg.get("text_ceiling", 0.80))
            if text_raw is not None else None)

    w = {"text": cfg.get("w_text", 0.4), "visual": cfg.get("w_visual", 0.3),
         "layout": cfg.get("w_layout", 0.2), "page_count": cfg.get("w_page_count", 0.1)}
    signals = {"text": text, "visual": visual, "layout": layout, "page_count": pages}
    renorm = text is None and cfg.get("renormalize_when_text_missing", True)
    if text is None and not renorm:
        signals["text"] = 0.0
    active = {k: w[k] for k, v in signals.items() if v is not None}
    total_w = sum(active.values()) or 1.0
    score = sum(active[k] * signals[k] for k in active) / (total_w if renorm else 1.0)
    return {
        "master_id": m.master_id,
        "document_name": m.document_name,
        "score": round(score, 4),
        "signals": {k: (None if v is None else round(v, 4)) for k, v in signals.items()},
        "raw": {"text": None if text_raw is None else round(text_raw, 4), "visual": round(vis_raw, 4),
                "layout": round(lay_raw, 4), "text_block_position": round(blocks, 4),
                "page_dimensions": round(float(dims or 0.0), 4)},
        "text_signal_missing": text is None,
    }


_GRAM_CACHE: dict[tuple[str, int], Counter] = {}


def _grams(m: MasterCandidate) -> Counter:
    key = (m.master_id, hash(m.ground_truth_text))
    if key not in _GRAM_CACHE:
        _GRAM_CACHE[key] = trigrams(m.ground_truth_text)
    return _GRAM_CACHE[key]


def classify(score: float, cfg: dict) -> tuple[str, str]:
    if score >= cfg.get("matched_threshold", 0.90):
        return "MATCHED", "HIGH"
    if score >= cfg.get("review_threshold", 0.80):
        return "REVIEW_REQUIRED", "MEDIUM"
    return "UNMATCHED", "LOW"


def match_document(scan_id: str, scan_feats: list[PageFeatures], scan_pages: int, ocr_text: str | None,
                   masters: list[MasterCandidate], cfg: dict, use_text: bool = True) -> dict:
    """Rank all masters. ``use_text=False`` gives the visual+layout-only ablation."""
    text = ocr_text if use_text else None
    weights = rarity_weights([_grams(m) for m in masters], cfg.get("text_rarity_exponent", 1.5)) if text else None
    ocr_grams = trigrams(text) if text else None
    cands = [score_candidate(scan_feats, scan_pages, text, m, cfg, weights, ocr_grams) for m in masters]
    cands.sort(key=lambda c: c["score"], reverse=True)
    top = cands[0] if cands else None
    score = top["score"] if top else 0.0
    status, conf = classify(score, cfg)
    margin = round(score - cands[1]["score"], 4) if len(cands) > 1 else None
    return {
        "scan_id": scan_id,
        "matched_master_id": top["master_id"] if top and status != "UNMATCHED" else None,
        "best_candidate_id": top["master_id"] if top else None,
        "match_score": round(score, 4),
        "confidence_level": conf,
        "status": status,
        "margin_to_second": margin,
        "text_signal_used": bool(use_text and ocr_text and ocr_text.strip()),
        "weights": {k: cfg.get(k) for k in ("w_text", "w_visual", "w_layout", "w_page_count")},
        "candidate_documents": cands[: int(cfg.get("top_k_candidates", 5))],
    }

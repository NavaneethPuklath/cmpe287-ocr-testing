"""Synthetic master documents with *full-page* ground truth.

The public dataset only contains forms with field-level labels. The project also
needs handouts, bank letters, two-column magazines and Hindi/English sheets with
complete text ground truth, so we render them here with PyMuPDF (HTML layout with
HarfBuzz shaping, so Devanagari renders correctly). All names, numbers and
institutions are fictional.

Each document is a list of blocks laid out top-to-bottom (per column). The
ground-truth text is exactly the text we place, in reading order, and each
block's bounding box is recorded as layout metadata.
"""
from __future__ import annotations

import html
import io
import json
import random
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf
from PIL import Image

PAGE_W, PAGE_H = 612.0, 792.0     # US Letter, points
DPI = 150
MARGIN = 54.0
GAP = 10.0


@dataclass
class Block:
    kind: str                       # heading | para | kv | table | small
    text: str = ""
    rows: list[list[str]] = field(default_factory=list)   # for tables
    pairs: list[tuple[str, str, str]] = field(default_factory=list)  # (field_key, label, value) for kv
    column: int = 0                 # 0 = full width / left, 1 = right column


@dataclass
class DocSpec:
    master_id: str
    document_name: str
    document_type: str
    language: str
    script: str
    columns: int
    blocks: list[Block]
    font: str = "sans-serif"


# ----------------------------------------------------------------------------- content

FIRST = ["Avery", "Jordan", "Priya", "Marcus", "Elena", "Kenji", "Sofia", "Daniel", "Amara", "Ravi"]
LAST = ["Castillo", "Whitfield", "Raman", "Okafor", "Lindqvist", "Moreau", "Tanaka", "Brooks", "Sharma", "Novak"]
BANKS = ["Cedar Valley Savings Bank", "Harborline Federal Credit Union", "Granite Ridge Community Bank"]
CITIES = ["Fremont, CA 94538", "Riverton, OR 97301", "Lakewood, CO 80226"]

HANDOUT_TOPICS = [
    ("Software Testing Fundamentals", [
        "Testing shows the presence of defects, not their absence. A good test suite is designed to find failures early.",
        "Equivalence partitioning divides inputs into classes that the system should treat the same way.",
        "Boundary value analysis focuses on the edges of each partition, where off-by-one errors usually hide.",
        "Decision tables capture combinations of conditions and the action each combination should trigger.",
        "Regression tests are re-run after every change to confirm that existing behaviour still works.",
    ]),
    ("Evaluating Machine Learning Systems", [
        "A model is only as reliable as the data used to evaluate it. Hold-out data must never leak into training.",
        "Accuracy alone can hide poor performance on minority classes; report precision and recall as well.",
        "Data augmentation creates new test inputs by applying controlled transformations to existing samples.",
        "Robustness testing measures how quickly quality degrades as inputs move away from the training distribution.",
        "Every metric needs a threshold and an owner who decides what happens when the threshold is missed.",
    ]),
    ("Document Digitization Workshop", [
        "Scan documents at 300 DPI or higher when the text is small or the print quality is poor.",
        "Flatten the page and avoid shadows near the binding before scanning bound material.",
        "Optical character recognition converts the image of each glyph into machine readable text.",
        "Always compare a sample of recognised text against the original before trusting the output.",
        "Keep the original scan alongside the processed file so that results can be audited later.",
    ]),
]

MAG_ARTICLES = [
    ("The Quiet Return of Paper", [
        "For a decade, offices promised to abandon paper. Yet printers still hum in nearly every building, and filing cabinets remain stubbornly full.",
        "Archivists say the problem is not printing but retrieval. A scanned page that cannot be searched is little better than a photograph of a page.",
        "That is why recognition quality matters. When a statement balance or a policy number is misread, the error travels silently into every system downstream.",
        "Researchers now test recognition engines the way engineers test bridges: they apply stress, measure the damage, and publish the limits.",
        "Blur, skew, faded toner and shadows from a book spine are the usual suspects. Each one removes a little of the signal that software depends on.",
        "The most useful benchmarks pair every degraded page with a clean original, so that every error can be traced back to its cause.",
    ]),
    ("Libraries Turn Pages Into Data", [
        "In the reading room of a small county library, volunteers feed brittle newsletters into a flatbed scanner one page at a time.",
        "Each issue is photographed, cleaned and passed through recognition software before it joins the searchable archive.",
        "Two-column layouts are the hardest part. Software that reads straight across the page mixes sentences from neighbouring stories.",
        "Volunteers check a sample of every batch by hand, comparing recognised text with the printed original line by line.",
        "When the error rate rises above a fixed threshold, the batch is rescanned at a higher resolution with better lighting.",
        "The result is an archive that residents can search by name, date or street for the first time in its history.",
    ]),
    ("Testing Machines That Read", [
        "A recognition engine that scores well on clean pages may stumble on a photocopy of a photocopy.",
        "Quality teams therefore build test matrices: every document type crossed with every scanning condition they expect to see.",
        "Coverage reports show which cells of the matrix have been tested and which remain blind spots.",
        "Field-level checks matter most. A single wrong digit in an account number can outweigh a thousand correct words.",
        "Teams that publish their thresholds make it easy to see whether a new release has improved or regressed.",
        "The best test suites run automatically, so every change to the pipeline is measured before it reaches users.",
    ]),
]

HI_EN_NOTICES = [
    ("सार्वजनिक सूचना / Public Notice", [
        ("hi", "सभी खाताधारकों को सूचित किया जाता है कि शाखा का नया समय सुबह 10 बजे से शाम 4 बजे तक रहेगा।"),
        ("en", "All account holders are informed that the new branch hours are 10 AM to 4 PM."),
        ("hi", "कृपया अपने दस्तावेज़ों की प्रतियाँ साथ लाएँ और लाइन में प्रतीक्षा करें।"),
        ("en", "Please bring copies of your documents and wait in the queue."),
    ]),
    ("शुल्क रसीद / Fee Receipt", [
        ("hi", "यह रसीद विद्यालय शुल्क के भुगतान की पुष्टि करती है।"),
        ("en", "This receipt confirms payment of the school fee."),
        ("hi", "किसी भी प्रश्न के लिए कार्यालय से संपर्क करें।"),
        ("en", "For any questions please contact the office."),
    ]),
    ("प्रशिक्षण कार्यक्रम / Training Programme", [
        ("hi", "डिजिटल साक्षरता प्रशिक्षण कार्यक्रम अगले सोमवार से आरंभ होगा।"),
        ("en", "The digital literacy training programme will begin next Monday."),
        ("hi", "पंजीकरण निःशुल्क है और सीटें सीमित हैं।"),
        ("en", "Registration is free and seats are limited."),
    ]),
]


def _rng(seed_text: str) -> random.Random:
    return random.Random(seed_text)


def _date(r: random.Random) -> str:
    return f"{r.randint(1, 12):02d}/{r.randint(1, 28):02d}/2026"


def _money(r: random.Random, lo: int, hi: int) -> str:
    return f"${r.randint(lo, hi):,}.{r.randint(0, 99):02d}"


def handout(idx: int) -> DocSpec:
    r = _rng(f"handout-{idx}")
    title, points = HANDOUT_TOPICS[idx % len(HANDOUT_TOPICS)]
    instructor = f"Dr. {r.choice(FIRST)} {r.choice(LAST)}"
    blocks = [
        Block("heading", title),
        Block("kv", pairs=[("course", "Course", f"CMPE {r.randint(200, 299)}"),
                           ("session_date", "Date", _date(r)),
                           ("instructor", "Instructor", instructor),
                           ("room", "Room", f"ENG {r.randint(100, 499)}")]),
        Block("para", "Key ideas for this session:"),
    ]
    for i, p in enumerate(points, 1):
        blocks.append(Block("para", f"{i}. {p}"))
    blocks.append(Block("small", f"Reading: chapter {r.randint(2, 9)}. Quiz on {_date(r)}."))
    return DocSpec(f"SYN_HANDOUT_{idx + 1:03d}", f"Handout - {title}", "handout", "english", "Latin", 1, blocks)


def bank_letter(idx: int, override: dict | None = None) -> DocSpec:
    r = _rng(f"bank-{idx}")
    name = f"{r.choice(FIRST)} {r.choice(LAST)}"
    bank = BANKS[idx % len(BANKS)]
    acct = f"{r.randint(1000, 9999)}-{r.randint(1000, 9999)}-{r.randint(1000, 9999)}"
    opening = r.randint(1500, 9000)
    rows = [["Date", "Description", "Amount", "Balance"]]
    bal = float(opening)
    for _ in range(6):
        amt = round(r.uniform(-800, 1200), 2)
        bal = round(bal + amt, 2)
        desc = r.choice(["Payroll deposit", "Grocery market", "Utility payment", "ATM withdrawal",
                         "Transfer to savings", "Online retailer", "Interest credit"])
        rows.append([_date(r), desc, f"{amt:,.2f}", f"{bal:,.2f}"])
    vals = {"account_number": acct, "statement_date": _date(r), "closing_balance": f"${bal:,.2f}",
            "amount_due": _money(r, 25, 400)}
    vals.update(override or {})
    blocks = [
        Block("heading", bank),
        Block("small", f"1200 Market Street, {r.choice(CITIES)}"),
        Block("kv", pairs=[("customer_name", "Customer", name),
                           ("account_number", "Account Number", vals["account_number"]),
                           ("statement_date", "Statement Date", vals["statement_date"])]),
        Block("para", f"Dear {name},"),
        Block("para", "Thank you for banking with us. This letter summarises the activity on your checking "
                      "account for the period shown below. Please review each transaction carefully."),
        Block("table", rows=rows),
        Block("kv", pairs=[("closing_balance", "Closing Balance", vals["closing_balance"]),
                           ("amount_due", "Minimum Amount Due", vals["amount_due"])]),
        Block("para", "If you notice any transaction you do not recognise, contact customer service within "
                      "sixty days of the statement date."),
        Block("para", f"Sincerely,\nCustomer Accounts Team\n{bank}"),
    ]
    return DocSpec(f"SYN_BANK_{idx + 1:03d}", f"Bank letter - {bank}", "bank_statement", "english", "Latin", 1, blocks)


def magazine(idx: int) -> DocSpec:
    title, paras = MAG_ARTICLES[idx % len(MAG_ARTICLES)]
    r = _rng(f"mag-{idx}")
    author = f"{r.choice(FIRST)} {r.choice(LAST)}"
    blocks = [Block("heading", title),
              Block("kv", pairs=[("issue_date", "Issue", _date(r)), ("author", "By", author)])]
    half = (len(paras) + 1) // 2
    for i, p in enumerate(paras):
        blocks.append(Block("para", p, column=0 if i < half else 1))
    return DocSpec(f"SYN_MAGAZINE_{idx + 1:03d}", f"Magazine - {title}", "two_column_magazine", "english",
                   "Latin", 2, blocks, font="serif")


def form(idx: int) -> DocSpec:
    r = _rng(f"form-{idx}")
    name = f"{r.choice(FIRST)} {r.choice(LAST)}"
    titles = ["Membership Application Form", "Equipment Loan Request Form", "Scholarship Application Form"]
    title = titles[idx % len(titles)]
    blocks = [
        Block("heading", title),
        Block("small", "Please print clearly in block capitals. All fields are required."),
        Block("kv", pairs=[("applicant_name", "Applicant Name", name.upper()),
                           ("date_of_birth", "Date of Birth", f"{r.randint(1, 12):02d}/{r.randint(1, 28):02d}/{r.randint(1970, 2005)}"),
                           ("phone", "Phone", f"(555) {r.randint(200, 999)}-{r.randint(1000, 9999)}"),
                           ("email", "Email", f"{name.split()[0].lower()}.{r.randint(10, 99)}@example.org")]),
        Block("kv", pairs=[("address", "Address", f"{r.randint(10, 999)} Oak Avenue, {r.choice(CITIES)}"),
                           ("member_id", "Member ID", f"M-{r.randint(100000, 999999)}"),
                           ("application_date", "Application Date", _date(r)),
                           ("fee_amount", "Fee Amount", _money(r, 20, 250))]),
        Block("table", rows=[["Item", "Quantity", "Notes"],
                             ["Laptop", str(r.randint(1, 3)), "Returned within 14 days"],
                             ["Projector", str(r.randint(1, 2)), "Pickup at front desk"],
                             ["Camera kit", "1", "Requires deposit"]]),
        Block("para", "I certify that the information provided on this form is true and complete."),
        Block("kv", pairs=[("signature_date", "Signed On", _date(r))]),
    ]
    return DocSpec(f"SYN_FORM_{idx + 1:03d}", f"Form - {title}", "form", "english", "Latin", 1, blocks)


def hindi_english(idx: int) -> DocSpec:
    r = _rng(f"hien-{idx}")
    title, lines = HI_EN_NOTICES[idx % len(HI_EN_NOTICES)]
    blocks = [
        Block("heading", title),
        Block("kv", pairs=[("reference_number", "संदर्भ संख्या / Reference No.", f"REF/{r.randint(2026, 2026)}/{r.randint(1000, 9999)}"),
                           ("notice_date", "दिनांक / Date", f"{r.randint(1, 28):02d}/{r.randint(1, 12):02d}/2026"),
                           ("amount", "राशि / Amount", f"₹ {r.randint(500, 25000):,}.00")]),
    ]
    for _lang, text in lines:
        blocks.append(Block("para", text))
    blocks.append(Block("small", "शाखा प्रबंधक / Branch Manager"))
    return DocSpec(f"SYN_HIEN_{idx + 1:03d}", f"Hindi/English - {title}", "hindi_english", "hindi",
                   "Devanagari", 1, blocks)


GENERATORS = {"handout": handout, "bank_statement": bank_letter, "two_column_magazine": magazine,
              "form": form, "hindi_english": hindi_english}


# ----------------------------------------------------------------------------- rendering

CSS = """
* { font-family: %(font)s; color: #111; }
h1 { font-size: 20px; margin: 0; }
p { font-size: 11px; line-height: 1.35; margin: 0; }
p.small { font-size: 9px; color: #333; }
table { border-collapse: collapse; width: 100%%; }
td, th { border: 1px solid #555; font-size: 10px; padding: 3px; text-align: left; }
"""


def block_text(b: Block) -> str:
    if b.kind == "kv":
        return "\n".join(f"{label}: {value}" for _k, label, value in b.pairs)
    if b.kind == "table":
        return "\n".join(" ".join(row) for row in b.rows)
    return b.text


def block_html(b: Block) -> str:
    e = html.escape
    if b.kind == "heading":
        return f"<h1>{e(b.text)}</h1>"
    if b.kind == "kv":
        return "".join(f"<p><b>{e(label)}:</b> {e(value)}</p>" for _k, label, value in b.pairs)
    if b.kind == "table":
        head, *body = b.rows
        th = "".join(f"<th>{e(c)}</th>" for c in head)
        trs = "".join("<tr>" + "".join(f"<td>{e(c)}</td>" for c in row) + "</tr>" for row in body)
        return f"<table><tr>{th}</tr>{trs}</table>"
    cls = ' class="small"' if b.kind == "small" else ""
    return "".join(f"<p{cls}>{e(line)}</p>" for line in b.text.split("\n"))


def render(spec: DocSpec) -> tuple[bytes, Image.Image, dict]:
    """Render to (pdf_bytes, page_image, ground_truth dict)."""
    doc = pymupdf.open()
    page = doc.new_page(width=PAGE_W, height=PAGE_H)
    css = CSS % {"font": spec.font}
    scale = DPI / 72.0
    col_gap = 22.0
    full = (MARGIN, PAGE_W - MARGIN)
    col_w = (PAGE_W - 2 * MARGIN - col_gap) / 2
    cols = [(MARGIN, MARGIN + col_w), (MARGIN + col_w + col_gap, PAGE_W - MARGIN)]
    y_full = MARGIN
    y_cols = [None, None]
    layout_blocks = []
    order = 0
    for b in spec.blocks:
        two_col_body = spec.columns == 2 and b.kind == "para"
        if two_col_body:
            if y_cols[0] is None:
                y_cols = [y_full, y_full]
            x0, x1 = cols[b.column]
            y0 = y_cols[b.column]
        else:
            x0, x1 = full
            y0 = y_full if y_cols[0] is None else max(y_cols)
        rect = pymupdf.Rect(x0, y0, x1, PAGE_H - MARGIN)
        spare, _scale = page.insert_htmlbox(rect, block_html(b), css=css, scale_low=1)
        if spare < 0:
            raise RuntimeError(f"{spec.master_id}: content does not fit on one page")
        used = rect.height - spare
        y1 = y0 + used
        if two_col_body:
            y_cols[b.column] = y1 + GAP
        else:
            y_full = y1 + GAP
        layout_blocks.append({"order": order, "kind": b.kind, "column": b.column if two_col_body else -1,
                              "bbox_px": [round(x0 * scale, 1), round(y0 * scale, 1), round(x1 * scale, 1),
                                          round(y1 * scale, 1)],
                              "text": block_text(b)})
        order += 1
    pdf_bytes = doc.tobytes(deflate=True)
    pix = page.get_pixmap(dpi=DPI, colorspace=pymupdf.csRGB, alpha=False)
    img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    img.info["dpi"] = (DPI, DPI)
    doc.close()

    # reading order for two-column pages: full-width header blocks, then left column, then right column
    def reading_key(lb):
        return (0 if lb["column"] == -1 and lb["order"] < 2 else 1, max(lb["column"], 0), lb["order"])

    ordered = sorted(layout_blocks, key=reading_key)
    gt_text = "\n\n".join(lb["text"] for lb in ordered)
    fields = []
    for b, lb in zip(spec.blocks, layout_blocks):
        for key, _label, value in b.pairs:
            fields.append({"key": key, "value": value, "normalized_value": value, "bbox_px": lb["bbox_px"],
                           "scored": True, "comb": False})
    tables = [{"bbox_px": lb["bbox_px"], "rows": b.rows} for b, lb in zip(spec.blocks, layout_blocks) if b.kind == "table"]
    gt = {
        "master_id": spec.master_id, "document_name": spec.document_name, "document_type": spec.document_type,
        "language": spec.language, "script": spec.script, "source": "synthetic", "gt_coverage": "full_page",
        "page_count": 1, "ground_truth_text": gt_text, "fields": fields,
        "layout_metadata": {"image_size_px": [img.width, img.height], "dpi": DPI, "columns": spec.columns,
                            "blocks": [{**lb, "reading_order": i} for i, lb in enumerate(ordered)],
                            "tables": tables},
    }
    return pdf_bytes, img, gt


def write_master(spec: DocSpec, folder: Path) -> dict:
    pdf_bytes, img, gt = render(spec)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "master.pdf").write_bytes(pdf_bytes)
    buf = io.BytesIO()
    img.save(buf, format="PNG", dpi=(DPI, DPI))
    (folder / "clean.png").write_bytes(buf.getvalue())
    (folder / "ground_truth.json").write_text(json.dumps(gt, indent=2, ensure_ascii=False))
    return gt

// CMPE 287 OCR testing dashboard. No credentials live here: every call goes to the backend.
"use strict";
/* eslint-disable no-use-before-define */

const $ = (sel) => document.querySelector(sel);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const pct = (v) => (v === null || v === undefined ? "–" : (v * 100).toFixed(1) + "%");
const ms = (v) => (v === null || v === undefined ? "–" : Math.round(v).toLocaleString() + " ms");
const pill = (s) => s ? `<span class="pill ${esc(s)}">${esc(s)}</span>` : "–";

// Static snapshot mode (GitHub Pages, built by scripts/export_static_site.py): API responses were saved as
// JSON files under data/, so GET /api/x/y is read from data/x/y.json and only read-only tabs are shown.
const STATIC = document.documentElement.dataset.static === "1";
const STATIC_TABS = ["dashboard", "d3"];
function apiUrl(path) {
  if (!STATIC) return path;
  return "data" + path.replace(/^\/api/, "").replace(/[?#].*$/, "") + ".json";
}

async function api(path, opts = {}) {
  if (STATIC && opts.method && opts.method !== "GET") throw new Error("This is a read-only snapshot of the results.");
  const res = await fetch(apiUrl(path), opts);
  const ct = res.headers.get("content-type") || "";
  const body = ct.includes("json") ? await res.json() : await res.text();
  if (!res.ok) throw new Error((body && body.error) || (body && body.detail && JSON.stringify(body.detail)) || res.statusText);
  return body;
}

let HEALTH = null;

// ------------------------------------------------------------------ tabs
document.querySelectorAll("#tabs button").forEach((b) => b.addEventListener("click", () => showTab(b.dataset.tab)));
function showTab(name) {
  if (STATIC && !STATIC_TABS.includes(name)) return;      // other tabs need the live server
  document.querySelectorAll("#tabs button").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.id === "tab-" + name));
  const loaders = { dashboard: loadDashboard, d3: loadD3, doctests: loadDocTests, workspace: loadWorkspace, dataset: loadDataset, masters: loadMasters, results: loadResults, testcases: loadTestCases, coverage: loadCoverage };
  if (loaders[name]) loaders[name]();
}

// ------------------------------------------------------------------ health
async function loadHealth() {
  HEALTH = await api("/api/health");
  const badge = $("#mode-badge");
  if (HEALTH.ocr_mode === "ADOBE") { badge.textContent = "Adobe PDF Services"; badge.className = "badge adobe"; }
  else if (HEALTH.ocr_mode === "TESSERACT") { badge.textContent = "Tesseract OCR (local) · Adobe not configured"; badge.className = "badge adobe"; badge.title = HEALTH.tesseract || ""; }
  else { badge.textContent = "MOCK MODE – simulated OCR"; badge.className = "badge mock"; badge.title = "Adobe credentials not configured: " + HEALTH.missing_env_vars.join(", "); }
  $("#doc-type-select").innerHTML = Object.entries(HEALTH.document_types).map(([k, v]) => `<option value="${esc(k)}">${esc(v)}</option>`).join("");
  const condOpts = Object.entries(HEALTH.conditions).map(([k, v]) => `<option value="${esc(k)}">${esc(v)}</option>`).join("");
  $("#cond-select").insertAdjacentHTML("beforeend", condOpts);
  $("#ws-cond").insertAdjacentHTML("beforeend", condOpts);
  $("#ws-doc-type").innerHTML = $("#doc-type-select").innerHTML;
}

// ------------------------------------------------------------------ dataset
async function loadDataset() {
  const s = await api("/api/dataset/status");
  const cards = [
    ["Dataset status", s.manifest_present ? "prepared" : "not downloaded", true],
    ["Master documents", s.master_documents_prepared], ["Registered masters", s.masters_registered],
    ["Scanned documents", s.scanned_documents_prepared], ["Test cases", s.test_cases],
    ["Languages", s.languages_available.join(", ") || "–", true],
  ];
  $("#dataset-cards").innerHTML = cards.map(([k, v, small]) => `<div class="card"><div class="k">${esc(k)}</div><div class="v ${small ? "small" : ""}">${esc(v)}</div></div>`).join("");
  $("#conditions-list").innerHTML = s.conditions_available.map((c) => `<span class="chip">${esc(c)}</span>`).join("") || '<span class="hint">none yet</span>';
}

async function pollJob(jobId, el, onDone) {
  const j = await api("/api/jobs/" + jobId);
  el.textContent = `${j.kind}: ${j.status} ${j.progress ? Math.round(j.progress * 100) + "%" : ""} ${j.message || ""}`;
  el.classList.toggle("err", j.status === "failed");
  if (j.status === "running") setTimeout(() => pollJob(jobId, el, onDone), 1500);
  else if (onDone) onDone(j);
}

$("#download-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const fd = new FormData(e.target);
  fd.set("include_synthetic", e.target.include_synthetic.checked ? "true" : "false");
  try {
    const { job_id } = await api("/api/dataset/download", { method: "POST", body: fd });
    pollJob(job_id, $("#job-status"), loadDataset);
  } catch (err) { $("#job-status").textContent = err.message; $("#job-status").classList.add("err"); }
});
$("#register-btn").addEventListener("click", async () => {
  try { const r = await api("/api/dataset/register", { method: "POST" }); $("#job-status").textContent = `registered ${r.registered} new masters (${r.already_registered} existing), ${r.test_cases} test cases`; loadDataset(); }
  catch (err) { $("#job-status").textContent = err.message; }
});

// ------------------------------------------------------------------ masters
async function loadMasters() {
  const rows = await api("/api/masters");
  $("#masters-table").innerHTML = `<tr><th>Master ID</th><th>Name</th><th>Type</th><th>Language</th><th>Pages</th><th>GT</th><th>Fields</th><th>Source</th></tr>` +
    rows.map((m) => `<tr class="clickable" data-id="${esc(m.master_id)}"><td>${esc(m.master_id)}</td><td>${esc(m.document_name)}</td><td>${esc(m.document_type)}</td><td>${esc(m.language)}</td><td class="num">${esc(m.page_count)}</td><td>${esc(m.gt_coverage)}</td><td class="num">${esc(m.field_count)}</td><td>${esc(m.source)}</td></tr>`).join("");
  document.querySelectorAll("#masters-table tr.clickable").forEach((tr) => tr.addEventListener("click", () => showMaster(tr.dataset.id)));
  $("#expected-master").innerHTML = '<option value="">unknown</option>' + rows.map((m) => `<option value="${esc(m.master_id)}">${esc(m.master_id)}</option>`).join("");
}

async function showMaster(id) {
  const [m, scans] = await Promise.all([api("/api/masters/" + encodeURIComponent(id)), api(`/api/masters/${encodeURIComponent(id)}/scans`)]);
  const fields = (m.expected_fields || []).slice(0, 30).map((f) => `<tr><td>${esc(f.key)}</td><td>${esc(f.value)}</td></tr>`).join("");
  $("#master-detail").innerHTML = `<h3>${esc(m.master_id)}</h3>
    <p>${esc(m.document_name)} · ${esc(m.document_type)} · ${esc(m.language)} (${esc(m.script)}) · ${esc(m.page_count)} page(s) · created ${esc(m.created_at)}</p>
    <img src="/api/masters/${encodeURIComponent(id)}/image" alt="master page">
    <h3>Expected fields</h3><div class="table-wrap"><table><tr><th>Key</th><th>Value</th></tr>${fields || '<tr><td colspan="2">none</td></tr>'}</table></div>
    <h3>Ground truth (${esc(m.gt_coverage)})</h3><pre class="diff">${esc((m.ground_truth_text || "").slice(0, 3000))}</pre>
    <h3>Associated scans (${scans.length})</h3><div class="table-wrap"><table><tr><th>Scan</th><th>File</th><th>Condition</th><th>Match</th><th>Status</th></tr>
    ${scans.map((s) => `<tr><td>${esc(s.scan_id)}</td><td>${esc(s.original_filename)}</td><td>${esc(s.source_condition)}</td><td>${pct(s.match_score)}</td><td>${pill(s.status)}</td></tr>`).join("")}</table></div>`;
}

$("#master-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const fd = new FormData(e.target);
  if (!fd.get("ground_truth_file") || !fd.get("ground_truth_file").name) fd.delete("ground_truth_file");
  try { const m = await api("/api/masters", { method: "POST", body: fd }); $("#master-msg").textContent = "Registered " + m.master_id; $("#master-msg").classList.remove("err"); e.target.reset(); loadMasters(); }
  catch (err) { $("#master-msg").textContent = err.message; $("#master-msg").classList.add("err"); }
});

// ------------------------------------------------------------------ scan testing
$("#scan-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const btn = e.target.querySelector("button"); btn.disabled = true;
  const st = $("#scan-status"); st.classList.remove("err");
  st.textContent = "Uploading, converting to PDF, running OCR, matching, comparing…";
  try {
    const r = await api("/api/test/upload-and-run", { method: "POST", body: new FormData(e.target) });
    st.textContent = "Done.";
    $("#scan-result").innerHTML = resultPanel(r);
    $("#scan-result").querySelector("[data-compare]")?.addEventListener("click", () => openComparison(r.result_id));
  } catch (err) { st.textContent = err.message; st.classList.add("err"); }
  btn.disabled = false;
});

function resultPanel(r) {
  const mock = r.ocr_mode === "MOCK_MODE" ? '<span class="pill mockflag">MOCK_MODE</span>' : "";
  const metric = (k, v) => `<div class="card"><div class="k">${esc(k)}</div><div class="v small">${v}</div></div>`;
  return `<div class="result-panel">
    <div class="result-head"><span class="big">${pill(r.status)}</span> ${mock}
      <span>${esc(r.decision_rule)} – ${esc(r.decision_reason)}</span></div>
    <div class="cards">
      ${metric("Matched master", esc(r.matched_master_id || "none") + "<br><small>" + pill(r.match_status) + "</small>")}
      ${metric("Match confidence", pct(r.match_score) + " (" + esc(r.confidence_level) + ")")}
      ${metric("OCR accuracy (char)", pct(r.character_accuracy))}
      ${metric("Character error rate", pct(r.character_error_rate))}
      ${metric("Word error rate", pct(r.word_error_rate))}
      ${metric("Field accuracy", pct(r.field_accuracy))}
      ${metric("Missing / incorrect / extra words", `${r.missing_words ?? "–"} / ${r.incorrect_words ?? "–"} / ${r.extra_words ?? "–"}`)}
      ${metric("Reading order", pct(r.reading_order_accuracy))}
      ${metric("Processing time", ms(r.processing_time_ms) + "<br><small>OCR " + ms(r.ocr_time_ms) + "</small>")}
      ${metric("Detected condition", esc(r.detected_condition))}
    </div>
    ${r.important_fields_failed && r.important_fields_failed.length ? `<p class="status-line err">Important fields wrong: ${esc(r.important_fields_failed.join(", "))}</p>` : ""}
    ${r.ocr_error ? `<p class="status-line err">${esc(r.ocr_error)}</p>` : ""}
    <button data-compare class="secondary">Open comparison view</button></div>`;
}

// ------------------------------------------------------------------ results
async function loadResults() {
  const rows = await api("/api/results?limit=500");
  $("#results-table").innerHTML = `<tr><th>Result</th><th>Test</th><th>Status</th><th>Mode</th><th>Condition</th><th>Detected</th><th>Matched master</th><th>Match</th><th>Char acc</th><th>CER</th><th>WER</th><th>Field acc</th><th>Miss</th><th>Wrong</th><th>Time</th></tr>` +
    rows.map((r) => `<tr class="clickable" data-id="${esc(r.result_id)}"><td>${esc(r.result_id)}</td><td>${esc((r.test_id || "").replace("TC__", ""))}</td><td>${pill(r.status)}</td><td>${r.ocr_mode === "MOCK_MODE" ? '<span class="pill mockflag">MOCK</span>' : esc(r.ocr_mode)}</td><td>${esc(r.condition)}</td><td>${esc(r.detected_condition)}</td><td>${esc(r.matched_master_id || "–")}</td><td class="num">${pct(r.match_score)}</td><td class="num">${pct(r.character_accuracy)}</td><td class="num">${pct(r.character_error_rate)}</td><td class="num">${pct(r.word_error_rate)}</td><td class="num">${pct(r.field_accuracy)}</td><td class="num">${esc(r.missing_words ?? "–")}</td><td class="num">${esc(r.incorrect_words ?? "–")}</td><td class="num">${ms(r.processing_time_ms)}</td></tr>`).join("");
  document.querySelectorAll("#results-table tr.clickable").forEach((tr) => tr.addEventListener("click", () => openComparison(tr.dataset.id)));
}
$("#refresh-results").addEventListener("click", loadResults);

// ------------------------------------------------------------------ comparison
async function openComparison(resultId) {
  showTab("comparison");
  const c = await api(`/api/results/${encodeURIComponent(resultId)}/comparison`);
  const diff = c.diff.map((d) => {
    if (d.op === "equal") return esc(d.gt) + " ";
    if (d.op === "delete") return `<del title="missing in OCR">${esc(d.gt)}</del> `;
    if (d.op === "insert") return `<ins title="extra in OCR">${esc(d.ocr)}</ins> `;
    return `<span class="rep-gt" title="ground truth">${esc(d.gt)}</span>→<span class="rep-ocr" title="OCR">${esc(d.ocr)}</span> `;
  }).join("");
  const fields = (c.fields || []).map((f) => `<tr><td>${esc(f.key)}${f.important ? " ★" : ""}</td><td>${esc(f.expected)}</td><td>${esc(f.found)}</td><td class="num">${pct(f.cer)}</td><td>${f.exact_match ? pill("PASS") : pill("FAIL")}</td></tr>`).join("");
  const s = c.summary || {};
  $("#comparison").innerHTML = `
    <div class="result-head"><span class="big">${pill(s.status)}</span> ${c.ocr_mode === "MOCK_MODE" ? '<span class="pill mockflag">MOCK_MODE – OCR text is simulated</span>' : ""}
      <span>${esc(resultId)} · master ${esc(c.master_id || "none")} · ${esc(s.decision_reason)}</span></div>
    <div class="compare">
      <div><h3>Master document</h3>${c.master_image ? `<img src="${esc(c.master_image)}" alt="master">` : '<p class="hint">no master</p>'}</div>
      <div><h3>Scanned document</h3><img src="${esc(c.scan_image)}" alt="scan"></div>
      <div><h3>${c.ocr_mode === "MOCK_MODE" ? "OCR text (mock)" : "Adobe OCR text"}</h3><pre>${esc(c.ocr_text)}</pre></div>
      <div><h3>Ground-truth text <small>(${esc(c.gt_coverage)})</small></h3><pre>${esc(c.ground_truth_text)}</pre></div>
    </div>
    <h3>Highlighted OCR differences <span class="legend"><del>missing</del> <ins>extra</ins> <span class="rep-gt">expected</span>→<span class="rep-ocr">read</span> (normalised words)</span></h3>
    <div class="diff">${diff}</div>
    <h3>Field-level validation (★ = important field)</h3>
    <div class="table-wrap"><table><tr><th>Field</th><th>Expected</th><th>Found in OCR</th><th>CER</th><th>Exact</th></tr>${fields || '<tr><td colspan="5">no fields</td></tr>'}</table></div>`;
}

// ------------------------------------------------------------------ test cases + coverage of the analysed document
// Both tabs are built from the analysed document's report (/api/doctests/<run_id>): its test plan (46 checks
// generated from the master page) and every page's results. The newest analysed document is the default.
const DOC = { runs: [], picked: null, report: null, userPicked: false };   // follow the newest unless the user picks one

async function docRuns() {
  DOC.runs = (await api("/api/doctests")).filter((r) => r.status === "done").reverse();     // newest first
  return DOC.runs;
}
function runLabel(r) {
  return `${r.document_name} · ${r.filename} · ${r.page_count} pages · ${r.ocr_engine || "tesseract"} · ${String(r.created_at || "").slice(0, 16).replace("T", " ")}`;
}
async function docReport(selectId) {
  const runs = await docRuns(), sel = $(selectId);
  if (!runs.length) { sel.innerHTML = ""; return null; }
  if (!DOC.userPicked || !runs.some((r) => r.run_id === DOC.picked)) { DOC.picked = runs[0].run_id; DOC.userPicked = false; }
  sel.innerHTML = runs.map((r, i) => `<option value="${esc(r.run_id)}" ${r.run_id === DOC.picked ? "selected" : ""}>${i === 0 ? "★ newest: " : ""}${esc(runLabel(r))}</option>`).join("");
  sel.onchange = () => { DOC.picked = sel.value; DOC.userPicked = sel.selectedIndex > 0; DOC.report = null; (selectId === "#tc-run" ? loadTestCases : loadCoverage)(); };
  if (!DOC.report || DOC.report.run_id !== DOC.picked) DOC.report = (await api("/api/doctests/" + encodeURIComponent(DOC.picked))).report;
  return DOC.report;
}
function docHead(R) {
  return `<div class="banner info"><b>${esc(R.document_name)}</b> · ${esc(R.filename)} · ${R.page_count} pages · master page <b>${R.master_page}</b> · ${esc(R.engine || R.ocr_engine)} ·
    <a href="#doctests/${esc(R.run_id)}">open the full report</a></div>`;
}
const NO_DOC = `<div class="banner warn">No analysed document yet. Go to <b>Analyse document</b>, upload a file, pick the master page and scan it.</div>`;

function tcRows(R) {
  const plan = Object.fromEntries((R.plan || []).map((p) => [p.id, p]));
  const rows = [];
  for (const p of R.pages) for (const c of p.cases) {
    rows.push({ test_id: `${R.run_id}-P${String(p.page).padStart(2, "0")}-${c.id}`, page: p.page, role: p.role, check: c.id,
      category: c.category, name: c.name, rule: (plan[c.id] || {}).rule || "", expected: c.expected, actual: c.actual,
      status: c.status, detail: c.detail || "", condition: p.context.detected_condition, rotation: p.context.rotation_applied, page_verdict: p.status });
  }
  return rows;
}

async function loadTestCases() {
  const R = await docReport("#tc-run");
  if (!R) { $("#tc-head").innerHTML = NO_DOC; $("#tc-cards").innerHTML = $("#tc-table").innerHTML = ""; return; }
  const rows = tcRows(R), s = R.summary, cc = s.case_counts;
  $("#tc-head").innerHTML = docHead(R);
  const card = (k, v, sub) => `<div class="card"><div class="k">${esc(k)}</div><div class="v">${v}</div>${sub ? `<div class="hint">${sub}</div>` : ""}</div>`;
  $("#tc-cards").innerHTML = [
    card("Test cases generated", rows.length.toLocaleString(), `${R.page_count} pages × ${(R.plan || []).length} checks`),
    card("Applicable", s.cases_applicable.toLocaleString(), `${cc["N/A"]} N/A (element not on the master)`),
    card("Passed", `<span style="color:var(--pass)">${cc.PASS}</span>`, pct(s.cases_applicable ? cc.PASS / s.cases_applicable : null) + " of applicable"),
    card("Warnings", `<span style="color:var(--warn)">${cc.WARNING}</span>`), card("Failed", `<span style="color:var(--fail)">${cc.FAIL}</span>`),
    card("Master char accuracy", pct(s.master_char_accuracy)), card("Avg other pages", pct(s.avg_char_accuracy_test_pages), "character accuracy"),
  ].join("");
  const keepPage = $("#tc-page").value, keepCat = $("#tc-cat").value;
  $("#tc-page").innerHTML = `<option value="">all</option>` + R.pages.map((p) => `<option value="${p.page}" ${String(p.page) === keepPage ? "selected" : ""}>page ${p.page}${p.role === "master" ? " (master)" : ""}</option>`).join("");
  $("#tc-cat").innerHTML = `<option value="">all</option>` + [...new Set(rows.map((r) => r.category))].map((c) => `<option ${c === keepCat ? "selected" : ""}>${esc(c)}</option>`).join("");
  DOC.rows = rows;
  ["#tc-page", "#tc-cat", "#tc-status", "#tc-q"].forEach((id) => { $(id).oninput = renderTcTable; });
  renderTcTable();
}
function renderTcTable() {
  const pg = $("#tc-page").value, cat = $("#tc-cat").value, st = $("#tc-status").value, q = $("#tc-q").value.trim().toLowerCase();
  const rows = (DOC.rows || []).filter((r) => (!pg || String(r.page) === pg) && (!cat || r.category === cat) && (!st || r.status === st) &&
    (!q || `${r.test_id} ${r.name} ${r.expected} ${r.actual} ${r.detail}`.toLowerCase().includes(q)));
  $("#tc-count").textContent = `${rows.length.toLocaleString()} of ${(DOC.rows || []).length.toLocaleString()} test cases`;
  const shown = rows.slice(0, 1500);
  $("#tc-table").innerHTML = `<tr><th>Test case</th><th>Page</th><th>Check</th><th>Category</th><th>Rule</th><th>Expected input (from master)</th><th>Actual</th><th>Result</th><th>Page condition</th></tr>` +
    shown.map((r) => `<tr class="clickable" data-page="${r.page}"><td>${esc(r.test_id.split("-").slice(1).join("-"))}</td><td class="num">${r.page}${r.role === "master" ? " (M)" : ""}</td>
      <td><b>${esc(r.check)}</b> ${esc(r.name)}</td><td>${esc(r.category)}</td><td class="wrap">${esc(r.rule)}</td>
      <td class="wrap">${esc(r.expected)}</td><td class="wrap">${esc(r.actual)}${r.detail ? `<div class="hint">${esc(r.detail)}</div>` : ""}</td>
      <td>${pill(r.status === "N/A" ? "NA" : r.status).replace(">NA<", ">N/A<")}</td><td>${esc(r.condition)}${r.rotation ? ` · rotated ${r.rotation}°` : ""}</td></tr>`).join("") +
    (rows.length > shown.length ? `<tr><td colspan="9" class="hint">showing the first ${shown.length}; filter to see the rest or download the CSV</td></tr>` : "");
  document.querySelectorAll("#tc-table tr[data-page]").forEach((tr) => tr.addEventListener("click", () => { showTab("doctests"); selectDoc(DOC.picked, Number(tr.dataset.page)); }));
}
$("#tc-csv").addEventListener("click", () => {
  const rows = DOC.rows || []; if (!rows.length) return;
  const cols = ["test_id", "page", "role", "check", "category", "name", "rule", "expected", "actual", "status", "detail", "condition", "rotation", "page_verdict"];
  const q = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
  const csv = [cols.join(",")].concat(rows.map((r) => cols.map((c) => q(r[c])).join(","))).join("\n");
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([csv], { type: "text/csv" }));
  a.download = `test_cases_${DOC.report.filename.replace(/\.[^.]+$/, "")}_${DOC.picked}.csv`;
  a.click(); URL.revokeObjectURL(a.href);
});

// ------------------------------------------------------------------ coverage + SVG charts
function barChart(title, data, { percent = true } = {}) {
  const entries = Object.entries(data).filter(([, v]) => v !== null && v !== undefined);
  const W = 420, H = 210, pad = 36, bw = Math.max(8, (W - pad - 10) / Math.max(1, entries.length) - 6);
  const max = percent ? 1 : Math.max(1, ...entries.map(([, v]) => v));
  const bars = entries.map(([k, v], i) => {
    const x = pad + i * (bw + 6), h = (v / max) * (H - 70), y = H - 50 - h;
    const label = percent ? Math.round(v * 100) + "%" : Math.round(v);
    return `<rect x="${x}" y="${y}" width="${bw}" height="${h}" fill="#3b6ea5"></rect>
      <text x="${x + bw / 2}" y="${y - 3}" text-anchor="middle">${esc(label)}</text>
      <text transform="translate(${x + bw / 2},${H - 44}) rotate(40)" text-anchor="start">${esc(k)}</text>`;
  }).join("");
  return `<div class="chart"><h4>${esc(title)}</h4><svg viewBox="0 0 ${W} ${H + 20}" width="100%"><line x1="${pad - 4}" y1="${H - 50}" x2="${W}" y2="${H - 50}" stroke="#ccc"></line>${bars}</svg></div>`;
}
function pick(obj, key) { return Object.fromEntries(Object.entries(obj).map(([k, v]) => [k, v[key]])); }

async function loadCoverage() {
  const R = await docReport("#cov-run");
  const ids = ["#cov-cards", "#cov-charts", "#cov-cats", "#cov-rules", "#cov-matrix", "#cov-contexts"];
  if (!R) { $("#cov-head").innerHTML = NO_DOC; ids.forEach((i) => { $(i).innerHTML = ""; }); return; }
  const dash = await api("/api/doctests/dashboard");
  const plan = R.plan || [], applicable = plan.filter((p) => p.applicable), s = R.summary;
  const cats = {};
  for (const p of R.pages) for (const c of p.cases) {
    const k = cats[c.category] = cats[c.category] || { PASS: 0, WARNING: 0, FAIL: 0, "N/A": 0, checks: new Set() };
    k[c.status] = (k[c.status] || 0) + 1; k.checks.add(c.id);
  }
  const rules = {};
  R.pages.forEach((p) => { const r = (p.decision || {}).rule || "?"; rules[r] = (rules[r] || 0) + 1; });
  const conds = {};
  R.pages.forEach((p) => { conds[p.context.detected_condition] = (conds[p.context.detected_condition] || 0) + 1; });
  const rotations = new Set(R.pages.map((p) => p.context.rotation_applied));
  const allRules = (dash.decision_table || []).filter((r) => r.rule !== "--");
  const card = (k, v, sub) => `<div class="card"><div class="k">${esc(k)}</div><div class="v">${v}</div>${sub ? `<div class="hint">${sub}</div>` : ""}</div>`;
  $("#cov-head").innerHTML = docHead(R);
  $("#cov-cards").innerHTML = [
    card("Checks in the test plan", plan.length, `${Object.keys(cats).length} categories`),
    card("Checks applicable", `${applicable.length} / ${plan.length}`, pct(applicable.length / Math.max(1, plan.length)) + " of the plan (element present on the master)"),
    card("Test cases run", s.cases_total.toLocaleString(), `${s.cases_applicable.toLocaleString()} applicable`),
    card("Pages", R.page_count, `master = page ${R.master_page}`),
    card("Capture conditions seen", Object.keys(conds).length, Object.keys(conds).join(", ")),
    card("Orientations seen", rotations.size, [...rotations].map((r) => r + "°").join(", ")),
    card("Decision rules fired", `${Object.keys(rules).length} / ${allRules.length}`, Object.keys(rules).sort().join(", ")),
  ].join("");
  const PM = [["flex_character_accuracy", "FCA"], ["string_segment_accuracy", "SSA"], ["ordered_string_segment_accuracy", "OSSA"],
    ["text_line_accuracy", "TLA"], ["alphabet_accuracy", "Letters"], ["digit_accuracy", "Digits"], ["special_character_accuracy", "Special"]];
  const pmAvg = Object.fromEntries(PM.map(([k, label]) => { const v = R.pages.map((p) => p.metrics[k]).filter((x) => x !== null && x !== undefined);
    return [label, v.length ? v.reduce((a, b) => a + b, 0) / v.length : null]; }));
  $("#cov-charts").innerHTML = [
    ...(Object.values(pmAvg).some((v) => v !== null) ? [barChart("Accuracy metrics of Shu et al. 2024 (average of all pages)", pmAvg)] : []),
    barChart("Pass rate by category (applicable cases)", Object.fromEntries(Object.entries(cats).map(([k, v]) => [k.split(" ")[0], v.PASS / Math.max(1, v.PASS + v.WARNING + v.FAIL)]))),
    barChart("Character accuracy by page", Object.fromEntries(R.pages.map((p) => [`p${p.page}${p.role === "master" ? " (M)" : ""}`, p.metrics.character_accuracy]))),
    barChart("Pages by capture condition", conds, { percent: false }),
    barChart("Page verdicts", s.page_status, { percent: false }),
  ].join("");
  $("#cov-cats").innerHTML = `<tr><th>Category</th><th>Checks</th><th>PASS</th><th>WARN</th><th>FAIL</th><th>N/A</th><th></th></tr>` +
    Object.entries(cats).map(([k, v]) => `<tr><td>${esc(k)}</td><td class="num">${v.checks.size}</td><td class="num">${v.PASS}</td><td class="num">${v.WARNING}</td><td class="num">${v.FAIL}</td><td class="num">${v["N/A"]}</td><td>${stack(v)}</td></tr>`).join("");
  $("#cov-rules").innerHTML = `<tr><th>Rule</th><th>Condition</th><th>Result</th><th>Pages</th></tr>` +
    allRules.map((r) => `<tr style="${rules[r.rule] ? "" : "color:var(--muted)"}"><td>${esc(r.rule)}</td><td class="wrap">${esc(r.condition)}</td><td>${esc(r.result)}</td><td class="num">${rules[r.rule] || 0}</td></tr>`).join("");
  const sym = { PASS: "✓", WARNING: "!", FAIL: "✗", "N/A": "·" };
  const col = { PASS: "#e3f1e4", WARNING: "#fff4d6", FAIL: "#fbe0e0", "N/A": "#f3f4f6" };
  $("#cov-matrix").innerHTML = `<tr><th>Check</th><th>Applicable</th>${R.pages.map((p) => `<th>p${p.page}${p.role === "master" ? " M" : ""}</th>`).join("")}</tr>` +
    plan.map((c) => `<tr><td><b>${esc(c.id)}</b> ${esc(c.name)}</td><td>${c.applicable ? "yes" : '<span class="hint">N/A</span>'}</td>${R.pages.map((p) => {
      const x = p.cases.find((y) => y.id === c.id) || { status: "N/A" };
      return `<td title="${esc(x.actual || "")}" style="text-align:center;background:${col[x.status] || "#fff"}">${sym[x.status] || "?"}</td>`; }).join("")}</tr>`).join("");
  $("#cov-contexts").innerHTML = `<tr><th>Page</th><th>Role</th><th>Verdict</th><th>Rule</th><th>Condition</th><th>Rotation</th><th>Skew</th><th>Brightness</th><th>Contrast</th><th>Sharpness</th><th>Columns</th><th>Char acc.</th><th>Match</th><th>Time</th></tr>` +
    R.pages.map((p) => { const q = p.context.quality || {}, lay = p.context.layout || {}; return `<tr class="clickable" data-page="${p.page}"><td class="num">${p.page}</td><td>${esc(p.role)}</td><td>${pill(p.status)}</td><td>${esc((p.decision || {}).rule)}</td><td>${esc(p.context.detected_condition)}</td><td class="num">${p.context.rotation_applied}°</td><td class="num">${fmt(q.skew_deg)}</td><td class="num">${fmt(q.brightness)}</td><td class="num">${fmt(q.contrast)}</td><td class="num">${fmt(q.sharpness)}</td><td class="num">${esc(lay.columns ?? "")}</td><td class="num">${pct(p.metrics.character_accuracy)}</td><td class="num">${pct((p.match || {}).match_score)}</td><td class="num">${ms(p.context.processing_ms)}</td></tr>`; }).join("");
  document.querySelectorAll("#cov-contexts tr[data-page]").forEach((tr) => tr.addEventListener("click", () => { showTab("doctests"); selectDoc(DOC.picked, Number(tr.dataset.page)); }));
}

// a link can open a tab directly: #d3, #d3/documents, #doctests, #doctests/<run_id> (one document's report)
function openFromHash() {
  const [tab, sub] = location.hash.replace(/^#/, "").split("/");
  if (tab === "d3" && sub === "documents") D3.suite = sub;
  if (tab === "doctests" && sub && /^DOC_[A-F0-9]+$/.test(sub)) currentRun = sub;   // loadDocTests reselects it
  if (tab && document.getElementById("tab-" + tab)) { showTab(tab); return true; }
  return false;
}
window.addEventListener("hashchange", openFromHash);
async function setupStatic() {
  if (!STATIC) return;
  document.querySelectorAll("#tabs button").forEach((b) => { if (!STATIC_TABS.includes(b.dataset.tab)) b.remove(); });
  const meta = await api("/api/meta").catch(() => ({}));
  document.querySelector("main").insertAdjacentHTML("afterbegin",
    `<div class="banner info" style="margin-bottom:12px">Read-only snapshot of the test results${meta.generated ? `, generated ${esc(meta.generated)}` : ""}.
     Source: <a href="${esc(meta.repo || "#")}">${esc(meta.repo || "")}</a>. Uploads and new test runs need the app running locally.</div>`);
}
setupStatic().then(loadHealth).then(() => { if (!openFromHash()) loadDashboard(); }).catch((e) => { $("#mode-badge").textContent = "backend unreachable"; console.error(e); });

// ================================================================== UPLOAD & COMPARE
const wsForm = $("#ws-form");
let scopeTouched = false;
$("#ws-compare-form").scope.addEventListener("change", () => { scopeTouched = true; });
function syncRole() {
  const role = wsForm.role.value;
  wsForm.classList.toggle("is-test", role === "test");
  $("#ws-upload-btn").textContent = role === "test" ? "Upload as test document(s)" : "Upload as master document(s)";
}
wsForm.querySelectorAll("input[name=role]").forEach((r) => r.addEventListener("change", syncRole));
syncRole();

wsForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  const role = wsForm.role.value;
  const fd = new FormData();
  fd.append("role", role);
  for (const f of wsForm.files.files) fd.append("files", f);
  fd.append("language", wsForm.language.value);
  if (role === "master") {
    fd.append("document_type", wsForm.document_type.value);
    if (wsForm.document_name.value) fd.append("document_name", wsForm.document_name.value);
    if (wsForm.ground_truth_text.value.trim()) fd.append("ground_truth_text", wsForm.ground_truth_text.value);
    if (wsForm.ground_truth_file.files[0]) fd.append("ground_truth_file", wsForm.ground_truth_file.files[0]);
    fd.append("derive_gt_with_ocr", wsForm.derive_gt_with_ocr.checked ? "true" : "false");
  } else {
    if (wsForm.source_condition.value) fd.append("source_condition", wsForm.source_condition.value);
    if (wsForm.expected_master_id.value) fd.append("expected_master_id", wsForm.expected_master_id.value);
  }
  const msg = $("#ws-msg"); msg.classList.remove("err"); msg.textContent = "Uploading…";
  const btn = $("#ws-upload-btn"); btn.disabled = true;
  try {
    const r = await api("/api/workspace/upload", { method: "POST", body: fd });
    const warn = r.created.flatMap((c) => c.warnings || []);
    const parts = [`Uploaded ${r.created.length} ${role} document(s).`];
    if (r.errors.length) parts.push("Rejected: " + r.errors.map((x) => `${x.filename} (${x.error})`).join("; "));
    if (warn.length) parts.push([...new Set(warn)].join(" "));
    msg.textContent = parts.join(" ");
    msg.classList.toggle("err", r.errors.length > 0);
    wsForm.files.value = ""; wsForm.ground_truth_text.value = ""; wsForm.ground_truth_file.value = ""; wsForm.document_name.value = "";
    loadWorkspace();
  } catch (err) { msg.textContent = err.message; msg.classList.add("err"); }
  btn.disabled = false;
});

async function loadWorkspace() {
  const ws = await api("/api/workspace");
  $("#ws-master-count").textContent = `(${ws.masters.length} here · ${ws.registered_masters_total} registered in total)`;
  $("#ws-test-count").textContent = `(${ws.tests.length}, ${ws.tests.filter((t) => !t.compared).length} not compared)`;
  const gtLabel = { provided: "provided", pdf_text_layer: "from PDF text", adobe_ocr_unverified: "Adobe OCR (unverified)", none: "none", dataset: "dataset", synthetic: "synthetic" };
  $("#ws-masters").innerHTML = `<tr><th>Master</th><th>File</th><th>Type</th><th>Lang</th><th>Ground truth</th><th></th></tr>` +
    (ws.masters.map((m) => `<tr><td title="${esc(m.master_id)}">${esc(m.document_name)}<br><small class="hint">${esc(m.master_id)}</small></td><td>${esc(m.filename)}</td><td>${esc(m.document_type)}</td><td>${esc(m.language)}</td>
      <td>${m.gt_source === "none" ? '<span class="pill FAIL">none</span>' : esc(gtLabel[m.gt_source] || m.gt_source) + ` <small class="hint">${esc(m.gt_words)} words</small>`}</td>
      <td><button class="danger" data-remove="${esc(m.item_id)}" title="remove from list">×</button></td></tr>`).join("") || '<tr><td colspan="6" class="hint">No master documents uploaded yet.</td></tr>');
  $("#ws-tests").innerHTML = `<tr><th>Test document</th><th>Type</th><th>Lang</th><th>Status</th><th>Matched master</th><th>Match</th><th>Accuracy</th><th></th></tr>` +
    (ws.tests.map((t) => { const r = t.result; return `<tr ${r ? `class="clickable" data-result="${esc(r.result_id)}"` : ""}><td>${esc(t.filename)}</td><td>${esc(t.file_type)}</td><td>${esc(t.language)}</td>
      <td>${r ? pill(r.status) : '<span class="pill NOT_RUN">NOT COMPARED</span>'}</td><td>${esc(r ? r.matched_master_id || "–" : "")}</td><td class="num">${r ? pct(r.match_score) : ""}</td><td class="num">${r ? pct(r.character_accuracy) : ""}</td>
      <td><button class="danger" data-remove="${esc(t.item_id)}" title="remove from list">×</button></td></tr>`; }).join("") || '<tr><td colspan="8" class="hint">No test documents uploaded yet.</td></tr>');
  document.querySelectorAll("[data-remove]").forEach((b) => b.addEventListener("click", async (ev) => {
    ev.stopPropagation();
    await api("/api/workspace/" + encodeURIComponent(b.dataset.remove), { method: "DELETE" });
    loadWorkspace();
  }));
  document.querySelectorAll("#ws-tests tr[data-result]").forEach((tr) => tr.addEventListener("click", () => showReport(tr.dataset.result)));
  // expected-master dropdown: workspace masters first, then everything registered
  const all = await api("/api/masters");
  const here = new Set(ws.masters.map((m) => m.master_id));
  const opt = (m) => `<option value="${esc(m.master_id)}">${esc(m.master_id)} – ${esc(m.document_name)}</option>`;
  $("#ws-expected").innerHTML = '<option value="">let the system find it</option>' +
    (here.size ? `<optgroup label="Uploaded here">${all.filter((m) => here.has(m.master_id)).map(opt).join("")}</optgroup>` : "") +
    `<optgroup label="All registered">${all.filter((m) => !here.has(m.master_id)).map(opt).join("")}</optgroup>`;
  // default scope: only the masters uploaded here, once there are any (unless the user picked one)
  if (!scopeTouched) $("#ws-compare-form").scope.value = here.size ? "workspace" : "all";
  renderResultsTable(ws.tests.filter((t) => t.result));
}

function renderResultsTable(tests) {
  $("#ws-results").innerHTML = tests.length ? `<tr><th>Test document</th><th>Verdict</th><th>Rule</th><th>Matched master</th><th>Match score</th><th>Match status</th><th>Char accuracy</th><th>Word accuracy</th><th>CER</th><th>WER</th><th>Field accuracy</th><th>Missing / wrong / extra</th><th>Detected condition</th><th>Time</th></tr>` +
    tests.map((t) => { const r = t.result; return `<tr class="clickable" data-result="${esc(r.result_id)}"><td><button class="link">${esc(t.filename)}</button></td><td>${pill(r.status)}${r.ocr_mode === "MOCK_MODE" ? ' <span class="pill mockflag">MOCK</span>' : ""}</td><td>${esc(r.decision_rule)}</td>
      <td>${esc(r.matched_master_id || "–")}</td><td class="num">${pct(r.match_score)}</td><td>${pill(r.match_status)}</td><td class="num">${pct(r.character_accuracy)}</td><td class="num">${pct(r.word_accuracy)}</td>
      <td class="num">${pct(r.character_error_rate)}</td><td class="num">${pct(r.word_error_rate)}</td><td class="num">${pct(r.field_accuracy)}</td>
      <td class="num">${esc(r.missing_words ?? "–")} / ${esc(r.incorrect_words ?? "–")} / ${esc(r.extra_words ?? "–")}</td><td>${esc(r.detected_condition)}</td><td class="num">${ms(r.processing_time_ms)}</td></tr>`; }).join("")
    : '<tr><td class="hint">Nothing compared yet. Upload masters and test documents, then press "Compare all".</td></tr>';
  document.querySelectorAll("#ws-results tr[data-result]").forEach((tr) => tr.addEventListener("click", () => showReport(tr.dataset.result)));
}

$("#ws-compare-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const fd = new FormData(e.target);
  if (!e.target.recompare.checked) fd.delete("recompare");
  const st = $("#ws-compare-status"); st.classList.remove("err");
  try {
    const { job_id, pending } = await api("/api/workspace/compare", { method: "POST", body: fd });
    st.textContent = `Comparing ${pending} test document(s)…`;
    const tick = async () => {
      const j = await api("/api/jobs/" + job_id);
      st.textContent = `${j.status === "running" ? "Comparing" : j.status}: ${j.message || ""}`;
      st.classList.toggle("err", j.status === "failed");
      if (j.status === "running") { setTimeout(tick, 1000); return; }
      await loadWorkspace();
      const first = document.querySelector("#ws-results tr[data-result]");
      if (first && j.status === "done") showReport(first.dataset.result);
    };
    tick();
  } catch (err) { st.textContent = err.message; st.classList.add("err"); }
});

// ------------------------------------------------------------------ full report
const fmt = (v) => (v === null || v === undefined || v === "" ? "–" : typeof v === "number" ? (Number.isInteger(v) ? v.toLocaleString() : v.toFixed(4)) : Array.isArray(v) ? (v.length ? v.join(", ") : "–") : typeof v === "object" ? JSON.stringify(v) : String(v));
const kv = (obj, labels) => `<dl class="kv">${Object.entries(labels).map(([k, label]) => `<dt>${esc(label)}</dt><dd>${esc(fmt(obj ? obj[k] : null))}</dd>`).join("")}</dl>`;
const bar = (v) => v === null || v === undefined ? "–" : `<div class="bar" title="${pct(v)}"><span style="width:${Math.max(0, Math.min(1, v)) * 100}%"></span></div>`;

async function showReport(resultId) {
  document.querySelectorAll("#ws-results tr, #ws-tests tr").forEach((tr) => tr.classList.toggle("selected", tr.dataset.result === resultId));
  const d = await api(`/api/results/${encodeURIComponent(resultId)}/details`);
  const v = d.verdict, a = d.accuracy, im = d.input_model, mc = d.matching_context, c = d.comparison;
  const mock = v.ocr_mode === "MOCK_MODE";
  const metricCard = (k, val) => `<div class="card"><div class="k">${esc(k)}</div><div class="v small">${val}</div></div>`;
  const diff = (c.diff || []).map((x) => x.op === "equal" ? esc(x.gt) + " " : x.op === "delete" ? `<del>${esc(x.gt)}</del> ` : x.op === "insert" ? `<ins>${esc(x.ocr)}</ins> ` : `<span class="rep-gt">${esc(x.gt)}</span>→<span class="rep-ocr">${esc(x.ocr)}</span> `).join("");
  const w = im.configuration.matching_weights;
  const cands = (mc.candidates || []).map((cd, i) => `<tr class="${i === 0 ? "best" : ""}"><td class="${i === 0 ? "best" : ""}">${esc(cd.master_id)}<br><small class="hint">${esc(cd.document_name || "")}</small></td>
    <td class="num">${pct(cd.score)}</td><td>${bar(cd.score)}</td>
    <td class="num">${cd.signals.text === null ? "not used" : pct(cd.signals.text)}<br><small class="hint">raw ${fmt(cd.raw.text)}</small></td>
    <td class="num">${pct(cd.signals.visual)}<br><small class="hint">raw ${fmt(cd.raw.visual)}</small></td>
    <td class="num">${pct(cd.signals.layout)}<br><small class="hint">raw ${fmt(cd.raw.layout)}</small></td>
    <td class="num">${fmt(cd.raw.text_block_position)}</td><td class="num">${fmt(cd.raw.page_dimensions)}</td><td class="num">${pct(cd.signals.page_count)}</td></tr>`).join("");
  const fields = (d.fields || []).map((f) => `<tr><td>${esc(f.key)}${f.important ? " ★" : ""}</td><td>${esc(f.expected)}</td><td>${esc(f.found)}</td><td class="num">${pct(f.cer)}</td><td>${esc(f.match_rule || "")}</td><td>${f.exact_match ? pill("PASS") : pill("FAIL")}</td></tr>`).join("");
  const q = im.image_quality || {};
  const banners = [];
  if (mock) banners.push(`<div class="banner warn"><b>MOCK_MODE.</b> OCR text was simulated, not produced by Adobe${im.ocr.mock_transcript_source === "visual_match" ? `, using the ground truth of the master chosen by the visual-only match (${esc(mc.best_candidate_id)}). Text was therefore <b>not</b> used for matching` : ""}. Add Adobe credentials for real OCR accuracy.</div>`);
  if (a.not_computed_reason) banners.push(`<div class="banner info">OCR accuracy not computed: ${esc(a.not_computed_reason)}</div>`);
  (im.ocr.warnings || []).filter((x) => !x.startsWith("MOCK_MODE")).forEach((x) => banners.push(`<div class="banner warn">${esc(x)}</div>`));

  $("#ws-report").innerHTML = `<div class="report">
    <section>
      <div class="result-head"><span class="big">${pill(v.status)}</span>${mock ? ' <span class="pill mockflag">MOCK_MODE</span>' : ""}
        <span><b>${esc(im.test_document.filename)}</b> → ${esc(mc.matched_master_id || "no master accepted")} · rule ${esc(v.rule)}: ${esc(v.reason)}</span></div>
      ${banners.join("")}
    </section>

    <section><h3>Accuracy</h3>
      <div class="cards">
        ${metricCard("Character accuracy", pct(a.character_accuracy))}${metricCard("Word accuracy", pct(a.word_accuracy))}
        ${metricCard("Character error rate (CER)", pct(a.character_error_rate))}${metricCard("Word error rate (WER)", pct(a.word_error_rate))}
        ${metricCard("Missing words", fmt(a.missing_words))}${metricCard("Incorrect words", fmt(a.incorrect_words))}${metricCard("Extra words", fmt(a.extra_words))}
        ${metricCard("Field accuracy", pct(a.field_accuracy) + (a.fields_total ? ` <small>(${a.fields_correct}/${a.fields_total})</small>` : ""))}
        ${metricCard("Field CER", pct(a.field_cer))}${metricCard("Reading order", pct(a.reading_order_accuracy))}
        ${metricCard("Table accuracy", pct(a.table_accuracy) + (a.table_method ? `<br><small>${esc(a.table_method)}</small>` : ""))}
        ${metricCard("Ground-truth basis", esc(a.gt_coverage || "–") + (a.reference_words ? `<br><small>${a.reference_words} words / ${a.reference_chars} chars</small>` : ""))}
      </div>
      ${a.important_fields_failed.length ? `<p class="status-line err">Important fields wrong: ${esc(a.important_fields_failed.join(", "))}</p>` : ""}
    </section>

    <section><h3>Input model</h3>
      <div class="cols3">
        <div><h4>Test document</h4>${kv(im.test_document, { filename: "File", file_type: "Type", page_count: "Pages", language: "Language", declared_condition: "Declared condition", detected_condition: "Detected condition", converted_to_pdf: "Converted to PDF", uploaded: "Uploaded", sha256: "SHA-256" })}</div>
        <div><h4>Image quality (measured from pixels)</h4>${kv(q, { degradation: "Degradation (0–1)", brightness: "Brightness", contrast: "Contrast", sharpness: "Sharpness", noise: "Noise", skew_deg: "Skew (deg)", binary_fraction: "Pure B/W pixels", ink_ratio: "Ink ratio", saturation: "Colour cast" })}</div>
        <div><h4>Reference master (ground truth)</h4>${im.reference_master ? kv(im.reference_master, { master_id: "Master", document_name: "Name", document_type: "Type", language: "Language", script: "Script", gt_source: "Ground-truth source", gt_coverage: "Coverage", gt_words: "GT words", field_count: "Fields", chosen_because: "Chosen because" }) : '<p class="hint">No master accepted.</p>'}</div>
        <div><h4>OCR engine</h4>${kv(im.ocr, { provider: "Provider", mode: "Mode", ok: "Succeeded", language_requested: "Language", locale_used: "Locale", text_source: "Text source", page_count: "Pages", blocks: "Text blocks", tables: "Tables", mock_transcript_source: "Mock transcript from", error: "Error" })}
          ${im.ocr.mock_details && Object.keys(im.ocr.mock_details).length ? kv(im.ocr.mock_details, { simulated_char_error_rate: "Simulated CER", degradation: "Degradation used", seed: "Seed", reason: "Note" }) : ""}
          ${(im.ocr.api_status || []).length ? `<h4>API steps</h4>${(im.ocr.api_status).map((x) => `<div>${esc(x.step)} · ${esc(x.http_status ?? "local")} ${x.ok ? "✓" : "✗"}</div>`).join("")}` : ""}</div>
        <div><h4>Configuration used</h4>${kv({ ...im.configuration.matching_weights, ...im.configuration.matching_thresholds, masters_compared: im.configuration.masters_compared }, { w_text: "Weight: text", w_visual: "Weight: visual", w_layout: "Weight: layout", w_page_count: "Weight: page count", matched: "MATCHED ≥", review: "REVIEW ≥", masters_compared: "Masters compared" })}</div>
        <div><h4>Decision thresholds</h4>${kv({ ...im.configuration.decision_thresholds, accuracy_metric: im.configuration.accuracy_metric, important_field_patterns: im.configuration.important_field_patterns }, { pass: "PASS if accuracy ≥", warning: "WARNING if accuracy ≥", review_match_confidence: "REVIEW if match <", accuracy_metric: "Accuracy metric", important_field_patterns: "Important fields contain" })}</div>
      </div>
    </section>

    <section><h3>Matching context</h3>
      <p class="hint">score = ${w.w_text}·text + ${w.w_visual}·visual + ${w.w_layout}·layout + ${w.w_page_count}·page count${mc.text_signal_used ? "" : " (text not used; its weight is spread over the other signals)"}.
        Status <b>${esc(mc.status)}</b> (${esc(mc.confidence_level)}), margin to runner-up ${fmt(mc.margin_to_second)}.
        Visual-only check: best ${esc(mc.visual_only ? mc.visual_only.best_candidate_id : "–")} at ${pct(mc.visual_only ? mc.visual_only.match_score : null)}.
        ${mc.expected_master_id ? `Expected master ${esc(mc.expected_master_id)}: ${mc.match_correct ? "correctly matched" : "NOT matched"}.` : ""}</p>
      <div class="table-wrap"><table><tr><th>Candidate master</th><th>Score</th><th></th><th>Text</th><th>Visual</th><th>Layout</th><th>Block positions</th><th>Page dims</th><th>Page count</th></tr>${cands || '<tr><td colspan="9">no masters</td></tr>'}</table></div>
    </section>

    <section><h3>Field-level validation <small class="hint">★ = important field (any error → FAIL)</small></h3>
      <div class="table-wrap"><table><tr><th>Field</th><th>Expected</th><th>Found in OCR</th><th>CER</th><th>Rule</th><th>Result</th></tr>${fields || '<tr><td colspan="6" class="hint">No fields defined for this master.</td></tr>'}</table></div>
    </section>

    <section><h3>Side-by-side comparison</h3>
      <div class="compare">
        <div><h4>Master document</h4>${c.master_image ? `<img src="${esc(c.master_image)}" alt="master">` : '<p class="hint">none</p>'}</div>
        <div><h4>Test document</h4><img src="${esc(c.scan_image)}" alt="test document"></div>
        <div><h4>${mock ? "OCR text (simulated)" : "Adobe OCR text"}</h4><pre>${esc(c.ocr_text) || '<span class="hint">no text</span>'}</pre></div>
        <div><h4>Ground-truth text</h4><pre>${esc(c.ground_truth_text) || '<span class="hint">none</span>'}</pre></div>
      </div>
      <h4>Differences <span class="legend"><del>missing</del> <ins>extra</ins> <span class="rep-gt">expected</span>→<span class="rep-ocr">read</span></span></h4>
      <div class="diff">${diff || '<span class="hint">nothing to compare</span>'}</div>
    </section>

    <section><h3>Timing</h3>${kv(d.timings, { processing_time_ms: "Total (ms)", ocr_time_ms: "OCR (ms)", feature_time_ms: "Image features (ms)", matching_time_ms: "Matching (ms)" })}</section>
  </div>`;
  $("#ws-report").scrollIntoView({ behavior: "smooth", block: "start" });
}

// ================================================================== MAIN DASHBOARD
const spill = (s) => s === "N/A" ? '<span class="pill NA">N/A</span>' : pill(s);
const stack = (c) => { const t = (c.PASS || 0) + (c.WARNING || 0) + (c.FAIL || 0) + (c["N/A"] || 0) || 1;
  return `<div class="stack" title="PASS ${c.PASS || 0} · WARNING ${c.WARNING || 0} · FAIL ${c.FAIL || 0} · N/A ${c["N/A"] || 0}">${["PASS", "WARNING", "FAIL"].map((k) => `<span class="s-${k}" style="width:${(c[k] || 0) / t * 100}%"></span>`).join("")}<span class="s-NA" style="width:${(c["N/A"] || 0) / t * 100}%"></span></div>`; };
let dashTimer = null;

async function loadDashboard() {
  const d = await api("/api/doctests/dashboard");
  const t = d.totals;
  $("#dash-engine").textContent = (d.engine.tesseract ? `Tesseract: ${d.engine.tesseract} (${d.engine.languages.join(", ")})` : "Tesseract not installed") +
    ` · Adobe PDF Services: ${d.engine.adobe && d.engine.adobe.configured ? "configured" : "not configured"}`;
  renderEngines(d);
  const running = d.documents.filter((x) => x.status !== "done");
  $("#dash-running").innerHTML = running.map((x) => `<div class="banner info">${esc(x.filename)}: ${esc(x.status)} – ${esc(x.message || "")}<div class="progress"><span style="width:${(x.progress || 0) * 100}%"></span></div></div>`).join("");
  clearTimeout(dashTimer);
  if (running.length && $("#tab-dashboard").classList.contains("active")) dashTimer = setTimeout(loadDashboard, 2500);
  const card = (k, v, sub) => `<div class="card"><div class="k">${esc(k)}</div><div class="v">${v}</div>${sub ? `<div class="hint">${sub}</div>` : ""}</div>`;
  const ps = t.page_status;
  $("#dash-kpis").innerHTML = [
    card("Documents tested", esc(t.documents)), card("Pages tested", esc(t.pages), "incl. master pages"),
    card("Test cases run", esc(t.test_cases_run.toLocaleString()), `${t.applicable} applicable · ${t["N/A"]} N/A`),
    card("Passed", `<span style="color:var(--pass)">${t.PASS}</span>`, pct(t.applicable ? t.PASS / t.applicable : null) + " of applicable"),
    card("Warnings", `<span style="color:var(--warn)">${t.WARNING}</span>`), card("Failed", `<span style="color:var(--fail)">${t.FAIL}</span>`),
    card("Avg character accuracy", pct(t.avg_char_accuracy), "test pages"), card("Avg word accuracy", pct(t.avg_word_accuracy), "test pages"),
    card("Page verdicts", `${ps.PASS} / ${ps.WARNING} / ${ps.FAIL} / ${ps.REVIEW_REQUIRED}`, "pass / warn / fail / review"),
  ].join("");
  // charts: accuracy per page for each document + category pass rates + verdicts
  const charts = [];
  for (const doc of d.documents.filter((x) => x.status === "done")) {
    const pages = d.pages.filter((p) => p.run_id === doc.run_id);
    charts.push(barChart(`${doc.document_name}: character accuracy by page`, Object.fromEntries(pages.map((p) => [`p${p.page}${p.role === "master" ? " (M)" : ""}`, p.char_accuracy]))));
  }
  charts.push(barChart("Pass rate by test category", Object.fromEntries(Object.entries(d.categories).map(([k, v]) => [k.split(" ")[0], (v.PASS) / Math.max(1, v.PASS + v.WARNING + v.FAIL)]))));
  charts.push(barChart("Page verdicts", ps, { percent: false }));
  $("#dash-charts").innerHTML = charts.join("");
  $("#dash-docs").innerHTML = `<tr><th>Document</th><th>Engine</th><th>Folder / file</th><th>Pages</th><th>Status</th><th>Master accuracy</th><th>Avg test-page accuracy</th><th>Test cases</th><th>Results</th><th></th></tr>` +
    d.documents.map((x) => { const sm = x.summary || {}; const cc = sm.case_counts || {};
      return `<tr class="clickable" data-run="${esc(x.run_id)}"><td>${esc(x.document_name)}</td><td><span class="engine-tag ${esc(x.ocr_engine)}">${esc(x.ocr_engine)}</span></td><td>${x.folder ? `<span class="hint">${esc(x.folder)}/</span>` : ""}${esc(x.filename)}</td><td class="num">${esc(x.page_count)}</td><td>${x.status === "done" ? pill("PASS").replace("PASS", "DONE") : x.status === "failed" ? `<span title="${esc(x.message || "")}">${pill("FAIL").replace("FAIL", "FAILED")}</span>` : esc(x.status)}</td>
      <td class="num">${pct(sm.master_char_accuracy)}</td><td class="num">${pct(sm.avg_char_accuracy_test_pages)}</td><td class="num">${esc(sm.cases_total ?? "–")}</td><td>${sm.case_counts ? stack(cc) : ""}</td><td><button class="link">open</button></td></tr>`; }).join("");
  document.querySelectorAll("#dash-docs tr[data-run]").forEach((tr) => tr.addEventListener("click", () => { if (STATIC) return; showTab("doctests"); selectDoc(tr.dataset.run); }));
  let lastCat = "";
  $("#dash-cases").innerHTML = `<tr><th>ID</th><th>Test case</th><th>PASS</th><th>WARNING</th><th>FAIL</th><th>N/A</th><th>Pass rate</th><th>Distribution</th></tr>` +
    Object.entries(d.cases).map(([id, c]) => { const row = `${c.category !== lastCat ? `<tr class="cat-row"><td colspan="8">${esc(c.category)}</td></tr>` : ""}<tr><td>${esc(id)}</td><td>${esc(c.name)}</td><td class="num">${c.PASS}</td><td class="num">${c.WARNING}</td><td class="num">${c.FAIL}</td><td class="num">${c["N/A"]}</td><td class="num">${pct((c.PASS + c.WARNING + c.FAIL) ? c.PASS / (c.PASS + c.WARNING + c.FAIL) : null)}</td><td>${stack(c)}</td></tr>`; lastCat = c.category; return row; }).join("");
  $("#dash-decision").innerHTML = `<tr><th>Rule</th><th>Condition</th><th>Result</th><th>Pages</th></tr>` + d.decision_table.map((r) => `<tr><td>${esc(r.rule)}</td><td>${esc(r.condition)}</td><td>${esc(r.result)}</td><td class="num">${r.rule === "--" ? "" : r.hits}</td></tr>`).join("");
  $("#dash-cats").innerHTML = `<tr><th>Category</th><th>PASS</th><th>WARN</th><th>FAIL</th><th>N/A</th><th></th></tr>` + Object.entries(d.categories).map(([k, v]) => `<tr><td>${esc(k)}</td><td class="num">${v.PASS}</td><td class="num">${v.WARNING}</td><td class="num">${v.FAIL}</td><td class="num">${v["N/A"]}</td><td>${stack(v)}</td></tr>`).join("");
  $("#dash-contexts").innerHTML = `<tr><th>Document</th><th>Page</th><th>Role</th><th>Detected condition</th><th>Rotation</th><th>Skew</th><th>Brightness</th><th>Contrast</th><th>Sharpness</th><th>Deformation</th><th>Columns</th><th>Words</th><th>OCR conf.</th><th>Match</th><th>Time</th></tr>` +
    d.contexts.map((c) => `<tr class="clickable" data-run="${esc(c.run_id)}" data-page="${c.page}"><td>${esc(c.document_name)}</td><td class="num">${c.page}</td><td>${esc(c.role)}</td><td>${esc(c.detected_condition)}</td><td class="num">${c.rotation}°</td><td class="num">${fmt(c.skew)}</td><td class="num">${fmt(c.brightness)}</td><td class="num">${fmt(c.contrast)}</td><td class="num">${fmt(c.sharpness)}</td><td class="num">${fmt(c.deformation)}</td><td class="num">${c.columns}</td><td class="num">${c.words}</td><td class="num">${fmt(c.mean_confidence)}</td><td class="num">${pct(c.match_score)}</td><td class="num">${ms(c.processing_ms)}</td></tr>`).join("");
  document.querySelectorAll("#dash-contexts tr[data-run]").forEach((tr) => tr.addEventListener("click", () => { if (STATIC) return; showTab("doctests"); selectDoc(tr.dataset.run, Number(tr.dataset.page)); }));
}

function renderEngines(d) {
  const eng = d.engines || {}, names = Object.keys(eng);
  let html = "";
  if (names.length > 1 || (d.engine_comparison || []).length) {
    html += `<h3>OCR engines</h3><div class="table-wrap"><table><tr><th>Engine</th><th>Documents</th><th>Pages</th><th>Master accuracy</th><th>Avg test-page character accuracy</th><th>Avg word accuracy</th><th>Avg pass rate</th></tr>` +
      names.map((n) => { const e = eng[n]; return `<tr><td><b>${esc(n)}</b></td><td class="num">${e.documents}</td><td class="num">${e.pages}</td><td class="num">${pct(e.master_char_accuracy)}</td><td class="num">${pct(e.avg_char_accuracy)}</td><td class="num">${pct(e.avg_word_accuracy)}</td><td class="num">${pct(e.avg_pass_rate)}</td></tr>`; }).join("") + "</table></div>";
  }
  const label = { scan_text: "Scanner app OCR", tesseract: "Tesseract", adobe: "Adobe API" };
  for (const c of d.engine_comparison || []) {
    const E = c.engines;
    const cell = (vals, e) => { const top = Math.max(...E.map((x) => vals[x] ?? -1)); const win = E.filter((x) => (vals[x] ?? -1) >= top - 0.005).length === 1 && (vals[e] ?? -1) >= top - 0.005;
      return `<td class="num"${win ? ' style="font-weight:600;color:var(--pass)"' : ""}>${pct(vals[e])}</td>`; };
    html += `<h3>Engine comparison: ${esc(c.document_name)}</h3>
      <p class="hint">Average test-page character accuracy: ${E.map((e) => `${label[e] || e} ${pct(c.avg_char[e])}`).join(" · ")}. Best on: ${E.map((e) => `${label[e] || e} ${c.best_pages[e]} page(s)`).join(", ")}.</p>
      <div class="table-wrap"><table><tr><th rowspan="2">Page</th><th colspan="${E.length}">Character accuracy</th><th colspan="${E.length}">Word accuracy</th><th colspan="${E.length}">Pass rate</th><th colspan="${E.length}">Verdict</th></tr>
      <tr>${[0, 1, 2, 3].map(() => E.map((e) => `<th>${esc(label[e] || e)}</th>`).join("")).join("")}</tr>` +
      c.pages.map((r) => `<tr><td>p${r.page}${r.role === "master" ? " (M)" : ""}</td>${E.map((e) => cell(r.char, e)).join("")}${E.map((e) => cell(r.word, e)).join("")}${E.map((e) => `<td class="num">${pct(r.pass_rate[e])}</td>`).join("")}${E.map((e) => `<td>${pill(r.status[e])}</td>`).join("")}</tr>`).join("") + "</table></div>";
  }
  $("#dash-engines").innerHTML = html;
}

async function loadEngines() {
  try {
    const e = await api("/api/doctests/engines");
    const ok = e.adobe.configured;
    const box = $("#dt-eng-adobe");
    box.disabled = !ok; if (!ok) box.checked = false;
    $("#dt-engine-note").textContent = ok ? "" : `(not configured: add ${e.adobe.missing.join(", ")} to .env)`;
  } catch (err) { console.error(err); }
}
loadEngines();

// ================================================================== DOCUMENT TESTS
let currentRun = null, currentReport = null, dtTimer = null;

// one-document flow: choose a file -> pages are counted and shown -> pick the master page -> run
let DT_FILE = null, DT_INFO = null;
const dtForm = $("#dt-form");

function dtRunLabel() {
  const btn = $("#dt-run");
  if (!DT_INFO) { btn.disabled = true; btn.textContent = "Choose a document first"; return; }
  const m = dtForm.master_page.value;
  btn.disabled = false;
  btn.textContent = DT_INFO.pages === 1 ? "Scan this page" : `Scan all ${DT_INFO.pages} pages against page ${m} (master)`;
}

function dtSelectMaster(n) {
  dtForm.master_page.value = String(n);
  document.querySelectorAll("#dt-pages .page-pick").forEach((el) => {
    const on = Number(el.dataset.page) === n;
    el.classList.toggle("selected", on);
    el.querySelector("input").checked = on;
  });
  dtRunLabel();
}

dtForm.file.addEventListener("change", async () => {
  DT_FILE = dtForm.file.files[0] || null; DT_INFO = null; dtRunLabel();
  const box = $("#dt-pages"), st = $("#dt-status");
  st.classList.remove("err"); st.textContent = "";
  if (!DT_FILE) { box.innerHTML = ""; return; }
  box.innerHTML = `<p class="hint">Reading ${esc(DT_FILE.name)}…</p>`;
  const fd = new FormData(); fd.append("file", DT_FILE);
  try {
    const info = await api("/api/doctests/inspect", { method: "POST", body: fd });
    DT_INFO = info;
    const layer = info.text_layer_words ? `embedded text layer: ${info.text_layer_words.toLocaleString()} words` : (info.type === "pdf" ? "no embedded text layer" : "");
    $("#dt-eng-scan").checked = !!info.text_layer_words;
    $("#dt-scan-note").textContent = info.type === "pdf" ? `(${layer})` : "(PDFs only)";
    box.innerHTML = `<div class="row space"><div><b>${esc(info.filename)}</b> <span class="hint">${info.pages} page${info.pages === 1 ? "" : "s"}${info.producer ? " · made by " + esc(info.producer) : ""}${layer ? " · " + esc(layer) : ""}</span></div>
      <span class="hint">${info.pages > 1 ? "Click the page to use as the <b>master</b>:" : ""}</span></div>
      <div class="page-grid">${info.page_list.map((p) => `<label class="page-pick" data-page="${p.page}">
        <input type="radio" name="master_pick" value="${p.page}"><img src="${p.thumbnail}" alt="page ${p.page}">
        <span>Page ${p.page}</span><span class="tag">master</span></label>`).join("")}</div>`;
    document.querySelectorAll("#dt-pages .page-pick").forEach((el) => el.addEventListener("click", (e) => { e.preventDefault(); dtSelectMaster(Number(el.dataset.page)); }));
    dtSelectMaster(1);
  } catch (err) { box.innerHTML = ""; st.textContent = err.message; st.classList.add("err"); DT_FILE = null; }
});

dtForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  const st = $("#dt-status");
  if (!DT_FILE || !DT_INFO) { st.textContent = "Choose a document first."; st.classList.add("err"); return; }
  const engines = [...dtForm.querySelectorAll('input[name=eng]:checked')].map((x) => x.value);
  if (!engines.length) { st.textContent = "Pick at least one OCR engine."; st.classList.add("err"); return; }
  const fd = new FormData();
  fd.append("files", DT_FILE);
  fd.append("master_page", dtForm.master_page.value || "1");
  fd.append("engine", engines.join(","));
  fd.append("language", dtForm.language.value);
  if (dtForm.ground_truth_text.value.trim()) fd.append("ground_truth_text", dtForm.ground_truth_text.value);
  st.classList.remove("err"); st.textContent = "Uploading…"; $("#dt-run").disabled = true;
  try {
    const r = await api("/api/doctests", { method: "POST", body: fd });
    DOC.userPicked = false;                      // Test cases / Coverage show this new document
    const notes = (r.notes || []).map((x) => `${x.path}: ${x.reason}`);
    if (notes.length) st.insertAdjacentHTML("afterend", `<div class="banner warn">${notes.map(esc).join("<br>")}</div>`);
    const poll = async () => {
      const j = await api("/api/jobs/" + r.job_id);
      st.textContent = `${j.status === "running" ? "Scanning" : j.status}: ${Math.round((j.progress || 0) * 100)}% ${j.message || ""}`;
      st.classList.toggle("err", j.status === "failed");
      await loadDocTests(false);
      if (j.status === "running") setTimeout(poll, 2000); else dtRunLabel();
    };
    await loadDocTests(false); selectDoc(r.run_ids[0]); poll();
  } catch (err) { st.textContent = err.message; st.classList.add("err"); dtRunLabel(); }
});

async function loadDocTests(reselect = true) {
  const runs = await api("/api/doctests");
  $("#dt-doc-tabs").innerHTML = runs.map((r) => `<button data-run="${esc(r.run_id)}" class="${r.run_id === currentRun ? "active" : ""}"><span class="dot ${r.status === "done" ? (r.summary && r.summary.page_status && r.summary.page_status.FAIL ? "FAIL" : "PASS") : r.status === "failed" ? "FAIL" : "plan"}"></span>${r.folder ? `<small class="hint">${esc(r.folder)}/</small>` : ""}${esc(r.document_name)} <small class="engine-tag ${esc(r.ocr_engine || "tesseract")}">${esc(r.ocr_engine || "tesseract")}</small> <small class="hint">${r.status === "done" ? r.page_count + " pages" : esc(r.status)}</small></button>`).join("") || '<span class="hint">No documents tested yet.</span>';
  document.querySelectorAll("#dt-doc-tabs button").forEach((b) => b.addEventListener("click", () => selectDoc(b.dataset.run)));
  if (reselect && runs.length) selectDoc(currentRun && runs.some((r) => r.run_id === currentRun) ? currentRun : runs[0].run_id);
}

async function selectDoc(runId, page) {
  currentRun = runId;
  document.querySelectorAll("#dt-doc-tabs button").forEach((b) => b.classList.toggle("active", b.dataset.run === runId));
  const d = await api("/api/doctests/" + encodeURIComponent(runId));
  clearTimeout(dtTimer);
  if (!d.report && d.run.status === "failed") {
    currentReport = null;
    $("#dt-doc").innerHTML = `<div class="docpanel"><div class="banner err">${esc(d.run.filename)} could not be tested: ${esc(d.run.message || "error")}</div>
      <button class="danger" id="dt-delete">delete run</button></div>`;
    $("#dt-delete").addEventListener("click", async () => { await api("/api/doctests/" + runId, { method: "DELETE" }); currentRun = null; loadDocTests(); });
    return;
  }
  if (!d.report) {
    currentReport = null;
    $("#dt-doc").innerHTML = `<div class="docpanel"><div class="banner info">${esc(d.run.filename)}: ${esc(d.run.status)} – ${esc(d.run.message || "")}<div class="progress"><span style="width:${(d.run.progress || 0) * 100}%"></span></div></div>${d.plan ? renderPlan(d.plan.plan, d.plan.profile, runId) : '<p class="hint">Analysing the master page…</p>'}</div>`;
    dtTimer = setTimeout(() => { if (currentRun === runId && $("#tab-doctests").classList.contains("active")) selectDoc(runId, page); }, 2500);
    return;
  }
  currentReport = d.report;
  const R = d.report;
  const tabs = [`<button data-view="plan"><span class="dot plan"></span>Test plan (master inputs)</button>`, `<button data-view="all">All pages</button>`]
    .concat(R.pages.map((p) => `<button data-view="${p.page}"><span class="dot ${p.status}"></span>Page ${p.page}${p.role === "master" ? " (master)" : ""}</button>`));
  $("#dt-doc").innerHTML = `<div class="docpanel"><div class="row space"><div><b>${esc(R.document_name)}</b> <span class="hint">${R.folder ? esc(R.folder) + "/" : ""}${esc(R.filename)} · ${R.page_count} pages · master page ${R.master_page} · ${esc(R.engine)}${R.text_layer ? ` · ${R.text_layer.producer ? "made by " + esc(R.text_layer.producer) + " · " : ""}embedded text layer: ${R.text_layer.words ? R.text_layer.words.toLocaleString() + " words" : "none"}` : ""}</span></div>
    <button class="danger" id="dt-delete" title="delete this run">delete run</button></div>
    <nav class="subtabs pages" id="dt-page-tabs">${tabs.join("")}</nav><div id="dt-view"></div></div>`;
  document.querySelectorAll("#dt-page-tabs button").forEach((b) => b.addEventListener("click", () => showDocView(b.dataset.view)));
  $("#dt-delete").addEventListener("click", async () => { if (confirm("Delete this test run? Its stored pages and results are removed.")) { await api("/api/doctests/" + runId, { method: "DELETE" }); currentRun = null; loadDocTests(); } });
  showDocView(page ? String(page) : "all");
}

function showDocView(view) {
  document.querySelectorAll("#dt-page-tabs button").forEach((b) => b.classList.toggle("active", b.dataset.view === view));
  const R = currentReport;
  if (view === "plan") $("#dt-view").innerHTML = renderPlan(R.plan, R.profile, R.run_id);
  else if (view === "all") $("#dt-view").innerHTML = renderAllPages(R);
  else $("#dt-view").innerHTML = renderPage(R, Number(view));
  document.querySelectorAll("#dt-view tr[data-page]").forEach((tr) => tr.addEventListener("click", () => showDocView(tr.dataset.page)));
}

function renderPlan(plan, P, runId) {
  const e = P.entities || {};
  let last = "";
  const rows = plan.map((c) => { const h = c.category !== last ? `<tr class="cat-row"><td colspan="5">${esc(c.category)}</td></tr>` : ""; last = c.category;
    return `${h}<tr><td>${esc(c.id)}</td><td>${esc(c.name)}</td><td class="wrap">${esc(c.rule)}</td><td class="wrap">${esc(c.expected)}</td><td>${c.applicable ? pill("PASS").replace(">PASS<", ">applies<") : '<span class="pill NA">N/A</span>'}</td></tr>`; }).join("");
  const n = plan.filter((c) => c.applicable).length;
  return `<div class="report"><section><h3>Master page analysis → test inputs</h3>
    <div class="banner info">${esc(P.ground_truth_source)}</div>
    <div class="cols3">
      <div><h4>Document</h4>${kv(P, { document_name: "Name", word_count: "Words (ground truth)", columns: "Columns", title: "Title" })}
        ${kv(P.language_detected, { language: "Language", script: "Script" })}</div>
      <div><h4>Typography (from master OCR boxes)</h4>${kv(P.typography, { title_height_px: "Title height (px)", heading_height_px: "Heading height (px)", body_height_px: "Body text height (px)", title_to_body: "Title / body", heading_to_body: "Heading / body" })}
        ${kv({ headings: (P.headings || []).length, bold: (P.bold || []).length, italic: (P.italic || []).length, small: (P.small_text || []).length }, { headings: "Headings", bold: "Bold phrases", italic: "Italic phrases", small: "Small-font lines" })}</div>
      <div><h4>Content elements found on master</h4>${kv({ dates: (e.dates || []).length, times: (e.times || []).length, urls: (e.urls || []).length, emails: (e.emails || []).length, numbers: (e.numbers || []).length, ids: (e.identifiers || []).length, symbols: (e.symbols || []).join(" "), qr: (P.qr || []).length }, { dates: "Dates", times: "Times / durations", urls: "URLs", emails: "Emails", numbers: "Numbers", ids: "Identifiers", symbols: "Symbols", qr: "QR codes" })}</div>
      <div><h4>Image baseline (master)</h4>${kv(P.quality, { brightness: "Brightness", contrast: "Contrast", sharpness: "Sharpness", noise: "Noise", skew_deg: "Skew" })}${kv({ d: P.deformation }, { d: "Deformation index" })}</div>
      <div><h4>Layout baseline (master OCR)</h4>${kv(P.master_layout, { words: "Words", lines: "Lines", paragraphs: "Paragraphs", columns: "Columns detected" })}</div>
      <div><h4>Notes</h4>${(P.notes || []).map((x) => `<div class="hint">• ${esc(x)}</div>`).join("") || '<span class="hint">–</span>'}</div>
    </div>
    <p><img src="/api/doctests/${encodeURIComponent(runId)}/pages/master/image" alt="master page" style="max-width:420px;border:1px solid var(--line)"></p></section>
    <section><h3>Test plan: ${plan.length} test cases per page (${n} apply to this document)</h3>
    <div class="table-wrap"><table><tr><th>ID</th><th>Test case</th><th>Rule</th><th>Expected input (from master)</th><th>Applies</th></tr>${rows}</table></div></section></div>`;
}

function renderAllPages(R) {
  const s = R.summary;
  return `<div class="report"><section><h3>Summary</h3><div class="cards">
    <div class="card"><div class="k">Test cases run</div><div class="v small">${s.cases_total} <small>(${s.cases_applicable} applicable)</small></div></div>
    <div class="card"><div class="k">PASS / WARN / FAIL / N/A</div><div class="v small">${s.case_counts.PASS} / ${s.case_counts.WARNING} / ${s.case_counts.FAIL} / ${s.case_counts["N/A"]}</div></div>
    <div class="card"><div class="k">Master page accuracy</div><div class="v small">${pct(s.master_char_accuracy)}</div></div>
    <div class="card"><div class="k">Avg test-page accuracy</div><div class="v small">${pct(s.avg_char_accuracy_test_pages)} char · ${pct(s.avg_word_accuracy_test_pages)} word</div></div>
    <div class="card"><div class="k">Matched to this master</div><div class="v small">${s.matching_correct}/${s.pages} pages</div></div>
    <div class="card"><div class="k">Worst page</div><div class="v small">page ${esc(s.worst_page)}</div></div></div></section>
    <section><h3>Pages</h3><div class="table-wrap"><table><tr><th>Page</th><th>Role</th><th>Verdict</th><th>Rule</th><th>Char acc.</th><th>Word acc.</th><th>CER</th><th>WER</th><th>Test cases</th><th>PASS</th><th>WARN</th><th>FAIL</th><th>N/A</th><th>Detected condition</th><th>Rotation</th><th>Match</th></tr>
    ${R.pages.map((p) => `<tr class="clickable" data-page="${p.page}"><td>${p.page}</td><td>${esc(p.role)}</td><td>${pill(p.status)}</td><td>${esc(p.decision.rule)}</td><td class="num">${pct(p.metrics.character_accuracy)}</td><td class="num">${pct(p.metrics.word_accuracy)}</td><td class="num">${pct(p.metrics.character_error_rate)}</td><td class="num">${pct(p.metrics.word_error_rate)}</td><td>${stack(p.counts)}</td><td class="num">${p.counts.PASS}</td><td class="num">${p.counts.WARNING}</td><td class="num">${p.counts.FAIL}</td><td class="num">${p.counts["N/A"]}</td><td>${esc(p.context.detected_condition)}</td><td class="num">${p.context.rotation_applied}°</td><td class="num">${pct(p.match.match_score)}</td></tr>`).join("")}</table></div></section></div>`;
}

function renderPage(R, n) {
  const p = R.pages.find((x) => x.page === n), m = p.metrics, cx = p.context;
  let last = "";
  const rows = p.cases.map((c) => { const h = c.category !== last ? `<tr class="cat-row"><td colspan="6">${esc(c.category)}</td></tr>` : ""; last = c.category;
    return `${h}<tr><td>${esc(c.id)}</td><td>${esc(c.name)}</td><td class="wrap">${esc(c.expected)}</td><td class="wrap">${esc(c.actual)}${c.detail ? `<br><small class="hint">${esc(c.detail)}</small>` : ""}</td><td class="num">${c.metric === null || c.metric === undefined ? "–" : fmt(c.metric)}</td><td>${spill(c.status)}</td></tr>`; }).join("");
  const diff = (p.diff || []).map((x) => x.op === "equal" ? esc(x.gt) + " " : x.op === "delete" ? `<del>${esc(x.gt)}</del> ` : x.op === "insert" ? `<ins>${esc(x.ocr)}</ins> ` : `<span class="rep-gt">${esc(x.gt)}</span>→<span class="rep-ocr">${esc(x.ocr)}</span> `).join("");
  const card = (k, v) => `<div class="card"><div class="k">${esc(k)}</div><div class="v small">${v}</div></div>`;
  return `<div class="report">
    <section><div class="result-head"><span class="big">${pill(p.status)}</span><span>Page ${n} (${esc(p.role)}) · rule ${esc(p.decision.rule)}: ${esc(p.decision.reason)}</span></div>
      <div class="cards">${card("Character accuracy", pct(m.character_accuracy))}${card("Word accuracy", pct(m.word_accuracy))}${card("CER / WER", pct(m.character_error_rate) + " / " + pct(m.word_error_rate))}
      ${card("Missing / wrong / extra words", `${m.missing_words} / ${m.incorrect_words} / ${m.extra_words}`)}${card("Reading order", pct(m.reading_order_accuracy))}
      ${card("Test cases", `${p.counts.PASS} pass · ${p.counts.WARNING} warn · ${p.counts.FAIL} fail · ${p.counts["N/A"]} N/A`)}${card("Match", pct(p.match.match_score) + " " + esc(p.match.status))}${card("Processing time", ms(cx.processing_ms))}</div>
      ${m.flex_character_accuracy !== undefined ? `<h4>Accuracy metrics of Shu et al. (2024)</h4><div class="cards">${card("Flex character accuracy (FCA)", pct(m.flex_character_accuracy))}${card("String segment accuracy (SSA)", pct(m.string_segment_accuracy))}${card("Ordered string segment acc. (OSSA)", pct(m.ordered_string_segment_accuracy))}${card("Text-line accuracy (TLA)", pct(m.text_line_accuracy))}${card("Letters / digits / special", pct(m.alphabet_accuracy) + " / " + pct(m.digit_accuracy) + " / " + pct(m.special_character_accuracy))}</div>` : ""}</section>
    <section><h3>Test cases (${p.cases.length}; ${p.applicable} applicable)</h3><div class="table-wrap"><table><tr><th>ID</th><th>Test case</th><th>Expected (master)</th><th>Actual (this page)</th><th>Metric</th><th>Result</th></tr>${rows}</table></div></section>
    <section><h3>Input context</h3><div class="cols3">
      <div><h4>Capture</h4>${kv({ ...cx, osd_rotate: cx.osd.rotate, osd_conf: cx.osd.confidence, size: cx.size_px.join(" × ") }, { detected_condition: "Detected condition", rotation_applied: "Rotation applied (°)", osd_rotate: "OSD suggestion (°)", osd_conf: "OSD confidence", size: "Image size (px)" })}</div>
      <div><h4>Image quality</h4>${kv({ ...cx.quality, deformation: cx.deformation }, { brightness: "Brightness", contrast: "Contrast", sharpness: "Sharpness", noise: "Noise", skew_deg: "Skew (°)", deformation: "Deformation index", degradation: "Degradation (0–1)" })}</div>
      <div><h4>OCR layout</h4>${kv({ ...cx.layout, mean_confidence: cx.mean_confidence, qr: (cx.qr || []).join(", ") || "none" }, { words: "Words", lines: "Lines", paragraphs: "Paragraphs", columns: "Columns", body_text_height_px: "Body text height (px)", mean_confidence: "Mean confidence", qr: "QR decoded" })}</div>
    </div>
    <h4>Matching against all masters</h4><div class="table-wrap"><table><tr><th>Master</th><th>Score</th><th>Text</th><th>Visual</th><th>Layout</th></tr>${p.match.candidates.map((c) => `<tr><td>${esc(c.document_name)}${c.master_id === R.run_id ? " ✓" : ""}</td><td class="num">${pct(c.score)}</td><td class="num">${pct(c.signals.text)}</td><td class="num">${pct(c.signals.visual)}</td><td class="num">${pct(c.signals.layout)}</td></tr>`).join("")}</table></div></section>
    <section><h3>Master vs this page</h3><div class="page-imgs"><div><h4>Master (page ${R.master_page})</h4><img src="/api/doctests/${encodeURIComponent(R.run_id)}/pages/master/image" alt="master"></div>
      <div><h4>Page ${n} (after auto-rotation)</h4><img src="/api/doctests/${encodeURIComponent(R.run_id)}/pages/${n}/image" alt="page"></div></div>
      <h4>Text differences <span class="legend"><del>missing</del> <ins>extra</ins> <span class="rep-gt">expected</span>→<span class="rep-ocr">read</span></span></h4><div class="diff">${diff}</div>
      <h4>Raw OCR text (Tesseract)</h4><pre class="diff">${esc(p.ocr_text)}</pre></section></div>`;
}

// ------------------------------------------------------------------ Deliverable 3: Adobe Scan (Android) automation
let D3 = { suite: "documents", data: null, timer: null };
const d3pct = (v) => (v === null || v === undefined || v === "" ? "–" : Number(v).toFixed(1) + "%");

async function loadD3() {
  clearTimeout(D3.timer);
  const ov = await api("/api/d3");
  $("#d3-folder").textContent = ov.available ? `automation folder: ${ov.folder}` : `automation folder ${ov.folder} not found`;
  $("#d3-suites").innerHTML = Object.entries(ov.suites).map(([k, s]) =>
    `<button data-suite="${esc(k)}" class="${k === D3.suite ? "active" : ""}">${esc(s.title)} <span class="count">${s.scored}/${s.cases}${s.status.running ? " · running" : ""}</span></button>`).join("");
  document.querySelectorAll("#d3-suites button").forEach((b) => b.addEventListener("click", () => { D3.suite = b.dataset.suite; $("#d3-detail").innerHTML = ""; loadD3(); }));
  const d = await api(`/api/d3/${D3.suite}`);
  D3.data = d;
  renderD3(d);
  if (d.status.running && $("#tab-d3").classList.contains("active")) D3.timer = setTimeout(loadD3, 15000);
}

function renderD3(d) {
  const t = d.totals, st = d.status;
  $("#d3-status").innerHTML = st.running
    ? `<div class="banner info">Automation running: ${esc(st.current)} · ${st.scanned} scanned${st.to_scan ? ` of ${st.to_scan}` : ""}${st.failed ? ` · ${st.failed} failed` : ""}. Results below update when the run finishes (page refreshes every 15 s).<div class="progress"><span style="width:${st.to_scan ? Math.min(100, 100 * st.scanned / st.to_scan) : 0}%"></span></div></div>`
    : t.scored === 0 ? `<div class="banner warn">No results yet for this suite. Run <code>python3 run_tests.py --suite ${esc(d.suite)}</code> in the automation folder.</div>` : "";
  const card = (k, v, sub) => `<div class="card"><div class="k">${esc(k)}</div><div class="v">${v}</div>${sub ? `<div class="hint">${sub}</div>` : ""}</div>`;
  $("#d3-kpis").innerHTML = [
    card("OCR engine", `<span style="font-size:15px">${esc(d.engine || "–")}</span>`, esc(d.engine_detail)),
    card("Test cases", esc(t.cases), `${t.scored} scored`),
    card("Passed", `<span style="color:var(--pass)">${t.pass}</span>`, t.scored ? d3pct(100 * t.pass / t.scored) + " pass rate" : ""),
    card("Failed", `<span style="color:var(--fail)">${t.fail}</span>`, `${t.severity.High} high · ${t.severity.Medium} medium · ${t.severity.Low} low`),
    card("Mean character accuracy", pct(t.mean_ca), "feature under test"),
    card("Exact values right", t.exact_total ? `${t.exact_ok}/${t.exact_total}` : "–", t.exact_total ? pct(t.exact_ok / t.exact_total) : ""),
    card("Changed vs. earlier run", esc(t.changed_vs_previous.length), t.changed_vs_previous.slice(0, 6).join(", ")),
  ].join("");
  const A = d.aggregates, charts = [];
  if (Object.keys(A.by_augmentation).length) {
    charts.push(barChart("Pass rate by augmentation", pick(A.by_augmentation, "pass_rate")));
    charts.push(barChart("Mean character accuracy by augmentation", pick(A.by_augmentation, "mean_ca")));
    const base = Object.fromEntries(Object.entries(A.by_base_case).map(([k, v]) => [k, v.pass_rate]));
    charts.push(barChart("Pass rate by document", base));
    charts.push(barChart("Failures by severity", t.severity, { percent: false }));
  }
  $("#d3-charts").innerHTML = charts.join("");
  $("#d3-coverage").textContent = d.coverage.join("\n") || "Coverage is computed when a run finishes.";
  const grp = (obj, label) => `<tr><th>${label}</th><th>Cases</th><th>Pass</th><th>Pass rate</th><th>Mean CA</th><th>Exact values</th></tr>` +
    Object.entries(obj).sort((a, b) => a[0].localeCompare(b[0])).map(([k, v]) => `<tr><td>${esc(k)}</td><td class="num">${v.cases}</td><td class="num">${v.pass}</td><td class="num">${pct(v.pass_rate)}</td><td class="num">${pct(v.mean_ca)}</td><td class="num">${pct(v.exact_rate)}</td></tr>`).join("");
  $("#d3-rules").innerHTML = grp(A.by_rule, "Rule");
  $("#d3-contexts").innerHTML = grp(A.by_context_leaf, "Context leaf");
  const augSel = $("#d3-f-aug"), keep = augSel.value;
  augSel.innerHTML = `<option value="">all</option>` + [...new Set(d.cases.map((c) => c.augmentation))].map((a) => `<option ${a === keep ? "selected" : ""}>${esc(a)}</option>`).join("");
  ["#d3-f-result", "#d3-f-aug", "#d3-f-q"].forEach((s) => { $(s).oninput = renderD3Cases; });
  renderD3Cases();
}

function renderD3Cases() {
  const d = D3.data; if (!d) return;
  const res = Object.fromEntries(d.results.map((r) => [r.test_id, r]));
  const fr = $("#d3-f-result").value, fa = $("#d3-f-aug").value, q = $("#d3-f-q").value.trim().toLowerCase();
  const rows = d.cases.filter((c) => {
    const r = res[c.test_id];
    if (fr === "-" ? r : fr && (!r || r.result !== fr)) return false;
    if (fa && c.augmentation !== fa) return false;
    if (q && !`${c.test_id} ${c.feature} ${c.context_leaves.join(" ")} ${c.document} ${c.rule}`.toLowerCase().includes(q)) return false;
    return true;
  });
  $("#d3-count").textContent = `${rows.length} of ${d.cases.length}`;
  $("#d3-cases").innerHTML = `<tr><th>Test case</th><th>Augmentation</th><th>Feature checked</th><th>Context</th><th>Rule</th><th>Result</th><th>Severity</th><th>Target CA</th><th>Exact</th><th>Notes</th><th>Earlier run</th></tr>` +
    rows.map((c) => { const r = res[c.test_id];
      return `<tr class="clickable" data-id="${esc(c.test_id)}"><td>${esc(c.test_id)}</td><td>${esc(c.augmentation)}</td><td class="wrap">${esc(c.feature)}</td>
      <td class="wrap">${c.context_leaves.map((x) => `<span class="leaf">${esc(x)}</span>`).join("")}</td><td>${esc(c.rule)}</td>
      <td>${r ? pill(r.result) : '<span class="hint">not run</span>'}</td><td>${r && r.severity ? pill(r.severity) : ""}</td>
      <td class="num">${r ? d3pct(r.target_ca) : ""}</td><td class="num">${r ? `${r.exact_ok}/${r.exact_total}` : ""}</td>
      <td class="wrap">${r ? esc(r.notes || "") : ""}</td><td>${c.previous_result ? pill(c.previous_result) : ""}</td></tr>`; }).join("");
  document.querySelectorAll("#d3-cases tr[data-id]").forEach((tr) => tr.addEventListener("click", () => showD3Case(tr.dataset.id)));
}

async function showD3Case(id) {
  document.querySelectorAll("#d3-cases tr").forEach((tr) => tr.classList.toggle("selected", tr.dataset.id === id));
  const d = D3.data, c = d.cases.find((x) => x.test_id === id), r = d.results.find((x) => x.test_id === id);
  const t = await api(`/api/d3/${D3.suite}/cases/${encodeURIComponent(id)}/text`);
  const diff = (t.diff || []).map((x) => x.op === "equal" ? esc(x.gt) + " " : x.op === "delete" ? `<del>${esc(x.gt)}</del> ` : x.op === "insert" ? `<ins>${esc(x.ocr)}</ins> ` : `<span class="rep-gt">${esc(x.gt)}</span>→<span class="rep-ocr">${esc(x.ocr)}</span> `).join("");
  const kv = (k, v) => v === undefined || v === null || v === "" ? "" : `<dt>${esc(k)}</dt><dd>${v}</dd>`;
  $("#d3-detail").innerHTML = `<div class="result-panel">
    <div class="result-head"><span class="big">${esc(id)}</span>${r ? pill(r.result) : '<span class="hint">not run yet</span>'}${r && r.severity ? pill(r.severity) : ""}<span class="hint">${esc(c.feature)}</span></div>
    <div class="d3-detail">
      <div><h4>Input image</h4><img src="${STATIC ? `data/d3/${esc(D3.suite)}/cases/${encodeURIComponent(id)}/image.jpg` : `/api/d3/${esc(D3.suite)}/cases/${encodeURIComponent(id)}/image`}" alt="input for ${esc(id)}"></div>
      <div>
        <h4>Test case</h4><dl class="kv">
          ${kv("Document", esc(c.document))}${kv("Augmentation", esc(c.augmentation + (c.augmentation_model ? " – " + c.augmentation_model : "")))}
          ${kv("Input leaves", c.input_leaves.map((x) => `<span class="leaf">${esc(x)}</span>`).join(""))}
          ${kv("Context leaves", c.context_leaves.map((x) => `<span class="leaf">${esc(x)}</span>`).join(""))}
          ${kv("Decision rule", esc(c.rule))}${kv("Expected", esc(c.expected))}</dl>
        ${r ? `<h4>Result</h4><dl class="kv">
          ${kv("Target CA", d3pct(r.target_ca))}${kv("Overall CA", r.overall_ca === "" ? "" : d3pct(r.overall_ca))}
          ${kv("Exact values", `${r.exact_ok} right, ${r.exact_spacing} spacing only, ${r.exact_wrong} wrong of ${r.exact_total}`)}
          ${kv("Wrong values", esc(r.wrong_values))}${kv("Spacing only", esc(r.spacing_values))}
          ${kv("Reading order", esc(r.order))}${kv("Captions with headings", esc(r.rows_kept))}${kv("Script", esc(r.script))}
          ${kv("Invented tokens", esc(r.invented_tokens) + (r.invented_examples ? ` (${esc(r.invented_examples)})` : ""))}
          ${kv("Junk tokens", esc(r.junk_tokens))}${kv("Notes", esc(r.notes))}
          ${kv("Earlier run", c.previous_result ? pill(c.previous_result) : "")}</dl>` : ""}
      </div>
    </div>
    ${t.ocr_text !== null ? `<h4>${esc(D3.data.engine || "OCR")} text vs. ground truth <span class="legend"><del>missing</del> <ins>extra</ins> <span class="rep-gt">expected</span>→<span class="rep-ocr">read</span></span></h4><div class="diff">${diff}</div>`
      : '<p class="hint">This image has not been processed by OCR yet.</p>'}
  </div>`;
  $("#d3-detail").scrollIntoView({ behavior: "smooth", block: "start" });
}

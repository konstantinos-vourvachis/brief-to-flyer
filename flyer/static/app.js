"use strict";
// All server text is inserted with textContent / value, never innerHTML.
const $ = (id) => document.getElementById(id);
const FIELDS = [
  ["title", "Title"], ["date", "Date"], ["start_time", "Start time"], ["end_time", "End time"],
  ["venue", "Venue"], ["address", "Address"], ["city", "City"], ["price", "Price / entry"], ["contact", "Contact"],
];
const NEEDED = { title: "title", date: "date", start_time: "start_time", location: "venue" };
let state = { design: null, issues: [], questions: [], can_export: false };
let changed = new Set();
let busy = 0;

function el(tag, attrs = {}, text) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  if (text !== undefined) e.textContent = text;
  return e;
}

async function api(path, body) {
  const r = await fetch(path, body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  if (r.headers.get("content-type")?.includes("application/json")) return { status: r.status, data: await r.json() };
  return { status: r.status, blob: await r.blob(), headers: r.headers };
}

function setState(data) {
  state = { ...state, design: data.design, issues: data.issues, questions: data.questions, can_export: data.can_export };
  render();
}

function render() {
  const d = state.design;
  $("fields").replaceChildren();
  $("questions").hidden = true;
  if (!d) return;
  const needed = new Set(state.questions.map((q) => q.field));
  for (const [key, label] of FIELDS) {
    const wrap = el("div", { class: "field" + (changed.has(`event.${key}`) ? " changed" : "") +
      (needed.has(key) || (key === "venue" && needed.has("location")) ? " needed" : "") });
    wrap.append(el("label", { for: `f-${key}` }, label));
    const input = el("input", { type: "text", id: `f-${key}`, maxlength: "160" });
    input.value = d.event[key] ?? "";
    input.addEventListener("change", () => edit([input.value.trim() === "" ? { op: "clear", path: `event.${key}` } : { op: "set", path: `event.${key}`, value: input.value }]));
    wrap.append(input);
    $("fields").append(wrap);
  }
  const dw = el("div", { class: "field" }); dw.append(el("label", {}, "Details"));
  const box = el("div");
  d.event.details.forEach((t, i) => {
    const row = el("div", { class: "detail" + (changed.has(`event.details[${i}]`) ? " changed" : "") });
    const inp = el("input", { type: "text", maxlength: "300", "aria-label": `Detail ${i + 1}` }); inp.value = t;
    inp.addEventListener("change", () => edit([inp.value.trim() === "" ? { op: "remove_detail", index: i } : { op: "set_detail", index: i, value: inp.value }]));
    const rm = el("button", { type: "button", title: "Remove" }, "×");
    rm.addEventListener("click", () => edit([{ op: "remove_detail", index: i }]));
    row.append(inp, rm); box.append(row);
  });
  const add = el("input", { type: "text", placeholder: "+ add a detail line, press Enter", maxlength: "300" });
  add.addEventListener("keydown", (e) => { if (e.key === "Enter" && add.value.trim()) edit([{ op: "add_detail", value: add.value }]); });
  box.append(add); dw.append(box); $("fields").append(dw);

  const tpl = el("select", { id: "f-template" });
  for (const t of ["band", "frame"]) { const o = el("option", { value: t }, t === "band" ? "Band (bold, modern)" : "Frame (centred, serif)"); if (d.template === t) o.selected = true; tpl.append(o); }
  tpl.addEventListener("change", () => edit([{ op: "set", path: "template", value: tpl.value }]));
  const tw = el("div", { class: "field" + (changed.has("template") ? " changed" : "") }); tw.append(el("label", { for: "f-template" }, "Template"), tpl);
  $("fields").append(tw);

  const cw = el("div", { class: "field" }); cw.append(el("label", {}, "Colours"));
  const cs = el("div", { class: "row" }); cs.style.marginTop = "0";
  for (const k of ["primary", "accent", "ink"]) {
    const c = el("input", { type: "color", "aria-label": k, title: k }); c.value = d.theme[k];
    c.addEventListener("change", () => edit([{ op: "set", path: `theme.${k}`, value: c.value }]));
    cs.append(c, el("small", {}, k));
  }
  cw.append(cs); $("fields").append(cw);

  const sw = el("div", { class: "field" }); sw.append(el("label", { for: "f-size" }, "Title size (pt)"));
  const sz = el("input", { type: "number", id: "f-size", min: "12", max: "72", step: "1", placeholder: "auto" });
  sz.value = d.layout.title_size_pt ?? "";
  sz.addEventListener("change", () => edit([{ op: "set", path: "layout.title_size_pt", value: sz.value === "" ? null : Number(sz.value) }]));
  sw.append(sz); $("fields").append(sw);

  // questions for missing essentials
  const q = $("questions");
  if (state.questions.length) {
    q.hidden = false; q.replaceChildren(el("b", {}, "Before this can be exported I need:"));
    for (const item of state.questions) {
      const target = item.field === "location" ? "venue" : item.field;
      const lab = el("label", { for: `q-${item.field}` }, item.question);
      const row = el("div", { class: "row" });
      const inp = el("input", { type: "text", id: `q-${item.field}`, maxlength: "160" });
      const ok = el("button", { type: "button" }, "Set");
      const go = () => {
        if (!inp.value.trim()) return;
        const path = item.field === "location" ? "event.venue" : `event.${target}`;
        edit([{ op: "set", path, value: inp.value }]);
      };
      ok.addEventListener("click", go); inp.addEventListener("keydown", (e) => { if (e.key === "Enter") go(); });
      row.append(inp, ok);
      if (item.field === "location") {
        ok.textContent = "Set as venue";
        const city = el("button", { type: "button" }, "Set as city");
        city.addEventListener("click", () => { if (inp.value.trim()) edit([{ op: "set", path: "event.city", value: inp.value }]); });
        row.append(city);
      }
      q.append(lab, row);
    }
  }

  const iss = $("issues"); iss.replaceChildren();
  for (const i of state.issues) {
    const row = el("div", { class: `issue ${i.severity}` }); row.append(el("b", {}, i.severity), document.createTextNode(i.message)); iss.append(row);
  }
  if (!state.issues.length) iss.append(el("div", { class: "issue info" }, "No issues."));
  $("export").disabled = !state.can_export;
  $("export-note").textContent = state.can_export ? "All blocking checks passed." : "Export is blocked until the red items are resolved.";
  refreshPreview();
}

async function refreshPreview() {
  const mine = ++busy;
  const r = await api("/api/preview", { design: state.design });
  if (mine !== busy || !r.blob) return;
  const old = $("preview").src; $("preview").src = URL.createObjectURL(r.blob);
  if (old.startsWith("blob:")) URL.revokeObjectURL(old);
}

function showChanges(changes) {
  const box = $("changes");
  changed = new Set(changes.map((c) => c.path));
  if (!changes.length) { box.hidden = true; return; }
  box.hidden = false; box.replaceChildren(el("b", {}, `Changed ${changes.length} field${changes.length > 1 ? "s" : ""}; everything else is untouched:`));
  for (const c of changes) {
    const line = el("div"); line.append(el("code", {}, c.path), document.createTextNode(`: ${c.before === undefined || c.before === null ? "(empty)" : c.before} → ${c.after === undefined || c.after === null ? "(empty)" : c.after}`)); box.append(line);
  }
}

async function edit(ops, instruction) {
  const body = instruction ? { design: state.design, instruction, use_llm: $("use-llm").checked } : { design: state.design, ops };
  const { data } = await api("/api/edit", body);
  if (data.error && !data.design) { $("followup-msg").textContent = data.error; return; }
  $("followup-msg").textContent = data.error || data.question || (data.changes.length ? "" : "No change.");
  showChanges(data.changes);
  setState(data);
}

$("generate").addEventListener("click", async () => {
  const { data } = await api("/api/extract", { brief: $("brief").value, use_llm: $("use-llm").checked });
  if (data.error && !data.design) { $("notes").textContent = data.error; return; }
  $("notes").textContent = `Engine: ${data.engine}. ` + data.notes.join(" ");
  $("engine").textContent = data.engine === "llm" ? "LLM extraction" : "offline rules";
  showChanges([]); setState(data);
});
$("sample").addEventListener("click", async () => {
  const { data } = await api("/api/sample");
  $("brief").value = data.brief; $("notes").textContent = data.notes.join(" "); $("engine").textContent = "offline sample";
  showChanges([]); setState(data);
});
$("apply").addEventListener("click", () => { const t = $("followup").value.trim(); if (t && state.design) edit(null, t).then(() => { $("followup").value = ""; }); });
$("followup").addEventListener("keydown", (e) => { if (e.key === "Enter") $("apply").click(); });
$("export").addEventListener("click", async () => {
  const r = await api("/api/export", { design: state.design });
  if (r.blob) {
    const a = el("a", { href: URL.createObjectURL(r.blob), download: "flyer-A5.pdf" }); document.body.append(a); a.click(); a.remove();
  } else {
    $("export-note").textContent = "Export refused: " + (r.data.issues || []).filter((i) => i.severity === "error").map((i) => i.message).join(" ");
  }
});
api("/api/config").then(({ data }) => {
  $("use-llm").disabled = !data.llm;
  $("llm-note").textContent = data.llm ? `(${data.model})` : "(off: set ANTHROPIC_API_KEY)";
});

"use strict";
// The masking app's page. Talks only to the program (window.pywebview.api); nothing leaves this computer.
// The review window, keyboard first: ↓ ↑ masked values, ← → their places, Space shows a false mask as
// real text (or hides it again), Z undo, / search, ? help, Esc back. Added here: N next mask not looked at,
// M hides selected text the model missed (type with 1-6). The program remembers all of it between sessions.

const TYPES = { ASMUO: "Asmenys", ORGANIZACIJA: "Organizacijos", VIETA: "Vietos", ADRESAS: "Adresai",
  KODAS: "Kodai ir kontaktai", DATA: "Datos", KITA: "Kita" };
const KEYS = [["↓ ↑", "kita / ankstesnė žymė"], ["← →", "kitos tos žymės vietos"], ["/", "ieškoti"],
  ["Tarpas", "rodyti / maskuoti"], ["N", "kita neperžiūrėta"]];  // Z (undo), M and Esc work too, without a line here (user)
const ADD = ["ASMUO", "ORGANIZACIJA", "VIETA", "ADRESAS", "KODAS", "KITA"];  // types for an added mask, keys 1-6
const S = { view: "files", files: [], busy: false, note: null, rv: null, R: null, help: true, un: null };

function el(tag, props, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (k === "on") for (const [e, f] of Object.entries(v)) n.addEventListener(e, f);
    else if (k in n && k !== "list") n[k] = v; else n.setAttribute(k, v);
  }
  n.append(...kids.flat(9).filter((x) => x !== null && x !== undefined && x !== false));
  return n;
}
const api = () => window.pywebview.api;
async function call(name, ...args) {
  try { return await api()[name](...args); }
  catch (e) { S.note = { kind: "bad", text: "Klaida: " + (e && e.message || e) }; render(); return null; }
}
const typeOf = (l) => l.slice(1).split(" ")[0];

// -- files ------------------------------------------------------------------------------------------------
// Lithuanian plural: 1 failas, 2 failai, 10 failų, 21 failas.
const lt = (n, one, few, many) => n % 10 === 1 && n % 100 !== 11 ? one : n % 10 >= 2 && n % 10 <= 9 && (n % 100 < 10 || n % 100 > 20) ? few : many;
const STATUS = {
  laukia: ["Laukia eilėje", "wait", ""],
  maskuojama: ["Maskuojama…", "busy", ""],
  "paruošta": ["Paruošta", "ok", ""],
  "reikia OCR": ["Skenuotas dokumentas", "bad", "Skenuotų dokumentų atpažinimas (OCR) galimas kitose programos versijose."],
  "nepavyko": ["Nepavyko perskaityti", "bad", "Failas gali būti pažeistas, užšifruotas arba netinkamo formato."],
  "netinkamas": ["Netinkamas formatas", "bad", "Tinka DOCX, PDF, ADOC, DOC, RTF ir TXT."],
};
const FORMATS = "DOCX, PDF, ADOC, DOC, RTF, TXT (skenuoti dokumentai – kitose programos versijose)";
function setState(s) { Object.assign(S, { files: s.files, remembered: s.remembered, labels: s.labels, seen: s.seen }); }
async function refresh() { const s = await call("state"); if (s) { setState(s); render(); } return s; }
async function addFiles() { const s = await call("add_files"); if (s) { setState(s); render(); maskAll(); } }
window.filesAdded = async () => { await refresh(); maskAll(); };  // files dropped on the window (paths come through Python)
async function removeFile(id) { const s = await call("remove_file", id); if (s) { setState(s); render(); } }
async function forget() { S.forgetAsk = false; S.R = null; S.un = null; const s = await call("forget"); if (s) { setState(s); S.note = { kind: "ok", text: "Viskas ištrinta." }; } render(); }
async function maskAll() {  // starts by itself when files are added; one file per call, so the list shows progress
  if (S.busy) return;
  S.busy = true; render();
  for (;;) {
    const next = S.files.find((f) => f.status === "laukia");  // shown as being masked while the call runs
    if (next) { next.status = "maskuojama"; render(); }
    const s = await call("mask_next");
    if (!s) break;
    setState(s);
    if (!s.waiting) break;
    render();
  }
  S.busy = false; render();
}
// An arrow into a tray, drawn (the ⬇ character looked thin, user 2026-12-18).
const DROP_ICON = '<svg viewBox="0 0 48 48" width="48" height="48" fill="none" stroke="currentColor" stroke-width="4" ' +
  'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M24 6v23"/><path d="M13 19l11 11 11-11"/>' +
  '<path d="M7 31v6a5 5 0 0 0 5 5h24a5 5 0 0 0 5-5v-6"/></svg>';
function dropZone(big) {
  return el("div", { className: "drop" + (big ? " big" : "") },
    big ? el("div", { className: "dropicon", innerHTML: DROP_ICON }) : null,
    el("div", { className: "dropline" }, el("span", {}, "Nutempkite dokumentus čia arba"), el("button", { className: big ? "primary" : "", on: { click: addFiles } }, "Pasirinkite failus")),
    big ? el("div", { className: "dim small" }, FORMATS) : null);
}
function fileRow(f) {
  const [label, kind, why] = STATUS[f.status] || [f.status, "", ""];
  return el("div", { className: "frow" },
    el("span", { className: "ficon" }, (f.kind || "?").slice(0, 4).toUpperCase()),
    el("span", { className: "fname", title: f.name }, f.name, f.status === "reikia OCR" ? el("div", { className: "dim small" }, why) : null),
    el("span", { className: "chip " + kind, title: why }, kind === "busy" ? el("span", { className: "spin" }) : null, label),
    el("span", { className: "dim small fmasks" }, f.status === "paruošta" ? f.masks + " " + lt(f.masks, "žymė", "žymės", "žymių") : ""),
    el("span", { className: "factions" },
      f.status === "paruošta" ? el("button", { disabled: S.busy, on: { click: () => openReview(f.id) } }, "Peržiūrėti") : null,
      el("button", { className: "link dim", title: "Pašalinti iš sąrašo ir iš šio kompiuterio",
        on: { click: () => removeFile(f.id) } }, "Pašalinti")));
}
function filesView() {
  if (!S.files.length) return el("div", { className: "page center" },
    el("h2", {}, "Užmaskuokite dokumentus"),
    el("p", { className: "dim lead" }, "Vardai, įmonės, adresai, kodai ir kontaktai pakeičiami žymėmis, pvz. ", el("mark", {}, "[ASMUO k4m]"),
      ". Viskas vyksta šiame kompiuteryje: interneto ryšio nereikia."),
    dropZone(true), notes());
  const done = S.files.filter((f) => f.status === "paruošta").length;
  return el("div", { className: "page narrow" },
    notes(),
    el("div", { className: "flist" }, S.files.map((f) => fileRow(f))),
    dropZone(false),
    done ? el("div", { className: "summary" },
      el("span", {}, done + " " + lt(done, "failas", "failai", "failų") + " · " + S.labels + " " + lt(S.labels, "žymė", "žymės", "žymių") +
        " · peržiūrėta " + S.seen + " iš " + S.labels),
      el("span", { className: "row" },
        el("button", { disabled: S.busy, on: { click: () => openReview() } }, "Peržiūrėti žymes"),
        el("button", { className: "primary", disabled: S.busy || S.saving, on: { click: () => save() } }, S.saving ? "Atsisiunčiama…" : "Atsisiųsti visus"))) : null,
    el("p", { className: "dim small" }, "Failai laikomi šiame kompiuteryje, kol juos pašalinsite. Užmaskavimas niekada nėra visiškai tikslus. " +
      "Programa sąmoningai linkusi paslėpti daugiau, nei reikia. Peržiūroje naudokite klaviatūrą greitam žymių sutvarkymui. " +
      "Duomenys pseudonimizuojami, ne anonimizuojami: ši programa gali atkurti tikras reikšmes, užmaskuotus dokumentus įkėlus atgal."));
}

// -- review ----------------------------------------------------------------------------
async function openReview(fid) {
  const R = await call("review");
  if (!R) return;
  S.R = R; S.view = "review"; S.shown = new Set(R.shown); S.help = R.help !== false;
  S.rv = { fid: fid || (R.files[0] ? R.files[0].id : null), label: null, j: 0, find: "", undo: [], pop: null, jump: true, open: null,
    seen: new Set(R.seen || []), unseen: false, sel: null, types: null };
  const here = fid ? groups().flatMap((g) => g.rows.map(([l]) => l)).find((l) => places(l).some((p) => p.fid === fid)) : null;
  const first = groups()[0];
  if (here) select(here, places(here).findIndex((p) => p.fid === fid), false);
  else if (first) select(first.rows[0][0], 0, false);
  render();
}
function counts() {
  const n = new Map();
  for (const f of S.R.files) for (const p of f.parts) for (const x of p.segs) if (typeof x !== "string") n.set(x[1], (n.get(x[1]) || 0) + 1);
  return n;
}
function places(label) {  // every place of a label: its file, and which of the file's marks it is
  const out = [];
  for (const f of S.R.files) { let i = 0; for (const p of f.parts) for (const x of p.segs) if (typeof x !== "string" && x[1] === label) out.push({ fid: f.id, i: i++ }); }
  return out;
}
function groups() {
  const n = counts(), q = S.rv.find.trim().toLocaleLowerCase("lt");
  const rows = Object.entries(S.R.names).filter(([l, v]) => n.get(l) && (!q || (v + " " + l).toLocaleLowerCase("lt").includes(q))
    && (!S.rv.unseen || !S.rv.seen.has(l) || l === S.rv.label));
  return Object.keys(TYPES).map((type) => ({ type, rows: rows.filter(([l]) => typeOf(l) === type)
    .sort((a, b) => n.get(b[0]) - n.get(a[0]) || a[1].localeCompare(b[1], "lt")) })).filter((g) => g.rows.length);
}
function select(label, j = 0, draw = true) {
  const p = places(label), r = S.rv;
  r.label = label; r.open = typeOf(label); r.pop = null; r.jump = true;
  if (p.length) { r.j = (j + p.length) % p.length; r.fid = p[r.j].fid; }
  if (!r.seen.has(label)) { r.seen.add(label); call("mark_seen", label); }
  if (draw) render();
}
function move(step) {
  const rows = groups().flatMap((g) => g.rows.map(([l]) => l));
  if (!rows.length) return;
  const i = rows.indexOf(S.rv.label);
  select(rows[i < 0 ? 0 : Math.min(rows.length - 1, Math.max(0, i + step))]);
}
function setHelp(on) { S.help = on; render(); call("set_help", on); }
function backToFiles() { S.view = "files"; S.note = null; refresh(); }
function nextUnseen() {
  const rows = groups().flatMap((g) => g.rows.map(([l]) => l)), i = rows.indexOf(S.rv.label);
  const next = rows.slice(i + 1).concat(rows.slice(0, i + 1)).find((l) => !S.rv.seen.has(l));
  if (next) select(next); else { S.note = { kind: "ok", text: "Visos žymės peržiūrėtos." }; render(); }
}
// Hiding text the model missed: select it in the document, then M (or the button), then the type (1-6).
function selected() {
  const s = getSelection(), doc = document.getElementById("rvdoc");
  if (!s || s.isCollapsed || !doc || !doc.contains(s.anchorNode)) return "";
  const t = s.toString().replace(/\s+/g, " ").trim();
  return t.length > 1 && t.length <= 200 ? t : "";
}
function askType(text, x, y) {
  const r = S.rv;
  r.sel = null; r.types = { text, x, y, i: /\d/.test(text) ? ADD.indexOf("KODAS") : 0 };
  getSelection()?.removeAllRanges(); render();
}
async function addMask(typ) {
  const t = S.rv.types; S.rv.types = null;
  const R = await call("add_mask", t.text, typ);
  if (!R) return;
  if (R.error) { S.note = { kind: "bad", text: R.error }; render(); return; }
  S.R = R; S.shown = new Set(R.shown);
  if (R.label) select(R.label, 0, false);
  S.note = { kind: "ok", text: "„" + t.text + "“ paslėpta visuose failuose (ten, kur parašyta taip pat ar didžiosiomis)." };
  render();
}
function toggle(label, undoing) {
  S.shown.has(label) ? S.shown.delete(label) : S.shown.add(label);
  if (!undoing) S.rv.undo.push(label);
  S.rv.pop = null; render();
  call("set_shown", [...S.shown]);
}
function rvKey(e) {
  if (S.view !== "review" || !S.rv || e.altKey) return;
  const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName), r = S.rv, k = e.key;
  if (r.types) {  // choosing the type of an added mask
    e.preventDefault();
    if (/^[1-6]$/.test(k)) addMask(ADD[Number(k) - 1]);
    else if (k === "Enter") addMask(ADD[r.types.i]);
    else if (k === "ArrowDown" || k === "ArrowUp") { r.types.i = (r.types.i + (k === "ArrowDown" ? 1 : ADD.length - 1)) % ADD.length; render(); }
    else if (k === "Escape") { r.types = null; render(); }
    return;
  }
  if (typing) { if (k === "Escape" || k === "Enter") { e.preventDefault(); e.target.blur(); } return; }
  if ((e.metaKey || e.ctrlKey) && k.toLowerCase() !== "z") return;
  const act = {
    ArrowDown: () => move(1), ArrowUp: () => move(-1),
    ArrowRight: () => r.label && select(r.label, r.j + 1), ArrowLeft: () => r.label && select(r.label, r.j - 1),
    " ": () => r.label && toggle(r.label),
    z: () => { const l = r.undo.pop(); if (l) { select(l, 0, false); toggle(l, true); } },
    n: () => nextUnseen(),
    m: () => { const t = selected() || (r.sel && r.sel.text); if (t) askType(t, r.sel ? r.sel.x : innerWidth / 3, r.sel ? r.sel.y : 200); },
    "/": () => document.getElementById("rvfind")?.focus(),
    "?": () => setHelp(!S.help),
    Escape: () => { if (r.pop || r.sel) { r.pop = null; r.sel = null; render(); } else backToFiles(); },
  }[k.length === 1 ? k.toLowerCase() : k];
  if (act) { e.preventDefault(); act(); }
}
function segEls(segs) {
  return segs.map((x) => typeof x === "string" ? x
    : S.shown.has(x[1]) ? el("span", { className: "shownph", "data-ph": x[1], title: x[1] + " — rodoma (nemaskuojama)" }, x[0])
    : el("mark", { title: x[1], "data-ph": x[1] }, x[0], el("sup", {}, x[1])));
}
function docPane() {
  const r = S.rv, f = S.R.files.find((x) => x.id === r.fid) || S.R.files[0];
  const pick = el("select", { "aria-label": "Failas", on: { change: () => { r.fid = Number(pick.value); r.pop = null; r.top = true; render(); } } },
    S.R.files.map((x) => el("option", { value: x.id, selected: x.id === r.fid }, x.name)));
  const p = r.label ? places(r.label) : [];
  const bar = r.label ? el("div", { className: "row placebar" },
    el("span", {}, el("strong", {}, S.R.names[r.label] || r.label), " ", el("span", { className: "ref" }, r.label), " " + (r.j + 1) + " iš " + p.length),
    ) : null;
  const body = el("div", { className: "rvdoc", id: "rvdoc", on: { mouseup: (e) => {
    const t = selected();
    if (t) { r.sel = { text: t, x: e.clientX, y: e.clientY }; r.pop = null; const b = document.getElementById("selpop"); b?.remove(); body.parentElement.append(selButton()); }
  }, click: (e) => {
    if (selected()) return;  // a selection: the button above, not a mask click
    if (r.sel) { r.sel = null; document.getElementById("selpop")?.remove(); }
    const hit = e.target.closest("[data-ph]");
    if (!hit) { if (r.pop) { r.pop = null; render(); } return; }
    const l = hit.dataset.ph, i = [...body.querySelectorAll("[data-ph]")].filter((x) => x.dataset.ph === l).indexOf(hit);
    const j = places(l).findIndex((x) => x.fid === r.fid && x.i === i);
    select(l, Math.max(0, j), false); r.jump = false; r.pop = { x: e.clientX, y: e.clientY, label: l }; render();
  } } }, f ? f.parts.map((part) => [f.parts.length > 1 ? el("h3", {}, part.title) : null, el("pre", {}, ...segEls(part.segs))]) : null);
  const pop = r.pop ? el("button", { className: "pop primary", id: "rvpop", on: { click: () => toggle(r.pop.label) } },
    S.shown.has(r.pop.label) ? "Maskuoti" : "Rodyti") : null;
  const types = r.types ? el("div", { className: "menu", id: "typemenu", style: "left:" + Math.min(innerWidth - 260, r.types.x) + "px;top:" + Math.min(innerHeight - 260, r.types.y + 12) + "px" },
    el("div", { className: "dim" }, "Paslėpti „" + r.types.text.slice(0, 40) + "“ kaip:"),
    ADD.map((typ, i) => el("button", { className: i === r.types.i ? "primary" : "", on: { click: () => addMask(typ) } }, (i + 1) + "  " + TYPES[typ])),
    el("span", { className: "dim" }, "1–6 arba Enter; Esc – atšaukti")) : null;
  const help = S.help ? el("div", { className: "rvhelp" },
    el("div", { className: "rvhelphead" }, el("strong", {}, "Kaip tvarkyti žymes"),
      el("button", { className: "primary", on: { click: () => setHelp(false) } }, "Supratau, slėpti")),
    el("div", { className: "rvkeys" }, KEYS.map(([k, d]) => el("span", {}, el("kbd", {}, k), " " + d))),
    el("div", { className: "dim small" }, "Maskuoti rankiniu būdu: pele spustelėkite paryškintą žodį, tada dar kartą toje pačioje vietoje. Praleistą žodį pažymėkite ir spauskite M.")) : null;
  return el("section", { className: "rvleft" },
    help,
    el("div", { className: "rvbar" }, pick, el("span", { className: "row" },
      S.help ? null : el("button", { on: { click: () => setHelp(true) } }, "Pagalba (?)"),
      el("button", { className: "primary", disabled: S.saving, title: "Atsisiųsti šį užmaskuotą dokumentą", on: { click: () => save(S.rv.fid) } },
        S.saving ? "Atsisiunčiama…" : "Atsisiųsti"))),
    notes(), bar, body, pop, types);
}
function selButton() {
  const r = S.rv;
  return el("button", { className: "pop", id: "selpop", style: "left:" + Math.min(innerWidth - 200, r.sel.x) + "px;top:" + (r.sel.y + 14) + "px",
    on: { mousedown: (e) => e.preventDefault(), click: () => askType(r.sel.text, r.sel.x, r.sel.y) } }, "Paslėpti (M)");
}
function listPane() {
  const r = S.rv, n = counts(), gs = groups();
  const find = el("input", { id: "rvfind", placeholder: "Ieškoti (/)", value: r.find,
    on: { input: () => { r.find = find.value; render(); document.getElementById("rvfind")?.focus(); } } });
  const row = ([l, v]) => el("div", { className: "rvrow" + (l === r.label ? " cur" : "") + (S.shown.has(l) ? " shown" : ""), title: l,
    on: { click: () => select(l) } },
    el("span", { className: "tick" }, r.seen.has(l) ? "✓" : ""), el("span", { className: "val" }, v), el("span", { className: "n" }, String(n.get(l))),
    el("button", { on: { click: (e) => { e.stopPropagation(); select(l, 0, false); toggle(l); } } }, S.shown.has(l) ? "Maskuoti" : "Rodyti"));
  const group = (g) => {
    const open = r.find.trim() || r.open === g.type, k = g.rows.filter(([l]) => r.seen.has(l)).length;
    return el("div", { className: "rvgroup" },
      el("button", { className: "rvhead", on: { click: () => { if (open && !r.find.trim()) { r.open = null; render(); } else select(g.rows[0][0]); } } },
        el("span", {}, (open ? "▾ " : "▸ ") + TYPES[g.type] + " (" + g.rows.length + ")"), el("span", { className: "dim" }, "peržiūrėta " + k + " iš " + g.rows.length)),
      open ? g.rows.map(row) : null);
  };
  const only = el("label", { className: "row dim" }, el("input", { type: "checkbox", checked: r.unseen,
    on: { change: () => { r.unseen = !r.unseen; render(); } } }), "tik nepatikrintos žymės");
  return el("aside", { className: "rvlist", id: "rvlist" }, find, only, gs.length ? gs.map(group) : el("p", { className: "dim" }, r.unseen ? "Visos žymės peržiūrėtos." : "Nieko nepaslėpta."));
}
async function save(fid) {  // one file (from the review) or all of them (from the files screen)
  S.saving = true; render();
  const r = fid ? await call("save_one", fid) : await call("save");
  S.saving = false;
  if (!r) return render();
  if (r.saved) S.note = { kind: "ok", text: "Atsisiųsta į " + r.folder + ": " + r.saved.join(", ") + "." };
  else if (r.error) S.note = { kind: "bad", text: r.error };
  else S.note = null;
  render();
}
function notes() {
  const n = S.note;
  if (!n) return null;
  return el("div", { className: "note " + (n.kind === "ok" ? "" : n.kind) }, n.text,
    el("button", { className: "link", on: { click: () => { S.note = null; render(); } } }, "✕"));
}

// -- unmask -----------------------------------------------------------------------------------------------
// Restore (user, 2026-12-18): pasted text first (used most), files below; files work like on the Maskuoti tab
// (add or drop, listed at once, download when wanted, one or all). The page's list comes from api.restored (kept until the program closes).
async function restoreFiles() { const r = await call("restore_files"); if (r) { S.un.files = r.files || S.un.files; S.un.err = r.error || null; render(); } }
window.restoredAdded = async () => { const f = await call("restored"); if (f && S.un) { S.un.files = f; render(); } };
async function removeRestored(id) { const r = await call("remove_restored", id); if (r) { S.un.files = r.files; render(); } }
async function saveRestored(id) {
  S.saving = true; render();
  const r = await call("save_restored", id ?? null);
  S.saving = false;
  if (r && r.saved) S.note = { kind: "ok", text: "Atsisiųsta: " + r.saved.join(", ") };
  else if (r && r.error) S.note = { kind: "bad", text: r.error };
  render();
}
function restoredRow(f) {
  const ok = !f.error;
  return el("div", { className: "frow" },
    el("span", { className: "ficon" }, f.name.split(".").pop().slice(0, 4).toUpperCase()),
    el("span", { className: "fname", title: f.name }, ok ? f.out : f.name,
      el("div", { className: "dim small" }, ok ? "iš " + f.name : f.error),
      ok && f.unknown.length ? el("div", { className: "small warnline" }, "Programa nežino šių žymių: " + f.unknown.join(", ")) : null),
    el("span", { className: "chip " + (ok ? "ok" : "bad") }, ok ? "Atkurta" : "Nepavyko"),
    el("span", { className: "dim small fmasks" }, ok ? f.places + " " + lt(f.places, "vieta", "vietos", "vietų") : ""),
    el("span", { className: "factions" },
      ok ? el("button", { disabled: S.saving, on: { click: () => saveRestored(f.id) } }, "Atsisiųsti") : null,
      el("button", { className: "link dim", title: "Pašalinti iš sąrašo", on: { click: () => removeRestored(f.id) } }, "Pašalinti")));
}
async function unmaskView() {
  const u = S.un || (S.un = { text: "", res: null, info: null, files: null, err: null });
  if (!u.info) { u.info = await call("map_info"); render(); }
  if (!u.files) { u.files = await call("restored") || []; }
  const area = el("textarea", { className: "paste", placeholder: "Įklijuokite DI atsakymą su žymėmis, pvz. [ASMUO k4m]…", value: u.text,
    on: { input: () => { u.text = area.value; } } });
  const run = async () => { u.res = await call("unmask_text", u.text, {}); render(); };
  const info = u.info ? (u.info.loaded ? "Programa prisimena " + u.info.placeholders + " " + lt(u.info.placeholders, "žymę", "žymes", "žymių") + ": jas galima atkurti."
    : "Žymių dar nėra: pirmiausia užmaskuokite failus.") : "";
  const out = u.res && u.res.text ? el("div", { className: "out", id: "unout" }, u.res.text) : null;
  const ready = u.files.filter((f) => !f.error).length;
  const zone = el("div", { className: "drop restore" },
    el("div", { className: "dropline" }, el("span", {}, "Nutempkite užmaskuotus dokumentus čia arba"),
      el("button", { on: { click: restoreFiles } }, "Pasirinkite failus")),
    u.files.length ? null : el("div", { className: "dim small" }, "DOCX ir TXT failai, išsaugoti šia programa: tikros reikšmės grąžinamos į jų vietas."));
  return el("div", { className: "page narrow" },
    el("p", { className: "dim" }, info),
    notes(),
    area,
    el("div", { className: "row textactions" }, el("button", { className: "primary", on: { click: run } }, "Atkurti tekstą"),
      u.res && u.res.text ? el("button", { on: { click: () => navigator.clipboard.writeText(u.res.text) } }, "Kopijuoti") : null),
    u.res && u.res.error ? el("div", { className: "note bad" }, u.res.error) : null,
    u.res && u.res.unknown && u.res.unknown.length ? el("div", { className: "note warn" }, "Programa nežino šių žymių: " + u.res.unknown.join(", ")) : null,
    out,
    el("div", { className: "or" }, "arba atkurkite failus"),
    u.err ? el("div", { className: "note bad" }, u.err) : null,
    u.files.length ? el("div", { className: "flist" }, u.files.map(restoredRow)) : null,
    zone,
    ready ? el("div", { className: "summary" },
      el("span", {}, ready + " " + lt(ready, "atkurtas failas", "atkurti failai", "atkurtų failų")),
      el("button", { className: "primary", disabled: S.saving, on: { click: () => saveRestored() } }, S.saving ? "Atsisiunčiama…" : "Atsisiųsti visus")) : null);
}

// -- page -------------------------------------------------------------------------------------------------
function topBar() {
  const tab = (v, name) => el("button", { className: "tab" + (S.view === v || (v === "files" && S.view === "review") ? " on" : ""),
    on: { click: () => { if (v === "files" && S.view === "review") return backToFiles(); S.view = v; S.note = null; if (S.un) S.un.info = null; render(); } } }, name);
  const right = S.view === "review" ? el("button", { on: { click: backToFiles } }, "Atgal (Esc)")
    : S.view === "files" && (S.files.length || S.remembered) ? el("button", { title: "Ištrina visus failus, žymes, peržiūros pasirinkimus ir pridėtus žodžius",
      on: { click: () => { S.forgetAsk = true; render(); } } }, "Pradėti iš naujo") : null;
  return el("div", { className: "top" }, el("h1", {}, "Dokumentų pseudonimizavimas"), tab("files", "Maskuoti"), tab("unmask", "Atkurti"),
    el("span", { style: "flex:1" }), right);
}
// The confirmation before "Pradėti iš naujo": a dialog over a dimmed page; Esc, "Atšaukti" or a click beside it closes it.
function closeDialog() { S.forgetAsk = false; render(); }
function forgetDialog() {
  if (!S.forgetAsk) return null;
  return el("div", { className: "overlay", id: "dialog", on: { click: (e) => { if (e.target.id === "dialog") closeDialog(); } } },
    el("div", { className: "dialog", role: "dialog", "aria-modal": "true", "aria-labelledby": "dialogtitle" },
      el("h2", { id: "dialogtitle" }, "Pradėti iš naujo?"),
      el("p", {}, "Bus ištrinti visi įkelti dokumentai, jų užmaskuotos versijos ir programos atmintis: žymės, peržiūros pasirinkimai ir rankiniu būdu pridėti žodžiai."),
      el("p", { className: "dim" }, "To atšaukti nebus galima."),
      el("div", { className: "actions" },
        el("button", { id: "dialogcancel", on: { click: closeDialog } }, "Atšaukti"),
        el("button", { className: "danger", on: { click: forget } }, "Ištrinti viską"))));
}
async function render() {
  const app = document.getElementById("app");
  if (S.view === "review" && S.R) {
    const keep = (id) => { const n = document.getElementById(id); return n ? n.scrollTop : 0; };
    const dTop = keep("rvdoc"), lTop = keep("rvlist");
    app.replaceChildren(topBar(), el("div", { className: "review" }, docPane(), listPane()));
    const r = S.rv, doc = document.getElementById("rvdoc"), list = document.getElementById("rvlist");
    doc.scrollTop = r.top ? 0 : dTop; list.scrollTop = lTop; r.top = false;
    if (r.label) {
      const p = places(r.label)[r.j], marks = [...doc.querySelectorAll("[data-ph]")].filter((x) => x.dataset.ph === r.label);
      marks.forEach((x) => x.classList.add("sel"));
      const cur = p && p.fid === r.fid ? marks[p.i] : null;
      if (cur) { cur.classList.add("cur"); if (r.jump) cur.scrollIntoView({ block: "center" }); }
      const row = list.querySelector(".rvrow.cur");
      if (row && r.jump) row.scrollIntoView({ block: "nearest" });
    }
    r.jump = false;
    const pop = document.getElementById("rvpop");
    if (pop) {
      pop.style.left = Math.max(4, Math.min(innerWidth - pop.offsetWidth - 4, r.pop.x - pop.offsetWidth / 2)) + "px";
      pop.style.top = Math.max(4, Math.min(innerHeight - pop.offsetHeight - 4, r.pop.y - pop.offsetHeight / 2)) + "px";
    }
    return;
  }
  if (S.view === "unmask") { app.replaceChildren(topBar(), await unmaskView()); return; }
  app.replaceChildren(topBar(), filesView(), ...[forgetDialog()].filter(Boolean));  // the files view draws its own notes
  document.getElementById("dialogcancel")?.focus();  // the safe answer is the one Enter gives
}
// Esc closes the dialog; a click beside a review pop-up (the type menu, Rodyti/Maskuoti, Paslėpti) closes it.
document.addEventListener("keydown", (e) => {
  if (S.forgetAsk && e.key === "Escape") { e.preventDefault(); e.stopImmediatePropagation(); closeDialog(); }
}, true);
document.addEventListener("click", (e) => {
  const r = S.rv, inside = (id) => e.target.closest && e.target.closest("#" + id);
  if (S.view !== "review" || !r) return;
  let change = false;
  if (r.types && !inside("typemenu")) { r.types = null; change = true; }
  if (r.pop && !inside("rvpop") && !inside("rvdoc")) { r.pop = null; change = true; }  // in the document its own handler decides
  if (r.sel && !inside("selpop") && !inside("rvdoc")) { r.sel = null; document.getElementById("selpop")?.remove(); }
  if (change) render();
}, true);
// Text size: Ctrl (Cmd on macOS) with + / - / 0, or with the mouse wheel; the app remembers it (api.text_size).
// Every size in style.css is relative to the root's font size, so pop-ups and positions stay right.
function setTextSize(px, save = true) {
  px = Math.min(28, Math.max(14, px));
  document.documentElement.style.fontSize = px + "px";
  if (save) call("set_text_size", px);
}
const textSize = () => parseFloat(getComputedStyle(document.documentElement).fontSize) || 18;
document.addEventListener("keydown", (e) => {
  if (!(e.ctrlKey || e.metaKey) || e.altKey) return;
  const step = { "+": 2, "=": 2, "-": -2, "_": -2 }[e.key] ?? ({ NumpadAdd: 2, NumpadSubtract: -2 }[e.code]);
  if (step) setTextSize(textSize() + step);
  else if (e.key === "0" || e.code === "Numpad0") setTextSize(18);
  else return;
  e.preventDefault(); e.stopImmediatePropagation();
}, true);
document.addEventListener("wheel", (e) => {
  if (!e.ctrlKey) return;
  e.preventDefault();
  setTextSize(textSize() + (e.deltaY < 0 ? 2 : -2));
}, { passive: false, capture: true });
document.addEventListener("keydown", rvKey);
window.addEventListener("pywebviewready", async () => {
  setTextSize(await call("text_size") || 18, false);
  const s = await refresh(); if (s && s.waiting) maskAll();
});

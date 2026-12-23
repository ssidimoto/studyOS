"use strict";
/* course-quiz — notes.js : plusieurs notes par cours, dans une fenêtre « Notes » devant la page (comme le visualiseur de slides),
   à côté de la cheat sheet. API serveur : scripts/notes.py (/api/courses/<slug>/notes…), contrat dans schema.md, « Notes d'un cours ».

   La cheat sheet est une note comme les autres pour l'interface (id « cheat » : épinglée pour toujours, ni renommée ni supprimée) ;
   son rangement par Claude (« Add to cheat sheet ») reste dans cheatsheet.js, que ce module appelle (CQ.sheet).

   Trois parties :
   1. fonctions pures (exportées pour les tests node) : étiquettes, recherche, tri, dates, titre suggéré ;
   2. la fenêtre : colonne de notes (recherche, étiquettes, épingles) + la note (lecture, édition avec révision, conflits) ;
   3. « Add to… » : menu du clic droit (avec sous-menu), barre qui apparaît sous une sélection, sélecteur de note, nouvelle note. */

(() => {

// ------------------------------------------------------------------ fonctions pures

const TAG_MAX = 30;
const MAX_TEXT = 8000;                                      // caractères d'un extrait (limite du serveur)

/** Étiquette normalisée comme le fait le serveur : sans « # », minuscules, espaces → « - », rien d'autre que a-z 0-9 -. */
const normTag = (s) => String(s || "").trim().replace(/^#+/, "").toLowerCase().replace(/\s+/g, "-").replace(/[^a-z0-9-]/g, "")
  .replace(/-+/g, "-").replace(/^-|-$/g, "").slice(0, TAG_MAX);

/** Texte brut d'un morceau de Markdown (gras, surlignage, liens, titres, formules sans leurs $). */
const plainMd = (s) => String(s || "").replace(/\\\$/g, "\u0001").replace(/\*\*|==|`/g, "").replace(/(^|[^*\w])\*(?!\s)(.+?)(?<!\s)\*/g, "$1$2")
  .replace(/\[([^\]]+)\]\([^)]+\)/g, "$1").replace(/^\s*#+\s*/gm, "").replace(/\$\$?([^$]+)\$\$?/g, "$1").replace(/\u0001/g, "$");

const trunc = (s, n) => { const t = String(s); return t.length > n ? `${t.slice(0, n - 1)}…` : t; };

/** Une ligne de résumé pour la colonne : la première puce (sans la balise de provenance `*(W04 · B6)*` finale), sinon la première ligne. */
function snippetOf(note) {
  const lines = String(note.markdown || "").split("\n");
  const bullet = lines.find((l) => /^\s*[-*]\s/.test(l));
  if (bullet) return plainMd(bullet.replace(/^\s*[-*]\s+/, "").replace(/\s*\*\([^()*]*\)\*\s*$/, ""));
  const first = lines.find((l) => l.trim());
  return first ? plainMd(first) : "Empty note";
}

/** La même ligne en Markdown, pour l'aperçu RENDU (formules, gras, code) : sans marque de titre, de puce ni de lien, une case à
 *  cocher devient ☐ / ☑, et une formule `$$` sur plusieurs lignes tient sur une seule. */
function snippetMd(note) {
  const lines = String(note.markdown || "").split(/\r?\n/).filter((l) => l.trim() && !/^\s*(```|~~~|\|?[-:| ]+\|?\s*$)/.test(l));
  const bullet = lines.findIndex((l) => /^\s*[-*]\s/.test(l));
  const at = Math.max(bullet, 0);
  let line = (lines[at] || "").trim();
  if (line.startsWith("$$") && line.indexOf("$$", 2) < 0) {
    const end = lines.findIndex((l, i) => i > at && l.includes("$$"));
    if (end > at) line = lines.slice(at, end + 1).map((l) => l.trim()).join(" ");
  }
  if (bullet >= 0) line = line.replace(/^[-*]\s+/, "").replace(/\s*\*\([^()*]*\)\*\s*$/, "");
  if (line.startsWith("|")) line = line.split(/(?<!\\)\|/).map((c) => c.trim()).filter(Boolean).join(" · ");
  line = line.replace(/^(#{1,6}|>)\s+/, "").replace(/^\[ \](?=\s|$)/, "☐").replace(/^\[[xX]\](?=\s|$)/, "☑")
    .replace(/\[([^\]]+)\]\((?:<[^>]*>|[^()\s]*)\)/g, "$1").replace(/\$\$(.+?)\$\$/g, (m, tex) => `$${tex.trim()}$`);
  return line || "Empty note";
}

/** « #exam concepts vrin » → {tags: ["exam"], words: ["concepts", "vrin"]} : #étiquette = filtre par préfixe, le reste = titre ou texte. */
function parseQuery(q) {
  const toks = String(q || "").trim().split(/\s+/).filter(Boolean);
  return { tags: toks.filter((t) => t.length > 1 && t[0] === "#").map((t) => t.slice(1).toLowerCase()),
    words: toks.filter((t) => t[0] !== "#").map((t) => t.toLowerCase()) };
}
const hasQuery = (p) => p.tags.length > 0 || p.words.length > 0;

function matchesQuery(note, p) {
  const title = String(note.title || "").toLowerCase(), body = plainMd(note.markdown).toLowerCase();
  return p.tags.every((t) => (note.tags || []).some((x) => x.startsWith(t))) && p.words.every((w) => title.includes(w) || body.includes(w));
}

/** Ordre de la colonne : la cheat sheet, puis les épinglées (la dernière épinglée d'abord), puis les autres du plus récent au plus ancien. */
function ordered(notes) {
  const when = (n) => Date.parse(n.updated_at || "") || 0;
  const key = (n) => (n.cheat ? 1e9 : n.pinned ? 1e6 + (n.pin_at || 0) : 0);
  return [...notes].sort((a, b) => key(b) - key(a) || when(b) - when(a));
}

function tagCounts(notes) {
  const m = {};
  for (const n of notes) for (const t of n.tags || []) m[t] = (m[t] || 0) + 1;
  return m;
}

const dayOf = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
/** « Today, 14:12 » · « Yesterday » · « 21 Dec » (avec l'année si ce n'est pas la nôtre). */
function whenLabel(iso, now = new Date()) {
  const d = new Date(iso);
  if (!iso || Number.isNaN(d.getTime())) return "";
  const diff = Math.round((dayOf(now) - dayOf(d)) / 864e5);
  if (diff === 0) return `Today, ${d.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" })}`;
  if (diff === 1) return "Yesterday";
  return `${d.toLocaleDateString("en-GB", { day: "numeric", month: "short" })}${d.getFullYear() !== now.getFullYear() ? ` ${d.getFullYear()}` : ""}`;
}
/** « Monday 14 December 2026 · 09:12 ». */
function longDate(iso) {
  const d = new Date(iso);
  if (!iso || Number.isNaN(d.getTime())) return "";
  return `${d.toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long", year: "numeric" })} · ${d.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" })}`;
}

/** Titre proposé pour une nouvelle note créée depuis une sélection : les premiers mots de la première ligne. */
function suggestTitle(text) {
  const line = plainMd(text).split("\n").map((l) => l.replace(/^\s*(?:[-*•]|\d+[.)])\s+/, "").trim()).find(Boolean) || "";
  const words = line.split(/\s+/).slice(0, 6).join(" ").replace(/[.:;,\s]+$/, "");
  return trunc(words, 48) || "Untitled note";
}

/** Provenance écrite après un extrait : « W04 · B6 » (quiz + question), sinon le nom du cours. */
const sourceLabel = (quizLabel, qid, fallback) => [quizLabel, qid].filter(Boolean).join(" · ") || fallback || "";

/** Le même texte avec les mots cherchés entourés de <mark> (découpé AVANT l'échappement : « amp » ne casse pas « &amp; »). */
function highlight(raw, words, esc) {
  if (!words.length) return esc(raw);
  const re = new RegExp(`(${words.map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|")})`, "gi");
  return String(raw).split(re).map((p, i) => (i % 2 ? `<mark>${esc(p)}</mark>` : esc(p))).join("");
}

/** Markdown → {text, from, to} : le texte tel qu'il est AFFICHÉ, sans blancs, avec pour chaque caractère sa plage dans la source.
 *  Une formule compte pour un seul caractère (\u0002). Mêmes délimiteurs que md() (app.js) et sheetToHtml (cheatsheet.js). */
function projectMarkdown(src) {
  const s = String(src), drop = new Uint8Array(s.length), math = new Map();
  let masked = s.split("");
  const hide = (a, b) => { for (let i = a; i < b; i++) drop[i] = 1; };
  const mask = (a, b) => { for (let i = a; i < b; i++) if (masked[i] !== "\n") masked[i] = "\u0001"; };
  const each = (re, fn) => { const str = masked.join(""); let m; while ((m = re.exec(str))) fn(m, m.index, m.index + m[0].length); };
  each(/^(?:[ \t]*>)*[ \t]*(```|~~~)[^\n]*\n([\s\S]*?)(?:^(?:[ \t]*>)*[ \t]*\1[^\n]*$|$(?![\s\S]))/gm, (m, a, b) => {   // bloc de code : contenu littéral
    const start = a + m[0].indexOf("\n") + 1;
    hide(a, start); hide(start + m[2].length, b); mask(a, b);
    const quote = /^(?:[ \t]*>[ \t]?)+/.exec(s.slice(a, b));                        // bloc cité : les « > » de chaque ligne aussi
    if (quote) for (const q of s.slice(start, start + m[2].length).matchAll(/^(?:[ \t]*>[ \t]?)+/gm)) hide(start + q.index, start + q.index + q[0].length);
  });
  const { findTasks } = typeof window !== "undefined" && window.CQ && window.CQ.sheet ? window.CQ.sheet : require("./cheatsheet.js");
  for (const t of findTasks(s)) { hide(t.at, t.at + t.mark.length); mask(t.at, t.at + t.mark.length); }      // affichées en cases, pas en texte
  each(/`([^`\n]+)`/g, (m, a, b) => {
    hide(a, a + 1); hide(b - 1, b); mask(a, b);
    // dans un tableau, « \| » d'un code en ligne s'affiche « | »
    if (/^[ \t]*\|/.test(s.slice(s.lastIndexOf("\n", a) + 1, a))) for (let i = a; i < b - 1; i++) if (s[i] === "\\" && s[i + 1] === "|") hide(i, i + 1);
  });
  each(/\\\$/g, (m, a, b) => { hide(a, a + 1); mask(a, b); });
  const formula = (m, a, b) => { math.set(a, b); hide(a + 1, b); mask(a, b); };
  each(/\$\$[\s\S]+?\$\$/g, formula);
  each(/\$[^$\n]+?\$/g, formula);
  each(/\\[!-\/:-@[-`{-~]/g, (m, a, b) => { hide(a, a + 1); mask(a, b); });         // « \* » s'affiche « * »
  each(/^(?:[ \t]*>[ \t]?)+/gm, (m, a, b) => { hide(a, b); mask(a, b); });                                  // citation
  each(/^[ \t]*(?:(?:\*[ \t]*){3,}|(?:-[ \t]*){3,}|(?:_[ \t]*){3,})$/gm, (m, a, b) => { hide(a, b); mask(a, b); });   // trait
  each(/\[(?:[^\]\n]*)\](\((?:[^()\s]|\([^()\s]*\))*(?:[ \t]+"[^"\n]*")?\))/g, (m, a, b) => {                  // [texte](url)
    const url = b - m[1].length;
    hide(a, a + 1); hide(url - 1, b); mask(a, a + 1); mask(url - 1, b);
  });
  each(/^[ \t]*#{1,6}[ \t]/gm, (m, a, b) => { hide(a, b); mask(a, b); const end = s.indexOf("\n", b), line = s.slice(b, end < 0 ? s.length : end);
    let n = line.length; while (n && /[#\s]/.test(line[n - 1])) n--; hide(b + n, b + line.length); });
  each(/^[ \t]*(?:[-*+]|\d+[.)])[ \t]+/gm, (m, a, b) => { hide(a, b); mask(a, b); });
  each(/^[ \t]*\|?[ \t]*:?-{3,}:?[ \t]*(?:\|[ \t]*:?-{3,}:?[ \t]*)*\|?[ \t]*$/gm, (m, a, b) => { if (m[0].includes("|")) { hide(a, b); mask(a, b); } });
  each(/^[ \t]*\|.*$/gm, (m, a) => { for (let i = 0; i < m[0].length; i++) if (m[0][i] === "|") { if (m[0][i - 1] !== "\\") hide(a + i, a + i + 1); else hide(a + i - 1, a + i); } });
  const pair = (re, open) => each(re, (m, a, b) => { const at = a + (m[1] === undefined ? 0 : m[1].length); hide(at, at + open); hide(b - open, b); mask(at, at + open); mask(b - open, b); });
  pair(/\*\*[^\n]+?\*\*/g, 2);
  pair(/==[^\n]+?==/g, 2);
  pair(/~~[^\n]+?~~/g, 2);
  pair(/(^|[^\w\\])__(?!\s)[^\n]+?(?<!\s)__(?!\w)/gm, 2);
  pair(/(^|[^\w\\])_(?![\s_])[^\n]+?(?<![\s_])_(?!\w)/gm, 1);
  pair(/(^|[^*\w])\*(?!\s)[^\n]+?(?<!\s)\*(?!\*)/gm, 1);
  let text = "";
  const from = [], to = [];
  for (let i = 0; i < s.length; i++) {
    if (math.has(i)) { text += "\u0002"; from.push(i); to.push(math.get(i)); }
    else if (!drop[i] && !/\s/.test(s[i])) { text += s[i]; from.push(i); to.push(i + 1); }
  }
  return { text, from, to };
}

/** Plage source d'une sélection : `before` = texte affiché avant elle, `picked` = texte sélectionné (projetés, sans blancs). Si
 *  l'affichage et la source divergent, l'occurrence la plus proche, sinon le seul emplacement estimé. */
function sourceRange(src, before, picked) {
  const p = projectMarkdown(src);
  let a = before.length;
  if (picked && !p.text.startsWith(picked, a)) {
    let best = -1;
    for (let i = p.text.indexOf(picked); i >= 0; i = p.text.indexOf(picked, i + 1)) if (best < 0 || Math.abs(i - a) < Math.abs(best - a)) best = i;
    if (best >= 0) a = best;
    else picked = "";
  }
  if (a >= p.text.length) return [String(src).length, String(src).length];
  return picked ? [p.from[a], p.to[a + picked.length - 1]] : [p.from[a], p.from[a]];
}

if (typeof module !== "undefined") {
  module.exports = { projectMarkdown, sourceRange, normTag, plainMd, snippetOf, snippetMd, parseQuery, hasQuery, matchesQuery, ordered, tagCounts, whenLabel, longDate, suggestTitle,
    sourceLabel, highlight, trunc, MAX_TEXT, TAG_MAX };
}
if (typeof window === "undefined" || typeof document === "undefined" || !window.CQ) return;

// ------------------------------------------------------------------ navigateur

const CQ = window.CQ;
if (!CQ.sheet || !CQ.ui) { console.error("course-quiz: notes.js needs cheatsheet.js and ui.js"); return; }
const { el, esc } = CQ.h;
const { sheetToHtml, setTask, rangeMarkdown, locate, navAdapter, notify } = CQ.sheet;

const narrow = () => (W && W.frame ? W.frame.isNarrow() : window.innerWidth < 1100);
const load = (k) => { try { return JSON.parse(window.localStorage.getItem(`course-quiz:notes:${k}`)); } catch (_) { return null; } };
const keep = (k, v) => { try { window.localStorage.setItem(`course-quiz:notes:${k}`, JSON.stringify(v)); } catch (_) { /* gardé le temps de la page */ } };
const SV = (inner, cls = "") => `<svg class="ic ${cls}" viewBox="0 0 24 24" aria-hidden="true" focusable="false">${inner}</svg>`;
const IC = {
  sheet: SV('<path d="M7 3h7l5 5v13H7z"/><path d="M14 3v5h5"/><path d="M10 13h6M10 17h6"/>'),
  note: SV('<path d="M4 20h4L19 9l-4-4L4 16z"/><path d="M13.5 6.5l4 4"/>'),
  pin: SV('<path d="M9 4h6l-1 5 3 3v2H7v-2l3-3z"/><path d="M12 14v6"/>'),
  plus: SV('<path d="M12 5v14M5 12h14"/>'),
  panelClose: SV('<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M9 4v16"/><path d="M17 9l-3 3 3 3"/>'),
  panelOpen: SV('<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M9 4v16"/><path d="M14 9l3 3-3 3"/>'),
  search: SV('<circle cx="11" cy="11" r="6"/><path d="M20 20l-4.5-4.5"/>'),
  chev: SV('<path d="M6 9l6 6 6-6"/>'),
  close: SV('<path d="M6 6l12 12M18 6L6 18"/>'),
  more: SV('<circle cx="5" cy="12" r="1.3"/><circle cx="12" cy="12" r="1.3"/><circle cx="19" cy="12" r="1.3"/>', "fill"),
  edit: SV('<path d="M12 20h9"/><path d="M16.5 3.5l4 4L8 20H4v-4z"/>'),
  full: SV('<path d="M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5"/>'),
  tab: SV('<path d="M14 4h6v6"/><path d="M20 4l-9 9"/><path d="M18 14v5H5V6h5"/>'),
  chat: SV('<path d="M4 5h16v11H10l-5 4v-4H4z"/>'),
  clip: SV('<rect x="8" y="3" width="8" height="4" rx="1"/><path d="M8 5H6a2 2 0 00-2 2v12a2 2 0 002 2h12a2 2 0 002-2V7a2 2 0 00-2-2h-2"/>'),
};

const apiUrl = (slug, tail = "") => `/api/courses/${encodeURIComponent(slug)}/notes${tail}`;
const call = (method, url, body) => CQ.sheet.call(method, url, body);
const errorOf = (r) => (r.data && r.data.error) || `HTTP ${r.status}`;

// ---------------------------------------------------------------- notes d'un cours : cache et mutations

const CACHE = new Map();                                    // slug → {at, notes}
const FRESH_MS = 20 * 1000;
const inflight = new Map();                                 // slug → Promise
const kept = new Map();                                     // `${slug}:${id}` → {base, draft} : texte en cours d'édition, jamais enregistré

/** Les notes du cours (cache de 20 s, sinon GET). Rejette avec un Error si le serveur répond une erreur. */
function fetchNotes(slug, { force = false } = {}) {
  const hit = CACHE.get(slug);
  if (!force && hit && Date.now() - hit.at < FRESH_MS) return Promise.resolve(hit.notes);
  if (inflight.has(slug)) return inflight.get(slug);
  const p = call("GET", apiUrl(slug)).then((r) => {
    if (!r.ok) throw new Error(errorOf(r));
    const notes = Array.isArray(r.data.notes) ? r.data.notes : [];
    CACHE.set(slug, { at: Date.now(), notes });
    return notes;
  }).finally(() => inflight.delete(slug));
  inflight.set(slug, p);
  return p;
}
const prefetch = (slug) => { fetchNotes(slug).catch(() => {}); };

/** Met à jour le cache (et la fenêtre si elle montre ce cours) avec une note rendue par le serveur. Sans liste en cache, on ne fabrique pas
 *  une liste d'une seule note (le nombre et la fenêtre seraient faux, sans la cheat sheet) : la liste est relue, puis annoncée. La fraîcheur
 *  (`at`) n'est jamais prolongée par une écriture : une liste rendue périmée par `cheatsheet:update` le reste. */
function putNote(slug, note) {
  const hit = CACHE.get(slug);
  if (!hit) { fetchNotes(slug, { force: true }).then(() => announce(slug), () => {}); return; }
  const i = hit.notes.findIndex((n) => n.id === note.id);
  if (i >= 0) hit.notes[i] = note; else hit.notes.push(note);
  announce(slug);
}
function dropNote(slug, id) {
  const hit = CACHE.get(slug);
  if (hit) hit.notes = hit.notes.filter((n) => n.id !== id);
  announce(slug);
}
function announce(slug) {
  const hit = CACHE.get(slug);
  if (!hit) return;
  if (CQ.nav && typeof CQ.nav.setNotesCount === "function") CQ.nav.setNotesCount(slug, hit.notes.length);
  if (W && W.slug === slug && !W.closed) { W.notes = ordered(hit.notes); if (!W.notes.some((n) => n.id === W.active)) W.active = "cheat"; drawList(); }
}

// ---------------------------------------------------------------- la fenêtre

let W = null;                                               // état de la fenêtre ouverte (null : fermée)
const keyOf = (n) => `${W.slug}:${n.id}`;
const active = () => (W && (W.notes.find((n) => n.id === W.active) || W.notes.find((n) => n.cheat) || W.notes[0])) || null;
const byId = (id) => (W ? W.notes.find((n) => n.id === id) : null) || null;
const q = (sel, root) => (root || (W && W.host) || document).querySelector(sel);

function tagsHTML(n) {
  const chips = n.tags.map((t) => `<span class="nt-tag"><a href="#" data-act="filter-tag" data-tag="${esc(t)}" title="Show every note tagged #${esc(t)}">#${esc(t)}</a><button type="button" data-act="tag-del" data-tag="${esc(t)}" aria-label="Remove tag ${esc(t)}" title="Remove tag">×</button></span>`).join("");
  const add = W.tagEdit
    ? `<span class="nt-taged"><input id="tagin" placeholder="Tag name" autocomplete="off" aria-label="New tag" maxlength="${TAG_MAX}"><div class="nt-sug-pop" id="tagsug"></div></span>`
    : `<button class="nt-tagadd" type="button" data-act="tag-add">${IC.plus} Add tag</button>`;
  return `<div class="nt-tags" id="nt-tags">${chips}${add}</div>`;
}
const pinTitle = (n) => (n.cheat ? "The cheat sheet is always pinned" : n.pinned ? "Unpin" : "Pin to the top");
const toolsHTML = (n) => `<div class="nt-tools" id="nt-toolsrow"><span>${n.revision && n.revision !== "0" ? `Updated ${esc(whenLabel(n.updated_at))}` : "Not started yet"}</span><span class="grow"></span>
      ${CQ.chat ? `<button class="nt-iconbtn" type="button" data-act="chat" aria-label="Chat about this course" title="Chat about this course">${IC.chat}</button>` : ""}
      <button class="nt-iconbtn${W.edit ? " on" : ""}" type="button" data-act="edit" aria-label="Edit" title="Edit"${W.edit ? " disabled" : ""}>${IC.edit}</button>
      <button class="nt-iconbtn" type="button" data-act="copy" aria-label="Copy as Markdown" title="Copy as Markdown">${IC.clip}</button>
      ${W.edit || (W.frame && W.frame.standalone) ? "" : `<button class="nt-iconbtn" type="button" data-act="full" aria-label="Full screen" title="Full screen">${IC.full}</button>
      <button class="nt-iconbtn" type="button" data-act="newtab" aria-label="Open in new tab" title="Open in new tab">${IC.tab}</button>`}
      <button class="nt-iconbtn${n.pinned ? " on" : ""}" type="button" data-act="pin" aria-pressed="${!!n.pinned}" aria-label="${pinTitle(n)}" title="${pinTitle(n)}"${n.cheat ? ' aria-disabled="true"' : ""}>${IC.pin}</button>
      <button class="nt-iconbtn" type="button" data-act="more" aria-label="Note actions" title="Note actions" aria-haspopup="menu">${IC.more}</button></div>`;
const dateHTML = (n) => `<div class="nt-date" id="nt-daterow">${esc(longDate(n.created_at))}${n.cheat ? `<span class="nt-badge">${IC.pin} Pinned · always here</span>` : n.pinned ? `<span class="nt-badge">${IC.pin} Pinned</span>` : ""}</div>`;

function emptyHTML(n) {
  return n.cheat
    ? `<div class="nt-empty"><h3>Your cheat sheet is empty</h3><p>Select any text in a quiz question, a correction or the chat, then choose <b>Add to cheat sheet</b>. Claude files it under the right heading here, as short bullet points.</p><p>You can also write it yourself with the pencil.</p></div>`
    : `<div class="nt-empty"><h3>This note is empty</h3><p>Select text in a quiz, a correction or the chat, then choose <b>Add to note</b> (or right-click). Or write here with the pencil.</p></div>`;
}
function editorHTML(n) {
  const alert = W.conflict
    ? `<div class="cs-alert" role="alert"><b>This note changed elsewhere since you opened it.</b> An addition may have finished, or it was edited in another tab. Your text is kept below.
        <div class="cs-alert-acts"><button class="btn small solid" type="button" data-act="overwrite"${W.busy ? " disabled" : ""}>Overwrite with my version</button>
        <button class="btn small ghost" type="button" data-act="discard"${W.busy ? " disabled" : ""}>Discard mine, show the latest</button>
        <button class="btn small ghost" type="button" data-act="copy-draft">Copy my text</button></div></div>`
    : W.restored ? `<div class="cs-alert" role="status">Restored your unsaved edit. Save it, or cancel to drop it.</div>` : "";
  return `${alert}<div class="nt-edwrap"><textarea class="nt-edit" id="ed" spellcheck="false" aria-label="Note (Markdown)">${esc(W.draft)}</textarea>
      <div class="nt-eh" title="Drag to resize the height · double-click to fill the window"></div></div>
    <div class="nt-tools nt-actions"><button class="btn small solid" type="button" data-act="save" title="Ctrl+Enter"${W.busy || W.conflict ? " disabled" : ""}>Save</button>
    <button class="btn small ghost" type="button" data-act="cancel"${W.busy ? " disabled" : ""}>Cancel</button>
    <span class="small muted">Markdown: ## headings, - bullets, ==highlight==, $…$ formulas.</span></div>`;
}
function docHTML(n) {
  if (!n) return `<div class="nt-docwrap" id="docwrap"><div class="nt-doc"><p class="muted">${W.error ? esc(W.error) : "Loading…"}</p></div></div>`;
  const body = W.edit ? editorHTML(n)
    : n.markdown.trim() ? `<article class="cs-doc md" id="nbody">${sheetToHtml(n.markdown, CQ.h).html}</article>` : emptyHTML(n);
  const err = W.error ? `<div class="cs-alert err" role="alert">${esc(W.error)}</div>` : "";
  return `<div class="nt-docwrap${W.edit ? " editing" : ""}" id="docwrap"><div class="nt-doc">
    ${toolsHTML(n)}${err}
    <div class="nt-titlebox"><h1 class="nt-title" data-title${n.cheat ? ' title="The cheat sheet always exists and keeps its name"' : ' contenteditable="true" spellcheck="false" title="Click to rename"'}>${esc(n.title)}</h1></div>
    ${dateHTML(n)}${tagsHTML(n)}${body}</div></div>`;
}
function rowHTML(n, p) {
  const words = p ? p.words : [];
  const tg = n.tags.slice(0, 2).map((t) => `<i class="tg">#${esc(t)}</i>`).join("") + (n.tags.length > 2 ? `<i class="tg">+${n.tags.length - 2}</i>` : "");
  const snip = (() => {
    if (!words.length) return CQ.h.mdInline(snippetMd(n));
    const body = plainMd(n.markdown).replace(/\s+/g, " "), low = body.toLowerCase();
    for (const w of words) {
      const i = low.indexOf(w);
      if (i < 0) continue;
      const a = Math.max(0, i - 26);
      return `${a ? "…" : ""}${highlight(body.slice(a, i + w.length + 44), words, esc)}${i + w.length + 44 < body.length ? "…" : ""}`;
    }
    return CQ.h.mdInline(snippetMd(n));
  })();
  return `<div class="nt-item${n.id === W.active ? " cur" : ""}" role="button" tabindex="0" data-act="open-note" data-id="${esc(n.id)}">
    <span class="t">${n.pinned ? IC.pin : ""}<span class="ttl">${highlight(n.title, words, esc)}</span></span>
    <span class="s">${snip}</span><span class="d"><span>${esc(whenLabel(n.updated_at))}</span>${tg}</span>
    <button class="nt-dots" type="button" data-act="item-more" data-id="${esc(n.id)}" aria-label="Note actions" title="Note actions" aria-haspopup="menu">${IC.more}</button></div>`;
}
function itemsHTML() {
  const p = parseQuery(W.q);
  if (hasQuery(p)) {
    const res = W.notes.filter((n) => matchesQuery(n, p));
    return `<div class="nt-h">${res.length} result${res.length === 1 ? "" : "s"}</div>${res.length ? res.map((n) => rowHTML(n, p)).join("")
      : `<div class="nt-none">No note matches <b>${esc(W.q.trim())}</b>.<br>Tip: <b>#tag</b> filters by tag; other words search titles and text.</div>`}`;
  }
  const pin = W.notes.filter((n) => n.pinned), rest = W.notes.filter((n) => !n.pinned);
  return `<div class="nt-h">Pinned</div>${pin.map((n) => rowHTML(n)).join("")}${rest.length ? `<div class="nt-h">Notes</div>${rest.map((n) => rowHTML(n)).join("")}` : ""}`;
}
function listHTML() {
  const closeBtn = `<button class="nt-iconbtn" type="button" data-act="close-notes" aria-label="Close notes" title="Close  [ Esc ]">${IC.close}</button>`;
  const list = `<div class="nt-list" id="nt-list"><div class="nt-lhead">${closeBtn}<h2 id="nt-h2">Notes<small id="nt-count">${W.notes.length}</small></h2>
      <button class="nt-iconbtn" type="button" data-act="panel-toggle" title="Hide the notes list  [ [ ]" aria-label="Hide the notes list">${IC.panelClose}</button></div>
    <div class="nt-lact"><button class="btn" type="button" data-act="new">${IC.plus} New note</button>
      <label class="nt-find">${IC.search}<input id="nt-q" value="${esc(W.q)}" placeholder="Search title, text or #tag" aria-label="Search notes" autocomplete="off" spellcheck="false">
        <button class="nt-x" type="button" data-act="clear-q" aria-label="Clear search" title="Clear"${W.q ? "" : " hidden"}>×</button></label>
      <div class="nt-sug-pop" id="qsug" hidden></div></div>
    <div class="nt-scroll" id="nt-scroll">${itemsHTML()}</div></div>`;
  const rail = `<div class="nt-rail">${closeBtn}
    <button class="nt-iconbtn" type="button" data-act="panel-toggle" title="Show the notes list  [ [ ]" aria-label="Show the notes list">${IC.panelOpen}</button>
    <button class="nt-iconbtn" type="button" data-act="new" title="New note" aria-label="New note">${IC.plus}</button><hr>
    <button class="nt-iconbtn${W.active === "cheat" ? " on" : ""}" type="button" data-act="open-note" data-id="cheat" title="Cheat sheet" aria-label="Cheat sheet">${IC.sheet}</button></div>`;
  return `<div class="nt-listslot">${list}${rail}</div>`;
}
function shellHTML() {
  return `<div class="nt-shell${W.panel === "hidden" ? " list-off" : ""}">${listHTML()}${docHTML(active())}</div>`;
}

/** Redessin complet (changement de note, ouverture, panneau) ; la défilement de la colonne est gardé. */
function draw() {
  if (!W || W.closed) return;
  const sc = q("#nt-scroll"), top = sc ? sc.scrollTop : 0;
  W.host.innerHTML = shellHTML();
  const again = q("#nt-scroll"); if (again) again.scrollTop = top;
  settleDoc();
}
/** Après un dessin de la note : lecture → là où on en était ; édition → hauteur choisie. */
function settleDoc() {
  const wrap = q("#docwrap"), n = active();
  if (!wrap || !n) return;
  if (W.edit) { sizeEditor(); return; }
  if (q("#nbody")) wrap.scrollTop = (load(`pos:${keyOf(n)}`) || 0) * wrap.scrollHeight;
}
/** La hauteur choisie est une base flex qui rétrécit seule : Save et Cancel restent toujours dans la fenêtre. */
function sizeEditor() {
  const box = q(".nt-edwrap");
  if (!box) return;
  const apply = (px) => { box.style.flex = px ? `0 1 ${px}px` : ""; };
  apply(load("editor"));
  const h = q(".nt-eh", box);
  h.addEventListener("dblclick", () => { keep("editor", 0); apply(0); });
  h.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;
    e.preventDefault();
    h.setPointerCapture(e.pointerId);
    const y = e.clientY, start = box.offsetHeight;
    let moved = false;
    const move = (ev) => { moved = true; apply(Math.max(120, start + ev.clientY - y)); };
    const up = () => { h.removeEventListener("pointermove", move); h.removeEventListener("lostpointercapture", up); if (moved) { apply(box.offsetHeight); keep("editor", box.offsetHeight); } };
    h.addEventListener("pointermove", move);
    h.addEventListener("lostpointercapture", up);
  });
}
/** La colonne seule (recherche, épinglage, ajout) : ni le focus de la recherche ni le défilement ne sont perdus. */
function drawList() {
  if (!W || W.closed) return;
  const sc = q("#nt-scroll");
  if (sc) { const top = sc.scrollTop; sc.innerHTML = itemsHTML(); sc.scrollTop = top; }
  const c = q("#nt-count"); if (c) c.textContent = String(W.notes.length);
  const x = q(".nt-x"); if (x) x.hidden = !W.q;
}
function drawDoc() {
  if (!W || W.closed) return;
  const wrap = q("#docwrap");
  if (wrap) { wrap.outerHTML = docHTML(active()); settleDoc(); } else draw();
}
/** L'en-tête de la note (outils, date et badge) se redessine seul : épingler ne fait ni défiler ni perdre le focus. */
function drawHead() {
  const n = active(); if (!n) return;
  const t = q("#nt-toolsrow"), d = q("#nt-daterow");
  if (t) t.outerHTML = toolsHTML(n);
  if (d) d.outerHTML = dateHTML(n);
}
function drawTags() {
  const n = active(), box = q("#nt-tags"); if (!n || !box) return;
  W.swap = true;
  box.outerHTML = tagsHTML(n);
  W.swap = false;
  if (W.tagEdit) { const i = q("#tagin"); if (i) { i.focus(); refreshTagSug(); } }
}

function restoreDraft(n) {
  const k = kept.get(keyOf(n));
  if (k) Object.assign(W, { edit: true, base: k.base, draft: k.draft, restored: true, conflict: null });
}
function select(id, { flash = false } = {}) {
  if (!W) return;
  keep(`last:${W.slug}`, id);
  W.active = id; W.edit = false; W.tagEdit = false; W.conflict = null; W.restored = false; W.error = null;
  const n = active();
  if (n) restoreDraft(n);
  if (narrow()) W.panel = "hidden";                         // écran étroit : la colonne s'ouvre par-dessus la note et se referme au choix
  draw();
  const body = q("#nbody");
  if (body && flash) { const last = body.querySelector("li:last-child"); if (last) { last.classList.add("nt-added"); last.scrollIntoView({ block: "center" }); } }
}

async function loadInto(w, { force = true, quiet = false } = {}) {
  try {
    const notes = await fetchNotes(w.slug, { force });
    if (W !== w || w.closed) return;
    w.notes = ordered(notes);
    w.error = null;
    if (!w.notes.some((n) => n.id === w.active)) w.active = "cheat";
    if (!w.loaded) { w.loaded = true; const n = active(); if (n) restoreDraft(n); }
    if (!(w.edit && quiet)) draw();
    announce(w.slug);
  } catch (err) {
    if (W !== w || w.closed) return;
    w.error = `Couldn't load the notes: ${err.message}`;
    draw();
  }
}

/** Ouvre la fenêtre « Notes » du cours (devant la page). id : la note à montrer (défaut : la dernière montrée, sinon la cheat sheet). */
function open({ slug, id = null, flash = false } = {}) {
  const course = CQ.nav.findCourse(slug);
  if (!course) return null;
  if (W && !W.closed && W.slug === slug) { if (id) select(id, { flash }); return W.modal; }
  if (W && !W.closed) W.modal.close("api");
  const host = el("div", { class: "nt-host" });
  const w = W = { slug, name: course.name, host, notes: ordered((CACHE.get(slug) || { notes: [] }).notes), active: id || load(`last:${slug}`) || "cheat", q: "", edit: false,
    draft: "", base: "", conflict: null, busy: false, error: null, panel: narrow() ? "hidden" : "open", tagEdit: false, restored: false, loaded: false,
    swap: false, closed: false, menuFor: null, modal: null, frame: null };
  w.modal = CQ.ui.modal({ body: host, wide: true, labelledby: "nt-h2",
    onClose: () => { w.closed = true; if (W === w) { keep(`last:${slug}`, w.active); W = null; } document.removeEventListener("visibilitychange", onVisible); },
    canClose: canClose });
  w.modal.dialog.classList.add("notes-modal");
  w.modal.dialog.setAttribute("aria-label", `Notes · ${course.name}`);
  w.frame = CQ.ui.frame(w.modal, { key: "notes", narrowAt: 1060, onResize: closeFloat,
    onNarrow: (on) => { w.panel = on ? "hidden" : "open"; const sh = q(".nt-shell", host); if (sh) sh.classList.toggle("list-off", on); } });
  wire(host);
  document.addEventListener("visibilitychange", onVisible);
  if (w.notes.length && !w.notes.some((n) => n.id === w.active)) w.active = "cheat";
  draw();
  loadInto(w).then(() => { if (W === w && id) select(id, { flash }); });
  return w.modal;
}
function onVisible() {
  if (!document.hidden && W && !W.closed && !W.edit) loadInto(W, { quiet: true });
}

/** Échap et clic sur le voile : la fenêtre ne se ferme qu'une fois ce qui est en cours réglé (champ de recherche, étiquette, renommage, édition). */
function canClose(reason) {
  if (!W) return true;
  if (W.frame && W.frame.standalone) return false;              // l'onglet dédié ne se vide pas
  if (reason === "escape") {
    if (W.frame && W.frame.isFull()) { W.frame.setFull(false); return false; }
    const sug = q("#qsug");
    if (sug && !sug.hidden) { sug.hidden = true; return false; }
    if (W.tagEdit) { W.tagEdit = false; drawTags(); return false; }
    if (q(".nt-rename") || (document.activeElement && document.activeElement.matches && document.activeElement.matches("[data-title]"))) return false;   // leurs propres gestionnaires
    if (W.edit) return false;                               // le texte en cours reste là : Save ou Cancel
  }
  return true;
}

// ---------------------------------------------------------------- actions sur les notes

const toastErr = (r) => CQ.h.toast(typeof r === "string" ? r : errorOf(r), true);

async function createNote(title, markdown = "", tags = []) {
  const r = await call("POST", apiUrl(W ? W.slug : currentSlug()), { title, markdown, tags });
  if (!r.ok) { toastErr(r); return null; }
  putNote(W ? W.slug : currentSlug(), r.data);
  return r.data;
}
const currentSlug = () => (W && W.slug) || ((CQ.page || {}).ctx || {}).slug;

async function newNote() {
  const n = await createNote("Untitled note", "");
  if (!n) return;
  W.q = ""; select(n.id);
  const t = q("[data-title]");
  if (t) { t.focus(); const r = document.createRange(); r.selectNodeContents(t); getSelection().removeAllRanges(); getSelection().addRange(r); }
}

async function patch(n, body, okText) {
  const r = await call("PATCH", apiUrl(W.slug, `/${n.id}`), body);
  if (!r.ok) { toastErr(r); return null; }
  putNote(W.slug, r.data);
  if (okText) CQ.h.toast(okText);
  return r.data;
}
async function togglePin(n) {
  if (!n || n.cheat) return;
  const r = await patch(n, { pinned: !n.pinned });
  if (r) { drawList(); drawHead(); CQ.h.toast(r.pinned ? `Pinned “${trunc(r.title, 26)}” to the top.` : `Unpinned “${trunc(r.title, 26)}”.`); }
}
async function addTag(n, raw) {
  const t = normTag(raw);
  if (!t || n.tags.includes(t)) return false;
  if (n.tags.length >= 12) { CQ.h.toast("A note holds up to 12 tags.", true); return false; }
  const r = await patch(n, { tags: [...n.tags, t] });
  if (!r) return false;
  drawTags(); drawList();
  return true;
}
async function removeTag(n, t) {
  const r = await patch(n, { tags: n.tags.filter((x) => x !== t) });
  if (r) { drawTags(); drawList(); }
}
async function rename(n, title) {
  const v = String(title || "").replace(/\s+/g, " ").trim();
  if (!v || v === n.title) return;
  const r = await patch(n, { title: v });
  if (r) { drawList(); const t = q("[data-title]"); if (t && W.active === n.id) t.textContent = r.title; }
}
async function duplicate(n) {
  const r = await call("POST", apiUrl(W.slug), { title: `${n.cheat ? "Cheat sheet" : n.title} (copy)`.slice(0, 120), markdown: n.markdown, tags: n.tags });
  if (!r.ok) { toastErr(r); return; }
  putNote(W.slug, r.data);
  W.q = ""; select(r.data.id);
}
function confirmDelete(n) {
  const bullets = n.markdown.split("\n").filter((l) => /^\s*[-*]\s/.test(l)).length;
  CQ.ui.confirm({ title: `Delete “${trunc(n.title, 60)}”?`, danger: true, confirmLabel: "Delete note",
    body: `The note${bullets ? ` and its ${bullets} bullet point${bullets === 1 ? "" : "s"}` : ""} will be moved to quizzes/notes/.trash/ and can be restored by moving the file back.`,
    onConfirm: async () => {
      const r = await call("DELETE", apiUrl(W.slug, `/${n.id}`));
      if (!r.ok) throw new Error(errorOf(r));
      kept.delete(keyOf(n));
      dropNote(W.slug, n.id);
      if (W.active === n.id) { W.active = "cheat"; W.edit = false; draw(); }
      CQ.h.toast("Note deleted.");
    } });
}

function startRename(n, fromNote) {
  const big = q("[data-title][contenteditable]");
  if (big && n.id === W.active && (fromNote || W.panel === "hidden")) {     // depuis la note, ou colonne masquée : on renomme le grand titre
    big.dataset.old = n.title; big.focus();
    const r = document.createRange(); r.selectNodeContents(big); getSelection().removeAllRanges(); getSelection().addRange(r);
    return;
  }
  if (W.panel === "hidden") { W.panel = "open"; draw(); }
  const it = q(`.nt-item[data-id="${CSS.escape(n.id)}"]`), ttl = it && q(".ttl", it);
  if (!ttl) return;
  const inp = el("input", { class: "nt-rename", maxlength: "120", "aria-label": "Rename note" });
  inp.value = n.title;
  ttl.replaceWith(inp); inp.focus(); inp.select();
  let done = false;
  const finish = (save) => {
    if (done) return; done = true;
    if (save) rename(n, inp.value).then(drawList); else drawList();
  };
  inp.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); finish(true); } else if (e.key === "Escape") { e.stopPropagation(); e.preventDefault(); finish(false); } });
  inp.addEventListener("blur", () => finish(true));
}

function noteMenu(n, x, y, fromNote) {
  const row = q(`.nt-item[data-id="${CSS.escape(n.id)}"]`);
  if (row) row.classList.add("ctx");
  CQ.ui.menu(x, y, [
    { label: n.pinned ? "Unpin" : "Pin to top", hint: n.cheat ? "always pinned" : null, disabled: n.cheat, onSelect: () => togglePin(n) },
    { label: "Rename", hint: n.cheat ? "always here" : null, disabled: n.cheat, onSelect: () => startRename(n, fromNote) },
    { label: "Add tag…", onSelect: () => { select(n.id); W.tagEdit = true; drawTags(); } },
    { label: n.cheat ? "Copy to a new note" : "Duplicate", onSelect: () => duplicate(n) },
    { separator: true },
    { label: "Delete note…", danger: true, hint: n.cheat ? "always here" : null, disabled: n.cheat, onSelect: () => confirmDelete(n) },
  ], { label: "Note actions", onClose: () => { if (row) row.classList.remove("ctx"); } });
}

// -- édition

/** `range` = [début, fin] dans le Markdown : sélectionné et amené à l'écran ; sans lui, le curseur va à la fin. */
function startEdit(range = null) {
  const n = active(); if (!n) return;
  Object.assign(W, { edit: true, base: n.revision, draft: n.markdown, conflict: null, restored: false });
  kept.set(keyOf(n), { base: W.base, draft: W.draft });
  drawDoc();
  const ed = q("#ed");
  if (!ed) return;
  ed.focus({ preventScroll: true });
  const [a, b] = range || [ed.value.length, ed.value.length];
  ed.setSelectionRange(a, b);
  if (range) scrollToOffset(ed, a);
}
/** setSelectionRange ne fait pas défiler une zone de texte : la hauteur du texte qui précède, mesurée dans un double. */
function scrollToOffset(ed, at) {
  const cs = getComputedStyle(ed), mirror = el("div", { class: "nt-mirror" });
  for (const p of ["fontFamily", "fontSize", "fontWeight", "lineHeight", "letterSpacing", "tabSize", "paddingTop", "paddingLeft", "paddingRight"]) mirror.style[p] = cs[p];
  mirror.style.width = `${ed.clientWidth}px`;
  mirror.textContent = ed.value.slice(0, at);
  const mark = el("span", {}, ".");
  mirror.append(mark);
  document.body.append(mirror);
  ed.scrollTop = Math.max(0, mark.offsetTop - ed.clientHeight / 3);
  mirror.remove();
}

/** Texte affiché d'un morceau de la note, comme projectMarkdown : sans blancs, une formule = \u0002. */
function shownText(node) {
  if (node.nodeType === 3) return node.nodeValue.replace(/\s+/g, "");
  if (node.nodeType === 1 && (node.classList.contains("katex") || node.matches("code.tex"))) return "\u0002";
  return Array.from(node.childNodes, shownText).join("");
}
/** Sélection dans la note affichée → plage dans son Markdown. */
function selectedSource(body, range, markdown) {
  const r = range.cloneRange();
  const formula = (node) => (node.nodeType === 1 ? node : node.parentElement).closest(".katex, code.tex");
  const f1 = formula(r.startContainer), f2 = formula(r.endContainer);
  if (f1) r.setStartBefore(f1);
  if (f2) r.setEndAfter(f2);
  const pre = document.createRange();
  pre.setStart(body, 0);
  pre.setEnd(r.startContainer, r.startOffset);
  return sourceRange(markdown.replace(/\r\n?/g, "\n"), shownText(pre.cloneContents()), shownText(r.cloneContents()));
}
function stopEdit() {
  const n = active();
  if (n) kept.delete(keyOf(n));
  Object.assign(W, { edit: false, conflict: null, restored: false });
  drawDoc();
}
async function save(revision) {
  const n = active(); if (!n) return;
  W.busy = true; drawDoc();
  try {
    const r = await call("PUT", apiUrl(W.slug, `/${n.id}`), { markdown: W.draft, revision });
    if (r.status === 409) { W.conflict = r.data; return; }
    if (!r.ok) throw new Error(errorOf(r));
    putNote(W.slug, r.data);
    kept.delete(keyOf(n));
    Object.assign(W, { edit: false, conflict: null, error: null, restored: false });
    CQ.h.toast("Saved.");
  } catch (err) {
    W.error = err.message;
  } finally {
    W.busy = false; drawDoc();
  }
}

let ticks = Promise.resolve();                              // une écriture à la fois : chacune part de la révision précédente

/** Case cochée dans la note affichée → écrite dans son Markdown, sans redessiner (la lecture ne bouge pas). */
function tick(box) {
  const n = active(); if (!n) return;
  const slug = W.slug, id = n.id, index = Number(box.dataset.task), done = box.checked;
  const here = () => W && !W.closed && W.slug === slug;
  ticks = ticks.then(async () => {
    const cached = CACHE.get(slug);
    const note = (cached && cached.notes.find((x) => x.id === id)) || n;
    const markdown = setTask(note.markdown, index, done);
    if (markdown === note.markdown) return;
    const r = await call("PUT", apiUrl(slug, `/${id}`), { markdown, revision: note.revision });
    if (r.status === 409) {
      putNote(slug, r.data);
      if (here()) drawDoc();
      CQ.h.toast("The note changed elsewhere. Showing the latest version: tick again.", true);
      return;
    }
    if (!r.ok) throw new Error(errorOf(r));
    putNote(slug, r.data);
    if (here()) drawHead();
  }).catch((err) => {
    box.checked = !done;
    CQ.h.toast(`Not saved: ${err.message}`, true);
  });
}

// ---------------------------------------------------------------- étiquettes (suggestions) et recherche

function refreshTagSug() {
  const n = active(), i = q("#tagin"), box = q("#tagsug");
  if (!n || !i || !box) return;
  const t = normTag(i.value), counts = tagCounts(W.notes);
  const avail = Object.entries(counts).filter(([x]) => !n.tags.includes(x) && (!t || x.includes(t))).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
  const rows = avail.map(([x, c]) => `<button class="cq-mi" type="button" data-tagpick="${esc(x)}"><span class="cq-mi-l"><span class="hash">#</span>${esc(x)}</span><small>${c} note${c > 1 ? "s" : ""}</small></button>`);
  if (t && !counts[t] && !n.tags.includes(t)) rows.push(`<button class="cq-mi" type="button" data-tagpick="${esc(t)}"><span class="cq-mi-ic">${IC.plus}</span><span class="cq-mi-l">Create <span class="hash">#</span>${esc(t)}</span></button>`);
  box.innerHTML = rows.length ? `<div class="cq-ph">${t ? "Tags" : "Your tags"}</div>${rows.join("")}` : `<div class="cq-ph">No more tags: type a new one</div>`;
  if (t) { const f = box.querySelector(".cq-mi"); if (f) f.classList.add("first"); }
}
function moveHi(box, dir) {
  const rows = [...box.querySelectorAll(".cq-mi")];
  if (!rows.length) return;
  let i = rows.findIndex((r) => r.classList.contains("first"));
  if (i >= 0) rows[i].classList.remove("first");
  i = i < 0 ? (dir > 0 ? 0 : rows.length - 1) : (i + dir + rows.length) % rows.length;
  rows[i].classList.add("first");
}
function refreshQSug() {
  const i = q("#nt-q"), box = q("#qsug");
  if (!i || !box) return;
  const toks = i.value.split(/\s+/), last = toks[toks.length - 1];
  if (!last || last[0] !== "#") { box.hidden = true; return; }
  const part = last.slice(1).toLowerCase();
  const used = new Set(toks.slice(0, -1).filter((t) => t[0] === "#").map((t) => t.slice(1).toLowerCase()));
  const tags = Object.entries(tagCounts(W.notes)).filter(([t]) => !used.has(t) && t.startsWith(part)).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
  box.hidden = false;
  box.innerHTML = tags.length
    ? `<div class="cq-ph">Filter by tag</div>${tags.map(([t, c], k) => `<button class="cq-mi${k === 0 ? " first" : ""}" type="button" data-qtag="${esc(t)}"><span class="cq-mi-l"><span class="hash">#</span>${esc(t)}</span><small>${c} note${c > 1 ? "s" : ""}</small></button>`).join("")}<div class="tip">Words search titles and text. Combine: <b>#exam vrin</b></div>`
    : `<div class="cq-ph">No tag starting with “${esc(part)}”</div>`;
}
function setQ(v, keepFocus) {
  W.q = v;
  const i = q("#nt-q"); if (i) { i.value = v; if (keepFocus) i.focus(); }
  drawList(); refreshQSug();
}

// ---------------------------------------------------------------- écouteurs de la fenêtre

const ACT = {
  "close-notes": () => W.modal.close("api"),
  "open-note": (b) => select(b.dataset.id),
  new: () => newNote(),
  "panel-toggle": () => { W.panel = W.panel === "hidden" ? "open" : "hidden"; draw(); },
  edit: () => startEdit(),
  chat: () => CQ.emit("chat:course", { slug: W.slug }),
  full: () => W.frame.setFull(!W.frame.isFull()),
  newtab: () => window.open(`${CQ.nav.courseUrl(W.slug)}?window=notes&note=${encodeURIComponent(active().id)}`, "_blank", "noopener"),
  save: () => save(W.conflict ? W.conflict.revision : W.base),
  overwrite: () => save(W.conflict.revision),
  discard: () => { const n = active(); if (W.conflict) putNote(W.slug, W.conflict); kept.delete(keyOf(n)); Object.assign(W, { edit: false, conflict: null, restored: false }); drawDoc(); },
  "copy-draft": () => CQ.ui.copy(W.draft).then((ok) => CQ.h.toast(ok ? "Markdown copied." : "Copy failed.", !ok)),
  cancel: () => stopEdit(),
  copy: () => { const n = active(); CQ.ui.copy(W.edit ? W.draft : n.markdown).then((ok) => CQ.h.toast(ok ? "Markdown copied." : "Copy failed.", !ok)); },
  pin: () => togglePin(active()),
  more: (b) => { const r = b.getBoundingClientRect(); noteMenu(active(), r.right - 200, r.bottom + 6, true); },
  "item-more": (b) => { const r = b.getBoundingClientRect(); noteMenu(byId(b.dataset.id), r.right - 4, r.bottom + 4, false); },
  "tag-add": () => { W.tagEdit = true; drawTags(); },
  "tag-del": (b) => removeTag(active(), b.dataset.tag),
  "filter-tag": (b) => { if (W.panel === "hidden") W.panel = "open"; W.q = `#${b.dataset.tag}`; draw(); },
  "clear-q": () => setQ("", true),
};

function wire(host) {
  host.addEventListener("scroll", (e) => {                     // la position de lecture de chaque note
    const wrap = e.target, n = active();
    if (!n || W.edit || wrap.id !== "docwrap" || !q("#nbody", wrap)) return;
    closeFloat();
    keep(`pos:${keyOf(n)}`, wrap.scrollTop / wrap.scrollHeight);
  }, true);
  host.addEventListener("click", (e) => {
    if (e.target.closest(".nt-rename")) return;
    const tp = e.target.closest("[data-tagpick]");
    if (tp) { const n = active(); addTag(n, tp.dataset.tagpick).then(() => { const i = q("#tagin"); if (i) { i.value = ""; i.focus(); refreshTagSug(); } }); return; }
    const qt = e.target.closest("[data-qtag]");
    if (qt) { const toks = q("#nt-q").value.split(/\s+/); toks[toks.length - 1] = `#${qt.dataset.qtag}`; setQ(`${toks.join(" ")} `, true); return; }
    const a = e.target.closest("[data-act]");
    if (a && ACT[a.dataset.act]) {
      e.preventDefault();
      if (a.getAttribute("aria-disabled") === "true" || a.disabled) return;
      if (a.dataset.act === "item-more") e.stopPropagation();
      ACT[a.dataset.act](a, e);
      return;
    }
    if (narrow() && W.panel === "open" && e.target.closest("#docwrap")) { W.panel = "hidden"; draw(); }     // clic sur la note : la colonne qui la recouvrait se referme
  });
  host.addEventListener("change", (e) => { if (e.target.matches("#nbody input[data-task]")) tick(e.target); });
  host.addEventListener("keydown", (e) => {
    const t = e.target;
    if ((e.key === "Enter" || e.key === " ") && t.matches(".nt-item")) { e.preventDefault(); t.click(); return; }
    if (t.matches("#ed") && (e.ctrlKey || e.metaKey) && e.key === "Enter") { e.preventDefault(); ACT.save(); return; }
    if (t.matches("[data-title]")) {
      if (e.key === "Enter") { e.preventDefault(); t.blur(); }
      else if (e.key === "Escape" && t.dataset.old != null) { e.preventDefault(); e.stopPropagation(); t.textContent = t.dataset.old; delete t.dataset.old; t.blur(); }
      return;
    }
    if (t.matches("#nt-q")) {
      const box = q("#qsug");
      if (box && !box.hidden) {
        if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); moveHi(box, e.key === "ArrowDown" ? 1 : -1); }
        else if (e.key === "Enter" || e.key === "Tab") { const f = q("[data-qtag].first", box); if (f) { e.preventDefault(); f.click(); } }
      }
      return;
    }
    if (t.matches("#tagin")) {
      if (e.key === "Enter") {
        e.preventDefault();
        const n = active(), f = q("#tagsug .cq-mi.first");
        const done = f ? addTag(n, f.dataset.tagpick) : normTag(t.value) ? addTag(n, t.value) : Promise.resolve();
        done.then(() => { const i = q("#tagin"); if (i) { i.value = ""; refreshTagSug(); } });
      } else if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); moveHi(q("#tagsug"), e.key === "ArrowDown" ? 1 : -1); }
      else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); W.tagEdit = false; drawTags(); }
    }
  });
  host.addEventListener("input", (e) => {
    const t = e.target;
    if (t.matches("#nt-q")) { W.q = t.value; drawList(); refreshQSug(); }
    else if (t.matches("#tagin")) refreshTagSug();
    else if (t.matches("#ed")) { W.draft = t.value; const n = active(); if (n) kept.set(keyOf(n), { base: W.base, draft: W.draft }); }
  });
  host.addEventListener("focusin", (e) => {
    const t = e.target;
    if (t.matches("#nt-q")) refreshQSug();
    else if (t.matches("[data-title][contenteditable]")) { const n = active(); if (n) t.dataset.old = n.title; }
  });
  host.addEventListener("focusout", (e) => {
    const t = e.target;
    if (t.matches("#nt-q")) { const b = q("#qsug"); if (b) setTimeout(() => { if (b.isConnected && !b.contains(document.activeElement)) b.hidden = true; }, 0); return; }
    if (t.matches("#tagin")) { if (!W.swap) setTimeout(() => { if (W && W.tagEdit && !(document.activeElement && document.activeElement.closest && document.activeElement.closest("#tagsug"))) { W.tagEdit = false; drawTags(); } }, 0); return; }
    if (t.matches("[data-title][contenteditable]")) {
      const n = active(); if (!n) return;
      const v = t.textContent.replace(/\s+/g, " ").trim() || n.title;
      t.textContent = v; delete t.dataset.old;
      rename(n, v);
    }
  });
  host.addEventListener("mousedown", (e) => { if (e.target.closest(".nt-sug-pop")) e.preventDefault(); });      // cliquer une suggestion ne vole pas le focus du champ
  host.addEventListener("contextmenu", (e) => {
    const it = e.target.closest(".nt-item");
    if (!it || q(".nt-rename", it)) return;
    e.preventDefault();
    noteMenu(byId(it.dataset.id), e.clientX, e.clientY, false);
  });
}
document.addEventListener("keydown", (e) => {
  if (e.key !== "[" || !W || W.closed || e.ctrlKey || e.metaKey || e.altKey) return;
  const t = e.target;
  if (t.matches && t.matches("input, textarea, select, [contenteditable='true']")) return;
  if (!W.host.contains(t) && t !== document.body) return;
  e.preventDefault(); ACT["panel-toggle"]();
});

// ---------------------------------------------------------------- « Add to… » : sélection → note

/** Texte sélectionné → {slug, name, text, from, label, found} (found : ce que cheatsheet.js envoie à Claude), ou null hors zone utile. */
function selectionInfo({ target, selection, selectionRange }) {
  if (!selection || !selection.trim() || !selectionRange || !target || !target.closest) return null;
  if (target.closest("input, textarea, select, [contenteditable='true']")) return null;
  const mine = target.closest(".notes-modal");
  if (mine) {
    const body = W && !W.closed ? document.getElementById("nbody") : null;
    const n = active();
    if (!body || !n || !body.contains(selectionRange.commonAncestorContainer)) return null;
    const text = rangeMarkdown(selectionRange);
    if (!text) return null;
    return { slug: W.slug, name: W.name, text, from: n.id, edit: selectedSource(body, selectionRange, n.markdown), label: n.cheat ? "Cheat sheet" : trunc(n.title, 30),
      found: { slug: W.slug, name: W.name, source: { where: "note", note_id: n.id } } };
  }
  const inChat = !!target.closest("#drawer");
  const region = document.getElementById(inChat ? "drawer" : "app");
  if (!region || (!inChat && !target.closest("#app")) || !region.contains(selectionRange.commonAncestorContainer)) return null;
  const anc = selectionRange.commonAncestorContainer;
  const host = anc.nodeType === 1 ? anc : anc.parentElement;
  const card = host && host.closest ? host.closest("section.qq, section.ann") : null;
  const found = locate({ inChat, page: CQ.page, chat: inChat && CQ.chat ? CQ.chat.context() : null, qid: card && card.id, nav: navAdapter() });
  if (!found) return null;
  const text = rangeMarkdown(selectionRange);
  if (!text) return null;
  const pair = found.source.quiz_id ? CQ.nav.courseOfQuiz(found.source.quiz_id) : null;
  return { slug: found.slug, name: found.name, text, from: null, found,
    label: sourceLabel(pair && pair[1] && pair[1].label, found.source.question_id, found.name) };
}

const pickLabel = (n) => (n.cheat ? "the cheat sheet" : `“${trunc(n.title, 28)}”`);

/** Envoie l'extrait à une note : texte ajouté tel quel (puce + provenance) ; la cheat sheet passe par Claude (cheatsheet.js). */
async function addTo(sel, target, title) {
  if (sel.text.length > MAX_TEXT) { CQ.h.toast(`The selection is too long (${sel.text.length} / ${MAX_TEXT}).`, true); return; }
  if (target === "cheat") { askSheet(sel); return; }
  const slug = sel.slug, toast = notify();
  const wasNew = target === "new";
  let note = null;
  try {
    if (wasNew) {
      toast.set("busy", "Creating the note…");
      const c = await call("POST", apiUrl(slug), { title: title || suggestTitle(sel.text), markdown: "" });
      if (!c.ok) { toast.set("err", `Couldn't create the note: ${errorOf(c)}`); return; }
      note = c.data;
      putNote(slug, note);
    } else {
      note = ((CACHE.get(slug) || {}).notes || []).find((n) => n.id === target);
    }
    toast.set("busy", `Adding to ${note ? pickLabel(note) : "the note"}…`);
    const r = await call("POST", apiUrl(slug, `/${wasNew ? note.id : target}/append`), { text: sel.text, label: sel.label });
    if (!r.ok) {
      if (wasNew && note) { await call("DELETE", apiUrl(slug, `/${note.id}`)); dropNote(slug, note.id); }
      toast.set("err", `Couldn't add to the note: ${errorOf(r)}`);
      return;
    }
    const after = r.data.note, before = r.data.before;
    putNote(slug, after);
    const view = { label: "View", onClick: () => { toast.close(); open({ slug, id: after.id, flash: true }); } };
    const undo = { label: "Undo", onClick: async () => {
      toast.set("busy", "Undoing…");
      const u = wasNew ? await call("DELETE", apiUrl(slug, `/${after.id}`)) : await call("PUT", apiUrl(slug, `/${after.id}`), { markdown: before.markdown, revision: after.revision });
      if (!u.ok) { toast.set("err", u.status === 409 ? "Can't undo: the note changed since. Open it to edit." : errorOf(u), [view]); return; }
      if (wasNew) dropNote(slug, after.id); else putNote(slug, u.data);
      toast.set("ok", wasNew ? "Note removed." : "Removed from the note.", [], 4000);
    } };
    toast.set("ok", `Added to ${pickLabel(after)} · ${sel.label}`, [view, undo], 12000);
  } catch (err) {
    toast.set("err", `Couldn't add to the note: ${err.message}`);
  }
}

/** « New note » : titre proposé d'après la sélection, modifiable ; l'extrait est le premier contenu. */
function newNoteDialog(sel) {
  const input = el("input", { id: "nn", value: suggestTitle(sel.text), maxlength: "120", autocomplete: "off", "aria-label": "Title" });
  const body = el("div", {},
    el("label", { class: "nt-field" }, el("span", {}, "Title"), input),
    el("div", { class: "nt-sug" }, "Suggested from your selection. Rename it any time."),
    el("p", { class: "nt-dest" }, "The note starts with this extract:"),
    el("div", { class: "nt-quote" }, trunc(sel.text.replace(/\s+/g, " "), 190), " ", el("em", {}, `(${sel.label})`)));
  const modal = CQ.ui.modal({ title: "New note", body, actions: [
    { label: "Cancel" },
    { label: "Create note and add", primary: true, onClick: () => { addTo(sel, "new", input.value.trim() || "Untitled note"); } }] });
  input.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); modal.close("action"); addTo(sel, "new", input.value.trim() || "Untitled note"); } });
  input.focus(); input.select();
  return modal;
}

// -- barre sous la sélection, sélecteur de note

let FLOAT = null;                                           // {el, kind} : barre ou sélecteur affiché
function closeFloat() { if (FLOAT) { FLOAT.el.remove(); FLOAT = null; } }
function placeFloat(node, x, y) {
  node.style.visibility = "hidden";
  document.body.append(node);
  const pos = CQ.ui.placeMenu(x, y, node.offsetWidth, node.offsetHeight, window.innerWidth, window.innerHeight);
  node.style.left = `${pos.left}px`; node.style.top = `${pos.top}px`;
  node.style.visibility = "";
  return pos;
}

function pickRows(sel, text) {
  const t = text.trim().toLowerCase();
  const list = ordered(((CACHE.get(sel.slug) || {}).notes) || []).filter((n) => n.id !== sel.from && (!t || n.title.toLowerCase().includes(t)));
  const row = (n) => `<button class="cq-mi" type="button" role="option" data-add="${esc(n.id)}"><span class="cq-mi-ic">${n.pinned || n.cheat ? IC.pin : IC.note}</span><span class="cq-mi-l">${esc(trunc(n.cheat ? "Cheat sheet" : n.title, 34))}</span><small>${esc(whenLabel(n.updated_at))}</small></button>`;
  const first = `<button class="cq-mi" type="button" role="option" data-add="new"${t ? ` data-newtitle="${esc(text.trim())}"` : ""}><span class="cq-mi-ic">${IC.plus}</span><span class="cq-mi-l">${t ? `New note “${esc(trunc(text.trim(), 28))}”` : "New note…"}</span></button>`;
  const pin = list.filter((n) => n.pinned || n.cheat), rest = list.filter((n) => !n.pinned && !n.cheat);
  return `${first}${pin.length ? `<div class="cq-ph">Pinned</div>${pin.map(row).join("")}` : ""}${rest.length ? `<div class="cq-ph">Notes</div>${rest.map(row).join("")}` : ""}${!list.length ? `<div class="cq-ph">No note matches</div>` : ""}`;
}
async function openPicker(sel, x, y) {
  closeFloat();
  try { await fetchNotes(sel.slug); } catch (_) { /* liste du cache, ou vide */ }
  const pop = el("div", { class: "nt-pop cq-float", role: "listbox", "aria-label": "Add to a note",
    html: `<div class="nt-pop-s">${IC.search}<input id="pq" placeholder="Find or create a note" aria-label="Find a note" autocomplete="off"></div><div class="nt-pop-l" id="pl">${pickRows(sel, "")}</div>` });
  const inp = pop.querySelector("#pq"), list = pop.querySelector("#pl");
  let hi = 0;
  const mark = () => [...list.querySelectorAll(".cq-mi")].forEach((b, i) => b.classList.toggle("first", i === hi));
  const refill = () => { list.innerHTML = pickRows(sel, inp.value); hi = Math.min(inp.value.trim() ? 1 : 0, list.querySelectorAll(".cq-mi").length - 1); mark(); };
  inp.addEventListener("input", refill);
  inp.addEventListener("keydown", (e) => {
    const items = list.querySelectorAll(".cq-mi");
    if (e.key === "ArrowDown") { e.preventDefault(); hi = Math.min(items.length - 1, hi + 1); mark(); }
    else if (e.key === "ArrowUp") { e.preventDefault(); hi = Math.max(0, hi - 1); mark(); }
    else if (e.key === "Enter") { e.preventDefault(); items[hi] && items[hi].click(); }
  });
  pop.addEventListener("click", (e) => {
    const b = e.target.closest("[data-add]");
    if (!b) return;
    closeFloat();
    if (b.dataset.add === "new") { if (b.dataset.newtitle) addTo(sel, "new", b.dataset.newtitle); else newNoteDialog(sel); } else addTo(sel, b.dataset.add);
  });
  FLOAT = { el: pop, kind: "pick" };
  placeFloat(pop, x, y);
  refill();
  inp.focus();
}

function showPill(sel, rect) {
  closeFloat();
  const fromCheat = sel.from === "cheat";
  const pill = el("div", { class: "nt-pill cq-float", role: "toolbar", "aria-label": "Add the selection to…",
    html: `${sel.edit ? `<button type="button" data-edit>${IC.edit} Edit</button>` : ""}<button type="button" data-ask>${IC.chat} Ask Claude</button><button type="button" data-copy>Copy</button>${sel.text.length > MAX_TEXT
      ? `<span class="l">Selection too long to add (${sel.text.length} / ${MAX_TEXT})</span>`
      : `<span class="l">Add to</span>${fromCheat ? "" : `<button type="button" data-add="cheat">${IC.sheet} Cheat sheet</button>`}<button type="button" data-add="new">${IC.plus} New note</button><button type="button" data-pickbtn>Note ${IC.chev}</button>`}` });
  pill.addEventListener("mousedown", (e) => e.preventDefault());                    // garde la sélection
  pill.addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    if (b.hasAttribute("data-pickbtn")) { const r = pill.getBoundingClientRect(); openPicker(sel, r.left, r.bottom + 8); return; }
    closeFloat();
    if (b.hasAttribute("data-edit")) startEdit(sel.edit);
    else if (b.hasAttribute("data-ask")) CQ.emit("chat:ask", { slug: sel.slug, quizId: (sel.found && sel.found.source && sel.found.source.quiz_id) || null, text: sel.text });
    else if (b.hasAttribute("data-copy")) CQ.ui.copy(sel.raw).then((ok) => CQ.h.toast(ok ? "Copied." : "Copy failed.", !ok));
    else if (b.dataset.add === "cheat") addTo(sel, "cheat"); else newNoteDialog(sel);
  });
  FLOAT = { el: pill, kind: "pill" };
  sel.rect = rect;
  const pos = placeFloat(pill, rect.left, rect.bottom + 10);
  pill.style.setProperty("--ax", `${Math.max(14, Math.min(rect.left + 16 - pos.left, pill.offsetWidth - 24))}px`);
  prefetch(sel.slug);
}

/** « Cheat sheet » : avant que Claude ne range l'extrait, un champ pour lui préciser quoi faire (facultatif). */
function askSheet(sel) {
  closeFloat();
  const pop = el("div", { class: "nt-pop nt-ask cq-float", role: "dialog", "aria-label": "Add to cheat sheet",
    html: `<label for="nt-ask-in">Anything to tell Claude first? (optional)</label><input id="nt-ask-in" type="text" maxlength="500" autocomplete="off" placeholder="e.g. keep only the formula, put it under Variance"><button type="button" class="btn small solid">Add to cheat sheet</button>` });
  const input = pop.querySelector("input");
  const send = () => { closeFloat(); CQ.sheet.add(sel.found, sel.text, input.value.trim()); };
  input.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); send(); } });
  pop.querySelector("button").addEventListener("click", send);
  FLOAT = { el: pop, kind: "ask" };
  const at = sel.rect || { left: innerWidth / 2 - 150, bottom: innerHeight / 3 };
  placeFloat(pop, at.left, (at.bottom ?? at.top) + 10);
  input.focus();
}

// clic droit sur une sélection : la barre « Add to… » (et rien à la sélection seule, ni menu gris)
CQ.ui.contextMenu.register((ctx) => {
  const sel = selectionInfo(ctx);
  if (!sel || !ctx.event) return null;
  ctx.event.preventDefault();
  sel.raw = ctx.selection;
  let { clientX: left, clientY: bottom } = ctx.event;
  if (!left && !bottom) ({ left, bottom } = ctx.selectionRange.getBoundingClientRect());     // touche Menu / Maj+F10
  showPill(sel, { left, bottom });
  return null;
});

document.addEventListener("mousedown", (e) => {
  if (FLOAT && !(e.target.closest && e.target.closest(".cq-float"))) closeFloat();
}, true);
document.addEventListener("selectionchange", () => {
  if (FLOAT && FLOAT.kind === "pill") { const s = window.getSelection(); if (!s || s.isCollapsed) closeFloat(); }
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && FLOAT) { e.preventDefault(); e.stopPropagation(); closeFloat(); }
}, true);
window.addEventListener("scroll", (e) => { if (FLOAT && FLOAT.kind === "pill" && !(e.target.closest && e.target.closest(".cq-float"))) closeFloat(); }, true);
window.addEventListener("resize", closeFloat);

CQ.on("cheatsheet:update", ({ slug }) => {
  const hit = CACHE.get(slug);
  if (hit) hit.at = 0;                                      // périmée (la prochaine lecture refait un GET), mais gardée : les écritures qui suivent s'y ajoutent
  if (W && !W.closed && W.slug === slug && !W.edit) loadInto(W, { quiet: true });
});

CQ.on("notes:changed", ({ slug }) => {                      // une note modifiée depuis le chat
  const hit = CACHE.get(slug);
  if (hit) hit.at = 0;
  if (W && !W.closed && W.slug === slug) loadInto(W, { quiet: true });
  else fetchNotes(slug, { force: true }).then(() => announce(slug), () => {});
});

// ---------------------------------------------------------------- page /c/<slug>/cheatsheet : l'ancienne adresse ouvre la fenêtre sur la cheat sheet

CQ.register("cheatsheet",
  (parts) => (parts[0] === "c" && parts.length === 3 && parts[2] === "cheatsheet" && parts[1] ? { slug: parts[1], cur: { slug: parts[1] } } : null),
  async (app, ctx, commit) => {
    if (typeof commit === "function" && !commit()) return;
    let done = false;
    CQ.on("page", ({ name, ctx: c }) => {                  // la page du cours est dessinée : la fenêtre s'ouvre devant elle
      if (done || name !== "course" || !c || c.slug !== ctx.slug) return;
      done = true;
      setTimeout(() => open({ slug: ctx.slug, id: "cheat" }), 0);
    });
    CQ.nav.go(CQ.nav.courseUrl(ctx.slug), { replace: true });
  });

let aloneDone = false;
CQ.on("page", ({ name, ctx }) => {                            // « Open in new tab » : /c/<slug>?window=notes&note=<id>
  if (aloneDone || name !== "course" || CQ.ui.standalone() !== "notes") return;
  aloneDone = true;
  setTimeout(() => open({ slug: ctx.slug, id: new URLSearchParams(location.search).get("note") }), 0);
});

/** « Save to a note » d'une réponse du chat : le même sélecteur que sous une sélection. */
function saveText({ slug, name, text }, x, y) {
  if (text.length > MAX_TEXT) { CQ.h.toast(`Too long to add (${text.length} / ${MAX_TEXT}).`, true); return; }
  openPicker({ slug, name, text, from: null, label: "Claude", found: { slug, name, source: { where: "chat" } } }, x, y);
}

CQ.notes = { open, isOpen: () => !!(W && !W.closed), prefetch, normTag, whenLabel, save: saveText, hasDraft: (slug, id) => kept.has(`${slug}:${id}`) };
})();

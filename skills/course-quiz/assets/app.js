"use strict";
/* course-quiz — application : barre latérale (cours → quiz), accueil (/), page de cours (/c/<slug>), thématiques
   (/c/<slug>/thematiques[/<thème>]), quiz en deux parties (/q/<id>/concept · /approfondir : le formulaire, ou la
   correction de la tentative retenue de la partie), tentative précise (/a/<attempt_id>).
   Aucune note n'est calculée ici : quizlib.py note, stats.py agrège (GET /api/stats). */

// ------------------------------------------------------------------ utilitaires

const $ = (sel, el = document) => el.querySelector(sel);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const aid = (id) => encodeURIComponent(id).replace(/%40/g, "@");
// interface en français : virgule décimale (stats.py écrit déjà « 57,1 % » dans le profil lu par Claude)
const fmt = (x) => (x === null || x === undefined ? "—" : String(Math.round(x * 100) / 100).replace(".", ","));

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") node.className = v;
    else if (k === "html") node.innerHTML = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else if (k === "value" || k === "checked" || k === "disabled") node[k] = v;
    else node.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === false) continue;
    node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return node;
}

async function api(method, url, body) {
  const opts = { method, headers: {} };
  if (body !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const r = await fetch(url, opts);
  let data = null;
  try { data = await r.json(); } catch (_) { /* corps vide */ }
  if (!r.ok) throw new Error((data && data.error) || `HTTP ${r.status}`);
  return data;
}

const store = {
  get(k) { try { return JSON.parse(localStorage.getItem(k)); } catch (_) { return null; } },
  set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch (_) { /* quota / privé */ } },
  del(k) { try { localStorage.removeItem(k); } catch (_) { /* rien */ } },
  keys(prefix) { try { return Object.keys(localStorage).filter((k) => k.startsWith(prefix)); } catch (_) { return []; } },
};

function toast(msg, isError = false, action = null) {
  const t = $("#toast");
  if (!t) return;
  t.replaceChildren(el("span", {}, msg), action
    ? el("button", { type: "button", onclick: () => { t.hidden = true; action.run(); } }, action.label) : "");
  t.className = "toast" + (isError ? " error" : "");
  t.hidden = false;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => { t.hidden = true; }, isError || action ? 6000 : 2500);
}

function words(text) {
  return (String(text || "").match(/[\p{L}\p{N}]+(?:['’-][\p{L}\p{N}]+)*/gu) || []).length;
}

function dateFr(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  return isNaN(d) ? iso : d.toLocaleString("fr-CH", { dateStyle: "medium", timeStyle: "short" });
}

function duration(s) {
  if (s === null || s === undefined) return "—";
  const m = Math.floor(s / 60), sec = s % 60;
  return m >= 60 ? `${Math.floor(m / 60)} h ${String(m % 60).padStart(2, "0")}` : `${m} min ${String(sec).padStart(2, "0")}`;
}

const nQuestions = (n) => `${n} question${n > 1 ? "s" : ""}`;
const ptsLabel = (x) => `${fmt(x)} ${Math.abs(Number(x)) >= 2 ? "pts" : "pt"}`;

// ------------------------------------------------------------------ mini-Markdown (sous-ensemble autorisé par question-design.md)

function tex(src, display) {
  if (typeof window !== "undefined" && window.katex) {
    try { return window.katex.renderToString(src, { displayMode: display, throwOnError: false, output: "html" }); } catch (_) { /* repli */ }
  }
  return `<code class="tex">${esc(display ? `$$${src}$$` : `$${src}$`)}</code>`;
}

function md(src) {
  if (!src) return "";
  const stash = [];
  const keep = (html) => `\u0000${stash.push(html) - 1}\u0000`;
  let s = String(src).replace(/\r\n?/g, "\n");
  s = s.replace(/`([^`\n]+)`/g, (_, c) => keep(`<code>${esc(c)}</code>`));
  s = s.replace(/\\\$/g, () => keep("$"));
  s = s.replace(/\$\$([\s\S]+?)\$\$/g, (_, t) => keep(`<span class="math-display">${tex(t.trim(), true)}</span>`));
  s = s.replace(/\$([^$\n]+?)\$/g, (_, t) => keep(tex(t, false)));
  s = esc(s);

  const inline = (t) => t
    .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
    .replace(/(^|[^*\w])\*(?!\s)(.+?)(?<!\s)\*(?!\*)/g, "$1<em>$2</em>")
    .replace(/==(.+?)==/g, "<mark>$1</mark>");
  const isTableSep = (l) => /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$/.test(l);
  const isList = (l) => /^\s*(?:[-*]|\d+[.)])\s+/.test(l);
  const cells = (l) => l.trim().replace(/^\|/, "").replace(/\|$/, "").split(/(?<!\\)\|/).map((c) => inline(c.trim().replace(/\\\|/g, "|")));

  const lines = s.split("\n");
  const out = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) { i++; continue; }
    if (line.includes("|") && i + 1 < lines.length && isTableSep(lines[i + 1])) {
      const head = cells(line);
      i += 2;
      const rows = [];
      while (i < lines.length && lines[i].trim() && lines[i].includes("|")) rows.push(cells(lines[i++]));
      out.push(`<div class="table-wrap"><table><thead><tr>${head.map((c) => `<th>${c}</th>`).join("")}</tr></thead><tbody>${
        rows.map((r) => `<tr>${r.map((c) => `<td>${c}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`);
      continue;
    }
    if (isList(line)) {
      const ordered = /^\s*\d+[.)]/.test(line);
      const items = [];
      while (i < lines.length && lines[i].trim() && isList(lines[i])) {
        items.push(inline(lines[i].replace(/^\s*(?:[-*]|\d+[.)])\s+/, "")));
        i++;
        while (i < lines.length && lines[i].trim() && !isList(lines[i]) && /^\s{2,}/.test(lines[i])) {
          items[items.length - 1] += "<br>" + inline(lines[i].trim());
          i++;
        }
      }
      const tag = ordered ? "ol" : "ul";
      out.push(`<${tag}>${items.map((it) => `<li>${it}</li>`).join("")}</${tag}>`);
      continue;
    }
    const para = [];
    while (i < lines.length && lines[i].trim() && !isList(lines[i]) &&
           !(lines[i].includes("|") && i + 1 < lines.length && isTableSep(lines[i + 1]))) {
      para.push(inline(lines[i]));
      i++;
    }
    out.push(`<p>${para.join("<br>")}</p>`);
  }
  return out.join("").replace(/\u0000(\d+)\u0000/g, (_, n) => stash[+n]);
}

const mdInline = (src) => { const h = md(src); return /^<p>[\s\S]*<\/p>$/.test(h) && h.indexOf("<p>", 1) < 0 ? h.slice(3, -4) : h; };
const mdEl = (src, cls = "md") => el("div", { class: cls, html: md(src) });

// ------------------------------------------------------------------ libellés dans la langue du quiz

const QL = {
  en: { t: "True", f: "False", all: "Select all that apply", one: "One answer", justify: "Justify your verdict",
        answer: "Your answer", words: "words", num: "Your answer (number)" },
  fr: { t: "Vrai", f: "Faux", all: "Plusieurs réponses possibles", one: "Une seule réponse", justify: "Justifie ton verdict",
        answer: "Ta réponse", words: "mots", num: "Ta réponse (nombre)" },
};
const ql = (quiz) => QL[quiz.language] || QL.en;

// ------------------------------------------------------------------ extension : window.CQ
/* Point d'accroche de chat.js (script defer chargé après app.js, donc exécuté avant DOMContentLoaded et route()).
   Hooks émis par les vues : "page" {name, ctx} · "take:card" {card, q, quiz, part} · "results:summary"
   {container, attempt, quiz} · "results:card" {card, q, attempt, quiz}.
   Pages : "index" {} · "course" {slug} · "themes" {slug, theme_id} · "take" {quiz_id, part} (formulaire d'une
   partie) · "results" {attempt_id} (partie déjà faite sur /q/<id>/<partie>, ou tentative précise sur /a/<id>).
   Réservés (émis par d'autres modules) : "hint:used" {quiz_id, part, qid} (chat.js) · "chat:open" {context, prompt?}. */

const PART_KEYS = { core: "core", concept: "core", deep: "deep", approfondir: "deep", complet: "all", tout: "all", all: "all" };

const CQ = {
  routes: [],                                  // {name, match(parts) -> ctx | null, view: async (app, ctx) => void}
  register(name, match, view) { CQ.routes.push({ name, match, view }); return CQ; },
  handlers: {},
  on(evt, fn) { (CQ.handlers[evt] ||= []).push(fn); return CQ; },
  emit(evt, payload) {                         // synchrone ; un handler en erreur n'arrête pas les autres
    for (const fn of (CQ.handlers[evt] || []).slice()) {
      try { fn(payload); } catch (err) { console.error(`course-quiz : handler « ${evt} » en erreur`, err); }
    }
  },
  PART_LABEL: { core: "Concept", deep: "Approfondir" },
  PART_SLUG: { core: "concept", deep: "approfondir" },
  partKey: (s) => (typeof s === "string" && Object.hasOwn(PART_KEYS, s) ? PART_KEYS[s] : null),  // "core" | "deep" | "all" | null
  page: null,                                  // dernier {name, ctx} émis
  h: { el, api, md, mdEl, mdInline, esc, toast, store, fmt, dateFr, duration, aid, words },
};
if (typeof window !== "undefined") window.CQ = CQ;

// ------------------------------------------------------------------ parties, URL

const PARTS = ["core", "deep"];
const partName = (k) => CQ.PART_LABEL[k] || k;
const TYPE_LABEL = { single: "choix unique", multi: "choix multiple", tf: "vrai / faux", numeric: "valeur numérique", open: "question ouverte" };

/** "?a&b=c" à partir d'un objet (valeurs null/false ignorées, true = drapeau sans valeur). */
function query(params) {
  const out = [];
  for (const [k, v] of Object.entries(params || {})) {
    if (v === null || v === undefined || v === false || v === "") continue;
    out.push(v === true ? k : `${k}=${encodeURIComponent(v)}`);
  }
  return out.length ? `?${out.join("&")}` : "";
}
const quizUrl = (id) => `/q/${encodeURIComponent(id)}`;
const partUrl = (id, k, params = null) => `${quizUrl(id)}/${CQ.PART_SLUG[k] || "concept"}${query(params)}`;
const courseUrl = (slug) => `/c/${encodeURIComponent(slug)}`;
const themesUrl = (slug, tid = null) => `${courseUrl(slug)}/thematiques${tid ? `/${encodeURIComponent(tid)}` : ""}`;
const attemptParts = (a) => (Array.isArray(a?.parts) && a.parts.length ? a.parts : PARTS);  // absent = les deux parties

/* ?retour= : seul un retour vers une page de thématique est accepté (il finit dans un href). */
const RETOUR_RE = /^\/c\/[A-Za-z0-9_.:%-]{1,200}\/thematiques\/[A-Za-z0-9_.:%-]{1,200}$/;
const safeRetour = (s) => (typeof s === "string" && RETOUR_RE.test(s) ? s : null);

// ------------------------------------------------------------------ brouillons

/* Brouillons (localStorage) : course-quiz:draft:<quiz_id>:<revision>:<core|deep|all> → {started_at, answers, hints}.
   Ancienne clé sans partie (quiz complet) : reprise comme "all" puis supprimée. */
const DRAFT_PREFIX = "course-quiz:draft:";
const draftKey = (id, rev, k) => `${DRAFT_PREFIX}${id}:${rev}:${k}`;

function migrateDraft(id, rev) {
  const legacy = `${DRAFT_PREFIX}${id}:${rev}`;
  const old = store.get(legacy);
  if (old === null) return;
  if (store.get(draftKey(id, rev, "all")) === null) store.set(draftKey(id, rev, "all"), old);
  store.del(legacy);
}

function loadDraft(id, rev, k) {
  if (k === "all") migrateDraft(id, rev);
  const d = store.get(draftKey(id, rev, k));
  return d && typeof d === "object" && d.answers && typeof d.answers === "object" ? d : null;
}

const draftStarted = (d) => !!d && (Object.keys(d.answers || {}).length > 0 || Object.keys(d.hints || {}).length > 0);

/* Brouillon commencé pour (quiz, partie), quelle que soit la révision du quiz (les billets ne la connaissent pas). */
function hasDraft(id, k) {
  const prefix = `${DRAFT_PREFIX}${id}:`;
  return store.keys(prefix).some((key) => key.endsWith(`:${k}`) && draftStarted(store.get(key)));
}

// ------------------------------------------------------------------ maîtrise, progression

/* Maîtrise d'un bloc {score, max, pending} : 100 · score / (max − pending), comme schema.md et stats.py ;
   null tant que rien n'est noté. */
const round2 = (x) => Math.round((Number(x) || 0) * 100) / 100;

function mastery(b) {
  if (!b) return null;
  const score = round2(b.score), max = round2(b.max), pending = round2(b.pending);
  const graded = round2(max - pending);
  return { score, max, pending, graded, percent: graded > 0 ? Math.round((1000 * score) / graded) / 10 : null };
}


let LEVELS = { maitrise: 80, en_cours: 50 };     // remplacés par stats.levels au chargement
const tone = (p) => (typeof p !== "number" ? "n" : p >= LEVELS.maitrise ? "g" : p >= LEVELS.en_cours ? "a" : "r");
const TONE_CLS = { g: "ok", a: "mid", r: "ko", n: "na" };
const pctText = (p) => (typeof p === "number" ? `${fmt(p)} %` : "—");   // espace insécable avant %
const minutes = (s) => (typeof s === "number" ? (s >= 3600 ? duration(s) : `${Math.max(1, Math.round(s / 60))} min`) : "—");
const dayFr = (iso) => { const d = new Date(iso || ""); return isNaN(d) ? "—" : d.toLocaleDateString("fr-CH", { day: "numeric", month: "long" }); };

/* État d'une partie dans GET /api/stats : "non_commence" | "soumis" | "auto_corrige" | "corrige_claude". */
const partDone = (q, k) => !!q?.parts?.[k] && q.parts[k].status !== "non_commence";
const partsDone = (q) => PARTS.filter((k) => partDone(q, k)).length;
/** Partie où mène un clic sur le quiz : Concept tant qu'il n'est pas fait, puis Approfondir, puis Concept (revoir). */
const nextPart = (q) => (!partDone(q, "core") ? "core" : !partDone(q, "deep") ? "deep" : "core");
/** « W01 » → « 01 », « W01-W02 » → « 1–2 » ; autre libellé : tel quel. */
function weekNum(label) {
  const m = /^W(\d+)(?:\s*[-–]\s*W?(\d+))?/i.exec(String(label || ""));
  return m ? (m[2] ? `${Number(m[1])}–${Number(m[2])}` : String(Number(m[1])).padStart(2, "0")) : String(label || "—");
}
/** Titre sans le préfixe « <cours> — Week(s) N: » que portent les quiz : le cours et la semaine sont affichés à côté. */
function shortTitle(title) {
  const t = String(title || "");
  const s = t.replace(/^[^—–]*?\s[—–-]\s+(?=Weeks?\b|Semaines?\b|W\d)/i, "").replace(/^(?:Weeks?|Semaines?|W)\s*[\d\s,&+–-]+(?:and\s+\d+)?\s*[:·—–-]\s*/i, "");
  return s.trim() || t;
}
const weekOf = (q) => { const m = /^W(\d+)/i.exec(String(q?.label || "")); return m ? Number(m[1]) : 999; };

// ------------------------------------------------------------------ données de navigation (une fois par page)

/* NAV : GET /api/stats (cours → quiz → parties, thématiques) + GET /api/prefs (cours archivés). */
let NAV = null;
async function loadNav(force = false) {
  if (NAV && !force) return NAV;
  const [stats, prefs] = await Promise.all([
    api("GET", "/api/stats"),
    api("GET", "/api/prefs").catch(() => ({ archived: [] })),
  ]);
  if (stats.levels) LEVELS = { ...LEVELS, ...stats.levels };
  const courses = [];
  for (const s of stats.semesters || []) {
    for (const c of s.courses || []) courses.push({ ...c, semesterLabel: s.label || s.key || c.semester || "" });
  }
  const byQuiz = new Map();
  for (const c of courses) for (const q of c.quizzes || []) byQuiz.set(q.id, [c, q]);
  NAV = { stats, courses, byQuiz, archived: new Set(Array.isArray(prefs?.archived) ? prefs.archived : []) };
  return NAV;
}
const activeCourses = () => NAV.courses.filter((c) => !NAV.archived.has(c.slug));
const findCourse = (slug) => NAV.courses.find((c) => c.slug === slug) || null;
/** Thématiques affichées : le seau « Autres » seulement s'il contient des questions. */
const themesOf = (c) => (c?.themes || []).filter((t) => t.id !== "_autres" || (t.questions || []).length);

/** Thématique désignée par un ?retour= déjà validé : {course, theme} ou null. */
function themeOfRetour(retour) {
  const m = /^\/c\/([^/]+)\/thematiques\/([^/]+)$/.exec(retour || "");
  if (!m) return null;
  const dec = (s) => { try { return decodeURIComponent(s); } catch (_) { return s; } };
  const c = findCourse(dec(m[1]));
  const t = c && themesOf(c).find((x) => x.id === dec(m[2]));
  return t ? { course: c, theme: t } : null;
}

// ------------------------------------------------------------------ petits blocs communs

const back = (href, label) => el("a", { class: "back", href }, `← ${label}`);
const stat = (value, label) => el("div", {}, el("b", {}, String(value)), label);
const section = (title, sub, body) => [el("div", { class: "sec-h" }, el("h2", {}, title), sub ? el("small", {}, sub) : null), body];
const pageEl = (...children) => el("div", { class: "page" }, ...children);

// ------------------------------------------------------------------ barre latérale

const OPEN_KEY = "course-quiz:side-open";
let CUR = {};                                    // {home} | {slug, quiz_id} : ce que la barre latérale met en avant
let showArchived = false;

function renderSide(cur = CUR) {
  const side = $("#side");
  if (!side || !NAV) return;
  // repli/dépli explicite par cours ({slug: bool}) ; sans choix : seul le cours affiché est ouvert
  const saved = store.get(OPEN_KEY);
  const choice = saved && typeof saved === "object" && !Array.isArray(saved) ? saved : {};
  const isOpen = (slug) => (typeof choice[slug] === "boolean" ? choice[slug] : slug === cur.slug);
  const toggle = (slug) => { store.set(OPEN_KEY, { ...choice, [slug]: !isOpen(slug) }); renderSide(cur); };
  const nodes = [
    el("a", { class: "brand", href: "/" }, "course", el("em", {}, "·"), "quiz"),
    el("a", { class: `nav-home${cur.home ? " on" : ""}`, href: "/", "aria-current": cur.home ? "page" : null }, "⌂ Accueil"),
  ];
  let sem = null;
  const active = activeCourses();
  for (const c of active) {
    if (c.semesterLabel !== sem) { sem = c.semesterLabel; nodes.push(el("div", { class: "sem" }, sem || "Cours")); }
    const open = isOpen(c.slug);
    const p = c.mastery?.percent;
    nodes.push(el("div", { class: `crs${open ? " open" : ""}${cur.slug === c.slug ? " on" : ""}` },
      el("div", { class: "crs-row" },
        el("button", { class: "tw", type: "button", "aria-expanded": String(open),
          "aria-label": `${open ? "Replier" : "Déplier"} ${c.name}`, onclick: () => toggle(c.slug) }, "▸"),
        el("a", { class: "nm", href: courseUrl(c.slug), title: c.name }, c.name),
        typeof p === "number" ? el("span", { class: "pc", title: "maîtrise du cours" }, `${Math.round(p)} %`) : null,
        el("button", { class: "arch", type: "button", title: "Archiver ce cours", "aria-label": `Archiver ${c.name}`,
          onclick: () => setArchived(c.slug, true) }, "⤓")),
      el("div", { class: "qlist" }, (c.quizzes || []).map((q) => {
        const n = partsDone(q);
        return el("a", { class: `qitem${cur.quiz_id === q.id ? " cur" : ""}`, href: partUrl(q.id, nextPart(q)), title: q.title || q.label,
          "aria-current": cur.quiz_id === q.id ? "page" : null },
          el("b", {}, q.label), el("span", {}, shortTitle(q.title) || q.label),
          el("i", { class: n === 2 ? "full" : n === 1 ? "half" : "", title: ["aucune partie faite", "une partie faite", "deux parties faites"][n] }));
      }))));
  }
  if (!active.length) nodes.push(el("p", { class: "side-empty" }, NAV.courses.length ? "Tous les cours sont archivés." : "Aucun cours pour l'instant."));
  const arch = NAV.courses.filter((c) => NAV.archived.has(c.slug));
  nodes.push(el("div", { class: "side-foot" },
    el("button", { class: "side-btn", type: "button", "aria-expanded": String(showArchived),
      onclick: () => { showArchived = !showArchived; renderSide(cur); } }, "🗄 Archivés", el("small", {}, String(arch.length))),
    showArchived ? el("div", { class: "arch-list" }, arch.length
      ? arch.map((c) => el("div", { class: "arow" }, el("a", { href: courseUrl(c.slug), title: c.name }, c.name),
        el("button", { type: "button", onclick: () => setArchived(c.slug, false) }, "Restaurer")))
      : el("div", { class: "arow" }, el("span", {}, "Aucun cours archivé."))) : null));
  side.replaceChildren(...nodes);
}

/* Archivage côté serveur (PUT /api/prefs) : le cours disparaît du menu et de l'accueil, sa page reste accessible. */
async function setArchived(slug, on) {
  const next = new Set(NAV.archived);
  if (on) next.add(slug); else next.delete(slug);
  try {
    const res = await api("PUT", "/api/prefs", { archived: [...next] });
    NAV.archived = new Set(Array.isArray(res?.archived) ? res.archived : [...next]);
  } catch (err) {
    toast(`Impossible d'enregistrer l'archivage : ${err.message}`, true);
    return;
  }
  const name = findCourse(slug)?.name || slug;
  if (on) toast(`« ${name} » est archivé : il n'apparaît plus dans le menu ni sur l'accueil.`, false,
    { label: "Annuler", run: () => setArchived(slug, false) });
  else toast(`« ${name} » est de retour dans le menu.`);
  takeState?.flush?.();
  await route();
}

// ------------------------------------------------------------------ billets de quiz (accueil, page de cours)

function ticket(c, q, withCourse) {
  const nx = nextPart(q);
  const href = partUrl(q.id, nx);
  const line = (k) => {
    const p = q.parts?.[k] || {};
    if (partDone(q, k)) {
      const pending = typeof p.last_percent !== "number";
      return el("div", { class: "pl" }, el("span", { class: `nm ${k}` }, partName(k)),
        pending ? el("span", { class: "st" }, "à corriger") : el("span", { class: `pc ${TONE_CLS[tone(p.last_percent)]}` }, pctText(p.last_percent)),
        el("a", { class: "go", href: partUrl(q.id, k) }, "Correction →"));
    }
    const draft = hasDraft(q.id, k);
    return el("div", { class: "pl" }, el("span", { class: `nm ${k}` }, partName(k)),
      el("span", { class: "st" }, draft ? "brouillon en cours" : `à faire · ${p.minutes ?? "?"} min`),
      el("a", { class: "go", href: partUrl(q.id, k) }, draft ? "Reprendre →" : "Commencer →"));
  };
  const wk = weekNum(q.label);
  const isWeek = /^W\d/i.test(String(q.label || ""));
  const card = el("article", {
    class: "tk", tabindex: "0", role: "link", "aria-label": `${shortTitle(q.title) || q.label} : ouvrir ${partName(nx)}`,
    onclick: (e) => { if (!e.target.closest("a, button")) location.href = href; },
    onkeydown: (e) => { if (e.key === "Enter" && e.target === card) location.href = href; },
  },
  el("div", { class: "tk-num" },
    el("span", {}, isWeek ? (wk.includes("–") ? "semaines" : "semaine") : "quiz"),
    el("b", { class: wk.length > 5 ? "xs" : wk.length > 2 ? "sm" : "" }, wk),
    el("em", { class: "nx" }, partsDone(q) === 2 ? "Revoir →" : `${partName(nx)} →`)),
  el("div", { class: "tk-body" },
    withCourse ? el("a", { class: "crs-tag", href: courseUrl(c.slug) }, c.name) : null,
    el("h3", {}, shortTitle(q.title) || q.label),
    el("div", { class: "meta" }, `${nQuestions(q.questions)} · ${ptsLabel(q.max_points)} · ≈ ${(q.parts?.core?.minutes || 0) + (q.parts?.deep?.minutes || 0)} min`),
    line("core"), line("deep")));
  return card;
}

/** Grille 2 × 2 : `limit` billets, puis « Afficher les N autres » (sur place). */
function ticketGrid(items, empty, { limit = 4, withCourse = true } = {}) {
  if (!items.length) return el("div", { class: "empty" }, empty);
  const draw = (all) => (all ? items : items.slice(0, limit)).map(([c, q]) => ticket(c, q, withCourse));
  const grid = el("div", { class: "grid2" }, draw(false));
  if (items.length <= limit) return grid;
  let all = false;
  const more = el("button", { class: "more", type: "button", onclick: () => {
    all = !all;
    grid.replaceChildren(...draw(all));
    more.textContent = all ? "Afficher moins" : `Afficher les ${items.length - limit} autres`;
  } }, `Afficher les ${items.length - limit} autres`);
  return el("div", {}, grid, more);
}

// ------------------------------------------------------------------ accueil (/)

async function viewHome(app) {
  document.title = "course-quiz";
  const ping = await api("GET", "/api/ping").catch(() => ({}));
  const name = typeof ping?.user === "string" && ping.user.trim() ? ping.user.trim() : null;
  const all = activeCourses().flatMap((c) => (c.quizzes || []).map((q) => [c, q]));
  // ordre du semestre (semaine 1, 2, 3…), cours mélangés ; à semaine égale, le quiz le plus récent d'abord
  const order = (a, b) => weekOf(a[1]) - weekOf(b[1]) || String(b[1].created_at || "").localeCompare(String(a[1].created_at || ""));
  const lastAt = (q) => PARTS.map((k) => String(q.parts?.[k]?.last_at || "")).sort().pop();
  const going = all.filter(([, q]) => partsDone(q) === 1).sort(order);
  const todo = all.filter(([, q]) => partsDone(q) === 0).sort(order);
  const finished = all.filter(([, q]) => partsDone(q) === 2).sort((a, b) => lastAt(b[1]).localeCompare(lastAt(a[1])));
  const h = new Date().getHours();
  const nodes = [
    el("div", { class: "over" }, new Date().toLocaleDateString("fr-CH", { weekday: "long", day: "numeric", month: "long" })),
    el("h1", { class: "t" }, `${h < 5 || h >= 18 ? "Bonsoir" : "Bonjour"}${name ? ` ${name}` : ""}.`),
    el("div", { class: "lede" }, stat(going.length, "quiz en cours"), stat(todo.length, "pas encore commencés"),
      stat(finished.length, "complétés"), stat(activeCourses().length, "cours actifs")),
  ];
  if (!NAV.courses.length) {
    nodes.push(el("div", { class: "empty" }, "Aucun quiz pour l'instant. Demande à Claude Code : « fais-moi un quiz sur <cours> semaine N »."));
  } else {
    nodes.push(
      ...section("En cours", `${going.length} quiz · une partie faite, l'autre t'attend`, ticketGrid(going, "Aucun quiz en cours.")),
      ...section("Pas encore commencés", `${todo.length} quiz · dans l'ordre du semestre, tous cours confondus`,
        ticketGrid(todo, "Tous les quiz sont commencés.")),
      ...section("Complétés", `${finished.length} quiz · Concept et Approfondir faits, les plus récents d'abord`,
        ticketGrid(finished, "Aucun quiz complété pour l'instant : un quiz arrive ici quand ses deux parties sont faites.")));
  }
  app.replaceChildren(el("div", { class: "page home" }, ...nodes));
}

// ------------------------------------------------------------------ page de cours (/c/<slug>) et thématiques

function courseHead(c, tab) {
  const done = (c.quizzes || []).reduce((s, q) => s + partsDone(q), 0);
  const archived = NAV.archived.has(c.slug);
  const m = c.mastery || {};
  return [
    back("/", "Accueil"),
    archived ? el("div", { class: "blank" }, "🗄 Ce cours est archivé : il n'apparaît plus dans le menu ni sur l'accueil.",
      el("span", { class: "grow" }), el("button", { class: "btn small", type: "button", onclick: () => setArchived(c.slug, false) }, "Restaurer")) : null,
    el("div", { class: "over" }, [c.semester, "cours"].filter(Boolean).join(" · ")),
    el("h1", { class: "t" }, c.name),
    el("div", { class: "lede" },
      stat((c.quizzes || []).length, "quiz"),
      stat(`${done} / ${2 * (c.quizzes || []).length}`, "parties faites"),
      el("div", { title: "score sur les points notés, tentatives retenues de tous les quiz" },
        el("b", { class: TONE_CLS[tone(m.percent)] }, typeof m.percent === "number" ? pctText(m.percent) : m.pending > 0 ? "à corriger" : "—"), "maîtrise"),
      stat(themesOf(c).length, "thématiques"),
      el("span", { class: "grow" }),
      archived ? null : el("button", { class: "btn ghost", type: "button", onclick: () => setArchived(c.slug, true) }, "⤓ Archiver le cours")),
    el("nav", { class: "pills", "aria-label": "Sections du cours" },
      el("a", { class: tab === "quiz" ? "on" : "", href: courseUrl(c.slug), "aria-current": tab === "quiz" ? "page" : null }, "Quiz"),
      el("a", { class: tab === "themes" ? "on" : "", href: themesUrl(c.slug), "aria-current": tab === "themes" ? "page" : null }, "Thématiques")),
  ];
}

function courseMissing(app, slug) {
  document.title = "Cours introuvable — course-quiz";
  app.replaceChildren(pageEl(back("/", "Accueil"), el("div", { class: "empty" }, `Cours introuvable : « ${slug} ».`)));
}

function viewCourse(app, slug) {
  const c = findCourse(slug);
  if (!c) return courseMissing(app, slug);
  document.title = `${c.name} — course-quiz`;
  app.replaceChildren(pageEl(...courseHead(c, "quiz"),
    ticketGrid((c.quizzes || []).map((q) => [c, q]), "Aucun quiz dans ce cours.", { limit: Infinity, withCourse: false })));
}

const SORT_KEY = "course-quiz:theme-sort";
let panelSort = 0;                               // 0 ordre du cours · 1 ratées d'abord · 2 réussies d'abord

function themeCell(m) {
  if (m && typeof m.percent === "number") return el("div", { class: `cell c-${tone(m.percent)}` }, pctText(m.percent));
  if (m && m.pending > 0) return el("div", { class: "cell c-p" }, "à corriger");
  return el("div", { class: "cell c-n" }, "à faire");
}

function viewThemes(app, slug, tid) {
  const c = findCourse(slug);
  if (!c) return courseMissing(app, slug);
  const themes = themesOf(c);
  let cur = themes.some((t) => t.id === tid) ? tid : null;
  document.title = `Thématiques — ${c.name}`;
  let first = true;
  const select = (id) => {
    cur = id;
    try { history.replaceState(null, "", themesUrl(slug, id)); } catch (_) { /* rien */ }
    CQ.page = { name: "themes", ctx: { slug, theme_id: id } };
    draw();
  };
  viewThemes.close = () => { if (cur) select(null); };
  function draw() {
    const sort = store.get(SORT_KEY) === "weak" ? "weak" : "course";
    const list = themes.map((t, i) => ({ t, i }));
    if (sort === "weak") list.sort((a, b) => (a.t.mastery?.percent ?? 1e9) - (b.t.mastery?.percent ?? 1e9) || a.i - b.i);
    const sel = themes.find((t) => t.id === cur) || null;
    const segBtn = (key, label) => el("button", { type: "button", class: sort === key ? "on" : "", "aria-pressed": String(sort === key),
      onclick: () => { store.set(SORT_KEY, key); draw(); } }, label);
    const rows = list.map(({ t }) => el("a", {
      class: `th${t.id === cur ? " sel" : ""}`, href: themesUrl(slug, t.id), "aria-current": t.id === cur ? "true" : null,
      onclick: (e) => { if (e.metaKey || e.ctrlKey || e.shiftKey || e.button) return; e.preventDefault(); select(t.id === cur ? null : t.id); },
    }, el("span", { class: "tn" }, t.label), el("span", { class: "tq" }, `${(t.questions || []).length} q.`), themeCell(t.mastery)));
    app.replaceChildren(el("div", { class: `page${sel ? " wide" : ""}` }, ...courseHead(c, "themes"),
      el("div", { class: `split${sel ? " with" : ""}` },
        el("div", {},
          el("div", { class: "tools" }, `${themes.length} thématique${themes.length > 1 ? "s" : ""} · score global, tous quiz confondus`,
            el("span", { class: "grow" }),
            el("div", { class: "seg", role: "group", "aria-label": "Tri des thématiques" }, segBtn("course", "Ordre du cours"), segBtn("weak", "Plus faibles d'abord"))),
          themes.length ? el("div", { class: "themes" }, rows)
            : el("div", { class: "empty" }, "Aucune thématique : les quiz de ce cours n'en déclarent pas.")),
        sel ? themePanel(c, sel, () => select(null), draw) : null)));
    if (first && sel) {
      const row = app.querySelector(".th.sel");
      if (row) requestAnimationFrame(() => {                // seulement si la ligne est hors de l'écran
        const r = row.getBoundingClientRect();
        if (r.top < 0 || r.bottom > window.innerHeight) row.scrollIntoView({ block: "center" });
      });
    }
    first = false;
  }
  draw();
}

const DIA = [
  { icon: "◇", tip: "Tri : ordre du cours. Cliquer : ratées d'abord" },
  { icon: "◆", tip: "Tri : ratées d'abord. Cliquer : réussies d'abord" },
  { icon: "◆", tip: "Tri : réussies d'abord. Cliquer : ordre du cours" },
];

/* Panneau d'une thématique : toutes ses questions (répondues ou non), liées à la tentative retenue de leur partie. */
function themePanel(c, t, close, redraw) {
  const qs = (t.questions || []).map((q, i) => ({ ...q, i }));
  const multi = new Set(qs.map((q) => q.quiz_id)).size > 1;
  const label = Object.fromEntries((c.quizzes || []).map((q) => [q.id, q.label]));
  const ratio = (q) => (typeof q.score === "number" && q.max_points > 0 && !(q.pending > 0) ? q.score / q.max_points : null);
  let ordered = qs;
  if (panelSort) {
    const answered = qs.filter((q) => ratio(q) !== null);
    answered.sort((a, b) => (panelSort === 1 ? ratio(a) - ratio(b) : ratio(b) - ratio(a)) || a.i - b.i);
    ordered = [...answered, ...qs.filter((q) => ratio(q) === null)];   // jamais répondues : toujours en bas
  }
  const retour = themesUrl(c.slug, t.id);
  const row = (q) => {
    const r = ratio(q);
    const s = q.pending > 0 ? el("span", { class: "s pend", title: "réponse rédigée pas encore notée" }, "à corr.")
      : r === null ? el("span", { class: "s na", title: "pas encore répondue" }, "—")
      : el("span", { class: `s ${r >= 0.999 ? "ok" : r > 0 ? "mid" : "ko"}` }, `${fmt(q.score)}/${fmt(q.max_points)}`);
    return el("a", {
      class: `pq${multi ? " wide" : ""}${r === null && !(q.pending > 0) ? " todo" : ""}`,
      href: `${partUrl(q.quiz_id, q.part, { retour })}#${encodeURIComponent(q.question_id)}`,
      title: `${label[q.quiz_id] || q.quiz_id} · ${partName(q.part)} · ${q.question_id}${q.attempt_id ? " · voir ta correction" : " · ouvrir la question"}`,
    }, el("span", { class: "id" }, multi ? `${label[q.quiz_id] || ""} ${q.question_id}` : q.question_id),
    el("span", { class: "ex md", html: mdInline(q.prompt || "") }), s);
  };
  return el("aside", { class: "panel", "aria-label": `Questions de la thématique ${t.label}` },
    el("div", { class: "p-cols" }, el("span", {}, `Question · ${qs.length}`), el("span", { class: "grow" }),
      el("button", { class: `dia s${panelSort}`, type: "button", title: DIA[panelSort].tip, "aria-label": DIA[panelSort].tip,
        onclick: () => { panelSort = (panelSort + 1) % 3; redraw(); } }, "Pts ", el("i", { "aria-hidden": "true" }, DIA[panelSort].icon)),
      el("button", { class: "x", type: "button", title: "Fermer (Échap)", "aria-label": "Fermer le panneau", onclick: close }, "✕")),
    el("div", { class: "p-body" }, qs.length ? ordered.map(row) : el("p", { class: "empty" }, "Aucune question.")));
}

function jumpToHash() {
  for (const old of document.querySelectorAll(".anchor-hit")) old.classList.remove("anchor-hit");
  if (!location.hash || location.hash === "#") return;
  let id = location.hash.slice(1);
  try { id = decodeURIComponent(id); } catch (_) { /* hash malformé : tel quel */ }
  const target = document.getElementById(id);
  if (!target) return;
  // « :target » ne se déclenche pas quand l'élément est créé après la résolution du fragment (vues async) :
  // on marque la cible nous-mêmes pour que l'élève voie où il a atterri (surlignage bref, cf. style.css).
  void target.offsetWidth;                       // relance l'animation si la même cible est visée deux fois
  target.classList.add("anchor-hit");
  target.addEventListener("animationend", () => target.classList.remove("anchor-hit"), { once: true });
  requestAnimationFrame(() => target.scrollIntoView({ block: "start" }));
}

// ------------------------------------------------------------------ saisie des réponses, indices

function isAnswered(q, a) {
  if (!a) return false;
  switch (q.type) {
    case "single": return !!a.choice;
    case "multi": return (a.choices || []).length > 0;
    case "tf": return typeof a.value === "boolean";
    case "numeric": return !!String(a.raw || "").trim();
    case "open": return !!String(a.text || "").trim();
    default: return false;
  }
}

function wordCounter(textarea, max, L) {
  const c = el("div", { class: "counter" });
  const upd = () => {
    const n = words(textarea.value);
    c.textContent = max ? `${n} / ${max} ${L.words}` : `${n} ${L.words}`;
    c.classList.toggle("over", !!max && n > max);
  };
  textarea.addEventListener("input", upd);
  upd();
  return c;
}

function autosize(t) {
  const f = () => { t.style.height = "auto"; t.style.height = `${Math.max(t.scrollHeight, 90)}px`; };
  t.addEventListener("input", f);
  requestAnimationFrame(f);
}

/* Vue de passage courante (null ailleurs) : cible des indices "hint:used". */
let takeState = null;

function hintTarget(state, p) {
  if (!state || !p || p.quiz_id !== state.quiz.id) return null;
  const q = state.questions.find((x) => x.id === p.qid);
  if (!q) return null;
  const expected = state.part === "all" ? q.part : state.part;   // quiz complet : partie de la question
  if (p.part === null || p.part === undefined || p.part === expected) return q;
  return state.part === "all" && p.part === "all" ? q : null;
}

function recordHint(draft, qid) {
  const hints = (draft.hints ||= {});
  hints[qid] = Math.min(99, (Number.isInteger(hints[qid]) ? hints[qid] : 0) + 1);
  return hints[qid];
}

function onHintUsed(p) {
  const q = hintTarget(takeState, p);
  if (!q) return;
  const n = recordHint(takeState.draft, q.id);
  takeState.persist();
  takeState.showHint(q.id, n);
}
CQ.on("hint:used", onHintUsed);   // une seule fois, au chargement du module

function rubricOf(q) {
  if (q.type === "open") return q.answer?.rubric || [];
  if (q.type === "tf") return q.answer?.justify?.rubric || [];
  return [];
}

async function copy(text) {
  try { await navigator.clipboard.writeText(text); toast("Copié."); } catch (_) { prompt("Copier :", text); }
}

// ------------------------------------------------------------------ page d'un quiz (/q/<id>/<partie>)
/* Un quiz en deux parties, deux onglets. Partie déjà faite : la correction de sa tentative retenue (même règle que
   stats.py : la plus récente, non vide, qui couvre la partie). Sinon, ou avec ?nouveau : le formulaire.
   ?retour=/c/<slug>/thematiques/<thème> : le bouton retour ramène au panneau de cette thématique. */

function quizHead(quiz, k, keep, retour, grading = null) {
  const [c, sq] = NAV?.byQuiz.get(quiz.id) || [];
  const th = retour ? themeOfRetour(retour) : null;
  const backNode = th ? back(retour, `Thématique : ${th.theme.label}`)
    : c ? back(courseUrl(c.slug), c.name) : back("/", "Accueil");
  const pill = (kk) => {
    const p = sq?.parts?.[kk];
    const done = partDone(sq, kk);
    return el("a", { class: kk === k ? "on" : "", href: partUrl(quiz.id, kk, keep), "aria-current": kk === k ? "page" : null },
      partName(kk),
      done ? el("small", {}, kk === grading ? "en correction…" : `✓ ${typeof p.last_percent === "number" ? pctText(p.last_percent) : "à corriger"}`)
        : hasDraft(quiz.id, kk) ? el("small", {}, "brouillon") : null);
  };
  return [backNode,
    el("div", { class: "over" }, c ? el("a", { href: courseUrl(c.slug) }, c.name) : quiz.course?.name || "",
      quiz.scope?.label ? ` · ${quiz.scope.label}` : ""),
    el("h1", { class: "t", title: quiz.title }, shortTitle(quiz.title)),
    el("nav", { class: "pills", "aria-label": "Parties du quiz" }, pill("core"), pill("deep"))];
}

async function viewQuiz(app, id, k, { fresh = false, retour = null } = {}) {
  const sq = NAV.byQuiz.get(id)?.[1];
  const keep = retour ? { retour } : null;
  const retained = sq?.parts?.[k]?.last_attempt_id;
  if (retained && !fresh) {
    const data = await api("GET", `/api/attempts/${aid(retained)}`);
    const other = k === "core" ? "deep" : "core";
    renderAttempt(app, data, {
      parts: [k],
      head: (job) => quizHead(data.quiz, k, keep, retour, gradingActive(job) ? k : null),
      again: partUrl(id, k, { nouveau: true, retour }),
      foot: () => el("div", { class: "next" }, k === "core"
        ? el("a", { class: "btn", href: partUrl(id, other, keep) }, partDone(NAV.byQuiz.get(id)?.[1], other) ? "Voir Approfondir →" : "Partie suivante : Approfondir →")
        : el("a", { class: "btn ghost", href: partUrl(id, other, keep) }, "← Revoir Concept")),
    });
    return { name: "results", ctx: { attempt_id: retained } };
  }
  const quiz = await api("GET", `/api/quizzes/${encodeURIComponent(id)}`);
  renderForm(app, quiz, k, { fresh: fresh && partDone(sq, k), keep, retour });
  return { name: "take", ctx: { quiz_id: id, part: k } };
}

// ------------------------------------------------------------------ formulaire d'une partie

function renderForm(app, quiz, k, { fresh, keep, retour }) {
  const L = ql(quiz);
  const questions = quiz.questions.filter((q) => q.part === k);
  const sum = quiz.part_summary?.[k] || {};
  const key = draftKey(quiz.id, quiz.revision, k);
  let draft = loadDraft(quiz.id, quiz.revision, k);
  const resumed = draftStarted(draft);
  if (!resumed) draft = { started_at: new Date().toISOString(), answers: {}, hints: {} };  // chrono : dès la première réponse enregistrée
  draft.hints = draft.hints && typeof draft.hints === "object" ? draft.hints : {};
  const persist = () => store.set(key, draft);
  let saveT = null;                                    // remis à null dès que l'écriture est faite
  const flush = () => { if (saveT === null) return; clearTimeout(saveT); saveT = null; persist(); };
  const stopSaving = () => { clearTimeout(saveT); saveT = null; window.onpagehide = null; };  // avant d'effacer le brouillon
  const save = () => { clearTimeout(saveT); saveT = setTimeout(() => { saveT = null; persist(); }, 250); disarm(); updateProgress(); };
  const setAns = (qid, patch) => {
    draft.answers[qid] = { ...(draft.answers[qid] || {}), ...patch };
    save();
  };
  window.onpagehide = flush;
  document.title = `${partName(k)} — ${quiz.title}`;

  const cards = new Map();
  const hooked = [];
  const nodes = questions.map((q) => {
    const card = questionInput(q, draft.answers[q.id] || {}, setAns, L, draft.hints[q.id] || 0);
    cards.set(q.id, card);
    hooked.push({ card, q, quiz, part: k });
    return card;
  });
  const p = (quiz.parts || []).find((x) => x.key === k) || {};
  const progress = el("span", { class: "progress" });
  const timer = el("span", { class: "timer", title: "temps écoulé depuis ta première réponse / durée estimée" });
  const submit = el("button", { class: "btn solid", type: "button", onclick: doSubmit, disabled: !questions.length }, `Soumettre ${partName(k)}`);
  const restart = el("button", { class: "btn ghost small", type: "button", onclick: () => {
    // stopSaving() d'abord : sinon l'enregistrement différé (ou onpagehide) réécrit le brouillon après store.del
    if (confirm(`Effacer toutes tes réponses de la partie ${partName(k)} et remettre le chrono à zéro ?`)) { stopSaving(); store.del(key); location.reload(); }
  } }, "Recommencer à zéro");

  app.replaceChildren(el("div", { class: `page take part-${k}` }, ...quizHead(quiz, k, keep, retour),
    fresh ? el("div", { class: "blank" }, el("span", {}, "↻ ", el("b", {}, "Nouvelle tentative"),
      " : ta correction précédente reste dans l'historique ; celle-ci la remplacera une fois soumise."),
    el("span", { class: "grow" }), el("a", { class: "btn ghost small", href: partUrl(quiz.id, k, keep) }, "Revoir la correction")) : null,
    p.instructions ? el("p", { class: "instr" }, p.instructions) : null,
    resumed ? el("p", { class: "draft-note" }, "Brouillon repris : tes réponses restent enregistrées dans ce navigateur jusqu'à la soumission.", restart) : null,
    questions.length ? null : el("div", { class: "empty" }, "Aucune question dans cette partie."),
    ...nodes,
    el("div", { class: "submitbar" }, progress, timer, el("span", { class: "grow" }), submit)));

  takeState = {
    quiz, part: k, draft, questions, persist, flush,
    showHint(qid, n) {
      const badge = cards.get(qid)?.querySelector(".hint-count");
      if (badge) { badge.textContent = `💡 ×${n}`; badge.hidden = false; }
    },
  };
  for (const payload of hooked) CQ.emit("take:card", payload);
  if (window.katex === undefined) toast("KaTeX non chargé : les formules s'affichent en TeX brut.", true);

  const est = sum.minutes ?? 0;
  const tick = () => {
    const s = Math.max(0, Math.floor((Date.now() - new Date(draft.started_at)) / 1000));
    timer.textContent = `⏱ ${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")} / ≈ ${est} min`;
  };
  tick();
  clearInterval(route._iv);
  route._iv = setInterval(tick, 1000);

  function updateProgress() {
    const n = questions.filter((q) => isAnswered(q, draft.answers[q.id])).length;
    progress.textContent = `${n} / ${questions.length} répondue${n > 1 ? "s" : ""}`;
  }
  updateProgress();

  /* Pas de fenêtre de confirmation. Seul garde-fou : avec des questions sans réponse, le premier clic arme le
     bouton (« Soumettre quand même ») ; toute réponse ou 6 s d'attente le désarment. */
  let armed = null;
  function disarm() {
    if (!armed) return;
    clearTimeout(armed);
    armed = null;
    submit.classList.remove("warn");
    submit.textContent = `Soumettre ${partName(k)}`;
  }

  async function doSubmit() {
    clearTimeout(saveT);
    saveT = null;
    persist();
    const missing = questions.filter((q) => !isAnswered(q, draft.answers[q.id])).map((q) => q.id);
    if (missing.length && !armed) {
      submit.classList.add("warn");
      submit.textContent = `Soumettre quand même · ${missing.length} sans réponse`;
      progress.textContent = `Sans réponse : ${missing.join(", ")} (0 pt)`;
      armed = setTimeout(() => { disarm(); updateProgress(); }, 6000);
      return;
    }
    clearTimeout(armed);
    armed = null;
    submit.disabled = true;
    submit.textContent = "Envoi…";
    const ids = new Set(questions.map((q) => q.id));
    const answers = Object.fromEntries(Object.entries(draft.answers).filter(([qid]) => ids.has(qid)));
    const hints = Object.fromEntries(Object.entries(draft.hints || {}).filter(([qid, n]) => ids.has(qid) && Number.isInteger(n) && n > 0));
    try {
      const res = await api("POST", `/api/quizzes/${encodeURIComponent(quiz.id)}/attempts`,
        { started_at: draft.started_at, quiz_revision: quiz.revision, answers, parts: [k], hints });
      stopSaving();
      store.del(key);
      clearInterval(route._iv);
      takeState = null;
      // une tentative sans aucune réponse n'est pas retenue par stats.py : on l'affiche alors directement
      location.href = Object.keys(answers).length ? partUrl(quiz.id, k, keep) : `/a/${aid(res.attempt_id)}`;
    } catch (err) {
      submit.disabled = false;
      submit.textContent = "Réessayer l'envoi";
      toast(`Échec de l'envoi : ${err.message}. Le brouillon est conservé.`, true);
    }
  }
}

function questionInput(q, a, setAns, L, hints = 0) {
  const card = el("section", { class: `qq type-${q.type}`, id: q.id },
    el("div", { class: "q-head" }, el("b", { class: "qid" }, q.id),
      el("small", { class: "qtype" }, `${TYPE_LABEL[q.type] || q.type} · ${ptsLabel(q.points)}`),
      el("span", { class: "q-side" }, el("span", { class: "hint-count", hidden: !hints, title: "indices demandés" }, hints ? `💡 ×${hints}` : ""))));
  if (q.context) card.append(mdEl(q.context, "md ctx"));
  card.append(mdEl(q.prompt, "md q"));
  const name = `q-${q.id}`;
  if (q.type === "single" || q.type === "multi") {
    const list = el("div", { class: "opts", role: q.type === "single" ? "radiogroup" : "group", "aria-label": q.type === "multi" ? L.all : L.one });
    for (const o of q.options) {
      const input = el("input", {
        type: q.type === "single" ? "radio" : "checkbox", name, value: o.id,
        checked: q.type === "single" ? a.choice === o.id : (a.choices || []).includes(o.id),
        onchange: () => {
          if (q.type === "single") setAns(q.id, { choice: o.id });
          else setAns(q.id, { choices: [...list.querySelectorAll("input:checked")].map((x) => x.value) });
        },
      });
      list.append(el("label", { class: "opt" }, input, el("span", {}, el("b", {}, `${o.id}) `), el("span", { class: "md", html: mdInline(o.text) }))));
    }
    if (q.type === "multi") card.append(el("div", { class: "qhint" }, L.all));
    card.append(list);
  } else if (q.type === "tf") {
    const list = el("div", { class: "tf", role: "radiogroup" });
    for (const [val, label] of [[true, L.t], [false, L.f]]) {
      list.append(el("label", {},
        el("input", { type: "radio", name, checked: a.value === val, onchange: () => setAns(q.id, { value: val }) }),
        el("span", {}, label)));
    }
    card.append(list);
    if (q.justify) {
      const t = el("textarea", { placeholder: q.max_words ? `${L.justify} (${q.max_words} ${L.words} max)` : L.justify,
        value: a.text || "", oninput: () => setAns(q.id, { text: t.value }) });
      autosize(t);
      card.append(t, wordCounter(t, q.max_words, L));
    }
  } else if (q.type === "numeric") {
    const inp = el("input", { type: "text", inputmode: "decimal", class: "num", placeholder: L.num, value: a.raw || "",
      oninput: () => setAns(q.id, { raw: inp.value }) });
    card.append(el("div", { class: "numeric-row" }, inp, q.unit ? el("span", { class: "unit" }, q.unit) : null));
  } else if (q.type === "open") {
    const t = el("textarea", { placeholder: q.max_words ? `${L.answer} (${q.max_words} ${L.words} max)` : L.answer,
      value: a.text || "", oninput: () => setAns(q.id, { text: t.value }) });
    autosize(t);
    card.append(t, wordCounter(t, q.max_words, L));
  }
  return card;
}

// ------------------------------------------------------------------ tentative corrigée (partie faite, ou /a/<id>)

/* view : {parts, head(), again (URL « Repasser », facultative), foot() (facultatif), note (facultative)}.
   Correction sous chaque question. Les réponses rédigées sont notées par Claude (autograde.py) question par
   question : la page suit la correction (barre de progression) et remplace chaque carte dès que sa note arrive.
   ✎ à côté des points : l'élève remplace la note d'une réponse rédigée s'il juge que Claude s'est trompé. */

const GRADE_POLL_MS = 1200;
const gradingActive = (job) => ["queued", "running"].includes(job?.state);
const gradeSig = (g) => JSON.stringify([g?.result, g?.claude?.criteria, g?.claude?.feedback, g?.manual?.score]);

function renderAttempt(app, data, view) {
  clearTimeout(renderAttempt._poll);
  const quiz = data.quiz;
  const st = { data, job: data.autograde, sawActive: gradingActive(data.autograde) };
  const L = ql(quiz);
  const parts = view.parts.filter((k) => attemptParts(data.attempt).includes(k));
  const questions = quiz.questions.filter((q) => parts.includes(q.part));
  const byId = new Map(questions.map((q) => [q.id, q]));
  const single = parts.length === 1 ? parts[0] : null;
  document.title = `${single ? `${partName(single)} — ` : "Tentative — "}${quiz.title}`;
  const [c] = NAV?.byQuiz.get(quiz.id) || [];
  const themeLabel = Object.fromEntries((quiz.themes || []).map((th) => [th.id, th.label]));
  const hints = data.attempt.hints && typeof data.attempt.hints === "object" ? data.attempt.hints : {};
  const themeLink = (q) => {
    if (!q.theme) return null;
    const label = themeLabel[q.theme] || q.theme;
    return c ? el("a", { href: themesUrl(c.slug, q.theme) }, label) : label;
  };
  const url = `/api/attempts/${aid(data.attempt.attempt_id)}`;
  const cards = new Map();
  const stale = new Set();            // cartes à rafraîchir dès que leur éditeur de points se ferme
  const partHeads = new Map();
  const scoreBox = el("div", { class: "score" });
  const status = el("div", { class: "autograde", "aria-live": "polite", hidden: true });
  const bar = el("div", { class: "gradebar", role: "status", "aria-live": "polite", hidden: true });
  /* réponses rédigées pas encore notées (ni par Claude ni à la main) */
  const waiting = () => questions.filter((q) => (st.data.attempt.grading[q.id]?.result?.pending || 0) > 0);

  const makeCard = (q) => resultCard(q, st.data.attempt, L, {
    hints: hints[q.id], themeLink: themeLink(q), job: st.job,
    onPoints: (score) => savePoints(q, score),
    onClose: () => { if (stale.delete(q.id)) refreshCard(q.id); },
  });

  const nodes = [...view.head(st.job), scoreBox, view.note || null, status,
    data.quiz_changed ? el("p", { class: "notice warn" }, `Le quiz a été modifié depuis cette tentative${
      data.attempt.quiz_revision === quiz.revision ? "" : ` (rév. ${data.attempt.quiz_revision} → ${quiz.revision})`}. Les notes affichées suivent la version actuelle.`) : null,
    data.note_status === "changed" ? el("p", { class: "notice warn" }, "La note du cours a été modifiée depuis la création du quiz.") : null];
  const summary = el("div", { class: "results-summary" });   // rempli par les modules (hook results:summary)
  nodes.push(summary);
  for (const k of parts) {
    if (!single) {
      const small = el("small");
      partHeads.set(k, small);
      nodes.push(el("h2", { class: `part-h ${k}`, id: `partie-${CQ.PART_SLUG[k]}` }, partName(k), small));
    }
    for (const q of questions.filter((x) => x.part === k)) {
      const card = makeCard(q);
      cards.set(q.id, card);
      nodes.push(card);
    }
  }
  nodes.push(bar);
  if (view.foot) nodes.push(view.foot());
  const page = el("div", { class: "page attempt" }, ...nodes);
  app.replaceChildren(page);
  paintScore();
  paintGrading();
  CQ.emit("results:summary", { container: summary, attempt: st.data.attempt, quiz });
  for (const [qid, card] of cards) CQ.emit("results:card", { card, q: byId.get(qid), attempt: st.data.attempt, quiz });

  function refreshCard(qid) {
    const old = cards.get(qid);
    if (!old || !old.isConnected) return;
    if (old.querySelector(".pts-editor")) { stale.add(qid); return; }   // saisie en cours : on attend sa fin
    const q = byId.get(qid);
    const fresh = makeCard(q);
    old.replaceWith(fresh);
    cards.set(qid, fresh);
    CQ.emit("results:card", { card: fresh, q, attempt: st.data.attempt, quiz });
  }

  function paintScore() {
    const { attempt } = st.data;
    const t = attempt.totals || {};
    const byPart = t.by_part || {};
    const m = single && byPart[single] ? mastery(byPart[single]) : mastery({ score: t.score, max: t.max, pending: t.pending_points });
    const note = [
      m.graded > 0 ? `${fmt(m.score)} / ${ptsLabel(m.graded)}${m.pending ? " notés" : ""}` : null,
      m.pending > 0 ? `${ptsLabel(m.pending)} à corriger` : null,
      minutes(attempt.duration_s),
      `fait le ${dayFr(attempt.submitted_at)}`,
      single && attemptParts(attempt).length > 1 ? "quiz complet passé d'un coup" : null,
    ].filter(Boolean).join(" · ");
    const draftNext = single && hasDraft(quiz.id, single);
    const live = gradingActive(st.job) && m.pending > 0;   // Claude n'a pas fini : score encore provisoire
    scoreBox.replaceChildren(
      el("b", { class: live ? "na" : TONE_CLS[tone(m.percent)], title: live ? "score provisoire : Claude n'a pas fini de corriger"
        : "score sur les points notés (les points en attente n'y comptent pas)" },
        typeof m.percent === "number" ? pctText(m.percent) : "à corriger", live ? el("small", { class: "live" }, "provisoire") : null),
      el("span", { class: "score-note" }, note), el("span", { class: "grow" }),
      view.again ? el("a", { class: "btn solid", href: view.again }, draftNext ? "↻ Reprendre ta nouvelle tentative" : "↻ Repasser le quiz") : null);
    for (const [k, small] of partHeads) {
      const pm = byPart[k] ? mastery(byPart[k]) : null;
      small.className = pm ? TONE_CLS[tone(pm.percent)] : "";
      small.textContent = pm ? (typeof pm.percent === "number" ? pctText(pm.percent) : "à corriger") : "";
    }
  }

  function paintGrading() {
    clearTimeout(renderAttempt._poll);
    const job = st.job;
    for (const q of waiting()) {
      const w = cards.get(q.id)?.querySelector(".wait");
      if (w) paintWait(w, q.id, job);
    }
    if (gradingActive(job)) {
      status.hidden = true;
      status.replaceChildren();
      const done = (job.graded || []).length;
      const total = Math.max(job.total || 0, done, 1);
      const label = job.state === "queued" ? ["Correction par Claude en file d'attente…"]
        : job.current ? ["Claude corrige ", el("b", {}, job.current), "…"]
          : done === 0 ? ["Claude lit tes réponses…"]
            : done >= total ? ["Claude termine…"] : ["Claude passe à la question suivante…"];
      bar.hidden = false;
      bar.className = "gradebar";
      bar.replaceChildren(
        el("div", { class: "gb-track", "aria-hidden": "true" }, el("div", { class: "gb-fill", style: `width:${Math.max(3, (100 * done) / total)}%` })),
        el("span", { class: "pulse", "aria-hidden": "true" }), el("span", { class: "gb-label" }, ...label),
        el("span", { class: "grow" }), el("span", { class: "gb-count" }, `${done} / ${total}`));
      renderAttempt._poll = setTimeout(poll, GRADE_POLL_MS);
      return;
    }
    if (st.sawActive) {                                  // fin de la correction suivie sur cette page
      st.sawActive = false;
      const failed = job?.state === "failed";
      bar.hidden = false;
      bar.className = `gradebar ${failed ? "failed" : "done"}`;
      bar.replaceChildren(el("div", { class: "gb-track", "aria-hidden": "true" }, el("div", { class: "gb-fill", style: "width:100%" })),
        el("span", { class: "gb-label" }, failed ? "Correction interrompue" : "✓ Correction terminée"));
      setTimeout(() => { bar.classList.add("out"); setTimeout(() => { bar.hidden = true; }, 450); }, 2200);
    }
    const left = waiting();
    const cmd = `corrige mon quiz ${st.data.attempt.attempt_id}`;
    if (job?.state === "failed" && left.length) {
      const btn = el("button", { class: "btn small", type: "button", onclick: () => launch(btn) },
        `Relancer pour ${left.length > 1 ? `les ${left.length} questions restantes` : "la question restante"}`);
      status.hidden = false;
      status.replaceChildren(el("div", { class: "status failed" },
        el("span", {}, `La correction par Claude s'est arrêtée : ${job.error || "erreur inconnue"}.`), btn,
        el("button", { class: "btn ghost small", type: "button", onclick: () => copy(cmd), title: cmd }, "Copier la demande pour Claude Code")));
    } else if (left.length) {
      // tentative ancienne, serveur relancé ou correction automatique coupée (QUIZ_AUTOGRADE=0)
      const btn = el("button", { class: "btn small", type: "button", onclick: () => launch(btn) }, "Faire corriger par Claude");
      status.hidden = false;
      status.replaceChildren(el("div", { class: "status idle" }, btn,
        el("span", {}, `${left.length > 1 ? `${left.length} réponses rédigées pas encore notées` : "Une réponse rédigée pas encore notée"} : Claude les note au barème et t'explique ce qui manque.`)));
    } else {
      status.hidden = true;
      status.replaceChildren();
    }
  }

  async function launch(btn) {
    btn.disabled = true;
    try {
      const res = await api("POST", `${url}/review`, {});
      st.job = res.autograde;
      st.sawActive = true;
      paintScore();
      paintGrading();
      refreshPills();
    } catch (err) {
      btn.disabled = false;
      toast(`Impossible de lancer la correction : ${err.message}`, true);
    }
  }

  async function poll() {
    if (!page.isConnected) return;
    let next = null;
    try { next = await api("GET", url); } catch (_) { /* serveur momentanément injoignable : on réessaie */ }
    if (!page.isConnected) return;
    if (!next) { renderAttempt._poll = setTimeout(poll, GRADE_POLL_MS); return; }
    apply(next);
    if (!gradingActive(st.job)) {
      await refreshNav();
      refreshPills();
    }
  }

  /* nouvelles données : seules les cartes dont la note a changé sont remplacées */
  function apply(next) {
    const before = st.data.attempt.grading || {};
    st.data = { ...st.data, attempt: next.attempt, autograde: next.autograde ?? st.job };
    st.job = next.autograde ?? st.job;
    for (const q of questions) {
      if (gradeSig(before[q.id]) !== gradeSig(next.attempt.grading?.[q.id])) refreshCard(q.id);
    }
    paintScore();
    paintGrading();
  }

  function refreshPills() {
    const pills = page.querySelector("nav.pills");
    const fresh = view.head(st.job).find((n) => n instanceof Element && n.matches("nav.pills"));
    if (pills && fresh) pills.replaceWith(fresh);
  }

  async function savePoints(q, score) {
    try {
      const res = await api("PATCH", `${url}/points`, { grades: { [q.id]: { score } } });
      stale.delete(q.id);
      const before = st.data.attempt.grading || {};
      st.data = { ...st.data, attempt: res.attempt };
      for (const x of questions) {
        if (x.id === q.id || gradeSig(before[x.id]) !== gradeSig(res.attempt.grading?.[x.id])) {
          const card = cards.get(x.id);
          card?.querySelector(".pts-editor")?.remove();         // l'éditeur de q se referme avec le nouveau rendu
          refreshCard(x.id);
        }
      }
      paintScore();
      paintGrading();
      toast(score === null ? `${q.id} : note de Claude rétablie.` : `${q.id} : ${fmt(score)} / ${fmt(q.points)} pt enregistrés.`);
      await refreshNav();
      refreshPills();
      return true;
    } catch (err) {
      toast(`Échec de l'enregistrement : ${err.message}`, true);
      return false;
    }
  }
}

/* Texte d'attente d'une réponse rédigée pas encore notée, selon l'état de la correction. */
function paintWait(w, qid, job) {
  const active = gradingActive(job);
  const now = active && job.current === qid;
  w.className = `wait${now ? " now" : active ? "" : " idle"}`;
  w.textContent = now ? "Claude corrige cette question…"
    : active ? "En attente de Claude…"
      : "Pas encore notée : lance la correction par Claude, ou indique tes points avec ✎.";
}

/* Les pourcentages du menu et des onglets viennent de /api/stats : on les relit après une nouvelle note. */
async function refreshNav() {
  try { await loadNav(true); renderSide(CUR); } catch (_) { /* on garde les anciens chiffres */ }
}

/* Points d'une question à barème : affichage, puis éditeur (✎) qui remplace la note par celle de l'élève. */
function pointsBox(q, res, g, opts) {
  const tk = opts.tk;
  const manual = res.rubric_by === "manual";
  const pend = res.pending > 0;
  const wrap = el("span", { class: "pts" });
  const show = () => {
    // note de Claude seulement s'il a noté la question (sinon computed_score n'est que la portion automatique)
    const before = Array.isArray(g.claude?.criteria) && typeof res.computed_score === "number" ? res.computed_score : null;
    const markTitle = manual ? `Points modifiés par toi${before !== null ? ` · note de Claude : ${fmt(before)} / ${fmt(res.max)}` : ""}`
      : pend ? `${ptsLabel(res.pending)} en attente de correction` : null;
    wrap.replaceChildren(
      el("span", { class: `mark ${tk}`, title: markTitle },
        pend && !(res.score > 0) ? "à corriger" : `${fmt(res.score)} / ${fmt(res.max)}`,
        manual ? el("i", { class: "mod" }, "modifié") : null),
      opts.onPoints && res.rubric_by !== "empty" ? el("button", { class: "pts-btn", type: "button", title: "Modifier les points (si la note de Claude te semble fausse)",
        "aria-label": `Modifier les points de ${q.id}`, onclick: edit }, "✎") : null);
  };
  const edit = () => {
    const input = el("input", { type: "number", class: "pts-in", min: "0", max: String(res.max), step: "0.25",
      value: String(res.score ?? 0), "aria-label": `Points de ${q.id} sur ${fmt(res.max)}` });
    const ok = el("button", { class: "btn small solid", type: "button", onclick: save }, "OK");
    const close = () => { show(); opts.onClose?.(); };
    async function save() {
      const v = Number(String(input.value).replace(",", "."));
      if (!Number.isFinite(v) || v < 0 || v > res.max) { input.setCustomValidity(`Entre 0 et ${fmt(res.max)}`); input.reportValidity(); return; }
      ok.disabled = true;
      if (!(await opts.onPoints(Math.round(v * 100) / 100))) ok.disabled = false;
    }
    input.addEventListener("input", () => input.setCustomValidity(""));
    input.addEventListener("keydown", (e) => {
      if (e.key === "Enter") { e.preventDefault(); save(); }
      if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(); }
    });
    wrap.replaceChildren(el("span", { class: "pts-editor" }, input, el("span", { class: "pts-max" }, `/ ${fmt(res.max)}`), ok,
      el("button", { class: "btn small ghost", type: "button", onclick: close }, "Annuler"),
      manual ? el("button", { class: "pts-reset", type: "button", title: "Effacer tes points et revenir à la note de Claude",
        onclick: async (e) => { e.currentTarget.disabled = true; if (!(await opts.onPoints(null))) e.currentTarget.disabled = false; } },
      "Note de Claude") : null));
    input.focus();
    input.select();
  };
  show();
  return wrap;
}

/* Carte d'une question corrigée : ta réponse, puis UN bloc de correction (note et retour de Claude, barème,
   bonne réponse, réponse modèle, explication). opts : {hints, themeLink, job, onPoints, onClose}. */
function resultCard(q, attempt, L, opts = {}) {
  const a = attempt.answers[q.id] || {};
  const g = attempt.grading[q.id] || {};
  const res = g.result || { score: 0, max: q.points, pending: 0 };
  const ans = q.answer || {};
  const claude = g.claude || {};
  const rubric = rubricOf(q);
  const ratio = res.max > 0 ? res.score / res.max : 0;
  const pend = res.pending > 0;
  const tk = pend ? "pend" : ratio >= 0.999 ? "ok" : ratio > 0 ? "mid" : "ko";
  const hints = opts.hints;
  const mark = rubric.length ? pointsBox(q, res, g, { ...opts, tk })
    : el("span", { class: `mark ${tk}` }, `${fmt(res.score)} / ${fmt(res.max)}`);
  const card = el("section", { class: `ann res-${tk}`, id: q.id },
    el("div", { class: "q-head" }, el("b", { class: "qid" }, q.id),
      el("small", { class: "qtype" }, `${TYPE_LABEL[q.type] || q.type} · ${ptsLabel(q.points)}`),
      el("span", { class: "q-side" },
        Number.isInteger(hints) && hints > 0 ? el("span", { class: "hint-count", title: "indices demandés pendant le quiz" }, `💡 ×${hints}`) : null,
        mark)));
  if (q.context) card.append(mdEl(q.context, "md ctx"));
  card.append(mdEl(q.prompt, "md q"));

  const optLine = (id) => {
    const o = (q.options || []).find((x) => x.id === id);
    return el("span", {}, el("b", {}, `${id}) `), o ? el("span", { class: "md", html: mdInline(o.text) }) : null);
  };
  const none = (txt = "Sans réponse.") => el("div", { class: "muted" }, txt);

  // ta réponse
  const yours = el("div", { class: "a" }, el("div", { class: "l" }, "Ta réponse"));
  const chosen = q.type === "single" ? (a.choice ? [a.choice] : []) : q.type === "multi" ? a.choices || [] : [];
  if (q.type === "single" || q.type === "multi") yours.append(...(chosen.length ? chosen.map((id) => el("div", {}, optLine(id))) : [none()]));
  else if (q.type === "tf") {
    yours.append(typeof a.value === "boolean" ? el("div", {}, el("b", {}, a.value ? L.t : L.f)) : none());
    // quiz complet (correction) : la justification attendue est décrite dans answer.justify
    const just = String(a.text || "").trim();
    if ((q.justify || ans.justify) && (just || typeof a.value === "boolean")) yours.append(just ? el("div", { class: "user-text" }, a.text) : none("Sans justification."));
  } else if (q.type === "numeric") yours.append(a.raw ? el("div", {}, `${a.raw}${q.unit ? ` ${q.unit}` : ""}`) : none());
  else if (q.type === "open") yours.append(String(a.text || "").trim() ? el("div", { class: "user-text" }, a.text) : none("Sans réponse (0 pt)."));
  card.append(yours);

  // un seul bloc de correction
  const manual = res.rubric_by === "manual";
  const label = { ok: "Juste", mid: "Partiel", ko: "Faux", pend: "À corriger" }[tk];
  const by = manual ? "points modifiés par toi" : res.rubric_by === "claude" ? "corrigé par Claude"
    : res.rubric_by === "self" ? "ton auto-correction" : null;
  const box = el("div", { class: `side-note corr s-${tk}` },
    el("div", { class: "h" }, label, rubric.length && by ? el("span", { class: "by" }, ` · ${by}`) : null));

  if (rubric.length) {
    const text = String(a.text || "").trim();
    const crit = Array.isArray(claude.criteria) ? new Set(claude.criteria)
      : res.rubric_by === "self" && Array.isArray(g.self?.criteria) ? new Set(g.self.criteria) : null;
    if (res.rubric_by === "cap") box.append(el("p", { class: "small muted" }, "Verdict faux : la justification ne rapporte pas de points."));
    else if (pend) {
      const w = el("div", { class: "wait" });
      paintWait(w, q.id, opts.job);
      box.append(w);
    }
    if (claude.feedback) box.append(el("div", { class: "fb" }, mdEl(claude.feedback, "md")));
    if (crit && text) {
      box.append(el("div", { class: "crit" }, ...rubric.map((r) => {
        const ok = crit.has(r.id);
        return el("div", { class: `k${ok ? "" : " miss"}` }, el("span", { class: ok ? "ok" : "ko" }, ok ? "✓" : "✗"),
          el("span", { class: "md", html: mdInline(r.criterion) }), el("span", { class: "crit-pts" }, `${ok ? "" : "0 / "}${fmt(r.points)} pt`));
      })));
    }
  } else if (claude.feedback || claude.override_auto) {
    box.append(el("div", { class: "fb" }, claude.feedback ? mdEl(claude.feedback, "md") : null,
      claude.override_auto ? el("p", { class: "small" }, `Note automatique corrigée à ${fmt(claude.override_auto.score)} pt : ${claude.override_auto.reason}`) : null));
  }

  // bonne réponse
  if (q.type === "single" || q.type === "multi") {
    const correct = q.type === "single" ? [ans.correct] : ans.correct || [];
    const fb = q.option_feedback || {};
    if (ratio < 0.999) box.append(...correct.map((id) => el("div", { class: "k" }, el("span", { class: "ok" }, "✓"), optLine(id))));
    for (const id of chosen) {
      if (!correct.includes(id) && fb[id]) box.append(el("div", { class: "k" }, el("span", { class: "ko" }, "✗"),
        el("span", {}, el("b", {}, `${id}) `), el("span", { class: "md", html: mdInline(fb[id]) }))));
    }
  } else if (q.type === "tf") {
    const ok = typeof a.value === "boolean" && a.value === ans.value;
    box.append(el("div", { class: "k" }, el("span", { class: ok ? "ok" : "ko" }, ok ? "✓" : "✗"), `Attendu : ${ans.value ? L.t : L.f}`));
  } else if (q.type === "numeric") {
    const ok = g.auto?.correct;
    const tol = ans.tolerance ? ` ± ${fmt(ans.tolerance)}${ans.relative ? " × |valeur|" : ""}` : "";
    box.append(el("div", { class: "k" }, el("span", { class: ok ? "ok" : "ko" }, ok ? "✓" : "✗"),
      `Attendu : ${fmt(ans.value)}${tol}${ans.unit ? ` ${ans.unit}` : ""}`));
  }

  // réponse modèle et explication, dans le même bloc
  const holder = (q.type === "tf" ? ans.justify : ans) || {};
  if (rubric.length && holder.model_answer) box.append(el("div", { class: "model" }, el("div", { class: "sub" }, "Réponse modèle"), mdEl(holder.model_answer, "md")));
  if (q.explanation) box.append(mdEl(q.explanation, "md expl"));
  if (q.type === "single" || q.type === "multi") {
    const others = Object.entries(q.option_feedback || {}).filter(([id]) => !chosen.includes(id));
    if (others.length) {
      box.append(el("details", { class: "distractors" }, el("summary", {}, "Pourquoi les autres options sont fausses"),
        el("ul", {}, others.map(([id, v]) => el("li", {}, el("b", {}, `${id}) `), el("span", { html: mdInline(v) }))))));
    }
  }
  card.append(box);

  const ref = q.source_ref || {};
  const heads = [].concat(ref.heading || []);
  if (heads.length || opts.themeLink) {
    card.append(el("p", { class: "src" },
      opts.themeLink ? el("span", {}, "Thématique : ", opts.themeLink) : null,
      heads.length ? el("span", {}, `À relire : ${heads.join(" ; ")}${ref.pages ? ` (${ref.pages})` : ""}`) : null));
  }
  return card;
}

// ------------------------------------------------------------------ tentative précise (/a/<attempt_id>)

async function viewAttempt(app, attemptId) {
  const data = await api("GET", `/api/attempts/${aid(attemptId)}`);
  const quiz = data.quiz;
  const [c, sq] = NAV.byQuiz.get(quiz.id) || [];
  CUR = { slug: c?.slug, quiz_id: quiz.id };
  renderSide(CUR);
  const parts = PARTS.filter((k) => attemptParts(data.attempt).includes(k));
  const latest = parts.every((k) => sq?.parts?.[k]?.last_attempt_id === attemptId);
  renderAttempt(app, data, {
    parts,
    head: () => [back(partUrl(quiz.id, parts[0] || "core"), shortTitle(quiz.title)),
      el("div", { class: "over" }, c ? el("a", { href: courseUrl(c.slug) }, c.name) : quiz.course?.name || "",
        quiz.scope?.label ? ` · ${quiz.scope.label}` : ""),
      el("h1", { class: "t", title: quiz.title }, shortTitle(quiz.title)),
      el("p", { class: "instr" }, `Tentative du ${dateFr(data.attempt.submitted_at)} · ${parts.map(partName).join(" + ") || "aucune partie"}`)],
    note: latest ? null : el("p", { class: "notice" }, "Ce n'est pas ta tentative retenue : la page du quiz montre la plus récente. ",
      el("a", { href: partUrl(quiz.id, parts[0] || "core") }, "Voir la page du quiz")),
    again: parts.length === 1 ? partUrl(quiz.id, parts[0], { nouveau: true }) : null,
  });
}

// ------------------------------------------------------------------ routeur

function customRoute(parts) {
  for (const r of CQ.routes) {
    let ctx = null;
    try { ctx = r.match(parts); } catch (err) { console.error(`course-quiz : route « ${r.name} » en erreur`, err); }
    if (ctx !== null && ctx !== undefined && ctx !== false) return { route: r, ctx };
  }
  return null;
}

async function route() {
  const app = $("#app");
  clearInterval(route._iv);
  clearTimeout(renderAttempt._poll);
  takeState = null;
  window.onbeforeunload = null;
  window.onpagehide = null;
  viewThemes.close = null;
  let page = { name: "unknown", ctx: {} };
  const dec = (s) => { try { return decodeURIComponent(s); } catch (_) { return s; } };
  const parts = location.pathname.split("/").filter(Boolean).map(dec);
  const params = new URLSearchParams(location.search);
  try {
    await loadNav();
    const custom = customRoute(parts);
    if (custom) {
      CUR = {};
      renderSide(CUR);
      page = { name: custom.route.name, ctx: custom.ctx };
      await custom.route.view(app, custom.ctx);
    } else if (parts.length === 0) {
      CUR = { home: true };
      renderSide(CUR);
      page = { name: "index", ctx: {} };
      await viewHome(app);
    } else if (parts[0] === "c" && parts[1] && (parts.length === 2 || (parts[2] === "thematiques" && parts.length <= 4))) {
      const slug = parts[1];
      CUR = { slug };
      renderSide(CUR);
      if (parts.length === 2) {
        page = { name: "course", ctx: { slug } };
        viewCourse(app, slug);
      } else {
        page = { name: "themes", ctx: { slug, theme_id: parts[3] || null } };
        viewThemes(app, slug, parts[3] || null);
      }
    } else if (parts[0] === "q" && parts[1] && parts.length <= 3) {
      const id = parts[1];
      const [c, sq] = NAV.byQuiz.get(id) || [];
      const k = parts.length === 3 ? CQ.partKey(parts[2]) : null;
      if (k !== "core" && k !== "deep") {               // /q/<id>, /q/<id>/complet… : la partie où on en est
        location.replace(partUrl(id, nextPart(sq), { retour: safeRetour(params.get("retour")) }) + location.hash);
        return;
      }
      CUR = { slug: c?.slug, quiz_id: id };
      renderSide(CUR);
      page = await viewQuiz(app, id, k, { fresh: params.has("nouveau"), retour: safeRetour(params.get("retour")) });
    } else if (parts[0] === "a" && parts.length === 2) {
      page = { name: "results", ctx: { attempt_id: parts[1] } };
      await viewAttempt(app, parts[1]);
    } else if (parts[0] === "dashboard") {
      location.replace("/");                            // l'ancien tableau de bord : remplacé par les pages de cours
      return;
    } else {
      CUR = {};
      renderSide(CUR);
      document.title = "Page inconnue — course-quiz";
      app.replaceChildren(pageEl(back("/", "Accueil"), el("div", { class: "empty" }, "Page inconnue.")));
    }
  } catch (err) {
    if (NAV) renderSide(CUR);
    app.replaceChildren(pageEl(back("/", "Accueil"), el("div", { class: "empty error" }, `Erreur : ${err.message}`)));
  }
  // Les vues sont asynchrones : le navigateur a résolu l'ancre avant que le DOM n'existe (#A15 depuis le panneau
  // d'une thématique…). On rejoue le saut une fois la page rendue.
  jumpToHash();
  CQ.page = page;
  CQ.emit("page", CQ.page);
}


// ------------------------------------------------------------------ démarrage

if (typeof window !== "undefined" && typeof document !== "undefined") {
  window.addEventListener("DOMContentLoaded", route);
  window.addEventListener("hashchange", jumpToHash);   // ancres d'une même page (#A15…)
  document.addEventListener("keydown", (e) => {        // Échap ferme le panneau d'une thématique (pas le chat ouvert)
    if (e.key !== "Escape" || !viewThemes.close) return;
    if (document.body.classList.contains("chat-open")) return;
    viewThemes.close();
  });
}
if (typeof module !== "undefined") {
  module.exports = { md, words, esc, CQ, draftKey, migrateDraft, loadDraft, draftStarted, hintTarget, recordHint,
    nextPart, weekNum, safeRetour, query };
}

"use strict";
/* course-quiz — application : barre latérale (cours → quiz), accueil (/), page de cours (/c/<slug>), thématiques
   (/c/<slug>/thematiques[/<thème>]), quiz en deux parties (/q/<id>/concept · /approfondir : le formulaire, ou la
   correction de la tentative retenue de la partie), tentative précise (/a/<attempt_id>).
   Aucune note n'est calculée ici : quizlib.py note, stats.py agrège (GET /api/stats). */

// ------------------------------------------------------------------ utilitaires

const $ = (sel, el = document) => el.querySelector(sel);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const aid = (id) => encodeURIComponent(id).replace(/%40/g, "@");
// interface en anglais : point décimal
const fmt = (x) => (x === null || x === undefined ? "—" : String(Math.round(x * 100) / 100));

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
  if (!r.ok) throw Object.assign(new Error((data && data.error) || `HTTP ${r.status}`), { status: r.status });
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
  return isNaN(d) ? iso : d.toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" });
}

function duration(s) {
  if (s === null || s === undefined) return "—";
  const m = Math.floor(s / 60), sec = s % 60;
  return m >= 60 ? `${Math.floor(m / 60)} h ${String(m % 60).padStart(2, "0")}` : `${m} min ${String(sec).padStart(2, "0")}`;
}

const nQuestions = (n) => `${n} question${n === 1 ? "" : "s"}`;
const nQuiz = (n) => `${n} ${n === 1 ? "quiz" : "quizzes"}`;
const ptsLabel = (x) => `${fmt(x)} ${Number(x) === 1 ? "pt" : "pts"}`;

const CHAT_ICON = '<svg class="chat-ic" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M4 5h16v11H10l-5 4v-4H4z"/></svg>';

// ------------------------------------------------------------------ mini-Markdown (sous-ensemble autorisé par question-design.md)

function tex(src, display) {
  if (typeof window !== "undefined" && window.katex) {
    try { return window.katex.renderToString(src, { displayMode: display, throwOnError: false, output: "html" }); } catch (_) { /* repli */ }
  }
  return `<code class="tex">${esc(display ? `$$${src}$$` : `$${src}$`)}</code>`;
}

/* Texte brut d'un titre de section qui contient du TeX (« Conditions for a $\sigma$-algebra ») : liens de slides, infobulles,
   liste « To review » et repli « Reread: … » sont du texte (coupé par une ellipse, mis dans un attribut title) où le TeX
   s'afficherait tel quel. Mêmes délimiteurs que md() (`\$` échappé, `$$…$$`, `$…$` sur une ligne) ; hors des délimiteurs, le texte
   n'est pas touché. Lettres grecques et symboles courants en Unicode, \frac{a}{b} → a/b, exposants et indices chiffrés, le reste
   perd ses accolades et ses antislashs. */
const TEX_SYMBOLS = {
  alpha: "α", beta: "β", gamma: "γ", delta: "δ", epsilon: "ε", varepsilon: "ε", zeta: "ζ", eta: "η", theta: "θ", vartheta: "θ", iota: "ι",
  kappa: "κ", lambda: "λ", mu: "μ", nu: "ν", xi: "ξ", pi: "π", rho: "ρ", sigma: "σ", tau: "τ", upsilon: "υ", phi: "φ", varphi: "φ",
  chi: "χ", psi: "ψ", omega: "ω", Gamma: "Γ", Delta: "Δ", Theta: "Θ", Lambda: "Λ", Xi: "Ξ", Pi: "Π", Sigma: "Σ", Phi: "Φ", Psi: "Ψ",
  Omega: "Ω", infty: "∞", partial: "∂", nabla: "∇", sum: "∑", prod: "∏", int: "∫", in: "∈", notin: "∉", leq: "≤", le: "≤", geq: "≥",
  ge: "≥", neq: "≠", ne: "≠", approx: "≈", sim: "∼", times: "×", cdot: "·", cdots: "⋯", ldots: "…", dots: "…", pm: "±", to: "→",
  rightarrow: "→", leftarrow: "←", Rightarrow: "⇒", Leftrightarrow: "⇔", mapsto: "↦", ell: "ℓ", forall: "∀", exists: "∃", cup: "∪", cap: "∩",
  subset: "⊂", emptyset: "∅", circ: "∘", mid: "|", top: "ᵀ", lvert: "|", rvert: "|", langle: "⟨", rangle: "⟩", ",": " ", ";": " ", ":": " ", "!": "", " ": " ", "{": "{", "}": "}", "%": "%", "&": "&", "#": "#", _: "_",
};
const SUP = { 0: "⁰", 1: "¹", 2: "²", 3: "³", 4: "⁴", 5: "⁵", 6: "⁶", 7: "⁷", 8: "⁸", 9: "⁹", "+": "⁺", "-": "⁻", n: "ⁿ", T: "ᵀ", "ᵀ": "ᵀ" };
const SUB = { 0: "₀", 1: "₁", 2: "₂", 3: "₃", 4: "₄", 5: "₅", 6: "₆", 7: "₇", 8: "₈", 9: "₉", "+": "₊", "-": "₋", i: "ᵢ", j: "ⱼ", n: "ₙ" };
const script = (x, table, mark) => (x && x.split("").every((c) => table[c]) ? x.split("").map((c) => table[c]).join("") : x.length > 1 ? `${mark}(${x})` : `${mark}${x}`);
function texToText(t) {
  let s = String(t);
  const group = "\\{([^{}]*)\\}";
  for (let i = 0; i < 6; i++) {                                 // groupes imbriqués : de l'intérieur vers l'extérieur
    const before = s;
    s = s.replace(new RegExp(`\\\\(?:frac|dfrac|tfrac)${group}${group}`, "g"), "$1/$2")
      .replace(new RegExp(`\\\\sqrt${group}`, "g"), "√$1")
      .replace(new RegExp(`\\\\(?:text|textbf|textit|mathrm|mathbf|mathit|mathcal|mathbb|mathsf|boldsymbol|bm|operatorname|hat|bar|tilde|vec|overline|widehat)${group}`, "g"), "$1");
    if (s === before) break;
  }
  s = s.replace(/\\(?:left|right|big|Big|bigg|Bigg)(?![A-Za-z])/g, "")
    .replace(/\\([A-Za-z]+|[^A-Za-z])/g, (m, name) => (Object.hasOwn(TEX_SYMBOLS, name) ? TEX_SYMBOLS[name] : name))
    .replace(/\^(?:\{([^{}]*)\}|([^\s{}\\]))/g, (m, g, c) => script(g ?? c, SUP, "^"))
    .replace(/_(?:\{([^{}]*)\}|([^\s{}\\]))/g, (m, g, c) => script(g ?? c, SUB, "_"));
  return s.replace(/[{}]/g, "").replace(/\s+/g, " ").trim();
}
function plainTeX(src) {
  if (typeof src !== "string" || !src.includes("$")) return src;
  return src.replace(/\\\$/g, "\u0001").replace(/\$\$([\s\S]+?)\$\$/g, (_, t) => texToText(t)).replace(/\$([^$\n]+?)\$/g, (_, t) => texToText(t))
    .replace(/\u0001/g, "$");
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
  // ligne `|---|:---:|` : découpée à la main, pas par une regex à `\s*` adjacents (cubique sur une longue ligne d'espaces)
  const isTableSep = (l) => {
    let t = l.trim();
    if (t.startsWith("|")) t = t.slice(1);
    if (t.endsWith("|")) t = t.slice(0, -1);
    return t.split("|").every((c) => /^\s*:?-{3,}:?\s*$/.test(c));
  };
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
   Réservés (émis par d'autres modules) : "hint:used" {quiz_id, part, qid} (chat.js) · "chat:open" {context, prompt?}.
   Points d'accroche de la fondation (schema.md, « Points d'accroche de l'interface ») : "take:update" {quiz, part,
   questions, answered:Set<qid>, draft} (affichage du formulaire, puis à chaque réponse enregistrée : léger et
   idempotent) · "results:update" {attempt, quiz, questions, job} (affichage de la correction, après chaque carte
   rafraîchie et chaque relevé de la correction par Claude). Pages `take` et `attempt` : div.qlayout > div.qmain +
   aside#qnav.qnav (vide, pour navigator.js). CQ.nav / CQ.h : accès aux données de navigation et aux aides ;
   CQ.h.courseHead(c, tab) = l'en-tête d'une page de cours (retour + titre, bannière d'archivage, statistiques, onglets
   Quizzes / Themes + icône de la cheat sheet) : les pages de modules (cheat sheet) l'utilisent pour ressembler aux pages
   Quizzes et Themes. CQ.h.back(href, label) = la flèche de retour (icône seule) ; CQ.h.titleRow(back, h1, over?) = le
   bloc « flèche + titre » qui la place dans la marge à gauche du titre. */

const PART_KEYS = { core: "core", concept: "core", deep: "deep", "deep-dive": "deep", approfondir: "deep", complet: "all", tout: "all", all: "all" };

const CQ = {
  routes: [],                                  // {name, match(parts) -> ctx | null, view: async (app, ctx) => void}
  register(name, match, view) { CQ.routes.push({ name, match, view }); return CQ; },
  handlers: {},
  on(evt, fn) { (CQ.handlers[evt] ||= []).push(fn); return CQ; },
  emit(evt, payload) {                         // synchrone ; un handler en erreur n'arrête pas les autres
    for (const fn of (CQ.handlers[evt] || []).slice()) {
      try { fn(payload); } catch (err) { console.error(`course-quiz: handler "${evt}" failed`, err); }
    }
  },
  PART_LABEL: { core: "Concept", deep: "Deep dive" },
  PART_SLUG: { core: "concept", deep: "deep" },
  partKey: (s) => (typeof s === "string" && Object.hasOwn(PART_KEYS, s) ? PART_KEYS[s] : null),  // "core" | "deep" | "all" | null
  page: null,                                  // dernier {name, ctx} émis
  h: { el, api, md, mdEl, mdInline, plainTeX, esc, toast, store, fmt, dateFr, duration, aid, words, courseHead },
};
if (typeof window !== "undefined") window.CQ = CQ;

// ------------------------------------------------------------------ parties, URL

const PARTS = ["core", "deep"];
const partName = (k) => CQ.PART_LABEL[k] || k;
const TYPE_LABEL = { single: "single choice", multi: "multiple choice", tf: "true / false", numeric: "numeric answer", open: "open question" };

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
const themesUrl = (slug, tid = null) => `${courseUrl(slug)}/themes${tid ? `/${encodeURIComponent(tid)}` : ""}`;
const cheatsheetUrl = (slug) => `${courseUrl(slug)}/cheatsheet`;
const attemptParts = (a) => (Array.isArray(a?.parts) && a.parts.length ? a.parts : PARTS);  // absent = les deux parties

/* ?from= (ancien ?retour=) : seul un retour vers une page de thématique est accepté (il finit dans un href).
   Ancien chemin /thematiques/ encore accepté. */
const RETOUR_RE = /^\/c\/[A-Za-z0-9_.:%-]{1,200}\/(?:themes|thematiques)\/[A-Za-z0-9_.:%-]{1,200}$/;
const safeRetour = (s) => (typeof s === "string" && RETOUR_RE.test(s) ? s : null);
const backParam = (params) => safeRetour(params.get("from") ?? params.get("retour"));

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

// ------------------------------------------------------------------ temps actif par quiz

/* Temps actif d'une partie : temps passé PAGE DU FORMULAIRE OUVERTE, il s'arrête dès qu'on la quitte (navigation,
   fermeture) et reprend au retour. Choix de l'utilisateur : aucune pause sur onglet masqué ni inactivité. Seule
   protection : un pas de tick ne compte jamais plus de TICK_CAP_MS (veille de la machine : on ne perd rien de plus
   de 2 min, on n'en gagne pas non plus).
   Stockage : course-quiz:time:<quiz_id>:<core|deep> → {ms}, clé SÉPARÉE du brouillon (le brouillon n'existe qu'à la
   première réponse et draftStarted() ignore le temps : ouvrir un quiz sans répondre ne doit pas faire apparaître
   « draft in progress / Resume » sur sa carte). Effacée à l'envoi et par « Start over » ; la carte du quiz l'ajoute
   au total. À l'envoi, la page transmet active_s (secondes) ; le serveur en fait duration_s + duration_kind "active". */
const TIME_PREFIX = "course-quiz:time:";
const TICK_CAP_MS = 120000;
const SAVE_EVERY_MS = 5000;
const ACTIVE_MAX_S = 86400;                     // comme quizlib.ACTIVE_MAX_S
const LEGACY_MAX_S = 10800;                     // comme quizlib.LEGACY_MAX_S (3 h)
const timeKey = (id, k) => `${TIME_PREFIX}${id}:${k}`;
const finiteMs = (v) => (typeof v === "number" && Number.isFinite(v) && v > 0 ? v : 0);

/** Accumulateur de temps actif, pur : l'horloge (`now`) et le stockage (`load`, `save`) sont injectés.
 *  start() lance le compte (l'écart avec l'arrêt précédent n'est jamais compté) ; tick() ajoute min(now − dernier
 *  tick, capMs) et écrit (save) au plus toutes les `saveEveryMs` ; flush() = tick + écriture si la valeur a changé ;
 *  stop() = flush puis arrêt ; discard() = arrêt définitif sans plus rien écrire (« Start over », envoi réussi, quiz
 *  supprimé). ms() / seconds() : temps accumulé. Reprend à la valeur de load() (nombre de ms, sinon 0). */
function createActiveClock({ now = Date.now, capMs = TICK_CAP_MS, saveEveryMs = SAVE_EVERY_MS, load = () => 0, save = () => {} } = {}) {
  let ms = finiteMs(load());
  let last = null;                              // instant du dernier tick ; null = à l'arrêt
  let saved = ms;                               // dernière valeur écrite (ou lue)
  let savedAt = 0;
  let dead = false;
  const write = (t) => {
    savedAt = t;
    if (!dead && ms !== saved) { saved = ms; save(ms); }
  };
  const clock = {
    start() {
      if (dead || last !== null) return clock;
      last = savedAt = now();
      return clock;
    },
    tick() {
      if (dead || last === null) return ms;
      const t = now();
      if (t > last) ms += Math.min(t - last, capMs);   // horloge reculée : rien (jamais de temps négatif)
      last = t;
      if (saveEveryMs > 0 && t - savedAt >= saveEveryMs) write(t);
      return ms;
    },
    flush() { clock.tick(); write(now()); return ms; },
    stop() { clock.flush(); last = null; return ms; },
    discard() { dead = true; last = null; return ms; },
    ms: () => ms,
    seconds: () => Math.round(ms / 1000),
  };
  return clock;
}

/** Un événement `storage` (déclenché dans les AUTRES onglets seulement) annonce-t-il que l'une des clés `keys` a été
 *  effacée ? C'est le cas quand le même quiz est ouvert ailleurs et que la partie y est envoyée, recommencée ou
 *  supprimée (ou quand le stockage est vidé : key === null). Pur (testé sous node). */
function storageRemoved(e, keys) {
  return !!e && e.newValue === null && (e.key === null || keys.includes(e.key));
}

/** Temps (secondes) d'une tentative à afficher, ou null : miroir de quizlib.attempt_time. `duration_kind: "active"` :
 *  temps actif (borné à 24 h) ; tentative ancienne (durée mur-à-mur, onglet resté ouvert des jours) : seulement si ≤ 3 h. */
function attemptTimeSeconds(att) {
  const d = att && att.duration_s;
  if (typeof d !== "number" || !Number.isFinite(d) || d < 0) return null;
  const s = Math.round(d);
  if (att.duration_kind === "active") return Math.min(s, ACTIVE_MAX_S);
  return s <= LEGACY_MAX_S ? s : null;
}

/** Temps (secondes) mémorisé dans ce navigateur pour un quiz non soumis : somme des clés course-quiz:time:<id>:*. */
function localTimeSeconds(id) {
  return store.keys(`${TIME_PREFIX}${id}:`).reduce((sum, key) => sum + finiteMs((store.get(key) || {}).ms) / 1000, 0);
}

/** Temps total d'un quiz : tentatives envoyées (time_s de /api/stats) + parties en cours (localStorage). */
const totalTimeSeconds = (serverS, localS) => finiteMs(serverS) + finiteMs(localS);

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
const pctText = (p) => (typeof p === "number" ? `${fmt(p)}%` : "—");
/* Durée lisible : « < 1 min » sous la minute (arrondir au-dessus affichait « 1 min » pour 3 s), minutes entières jusqu'à 1 h, puis
   « 1 h 30 ». */
const minutes = (s) => {
  if (typeof s !== "number") return "—";
  if (s < 60) return "< 1 min";
  // 59 min 30 s et plus s'arrondiraient à « 60 min » : on passe à l'heure (« 1 h 00 ») avant d'arrondir
  return s >= 3570 ? duration(Math.max(s, 3600)) : `${Math.round(s / 60)} min`;
};
/* Libellé « ⏱ … total » d'un billet : rien sous SPENT_MIN_S (quiz ouvert puis refermé : quelques secondes ne disent rien), « < 1 min »
   de 15 à 59 s, puis `minutes`. */
const SPENT_MIN_S = 15;
const spentLabel = (s) => (typeof s === "number" && s >= SPENT_MIN_S ? `⏱ ${minutes(s)} total` : null);
const dayFr = (iso) => { const d = new Date(iso || ""); return isNaN(d) ? "—" : d.toLocaleDateString("en-GB", { day: "numeric", month: "long" }); };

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
let navAsked = 0, navGot = 0;                    // deux relectures en vol : la plus ancienne n'écrase jamais la plus récente
async function loadNav(force = false) {
  if (NAV && !force) return NAV;
  const n = ++navAsked;
  const [stats, prefs] = await Promise.all([
    api("GET", "/api/stats"),
    api("GET", "/api/prefs").catch(() => ({ archived: [] })),
  ]);
  if (stats.levels) LEVELS = { ...LEVELS, ...stats.levels };
  if (n < navGot) return NAV;
  navGot = n;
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
  const m = /^\/c\/([^/]+)\/(?:themes|thematiques)\/([^/]+)$/.exec(retour || "");
  if (!m) return null;
  const dec = (s) => { try { return decodeURIComponent(s); } catch (_) { return s; } };
  const c = findCourse(dec(m[1]));
  const t = c && themesOf(c).find((x) => x.id === dec(m[2]));
  return t ? { course: c, theme: t } : null;
}

// ------------------------------------------------------------------ petits blocs communs

/* Flèche de retour : une icône seule (SVG, trait fin), sans texte visible. Le libellé (« Home », nom du cours, titre du quiz…)
   devient l'infobulle et le nom accessible ; il passe en attribut, jamais dans le HTML de l'icône (titres = données). */
const ARROW = '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M19 12H5M11 6l-6 6 6 6"/></svg>';
function back(href, label) {
  return el("a", { class: "back", href, "aria-label": `Back to ${label}`, title: label, html: ARROW });
}

/* Icônes des deux lignes du cours dans le menu de gauche (Notes : crayon ; Course material : écran de présentation). */
const ICON = (inner) => `<svg class="ic" viewBox="0 0 24 24" aria-hidden="true" focusable="false">${inner}</svg>`;
const NOTE_ICON = ICON('<path d="M4 20h4L19 9l-4-4L4 16z"/><path d="M13.5 6.5l4 4"/>');
const SLIDES_ICON = ICON('<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M12 16v4M8 20h8"/>');

/* Bloc « flèche + titre » d'une page : div.titlerow > [flèche, sur-titre (.over, facultatif), h1.t]. La flèche est placée en
   premier dans le DOM (premier élément focusable de la page) ; style.css la dessine dans la marge à gauche de la première
   ligne du titre sur un écran assez large, et au-dessus du titre sinon. Les pages sans titre (erreurs) gardent la flèche seule. */
function titleRow(backNode, h1, over = null) {
  return el("div", { class: "titlerow" }, backNode, over, h1);
}
Object.assign(CQ.h, { back, titleRow });          // pour les modules (cheat sheet : page « cours introuvable »)

const stat = (value, label) => el("div", {}, el("b", {}, String(value)), label);
const section = (title, sub, body) => [el("div", { class: "sec-h" }, el("h2", {}, title), sub ? el("small", {}, sub) : null), body];
const pageEl = (...children) => el("div", { class: "page" }, ...children);

// ------------------------------------------------------------------ barre latérale

const OPEN_KEY = "course-quiz:side-open";
let CUR = {};                                    // {home} | {slug, quiz_id} : ce que la barre latérale met en avant
let showArchived = false;

/* Cours et quiz mis en avant par la page qui s'affiche. Arriver sur une page d'un cours le déplie toujours :
   un repli enregistré (▸) ne vaut que jusqu'à la navigation suivante vers ce cours. */
function setCur(cur) {
  CUR = cur;
  const saved = store.get(OPEN_KEY);
  if (cur.slug && saved && typeof saved === "object" && saved[cur.slug] === false) {
    const { [cur.slug]: _closed, ...rest } = saved;
    store.set(OPEN_KEY, rest);
  }
  renderSide(CUR);
}

/* Repli/dépli explicite par cours ({slug: bool}) ; sans choix : seul le cours affiché est ouvert. */
function sideChoice() {
  const saved = store.get(OPEN_KEY);
  return saved && typeof saved === "object" && !Array.isArray(saved) ? saved : {};
}
const sideOpen = (slug, choice = sideChoice()) => (typeof choice[slug] === "boolean" ? choice[slug] : slug === CUR.slug);
function toggleSide(slug) {
  const choice = sideChoice();
  store.set(OPEN_KEY, { ...choice, [slug]: !sideOpen(slug, choice) });
  renderSide(CUR);
}

/* Bloc d'un cours (.crs), gardé d'un dessin à l'autre avec sa flèche et sa liste : un nœud recréé ou déplacé perdrait
   l'animation d'ouverture en cours (le menu est redessiné au clic, puis encore quand la page arrive). */
function courseBlock(side, slug) {
  const old = Array.from(side.children).find((n) => n.getAttribute("data-slug") === slug);
  if (old) return old;
  return el("div", { class: "crs", "data-slug": slug },
    el("div", { class: "crs-row" }, el("button", { class: "tw", type: "button", onclick: () => toggleSide(slug) }, "▸")),
    el("div", { class: "qwrap" }, el("div", { class: "qlist" })));
}

/* Remplace le contenu de `side` par `nodes` sans détacher ceux qui y sont déjà, dans le même ordre. */
function placeNodes(side, nodes) {
  for (const n of Array.from(side.childNodes)) if (!nodes.includes(n)) n.remove();
  nodes.forEach((n, i) => { if (side.childNodes[i] !== n) side.insertBefore(n, side.childNodes[i] || null); });
}

function renderSide(cur = CUR) {
  const side = $("#side");
  if (!side || !NAV) return;
  // Flèche ▸ : ouvre ou ferme ce cours seulement. Clic sur le nom d'un cours : tous les autres se replient,
  // celui-ci s'ouvre. Un repli du cours affiché est oublié à l'arrivée sur une de ses pages (setCur).
  const choice = sideChoice();
  const only = (slug, e) => {              // clic simple sur le nom (pas ctrl/⌘/maj-clic vers un autre onglet)
    if (e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
    store.set(OPEN_KEY, { [slug]: true });
    renderSide(cur);
  };
  const nodes = [
    el("a", { class: "brand", href: "/" }, "course", el("em", {}, "·"), "quiz"),
    el("div", { class: "nav-row" },
      el("a", { class: `nav-home${cur.home ? " on" : ""}`, href: "/", "aria-current": cur.home ? "page" : null }, "⌂ Home"),
      el("button", { class: "side-chat", type: "button", title: "Chat with Claude about the whole app  [ Ctrl+K ]", "aria-label": "Chat with Claude",
        html: CHAT_ICON, onclick: () => CQ.emit("chat:open", { context: { kind: "general" } }) })),
  ];
  let sem = null;
  const active = activeCourses();
  for (const c of active) {
    if (c.semesterLabel !== sem) { sem = c.semesterLabel; nodes.push(el("div", { class: "sem" }, sem || "Courses")); }
    const open = sideOpen(c.slug, choice);
    const p = c.mastery?.percent;
    const block = courseBlock(side, c.slug);
    const [row, wrap] = block.children;
    const tw = row.children[0];
    block.className = `crs${open ? " open" : ""}${cur.slug === c.slug ? " on" : ""}`;
    tw.setAttribute("aria-expanded", String(open));
    tw.setAttribute("aria-label", `${open ? "Collapse" : "Expand"} ${c.name}`);
    for (const n of Array.from(row.children).slice(1)) n.remove();
    row.append(...[
        el("a", { class: "nm", href: courseUrl(c.slug), title: c.name, onclick: (e) => only(c.slug, e) }, c.name),
        typeof p === "number" ? el("span", { class: "pc", title: "course mastery" }, `${Math.round(p)}%`) : null,
        el("button", { class: "arch", type: "button", title: "Archive this course", "aria-label": `Archive ${c.name}`,
          onclick: () => setArchived(c.slug, true) }, "⤓")].filter(Boolean));
    // « Notes » et « Course material » : deux lignes en tête de la liste du cours (dans le bloc qui se déplie), puis un trait
    const entries = [
      CQ.notes ? el("a", { class: "nt-entry", title: "Notes and cheat sheet of this course", ...pressable(() => CQ.notes.open({ slug: c.slug })) },
        el("span", { class: "ic-w", html: NOTE_ICON }), el("span", { class: "nm" }, "Notes"), el("em", { "data-notes-count": c.slug }, String(notesCount(c)))) : null,
      CQ.material ? el("a", { class: "nt-entry nt-material", title: "Slides of this course", ...pressable(() => CQ.material.open({ slug: c.slug })) },
        el("span", { class: "ic-w", html: SLIDES_ICON }), el("span", { class: "nm" }, "Course material")) : null,
    ].filter(Boolean);
    if (entries.length) entries.push(el("div", { class: "nt-sep" }));
    wrap.children[0].replaceChildren(...entries, ...(c.quizzes || []).map((q) => {
        const n = partsDone(q);
        return el("a", { class: `qitem${cur.quiz_id === q.id ? " cur" : ""}`, "data-quiz-id": q.id, href: partUrl(q.id, nextPart(q)), title: q.title || q.label,
          "aria-current": cur.quiz_id === q.id ? "page" : null },
          el("b", {}, q.label), el("span", {}, shortTitle(q.title) || q.label),
          el("i", { class: n === 2 ? "full" : n === 1 ? "half" : "", title: ["no part done", "one part done", "both parts done"][n] }));
      }));
    nodes.push(block);
  }
  if (!active.length) nodes.push(el("p", { class: "side-empty" }, NAV.courses.length ? "All courses are archived." : "No courses yet."));
  const arch = NAV.courses.filter((c) => NAV.archived.has(c.slug));
  nodes.push(el("div", { class: "side-foot" },
    el("button", { class: "side-btn", type: "button", "aria-expanded": String(showArchived),
      onclick: () => { showArchived = !showArchived; renderSide(cur); } }, "🗄 Archived", el("small", {}, String(arch.length))),
    showArchived ? el("div", { class: "arch-list" }, arch.length
      ? arch.map((c) => el("div", { class: "arow" }, el("a", { href: courseUrl(c.slug), title: c.name }, c.name),
        el("button", { type: "button", onclick: () => setArchived(c.slug, false) }, "Restore")))
      : el("div", { class: "arow" }, el("span", {}, "No archived courses."))) : null));
  placeNodes(side, nodes);
}

/* Nombre de notes d'un cours (cheat sheet comprise), tenu à jour par la fenêtre des notes : l'index n'est pas rechargé, les deux
   pastilles (en-tête et menu) sont retouchées sur place. */
function setNotesCount(slug, n) {
  const c = NAV ? findCourse(slug) : null;
  if (!c || !Number.isInteger(n) || c.notes_count === n) return;
  c.notes_count = n;
  for (const e of document.querySelectorAll("[data-notes-count]")) if (e.getAttribute("data-notes-count") === slug) e.textContent = String(n);
}

/* Archivage côté serveur (PUT /api/prefs) : le cours disparaît du menu et de l'accueil, sa page reste accessible. */
async function setArchived(slug, on) {
  const next = new Set(NAV.archived);
  if (on) next.add(slug); else next.delete(slug);
  try {
    const res = await api("PUT", "/api/prefs", { archived: [...next] });
    NAV.archived = new Set(Array.isArray(res?.archived) ? res.archived : [...next]);
  } catch (err) {
    toast(`Couldn't save: ${err.message}`, true);
    return;
  }
  const name = findCourse(slug)?.name || slug;
  if (on) toast(`"${name}" is archived: it no longer shows in the menu or on the home page.`, false,
    { label: "Undo", run: () => setArchived(slug, false) });
  else toast(`"${name}" is back in the menu.`);
  takeState?.flush?.();
  await route();
}

// ------------------------------------------------------------------ suppression d'un quiz (clic droit)

/* Clic droit sur un billet (.tk) ou un quiz de la barre latérale (.qitem) → « Open » / « Delete quiz… ». Le quiz n'est
   pas supprimé : DELETE /api/quizzes/<id> déplace son dossier dans <cours>/quizzes/.trash/ (restaurable à la main, ou
   par `quiz.py trash-restore`). Le menu passe par CQ.ui.contextMenu (un seul écouteur contextmenu global). */
const TRASH_NOTE = "It will be moved to quizzes/.trash/ and can be restored by moving the folder back.";
/* Un cours n'existe pour l'application que tant qu'il a un quiz (stats.py, /api/index) : supprimer le dernier le fait
   disparaître, avec sa page et sa cheat sheet (cheatsheet.md reste sur le disque, intacte). */
const LAST_QUIZ_NOTE = "This is the last quiz of this course: the course, its cheat sheet included, disappears from the app until the quiz is restored. The cheat sheet file itself stays on disk.";
const isLastQuiz = (course) => ((course && course.quizzes) || []).length <= 1;

/** La page affichée est-elle une page de ce quiz (formulaire, ou correction d'une de ses tentatives) ? Pur. */
function pageIsQuiz(page, quizId) {
  const ctx = (page && page.ctx) || {};
  return ctx.quiz_id === quizId || (typeof ctx.attempt_id === "string" && ctx.attempt_id.startsWith(`${quizId}@`));
}

/** Oublie dans ce navigateur le brouillon (toutes révisions et parties) et le temps actif d'un quiz. */
function forgetQuizLocal(id) {
  for (const prefix of [`${DRAFT_PREFIX}${id}:`, `${TIME_PREFIX}${id}:`]) {
    for (const key of store.keys(prefix)) store.del(key);
  }
}

async function deleteQuiz(id) {
  const found = NAV && NAV.byQuiz.get(id);
  if (!found) return;
  const [course, q] = found;
  const n = Number(q.attempts) || 0;
  // « non envoyées » : seulement des réponses (brouillon commencé). Un quiz ouvert puis refermé sans rien répondre ne laisse que sa
  // clé de temps, qui n'est pas une réponse.
  const unsent = PARTS.some((k) => hasDraft(id, k));
  // Le DELETE part du bouton de la boîte, qui reste ouverte (boutons inactifs) jusqu'à la réponse : refermée dès le premier clic,
  // elle laissait le second clic d'un double clic tomber sur la carte cliquable placée dessous. `request` est aussi ce que la suite
  // attend : une boîte fermée par Échap pendant la requête ne doit pas faire croire au succès.
  let request = null;
  const sure = await CQ.ui.confirm({
    title: "Move this quiz to the trash?",
    body: [el("p", {}, el("b", {}, q.title || q.label)),
      el("p", {}, n ? `It has ${n} attempt${n === 1 ? "" : "s"}, which move with it.` : "It has no attempts yet."),
      el("p", {}, TRASH_NOTE),
      ...(isLastQuiz(course) ? [el("p", {}, LAST_QUIZ_NOTE)] : []),
      ...(unsent ? [el("p", {}, "Answers saved in this browser but not sent are discarded.")] : [])],
    confirmLabel: "Move to trash", cancelLabel: "Cancel", danger: true,
    onConfirm: () => { request = api("DELETE", `/api/quizzes/${encodeURIComponent(id)}`).then(() => null, (err) => err); return request; },
  });
  if (!sure) return;
  const failure = await request;
  if (failure) {
    toast(`Couldn't move the quiz to the trash: ${failure.message}`, true);
    // 404 : déjà déplacé (autre onglet, à la main) ; la carte et l'entrée de la barre latérale sont périmées, on les retire
    if (failure.status === 404) {
      try { await CQ.nav.reload(); if (["index", "course", "themes"].includes(CQ.page && CQ.page.name)) await CQ.nav.reroute(); } catch (_) { /* hors ligne : rien de plus à faire */ }
    }
    return;
  }
  const here = !leaving() && pageIsQuiz(CQ.page, id);   // en partance (Précédent pendant la suppression) : l'adresse est déjà celle d'une autre page
  if (takeState && takeState.quiz && takeState.quiz.id === id) takeState.discard();   // avant d'effacer : rien ne réécrit
  forgetQuizLocal(id);
  toast("Quiz moved to trash");
  if (here) history.replaceState(history.state, "", courseUrl(course.slug));                  // la page du quiz n'existe plus
  try {
    await CQ.nav.reload();
  } catch (_) {
    location.href = courseUrl(course.slug);
    return;
  }
  // Dernier quiz du cours : le cours quitte la barre latérale (stats.py ne liste que les cours qui ont un quiz) et ses
  // pages (/c/<slug>…) répondraient « Course not found » : retour à l'accueil.
  const courseGone = !CQ.nav.findCourse(course.slug);
  const onCourse = !leaving() && !!(CQ.page && CQ.page.ctx && CQ.page.ctx.slug === course.slug);    // page du cours, de ses thématiques, de sa cheat sheet
  if (courseGone && (here || onCourse)) history.replaceState(history.state, "", "/");
  // Seules les pages qui listent des quiz sont redessinées. Un formulaire, une correction d'un AUTRE quiz et la cheat
  // sheet (texte en cours d'édition, pas encore enregistré) restent en place : la barre latérale suit déjà NAV.
  const lists = ["index", "course", "themes"].includes(CQ.page && CQ.page.name);
  if (here || (courseGone && onCourse) || lists) await CQ.nav.reroute();
}

/** Fournisseur CQ.ui.contextMenu : items d'un billet ou d'un quiz de la barre latérale, sinon null. */
function quizMenuItems({ target }) {
  const node = target && target.closest ? target.closest(".tk[data-quiz-id], .qitem[data-quiz-id]") : null;
  const found = node && NAV && NAV.byQuiz.get(node.getAttribute("data-quiz-id"));
  if (!found) return null;
  const q = found[1];
  // Sur un lien (entrée de la barre latérale, « Start → » / « Results → » d'un billet) ce menu remplace celui du navigateur :
  // on y remet ses deux entrées utiles, sur l'adresse de CE lien.
  const link = target.closest("a[href]");
  const url = new URL(link ? link.getAttribute("href") : partUrl(q.id, nextPart(q)), location.href).href;
  return [
    { label: "Open", force: true, onSelect: () => { go(url); } },
    ...(link ? [
      { label: "Open in a new tab", force: true, onSelect: () => { window.open(url, "_blank", "noopener"); } },
      { label: "Copy link address", force: true, onSelect: () => {
        const copy = CQ.ui && CQ.ui.copy ? CQ.ui.copy(url) : Promise.resolve(false);
        copy.then((ok) => toast(ok ? "Link copied." : "Copy failed.", !ok));
      } },
    ] : []),
    { label: "Delete quiz…", danger: true, force: true, onSelect: () => { deleteQuiz(q.id); } },
  ];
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
        pending ? el("span", { class: "st" }, "pending") : el("span", { class: `pc ${TONE_CLS[tone(p.last_percent)]}` }, pctText(p.last_percent)),
        el("a", { class: "go", href: partUrl(q.id, k) }, "Results →"));
    }
    const draft = hasDraft(q.id, k);
    return el("div", { class: "pl" }, el("span", { class: `nm ${k}` }, partName(k)),
      el("span", { class: "st" }, draft ? "draft in progress" : `to do · ${p.minutes ?? "?"} min`),
      el("a", { class: "go", href: partUrl(q.id, k) }, draft ? "Resume →" : "Start →"));
  };
  const wk = weekNum(q.label);
  const isWeek = /^W\d/i.test(String(q.label || ""));
  const spent = totalTimeSeconds(q.time_s, localTimeSeconds(q.id));     // lu à l'affichage : pas de timer sur la carte
  const card = el("article", {
    class: "tk", "data-quiz-id": q.id, tabindex: "0", role: "link", "aria-label": `${shortTitle(q.title) || q.label}: open ${partName(nx)}`,
    onclick: (e) => { if (!e.target.closest("a, button")) go(href); },
    onkeydown: (e) => { if (e.key === "Enter" && e.target === card) go(href); },
  },
  el("div", { class: "tk-num" },
    el("span", {}, isWeek ? (wk.includes("–") ? "weeks" : "week") : "quiz"),
    el("b", { class: wk.length > 5 ? "xs" : wk.length > 2 ? "sm" : "" }, wk),
    el("em", { class: "nx" }, partsDone(q) === 2 ? "Review →" : `${partName(nx)} →`)),
  el("div", { class: "tk-body" },
    withCourse ? el("a", { class: "crs-tag", href: courseUrl(c.slug) }, c.name) : null,
    el("h3", {}, shortTitle(q.title) || q.label),
    el("div", { class: "meta" }, `${nQuestions(q.questions)} · ${ptsLabel(q.max_points)} · ≈ ${(q.parts?.core?.minutes || 0) + (q.parts?.deep?.minutes || 0)} min`),
    spentLabel(spent) ? el("div", { class: "meta time", title: "time spent on this quiz, all attempts included" }, spentLabel(spent)) : null,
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
    more.textContent = all ? "Show less" : `Show ${items.length - limit} more`;
  } }, `Show ${items.length - limit} more`);
  return el("div", {}, grid, more);
}

// ------------------------------------------------------------------ accueil (/)

async function viewHome(app, commit) {
  const ping = await api("GET", "/api/ping").catch(() => ({}));
  if (!commit()) return;
  document.title = "course-quiz";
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
    el("div", { class: "over" }, new Date().toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long" })),
    el("h1", { class: "t" }, `${h < 5 || h >= 18 ? "Good evening" : h < 12 ? "Good morning" : "Good afternoon"}${name ? `, ${name}` : ""}.`),
    el("div", { class: "lede" }, stat(going.length, "in progress"), stat(todo.length, "not started"),
      stat(finished.length, "completed"), stat(activeCourses().length, activeCourses().length === 1 ? "active course" : "active courses")),
  ];
  if (!NAV.courses.length) {
    nodes.push(el("div", { class: "empty" }, 'No quizzes yet. Ask Claude Code: "make me a quiz on <course> week N".'));
  } else {
    nodes.push(
      ...section("In progress", `${nQuiz(going.length)} · one part done, the other is waiting`, ticketGrid(going, "No quiz in progress.")),
      ...section("Not started", `${nQuiz(todo.length)} · in semester order, all courses`,
        ticketGrid(todo, "Every quiz has been started.")),
      ...section("Completed", `${nQuiz(finished.length)} · Concept and Deep dive done, most recent first`,
        ticketGrid(finished, "No completed quiz yet: a quiz shows up here once both parts are done.")));
  }
  app.replaceChildren(el("div", { class: "page home" }, ...nodes));
}

// ------------------------------------------------------------------ page de cours (/c/<slug>) et thématiques

/** Attributs d'un <a> sans href qui se comporte comme un bouton (Entrée et Espace l'activent) : ni lien suivi par go(), ni « # » dans l'adresse. */
const pressable = (fn) => ({ role: "button", tabindex: "0", onclick: (e) => { e.preventDefault(); fn(); },
  onkeydown: (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); fn(); } } });
/** Notes d'un cours, cheat sheet comprise (elle compte toujours) : `notes_count` de l'index. */
const notesCount = (c) => (Number.isInteger(c && c.notes_count) && c.notes_count >= 1 ? c.notes_count : 1);

/** En-tête d'un cours : TABLEAU de nœuds sans valeur vide (la bannière « archivé » et le bouton d'archivage sont
    facultatifs). Un module qui l'étale dans replaceChildren(...) ne doit jamais recevoir de null : replaceChildren le
    convertit en texte « null » (el() les filtre, pas replaceChildren). */
function courseHead(c, tab) {
  const done = (c.quizzes || []).reduce((s, q) => s + partsDone(q), 0);
  const archived = !!NAV && NAV.archived.has(c.slug);
  const m = c.mastery || {};
  const tabLink = (key, href, label) => el("a", { class: tab === key ? "on" : "", href, "aria-current": tab === key ? "page" : null }, label);
  return [
    titleRow(back("/", "Home"), el("h1", { class: "t" }, c.name),
      el("div", { class: "over" }, [c.semester, "course"].filter(Boolean).join(" · "))),
    // sous le titre : la flèche reste le premier élément focusable de la page (le bouton « Restore » vient après)
    archived ? el("div", { class: "blank" }, "🗄 This course is archived: it no longer shows in the menu or on the home page.",
      el("span", { class: "grow" }), el("button", { class: "btn small", type: "button", onclick: () => setArchived(c.slug, false) }, "Restore")) : null,
    el("div", { class: "lede" },
      stat((c.quizzes || []).length, (c.quizzes || []).length === 1 ? "quiz" : "quizzes"),
      stat(`${done} / ${2 * (c.quizzes || []).length}`, "parts done"),
      el("div", { title: "score on graded points, latest attempt of every quiz" },
        el("b", { class: TONE_CLS[tone(m.percent)] }, typeof m.percent === "number" ? pctText(m.percent) : m.pending > 0 ? "pending" : "—"), "mastery"),
      stat(themesOf(c).length, themesOf(c).length === 1 ? "theme" : "themes"),
      el("span", { class: "grow" }),
      archived ? null : el("button", { class: "btn ghost", type: "button", onclick: () => setArchived(c.slug, true) }, "⤓ Archive course")),
    // deux onglets (les vues du cours) à gauche ; à droite, un second groupe joint, même taille mais sans segment plein : Notes (une fenêtre devant
    // la page) et Course material (le visualiseur de slides du cours) ne sont pas des vues de la page, donc jamais « sélectionnés »
    el("div", { class: "tabbar" },
      el("nav", { class: "pills", "aria-label": "Course sections" },
        tabLink("quiz", courseUrl(c.slug), "Quizzes"), tabLink("themes", themesUrl(c.slug), "Themes")),
      CQ.notes || CQ.material ? el("nav", { class: "pills pills-front", "aria-label": "Notes and course material" },
        CQ.notes ? el("a", { class: "nt-tabnew", title: "Notes and cheat sheet of this course", ...pressable(() => CQ.notes.open({ slug: c.slug })) },
          "Notes", el("small", { "data-notes-count": c.slug }, String(notesCount(c)))) : null,
        CQ.material ? el("a", { title: "Slides of this course", ...pressable(() => CQ.material.open({ slug: c.slug })) }, "Course material") : null) : null,
      CQ.chat ? el("button", { class: "course-chat", type: "button", title: "Chat about this course", "aria-label": "Chat about this course",
        html: CHAT_ICON, onclick: () => CQ.emit("chat:course", { slug: c.slug }) }) : null),
  ].filter(Boolean);
}

/* Page /c/<slug>/cheatsheet quand aucun module ne l'a enregistrée (notes.js absent ou en erreur) : la page du cours. */
function viewCheatsheetFallback(app, slug) {
  go(courseUrl(slug), { replace: true });
}

function courseMissing(app, slug) {
  document.title = "Course not found — course-quiz";
  app.replaceChildren(pageEl(back("/", "Home"), el("div", { class: "empty" }, `Course not found: "${slug}".`)));
}

function viewCourse(app, slug) {
  const c = findCourse(slug);
  if (!c) return courseMissing(app, slug);
  document.title = `${c.name} — course-quiz`;
  app.replaceChildren(pageEl(...courseHead(c, "quiz"),
    ticketGrid((c.quizzes || []).map((q) => [c, q]), "No quizzes in this course.", { limit: Infinity, withCourse: false })));
}

const SORT_KEY = "course-quiz:theme-sort";
let panelSort = 0;                               // 0 ordre du cours · 1 ratées d'abord · 2 réussies d'abord

function themeCell(m) {
  if (m && typeof m.percent === "number") return el("div", { class: `cell c-${tone(m.percent)}` }, pctText(m.percent));
  if (m && m.pending > 0) return el("div", { class: "cell c-p" }, "pending");
  return el("div", { class: "cell c-n" }, "to do");
}

function viewThemes(app, slug, tid) {
  const c = findCourse(slug);
  if (!c) return courseMissing(app, slug);
  const themes = themesOf(c);
  let cur = themes.some((t) => t.id === tid) ? tid : null;
  document.title = `Themes — ${c.name}`;
  let first = true;
  const select = (id) => {
    if (leaving()) return;                         // une autre page arrive : l'adresse est déjà la sienne
    cur = id;
    try { history.replaceState(history.state, "", themesUrl(slug, id)); routed = addr(); } catch (_) { /* rien */ }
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
          el("div", { class: "tools" }, `${themes.length} theme${themes.length === 1 ? "" : "s"} · overall score, all quizzes`,
            el("span", { class: "grow" }),
            el("div", { class: "seg", role: "group", "aria-label": "Sort themes" }, segBtn("course", "Course order"), segBtn("weak", "Weakest first"))),
          themes.length ? el("div", { class: "themes" }, rows)
            : el("div", { class: "empty" }, "No themes: this course's quizzes don't declare any.")),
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
  { icon: "◇", tip: "Sort: course order. Click: missed first" },
  { icon: "◆", tip: "Sort: missed first. Click: correct first" },
  { icon: "◆", tip: "Sort: correct first. Click: course order" },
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
    const s = q.pending > 0 ? el("span", { class: "s pend", title: "written answer not graded yet" }, "pending")
      : r === null ? el("span", { class: "s na", title: "not answered yet" }, "—")
      : el("span", { class: `s ${r >= 0.999 ? "ok" : r > 0 ? "mid" : "ko"}` }, `${fmt(q.score)}/${fmt(q.max_points)}`);
    return el("a", {
      class: `pq${multi ? " wide" : ""}${r === null && !(q.pending > 0) ? " todo" : ""}`,
      href: `${partUrl(q.quiz_id, q.part, { from: retour })}#${encodeURIComponent(q.question_id)}`,
      title: `${label[q.quiz_id] || q.quiz_id} · ${partName(q.part)} · ${q.question_id}${q.attempt_id ? " · see your results" : " · open the question"}`,
    }, el("span", { class: "id" }, multi ? `${label[q.quiz_id] || ""} ${q.question_id}` : q.question_id),
    el("span", { class: "ex md", html: mdInline(q.prompt || "") }), s);
  };
  return el("aside", { class: "panel", "aria-label": `Questions in the theme ${t.label}` },
    el("div", { class: "p-cols" }, el("span", {}, `Questions · ${qs.length}`), el("span", { class: "grow" }),
      el("button", { class: `dia s${panelSort}`, type: "button", title: DIA[panelSort].tip, "aria-label": DIA[panelSort].tip,
        onclick: () => { panelSort = (panelSort + 1) % 3; redraw(); } }, "Pts ", el("i", { "aria-hidden": "true" }, DIA[panelSort].icon)),
      el("button", { class: "x", type: "button", title: "Close (Esc)", "aria-label": "Close the panel", onclick: close }, "✕")),
    el("div", { class: "p-body" }, qs.length ? ordered.map(row) : el("p", { class: "empty" }, "No questions.")));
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
  try { await navigator.clipboard.writeText(text); toast("Copied."); } catch (_) { prompt("Copy:", text); }
}

// ------------------------------------------------------------------ page d'un quiz (/q/<id>/<partie>)
/* Un quiz en deux parties, deux onglets. Partie déjà faite : la correction de sa tentative retenue (même règle que
   stats.py : la plus récente, non vide, qui couvre la partie). Sinon, ou avec ?nouveau : le formulaire.
   ?retour=/c/<slug>/thematiques/<thème> : le bouton retour ramène au panneau de cette thématique. */

function quizHead(quiz, k, keep, retour, grading = null) {
  const [c, sq] = NAV?.byQuiz.get(quiz.id) || [];
  const th = retour ? themeOfRetour(retour) : null;
  const backNode = th ? back(retour, `Theme: ${th.theme.label}`)
    : c ? back(courseUrl(c.slug), c.name) : back("/", "Home");
  const pill = (kk) => {
    const p = sq?.parts?.[kk];
    const done = partDone(sq, kk);
    return el("a", { class: kk === k ? "on" : "", href: partUrl(quiz.id, kk, keep), "aria-current": kk === k ? "page" : null },
      partName(kk),
      done ? el("small", {}, kk === grading ? "grading…" : `✓ ${typeof p.last_percent === "number" ? pctText(p.last_percent) : "pending"}`)
        : hasDraft(quiz.id, kk) ? el("small", {}, "draft") : null);
  };
  return [titleRow(backNode, el("h1", { class: "t", title: quiz.title }, shortTitle(quiz.title)),
      el("div", { class: "over" }, c ? el("a", { href: courseUrl(c.slug) }, c.name) : quiz.course?.name || "",
        quiz.scope?.label ? ` · ${quiz.scope.label}` : "")),
    el("nav", { class: "pills", "aria-label": "Quiz parts" }, pill("core"), pill("deep"))];
}

async function viewQuiz(app, id, k, { fresh = false, retour = null, commit } = {}) {
  const sq = NAV.byQuiz.get(id)?.[1];
  const keep = retour ? { from: retour } : null;
  const retained = sq?.parts?.[k]?.last_attempt_id;
  if (retained && !fresh) {
    const data = await api("GET", `/api/attempts/${aid(retained)}`);
    if (!commit()) return null;
    const other = k === "core" ? "deep" : "core";
    renderAttempt(app, data, {
      parts: [k],
      head: (job) => quizHead(data.quiz, k, keep, retour, gradingActive(job) ? k : null),
      again: partUrl(id, k, { retake: true, from: retour }),
      foot: () => el("div", { class: "next" }, k === "core"
        ? el("a", { class: "btn", href: partUrl(id, other, keep) }, partDone(NAV.byQuiz.get(id)?.[1], other) ? `See ${partName(other)} →` : `Next part: ${partName(other)} →`)
        : el("a", { class: "btn ghost", href: partUrl(id, other, keep) }, `← Review ${partName(other)}`)),
    });
    return { name: "results", ctx: { attempt_id: retained } };
  }
  const quiz = await api("GET", `/api/quizzes/${encodeURIComponent(id)}`);
  if (!commit()) return null;                    // avant renderForm : le brouillon de la page quittée est écrit, puis relu
  renderForm(app, quiz, k, { fresh: fresh && partDone(sq, k), keep, retour });
  return { name: "take", ctx: { quiz_id: id, part: k } };
}

// ------------------------------------------------------------------ mise en page à deux colonnes

/** Ids des questions de `questions` qui ont une réponse dans `answers` (Set). Pur. */
function answeredIds(questions, answers) {
  return new Set((questions || []).filter((q) => isAnswered(q, (answers || {})[q.id])).map((q) => q.id));
}

/* Contenu d'une page de quiz (formulaire ou correction) : div.qlayout > div.qmain (la page) + aside#qnav.qnav, vide,
   où navigator.js dessine la vue de navigation des questions. Sans contenu, la colonne n'existe pas (style.css). */
function qlayout(nodes) {
  return el("div", { class: "qlayout" }, el("div", { class: "qmain" }, ...nodes),
    el("aside", { class: "qnav", id: "qnav", "aria-label": "Quiz navigation" }));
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
  let gone = false;                                    // la partie a été envoyée, recommencée ou supprimée dans un autre onglet
  const persist = () => { if (!gone) store.set(key, draft); };
  let saveT = null;                                    // remis à null dès que l'écriture est faite
  const flush = () => { if (saveT === null) return; clearTimeout(saveT); saveT = null; persist(); };
  // Chrono : temps actif de la partie, clé séparée du brouillon (voir « temps actif par quiz »). Écrit toutes les ~5 s,
  // à chaque masquage de l'onglet et en quittant la page ; arrêté (pagehide) tant que la page est hors écran.
  const tkey = timeKey(quiz.id, k);
  const clock = createActiveClock({ load: () => (store.get(tkey) || {}).ms, save: (ms) => store.set(tkey, { ms }) });
  const onHide = () => clock.stop();
  const onShow = (e) => { if (e.persisted) clock.start(); };                          // retour depuis le cache avant/arrière
  const onVisibility = () => { if (document.visibilityState === "hidden") clock.flush(); };   // écrit, ne met PAS en pause
  const onUnload = () => clock.flush();
  /* Même partie ouverte dans deux onglets : si l'autre l'envoie, la recommence ou si le quiz est supprimé, il efface le
     brouillon et le chrono du stockage (partagé). Cet onglet ne doit plus rien y réécrire : sinon un chrono « fantôme »
     (déjà compté dans la tentative envoyée) ou un brouillon réapparaîtrait au tick suivant et fausserait le total de la
     carte et le chrono d'un Retake. Il garde ses réponses à l'écran, mais n'enregistre plus. */
  const onStorage = (e) => {
    if (gone || !storageRemoved(e, [key, tkey])) return;
    gone = true;
    clearTimeout(saveT); saveT = null;
    window.onpagehide = null;
    clock.discard();
    toast("This part was submitted, restarted or deleted in another tab: your answers here are no longer saved in this browser.", true);
  };
  window.addEventListener("storage", onStorage);
  window.addEventListener("pagehide", onHide);
  window.addEventListener("pageshow", onShow);
  window.addEventListener("beforeunload", onUnload);
  document.addEventListener("visibilitychange", onVisibility);
  const unhook = () => {
    window.removeEventListener("pagehide", onHide);
    window.removeEventListener("pageshow", onShow);
    window.removeEventListener("beforeunload", onUnload);
    document.removeEventListener("visibilitychange", onVisibility);
    window.removeEventListener("storage", onStorage);
  };
  // avant d'effacer le brouillon ou le temps : plus aucune écriture différée (brouillon, onpagehide, chrono)
  const stopSaving = () => { gone = true; clearTimeout(saveT); saveT = null; if (window.onpagehide === flush) window.onpagehide = null; clock.discard(); unhook(); };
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
  const timer = el("span", { class: "timer", title: "time spent on this part while this page is open / estimated time" });
  const submit = el("button", { class: "btn solid", type: "button", onclick: doSubmit, disabled: !questions.length }, `Submit ${partName(k)}`);
  const restart = el("button", { class: "btn ghost small", type: "button", onclick: () => {
    // stopSaving() d'abord : sinon l'enregistrement différé (ou onpagehide) réécrit le brouillon après store.del
    if (confirm(`Clear all your answers in ${partName(k)} and reset the timer?`)) { stopSaving(); store.del(key); store.del(tkey); location.reload(); }
  } }, "Start over");

  app.replaceChildren(el("div", { class: `page take part-${k} has-qnav` }, qlayout([...quizHead(quiz, k, keep, retour),
    fresh ? el("div", { class: "blank" }, el("span", {}, "↻ ", el("b", {}, "New attempt"),
      ": your previous results stay in your history; this attempt replaces them once you submit it."),
    el("span", { class: "grow" }), el("a", { class: "btn ghost small", href: partUrl(quiz.id, k, keep) }, "See your results")) : null,
    p.instructions ? el("p", { class: "instr" }, p.instructions) : null,
    resumed ? el("p", { class: "draft-note" }, "Draft resumed: your answers stay saved in this browser until you submit.", restart) : null,
    questions.length ? null : el("div", { class: "empty" }, "No questions in this part."),
    ...nodes,
    el("div", { class: "submitbar" }, progress, timer, el("span", { class: "grow" }), submit)])));

  const mine = takeState = {
    quiz, part: k, draft, questions, persist, flush,
    leave() { flush(); disarm(); clock.stop(); unhook(); },   // route() : on quitte le formulaire, dernière frappe et dernier temps écrits
    discard() { stopSaving(); clearInterval(route._iv); },   // quiz supprimé : ni brouillon ni temps ne doivent revenir
    showHint(qid, n) {
      const badge = cards.get(qid)?.querySelector(".hint-count");
      if (badge) { badge.textContent = `💡 ×${n}`; badge.hidden = false; }
    },
  };
  for (const payload of hooked) CQ.emit("take:card", payload);
  if (window.katex === undefined) toast("KaTeX didn't load: formulas are shown as raw TeX.", true);

  const est = sum.minutes ?? 0;
  const paintTimer = () => {
    const s = clock.seconds();
    timer.textContent = `⏱ ${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")} / ≈ ${est} min`;
  };
  const tick = () => { clock.tick(); paintTimer(); };
  clock.start();
  paintTimer();
  clearInterval(route._iv);
  route._iv = setInterval(tick, 1000);

  /* Compteur « n / N answered », puis hook take:update (affichage initial, puis chaque réponse enregistrée : à chaque
     frappe d'une réponse rédigée, donc les écouteurs doivent être légers et idempotents). */
  function updateProgress() {
    const answered = answeredIds(questions, draft.answers);
    progress.textContent = `${answered.size} / ${questions.length} answered`;
    CQ.emit("take:update", { quiz, part: k, questions, answered, draft });
  }
  updateProgress();

  /* Pas de fenêtre de confirmation. Seul garde-fou : avec des questions sans réponse, le premier clic arme le
     bouton (« Submit anyway ») ; toute réponse ou 6 s d'attente le désarment. */
  let armed = null;
  function disarm() {
    if (!armed) return;
    clearTimeout(armed);
    armed = null;
    submit.classList.remove("warn");
    submit.textContent = `Submit ${partName(k)}`;
  }

  async function doSubmit() {
    clearTimeout(saveT);
    saveT = null;
    persist();
    const missing = questions.filter((q) => !isAnswered(q, draft.answers[q.id])).map((q) => q.id);
    if (missing.length && !armed) {
      submit.classList.add("warn");
      submit.textContent = `Submit anyway · ${missing.length} unanswered`;
      progress.textContent = `Unanswered: ${missing.join(", ")} (0 pts)`;
      armed = setTimeout(() => { disarm(); updateProgress(); }, 6000);
      return;
    }
    clearTimeout(armed);
    armed = null;
    submit.disabled = true;
    submit.textContent = "Sending…";
    const ids = new Set(questions.map((q) => q.id));
    const answers = Object.fromEntries(Object.entries(draft.answers).filter(([qid]) => ids.has(qid)));
    const hints = Object.fromEntries(Object.entries(draft.hints || {}).filter(([qid, n]) => ids.has(qid) && Number.isInteger(n) && n > 0));
    try {
      clock.tick();
      const res = await api("POST", `/api/quizzes/${encodeURIComponent(quiz.id)}/attempts`,
        { started_at: draft.started_at, active_s: Math.min(clock.seconds(), ACTIVE_MAX_S), quiz_revision: quiz.revision,
          answers, parts: [k], hints });
      stopSaving();
      // Parti ailleurs pendant l'envoi : l'envoi compte, mais ne ramène pas ici et ne touche pas à la page affichée.
      if (takeState !== mine || leaving()) { await submittedAway(quiz, k, mine, [key, tkey]); return; }
      store.del(key);
      store.del(tkey);
      clearInterval(route._iv);
      takeState = null;
      // une tentative sans aucune réponse n'est pas retenue par stats.py : on l'affiche alors directement
      await go(Object.keys(answers).length ? partUrl(quiz.id, k, keep) : `/a/${aid(res.attempt_id)}`);
    } catch (err) {
      submit.disabled = false;
      submit.textContent = "Retry sending";
      toast(`Sending failed: ${err.message}. Your draft is kept.`, true);
    }
  }
}

function questionInput(q, a, setAns, L, hints = 0) {
  const card = el("section", { class: `qq type-${q.type}`, id: q.id },
    el("div", { class: "q-head" }, el("b", { class: "qid" }, q.id),
      el("small", { class: "qtype" }, `${TYPE_LABEL[q.type] || q.type} · ${ptsLabel(q.points)}`),
      el("span", { class: "q-side" }, el("span", { class: "hint-count", hidden: !hints, title: "hints used" }, hints ? `💡 ×${hints}` : ""))));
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
   question : la page suit la correction (barre de progression) et remplace chaque carte dès que sa note arrive. */

const GRADE_POLL_MS = 1200;
const gradingActive = (job) => ["queued", "running"].includes(job?.state);
/* Signature d'une note : la carte n'est remplacée que si elle change. `partial` (demi-points) y est : une note qui
   n'arrive que sous forme de crédit partiel doit aussi rafraîchir la carte. */
const gradeSig = (g) => JSON.stringify([g?.result, g?.claude?.criteria, g?.claude?.partial, g?.claude?.feedback]);

function renderAttempt(app, data, view) {
  clearTimeout(renderAttempt._poll);
  const quiz = data.quiz;
  const st = { data, job: data.autograde, sawActive: gradingActive(data.autograde) };
  const L = ql(quiz);
  const parts = view.parts.filter((k) => attemptParts(data.attempt).includes(k));
  const questions = quiz.questions.filter((q) => parts.includes(q.part));
  const byId = new Map(questions.map((q) => [q.id, q]));
  const single = parts.length === 1 ? parts[0] : null;
  document.title = `${single ? `${partName(single)} — ` : "Attempt — "}${quiz.title}`;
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
  const partHeads = new Map();
  const scoreBox = el("div", { class: "score" });
  const status = el("div", { class: "autograde", "aria-live": "polite", hidden: true });
  const bar = el("div", { class: "gradebar", role: "status", "aria-live": "polite", hidden: true });
  /* réponses rédigées pas encore notées par Claude */
  const waiting = () => questions.filter((q) => (st.data.attempt.grading[q.id]?.result?.pending || 0) > 0);

  const makeCard = (q) => resultCard(q, st.data.attempt, L, { hints: hints[q.id], themeLink: themeLink(q), job: st.job,
    contentStyle: quiz.content_style });

  const nodes = [...view.head(st.job), scoreBox, view.note || null, status,
    data.quiz_changed ? el("p", { class: "notice warn" }, `The quiz has changed since this attempt${
      data.attempt.quiz_revision === quiz.revision ? "" : ` (rev. ${data.attempt.quiz_revision} → ${quiz.revision})`}. Scores follow the current version.`) : null,
    data.note_status === "changed" ? el("p", { class: "notice warn" }, "The course notes have changed since the quiz was created.") : null];
  const summary = el("div", { class: "results-summary" });   // rempli par les modules (hook results:summary)
  nodes.push(summary);
  for (const k of parts) {
    if (!single) {
      const small = el("small");
      partHeads.set(k, small);
      nodes.push(el("h2", { class: `part-h ${k}`, id: `part-${CQ.PART_SLUG[k]}` }, partName(k), small));
    }
    for (const q of questions.filter((x) => x.part === k)) {
      const card = makeCard(q);
      cards.set(q.id, card);
      nodes.push(card);
    }
  }
  nodes.push(bar);
  if (view.foot) nodes.push(view.foot());
  const page = el("div", { class: "page attempt has-qnav" }, qlayout(nodes));
  app.replaceChildren(page);
  paintScore();
  paintGrading();
  CQ.emit("results:summary", { container: summary, attempt: st.data.attempt, quiz });
  for (const [qid, card] of cards) CQ.emit("results:card", { card, q: byId.get(qid), attempt: st.data.attempt, quiz });
  notify();

  /* Hook results:update : la tentative, la carte ou la correction par Claude ont changé (légers et idempotents). */
  function notify() {
    CQ.emit("results:update", { attempt: st.data.attempt, quiz, questions, job: st.job });
  }

  function refreshCard(qid) {
    const old = cards.get(qid);
    if (!old || !old.isConnected) return;
    const q = byId.get(qid);
    const fresh = makeCard(q);
    old.replaceWith(fresh);
    cards.set(qid, fresh);
    CQ.emit("results:card", { card: fresh, q, attempt: st.data.attempt, quiz });
    notify();
  }

  function paintScore() {
    const { attempt } = st.data;
    const t = attempt.totals || {};
    const byPart = t.by_part || {};
    const m = single && byPart[single] ? mastery(byPart[single]) : mastery({ score: t.score, max: t.max, pending: t.pending_points });
    const attemptTime = attemptTimeSeconds(attempt);
    const note = [
      m.graded > 0 ? `${fmt(m.score)} / ${ptsLabel(m.graded)}${m.pending ? " graded" : ""}` : null,
      m.pending > 0 ? `${ptsLabel(m.pending)} pending` : null,
      attemptTime === null ? null : minutes(attemptTime),          // ancienne durée mur-à-mur > 3 h : non affichée
      `taken ${dayFr(attempt.submitted_at)}`,
      single && attemptParts(attempt).length > 1 ? "whole quiz taken at once" : null,
    ].filter(Boolean).join(" · ");
    const draftNext = single && hasDraft(quiz.id, single);
    const live = gradingActive(st.job) && m.pending > 0;   // Claude n'a pas fini : score encore provisoire
    scoreBox.replaceChildren(
      el("b", { class: live ? "na" : TONE_CLS[tone(m.percent)], title: live ? "provisional score: Claude hasn't finished grading"
        : "score on graded points (pending points don't count)" },
        typeof m.percent === "number" ? pctText(m.percent) : "pending", live ? el("small", { class: "live" }, "provisional") : null),
      el("span", { class: "score-note" }, note), el("span", { class: "grow" }),
      // pas de null dans replaceChildren : il s'afficherait comme le texte « null » (tentative des deux parties : pas de « Retake »)
      ...(view.again ? [el("a", { class: "btn solid", href: view.again }, draftNext ? "↻ Resume your new attempt" : "↻ Retake the quiz")] : []));
    for (const [k, small] of partHeads) {
      const pm = byPart[k] ? mastery(byPart[k]) : null;
      small.className = pm ? TONE_CLS[tone(pm.percent)] : "";
      small.textContent = pm ? (typeof pm.percent === "number" ? pctText(pm.percent) : "pending") : "";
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
      const label = job.state === "queued" ? ["Waiting for Claude to start grading…"]
        : job.current ? ["Claude is grading ", el("b", {}, job.current), "…"]
          : done === 0 ? ["Claude is reading your answers…"]
            : done >= total ? ["Claude is finishing…"] : ["Claude is moving to the next question…"];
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
        el("span", { class: "gb-label" }, failed ? "Grading stopped" : "✓ Grading complete"));
      setTimeout(() => { bar.classList.add("out"); setTimeout(() => { bar.hidden = true; }, 450); }, 2200);
    }
    const left = waiting();
    const cmd = `grade my quiz ${st.data.attempt.attempt_id}`;
    if (job?.state === "failed" && left.length) {
      const btn = el("button", { class: "btn small", type: "button", onclick: () => launch(btn) },
        `Retry the ${left.length > 1 ? `${left.length} remaining questions` : "remaining question"}`);
      status.hidden = false;
      status.replaceChildren(el("div", { class: "status failed" },
        el("span", {}, `Claude's grading stopped: ${job.error || "unknown error"}.`), btn,
        el("button", { class: "btn ghost small", type: "button", onclick: () => copy(cmd), title: cmd }, "Copy the request for Claude Code")));
    } else if (left.length) {
      // tentative ancienne, serveur relancé ou correction automatique coupée (QUIZ_AUTOGRADE=0)
      const btn = el("button", { class: "btn small", type: "button", onclick: () => launch(btn) }, "Have Claude grade it");
      status.hidden = false;
      status.replaceChildren(el("div", { class: "status idle" }, btn,
        el("span", {}, `${left.length > 1 ? `${left.length} written answers not graded yet` : "One written answer not graded yet"}: Claude grades them against the rubric and explains what's missing.`)));
    } else {
      status.hidden = true;
      status.replaceChildren();
    }
  }

  async function launch(btn) {
    btn.disabled = true;
    try {
      const res = await api("POST", `${url}/review`, {});
      if (!page.isConnected) return;                       // page quittée : ne pas couper le relevé de la suivante
      st.job = res.autograde;
      st.sawActive = true;
      paintScore();
      paintGrading();
      refreshPills();
      notify();
    } catch (err) {
      if (!page.isConnected) return;
      btn.disabled = false;
      toast(`Couldn't start grading: ${err.message}`, true);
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
    notify();
  }

  function refreshPills() {
    const pills = page.querySelector("nav.pills");
    const fresh = view.head(st.job).find((n) => n instanceof Element && n.matches("nav.pills"));
    if (pills && fresh) pills.replaceWith(fresh);
  }
}

/* Texte d'attente d'une réponse rédigée pas encore notée, selon l'état de la correction. */
function paintWait(w, qid, job) {
  const active = gradingActive(job);
  const now = active && job.current === qid;
  w.className = `wait${now ? " now" : active ? "" : " idle"}`;
  w.textContent = now ? "Claude is grading this question…"
    : active ? "Waiting for Claude…"
      : "Not graded yet: ask Claude to grade it.";
}

/* Les pourcentages du menu et des onglets viennent de /api/stats : on les relit après une nouvelle note. */
async function refreshNav() {
  try { await loadNav(true); renderSide(CUR); } catch (_) { /* on garde les anciens chiffres */ }
}

/* Tiroir replié (réponse modèle, autres options) : petite flèche ⌄ qui devient ^. Ouvert par délégation, pour que
   les cartes remplacées pendant la correction restent ouvrables. */
const CHEV = '<svg class="chev" viewBox="0 0 12 12" aria-hidden="true"><path d="M2.6 4.4 6 7.8l3.4-3.4"/></svg>';
function drawer(label, ...content) {
  return el("div", { class: "dw" },
    el("button", { class: "dw-t", type: "button", "aria-expanded": "false" }, el("span", {}, label), el("span", { class: "chev-w", html: CHEV })),
    el("div", { class: "dw-b" }, el("div", { class: "dw-in" }, ...content)));
}
function toggleDrawer(e) {
  const t = e.target.closest?.(".dw-t");
  if (!t) return;
  const d = t.parentElement;
  const open = !d.classList.contains("open");
  d.classList.toggle("open", open);
  t.setAttribute("aria-expanded", String(open));
}

// ------------------------------------------------------------------ carte de correction : fonctions pures

/** QCM corrigé : une ligne par option, dans l'ordre du quiz. Pur.
    chosen = l'élève a coché l'option (elle va dans le bloc « Your answer ») ; correct = l'option est une bonne réponse
    (✓ ou ✗ dans le bloc de correction). Les deux sont indépendants : la couleur ne dépend plus de ce qui était coché. */
function optionRows(q, answer) {
  if (!q || (q.type !== "single" && q.type !== "multi")) return [];
  const a = answer || {};
  const picked = new Set(q.type === "single" ? (a.choice ? [a.choice] : []) : Array.isArray(a.choices) ? a.choices : []);
  const key = new Set([].concat(q.answer?.correct ?? []));
  return (q.options || []).map((o) => ({ id: o.id, text: o.text, chosen: picked.has(o.id), correct: key.has(o.id) }));
}

/** Texte lu par un lecteur d'écran pour une ligne de la correction : la coche ✓ / ✗ est décorative. Pur.
    Ce que l'élève a coché est dit par le bloc « Your answer », pas ici. */
function optionSrText(row) {
  return row.correct ? "correct" : "incorrect";
}

/** Crédit partiel valide : un nombre dans ]0,1[, sinon null. */
const partialCredit = (v) => (typeof v === "number" && v > 0 && v < 1 ? v : null);
const isPlainObject = (o) => !!o && typeof o === "object" && !Array.isArray(o);

/** Crédit de chaque critère d'un barème ({id: 0..1}) ; null tant que rien n'est noté. Pur.
    g = couches de la question. Sources, dans l'ordre : claude.criteria (critères pleins) + claude.partial (demi-points,
    contrat §1 : {id: 0.5}), sinon self.criteria (anciennes tentatives, jamais de partial), sinon result.rubric_credit.
    Un critère à la fois plein et partiel compte pour plein ; un partial hors de ]0,1[ est ignoré (0). */
function rubricCredits(g, rubric) {
  const ids = (rubric || []).map((r) => r.id);
  const claude = g?.claude || {};
  const own = (o, k) => (isPlainObject(o) && Object.hasOwn(o, k) ? o[k] : undefined);
  let full = null;
  let partial = null;
  if (Array.isArray(claude.criteria)) { full = new Set(claude.criteria); partial = claude.partial; }
  else if (g?.result?.rubric_by === "self" && Array.isArray(g?.self?.criteria)) full = new Set(g.self.criteria);
  if (full) return Object.fromEntries(ids.map((id) => [id, full.has(id) ? 1 : partialCredit(own(partial, id)) ?? 0]));
  const rc = g?.result?.rubric_credit;
  if (isPlainObject(rc) && Object.values(rc).every((v) => typeof v === "number" && v >= 0 && v <= 1)) {
    return Object.fromEntries(ids.map((id) => [id, own(rc, id) ?? 0]));
  }
  return null;
}

/** Lignes de critères d'une réponse rédigée. Pur.
    mark : "ok" (✓ plein) · "half" (½ partiel) · "ko" (✗ 0) · "na" (○ pas encore noté) ; pts = « 2 pts », « 1 / 2 pts »
    (partiel) ou « 0 / 2 pts » (raté). Sans `partial`, le résultat est celui d'avant les demi-points. */
function rubricRows(g, rubric) {
  const credits = rubricCredits(g, rubric);
  return (rubric || []).map((r) => {
    const points = Number(r.points) || 0;
    const credit = credits ? credits[r.id] ?? 0 : null;
    const mark = credit === null ? "na" : credit >= 1 ? "ok" : credit > 0 ? "half" : "ko";
    const earned = credit === null ? null : Math.round(points * credit * 100) / 100;
    return { id: r.id, criterion: r.criterion, points, credit, mark, earned,
      glyph: { ok: "✓", ko: "✗", na: "○" }[mark] || (credit === 0.5 ? "½" : "◐"),
      pts: mark === "ok" || mark === "na" ? ptsLabel(points) : `${fmt(earned)} / ${ptsLabel(points)}` };
  });
}

/** Où va le texte de correction d'une question à barème : "direct" (quiz content_style 2 : l'explication est la
    correction complète, affichée sans tiroir) · "drawer" (ancien quiz : réponse modèle + explication repliées) · "none". Pur. */
function correctionMode(q, contentStyle) {
  const holder = (q?.type === "tf" ? q.answer?.justify : q?.answer) || {};
  if (contentStyle === 2 && q?.explanation) return "direct";
  return holder.model_answer || q?.explanation ? "drawer" : "none";
}

/** Lecture d'écran des marques ✓ ½ ✗ ○ (les glyphes seuls ne sont pas fiables). */
const TICK_LABEL = { ok: "correct", half: "half credit", ko: "incorrect", na: "not graded yet" };

/* Coche et croix de la correction d'un QCM (décoratives : le texte sr-only de la ligne dit « correct » / « incorrect »). */
const TICK_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7"/></svg>';
const CROSS_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg>';

/** Bloc « Your answer » d'un QCM : seulement les options cochées, une par ligne (lettre en gras + texte), sans couleur.
    Rien de coché : « No answer. » (compté comme faux, 0 point). `answered` = la réponse enregistrée n'est pas vide : un choix
    qui n'existe plus dans le quiz révisé (ancienne tentative) n'est pas « sans réponse », il le dit. */
function pickedBlock(rows, answered = false) {
  const mine = rows.filter((r) => r.chosen);
  return el("div", { class: "a" }, el("div", { class: "l" }, "Your answer"),
    mine.length
      ? mine.map((r) => el("div", { class: "pick" }, el("b", {}, `${r.id}) `), el("span", { class: "md", html: mdInline(r.text) })))
      : el("div", { class: "muted" }, answered ? "Your choice is no longer in this quiz." : "No answer."));
}

/** Correction d'un QCM : TOUTES les options, dans l'ordre du quiz, avec ✓ (bonne réponse : texte normal) ou ✗ (fausse : texte
    atténué), et le retour `option_feedback` de l'option sous elle quand il existe (sans tiroir, anciens quiz compris).
    rows = optionRows(q, réponse). */
function optionList(q, rows) {
  const fb = q.option_feedback || {};
  return el("div", { class: "opt-list", role: "list", "aria-label": "Options and correction" },
    rows.map((r) => el("div", { class: `opt-row ${r.correct ? "opt-yes" : "opt-no"}`, role: "listitem" },
      el("span", { class: "sr-only" }, `${optionSrText(r)}. `),
      el("span", { class: "opt-ic", "aria-hidden": "true", html: r.correct ? TICK_SVG : CROSS_SVG }),
      el("div", { class: "opt-body" },
        el("div", { class: "opt-text" }, el("b", {}, `${r.id}) `), el("span", { class: "md", html: mdInline(r.text) })),
        fb[r.id] ? el("div", { class: "opt-fb md", html: mdInline(fb[r.id]) }) : null))));
}

/* Carte d'une question corrigée : ta réponse, puis la correction en deux segments. Barre violette : le texte écrit
   par Claude (retour, ou attente pendant la correction). Barre sauge : la correction fixe (verdict attendu, barème
   ✓ / ½ / ✗, explication ; réponse modèle repliée sur les anciens quiz). QCM : bloc neutre « Your answer » (les options
   cochées), puis une seule barre, de la couleur du résultat, avec toutes les options ✓ / ✗, leur retour et l'explication
   (optionList). Les points sont en haut à droite.
   opts : {hints, themeLink, job, contentStyle} ; contentStyle = quiz.content_style (2 : l'explication est la correction complète). */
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
  const mark = el("span", { class: `mark ${tk}`, title: pend ? `${ptsLabel(res.pending)} awaiting grading` : null },
    pend && !(res.score > 0) ? "pending" : `${fmt(res.score)} / ${fmt(res.max)}`);
  const card = el("section", { class: `ann res-${tk}`, id: q.id },
    el("div", { class: "q-head" }, el("b", { class: "qid" }, q.id),
      el("small", { class: "qtype" }, `${TYPE_LABEL[q.type] || q.type} · ${ptsLabel(q.points)}`),
      el("span", { class: "q-side" },
        Number.isInteger(hints) && hints > 0 ? el("span", { class: "hint-count", title: "hints used during the quiz" }, `💡 ×${hints}`) : null,
        mark)));
  if (q.context) card.append(mdEl(q.context, "md ctx"));
  card.append(mdEl(q.prompt, "md q"));

  const none = (txt = "No answer.") => el("div", { class: "muted" }, txt);

  // ta réponse (QCM : les options cochées seulement, la correction de toutes les options vient plus bas)
  const mcq = q.type === "single" || q.type === "multi";
  const rows = mcq ? optionRows(q, a) : [];
  if (mcq) card.append(pickedBlock(rows, q.type === "single" ? !!a.choice : Array.isArray(a.choices) && a.choices.length > 0));
  else {
    const yours = el("div", { class: "a" }, el("div", { class: "l" }, "Your answer"));
    if (q.type === "tf") {
      yours.append(typeof a.value === "boolean" ? el("div", {}, el("b", {}, a.value ? L.t : L.f)) : none());
      // quiz complet (correction) : la justification attendue est décrite dans answer.justify
      const just = String(a.text || "").trim();
      if ((q.justify || ans.justify) && (just || typeof a.value === "boolean")) yours.append(just ? el("div", { class: "user-text" }, a.text) : none("No justification."));
    } else if (q.type === "numeric") yours.append(a.raw ? el("div", {}, `${a.raw}${q.unit ? ` ${q.unit}` : ""}`) : none());
    else if (q.type === "open") yours.append(String(a.text || "").trim() ? el("div", { class: "user-text" }, a.text) : none("No answer (0 pts)."));
    card.append(yours);
  }

  const corr = el("div", { class: "corr" });
  const text = String(a.text || "").trim();

  // barre violette : ce que Claude a écrit, ou l'attente de sa note
  if (claude.feedback) {
    corr.append(el("div", { class: "sg sg-claude" }, mdEl(claude.feedback, "md fb"), el("div", { class: "sig" }, "— Claude")));
  } else if (rubric.length && pend) {
    const w = el("div", { class: "wait" });
    paintWait(w, q.id, opts.job);
    corr.append(el("div", { class: "sg sg-claude" }, w));
  }

  // barre sauge : la correction fixe
  const fix = el("div", { class: mcq ? "sg sg-opts" : "sg sg-fix" });   // QCM : la barre prend la couleur du résultat (style.css : .res-ok .sg-opts…)
  if (mcq) fix.append(optionList(q, rows));
  const line = (mark, content, pts = null, glyph = null) => el("div", { class: `k${mark === "ko" ? " miss" : ""}${mark === "na" ? " todo" : ""}${mark === "half" ? " half" : ""}` },
    el("span", { class: `tick ${mark}`, role: "img", "aria-label": TICK_LABEL[mark] }, glyph || { ok: "✓", ko: "✗", na: "○" }[mark]),
    content, pts ? el("span", { class: "cp" }, pts) : null);
  const lines = [];
  if (q.type === "tf") {
    const ok = typeof a.value === "boolean" && a.value === ans.value;
    const vp = Number(ans.verdict_points ?? (rubric.length ? 0 : q.points)) || 0;
    lines.push(line(ok ? "ok" : "ko", el("span", {}, "Expected verdict: ", el("b", {}, ans.value ? L.t : L.f)),
      vp ? `${ok ? "" : "0 / "}${ptsLabel(vp)}` : null));
  }
  if (rubric.length) {
    if (res.rubric_by === "cap") lines.push(el("p", { class: "cap-note" }, "Wrong verdict: the justification earns no points."));
    else if (text) {
      for (const r of rubricRows(g, rubric)) lines.push(line(r.mark, el("span", { class: "md", html: mdInline(r.criterion) }), r.pts, r.glyph));
    }
  }
  if (q.type === "numeric") {
    const ok = g.auto?.correct;
    const tol = ans.tolerance ? ` ± ${fmt(ans.tolerance)}${ans.relative ? " × |value|" : ""}` : "";
    lines.push(line(ok ? "ok" : "ko", el("span", {}, "Expected: ", el("b", {}, `${fmt(ans.value)}${tol}${ans.unit ? ` ${ans.unit}` : ""}`))));
  }
  if (claude.override_auto) lines.push(el("p", { class: "cap-note" }, `Automatic score changed to ${ptsLabel(claude.override_auto.score)}: ${claude.override_auto.reason}`));
  if (lines.length) fix.append(el("div", { class: "lines" }, ...lines));

  const holder = (q.type === "tf" ? ans.justify : ans) || {};
  if (rubric.length) {
    const mode = correctionMode(q, opts.contentStyle);
    if (mode === "direct") {
      // content_style 2 : l'explication est la correction complète (tous les critères, tous les points de la réponse modèle)
      fix.append(el("div", { class: "sg-label" }, "Correction"), mdEl(q.explanation, "md expl"));
    } else if (mode === "drawer") {
      // ancien quiz : réponse modèle et explication, repliées
      const inner = [holder.model_answer ? mdEl(holder.model_answer, "md model") : null, q.explanation ? mdEl(q.explanation, "md expl") : null].filter(Boolean);
      fix.append(drawer(holder.model_answer ? "Model answer" : "Explanation", ...inner));
    }
  } else if (q.explanation) fix.append(mdEl(q.explanation, "md expl"));
  if (fix.childNodes.length) corr.append(fix);
  card.append(corr);

  const ref = q.source_ref || {};
  const heads = [].concat(ref.heading || []);
  if (heads.length || ref.pages || opts.themeLink) {
    card.append(el("p", { class: "src" },
      opts.themeLink ? el("span", {}, "Theme: ", opts.themeLink) : null,
      // .reread : repli texte, remplacé par des liens cliquables vers les slides par slides.js (hook results:card) ;
      // des pages sans titre (« Reread: p3–4 ») s'affichent aussi
      heads.length || ref.pages ? el("span", { class: "reread" }, `Reread: ${heads.map(plainTeX).join("; ")}${ref.pages ? (heads.length ? ` (${ref.pages})` : ref.pages) : ""}`) : null));
  }
  return card;
}

/* L'envoi d'un formulaire quitté entre-temps vient d'aboutir. Les événements `storage` ne se déclenchent pas dans le même
   onglet : si la même partie a été rouverte, son formulaire est abandonné ici (sinon il réécrirait le brouillon envoyé). */
async function submittedAway(quiz, k, mine, keys) {
  const again = takeState && takeState !== mine && takeState.quiz.id === quiz.id && takeState.part === k;
  if (again) takeState.discard();
  for (const key of keys) store.del(key);
  toast(`${partName(k)} submitted: ${shortTitle(quiz.title)}.`);
  await refreshNav();
  // les pages qui listent des quiz et le formulaire rouvert montrent encore l'ancien état ; les autres restent en place
  if (!leaving() && (again || ["index", "course", "themes"].includes(CQ.page && CQ.page.name))) await route();
}


// ------------------------------------------------------------------ tentative précise (/a/<attempt_id>)

async function viewAttempt(app, attemptId, commit) {
  const data = await api("GET", `/api/attempts/${aid(attemptId)}`);
  if (!commit()) return;
  const quiz = data.quiz;
  const [c, sq] = NAV.byQuiz.get(quiz.id) || [];
  setCur({ slug: c?.slug, quiz_id: quiz.id });
  const parts = PARTS.filter((k) => attemptParts(data.attempt).includes(k));
  const latest = parts.every((k) => sq?.parts?.[k]?.last_attempt_id === attemptId);
  renderAttempt(app, data, {
    parts,
    head: () => [titleRow(back(partUrl(quiz.id, parts[0] || "core"), shortTitle(quiz.title)),
      el("h1", { class: "t", title: quiz.title }, shortTitle(quiz.title)),
      el("div", { class: "over" }, c ? el("a", { href: courseUrl(c.slug) }, c.name) : quiz.course?.name || "",
        quiz.scope?.label ? ` · ${quiz.scope.label}` : "")),
      el("p", { class: "instr" }, `Attempt from ${dateFr(data.attempt.submitted_at)} · ${parts.map(partName).join(" + ") || "no part"}`)],
    note: latest ? null : el("p", { class: "notice" }, "This isn't your latest attempt: the quiz page shows the most recent one. ",
      el("a", { href: partUrl(quiz.id, parts[0] || "core") }, "See the quiz page")),
    again: parts.length === 1 ? partUrl(quiz.id, parts[0], { retake: true }) : null,
  });
}

// ------------------------------------------------------------------ accès pour les modules (CQ.nav, CQ.h)

/* Posés ici, et non dans le littéral de CQ, parce que partUrl, courseUrl… sont des `const` déclarés plus bas que lui
   (zone morte temporelle). Disponibles avant le routage : les modules (scripts defer suivants) les lisent au chargement. */
CQ.nav = {
  get: () => NAV,                                           // {stats, courses, byQuiz, archived} ; null avant le 1er chargement
  courseUrl, themesUrl, quizUrl, partUrl, cheatsheetUrl,
  findCourse: (slug) => (NAV ? findCourse(slug) : null),
  courseOfQuiz: (quizId) => (NAV && NAV.byQuiz.get(quizId)) || null,   // [course, quiz] ou null
  setCur,                                                   // met un cours / quiz en avant : {slug, quiz_id}
  setNotesCount,                                            // nombre de notes d'un cours, cheat sheet comprise : (slug, n)
  async reload() { await loadNav(true); renderSide(CUR); CQ.emit("nav:reload", NAV); return NAV; },   // « nav:reload » : une page qui garde son état (cheat sheet) remet son en-tête à jour
  reroute: () => route(),                                   // réaffiche la page courante
  go: (url, opts) => go(url, opts),                         // change de page sans recharger : go(url, {replace})
};
Object.assign(CQ.h, { partUrl, courseUrl, ptsLabel, shortTitle, rubricOf, isAnswered });

// ------------------------------------------------------------------ routeur

function customRoute(parts) {
  for (const r of CQ.routes) {
    let ctx = null;
    try { ctx = r.match(parts); } catch (err) { console.error(`course-quiz: route "${r.name}" failed`, err); }
    if (ctx !== null && ctx !== undefined && ctx !== false) return { route: r, ctx };
  }
  return null;
}

/* Changer de page ne recharge rien : go() change l'adresse, route() remplace le contenu de #app. Ordre d'une page :
   données → commit() → dessin. L'ancienne page reste affichée et utilisable jusqu'à commit(), qui la quitte (brouillon et
   temps écrits, minuteries arrêtées) juste avant le dessin de la nouvelle, ou refuse (false) si une navigation plus
   récente a pris le relais : la vue s'arrête alors sans rien dessiner. */
let routeSeq = 0;                                // numéro de la dernière navigation demandée
let shownSeq = 0;                                // … et de celle affichée
let routed = null;                               // chemin + query de la dernière navigation demandée
let shownKey = null;                             // clé (history.state.cq) de l'entrée d'historique affichée
const addr = () => location.pathname + location.search;
const leaving = () => routeSeq !== shownSeq;     // une page est demandée, pas encore affichée

const SCROLL_KEY = "course-quiz:scroll";         // sessionStorage : {clé d'entrée: défilement}, pour Précédent / Suivant et F5
const SCROLL_MAX = 60;
let scrolls = {};
let keyN = 0;
/** Clé de l'entrée d'historique courante, posée si elle n'en a pas (première page, ancre #A15 suivie par le navigateur). */
function entryKey() {
  const st = history.state && typeof history.state === "object" ? history.state : {};
  if (typeof st.cq === "string") return st.cq;
  const cq = `${Date.now().toString(36)}-${++keyN}`;
  history.replaceState({ ...st, cq }, "", location.href);
  return cq;
}
function keepScroll() {                          // sous la clé de la page AFFICHÉE (pas celle, déjà changée, de l'adresse)
  if (!shownKey) return;
  delete scrolls[shownKey];                      // remis en dernier : les plus anciens partent d'abord
  scrolls[shownKey] = window.scrollY;
  for (const k of Object.keys(scrolls).slice(0, -SCROLL_MAX)) delete scrolls[k];
}

/** Adresse interne à ouvrir sans recharger pour un clic sur `a` (chemin + query + ancre), ou null : laisser faire le
 *  navigateur (autre onglet, téléchargement, autre site, fichier, ancre de la même page). Pur. */
const PAGE_PATH = /^\/(?:$|[cqa]\/[^/])/;
function pageLink(e, a, loc) {
  if (e.defaultPrevented || e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return null;
  const href = a.getAttribute("href");
  const target = a.getAttribute("target");
  if (href === null || a.hasAttribute("download") || (target && target !== "_self")) return null;
  let url;
  try { url = new URL(href, loc.href); } catch (_) { return null; }
  if (url.origin !== loc.origin || !PAGE_PATH.test(url.pathname)) return null;
  if (url.hash && url.pathname === loc.pathname && url.search === loc.search) return null;
  return url.pathname + url.search + url.hash;
}

/** Ouvre une page de l'application. Même adresse (résultats après un envoi…) : la page est relue, sans nouvelle entrée. */
function go(url, { replace = false } = {}) {
  const u = new URL(url, location.href);
  keepScroll();
  const same = u.pathname + u.search === addr();
  if (replace || same) history.replaceState(history.state, "", u.href);
  else history.pushState(null, "", u.href);
  return route({ nav: "go" });
}

function onLinkClick(e) {
  const a = e.target && e.target.closest ? e.target.closest("a[href]") : null;
  const url = a && pageLink(e, a, location);
  if (!url) return;
  e.preventDefault();
  go(url);
}

/* Précédent / Suivant. « popstate » part aussi pour une simple ancre : même page, rien à redessiner. */
function onPopState() {
  keepScroll();
  if (addr() !== routed) { route({ nav: "pop" }); return; }
  if (leaving()) return;
  shownKey = entryKey();
  if (!location.hash && typeof scrolls[shownKey] === "number") window.scrollTo(0, scrolls[shownKey]);
}

/* La page est dessinée : défilement et focus. `nav` : "go" (lien), "pop" (Précédent / Suivant), "load" (chargement),
   null (même page redessinée : on ne bouge que vers l'ancre, comme avant). */
function settle(app, nav) {
  shownKey = entryKey();
  const y = nav === "pop" || nav === "load" ? scrolls[shownKey] : undefined;
  if (typeof y === "number") window.scrollTo(0, y);
  else {
    if (nav && nav !== "load") window.scrollTo(0, 0);
    jumpToHash();
  }
  if (nav !== "go" && nav !== "pop") return;
  const active = document.activeElement;
  if (active && active.closest && active.closest("#drawer")) return;      // on écrit dans le chat : le focus y reste
  app.setAttribute("tabindex", "-1");
  app.focus({ preventScroll: true });
}

/* Quitte la page affichée. */
function leavePage(nav) {
  if (nav && CQ.ui && CQ.ui.closeAll) CQ.ui.closeAll();
  clearInterval(route._iv);
  clearTimeout(renderAttempt._poll);
  takeState?.leave?.();                                 // formulaire quitté : dernier temps actif écrit, écouteurs retirés
  takeState = null;
  window.onbeforeunload = null;
  window.onpagehide = null;
  viewThemes.close = null;
}

async function route({ nav = null } = {}) {
  const app = $("#app");
  const seq = ++routeSeq;
  routed = addr();
  let left = false;
  const commit = () => {
    if (seq !== routeSeq) return false;
    if (!left) { left = true; leavePage(nav); }
    return true;
  };
  let page = { name: "unknown", ctx: {} };
  const dec = (s) => { try { return decodeURIComponent(s); } catch (_) { return s; } };
  const parts = location.pathname.split("/").filter(Boolean).map(dec);
  const params = new URLSearchParams(location.search);
  try {
    // Notes, tentatives et quiz ont pu changer depuis la dernière page : relus à chaque navigation (c'est d'eux que dépend
    // formulaire ou résultats). Serveur momentanément muet : on garde ceux qu'on a.
    if (nav === "go" || nav === "pop") await loadNav(true).catch((err) => { if (!NAV) throw err; });
    else await loadNav();
    if (seq !== routeSeq) return;
    const custom = customRoute(parts);
    if (custom) {
      // un module peut désigner le cours / quiz à mettre en avant dans la barre latérale : ctx.cur = {slug, quiz_id}
      const cur = custom.ctx && typeof custom.ctx === "object" ? custom.ctx.cur : null;
      if (cur && typeof cur === "object") setCur(cur);
      else { CUR = {}; renderSide(CUR); }
      page = { name: custom.route.name, ctx: custom.ctx };
      if (custom.route.view.length < 3) commit();          // module sans commit : page quittée avant qu'il ne dessine
      await custom.route.view(app, custom.ctx, commit);
    } else if (parts.length === 3 && parts[0] === "c" && parts[2] === "cheatsheet") {
      // repli : notes.js enregistre normalement cette page (CQ.register) ; sans lui, pas de « Page not found »
      setCur({ slug: parts[1] });
      page = { name: "cheatsheet", ctx: { slug: parts[1] } };
      commit();
      viewCheatsheetFallback(app, parts[1]);
    } else if (parts.length === 0) {
      CUR = { home: true };
      renderSide(CUR);
      page = { name: "index", ctx: {} };
      await viewHome(app, commit);
    } else if (parts[0] === "c" && parts[1] && (parts.length === 2 || ((parts[2] === "themes" || parts[2] === "thematiques") && parts.length <= 4))) {
      const slug = parts[1];
      commit();
      setCur({ slug });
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
        history.replaceState(history.state, "", partUrl(id, nextPart(sq), { from: backParam(params) }) + location.hash);
        return route({ nav });
      }
      setCur({ slug: c?.slug, quiz_id: id });
      page = await viewQuiz(app, id, k, { fresh: params.has("retake") || params.has("nouveau"), retour: backParam(params), commit });
    } else if (parts[0] === "a" && parts.length === 2) {
      page = { name: "results", ctx: { attempt_id: parts[1] } };
      await viewAttempt(app, parts[1], commit);
    } else if (parts[0] === "dashboard") {
      history.replaceState(history.state, "", "/");     // l'ancien tableau de bord : remplacé par les pages de cours
      return route({ nav });
    } else {
      commit();
      CUR = {};
      renderSide(CUR);
      document.title = "Page not found — course-quiz";
      app.replaceChildren(pageEl(back("/", "Home"), el("div", { class: "empty" }, "Page not found.")));
    }
  } catch (err) {
    if (!commit()) return;
    if (NAV) renderSide(CUR);
    app.replaceChildren(pageEl(back("/", "Home"), el("div", { class: "empty error" }, `Error: ${err.message}`)));
  }
  // Les vues sont asynchrones : le navigateur a résolu l'ancre avant que le DOM n'existe (#A15 depuis le panneau
  // d'une thématique…). On rejoue le saut une fois la page rendue.
  if (seq !== routeSeq) return;
  shownSeq = seq;
  settle(app, nav);
  CQ.page = page;
  CQ.emit("page", CQ.page);
}


// ------------------------------------------------------------------ démarrage

if (typeof window !== "undefined" && typeof document !== "undefined") {
  window.addEventListener("DOMContentLoaded", () => { if (CQ.ui && CQ.ui.contextMenu) CQ.ui.contextMenu.register(quizMenuItems); });
  window.addEventListener("DOMContentLoaded", () => {
    try { scrolls = JSON.parse(sessionStorage.getItem(SCROLL_KEY)) || {}; } catch (_) { scrolls = {}; }
    try { history.scrollRestoration = "manual"; } catch (_) { /* le navigateur garde la main */ }
    route({ nav: "load" });
  });
  window.addEventListener("popstate", onPopState);
  window.addEventListener("pagehide", () => {
    keepScroll();
    try { sessionStorage.setItem(SCROLL_KEY, JSON.stringify(scrolls)); } catch (_) { /* stockage refusé : retour en haut de page */ }
  });
  document.addEventListener("click", onLinkClick);
  // ancres d'une même page (#A15…) ; en partance (Précédent vers q1#A3), l'ancre est celle de la page qui arrive : settle() s'en charge
  window.addEventListener("hashchange", () => { if (!leaving()) jumpToHash(); });
  document.addEventListener("click", toggleDrawer);
  document.addEventListener("keydown", (e) => {        // Échap ferme le panneau d'une thématique (pas le chat ouvert)
    if (e.key !== "Escape" || !viewThemes.close) return;
    if (document.body.classList.contains("chat-open")) return;
    viewThemes.close();
  });
}
if (typeof module !== "undefined") {
  module.exports = { md, plainTeX, words, esc, CQ, draftKey, migrateDraft, loadDraft, draftStarted, hintTarget, recordHint,
    nextPart, weekNum, safeRetour, query, answeredIds, isAnswered,
    gradeSig, optionRows, optionSrText, rubricCredits, rubricRows, correctionMode, resultCard,
    createActiveClock, storageRemoved, timeKey, attemptTimeSeconds, totalTimeSeconds, minutes, spentLabel, SPENT_MIN_S, pageIsQuiz, TICK_CAP_MS,
    courseHead, isLastQuiz, LAST_QUIZ_NOTE, pageLink };
}

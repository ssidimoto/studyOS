"use strict";
/* course-quiz — page unique : index (/), choix de la partie (/q/<id>), passage d'une partie ou du quiz complet
   (/q/<id>/concept · /approfondir · /complet), résultats et auto-correction (/a/<attempt_id>).
   Aucune note n'est calculée ici : le serveur (quizlib.py) note tout. */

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

function toast(msg, isError = false) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = "toast" + (isError ? " error" : "");
  t.hidden = false;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => { t.hidden = true; }, isError ? 6000 : 2500);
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
const STATUS = { submitted: "à auto-corriger", self_graded: "auto-corrigé", reviewed: "corrigé par Claude" };

// ------------------------------------------------------------------ extension : window.CQ
/* Point d'accroche des modules chargés après app.js (dashboard.js, chat.js ; scripts defer, donc exécutés
   avant DOMContentLoaded et avant route()).
   Hooks émis par les vues : "page" {name, ctx} · "index:quiz" {card, quiz} · "take:card" {card, q, quiz, part}
   (part = partie de la ROUTE, normalisée : null = quiz complet, "core" | "deep" = une partie seule ; idem ctx.part de "take")
   · "results:summary" {container, attempt, quiz} · "results:card" {card, q, attempt, quiz}.
   Pages : "index" {} · "choose" {quiz_id} (/q/<id>) · "take" {quiz_id, part} · "results" {attempt_id} · "dashboard".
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

// ------------------------------------------------------------------ parties : libellés, URL, brouillons, état par partie

const PARTS = ["core", "deep"];
const PART_NUM = { core: 1, deep: 2 };
const PART_TAGLINE = {
  core: "Définitions et notions : vérifie que tu connais le cours",
  deep: "Intuition et maîtrise : raisonne au-delà du cours",
};
const PART_STATUS = { todo: "À faire", draft: "Brouillon en cours", submitted: "À auto-corriger", self_graded: "Auto-corrigé", reviewed: "Corrigé par Claude" };
const partName = (k) => (k === "all" ? "Complet" : CQ.PART_LABEL[k] || k);

const quizUrl = (id) => `/q/${encodeURIComponent(id)}`;
const partUrl = (id, k) => `${quizUrl(id)}/${k === "all" ? "complet" : CQ.PART_SLUG[k]}`;
const attemptParts = (a) => (Array.isArray(a?.parts) && a.parts.length ? a.parts : PARTS);  // absent = les deux parties

function crumbBase(quiz) {
  return [quiz.course?.name || quiz.course?.id, quiz.scope?.label].filter(Boolean).join(" · ");
}

function dashboardUrl(course) {                // slug du tableau de bord : <semester>-<course.id> en minuscules
  if (!course?.semester || !course?.id) return null;
  return `/dashboard/${encodeURIComponent(`${course.semester}-${course.id}`.toLowerCase())}`;
}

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

/* Ordre chronologique des tentatives, comme stats.py : date d'envoi, puis suffixe de collision
   (<ts>.json avant <ts>-2.json). /api/index les liste par nom de fichier, où « <ts>-2 » passe avant « <ts> ». */
const attemptTime = (a) => { const t = Date.parse(a?.submitted_at || ""); return Number.isNaN(t) ? null : t; };
const attemptSeq = (a) => { const m = /@\d{8}-\d{6}-(\d+)$/.exec(String(a?.attempt_id || "")); return m ? Number(m[1]) : 1; };
function byAttemptOrder(a, b) {
  const ta = attemptTime(a), tb = attemptTime(b);
  if (ta !== tb) return ta === null ? -1 : tb === null ? 1 : ta - tb;
  return attemptSeq(a) - attemptSeq(b);
}

/* Questions répondues DANS la partie k. stats.py ne retient pour une partie que les tentatives où elle a au moins
   une réponse ; /api/index ne donne que le total `answered` du périmètre, donc un quiz complet où seul Concept a été
   rempli compterait un « 0 % » en Approfondir. `answered_by_part` (s'il est fourni par l'API) lève l'ambiguïté. */
const answeredIn = (a, k) => (a?.answered_by_part && typeof a.answered_by_part[k] === "number" ? a.answered_by_part[k] : a?.answered);

/* Quiz complet dont une partie vaut 0 sans point en attente : /api/index ne permet pas de distinguer « partie laissée
   vide » (ignorée par stats.py) de « réponses toutes fausses ». On lit alors la tentative pour compter les réponses de
   chaque partie — rare (quiz complet validé à moitié), et inutile dès que l'API fournit `answered_by_part`. */
async function resolvePartAnswers(attempts) {
  const ambiguous = (a) => a && !a.error && a.attempt_id && !a.answered_by_part && a.answered > 0 && attemptParts(a).length > 1
    && attemptParts(a).some((k) => { const b = a.by_part?.[k]; return b && !(b.score > 0) && !(b.pending > 0); });
  await Promise.all((attempts || []).filter(ambiguous).map(async (a) => {
    try {
      const d = await api("GET", `/api/attempts/${aid(a.attempt_id)}`);
      const answers = d.attempt?.answers || {};
      const qs = d.quiz?.questions || [];
      a.answered_by_part = Object.fromEntries(attemptParts(a).map((k) => [k, qs.filter((q) => q.part === k && isAnswered(q, answers[q.id])).length]));
    } catch (_) { /* tentative illisible : on garde l'approximation par `answered` */ }
  }));
}

/* État d'une partie pour une entrée de /api/index : tentatives couvrant la partie, en ignorant celles sans réponse. */
function partState(entry, k, draft = null) {
  const covering = (entry?.attempts || []).filter((a) => a && !a.error && a.attempt_id && attemptParts(a).includes(k))
    .sort(byAttemptOrder);
  const scored = covering.filter((a) => answeredIn(a, k) !== 0 && a.by_part && a.by_part[k]);
  const last = scored.length ? scored[scored.length - 1] : null;
  const lastM = last ? mastery(last.by_part[k]) : null;   // maîtrise : points en attente hors dénominateur
  const masteries = scored.map((a) => mastery(a.by_part[k])).filter((m) => typeof m.percent === "number");
  // meilleure tentative : on garde son bloc complet, pour dire s'il lui reste des points à noter
  const bestM = masteries.reduce((acc, m) => (acc === null || m.percent > acc.percent ? m : acc), null);
  let status = "todo";
  if (draftStarted(draft)) status = "draft";
  else if (last && last.status === "reviewed") status = "reviewed";
  else if (last && (last.by_part[k].pending || 0) > 0) status = "submitted";
  else if (last) status = "self_graded";
  return {
    // count : tentatives qui ont vraiment compté (pour le libellé du bouton) ;
    // tries : toutes les tentatives couvrant la partie — même définition que le tableau de bord (stats.py).
    status, label: PART_STATUS[status], count: scored.length, tries: covering.length,
    last, lastM, lastPct: lastM ? lastM.percent : null, bestM, best: bestM ? bestM.percent : null,
    lastAttempt: last || (covering.length ? covering[covering.length - 1] : null),
    cta: status === "draft" ? "Reprendre le brouillon" : scored.length ? "Repasser" : "Commencer",
  };
}

function pctTone(p) {
  return typeof p !== "number" ? "" : p >= 80 ? "good" : p >= 50 ? "mid" : "bad";
}

/* Maîtrise d'un bloc {score, max, pending} : les points en attente d'auto-correction sortent du dénominateur.
   Une seule définition dans toute l'application — celle de schema.md (« 100 · score / (max − pending) »),
   de stats.py et du tableau de bord. Le champ `percent` de l'API (score/max, les points en attente comptés 0)
   n'est PAS utilisé à l'affichage : il donnait deux chiffres contradictoires pour la même partie selon la page
   (index « 6,9 % » / tableau de bord « 100 % »). `percent` vaut null tant que rien n'est noté. */
const round2 = (x) => Math.round((Number(x) || 0) * 100) / 100;

function mastery(b) {
  if (!b) return null;
  const score = round2(b.score), max = round2(b.max), pending = round2(b.pending);
  const graded = round2(max - pending);
  return { score, max, pending, graded, percent: graded > 0 ? Math.round((1000 * score) / graded) / 10 : null };
}

/* Le ton suit la maîtrise (comme les niveaux du tableau de bord) ; les points en attente ne colorent pas le
   pourcentage : ils ont leur propre badge neutre à côté. Rien de noté = « à corriger », jamais « 0 % » rouge. */
const ungraded = (m) => !!m && typeof m.percent !== "number" && m.pending > 0;
const mTone = (m) => (ungraded(m) ? "ungraded" : pctTone(m?.percent));
const mText = (m) => (m && typeof m.percent === "number" ? `${fmt(m.percent)} %` : ungraded(m) ? "à corriger" : "—");

/* Badge « n pts à corriger » : ces points ne sont pas (encore) dans le pourcentage affiché à côté. */
function pendMark(m) {
  if (!m || !(m.pending > 0)) return null;
  return el("span", { class: "pend-badge", title: `${ptsLabel(m.pending)} en attente d'auto-correction : ils ne comptent pas (encore) dans ce pourcentage.` },
    `${ptsLabel(m.pending)} à corriger`);
}

/* Pourcentage de maîtrise + badge des points en attente, dans un seul nœud. */
function pctNode(m, what) {
  if (ungraded(m)) {
    return el("span", { class: "pct-wrap" }, el("span", { class: "pend-badge solo",
      title: [what, `rien n'est encore noté : ${ptsLabel(m.pending)} en attente d'auto-correction`].filter(Boolean).join(" · ") }, "à corriger"));
  }
  const base = !m || typeof m.percent !== "number" ? "aucun point à noter"
    : typeof m.graded === "number" ? `${fmt(m.score)} / ${ptsLabel(m.graded)} notés` : null;
  const title = [what, base, m && m.pending > 0 ? `${ptsLabel(m.pending)} en attente d'auto-correction` : null].filter(Boolean).join(" · ");
  return el("span", { class: "pct-wrap" },
    el("span", { class: `pct ${mTone(m)}`, title }, mText(m)),
    pendMark(m));
}

const partPill = (k, text = null) => el("span", { class: `part-pill part-${k}` }, text || partName(k));

function partBanner(quiz, k, { tag = "h2", context = null, meta = null, instructions = true, foot = null } = {}) {
  const p = (quiz.parts || []).find((x) => x.key === k) || {};
  return el("header", { class: `part-banner part-${k}` },
    el("div", { class: "pban-top" },
      partPill(k, `Partie ${PART_NUM[k]} sur 2 · ${CQ.PART_LABEL[k]}`),
      context ? el("span", { class: "pban-context" }, context) : null),
    el(tag, { class: "pban-title" }, p.title || CQ.PART_LABEL[k]),
    instructions && p.instructions ? el("p", { class: "pban-text" }, p.instructions) : null,
    meta ? el("div", { class: "pban-meta" }, meta) : null,
    foot);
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
  const bar = $("#bar");
  bar.hidden = true;
  bar.className = "bar";
  $("#timer").hidden = true;
  clearInterval(viewTake._iv);
  takeState = null;
  let page = { name: "unknown", ctx: {} };
  try {
    const parts = location.pathname.split("/").filter(Boolean).map(decodeURIComponent);
    const custom = customRoute(parts);
    const part = parts[0] === "q" && parts.length === 3 ? CQ.partKey(parts[2]) : null;
    if (custom) {
      page = { name: custom.route.name, ctx: custom.ctx };
      await custom.route.view(app, custom.ctx);
    } else if (parts.length === 0) {
      page = { name: "index", ctx: {} };
      await viewIndex(app);
    } else if (parts[0] === "q" && parts[1] && parts.length === 2) {
      page = { name: "choose", ctx: { quiz_id: parts[1] } };
      await viewChoose(app, parts[1]);
    } else if (parts[0] === "q" && parts[1] && part) {
      page = { name: "take", ctx: { quiz_id: parts[1], part: part === "all" ? null : part } };  // « quiz complet » : null
      await viewTake(app, parts[1], part);
    } else if (parts[0] === "a" && parts.length === 2) {
      page = { name: "results", ctx: { attempt_id: parts[1] } };
      await viewResults(app, parts[1]);
    } else if (parts[0] === "dashboard") {
      page = { name: "dashboard", ctx: { segments: parts.slice(1) } };
      document.title = "Tableau de bord — course-quiz";
      $("#crumb").textContent = "";
      app.replaceChildren(el("div", { class: "card" }, el("h1", {}, "Tableau de bord indisponible"),
        el("p", { class: "muted" }, "Le module du tableau de bord n'est pas (encore) installé."),
        el("p", {}, el("a", { href: "/" }, "← Mes quiz"))));
    } else {
      app.replaceChildren(el("p", {}, "Page inconnue. ", el("a", { href: "/" }, "Retour à l'index")));
    }
  } catch (err) {
    app.replaceChildren(el("div", { class: "card error-card" }, el("h2", {}, "Erreur"), el("p", {}, err.message),
      el("p", {}, el("a", { href: "/" }, "← Index"))));
  }
  const QUIZ_PAGES = ["index", "choose", "take", "results"];   // tout le parcours quiz vit sous « Mes quiz »
  for (const a of document.querySelectorAll(".nav a")) {
    const href = a.getAttribute("href");
    const current = href === "/" ? QUIZ_PAGES.includes(page.name)
      : location.pathname === href || location.pathname.startsWith(`${href}/`);
    if (current) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
  }
  // Les vues sont asynchrones : le navigateur a résolu l'ancre avant que le DOM n'existe (/a/<id>#A15
  // depuis le tableau de bord, #partie-approfondir…). On rejoue le saut une fois la page rendue.
  jumpToHash();
  CQ.page = page;
  CQ.emit("page", CQ.page);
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

// ------------------------------------------------------------------ index

async function viewIndex(app) {
  document.title = "course-quiz";
  $("#crumb").textContent = "";
  const idx = await api("GET", "/api/index");
  await resolvePartAnswers(idx.courses.flatMap((c) => c.quizzes || []).flatMap((q) => q.attempts || []));
  const nodes = [
    el("h1", {}, "Mes quiz"),
    el("p", { class: "lead" }, "Chaque quiz a deux parties indépendantes : ", partPill("core"), " pour les définitions et notions, puis ",
      partPill("deep"), " pour l'intuition et la maîtrise. Passe-les séparément ou d'un coup."),
  ];
  const hooked = [];
  const partPct = (a, k) => {
    const p = a.by_part?.[k];
    if (!p) return el("span", { class: "muted", title: "partie hors de cette tentative" }, "—");
    if (answeredIn(a, k) === 0) return el("span", { class: "muted small", title: "aucune réponse dans cette partie : elle ne compte ni dans le dernier ni dans le meilleur score" }, "vide");
    return pctNode(mastery(p), `${CQ.PART_LABEL[k]} : score sur les points notés`);
  };
  if (!idx.courses.length) {
    nodes.push(el("div", { class: "card" },
      el("p", {}, "Aucun quiz pour l'instant sous ", el("code", {}, idx.root), "."),
      el("p", {}, "Demande à Claude : « fais-moi un quiz sur corpstrat semaine 2 »."),
    ));
  }
  for (const course of idx.courses) {
    nodes.push(el("h2", { class: "course" }, course.name, course.semester ? el("span", { class: "muted" }, ` · ${course.semester}`) : null));
    for (const q of course.quizzes) {
      if (!q.id) {
        nodes.push(el("div", { class: "card error-card" }, el("strong", {}, q.dir), el("p", {}, q.error)));
        continue;
      }
      migrateDraft(q.id, q.revision);
      const allDraft = draftStarted(loadDraft(q.id, q.revision, "all"));
      const card = el("div", { class: "card quiz-card" },
        el("div", { class: "quiz-head" },
          el("div", {},
            el("h3", {}, el("a", { class: "quiz-link", href: quizUrl(q.id) }, q.title)),
            el("div", { class: "meta" },
              `${q.scope?.label || ""} · ${nQuestions(q.questions)} · ${ptsLabel(q.max_points)} · ≈ ${q.minutes} min`,
              q.note_status === "changed" ? el("span", { class: "badge warn" }, "note modifiée depuis") : null,
              q.error ? el("span", { class: "badge bad" }, "quiz invalide") : null)),
          el("a", { class: "btn ghost small", href: quizUrl(q.id) }, "Choisir")),
        el("div", { class: "part-buttons" }, ...PARTS.map((k) => partButton(q, k))),
        allDraft ? el("p", { class: "small muted draft-note" }, partPill("all"), " Brouillon du quiz complet en cours · ",
          el("a", { href: partUrl(q.id, "all") }, "Reprendre")) : null,
        q.error ? el("p", { class: "small bad-text" }, q.error) : null,
      );
      if (q.attempts.length) {
        // plus récente d'abord, dans l'ordre chronologique réel (les tentatives illisibles restent en fin de liste)
        const listed = [...q.attempts.filter((a) => !a.error).sort(byAttemptOrder).reverse(), ...q.attempts.filter((a) => a.error)];
        const rows = listed.map((a) => {
          if (a.error) return el("tr", {}, el("td", { colspan: 5 }, `${a.file} : ${a.error}`));
          // une colonne par partie, chacune sur ses points notés (même base que les boutons de partie et le
          // tableau de bord) ; le détail en points est dans l'infobulle
          return el("tr", { class: a.answered === 0 ? "empty-attempt" : null },
            el("td", { class: "att-date" }, el("a", { href: `/a/${aid(a.attempt_id)}` }, dateFr(a.submitted_at)),
              a.answered === 0 ? el("span", { class: "muted small" }, " (vide)") : null),
            el("td", {}, attemptParts(a).length === 1 ? partPill(attemptParts(a)[0]) : partPill("all")),
            el("td", {}, el("span", { class: `badge st-${a.status}` }, STATUS[a.status] || a.status)),
            el("td", { class: "num" }, partPct(a, "core")),
            el("td", { class: "num" }, partPct(a, "deep")));
        });
        card.append(el("div", { class: "table-wrap" }, el("table", { class: "attempts" },
          el("thead", {}, el("tr", {}, ...["Tentative", "Partie", "Statut", CQ.PART_LABEL.core, CQ.PART_LABEL.deep]
            .map((x, i) => el("th", { class: i >= 3 ? "num" : null }, x)))),
          el("tbody", {}, rows))));
      }
      nodes.push(card);
      hooked.push({ card, quiz: q });
    }
  }
  app.replaceChildren(...nodes);
  for (const payload of hooked) CQ.emit("index:quiz", payload);
}

function partButton(q, k) {
  const st = partState(q, k, loadDraft(q.id, q.revision, k));
  const sum = q.part_summary?.[k];
  // partie impassable : quiz invalide (/api/quizzes répond 422) ou partie sans question → bouton inerte
  const blocked = q.error ? "quiz invalide" : sum && !sum.questions ? "aucune question" : null;
  const body = [
    el("span", { class: "pbtn-main" },
      el("span", { class: "pbtn-name" }, CQ.PART_LABEL[k]),
      sum ? el("span", { class: "pbtn-sub" }, `Partie ${PART_NUM[k]} · ${nQuestions(sum.questions)} · ≈ ${sum.minutes} min`) : null),
    el("span", { class: "pbtn-side" },
      blocked ? el("span", { class: "badge bad" }, blocked) : el("span", { class: `badge st-${st.status}` }, st.label),
      !blocked && st.lastM
        ? el("span", { class: "pbtn-pct" }, pctNode(st.lastM, "dernier score sur les points notés")) : null),
  ];
  const label = `Partie ${PART_NUM[k]} · ${CQ.PART_LABEL[k]} — ${blocked || st.label}`;
  return blocked
    ? el("span", { class: `part-btn part-${k} blocked`, "aria-disabled": "true", "aria-label": label, title: label }, body)
    : el("a", { class: `part-btn part-${k}`, href: partUrl(q.id, k), "aria-label": label }, body);
}

// ------------------------------------------------------------------ choix de la partie (/q/<id>)

async function viewChoose(app, id) {
  const [quiz, idx] = await Promise.all([
    api("GET", `/api/quizzes/${encodeURIComponent(id)}`),
    api("GET", "/api/index").catch(() => null),
  ]);
  const entry = (idx?.courses || []).flatMap((c) => c.quizzes || []).find((q) => q.id === quiz.id) || { attempts: [] };
  await resolvePartAnswers(entry.attempts);
  migrateDraft(quiz.id, quiz.revision);
  const course = quiz.course || {};
  document.title = `${quiz.title} — course-quiz`;
  $("#crumb").textContent = crumbBase(quiz);

  const states = Object.fromEntries(PARTS.map((k) => [k, partState(entry, k, loadDraft(quiz.id, quiz.revision, k))]));
  const head = el("header", { class: "card choose-head" },
    el("div", { class: "eyebrow" }, [course.name || course.id, course.semester, quiz.scope?.label].filter(Boolean).join(" · ")),
    el("h1", {}, quiz.title),
    el("div", { class: "meta" }, `2 parties · ${nQuestions(quiz.questions.length)} · ${ptsLabel(quiz.max_points)} · ≈ ${quiz.estimated_minutes} min`,
      entry.note_status === "changed" ? el("span", { class: "badge warn" }, "note modifiée depuis") : null),
    keywordChips(quiz.keywords));

  const tip = !states.core.count
    ? el("p", { class: "choose-tip" }, "💡 ", el("span", {}, el("strong", {}, "Commence par Concept"),
      " pour vérifier les notions, puis passe à Approfondir. Chaque partie se passe et se corrige séparément."))
    : !states.deep.count
      ? el("p", { class: "choose-tip" }, "💡 ", el("span", {}, "Concept est fait : ", el("strong", {}, "passe à Approfondir"), " quand tu te sens prêt·e."))
      : null;

  const allDraft = draftStarted(loadDraft(quiz.id, quiz.revision, "all"));
  const dash = dashboardUrl(course);
  const foot = el("div", { class: "choose-foot" },
    el("div", { class: "full" },
      el("a", { class: "full-link part-all", href: partUrl(quiz.id, "all") },
        allDraft ? "Reprendre le brouillon du quiz complet →" : "Faire tout le quiz d'un coup →"),
      el("span", { class: "small muted" }, `les deux parties à la suite · ${nQuestions(quiz.questions.length)} · ≈ ${quiz.estimated_minutes} min`)),
    dash ? el("a", { class: "dash-link", href: dash }, "📊 Tableau de bord du cours") : null);

  app.replaceChildren(head, tip || "", el("div", { class: "part-choices" }, ...PARTS.map((k) => choiceCard(quiz, k, states[k]))), foot);
}

/* Mots-clés : les 8 premiers, puis un bouton « +n » qui déplie le reste (même seuil que les cartes de l'index). */
const KEYWORDS_SHOWN = 8;
function keywordChips(words) {
  const list = (words || []).filter((w) => typeof w === "string" && w.trim());
  if (!list.length) return null;
  const rest = list.length - KEYWORDS_SHOWN;
  const ul = el("ul", { class: "chips", "aria-label": "Mots-clés" },
    list.map((w, i) => el("li", { class: "chip", hidden: rest > 0 && i >= KEYWORDS_SHOWN }, w)));
  if (rest > 0) {
    const more = el("button", { class: "chip chip-more", type: "button", "aria-expanded": "false",
      title: `Afficher ${rest > 1 ? `les ${rest} autres mots-clés` : "l'autre mot-clé"}`,
      onclick: () => {
        const open = more.getAttribute("aria-expanded") !== "true";
        ul.querySelectorAll("li.chip").forEach((li, i) => { if (i >= KEYWORDS_SHOWN) li.hidden = !open; });
        more.setAttribute("aria-expanded", String(open));
        more.textContent = open ? "moins" : `+${rest}`;
        more.title = open ? "Replier les mots-clés" : `Afficher ${rest > 1 ? `les ${rest} autres mots-clés` : "l'autre mot-clé"}`;
      } }, `+${rest}`);
    ul.append(el("li", { class: "chip-more-item" }, more));
  }
  return ul;
}

function choiceCard(quiz, k, st) {
  const sum = quiz.part_summary?.[k] || { questions: quiz.questions.filter((q) => q.part === k).length, points: 0, minutes: 0 };
  const stat = (value, label) => el("div", { class: "pc-stat" }, el("strong", {}, value), el("span", {}, label));
  // Dernier : la maîtrise de la dernière tentative (points en attente hors dénominateur, comme le tableau de bord).
  const score = (label, m, what) => el("div", {}, el("dt", {}, label),
    el("dd", {}, m ? pctNode(m, what) : el("span", { class: "pct" }, "—")));
  return el("article", { class: `card part-choice part-${k}` },
    el("div", { class: "pc-top" },
      el("span", { class: "pc-num" }, `Partie ${PART_NUM[k]} sur 2`),
      el("span", { class: `badge st-${st.status}` }, st.label)),
    el("h2", {}, CQ.PART_LABEL[k]),
    el("p", { class: "pc-tagline" }, PART_TAGLINE[k]),
    el("div", { class: "pc-stats" },
      stat(sum.questions, sum.questions > 1 ? "questions" : "question"),
      stat(fmt(sum.points), Math.abs(sum.points) >= 2 ? "pts" : "pt"),
      stat(`≈ ${sum.minutes}`, "min")),
    el("dl", { class: "pc-scores" },
      score("Dernier", st.lastM, "dernier score sur les points notés"),
      score("Meilleur", st.bestM, "meilleur score sur les points notés"),
      el("div", {}, el("dt", {}, "Tentatives"), el("dd", { class: "pc-count" }, st.tries || "—"))),
    st.lastM && st.lastM.pending > 0
      ? el("p", { class: "small muted pc-pending" }, `La dernière tentative a encore ${ptsLabel(st.lastM.pending)} à corriger : `,
        st.lastAttempt ? el("a", { href: `/a/${aid(st.lastAttempt.attempt_id)}` }, "coche le barème") : "coche le barème",
        " pour que ce score porte sur toute la partie.")
      : null,
    el("div", { class: "pc-actions" },
      sum.questions
        ? el("a", { class: `btn primary part-${k}`, href: partUrl(quiz.id, k) }, st.cta)
        : el("span", { class: "muted small" }, "Aucune question dans cette partie."),
      st.lastAttempt ? el("a", { class: "small", href: `/a/${aid(st.lastAttempt.attempt_id)}` }, "Voir la dernière correction") : null));
}

// ------------------------------------------------------------------ passage d'une partie ou du quiz complet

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

async function viewTake(app, id, part) {   // part : "core" | "deep" | "all"
  const quiz = await api("GET", `/api/quizzes/${encodeURIComponent(id)}`);
  const L = ql(quiz);
  const scope = part === "all" ? PARTS : [part];
  const questions = quiz.questions.filter((q) => scope.includes(q.part));
  const sums = quiz.part_summary || {};
  const minutes = part === "all" ? quiz.estimated_minutes : sums[part]?.minutes ?? 0;
  const points = part === "all" ? quiz.max_points : sums[part]?.points ?? 0;
  const label = part === "all" ? "Quiz complet" : CQ.PART_LABEL[part];
  const key = draftKey(quiz.id, quiz.revision, part);
  let draft = loadDraft(quiz.id, quiz.revision, part);
  if (!draftStarted(draft)) draft = { started_at: new Date().toISOString(), answers: {}, hints: {} };  // chrono : dès la première réponse enregistrée
  draft.hints = draft.hints && typeof draft.hints === "object" ? draft.hints : {};
  const persist = () => store.set(key, draft);
  let saveT = null;                                    // remis à null dès que l'écriture est faite
  const flush = () => { if (saveT === null) return; clearTimeout(saveT); saveT = null; persist(); };
  const stopSaving = () => { clearTimeout(saveT); saveT = null; window.onpagehide = null; };  // avant d'effacer le brouillon
  const save = () => { clearTimeout(saveT); saveT = setTimeout(() => { saveT = null; persist(); }, 250); updateProgress(); };
  const setAns = (qid, patch) => {
    draft.answers[qid] = { ...(draft.answers[qid] || {}), ...patch };
    save();
  };
  window.onpagehide = flush;

  document.title = `${label} — ${quiz.title}`;
  $("#crumb").textContent = `${crumbBase(quiz)} › ${partName(part)}`;

  const timer = $("#timer");
  timer.hidden = false;
  const tick = () => {
    const s = Math.max(0, Math.floor((Date.now() - new Date(draft.started_at)) / 1000));
    timer.textContent = `⏱ ${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")} / ≈ ${minutes} min`;
  };
  tick();
  clearInterval(viewTake._iv);
  viewTake._iv = setInterval(tick, 1000);

  const reset = el("div", { class: "save-row" },
    el("span", { class: "small muted" }, "Tes réponses sont enregistrées automatiquement dans ce navigateur jusqu'à la validation."),
    el("button", {
      class: "btn ghost small", type: "button", onclick: () => {
        const what = part === "all" ? "de ce brouillon" : `de la partie ${label}`;
        // stopSaving() d'abord : sinon l'enregistrement différé (ou onpagehide) réécrit le brouillon après store.del
        if (confirm(`Effacer toutes les réponses ${what} et remettre le chrono à zéro ?`)) { stopSaving(); store.del(key); location.reload(); }
      },
    }, "Recommencer à zéro"));

  const tabs = el("nav", { class: "part-tabs", "aria-label": "Parties du quiz" },
    ...[...PARTS, "all"].map((k) => el("a", {
      class: `tab part-${k}${k !== part && draftStarted(loadDraft(quiz.id, quiz.revision, k)) ? " has-draft" : ""}`,
      href: partUrl(quiz.id, k), "aria-current": k === part ? "page" : null,
      title: k !== part && draftStarted(loadDraft(quiz.id, quiz.revision, k)) ? "brouillon en cours" : null,
    }, partName(k))));
  const nodes = [el("div", { class: "take-nav" }, el("a", { class: "back", href: quizUrl(quiz.id) }, "← Choix de la partie"), tabs)];

  if (part === "all") {
    nodes.push(el("div", { class: "card intro part-all" },
      el("div", { class: "pban-top" }, partPill("all", "Quiz complet · 2 parties"),
        el("span", { class: "pban-context" }, [quiz.course?.name, quiz.course?.semester].filter(Boolean).join(" · "))),
      el("h1", {}, quiz.title),
      el("div", { class: "meta" }, `${nQuestions(questions.length)} · ${ptsLabel(points)} · ≈ ${minutes} min`),
      el("ol", { class: "intro-parts" }, PARTS.map((k) => el("li", {},
        el("a", { class: `part-pill part-${k}`, href: `#partie-${CQ.PART_SLUG[k]}` }, `Partie ${PART_NUM[k]} · ${CQ.PART_LABEL[k]}`),
        el("span", { class: "small muted" }, ` ${nQuestions(sums[k]?.questions ?? 0)} · ${ptsLabel(sums[k]?.points ?? 0)} · ≈ ${sums[k]?.minutes ?? 0} min`)))),
      reset));
  }

  const hooked = [];
  const cards = new Map();
  for (const k of scope) {
    const qs = questions.filter((q) => q.part === k);
    const sum = sums[k] || { questions: qs.length, points: 0, minutes: 0 };
    const meta = `${nQuestions(sum.questions)} · ${ptsLabel(sum.points)} · ≈ ${sum.minutes} min`;
    const banner = part === "all"
      ? partBanner(quiz, k, { tag: "h2", meta })
      : partBanner(quiz, k, { tag: "h1", context: quiz.title, meta, foot: reset });
    nodes.push(el("section", { class: `part part-${k}`, id: `partie-${CQ.PART_SLUG[k]}` },
      banner,
      qs.length ? null : el("p", { class: "card muted" }, "Aucune question dans cette partie."),
      ...qs.map((q) => {
        const card = questionInput(q, draft.answers[q.id] || {}, setAns, L, draft.hints[q.id] || 0);
        cards.set(q.id, card);
        hooked.push({ card, q, quiz, part: part === "all" ? null : part });
        return card;
      })));
  }
  if (part === "all") {
    nodes.push(el("p", { class: "end-note small muted" }, "Fin du quiz complet : valide en bas de page."));
  } else {
    const other = part === "core" ? "deep" : "core";
    nodes.push(el("p", { class: "end-note small muted" }, `Fin de la partie ${label}. Après validation, tu pourras passer la partie `,
      el("a", { href: partUrl(quiz.id, other) }, CQ.PART_LABEL[other]), " séparément."));
  }
  app.replaceChildren(...nodes);

  takeState = {
    quiz, part, draft, questions, persist,
    showHint(qid, n) {
      const badge = cards.get(qid)?.querySelector(".hint-count");
      if (badge) { badge.textContent = `💡 ×${n}`; badge.hidden = false; }
    },
  };
  for (const payload of hooked) CQ.emit("take:card", payload);
  if (window.katex === undefined) toast("KaTeX non chargé : les formules s'affichent en TeX brut.", true);

  const bar = $("#bar");
  const progress = el("span", { class: "progress" });
  const submitLabel = part === "all" ? "Valider le quiz complet" : `Valider la partie ${label}`;
  const submit = el("button", { class: "btn primary", type: "button", onclick: doSubmit, disabled: !questions.length }, submitLabel);
  bar.className = `bar part-${part}`;
  bar.replaceChildren(partPill(part, partName(part)), progress, submit);
  bar.hidden = false;
  function updateProgress() {
    const n = questions.filter((q) => isAnswered(q, draft.answers[q.id])).length;
    progress.textContent = `${n} / ${questions.length} répondue${n > 1 ? "s" : ""}`;
  }
  updateProgress();

  async function doSubmit() {
    clearTimeout(saveT);
    saveT = null;
    persist();
    const missing = questions.filter((q) => !isAnswered(q, draft.answers[q.id])).map((q) => q.id);
    const where = part === "all" ? "" : ` dans la partie ${label}`;
    const msg = missing.length
      ? `${missing.length} question(s) sans réponse${where} (${missing.join(", ")}). Valider quand même ? Elles compteront 0.`
      : `${part === "all" ? "Valider le quiz complet" : `Valider la partie ${label}`} ? Tu ne pourras plus modifier tes réponses.`;
    if (!confirm(msg)) return;
    submit.disabled = true;
    submit.textContent = "Envoi…";
    const ids = new Set(questions.map((q) => q.id));
    const answers = Object.fromEntries(Object.entries(draft.answers).filter(([qid]) => ids.has(qid)));
    const hints = Object.fromEntries(Object.entries(draft.hints || {}).filter(([qid, n]) => ids.has(qid) && Number.isInteger(n) && n > 0));
    try {
      const res = await api("POST", `/api/quizzes/${encodeURIComponent(quiz.id)}/attempts`,
        { started_at: draft.started_at, quiz_revision: quiz.revision, answers, parts: scope, hints });
      stopSaving();
      store.del(key);
      clearInterval(viewTake._iv);
      takeState = null;
      location.href = `/a/${aid(res.attempt_id)}`;
    } catch (err) {
      submit.disabled = false;
      submit.textContent = "Réessayer l'envoi";
      toast(`Échec de l'envoi : ${err.message}. Le brouillon est conservé.`, true);
    }
  }
}

function questionHead(q, extra = null) {
  return el("div", { class: "q-head" }, el("span", { class: "qid" }, q.id),
    el("span", { class: "q-side" }, extra, el("span", { class: "pts" }, ptsLabel(q.points))));
}

function questionInput(q, a, setAns, L, hints = 0) {
  const card = el("article", { class: `card question part-${q.part} type-${q.type}`, id: q.id },
    questionHead(q, el("span", { class: "hint-count", hidden: !hints, title: "indices demandés" }, hints ? `💡 ×${hints}` : "")));
  if (q.context) card.append(mdEl(q.context, "md context"));
  card.append(mdEl(q.prompt, "md prompt"));
  const name = `q-${q.id}`;
  if (q.type === "single" || q.type === "multi") {
    card.append(el("div", { class: "hint" }, q.type === "multi" ? L.all : L.one));
    const list = el("div", { class: "options" });
    for (const o of q.options) {
      const input = el("input", {
        type: q.type === "single" ? "radio" : "checkbox", name, value: o.id,
        checked: q.type === "single" ? a.choice === o.id : (a.choices || []).includes(o.id),
        onchange: () => {
          if (q.type === "single") setAns(q.id, { choice: o.id });
          else setAns(q.id, { choices: [...list.querySelectorAll("input:checked")].map((x) => x.value) });
        },
      });
      list.append(el("label", { class: "option" }, input, el("span", { class: "oid" }, `${o.id})`), el("span", { class: "md otext", html: mdInline(o.text) })));
    }
    card.append(list);
  } else if (q.type === "tf") {
    const list = el("div", { class: "options tf" });
    for (const [val, label] of [[true, L.t], [false, L.f]]) {
      list.append(el("label", { class: "option" },
        el("input", { type: "radio", name, checked: a.value === val, onchange: () => setAns(q.id, { value: val }) }),
        el("span", {}, label)));
    }
    card.append(list);
    if (q.justify) {
      const t = el("textarea", { placeholder: L.justify, value: a.text || "", oninput: () => setAns(q.id, { text: t.value }) });
      autosize(t);
      card.append(t, wordCounter(t, q.max_words, L));
    }
  } else if (q.type === "numeric") {
    const inp = el("input", { type: "text", inputmode: "decimal", class: "numeric", placeholder: L.num, value: a.raw || "",
      oninput: () => setAns(q.id, { raw: inp.value }) });
    card.append(el("div", { class: "numeric-row" }, inp, q.unit ? el("span", { class: "unit" }, q.unit) : null));
  } else if (q.type === "open") {
    const t = el("textarea", { placeholder: L.answer, value: a.text || "", oninput: () => setAns(q.id, { text: t.value }) });
    autosize(t);
    card.append(t, wordCounter(t, q.max_words, L));
  }
  return card;
}

// ------------------------------------------------------------------ résultats & auto-correction

function scoreClass(score, max) {
  if (!max) return "";
  const r = score / max;
  return r >= 0.8 ? "good" : r >= 0.5 ? "mid" : "bad";
}

async function viewResults(app, attemptId) {
  const data = await api("GET", `/api/attempts/${aid(attemptId)}`);
  renderResults(app, data);
}

function renderResults(app, data) {
  const { attempt, quiz } = data;
  const L = ql(quiz);
  const t = attempt.totals;
  const conceptLabel = Object.fromEntries((quiz.concepts || []).map((c) => [c.id, c.label]));
  // périmètre de la tentative : attempt.parts (absent sur les anciennes tentatives = les deux parties)
  const scope = PARTS.filter((k) => attemptParts(attempt).includes(k));
  const single = scope.length === 1 ? scope[0] : null;
  const questions = quiz.questions.filter((q) => scope.includes(q.part));
  document.title = `Résultats${single ? ` ${CQ.PART_LABEL[single]}` : ""} — ${quiz.title}`;
  $("#crumb").textContent = `${crumbBase(quiz)} › ${single ? CQ.PART_LABEL[single] : "Complet"} › Résultats`;

  const selfState = {};
  let dirty = false;

  const cmd = `corrige mon quiz ${attempt.attempt_id}`;
  const other = single === "core" ? "deep" : single === "deep" ? "core" : null;
  // une partie seule : pousser vers l'autre partie ; quiz complet : proposer aussi de refaire une seule partie
  const next = single
    ? [el("a", { class: `btn primary part-${other}`, href: partUrl(quiz.id, other) }, `Passer la partie ${CQ.PART_LABEL[other]} →`),
       el("a", { class: `btn ghost part-${single}`, href: partUrl(quiz.id, single) }, `Repasser ${CQ.PART_LABEL[single]}`)]
    : [el("a", { class: "btn ghost", href: partUrl(quiz.id, "all") }, "Repasser tout le quiz"),
       el("span", { class: "next-sep small muted" }, "ou une partie seule :"),
       ...PARTS.map((k) => el("a", { class: `btn ghost part-${k}`, href: partUrl(quiz.id, k) }, `Repasser ${CQ.PART_LABEL[k]}`))];
  const byPart = t.by_part || {};
  const mt = mastery({ score: t.score, max: t.max, pending: t.pending_points });   // score de la tentative sur les points notés
  const nodes = [
    el("div", { class: `card banner part-${single || "all"}` },
      el("div", { class: "banner-parts" },
        ...scope.map((k) => partPill(k, `Partie ${PART_NUM[k]} · ${CQ.PART_LABEL[k]}`)),
        single ? null : el("span", { class: "small muted" }, "quiz complet")),
      el("div", { class: "banner-main" },
        el("div", {},
          el("h1", {}, quiz.title),
          el("div", { class: "meta" }, `Tentative du ${dateFr(attempt.submitted_at)} · durée ${duration(attempt.duration_s)} · `,
            el("span", { class: `badge st-${attempt.status}` }, STATUS[attempt.status] || attempt.status))),
        el("div", { class: `big-score ${mTone(mt)}`, title: "score sur les points notés (les points en attente d'auto-correction n'y comptent pas)" },
          el("div", { class: "bs-pct" }, mText(mt)),
          ungraded(mt)
            ? el("div", { class: "small", title: "rien n'est encore noté" }, `${ptsLabel(mt.pending)} en attente`)
            : el("div", { class: "small" }, `${fmt(mt.score)} / ${ptsLabel(mt.graded)}${mt.pending ? " notés" : ""}`,
              mt.pending ? el("div", {}, pendMark(mt)) : null))),
      scope.length > 1 ? el("div", { class: "parts-scores" }, ...scope.filter((k) => byPart[k]).map((k) => {
        const m = mastery(byPart[k]);
        return el("div", { class: `part-score part-${k}` },
          el("div", { class: "part-label" },
            el("a", { class: `part-pill part-${k}`, href: `#partie-${CQ.PART_SLUG[k]}`, title: `aller aux questions ${CQ.PART_LABEL[k]}` }, CQ.PART_LABEL[k]),
            m.graded > 0 ? el("span", { class: "muted" }, ` ${fmt(m.score)}/${fmt(m.graded)} pt · `) : " ",
            pctNode(m, `${CQ.PART_LABEL[k]} : score sur les points notés`)),
          el("div", { class: "meter" }, el("div", { class: `fill ${mTone(m)}`, style: `width:${m.percent === null ? 0 : m.percent}%` })));
      })) : null,
      t.pending_points
        ? el("p", { class: "notice pending" }, `${ptsLabel(t.pending_points)} à corriger : coche les critères du barème des questions ouvertes, puis « Enregistrer ». `
          + "Tant qu'ils ne sont pas notés, ils ne comptent pas dans les pourcentages.")
        : null,
      data.quiz_changed ? el("p", { class: "notice warn" }, `Le quiz a été modifié depuis cette tentative${
        attempt.quiz_revision === quiz.revision ? "" : ` (rév. ${attempt.quiz_revision} → ${quiz.revision})`}. Les notes affichées suivent la version actuelle.`) : null,
      data.note_status === "changed" ? el("p", { class: "notice warn" }, "La note du cours a été modifiée depuis la création du quiz.") : null,
      el("div", { class: "next-steps" }, ...next),
      el("div", { class: "actions" },
        el("button", { class: "btn ghost small", type: "button", onclick: () => copy(cmd) }, "Copier la demande de correction pour Claude"),
        el("code", { class: "cmd" }, cmd))),
  ];
  const summary = el("div", { class: "results-summary" });   // rempli par les modules (hook results:summary)
  nodes.push(summary);

  const rv = attempt.claude_review;
  if (rv) {
    const cal = t.calibration || {};
    nodes.push(el("div", { class: "card review" },
      el("h2", {}, "Retour de Claude"),
      mdEl(rv.summary),
      rv.strengths?.length ? el("div", {}, el("h3", {}, "Points forts"), el("ul", {}, rv.strengths.map((s) => el("li", { html: mdInline(s) })))) : null,
      rv.weak_concepts?.length ? el("div", {}, el("h3", {}, "À retravailler"), el("ul", {}, rv.weak_concepts.map((w) =>
        el("li", {}, el("strong", {}, conceptLabel[w.concept] || w.concept), " — ", el("span", { html: mdInline(w.why || "") }),
          w.reread ? el("div", { class: "small muted" }, `À relire : ${[].concat(w.reread.heading || []).join(" ; ")}${w.reread.pages ? ` (${w.reread.pages})` : ""}`) : null)))) : null,
      rv.next_steps?.length ? el("div", {}, el("h3", {}, "Prochaines étapes"), el("ul", {}, rv.next_steps.map((s) => el("li", { html: mdInline(s) })))) : null,
      cal.questions ? el("p", { class: "small muted" }, `Calibration sur ${cal.questions} question(s) ouvertes : ton auto-correction ${fmt(cal.self)} pt, Claude ${fmt(cal.claude)} pt (sur ${fmt(cal.max)}).`) : null));
  }

  if (t.by_concept && Object.keys(t.by_concept).length) {
    // classement du plus faible au plus fort, sur les points notés ; les concepts entièrement en attente en dernier
    const rows = Object.entries(t.by_concept).map(([cid, v]) => [cid, mastery(v)])
      .sort((a, b) => (a[1].percent ?? 1e9) - (b[1].percent ?? 1e9));
    nodes.push(el("details", { class: "card concepts" },
      el("summary", {}, "Score par concept"),
      el("div", { class: "table-wrap" }, el("table", {}, el("tbody", {}, rows.map(([cid, m]) => el("tr", {},
        el("td", {}, conceptLabel[cid] || cid),
        el("td", { class: "num" }, m.graded > 0 ? `${fmt(m.score)}/${fmt(m.graded)} pt` : null, " ", pctNode(m, "score sur les points notés")),
        el("td", { class: "meter-cell" }, el("div", { class: "meter" },
          el("div", { class: `fill ${mTone(m)}`, style: `width:${m.percent === null ? 0 : m.percent}%` }))))))))));
  }

  const hooked = [];
  const hints = attempt.hints && typeof attempt.hints === "object" ? attempt.hints : {};
  /* Thématique de la question (une seule par question, cf. schema.md) : sans elle, l'élève qui rate B3 doit
     deviner lequel des blocs « Maîtrise par thématique » la contient pour savoir quoi réviser. */
  const themeLabel = Object.fromEntries((quiz.themes || []).map((th) => [th.id, th.label]));
  const dashRoot = dashboardUrl(quiz.course || {});
  const themeChip = (q) => {
    if (!q.theme) return null;
    const label = themeLabel[q.theme] || q.theme;
    const attrs = { class: "chip theme-chip", title: `Thématique : ${label}${dashRoot ? " — voir au tableau de bord" : ""}` };
    return dashRoot
      ? el("a", { ...attrs, href: `${dashRoot}/${encodeURIComponent(q.theme)}` }, label)
      : el("span", attrs, label);
  };
  for (const k of scope) {
    const qs = questions.filter((q) => q.part === k);
    const p = byPart[k];
    const pm = p ? mastery(p) : null;
    const meta = pm
      ? el("span", { class: "pban-score" }, pctNode(pm, `${CQ.PART_LABEL[k]} : score sur les points notés`),
        pm.graded > 0 ? ` · ${fmt(pm.score)} / ${ptsLabel(pm.graded)}${pm.pending ? " notés" : ""}` : "", ` · ${nQuestions(qs.length)}`)
      : nQuestions(qs.length);
    nodes.push(el("section", { class: `part part-${k}`, id: `partie-${CQ.PART_SLUG[k]}` },
      partBanner(quiz, k, { tag: "h2", meta, instructions: false }),
      ...qs.map((q) => {
        const card = resultCard(q, attempt, L, selfState, () => { dirty = true; saveBtn.disabled = false; saveBtn.textContent = "Enregistrer mon auto-correction"; },
          hints[q.id], themeChip(q));
        hooked.push({ card, q, attempt, quiz });
        return card;
      })));
  }
  app.replaceChildren(...nodes);
  CQ.emit("results:summary", { container: summary, attempt, quiz });
  for (const payload of hooked) CQ.emit("results:card", payload);

  const bar = $("#bar");
  const rubricQs = questions.filter((q) => rubricOf(q).length);
  const saveBtn = el("button", { class: "btn primary", type: "button", disabled: true, onclick: saveSelf }, "Auto-correction enregistrée");
  if (rubricQs.length) {
    bar.className = `bar part-${single || "all"}`;
    // questions dont le barème reste à cocher (état enregistré) ; « questions » disparaît en mobile (style.css)
    const left = rubricQs.filter((q) => (attempt.grading[q.id]?.result?.pending || 0) > 0).length;
    bar.replaceChildren(...[
      single ? partPill(single) : null,
      el("span", { class: "progress", title: `${rubricQs.length} question${rubricQs.length > 1 ? "s" : ""} à barème dans cette tentative` },
        left ? [`${left} `, el("span", { class: "long" }, left > 1 ? "questions " : "question "), "à corriger"] : "barème coché partout"),
      saveBtn,
    ].filter(Boolean));
    bar.hidden = false;
    const anyUngraded = rubricQs.some((q) => (attempt.grading[q.id]?.result?.pending || 0) > 0);
    if (anyUngraded) { saveBtn.disabled = false; saveBtn.textContent = "Enregistrer mon auto-correction"; }
  }

  async function saveSelf() {
    const grades = {};
    for (const q of rubricQs) {
      const a = attempt.answers[q.id];
      const has = a && String(a.text || "").trim();
      if (selfState[q.id] && (has || attempt.grading[q.id]?.self)) grades[q.id] = { criteria: [...selfState[q.id]] };
    }
    saveBtn.disabled = true;
    try {
      const res = await api("PATCH", `/api/attempts/${aid(attempt.attempt_id)}/self`, { grades });
      window.onbeforeunload = null;
      renderResults(app, { ...data, attempt: res.attempt });
      toast("Auto-correction enregistrée.");
    } catch (err) {
      saveBtn.disabled = false;
      toast(`Échec de l'enregistrement : ${err.message}`, true);
    }
  }
  window.onbeforeunload = () => (dirty ? "Auto-correction non enregistrée." : undefined);
}

function rubricOf(q) {
  if (q.type === "open") return q.answer?.rubric || [];
  if (q.type === "tf") return q.answer?.justify?.rubric || [];
  return [];
}

async function copy(text) {
  try { await navigator.clipboard.writeText(text); toast("Copié."); } catch (_) { prompt("Copier :", text); }
}

function resultCard(q, attempt, L, selfState, onDirty, hints = 0, theme = null) {
  const a = attempt.answers[q.id] || {};
  const g = attempt.grading[q.id] || {};
  const res = g.result || { score: 0, max: q.points, pending: 0 };
  const ans = q.answer || {};
  const claude = g.claude || {};
  const pendingTxt = res.pending ? ` · ${ptsLabel(res.pending)} à corriger` : "";
  const card = el("article", { class: `card question result part-${q.part} ${res.pending ? "pending" : scoreClass(res.score, res.max)}`, id: q.id },
    el("div", { class: "q-head" }, el("span", { class: "qid" }, q.id),
      el("span", { class: "q-side" },
        Number.isInteger(hints) && hints > 0 ? el("span", { class: "hint-count", title: "indices demandés pendant le quiz" }, `💡 indice ×${hints}`) : null,
        el("span", { class: `score-badge ${res.pending ? "pending" : scoreClass(res.score, res.max)}` }, `${fmt(res.score)} / ${ptsLabel(res.max)}${pendingTxt}`))));
  if (q.context) card.append(mdEl(q.context, "md context"));
  card.append(mdEl(q.prompt, "md prompt"));

  if (q.type === "single" || q.type === "multi") {
    const correct = new Set(q.type === "single" ? [ans.correct] : ans.correct);
    const chosen = new Set(q.type === "single" ? (a.choice ? [a.choice] : []) : a.choices || []);
    const fb = q.option_feedback || {};
    const list = el("div", { class: "options readonly" });
    for (const o of q.options) {
      const isC = correct.has(o.id), isX = chosen.has(o.id);
      const cls = isC && isX ? "right" : isX ? "wrong" : isC ? "missed" : "";
      const mark = isC && isX ? "✓" : isX ? "✗" : isC ? "✓" : "";
      list.append(el("div", { class: `option ${cls}` }, el("span", { class: "mark" }, mark), el("span", { class: "oid" }, `${o.id})`),
        el("div", { class: "otext" }, el("div", { class: "md", html: md(o.text) }),
          isX && !isC && fb[o.id] ? el("div", { class: "why md", html: md(fb[o.id]) }) : null)));
    }
    card.append(list);
    if (!chosen.size) card.append(el("p", { class: "notice" }, "Sans réponse."));
    const others = Object.entries(fb).filter(([k]) => !chosen.has(k));
    if (others.length) {
      card.append(el("details", { class: "distractors" }, el("summary", {}, "Pourquoi les autres options sont fausses"),
        el("ul", {}, others.map(([k, v]) => el("li", {}, el("strong", {}, `${k}) `), el("span", { html: mdInline(v) }))))));
    }
  } else if (q.type === "tf") {
    const ok = typeof a.value === "boolean" && a.value === ans.value;
    card.append(el("p", { class: `verdict ${typeof a.value !== "boolean" ? "" : ok ? "right" : "wrong"}` },
      `Ton verdict : ${typeof a.value === "boolean" ? (a.value ? L.t : L.f) : "—"} · attendu : ${ans.value ? L.t : L.f}`));
  } else if (q.type === "numeric") {
    const ok = g.auto?.correct;
    const tol = ans.tolerance ? ` ± ${fmt(ans.tolerance)}${ans.relative ? " × |valeur|" : ""}` : "";
    card.append(el("p", { class: `verdict ${a.raw ? (ok ? "right" : "wrong") : ""}` },
      `Ta réponse : ${a.raw || "—"} · attendu : ${fmt(ans.value)}${tol}${ans.unit ? " " + ans.unit : ""}`));
  }

  const rubric = rubricOf(q);
  if (rubric.length) {
    const holder = q.type === "tf" ? ans.justify : ans;
    const text = String(a.text || "").trim();
    card.append(el("div", { class: "compare" },
      el("div", { class: "col" }, el("h4", {}, q.type === "tf" ? "Ta justification" : "Ta réponse"),
        text ? el("div", { class: "user-text" }, a.text) : el("p", { class: "muted" }, "Sans réponse (0 pt).")),
      el("div", { class: "col" }, el("h4", {}, "Réponse modèle"), mdEl(holder.model_answer))));
    const capped = res.rubric_by === "cap";
    if (capped) card.append(el("p", { class: "notice" }, "Verdict faux : la justification ne rapporte pas de points."));
    const selfCrit = new Set(g.self?.criteria || []);
    selfState[q.id] = new Set(selfCrit);
    const claudeCrit = Array.isArray(claude.criteria) ? new Set(claude.criteria) : null;
    const box = el("div", { class: "rubric" }, el("h4", {}, "Barème — coche ce que ta réponse contient vraiment"));
    for (const r of rubric) {
      const cb = el("input", { type: "checkbox", checked: selfCrit.has(r.id), disabled: !text || capped,
        onchange: () => { cb.checked ? selfState[q.id].add(r.id) : selfState[q.id].delete(r.id); onDirty(); } });
      box.append(el("label", { class: "criterion" }, cb,
        el("span", { class: "crit-text md", html: mdInline(r.criterion) }),
        el("span", { class: "crit-pts" }, `${fmt(r.points)} pt`),
        claudeCrit ? el("span", { class: `badge ${claudeCrit.has(r.id) ? "good" : "bad"}` }, claudeCrit.has(r.id) ? "Claude ✓" : "Claude ✗") : null));
    }
    if (text && !capped && !g.self) box.append(el("p", { class: "small muted" }, "Pas encore auto-corrigé : laisse tout décoché si aucun critère n'est rempli, puis enregistre."));
    card.append(box);
  }

  card.append(el("div", { class: "explanation" }, el("h4", {}, "Correction"), mdEl(q.explanation)));
  if (claude.feedback || claude.override_auto) {
    card.append(el("div", { class: "claude-feedback" }, el("h4", {}, "Claude"),
      claude.feedback ? mdEl(claude.feedback) : null,
      claude.override_auto ? el("p", { class: "small" }, `Note automatique corrigée à ${fmt(claude.override_auto.score)} pt : ${claude.override_auto.reason}`) : null));
  }
  // pied de carte : thématique de la question (lien vers sa page du tableau de bord) à côté de « À relire »
  const ref = q.source_ref || {};
  const heads = [].concat(ref.heading || []);
  if (heads.length || theme) {
    card.append(el("p", { class: "source small muted" },
      theme ? el("span", { class: "src-item" }, "Thématique : ", theme) : null,
      heads.length ? el("span", { class: "src-item" }, `À relire : ${heads.join(" ; ")}${ref.pages ? ` (${ref.pages})` : ""}`) : null));
  }
  return card;
}

// ------------------------------------------------------------------ démarrage

if (typeof window !== "undefined" && typeof document !== "undefined") {
  window.addEventListener("DOMContentLoaded", route);
  window.addEventListener("hashchange", jumpToHash);   // ancres d'une même page (#partie-concept, #A15…)
}
if (typeof module !== "undefined") {
  module.exports = { md, words, esc, CQ, partState, draftKey, migrateDraft, loadDraft, draftStarted, dashboardUrl, hintTarget, recordHint };
}

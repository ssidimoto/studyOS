"use strict";
/* course-quiz — navigator.js : petite vue de navigation des questions, à droite de la page d'un quiz et de sa
   correction (demande 8). Une pastille numérotée par question dans aside#qnav (posé vide par app.js, voir
   schema.md « Navigateur de questions ») :
     - pendant le quiz (take:update) : répondue (pleine, couleur de la partie) / pas encore répondue (contour),
       question actuellement visible (anneau), indice utilisé (💡), compteur « 7 / 20 answered », lien
       « Jump to first unanswered » ;
     - pendant la correction (results:update) : vert (points pleins), ambre (partiel), rouge (0, sans réponse comprise :
       une question sans réponse compte comme fausse), violet (en attente de la correction de Claude), mise à jour en
       direct à chaque note qui arrive ; pas de score en en-tête (déjà en grand dans la page) ; puis « To review » : les
       questions OUVERTES déjà corrigées sans la note maximale, avec l'endroit du cours à relire (source_ref) ; si
       CQ.slides.open existe (slides.js), un clic y ouvre les slides, sinon il défile jusqu'à la question.
   La question « courante » (anneau, aria-current) suit une ligne de lecture à ~35 % de la hauteur de la fenêtre.
   N'écoute que take:update, results:update, hint:used et page ; aucun écouteur ne survit à la page (démontage au
   changement de aside#qnav). Les fonctions pures (navState…) sont exportées pour les tests node.
   Tout est dans une IIFE : app.js et chat.js déclarent des `const` globales (el, fmt, tone…) que ce script ne doit
   ni redéclarer ni écraser. Style : navigator.css. */

(() => {

// ------------------------------------------------------------------ fonctions pures

const GLYPH = { answered: "✓", todo: "○", full: "✓", partial: "½", zero: "✗", pending: "…" };
const TONE_WORD = { full: "full", partial: "partial", zero: "missed" };      // légende : « pending » n'y figure pas (la pastille violette « … » suffit)
const LEGEND_ORDER = ["full", "partial", "zero"];
const SEP = " › ";

const num = (x) => { const n = Number(x); return Number.isFinite(n) ? n : 0; };
const fmt = (x) => String(Math.round(num(x) * 100) / 100);            // même arrondi que fmt d'app.js
const pts = (x) => `${fmt(x)} ${Number(x) === 1 ? "pt" : "pts"}`;
const jobActive = (job) => !!job && (job.state === "queued" || job.state === "running");

/** Copie de isAnswered d'app.js (parité vérifiée par un test) : la question a-t-elle une réponse dans `a` ? */
function answeredIn(q, a) {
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

/** Raccourcit `s` à `max` caractères, sur une limite de mot si possible, avec « … ». */
function ellipsize(s, max) {
  if (s.length <= max) return s;
  const cut = s.slice(0, Math.max(1, max - 1));
  const sp = cut.lastIndexOf(" ");
  return `${(sp > max * 0.5 ? cut.slice(0, sp) : cut).replace(/[\s,;:–-]+$/, "")}…`;
}

/** Titre de section raccourci à `max` caractères en gardant la feuille visible : « Parent › Titre » devient
 *  « Parent tronqué… › Titre » (ou « … › Titre » si le parent n'a plus de place). */
function shortHeading(h, max = 50) {
  const s = String(h || "").trim();
  if (s.length <= max) return s;
  const parts = s.split(SEP);
  if (parts.length < 2) return ellipsize(s, max);
  const leaf = parts[parts.length - 1];
  const parent = parts.slice(0, -1).join(SEP);
  const room = max - leaf.length - SEP.length;
  if (room >= 16) return `${ellipsize(parent, room)}${SEP}${leaf}`;
  return ellipsize(`…${SEP}${leaf}`, max);
}

/** Texte brut d'un titre (le TeX `$\sigma$` devient « σ ») : CQ.h.plainTeX d'app.js quand la page est là, sinon tel quel (tests node).
 *  La liste « To review » raccourcit les titres : une coupure au milieu d'un `$…$` laisserait du TeX cassé. */
const plain = (s) => {
  const f = typeof window !== "undefined" && window.CQ && window.CQ.h && window.CQ.h.plainTeX;
  return typeof f === "function" ? f(s) : s;
};

/** Où relire : {headings, pages, text, short} d'un source_ref ({heading: str | [str], pages}), ou null.
 *  Titres normalisés (⁄ → /, « > » → « › ») ; `pages` repris tel quel (« p10–11 », « intro p12–16 », « p4, p6 »). */
function sourceOf(ref) {
  if (!ref || typeof ref !== "object") return null;
  const raw = ref.heading === undefined || ref.heading === null ? [] : [].concat(ref.heading);
  const headings = raw.map(plain).map((h) => String(h).replace(/\u2044/g, "/").replace(/\s+>\s+/g, SEP).replace(/\s+/g, " ").trim()).filter(Boolean);
  const pages = ref.pages === undefined || ref.pages === null ? "" : String(ref.pages).replace(/\s+/g, " ").trim();
  if (!headings.length && !pages) return null;
  const where = headings.join("; ");
  return {
    headings, pages,
    text: pages ? (where ? `${where} (${pages})` : pages) : where,
    short: headings.length ? shortHeading(headings[0]) + (headings.length > 1 ? ` +${headings.length - 1}` : "") : "",
  };
}

/** Pastilles {id, n, part, tone, glyph, label, source, …} d'une liste de questions.
 *  mode "take"    : data = {answered: Set<qid>, draft: {answers, hints}} ; tone "answered" | "todo".
 *  mode "results" : data = {attempt, job} ; tone "full" (points pleins) | "partial" (0 < score < max) | "zero" (0 pt ;
 *                   une question SANS réponse en fait partie : elle compte comme fausse, `answered: false` et le libellé
 *                   « no answer » gardent la distinction pour les lecteurs d'écran) |
 *                   "pending" (une note de Claude manque : prioritaire, comme la carte).
 *  data.isAnswered (facultatif) remplace la copie locale de isAnswered. `n` = rang dans la partie (1, 2, …). `type` = celui de la question. */
function navState(mode, questions, data = {}) {
  data = data || {};                                         // null / undefined : charge utile malformée, jamais d'exception
  const results = mode === "results";
  const isAns = typeof data.isAnswered === "function" ? data.isAnswered : answeredIn;
  const attempt = data.attempt || {};
  const hintMap = (results ? attempt.hints : data.draft && data.draft.hints) || {};
  const done = data.answered instanceof Set ? data.answered : Array.isArray(data.answered) ? new Set(data.answered) : null;
  const active = jobActive(data.job);
  const ranks = new Map();
  return (Array.isArray(questions) ? questions : []).filter((q) => q && typeof q.id === "string").map((q) => {
    const part = q.part || null;
    const n = (ranks.get(part) || 0) + 1;
    ranks.set(part, n);
    const h = hintMap && hintMap[q.id];
    const hints = Number.isInteger(h) && h > 0 ? h : 0;          // même critère que resultCard et le formulaire : un nombre entier d'indices > 0
    const source = results ? sourceOf(q.source_ref) : null;
    // « To review » : QCM, question ouverte, ou vrai/faux avec justification écrite
    const reviewable = q.type === "single" || q.type === "multi" || q.type === "open" || (q.type === "tf" && !!(q.justify || (q.answer && q.answer.justify)));
    const pill = { id: q.id, n, part, type: q.type, reviewable, source, hints, tone: "todo", glyph: "", label: "", score: 0, max: num(q.points), pending: 0,
      answered: false, live: false, now: false };
    let what = "";
    if (!results) {
      pill.answered = done ? done.has(q.id) : isAns(q, ((data.draft && data.draft.answers) || {})[q.id]);
      pill.tone = pill.answered ? "answered" : "todo";
      what = pill.answered ? "answered" : "not answered";
    } else {
      const g = (attempt.grading || {})[q.id] || {};
      const res = g.result || {};
      pill.score = num(res.score);
      pill.max = res.max === undefined || res.max === null ? num(q.points) : num(res.max);
      pill.pending = num(res.pending);
      pill.answered = isAns(q, (attempt.answers || {})[q.id]);
      const ratio = pill.max > 0 ? pill.score / pill.max : 0;           // mêmes seuils que resultCard
      pill.tone = pill.pending > 0 ? "pending" : ratio >= 0.999 ? "full" : ratio > 0 ? "partial" : "zero";
      pill.live = pill.tone === "pending" && active;
      pill.now = pill.live && !!data.job && data.job.current === q.id;
      what = pill.tone === "pending"
        ? (pill.score > 0 ? `${fmt(pill.score)} / ${pts(pill.max)} so far, ${pts(pill.pending)} pending` : `awaiting grading (${pts(pill.max)})`)
        : pill.tone === "zero" && !pill.answered ? `no answer (0 / ${pts(pill.max)})` : `${fmt(pill.score)} / ${pts(pill.max)}`;
    }
    pill.glyph = GLYPH[pill.tone];
    pill.label = [q.id, what, source && source.text, hints ? `${hints} hint${hints === 1 ? "" : "s"} used` : ""].filter(Boolean).join(" — ");
    return pill;
  });
}

/** En-tête du quiz en cours : {main: "7 / 20 answered", sub: "", answered, total, left}. La correction n'a plus de compteur :
 *  le score et le pourcentage sont déjà en grand en haut de la page. */
function navSummary(pills) {
  const total = pills.length;
  const answered = pills.filter((p) => p.tone === "answered").length;
  return { main: `${answered} / ${total} answered`, sub: "", answered, total, left: total - answered };
}

/** Légende de la correction : [{tone, glyph, count, text: "5 full"}] pour full / partial / missed, seulement si le compte est > 0
 *  (« missed » = zéro + sans réponse ; « pending » n'a pas d'entrée). */
function navLegend(pills) {
  const count = {};
  for (const p of pills) count[p.tone] = (count[p.tone] || 0) + 1;
  return LEGEND_ORDER.filter((t) => count[t]).map((t) => ({ tone: t, glyph: GLYPH[t], count: count[t], text: `${count[t]} ${TONE_WORD[t]}` }));
}

/** « To review » : les QCM et les questions rédigées (ouvertes, vrai/faux à justifier) déjà corrigées qui n'ont pas la note
 *  maximale (partiel ou 0, sans réponse comprise), dans l'ordre du quiz, avec l'endroit à relire. Un numérique ou un vrai/faux
 *  sans justification n'y figure pas, ni une question en attente de correction.
 *  {id, n, part, tone, glyph, points, heading (raccourci), pages, source, label}. */
function reviewItems(pills) {
  return pills.filter((p) => p.reviewable && (p.tone === "partial" || p.tone === "zero")).map((p) => ({
    id: p.id, n: p.n, part: p.part, tone: p.tone, glyph: p.glyph, source: p.source, label: p.label,
    points: `${fmt(p.score)} / ${pts(p.max)}`,
    heading: p.source ? p.source.short : "", pages: p.source ? p.source.pages : "",
  }));
}

/** Ce que la section « To review » montre : {items, state}. "list" : au moins une question à relire ; "clear" : il y a des questions
 *  concernées, toutes corrigées et toutes pleines (« Nothing to review. ») ; "hidden" : aucune question concernée dans le quiz,
 *  ou des corrections encore en attente et rien à relire pour l'instant (pas de fausse bonne nouvelle : la section reste masquée). */
function reviewState(pills) {
  const items = reviewItems(pills);
  const open = pills.filter((p) => p.reviewable);
  const waiting = open.some((p) => p.tone === "pending");
  return { items, state: items.length ? "list" : open.length && !waiting ? "clear" : "hidden" };
}

/** Question « actuelle » : la dernière carte dont le haut est passé au-dessus de la ligne de lecture (`top <= line`) ; avant la
 *  première carte, la première ; en bas de page (`atBottom`, quand on ne peut plus défiler), la dernière ; null sans carte.
 *  `tops` : Map (ou objet) id → haut de la carte en px dans la fenêtre (getBoundingClientRect().top) ; un id absent
 *  (carte pas dans la page) est ignoré. Le critère « plus grande hauteur visible » de l'ancienne version sautait les cartes
 *  courtes : entre deux grandes cartes (900 / 140 / 900 px), une carte numérique de 140 px n'est jamais la plus visible. */
function pickCurrent(order, tops, line, atBottom = false) {
  const topOf = (id) => {
    const t = tops instanceof Map ? tops.get(id) : tops && tops[id];
    return typeof t === "number" && Number.isFinite(t) ? t : null;
  };
  let first = null, last = null, best = null, bestTop = -Infinity;
  for (const id of order) {
    const t = topOf(id);
    if (t === null) continue;
    if (first === null) first = id;
    last = id;
    if (t <= line && t >= bestTop) { best = id; bestTop = t; }      // égalité : la suivante (ordre du quiz)
  }
  if (first === null) return null;
  return atBottom ? last : best === null ? first : best;
}

/** Pin après un clic sur une pastille ({id, until}) : la question cliquée reste courante ; le premier défilement APRÈS `until`
 *  (le défilement doux déclenché par le clic est fini) le relâche. Un défilement avant `until` (celui du clic) le garde. */
function pinAfterScroll(pin, now) {
  return pin && now < pin.until ? pin : null;
}

/** Empreinte de la structure de la vue (mode, quiz, partie ou tentative, questions) : si elle change, on reconstruit ;
 *  sinon on se contente de mettre les pastilles à jour (le focus clavier survit aux notes qui arrivent). */
function navSignature(mode, payload, pills) {
  const p = payload || {};
  const which = mode === "results" ? (p.attempt && p.attempt.attempt_id) || "" : p.part || "";
  return [mode, (p.quiz && p.quiz.id) || "", which, pills.map((x) => `${x.part || ""}:${x.id}`).join(",")].join("|");
}

/** Ouvre les slides d'une question par `slides.open(opts)` ; appelle `fallback()` (défiler jusqu'à la carte) quand il n'y a rien
 *  à montrer : false, null ou undefined (un `open` qui ne sait pas répondre), directement ou par une promesse, promesse rejetée,
 *  ou `open` qui lève. Jamais un clic sans effet. Pur (testé sous node). */
function openSlidesOr(slides, opts, fallback) {
  const none = (r) => r === false || r === null || r === undefined;
  try {
    const r = slides.open(opts);
    if (none(r)) fallback();
    else if (typeof r.then === "function") r.then((v) => { if (none(v)) fallback(); }, () => fallback());
  } catch (err) {
    console.error("course-quiz: CQ.slides.open failed", err);
    fallback();
  }
}

if (typeof module !== "undefined") {
  module.exports = { navState, navSummary, navLegend, reviewItems, reviewState, sourceOf, shortHeading, pickCurrent, pinAfterScroll,
    navSignature, answeredIn, jobActive, openSlidesOr };
}

// ------------------------------------------------------------------ navigateur

if (typeof window === "undefined" || typeof document === "undefined" || !window.CQ) return;
const CQ = window.CQ;
const { el } = CQ.h;
const READ_LINE = 0.35;                    // ligne de lecture : 35 % de la hauteur de la fenêtre
const PIN_MS = 2500;                       // après un clic sur une pastille, le défilement ne change pas la question courante tant que le défilement doux dure
const PIN_TAIL_MS = 250;                   // … ni pendant les derniers événements qui suivent la fin du défilement (scrollend)
const reducedMotion = () => !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);

/* Vue courante : {aside, root, sig, mode, payload, pills, els: Map id → {li, a, g, hint}, ids, q: Map id → question,
   main, ro, pickRaf, current, pin, open…} ou null. Une seule à la fois (une page de quiz à la fois). */
let state = null;
let latest = null;                         // dernier {mode, payload} pas encore dessiné
let raf = 0;
let hitCard = null, hitTimer = 0;

const setText = (node, s) => { if (node && node.textContent !== s) node.textContent = s; };
const setAttr = (node, k, v) => {
  if (v === null || v === undefined || v === false) { if (node.hasAttribute(k)) node.removeAttribute(k); } else if (node.getAttribute(k) !== String(v)) node.setAttribute(k, String(v));
};
/* La carte d'une question : l'élément d'id <qid> de la page du quiz (section.qq pendant le quiz, section.ann en correction). */
const cardOf = (id) => {
  const e = document.getElementById(id);
  return e && e.closest(".qmain") ? e : null;
};

function teardown() {
  if (raf) { cancelAnimationFrame(raf); raf = 0; }
  const st = state;
  state = null;
  if (!st) return;
  if (st.pickRaf) cancelAnimationFrame(st.pickRaf);
  if (st.ro) st.ro.disconnect();
  window.removeEventListener("scroll", st.onScroll);
  window.removeEventListener("resize", st.schedulePick);
  window.removeEventListener("wheel", st.onUserScroll);
  window.removeEventListener("touchmove", st.onUserScroll);
  document.removeEventListener("pointerdown", st.onOutside, true);
  document.removeEventListener("scrollend", st.onScrollEnd);
}

function render(mode, payload) {
  const aside = document.getElementById("qnav");
  if (!aside) { teardown(); return; }
  if (!payload || typeof payload !== "object") return;       // take:update / results:update sans charge utile : rien à dessiner
  const questions = (Array.isArray(payload.questions) ? payload.questions : []).filter((q) => q && typeof q.id === "string");
  if (!questions.length) { teardown(); aside.replaceChildren(); return; }        // pas de colonne sans question
  const pills = navState(mode, questions, mode === "take"
    ? { answered: payload.answered, draft: payload.draft, isAnswered: CQ.h.isAnswered }
    : { attempt: payload.attempt, job: payload.job, isAnswered: CQ.h.isAnswered });
  const sig = navSignature(mode, payload, pills);
  if (!state || state.aside !== aside || state.sig !== sig) build(aside, mode, payload, questions, pills, sig);
  state.payload = payload;
  paint(pills);
}

/* Les événements arrivent à chaque frappe (take:update) ou par paires à 1 ms (results:update) : le premier dessin
   d'une page est immédiat, les suivants sont regroupés sur la prochaine image. */
function enqueue(mode, payload) {
  latest = { mode, payload };
  if (!state || state.aside !== document.getElementById("qnav")) { flushNow(); return; }
  if (!raf) raf = requestAnimationFrame(() => { raf = 0; flushNow(); });
}
function flushNow() {
  if (raf) { cancelAnimationFrame(raf); raf = 0; }
  if (!latest) return;
  const { mode, payload } = latest;
  latest = null;
  render(mode, payload);
}

function build(aside, mode, payload, questions, pills, sig) {
  teardown();
  const results = mode === "results";
  const st = {
    aside, mode, sig, payload, pills, ids: pills.map((p) => p.id), q: new Map(questions.map((q) => [q.id, q])),
    els: new Map(), main: null, ro: null, pickRaf: 0, current: null, pin: null,
    open: false, reviewSig: null, legendSig: null,
    onOutside: (e) => { if (state && state.open && !state.root.contains(e.target)) closePanel(); },
    onScrollEnd: () => { if (state && state.pin) state.pin.until = Math.min(state.pin.until, performance.now() + PIN_TAIL_MS); },
    onScroll: () => { if (state) { state.pin = pinAfterScroll(state.pin, performance.now()); schedulePick(); } },
    onUserScroll: () => { if (state && state.pin) state.pin.until = 0; },       // molette / doigt pendant le défilement du clic : le prochain défilement relâche le pin
    schedulePick: () => schedulePick(),
  };
  document.addEventListener("scrollend", st.onScrollEnd);
  window.addEventListener("scroll", st.onScroll, { passive: true });
  window.addEventListener("resize", st.schedulePick);
  window.addEventListener("wheel", st.onUserScroll, { passive: true });
  window.addEventListener("touchmove", st.onUserScroll, { passive: true });
  state = st;

  const groups = [];
  for (const p of pills) {
    let g = groups.find((x) => x.part === p.part);
    if (!g) groups.push(g = { part: p.part, pills: [] });
    g.pills.push(p);
  }
  const multi = groups.length > 1;

  st.count = results ? null : el("div", { class: "qn-count" });       // la correction n'a pas de score ici : il est déjà en grand dans la page
  st.sub = results ? null : el("div", { class: "qn-sub" });
  st.toggle = el("button", { class: "qn-toggle", type: "button", "aria-expanded": "false", "aria-controls": "qn-body", title: "Question list" },
    el("span", { class: "qn-chev", "aria-hidden": "true" }, "▾"), el("span", { class: "qn-sr" }, "Question list"));   // aria-expanded dit l'état
  const head = el("div", { class: "qn-head" }, el("h2", { class: "qn-title" }, "Questions"), st.count, st.sub, st.toggle);

  const bodyNodes = [];
  if (!results) {
    st.bar = el("i");
    bodyNodes.push(el("div", { class: "qn-bar", "aria-hidden": "true" }, st.bar));
  }
  bodyNodes.push(el("div", { class: "qn-grids" }, ...groups.map((g) => el("nav", { class: "qn-group", "aria-label": multi ? `Questions: ${CQ.PART_LABEL[g.part] || g.part}` : "Questions" },
    multi ? el("h3", { class: "qn-h3" }, CQ.PART_LABEL[g.part] || g.part) : null,
    el("ol", { class: "qn-grid" }, ...g.pills.map((p) => {
      const a = el("a", { class: "qn-pill", href: `#${encodeURIComponent(p.id)}`, "data-qid": p.id },
        el("span", { class: "qn-n" }, String(p.n)), el("span", { class: "qn-g", "aria-hidden": "true" }),
        el("span", { class: "qn-hint", "aria-hidden": "true", hidden: true }, "💡"));
      const li = el("li", {}, a);
      st.els.set(p.id, { li, a, g: a.querySelector(".qn-g"), hint: a.querySelector(".qn-hint") });
      return li;
    }))))));
  if (!results) {
    st.jump = el("button", { class: "btn ghost small qn-jump", type: "button" }, "Jump to first unanswered ↓");
    st.allDone = el("p", { class: "qn-ok", hidden: true }, "All questions answered.");
    bodyNodes.push(st.jump, st.allDone);
  } else {
    st.legend = el("ul", { class: "qn-legend", "aria-label": "Legend" });
    st.review = el("section", { class: "qn-review", "aria-label": "To review" });
    bodyNodes.push(st.legend, st.review);
  }
  const body = el("div", { class: "qn-body", id: "qn-body" }, ...bodyNodes);
  st.root = el("div", { class: `qn qn-${mode}`, "data-part": !results && payload.part ? payload.part : null }, head, body);

  st.root.addEventListener("click", onClick);
  st.root.addEventListener("focusin", (e) => {       // Tab sur une entrée de « To review » : elle apparaît dans la liste de 4 lignes
    const b = e.target.closest && e.target.closest("button.qn-rv");
    const list = b && b.closest(".qn-rlist");
    if (list) revealIn(list, b);
  });
  st.root.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && st.open) { closePanel(); st.toggle.focus(); }
  });
  aside.replaceChildren(st.root);
  placeAside(aside);
  // les cartes vivent dans .qmain : un changement de taille (réponse qui s'allonge, carte remplacée par la correction) déplace leurs hauts
  st.main = aside.parentElement && Array.from(aside.parentElement.children).find((c) => c.classList.contains("qmain"));
  if (st.main && typeof ResizeObserver === "function") { st.ro = new ResizeObserver(st.schedulePick); st.ro.observe(st.main); }
  schedulePick();
}

/* Ordre du DOM = ordre visuel. Sous 1100 px le bandeau s'affiche AVANT les cartes (navigator.css, order: -1) : il les précède
   aussi dans le DOM, sinon le clavier et les lecteurs d'écran n'atteignent son bouton qu'après tous les champs. Au-dessus, la
   colonne est à droite des questions et reste après elles. */
const narrow = typeof window.matchMedia === "function" ? window.matchMedia("(max-width: 1100px)") : null;
function placeAside(aside) {
  const lay = aside.parentElement;
  const main = lay && Array.from(lay.children).find((c) => c.classList.contains("qmain"));
  if (!main || !narrow) return;
  if (narrow.matches) { if (aside.nextElementSibling !== main) lay.insertBefore(aside, main); }
  else if (main.nextElementSibling !== aside) lay.insertBefore(aside, main.nextSibling);
}
if (narrow) {
  const onWidth = () => { if (state && state.aside.isConnected) placeAside(state.aside); };
  if (narrow.addEventListener) narrow.addEventListener("change", onWidth); else if (narrow.addListener) narrow.addListener(onWidth);
}

/* Met à jour en place ce qui a changé (aucune reconstruction : le focus clavier et le défilement sont conservés). */
function paint(pills) {
  const st = state;
  st.pills = pills;
  for (const p of pills) {
    const n = st.els.get(p.id);
    if (!n) continue;
    setAttr(n.a, "data-tone", p.tone);
    setAttr(n.a, "aria-label", p.label);
    setAttr(n.a, "title", p.label);
    setText(n.g, p.glyph);
    n.hint.hidden = !p.hints;
    n.a.classList.toggle("live", p.live);
    n.a.classList.toggle("now", p.now);
  }
  if (st.mode === "take") {
    const sum = navSummary(pills);
    setText(st.count, sum.main);
    setText(st.sub, sum.sub);
    st.sub.hidden = !sum.sub;
    st.bar.style.width = `${sum.total ? Math.round((100 * sum.answered) / sum.total) : 0}%`;
    st.jump.hidden = sum.left === 0;
    st.allDone.hidden = sum.left !== 0;
  } else {
    const legend = navLegend(pills);
    const legendSig = legend.map((l) => l.text).join("|");
    if (legendSig !== st.legendSig) {
      st.legendSig = legendSig;
      st.legend.replaceChildren(...legend.map((l) => el("li", { "data-tone": l.tone }, el("i", { "aria-hidden": "true" }, l.glyph), ` ${l.text}`)));
      st.legend.hidden = !legend.length;                       // tout est en attente : pas de légende vide
    }
    paintReview(reviewState(pills), pills);
  }
}

function paintReview(rs, pills) {
  const st = state;
  const items = rs.items;
  const sig = JSON.stringify([rs.state, items.map((r) => [r.id, r.tone, r.points, r.heading, r.pages, r.label])]);
  if (sig === st.reviewSig) return;
  st.reviewSig = sig;
  st.review.hidden = rs.state === "hidden";
  const oldList = st.review.querySelector(".qn-rlist");
  const scrollTop = oldList ? oldList.scrollTop : 0;
  const nodes = [];
  if (rs.state !== "hidden") {
    // titre + petit compteur (le nombre de questions à relire), lu « To review 6 questions » par les lecteurs d'écran
    nodes.push(el("h3", { class: "qn-h3" }, "To review", items.length ? " " : null, items.length
      ? el("span", { class: "qn-cnt" }, String(items.length), el("span", { class: "qn-sr" }, items.length === 1 ? " question" : " questions")) : null));
    if (!items.length) nodes.push(el("p", { class: "qn-ok" }, "Nothing to review."));
    else {
      const multi = new Set(pills.map((p) => p.part)).size > 1;
      nodes.push(el("ul", { class: "qn-rlist" }, ...items.map((r) => el("li", {},
        el("button", { class: "qn-rv", type: "button", "data-qid": r.id, title: r.label, "aria-label": r.label },
          el("span", { class: "qn-rn", "data-tone": r.tone, "aria-hidden": "true" }, multi ? r.id : String(r.n)),   // les deux parties numérotent 1, 2… : l'id les distingue
          el("span", { class: "qn-rt" },
            el("span", { class: "qn-rh" }, r.heading || "No source reference"),
            el("span", { class: "qn-rp" }, `${r.glyph} ${r.points}${r.pages ? ` · ${r.pages}` : ""}`)))))));
    }
  }
  // le focus clavier sur une entrée survit à la mise à jour de la liste (une note qui arrive pendant la correction la redessine)
  const focused = document.activeElement;
  const refocus = focused && st.review.contains(focused) && focused.matches && focused.matches("button.qn-rv") ? focused.getAttribute("data-qid") : null;
  st.review.replaceChildren(...nodes);
  const list = st.review.querySelector(".qn-rlist");
  if (list && scrollTop) list.scrollTop = scrollTop;           // la liste redessinée garde son défilement (sinon elle repart en haut à chaque note)
  if (refocus && list) {
    const again = Array.from(list.querySelectorAll("button.qn-rv")).find((b) => b.getAttribute("data-qid") === refocus);
    if (again) { again.focus({ preventScroll: true }); revealIn(list, again); }
  }
}

/* Fait apparaître `node` dans la liste `list` qui défile (block: "nearest", sans bouger la page : seul le défilement de la liste change). */
function revealIn(list, node) {
  if (list.scrollHeight <= list.clientHeight) return;
  const r = node.getBoundingClientRect(), c = list.getBoundingClientRect();
  if (r.top < c.top) list.scrollTop += r.top - c.top;
  else if (r.bottom > c.bottom) list.scrollTop += r.bottom - c.bottom;
}

// ------------------------------------------------------------------ clics

function onClick(e) {
  const st = state;
  if (!st || e.defaultPrevented) return;
  const t = e.target.closest ? e.target : e.target.parentElement;
  const pill = t.closest("a.qn-pill");
  if (pill) {
    if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;    // nouvel onglet, etc. : lien normal
    e.preventDefault();
    goTo(pill.getAttribute("data-qid"));
    return;
  }
  const rv = t.closest("button.qn-rv");
  if (rv) { openReview(rv.getAttribute("data-qid")); return; }
  if (t.closest("button.qn-jump")) {
    const first = st.pills.find((p) => p.tone === "todo");
    if (first) goTo(first.id);
    return;
  }
  if (t.closest("button.qn-toggle")) setPanel(!st.open);
}

function setPanel(open) {
  const st = state;
  if (!st) return;
  st.open = open;
  st.root.classList.toggle("open", open);
  st.toggle.setAttribute("aria-expanded", String(open));
  document.removeEventListener("pointerdown", st.onOutside, true);
  if (open) document.addEventListener("pointerdown", st.onOutside, true);
}
const closePanel = () => setPanel(false);

/* Défilement doux jusqu'à la carte, même mécanique que jumpToHash (surlignage bref .anchor-hit, URL #<id> sans
   hashchange), puis focus : le premier champ pendant le quiz, la carte elle-même dans la correction. */
function goTo(id) {
  const card = cardOf(id);
  if (!card) return false;
  clearTimeout(hitTimer);
  if (hitCard) hitCard.classList.remove("anchor-hit");
  void card.offsetWidth;                                   // relance l'animation si la même cible est visée deux fois
  card.classList.add("anchor-hit");
  hitCard = card;
  hitTimer = setTimeout(() => { card.classList.remove("anchor-hit"); if (hitCard === card) hitCard = null; }, 1700);
  card.scrollIntoView({ block: "start", behavior: reducedMotion() ? "auto" : "smooth" });
  try { history.replaceState(history.state, "", `${location.pathname}${location.search}#${encodeURIComponent(id)}`); } catch (_) { /* URL inchangée */ }
  let target = state && state.mode === "take" ? card.querySelector("input:checked") || card.querySelector("textarea, input:not([type=hidden])") : null;
  if (!target) {
    if (!card.hasAttribute("tabindex")) {
      card.setAttribute("tabindex", "-1");
      card.addEventListener("blur", () => card.removeAttribute("tabindex"), { once: true });
    }
    target = card;
  }
  try { target.focus({ preventScroll: true }); } catch (_) { /* pas focalisable */ }
  if (state) {
    setCurrent(id);
    state.pin = { id, until: performance.now() + PIN_MS };
    if (state.open) closePanel();
  }
  return true;
}

/* Entrée de « To review » : les slides de la question si slides.js est là (testé au clic), sinon la carte. */
function openReview(id) {
  const st = state;
  const q = st && st.q.get(id);
  const slides = window.CQ && window.CQ.slides;
  if (q && slides && typeof slides.open === "function") {
    // `attempt` : la correction ouverte (le serveur ne donne la source d'une question que pour une tentative existante)
    openSlidesOr(slides, { quiz: st.payload.quiz, question: q, attempt: st.payload.attempt }, () => goTo(id));
    if (st.open) closePanel();
    return;
  }
  goTo(id);
}

// ------------------------------------------------------------------ question courante

/* Au plus une mise à jour par image : défilement, redimensionnement de la fenêtre et changement de taille des cartes la demandent
   (rAF) ; la mise à jour ne fait que LIRE les positions puis poser aria-current, jamais de boucle de mise en page. */
function schedulePick() {
  const st = state;
  if (!st || st.pickRaf) return;
  st.pickRaf = requestAnimationFrame(() => { st.pickRaf = 0; if (state === st) updateCurrent(); });
}

/* Ligne de lecture : la question courante est la dernière carte dont le haut est passé au-dessus de la ligne (35 % de la fenêtre) ;
   avant la première, la première ; en bas de page, la dernière. Un pin (clic sur une pastille) garde la question cliquée. */
function updateCurrent() {
  const st = state;
  if (st.pin) return;
  const tops = new Map();
  for (const id of st.ids) {
    const card = cardOf(id);
    if (card && card.getClientRects().length) tops.set(id, card.getBoundingClientRect().top);
  }
  const max = document.documentElement.scrollHeight - window.innerHeight;
  const id = pickCurrent(st.ids, tops, READ_LINE * window.innerHeight, max > 1 && window.scrollY >= max - 1);
  if (id) setCurrent(id);
}

function setCurrent(id) {
  const st = state;
  if (!st || st.current === id) return;
  const prev = st.els.get(st.current);
  const next = st.els.get(id);
  if (prev) prev.a.removeAttribute("aria-current");
  st.current = id;
  if (!next) return;
  next.a.setAttribute("aria-current", "location");
  keepVisible(next.a);
}

/* Très longs quiz : la colonne défile dans sa hauteur max ; la pastille courante y reste visible, sauf si l'élève est
   en train de parcourir la colonne (souris dessus). */
function keepVisible(node) {
  const st = state;
  if (!node.getClientRects().length || st.root.matches(":hover")) return;
  let sc = null;
  for (let n = node.parentElement; n && n !== st.aside; n = n.parentElement) {
    const o = getComputedStyle(n).overflowY;
    if ((o === "auto" || o === "scroll") && n.scrollHeight > n.clientHeight) { sc = n; break; }
  }
  if (!sc) return;
  const r = node.getBoundingClientRect(), c = sc.getBoundingClientRect();
  const head = sc.querySelector(".qn-head");
  const top = c.top + (head && sc === st.root ? head.offsetHeight : 0) + 8;
  if (r.top < top) sc.scrollTop += r.top - top;
  else if (r.bottom > c.bottom - 8) sc.scrollTop += r.bottom - c.bottom + 8;
}

// ------------------------------------------------------------------ branchements

CQ.on("take:update", (p) => enqueue("take", p));
CQ.on("results:update", (p) => enqueue("results", p));
// un indice demandé dans le chat ne change pas les réponses (pas de take:update) : on redessine le 💡
CQ.on("hint:used", () => { if (state && state.mode === "take" && state.payload) enqueue("take", state.payload); });
CQ.on("page", () => { if (state && !state.aside.isConnected) { latest = null; teardown(); } });

})();

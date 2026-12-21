"use strict";
/* course-quiz — navigator.js : petite vue de navigation des questions, à droite de la page d'un quiz et de sa
   correction (demande 8). Une pastille numérotée par question dans aside#qnav (posé vide par app.js, voir
   schema.md « Navigateur de questions ») :
     - pendant le quiz (take:update) : répondue (pleine, couleur de la partie) / pas encore répondue (contour),
       question actuellement visible (anneau), indice utilisé (💡), compteur « 7 / 20 answered », lien
       « Jump to first unanswered » ;
     - pendant la correction (results:update) : vert (points pleins), ambre (partiel), rouge (0), violet (en attente
       de la correction de Claude), pointillé gris (sans réponse), mise à jour en direct à chaque note qui arrive,
       puis « To review » : les questions non pleines avec l'endroit du cours à relire (source_ref) ; si
       CQ.slides.open existe (slides.js), un clic y ouvre les slides, sinon il défile jusqu'à la question.
   N'écoute que take:update, results:update, hint:used et page ; aucun écouteur ne survit à la page (démontage au
   changement de aside#qnav). Les fonctions pures (navState…) sont exportées pour les tests node.
   Tout est dans une IIFE : app.js et chat.js déclarent des `const` globales (el, fmt, tone…) que ce script ne doit
   ni redéclarer ni écraser. Style : navigator.css. */

(() => {

// ------------------------------------------------------------------ fonctions pures

const GLYPH = { answered: "✓", todo: "○", full: "✓", partial: "½", zero: "✗", pending: "…", none: "—" };
const TONE_WORD = { full: "full", partial: "partial", zero: "missed", pending: "pending", none: "no answer" };
const LEGEND_ORDER = ["full", "partial", "zero", "pending", "none"];
const REVIEW_TONES = new Set(["partial", "zero", "pending", "none"]);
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
 *  mode "results" : data = {attempt, job} ; tone "full" (points pleins) | "partial" (0 < score < max) | "zero" |
 *                   "pending" (une note de Claude manque : prioritaire, comme la carte) | "none" (sans réponse, 0 pt).
 *  data.isAnswered (facultatif) remplace la copie locale de isAnswered. `n` = rang dans la partie (1, 2, …). */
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
    const pill = { id: q.id, n, part, source, hints, tone: "todo", glyph: "", label: "", score: 0, max: num(q.points), pending: 0,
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
      pill.tone = pill.pending > 0 ? "pending" : ratio >= 0.999 ? "full" : ratio > 0 ? "partial" : pill.answered ? "zero" : "none";
      pill.live = pill.tone === "pending" && active;
      pill.now = pill.live && !!data.job && data.job.current === q.id;
      what = pill.tone === "pending"
        ? (pill.score > 0 ? `${fmt(pill.score)} / ${pts(pill.max)} so far, ${pts(pill.pending)} pending` : `awaiting grading (${pts(pill.max)})`)
        : pill.tone === "none" ? `no answer (0 / ${pts(pill.max)})` : `${fmt(pill.score)} / ${pts(pill.max)}`;
    }
    pill.glyph = GLYPH[pill.tone];
    pill.label = [q.id, what, source && source.text, hints ? `${hints} hint${hints === 1 ? "" : "s"} used` : ""].filter(Boolean).join(" — ");
    return pill;
  });
}

/** En-tête : take → {main: "7 / 20 answered", sub: "", answered, total, left} ;
 *  results → {main: "12.5 / 27 pts" | "graded 8 / 12" (des notes manquent), sub: "46.3%" | "9.5 pts so far", score, max, graded, total, pending}. */
function navSummary(mode, pills) {
  const total = pills.length;
  if (mode !== "results") {
    const answered = pills.filter((p) => p.tone === "answered").length;
    return { main: `${answered} / ${total} answered`, sub: "", answered, total, left: total - answered };
  }
  let score = 0, max = 0, waiting = 0;
  for (const p of pills) {
    score += p.score;
    max += p.max;
    if (p.tone === "pending") waiting++;
  }
  score = Math.round(score * 100) / 100;
  max = Math.round(max * 100) / 100;
  return {
    main: waiting ? `graded ${total - waiting} / ${total}` : `${fmt(score)} / ${fmt(max)} pts`,
    sub: waiting ? `${pts(score)} so far` : max > 0 ? `${Math.round((1000 * score) / max) / 10}%` : "",
    score, max, graded: total - waiting, total, pending: waiting,
  };
}

/** Légende de la correction : [{tone, glyph, count, text: "5 full"}] pour les teintes présentes. */
function navLegend(pills) {
  const count = {};
  for (const p of pills) count[p.tone] = (count[p.tone] || 0) + 1;
  return LEGEND_ORDER.filter((t) => count[t]).map((t) => ({ tone: t, glyph: GLYPH[t], count: count[t], text: `${count[t]} ${TONE_WORD[t]}` }));
}

/** « To review » : les questions qui n'ont pas les points pleins (partiel, 0, en attente, sans réponse), dans l'ordre
 *  du quiz, avec l'endroit à relire. {id, n, part, tone, glyph, points, heading (raccourci), pages, source, label}. */
function reviewItems(pills) {
  return pills.filter((p) => REVIEW_TONES.has(p.tone)).map((p) => ({
    id: p.id, n: p.n, part: p.part, tone: p.tone, glyph: p.glyph, source: p.source, label: p.label,
    points: p.tone === "pending" ? "pending" : p.tone === "none" ? "no answer" : `${fmt(p.score)} / ${fmt(p.max)}`,
    heading: p.source ? p.source.short : "", pages: p.source ? p.source.pages : "",
  }));
}

/** Question « actuelle » : celle dont la plus grande hauteur est visible (égalité : la première dans l'ordre), ou
 *  null si aucune n'est visible. `visible` : Map (ou objet) id → hauteur visible en px. */
function pickCurrent(order, visible) {
  const get = (id) => num(visible instanceof Map ? visible.get(id) : visible && visible[id]);
  let best = null, bestPx = 0;
  for (const id of order) {
    const px = get(id);
    if (px > bestPx) { best = id; bestPx = px; }
  }
  return best;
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
  module.exports = { navState, navSummary, navLegend, reviewItems, sourceOf, shortHeading, pickCurrent, navSignature, answeredIn, jobActive,
    openSlidesOr };
}

// ------------------------------------------------------------------ navigateur

if (typeof window === "undefined" || typeof document === "undefined" || !window.CQ) return;
const CQ = window.CQ;
const { el } = CQ.h;
const THRESHOLDS = Array.from({ length: 21 }, (_, i) => i / 20);
const PIN_MS = 2500;                       // après un clic sur une pastille, l'observateur ne change pas la question courante tant que le défilement dure
const PIN_TAIL_MS = 250;                   // … ni pendant les derniers rapports qui suivent la fin du défilement (scrollend)
const reducedMotion = () => !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);

/* Vue courante : {aside, root, sig, mode, payload, pills, els: Map id → {li, a, g, hint}, ids, q: Map id → question,
   io, byEl, observed, vis, current, pinUntil, open…} ou null. Une seule à la fois (une page de quiz à la fois). */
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
  if (st.io) st.io.disconnect();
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
    els: new Map(), io: null, byEl: new Map(), observed: new Map(), vis: new Map(), current: null, pinUntil: 0,
    open: false, reviewSig: null, legendSig: null,
    onOutside: (e) => { if (state && state.open && !state.root.contains(e.target)) closePanel(); },
    onScrollEnd: () => { if (state && state.pinUntil) state.pinUntil = Math.min(state.pinUntil, performance.now() + PIN_TAIL_MS); },
  };
  document.addEventListener("scrollend", st.onScrollEnd);
  state = st;

  const groups = [];
  for (const p of pills) {
    let g = groups.find((x) => x.part === p.part);
    if (!g) groups.push(g = { part: p.part, pills: [] });
    g.pills.push(p);
  }
  const multi = groups.length > 1;

  st.count = el("div", { class: "qn-count" });
  st.sub = el("div", { class: "qn-sub" });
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
  st.root.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && st.open) { closePanel(); st.toggle.focus(); }
  });
  aside.replaceChildren(st.root);
  placeAside(aside);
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
  const sum = navSummary(st.mode, pills);
  setText(st.count, sum.main);
  setText(st.sub, sum.sub);
  st.sub.hidden = !sum.sub;
  if (st.mode === "take") {
    st.bar.style.width = `${sum.total ? Math.round((100 * sum.answered) / sum.total) : 0}%`;
    st.jump.hidden = sum.left === 0;
    st.allDone.hidden = sum.left !== 0;
  } else {
    const legend = navLegend(pills);
    const legendSig = legend.map((l) => l.text).join("|");
    if (legendSig !== st.legendSig) {
      st.legendSig = legendSig;
      st.legend.replaceChildren(...legend.map((l) => el("li", { "data-tone": l.tone }, el("i", { "aria-hidden": "true" }, l.glyph), ` ${l.text}`)));
    }
    paintReview(reviewItems(pills), pills);
  }
  syncObserved();
}

function paintReview(items, pills) {
  const st = state;
  const sig = JSON.stringify(items.map((r) => [r.id, r.tone, r.points, r.heading, r.pages, r.label]));
  if (sig === st.reviewSig) return;
  st.reviewSig = sig;
  const nodes = [el("h3", { class: "qn-h3" }, "To review")];
  if (!items.length) nodes.push(el("p", { class: "qn-ok" }, "Nothing to review: full marks."));
  else {
    const multi = new Set(pills.map((p) => p.part)).size > 1;
    nodes.push(el("ul", { class: "qn-rlist" }, ...items.map((r) => el("li", {},
      el("button", { class: "qn-rv", type: "button", "data-qid": r.id, title: r.label, "aria-label": r.label },
        el("span", { class: "qn-rn", "data-tone": r.tone, "aria-hidden": "true" }, multi ? r.id : String(r.n)),   // les deux parties numérotent 1, 2… : l'id les distingue
        el("span", { class: "qn-rt" },
          el("span", { class: "qn-rh" }, r.heading || "No source reference"),
          el("span", { class: "qn-rp" }, `${r.glyph} ${r.points}${r.pages ? ` · ${r.pages}` : ""}`)))))));
  }
  // le focus clavier sur une entrée survit à la mise à jour de la liste (une note qui arrive pendant la correction la redessine)
  const focused = document.activeElement;
  const refocus = focused && st.review.contains(focused) && focused.matches && focused.matches("button.qn-rv") ? focused.getAttribute("data-qid") : null;
  st.review.replaceChildren(...nodes);
  if (refocus) {
    const again = Array.from(st.review.querySelectorAll("button.qn-rv")).find((b) => b.getAttribute("data-qid") === refocus);
    if (again) again.focus({ preventScroll: true });
  }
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
    state.pinUntil = performance.now() + PIN_MS;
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

// ------------------------------------------------------------------ question visible

/* Les cartes sont remplacées pendant la correction (refreshCard) : on réobserve ce que getElementById renvoie. */
function syncObserved() {
  const st = state;
  if (typeof IntersectionObserver !== "function") return;
  if (!st.io) st.io = new IntersectionObserver(onIntersect, { threshold: THRESHOLDS });
  for (const id of st.ids) {
    const card = cardOf(id);
    const old = st.observed.get(id);
    if (old === card) continue;
    if (old) { st.io.unobserve(old); st.byEl.delete(old); }
    if (card) { st.observed.set(id, card); st.byEl.set(card, id); st.io.observe(card); } else { st.observed.delete(id); st.vis.delete(id); }
  }
}

function onIntersect(entries) {
  const st = state;
  if (!st) return;
  for (const en of entries) {
    const id = st.byEl.get(en.target);
    if (id) st.vis.set(id, en.isIntersecting ? en.intersectionRect.height : 0);
  }
  if (performance.now() < st.pinUntil) return;
  const id = pickCurrent(st.ids, st.vis);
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

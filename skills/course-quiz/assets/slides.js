"use strict";
/* course-quiz — slides.js (demande 9) : dans la correction, la source d'une question (bloc .src de resultCard :
   « Reread: <titre> (p10–13) ») devient du TEXTE CLIQUABLE, souligné comme le lien « Theme: … » voisin ; un clic ouvre, dans
   une fenêtre devant le quiz (CQ.ui.modal), les pages de slides concernées, servies par scripts/slides.py :
     GET /api/quizzes/<id>/slides?attempt=<tentative>    → decks et plages résolus de chaque question (UNE fois, en cache) ;
                                                           sans `attempt`, le serveur ne donne que la liste des decks (la
                                                           source d'une question n'est pas montrée avant la correction)
     GET /api/quizzes/<id>/slides/<deck>/pages/<n>.png   → une page en image (?dpi=110|150|200)
     GET /api/quizzes/<id>/slides/<deck>.pdf             → le PDF (lien « Open PDF at page N »)
   Expose CQ.slides = {open({quiz, question, attempt?, range?, prefix?, explain?}), canOpen(quiz, attempt?), load(quiz, attempt?),
   chipsFor}. `attempt` = la tentative corrigée (objet ou id) ; à défaut, celle de la page de correction (CQ.page). open()
   rend la fenêtre (CQ.ui.modal), ou `false` — directement ou par une Promise — quand il n'y a rien à montrer pour cette
   question (pas de bibliothèque, pas de deck, pages hors du deck) : l'appelant (navigator.js, « To review ») défile alors
   jusqu'à la carte ; `explain: true` ouvre au contraire une fenêtre qui dit pourquoi. Sans manifest, le texte « Reread: … »
   d'origine reste tel quel. Pages sombres : quand l'OS est en sombre, les images des pages sont inversées par un filtre CSS
   (classe `sl-dark` de la fenêtre) ; un bouton « Dark pages » de la fenêtre l'annule, le choix est gardé dans localStorage.
   Fonctions pures exportées (module.exports) et testées sous node ; la résolution titre → deck → pages se fait côté serveur
   (slides.py : parse_pages y est le jumeau de parsePages). */

(() => {                                       // une seule portée : les scripts classiques partagent leurs `const` de tête

// ------------------------------------------------------------------ fonctions pures

const DASHES = "-\u2010\u2011\u2012\u2013\u2014\u2015\u2212";
const PWORD = "(?:pp|p|pages?|slides?|sl)";
const PAGE_ELEM = new RegExp(`^(?:([A-Za-z][A-Za-z0-9_-]*)\\s+)?(?:${PWORD}\\.?\\s*)?(\\d{1,5})(?:\\s*[${DASHES}]+\\s*(?:${PWORD}\\.?\\s*)?(\\d{1,5}))?$`, "i");
const PAGE_WORDS = new Set(["p", "pp", "page", "pages", "slide", "slides", "sl"]);

/** `source_ref.pages` → [{prefix, a, b, carry}] dans l'ordre cité (jumeau de slides.parse_pages) : éléments
 *  `[préfixe ]pA–B` séparés par « , » ou « ; » ; un préfixe (code de deck de ML : intro, reg, loss) vaut pour les
 *  éléments suivants du même groupe (jusqu'au prochain « ; ») ; `carry` = dernier préfixe vu plus haut, seulement quand
 *  `prefix` est null. Aucune exception : texte illisible ignoré. */
function parsePages(text) {
  const out = [];
  if (typeof text !== "string") return out;
  let carry = null;
  for (const group of text.split(/[;\n]/)) {
    let current = null;
    for (let piece of group.split(",")) {
      piece = piece.replace(/\([^)]*\)/g, " ").trim().replace(/\.+$/, "").trim();
      const m = PAGE_ELEM.exec(piece);
      if (!m) continue;
      let a = Number(m[2]);
      let b = m[3] ? Number(m[3]) : a;
      if (a > b) [a, b] = [b, a];
      if (a < 1) continue;
      let prefix = m[1] || null;
      if (prefix && PAGE_WORDS.has(prefix.toLowerCase())) prefix = null;
      if (prefix) { current = prefix; carry = prefix; }
      const effective = prefix || current;
      out.push({ prefix: effective, a, b, carry: effective ? null : carry });
    }
  }
  return out;
}

/** [[a, b]…] → « p10–13, p20 » (préfixe de deck devant, s'il y en a un). */
function fmtPages(ranges, prefix = null) {
  const text = ranges.map(([a, b]) => (a === b ? `p${a}` : `p${a}–${b}`)).join(", ");
  return prefix && text ? `${prefix} ${text}` : text;
}

/** Plages triées, celles qui se chevauchent ou se touchent fusionnées. */
function mergeRanges(ranges) {
  const out = [];
  for (const [a, b] of ranges.map(([x, y]) => [Math.min(x, y), Math.max(x, y)]).sort((u, v) => u[0] - v[0] || u[1] - v[1])) {
    if (out.length && a <= out[out.length - 1][1] + 1) out[out.length - 1][1] = Math.max(out[out.length - 1][1], b);
    else out.push([a, b]);
  }
  return out;
}

/** Page du PDF pour la page `n` citée dans la note : n + page_offset, bornée à [1, max] (max facultatif). */
function pdfPage(n, offset = 0, max = Infinity) {
  return Math.max(1, Math.min(Number(n) + Number(offset || 0), max));
}

/** Plage citée [a, b] d'une note → plage du PDF pour un deck (offset, pages), tronquée aux bords ; null si entièrement
 *  hors du deck (jumeau de slides.clip_ranges, pour un sélecteur de deck). */
function clipRange([a, b], offset, pages) {
  const lo = a + (offset || 0), hi = b + (offset || 0);
  return hi < 1 || lo > pages ? null : [Math.max(lo, 1), Math.min(hi, pages)];
}

/** Titre de section raccourci (texte d'un lien de source) : les deux derniers niveaux du chemin « A › B », sans article ni
 *  numérotation « (1/5) », chacun coupé à `max` caractères (à une frontière de mot si possible). */
function shortenTitle(heading, max = 28) {
  const cut = (s) => {
    let t = s.replace(/^\(\d+\s*[/\u2044]\s*\d+\)\s*/, "").replace(/^(?:the|a|an)\s+/i, "").trim();
    if (t.length > max) {
      const at = t.lastIndexOf(" ", max - 1);
      t = `${t.slice(0, at > max / 2 ? at : max - 1).trim()}…`;
    }
    return t;
  };
  const parts = String(heading || "").replace(/\u2044/g, "/").split(/\s*›\s*/).map((p) => p.trim()).filter(Boolean);
  return parts.slice(-2).map(cut).join(" › ");
}

/** Titre court d'une section (`head` d'un groupe de chipsFor) : le DERNIER segment du chemin « A › B › C » (« C »), sans article ni
 *  numérotation « (1/5) », coupé à `max` caractères. Le chemin complet reste dans l'infobulle du lien. */
function shortHead(heading, max = 32) {
  const parts = String(heading || "").replace(/\u2044/g, "/").split(/\s*›\s*/).map((p) => p.trim()).filter(Boolean);
  return parts.length ? shortenTitle(parts[parts.length - 1], max) : "";
}

/** Texte brut d'un titre (le TeX `$\sigma$` devient « σ ») : CQ.h.plainTeX d'app.js quand la page est là, sinon le titre tel quel
 *  (tests node). Les liens, infobulles et la ligne de contexte sont du texte, coupé par une ellipse : le TeX brut s'y lirait mal. */
const plain = (s) => {
  const f = typeof window !== "undefined" && window.CQ && window.CQ.h && window.CQ.h.plainTeX;
  return typeof f === "function" ? f(s) : s;
};

/** Groupes de pages de la source d'une question : [{label, head, title, pages, prefix, ranges, clickable}] — un lien « Reread » chacun
 *  (texte : sourceLinkText). Un par groupe de pages (préfixe de deck) : « Buyers · p10–13 ». Sans pages : un texte simple (clickable false) au texte d'origine. Sans
 *  titre ni pages : []. `head` = le dernier segment du titre de la note, raccourci (« A; B » pour plusieurs titres) ; le
 *  chemin complet est dans `title` (infobulle) ; `pages` = « p10–13, p20 » ; `ranges` = plages citées dans la note. */
function chipsFor(question) {
  const ref = (question && question.source_ref) || {};
  const heads = [].concat(ref.heading || []).filter((x) => typeof x === "string" && x.trim()).map(plain);
  const full = heads.map((h) => h.trim()).join("; ");
  const short = heads.map((h) => shortHead(h)).filter(Boolean).join("; ");
  const groups = [];
  for (const e of parsePages(ref.pages)) {
    let g = groups.find((x) => (x.prefix || "").toLowerCase() === (e.prefix || "").toLowerCase());
    if (!g) groups.push(g = { prefix: e.prefix, ranges: [] });
    g.ranges.push([e.a, e.b]);
  }
  if (!groups.length) {                                      // aucune page lisible : le texte d'origine, pages illisibles comprises
    const raw = typeof ref.pages === "string" ? ref.pages.trim() : "";
    const text = [full, raw && (full ? `(${raw})` : raw)].filter(Boolean).join(" ");
    return text ? [{ label: text, head: full, title: text, pages: "", prefix: null, ranges: [], clickable: false }] : [];
  }
  return groups.map((g) => {
    const ranges = mergeRanges(g.ranges);
    const pages = fmtPages(ranges, g.prefix);
    return { label: [short, pages].filter(Boolean).join(" · "), head: short, title: [full, pages].filter(Boolean).join(" — "), pages,
      prefix: g.prefix, ranges, clickable: true };
  });
}

/** Résolution d'image selon le zoom (1 = largeur de la fenêtre). */
function dpiFor(zoom) {
  return zoom <= 1 ? 110 : zoom <= 1.5 ? 150 : 200;
}

const ZOOMS = [0.5, 0.75, 1, 1.25, 1.5, 2];
/** Zoom suivant (+1) ou précédent (−1) dans ZOOMS ; reste au bord. */
function stepZoom(zoom, dir) {
  const i = ZOOMS.findIndex((z) => Math.abs(z - zoom) < 1e-9);
  const at = i < 0 ? ZOOMS.indexOf(1) : i;
  return ZOOMS[Math.max(0, Math.min(ZOOMS.length - 1, at + dir))];
}

/** Onglets de plages d'une question d'après la réponse du serveur : [{group, range, label, offset}] (plages du PDF).
 *  `decks` (facultatif) = les decks de la réponse de /slides : `offset` = page_offset du deck de tête du groupe. */
function tabsFor(info, decks = []) {
  const tabs = [];
  const groups = (info && info.groups) || [];
  const byId = new Map((decks || []).map((d) => [d.id, d]));
  for (const g of groups) {
    const lead = byId.get((g.decks || [])[0]);
    for (const range of g.ranges || []) {
      const [a, b] = range;
      tabs.push({ group: g, range, offset: lead ? lead.page_offset || 0 : undefined,
        label: `${groups.length > 1 && g.prefix ? `${g.prefix} ` : ""}${a === b ? `p${a}` : `p${a}–${b}`}` });
    }
  }
  return tabs;
}

const samePrefix = (a, b) => String(a || "").toLowerCase() === String(b || "").toLowerCase();

/** Index de l'onglet à ouvrir pour le lien cliqué : `hint` = [a, b] cités dans la note (ou un groupe de chipsFor,
 *  {ranges, prefix}), `prefix` = son préfixe de deck (null = sans préfixe ; undefined = ne pas en tenir compte).
 *  Dans l'ordre : l'onglet du groupe de ce préfixe dont la plage (en pages du PDF : `tab.offset`, à défaut `offset`)
 *  recoupe `hint` ; le premier onglet de ce groupe ; l'onglet qui recoupe `hint` quel que soit le groupe ; 0. Les numéros
 *  de page recommencent à chaque deck (ML) : sans le préfixe, `loss p7–8` ouvrirait l'onglet `p6–8` d'un autre deck. */
function tabForHint(tabs, hint, offset = 0, prefix) {
  if (hint && !Array.isArray(hint)) {                         // un groupe de chipsFor
    if (prefix === undefined) prefix = hint.prefix;
    hint = (hint.ranges || [])[0];
  }
  if (!hint || !tabs.length) return 0;
  const overlaps = (t) => {
    const off = typeof t.offset === "number" ? t.offset : offset;
    return t.range[0] <= (hint[1] ?? hint[0]) + off && t.range[1] >= hint[0] + off;
  };
  const group = prefix === undefined ? [] : tabs.filter((t) => samePrefix(t.group && t.group.prefix, prefix));
  const pick = group.find(overlaps) || group[0] || tabs.find(overlaps);
  return pick ? tabs.indexOf(pick) : 0;
}

/** Y a-t-il quelque chose à montrer pour cette question ? (info = réponse de /slides, question = objet du quiz) */
function viewable(info, question) {
  const qi = info && info.available && info.questions && question ? info.questions[question.id] : null;
  return !!(qi && qi.decks && qi.decks.length && tabsFor(qi).length);
}

/** Le lien mène-t-il à des pages ? Jugée sur SON groupe de pages (préfixe de deck), pas sur celui de tête de la question :
 *  `loss p40` hors du deck reste inactif (tirets) même quand `reg p3` est dans le sien. Sans onglet de ce préfixe (pages sans
 *  préfixe rangées avec un deck à préfixe, par exemple) : un onglet de n'importe quel groupe qui recoupe ses pages.
 *  `decks` = ceux de la réponse de /slides (page_offset) ; qi = entrée de la question. */
function chipAvailable(chip, qi, decks = []) {
  if (!chip || !chip.clickable || !qi || !qi.decks || !qi.decks.length) return false;
  if ((qi.missing || []).some((m) => samePrefix(m.prefix, chip.prefix))) return false;     // son deck n'est pas dans la bibliothèque
  const tabs = tabsFor(qi, decks);
  const same = tabs.filter((t) => samePrefix(t.group && t.group.prefix, chip.prefix));
  if (same.length) return true;
  return tabs.some((t) => (chip.ranges || []).some(([a, b]) => {
    const off = typeof t.offset === "number" ? t.offset : 0;
    return t.range[0] <= b + off && t.range[1] >= a + off;
  }));
}

/** Pages citées qui ne sont pas dans le deck : « p99 is beyond this deck (37 pages) », une phrase par groupe de pages qui en
 *  a. Écartées par le serveur (`groups[].dropped`) : sans cette mention, la fenêtre ne montrerait qu'une partie des pages
 *  citées sans le dire. `decks` = ceux de la réponse de /slides. */
function droppedNotes(qi, decks = []) {
  const byId = new Map((decks || []).map((d) => [d.id, d]));
  const out = [];
  for (const g of (qi && qi.groups) || []) {
    const dropped = (g.dropped || []).filter(Boolean);
    if (!dropped.length) continue;
    const lead = byId.get((g.decks || [])[0]);
    out.push(`${dropped.join(", ")} ${dropped.length === 1 ? "is" : "are"} beyond this deck${lead && lead.pages ? ` (${lead.pages} pages)` : ""}`);
  }
  return out;
}

/** Citations dont le deck est absent de la bibliothèque (`missing` du serveur : [{prefix, label}]) : « intro p12–16 : this deck
 *  is not in the slide library ». Le serveur ne devine pas un autre deck : les numéros de page ne valent que pour celui qui est cité. */
function missingNotes(qi) {
  return ((qi && qi.missing) || []).map((m) => `${m.label}: this deck is not in the slide library`);
}

/** Phrase expliquant pourquoi aucune slide n'est montrée (info = réponse complète, qi = entrée de la question ou null). */
function unavailableText(info, qi) {
  if (!info || !info.available) return (info && info.message) || "No slides have been added for this course yet.";
  if (qi && qi.missing && qi.missing.length && !(qi.decks || []).length) {
    return `The cited deck (${qi.missing.map((m) => m.label).join(", ")}) is not in this course's slide library.`;
  }
  if (!qi || !qi.decks || !qi.decks.length) {
    const weeks = qi && qi.weeks && qi.weeks.length ? ` for week ${qi.weeks.join(", ")}` : "";
    return `This course's slide library has no deck${weeks}.`;
  }
  if (qi.reason === "out_of_range") {
    const notes = droppedNotes(qi, info.decks);
    return notes.length ? `${notes.join("; ")}.` : `The cited pages (${(qi.dropped || []).join(", ") || qi.label}) are not in the slide deck.`;
  }
  return "This question cites no slide pages.";
}

/** Texte d'un lien « Reread » : « <chemin du titre> (p35) » — les deux derniers niveaux du chemin de la note (« A › B »,
 *  sans « (1/5) », chacun coupé à 40 caractères ; l'infobulle donne le chemin entier), les pages entre parenthèses (« p6–8, p38–39 »,
 *  « loss p11–13 »). `headings` = les titres de la note (`source_ref.heading`, plusieurs : « A; B »). `showHead` faux : seulement
 *  les pages (le titre n'est écrit que sur le premier lien d'une question). Sans titre : « p3–4 » tout court. Lien sans pages
 *  lisibles (`clickable` faux) : le texte d'origine. */
function sourceLinkText(chip, headings = [], showHead = true) {
  if (!chip) return "";
  if (!chip.clickable) return chip.label || "";
  const head = showHead ? [].concat(headings || []).filter((h) => typeof h === "string" && h.trim()).map((h) => shortenTitle(plain(h), 40))
    .filter(Boolean).join("; ") : "";
  return head && chip.pages ? `${head} (${chip.pages})` : head || chip.pages || "";
}

/** Pourquoi un lien « Reread » n'ouvre rien (infobulle d'un lien inactif) : le deck cité n'est pas dans la bibliothèque, ses
 *  pages sont hors du deck, ou la bibliothèque n'a pas de deck pour ces semaines (info = réponse de /slides, qi = la question). */
function offReason(chip, info, qi) {
  const miss = info && info.available && qi && chip ? (qi.missing || []).find((m) => samePrefix(m.prefix, chip.prefix)) : null;
  if (miss) return `The cited deck (${miss.label}) is not in this course's slide library.`;
  if (info && info.available && qi && qi.decks && qi.decks.length) return `The cited pages (${(chip && chip.pages) || "?"}) are not in the slide deck.`;
  return unavailableText(info, qi);
}

const DARK_KEY = "course-quiz:slides:dark";
/** Préférence « pages sombres » telle que gardée dans localStorage : "1" → true, "0" → false, tout le reste (absente, illisible) → null. */
function parseDarkPref(raw) {
  return raw === "1" || raw === true ? true : raw === "0" || raw === false ? false : null;
}

/** Les pages s'affichent-elles en sombre ? Seulement quand l'OS est en sombre (`osDark`) ; sans préférence (`pref` null ou
 *  indéfinie), par défaut oui ; le bouton « Dark pages » la met à faux (pages d'origine) ou à vrai. */
function darkPagesOn(pref, osDark) {
  return !!osDark && pref !== false;
}

if (typeof module !== "undefined") {
  module.exports = { parsePages, fmtPages, mergeRanges, pdfPage, clipRange, shortenTitle, shortHead, chipsFor, dpiFor, stepZoom,
    tabsFor, tabForHint, viewable, chipAvailable, droppedNotes, missingNotes, unavailableText, sourceLinkText, offReason,
    parseDarkPref, darkPagesOn, DARK_KEY, ZOOMS };
}

// ------------------------------------------------------------------ navigateur

if (typeof window === "undefined" || typeof document === "undefined" || !window.CQ) return;
const CQ = window.CQ;
const { el, api } = CQ.h;

const TTL = 5 * 60 * 1000;                     // la réponse de /slides est gardée 5 min : un seul appel par page
const cache = new Map();                       // quiz id + tentative → {at, promise, value}
const quizId = (quiz) => (typeof quiz === "string" ? quiz : quiz && quiz.id);
const base = (id) => `/api/quizzes/${encodeURIComponent(id)}/slides`;

/** Id de la tentative corrigée : celle qu'on donne (objet ou id), à défaut celle de la page de correction ouverte (/a/<id>,
 *  /q/<id>/<partie> d'une partie faite) quand elle est de CE quiz. "" sans tentative : le serveur ne donne alors que les decks. */
function attemptIdFor(quiz, attempt) {
  const id = quizId(quiz);
  const page = CQ.page;
  const candidates = [typeof attempt === "string" ? attempt : attempt && attempt.attempt_id,
    page && page.name === "results" && page.ctx && page.ctx.attempt_id];
  return candidates.find((a) => typeof a === "string" && a.startsWith(`${id}@`)) || "";
}
const cacheKey = (quiz, attempt) => `${quizId(quiz)}|${attemptIdFor(quiz, attempt)}`;

/** Réponse de GET /api/quizzes/<id>/slides?attempt=<tentative> (jamais rejetée : erreur → {available: false, reason: "error"}). */
function load(quiz, attempt) {
  const id = quizId(quiz);
  const aid = attemptIdFor(quiz, attempt);
  const key = `${id}|${aid}`;
  const hit = cache.get(key);
  if (hit && Date.now() - hit.at < TTL) return hit.promise;
  const entry = { at: Date.now(), value: null };
  entry.promise = api("GET", base(id) + (aid ? `?attempt=${encodeURIComponent(aid)}` : "")).catch((err) => ({
    available: false, reason: "error", message: `Slides could not be loaded (${err.message}).`, decks: [], questions: {},
  })).then((v) => {
    entry.value = v;
    if (v.reason === "error") cache.delete(key);              // une erreur réseau ne reste pas en cache
    return v;
  });
  cache.set(key, entry);
  return entry.promise;
}

/** Des slides peuvent-elles s'ouvrir pour ce quiz ? Faux tant que load(quiz) n'a pas répondu. */
function canOpen(quiz, attempt) {
  const hit = cache.get(cacheKey(quiz, attempt));
  return !!(hit && hit.value && hit.value.available);
}

// ---------------------------------------------------------------- liens de source dans la correction

/** Mention pour lecteurs d'écran d'un lien inactif : porte le sens (et la raison) que les tirets et l'infobulle seuls ne donnent pas. */
const srOff = (reason) => ` (slides not available${reason ? `. ${reason}` : ""})`;

/** Un lien de la ligne « Reread ». Disponible : <a role="button" tabindex="0"> SANS href — dans `.src`, la règle `.src a` de
 *  style.css le rend identique au lien « Theme: … » voisin ; Entrée et Espace l'activent (un <a> sans href ne le fait pas seul).
 *  Pas un <button> : la sélection → Markdown de la feuille de synthèse (cheatsheet.js) ignore les boutons. Indisponible (`ok` faux :
 *  ses pages ne sont dans aucun deck) : texte atténué souligné en tirets, non cliquable, infobulle = la raison ; la mention
 *  pour lecteurs d'écran porte le sens que les tirets seuls ne donnent pas. Le titre n'est écrit que sur le premier lien d'une
 *  question (`showHead`) : « A; B (p6–8) ; loss p11–13 ». */
function sourceLink(chip, headings, ok, reason, onOpen, showHead = true) {
  const text = sourceLinkText(chip, headings, showHead);
  if (!chip.clickable) return el("span", {}, text);
  if (!ok) return el("span", { class: "sl-link sl-off", title: `${chip.title} — slides not available. ${reason}` }, text, el("span", { class: "sr-only" }, srOff(reason)));
  const go = () => onOpen(chip);
  return el("a", { class: "sl-link", role: "button", tabindex: "0", title: `${chip.title} — open the slides`, onclick: go,
    onkeydown: (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); go(); } } }, text);
}

/** Remplace le texte « Reread: … » d'une carte par des liens (idempotent : une carte n'est décorée qu'une fois). */
function decorate(card, q, quiz, info, attempt) {
  const holder = card && card.querySelector && card.querySelector(".src .reread");
  if (!holder || holder.dataset.slides === "1" || !info || info.detail === false) return;
  // Sans bibliothèque (ni manifest, ni réponse) le texte « Reread: … » reste tel quel. Avec une bibliothèque qui n'a pas de deck
  // pour ce cours ou pour ces semaines, les liens s'affichent inactifs (tirets) : l'infobulle dit pourquoi.
  if (!info.available && info.reason !== "no_deck" && info.reason !== "invalid_manifest") return;
  const chips = chipsFor(q);
  if (!chips.length) return;
  const qi = info.questions && info.questions[q.id];
  const heads = [].concat((q.source_ref && q.source_ref.heading) || []);
  holder.replaceChildren("Reread: ", ...chips.flatMap((c, i) => {
    const ok = chipAvailable(c, qi, info.decks);
    return [i ? "; " : "", sourceLink(c, heads, ok, ok ? "" : offReason(c, info, qi), (chip) =>
      open({ quiz, question: q, attempt, range: chip.ranges[0], prefix: chip.prefix || null, explain: true }), i === 0)];
  }));
  holder.dataset.slides = "1";
}

CQ.on("results:card", ({ card, q, quiz, attempt }) => {
  if (!card || !q || !quiz || !q.source_ref) return;
  load(quiz, attempt).then((info) => decorate(card, q, quiz, info, attempt));
});

// ---------------------------------------------------------------- fenêtre

// ---------------------------------------------------------------- pages sombres

const MOON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 14.5A8 8 0 1 1 9.5 4a6.5 6.5 0 0 0 10.5 10.5z"/></svg>';
/** L'OS est-il en sombre ? matchMedia (écouté en direct), ou null quand le navigateur n'en a pas (tests node : pas de pages sombres). */
const darkQuery = () => { try { return typeof window.matchMedia === "function" ? window.matchMedia("(prefers-color-scheme: dark)") : null; } catch (_) { return null; } };
/** Préférence mémorisée (true / false / null = pas de choix) ; localStorage indisponible ou refusé (navigation privée) : null. */
const readDarkPref = () => { try { return parseDarkPref(window.localStorage.getItem(DARK_KEY)); } catch (_) { return null; } };
const writeDarkPref = (on) => { try { window.localStorage.setItem(DARK_KEY, on ? "1" : "0"); } catch (_) { /* le choix ne vaut que pour cette fenêtre */ } };

/** Ouvre la fenêtre des slides d'une question : open({quiz, question, attempt?, range?, prefix?, explain?}).
 *  `range` = [a, b] tel que cité dans la note et `prefix` = son préfixe de deck (null = aucun) : l'onglet qui les contient
 *  s'ouvre en premier. Retourne la modale (CQ.ui.modal) ; `false` quand il n'y a rien à montrer (jamais de fenêtre vide) ;
 *  une Promise de l'un des deux si la réponse de /slides n'est pas encore là. `explain: true` (clic sur un lien
 *  de la correction) : ouvre toujours une fenêtre, qui dit pourquoi les slides manquent. */
function open(opts = {}) {
  const { quiz, question, explain = false } = opts;
  if (!quizId(quiz) || !question || !CQ.ui) return false;
  if (explain) return openWindow(opts, null);
  const hit = cache.get(cacheKey(quiz, opts.attempt));
  const ready = (info) => (viewable(info, question) ? openWindow(opts, info) : false);
  return hit && hit.value ? ready(hit.value) : load(quiz, opts.attempt).then(ready);
}

function openWindow({ quiz, question, attempt, range = null, prefix }, loaded) {
  const fill = (...nodes) => body.replaceChildren(...nodes);
  const body = el("div", { class: "sl-body" }, el("p", { class: "sl-msg muted", role: "status" }, "Loading slides…"));
  let closed = false;
  let viewer = null;
  const modal = CQ.ui.modal({ title: "Slides", body, wide: true, actions: [{ label: "Close" }],
    onClose: () => { closed = true; if (viewer) viewer.dispose(); } });
  modal.dialog.classList.add("slides-modal");
  const show = (info) => {
    if (closed) return;
    const qi = info.questions && info.questions[question.id];
    const tabs = tabsFor(qi, info.decks);
    if (!viewable(info, question)) {
      modal.dialog.classList.add("compact");
      fill(el("div", { class: "sl-msg" }, el("p", { class: "sl-big" }, "Slides are not available for this lecture."),
        el("p", { class: "muted" }, unavailableText(info, qi))));
      return;
    }
    viewer = buildViewer({ quiz: quizId(quiz), info, question, tabs, hint: range, prefix, modal });
    fill(viewer.el);
    viewer.start();
  };
  if (loaded) show(loaded); else load(quiz, attempt).then(show);
  return modal;
}

function buildViewer({ quiz, info, question, tabs, hint, prefix, modal }) {
  const decks = new Map(info.decks.map((d) => [d.id, d]));
  const st = { tab: 0, deck: null, lo: 1, hi: 1, cited: [1, 1], zoom: 1, page: 1 };
  const titleEl = modal.dialog.querySelector(".cq-modal-h");
  st.tab = tabForHint(tabs, hint, 0, prefix);

  const deckSel = el("select", { class: "sl-deck", "aria-label": "Slide deck", onchange: () => { st.deck = decks.get(deckSel.value); rebuild(); } });
  const heads = [].concat((question.source_ref && question.source_ref.heading) || []).filter((x) => typeof x === "string").map(plain);
  const context = el("span", { class: "sl-ctx", title: heads.join("; ") }, `Source of ${question.id}${heads.length ? ` · ${heads.map((x) => shortenTitle(x, 40)).join("; ")}` : ""}`);
  const tabBar = el("div", { class: "sl-tabs", role: "tablist", "aria-label": "Cited page ranges" });
  const zoomLabel = el("span", { class: "sl-zoom-l", "aria-live": "polite" }, "100%");
  const pager = el("span", { class: "sl-pager", "aria-live": "polite" });
  const pdfLink = el("a", { class: "btn small ghost sl-pdf", target: "_blank", rel: "noopener" }, "Open PDF at page 1");
  const mkBtn = (label, text, fn) => el("button", { type: "button", class: "btn small ghost", "aria-label": label, title: label, onclick: fn }, text);
  const zoomOut = mkBtn("Zoom out (−)", "−", () => zoomTo(stepZoom(st.zoom, -1)));
  const zoomIn = mkBtn("Zoom in (+)", "+", () => zoomTo(stepZoom(st.zoom, 1)));
  const zoomFit = mkBtn("Fit to width (0)", "Fit", () => zoomTo(1));
  // Pages sombres : seulement quand l'OS est en sombre (le bouton n'existe alors qu'à l'écran) ; la classe `sl-dark` de la fenêtre porte
  // le filtre (slides.css), pour que le bouton puisse l'annuler. Ne touche que les images des pages (ni .sl-ph ni .sl-err).
  const mq = darkQuery();
  st.pref = readDarkPref();
  st.os = !!(mq && mq.matches);
  const darkBtn = el("button", { type: "button", class: "btn small ghost sl-dark-btn", "aria-pressed": "false",
    title: "Show the slide pages in dark colours (your choice is remembered)", onclick: () => { st.pref = !darkPagesOn(st.pref, st.os); writeDarkPref(st.pref); paintDark(); } },
  el("span", { class: "sl-dark-ic", "aria-hidden": "true", html: MOON }), el("span", {}, "Dark pages"));
  const pagesEl = el("div", { class: "sl-pages" });
  const prevBtn = el("button", { type: "button", class: "btn small ghost sl-more", onclick: () => extend(-1) });
  const nextBtn = el("button", { type: "button", class: "btn small ghost sl-more", onclick: () => extend(1) });
  const scroller = el("div", { class: "sl-scroll", tabindex: "0", "aria-label": "Slide pages" }, prevBtn, pagesEl, nextBtn);
  // pages citées mais absentes du deck (écartées par le serveur) : dites, au lieu de disparaître sans un mot
  const qinfo = info.questions && info.questions[question.id];
  const notes = [...droppedNotes(qinfo, info.decks), ...missingNotes(qinfo)];
  const head = el("div", { class: "sl-head" },
    el("div", { class: "sl-row" }, deckSel, context, el("span", { class: "grow" }), pager, pdfLink),
    el("div", { class: "sl-row" }, tabBar, el("span", { class: "grow" }), darkBtn, el("span", { class: "sl-zoom" }, zoomOut, zoomLabel, zoomIn, zoomFit)),
    notes.length ? el("p", { class: "sl-note", role: "note" }, `${notes.join("; ")}.`) : null);
  const root = el("div", { class: "sl-viewer" }, head, scroller);

  const tabInfo = () => tabs[st.tab];
  /** Plage (pages du PDF) de l'onglet pour le deck choisi : celle du serveur pour son premier deck, recalculée à partir
   *  des pages citées pour un autre (page_offset et nombre de pages propres au deck). */
  function rangeFor(tab, deck) {
    const lead = decks.get(tab.group.decks[0]) || deck;
    if (deck.id === lead.id) return tab.range;
    const off = lead.page_offset || 0;
    return clipRange([tab.range[0] - off, tab.range[1] - off], deck.page_offset || 0, deck.pages) || [1, 1];
  }

  const pageUrl = (n) => `${base(quiz)}/${encodeURIComponent(st.deck.id)}/pages/${n}.png?dpi=${dpiFor(st.zoom)}${st.deck.rev ? `&v=${encodeURIComponent(st.deck.rev)}` : ""}`;
  const io = typeof IntersectionObserver === "function" ? new IntersectionObserver((entries) => {
    for (const e of entries) if (e.isIntersecting) { io.unobserve(e.target); loadFigure(e.target); }
  }, { root: scroller, rootMargin: "700px 0px" }) : null;
  let ctl = typeof AbortController === "function" ? new AbortController() : null;   // une par « génération » de pages (voir rebuild)
  let disposed = false;

  function figure(n) {
    const inside = n >= st.cited[0] && n <= st.cited[1];
    const fig = el("figure", { class: `sl-page${inside ? "" : " ext"}`, "data-page": n },
      el("div", { class: "sl-ph" }, el("span", { class: "sl-spin", "aria-hidden": "true" })),
      el("figcaption", { class: "sl-cap" }, `Page ${n}${inside ? "" : " · outside the cited pages"}`));
    if (io) io.observe(fig); else loadFigure(fig);
    return fig;
  }

  /** Charge (ou recharge, après un zoom) l'image d'une page : UNE requête fetch, dont la réponse sert à la fois l'image
   *  (blob) et le message d'erreur — une <img> ne donne pas la raison d'un échec, la redemander coûterait un second rendu. */
  function loadFigure(fig) {
    const n = Number(fig.dataset.page);
    const token = fig.dataset.tok = String(Number(fig.dataset.tok || 0) + 1);
    fig.dataset.req = "1";
    fig.classList.remove("err");
    fig.querySelector(".sl-err")?.remove();
    const mine = ctl;
    fetch(pageUrl(n), { signal: mine ? mine.signal : undefined }).then(async (r) => {
      if (!r.ok) {
        let why = `HTTP ${r.status}`;
        try { why = (await r.json()).error || why; } catch (_) { /* corps non JSON */ }
        throw new Error(why);
      }
      return r.blob();
    }).then((blob) => {
      // une requête plus récente (zoom) a pris le relais, ou la page n'existe plus (autre onglet de plages, fenêtre fermée) :
      // pas d'URL d'objet, personne ne la libérerait
      if (fig.dataset.tok !== token || disposed || !fig.isConnected) return;
      showImage(fig, n, URL.createObjectURL(blob));
    }, (err) => {
      if (fig.dataset.tok !== token || (err && err.name === "AbortError")) return;
      showError(fig, n, err instanceof TypeError ? "network error" : err.message);
    });
  }

  function showImage(fig, n, url) {
    let img = fig.querySelector("img");
    if (!img) {
      img = el("img", { alt: `Slide ${n}`, decoding: "async" });
      img.addEventListener("load", () => { fig.classList.remove("err"); fig.classList.add("done"); });
      img.addEventListener("error", () => showError(fig, n, "the image could not be decoded"));
      fig.prepend(img);
    }
    const old = img.dataset.blob;
    img.dataset.blob = url;
    img.src = url;
    if (old) URL.revokeObjectURL(old);
  }

  function showError(fig, n, why) {
    fig.classList.add("err");
    fig.classList.remove("done");
    fig.querySelector(".sl-err")?.remove();
    fig.append(el("div", { class: "sl-err", role: "alert" }, el("span", {}, `Couldn't render page ${n}${why ? ` (${why})` : ""}.`),
      el("button", { type: "button", class: "btn small", onclick: () => loadFigure(fig) }, "Retry")));
  }

  function releaseImages() {                                  // les blobs d'une page qui disparaît ne servent plus
    for (const img of pagesEl.querySelectorAll("img[data-blob]")) URL.revokeObjectURL(img.dataset.blob);
  }

  function renderTabs() {
    tabBar.replaceChildren(...tabs.map((t, i) => el("button", { type: "button", role: "tab", class: `sl-tab${i === st.tab ? " on" : ""}`,
      "aria-selected": i === st.tab ? "true" : "false", onclick: () => { st.tab = i; rebuild(); } }, t.label)));
  }

  function renderDecks() {
    const candidates = tabInfo().group.decks.map((id) => decks.get(id)).filter(Boolean);
    deckSel.replaceChildren(...candidates.map((d) => el("option", { value: d.id }, d.title)));
    if (!st.deck || !candidates.some((d) => d.id === st.deck.id)) st.deck = candidates[0];
    deckSel.value = st.deck.id;
    deckSel.hidden = candidates.length < 2;
    if (titleEl) titleEl.textContent = st.deck.title;
  }

  function rebuild() {
    renderDecks();
    renderTabs();
    [st.lo, st.hi] = st.cited = rangeFor(tabInfo(), st.deck);
    st.page = st.lo;
    io?.disconnect();
    if (ctl) { ctl.abort(); ctl = new AbortController(); }    // les pages de l'onglet précédent ne sont plus attendues
    releaseImages();
    pagesEl.replaceChildren(...Array.from({ length: st.hi - st.lo + 1 }, (_, i) => figure(st.lo + i)));
    applyZoom();
    scroller.scrollTop = 0;
    paintMore();
    paintPager();
  }

  function extend(dir) {
    const n = dir < 0 ? st.lo - 1 : st.hi + 1;
    if (n < 1 || n > st.deck.pages) return;
    const fig = figure(n);
    if (dir < 0) { st.lo = n; pagesEl.prepend(fig); } else { st.hi = n; pagesEl.append(fig); }
    fig.scrollIntoView({ block: "start" });
    paintMore();
    paintPager();
  }

  function paintMore() {
    prevBtn.hidden = st.lo <= 1;
    nextBtn.hidden = st.hi >= st.deck.pages;
    prevBtn.textContent = `↑ Show previous page (p${st.lo - 1})`;
    nextBtn.textContent = `↓ Show next page (p${st.hi + 1})`;
  }

  function paintPager() {
    pager.textContent = `Page ${st.page} / ${st.deck.pages}`;
    pdfLink.textContent = `Open PDF at page ${st.page}`;
    // `?v=<rev>` comme les pages en PNG : un deck remplacé (`slides add --force`) ne ressort pas du cache du navigateur (5 min)
    pdfLink.href = `${base(quiz)}/${encodeURIComponent(st.deck.id)}.pdf${st.deck.rev ? `?v=${encodeURIComponent(st.deck.rev)}` : ""}#page=${st.page}`;
  }

  function onScroll() {
    const top = scroller.getBoundingClientRect().top + scroller.clientHeight * 0.3;
    let page = st.lo;
    for (const fig of pagesEl.children) if (fig.getBoundingClientRect().top <= top) page = Number(fig.dataset.page);
    if (page !== st.page) { st.page = page; paintPager(); }
  }

  function applyZoom() {
    pagesEl.style.setProperty("--sl-zoom", String(st.zoom));
    zoomLabel.textContent = `${Math.round(st.zoom * 100)}%`;
    zoomOut.disabled = st.zoom <= ZOOMS[0];
    zoomIn.disabled = st.zoom >= ZOOMS[ZOOMS.length - 1];
  }

  function zoomTo(z) {
    if (z === st.zoom) return;
    const dpi = dpiFor(st.zoom);
    st.zoom = z;
    applyZoom();
    if (dpiFor(z) !== dpi) for (const fig of pagesEl.querySelectorAll("figure.sl-page[data-req]")) loadFigure(fig);
  }

  function paintDark() {
    const on = darkPagesOn(st.pref, st.os);
    darkBtn.hidden = !st.os;
    darkBtn.setAttribute("aria-pressed", String(on));
    if (on) modal.dialog.classList.add("sl-dark"); else modal.dialog.classList.remove("sl-dark");
  }

  const onOsScheme = (e) => { st.os = !!(e && e.matches); paintDark(); };
  function onKey(e) {
    if (e.target instanceof Element && e.target.closest("select, input, textarea")) return;
    if (e.key === "+" || e.key === "=") { e.preventDefault(); zoomTo(stepZoom(st.zoom, 1)); }
    else if (e.key === "-") { e.preventDefault(); zoomTo(stepZoom(st.zoom, -1)); }
    else if (e.key === "0") { e.preventDefault(); zoomTo(1); }
  }

  scroller.addEventListener("scroll", () => { clearTimeout(onScroll.t); onScroll.t = setTimeout(onScroll, 60); }, { passive: true });
  root.addEventListener("keydown", onKey);
  if (mq) { if (mq.addEventListener) mq.addEventListener("change", onOsScheme); else if (mq.addListener) mq.addListener(onOsScheme); }
  paintDark();
  return {
    el: root,
    start() { rebuild(); scroller.focus({ preventScroll: true }); },
    dispose() {
      disposed = true; io?.disconnect(); clearTimeout(onScroll.t); if (ctl) ctl.abort(); releaseImages();
      if (mq) { if (mq.removeEventListener) mq.removeEventListener("change", onOsScheme); else if (mq.removeListener) mq.removeListener(onOsScheme); }
    },
  };
}

CQ.slides = { open, canOpen, load, chipsFor };
})();

"use strict";
/* course-quiz — cheatsheet.js : « Add to cheat sheet » (clic droit sur du texte sélectionné dans un quiz, une correction ou
   le chat) et page /c/<slug>/cheatsheet. API serveur : scripts/cheatsheet.py (/api/courses/<slug>/cheatsheet…), contrat dans
   schema.md, « Cheat sheet ».

   Trois parties :
   1. fonctions pures (exportées pour les tests node) : selectionToMarkdown, sheetToHtml, locate, doneMessage… ;
   2. entrée du menu contextuel (CQ.ui.contextMenu.register), envoi de l'extrait, notification « Adding… → Added to … · View · Undo » ;
   3. page du cours (CQ.register) : rendu Markdown + KaTeX, sommaire, édition (PUT avec révision), copie, annulation.

   KaTeX : app.js rend les formules avec `output: "html"`, donc sans MathML ni <annotation encoding="application/x-tex"> :
   la source TeX ne se relit nulle part dans le DOM. patchKatex() enveloppe katex.renderToString (script defer chargé après
   katex et avant le premier rendu) pour poser `data-tex` sur chaque <span class="katex"> ; selectionToMarkdown lit
   l'annotation si elle existe, sinon data-tex. */

(() => {

// ------------------------------------------------------------------ constantes

const MAX_TEXT = 8000;                       // caractères d'un extrait (limite du serveur)
const POLL_MS = 1000;                        // sondage du job
const POLL_MAX_MS = 20 * 60 * 1000;          // au-delà, on rend la main (file d'attente + délai de Claude)
const POLL_MAX_FAILS = 5;                    // erreurs réseau consécutives tolérées
const QID = /^[AB]\d{1,3}$/;
const ATTEMPT = /^([a-z0-9-]+)@\d{8}-\d{6}(?:-\d+)?$/;

// ------------------------------------------------------------------ sélection → Markdown

/* DOM « minimal » : nodeType (1 élément, 3 texte, 11 fragment), nodeName, childNodes, nodeValue, getAttribute(). Aucune autre
   API : la fonction se teste sous node avec un arbre d'objets (tests/test_cheatsheet_js.py). */
const nameOf = (n) => (n && n.nodeName ? String(n.nodeName).toUpperCase() : "");
const attrOf = (n, name) => (n && typeof n.getAttribute === "function" ? n.getAttribute(name) : null);
const kidsOf = (n) => (n && n.childNodes ? Array.from(n.childNodes) : []);
const classesOf = (n) => new Set(String(attrOf(n, "class") || "").split(/\s+/).filter(Boolean));
const textOf = (n) => (!n ? "" : n.nodeType === 3 ? String(n.nodeValue ?? n.data ?? "") : kidsOf(n).map(textOf).join(""));

const BLOCK = new Set(["P", "DIV", "SECTION", "ARTICLE", "HEADER", "FOOTER", "ASIDE", "MAIN", "NAV", "BLOCKQUOTE", "FIGURE",
  "FIGCAPTION", "DETAILS", "SUMMARY", "DL", "DT", "DD", "FORM", "FIELDSET", "ADDRESS", "LABEL"]);
const HEADING = new Set(["H1", "H2", "H3", "H4", "H5", "H6"]);
const SKIP = new Set(["SCRIPT", "STYLE", "BUTTON", "INPUT", "TEXTAREA", "SELECT", "OPTION", "SVG", "TEMPLATE", "NOSCRIPT",
  "IFRAME", "CANVAS", "AUDIO", "VIDEO", "IMG", "HEAD"]);

/** Source TeX d'une formule KaTeX : <annotation encoding="application/x-tex"> (rendu htmlAndMathml), sinon l'attribut
 *  data-tex posé par patchKatex() ; null si on ne la trouve pas. Cherche dans le nœud puis dans ses descendants. */
function texSource(n) {
  if (!n || n.nodeType !== 1) return null;
  if (nameOf(n) === "ANNOTATION" && attrOf(n, "encoding") === "application/x-tex") return textOf(n).trim();
  const own = attrOf(n, "data-tex");
  if (own) return own.trim();
  for (const k of kidsOf(n)) {
    const found = texSource(k);
    if (found) return found;
  }
  return null;
}

/** Texte visible d'une formule dont on n'a pas la source (partie HTML de KaTeX, sans le MathML caché). Ce n'est pas du TeX : un
 *  `$` visible (celui d'un `\$`) reste littéral, donc échappé. */
const katexText = (n) => kidsOf(n).filter((k) => !classesOf(k).has("katex-mathml")).map(textOf).join("").replace(/\$/g, () => "\\$");

function wrapMark(marker, inner) {
  const core = inner.trim();
  if (!core || /\n/.test(core)) return inner;
  return (/^\s/.test(inner) ? " " : "") + marker + core + marker + (/\s$/.test(inner) ? " " : "");
}

function listMarkdown(n, depth) {
  const ordered = nameOf(n) === "OL";
  let number = parseInt(attrOf(n, "start"), 10);
  if (!(number >= 0)) number = 1;
  const lines = [];
  for (const li of kidsOf(n)) {
    const pad = "  ".repeat(depth);
    if (nameOf(li) !== "LI") {                               // texte égaré dans la liste : une puce
      const t = walk(li).replace(/\s*\n+\s*/g, " ").trim();
      if (t) lines.push(`${pad}- ${t}`);
      continue;
    }
    const own = [];
    const nested = [];
    for (const c of kidsOf(li)) {
      const tag = nameOf(c);
      if (tag === "UL" || tag === "OL") nested.push(listMarkdown(c, depth + 1));
      else own.push(c);
    }
    const head = joinKids(own);
    lines.push(`${pad}${ordered ? `${number++}. ` : "- "}${head.replace(/\s*\n+\s*/g, " ").trim()}`, ...nested.filter(Boolean));
  }
  return lines.join("\n");
}

function tableMarkdown(n) {
  const rows = [];
  const collect = (node) => {
    for (const c of kidsOf(node)) {
      const tag = nameOf(c);
      if (tag === "TR") rows.push(kidsOf(c).filter((x) => ["TD", "TH"].includes(nameOf(x))));
      else if (tag !== "TABLE") collect(c);
    }
  };
  collect(n);
  const cell = (c) => walk(c).replace(/\s*\n+\s*/g, " ").replace(/\|/g, "\\|").trim();
  const lines = rows.map((r) => `| ${r.map(cell).join(" | ")} |`);
  if (!lines.length) return "";
  lines.splice(1, 0, `| ${rows[0].map(() => "---").join(" | ")} |`);
  return lines.join("\n");
}

/** La ligne d'option contient-elle la pastille « vraie » (`.opt-truth.t`) ? */
const hasCorrectBadge = (n) => kidsOf(n).some((k) => {
  const c = classesOf(k);
  return (c.has("opt-truth") && c.has("t")) || hasCorrectBadge(k);
});

function element(n) {
  const tag = nameOf(n);
  const cls = classesOf(n);
  if (cls.has("katex-display")) {                            // formule hors texte
    const tex = texSource(n);
    return `\n\n${tex ? `$$${tex}$$` : katexText(n).trim()}\n\n`;
  }
  if (cls.has("katex")) {
    const tex = texSource(n);
    return tex ? `$${tex}$` : katexText(n);
  }
  if (cls.has("katex-mathml")) return "";                    // MathML caché d'une formule coupée : la partie HTML suffit
  // Pastilles de slides (slides.js remplace le texte « Reread: … » par des <button class="sl-chip"> : ignorés comme tout bouton,
  // la ligne partait en « Reread: » tout court). Le texte visible de la pastille reste ; son séparateur aria-hidden aussi.
  if (cls.has("sl-sep")) return " · ";
  if (cls.has("sl-chip")) return joinKids(kidsOf(n));
  if (tag === "CODE" && cls.has("tex")) return textOf(n);   // repli sans KaTeX : le texte contient déjà ses $…$
  if (cls.has("q-head")) return "";                          // en-tête de carte (id, type, points, note) : du repérage, pas du contenu
  // Texte réservé aux lecteurs d'écran (« chosen, incorrect. » devant chaque option d'un QCM corrigé) et légende des pastilles
  // Vrai / Faux (aria-hidden, donc absentes de l'extrait : la légende n'expliquerait plus rien) : du bruit pour la feuille.
  if (cls.has("sr-only") || cls.has("opt-legend")) return "";
  // Compteur de mots du champ de réponse d'une question ouverte (« 0 / 130 words ») : de l'interface, pas du contenu
  if (cls.has("counter")) return "";
  // Ligne d'option d'un QCM corrigé : la coche ✓ (ou l'ancienne pastille Vrai) est aria-hidden, absente de l'extrait, donc ce qui dit
  // qu'une option est une bonne réponse serait perdu ; une option juste le dit en clair. Sélection partielle sans la ligne : rien.
  if (cls.has("opt-row")) {
    const text = joinKids(kidsOf(n)).trim();
    if (!cls.has("opt-yes") && !hasCorrectBadge(n)) return `\n\n${text}\n\n`;
    const cut = text.indexOf("\n");                                // sur la première ligne (l'option), avant son retour éventuel
    const mark = " *(correct option)*";
    return `\n\n${cut < 0 ? text + mark : text.slice(0, cut) + mark + text.slice(cut)}\n\n`;
  }
  if (SKIP.has(tag) || attrOf(n, "hidden") !== null || attrOf(n, "aria-hidden") === "true") return "";
  if (/display\s*:\s*none/i.test(String(attrOf(n, "style") || ""))) return "";
  const inner = () => joinKids(kidsOf(n));
  if (tag === "P" && cls.has("src")) return `\n\n${linesOf(kidsOf(n))}\n\n`;
  if (cls.has("math-display")) return `\n\n${inner().trim()}\n\n`;
  switch (tag) {
    case "BR": return "\n";
    case "HR": return "\n\n";
    case "UL": case "OL": return `\n\n${listMarkdown(n, 0)}\n\n`;
    case "LI": return `\n- ${inner().replace(/\s*\n+\s*/g, " ").trim()}`;
    case "PRE": return `\n\n\`\`\`\n${textOf(n).replace(/\n+$/, "")}\n\`\`\`\n\n`;
    case "CODE": {
      const t = textOf(n);
      return t ? (t.includes("`") ? `\`\` ${t} \`\`` : `\`${t}\``) : "";
    }
    case "STRONG": case "B": return wrapMark("**", inner());
    case "EM": case "I": return wrapMark("*", inner());
    case "MARK": return wrapMark("==", inner());
    case "TABLE": return `\n\n${tableMarkdown(n)}\n\n`;
    case "TD": case "TH": return `${inner().replace(/\s*\n+\s*/g, " ").trim()} `;
    case "TR": return `\n${inner().trim()}\n`;
    default:
      if (HEADING.has(tag)) return `\n\n${wrapMark("**", inner().replace(/\s*\n+\s*/g, " "))}\n\n`;
      if (BLOCK.has(tag)) return `\n\n${inner().trim()}\n\n`;
      return inner();
  }
}

/** Texte d'un nœud texte : espaces normalisés, et `$` → `\$`. Dans le DOM de l'application un `$` nu est toujours un signe
 *  dollar littéral (md() transforme les formules en <span class="katex"> / <code class="tex"> et `\$` en `$`) ; recopié tel quel
 *  dans la feuille, il ouvrirait une formule (« ($30 bn) … $33 bn » deviendrait du TeX). Les formules ont leur propre chemin
 *  (annotation, data-tex, code.tex : texSource / textOf), qui ne passe pas ici. */
const plainText = (n) => String(n.nodeValue ?? n.data ?? "").replace(/\u00a0/g, " ").replace(/[\t\n\r\f ]+/g, " ").replace(/\$/g, () => "\\$");

/** Markdown des nœuds frères mis bout à bout. Deux ÉLÉMENTS voisins sans rien entre eux (« Theme: … » puis « Reread: … », « ✓ »
 *  puis « c) », un score après son critère) sont des boîtes distinctes à l'écran (flex, marges) mais se colleraient dans le texte :
 *  on glisse une espace entre eux. Un nœud texte entre deux éléments (espace comprise) ne change rien. */
function joinKids(nodes) {
  let out = "";
  let prevElement = false;
  for (const k of nodes) {
    const piece = walk(k);
    if (!piece) continue;
    const isElement = !!k && k.nodeType === 1;
    if (prevElement && isElement && /\S$/.test(out) && /^\S/.test(piece)) out += " ";
    out += piece;
    prevElement = isElement;
  }
  return out;
}

/** Une ligne par boîte : la source d'une carte de correction (`p.src`) a « Theme: … » puis « Reread: … », deux boîtes à l'écran qui
 *  ne forment pas une phrase. */
function linesOf(nodes) {
  return nodes.map(walk).map((t) => t.trim()).filter(Boolean).join("\n");
}

function walk(n) {
  if (!n) return "";
  switch (n.nodeType) {
    case 3: return plainText(n);
    case 1: return element(n);
    case 9: case 11: return joinKids(kidsOf(n));
    default: return "";
  }
}

/** Markdown d'une sélection (fragment issu de range.cloneContents(), ou n'importe quel nœud) : paragraphes → lignes,
 *  listes → puces, gras / italique / code conservés, formules KaTeX → `$…$` (`$$…$$` hors texte) lues dans l'annotation TeX
 *  ou data-tex, boutons, icônes et en-têtes de carte (.q-head) ignorés. Texte tronqué aux espaces ; "" si rien d'utile. Ne limite PAS la longueur. */
function selectionToMarkdown(fragment) {
  return tidy(walk(fragment));
}

const tidy = (text) => text
  .replace(/\u00a0/g, " ")
  .replace(/[ \t]+$/gm, "")
  .replace(/(?<=\S) {2,}(?=\S)/g, " ")
  .replace(/\n{3,}/g, "\n\n")
  .trim();

// ------------------------------------------------------------------ feuille → HTML

const slugify = (s) => String(s || "").normalize("NFKD").replace(/[\u0300-\u036f]/g, "").toLowerCase()
  .replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "") || "section";

const ITEM = /^(\s*)([-*+]|\d+[.)])\s+(.*)$/;

/** Puces imbriquées (indentation) → <ul>/<ol> ; `items` = [{indent, ordered, text}]. */
function listHtml(items, mdInline) {
  let html = "";
  const stack = [];
  for (const it of items) {
    const tag = it.ordered ? "ol" : "ul";
    while (stack.length && it.indent < stack[stack.length - 1].indent) html += `</li></${stack.pop().tag}>`;
    let top = stack[stack.length - 1];
    if (top && it.indent === top.indent && top.tag !== tag) {      // « 1. » après une puce (ou l'inverse) : nouvelle liste
      html += `</li></${stack.pop().tag}>`;
      top = stack[stack.length - 1];
    }
    if (!top || it.indent > top.indent) {
      html += `<${tag}>`;
      stack.push({ indent: it.indent, tag });
    } else {
      html += "</li>";
    }
    html += `<li>${mdInline(it.text)}`;
  }
  while (stack.length) html += `</li></${stack.pop().tag}>`;
  return html;
}

/** Indice de la ligne qui referme le `$$` ouvert à la ligne `from` (la première suivante qui contient `$$`), ou -1. La recherche
 *  s'arrête à un titre ou à une clôture de code : un `$$` jamais refermé ne doit pas avaler le reste de la feuille. */
function closingDisplay(lines, from) {
  for (let j = from + 1; j < lines.length; j++) {
    if (lines[j].includes("$$")) return j;
    if (/^#{1,6}\s/.test(lines[j]) || lines[j].trim().startsWith("```")) return -1;
  }
  return -1;
}

/** {level, text} si `line` est un titre Markdown (`#`…`######` puis une espace), sinon null ; le texte est sans espaces de bord
 *  ni `#` de fermeture. Pas de regex à capture paresseuse : `^(#{1,6})\s+(.*?)\s*#*\s*$` est cubique sur une ligne qui contient
 *  une longue suite d'espaces (≈ 1 s à 1 600 espaces, des heures à 8 000 : l'onglet de la feuille se figeait). Ici : une
 *  ouverture sans ambiguïté, `trim` et une boucle, donc temps linéaire (miroir de parse_heading, scripts/cheatsheet.py). */
function parseHeading(line) {
  const open = /^(#{1,6})\s/.exec(line);
  if (!open) return null;
  let text = line.slice(open[0].length).trim();
  let end = text.length;
  while (end > 0 && text[end - 1] === "#") end--;
  text = text.slice(0, end).trim();
  return { level: open[1].length, text };
}

/** Feuille Markdown → {html, toc}. app.js md() ne connaît pas les titres : on les traite ici (`#`, `##` → <h2>, `###` → <h3>…,
 *  `toc` = les titres `#` et `##`), les puces imbriquées aussi ; le reste (paragraphes, tableaux, **gras**, *italique*, $…$,
 *  $$…$$) passe par md(), qui échappe tout le HTML : rien de ce que contient la feuille n'est injecté tel quel.
 *  h = {md, mdInline, esc} (CQ.h). */
function sheetToHtml(markdown, h) {
  const { md, mdInline, esc } = h;
  const lines = String(markdown || "").replace(/\r\n?/g, "\n").split("\n");
  const out = [];
  const toc = [];
  const seen = new Map();
  let para = [];
  const flush = () => { if (para.length) { out.push(md(para.join("\n"))); para = []; } };
  const idFor = (text) => {
    const base = `cs-${slugify(text)}`;
    const n = (seen.get(base) || 0) + 1;
    seen.set(base, n);
    return n === 1 ? base : `${base}-${n}`;
  };
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    const t = line.trim();
    if (!t) { flush(); continue; }
    if (t.startsWith("```")) {                                // bloc de code : tel quel (échappé)
      flush();
      const code = [];
      for (i++; i < lines.length && !lines[i].trim().startsWith("```"); i++) code.push(lines[i]);
      out.push(`<pre class="cs-code"><code>${esc(code.join("\n"))}</code></pre>`);
      continue;
    }
    const heading = parseHeading(line);
    if (heading && heading.text) {
      flush();
      const { level, text } = heading;
      const id = idFor(text);
      const tag = level <= 2 ? "h2" : level === 3 ? "h3" : "h4";
      const html = mdInline(text);
      out.push(`<${tag} id="${id}" class="cs-h">${html}</${tag}>`);
      if (level <= 2) toc.push({ id, level, text, html });
      continue;
    }
    if (ITEM.test(line)) {
      flush();
      const items = [];
      for (; i < lines.length; i++) {
        const m = ITEM.exec(lines[i]);
        if (m) { items.push({ indent: m[1].replace(/\t/g, "    ").length, ordered: /\d/.test(m[2]), text: m[3] }); continue; }
        if (!lines[i].trim() && i + 1 < lines.length && ITEM.test(lines[i + 1])) continue;      // ligne vide entre deux puces
        if (/^\s{2,}\S/.test(lines[i]) && items.length) { items[items.length - 1].text += ` ${lines[i].trim()}`; continue; }
        break;
      }
      i--;
      out.push(listHtml(items, mdInline));
      continue;
    }
    if (t.startsWith("$$") && t.indexOf("$$", 2) < 0) {       // formule hors texte sur plusieurs lignes : un seul bloc pour md()
      const end = closingDisplay(lines, i);
      if (end > i) {
        para.push(lines.slice(i, end + 1).join("\n"));
        i = end;
        continue;
      }                                                       // jamais refermé : une ligne ordinaire, la suite se lit normalement
    }
    para.push(line);
  }
  flush();
  return { html: out.join(""), toc };
}

// ------------------------------------------------------------------ cours et source d'un extrait

/** Cours et source de l'extrait sélectionné. env = {inChat, page: {name, ctx}, chat: contexte du chat | null, qid, nav} avec
 *  nav = {findCourse(slug), courseOfQuiz(quizId) → [cours, quiz] | null, courseByKey(key)}.
 *  → {slug, name, source: {where, quiz_id?, attempt_id?, question_id?}} ou null (pas de cours : pas d'entrée de menu). */
function locate(env) {
  const { inChat, nav } = env;
  const ctx = (inChat ? env.chat : (env.page || {}).ctx) || {};
  const name = inChat ? "chat" : (env.page || {}).name;
  let quizId = null, attemptId = null, course = null;
  if (inChat) {
    if (ctx.quiz_id) quizId = String(ctx.quiz_id);
    if (ctx.attempt_id) attemptId = String(ctx.attempt_id);
  } else if (name === "take") {
    quizId = ctx.quiz_id ? String(ctx.quiz_id) : null;
  } else if (name === "results") {
    attemptId = ctx.attempt_id ? String(ctx.attempt_id) : null;
  } else if (["course", "themes", "cheatsheet"].includes(name) && ctx.slug) {
    course = nav.findCourse(String(ctx.slug));
  }
  const fromAttempt = attemptId && ATTEMPT.exec(attemptId);
  if (fromAttempt && !quizId) quizId = fromAttempt[1];
  if (!course && quizId) course = (nav.courseOfQuiz(quizId) || [])[0] || null;
  if (!course && inChat && ctx.course_key) course = nav.courseByKey(String(ctx.course_key));
  if (!course || !course.slug) return null;
  const qid = [env.qid, inChat ? ctx.question_id : null].find((x) => typeof x === "string" && QID.test(x)) || null;
  const source = { where: inChat ? "chat" : name === "results" ? "correction" : "quiz" };
  if (quizId) source.quiz_id = quizId;
  if (fromAttempt) source.attempt_id = attemptId;
  if (qid) source.question_id = qid;
  return { slug: course.slug, name: course.name || course.slug, source };
}

/** Message de fin d'un job réussi → {text, canUndo}. */
function doneMessage(job) {
  if (job.changed === false) return { text: "Already on the cheat sheet — nothing added", canUndo: false };
  if (job.fallback) return { text: "Added to “Inbox” — Claude's rewrite was discarded to protect your sheet", canUndo: true };
  return { text: job.section ? `Added to “${job.section}”` : "Added to the cheat sheet", canUndo: true };
}

const escAttr = (s) => String(s).replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

/** Ajoute data-tex (source TeX échappée) au premier <span class="katex"> du HTML rendu par KaTeX. Le remplacement est une
 *  fonction : une chaîne de remplacement interpréterait `$&`, `$$`, `` $` `` et `$'` présents dans la source TeX. */
const withSource = (html, src) => (typeof html === "string"
  ? html.replace('<span class="katex"', () => `<span class="katex" data-tex="${escAttr(src)}"`) : html);

/** Liste de nœuds sans valeur vide (null, false, undefined, « »). replaceChildren(...liste) convertit un null en texte « null » :
 *  l'en-tête de cours d'app.js (CQ.h.courseHead) contient des éléments facultatifs (bannière « archivé »…). */
const compact = (list) => (Array.isArray(list) ? list.filter(Boolean) : []);

if (typeof module !== "undefined") {
  module.exports = { selectionToMarkdown, rangeMarkdown, sheetToHtml, listHtml, locate, doneMessage, withSource, slugify, texSource, compact, MAX_TEXT };
}
if (typeof window === "undefined" || typeof document === "undefined" || !window.CQ) return;

// ------------------------------------------------------------------ navigateur
const CQ = window.CQ;
const { el, md, mdInline, esc, toast } = CQ.h;
const apiUrl = (slug, tail = "") => `/api/courses/${encodeURIComponent(slug)}/cheatsheet${tail}`;

/** fetch qui ne lève pas sur un statut HTTP (api() d'app.js perd le statut : on a besoin du 409). */
async function call(method, url, body) {
  const opts = { method, headers: {} };
  if (body !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const r = await fetch(url, opts);
  let data = null;
  try { data = await r.json(); } catch (_) { /* corps vide */ }
  return { status: r.status, ok: r.ok, data: data || {} };
}
const errorOf = (r) => (r.data && r.data.error) || `HTTP ${r.status}`;

function patchKatex() {
  const k = window.katex;
  if (!k || typeof k.renderToString !== "function" || k.renderToString.csPatched) return;
  const original = k.renderToString;
  const patched = function (src, opts) { return withSource(original.apply(this, arguments), src); };
  patched.csPatched = true;
  k.renderToString = patched;
}
patchKatex();

// ---------------------------------------------------------------- notifications

let notesBox = null;
function notify() {
  if (!notesBox || !notesBox.isConnected) {
    notesBox = el("div", { class: "cs-notes", role: "status", "aria-live": "polite" });
    document.body.append(notesBox);
  }
  const msg = el("span", { class: "cs-note-msg" });
  const acts = el("span", { class: "cs-note-acts" });
  const note = el("div", { class: "cs-note busy" }, el("span", { class: "cs-dot", "aria-hidden": "true" }), msg, acts);
  notesBox.append(note);
  let timer = 0;
  const api = {
    close() { clearTimeout(timer); note.remove(); },
    /** state : "busy" | "ok" | "err" ; actions : [{label, href?, onClick?}] ; ttl (ms) : fermeture automatique (0 = jamais) ;
     *  detail : infobulle du message. */
    set(state, text, actions = [], ttl = 0, detail = "") {
      clearTimeout(timer);
      note.className = `cs-note ${state}`;
      msg.textContent = text;
      msg.title = detail;                                   // précision en infobulle (le texte dit déjà l'essentiel)
      acts.replaceChildren(...actions.map((a) => (a.href
        ? el("a", { class: "cs-act", href: a.href }, a.label)
        : el("button", { class: "cs-act", type: "button", onclick: a.onClick }, a.label))),
      el("button", { class: "cs-act cs-x", type: "button", "aria-label": "Dismiss", title: "Dismiss", onclick: api.close }, "✕"));
      if (ttl) {
        const arm = () => { timer = setTimeout(api.close, ttl); };
        note.onmouseenter = () => clearTimeout(timer);
        note.onmouseleave = arm;
        arm();
      }
    },
  };
  return api;
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
let refreshPage = null;                                       // posé par la page de la feuille : recharge son contenu
let refreshHeader = null;                                     // posé par la page de la feuille : remet son en-tête de cours à jour (sans toucher à l'éditeur)
let stopVisibility = null;                                    // retire l'écouteur visibilitychange de la page de la feuille affichée
const keptEdits = new Map();                                  // slug → {base, draft} : texte en cours d'édition, jamais enregistré

function changed(slug, revision) {
  CQ.emit("cheatsheet:update", { slug, revision });
  if (refreshPage) refreshPage(slug);
}

async function undoAdd(note, slug, job) {
  note.set("busy", "Undoing…");
  try {
    const r = await call("POST", apiUrl(slug, "/undo"), { revision: job.revision });
    if (!r.ok) {
      note.set("err", r.status === 409 ? "Can't undo: the cheat sheet changed since. Open the cheat sheet to undo or edit." : errorOf(r),
        [{ label: "View", href: CQ.nav.cheatsheetUrl(slug) }]);
      return;
    }
    note.set("ok", "Removed from the cheat sheet.", [{ label: "View", href: CQ.nav.cheatsheetUrl(slug) }], 6000);
    changed(slug, r.data.revision);
  } catch (err) {
    note.set("err", `Couldn't undo: ${err.message}`);
  }
}

/** Envoie l'extrait puis suit le job (sondage) en mettant la notification à jour. */
async function addToSheet({ slug, name, source }, text) {
  const note = notify();
  note.set("busy", "Adding to cheat sheet…");
  try {
    const r = await call("POST", apiUrl(slug, "/add"), { text, source });
    if (!r.ok) { note.set("err", errorOf(r)); return; }
    const id = r.data.job.id;
    const started = Date.now();
    let fails = 0;
    for (;;) {
      await sleep(POLL_MS);
      if (Date.now() - started > POLL_MAX_MS) { note.set("err", "Still waiting for Claude: check the cheat sheet page later.", [{ label: "View", href: CQ.nav.cheatsheetUrl(slug) }]); return; }
      let job;
      try {
        const p = await call("GET", apiUrl(slug, `/jobs/${id}`));
        if (p.status === 404) { note.set("err", "Lost track of this addition (the server restarted?). Check the cheat sheet.", [{ label: "View", href: CQ.nav.cheatsheetUrl(slug) }]); return; }
        if (!p.ok) throw new Error(errorOf(p));
        job = p.data;
        fails = 0;
      } catch (err) {
        if (++fails >= POLL_MAX_FAILS) { note.set("err", `Lost connection to the server: ${err.message}`); return; }
        continue;
      }
      if (job.state === "queued") {
        note.set("busy", job.ahead > 1 ? `Waiting for ${job.ahead} earlier additions…`
          : job.ahead === 1 ? "Waiting for the previous addition…" : "Adding to cheat sheet…");
      } else if (job.state === "running") {
        note.set("busy", "Adding to cheat sheet…");
      } else if (job.state === "failed") {
        note.set("err", `Couldn't add to the cheat sheet: ${job.error || "unknown error"}`);
        return;
      } else if (job.state === "done") {
        const done = doneMessage(job);
        const actions = [{ label: "View", href: CQ.nav.cheatsheetUrl(slug) }];
        if (done.canUndo) actions.push({ label: "Undo", onClick: () => undoAdd(note, slug, job) });
        // repli Inbox : la notification dit déjà « Added to “Inbox” — … discarded » ; la raison précise (nombre de lignes…) est son
        // infobulle. Un second message (toast central) répétait la même chose et cachait la barre de soumission.
        note.set("ok", `${done.text} · ${name}`, actions, 12000, job.fallback && job.note ? job.note : "");
        changed(slug, job.revision);
        return;
      }
    }
  } catch (err) {
    note.set("err", `Couldn't add to the cheat sheet: ${err.message}`);
  }
}

// ---------------------------------------------------------------- clic droit

const navAdapter = () => ({
  findCourse: (slug) => CQ.nav.findCourse(slug),
  courseOfQuiz: (id) => CQ.nav.courseOfQuiz(id),
  courseByKey: (key) => ((CQ.nav.get() || {}).courses || []).find((c) => c.key === key) || null,
});

/** Markdown d'une Range : une sélection entièrement DANS une formule vaut la formule entière (cloneContents ne renverrait
 *  que des morceaux de KaTeX sans leur enveloppe) ; sinon le fragment cloné (une formule coupée garde son enveloppe et son data-tex).
 *  Dans une formule hors texte (`.katex-display`), y compris quand c'est ce conteneur-là qui est l'ancêtre commun (la sélection
 *  ne contient alors que son `.katex`), l'extrait reste en `$$…$$` : `closest(".katex")` ne le trouve pas depuis le conteneur. */
function rangeMarkdown(range) {
  const anc = range.commonAncestorContainer;
  const host = anc && anc.nodeType === 1 ? anc : anc && anc.parentElement;
  const display = host && host.closest && host.closest(".katex-display");
  if (display) return selectionToMarkdown(display);
  const inside = host && host.closest && host.closest(".katex");
  if (inside) return selectionToMarkdown(inside);
  // Sélection qui ne couvre que la ligne source (« Theme: … Reread: … ») : l'ancêtre commun est le `p.src` lui-même, cloneContents rend ses
  // deux boîtes SANS lui ; sans cette règle elles se recolleraient en une phrase.
  if (host && host.nodeName === "P" && classesOf(host).has("src")) return tidy(linesOf(kidsOf(range.cloneContents())));
  const tex = host && host.closest && host.closest("code.tex");
  if (tex) return tex.textContent.trim();
  return selectionToMarkdown(range.cloneContents());
}

const shorten = (s, n = 28) => (s.length > n ? `${s.slice(0, n - 1)}…` : s);

function provide({ target, selection, selectionRange }) {
  if (!selection || !selection.trim() || !selectionRange || !target || !target.closest) return null;
  const inChat = !!target.closest("#drawer");
  const region = document.getElementById(inChat ? "drawer" : "app");
  if (!region || (!inChat && !target.closest("#app")) || !region.contains(selectionRange.commonAncestorContainer)) return null;
  const anc = selectionRange.commonAncestorContainer;
  const host = anc.nodeType === 1 ? anc : anc.parentElement;
  const card = host && host.closest ? host.closest("section.qq, section.ann") : null;
  const found = locate({ inChat, page: CQ.page, chat: inChat && CQ.chat ? CQ.chat.context() : null,
    qid: card && card.id, nav: navAdapter() });
  if (!found) return null;
  const text = rangeMarkdown(selectionRange);
  if (!text) return null;
  if (text.length > MAX_TEXT) {
    return [{ label: "Add to cheat sheet", hint: `selection too long (${text.length} / ${MAX_TEXT})`, disabled: true }];
  }
  return [{ label: "Add to cheat sheet", hint: shorten(found.name), onSelect: () => addToSheet(found, text) }];
}
if (CQ.ui && CQ.ui.contextMenu) CQ.ui.contextMenu.register(provide);       // ui.js absent ou en erreur : la page de la feuille reste disponible

// ---------------------------------------------------------------- page /c/<slug>/cheatsheet

const when = (iso) => (iso ? CQ.h.dateFr(iso) : "—");

/** Flèche de retour (icône seule) : celle d'app.js (CQ.h.back) si elle existe, sinon une flèche de texte de même classe. */
const backLink = (href, label) => (typeof CQ.h.back === "function" ? CQ.h.back(href, label)
  : el("a", { class: "back", href, "aria-label": `Back to ${label}`, title: label }, "←"));

/** En-tête de cours : celui de la page du cours si app.js l'expose (CQ.h.courseHead), sinon un en-tête équivalent
    (flèche de retour, deux onglets Quizzes / Themes, la feuille est l'icône « active » à droite). */
function courseHeader(c) {
  if (typeof CQ.h.courseHead === "function") return compact(CQ.h.courseHead(c, "cheatsheet"));
  return [
    backLink("/", "Home"),
    el("div", { class: "over" }, [c.semester, "course"].filter(Boolean).join(" · ")),
    el("h1", { class: "t" }, c.name),
    el("div", { class: "tabbar" },
      el("nav", { class: "pills", "aria-label": "Course sections" },
        el("a", { href: CQ.nav.courseUrl(c.slug) }, "Quizzes"), el("a", { href: CQ.nav.themesUrl(c.slug) }, "Themes")),
      el("a", { class: "sheet-ico on", href: CQ.nav.cheatsheetUrl(c.slug), title: "Cheat sheet", "aria-label": "Cheat sheet", "aria-current": "page" }, "▤")),
  ];
}

async function viewSheet(app, ctx) {
  const slug = ctx.slug;
  const c = CQ.nav.findCourse(slug);
  if (!c) {
    document.title = "Course not found — course-quiz";
    app.replaceChildren(el("div", { class: "page" }, backLink("/", "Home"),
      el("div", { class: "empty" }, `Course not found: "${slug}".`)));
    return;
  }
  document.title = `Cheat sheet — ${c.name}`;
  const S = { data: null, editing: false, base: 0, draft: "", conflict: null, busy: false, error: null, restored: false };
  // La page est redessinée par l'archivage du cours (setArchived → route()) ou par CQ.nav.reroute() : le texte déjà saisi mais pas
  // enregistré revient dans l'éditeur, avec la révision sur laquelle il était fondé (une feuille changée entre-temps → 409 à
  // l'enregistrement, et l'éditeur propose de garder ou d'écraser : rien ne se perd en silence).
  const kept = keptEdits.get(slug);
  if (kept) Object.assign(S, { editing: true, base: kept.base, draft: kept.draft, restored: true });
  const root = el("div", { class: "page cs-page" });
  app.replaceChildren(root);
  let timer = 0;
  const alive = () => root.isConnected;

  async function load({ quiet = false } = {}) {
    try {
      const r = await call("GET", apiUrl(slug));
      if (!r.ok) throw new Error(errorOf(r));
      if (!alive()) return;
      S.data = r.data;
      S.error = null;
    } catch (err) {
      if (!alive()) return;
      S.error = err.message;
    }
    if (!(S.editing && quiet)) draw();            // pas de redessin sous les doigts : le textarea garderait ni focus ni curseur
    clearTimeout(timer);
    if (S.data && S.data.pending > 0) timer = setTimeout(() => { if (alive()) load({ quiet: true }); }, 2000);   // suit les ajouts en cours
  }
  refreshPage = (s) => { if (s === slug && alive()) load({ quiet: true }); };
  // Un seul écouteur à la fois : viewSheet est rappelé à chaque réaffichage de la page (archivage, CQ.nav.reroute), et
  // l'ancien écouteur ne se serait retiré qu'au prochain changement de visibilité.
  if (stopVisibility) stopVisibility();
  const onVisible = () => {
    if (!alive()) { document.removeEventListener("visibilitychange", onVisible); return; }
    if (!document.hidden && !S.editing) load({ quiet: true });
  };
  stopVisibility = () => document.removeEventListener("visibilitychange", onVisible);
  document.addEventListener("visibilitychange", onVisible);

  const button = (label, onclick, opts = {}) => el("button", { type: "button", class: `btn small ${opts.solid ? "solid" : "ghost"}`,
    disabled: !!opts.disabled, title: opts.title || null, onclick }, label);

  async function save(revision) {
    S.busy = true; draw();
    try {
      const r = await call("PUT", apiUrl(slug), { markdown: S.draft, revision });
      if (r.status === 409) { S.conflict = r.data; return; }
      if (!r.ok) throw new Error(errorOf(r));
      S.data = r.data; S.editing = false; S.conflict = null; S.error = null; S.restored = false;
      keptEdits.delete(slug);
      toast("Cheat sheet saved.");
    } catch (err) {
      S.error = err.message;
    } finally {
      S.busy = false; draw();
    }
  }

  /** « Undo last change » : envoie la révision AFFICHÉE (un ajout terminé ou une édition faite ailleurs depuis le chargement
   *  → 409, la page se recharge et rien n'est défait : on n'annule jamais ce que l'étudiant n'a pas vu). */
  async function undoLast() {
    S.busy = true; draw();
    try {
      const r = await call("POST", apiUrl(slug, "/undo"), { revision: S.data.revision });
      if (r.status === 409) {
        if (typeof r.data.markdown === "string") S.data = r.data; else await load({ quiet: true });
        throw new Error(r.data.external_edit
          ? "The cheat sheet was edited outside the app since its last change here, so nothing was undone. Save an edit (or add something) first: that keeps a restore point."
          : typeof r.data.markdown === "string"
            ? "The cheat sheet changed since you opened this page: it was reloaded and nothing was undone. Check it, then undo again if you still want to."
            : "Nothing to undo.");
      }
      if (!r.ok) throw new Error(errorOf(r));
      S.data = r.data; S.error = null;
      toast("Last change undone.");
    } catch (err) {
      S.error = err.message;
    } finally {
      S.busy = false; draw();
    }
  }

  const copyMarkdown = async (text) => toast((CQ.ui && CQ.ui.copy && (await CQ.ui.copy(text))) ? "Markdown copied." : "Copy failed.", false);

  function editor() {
    const area = el("textarea", { class: "cs-edit", spellcheck: "false", "aria-label": "Cheat sheet (Markdown)", rows: "24" });
    area.value = S.draft;
    area.addEventListener("input", () => { S.draft = area.value; keptEdits.set(slug, { base: S.base, draft: S.draft }); });
    area.addEventListener("keydown", (e) => { if ((e.ctrlKey || e.metaKey) && e.key === "Enter") { e.preventDefault(); save(S.conflict ? S.conflict.revision : S.base); } });
    const parts = [];
    if (S.restored && !S.conflict) {
      parts.push(el("div", { class: "cs-alert", role: "status" }, "Restored your unsaved edit. Save it, or cancel to drop it."));
    }
    if (S.conflict) {
      parts.push(el("div", { class: "cs-alert", role: "alert" },
        el("b", {}, "The cheat sheet changed elsewhere since you opened it."),
        " An addition may have finished, or it was edited in another tab. Your text is kept below.",
        el("div", { class: "cs-alert-acts" },
          button("Overwrite with my version", () => save(S.conflict.revision), { solid: true, disabled: S.busy }),
          button("Discard mine, show the latest", () => { S.data = S.conflict; S.editing = false; S.conflict = null; S.restored = false; keptEdits.delete(slug); draw(); }, { disabled: S.busy }),
          button("Copy my text", () => copyMarkdown(S.draft)))));
    }
    parts.push(area,
      el("div", { class: "cs-edit-acts" },
        button("Save", () => save(S.conflict ? S.conflict.revision : S.base), { solid: true, disabled: S.busy || !!S.conflict, title: "Ctrl+Enter" }),
        button("Cancel", () => { S.editing = false; S.conflict = null; S.restored = false; keptEdits.delete(slug); draw(); }, { disabled: S.busy }),
        el("span", { class: "muted" }, "Markdown: ## headings, - bullets, $…$ formulas. The previous version stays available with “Undo last change”.")));
    return parts;
  }

  function viewer(markdown) {
    if (!markdown.trim()) {
      return el("div", { class: "cs-empty" }, el("h2", {}, "Your cheat sheet is empty"),
        el("p", {}, "Select any text in a quiz question, a correction or the chat, right-click, and choose ",
          el("b", {}, "Add to cheat sheet"), ". Claude files it under the right heading here, as short bullet points."),
        el("p", { class: "muted" }, "You can also write it yourself with Edit."));
    }
    const { html, toc } = sheetToHtml(markdown, { md, mdInline, esc });
    const doc = el("article", { class: "cs-doc md", html });
    if (toc.length < 2) return doc;
    return el("div", { class: "cs-wrap" }, doc,
      el("nav", { class: "cs-toc", "aria-label": "Sections of the cheat sheet" }, el("h2", {}, "Contents"),
        el("ol", {}, toc.map((t) => el("li", {}, el("a", { href: `#${t.id}`, html: t.html }))))));
  }

  let headerNodes = [];
  // Le nombre de quiz, de parties et de thèmes de l'en-tête vient de CQ.nav : après une suppression de quiz (la page n'est volontairement
  // pas redessinée, le texte en cours d'édition y reste) il n'était plus à jour. Seul l'en-tête est remplacé.
  refreshHeader = () => {
    const fresh = CQ.nav.findCourse(slug);
    const first = headerNodes[0];
    if (!fresh || !alive() || !first || first.parentNode !== root) return;
    const nodes = compact(courseHeader(fresh));
    first.before(...nodes);
    headerNodes.forEach((n) => n.remove());
    headerNodes = nodes;
  };

  function draw() {
    const d = S.data;
    const body = [];
    if (S.error) body.push(el("div", { class: "cs-alert err", role: "alert" }, S.error));
    if (!d) {
      body.push(S.error ? "" : el("p", { class: "muted" }, "Loading…"));
    } else if (S.editing) {
      body.push(...editor());
    } else {
      const pending = d.pending > 0 ? el("span", { class: "cs-pending" }, `Adding ${d.pending} item${d.pending === 1 ? "" : "s"}…`) : null;
      body.push(el("div", { class: "cs-tools tools" },
        el("span", {}, d.revision ? `Updated ${when(d.updated_at)}` : "Not started yet"), pending, el("span", { class: "grow" }),
        button("Edit", () => { S.editing = true; S.base = d.revision; S.draft = d.markdown; S.conflict = null; draw(); }, { disabled: S.busy }),
        button("Copy markdown", () => copyMarkdown(d.markdown), { disabled: !d.markdown.trim() }),
        button("Print", () => window.print(), { disabled: !d.markdown.trim() }),
        button("Undo last change", undoLast, { disabled: S.busy || !d.undo_available,
          title: d.external_edit ? "The sheet was edited outside the app: save an edit (or add something) first to keep a restore point"
            : "Restores the version before the last addition or edit" })),
        viewer(d.markdown));
    }
    headerNodes = compact(courseHeader(CQ.nav.findCourse(slug) || c));
    root.replaceChildren(...headerNodes, ...compact(body));
  }

  draw();
  await load();
}

CQ.on("nav:reload", () => { if (refreshHeader) refreshHeader(); });

CQ.register("cheatsheet",
  (parts) => (parts[0] === "c" && parts.length === 3 && parts[2] === "cheatsheet" && parts[1] ? { slug: parts[1], cur: { slug: parts[1] } } : null),
  viewSheet);

})();

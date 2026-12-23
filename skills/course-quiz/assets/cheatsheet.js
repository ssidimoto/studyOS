"use strict";
/* course-quiz — cheatsheet.js : « Add to cheat sheet » (extrait envoyé à Claude, qui le range par thème) et ce que la fenêtre des
   notes (notes.js) lui emprunte : sélection → Markdown, feuille → HTML, notifications. API serveur : scripts/cheatsheet.py
   (/api/courses/<slug>/cheatsheet…), contrat dans schema.md, « Cheat sheet ». La page /c/<slug>/cheatsheet et le menu du clic droit
   vivent dans notes.js depuis que la feuille est une note parmi d'autres.

   Trois parties :
   1. fonctions pures (exportées pour les tests node) : selectionToMarkdown, sheetToHtml, locate, doneMessage… ;
   2. envoi de l'extrait, notification « Adding… → Added to … · View · Undo » (View ouvre la fenêtre des notes) ;
   3. CQ.sheet : ce que notes.js utilise (call, notify, add, locate, rangeMarkdown, sheetToHtml, navAdapter).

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
  if (tag === "CODE" && cls.has("tex")) return textOf(n);   // repli sans KaTeX : le texte contient déjà ses $…$
  if (cls.has("q-head")) return "";                          // en-tête de carte (id, type, points, note) : du repérage, pas du contenu
  // Texte réservé aux lecteurs d'écran (« correct. » / « incorrect. » devant chaque option d'un QCM corrigé, « (slides not
  // available…) » après un lien de slides inactif) : du bruit pour la feuille.
  if (cls.has("sr-only")) return "";
  // Compteur de mots du champ de réponse d'une question ouverte (« 0 / 130 words ») : de l'interface, pas du contenu
  if (cls.has("counter")) return "";
  // Ligne d'option d'un QCM corrigé : la coche ✓ est aria-hidden, absente de l'extrait, donc ce qui dit
  // qu'une option est une bonne réponse serait perdu ; une option juste le dit en clair. Sélection partielle sans la ligne : rien.
  if (cls.has("opt-row")) {
    const text = joinKids(kidsOf(n)).trim();
    if (!cls.has("opt-yes")) return `\n\n${text}\n\n`;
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
    case "PRE": return `\n\n\`\`\`${attrOf(n, "data-lang") || ""}\n${textOf(n).replace(/\n+$/, "")}\n\`\`\`\n\n`;
    case "BLOCKQUOTE": return `\n\n${tidy(inner()).replace(/^/gm, "> ")}\n\n`;
    case "S": case "DEL": return wrapMark("~~", inner());
    case "A": {
      const href = String(attrOf(n, "href") || ""), label = inner();
      return /^https?:\/\//.test(href) && label.trim() ? `[${label}](${href})` : label;
    }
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

const tidyText = (text) => text
  .replace(/\u00a0/g, " ")
  .replace(/[ \t]+$/gm, "")
  .replace(/(?<=\S) {2,}(?=\S)/g, " ")
  .replace(/\n{3,}/g, "\n\n");
/** Espaces tassés partout sauf dans les blocs ``` (code aligné). */
const tidy = (text) => text.split(/(^[ \t>]*```[\s\S]*?^[ \t>]*```[ \t]*$)/m).map((part, i) => (i % 2 ? part : tidyText(part))).join("").trim();

// ------------------------------------------------------------------ feuille → HTML

const slugify = (s) => String(s || "").normalize("NFKD").replace(/[\u0300-\u036f]/g, "").toLowerCase()
  .replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "") || "section";

const ITEM = /^(\s*)([-*+]|\d+[.)])\s+(.*)$/;

// ------------------------------------------------------------------ cases à cocher

const BOX = "(\\[[ xX]\\]|☐|☑)";
const ITEM_TASK = new RegExp(`^(\\s*(?:[-*+]|\\d+[.)])\\s+)${BOX}(?=\\s|$)`);
const CELL_TASK = new RegExp(`^(\\s*)${BOX}\\s*$`);

/** Cases à cocher d'un Markdown → [{at, mark, done}] dans l'ordre : « [ ] » / « ☐ » en tête de puce, ou seules dans une cellule de
 *  tableau. Jamais dans un bloc de code. Le rendu et l'écriture passent tous deux par ici : la n-ième case affichée est la n-ième. */
function findTasks(markdown) {
  const found = [];
  let fence = null, offset = 0;
  const add = (at, mark) => found.push({ at, mark, done: /[xX☑]/.test(mark) });
  for (const line of String(markdown || "").split("\n")) {
    const f = /^(?:[ \t]*>)*[ \t]*(`{3,}|~{3,})(.*)$/.exec(line);
    if (fence) {
      if (f && f[1][0] === fence[0] && f[1].length >= fence.length && !f[2].trim()) fence = null;
    } else if (f) fence = f[1];
    else if (/^\s*\|/.test(line)) {
      let start = line.indexOf("|") + 1;
      for (let i = start; i <= line.length; i++) {
        if (i < line.length && (line[i] !== "|" || line[i - 1] === "\\")) continue;
        const m = CELL_TASK.exec(line.slice(start, i));
        if (m) add(offset + start + m[1].length, m[2]);
        start = i + 1;
      }
    } else {
      const m = ITEM_TASK.exec(line);
      if (m) add(offset + m[1].length, m[2]);
    }
    offset += line.length + 1;
  }
  return found;
}

/** Le Markdown avec la n-ième case cochée (`done`) ou décochée ; inchangé s'il n'y a pas de n-ième case. */
function setTask(markdown, n, done) {
  const src = String(markdown), task = findTasks(src)[n];
  if (!task || task.done === !!done) return src;
  const mark = task.mark.length === 1 ? (done ? "☑" : "☐") : (done ? "[x]" : "[ ]");
  return src.slice(0, task.at) + mark + src.slice(task.at + task.mark.length);
}

/** Chaque case → un repère que le rendu Markdown laisse passer, remplacé ensuite par la case (withBoxes). */
function markTasks(markdown) {
  const src = String(markdown || "").replace(/\r\n?/g, "\n").replace(/[\uE002\uE003]/g, "");
  const tasks = findTasks(src);
  let out = "", last = 0;
  tasks.forEach((t, n) => { out += `${src.slice(last, t.at)}\uE002${n}\uE003`; last = t.at + t.mark.length; });
  return { src: out + src.slice(last), tasks };
}

const withBoxes = (html, tasks) => html
  .replace(/<li>(?=(?:<p>)?\uE002)/g, '<li class="md-taskitem">')
  .replace(/\uE002(\d+)\uE003/g, (m, n) => `<input type="checkbox" class="md-task" data-task="${n}" aria-label="Done"${tasks[n] && tasks[n].done ? " checked" : ""}>`);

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
      const first = it.ordered && Number.isInteger(it.start) && it.start !== 1 ? ` start="${it.start}"` : "";
      html += `<${tag}${first}>`;
      stack.push({ indent: it.indent, tag });
    } else {
      html += "</li>";
    }
    html += `<li>${mdInline(it.text)}${(it.blocks || []).join("")}`;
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
  const marked = markTasks(markdown);
  const lines = marked.src.split("\n");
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
    const fence = /^(`{3,}|~{3,})/.exec(t);
    if (fence) {                                              // bloc de code : rendu (et coloré) par md()
      flush();
      const block = [t];
      const closes = (l) => l.trim().startsWith(fence[1]) && !l.trim().replace(/[`~]/g, "");
      for (i++; i < lines.length && !closes(lines[i]); i++) block.push(lines[i]);
      block.push(fence[1]);
      out.push(md(block.join("\n")));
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
        if (m) { items.push({ indent: m[1].replace(/\t/g, "    ").length, ordered: /\d/.test(m[2]), start: parseInt(m[2], 10), text: m[3] }); continue; }
        const next = lines[i + 1] || "";
        if (!lines[i].trim() && (ITEM.test(next) || /^\s{2,}(```|~~~)/.test(next))) continue;      // ligne vide entre deux puces
        const open = /^(\s{2,})(`{3,}|~{3,})/.exec(lines[i]);
        if (open && items.length) {                                 // bloc de code d'une puce : rendu sous elle, désindenté
          const dedent = (l) => l.slice(Math.min(open[1].length, l.length - l.trimStart().length));
          const block = [dedent(lines[i])];
          const closes = (l) => l.trim().startsWith(open[2]) && !l.trim().replace(/[`~]/g, "");
          for (i++; i < lines.length && !closes(lines[i]); i++) block.push(dedent(lines[i]));
          block.push(open[2]);
          (items[items.length - 1].blocks ||= []).push(md(block.join("\n")));
          continue;
        }
        if (/^\s{2,}\S/.test(lines[i]) && items.length) {
          const item = items[items.length - 1];
          if (item.blocks) item.blocks.push(`<div>${mdInline(lines[i].trim())}</div>`);      // suite après un bloc de code
          else item.text += ` ${lines[i].trim()}`;
          continue;
        }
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
  return { html: withBoxes(out.join(""), marked.tasks), toc };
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
  module.exports = { findTasks, setTask, selectionToMarkdown, rangeMarkdown, sheetToHtml, listHtml, locate, doneMessage, withSource, slugify, texSource, compact, MAX_TEXT };
}
if (typeof window === "undefined" || typeof document === "undefined" || !window.CQ) return;

// ------------------------------------------------------------------ navigateur
const CQ = window.CQ;
const { el } = CQ.h;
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

function changed(slug, revision) {
  CQ.emit("cheatsheet:update", { slug, revision });
}

/** « View » d'une notification : la fenêtre des notes s'ouvre sur la cheat sheet, devant la page où l'on est. */
const viewSheet = (slug) => ({ label: "View", onClick: () => {
  if (CQ.notes && CQ.notes.open) CQ.notes.open({ slug, id: "cheat", flash: true }); else CQ.nav.go(CQ.nav.cheatsheetUrl(slug));
} });

async function undoAdd(note, slug, job) {
  note.set("busy", "Undoing…");
  try {
    const r = await call("POST", apiUrl(slug, "/undo"), { revision: job.revision });
    if (!r.ok) {
      note.set("err", r.status === 409 ? "Can't undo: the cheat sheet changed since. Open the cheat sheet to undo or edit." : errorOf(r),
        [viewSheet(slug)]);
      return;
    }
    note.set("ok", "Removed from the cheat sheet.", [viewSheet(slug)], 6000);
    changed(slug, r.data.revision);
  } catch (err) {
    note.set("err", `Couldn't undo: ${err.message}`);
  }
}

/** Envoie l'extrait puis suit le job (sondage) en mettant la notification à jour. */
async function addToSheet({ slug, name, source }, text, instructions = "") {
  const note = notify();
  note.set("busy", "Adding to cheat sheet…");
  try {
    const r = await call("POST", apiUrl(slug, "/add"), (instructions ? { text, source, instructions } : { text, source }));
    if (!r.ok) { note.set("err", errorOf(r)); return; }
    const id = r.data.job.id;
    const started = Date.now();
    let fails = 0;
    for (;;) {
      await sleep(POLL_MS);
      if (Date.now() - started > POLL_MAX_MS) { note.set("err", "Still waiting for Claude: check the cheat sheet page later.", [viewSheet(slug)]); return; }
      let job;
      try {
        const p = await call("GET", apiUrl(slug, `/jobs/${id}`));
        if (p.status === 404) { note.set("err", "Lost track of this addition (the server restarted?). Check the cheat sheet.", [viewSheet(slug)]); return; }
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
        const actions = [viewSheet(slug)];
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

// ---------------------------------------------------------------- pour notes.js (menu « Add to… », fenêtre des notes)

CQ.sheet = { call, notify, add: addToSheet, locate, rangeMarkdown, selectionToMarkdown, sheetToHtml, findTasks, setTask, navAdapter, MAX_TEXT };

})();

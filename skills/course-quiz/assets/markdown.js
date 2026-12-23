"use strict";
/* course-quiz — markdown.js : LE rendu Markdown de l'application (markdown-it + Prism, formules par tex() d'app.js).
   CQMarkdown.create({tex}) → {md, mdInline}. Jamais de HTML brut ni d'image (une image distante dans une réponse du chat ferait
   sortir des données) ; les blocs de code sont colorés, jamais exécutés. */

(() => {
  const browser = typeof window !== "undefined" && !!window.markdownit;
  const MarkdownIt = browser ? window.markdownit : require("./vendor-markdown-it.js");
  const mark = browser ? window.markdownitMark : require("./vendor-markdown-mark.js");
  const Prism = browser ? window.Prism : require("./vendor-prism.js");

  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const PH = /\uE000(\d+)\uE001/g;
  const ALIAS = { cuda: "cpp", "c++": "cpp", cc: "cpp", h: "c", py: "python", sh: "bash", shell: "bash", zsh: "bash", js: "javascript", html: "markup", xml: "markup" };
  // code en ligne (laissé tel quel), « \\ », « \$ », $$…$$, $…$ : les mêmes délimiteurs qu'avant markdown-it
  const SPAN = /(`+)[^\n]*?\1|\\\\|\\\$|\$\$([\s\S]+?)\$\$|\$([^$\n]+?)\$|(?<=[\p{L}\p{N}])\*(?=[\p{L}\p{N}])/gu;
  const FENCE = /^(?:[ \t]*>)*[ \t]*(`{3,}|~{3,})(.*)$/;

  /** Formules → repères, avant markdown-it (un `|` de $P(A|B)$ couperait une ligne de tableau). Les blocs de code, même pas
   *  encore refermés (réponse en cours d'écriture), ne sont pas touchés. */
  function stashMath(src, keep, tex) {
    const out = [];
    let text = [], fence = null;
    const flush = () => {
      if (!text.length) return;
      out.push(text.join("\n").replace(SPAN, (m, ticks, display, inline) => {
        if (m === "\\$") return keep("$", "$");
        if (m === "*") return "\\*";                      // « 4.7*11.2 » : une multiplication, jamais de l'italique
        if (display !== undefined) return keep(m, () => `<span class="math-display">${tex(display.trim(), true)}</span>`);
        if (inline !== undefined) return keep(m, () => tex(inline, false));
        return m;
      }));
      text = [];
    };
    for (const line of src.split("\n")) {
      const f = FENCE.exec(line);
      if (fence) {
        out.push(line);
        if (f && f[1][0] === fence[0] && f[1].length >= fence.length && !f[2].trim()) fence = null;
      } else if (f && !(f[1][0] === "`" && f[2].includes("`"))) {
        flush();
        fence = f[1];
        out.push(line);
      } else text.push(line);
    }
    flush();
    return out.join("\n");
  }

  function highlight(code, info) {
    const word = String(info || "").trim().split(/\s+/)[0].toLowerCase();
    const lang = Object.hasOwn(ALIAS, word) ? ALIAS[word] : word;
    const grammar = Prism && Object.hasOwn(Prism.languages, lang) ? Prism.languages[lang] : null;
    const body = grammar && typeof grammar === "object" ? Prism.highlight(code, grammar, lang) : esc(code);
    return `<pre class="md-code cs-code"${word ? ` data-lang="${esc(word)}"` : ""}><code>${body}</code></pre>`;
  }

  function engine(extra, restore) {
    const it = new MarkdownIt({ html: false, breaks: true, linkify: false, typographer: false }).use(mark)
      .disable(["image", "code", "reference", "lheading", ...extra]);
    const r = it.renderer.rules;
    r.text = (tokens, i) => restore(esc(tokens[i].content));
    r.softbreak = r.hardbreak = () => "<br>";
    r.fence = (tokens, i) => highlight(tokens[i].content.replace(/\n$/, ""), tokens[i].info);
    r.table_open = () => '<div class="table-wrap"><table>';
    r.table_close = () => "</table></div>";
    r.link_open = (tokens, i, opts, env, self) => {
      if (String(tokens[i].attrGet("href")).startsWith("#")) tokens[i].attrSet("class", "md-anchor");     // lien interne : voir jump()
      else {
        tokens[i].attrSet("target", "_blank");
        tokens[i].attrSet("rel", "noopener noreferrer");
      }
      return self.renderToken(tokens, i, opts);
    };
    return it;
  }

  function create({ tex }) {
    let stash = [];
    const restore = (html) => html.replace(PH, (m, n) => (stash[+n] ? stash[+n].html() : m));
    const block = engine([], restore), inline = engine(["heading", "blockquote", "hr", "list"], restore);
    function render(it, src) {
      if (!src) return "";
      stash = [];
      const keep = (raw, value) => `\uE000${stash.push({ raw, html: typeof value === "function" ? value : () => esc(value) }) - 1}\uE001`;
      const clean = String(src).replace(/\r\n?/g, "\n").replace(/[\uE000\uE001]/g, "");
      const html = it.render(stashMath(clean, keep, tex)).trim();
      // un repère resté hors d'un texte (titre d'un lien, langage d'un bloc) : la source échappée, jamais du HTML dans un attribut
      return html.replace(PH, (m, n) => (stash[+n] ? esc(stash[+n].raw) : ""));
    }
    const md = (src) => render(block, src);
    /** Une ligne (option, critère, puce) : sans le <p>, et « > 5 % » ou « # of users » n'y deviennent ni citation ni titre. */
    const mdInline = (src) => { const h = render(inline, src); return /^<p>[\s\S]*<\/p>$/.test(h) && h.indexOf("<p>", 1) < 0 ? h.slice(3, -4) : h; };
    return { md, mdInline };
  }

  /** « #0-setup » (GitHub) comme « #0.%20Setup » (Obsidian) → la même clé que le texte du titre « 0. Setup ». */
  const slug = (s) => String(s).normalize("NFKD").replace(/[\u0300-\u036f]/g, "").toLowerCase().replace(/[^\p{L}\p{N}]+/gu, "-").replace(/^-+|-+$/g, "");
  const anchorKey = (href) => { const h = String(href).slice(1); try { return slug(decodeURIComponent(h)); } catch (_) { return slug(h); } };

  // lien interne : le titre visé est cherché autour du lien (la note, la bulle du chat…), jamais dans le reste de la page
  if (typeof document !== "undefined" && document.addEventListener) {
    document.addEventListener("click", (e) => {
      const a = e.target && e.target.closest && e.target.closest("a.md-anchor");
      if (!a) return;
      e.preventDefault();                                  // l'adresse de la page ne change pas
      const want = anchorKey(a.getAttribute("href"));
      for (let box = a.parentElement; box && box !== document.body; box = box.parentElement) {
        const hit = [...box.querySelectorAll("h1, h2, h3, h4, h5, h6")].find((h) => slug(h.textContent) === want);
        if (hit) { hit.scrollIntoView({ behavior: "smooth", block: "start" }); return; }
      }
    });
  }

  if (typeof window !== "undefined") window.CQMarkdown = { create, anchorKey, slug };
  if (typeof module !== "undefined") module.exports = { create, anchorKey, slug };
})();

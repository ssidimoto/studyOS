"use strict";
/* course-quiz — chat avec Claude (local) : tiroir latéral #drawer, conversations persistantes (Claude Code),
   mode indice pendant un quiz (jamais la réponse). Contrat : schema.md, « Chat avec Claude (local) ».
   Aucune insertion HTML non échappée : md() (sous-ensemble sûr) pour les réponses de Claude, textContent ailleurs. */

(() => {
  // ---------------------------------------------------------------- propositions de modification de note (fonctions pures)

  /** Contenu d'une balise <old>/<new> : le texte brut, moins le saut de ligne collé à chaque balise (l'indentation reste).
   *  Pas de JSON pour le texte : « \\frac » ou « \\beta » y deviendraient des caractères de contrôle. */
  function tagged(body, name) {
    const open = body.indexOf(`<${name}>`), close = body.lastIndexOf(`</${name}>`);
    return open < 0 || close < open ? null : body.slice(open + name.length + 2, close).replace(/^\r?\n/, "").replace(/\r?\n$/, "");
  }

  function readEdit(body) {
    try {
      const at = body.search(/<(old|new)>/);
      const p = JSON.parse(body.slice(0, at < 0 ? body.length : at).trim());
      const next = tagged(body, "new"), old = tagged(body, "old");
      if (!p || !["replace", "append", "create"].includes(p.op) || next === null) return null;
      if (p.op === "replace" ? !old : !next.trim()) return null;       // replace : « new » vide = effacer
      return { ...p, old, new: next };
    } catch (_) { return null; }
  }

  /** Réponse de Claude → {text (sans les blocs <cq-edit>, même pas encore refermés), proposals, unreadable}. */
  function extractEdits(raw) {
    const proposals = [];
    let unreadable = 0;
    const text = String(raw || "").replace(/<cq-edit>([\s\S]*?)<\/cq-edit>/g, (_, body) => {
      const p = readEdit(body);
      if (p) proposals.push(p); else unreadable++;
      return "";
    }).replace(/<cq-edit>[\s\S]*$/, "").replace(/<(c(q(-(e(d(it?)?)?)?)?)?)?$/, "").trim();
    return { text, proposals, unreadable };
  }

  /** Markdown d'une note + proposition → {state: "ready", markdown} | {state: "applied"} | {state: "stale", why}. */
  function applyEdit(markdown, p) {
    const md = String(markdown || "").replace(/\r\n?/g, "\n");
    if (p.op === "append") {
      const add = p.new.trim();
      if (`\n${md}\n`.includes(`\n${add}\n`)) return { state: "applied" };
      return { state: "ready", markdown: md.trim() ? `${md.replace(/\n+$/, "")}\n${add}\n` : `${add}\n` };
    }
    const at = md.indexOf(p.old);
    // « new » contient souvent « old » (une ligne complétée) : on regarde d'abord si c'est déjà fait. Effacement : « old » absent.
    if (p.new ? md.includes(p.new) && (at < 0 || p.new.includes(p.old)) : at < 0) return { state: "applied" };
    if (at < 0) return { state: "stale", why: "the text to replace is no longer in the note" };
    if (!p.new && md[at + p.old.length] === "\n" && (at === 0 || md[at - 1] === "\n")) return { state: "ready", markdown: md.slice(0, at) + md.slice(at + p.old.length + 1) };
    if (md.indexOf(p.old, at + 1) >= 0) return { state: "stale", why: "the text to replace appears more than once" };
    return { state: "ready", markdown: md.slice(0, at) + p.new + md.slice(at + p.old.length) };
  }

  if (typeof module !== "undefined") module.exports = { extractEdits, applyEdit };
  if (typeof window === "undefined" || typeof document === "undefined" || !window.CQ) return;
  const CQ = window.CQ;
  const { el, md, toast, dateFr } = CQ.h;

  // ---------------------------------------------------------------- constantes

  const SESSION_KEY = "course-quiz:chat";
  const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
  const HASH_RE = /^#chat(?:=([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}))?$/;
  const REFUSED = "During a quiz, only the hint conversations of this quiz are available.";
  const UNAVAILABLE = "Claude Code was not found on this machine: install the \"claude\" CLI (Claude Code), "
    + "check that it is in the server's PATH, then restart course-quiz.";
  // ids qui définissent le sujet d'une conversation, par kind (les champs ajoutés par le serveur sont ignorés)
  const KIND_IDS = {
    general: [], course: ["course_key"], quiz: ["quiz_id", "part"], attempt: ["attempt_id"],
    theme: ["course_key", "theme_id"], question: ["attempt_id", "question_id"], hint: ["quiz_id", "part"],
  };
  // icônes au trait (24×24, couleur du texte) : pas d'emoji dans l'interface du chat
  const PATHS = {
    history: '<path d="M3.5 12a8.5 8.5 0 1 0 2.6-6.1L3.5 8.4"/><path d="M3.5 3.8v4.6h4.6"/><path d="M12 7.5V12l3 2"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
    close: '<path d="M6 6l12 12M18 6L6 18"/>',
    bulb: '<path d="M9 18h6M10 21h4M12 3a6 6 0 0 0-3.6 10.8c.7.6 1.1 1.3 1.1 2.2h5c0-.9.4-1.6 1.1-2.2A6 6 0 0 0 12 3z"/>',
    bubble: '<path d="M4 5h16v11H10l-5 4v-4H4z"/>',
    globe: '<circle cx="12" cy="12" r="8.5"/><path d="M3.5 12h17M12 3.5c2.4 2.3 3.6 5.2 3.6 8.5S14.4 18.2 12 20.5c-2.4-2.3-3.6-5.2-3.6-8.5S9.6 5.8 12 3.5z"/>',
    lock: '<rect x="5" y="10.5" width="14" height="10" rx="2"/><path d="M8 10.5V8a4 4 0 0 1 8 0v2.5"/>',
    file: '<path d="M7 3.5h7l4 4v13H7z"/><path d="M14 3.5v4h4"/>',
    search: '<circle cx="11" cy="11" r="6"/><path d="M15.5 15.5L20 20"/>',
    folder: '<path d="M3.5 6.5h6l2 2.5h9v10h-17z"/>',
    tool: '<path d="M14.5 4a5 5 0 0 0-4.6 6.9L4 16.8 7.2 20l5.9-5.9A5 5 0 0 0 20 9.5l-3 3-3.2-.8-.8-3.2 3-3a5 5 0 0 0-1.5-1.5z"/>',
  };
  const svg = (name) => el("span", { class: "chat-svg", "aria-hidden": "true",
    html: `<svg viewBox="0 0 24 24" focusable="false">${PATHS[name]}</svg>` });
  const TOOL_ICON = { Read: "file", Grep: "search", Glob: "folder", LS: "folder", WebFetch: "globe", WebSearch: "globe" };
  // mention d'une question dans un message (même règle que chat_store._hint_question)
  const QID_MENTION = /(?<![A-Za-z0-9])[AaBb]\d{1,3}(?![A-Za-z0-9])/g;
  const POLL_MAX_FAILS = 5;                      // au-delà, on rend la main plutôt que de sonder sans fin
  const NARROW = window.matchMedia("(max-width: 640px)");   // le tiroir occupe alors tout l'écran : il est modal
  const CODE_LABEL = {
    stopped: "Reply stopped", claude_failed: "Claude ran into an error",
    timeout: "Timed out", internal: "Internal server error",
  };

  // ---------------------------------------------------------------- état

  const S = {
    page: { name: "unknown", ctx: {} },
    pageCtx: { kind: "general" },  // contexte des nouvelles conversations sur cette page (hors quiz)
    pageSeq: 0,
    started: false,
    open: false,
    view: "list",                  // "list" | "chat"
    chat: null,                    // méta de la conversation affichée
    draft: null,                   // contexte d'une nouvelle conversation, créée au premier envoi
    nav: 0,                        // jeton de navigation : une réponse d'une vue abandonnée est ignorée
    showArchived: false,
    status: null,                  // promesse de GET /api/claude/status (au premier affichage)
    available: true,
    index: null,                   // promesse de GET /api/index
    idx: null,
    stream: null,                  // {chatId, ctrl, text, a, raf}
    sending: false,
    polling: false,
    pollT: 0,
    qid: null,                     // exercice joint aux messages (pastille au-dessus du fil ; × le retire)
    pendingClick: null,            // bouton Indice / Discuter cliqué, pas encore envoyé (compte des indices)
    listCourse: null,              // « Past conversations » d'un chat de cours : celles de ce cours seulement
    caps: [],                      // ce que le serveur sait faire (GET /api/ping → chat_caps)
    lastPrefill: "",
    pollPaused: false,             // sondage suspendu (tiroir fermé)
    pollFails: 0,                  // échecs consécutifs du sondage
  };
  const D = {};

  // ---------------------------------------------------------------- utilitaires

  const isTake = () => S.page.name === "take";
  const normPart = (p) => { const k = CQ.partKey(p); return k === "core" || k === "deep" ? k : null; };
  const quizOfAttempt = (id) => String(id || "").split("@")[0];
  const clean = (s) => String(s || "").trim().replace(/[\s.]+$/, "");

  // aperçu de liste : on montre le texte, pas les marqueurs Markdown que md() rendrait ailleurs
  function plain(s) {
    return String(s || "")
      .replace(/^\s*(?:[-*+]|\d+[.)])\s+/, "")
      .replace(/\$\$([\s\S]+?)\$\$|\$([^$]+?)\$/g, (_, a, b) => a ?? b)
      .replace(/`([^`]+)`/g, "$1")
      .replace(/\*\*(.+?)\*\*/g, "$1")
      .replace(/(^|[^*\w])\*(?!\s)(.+?)(?<!\s)\*(?!\*)/g, "$1$2")
      .replace(/==(.+?)==/g, "$1")
      .replace(/\s*\|\s*/g, " ")
      .replace(/\s+/g, " ")
      .trim();
  }

  // dernière question mentionnée dans un message (« et pour la b2 ? ») — comme le serveur,
  // qui n'accepte que les questions de la partie en cours (part null = quiz complet : les deux)
  function mentionedQid(text, part) {
    const all = String(text || "").match(QID_MENTION) || [];
    for (let i = all.length - 1; i >= 0; i--) {
      const id = all[i].toUpperCase();
      if (!part || (id.startsWith("A") ? "core" : "deep") === part) return id;
    }
    return null;
  }

  async function req(method, url, body, signal) {
    const opts = { method, headers: {}, signal };
    if (body !== undefined) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    let res;
    try {
      res = await fetch(url, opts);
    } catch (err) {
      if (err && err.name === "AbortError") throw err;
      return { ok: false, status: 0, data: null };
    }
    let data = null;
    try { data = await res.json(); } catch (_) { /* corps vide ou non JSON */ }
    return { ok: res.ok, status: res.status, data };
  }

  const errorText = (r) => clean(r.data && r.data.error) || (r.status ? `HTTP ${r.status}` : "server unreachable");

  function httpError(status, data) {
    const msg = clean(data && typeof data.error === "string" ? data.error : "");
    switch (status) {
      case 0: return "Server unreachable: check that course-quiz is still running.";
      case 400: return `Message rejected: ${msg || "invalid request"}.`;
      case 404: return "Conversation not found.";
      case 409: return "Claude is already replying in this conversation: wait for it to finish or stop the reply.";
      case 413: return "Message too long: shorten it.";
      case 429: return "Too many replies in progress: try again in a moment.";
      case 503: return `Claude Code is not available${msg ? `: ${msg}` : ""}.`;
      default: return `Sending failed${msg ? `: ${msg}` : ` (HTTP ${status})`}.`;
    }
  }

  function relDate(iso) {
    const t = Date.parse(iso);
    if (!t) return "";
    const s = Math.round((Date.now() - t) / 1000);
    if (s < 45) return "just now";
    if (s < 3600) return `${Math.max(1, Math.round(s / 60))} min ago`;
    if (s < 6 * 3600) return `${Math.round(s / 3600)} h ago`;
    const d = new Date(t), today = new Date();
    const day = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
    const days = Math.round((day(today) - day(d)) / 864e5);
    const hm = d.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
    if (days <= 0) return `today, ${hm}`;
    if (days === 1) return `yesterday, ${hm}`;
    if (days < 7) return `${days} days ago`;
    return d.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: d.getFullYear() === today.getFullYear() ? undefined : "numeric" });
  }

  function modelName(m) {
    const s = String(m || "");
    for (const n of ["Sonnet", "Opus", "Haiku"]) if (s.toLowerCase().includes(n.toLowerCase())) return n;
    return s || "Sonnet";
  }

  function loadIndex() {
    if (!S.index) S.index = req("GET", "/api/index").then((r) => (S.idx = r.ok ? r.data : S.idx || null));
    return S.index;
  }

  function findQuiz(id) {
    for (const c of (S.idx && S.idx.courses) || []) {
      for (const q of c.quizzes || []) if (q.id === id) return { course: c, quiz: q };
    }
    return null;
  }

  const findCourse = (key) => ((S.idx && S.idx.courses) || []).find((c) => c.key === key) || null;
  const slugify = (s) => String(s ?? "").normalize("NFKD").replace(/[̀-ͯ]/g, "").toLowerCase()
    .replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "");
  // mêmes règles que dashboard.js (findCourse) : <semester>-<course.id>, puis repli sur le dossier du cours
  const courseMatches = (c, slug) => {
    const main = [c.semester, c.id].filter(Boolean).join("-");
    return [main.toLowerCase(), slugify(main), slugify(String(c.key || "").replace(/\//g, "-"))].includes(slug);
  };
  // classe de couleur d'une partie (Concept bleu, Approfondir ambre, quiz complet neutre) : voir chat.css
  const partClass = (p) => `chat-part-${normPart(p) || "all"}`;

  // ---------------------------------------------------------------- contextes

  function normContext(c) {
    if (!c || typeof c !== "object" || !Object.hasOwn(KIND_IDS, c.kind)) return null;
    const out = { kind: c.kind };
    for (const k of KIND_IDS[c.kind]) {
      if (k === "part") out.part = normPart(c.part);
      else if (c[k] !== undefined && c[k] !== null) out[k] = String(c[k]);
    }
    if (out.theme_id) out.theme_id = out.theme_id.split(":").pop();  // clé globale <course.id>:<theme.id> acceptée
    if (out.kind === "question" || out.kind === "hint") {
      if (c.question_id) out.question_id = String(c.question_id);
    }
    return out;
  }

  function sameContext(a, b) {
    if (!a || !b || a.kind !== b.kind || !Object.hasOwn(KIND_IDS, a.kind)) return false;
    return KIND_IDS[a.kind].every((k) => (k === "part" ? normPart(a.part) === normPart(b.part) : (a[k] ?? null) === (b[k] ?? null)));
  }

  const hintContext = () => ({ kind: "hint", quiz_id: String(S.page.ctx.quiz_id || ""), part: normPart(S.page.ctx.part) });
  const defaultContext = () => (isTake() ? hintContext() : S.pageCtx);

  // anti-triche : sur une page de quiz, seules les conversations d'indices de ce quiz et de cette partie
  function allowedContext(c) {
    if (!isTake()) return true;
    return !!c && c.kind === "hint" && c.quiz_id === S.page.ctx.quiz_id && normPart(c.part) === normPart(S.page.ctx.part);
  }
  const allowedChat = (m) => !!m && (!isTake() || (m.mode === "hint" && allowedContext(m.context)));

  async function pageContext(page) {
    const ctx = page.ctx || {};
    if (page.name === "results" && ctx.attempt_id) return { kind: "attempt", attempt_id: String(ctx.attempt_id) };
    if (page.name === "take" && ctx.quiz_id) return hintContext();
    if (page.name === "choose" && ctx.quiz_id) return { kind: "quiz", quiz_id: String(ctx.quiz_id), part: null };
    // « course », « themes » et « cheatsheet » (ctx.slug) sont les pages de cours d'app.js ; « dashboard » (ctx.course_slug) l'ancien nom
    if (page.name === "dashboard" || page.name === "course" || page.name === "themes" || page.name === "cheatsheet") {
      const courseSlug = ctx.course_slug || ctx.slug;
      if (courseSlug) {
        await loadIndex();
        const slug = String(courseSlug).toLowerCase();
        const course = ((S.idx && S.idx.courses) || []).find((c) => courseMatches(c, slug));
        if (course) {
          if (ctx.theme_id) return normContext({ kind: "theme", course_key: course.key, theme_id: ctx.theme_id });
          if (ctx.quiz_id) return { kind: "quiz", quiz_id: String(ctx.quiz_id), part: null };
          return { kind: "course", course_key: course.key };
        }
      }
      if (ctx.quiz_id) return { kind: "quiz", quiz_id: String(ctx.quiz_id), part: null };
    }
    return { kind: "general" };
  }

  function contextLabel(c) {
    c = c || {};
    const qid = c.quiz_id || (c.attempt_id ? quizOfAttempt(c.attempt_id) : null);
    const f = qid ? findQuiz(qid) : null;
    const key = c.course_key || (f && f.course.key) || null;
    const course = c.course_name || (f && f.course.name) || (findCourse(key) || {}).name || key || "";
    const label = c.quiz_label || (f && f.quiz.scope && f.quiz.scope.label) || qid || "";
    const part = (p) => CQ.PART_LABEL[normPart(p)] || "Full quiz";
    const join = (...xs) => xs.filter(Boolean).join(" · ");
    switch (c.kind) {
      case "course": return join(course, "Dashboard");
      case "theme": return join(course, c.theme_label || themeLabel(key, c.theme_id));
      case "quiz": return join(course, label, part(c.part));
      case "attempt": {
        const a = f && (f.quiz.attempts || []).find((x) => x.attempt_id === c.attempt_id);
        const parts = Array.isArray(c.parts) ? c.parts : a && a.parts;
        return join(course, label, Array.isArray(parts) && parts.length === 1 ? part(parts[0]) : "Full quiz", "Results");
      }
      case "question": return join(course, label, c.question_id ? `Question ${c.question_id}` : "");
      case "hint": return join(course, label, part(c.part));
      default: return "General";
    }
  }

  function themeLabel(courseKey, themeId) {
    const course = findCourse(courseKey);
    for (const q of (course && course.quizzes) || []) {
      const t = (q.themes || []).find((x) => x.id === themeId);
      if (t) return t.label;
    }
    return themeId || "";
  }

  // titre lisible : sans le préfixe « course-quiz · », sans la date finale ni le nom du cours (affichés ailleurs)
  function shortTitle(m) {
    const full = String((m && m.title) || "").trim();
    let parts = full.replace(/^course-quiz\s*·\s*/, "").split(/\s+·\s+/);
    if (parts.length > 1 && /^\d{4}-\d{2}-\d{2}$/.test(parts[parts.length - 1])) parts = parts.slice(0, -1);
    const course = contextCourseName(m && m.context);
    if (parts.length > 1 && course && parts[0] === course) parts = parts.slice(1);
    return parts.join(" · ") || full;
  }

  function contextCourseName(c) {
    if (!c) return "";
    const qid = c.quiz_id || (c.attempt_id ? quizOfAttempt(c.attempt_id) : null);
    const f = qid ? findQuiz(qid) : null;
    return c.course_name || (f && f.course.name) || (findCourse(c.course_key) || {}).name || "";
  }

  // ---------------------------------------------------------------- tiroir

  /** Poignée du bord gauche : largeur gardée ; double-clic = largeur normale ; flèches au clavier. */
  const WIDTH_KEY = "course-quiz:width:chat";
  function setWidth(w, keep) {
    const root = document.documentElement.style;
    if (w) root.setProperty("--chat-user", `${Math.round(Math.max(300, Math.min(w, window.innerWidth)))}px`);
    else root.removeProperty("--chat-user");
    if (!keep) return;
    try {
      if (w) localStorage.setItem(WIDTH_KEY, String(parseInt(root.getPropertyValue("--chat-user"), 10)));
      else localStorage.removeItem(WIDTH_KEY);
    } catch (_) { /* stockage refusé : la largeur ne sera pas gardée */ }
  }
  function widthGrip() {
    const grip = el("div", { class: "chat-grip", role: "separator", tabindex: "0", "aria-orientation": "vertical",
      "aria-label": "Chat width", title: "Drag to resize · double-click to reset" });
    grip.addEventListener("pointerdown", (e) => {
      e.preventDefault();
      grip.setPointerCapture(e.pointerId);
      const move = (ev) => setWidth(window.innerWidth - ev.clientX);
      const up = () => { grip.removeEventListener("pointermove", move); setWidth(D.drawer.getBoundingClientRect().width, true); };
      grip.addEventListener("pointermove", move);
      grip.addEventListener("pointerup", up, { once: true });
    });
    grip.addEventListener("dblclick", () => setWidth(0, true));
    grip.addEventListener("keydown", (e) => {
      const step = e.key === "ArrowLeft" ? 40 : e.key === "ArrowRight" ? -40 : 0;
      if (!step) return;
      e.preventDefault();
      setWidth(D.drawer.getBoundingClientRect().width + step, true);
    });
    try { setWidth(Number(localStorage.getItem(WIDTH_KEY)) || 0); } catch (_) { /* largeur normale */ }
    return grip;
  }

  function build() {
    D.drawer = document.getElementById("drawer");
    D.toggle = document.getElementById("chat-toggle");
    if (!D.drawer || !D.toggle) return false;
    D.drawer.setAttribute("role", "complementary");
    D.drawer.setAttribute("aria-label", "Conversation with Claude");
    D.toggle.setAttribute("aria-controls", "drawer");
    D.toggle.setAttribute("aria-expanded", "false");
    D.toggle.title = "Chat with Claude";
    D.toggle.hidden = false;
    D.toggle.addEventListener("click", () => (S.open ? close() : open()));

    const icon = (text, label, onclick) => el("button", { class: "chat-icon", type: "button", title: label, "aria-label": label, onclick }, svg(text));
    D.back = icon("history", "Past conversations", () => showList(scopeCourse()));
    D.title = el("h2", { class: "chat-title" }, "Conversations");
    D.model = el("span", { class: "chat-model", title: "Model used by Claude Code" }, "Sonnet");
    D.add = icon("plus", "New conversation", () => newChat());
    D.close = icon("close", "Close (Esc)", () => close());
    D.chip = el("span", { class: "chat-chip", title: "Conversation topic" });
    D.chipX = el("button", { class: "chat-chip-x", type: "button", hidden: true, title: "Don't reference this exercise", "aria-label": "Stop referencing this exercise",
      onclick: () => { S.qid = null; S.pendingClick = null; renderHeader(); focusInput(); } }, svg("close"));
    D.scope = el("span", { class: "chat-scope", hidden: true });
    D.suggest = el("div", { class: "chat-suggest", hidden: true });
    D.hintNote = el("span", { class: "chat-hint-note" }, svg("bulb"), "Hint mode: Claude does not give the answers");
    D.ctx = el("div", { class: "chat-ctx" }, D.chip, D.chipX, D.scope, D.hintNote);
    D.banner = el("div", { class: "chat-banner", role: "alert", hidden: true });
    D.list = el("div", { class: "chat-list" });
    D.log = el("div", { class: "chat-log", hidden: true });
    D.body = el("div", { class: "chat-body" }, D.list, D.log);
    D.input = el("textarea", { class: "chat-input", rows: "1", "aria-label": "Message for Claude", placeholder: "Write your message…" });
    D.input.addEventListener("input", autosize);
    D.input.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing && e.keyCode !== 229) {
        e.preventDefault();
        submit();
      }
    });
    D.stop = el("button", { class: "btn small chat-stop", type: "button", hidden: true, onclick: stop }, "■ Stop");
    D.send = el("button", { class: "btn primary small chat-send", type: "submit" }, "Send");
    D.form = el("form", { class: "chat-compose", onsubmit: (e) => { e.preventDefault(); submit(); } },
      D.input,
      el("div", { class: "chat-compose-row" },
        el("span", { class: "chat-kbd" }, "Enter: send · Shift+Enter: new line"), D.stop, D.send));
    D.live = el("div", { class: "chat-sr", "aria-live": "polite" });
    D.drawer.replaceChildren(widthGrip(), 
      el("header", { class: "chat-head" }, D.back, D.title, D.model, D.add, D.close),
      D.ctx, D.banner, D.body, D.suggest, D.form, D.live);

    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && S.open && !e.defaultPrevented) close();
    });
    window.addEventListener("hashchange", () => { if (HASH_RE.test(location.hash)) fromHash(); });
    NARROW.addEventListener("change", () => { applyModal(); updateCompose(); });
    render();
    return true;
  }

  /* Ouvrir ou fermer le tiroir change la largeur de la page (marge droite) : le texte se remet en page et la question qu'on
     regarde (celle de l'indice demandé) peut partir à des centaines de pixels, voire hors de l'écran. On la garde au même
     endroit : carte qui porte le focus (le bouton « Hint »), sinon celle qui est au milieu de l'écran, sinon la première visible. */
  function keepAnchor(change) {
    const app = document.getElementById("app");
    const cards = app ? Array.from(app.querySelectorAll(".qq, .ann")) : [];
    const active = document.activeElement;
    let anchor = active && active.closest && app && app.contains(active) ? active.closest(".qq, .ann") : null;
    if (!anchor) {
      const mid = window.innerHeight / 2;
      anchor = cards.find((c) => { const r = c.getBoundingClientRect(); return r.top <= mid && r.bottom >= mid; }) || cards.find((c) => c.getBoundingClientRect().bottom > 0) || null;
    }
    const before = anchor ? anchor.getBoundingClientRect().top : 0;
    change();
    if (!anchor || !anchor.isConnected) return;
    const shift = anchor.getBoundingClientRect().top - before;
    if (Math.abs(shift) > 1) window.scrollBy(0, shift);
  }

  function reveal() {
    checkStatus();
    loadIndex().then(() => renderHeader());
    if (S.open) return;
    S.open = true;
    D.drawer.hidden = false;
    keepAnchor(() => document.body.classList.add("chat-open"));
    D.toggle.setAttribute("aria-expanded", "true");
    D.toggle.classList.remove("chat-unread");
    applyModal();
    resumePoll();
    save();
  }

  // sous 640 px le tiroir couvre toute la page : le fond devient inerte, sinon le focus clavier
  // part dans un quiz invisible (réponses, « Valider la partie »).
  function applyModal() {
    const modal = S.open && NARROW.matches;
    for (const n of [document.getElementById("app"), document.querySelector(".topbar"), document.getElementById("bar")]) {
      if (n) n.inert = modal;
    }
    // plein écran + fond inerte = boîte de dialogue ; aria-modal n'a de sens qu'avec role="dialog"
    D.drawer.setAttribute("role", modal ? "dialog" : "complementary");
    if (modal) D.drawer.setAttribute("aria-modal", "true");
    else D.drawer.removeAttribute("aria-modal");
  }

  function open() {
    reveal();
    if (isTake()) {
      if (S.view === "chat" && (S.chat ? allowedChat(S.chat) : allowedContext(S.draft))) focusInput();
      else openHint();
      return;
    }
    if (S.view === "list") showList();
    focusInput();
  }

  function close() {
    if (!S.open) return;
    S.open = false;
    D.drawer.hidden = true;
    keepAnchor(() => document.body.classList.remove("chat-open"));
    D.toggle.setAttribute("aria-expanded", "false");
    applyModal();
    pausePoll();
    save();
    if (!document.activeElement || document.activeElement === document.body || D.drawer.contains(document.activeElement)) document.querySelector(".side-chat")?.focus();
  }

  function focusInput() {
    if (!S.open) return;
    if (!D.form.hidden && !D.input.disabled) D.input.focus();
    else D.close.focus();
  }

  // focus rendu à la saisie sans jamais le voler à la page (l'élève peut être en train
  // de répondre à une question pendant qu'une réponse arrive)
  function refocus() {
    const active = document.activeElement;
    if (!active || active === document.body || D.drawer.contains(active)) focusInput();
  }

  function save() {
    try { sessionStorage.setItem(SESSION_KEY, JSON.stringify({ open: S.open, id: (S.chat && S.chat.id) || null })); } catch (_) { /* stockage bloqué */ }
  }

  function loadSession() {
    try {
      const v = JSON.parse(sessionStorage.getItem(SESSION_KEY));
      return v && typeof v === "object" ? v : null;
    } catch (_) { return null; }
  }

  function checkStatus() {
    if (!S.status) {
      S.available = true;                          // nouvelle tentative : on repart d'un tiroir utilisable
      setBanner("");
      updateCompose();
      S.status = req("GET", "/api/claude/status").then((r) => {
        const st = r.ok && r.data && typeof r.data === "object" ? r.data : null;
        if (st && st.model) D.model.textContent = modelName(st.model);
        if (!st || !st.available) {
          S.status = null;                         // échec non mémorisé : on redemande à la prochaine ouverture
          S.available = false;
          setBanner(st ? UNAVAILABLE : `Chat with Claude is not available: ${errorText(r)}.`);
        }
        updateCompose();
        return st;
      });
    }
    return S.status;
  }

  function setBanner(text) {
    D.banner.textContent = text || "";
    D.banner.hidden = !text;
  }

  const currentContext = () => (S.view === "chat" ? (S.chat ? S.chat.context : S.draft) : null);
  /** Clé du cours de la conversation affichée (null : chat général ou liste). */
  function scopeCourse() {
    const c = currentContext();
    if (!c || c.kind === "general") return null;
    const qid = c.quiz_id || (c.attempt_id ? quizOfAttempt(c.attempt_id) : null);
    const f = qid ? findQuiz(qid) : null;
    return c.course_key || (f && f.course.key) || null;
  }

  const SUGGEST = {
    general: ["What should I revise first?", "Which quizzes are unfinished?"],
    course: ["Summarise my notes for this course", "What are my weak topics?", "Which slides should I reread?"],
    attempt: ["Where did I go wrong?", "What should I revise from these mistakes?"],
    hint: ["Give me a hint", "Which part of my notes should I reread?"],
  };
  function renderSuggest() {
    const c = currentContext();
    const rows = c ? SUGGEST[c.kind === "question" ? "attempt" : c.kind === "theme" || c.kind === "quiz" ? "course" : c.kind] : null;
    D.suggest.hidden = !rows;
    D.suggest.replaceChildren(...(rows || []).map((q) => el("button", { class: "btn small ghost", type: "button",
      onclick: () => { if (S.stream || S.sending || S.polling || !S.available) return; D.input.value = q; submit(); } }, q)));
  }

  function render() {
    renderSuggest();
    renderHeader();
    updateCompose();
  }

  function renderHeader() {
    const inChat = S.view === "chat";
    D.back.hidden = !inChat;
    const ctx = inChat ? (S.chat ? S.chat.context : S.draft) || {} : defaultContext();
    const hint = (inChat && S.chat ? S.chat.mode === "hint" : false) || ctx.kind === "hint";
    const loading = inChat && !S.chat && !S.draft;
    D.title.textContent = !inChat ? (isTake() ? "Hints" : "Conversations")
      : S.chat ? (S.chat.title ? shortTitle(S.chat) : "Conversation")
      : loading ? "Conversation" : "New conversation";
    D.title.title = inChat && S.chat ? S.chat.title || "" : "";
    const addLabel = isTake() ? "New hint conversation" : "New conversation";
    D.add.title = addLabel;
    D.add.setAttribute("aria-label", addLabel);
    const about = inChat && !loading && S.qid && ["hint", "attempt", "question"].includes(ctx.kind) ? S.qid : null;
    D.chip.textContent = contextLabel(about ? { ...ctx, kind: "question", question_id: about } : ctx.kind === "question" ? { ...ctx, kind: "attempt" } : ctx);
    D.chipX.hidden = !about;
    D.chip.classList.toggle("chat-chip-about", !!about);
    D.scope.hidden = !inChat || loading || !S.caps.includes("scope");
    D.scope.replaceChildren(...(ctx.kind === "general" ? [svg("globe"), "Whole app"] : [svg("lock"), "This course only"]));
    // pas de classe « hint » nue : style.css la réserve aux consignes des questions (italique, marges)
    D.chip.classList.toggle("chat-hint", hint);
    D.chip.hidden = !inChat || loading;
    D.hintNote.hidden = !hint;
    D.ctx.hidden = (!inChat || loading) && !hint;
    D.drawer.classList.toggle("chat-mode-hint", hint);
    // mode indice aux couleurs de la partie passée, comme le reste de la page
    const part = hint ? partClass(ctx.part) : "";
    for (const k of ["core", "deep", "all"]) D.drawer.classList.toggle(`chat-part-${k}`, part === `chat-part-${k}`);
  }

  function updateCompose() {
    const busy = !!S.stream || S.polling || S.sending;
    const hint = S.view === "chat" ? (S.chat ? S.chat.mode === "hint" : (S.draft || {}).kind === "hint") : isTake();
    D.input.disabled = !S.available || busy;
    D.send.disabled = !S.available || busy;
    D.stop.hidden = !(S.stream || S.polling);
    D.stop.disabled = false;
    // placeholder sur une seule ligne quelle que soit la largeur du tiroir (300 à 440 px) : le sujet
    // de la nouvelle conversation est déjà écrit dans le bouton « + Nouvelle conversation » de la liste
    D.input.placeholder = !S.available ? "Claude Code unavailable"
      : busy ? "Claude is replying…"
      : S.view === "list" ? (isTake() ? "Ask for a hint…" : "Write your question…")
      : hint ? "Ask for a hint…" : "Write your message…";
    D.input.title = S.view === "list" && S.available && !busy ? `New conversation: ${contextLabel(defaultContext())}` : "";
    D.toggle.classList.toggle("chat-live", !!S.stream);
    D.log.setAttribute("aria-busy", S.stream ? "true" : "false");
  }

  function autosize() {
    const t = D.input;
    t.style.height = "auto";
    t.style.height = `${Math.min(t.scrollHeight + 2, 180)}px`;
  }

  const nearBottom = () => D.body.scrollHeight - D.body.scrollTop - D.body.clientHeight < 90;
  const scrollBottom = () => { D.body.scrollTop = D.body.scrollHeight; };

  function announce(text) {
    D.live.textContent = "";
    setTimeout(() => { D.live.textContent = text; }, 30);
  }

  // ---------------------------------------------------------------- navigation entre vues

  // quitter la conversation affichée : le flux est abandonné (le serveur termine quand même le tour)
  function leaveChat() {
    if (S.stream) {
      const st = S.stream;
      S.stream = null;
      cancelAnimationFrame(st.raf);
      try { st.ctrl.abort(); } catch (_) { /* déjà terminé */ }
    }
    stopPoll();
    S.chat = null;
    S.draft = null;
    S.qid = null;
    S.pendingClick = null;
  }

  async function showList(course = null) {
    S.listCourse = course;
    leaveChat();
    const token = ++S.nav;
    S.view = "list";
    D.log.hidden = true;
    D.list.hidden = false;
    render();
    save();
    D.list.replaceChildren(el("p", { class: "chat-empty" }, "Loading…"));
    let chats;
    try {
      await loadIndex();
      chats = await fetchChats(S.listCourse ? { course: S.listCourse } : {}, S.showArchived);
    } catch (err) {
      if (token !== S.nav) return;
      D.list.replaceChildren(listNewButton(), el("p", { class: "chat-notice error" }, `Could not load the conversations: ${err.message}.`));
      return;
    }
    if (token !== S.nav) return;
    render();
    renderList(chats);
  }

  async function fetchChats(filters, archived = false) {
    const p = new URLSearchParams();
    if (isTake()) {
      p.set("quiz", String(S.page.ctx.quiz_id || ""));
      p.set("mode", "hint");
    } else {
      for (const [k, v] of Object.entries(filters || {})) if (v) p.set(k, v);
    }
    if (archived) p.set("archived", "1");
    const qs = p.toString();
    const r = await req("GET", `/api/chats${qs ? `?${qs}` : ""}`);
    if (!r.ok) throw new Error(errorText(r));
    const chats = ((r.data && r.data.chats) || []).filter((m) => m && UUID_RE.test(String(m.id)) && allowedChat(m));
    const at = (m) => Date.parse(m.updated_at) || 0;
    return chats.sort((a, b) => at(b) - at(a));
  }

  function filtersFor(c) {
    if (c.quiz_id) return { quiz: c.quiz_id };
    if (c.attempt_id) return { attempt: c.attempt_id };
    if (c.course_key) return { course: c.course_key };
    return {};
  }

  function listNewButton() {
    return el("button", { class: "chat-new", type: "button", onclick: () => newChat() },
      el("span", { class: "chat-new-plus", "aria-hidden": "true" }, "+"),
      el("span", { class: "chat-new-text" }, isTake() ? "New hint conversation" : "New conversation",
        el("span", { class: "chat-new-ctx" }, contextLabel(defaultContext()))));
  }

  function groupOf(c) {
    c = c || {};
    const qid = c.quiz_id || (c.attempt_id ? quizOfAttempt(c.attempt_id) : null);
    const f = qid ? findQuiz(qid) : null;
    const key = c.course_key || (f && f.course.key) || null;
    if (!key && !qid) return { key: "_general", label: "General", sub: "", subLabel: "" };
    const label = contextCourseName(c) || key || "Other";
    if (!qid) return { key: key || "_other", label, sub: "", subLabel: "" };
    const q = f && f.quiz;
    const title = q && q.title ? q.title.replace(new RegExp(`^${label.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\s*[—–:-]\\s*`), "") : "";
    return { key: key || "_other", label, sub: qid, subLabel: [c.quiz_label || (q && q.scope && q.scope.label), title].filter(Boolean).join(" — ") || qid };
  }

  function renderList(chats) {
    const nodes = [listNewButton()];
    if (isTake()) nodes.push(el("p", { class: "chat-note" }, "During the quiz, only your hint conversations for this part are available."));
    if (!chats.length) {
      nodes.push(el("p", { class: "chat-empty" }, S.showArchived ? "No conversations." : "No conversations yet: write your question below."));
    }
    const groups = new Map();
    for (const m of chats) {
      const g = groupOf(m.context);
      if (!groups.has(g.key)) groups.set(g.key, { label: g.label, subs: new Map() });
      const grp = groups.get(g.key);
      if (!grp.subs.has(g.sub)) grp.subs.set(g.sub, { label: g.subLabel, items: [] });
      grp.subs.get(g.sub).items.push(m);
    }
    for (const grp of groups.values()) {
      const sec = el("section", { class: "chat-group" }, el("h3", { class: "chat-group-title" }, grp.label));
      for (const sub of grp.subs.values()) {
        if (sub.label) sec.append(el("h4", { class: "chat-sub-title" }, sub.label));
        sec.append(el("ul", { class: "chat-items" }, sub.items.map(listItem)));
      }
      nodes.push(sec);
    }
    nodes.push(el("button", { class: "chat-link", type: "button", onclick: () => { S.showArchived = !S.showArchived; showList(S.listCourse); } },
      S.showArchived ? "Hide archived" : "Show archived"));
    D.list.replaceChildren(...nodes);
  }

  function listItem(m) {
    const n = Number(m.message_count) || 0;
    const main = el("button", { class: "chat-item-main", type: "button", title: m.title || "", onclick: () => openChat(m.id, m) },
      el("span", { class: "chat-item-top" },
        m.busy ? el("span", { class: "chat-busy", title: "Claude is replying", "aria-label": "Claude is replying" }) : null,
        el("span", { class: "chat-item-title" }, shortTitle(m) || "Conversation"),
        m.mode === "hint" ? el("span", {
          class: `chat-badge chat-hint ${partClass((m.context || {}).part)}`,
          title: `Hint conversation · ${CQ.PART_LABEL[normPart((m.context || {}).part)] || "full quiz"}`,
        }, "Hint") : null,
        m.archived ? el("span", { class: "chat-badge" }, "Archived") : null),
      el("span", { class: "chat-item-preview" }, plain(m.last_preview) || "No messages yet"),
      el("span", { class: "chat-item-date" }, relDate(m.updated_at), n ? ` · ${n} message${n > 1 ? "s" : ""}` : ""));
    const action = el("button", {
      class: "chat-item-action", type: "button",
      title: m.archived ? "Restore the conversation" : "Archive the conversation",
      onclick: () => archive(m, !m.archived),
    }, m.archived ? "Restore" : "Archive");
    return el("li", { class: `chat-item${m.archived ? " archived" : ""}${m.busy ? " busy" : ""}` }, main, action);
  }

  async function archive(m, flag) {
    const r = await req("PATCH", `/api/chats/${m.id}`, { archived: flag });
    if (!r.ok) {
      toast(`Failed: ${errorText(r)}`, true);
      return;
    }
    toast(flag ? "Conversation archived." : "Conversation restored.");
    if (S.view === "list") showList(S.listCourse);
  }

  async function openChat(id, known, { quiet = false } = {}) {
    if (!UUID_RE.test(String(id))) return false;
    if (S.view === "chat" && S.chat && S.chat.id === id) {
      focusInput();
      return true;
    }
    leaveChat();
    const token = ++S.nav;
    S.view = "chat";
    S.chat = known && allowedChat(known) ? known : null;
    D.list.hidden = true;
    D.log.hidden = false;
    D.log.replaceChildren(el("p", { class: "chat-empty" }, "Loading…"));
    render();
    const [r] = await Promise.all([req("GET", `/api/chats/${id}`), loadIndex(), S.capsReady]);
    if (token !== S.nav) return false;
    if (!r.ok || !r.data || !r.data.chat) {
      if (!quiet) toast(r.status === 404 ? "Conversation not found." : `Could not open the conversation: ${errorText(r)}.`, true);
      if (isTake()) await openHint(); else await showList();
      return false;
    }
    const meta = r.data.chat;
    if (!allowedChat(meta)) {
      if (!quiet) toast(REFUSED, true);
      await openHint();
      return false;
    }
    S.chat = meta;
    S.qid = meta.mode === "hint" && typeof meta.last_question_id === "string" ? meta.last_question_id : (meta.context || {}).kind === "question" ? meta.context.question_id : null;
    save();
    render();
    renderHistory(Array.isArray(r.data.messages) ? r.data.messages : [], r.data.transcript);
    if (meta.busy) startPoll();
    focusInput();
    return true;
  }

  function openDraft(context) {
    leaveChat();
    ++S.nav;
    S.view = "chat";
    S.draft = context;
    D.list.hidden = true;
    D.log.hidden = false;
    D.log.replaceChildren(intro(context));
    render();
    save();
  }

  function newChat() {
    const cur = normContext(currentContext());
    openDraft(!isTake() && cur && cur.kind !== "question" ? cur : defaultContext());
    focusInput();
  }

  // ouvre la conversation la plus récente (non archivée) de ce contexte, sinon un brouillon ; pré-remplit prompt
  async function openContext(context, prompt, qid) {
    context = normContext(context);
    if (!context) return;
    if (isTake() && !allowedContext(context)) {
      context = hintContext();                 // le texte cité (prompt) reste : c'est la sélection de l'étudiant
    }
    reveal();
    const current = S.view === "chat" && (S.chat ? sameContext(S.chat.context, context) && !S.chat.archived : sameContext(S.draft, context));
    if (!current) {
      const token = ++S.nav;
      let target = null;
      try {
        target = (await fetchChats(filtersFor(context))).find((m) => !m.archived && sameContext(m.context, context)) || null;
      } catch (_) { /* liste indisponible : brouillon */ }
      if (token !== S.nav) return;
      if (target) await openChat(target.id, target);
      else openDraft(context);
      if (S.view !== "chat") return;
    }
    if (prompt) prefill(prompt);
    if (qid) { S.qid = S.pendingClick = String(qid); renderHeader(); }
    focusInput();
  }

  const openHint = (qid) => openContext(hintContext(), null, qid);

  function prefill(text) {
    const cur = D.input.value.trim();
    if (!cur || cur === S.lastPrefill.trim()) {
      D.input.value = text;
      S.lastPrefill = text;
      autosize();
    }
    requestAnimationFrame(() => {
      try { D.input.setSelectionRange(D.input.value.length, D.input.value.length); } catch (_) { /* champ désactivé */ }
    });
  }

  // ---------------------------------------------------------------- historique

  function intro(context) {
    const hint = context && context.kind === "hint";
    return el("div", { class: `chat-intro${hint ? ` chat-hint ${partClass(context.part)}` : ""}` },
      hint
        ? "Ask for a hint on a question: Claude points you in the right direction (a reminder of a notion, a question, a section of the notes to reread) without ever giving you the answer or confirming an option."
        : "Ask Claude your question. It can read your quizzes, your results and your notes. It can suggest a change to a note, which is only made if you click Apply. The conversation is saved in Claude Code: it remembers the previous messages.");
  }

  const notice = (kind, text) => el("div", { class: `chat-notice ${kind}`, role: kind === "error" ? "alert" : null }, text);

  function addNotice(kind, text) {
    const stick = nearBottom();
    D.log.append(notice(kind, text));
    if (stick) scrollBottom();
  }

  function renderHistory(messages, transcript) {
    const meta = S.chat;
    const nodes = [];
    const n = Number(meta.message_count) || 0;
    if (n > 0 && (meta.persisted === false || transcript === "missing")) {
      nodes.push(notice("warn", messages.length
        ? "Conversation not saved in Claude Code: Claude may not remember the previous messages."
        : `Conversation not saved in Claude Code: the history could not be found${meta.last_preview ? ` (last message: "${plain(meta.last_preview)}")` : ""}.`));
    }
    if (!messages.length) nodes.push(intro(meta.context));
    for (const m of messages) {
      if (!m || typeof m.text !== "string") continue;
      if (m.role !== "user" && !m.text && !(Array.isArray(m.tools) && m.tools.length)) continue;
      nodes.push(m.role === "user" ? userMsg(m.text, m.at) : assistantMsg(m.text, m.tools, m.at).node);
    }
    if (meta.last_error && meta.last_error !== "stopped") {
      nodes.push(notice("warn", `The last exchange did not end properly (${CODE_LABEL[meta.last_error] || meta.last_error}).`));
    }
    D.log.replaceChildren(...nodes);
    scrollBottom();
  }

  function userMsg(text, at) {
    return el("div", { class: "chat-msg chat-user" },
      el("div", { class: "chat-bubble", title: at ? dateFr(at) : null }, text));
  }

  function assistantMsg(text, tools, at) {
    const toolsBox = el("div", { class: "chat-tools" });
    for (const t of Array.isArray(tools) ? tools : []) addTool(toolsBox, t);
    toolsBox.hidden = !toolsBox.childElementCount;
    const bubble = el("div", { class: "chat-bubble md", title: at ? dateFr(at) : null });
    const shown = extractEdits(text);
    if (shown.text) bubble.innerHTML = md(shown.text);  // md() échappe tout sauf son sous-ensemble
    bubble.hidden = !shown.text;            // tour interrompu après un outil : pas de rectangle vide
    const node = el("div", { class: "chat-msg chat-assistant" }, el("div", { class: "chat-who" }, "Claude"), toolsBox, bubble);
    decorate(node, text);
    return { node, toolsBox, bubble };
  }

  function addTool(box, t) {
    const name = String((t && t.name) || "tool");
    const detail = String((t && t.detail) || "");
    const isPath = /^(\/|~|[A-Za-z]:\\)/.test(detail);
    const label = isPath ? detail.split(/[\\/]/).filter(Boolean).pop() : name === "Grep" && detail ? `"${detail}"` : detail || name;
    const key = `${name}\u001f${label}`;   // séparateur improbable dans un nom d'outil ou un chemin
    const last = box.lastElementChild;
    if (last && last.dataset.key === key) {           // même lecture répétée : compteur plutôt qu'une ligne de plus
      const count = (Number(last.dataset.count) || 1) + 1;
      last.dataset.count = String(count);
      last.querySelector(".chat-tool-count").textContent = `×${count}`;
    } else {
      box.append(el("div", { class: "chat-tool", title: detail ? `${name}: ${detail}` : name, "data-key": key },
        el("span", { class: "chat-tool-icon", "aria-hidden": "true" }, svg(TOOL_ICON[name] || "tool")),
        el("span", { class: "chat-tool-text" }, label),
        el("span", { class: "chat-tool-count" })));
    }
    box.hidden = false;
  }

  const notesUrl = (slug, tail = "") => `/api/courses/${encodeURIComponent(slug)}/notes${tail}`;
  const navCourses = () => ((CQ.nav && CQ.nav.get && CQ.nav.get()) || {}).courses || [];
  /** Cours d'une proposition : celui de la conversation ; dans le chat général, celui que Claude nomme, s'il existe. */
  function courseFor(named) {
    const key = scopeCourse();
    if (key) return navCourses().find((c) => c.key === key) || null;
    const n = String(named || "").toLowerCase();
    return navCourses().find((c) => [c.key, c.slug, c.name].some((x) => String(x || "").toLowerCase() === n)) || null;
  }

  function decorate(node, text) {
    node.querySelectorAll(".chat-edit, .chat-edit-bad, .chat-save, .chat-ask").forEach((x) => x.remove());
    const ctx = currentContext();
    if (!ctx || ctx.kind === "hint") return;
    const { text: shown, proposals, unreadable } = extractEdits(text);
    if (S.caps.includes("edit")) for (const p of proposals) node.append(editCard(p));
    if (unreadable) node.append(el("div", { class: "chat-notice warn chat-edit-bad" }, "Claude's suggestion couldn't be read: ask again."));
    if (shown && CQ.notes && CQ.notes.save) {
      node.append(el("button", { class: "btn small ghost chat-save", type: "button", onclick: (e) => (S.caps.includes("edit") ? askBeforeSaving(e.currentTarget, shown) : saveReply(e.currentTarget, shown)) }, "＋ Save to a note"));
    }
  }

  /** Envoie un message préparé par un bouton, sans toucher à ce que l'étudiant est en train d'écrire. */
  function sendNow(message) {
    if (S.stream || S.sending || S.polling || !S.available || !S.chat) { toast("Claude is busy: try again in a moment.", true); return false; }
    const draft = D.input.value;
    D.input.value = message;                             // submit() lit et vide le champ avant son premier await
    submit();
    D.input.value = draft;
    autosize();
    return true;
  }

  /** Petit champ « précise avant que Claude modifie » + son bouton ; Entrée envoie. */
  function askRow(placeholder, label, send, ...more) {
    const input = el("input", { type: "text", class: "chat-ask-input", placeholder, "aria-label": placeholder, maxlength: "500",
      onkeydown: (e) => { if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); send(input.value.trim()); } } });
    return el("div", { class: "chat-ask" }, input, el("button", { type: "button", class: "btn small ghost", onclick: () => send(input.value.trim()) }, label), ...more);
  }

  function askBeforeSaving(button, text) {
    const start = text.replace(/\s+/g, " ").slice(0, 80);
    const row = askRow("Instructions for Claude: which note, which part, how short…", "Ask Claude", (info) => {
      const sent = sendNow(`Add your reply that starts with “${start}” to my notes or cheat sheet.${info ? ` My instructions: ${info}` : ""}`);
      if (sent) row.replaceWith(button);
    }, el("button", { type: "button", class: "btn small ghost", title: "Copy the reply into a note without changing it",
      onclick: () => { row.replaceWith(button); saveReply(button, text); } }, "Add as is"));
    button.replaceWith(row);
    row.querySelector("input").focus();
  }

  function saveReply(button, text) {
    const r = button.getBoundingClientRect();
    const to = (course) => CQ.notes.save({ slug: course.slug, name: course.name, text }, r.left, r.bottom + 6);
    const key = scopeCourse();
    if (key) { const c = navCourses().find((x) => x.key === key); if (c) to(c); return; }
    CQ.ui.menu(r.left, r.bottom + 6, navCourses().map((c) => ({ label: c.name, onSelect: () => setTimeout(() => to(c), 0) })), { label: "Which course?" });
  }

  function editCard(p) {
    const course = courseFor(p.course);
    const head = el("div", { class: "chat-edit-head" }, "Suggested change");
    const diff = el("div", { class: "chat-edit-diff" },
      p.op === "replace" ? el("div", { class: "del" }, p.old) : null, p.new ? el("div", { class: "add" }, p.new) : null);
    const foot = el("div", { class: "chat-edit-foot" });
    const card = el("div", { class: "chat-edit" }, head, diff, foot);
    const say = (t, kind = "muted") => foot.replaceChildren(el("span", { class: kind }, t));
    const button = (label, cls, fn) => el("button", { type: "button", class: `btn small ${cls}`, onclick: fn }, label);
    if (!course) { say("Unknown course: nothing can be changed."); return card; }

    /** La note visée, relue à chaque fois (jamais celle d'il y a une minute). */
    async function find() {
      const r = await req("GET", notesUrl(course.slug));
      if (!r.ok) throw new Error(errorText(r));
      const notes = (r.data && r.data.notes) || [];
      return p.op === "create" ? notes.find((n) => n.title === (p.title || "Untitled note") && n.markdown.trim() === p.new.trim()) || null
        : notes.find((n) => n.id === p.note) || null;
    }
    async function refresh() {
      try {
        const note = await find();
        head.textContent = `${course.name} · ${p.op === "create" ? `New note “${p.title || "Untitled note"}”` : note ? note.title : "unknown note"}`;
        if (p.op === "create") { if (note) say("✓ In your notes", "ok"); else ready(); return; }
        if (!note) { say("This note does not exist any more."); return; }
        const next = applyEdit(note.markdown, p);
        if (next.state === "applied") say("✓ Applied", "ok");
        else if (next.state === "stale") say(`Can't apply: ${next.why}.`);
        else ready();
      } catch (err) { say(`Could not read the notes: ${err.message}`); }
    }
    function ready() {
      const revise = (info) => {
        if (!info) return;
        const what = p.op === "create" ? `the new note “${p.title || "Untitled note"}”` : p.note === "cheat" ? "the cheat sheet" : `the note ${p.note}`;
        if (sendNow(`Before I apply your change to ${what} (“${(p.new || p.old).replace(/\s+/g, " ").slice(0, 80)}”), revise it: ${info}`)) say("Replaced by a new suggestion below");
      };
      const row = askRow("Anything to specify first? (optional)", "Revise", revise);
      // un champ rempli passe avant « Apply » : l'instruction ne doit jamais être ignorée en silence
      const go = () => { const info = row.querySelector("input").value.trim(); if (info) revise(info); else apply(); };
      foot.replaceChildren(row, button("Apply", "solid", go), button("Discard", "ghost", () => say("Discarded, nothing changed")));
    }
    const changed = () => CQ.emit("notes:changed", { slug: course.slug });
    async function apply() {
      say("Applying…");
      try {
        if (p.op === "create") {
          const r = await req("POST", notesUrl(course.slug), { title: p.title || "Untitled note", markdown: p.new, tags: [] });
          if (!r.ok) throw new Error(errorText(r));
          changed();
          done(async () => req("DELETE", notesUrl(course.slug, `/${r.data.id}`)));
          return;
        }
        const note = await find();
        if (!note) throw new Error("this note does not exist any more");
        if (CQ.notes && CQ.notes.hasDraft && CQ.notes.hasDraft(course.slug, note.id)) {
          toast("Save or cancel your own edit of this note first.", true);
          ready();
          return;
        }
        const next = applyEdit(note.markdown, p);
        if (next.state !== "ready") { refresh(); return; }
        const r = await req("PUT", notesUrl(course.slug, `/${note.id}`), { markdown: next.markdown, revision: note.revision });
        if (!r.ok) throw new Error(r.status === 409 ? "the note changed meanwhile, try again" : errorText(r));
        changed();
        done(async () => req("PUT", notesUrl(course.slug, `/${note.id}`), { markdown: note.markdown, revision: r.data.revision }));
      } catch (err) {
        foot.replaceChildren(el("span", { class: "ko" }, `Not applied: ${err.message}.`), button("Retry", "ghost", apply));
      }
    }
    function done(undo) {
      foot.replaceChildren(el("span", { class: "ok" }, "✓ Applied"), button("Undo", "ghost", async () => {
        const r = await undo();
        if (!r.ok) { say(r.status === 409 ? "Can't undo: the note changed since." : `Can't undo: ${errorText(r)}`); return; }
        changed();
        refresh();
      }));
    }
    say("Checking the note…");
    refresh();
    return card;
  }

  const typing = () => el("span", { class: "chat-typing", role: "img", "aria-label": "Claude is writing" }, el("span"), el("span"), el("span"));

  // ---------------------------------------------------------------- envoi et flux

  async function submit() {
    const text = D.input.value;
    if (!text.trim() || S.stream || S.sending || S.polling || !S.available) return;
    if (S.view === "list") {
      const ctx = defaultContext();
      if (!allowedContext(ctx)) return;
      openDraft(ctx);
    }
    if (S.view !== "chat") return;

    if (!S.chat) {                                     // brouillon : la conversation est créée au premier envoi
      const ctx = S.draft;
      if (!ctx || !allowedContext(ctx)) return;
      S.sending = true;
      updateCompose();
      const r = await req("POST", "/api/chats", { context: ctx });
      S.sending = false;
      if (S.draft !== ctx) { updateCompose(); return; }  // vue changée entre-temps
      if (!r.ok || !r.data || !UUID_RE.test(String(r.data.id))) {
        updateCompose();
        addNotice("error", `Could not create the conversation: ${errorText(r)}.`);
        return;
      }
      S.chat = r.data;
      S.draft = null;
      save();
      render();
      D.log.replaceChildren();
    }

    const meta = S.chat;
    // question visée par ce tour, dans l'ordre du serveur (chat_store._hint_question) : bouton 💡 Indice / 💬 Discuter,
    // puis mention dans le message (« et pour la b2 ? »), puis tour précédent. Seul le clic sur un bouton compte
    // comme un indice demandé (`clicked`, consommé ici : un clic = au plus un indice, rendu si l'envoi échoue).
    const clicked = S.pendingClick;
    S.pendingClick = null;
    const about = ["hint", "attempt", "question"].includes((meta.context || {}).kind);
    const qid = clicked || (meta.mode === "hint" ? mentionedQid(text, normPart((meta.context || {}).part)) || S.qid : about ? S.qid : null);
    const page = CQ.page || S.page;
    const body = { text };
    // question_id: null est explicite (exercice retiré par ×) : le serveur n'en reprend pas un ancien
    if (page && page.name) body.page = { name: page.name, ctx: { ...(page.ctx || {}), ...(about ? { question_id: qid || null } : {}) } };

    D.log.querySelector(".chat-intro")?.remove();
    const userNode = userMsg(text, null);
    D.log.append(userNode);
    D.input.value = "";
    S.lastPrefill = "";
    autosize();
    const a = assistantMsg("", [], null);
    a.bubble.hidden = false;
    a.bubble.classList.add("chat-streaming");
    a.bubble.append(typing());
    D.log.append(a.node);
    scrollBottom();

    const st = { chatId: meta.id, ctrl: new AbortController(), text: "", a, raf: 0 };
    S.stream = st;
    updateCompose();

    let res;
    try {
      res = await fetch(`/api/chats/${meta.id}/messages`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), signal: st.ctrl.signal,
      });
    } catch (_) {
      if (S.stream !== st) return;                     // conversation quittée
      failBeforeStream(st, userNode, text, 0, null, clicked);
      return;
    }
    if (!res.ok) {
      let data = null;
      try { data = await res.json(); } catch (_) { /* corps non JSON */ }
      if (S.stream !== st) return;
      failBeforeStream(st, userNode, text, res.status, data, clicked);
      return;
    }

    if (qid && meta.mode === "hint") {
      S.qid = qid;                                     // les messages de suivi visent encore cette question
      renderHeader();
      // `hints` ne compte que les indices demandés par le bouton 💡 : « merci ! », « reformule ? » ou
      // « et pour la b2 ? » gardent le contexte côté serveur sans gonfler le compteur de la tentative
      if (clicked && isTake()) CQ.emit("hint:used", { quiz_id: S.page.ctx.quiz_id, part: normPart(S.page.ctx.part), qid: clicked });
    }

    let ended = false;
    try {
      const reader = res.body.getReader();
      const dec = new TextDecoder();
      let buf = "";
      for (;;) {
        const { value, done } = await reader.read();
        if (S.stream !== st) return;
        if (done) break;
        buf += dec.decode(value, { stream: true });
        let nl;
        while ((nl = buf.indexOf("\n")) >= 0) {
          const line = buf.slice(0, nl).trim();
          buf = buf.slice(nl + 1);
          if (line && onEvent(st, line)) ended = true;
        }
      }
      buf += dec.decode();
      if (buf.trim() && onEvent(st, buf.trim())) ended = true;
    } catch (_) {
      if (S.stream !== st) return;                     // AbortError : conversation quittée
    }
    if (S.stream !== st) return;
    if (!ended) {
      paint(st, true);
      addNotice("error", "Connection lost: the reply may be incomplete.");
    }
    endStream(st);
  }

  function failBeforeStream(st, userNode, text, status, data, clicked) {
    st.a.node.remove();
    userNode.classList.add("chat-failed");
    userNode.title = "Message not sent";
    S.stream = null;
    if (clicked && !S.pendingClick) S.pendingClick = clicked;   // message non parti : le clic compte au prochain envoi
    addNotice("error", httpError(status, data));
    if (!D.input.value.trim()) {                       // on rend le texte pour pouvoir réessayer
      D.input.value = text;
      autosize();
    }
    updateCompose();
    if (status === 409) startPoll();
    // la CLI a disparu depuis l'ouverture du tiroir : on redemande le statut pour afficher
    // le bandeau explicatif et couper la saisie plutôt que de laisser réessayer dans le vide
    if (status === 503) {
      S.status = null;
      checkStatus();
    }
    focusInput();
  }

  // traite une ligne NDJSON ; true si c'est le dernier événement (done / error)
  function onEvent(st, line) {
    let ev;
    try { ev = JSON.parse(line); } catch (_) { return false; }
    if (!ev || typeof ev !== "object") return false;
    switch (ev.type) {
      case "start":
        if (ev.model) D.model.textContent = modelName(ev.model);
        return false;
      case "delta":
        if (typeof ev.text === "string" && ev.text) {
          st.text += ev.text;
          paint(st, false);
        }
        return false;
      case "tool": {
        const stick = nearBottom();
        addTool(st.a.toolsBox, ev);
        if (stick) scrollBottom();
        return false;
      }
      case "done":
        if (typeof ev.text === "string" && ev.text.trim()) st.text = ev.text;
        paint(st, true);
        if (ev.persisted === false) addNotice("warn", "Conversation not saved in Claude Code: Claude will not remember this exchange.");
        announce("Claude replied.");
        return true;
      case "error": {
        paint(st, true);
        const label = CODE_LABEL[ev.code] || "Error";
        const msg = clean(ev.message);
        if (ev.code === "stopped") addNotice("muted", `${label}${st.text ? ": the start of the reply is kept" : ""}.`);
        else addNotice("error", `${label}${msg ? `: ${msg}` : ""}.`);
        announce(label);
        return true;
      }
      default:
        return false;
    }
  }

  // rendu Markdown recalculé au plus une fois par image
  function paint(st, final) {
    if (!final) {
      if (!st.raf) st.raf = requestAnimationFrame(() => { st.raf = 0; draw(st, false); });
      return;
    }
    cancelAnimationFrame(st.raf);
    st.raf = 0;
    draw(st, true);
  }

  function draw(st, final) {
    const stick = nearBottom();
    const b = st.a.bubble;
    const shown = extractEdits(st.text).text;
    if (shown) b.innerHTML = md(shown);
    else if (!final && !b.querySelector(".chat-typing")) b.replaceChildren(typing());
    else if (final) b.replaceChildren();
    b.classList.toggle("chat-streaming", !final);
    b.hidden = final && !shown;
    if (final && !st.text && !st.a.toolsBox.childElementCount) st.a.node.remove();
    if (final && st.text) decorate(st.a.node, st.text);
    if (stick) scrollBottom();
  }

  async function endStream(st) {
    cancelAnimationFrame(st.raf);
    st.a.bubble.classList.remove("chat-streaming");
    S.stream = null;
    updateCompose();
    if (!S.open) D.toggle.classList.add("chat-unread");
    refocus();
    const r = await req("GET", `/api/chats/${st.chatId}`);   // méta à jour (titre, persisted, busy…)
    if (r.ok && r.data && r.data.chat && S.chat && S.chat.id === st.chatId && !S.stream) {
      S.chat = r.data.chat;
      renderHeader();
    }
  }

  async function stop() {
    const id = S.stream ? S.stream.chatId : S.polling && S.chat ? S.chat.id : null;
    if (!id) return;
    D.stop.disabled = true;
    const r = await req("POST", `/api/chats/${id}/stop`, {});
    if (!r.ok) {
      toast(`Could not stop: ${errorText(r)}`, true);
      D.stop.disabled = false;
    } else if (S.polling && !S.stream) {
      pollNow();
    }
  }

  // conversation occupée (autre onglet, flux abandonné, 409) : on attend la fin puis on recharge l'historique
  function startPoll() {
    stopPoll();
    const id = S.chat && S.chat.id;
    if (!id) return;
    S.polling = true;
    D.log.querySelector(".chat-busy-note")?.remove();
    D.log.append(el("div", { class: "chat-notice muted chat-busy-note" }, typing(), " Claude is replying in this conversation…"));
    scrollBottom();
    updateCompose();
    S.pollT = setTimeout(() => pollNow(), 2000);
  }

  async function pollNow() {
    clearTimeout(S.pollT);
    const id = S.chat && S.chat.id;
    if (!S.polling || S.pollPaused || !id) return;
    const r = await req("GET", `/api/chats/${id}`);
    if (!S.polling || S.pollPaused || !S.chat || S.chat.id !== id) return;
    if (r.ok && r.data && r.data.chat && !r.data.chat.busy) {
      S.polling = false;
      S.chat = r.data.chat;
      render();
      renderHistory(Array.isArray(r.data.messages) ? r.data.messages : [], r.data.transcript);
      if (!S.open) D.toggle.classList.add("chat-unread");
      refocus();
      return;
    }
    S.pollFails = r.ok ? 0 : S.pollFails + 1;
    if (r.status === 404 || S.pollFails >= POLL_MAX_FAILS) {   // sans réponse du serveur, on rend la main
      stopPoll();
      D.log.querySelector(".chat-busy-note")?.remove();
      addNotice("error", r.status === 404
        ? "Conversation not found: it may have been deleted. Reload the page."
        : "Could not tell where Claude is at: reload the page to resume the conversation.");
      refocus();
      return;
    }
    S.pollT = setTimeout(() => pollNow(), 2500);
  }

  function stopPoll() {
    clearTimeout(S.pollT);
    S.pollT = 0;
    S.pollPaused = false;
    S.pollFails = 0;
    if (S.polling) {
      S.polling = false;
      updateCompose();
    }
  }

  // tiroir fermé : inutile d'interroger le serveur toutes les 2,5 s ; le sondage reprend à la réouverture
  function pausePoll() {
    if (!S.polling || S.pollPaused) return;
    clearTimeout(S.pollT);
    S.pollT = 0;
    S.pollPaused = true;
  }

  function resumePoll() {
    if (!S.polling || !S.pollPaused) return;
    S.pollPaused = false;
    S.pollFails = 0;
    S.pollT = setTimeout(() => pollNow(), 300);
  }

  // ---------------------------------------------------------------- démarrage : lien profond, session

  async function fromHash() {
    const m = HASH_RE.exec(location.hash);
    if (!m) return false;
    try { history.replaceState(history.state, "", location.pathname + location.search); } catch (_) { /* rien */ }
    reveal();
    if (m[1]) await openChat(m[1], null);
    else open();
    return true;
  }

  async function restore() {
    if (await fromHash()) return;
    const sess = loadSession();
    if (!sess || !sess.open) return;
    reveal();
    if (typeof sess.id === "string" && UUID_RE.test(sess.id)) await openChat(sess.id, null, { quiet: true });
    else open();
  }

  function onPage(p) {
    // on quitte le quiz (ou sa correction) : le chat ouvert là ne suit pas sur la page du cours
    const inQuiz = (name) => name === "take" || name === "results";
    if (S.started && S.open && S.page && inQuiz(S.page.name) && !inQuiz(p && p.name)) close();
    S.page = p && typeof p === "object" ? { name: String(p.name || "unknown"), ctx: p.ctx && typeof p.ctx === "object" ? p.ctx : {} } : { name: "unknown", ctx: {} };
    S.pageCtx = { kind: "general" };
    const seq = ++S.pageSeq;
    // l'index était relu à chaque rechargement : une tentative ou un quiz tout neuf doit rester connu du chat
    if (S.started) { S.index = null; if (S.open) loadIndex().then(() => renderHeader()); }
    pageContext(S.page).then((c) => {
      if (seq !== S.pageSeq || !c) return;
      S.pageCtx = c;
      // un chat de cours ouvert suit la page : sur un autre cours, celui de cet autre cours
      const open = currentContext();
      if (S.open && open && open.kind === "course" && c.kind === "course" && open.course_key !== c.course_key) openContext(c, null);
      render();
      if (S.open && S.view === "list" && !isTake()) D.list.querySelector(".chat-new-ctx")?.replaceChildren(contextLabel(defaultContext()));
    }).catch(() => {});
    D.toggle.title = isTake() ? "Hints from Claude (no answers)" : "Chat with Claude";
    if (!S.started) {
      S.started = true;
      restore();
      return;
    }
    // changement de page sans rechargement : lien profond vers une conversation, puis règle anti-triche réappliquée
    if (HASH_RE.test(location.hash)) fromHash();
    const allowed = S.view !== "chat" || (S.chat ? allowedChat(S.chat) : allowedContext(S.draft));
    if (S.open) {
      if (!allowed) openHint();
      else if (S.view === "list") showList();
      else render();
    } else if (!allowed) {
      leaveChat();
      S.view = "list";
      render();
    }
  }

  // ---------------------------------------------------------------- hooks

  // bouton calé à droite de l'en-tête, avant les points : dans .q-side (groupe de droite d'app.js) s'il existe,
  // sinon juste avant le dernier élément. Hors de .q-side, deux marges automatiques le centreraient.
  function placeInHead(card, btn) {
    const head = card.querySelector(".q-head");
    if (!head) { card.prepend(btn); return; }
    const side = head.querySelector(":scope > .q-side");
    if (side) side.prepend(btn);
    else if (head.children.length >= 2) head.lastElementChild.before(btn);
    else head.append(btn);
  }

  if (!build()) return;

  CQ.on("page", onPage);

  CQ.on("take:card", ({ card, q } = {}) => {
    if (!card || !q || !q.id) return;
    placeInHead(card, el("button", {
      class: "btn small ghost chat-q-btn", type: "button", title: `Ask Claude for a hint on ${q.id} (without the answer)`,
      "aria-label": `Hint for ${q.id}`, onclick: () => openHint(q.id),
    }, svg("bulb"), el("span", { class: "chat-q-label" }, "Hint")));
  });

  CQ.on("results:card", ({ card, q, attempt } = {}) => {
    if (!card || !q || !q.id || !attempt || !attempt.attempt_id) return;
    placeInHead(card, el("button", {
      class: "btn small ghost chat-q-btn", type: "button", title: `Discuss question ${q.id} with Claude`,
      "aria-label": `Discuss ${q.id} with Claude`,
      onclick: () => openContext({ kind: "attempt", attempt_id: attempt.attempt_id }, null, q.id),
    }, svg("bubble"), el("span", { class: "chat-q-label" }, "Discuss")));
  });

  // bouton discret d'un cours (page du cours, fenêtre Notes) : la conversation de CE cours
  // « Ask Claude » sur une sélection (notes ou quiz) : le chat du quiz si la sélection est dans un quiz, sinon celui du cours ;
  // le texte sélectionné arrive cité (Markdown) dans le champ, à compléter.
  CQ.on("chat:ask", async ({ slug, quizId, text } = {}) => {
    const prompt = `${String(text || "").trim().split("\n").map((l) => `> ${l}`).join("\n")}\n\n`;
    if (quizId) { openContext({ kind: "quiz", quiz_id: String(quizId), part: null }, prompt); return; }
    await loadIndex();
    const c = navCourses().find((x) => x.slug === slug);
    if (c) openContext({ kind: "course", course_key: c.key }, prompt);
  });

  CQ.on("chat:course", ({ slug } = {}) => {
    const c = navCourses().find((x) => x.slug === slug);
    if (c) openContext({ kind: "course", course_key: c.key }, null);
  });

  document.addEventListener("keydown", (e) => {                // Ctrl+K : le chat de toute l'application
    if (!(e.ctrlKey || e.metaKey) || e.altKey || e.shiftKey || String(e.key).toLowerCase() !== "k") return;
    e.preventDefault();
    openContext({ kind: "general" }, null);
  });

  S.capsReady = req("GET", "/api/ping").then((r) => {
    S.caps = (r.ok && r.data && Array.isArray(r.data.chat_caps) && r.data.chat_caps) || [];
    render();
  });

  CQ.on("chat:open", (p) => {
    if (!p || !p.context || typeof p.context.kind !== "string") return;
    openContext(p.context, typeof p.prompt === "string" ? p.prompt : null);
  });

  // Lecture seule du contexte de la conversation affichée (copie), ou null en vue liste : cheatsheet.js en déduit le cours
  // et la question de « Add to cheat sheet » pour un texte sélectionné dans le tiroir.
  CQ.chat = { context: () => { const c = S.view === "chat" ? (S.chat ? S.chat.context : S.draft) : null; return c ? { ...c } : null; } };

  if (CQ.page) onPage(CQ.page);                        // chargé après le premier rendu
})();

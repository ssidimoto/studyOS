"use strict";
/* course-quiz — chat avec Claude (local) : tiroir latéral #drawer, conversations persistantes (Claude Code),
   mode indice pendant un quiz (jamais la réponse). Contrat : schema.md, « Chat avec Claude (local) ».
   Aucune insertion HTML non échappée : md() (sous-ensemble sûr) pour les réponses de Claude, textContent ailleurs. */

(() => {
  if (typeof window === "undefined" || typeof document === "undefined" || !window.CQ) return;
  const CQ = window.CQ;
  const { el, md, toast, dateFr } = CQ.h;

  // ---------------------------------------------------------------- constantes

  const SESSION_KEY = "course-quiz:chat";
  const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
  const HASH_RE = /^#chat(?:=([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}))?$/;
  const HINT_PROMPT = (id) => `Donne-moi un indice pour la question ${id}, sans me donner la réponse.`;
  const DISCUSS_PROMPT = (id) => `Explique-moi la question ${id} : où est mon erreur ?`;
  const REFUSED = "Pendant un quiz, seules les conversations d'indices de ce quiz sont accessibles.";
  const UNAVAILABLE = "Claude Code est introuvable sur cette machine : installe la CLI « claude » (Claude Code), "
    + "vérifie qu'elle est dans le PATH du serveur, puis relance course-quiz.";
  // ids qui définissent le sujet d'une conversation, par kind (les champs ajoutés par le serveur sont ignorés)
  const KIND_IDS = {
    general: [], course: ["course_key"], quiz: ["quiz_id", "part"], attempt: ["attempt_id"],
    theme: ["course_key", "theme_id"], question: ["attempt_id", "question_id"], hint: ["quiz_id", "part"],
  };
  const TOOL_ICON = { Read: "📖", Grep: "🔎", Glob: "🗂️", LS: "📁", WebFetch: "🌐", WebSearch: "🌐" };
  // mention d'une question dans un message (même règle que chat_store._hint_question)
  const QID_MENTION = /(?<![A-Za-z0-9])[AaBb]\d{1,3}(?![A-Za-z0-9])/g;
  const POLL_MAX_FAILS = 5;                      // au-delà, on rend la main plutôt que de sonder sans fin
  const NARROW = window.matchMedia("(max-width: 640px)");   // le tiroir occupe alors tout l'écran : il est modal
  const CODE_LABEL = {
    stopped: "Réponse arrêtée", claude_failed: "Claude a rencontré une erreur",
    timeout: "Délai dépassé", internal: "Erreur interne du serveur",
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
    pendingQid: null,              // question_id joint au prochain envoi (boutons Indice / Discuter)
    hintQid: null,                 // dernière question visée dans la conversation d'indices ouverte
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

  const errorText = (r) => clean(r.data && r.data.error) || (r.status ? `HTTP ${r.status}` : "serveur injoignable");

  function httpError(status, data) {
    const msg = clean(data && typeof data.error === "string" ? data.error : "");
    switch (status) {
      case 0: return "Serveur injoignable : vérifie que course-quiz tourne toujours.";
      case 400: return `Message refusé : ${msg || "requête invalide"}.`;
      case 404: return "Conversation introuvable.";
      case 409: return "Claude est déjà en train de répondre dans cette conversation : attends la fin ou arrête la réponse.";
      case 413: return "Message trop long : raccourcis-le.";
      case 429: return "Trop de réponses en cours : réessaie dans un instant.";
      case 503: return `Claude Code n'est pas disponible${msg ? ` : ${msg}` : ""}.`;
      default: return `Échec de l'envoi${msg ? ` : ${msg}` : ` (HTTP ${status})`}.`;
    }
  }

  function relDate(iso) {
    const t = Date.parse(iso);
    if (!t) return "";
    const s = Math.round((Date.now() - t) / 1000);
    if (s < 45) return "à l'instant";
    if (s < 3600) return `il y a ${Math.max(1, Math.round(s / 60))} min`;
    if (s < 6 * 3600) return `il y a ${Math.round(s / 3600)} h`;
    const d = new Date(t), today = new Date();
    const day = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
    const days = Math.round((day(today) - day(d)) / 864e5);
    const hm = d.toLocaleTimeString("fr-CH", { hour: "2-digit", minute: "2-digit" });
    if (days <= 0) return `aujourd'hui, ${hm}`;
    if (days === 1) return `hier, ${hm}`;
    if (days < 7) return `il y a ${days} jours`;
    return d.toLocaleDateString("fr-CH", { day: "numeric", month: "short", year: d.getFullYear() === today.getFullYear() ? undefined : "numeric" });
  }

  function modelName(m) {
    const s = String(m || "");
    for (const n of ["Sonnet", "Opus", "Haiku"]) if (s.toLowerCase().includes(n.toLowerCase())) return n;
    return s || "Sonnet";
  }

  function loadIndex() {
    if (!S.index) S.index = req("GET", "/api/index").then((r) => (S.idx = r.ok ? r.data : null));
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
    if (page.name === "dashboard") {
      if (ctx.course_slug) {
        await loadIndex();
        const slug = String(ctx.course_slug).toLowerCase();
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
    const part = (p) => CQ.PART_LABEL[normPart(p)] || "Complet";
    const join = (...xs) => xs.filter(Boolean).join(" · ");
    switch (c.kind) {
      case "course": return join(course, "Tableau de bord");
      case "theme": return join(course, c.theme_label || themeLabel(key, c.theme_id));
      case "quiz": return join(course, label, part(c.part));
      case "attempt": {
        const a = f && (f.quiz.attempts || []).find((x) => x.attempt_id === c.attempt_id);
        const parts = Array.isArray(c.parts) ? c.parts : a && a.parts;
        return join(course, label, Array.isArray(parts) && parts.length === 1 ? part(parts[0]) : "Complet", "Correction");
      }
      case "question": return join(course, label, c.question_id ? `Question ${c.question_id}` : "");
      case "hint": return join(course, label, part(c.part));
      default: return "Général";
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

  function build() {
    D.drawer = document.getElementById("drawer");
    D.toggle = document.getElementById("chat-toggle");
    if (!D.drawer || !D.toggle) return false;
    D.drawer.setAttribute("role", "complementary");
    D.drawer.setAttribute("aria-label", "Conversation avec Claude");
    D.toggle.setAttribute("aria-controls", "drawer");
    D.toggle.setAttribute("aria-expanded", "false");
    D.toggle.title = "Discuter avec Claude";
    D.toggle.hidden = false;
    D.toggle.addEventListener("click", () => (S.open ? close() : open()));

    const icon = (text, label, onclick) => el("button", { class: "chat-icon", type: "button", title: label, "aria-label": label, onclick }, text);
    D.back = icon("←", "Liste des conversations", () => showList());
    D.title = el("h2", { class: "chat-title" }, "Conversations");
    D.model = el("span", { class: "chat-model", title: "Modèle utilisé par Claude Code" }, "Sonnet");
    D.add = icon("+", "Nouvelle conversation", () => newChat());
    D.close = icon("✕", "Fermer (Échap)", () => close());
    D.chip = el("span", { class: "chat-chip", title: "Sujet de la conversation" });
    D.hintNote = el("span", { class: "chat-hint-note" }, "💡 Mode indice : Claude ne donne pas les réponses");
    D.ctx = el("div", { class: "chat-ctx" }, D.chip, D.hintNote);
    D.banner = el("div", { class: "chat-banner", role: "alert", hidden: true });
    D.list = el("div", { class: "chat-list" });
    D.log = el("div", { class: "chat-log", hidden: true });
    D.body = el("div", { class: "chat-body" }, D.list, D.log);
    D.input = el("textarea", { class: "chat-input", rows: "1", "aria-label": "Message pour Claude", placeholder: "Écris ton message…" });
    D.input.addEventListener("input", autosize);
    D.input.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing && e.keyCode !== 229) {
        e.preventDefault();
        submit();
      }
    });
    D.stop = el("button", { class: "btn small chat-stop", type: "button", hidden: true, onclick: stop }, "■ Stop");
    D.send = el("button", { class: "btn primary small chat-send", type: "submit" }, "Envoyer");
    D.form = el("form", { class: "chat-compose", onsubmit: (e) => { e.preventDefault(); submit(); } },
      D.input,
      el("div", { class: "chat-compose-row" },
        el("span", { class: "chat-kbd" }, "Entrée : envoyer · Maj+Entrée : retour à la ligne"), D.stop, D.send));
    D.live = el("div", { class: "chat-sr", "aria-live": "polite" });
    D.drawer.replaceChildren(
      el("header", { class: "chat-head" }, D.back, D.title, D.model, D.add, D.close),
      D.ctx, D.banner, D.body, D.form, D.live);

    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && S.open && !e.defaultPrevented) close();
    });
    window.addEventListener("hashchange", () => { if (HASH_RE.test(location.hash)) fromHash(); });
    NARROW.addEventListener("change", () => { applyModal(); updateCompose(); });
    render();
    return true;
  }

  function reveal() {
    checkStatus();
    loadIndex().then(() => renderHeader());
    if (S.open) return;
    S.open = true;
    D.drawer.hidden = false;
    document.body.classList.add("chat-open");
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
    document.body.classList.remove("chat-open");
    D.toggle.setAttribute("aria-expanded", "false");
    applyModal();
    pausePoll();
    save();
    if (!document.activeElement || document.activeElement === document.body || D.drawer.contains(document.activeElement)) D.toggle.focus();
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
          setBanner(st ? UNAVAILABLE : `Le chat avec Claude n'est pas disponible : ${errorText(r)}.`);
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

  function render() {
    renderHeader();
    updateCompose();
  }

  function renderHeader() {
    const inChat = S.view === "chat";
    D.back.hidden = !inChat;
    const ctx = inChat ? (S.chat ? S.chat.context : S.draft) || {} : defaultContext();
    const hint = (inChat && S.chat ? S.chat.mode === "hint" : false) || ctx.kind === "hint";
    const loading = inChat && !S.chat && !S.draft;
    D.title.textContent = !inChat ? (isTake() ? "Indices" : "Conversations")
      : S.chat ? (S.chat.title ? shortTitle(S.chat) : "Conversation")
      : loading ? "Conversation" : "Nouvelle conversation";
    D.title.title = inChat && S.chat ? S.chat.title || "" : "";
    const addLabel = isTake() ? "Nouvelle conversation d'indices" : "Nouvelle conversation";
    D.add.title = addLabel;
    D.add.setAttribute("aria-label", addLabel);
    D.chip.textContent = contextLabel(ctx);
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
    D.input.placeholder = !S.available ? "Claude Code indisponible"
      : busy ? "Claude répond…"
      : S.view === "list" ? (isTake() ? "Demande un indice…" : "Écris ta question…")
      : hint ? "Demande un indice…" : "Écris ton message…";
    D.input.title = S.view === "list" && S.available && !busy ? `Nouvelle conversation : ${contextLabel(defaultContext())}` : "";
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
    S.pendingQid = null;
    S.hintQid = null;
  }

  async function showList() {
    leaveChat();
    const token = ++S.nav;
    S.view = "list";
    D.log.hidden = true;
    D.list.hidden = false;
    render();
    save();
    D.list.replaceChildren(el("p", { class: "chat-empty" }, "Chargement…"));
    let chats;
    try {
      await loadIndex();
      chats = await fetchChats({}, S.showArchived);
    } catch (err) {
      if (token !== S.nav) return;
      D.list.replaceChildren(listNewButton(), el("p", { class: "chat-notice error" }, `Impossible de charger les conversations : ${err.message}.`));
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
      el("span", { class: "chat-new-text" }, isTake() ? "Nouvelle conversation d'indices" : "Nouvelle conversation",
        el("span", { class: "chat-new-ctx" }, contextLabel(defaultContext()))));
  }

  function groupOf(c) {
    c = c || {};
    const qid = c.quiz_id || (c.attempt_id ? quizOfAttempt(c.attempt_id) : null);
    const f = qid ? findQuiz(qid) : null;
    const key = c.course_key || (f && f.course.key) || null;
    if (!key && !qid) return { key: "_general", label: "Général", sub: "", subLabel: "" };
    const label = contextCourseName(c) || key || "Autres";
    if (!qid) return { key: key || "_other", label, sub: "", subLabel: "" };
    const q = f && f.quiz;
    const title = q && q.title ? q.title.replace(new RegExp(`^${label.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\s*[—–:-]\\s*`), "") : "";
    return { key: key || "_other", label, sub: qid, subLabel: [c.quiz_label || (q && q.scope && q.scope.label), title].filter(Boolean).join(" — ") || qid };
  }

  function renderList(chats) {
    const nodes = [listNewButton()];
    if (isTake()) nodes.push(el("p", { class: "chat-note" }, "Pendant le quiz, seules tes conversations d'indices pour cette partie sont accessibles."));
    if (!chats.length) {
      nodes.push(el("p", { class: "chat-empty" }, S.showArchived ? "Aucune conversation." : "Aucune conversation pour l'instant : écris ta question ci-dessous."));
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
    nodes.push(el("button", { class: "chat-link", type: "button", onclick: () => { S.showArchived = !S.showArchived; showList(); } },
      S.showArchived ? "Masquer les archivées" : "Afficher les archivées"));
    D.list.replaceChildren(...nodes);
  }

  function listItem(m) {
    const n = Number(m.message_count) || 0;
    const main = el("button", { class: "chat-item-main", type: "button", title: m.title || "", onclick: () => openChat(m.id, m) },
      el("span", { class: "chat-item-top" },
        m.busy ? el("span", { class: "chat-busy", title: "Claude est en train de répondre", "aria-label": "Claude répond" }) : null,
        el("span", { class: "chat-item-title" }, shortTitle(m) || "Conversation"),
        m.mode === "hint" ? el("span", {
          class: `chat-badge chat-hint ${partClass((m.context || {}).part)}`,
          title: `Conversation d'indices · ${CQ.PART_LABEL[normPart((m.context || {}).part)] || "quiz complet"}`,
        }, "Indice") : null,
        m.archived ? el("span", { class: "chat-badge" }, "Archivée") : null),
      el("span", { class: "chat-item-preview" }, plain(m.last_preview) || "Pas encore de message"),
      el("span", { class: "chat-item-date" }, relDate(m.updated_at), n ? ` · ${n} message${n > 1 ? "s" : ""}` : ""));
    const action = el("button", {
      class: "chat-item-action", type: "button",
      title: m.archived ? "Restaurer la conversation" : "Archiver la conversation",
      onclick: () => archive(m, !m.archived),
    }, m.archived ? "Restaurer" : "Archiver");
    return el("li", { class: `chat-item${m.archived ? " archived" : ""}${m.busy ? " busy" : ""}` }, main, action);
  }

  async function archive(m, flag) {
    const r = await req("PATCH", `/api/chats/${m.id}`, { archived: flag });
    if (!r.ok) {
      toast(`Échec : ${errorText(r)}`, true);
      return;
    }
    toast(flag ? "Conversation archivée." : "Conversation restaurée.");
    if (S.view === "list") showList();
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
    D.log.replaceChildren(el("p", { class: "chat-empty" }, "Chargement…"));
    render();
    const [r] = await Promise.all([req("GET", `/api/chats/${id}`), loadIndex()]);
    if (token !== S.nav) return false;
    if (!r.ok || !r.data || !r.data.chat) {
      if (!quiet) toast(r.status === 404 ? "Conversation introuvable." : `Impossible d'ouvrir la conversation : ${errorText(r)}.`, true);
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
    S.hintQid = meta.mode === "hint" && typeof meta.last_question_id === "string" ? meta.last_question_id : null;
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
    openDraft(defaultContext());
    focusInput();
  }

  // ouvre la conversation la plus récente (non archivée) de ce contexte, sinon un brouillon ; pré-remplit prompt
  async function openContext(context, prompt, qid) {
    context = normContext(context);
    if (!context) return;
    if (isTake() && !allowedContext(context)) {
      context = hintContext();
      prompt = null;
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
    if (qid) S.pendingQid = String(qid);
    focusInput();
  }

  const openHint = (qid) => openContext(hintContext(), qid ? HINT_PROMPT(qid) : null, qid);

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
        ? "Demande un indice sur une question : Claude te met sur la voie (rappel de notion, question, section de la note à relire) sans jamais te donner la réponse ni confirmer une option."
        : "Pose ta question à Claude. Il peut lire tes quiz, tes corrections et tes notes, sans rien modifier. La conversation est enregistrée dans Claude Code : il se souvient des messages précédents.");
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
        ? "Conversation non sauvegardée dans Claude Code : Claude risque de ne pas se souvenir des échanges précédents."
        : `Conversation non sauvegardée dans Claude Code : l'historique est introuvable${meta.last_preview ? ` (dernier message : « ${plain(meta.last_preview)} »)` : ""}.`));
    }
    if (!messages.length) nodes.push(intro(meta.context));
    for (const m of messages) {
      if (!m || typeof m.text !== "string") continue;
      if (m.role !== "user" && !m.text && !(Array.isArray(m.tools) && m.tools.length)) continue;
      nodes.push(m.role === "user" ? userMsg(m.text, m.at) : assistantMsg(m.text, m.tools, m.at).node);
    }
    if (meta.last_error && meta.last_error !== "stopped") {
      nodes.push(notice("warn", `Le dernier échange s'est mal terminé (${CODE_LABEL[meta.last_error] || meta.last_error}).`));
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
    if (text) bubble.innerHTML = md(text);  // md() échappe tout sauf son sous-ensemble
    bubble.hidden = !text;                  // tour interrompu après un outil : pas de rectangle vide
    const node = el("div", { class: "chat-msg chat-assistant" }, el("div", { class: "chat-who" }, "Claude"), toolsBox, bubble);
    return { node, toolsBox, bubble };
  }

  function addTool(box, t) {
    const name = String((t && t.name) || "outil");
    const detail = String((t && t.detail) || "");
    const isPath = /^(\/|~|[A-Za-z]:\\)/.test(detail);
    const label = isPath ? detail.split(/[\\/]/).filter(Boolean).pop() : name === "Grep" && detail ? `« ${detail} »` : detail || name;
    const key = `${name}\u001f${label}`;   // séparateur improbable dans un nom d'outil ou un chemin
    const last = box.lastElementChild;
    if (last && last.dataset.key === key) {           // même lecture répétée : compteur plutôt qu'une ligne de plus
      const count = (Number(last.dataset.count) || 1) + 1;
      last.dataset.count = String(count);
      last.querySelector(".chat-tool-count").textContent = `×${count}`;
    } else {
      box.append(el("div", { class: "chat-tool", title: detail ? `${name} : ${detail}` : name, "data-key": key },
        el("span", { class: "chat-tool-icon", "aria-hidden": "true" }, TOOL_ICON[name] || "🔧"),
        el("span", { class: "chat-tool-text" }, label),
        el("span", { class: "chat-tool-count" })));
    }
    box.hidden = false;
  }

  const typing = () => el("span", { class: "chat-typing", role: "img", "aria-label": "Claude écrit" }, el("span"), el("span"), el("span"));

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
        addNotice("error", `Impossible de créer la conversation : ${errorText(r)}.`);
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
    const clicked = S.pendingQid;
    S.pendingQid = null;
    const qid = clicked || (meta.mode === "hint" ? mentionedQid(text, normPart((meta.context || {}).part)) || S.hintQid : null);
    const page = CQ.page || S.page;
    const body = { text };
    if (page && page.name) body.page = { name: page.name, ctx: { ...(page.ctx || {}), ...(qid ? { question_id: qid } : {}) } };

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
      S.hintQid = qid;                                 // les messages de suivi visent encore cette question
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
      addNotice("error", "Connexion interrompue : la réponse est peut-être incomplète.");
    }
    endStream(st);
  }

  function failBeforeStream(st, userNode, text, status, data, clicked) {
    st.a.node.remove();
    userNode.classList.add("chat-failed");
    userNode.title = "Message non envoyé";
    S.stream = null;
    if (clicked && !S.pendingQid) S.pendingQid = clicked;   // message non parti : le clic compte au prochain envoi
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
        if (ev.persisted === false) addNotice("warn", "Conversation non sauvegardée dans Claude Code : Claude ne se souviendra pas de cet échange.");
        announce("Claude a répondu.");
        return true;
      case "error": {
        paint(st, true);
        const label = CODE_LABEL[ev.code] || "Erreur";
        const msg = clean(ev.message);
        if (ev.code === "stopped") addNotice("muted", `${label}${st.text ? " : le début de la réponse est conservé" : ""}.`);
        else addNotice("error", `${label}${msg ? ` : ${msg}` : ""}.`);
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
    if (st.text) b.innerHTML = md(st.text);
    else if (!final && !b.querySelector(".chat-typing")) b.replaceChildren(typing());
    else if (final) b.replaceChildren();
    b.classList.toggle("chat-streaming", !final);
    b.hidden = final && !st.text;
    if (final && !st.text && !st.a.toolsBox.childElementCount) st.a.node.remove();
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
      toast(`Arrêt impossible : ${errorText(r)}`, true);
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
    D.log.append(el("div", { class: "chat-notice muted chat-busy-note" }, typing(), " Claude est en train de répondre dans cette conversation…"));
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
        ? "Conversation introuvable : elle a peut-être été supprimée. Recharge la page."
        : "Impossible de savoir où en est Claude : recharge la page pour reprendre la conversation.");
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
    try { history.replaceState(null, "", location.pathname + location.search); } catch (_) { /* rien */ }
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
    S.page = p && typeof p === "object" ? { name: String(p.name || "unknown"), ctx: p.ctx && typeof p.ctx === "object" ? p.ctx : {} } : { name: "unknown", ctx: {} };
    S.pageCtx = { kind: "general" };
    const seq = ++S.pageSeq;
    pageContext(S.page).then((c) => {
      if (seq !== S.pageSeq || !c) return;
      S.pageCtx = c;
      render();
      if (S.open && S.view === "list" && !isTake()) D.list.querySelector(".chat-new-ctx")?.replaceChildren(contextLabel(defaultContext()));
    }).catch(() => {});
    D.toggle.title = isTake() ? "Indices de Claude (sans les réponses)" : "Discuter avec Claude";
    if (!S.started) {
      S.started = true;
      restore();
      return;
    }
    // changement de page sans rechargement : on réapplique la règle anti-triche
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
      class: "btn small ghost chat-q-btn", type: "button", title: `Demander un indice à Claude pour ${q.id} (sans la réponse)`,
      "aria-label": `Indice pour ${q.id}`, onclick: () => openHint(q.id),
    }, el("span", { "aria-hidden": "true" }, "💡"), el("span", { class: "chat-q-label" }, "Indice")));
  });

  CQ.on("results:card", ({ card, q, attempt } = {}) => {
    if (!card || !q || !q.id || !attempt || !attempt.attempt_id) return;
    placeInHead(card, el("button", {
      class: "btn small ghost chat-q-btn", type: "button", title: `Discuter de la question ${q.id} avec Claude`,
      "aria-label": `Discuter de ${q.id} avec Claude`,
      onclick: () => openContext({ kind: "question", attempt_id: attempt.attempt_id, question_id: q.id }, DISCUSS_PROMPT(q.id), q.id),
    }, el("span", { "aria-hidden": "true" }, "💬"), el("span", { class: "chat-q-label" }, "Discuter")));
  });

  CQ.on("chat:open", (p) => {
    if (!p || !p.context || typeof p.context.kind !== "string") return;
    openContext(p.context, typeof p.prompt === "string" ? p.prompt : null);
  });

  if (CQ.page) onPage(CQ.page);                        // chargé après le premier rendu
})();

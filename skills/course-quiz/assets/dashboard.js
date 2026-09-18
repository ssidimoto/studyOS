"use strict";
/* course-quiz — tableau de bord de maîtrise, branché sur window.CQ (app.js).
   Routes : /dashboard (vue globale) · /dashboard/<cours> · /dashboard/<cours>/<thème> · /dashboard/<cours>/quiz/<id>.
   Encarts : mots-clés + lien sur les cartes de l'index (hook index:quiz), maîtrise par thématique sous la bannière
   des résultats (hook results:summary).
   Aucune note n'est calculée ici : tout vient de GET /api/stats (scripts/stats.py, un seul appel par affichage) ;
   seuls des résultats déjà notés sont additionnés (thèmes d'une tentative ; thèmes d'un quiz, lus dans ses
   tentatives retenues via GET /api/attempts/<id> car les QRow ne portent pas le thème de la question). */

(() => {
  const CQ = typeof window !== "undefined" ? window.CQ : undefined;
  if (!CQ || !CQ.h) return;
  const { el, api, fmt, dateFr, toast, aid } = CQ.h;

  // ---------------------------------------------------------------- libellés et règles

  const LEVEL_LABEL = { maitrise: "Maîtrisé", en_cours: "En cours", a_revoir: "À revoir", non_evalue: "Non évalué" };
  const STATUS_LABEL = { non_commence: "À faire", soumis: "À auto-corriger", auto_corrige: "Auto-corrigé", corrige_claude: "Corrigé par Claude" };
  const STATUS_BADGE = { non_commence: "", soumis: "st-submitted", auto_corrige: "st-self_graded", corrige_claude: "st-reviewed" };
  const SKILL_LABEL = {
    define: "Définir", recognize: "Reconnaître", distinguish: "Distinguer", apply: "Appliquer", mechanism: "Mécanisme",
    transfer: "Transférer", counterfactual: "Contrefactuel", "spot-flaw": "Repérer l'erreur", boundary: "Limites",
    predict: "Prédire", synthesize: "Synthétiser",
  };
  const PARTS = ["core", "deep"];
  const AUTRES = "_autres";                    // thème synthétique de stats.py : questions sans thématique déclarée
  const AUTRES_HINT = "Thématique automatique : elle regroupe les questions dont le quiz ne déclare pas de thématique.";
  const DEFAULT_LEVELS = { maitrise: 80, en_cours: 50 };
  let levels = { ...DEFAULT_LEVELS };          // remplacés par stats.levels à chaque chargement

  const enc = encodeURIComponent;
  const num = (x) => typeof x === "number" && Number.isFinite(x);
  // fmt (app.js) rend déjà la virgule décimale ; espace insécable : « 57,1 % » ne se coupe jamais en fin de ligne
  const pct = (p) => (num(p) ? `${fmt(p)} %` : "—");
  /** « 1 pt » / « 1,5 pt » / « 25 pts » (pluriel à partir de 2, comme en français). */
  const pts = (p) => `${fmt(p)} ${p >= 2 ? "pts" : "pt"}`;
  const hasPending = (m) => !!m && num(m.pending) && m.pending > 0;
  /** Rien n'est encore noté (max − pending = 0) mais des points attendent l'auto-correction. */
  const toGrade = (m) => hasPending(m) && !num(m.percent);
  /** Pourcentage d'un bloc de maîtrise en toutes lettres (message au chat) : jamais « 0 % » quand rien n'est noté. */
  const pctOf = (m) => (toGrade(m) ? "pas encore notée" : num(m?.percent) ? pct(m.percent) : "non évaluée");
  const count = (n) => (num(n) ? n : 0);
  const plural = (n, one, many) => `${count(n)} ${count(n) >= 2 ? many : one}`;
  const partLabel = (k) => CQ.PART_LABEL[k] || k;
  const headings = (h) => [].concat(h ?? []).filter(Boolean).join(" ; ");
  const round2 = (x) => Math.round(x * 100) / 100;
  const slugify = (s) => String(s ?? "").normalize("NFKD").replace(/[\u0300-\u036f]/g, "").toLowerCase()
    .replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "");

  function levelFor(percent) {
    if (!num(percent)) return "non_evalue";
    return percent >= levels.maitrise ? "maitrise" : percent >= levels.en_cours ? "en_cours" : "a_revoir";
  }
  const levelOf = (m) => (m && Object.hasOwn(LEVEL_LABEL, m.level) ? m.level : levelFor(m?.percent));

  /** Le pourcentage est partout la maîtrise de stats.py (schema.md : score / (max − pending)) : index, page de
      choix, résultats et tableau de bord affichent le même chiffre ; les points à corriger sont signalés à côté. */
  const NOTED_HINT = "Pourcentage des points déjà notés : les points encore en attente d'auto-correction sortent"
    + " du dénominateur, ils ne comptent ni en ta faveur ni contre toi.";

  /** Maîtrise M à partir de résultats notés : les points en attente sortent du dénominateur. */
  function masteryFrom(score, max, pending) {
    score = round2(score); max = round2(max); pending = round2(pending);
    const graded = round2(max - pending);
    const percent = graded > 0 ? Math.round((1000 * score) / graded) / 10 : null;
    return { score, max, pending, graded_max: graded, percent, level: levelFor(percent) };
  }
  function sumMastery(list) {
    let s = 0, m = 0, p = 0;
    for (const x of list) { if (!x) continue; s += x.score || 0; m += x.max || 0; p += x.pending || 0; }
    return masteryFrom(s, m, p);
  }

  const gradedOf = (m) => (num(m?.graded_max) ? m.graded_max : (m?.max || 0) - (m?.pending || 0));

  function masteryText(m) {
    if (toGrade(m)) return `à corriger (${pts(m.pending)} en attente d'auto-correction, rien n'est encore noté)`;
    if (!m || !num(m.percent)) return "non évalué";
    return `${pct(m.percent)} — ${fmt(m.score)} / ${pts(gradedOf(m))} notés${hasPending(m) ? `, ${pts(m.pending)} à corriger` : ""}`;
  }

  function studyTime(s) {
    const m = Math.round(Math.max(0, Number(s) || 0) / 60);
    return m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${String(m % 60).padStart(2, "0")}`;
  }
  function shortDate(iso) {
    const d = new Date(iso);
    return isNaN(d) ? String(iso ?? "") : d.toLocaleDateString("fr-CH", { day: "numeric", month: "short" });
  }
  function shortTime(iso) {
    const d = new Date(iso);
    return isNaN(d) ? String(iso ?? "") : d.toLocaleTimeString("fr-CH", { hour: "2-digit", minute: "2-digit" });
  }
  /** Jour civil d'un horodatage (pour savoir si toutes les tentatives tombent le même jour) ; null si illisible. */
  function dayKey(iso) {
    const d = new Date(iso);
    return isNaN(d) ? null : d.toDateString();
  }
  const partsText = (parts) => (Array.isArray(parts) && parts.length ? parts.map(partLabel).join(" + ") : `${partLabel("core")} + ${partLabel("deep")}`);

  const url = {
    dash: () => "/dashboard",
    course: (c) => `/dashboard/${enc(c.slug)}`,
    theme: (c, tid) => `/dashboard/${enc(c.slug)}/${enc(tid)}`,
    quiz: (c, qid) => `/dashboard/${enc(c.slug)}/quiz/${enc(qid)}`,
    take: (qid, part) => `/q/${enc(qid)}${CQ.PART_SLUG[part] ? `/${CQ.PART_SLUG[part]}` : ""}`,
    attempt: (id, qid) => `/a/${aid(id)}${qid ? `#${enc(qid)}` : ""}`,
  };

  // ---------------------------------------------------------------- composants

  const SVG_NS = "http://www.w3.org/2000/svg";
  function svg(tag, attrs = {}, ...children) {
    const node = document.createElementNS(SVG_NS, tag);
    for (const [k, v] of Object.entries(attrs)) if (v !== null && v !== undefined && v !== false) node.setAttribute(k, String(v));
    for (const c of children.flat()) {
      if (c === null || c === undefined || c === false) continue;
      node.append(c instanceof Node ? c : document.createTextNode(String(c)));
    }
    return node;
  }

  const levelBadge = (lv) => el("span", { class: `badge dash-badge dash-lv-${lv}` }, LEVEL_LABEL[lv] || LEVEL_LABEL.non_evalue);
  /** Niveau d'un bloc de maîtrise (« Non évalué » tant que rien n'est noté : la valeur voisine dit « à corriger »). */
  const levelBadgeOf = (m) => {
    const b = levelBadge(levelOf(m));
    if (toGrade(m)) b.title = masteryText(m);
    return b;
  };
  function statusBadge(st) {
    const s = Object.hasOwn(STATUS_LABEL, st) ? st : "non_commence";
    return el("span", { class: `badge dash-status ${STATUS_BADGE[s]}` }, STATUS_LABEL[s]);
  }

  /** Jauge (.meter/.fill de style.css) colorée par niveau ; non évalué = motif discret. */
  function meter(percent, lv, label, extra = "") {
    const w = num(percent) ? Math.max(0, Math.min(100, percent)) : 0;
    return el("div", { class: `meter dash-meter dash-lv-${lv}${extra ? ` ${extra}` : ""}`, role: "img", "aria-label": label, title: label },
      el("div", { class: "fill", style: `width:${w}%` }));
  }

  /** Badge neutre « n pts à corriger » (couleur --pending, réservée à l'attente d'auto-correction), posé à côté
      de tout pourcentage qui exclut des points encore en attente : sans lui, 1 pt noté sur 11 se lit « 100 % ».
      Rien à afficher quand rien n'est noté : la valeur elle-même dit alors « à corriger ». */
  function pendBadge(m) {
    if (!hasPending(m) || toGrade(m)) return null;
    return el("span", { class: "badge dash-pend",
      title: `${pts(m.pending)} en attente d'auto-correction : ils ne comptent pas encore dans ce pourcentage, ni pour ni contre toi.` },
    `${pts(m.pending)} à corriger`);
  }

  /** « à corriger » quand rien n'est encore noté : même badge neutre (--pending) que « n pts à corriger »
      et que les pages de quiz (app.js), jamais un « 0 % » rouge ni un « — » muet. */
  const todoBadge = (m) => el("span", { class: "badge dash-pend dash-todo", title: masteryText(m) }, "à corriger");
  /** Valeur d'une jauge : pourcentage, ou badge « à corriger » tant que rien n'est noté. */
  const gaugeValue = (m) => (toGrade(m) ? todoBadge(m) : el("span", { class: "dash-gauge-value" }, pct(m?.percent)));

  /** Étiquette de partie : pastille à la couleur de la partie (--core bleu / --deep ambre, comme sur les pages de quiz). */
  const partTag = (p, text = partLabel(p)) => el("span", { class: `dash-part-lbl part-${p}` }, text);

  /** Jauge de maîtrise. `part` : jauge d'une partie (libellé à sa couleur). `pend: false` dans les jauges étroites
      (paires de parties, lignes de thématiques) où le badge « à corriger » est porté une seule fois par le bloc. */
  function gauge(label, m, { size = "", badge = false, pend = true, part = null } = {}) {
    const lv = levelOf(m);
    const pb = pend ? pendBadge(m) : null;
    return el("div", { class: `dash-gauge${size ? ` dash-gauge-${size}` : ""}${part ? " dash-gauge-part" : ""}` },
      el("div", { class: "dash-gauge-head" },
        el("span", { class: "dash-gauge-label" }, part ? partTag(part, label) : label),
        badge && num(m?.percent) ? levelBadge(lv) : null,
        gaugeValue(m)),
      meter(m?.percent, lv, `${label} : ${masteryText(m)}`),
      pb ? el("div", { class: "dash-gauge-foot" }, pb) : null);
  }

  /** Jauges Concept / Approfondir d'un bloc MP (by_part) : badge « à corriger » porté par la jauge totale voisine. */
  const partGauges = (m) => PARTS.map((p) => gauge(partLabel(p), m?.by_part?.[p], { part: p, pend: false }));
  /** Phrase sous une rangée de jauges : « 74,1 % — 20 / 27 pts notés » + badge « n pts à corriger ». */
  function masterySummary(m, suffix = "") {
    const text = toGrade(m) ? `Rien n'est encore noté${suffix}.`
      : `${pct(m.percent)} — ${fmt(m.score)} / ${pts(gradedOf(m))} notés${suffix}.`;
    return el("p", { class: "small muted dash-summary" }, text, pendBadge(m) || (toGrade(m)
      ? el("span", { class: "badge dash-pend" }, `${pts(m.pending)} à corriger`) : null));
  }

  function tile(label, value, sub, { href = null, tone = "", bar = null } = {}) {
    return el(href ? "a" : "div", { class: `dash-tile${tone ? ` dash-tone dash-lv-${tone}` : ""}`, href },
      el("div", { class: "dash-tile-label" }, label),
      el("div", { class: "dash-tile-value" }, value),
      bar,
      sub ? el("div", { class: "dash-tile-sub" }, sub) : null);
  }

  function chips(words, cls = "dash-chip") {
    return el("div", { class: "dash-chips" }, words.map((w) => el("span", { class: cls }, w)));
  }

  function card(title, ...children) {
    return el("section", { class: "card dash-card" }, el("h2", { class: "dash-card-title" }, title), ...children);
  }

  function crumb(items) {
    const nodes = (list) => list.flatMap((it, i) => [
      i ? el("span", { class: "dash-crumb-sep", "aria-hidden": "true" }, " › ") : null,
      el("a", { class: `dash-crumb-link${i === list.length - 1 ? " dash-crumb-cur" : ""}`, href: it.href,
        "aria-current": i === list.length - 1 ? "page" : null }, it.label),
    ]).filter(Boolean);
    // en-tête : la nav marque déjà « Tableau de bord », on ne répète pas la racine à côté
    const c = document.getElementById("crumb");
    if (c) c.replaceChildren(...nodes(items.slice(1)));
    // repli visible sur mobile, où #crumb est masqué par style.css ; inutile sur la page racine
    return items.length > 1 ? el("nav", { class: "dash-trail", "aria-label": "Fil d'Ariane" }, ...nodes(items)) : null;
  }

  function levelLegend() {
    return el("div", { class: "dash-legend small muted" }, Object.entries(LEVEL_LABEL).map(([lv, label]) =>
      el("span", { class: `dash-legend-item dash-lv-${lv}` }, el("span", { class: "dash-dot", "aria-hidden": "true" }), label)));
  }

  function chatButton(label, payload) {
    return el("button", {
      class: "btn small dash-chat", type: "button",
      onclick: () => {
        if (CQ.handlers && !(CQ.handlers["chat:open"] || []).length) {
          toast("Le chat avec Claude n'est pas disponible sur ce serveur.", true);
          return;
        }
        CQ.emit("chat:open", payload);
      },
    }, label);
  }

  // ---------------------------------------------------------------- accès aux données de /api/stats

  const courseList = (stats) => (stats.semesters || []).flatMap((s) => (s.courses || []).map((course) => ({ sem: s, course })));

  function findCourse(stats, slug) {
    const s = String(slug).toLowerCase();
    const all = courseList(stats);
    return all.find(({ course }) => String(course.slug || "").toLowerCase() === s)
      // repli : slug dérivé du dossier du cours (liens de l'index)
      || all.find(({ course }) => slugify(String(course.key || "").replace(/\//g, "-")) === s) || null;
  }

  const themeById = (course, tid) => (course.themes || []).find((t) => t.id === tid) || null;
  const quizById = (course, qid) => (course.quizzes || []).find((q) => q.id === qid) || null;
  const quizName = (q) => (q ? q.label || q.title || q.id : "");

  /** QRow par "quiz|question" (première occurrence ; une question à plusieurs concepts apparaît plusieurs fois). */
  function questionRows(course) {
    const map = new Map();
    for (const t of course.themes || []) {
      for (const c of t.concepts || []) {
        for (const r of c.questions || []) {
          const key = `${r.quiz_id}|${r.question_id}`;
          if (!map.has(key)) map.set(key, { ...r, theme_id: t.id });
        }
      }
    }
    return map;
  }

  /** Thème évalué le plus faible ; « Autres » (thème synthétique) seulement s'il n'y a rien d'autre. */
  function weakestTheme(course) {
    const rated = (course.themes || []).filter((t) => num(t.mastery?.percent));
    const named = rated.filter((t) => t.id !== AUTRES);
    return (named.length ? named : rated).sort((a, b) => a.mastery.percent - b.mastery.percent)[0] || null;
  }

  /** Partie « à auto-corriger » la plus récente (lien de la tuile). */
  function pendingHref(courses) {
    const rows = [];
    for (const c of courses) {
      for (const q of c.quizzes || []) {
        for (const p of PARTS) {
          const ps = q.parts?.[p];
          if (ps && ps.status === "soumis" && ps.last_attempt_id) rows.push({ at: ps.last_at || "", id: ps.last_attempt_id });
        }
      }
    }
    rows.sort((a, b) => String(b.at).localeCompare(String(a.at)));
    return rows.length ? url.attempt(rows[0].id) : null;
  }

  // ---------------------------------------------------------------- blocs communs

  function kpiBlock(k, { title, mastery, courses, quizSub }) {
    const m = mastery || k.mastery || {};
    const lv = levelOf(m);
    const byPart = m.by_part || null;
    const rated = num(m.percent);
    const hero = el("div", { class: `card dash-hero dash-lv-${lv}` },
      el("div", { class: "dash-tile-label" }, title),
      el("div", { class: "dash-hero-row" },
        rated ? el("span", { class: "dash-hero-value" }, pct(m.percent))
          : el("span", { class: "dash-hero-value dash-hero-none" }, toGrade(m) ? "À corriger" : "Non évalué"),
        rated ? levelBadge(lv) : null),
      meter(m.percent, lv, `${title} : ${masteryText(m)}`, "dash-meter-big"),
      el("div", { class: "dash-tile-sub dash-hero-sub" },
        rated ? `${fmt(m.score)} / ${pts(gradedOf(m))} notés` : toGrade(m) ? "Rien n'est encore noté" : "Aucune réponse notée pour l'instant",
        hasPending(m) ? el("span", { class: "badge dash-pend", title: NOTED_HINT }, `${pts(m.pending)} à corriger`) : null),
      byPart ? el("div", { class: "dash-parts2" }, PARTS.map((p) => gauge(partLabel(p), byPart[p], { pend: false, part: p }))) : null);

    const done = count(k.parts_done), total = count(k.parts_total);
    const pendingLink = pendingHref(courses);
    const tiles = el("div", { class: "dash-tiles" },
      tile("Quiz", count(k.quizzes), quizSub),
      tile("Parties complétées", `${done}/${total}`, `${plural(total - done, "partie", "parties")} à faire`,
        { bar: meter(total ? (100 * done) / total : 0, "neutral", `Parties complétées : ${done} sur ${total}`) }),
      tile("Tentatives", count(k.attempts), `${count(k.attempts_answered)} avec réponses`),
      tile("Temps d'étude", studyTime(k.study_time_s), k.last_activity ? `dernière activité ${shortDate(k.last_activity)}` : "aucune activité"),
      tile("Score moyen", pct(k.avg_percent), "dernière tentative de chaque partie"),
      tile("À auto-corriger", count(k.pending_attempts), k.pending_points ? `${pts(k.pending_points)} à corriger` : "rien en attente",
        { tone: k.pending_attempts ? "en_cours" : "", href: k.pending_attempts ? pendingLink : null }),
      tile("Corrigées par Claude", count(k.reviewed), count(k.reviewed) >= 2 ? "tentatives" : "tentative"),
      tile("Indices utilisés", count(k.hints), "💡 demandés pendant les quiz"));
    return el("div", { class: "dash-kpis" }, hero, tiles);
  }

  /** En-tête des lignes de thématiques : les colonnes de partie portent leur couleur. */
  const rowHead = () => [el("span", {}, "Thématique"), el("span", {}, "Maîtrise"), partTag("core"), partTag("deep"), el("span", {}, "Niveau")];

  /** Ligne de thématique (vue cours, vue quiz) : un seul badge « à corriger » par ligne, sous le libellé,
      plutôt qu'un par jauge (trois colonnes étroites). */
  function themeRow(course, theme, m, byPart, detail) {
    const linked = !!themeById(course, theme.id);
    const pb = pendBadge(m);
    return el(linked ? "a" : "div", { class: "dash-row", href: linked ? url.theme(course, theme.id) : null,
      title: theme.id === AUTRES ? AUTRES_HINT : null },
    el("span", { class: "dash-row-label" }, el("strong", {}, theme.label || theme.id), detail,
      pb ? el("span", { class: "dash-row-pend" }, pb) : null),
    gauge("Maîtrise", m, { size: "row", pend: false }),
    gauge(partLabel("core"), byPart.core, { size: "row", pend: false, part: "core" }),
    gauge(partLabel("deep"), byPart.deep, { size: "row", pend: false, part: "deep" }),
    el("span", { class: "dash-row-level" }, levelBadgeOf(m)));
  }

  function keywordCloud(course, words) {
    const list = (words || []).filter((k) => k && k.word).slice()
      .sort((a, b) => String(a.word).localeCompare(String(b.word), "fr", { sensitivity: "base" }));
    if (!list.length) return el("p", { class: "muted" }, "Aucun mot-clé déclaré dans les quiz de ce cours.");
    const sizes = list.map((k) => (k.quizzes || []).length);
    const lo = Math.min(...sizes), hi = Math.max(...sizes);
    return el("div", {},
      el("div", { class: "dash-cloud" }, list.map((k) => {
        const n = (k.quizzes || []).length;
        const lv = levelOf(k.mastery);
        const size = hi > lo ? 0.82 + (0.5 * (n - lo)) / (hi - lo) : 0.95;
        const theme = (k.themes || []).map((tid) => themeById(course, tid)).find(Boolean);
        const label = `${k.word} — ${LEVEL_LABEL[lv]}${k.mastery && num(k.mastery.percent) ? ` (${pct(k.mastery.percent)})` : ""} · ${plural(n, "quiz", "quiz")}`;
        return el(theme ? "a" : "span", { class: `dash-kw dash-lv-${lv}`, href: theme ? url.theme(course, theme.id) : null,
          style: `font-size:${size.toFixed(2)}rem`, title: label, "aria-label": label }, k.word);
      })),
      levelLegend());
  }

  function quizKeywordChips(course, quiz) {
    const byWord = new Map((course.keywords || []).map((k) => [String(k.word).toLowerCase(), k]));
    const words = (quiz.keywords || []).filter(Boolean);
    if (!words.length) return el("p", { class: "muted" }, "Aucun mot-clé déclaré dans ce quiz.");
    return el("div", {}, el("div", { class: "dash-cloud" }, words.map((w) => {
      const k = byWord.get(String(w).toLowerCase());
      const lv = levelOf(k?.mastery);
      return el("span", { class: `dash-kw dash-lv-${lv}`, title: `${w} — ${LEVEL_LABEL[lv]}${k?.mastery && num(k.mastery.percent) ? ` (${pct(k.mastery.percent)})` : ""}` }, w);
    })), levelLegend());
  }

  // ---------------------------------------------------------------- sparkline de progression

  function sparkline(trend) {
    const pts = (trend || []).filter((t) => num(t.percent));
    const box = el("div", { class: "dash-spark" });
    if (!pts.length) {
      box.append(el("p", { class: "muted" }, "Aucune tentative notée pour l'instant : la courbe apparaîtra après ta première partie corrigée."));
      return box;
    }
    const tip = el("div", { class: "dash-spark-tip", hidden: true, role: "status" });
    let lastW = 0;
    // étiquette d'axe : la date, sauf quand elle répète celle du point précédent (plusieurs parties le même
    // jour) — l'heure distingue alors les points ; tout le même jour : l'heure partout
    const days = pts.map((t) => dayKey(t.at));
    const sameDay = days.every((d) => d && d === days[0]);
    const tick = (t, i) => (sameDay || (i > 0 && days[i] && days[i] === days[i - 1]) ? shortTime(t.at) : shortDate(t.at));

    const draw = (width) => {
      const W = Math.max(260, Math.round(width || 640)), H = 180;
      const pad = { l: 34, r: 44, t: 14, b: 28 };
      const n = pts.length;
      const iw = W - pad.l - pad.r, ih = H - pad.t - pad.b;
      const x = (i) => (n === 1 ? pad.l + iw / 2 : pad.l + (i * iw) / (n - 1));
      const y = (p) => pad.t + ((100 - Math.max(0, Math.min(100, p))) * ih) / 100;
      const last = pts[n - 1];
      const s = svg("svg", { class: "dash-spark-svg", width: W, height: H, viewBox: `0 0 ${W} ${H}`, role: "img",
        "aria-label": `Progression sur ${plural(n, "tentative", "tentatives")} ; dernière : ${pct(last.percent)}` });

      for (const v of [0, 100]) {
        s.append(svg("line", { class: "dash-spark-grid", x1: pad.l, x2: W - pad.r, y1: y(v), y2: y(v) }),
          svg("text", { class: "dash-spark-axis", x: pad.l - 6, y: y(v) + 4, "text-anchor": "end" }, v));
      }
      for (const [v, lv] of [[levels.en_cours, "en_cours"], [levels.maitrise, "maitrise"]]) {
        s.append(svg("line", { class: `dash-spark-th dash-lv-${lv}`, x1: pad.l, x2: W - pad.r, y1: y(v), y2: y(v) }),
          svg("text", { class: "dash-spark-axis", x: pad.l - 6, y: y(v) + 4, "text-anchor": "end" }, v));
      }
      if (n > 1) {
        s.append(svg("path", { class: "dash-spark-line", d: pts.map((t, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(t.percent).toFixed(1)}`).join("") }));
      }
      const cross = svg("line", { class: "dash-spark-cross", y1: pad.t, y2: H - pad.b, x1: 0, x2: 0, visibility: "hidden" });
      s.append(cross);

      // étiquettes de date : toutes si la place le permet, sinon la première et la dernière
      const step = n > 1 ? iw / (n - 1) : iw;
      pts.forEach((t, i) => {
        if (!(step >= 76 || i === 0 || i === n - 1)) return;
        const anchor = n === 1 ? "middle" : i === 0 ? "start" : i === n - 1 ? "end" : "middle";
        s.append(svg("text", { class: "dash-spark-axis", x: x(i), y: H - 8, "text-anchor": anchor }, tick(t, i)));
      });

      const show = (i) => {
        const t = pts[i];
        cross.setAttribute("x1", x(i)); cross.setAttribute("x2", x(i)); cross.setAttribute("visibility", "visible");
        tip.replaceChildren(el("strong", {}, pct(t.percent)), " ", levelBadge(levelFor(t.percent)),
          el("div", {}, `${t.quiz_label || t.quiz_id} · ${partsText(t.parts)}`),
          el("div", { class: "muted" }, dateFr(t.at)));
        tip.hidden = false;
        const left = Math.min(Math.max(x(i) - 90, 0), Math.max(0, W - 180));
        tip.style.left = `${left}px`;
        tip.style.top = `${Math.max(0, y(t.percent) - 86)}px`;
      };
      const hide = () => { cross.setAttribute("visibility", "hidden"); tip.hidden = true; };

      pts.forEach((t, i) => {
        const title = `${dateFr(t.at)} · ${t.quiz_label || t.quiz_id} · ${partsText(t.parts)} : ${pct(t.percent)}`;
        const a = svg("a", { href: url.attempt(t.attempt_id), class: "dash-spark-pt", "aria-label": title },
          svg("title", {}, title),
          svg("circle", { class: "dash-spark-hit", cx: x(i), cy: y(t.percent), r: 12 }),
          svg("circle", { class: `dash-spark-dot dash-lv-${levelFor(t.percent)}`, cx: x(i), cy: y(t.percent), r: 4.5 }));
        a.addEventListener("focus", () => show(i));
        a.addEventListener("blur", hide);
        s.append(a);
      });
      s.append(svg("text", { class: "dash-spark-val", x: x(n - 1) + 9, y: y(last.percent) + 4, "text-anchor": "start" }, `${fmt(last.percent)} %`));

      s.addEventListener("pointermove", (ev) => {
        const r = s.getBoundingClientRect();
        const px = ((ev.clientX - r.left) * W) / (r.width || W);
        let best = 0;
        pts.forEach((_, i) => { if (Math.abs(x(i) - px) < Math.abs(x(best) - px)) best = i; });
        show(best);
      });
      s.addEventListener("pointerleave", hide);
      box.replaceChildren(s, tip);
    };

    if (typeof ResizeObserver === "function") {
      let raf = 0;
      const ro = new ResizeObserver((entries) => {
        if (!box.isConnected) { ro.disconnect(); return; }
        const w = Math.round(entries[0].contentRect.width);
        if (!(w > 0) || Math.abs(w - lastW) <= 4) return;
        lastW = w;
        // redessin hors du cycle de l'observateur, sinon « ResizeObserver loop… » dans la console
        cancelAnimationFrame(raf);
        raf = requestAnimationFrame(() => { if (box.isConnected) draw(w); });
      });
      ro.observe(box);
    }
    draw(640);
    return box;
  }

  function trendTable(trend) {
    if (!(trend || []).length) return null;
    return el("details", { class: "dash-data dash-print-open" },
      el("summary", {}, "Voir les données"),
      el("div", { class: "table-wrap" }, el("table", { class: "dash-table" },
        el("thead", {}, el("tr", {}, ["Date", "Quiz", "Parties", "Maîtrise", ""].map((x) => el("th", {}, x)))),
        el("tbody", {}, trend.map((t) => el("tr", {},
          el("td", { class: "num" }, dateFr(t.at)),
          el("td", {}, t.quiz_label || t.quiz_id),
          el("td", {}, partsText(t.parts)),
          el("td", { class: "num" }, num(t.percent) ? pct(t.percent) : el("span", { class: "badge dash-pend dash-todo", title: "Réponses en attente d'auto-correction : rien n'est encore noté." }, "à corriger")),
          el("td", {}, el("a", { href: url.attempt(t.attempt_id) }, "Correction"))))))));
  }

  // ---------------------------------------------------------------- vues

  function page(app, title, trailItems, nodes) {
    document.title = title;
    app.replaceChildren(...[crumb(trailItems), ...nodes].filter(Boolean));
  }

  function notFound(app, title, text, trailItems, back) {
    page(app, `${title} — course-quiz`, trailItems, [el("div", { class: "card dash-empty" },
      el("h1", {}, title), el("p", { class: "muted" }, text),
      el("p", {}, el("a", { href: back.href }, `← ${back.label}`)))]);
  }

  const ROOT_CRUMB = { label: "Tableau de bord", href: "/dashboard" };
  const semCrumb = (sem) => ({ label: sem?.label || sem?.key || "—", href: `/dashboard#sem-${slugify(sem?.key || "")}` });
  const courseCrumbs = (sem, course) => [ROOT_CRUMB, semCrumb(sem), { label: course.name || course.key, href: url.course(course) }];

  // -- vue globale

  function renderGlobal(app, stats) {
    const k = stats.kpis || {};
    const all = courseList(stats);
    const courses = all.map((x) => x.course);
    const nodes = [
      el("div", { class: "dash-head" }, el("h1", {}, "Tableau de bord"),
        el("div", { class: "meta" }, `${plural(courses.length, "cours", "cours")} · ${plural(k.quizzes, "quiz", "quiz")} · mis à jour ${dateFr(stats.generated_at)}`)),
    ];
    if ((stats.errors || []).length) {
      nodes.push(el("details", { class: "card dash-errors" },
        el("summary", {}, `⚠ ${plural(stats.errors.length, "fichier illisible ignoré", "fichiers illisibles ignorés")}`),
        el("ul", { class: "small" }, stats.errors.map((e) => el("li", {}, el("code", {}, e.path || "?"), ` : ${e.error || ""}`)))));
    }
    if (!count(k.quizzes)) {
      nodes.push(el("div", { class: "card dash-empty" },
        el("h2", { class: "dash-card-title" }, "Aucun quiz pour l'instant"),
        el("p", {}, "Demande à Claude : « fais-moi un quiz sur corpstrat semaine 2 ». Le tableau de bord se remplira dès ta première tentative."),
        el("p", {}, el("a", { href: "/" }, "← Mes quiz"))));
      return page(app, "Tableau de bord — course-quiz", [ROOT_CRUMB], nodes);
    }
    nodes.push(kpiBlock(k, { title: "Maîtrise globale", mastery: { ...(k.mastery || {}), by_part: k.mastery?.by_part || partsOf(courses) },
      courses, quizSub: `dans ${plural(courses.length, "cours", "cours")}` }));

    if (!count(k.attempts_answered)) {
      const starters = all.flatMap(({ course }) => (course.quizzes || []).map((q) => ({ course, q }))).slice(0, 6);
      nodes.push(el("div", { class: "card dash-empty" },
        el("h2", { class: "dash-card-title" }, "Passe un quiz pour voir ta maîtrise"),
        el("p", { class: "muted" }, "Chaque partie passée alimente la maîtrise par thématique et par concept. Commence par la partie Concept, plus courte."),
        el("div", { class: "dash-actions" }, starters.map(({ course, q }) =>
          el("a", { class: "btn small", href: url.take(q.id, "core") }, `${course.name} · ${quizName(q)} — ${partLabel("core")}`)),
          el("a", { class: "btn small ghost", href: "/" }, "Mes quiz"))));
    }

    for (const sem of stats.semesters || []) {
      const sk = sem.kpis || {};
      const smast = num(sk.mastery?.percent) ? `maîtrise ${pct(sk.mastery.percent)}` : "maîtrise non évaluée";
      nodes.push(el("h2", { class: "dash-sem", id: `sem-${slugify(sem.key)}` }, sem.label || sem.key,
        el("span", { class: "muted dash-sem-meta" }, ` · ${plural((sem.courses || []).length, "cours", "cours")} · ${smast} · ${count(sk.parts_done)}/${count(sk.parts_total)} parties`)));
      nodes.push(el("div", { class: "dash-grid" }, (sem.courses || []).map(courseCard)));
    }
    page(app, "Tableau de bord — course-quiz", [ROOT_CRUMB], nodes);
    if (location.hash) document.getElementById(decodeURIComponent(location.hash.slice(1)))?.scrollIntoView();
  }

  /** by_part global = somme des by_part des cours (kpis.mastery n'a pas de détail par partie). */
  function partsOf(courses) {
    return Object.fromEntries(PARTS.map((p) => [p, sumMastery(courses.map((c) => c.mastery?.by_part?.[p]))]));
  }

  function courseCard(course) {
    const k = course.kpis || {};
    const weak = weakestTheme(course);
    return el("article", { class: "card dash-course" },
      el("h3", {}, el("a", { class: "dash-stretch", href: url.course(course) }, course.name || course.key)),
      el("div", { class: "meta" }, `${plural(k.quizzes, "quiz", "quiz")} · ${count(k.parts_done)}/${count(k.parts_total)} parties faites`),
      gauge("Maîtrise globale", course.mastery, { size: "big", badge: true }),
      el("div", { class: "dash-parts2" }, PARTS.map((p) => gauge(partLabel(p), course.mastery?.by_part?.[p], { pend: false, part: p }))),
      el("div", { class: "dash-facts small" },
        weak
          ? el("div", {}, "Thème le plus faible : ", el("a", { class: "dash-above", href: url.theme(course, weak.id) }, weak.label || weak.id),
            ` (${pct(weak.mastery.percent)})`)
          : el("div", { class: "muted" }, "Aucune thématique évaluée"),
        el("div", { class: "muted" }, k.last_activity ? `Dernière activité : ${dateFr(k.last_activity)}` : "Aucune tentative")));
  }

  // -- vue cours

  function renderCourse(app, sem, course) {
    const k = course.kpis || {};
    const themes = course.themes || [];
    const quizzes = course.quizzes || [];
    const nodes = [
      el("div", { class: "dash-head" }, el("h1", {}, course.name || course.key),
        el("div", { class: "meta" }, [sem?.label || course.semester, plural(quizzes.length, "quiz", "quiz"),
          plural(themes.length, "thématique", "thématiques"),
          k.last_activity ? `dernière activité ${dateFr(k.last_activity)}` : "aucune tentative"].filter(Boolean).join(" · "))),
      kpiBlock(k, { title: "Maîtrise du cours", mastery: course.mastery, courses: [course],
        quizSub: plural(themes.length, "thématique", "thématiques") }),
    ];
    if (!count(k.attempts_answered) && quizzes.length) {
      nodes.push(el("p", { class: "notice" }, "Passe un quiz pour voir ta maîtrise : ",
        el("a", { href: url.take(quizzes[0].id, "core") }, `${quizName(quizzes[0])} — ${partLabel("core")}`), "."));
    }

    // Maîtrise par thématique
    const rows = themes.length
      ? el("div", { class: "dash-rows" },
        el("div", { class: "dash-row dash-row-head", "aria-hidden": "true" },
          ...rowHead()),
        themes.map((t) => {
          const nc = (t.concepts || []).length;
          return themeRow(course, t, t.mastery, t.mastery?.by_part || {},
            el("span", { class: "small muted" }, ` ${plural(nc, "sous-thématique", "sous-thématiques")} · ${plural((t.quizzes || []).length, "quiz", "quiz")}`));
        }))
      : el("p", { class: "muted" }, "Aucune thématique : les quiz de ce cours ne déclarent pas encore de themes.");
    nodes.push(card("Maîtrise par thématique", rows));

    nodes.push(card("Progression",
      el("p", { class: "small muted dash-card-sub" }, `Maîtrise de chaque tentative (points en attente exclus) · seuils ${levels.en_cours} % et ${levels.maitrise} % · clique un point pour voir la correction.`),
      sparkline(course.trend), trendTable(course.trend)));

    nodes.push(card("À revoir en priorité", weakList(course)));
    nodes.push(card("Mots-clés", keywordCloud(course, course.keywords)));
    nodes.push(card("Quiz", quizTable(course)));

    page(app, `${course.name || course.key} — Tableau de bord`, courseCrumbs(sem, course), nodes);
  }

  function weakList(course) {
    const evaluated = course.weakest || [];
    const weak = evaluated.filter((w) => levelOf(w.mastery) !== "maitrise");
    if (evaluated.length && !weak.length) {
      return el("p", { class: "muted" }, "Rien d'urgent : tous les concepts évalués sont maîtrisés. Passe un autre quiz ou la partie Approfondir pour aller plus loin.");
    }
    if (!weak.length) {
      const first = (course.quizzes || [])[0];
      return el("p", { class: "muted" }, "Aucun concept évalué pour l'instant.",
        first ? [" Commence par ", el("a", { href: url.take(first.id, "core") }, `${quizName(first)} — ${partLabel("core")}`), "."] : null);
    }
    const rowsByQ = questionRows(course);
    return el("ol", { class: "dash-weak" }, weak.map((w) => {
      const lv = levelOf(w.mastery);
      const theme = themeById(course, w.theme_id);
      const reread = w.reread || [];
      // sections à relire : une entrée par titre, pages fusionnées (les mêmes notes reviennent d'un quiz à l'autre)
      const heads = new Map();
      for (const r of reread) {
        const h = headings(r.heading);
        if (!h) continue;
        if (!heads.has(h)) heads.set(h, new Set());
        if (r.pages) heads.get(h).add(String(r.pages));
      }
      // un titre peut déjà contenir « ; » (source_ref à plusieurs sections) : on sépare les entrées par « · »
      const headList = [...heads].map(([h, pages]) => (pages.size ? `${h} (${[...pages].join(", ")})` : h));
      const headText = headList.slice(0, 6).join(" · ") + (headList.length > 6 ? ` · +${headList.length - 6}` : "");
      const retakes = new Map();
      const answers = [];
      const seen = new Set();
      const manyQuizzes = new Set(reread.map((r) => r.quiz_id)).size > 1;
      for (const r of reread) {
        const key = `${r.quiz_id}|${r.question_id}`;
        const row = rowsByQ.get(key);
        const part = row?.part || (String(r.question_id).startsWith("B") ? "deep" : "core");
        const rkey = `${r.quiz_id}|${part}`;
        if (!retakes.has(rkey)) retakes.set(rkey, { quiz: quizById(course, r.quiz_id), quiz_id: r.quiz_id, part });
        if (seen.has(key)) continue;             // même question dans deux tentatives : une seule fois
        seen.add(key);
        // le même id (B5…) existe dans plusieurs quiz : on le préfixe du quiz dès que c'est ambigu
        const qname = quizName(quizById(course, r.quiz_id)) || r.quiz_id;
        const label = manyQuizzes ? `${qname} ${r.question_id}` : r.question_id;
        answers.push(row?.attempt_id
          ? el("a", { href: url.attempt(row.attempt_id, r.question_id), title: `Voir ta réponse à ${r.question_id} (${qname})` }, label)
          : el("span", { title: `${r.question_id} (${qname})` }, label));
      }
      return el("li", { class: "dash-weak-item" },
        el("div", { class: "dash-weak-head" },
          el("strong", {}, w.label || w.concept_id), levelBadge(lv), gaugeValue(w.mastery)),
        meter(w.mastery?.percent, lv, `${w.label || w.concept_id} : ${masteryText(w.mastery)}`),
        pendBadge(w.mastery) ? el("div", { class: "dash-gauge-foot" }, pendBadge(w.mastery)) : null,
        el("div", { class: "small muted" },
          theme ? ["Thématique : ", el("a", { href: url.theme(course, theme.id), title: theme.id === AUTRES ? AUTRES_HINT : null }, theme.label || theme.id)] : null,
          answers.length ? [theme ? " · " : "", "Questions ratées : ", ...answers.flatMap((a, i) => [i ? ", " : "", a])] : null),
        headList.length ? el("div", { class: "small", title: headList.join("\n") }, el("span", { class: "muted" }, "À relire : "), headText) : null,
        retakes.size ? el("div", { class: "dash-actions dash-actions-tight" }, [...retakes.values()].map((r) =>
          // bouton à la couleur de la partie repassée, comme sur /q/<id> et les cartes de partie
          el("a", { class: `btn small ghost part-${r.part}`, href: url.take(r.quiz_id, r.part) }, `Repasser ${quizName(r.quiz) || r.quiz_id} · ${partLabel(r.part)}`))) : null);
    }));
  }

  /** « Dernier » d'une partie : maîtrise de la tentative retenue ; « à corriger » tant que rien n'y est noté.
      quiz.mastery.by_part[p] est exactement cette tentative (stats.py) : on y lit ses points en attente. */
  const lastOf = (ps, m) => (!num(ps.last_percent) && hasPending(m) ? "à corriger" : pct(ps.last_percent));
  const bestOf = (ps, m) => (!num(ps.best_percent) && hasPending(m) ? "à corriger" : pct(ps.best_percent));

  function partCell(q, p) {
    const ps = q.parts?.[p] || {};
    const m = q.mastery?.by_part?.[p];
    const started = ps.status && ps.status !== "non_commence";
    return el("td", { class: `dash-part-cell part-${p}`, "data-label": partLabel(p) },
      statusBadge(ps.status),
      started ? el("div", { class: "small num", title: NOTED_HINT },
        `dernier ${lastOf(ps, m)} · meilleur ${bestOf(ps, m)}`)
        : el("div", { class: "small muted" }, `${plural(ps.questions, "question", "questions")} · ≈ ${count(ps.minutes)} min`),
      started && pendBadge(m) ? el("div", { class: "dash-cell-pend" }, pendBadge(m)) : null,
      el("div", { class: "dash-links small" },
        el("a", { href: url.take(q.id, p) }, started ? "Repasser" : "Passer"),
        ps.last_attempt_id ? [" · ", el("a", { href: url.attempt(ps.last_attempt_id) }, "Voir la correction")] : null));
  }

  function quizTable(course) {
    const quizzes = course.quizzes || [];
    if (!quizzes.length) return el("p", { class: "muted" }, "Aucun quiz.");
    return el("div", { class: "table-wrap" }, el("table", { class: "dash-table dash-quiz-table" },
      el("thead", {}, el("tr", {}, ["Quiz", partTag("core"), partTag("deep"), "Maîtrise", ""].map((x) => el("th", {}, x)))),
      el("tbody", {}, quizzes.map((q) => el("tr", {},
        el("td", {}, el("a", { href: url.quiz(course, q.id) }, el("strong", {}, quizName(q))),
          el("div", { class: "small muted" }, q.title && q.title !== q.label ? q.title : "")),
        partCell(q, "core"), partCell(q, "deep"),
        el("td", { class: "num", "data-label": "Maîtrise" }, gaugeValue(q.mastery),
          el("div", {}, levelBadgeOf(q.mastery)), pendBadge(q.mastery) ? el("div", { class: "dash-cell-pend" }, pendBadge(q.mastery)) : null),
        el("td", { class: "dash-detail-cell" }, el("a", { class: "btn small ghost", href: url.quiz(course, q.id) }, "Détail")))))));
  }

  // -- vue thématique

  function renderTheme(app, sem, course, theme) {
    const m = theme.mastery || {};
    const lv = levelOf(m);
    const concepts = theme.concepts || [];
    const quizzes = (theme.quizzes || []).map((id) => quizById(course, id) || { id });
    const weakConcepts = concepts.filter((c) => num(c.mastery?.percent) && c.mastery.percent < levels.maitrise)
      .sort((a, b) => a.mastery.percent - b.mastery.percent).slice(0, 4);
    const label = theme.label || theme.id;
    const prompt = `Aide-moi à consolider la thématique « ${label} » (${course.name || course.key}) : ma maîtrise est ${num(m.percent) ? `de ${pct(m.percent)}` : pctOf(m)}`
      + ` (${partLabel("core")} : ${pctOf(m.by_part?.core)}, ${partLabel("deep")} : ${pctOf(m.by_part?.deep)})`
      + (weakConcepts.length ? ` ; concepts à revoir : ${weakConcepts.map((c) => `${c.label || c.id} (${pct(c.mastery.percent)})`).join(", ")}` : "")
      + ". Explique-moi ce que je rate, puis pose-moi quelques questions pour vérifier ma compréhension.";

    const nodes = [
      el("div", { class: "dash-head" }, el("h1", {}, label, levelBadgeOf(m)),
        el("div", { class: "meta" }, `${course.name || course.key} · ${plural(concepts.length, "sous-thématique", "sous-thématiques")} · ${plural(quizzes.length, "quiz", "quiz")}`)),
      el("section", { class: "card dash-card dash-theme-hero" },
        el("div", { class: "dash-gauges3" },
          gauge("Maîtrise de la thématique", m, { size: "big", pend: false }),
          ...partGauges(m)),
        num(m.percent) || toGrade(m) ? masterySummary(m) : el("p", { class: "small muted" }, "Pas encore évaluée : passe un quiz qui couvre cette thématique."),
        theme.id === AUTRES ? el("p", { class: "small muted" }, AUTRES_HINT) : null,
        (theme.keywords || []).length ? el("div", {}, el("h4", {}, "Mots-clés"), chips(theme.keywords)) : null,
        quizzes.length ? el("div", {}, el("h4", {}, "Quiz"), el("div", { class: "dash-links" }, quizzes.flatMap((q, i) =>
          [i ? " · " : "", el("a", { href: url.quiz(course, q.id) }, quizName(q))]))) : null,
        el("div", { class: "dash-actions" },
          chatButton("💬 Discuter de ce thème avec Claude", { context: { kind: "theme", course_key: course.key, theme_id: theme.id }, prompt }))),
      el("h2", {}, "Sous-thématiques"),
    ];
    if (!concepts.length) nodes.push(el("p", { class: "muted" }, "Aucune sous-thématique."));
    for (const c of concepts) nodes.push(conceptCard(course, c));
    page(app, `${label} — ${course.name || course.key}`, [...courseCrumbs(sem, course), { label, href: url.theme(course, theme.id) }], nodes);
  }

  function conceptCard(course, c) {
    const lv = levelOf(c.mastery);
    const qs = c.questions || [];
    return el("article", { class: `card dash-concept dash-lv-${lv}` },
      el("div", { class: "dash-concept-head" }, el("h3", {}, c.label || c.id),
        el("span", { class: "dash-concept-badges" }, pendBadge(c.mastery), levelBadgeOf(c.mastery))),
      el("div", { class: "dash-gauges3" },
        gauge("Maîtrise", c.mastery, { pend: false }), ...partGauges(c.mastery)),
      qs.length
        ? el("details", { class: "dash-q dash-print-open" },
          el("summary", {}, `${plural(qs.length, "question évaluée", "questions évaluées")}`),
          el("div", { class: "table-wrap" }, el("table", { class: "dash-table" },
            el("thead", {}, el("tr", {}, ["Quiz", "Question", "Partie", "Compétence", "Score", "Résultat", "Indices"].map((x) => el("th", {}, x)))),
            el("tbody", {}, qs.map((r) => el("tr", {},
              el("td", {}, quizName(quizById(course, r.quiz_id)) || r.quiz_id),
              el("td", {}, r.attempt_id ? el("a", { href: url.attempt(r.attempt_id, r.question_id), title: `Tentative du ${dateFr(r.at)}` }, r.question_id) : r.question_id),
              el("td", {}, partTag(r.part)),
              el("td", {}, SKILL_LABEL[r.skill] || r.skill || "—"),
              el("td", { class: "num" }, `${fmt(r.score)} / ${fmt(r.max)}`, r.pending ? el("span", { class: "dash-pending small" }, ` (${fmt(r.pending)} à corriger)`) : null),
              el("td", {}, resultMark(r)),
              el("td", { class: "num" }, r.hints ? `💡 ${r.hints}` : "—")))))))
        : el("p", { class: "small muted" }, "Aucune question évaluée pour l'instant."));
  }

  function resultMark(r) {
    if (r.correct === true) return el("span", { class: "dash-mark dash-lv-maitrise" }, "✓ juste");
    if (r.correct === false) return el("span", { class: `dash-mark dash-lv-${r.score > 0 ? "en_cours" : "a_revoir"}` }, r.score > 0 ? "✗ partiel" : "✗ faux");
    return el("span", { class: "dash-mark dash-pending" }, r.pending ? "à corriger" : "—");
  }

  // -- vue quiz

  function renderQuiz(app, sem, course, quiz, themeData) {
    const m = quiz.mastery || {};
    const nodes = [
      el("div", { class: "dash-head" }, el("h1", {}, quiz.title || quiz.id),
        el("div", { class: "meta" }, [quiz.label, plural(quiz.questions, "question", "questions"), pts(quiz.max_points ?? 0),
          quiz.created_at ? `créé le ${dateFr(quiz.created_at)}` : null, plural(quiz.attempts, "tentative", "tentatives")].filter(Boolean).join(" · "))),
      el("section", { class: "card dash-card" },
        el("div", { class: "dash-gauges3" },
          gauge("Maîtrise du quiz", m, { size: "big", badge: true, pend: false }),
          ...partGauges(m)),
        num(m.percent) || toGrade(m) ? masterySummary(m, " (dernière tentative de chaque partie)") : el("p", { class: "small muted" }, "Pas encore évalué.")),
      el("div", { class: "dash-grid dash-grid-2" }, PARTS.map((p) => partCard(quiz, p))),
    ];

    const exact = !!themeData;
    const rows = exact ? themeData : (quiz.themes || []).map((tid) => themeById(course, tid)).filter(Boolean)
      .map((t) => ({ theme: t, m: t.mastery, byPart: t.mastery?.by_part || {} }));
    nodes.push(card("Maîtrise par thématique (ce quiz)",
      exact ? null : el("p", { class: "notice warn" }, "Détail de ce quiz indisponible : maîtrise des thématiques tous quiz du cours confondus."),
      rows.length
        ? el("div", { class: "dash-rows" },
          el("div", { class: "dash-row dash-row-head", "aria-hidden": "true" },
            ...rowHead()),
          rows.map(({ theme, m: tm, byPart }) => themeRow(course, theme, tm, byPart || {}, null)))
        : el("p", { class: "muted" }, "Ce quiz ne déclare pas de thématiques.")));
    nodes.push(card("Mots-clés", quizKeywordChips(course, quiz)));

    page(app, `${quiz.title || quiz.id} — Tableau de bord`,
      [...courseCrumbs(sem, course), { label: quizName(quiz), href: url.quiz(course, quiz.id) }], nodes);
  }

  function partCard(quiz, p) {
    const ps = quiz.parts?.[p] || {};
    const started = ps.status && ps.status !== "non_commence";
    // quiz.mastery.by_part[p] = résultats de la tentative retenue de la partie (celle de « Dernier score »)
    const m = quiz.mastery?.by_part?.[p];
    const pend = hasPending(m);
    return el("article", { class: `card dash-part dash-part-${p} part-${p}` },
      el("div", { class: "dash-concept-head" }, el("h3", {}, partTag(p)), statusBadge(ps.status)),
      el("div", { class: "meta" }, `${plural(ps.questions, "question", "questions")} · ${pts(ps.points ?? 0)} · ≈ ${count(ps.minutes)} min`),
      gauge("Maîtrise", m, { badge: true, pend: false }),
      el("dl", { class: "dash-dl small" },
        el("dt", {}, "Tentatives"), el("dd", {}, count(ps.attempts)),
        el("dt", { title: pend ? NOTED_HINT : null }, "Dernier score"),
        // badge « n pts à corriger » à côté du dernier score, comme sur /q/<id>
        el("dd", {}, toGrade(m) ? todoBadge(m) : [pendBadge(m), lastOf(ps, m)]),
        el("dt", { title: pend ? NOTED_HINT : null }, "Meilleur score"),
        el("dd", {}, !num(ps.best_percent) && pend ? todoBadge(m) : bestOf(ps, m)),
        el("dt", {}, "Dernière tentative"), el("dd", {}, ps.last_at ? dateFr(ps.last_at) : "—"),
        el("dt", {}, "Indices"), el("dd", {}, ps.hints ? `💡 ${ps.hints}` : "0")),
      pend ? el("p", { class: "small muted dash-part-note" },
        toGrade(m)
          ? `Rien n'est encore noté sur ta dernière tentative : ${pts(m.pending)} attendent l'auto-correction. `
          : `Ces pourcentages ne portent que sur les ${pts(gradedOf(m))} déjà notés de ta dernière tentative`
            + ` (${fmt(m.score)} / ${fmt(gradedOf(m))}) ; ${pts(m.pending)} sur ${pts(m.max)} attendent encore l'auto-correction. `,
        ps.last_attempt_id ? el("a", { href: url.attempt(ps.last_attempt_id) }, "Coche le barème") : "Coche le barème",
        " pour obtenir ton score sur toute la partie.") : null,
      el("div", { class: "dash-actions" },
        // part-core / part-deep : le bouton d'action suit le code couleur de la partie, comme sur /q/<id>
        el("a", { class: `btn small part-${p}${started ? " ghost" : " primary"}`, href: url.take(quiz.id, p) },
          started ? "Repasser" : "Passer"),
        ps.last_attempt_id ? el("a", { class: "btn small ghost", href: url.attempt(ps.last_attempt_id) }, "Voir la correction") : null));
  }

  /** Maîtrise par thématique restreinte à un quiz, exacte : pour chaque partie, grading[qid].result des questions
      de la partie dans sa tentative retenue (last_attempt_id), rangés par question.theme (sinon "_autres").
      Les QRow de /api/stats ne portent pas le thème de la question : on lit les tentatives retenues (≤ 2 GET).
      Renvoie [{theme, m, byPart}] ou null si une tentative est illisible. */
  async function quizThemeData(course, quiz) {
    const ids = [...new Set(PARTS.map((p) => quiz.parts?.[p]?.last_attempt_id).filter(Boolean))];
    const loaded = new Map();
    await Promise.all(ids.map(async (id) => { loaded.set(id, await api("GET", `/api/attempts/${aid(id)}`)); }));
    const acc = new Map();                      // theme_id -> {core: [results], deep: [results]}
    const labels = new Map();
    const order = [...(quiz.themes || [])];
    for (const p of PARTS) {
      const id = quiz.parts?.[p]?.last_attempt_id;
      const data = id ? loaded.get(id) : null;
      if (!data) continue;
      const full = data.quiz || {};
      for (const t of full.themes || []) { labels.set(t.id, t.label); if (!order.includes(t.id)) order.push(t.id); }
      for (const q of full.questions || []) {
        const res = q.part === p ? data.attempt?.grading?.[q.id]?.result : null;
        if (!res) continue;
        const tid = q.theme && (full.themes || []).some((t) => t.id === q.theme) ? q.theme : "_autres";
        if (!order.includes(tid)) order.push(tid);
        if (!acc.has(tid)) acc.set(tid, { core: [], deep: [] });
        acc.get(tid)[p].push(res);
      }
    }
    return order.map((tid) => {
      const t = themeById(course, tid);
      const a = acc.get(tid) || { core: [], deep: [] };
      if (!t && !acc.has(tid)) return null;
      return { theme: { id: tid, label: t?.label || labels.get(tid) || (tid === "_autres" ? "Autres" : tid) },
        m: sumMastery([...a.core, ...a.deep]), byPart: { core: sumMastery(a.core), deep: sumMastery(a.deep) } };
    }).filter(Boolean);
  }

  // ---------------------------------------------------------------- route

  function match(parts) {
    if (parts[0] !== "dashboard") return null;
    const [, slug, a, b] = parts;
    if (!slug) return {};
    if (a === undefined) return { course_slug: slug };
    // « quiz » est réservé : /dashboard/<cours>/quiz/<id>, jamais une thématique
    if (a === "quiz") return b !== undefined ? { course_slug: slug, quiz_id: b } : { course_slug: slug, invalid: true };
    if (b === undefined && parts.length === 3) return { course_slug: slug, theme_id: a };
    return { course_slug: slug, invalid: true };
  }

  async function view(app, ctx) {
    document.body.classList.add("page-dashboard");   // avant le rendu : la courbe se dessine à la bonne largeur
    document.title = "Tableau de bord — course-quiz";
    crumb([ROOT_CRUMB]);
    app.replaceChildren(el("p", { class: "muted" }, "Chargement des statistiques…"));
    let stats;
    try {
      stats = await api("GET", "/api/stats");
      if (!stats || !Array.isArray(stats.semesters)) throw new Error("réponse inattendue du serveur");
    } catch (err) {
      page(app, "Tableau de bord — course-quiz", [ROOT_CRUMB], [el("div", { class: "card error-card" },
        el("h1", {}, "Statistiques indisponibles"),
        el("p", {}, `Impossible de charger /api/stats : ${err.message}`),
        el("p", {}, el("a", { href: location.pathname }, "Réessayer"), " · ", el("a", { href: "/" }, "← Mes quiz")))]);
      return;
    }
    levels = { ...DEFAULT_LEVELS, ...(stats.levels || {}) };

    if (!ctx.course_slug) return renderGlobal(app, stats);
    const hit = findCourse(stats, ctx.course_slug);
    const back = { label: "Tableau de bord", href: "/dashboard" };
    if (!hit) {
      return notFound(app, "Cours introuvable", `Aucun cours ne correspond à « ${ctx.course_slug} ».`, [ROOT_CRUMB], back);
    }
    const { sem, course } = hit;
    const crumbs = courseCrumbs(sem, course);
    const toCourse = { label: course.name || course.key, href: url.course(course) };
    if (ctx.invalid) return notFound(app, "Page introuvable", "Cette adresse du tableau de bord n'existe pas.", crumbs, toCourse);
    if (ctx.quiz_id !== undefined) {
      const quiz = quizById(course, ctx.quiz_id);
      if (!quiz) return notFound(app, "Quiz introuvable", `Aucun quiz « ${ctx.quiz_id} » dans ${course.name || course.key}.`, crumbs, toCourse);
      let themeData = null;
      try { themeData = await quizThemeData(course, quiz); } catch (err) { console.warn("course-quiz : tentatives retenues illisibles", err); }
      return renderQuiz(app, sem, course, quiz, themeData);
    }
    if (ctx.theme_id !== undefined) {
      const theme = themeById(course, ctx.theme_id);
      if (!theme) return notFound(app, "Thématique introuvable", `Aucune thématique « ${ctx.theme_id} » dans ${course.name || course.key}.`, crumbs, toCourse);
      return renderTheme(app, sem, course, theme);
    }
    return renderCourse(app, sem, course);
  }

  CQ.register("dashboard", match, view);

  // ---------------------------------------------------------------- hooks des autres pages

  CQ.on("page", (p) => {
    document.body.classList.toggle("page-dashboard", !!p && p.name === "dashboard");
  });

  /** Slug de cours d'une carte de l'index : quiz.course si présent, sinon dossier <Semestre>/<Cours>/quizzes/<label>. */
  function indexSlug(quiz) {
    if (quiz.course && quiz.course.id) return [quiz.course.semester, quiz.course.id].filter(Boolean).join("-").toLowerCase();
    const seg = String(quiz.dir || "").split("/").filter(Boolean);
    const qi = seg.lastIndexOf("quizzes");
    if (qi === 2) return `${seg[0].toLowerCase()}-${slugify(seg[1])}`;
    if (qi === 1) return slugify(seg[0]);
    return "";
  }

  CQ.on("index:quiz", ({ card: qcard, quiz }) => {
    if (!qcard || !quiz || !quiz.id) return;
    const words = (quiz.keywords || []).filter((w) => typeof w === "string" && w.trim());
    const slug = indexSlug(quiz);
    // les mots-clés au-delà du 8e ne disparaissent pas en silence : « +n » est un bouton qui les déplie sur place
    const shown = words.slice(0, 8), rest = words.slice(8);
    const chip = (w, hidden = false) => el("span", { class: "dash-chip", hidden }, w);
    let more = null;
    const hiddenChips = rest.map((w) => chip(w, true));
    if (rest.length) {
      const closedTitle = `Afficher ${plural(rest.length, "autre mot-clé", "autres mots-clés")} : ${rest.join(" · ")}`;
      more = el("button", { type: "button", class: "dash-chip dash-chip-more", "aria-expanded": "false", title: closedTitle,
        onclick: () => {
          const open = more.getAttribute("aria-expanded") !== "true";
          for (const c of hiddenChips) c.hidden = !open;
          more.setAttribute("aria-expanded", String(open));
          more.textContent = open ? "réduire" : `+${rest.length}`;
          more.title = open ? "Masquer les mots-clés supplémentaires" : closedTitle;
        } }, `+${rest.length}`);
    }
    const extra = el("div", { class: "dash-index" },
      words.length ? el("div", { class: "dash-chips" }, shown.map((w) => chip(w)), hiddenChips, more) : null,
      el("a", { class: "dash-index-link small", href: slug ? `/dashboard/${enc(slug)}` : "/dashboard" }, "📊 Tableau de bord"));
    const meta = qcard.querySelector(".meta");
    if (meta) meta.after(extra); else qcard.append(extra);
  });

  CQ.on("results:summary", ({ container, attempt, quiz }) => {
    const t = attempt && attempt.totals;
    if (!container || !t || !t.by_theme || !quiz) return;
    const themes = (quiz.themes || []).filter((th) => th && th.id && t.by_theme[th.id]);
    if (!themes.length) return;
    const lab = Object.fromEntries((quiz.concepts || []).map((c) => [c.id, c.label]));
    const scope = Array.isArray(attempt.parts) && attempt.parts.length ? attempt.parts : PARTS;
    const inScope = (quiz.questions || []).filter((q) => scope.includes(q.part));
    const byConcept = t.by_concept || {};
    const declared = new Set((quiz.themes || []).flatMap((th) => th.concepts || []));
    const slug = [quiz.course?.semester, quiz.course?.id].filter(Boolean).join("-").toLowerCase();
    const blocks = [...themes];
    if (t.by_theme._autres && (t.by_theme._autres.max || 0) > 0 && !themes.some((th) => th.id === "_autres")) {
      blocks.push({ id: "_autres", label: "Autres", concepts: [] });
    }

    const card = el("section", { class: "card dash-rs" },
      el("div", { class: "dash-concept-head" }, el("h2", { class: "dash-card-title" }, "Maîtrise par thématique"),
        el("span", { class: "small muted" }, scope.length === 1 ? `cette tentative · partie ${partLabel(scope[0])}` : "cette tentative")),
      el("div", { class: "dash-rs-grid" }, blocks.map((th) => {
        const v = t.by_theme[th.id] || {};
        const m = masteryFrom(v.score || 0, v.max || 0, v.pending || 0);
        const lv = m.level;
        // concepts déclarés par le thème, puis ceux qu'aucun thème ne déclare, rattachés au thème de leur question
        const ids = [...(th.concepts || [])];
        for (const q of inScope) {
          const owner = th.id === "_autres" ? !q.theme || !quiz.themes.some((x) => x.id === q.theme) : q.theme === th.id;
          if (owner) for (const cid of q.concepts || []) if (!declared.has(cid) && !ids.includes(cid)) ids.push(cid);
        }
        const concepts = ids.filter((cid) => byConcept[cid]);
        return el("div", { class: "dash-rs-theme" },
          el("div", { class: "dash-gauge-head" },
            el("strong", { class: "dash-gauge-label", title: th.id === AUTRES ? AUTRES_HINT : null }, th.label || th.id),
            // rien de noté : le badge « à corriger » suffit, « Non évalué » à côté se contredirait
            toGrade(m) ? null : levelBadge(lv), gaugeValue(m)),
          meter(m.percent, lv, `${th.label || th.id} : ${masteryText(m)}`, "dash-meter-big"),
          el("div", { class: "small muted dash-rs-sub" },
            num(m.percent) ? `${fmt(m.score)} / ${pts(m.graded_max)} notés` : toGrade(m) ? `rien n'est encore noté · ${pts(m.pending)} à corriger` : "non évalué",
            pendBadge(m)),
          concepts.length ? el("ul", { class: "dash-rs-concepts" }, concepts.map((cid) => {
            const cv = byConcept[cid];
            const cm = masteryFrom(cv.score || 0, cv.max || 0, cv.pending || 0);
            return el("li", {},
              el("span", { class: "dash-rs-clabel", title: lab[cid] || cid }, lab[cid] || cid),
              meter(cm.percent, cm.level, `${lab[cid] || cid} : ${masteryText(cm)}`),
              toGrade(cm) ? el("span", { class: "dash-rs-cval" }, todoBadge(cm))
                : el("span", { class: "dash-rs-cval num", title: masteryText(cm) }, pct(cm.percent)));
          })) : null,
          slug ? el("a", { class: "small dash-rs-link", href: `/dashboard/${enc(slug)}/${enc(th.id)}` }, "Voir au tableau de bord →") : null);
      })),
      t.pending_points ? el("p", { class: "notice dash-rs-notice" }, el("span", { class: "badge dash-pend" }, `${pts(t.pending_points)} à corriger`),
        " Tant que tu n'as pas coché leur barème, ces points ne comptent pas dans les pourcentages ci-dessus, ni pour ni contre toi.") : null);
    container.append(card);
  });

  if (typeof window !== "undefined") {
    window.addEventListener("beforeprint", () => {
      for (const d of document.querySelectorAll("details.dash-print-open")) d.open = true;
    });
  }
})();

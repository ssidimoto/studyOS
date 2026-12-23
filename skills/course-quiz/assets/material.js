"use strict";
/* course-quiz — material.js : « Course material », le visualiseur des slides d'un cours ENTIER (tous les decks de sa bibliothèque,
   en entier), ouvert par la pastille « Course material » de la page du cours et la ligne du même nom du menu. Même fenêtre que le
   visualiseur de la correction (slides.js : .slides-modal, mêmes pages sombres, même zoom), mais sans question ni plage citée.
   API serveur : scripts/slides.py, routes par cours (schema.md, « Slides du cours ») :
     GET /api/courses/<slug>/slides                              → {available, decks, reason?, message?}
     GET /api/courses/<slug>/slides/<deck>/pages/<n>.png?dpi=N   → une page en image
     GET /api/courses/<slug>/slides/<deck>.pdf                   → le PDF (« Open PDF » du menu ⋯)
   Expose CQ.material = {open({slug, deck?, page?})}. Fonctions pures exportées pour les tests node. */

(() => {

// ------------------------------------------------------------------ fonctions pures

/** « W07 » · « W01–W03 » · « W01, W03, W05 » : semaines couvertes par un deck (entiers ≥ 1, triés, sans doublon). */
function weekLabel(weeks) {
  const w = [...new Set((Array.isArray(weeks) ? weeks : []).filter((x) => Number.isInteger(x) && x >= 1))].sort((a, b) => a - b);
  if (!w.length) return "";
  const f = (n) => `W${String(n).padStart(2, "0")}`;
  if (w.length === 1) return f(w[0]);
  return w.every((x, i) => i === 0 || x === w[i - 1] + 1) ? `${f(w[0])}–${f(w[w.length - 1])}` : w.map(f).join(", ");
}

/** Page demandée → entier dans [1, pages] (texte non numérique : 1). */
function clampPage(n, pages) {
  const v = Math.trunc(Number(n));
  if (!Number.isFinite(v)) return 1;
  return Math.max(1, Math.min(Math.max(1, pages | 0), v));
}

/** Deck à ouvrir : celui qu'on demande, sinon le dernier regardé, sinon le dernier de la liste (la semaine la plus avancée). */
function pickDeck(decks, wanted, remembered) {
  const list = Array.isArray(decks) ? decks : [];
  return list.find((d) => d.id === wanted) || list.find((d) => d.id === remembered) || list[list.length - 1] || null;
}

const pageUrl = (slug, deck, n, dpi) => `/api/courses/${encodeURIComponent(slug)}/slides/${encodeURIComponent(deck.id)}/pages/${n}.png?dpi=${dpi}${deck.rev ? `&v=${encodeURIComponent(deck.rev)}` : ""}`;
const pdfUrl = (slug, deck, page) => `/api/courses/${encodeURIComponent(slug)}/slides/${encodeURIComponent(deck.id)}.pdf${deck.rev ? `?v=${encodeURIComponent(deck.rev)}` : ""}#page=${page}`;

/** Phrase montrée quand il n'y a rien à afficher (réponse de /slides). */
function unavailableText(info) {
  if (info && info.message) return info.message;
  return "No slides have been added for this course yet.";
}

if (typeof module !== "undefined") module.exports = { weekLabel, clampPage, pickDeck, pageUrl, pdfUrl, unavailableText };
if (typeof window === "undefined" || typeof document === "undefined" || !window.CQ) return;

// ------------------------------------------------------------------ navigateur

const CQ = window.CQ;
if (!CQ.ui || !CQ.slides) { console.error("course-quiz: material.js needs ui.js and slides.js"); return; }
const { el, api } = CQ.h;
const ZOOM = CQ.slides.zoom;
const REMEMBER = "course-quiz:material:";
const remembered = (slug) => { try { return window.localStorage.getItem(REMEMBER + slug); } catch (_) { return null; } };
const remember = (slug, id) => { try { window.localStorage.setItem(REMEMBER + slug, id); } catch (_) { /* le choix ne vaut que pour cette fenêtre */ } };

const CHEV = '<svg class="ic" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M6 9l6 6 6-6"/></svg>';

const FULL = '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/></svg>';
const NEWTAB = '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M14 4h6v6M20 4l-9 9M18 14v6H4V6h6"/></svg>';
const DOTS = '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><circle cx="5" cy="12" r="1.8"/><circle cx="12" cy="12" r="1.8"/><circle cx="19" cy="12" r="1.8"/></svg>';

/** Ouvre la fenêtre « Course material » (devant la page). `deck` : id d'un deck ; `page` : page de ce deck (1 par défaut). */
function open({ slug, deck = null, page = null } = {}) {
  const course = CQ.nav.findCourse(slug);
  if (!course) return null;
  const body = el("div", { class: "sl-body" }, el("p", { class: "sl-msg muted", role: "status" }, "Loading slides…"));
  let viewer = null, closed = false, stopDark = () => {}, frame = null;
  const modal = CQ.ui.modal({ title: `Course material · ${course.name}`, body, wide: true,
    canClose: (reason) => {
      if (!frame) return true;
      if (frame.standalone) return false;                     // l'onglet dédié ne se vide pas
      if (reason === "escape" && frame.isFull()) { frame.setFull(false); return false; }
      return true;
    },
    onClose: () => { closed = true; stopDark(); if (viewer) viewer.dispose(); } });
  modal.dialog.classList.add("slides-modal", "sl-material");
  const title = modal.dialog.querySelector(".cq-modal-h");
  frame = CQ.ui.frame(modal, { key: "material", narrowAt: 980 });
  stopDark = CQ.slides.followDark(modal.dialog);          // les pages suivent le thème de l'OS, en direct
  api("GET", `/api/courses/${encodeURIComponent(slug)}/slides`).then((info) => info, (err) => ({ available: false, message: `Slides could not be loaded (${err.message}).`, decks: [] }))
    .then((info) => {
      if (closed) return;
      const first = pickDeck(info.decks, deck, remembered(slug));
      if (!info.available || !first) {
        modal.dialog.classList.add("compact");
        body.replaceChildren(el("div", { class: "sl-msg" }, el("p", { class: "sl-big" }, "No course material to show."), el("p", { class: "muted" }, unavailableText(info))));
        return;
      }
      viewer = buildViewer({ slug, decks: info.decks, first, page, frame, title, close: () => modal.close("action") });
      body.replaceChildren(viewer.el);
      modal.dialog.addEventListener("keydown", viewer.onKey);
      viewer.start();
    });
  return modal;
}

function buildViewer({ slug, decks, first, page, frame, title, close }) {
  const zoomKey = `${REMEMBER}zoom:${slug}`, posKey = (d) => `${REMEMBER}pos:${slug}:${d.id}`;
  const load = (k) => { try { return JSON.parse(window.localStorage.getItem(k)); } catch (_) { return null; } };
  const keep = (k, v) => { try { window.localStorage.setItem(k, JSON.stringify(v)); } catch (_) { /* gardé le temps de la page */ } };
  const st = { deck: first, zoom: ZOOM.parse(Math.round(load(zoomKey) * 100) || "") ?? 1, page: 1 };
  let at = { page: 1, frac: 0 }, held = true;                 // held : on remet la position tant que l'étudiant n'a rien touché
  const byId = new Map(decks.map((d) => [d.id, d]));

  const deckBtn = el("button", { type: "button", class: "sl-deckbtn", "aria-haspopup": "listbox", "aria-expanded": "false", "aria-label": "Slide deck" });
  const pager = el("span", { class: "sl-pager", "aria-live": "polite" });       // « / 40 », à droite du champ de page
  const goInput = el("input", { type: "number", min: "1", inputmode: "numeric", "aria-label": "Go to page", title: "Go to page", class: "sl-goinput" });
  const zoomInput = el("input", { type: "text", inputmode: "numeric", "aria-label": "Zoom level", title: "Zoom level", class: "sl-zoom-l sl-zoominput" });
  const mk = (label, text, fn, extra = "") => el("button", { type: "button", class: `btn small ghost ${extra}`, "aria-label": label, title: label, onclick: fn }, text);
  const zoomOut = mk("Zoom out (−)", "−", () => zoomTo(ZOOM.step(st.zoom, -1)));
  const zoomIn = mk("Zoom in (+)", "+", () => zoomTo(ZOOM.step(st.zoom, 1)));
  const more = el("button", { type: "button", class: "btn small ghost sl-more-btn", "aria-label": "More options", title: "More options",
    "aria-haspopup": "menu", html: DOTS, onclick: () => openMore() });
  const iconBtn = (label, html, fn, extra) => el("button", { type: "button", class: `btn small ghost sl-toolbtn ${extra}`, "aria-label": label, title: label, html, onclick: fn });
  const full = iconBtn("Full screen", FULL, () => frame.setFull(!frame.isFull()), "sl-full");
  const tab = iconBtn("Open in new tab", NEWTAB, () => {
    window.open(`${CQ.nav.courseUrl(slug)}?window=material&deck=${encodeURIComponent(st.deck.id)}`, "_blank", "noopener");
    close();                                              // le nouvel onglet prend le relais
  }, "sl-tab-new");
  /** Le menu ⋯ : le PDF d'origine. */
  function openMore() {
    const r = more.getBoundingClientRect();
    const items = [{ label: "Open PDF", onSelect: () => window.open(pdfUrl(slug, st.deck, st.page), "_blank", "noopener") }];
    CQ.ui.menu(r.right - 190, r.bottom + 6, items, { label: "More options" });
  }
  const pagesEl = el("div", { class: "sl-pages" });
  const scroller = el("div", { class: "sl-scroll", tabindex: "0", "aria-label": "Slide pages" }, pagesEl);
  const head = el("div", { class: "sl-head" },
    el("div", { class: "sl-row sl-onerow" },
      el("div", { class: "sl-tools" }, el("span", { class: "sl-go" }, "Page", goInput, pager),
        el("span", { class: "sl-zoom" }, zoomOut, zoomInput, zoomIn), full, tab, more),
      deckBtn, title));
  const root = el("div", { class: "sl-viewer" }, head, scroller);

  let disposed = false, menu = null;
  let ctl = typeof AbortController === "function" ? new AbortController() : null;
  const io = typeof IntersectionObserver === "function" ? new IntersectionObserver((entries) => {
    for (const e of entries) if (e.isIntersecting) { io.unobserve(e.target); loadFigure(e.target); }
  }, { root: scroller, rootMargin: "700px 0px" }) : null;

  const dpi = () => ZOOM.dpi(st.zoom);

  function loadFigure(fig) {
    const n = Number(fig.dataset.page);
    const token = fig.dataset.tok = String(Number(fig.dataset.tok || 0) + 1);
    fig.dataset.req = "1";
    fig.classList.remove("err");
    fig.querySelector(".sl-err")?.remove();
    const mine = ctl;
    fetch(pageUrl(slug, st.deck, n, dpi()), { signal: mine ? mine.signal : undefined }).then(async (r) => {
      if (!r.ok) {
        let why = `HTTP ${r.status}`;
        try { why = (await r.json()).error || why; } catch (_) { /* corps non JSON */ }
        throw new Error(why);
      }
      return r.blob();
    }).then((blob) => {
      if (fig.dataset.tok !== token || disposed || !fig.isConnected) return;
      let img = fig.querySelector("img");
      if (!img) {
        img = el("img", { alt: `Slide ${n}`, decoding: "async" });
        img.addEventListener("load", () => { fig.classList.remove("err"); fig.classList.add("done"); if (held) place(); });
        img.addEventListener("error", () => showError(fig, n, "the image could not be decoded"));
        fig.prepend(img);
      }
      const old = img.dataset.blob, url = URL.createObjectURL(blob);
      img.dataset.blob = url;
      img.src = url;
      if (old) URL.revokeObjectURL(old);
    }, (err) => {
      if (fig.dataset.tok !== token || (err && err.name === "AbortError")) return;
      showError(fig, n, err instanceof TypeError ? "network error" : err.message);
    });
  }
  function showError(fig, n, why) {
    fig.classList.add("err");
    fig.classList.remove("done");
    fig.querySelector(".sl-err")?.remove();
    fig.append(el("div", { class: "sl-err", role: "alert" }, el("span", {}, `Couldn't render page ${n}${why ? ` (${why})` : ""}.`),
      el("button", { type: "button", class: "btn small", onclick: () => loadFigure(fig) }, "Retry")));
  }
  const releaseImages = () => { for (const img of pagesEl.querySelectorAll("img[data-blob]")) URL.revokeObjectURL(img.dataset.blob); };

  /** Page affichée : la première dont le bas dépasse le haut de la zone (offsetTop : la fenêtre s'ouvre avec une animation d'échelle). */
  const current = () => {
    for (const f of pagesEl.children) if (f.offsetTop + f.offsetHeight - scroller.scrollTop > 60) return Number(f.dataset.page);
    return st.deck.pages;
  };
  function paintPager() {
    if (!scroller.isConnected) return;
    st.page = current();
    pager.textContent = `/ ${st.deck.pages}`;
    if (document.activeElement !== goInput) goInput.value = String(st.page);      // pas sous les doigts de qui tape
  }
  /** La page affichée et la fraction de cette page déjà passée. */
  function place() {
    const fig = pagesEl.children[at.page - 1];
    if (fig && scroller.isConnected) scroller.scrollTop = at.page > 1 || at.frac ? fig.offsetTop + at.frac * fig.offsetHeight : 0;
    scroller.scrollLeft = (scroller.scrollWidth - scroller.clientWidth) / 2;     // zoomé : on reste au milieu de la page
    paintPager();
  }
  function notePlace() {
    if (held || !scroller.isConnected) return;
    const n = current(), fig = pagesEl.children[n - 1];
    if (!fig || !fig.offsetHeight) return;
    at = { page: n, frac: (scroller.scrollTop - fig.offsetTop) / fig.offsetHeight };
    keep(posKey(st.deck), at);
  }
  function jump(n) {
    const fig = pagesEl.querySelector(`.sl-page[data-page="${clampPage(n, st.deck.pages)}"]`);
    if (fig) scroller.scrollTop = fig.offsetTop - 12;
    paintPager();
  }

  function paintDeck() {
    deckBtn.replaceChildren(el("b", { class: "sl-wk" }, weekLabel(st.deck.weeks) || ""), el("span", { class: "sl-deck-t" }, st.deck.title || st.deck.id),
      el("span", { class: "sl-chev", html: CHEV }));
    deckBtn.title = st.deck.title || st.deck.id;          // le nom entier, quand il est coupé
    goInput.max = String(st.deck.pages);
  }
  function showDeck(deck, wanted = null) {
    st.deck = deck;
    remember(slug, deck.id);
    io?.disconnect();
    if (ctl) { ctl.abort(); ctl = new AbortController(); }    // les pages de l'ancien deck ne sont plus attendues
    releaseImages();
    paintDeck();
    pagesEl.replaceChildren(...Array.from({ length: deck.pages }, (_, i) => {
      const n = i + 1;
      const fig = el("figure", { class: "sl-page", "data-page": n },
        el("div", { class: "sl-ph" }, el("span", { class: "sl-spin", "aria-hidden": "true" })), el("figcaption", { class: "sl-cap" }, `Page ${n}`));
      if (io) io.observe(fig); else loadFigure(fig);
      return fig;
    }));
    applyZoom();
    const saved = load(posKey(deck));
    at = wanted ? { page: clampPage(wanted, deck.pages), frac: 0 } : { page: clampPage(saved && saved.page, deck.pages), frac: (saved && Number(saved.frac)) || 0 };
    held = true;
    scroller.scrollTop = 0;
    place();
  }

  function openDeckMenu() {
    const r = deckBtn.getBoundingClientRect();
    const items = decks.map((d) => ({ label: `${weekLabel(d.weeks) ? `${weekLabel(d.weeks)} · ` : ""}${d.title || d.id}`, hint: `${d.pages} pages`, onSelect: () => { if (d.id !== st.deck.id) showDeck(byId.get(d.id)); } }));
    deckBtn.setAttribute("aria-expanded", "true");
    menu = CQ.ui.menu(r.left, r.bottom + 6, items, { label: "Slide decks", onClose: () => { deckBtn.setAttribute("aria-expanded", "false"); menu = null; } });
    if (!menu) return;
    menu.el.classList.add("sl-decklist");
    const rows = [...menu.el.querySelectorAll(".cq-mi")], at = decks.findIndex((d) => d.id === st.deck.id);
    if (rows[at]) { rows[at].setAttribute("aria-selected", "true"); rows[at].scrollIntoView({ block: "nearest" }); }
    menu.el.style.minWidth = `${Math.min(r.width, 520)}px`;
  }

  function applyZoom() {
    pagesEl.style.setProperty("--sl-zoom", String(st.zoom));
    zoomInput.value = `${Math.round(st.zoom * 100)}%`;
    zoomOut.disabled = st.zoom <= ZOOM.levels[0];
    zoomIn.disabled = st.zoom >= ZOOM.levels[ZOOM.levels.length - 1];
  }
  function zoomTo(z) {
    if (z === st.zoom) return;
    const before = dpi();
    st.zoom = z;
    keep(zoomKey, z);
    held = true;
    applyZoom();
    place();
    if (dpi() !== before) for (const fig of pagesEl.querySelectorAll("figure.sl-page[data-req]")) loadFigure(fig);
  }

  /** Zoom saisi à la main ; une saisie illisible ou hors bornes est remplacée par le zoom appliqué. */
  function commitZoom() {
    const z = ZOOM.parse(zoomInput.value);
    if (z !== null) zoomTo(z);
    applyZoom();
  }
  zoomInput.addEventListener("change", commitZoom);
  zoomInput.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); commitZoom(); } });
  zoomInput.addEventListener("focus", () => zoomInput.select());

  deckBtn.addEventListener("click", () => (menu ? CQ.ui.closeMenu(true) : openDeckMenu()));
  deckBtn.addEventListener("keydown", (e) => { if ((e.key === "ArrowDown" || e.key === "ArrowUp") && !menu) { e.preventDefault(); openDeckMenu(); } });
  goInput.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); jump(goInput.value); } });
  scroller.addEventListener("scroll", () => { notePlace(); clearTimeout(paintPager.t); paintPager.t = setTimeout(paintPager, 60); }, { passive: true });
  for (const type of ["wheel", "pointerdown", "keydown", "touchstart"]) scroller.addEventListener(type, () => { held = false; }, { passive: true });
  goInput.addEventListener("keydown", () => { held = false; });
  const widthWatch = typeof ResizeObserver === "function" ? new ResizeObserver(() => place()) : null;
  if (widthWatch) widthWatch.observe(scroller);
  /** Clavier de la fenêtre (branché sur la boîte entière : le focus peut être sur son titre) : ← / → page, + − 0 zoom. */
  function onKey(e) {
    if (e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey) return;       // Alt+← reste « page précédente » du navigateur
    if (e.target instanceof Element && e.target.closest("input, textarea")) return;
    if ((e.key === "ArrowLeft" || e.key === "ArrowRight") && !e.shiftKey) {
      e.preventDefault();
      held = false;
      jump(current() + (e.key === "ArrowRight" ? 1 : -1));
    } else if (e.key === "+" || e.key === "=") { e.preventDefault(); zoomTo(ZOOM.step(st.zoom, 1)); }
    else if (e.key === "-") { e.preventDefault(); zoomTo(ZOOM.step(st.zoom, -1)); }
    else if (e.key === "0") { e.preventDefault(); zoomTo(1); }
  }
  return {
    el: root,
    onKey,
    start() { showDeck(st.deck, page); scroller.focus({ preventScroll: true }); },
    dispose() { disposed = true; widthWatch?.disconnect(); io?.disconnect(); clearTimeout(paintPager.t); if (ctl) ctl.abort(); releaseImages(); },
  };
}

let aloneDone = false;
CQ.on("page", ({ name, ctx }) => {                            // « Open in new tab » : /c/<slug>?window=material&deck=<id>
  if (aloneDone || name !== "course" || CQ.ui.standalone() !== "material") return;
  aloneDone = true;
  setTimeout(() => open({ slug: ctx.slug, deck: new URLSearchParams(location.search).get("deck") }), 0);
});

CQ.material = { open };
})();

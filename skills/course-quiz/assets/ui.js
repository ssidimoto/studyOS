"use strict";
/* course-quiz — ui.js : briques d'interface partagées, exposées par CQ.ui, pour que chaque module (suppression de
   quiz, cheat sheet, slides, navigateur…) n'écrive pas la sienne :
     CQ.ui.menu(x, y, items, opts)   menu contextuel accessible (un item peut ouvrir un sous-menu : `submenu`) → {el, close}
     CQ.ui.closeMenu()
     CQ.ui.modal({title, body, actions, wide, onClose, labelledby, canClose}) → {el, close(), setBody()}
     CQ.ui.confirm({title, body, confirmLabel, cancelLabel, danger}) → Promise<boolean>
     CQ.ui.contextMenu.register(provider) → fonction qui désinscrit
     CQ.ui.copy(text) → Promise<boolean>
   Aucun HTML brut : les textes passent par textContent, le corps d'une modale est un Node (ex. CQ.h.mdEl) ou du texte.
   Contrat complet : schema.md, « Points d'accroche de l'interface ». Fonctions pures exportées pour les tests node. */

(() => {                                       // une seule portée : les scripts classiques partagent leurs `const` de tête

// ------------------------------------------------------------------ fonctions pures

const MENU_MARGIN = 8;
const clamp = (v, lo, hi) => Math.min(Math.max(v, lo), Math.max(lo, hi));

/** Position {left, top, maxHeight} d'un menu w × h ouvert au point (x, y) d'une fenêtre vw × vh : sous / à droite du
 *  pointeur si ça tient, sinon rabattu de l'autre côté, puis borné à `margin` des bords. maxHeight (ou null) : le menu
 *  est plus haut que la fenêtre, il défile. */
function placeMenu(x, y, w, h, vw, vh, margin = MENU_MARGIN) {
  const maxH = Math.max(0, vh - 2 * margin);
  const height = Math.min(h, maxH);
  const left = x + w + margin > vw ? x - w : x;
  const top = y + height + margin > vh ? y - height : y;
  return { left: clamp(left, margin, vw - w - margin), top: clamp(top, margin, vh - height - margin),
    maxHeight: h > maxH ? maxH : null };
}

const validItem = (it) => !!it && typeof it === "object" && (it.separator === true || (typeof it.label === "string" && it.label !== ""));

/** Séparateur ni en tête, ni en queue, ni doublé. */
function tidyItems(items) {
  const out = [];
  for (const it of items) {
    if (it.separator) { if (out.length && !out[out.length - 1].separator) out.push(it); } else out.push(it);
  }
  while (out.length && out[out.length - 1].separator) out.pop();
  return out;
}

/** Fusionne les listes d'items des fournisseurs (dans l'ordre d'enregistrement) : items invalides ignorés, listes vides
 *  sautées, un séparateur entre deux listes. */
function mergeItems(groups) {
  const out = [];
  for (const g of Array.isArray(groups) ? groups : []) {
    const items = (Array.isArray(g) ? g : []).filter(validItem);
    if (!items.length) continue;
    if (out.length) out.push({ separator: true });
    out.push(...items);
  }
  return tidyItems(out);
}

/** Faut-il afficher notre menu à la place du menu natif ? Règles :
 *  1. cible = champ de saisie (input, textarea, select, contenteditable) → jamais (l'élève perd sinon copier / coller /
 *     correcteur orthographique dans ses réponses) ;
 *  2. aucun fournisseur ne propose d'item → jamais ;
 *  3. sinon seulement si du texte est sélectionné OU si un item porte `force: true` (carte de quiz, par exemple).
 *  Avec une sélection non vide, « Copy » (copyItem) est ajouté après les items des fournisseurs.
 *  → {show, items} ; show faux : ne pas appeler preventDefault. */
function decideMenu({ isField = false, selection = "", groups = [], copyItem = null } = {}) {
  const none = { show: false, items: [] };
  if (isField) return none;
  const own = mergeItems(groups);
  if (!own.some((it) => !it.separator)) return none;
  const hasSelection = typeof selection === "string" && selection.trim() !== "";
  if (!hasSelection && !own.some((it) => it.force === true)) return none;
  return { show: true, items: hasSelection && copyItem ? tidyItems([...own, { separator: true }, copyItem]) : own };
}

if (typeof module !== "undefined") module.exports = { placeMenu, mergeItems, tidyItems, decideMenu, clamp };

// ------------------------------------------------------------------ navigateur

  if (typeof window === "undefined" || typeof document === "undefined" || !window.CQ) return;
  const CQ = window.CQ;
  const { el } = CQ.h;
  let seq = 0;

  const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), select:not([disabled]), '
    + 'textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';
  const focusables = (root) => [...root.querySelectorAll(FOCUSABLE)].filter((n) => n.getClientRects().length > 0);
  const restore = (node) => { if (node && node.isConnected && typeof node.focus === "function") node.focus({ preventScroll: true }); };
  const content = (c) => (c === null || c === undefined || c === false ? [] : Array.isArray(c) ? c.flat() : [c]);

  // ---------------------------------------------------------------- presse-papiers

  /** Copie `text` : navigator.clipboard, sinon execCommand("copy") (page non sécurisée, autorisation refusée). */
  async function copy(text) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch (_) { /* repli */ }
    const sel = window.getSelection();
    const saved = sel && sel.rangeCount ? sel.getRangeAt(0).cloneRange() : null;
    const ta = el("textarea", { readonly: true, "aria-hidden": "true", style: "position:fixed;top:-1000px;opacity:0" });
    ta.value = text;
    document.body.append(ta);
    ta.select();
    let ok = false;
    try { ok = document.execCommand("copy"); } catch (_) { ok = false; }
    ta.remove();
    if (saved && sel) { sel.removeAllRanges(); sel.addRange(saved); }
    return ok;
  }

  // ---------------------------------------------------------------- menu contextuel

  let openMenu = null;                           // {el, close(restoreFocus)} du menu affiché

  function closeMenu(restoreFocus = false) {
    if (openMenu) openMenu.close(restoreFocus);
  }

  /** Affiche un menu au point (x, y) de la fenêtre. item : {label, hint?, danger?, disabled?, separator?, onSelect()}.
   *  ↓ ↑ / Début / Fin / Entrée / Espace / Échap / Tab ; fermé par un clic ailleurs, un défilement, un
   *  redimensionnement, la perte de focus de la fenêtre. opts : {label (aria-label), onClose}. */
  function menu(x, y, items, opts = {}) {
    closeMenu();
    const list = tidyItems((Array.isArray(items) ? items : []).filter(validItem));
    if (!list.some((it) => !it.separator)) return null;
    const previous = document.activeElement;
    const nodes = [];
    const root = el("div", { class: "cq-menu", role: "menu", tabindex: "-1", "aria-label": opts.label || "Actions" });
    let sub = null;                              // {el, nodes, owner} : sous-menu ouvert (un seul à la fois)
    let subTimer = 0;
    for (const it of list) {
      if (it.separator) { root.append(el("div", { class: "cq-sep", role: "separator" })); continue; }
      const hasSub = typeof it.submenu === "function" || Array.isArray(it.submenu);
      const b = el("button", {
        type: "button", role: "menuitem", tabindex: "-1", class: `cq-mi${it.danger ? " danger" : ""}`,
        "aria-disabled": it.disabled ? "true" : null, "aria-haspopup": hasSub ? "menu" : null, "aria-expanded": hasSub ? "false" : null,
      }, el("span", { class: "cq-mi-l" }, it.label), hasSub ? el("span", { class: "cq-mi-h" }, "▸") : it.hint ? el("span", { class: "cq-mi-h" }, it.hint) : null);
      b.addEventListener("click", () => { if (it.disabled) return; if (hasSub) openSub(b, it, true); else choose(it); });
      if (hasSub && !it.disabled) b.addEventListener("mouseenter", () => { clearTimeout(subTimer); subTimer = setTimeout(() => openSub(b, it, false), 140); });
      else b.addEventListener("mouseenter", () => { clearTimeout(subTimer); if (sub) closeSub(); });
      if (!it.disabled) nodes.push(b);
      root.append(b);
    }
    root.style.visibility = "hidden";
    document.body.append(root);
    // offsetWidth / offsetHeight : taille de mise en page, que l'animation d'apparition (transform) ne fausse pas
    const pos = placeMenu(x, y, root.offsetWidth, root.offsetHeight, window.innerWidth, window.innerHeight);
    root.style.left = `${pos.left}px`;
    root.style.top = `${pos.top}px`;
    if (pos.maxHeight) root.style.maxHeight = `${pos.maxHeight}px`;
    root.style.visibility = "";

    let closed = false;
    const handle = { el: root, close };
    function close(restoreFocus = false) {
      if (closed) return;
      closed = true;
      openMenu = null;
      document.removeEventListener("pointerdown", onOutside, true);
      document.removeEventListener("keydown", onKey, true);
      window.removeEventListener("scroll", onScroll, true);
      window.removeEventListener("resize", onAway);
      window.removeEventListener("blur", onAway);
      clearTimeout(subTimer);
      if (sub) { sub.el.remove(); sub = null; }
      root.remove();
      if (restoreFocus) restore(previous);
      if (typeof opts.onClose === "function") opts.onClose();
    }
    /** Ouvre le sous-menu d'un item, à droite de la ligne (à gauche s'il n'y a pas la place). `focus` : clavier ou clic, le focus passe au premier item. */
    function openSub(owner, it, focus) {
      if (sub && sub.owner === owner) { if (focus) sub.nodes[0]?.focus(); return; }
      closeSub();
      const items = tidyItems(((typeof it.submenu === "function" ? it.submenu() : it.submenu) || []).filter(validItem));
      if (!items.some((x) => !x.separator)) return;
      const subNodes = [];
      const box = el("div", { class: "cq-menu cq-sub", role: "menu", tabindex: "-1", "aria-label": it.label });
      for (const x of items) {
        if (x.separator) { box.append(el("div", { class: "cq-sep", role: "separator" })); continue; }
        const row = el("button", { type: "button", role: "menuitem", tabindex: "-1", class: `cq-mi${x.danger ? " danger" : ""}`, "aria-disabled": x.disabled ? "true" : null },
          el("span", { class: "cq-mi-l" }, x.label), x.hint ? el("span", { class: "cq-mi-h" }, x.hint) : null);
        row.addEventListener("click", () => { if (!x.disabled) choose(x); });
        if (!x.disabled) subNodes.push(row);
        box.append(row);
      }
      box.style.visibility = "hidden";
      document.body.append(box);
      const r = owner.getBoundingClientRect();
      const w = box.offsetWidth, h = box.offsetHeight, vw = window.innerWidth;
      const pos = placeMenu(r.right + 4 + w + MENU_MARGIN > vw ? r.left - w - 4 : r.right + 4, r.top - 6, w, h, vw, window.innerHeight);
      box.style.left = `${pos.left}px`;
      box.style.top = `${pos.top}px`;
      if (pos.maxHeight) box.style.maxHeight = `${pos.maxHeight}px`;
      box.style.visibility = "";
      box.addEventListener("mousedown", (e) => e.preventDefault());
      owner.setAttribute("aria-expanded", "true");
      owner.classList.add("act");
      sub = { el: box, nodes: subNodes, owner };
      if (focus) subNodes[0]?.focus();
    }
    function closeSub(refocus = false) {
      clearTimeout(subTimer);
      if (!sub) return;
      const owner = sub.owner;
      sub.el.remove();
      sub = null;
      owner.setAttribute("aria-expanded", "false");
      owner.classList.remove("act");
      if (refocus) owner.focus();
    }
    function choose(it) {
      close(true);                               // le focus revient d'abord à la page : une modale ouverte ensuite le retrouve
      try { if (typeof it.onSelect === "function") it.onSelect(); } catch (err) { console.error("course-quiz: menu item failed", err); }
    }
    const inside = (n) => root.contains(n) || (sub && sub.el.contains(n));
    const onOutside = (e) => { if (!inside(e.target)) close(false); };
    const onScroll = (e) => { if (!inside(e.target)) close(false); };
    const onAway = () => close(false);
    const move = (list, step) => {
      if (!list.length) return;
      const i = list.indexOf(document.activeElement);
      list[i < 0 ? (step > 0 ? 0 : list.length - 1) : (i + step + list.length) % list.length].focus();
    };
    function onKey(e) {
      const stop = () => { e.preventDefault(); e.stopPropagation(); };
      const inSub = !!sub && sub.nodes.includes(document.activeElement);
      const list = inSub ? sub.nodes : nodes;
      switch (e.key) {
        case "Escape": stop(); if (inSub) closeSub(true); else close(true); break;
        case "ArrowDown": stop(); move(list, 1); break;
        case "ArrowUp": stop(); move(list, -1); break;
        case "Home": stop(); list[0]?.focus(); break;
        case "End": stop(); list[list.length - 1]?.focus(); break;
        case "ArrowRight": { const at = document.activeElement; if (!inSub && nodes.includes(at) && at.getAttribute("aria-haspopup") === "menu") { stop(); at.click(); } break; }
        case "ArrowLeft": if (inSub) { stop(); closeSub(true); } break;
        case "Tab": close(true); break;
        case "Enter": case " ": {
          if (list.indexOf(document.activeElement) >= 0) { stop(); document.activeElement.click(); }
          break;
        }
        default: break;
      }
    }
    root.addEventListener("mousedown", (e) => e.preventDefault());   // garde la sélection du texte et le focus de la page
    document.addEventListener("pointerdown", onOutside, true);
    document.addEventListener("keydown", onKey, true);
    window.addEventListener("scroll", onScroll, true);
    window.addEventListener("resize", onAway);
    window.addEventListener("blur", onAway);
    root.focus({ preventScroll: true });          // aucun item en surbrillance à l'ouverture : ↓ / ↑ choisissent le premier / dernier
    openMenu = handle;
    return handle;
  }

  // ---------------------------------------------------------------- registre du clic droit

  const providers = [];

  const isField = (target) => {
    const f = target.closest('input, textarea, select, [contenteditable]');
    return !!f && (f.matches("input, textarea, select") || f.isContentEditable);
  };

  /** Inscrit un fournisseur d'items : provider({event, target, selection, selectionRange}) → items | null | [].
   *  `selection` : texte sélectionné (« » si rien), `selectionRange` : copie de la Range à l'instant du clic (ou null).
   *  Un item `force: true` justifie le menu même sans sélection (ex. carte de quiz). Renvoie la fonction qui désinscrit. */
  function register(provider) {
    if (typeof provider !== "function") throw new TypeError("CQ.ui.contextMenu.register: a function is expected");
    providers.push(provider);
    return () => { const i = providers.indexOf(provider); if (i >= 0) providers.splice(i, 1); };
  }

  function onContextMenu(e) {
    if (e.defaultPrevented) return;              // un autre écouteur a déjà pris la main
    const target = e.target instanceof Element ? e.target : e.target && e.target.parentElement;
    if (!target) return;
    const sel = window.getSelection ? window.getSelection() : null;
    const selection = sel ? sel.toString() : "";
    const selectionRange = sel && sel.rangeCount ? sel.getRangeAt(0).cloneRange() : null;
    if (target.closest(".cq-menu")) { e.preventDefault(); return; }   // pas de menu natif sur notre propre menu
    const field = isField(target);
    const ctx = { event: e, target, selection, selectionRange };
    const groups = field ? [] : providers.slice().map((p) => {
      try { return p(ctx); } catch (err) { console.error("course-quiz: context menu provider failed", err); return null; }
    });
    if (e.defaultPrevented) { closeMenu(); return; }   // un fournisseur a montré sa propre barre : pas de menu en plus
    const copyItem = { label: "Copy", onSelect: () => { copy(selection).then((ok) => CQ.h.toast(ok ? "Copied." : "Copy failed.", !ok)); } };
    const decision = decideMenu({ isField: field, selection, groups, copyItem });
    if (!decision.show) { closeMenu(); return; } // menu natif conservé : on ne touche pas à l'événement
    let x = e.clientX, y = e.clientY;
    if (!x && !y) {                              // menu ouvert au clavier (touche Menu, Maj+F10) : à côté de la sélection
      const rect = (selectionRange || document.createRange()).getBoundingClientRect?.();
      const box = rect && (rect.width || rect.height) ? rect : target.getBoundingClientRect();
      x = box.left; y = box.bottom;
    }
    e.preventDefault();
    menu(x, y, decision.items);
  }

  // ---------------------------------------------------------------- boîte de dialogue

  const stack = [];                              // modales ouvertes, la dernière au premier plan

  /** Boîte de dialogue au-dessus de tout (y compris le tiroir de chat) : focus piégé, Échap, clic sur le fond,
   *  focus rendu à la fermeture, plein écran sous 640 px. body : texte, Node ou liste de Nodes. actions : liste de
   *  {label, primary?, danger?, autofocus?, disabled?, keepOpen?, onClick(modal)} — la modale se ferme après onClick
   *  sauf si keepOpen ou si onClick renvoie false ; une promesse est attendue (bouton désactivé le temps de l'attente ;
   *  rejetée : la modale reste ouverte et l'erreur s'affiche). onClose(raison) : "escape" | "overlay" | "action" | "api". */
  function modal(opts = {}) {
    const { title = "", body = null, actions = [], wide = false, onClose = null, labelledby = null, canClose = null } = opts;
    const previous = document.activeElement;
    const uid = `cq-modal-${++seq}`;
    const titleEl = title ? el("h2", { class: "cq-modal-h", id: `${uid}-t` }, title) : null;
    const bodyEl = el("div", { class: "cq-modal-b" });
    const buttons = actions.map((a) => {
      const b = el("button", { type: "button", class: `btn${a.danger ? " danger" : a.primary ? " solid" : " ghost"}` }, a.label);
      b.disabled = !!a.disabled;
      if (a.autofocus) b.setAttribute("data-autofocus", "");
      b.addEventListener("click", async () => {
        if (typeof a.onClick !== "function") { if (!a.keepOpen) close("action"); return; }
        buttons.forEach((x) => { x.disabled = true; });
        let keep = !!a.keepOpen;
        try {
          if ((await a.onClick(api)) === false) keep = true;
        } catch (err) {
          keep = true;
          CQ.h.toast(err && err.message ? err.message : String(err), true);
        }
        buttons.forEach((x, i) => { x.disabled = !!actions[i].disabled; });
        if (!keep) close("action");
      });
      return b;
    });
    const dialog = el("div", {
      class: `cq-modal${wide ? " wide" : ""}`, role: "dialog", "aria-modal": "true", tabindex: "-1",
      "aria-labelledby": labelledby || (titleEl ? titleEl.id : null), "aria-label": !labelledby && !titleEl ? "Dialog" : null,
    }, titleEl, bodyEl, buttons.length ? el("div", { class: "cq-modal-f" }, buttons) : null);
    const overlay = el("div", { class: "cq-overlay" }, dialog);

    let closed = false;
    const api = { el: overlay, dialog, close: (reason = "api") => close(reason), setBody };
    function setBody(c) { bodyEl.replaceChildren(...content(c).map((n) => (n instanceof Node ? n : document.createTextNode(String(n))))); }
    function close(reason) {
      if (closed) return;
      closed = true;
      const i = stack.indexOf(api);
      if (i >= 0) stack.splice(i, 1);
      document.removeEventListener("keydown", onKey, true);
      document.removeEventListener("focusin", onFocusIn, true);
      overlay.remove();
      if (!stack.length) document.body.classList.remove("cq-modal-open");
      restore(previous);
      if (typeof onClose === "function") { try { onClose(reason); } catch (err) { console.error("course-quiz: modal onClose failed", err); } }
    }
    const top = () => stack[stack.length - 1] === api;
    const veto = (reason) => { try { return typeof canClose === "function" && canClose(reason) === false; } catch (err) { console.error("course-quiz: modal canClose failed", err); return false; } };
    function onKey(e) {
      if (!top()) return;
      if (e.target instanceof Element && e.target.closest("#drawer")) return;     // on écrit dans le chat, à côté de la fenêtre
      if (openMenu || document.querySelector(".cq-float")) return;   // un menu ou un panneau flottant ouvert au-dessus gère lui-même Échap et Tab
      if (e.key === "Escape") {
        if (veto("escape")) return;                  // la fenêtre a quelque chose à régler d'abord (champ en cours, texte non enregistré…)
        e.preventDefault(); e.stopPropagation(); close("escape"); return;
      }
      if (e.key !== "Tab") return;
      const nodes = focusables(dialog);
      if (!nodes.length) { e.preventDefault(); dialog.focus(); return; }
      const first = nodes[0], last = nodes[nodes.length - 1];
      if (e.shiftKey && (document.activeElement === first || document.activeElement === dialog)) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
      else if (!dialog.contains(document.activeElement)) { e.preventDefault(); first.focus(); }
    }
    function onFocusIn(e) {
      if (top() && !dialog.contains(e.target) && !(e.target instanceof Element && e.target.closest(".cq-menu, .cq-float, #drawer"))) {
        (focusables(dialog)[0] || dialog).focus();
      }
    }
    let downOnOverlay = false;
    overlay.addEventListener("mousedown", (e) => { downOnOverlay = e.target === overlay; });
    overlay.addEventListener("click", (e) => { if (e.target === overlay && downOnOverlay && !veto("overlay")) close("overlay"); downOnOverlay = false; });

    setBody(body);
    closeMenu();
    document.body.append(overlay);
    document.body.classList.add("cq-modal-open");
    stack.push(api);
    document.addEventListener("keydown", onKey, true);
    document.addEventListener("focusin", onFocusIn, true);
    const start = dialog.querySelector("[data-autofocus]") || buttons.find((b) => b.classList.contains("solid") || b.classList.contains("danger"))
      || focusables(dialog)[0] || dialog;
    start.focus({ preventScroll: true });
    return api;
  }

  /** Fenêtre réglable : largeur par le bord gauche ou droit (elle reste centrée), plein écran, et plein onglet quand l'adresse
   *  porte ?window=… (« Open in new tab »). `key` : largeur gardée ; `narrowAt` : sous cette largeur, classe cq-narrow. */
  function frame(modal, { key, narrowAt = 0, onNarrow = null, onResize = null } = {}) {
    const dialog = modal.dialog, MIN = 420, store = `course-quiz:width:${key}`;
    const read = () => { try { return Number(window.localStorage.getItem(store)) || 0; } catch (_) { return 0; } };
    const write = (w) => { try { if (w) window.localStorage.setItem(store, String(w)); else window.localStorage.removeItem(store); } catch (_) { /* largeur de cette fenêtre seulement */ } };
    const apply = (w) => { dialog.style.width = w ? `min(${w}px, 100%)` : ""; };
    dialog.classList.add("cq-frame");
    for (const side of ["w", "e"]) {
      const h = document.createElement("div");
      h.className = "cq-grip"; h.dataset.side = side; h.title = "Drag to resize · double-click to reset";
      h.addEventListener("dblclick", () => { write(0); apply(0); });
      h.addEventListener("pointerdown", (e) => {
        if (e.button !== 0) return;
        e.preventDefault();
        h.setPointerCapture(e.pointerId);
        const x = e.clientX, start = dialog.offsetWidth;
        let w = 0;
        if (onResize) onResize();
        const move = (ev) => {
          const dx = ev.clientX - x;
          if (!w && Math.abs(dx) < 3) return;
          const box = getComputedStyle(modal.el);            // la place restante à côté du chat ouvert
          w = Math.round(clamp(start + (side === "e" ? 2 : -2) * dx, MIN, modal.el.clientWidth - parseFloat(box.paddingLeft) - parseFloat(box.paddingRight)));
          apply(w);
        };
        const up = () => { h.removeEventListener("pointermove", move); h.removeEventListener("lostpointercapture", up); if (w) write(w); };
        h.addEventListener("pointermove", move);
        h.addEventListener("lostpointercapture", up);
      });
      dialog.append(h);
    }
    apply(read());
    let was = null;
    const check = () => { const now = dialog.offsetWidth < narrowAt; if (now !== was) { was = now; dialog.classList.toggle("cq-narrow", now); if (onNarrow) onNarrow(now); } };
    if (narrowAt) { check(); if (typeof ResizeObserver === "function") new ResizeObserver(check).observe(dialog); }
    const isFull = () => dialog.classList.contains("cq-full");
    const setFull = (on) => { dialog.classList.toggle("cq-full", on); modal.el.classList.toggle("cq-full-veil", on); };
    const alone = standalone();
    if (alone) { setFull(true); modal.el.classList.add("cq-standalone"); }
    return { isFull, setFull, standalone: alone, isNarrow: () => dialog.offsetWidth < narrowAt };
  }
  const standalone = () => new URLSearchParams(window.location.search).get("window");

  /** Demande de confirmation → Promise<boolean> (Échap, clic sur le fond et « Cancel » = false). Si `danger`, le focus
   *  initial est sur « Cancel ». `onConfirm` (facultatif, peut renvoyer une promesse) : l'action elle-même, lancée par le bouton de
   *  confirmation ; la boîte reste ouverte, boutons inactifs, jusqu'à sa fin (une boîte refermée dès le premier clic laissait un
   *  double clic atteindre la page dessous). La promesse rendue se résout après. Une erreur levée par `onConfirm` est affichée
   *  par la boîte, qui reste ouverte (voir `modal`). */
  function confirmDialog({ title = "Are you sure?", body = null, confirmLabel = "Confirm", cancelLabel = "Cancel", danger = false, onConfirm = null } = {}) {
    return new Promise((resolve) => {
      let answer = false;
      modal({
        title, body, onClose: () => resolve(answer),
        actions: [
          { label: cancelLabel, autofocus: !!danger, onClick: () => { answer = false; } },
          { label: confirmLabel, primary: !danger, danger: !!danger, autofocus: !danger,
            onClick: async () => { answer = true; if (typeof onConfirm === "function") await onConfirm(); } },
        ],
      });
    });
  }

  /** Changement de page : ferme le menu et toutes les boîtes ouvertes (comme Échap, la dernière d'abord). */
  function closeAll() {
    closeMenu();
    for (const m of stack.slice().reverse()) m.close("api");
  }

  document.addEventListener("contextmenu", onContextMenu);
  CQ.ui = { menu, closeMenu, closeAll, modal, confirm: confirmDialog, copy, contextMenu: { register }, frame, standalone, placeMenu, mergeItems, decideMenu };
})();

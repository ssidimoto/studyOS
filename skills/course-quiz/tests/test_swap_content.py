"""Changement de page sans rechargement (app.js : go, route, commit) : clics interceptés, brouillon écrit en quittant un
quiz, page dépassée ignorée, envoi terminé après un départ, Précédent / Suivant, défilement, fenêtres refermées.

app.js, ui.js et cheatsheet.js tournent dans node (vm) avec un DOM minimal, un historique simulé et des réponses du serveur
que chaque scénario libère quand il veut (`hold`)."""
import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ASSETS = HERE.parent / "assets"
NODE = shutil.which("node")
FIXTURE = HERE / "fixture-quiz.json"
sys.path.insert(0, str(HERE.parent / "scripts"))

import quizlib as ql  # noqa: E402


def graded():
    """Tentatives vides corrigées par le vrai correcteur, par partie : le faux serveur les rend après un envoi."""
    quiz = json.loads(FIXTURE.read_text(encoding="utf-8"))
    return {k: ql.new_attempt(quiz, FIXTURE, {}, parts=[k]) for k in ("core", "deep")}


HARNESS = r"""
const assert = require("assert"), fs = require("fs"), vm = require("vm");
const [assets, fixture] = process.argv.slice(1);
const GRADED = JSON.parse(process.env.GRADED);
const QUIZ = JSON.parse(fs.readFileSync(fixture, "utf8"));
const tickP = () => new Promise((r) => setImmediate(r));
const settle = async () => { for (let i = 0; i < 12; i++) await tickP(); };
const errors = [];

// ---- DOM minimal
class Node {}
class Txt extends Node { constructor(t) { super(); this.text = String(t); this.parentElement = null; } remove() { El.prototype.remove.call(this); } get textContent() { return this.text; } }
const cls = (e) => (e.attrs.class || "").split(/\s+/).filter(Boolean);
const simple = (e, sel) => {
  if (sel === ":hover") return false;
  let s = sel.replace(/:not\([^)]*\)|:scope|:focus|:checked/g, "");
  const m = /^([a-z0-9]*)((?:[.#][\w-]+|\[[^\]]+\])*)$/i.exec(s.trim());
  if (!m) throw new Error("sélecteur non géré : " + sel);
  if (m[1] && e.tag !== m[1]) return false;
  return (m[2].match(/[.#][\w-]+|\[[^\]]+\]/g) || []).every((p) => {
    if (p[0] === ".") return cls(e).includes(p.slice(1));
    if (p[0] === "#") return e.attrs.id === p.slice(1);
    const a = /^\[([\w-]+)(?:="?([^"\]]*)"?)?\]$/.exec(p);
    return a[2] === undefined ? a[1] in e.attrs : e.attrs[a[1]] === a[2];
  });
};
const match = (e, sel) => sel.split(",").some((one) => {
  const steps = one.replace(/>/g, " ").trim().split(/\s+/);
  if (!simple(e, steps.pop())) return false;
  let n = e.parentElement;
  while (steps.length) { const want = steps.pop(); while (n && !simple(n, want)) n = n.parentElement; if (!n) return false; n = n.parentElement; }
  return true;
});
class El extends Node {
  constructor(tag) { super(); Object.assign(this, { tag, attrs: {}, kids: [], parentElement: null, l: {}, style: { setProperty() {} }, hidden: false, value: "", dataset: {} }); }
  set className(v) { this.attrs.class = v; } get className() { return this.attrs.class || ""; }
  set id(v) { this.attrs.id = v; } get id() { return this.attrs.id || ""; }
  set innerHTML(v) { this.kids = []; if (v) this.append(new Txt(String(v).replace(/<[^>]*>/g, ""))); }
  get classList() { const e = this, set = (a) => { e.attrs.class = [...new Set(a)].join(" "); };
    return { contains: (c) => cls(e).includes(c), add: (...c) => set([...cls(e), ...c]), remove: (...c) => set(cls(e).filter((x) => !c.includes(x))),
      toggle: (c, on) => { if (on ?? !cls(e).includes(c)) set([...cls(e), c]); else set(cls(e).filter((x) => x !== c)); } }; }
  get children() { return this.kids.filter((k) => k instanceof El); }
  get childNodes() { return this.kids; }
  get lastElementChild() { return this.children.at(-1) || null; }
  get isConnected() { for (let n = this; n; n = n.parentElement) if (n === doc.body) return true; return false; }
  get textContent() { return this.kids.map((k) => k.textContent).join(""); }
  set textContent(v) { this.replaceChildren(String(v)); }
  setAttribute(k, v) { this.attrs[k] = String(v); if (k === "hidden") this.hidden = true; }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  hasAttribute(k) { return k in this.attrs; }
  removeAttribute(k) { delete this.attrs[k]; if (k === "hidden") this.hidden = false; }
  remove() { if (this.parentElement) { this.parentElement.kids = this.parentElement.kids.filter((k) => k !== this); this.parentElement = null; } }
  append(...ns) { for (let n of ns) { if (!(n instanceof Node)) n = new Txt(n); if (n.remove) n.remove(); n.parentElement = this; this.kids.push(n); } }
  insertBefore(n, ref) { win.moves = (win.moves || 0) + 1; n.remove(); n.parentElement = this; this.kids.splice(ref ? this.kids.indexOf(ref) : this.kids.length, 0, n); }
  prepend(...ns) { const old = this.kids; this.kids = []; this.append(...ns); this.kids.push(...old); }
  replaceChildren(...ns) { this.kids.forEach((k) => { k.parentElement = null; }); this.kids = []; this.append(...ns); }
  replaceWith(n) { const p = this.parentElement; if (!p) return; n.parentElement = p; p.kids[p.kids.indexOf(this)] = n; this.parentElement = null; }
  all() { return this.children.flatMap((c) => [c, ...c.all()]); }
  querySelectorAll(sel) { return this.all().filter((e) => match(e, sel)); }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  matches(sel) { return match(this, sel); }
  closest(sel) { for (let n = this; n; n = n.parentElement) if (match(n, sel)) return n; return null; }
  contains(n) { for (let x = n; x; x = x.parentElement) if (x === this) return true; return false; }
  addEventListener(t, f) { (this.l[t] ||= []).push(f); }
  removeEventListener(t, f) { this.l[t] = (this.l[t] || []).filter((x) => x !== f); }
  focus() { doc.activeElement = this; }
  scrollIntoView() { win.jumped = this.id; }
  getBoundingClientRect() { return { top: 0, bottom: 0, left: 0, width: 0, height: 0 }; }
  getClientRects() { return []; }
}
const hub = () => { const l = {}; return { l, addEventListener: (t, f) => { (l[t] ||= []).push(f); }, removeEventListener: (t, f) => { l[t] = (l[t] || []).filter((x) => x !== f); },
  fire: (t, e = {}) => { for (const f of (l[t] || []).slice()) f(e); } }; };
const docHub = hub(), winHub = hub();
const doc = { title: "", activeElement: null, visibilityState: "visible", ...docHub, body: new El("body"), createElement: (t) => new El(t), createTextNode: (t) => new Txt(t),
  getElementById: (id) => doc.body.all().find((e) => e.attrs.id === id) || null, querySelector: (s) => doc.body.querySelector(s), querySelectorAll: (s) => doc.body.querySelectorAll(s) };
for (const [tag, id] of [["nav", "side"], ["main", "app"], ["div", "toast"], ["aside", "drawer"]]) { const n = new El(tag); n.id = id; doc.body.append(n); }
const app = doc.getElementById("app"), side = doc.getElementById("side"), toastEl = doc.getElementById("toast");

// ---- adresse et historique
const ORIGIN = "http://127.0.0.1:1";
const entries = [{ url: ORIGIN + (process.env.START || "/"), state: null }];
let at = 0;
const loc = { reload() { loc.reloads++; }, reloads: 0, origin: ORIGIN, get href() { return entries[at].url; }, set href(v) { throw new Error("rechargement : " + v); },
  replace(v) { throw new Error("rechargement : " + v); },
  get pathname() { return new URL(entries[at].url).pathname; }, get search() { return new URL(entries[at].url).search; }, get hash() { return new URL(entries[at].url).hash; } };
const history = { scrollRestoration: "auto", get state() { return entries[at].state; },
  pushState(s, _t, u) { entries.splice(at + 1); entries.push({ url: new URL(u, entries[at].url).href, state: s }); at++; },
  replaceState(s, _t, u) { entries[at] = { url: new URL(u, entries[at].url).href, state: s }; } };
const travel = (n) => { at += n; winHub.fire("popstate", { state: entries[at].state }); };
const mem = (o = {}) => new Proxy(o, { get: (t, k) => ({ getItem: (x) => (x in t ? t[x] : null), setItem: (x, v) => { t[x] = String(v); }, removeItem: (x) => { delete t[x]; } }[k] || t[k]) });
const localStorage = mem(), sessionStorage = mem();

// ---- serveur : `hold` retient les réponses dont l'adresse correspond
const db = { attempts: {}, last: {} };
const calls = [];
let held = [], hold = null;
const quizRow = (id, label) => ({ id, label, title: `Quiz ${label}`, questions: 7, max_points: 15, attempts: 0, parts: Object.fromEntries(["core", "deep"].map((k) => {
  const a = db.last[`${id}|${k}`]; return [k, a ? { status: "fait", last_attempt_id: a, last_percent: 50, minutes: 5 } : { status: "non_commence", minutes: 5 }]; })) });
const down = { on: false };
function reply(method, path, body) {
  if (down.on) return [500, { error: "down" }];
  if (path === "/api/stats") return [200, { semesters: [{ label: "Ma1", courses: [
    { slug: "c1", name: "Course one", quizzes: [quizRow("q1", "W01"), quizRow("q2", "W02")], themes: [{ id: "t1", label: "T1", questions: [] }, { id: "t2", label: "T2", questions: [] }] },
    { slug: "c2", name: "Course two", quizzes: [quizRow("q3", "W01")], themes: [] }] }] }];
  if (path === "/api/prefs") return [200, { archived: [] }];
  if (path === "/api/ping") return [200, {}];
  if (path === "/api/courses/c1/cheatsheet") return [200, { markdown: "## Sheet body", revision: 1, pending: 0 }];
  let m = /^\/api\/quizzes\/(\w+)$/.exec(path);
  if (m) return [200, { ...QUIZ, id: m[1], title: `Quiz ${m[1]}` }];
  m = /^\/api\/quizzes\/(\w+)\/attempts$/.exec(path);
  if (m) { const id = `${m[1]}@${Object.keys(db.attempts).length + 1}`; const part = body.parts[0];
    db.attempts[id] = { ...GRADED[part], attempt_id: id, quiz_id: m[1], answers: body.answers };
    db.last[`${m[1]}|${part}`] = id; return [200, { attempt_id: id }]; }
  m = /^\/api\/attempts\/(.+)$/.exec(path);
  if (m && db.attempts[decodeURIComponent(m[1])]) { const a = db.attempts[decodeURIComponent(m[1])]; return [200, { attempt: a, quiz: { ...QUIZ, id: a.quiz_id, title: `Quiz ${a.quiz_id}` }, autograde: null }]; }
  return [404, { error: "not found " + path }];
}
async function fetchFake(url, opts = {}) {
  const method = opts.method || "GET";
  calls.push(`${method} ${url}`);
  if (hold && hold.test(`${method} ${url}`)) await new Promise((r) => held.push({ url, go: r }));
  const [status, data] = reply(method, url, opts.body && JSON.parse(opts.body));
  return { ok: status < 400, status, json: async () => JSON.parse(JSON.stringify(data)) };
}
const release = async () => { const h = held; held = []; hold = null; h.forEach((x) => x.go()); await settle(); };

// ---- minuteries : à la main
let tid = 0; const timers = new Map(), intervals = new Map();
const runTimers = () => { const t = [...timers.values()]; timers.clear(); t.forEach((f) => f()); };
const win = { console: { error: (...a) => errors.push(a.map(String).join(" ")), log() {}, warn() {} }, document: doc, location: loc, history, localStorage, sessionStorage, navigator: {},
  setTimeout: (f) => { timers.set(++tid, f); return tid; }, clearTimeout: (i) => timers.delete(i), setInterval: (f) => { intervals.set(++tid, f); return tid; }, clearInterval: (i) => intervals.delete(i),
  requestAnimationFrame: (f) => { f(0); return 0; }, cancelAnimationFrame() {}, performance, URL, URLSearchParams, fetch: fetchFake, Node, Element: El, getComputedStyle: () => ({}),
  matchMedia: () => ({ matches: false, addEventListener() {} }), confirm: () => true, scrollY: 0, scrollTo(_x, y) { win.scrollY = y; }, innerHeight: 800, innerWidth: 1200, ...winHub };
win.window = win;
vm.createContext(win);
for (const f of ["vendor-markdown-it.js", "vendor-markdown-mark.js", "markdown.js", "app.js", "ui.js", "cheatsheet.js"]) vm.runInContext(fs.readFileSync(`${assets}/${f}`, "utf8"), win, { filename: f });
const CQ = win.CQ;
const pages = []; CQ.on("page", (p) => pages.push(p));

const click = (node, extra = {}) => {
  const path = []; for (let n = node; n; n = n.parentElement) path.push(n);       // chemin figé, comme le navigateur
  const e = { target: node, button: 0, defaultPrevented: false, preventDefault() { this.defaultPrevented = true; }, stopPropagation() {}, ...extra };
  for (const n of path) for (const f of (n.l.click || []).slice()) f(e);
  docHub.fire("click", e);
  return e;
};
const link = (root, href) => { const a = root.querySelectorAll("a").find((x) => x.getAttribute("href") === href); assert.ok(a, `lien ${href}`); return a; };
const h1 = () => app.querySelector("h1.t")?.textContent;
const boot = async () => { winHub.fire("DOMContentLoaded"); await settle(); };
const type = (text) => { const t = app.querySelector("textarea"); t.value = text; (t.l.input || []).forEach((f) => f({ target: t })); };
const draft = (id, k) => { const key = Object.keys(localStorage).find((x) => x.includes(`${id}:`) && x.endsWith(`:${k}`) && !x.includes("time")); return key ? localStorage[key] : null; };
const submit = () => app.querySelectorAll("button").find((b) => /^Submit/.test(b.textContent));
const done = () => { assert.deepStrictEqual(errors, []); };
(async () => {
__BODY__
done();
process.stdout.write("ok");
})().catch((e) => { console.error(e, errors); process.exit(1); });
"""


@unittest.skipUnless(NODE, "node absent")
class TestSwapContent(unittest.TestCase):
    def run_js(self, body, start="/"):
        res = subprocess.run([NODE, "-e", HARNESS.replace("__BODY__", body), str(ASSETS), str(FIXTURE)],
                             capture_output=True, text=True, timeout=60, env={**os.environ, "START": start, "GRADED": json.dumps(graded())})
        self.assertEqual((res.returncode, res.stdout), (0, "ok"), res.stderr)

    def test_page_link(self):
        self.run_js(r"""
const { pageLink } = require(`${assets}/app.js`);
const L = { origin: "http://h", href: "http://h/q/a/deep?x=1", pathname: "/q/a/deep", search: "?x=1" };
const A = (attrs) => ({ getAttribute: (k) => attrs[k] ?? null, hasAttribute: (k) => k in attrs });
const t = (attrs, e = {}) => pageLink({ button: 0, ...e }, A(attrs), L);
assert.strictEqual(t({ href: "/" }), "/");
assert.strictEqual(t({ href: "/c/x/themes/t#a" }), "/c/x/themes/t#a");
assert.strictEqual(t({ href: "/q/a/concept?from=%2Fc%2Fx#A1" }), "/q/a/concept?from=%2Fc%2Fx#A1");
assert.strictEqual(t({ href: "/a/q@1" }), "/a/q@1");
assert.strictEqual(t({ href: "/q/a/deep?x=1" }), "/q/a/deep?x=1");            // même page : relue
for (const href of ["#A1", "/q/a/deep?x=1#A1", "/api/x.pdf", "/assets/app.js", "/qa", "https://other/q/a", "mailto:x@y", "//other/c/x"]) assert.strictEqual(t({ href }), null, href);
assert.strictEqual(t({ href: "/", target: "_blank" }), null);
assert.strictEqual(t({ href: "/", download: "" }), null);
for (const e of [{ button: 1 }, { ctrlKey: true }, { metaKey: true }, { shiftKey: true }, { altKey: true }, { defaultPrevented: true }]) assert.strictEqual(t({ href: "/" }, e), null);
""")

    def test_click_swaps_without_reload_and_keeps_old_page_until_ready(self):
        self.run_js(r"""
await boot();
const home = h1();
hold = /quizzes\/q1/;
const e = click(link(side, "/q/q1/concept"));
assert.ok(e.defaultPrevented);
await settle();
assert.strictEqual(loc.pathname, "/q/q1/concept");
assert.strictEqual(h1(), home);                                   // pas de « Loading… » : l'accueil reste affiché
await release();
assert.strictEqual(h1(), "Quiz q1");
assert.strictEqual(entries.length, 2);
assert.strictEqual(doc.activeElement, app);
assert.deepStrictEqual(pages.map((p) => p.name), ["index", "take"]);
// clic sur le nom d'un cours : la barre latérale se redessine pendant le clic, le lien détaché marche quand même
click(link(side, "/c/c2")); await settle();
assert.strictEqual(h1(), "Course two");
// Ctrl-clic : au navigateur
assert.ok(!click(link(side, "/c/c1"), { ctrlKey: true }).defaultPrevented);
// carte de quiz
click(app.querySelector(".tk")); await settle();
assert.strictEqual(loc.pathname, "/q/q3/concept");
""")

    def test_outdated_page_is_ignored(self):
        self.run_js(r"""
await boot();
hold = /quizzes\/q1$/;
click(link(side, "/q/q1/concept")); await settle();
click(link(side, "/q/q2/concept")); await settle();
assert.strictEqual(h1(), "Quiz q2");
await release();
assert.strictEqual(h1(), "Quiz q2");
assert.strictEqual(loc.pathname, "/q/q2/concept");
assert.strictEqual(pages.length, 2);
assert.strictEqual(intervals.size, 1);                            // un seul chrono
// Précédent vers la page affichée pendant qu'une autre se charge : on y reste
hold = /quizzes\/q3$/;
click(link(side, "/q/q3/concept")); await settle();
travel(-1); await settle(); await release();
assert.strictEqual(h1(), "Quiz q2");
assert.strictEqual(loc.pathname, "/q/q2/concept");
""")

    def test_draft_saved_on_leave_and_while_waiting(self):
        self.run_js(r"""
await boot();
type("first");                                                    // moins de 250 ms : rien n'est encore écrit
assert.strictEqual(draft("q1", "core"), null);
hold = /quizzes\/q2/;
click(link(side, "/q/q2/concept")); await settle();
type("typed while the next page loads");
await release();
assert.strictEqual(h1(), "Quiz q2");
assert.match(draft("q1", "core"), /typed while the next page loads/);
runTimers();
travel(-1); await settle();
assert.strictEqual(app.querySelector("textarea").value, "typed while the next page loads");
assert.strictEqual(intervals.size, 1);
assert.strictEqual((winHub.l.storage || []).length, 1);           // les écouteurs de l'ancien formulaire sont retirés
""", "/q/q1/concept")

    def test_submit_to_same_address_shows_results(self):
        self.run_js(r"""
await boot();
type("answer");
click(submit()); await settle();                                  // questions sans réponse : arme le bouton
click(submit()); await settle();
assert.ok(app.querySelector(".page.attempt"), "résultats affichés : " + app.textContent.slice(0, 200));
assert.strictEqual(entries.length, 1);
runTimers();
assert.strictEqual(draft("q1", "core"), null);
assert.strictEqual(intervals.size, 0);
""", "/q/q1/concept")

    def test_leaving_during_submit(self):
        self.run_js(r"""
await boot();
type("sent answer");
hold = /POST/;
click(app.querySelectorAll("button").find((b) => /^Submit/.test(b.textContent)));
click(app.querySelectorAll("button").find((b) => /^Submit/.test(b.textContent))); await settle();
assert.strictEqual(held.length, 1);
click(link(side, "/q/q2/concept")); await settle();
type("other quiz");
await release();
assert.strictEqual(h1(), "Quiz q2");                              // pas ramené au quiz envoyé
assert.strictEqual(loc.pathname, "/q/q2/concept");
assert.strictEqual(intervals.size, 1);                            // le chrono de l'autre quiz tourne toujours
assert.match(toastEl.textContent, /submitted/);
assert.strictEqual(typeof win.onpagehide, "function");            // l'autre quiz s'enregistre toujours à la fermeture de l'onglet
assert.strictEqual(draft("q1", "core"), null);
runTimers();
assert.match(draft("q2", "core"), /other quiz/);
assert.strictEqual(draft("q1", "core"), null);
// la même partie rouverte pendant l'envoi : ses résultats remplacent le formulaire, le brouillon ne revient pas
click(link(side, "/q/q3/concept")); await settle();
type("x");
click(submit()); hold = /POST/; click(submit()); await settle();
click(link(side, "/c/c1")); await settle();
click(link(side, "/q/q3/concept")); await settle();
type("rewritten");
await release(); runTimers(); await settle();
assert.ok(app.querySelector(".page.attempt"));
assert.strictEqual(draft("q3", "core"), null);
""", "/q/q1/concept")

    def test_submit_while_another_quiz_is_loading(self):
        self.run_js(r"""
await boot();
type("sent answer");
hold = /quizzes\/q2$|POST/;
click(submit());
click(link(side, "/q/q2/concept")); await settle();               // q2 se charge, q1 est encore à l'écran
click(submit()); await settle();
assert.strictEqual(held.length, 2);
const post = held.find((x) => /attempts/.test(x.url));
held.find((x) => x !== post).go(); await settle();
assert.strictEqual(h1(), "Quiz q2");
type("second quiz");
hold = null; post.go(); await settle();
assert.strictEqual(h1(), "Quiz q2");
assert.strictEqual(loc.pathname, "/q/q2/concept");
assert.strictEqual(intervals.size, 1);
click(link(side, "/c/c1")); await settle();
assert.match(draft("q2", "core"), /second quiz/);
assert.strictEqual(draft("q1", "core"), null);
""", "/q/q1/concept")

    def test_hash_of_the_next_page_does_not_scroll_the_old_one(self):
        self.run_js(r"""
await boot();
click(link(side, "/q/q2/concept")); await settle();
hold = /quizzes\/q1$/;
win.jumped = null;
travel(-1); winHub.fire("hashchange"); await settle();
assert.strictEqual(win.jumped, null);
await release();
assert.strictEqual(h1(), "Quiz q1");
winHub.fire("hashchange");                                        // ancre de la page affichée : elle défile
assert.strictEqual(win.jumped, "A3");
""", "/q/q1/concept#A3")

    def test_course_menu_keeps_its_nodes_so_the_animation_survives(self):
        self.run_js(r"""
await boot();
const block = (slug) => side.querySelector(`.crs[data-slug=${slug}]`);
const c1 = block("c1"), c2 = block("c2"), tw = c1.querySelector(".tw"), wrap = c1.querySelector(".qwrap");
const detached = []; for (const n of [c1, c2, tw, wrap]) { const r = n.remove; n.remove = function () { detached.push(this); r.call(this); }; }
assert.ok(!c1.classList.contains("open"));
click(tw);
assert.ok(c1.classList.contains("open"));
assert.strictEqual(tw.getAttribute("aria-expanded"), "true");
assert.strictEqual(wrap.querySelectorAll(".qitem").length, 2);
click(tw); assert.ok(!c1.classList.contains("open"));
click(tw); assert.ok(c1.classList.contains("open"));              // la flèche gardée relit l'état du moment
// nom d'un autre cours : il s'ouvre, c1 se replie, puis la page arrive et redessine le menu
click(link(c2, "/c/c2")); await settle();
assert.ok(c2.classList.contains("open") && c2.classList.contains("on") && !c1.classList.contains("open"));
assert.strictEqual(block("c1"), c1); assert.strictEqual(block("c2"), c2);
assert.strictEqual(c1.querySelector(".tw"), tw); assert.strictEqual(c1.querySelector(".qwrap"), wrap);
assert.deepStrictEqual(detached, []);
assert.strictEqual(c1.querySelectorAll(".nm").length, 1);
// archivé : le bloc part
vm.runInContext("NAV.archived.add('c1'); renderSide()", win);
assert.strictEqual(block("c1"), null);
vm.runInContext("NAV.archived.clear(); renderSide()", win);
assert.deepStrictEqual(side.querySelectorAll(".crs").map((n) => n.getAttribute("data-slug")), ["c1", "c2"]);
""")

    def test_failed_submit_after_leaving_keeps_draft(self):
        self.run_js(r"""
await boot();
type("precious");
click(submit()); hold = /POST/; click(submit()); await settle();
click(link(side, "/c/c1")); await settle();
down.on = true; await release(); down.on = false;
assert.match(toastEl.textContent, /draft is kept/);
assert.match(draft("q1", "core"), /precious/);
assert.strictEqual(h1(), "Course one");
""", "/q/q1/concept")

    def test_back_restores_scroll_and_hash_does_not_redraw(self):
        self.run_js(r"""
await boot();
win.scrollY = 420;
click(link(side, "/c/c1")); await settle();
assert.strictEqual(win.scrollY, 0);
win.scrollY = 90;
travel(-1); await settle();
assert.strictEqual(win.scrollY, 420);
travel(1); await settle();
assert.strictEqual(win.scrollY, 90);
// ancre suivie par le navigateur : popstate sans changement de page
const page = app.children[0], n = pages.length;
entries.push({ url: loc.href + "#x", state: null }); at++; winHub.fire("popstate", {});
await settle();
assert.strictEqual(app.children[0], page);
travel(-1); await settle();
assert.strictEqual(app.children[0], page);
assert.strictEqual(pages.length, n);
// thématique choisie sur place, puis Précédent depuis une autre page
click(link(app, "/c/c1/themes")); await settle();
click(link(app, "/c/c1/themes/t2")); await settle();
assert.strictEqual(loc.pathname, "/c/c1/themes/t2");
click(link(side, "/")); await settle();
travel(-1); await settle();
assert.strictEqual(app.querySelector(".th.sel .tn").textContent, "T2");
// rechargement (F5) : la position est relue
win.scrollY = 33; winHub.fire("pagehide");
assert.ok(Object.values(JSON.parse(sessionStorage.getItem("course-quiz:scroll"))).includes(33));
""")

    def test_redirect_and_anchor(self):
        self.run_js(r"""
await boot();
assert.strictEqual(loc.pathname, "/q/q1/concept");
assert.strictEqual(entries.length, 1);
CQ.nav.go("/q/q2/concept#A4"); await settle();
assert.strictEqual(win.jumped, "A4");
""", "/q/q1")

    def test_old_cheatsheet_address_lands_on_the_course_page(self):
        """La page de la feuille n'existe plus : /c/<slug>/cheatsheet remplace l'adresse par celle du cours (notes.js, absent ici, ouvre
        ensuite la fenêtre des notes sur la feuille ; sans lui, le repli d'app.js suffit). Pas d'entrée d'historique en plus."""
        self.run_js(r"""
await boot();
const before = entries.length;
CQ.nav.go("/c/c1/cheatsheet"); await settle();
assert.strictEqual(new URL(loc.href).pathname, "/c/c1");
assert.strictEqual(h1(), "Course one");
assert.strictEqual(app.querySelector(".cs-page"), null);
assert.strictEqual(entries.length, before + 1);                     // une seule entrée pour la navigation, la redirection la remplace
assert.ok(entries[entries.length - 1].url.endsWith("/c/c1"));
""", "/c/c1")

    def test_overlays_close_and_server_errors(self):
        self.run_js(r"""
await boot();
let why = null;
CQ.ui.modal({ title: "Slides", body: "x", onClose: (r) => { why = r; } });
assert.ok(doc.body.querySelector(".cq-overlay"));
CQ.nav.go("/c/c1"); await settle();
assert.strictEqual(why, "api");
assert.strictEqual(doc.body.querySelector(".cq-overlay"), null);
// serveur muet : la page demandée affiche l'erreur, la barre latérale reste
down.on = true;
click(link(side, "/q/q1/concept")); await settle();
assert.match(app.textContent, /Error: down/);
assert.ok(side.children.length > 2);
down.on = false;
click(link(side, "/c/c1")); await settle();
assert.strictEqual(h1(), "Course one");
""")

    def test_delete_does_not_resurrect_draft(self):
        self.run_js(r"""
await boot();
type("about to be deleted");
vm.runInContext("takeState.discard(); forgetQuizLocal('q1')", win);
type("late key");
CQ.nav.go("/c/c1"); await settle(); runTimers();
assert.strictEqual(draft("q1", "core"), null);
""", "/q/q1/concept")


if __name__ == "__main__":
    unittest.main()

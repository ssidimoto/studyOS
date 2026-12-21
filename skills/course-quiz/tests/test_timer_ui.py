"""Interface du temps actif et de la suppression de quiz (app.js) : accumulateur de temps actif et aides pures sous node,
contrôles de texte sur le câblage (le comportement réel est vérifié dans le navigateur) :
python3 -m unittest discover <skill>/tests -p 'test_timer_ui.py'
"""
import re
import shutil
import subprocess
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
APP_JS = HERE.parent / "assets" / "app.js"
NODE = shutil.which("node")


# --------------------------------------------------------------------------- accumulateur (node)

CLOCK_NODE = r"""
const assert = require("assert");
const app = require(process.argv[1]);
const { createActiveClock, storageRemoved, attemptTimeSeconds, totalTimeSeconds, timeKey, minutes, spentLabel, SPENT_MIN_S, TICK_CAP_MS } = app;

// horloge et stockage factices
function rig(stored, opts = {}) {
  const env = { t: 1_000_000, store: stored, saves: [] };
  const clock = createActiveClock({ now: () => env.t, load: () => env.store, save: (ms) => { env.store = ms; env.saves.push(ms); }, ...opts });
  return { env, clock };
}

assert.strictEqual(TICK_CAP_MS, 120000);
assert.strictEqual(timeKey("ma1-x-w01", "core"), "course-quiz:time:ma1-x-w01:core");

// ---- accumulation : 1 s par tick, rien tant que le chrono n'est pas lancé
{
  const { env, clock } = rig(undefined);
  env.t += 5000; clock.tick();
  assert.strictEqual(clock.ms(), 0);                         // pas lancé : rien
  clock.start();
  for (let i = 0; i < 90; i++) { env.t += 1000; clock.tick(); }
  assert.strictEqual(clock.ms(), 90000);
  assert.strictEqual(clock.seconds(), 90);
  env.t += 400; clock.tick();
  assert.strictEqual(clock.seconds(), 90);                   // 90,4 s arrondi à 90
  env.t += 200; clock.tick();
  assert.strictEqual(clock.seconds(), 91);                   // 90,6 s → 91
}

// ---- plafond d'un pas : la mise en veille (1 h) ne compte que 120 s
{
  const { env, clock } = rig(undefined);
  clock.start();
  env.t += 3_600_000; clock.tick();
  assert.strictEqual(clock.ms(), 120000);
  env.t += 119_999; clock.tick();
  assert.strictEqual(clock.ms(), 120000 + 119999);
  env.t += 120_000; clock.tick();                            // exactement le plafond
  assert.strictEqual(clock.ms(), 120000 + 119999 + 120000);
  env.t += 5_000_000; clock.flush();                         // flush = tick + écriture : même plafond
  assert.strictEqual(clock.ms(), 120000 + 119999 + 240000);
}
{ // un onglet masqué dont le minuteur est ralenti à 1 tick/minute ne perd rien (60 s < plafond)
  const { env, clock } = rig(undefined);
  clock.start();
  for (let i = 0; i < 10; i++) { env.t += 60_000; clock.tick(); }
  assert.strictEqual(clock.ms(), 600000);
}

// ---- horloge reculée : jamais de temps négatif, le compte repart de là
{
  const { env, clock } = rig(undefined);
  clock.start();
  env.t += 10_000; clock.tick();
  env.t -= 50_000; clock.tick();
  assert.strictEqual(clock.ms(), 10000);
  env.t += 3_000; clock.tick();
  assert.strictEqual(clock.ms(), 13000);
}

// ---- reprise : repart de la valeur stockée ; valeurs absurdes = 0
{
  const { env, clock } = rig(95_000);
  assert.strictEqual(clock.ms(), 95000);
  clock.start();
  env.t += 5000; clock.tick();
  assert.strictEqual(clock.seconds(), 100);
}
for (const bad of [undefined, null, NaN, -5, 0, "12", {}, [], Infinity, true]) {
  const { clock } = rig(bad);
  assert.strictEqual(clock.ms(), 0, String(bad));
}

// ---- écriture : toutes les 5 s au plus, seulement si la valeur a changé, plus rien après discard
{
  const { env, clock } = rig(undefined);
  clock.start();
  for (let i = 0; i < 4; i++) { env.t += 1000; clock.tick(); }
  assert.deepStrictEqual(env.saves, []);                     // moins de 5 s : rien d'écrit
  env.t += 1000; clock.tick();
  assert.deepStrictEqual(env.saves, [5000]);
  for (let i = 0; i < 5; i++) { env.t += 1000; clock.tick(); }
  assert.deepStrictEqual(env.saves, [5000, 10000]);
  env.t += 1000; clock.flush();                              // flush : écrit tout de suite
  assert.deepStrictEqual(env.saves, [5000, 10000, 11000]);
  clock.flush();                                             // rien n'a changé : pas de nouvelle écriture
  assert.deepStrictEqual(env.saves, [5000, 10000, 11000]);
  assert.strictEqual(env.store, 11000);
}
{ // « ouvrir sans rien faire » n'écrit rien tant qu'aucune milliseconde n'a été comptée
  const { env, clock } = rig(undefined);
  clock.start(); clock.flush(); clock.stop();
  assert.deepStrictEqual(env.saves, []);
}

// ---- stop / start : le temps hors page n'est jamais compté ; stop écrit la dernière valeur
{
  const { env, clock } = rig(undefined);
  clock.start();
  env.t += 20_000; clock.tick();
  clock.stop();
  assert.deepStrictEqual(env.saves, [20000]);
  env.t += 15_000; clock.tick();                             // page partie : rien ne compte
  assert.strictEqual(clock.ms(), 20000);
  clock.start();                                             // retour (cache avant/arrière) : repart de maintenant
  env.t += 4000; clock.tick();
  assert.strictEqual(clock.ms(), 24000);
  clock.start(); clock.start();                              // start répété : sans effet
  env.t += 1000; clock.tick();
  assert.strictEqual(clock.ms(), 25000);
}

// ---- retour sur la page : une nouvelle horloge reprend la valeur écrite à la sortie
{
  const first = rig(undefined);
  first.clock.start();
  first.env.t += 33_000; first.clock.tick();
  first.clock.stop();
  const again = rig(first.env.store);
  again.clock.start();
  again.env.t += 7000; again.clock.tick();
  assert.strictEqual(again.clock.seconds(), 40);
}

// ---- discard (« Start over », envoi réussi, quiz supprimé) : arrêt définitif, plus aucune écriture
{
  const { env, clock } = rig(undefined);
  clock.start();
  env.t += 3000; clock.tick();
  clock.discard();
  env.t += 60_000; clock.tick(); clock.flush(); clock.stop(); clock.start();
  assert.deepStrictEqual(env.saves, []);
  assert.strictEqual(clock.ms(), 3000);
}

// ---- storageRemoved : un autre onglet a effacé la clé du chrono ou du brouillon (envoi, « Start over », quiz supprimé)
{
  const keys = ["course-quiz:time:q1:core", "course-quiz:draft:q1:2:core"];
  assert.strictEqual(storageRemoved({ key: keys[0], newValue: null }, keys), true);
  assert.strictEqual(storageRemoved({ key: keys[1], newValue: null }, keys), true);
  assert.strictEqual(storageRemoved({ key: null, newValue: null }, keys), true);             // localStorage.clear()
  assert.strictEqual(storageRemoved({ key: keys[0], newValue: '{"ms":5000}' }, keys), false);   // simple écriture de l'autre onglet
  assert.strictEqual(storageRemoved({ key: "course-quiz:time:q1:deep", newValue: null }, keys), false);   // autre partie
  assert.strictEqual(storageRemoved({ key: "course-quiz:time:q10:core", newValue: null }, keys), false);
  assert.strictEqual(storageRemoved(null, keys), false);
  assert.strictEqual(storageRemoved({}, keys), false);
}

// ---- attemptTimeSeconds : miroir de quizlib.attempt_time
assert.strictEqual(attemptTimeSeconds({ duration_s: 3240, duration_kind: "active" }), 3240);
assert.strictEqual(attemptTimeSeconds({ duration_s: 18000, duration_kind: "active" }), 18000);
assert.strictEqual(attemptTimeSeconds({ duration_s: 1e7, duration_kind: "active" }), 86400);
assert.strictEqual(attemptTimeSeconds({ duration_s: 10800 }), 10800);
assert.strictEqual(attemptTimeSeconds({ duration_s: 10801 }), null);
assert.strictEqual(attemptTimeSeconds({ duration_s: 937007 }), null);
assert.strictEqual(attemptTimeSeconds({ duration_s: 0 }), 0);
for (const bad of [null, undefined, {}, { duration_s: null }, { duration_s: "5" }, { duration_s: -1 }, { duration_s: NaN }, { duration_s: -1, duration_kind: "active" }]) {
  assert.strictEqual(attemptTimeSeconds(bad), null, JSON.stringify(bad));
}

// ---- total d'une carte : temps des tentatives envoyées + parties en cours ; rien si 0 ou inconnu
assert.strictEqual(totalTimeSeconds(3000, 240), 3240);
assert.strictEqual(totalTimeSeconds(undefined, 90), 90);
assert.strictEqual(totalTimeSeconds(null, null), 0);
assert.strictEqual(totalTimeSeconds("x", NaN), 0);
assert.strictEqual(totalTimeSeconds(-5, 0), 0);
assert.strictEqual(minutes(54 * 60), "54 min");                // « ⏱ 54 min total »
assert.strictEqual(minutes(5400), "1 h 30");
// sous la minute : « < 1 min » (avant : minutes() arrondissait au-dessus, « ⏱ 1 min total » s'affichait pour 3 s de formulaire ouvert)
assert.strictEqual(minutes(20), "< 1 min");
assert.strictEqual(minutes(0), "< 1 min");
assert.strictEqual(minutes(59), "< 1 min");
assert.strictEqual(minutes(60), "1 min");
assert.strictEqual(minutes(89), "1 min");
assert.strictEqual(minutes(90), "2 min");
// 59 min 30 s et plus : « 1 h 00 », jamais « 60 min » (l'arrondi se faisait avant le test d'une heure)
assert.strictEqual(minutes(3569), "59 min");
assert.strictEqual(minutes(3570), "1 h 00");
assert.strictEqual(minutes(3590), "1 h 00");
assert.strictEqual(minutes(3599), "1 h 00");
assert.strictEqual(minutes(3600), "1 h 00");
assert.strictEqual(minutes(3661), "1 h 01");
assert.strictEqual(spentLabel(3590), "⏱ 1 h 00 total");
assert.strictEqual(minutes(undefined), "—");
// libellé du billet : rien sous 15 s, « < 1 min » de 15 à 59 s, puis les minutes
assert.strictEqual(SPENT_MIN_S, 15);
assert.strictEqual(spentLabel(0), null);
assert.strictEqual(spentLabel(3), null);
assert.strictEqual(spentLabel(14.9), null);
assert.strictEqual(spentLabel(15), "⏱ < 1 min total");
assert.strictEqual(spentLabel(59), "⏱ < 1 min total");
assert.strictEqual(spentLabel(60), "⏱ 1 min total");
assert.strictEqual(spentLabel(54 * 60), "⏱ 54 min total");
assert.strictEqual(spentLabel(5400), "⏱ 1 h 30 total");
assert.strictEqual(spentLabel(NaN), null);
assert.strictEqual(spentLabel(null), null);

process.stdout.write("ok");
"""


PAGE_NODE = r"""
const assert = require("assert");
const { pageIsQuiz } = require(process.argv[1]);
// page d'un quiz (redirection après suppression)
assert.strictEqual(pageIsQuiz({ name: "take", ctx: { quiz_id: "q1", part: "core" } }, "q1"), true);
assert.strictEqual(pageIsQuiz({ name: "results", ctx: { attempt_id: "q1@20260101-000000" } }, "q1"), true);
assert.strictEqual(pageIsQuiz({ name: "results", ctx: { attempt_id: "q10@20260101-000000" } }, "q1"), false);
assert.strictEqual(pageIsQuiz({ name: "take", ctx: { quiz_id: "q2" } }, "q1"), false);
assert.strictEqual(pageIsQuiz({ name: "course", ctx: { slug: "q1" } }, "q1"), false);
assert.strictEqual(pageIsQuiz(null, "q1"), false);
process.stdout.write("ok");
"""


@unittest.skipUnless(NODE, "node absent")
class TestActiveClockNode(unittest.TestCase):
    def test_clock_and_helpers(self):
        res = subprocess.run([NODE, "-e", CLOCK_NODE, str(APP_JS)], capture_output=True, text=True, timeout=60)
        self.assertEqual((res.returncode, res.stdout), (0, "ok"), res.stderr)


@unittest.skipUnless(NODE, "node absent")
class TestQuizPageNode(unittest.TestCase):
    def test_page_is_quiz(self):
        res = subprocess.run([NODE, "-e", PAGE_NODE, str(APP_JS)], capture_output=True, text=True, timeout=60)
        self.assertEqual((res.returncode, res.stdout), (0, "ok"), res.stderr)


class TestActiveTimeWiring(unittest.TestCase):
    """Contrôles de texte sur app.js (le comportement réel est vérifié dans le navigateur)."""
    SRC = APP_JS.read_text(encoding="utf-8")

    def test_wiring(self):
        for needle in ("createActiveClock({ load:", 'window.addEventListener("storage", onStorage)',
                       'window.removeEventListener("storage", onStorage)', "if (!gone) store.set(key, draft)", "active_s: Math.min(clock.seconds(), ACTIVE_MAX_S)",
                       "store.del(tkey)", "takeState?.leave?.()", "spentLabel(spent)", "const SPENT_MIN_S = 15;",
                       "localTimeSeconds(q.id)", "attemptTimeSeconds(attempt)"):
            self.assertIn(needle, self.SRC)
        # le temps n'entre jamais dans le brouillon : draftStarted et hasDraft ne lisent que les clés de brouillon
        for pattern in (r"const draftStarted = [^\n]*", r"function hasDraft\(.*?\n}"):
            self.assertNotIn("TIME_PREFIX", re.search(pattern, self.SRC, re.S).group(0))
        # plus de chrono mur-à-mur dans le formulaire
        self.assertNotIn("Date.now() - new Date(draft.started_at)", self.SRC)


class TestTrashWiring(unittest.TestCase):
    """Contrôles de texte sur app.js (le comportement réel est vérifié dans le navigateur)."""
    SRC = APP_JS.read_text(encoding="utf-8")

    def test_wiring(self):
        for needle in ('api("DELETE", `/api/quizzes/', "CQ.ui.contextMenu.register(quizMenuItems)", "Move to trash",
                       "Delete quiz…", "CQ.ui.confirm({", "danger: true", "forgetQuizLocal(id)", "CQ.nav.reload()",
                       "It will be moved to quizzes/.trash/ and can be restored by moving the folder back.",
                       'target.closest(".tk[data-quiz-id], .qitem[data-quiz-id]")'):
            self.assertIn(needle, self.SRC)
        # un seul écouteur contextmenu global (ui.js) : app.js n'en ajoute pas
        self.assertNotIn('addEventListener("contextmenu"', self.SRC)

    def body(self):
        body = self.SRC[self.SRC.index("async function deleteQuiz("):]
        return body[:body.index("\n}\n")]

    def test_the_dialog_stays_open_until_the_delete_is_done(self):
        """Avant : la boîte se fermait au 1er clic de « Move to trash » ; le 2e clic d'un double clic tombait sur la carte du quiz
        placée dessous (ouverture du quiz au lieu de rien). Le DELETE part maintenant de onConfirm, boîte ouverte, boutons inactifs."""
        ui = (APP_JS.parent / "ui.js").read_text(encoding="utf-8")
        self.assertIn("onConfirm = null", ui)
        self.assertIn("await onConfirm()", ui)
        body = self.body()
        self.assertIn("onConfirm: () => { request = api(\"DELETE\"", body)
        self.assertNotIn("const sure = await CQ.ui.confirm({", body.split("onConfirm")[1])      # un seul appel, l'action dedans
        self.assertIn("const failure = await request;", body)

    def test_a_404_refreshes_the_stale_card_and_the_unsent_note_looks_at_drafts_only(self):
        body = self.body()
        self.assertIn("failure.status === 404", body)
        self.assertIn("await CQ.nav.reload()", body)
        self.assertIn("PARTS.some((k) => hasDraft(id, k))", body)         # pas la clé de temps : ouvrir un quiz sans répondre n'est pas un brouillon
        self.assertNotIn("TIME_PREFIX", body)
        self.assertIn("Object.assign(new Error(", self.SRC)                # api() garde le statut HTTP sur l'erreur

    def test_the_link_menu_keeps_the_browsers_link_entries(self):
        items = self.SRC[self.SRC.index("function quizMenuItems("):]
        items = items[:items.index("\n}\n")]
        for needle in ('"Open in a new tab"', '"Copy link address"', 'target.closest("a[href]")', "CQ.ui.copy(url)"):
            self.assertIn(needle, items)

    def test_the_modal_body_wraps_long_unbreakable_titles(self):
        css = (APP_JS.parent / "ui.css").read_text(encoding="utf-8")
        self.assertRegex(css, r"\.cq-modal-b \{[^}]*overflow-wrap: anywhere")


if __name__ == "__main__":
    unittest.main()

"""Slides au niveau du cours (scripts/slides.py) : /api/courses/<slug>/slides, …/<deck>.pdf et …/<deck>/pages/<n>.png.

Mêmes décks et mêmes règles que les routes d'un quiz (tests/test_slides.py, qui doit passer sans changement), mais TOUS les decks
utilisables du manifest, sans passer par un quiz. Serveur sur un port éphémère, racine temporaire, jamais ~/Documents/EPFL.

    python3 -m unittest discover -s tests -p 'test_course_slides.py'
"""
import http.client
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
sys.path.insert(0, str(HERE))
import quizlib as ql  # noqa: E402
import serve  # noqa: E402
import slides as sl  # noqa: E402
import test_slides as ts  # noqa: E402  (module importé, pas ses classes : pas de double exécution)

QUIZ_ID = ts.QUIZ_ID
BASE = "/api/courses/ma1-test/slides"
REV = r"^[0-9a-f]{12}$"


class CourseSlidesCase(ts.SlidesServerCase):
    """Cours Ma1/Test : w01-intro (12 p., semaine 1), w02-industry (24 p., semaine 2, décalage 1), w03-ghost (PDF absent)."""

    MANIFEST = None

    def setUp(self):
        super().setUp()
        self.MANIFEST = json.loads((self.slides / "manifest.json").read_text(encoding="utf-8"))
        self.addCleanup(self.write_manifest, self.MANIFEST)

    def raw(self, path, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        c.request("GET", path, headers={"Host": f"127.0.0.1:{self.port}", **(headers or {})})   # chemin tel quel (pas de normalisation)
        r = c.getresponse()
        r.read()
        c.close()
        return r.status

    def move_slides_away(self):
        """Le dossier slides/ disparaît (remis en place à la fin du test)."""
        hidden = self.course / "quizzes" / "slides-away"
        self.slides.rename(hidden)
        self.addCleanup(hidden.rename, self.slides)


class TestCourseSlidesList(CourseSlidesCase):
    def test_every_usable_deck_in_manifest_order_with_rev(self):
        st, out, _ = self.get(BASE)
        self.assertEqual(st, 200)
        self.assertEqual([d["id"] for d in out["decks"]], ["w01-intro", "w02-industry"])          # w03-ghost : PDF absent, écarté
        self.assertTrue(out["available"])
        self.assertNotIn("reason", out)
        self.assertNotIn("detail", out)                                                           # pas de détail par question ici
        self.assertNotIn("questions", out)
        first, second = out["decks"]
        self.assertEqual({k: first[k] for k in first if k != "rev"},
                         {"id": "w01-intro", "title": "Lecture 1", "kind": "slides", "pages": 12, "weeks": [1], "page_offset": 0})
        self.assertEqual({k: second[k] for k in second if k != "rev"},
                         {"id": "w02-industry", "title": "Lecture 2", "kind": "slides", "pages": 24, "weeks": [2], "page_offset": 1})
        for deck, pdf in ((first, "W01-intro.pdf"), (second, "W02-industry.pdf")):
            self.assertRegex(deck["rev"], REV)
            self.assertEqual(deck["rev"], sl.deck_rev(self.slides / pdf))
        self.assertTrue(any("w03-ghost" in p for p in out["problems"]), out["problems"])        # signalé, sans faire échouer le reste

    def test_not_filtered_by_the_weeks_of_a_quiz_and_same_deck_view_as_the_quiz_route(self):
        """Le quiz W01 (semaine 1) ne voit que w01-intro ; la route du cours donne aussi le deck de la semaine 2, avec la même vue."""
        _, quiz_out, _ = self.get(f"/api/quizzes/{QUIZ_ID}/slides")
        _, course_out, _ = self.get(BASE)
        self.assertEqual([d["id"] for d in quiz_out["decks"]], ["w01-intro"])
        self.assertEqual([d["id"] for d in course_out["decks"]], ["w01-intro", "w02-industry"])
        self.assertEqual(course_out["decks"][0], quiz_out["decks"][0])

    def test_optional_fields_of_a_deck_are_kept(self):
        self.write_manifest({"version": 1, "decks": [
            {"id": "w05-reader", "file": "W02-industry.pdf", "title": "Reader", "kind": "reader", "weeks": [5, 6], "pages": 24,
             "page_prefix": "loss", "page_offset": 3, "headings": ["x"], "source": "somewhere", "sha256": "0" * 64},
            {"id": "w01-intro", "file": "W01-intro.pdf", "weeks": [1], "pages": 12, "page_offset": "x", "page_prefix": "9 bad"}]})
        _, out, _ = self.get(BASE)
        reader, plain = out["decks"]
        self.assertEqual({k: reader[k] for k in reader if k != "rev"},
                         {"id": "w05-reader", "title": "Reader", "kind": "reader", "pages": 24, "weeks": [5, 6], "page_offset": 3,
                          "page_prefix": "loss"})
        self.assertEqual((plain["title"], plain["kind"], plain["page_offset"]), ("w01-intro", "slides", 0))     # facultatifs invalides : défauts
        self.assertTrue(any("page_offset" in p for p in out["problems"]), out["problems"])
        self.assertNotIn("page_prefix", plain)

    def test_rev_follows_the_pdf(self):
        _, before, _ = self.get(BASE)
        pdf = self.slides / "W01-intro.pdf"
        original = pdf.read_bytes()
        self.addCleanup(pdf.write_bytes, original)
        pdf.write_bytes(original + b"\n% replaced")
        _, after, _ = self.get(BASE)
        self.assertNotEqual(before["decks"][0]["rev"], after["decks"][0]["rev"])
        self.assertEqual(before["decks"][1]["rev"], after["decks"][1]["rev"])

    def test_no_manifest(self):
        (self.slides / "manifest.json").unlink()
        self.addCleanup(self.write_manifest, self.MANIFEST)
        st, out, _ = self.get(BASE)
        self.assertEqual((st, out["available"], out["reason"], out["decks"]), (200, False, "no_manifest", []))
        self.assertTrue(out["message"])
        self.assertNotIn("problems", out)

    def test_no_slides_folder_at_all(self):
        self.move_slides_away()
        st, out, _ = self.get(BASE)
        self.assertEqual((st, out["available"], out["reason"], out["decks"]), (200, False, "no_manifest", []))

    def test_invalid_manifest(self):
        for text in ("{broken", "[]", '{"version": 2, "decks": []}', '{"decks": []}', "", "null", "[" * 100_000):
            (self.slides / "manifest.json").write_text(text, encoding="utf-8")
            st, out, _ = self.get(BASE)
            self.assertEqual((st, out["available"], out["reason"], out["decks"]), (200, False, "invalid_manifest", []), text[:20])
            self.assertTrue(out["message"])
            self.assertNotIn(str(self.tmp), json.dumps(out))                                      # aucun chemin du système

    def test_manifest_without_a_usable_deck(self):
        for decks in ([], [{"id": "w03-ghost", "file": "W03-ghost.pdf", "weeks": [3], "pages": 5}],
                      [{"id": "bad id", "file": "W01-intro.pdf", "weeks": [1], "pages": 12}]):
            self.write_manifest({"version": 1, "decks": decks})
            st, out, _ = self.get(BASE)
            self.assertEqual((st, out["available"], out["reason"], out["decks"]), (200, False, "no_deck", []), decks)
            self.assertTrue(out["message"])

    def test_unknown_course_and_other_methods(self):
        st, err, _ = self.get("/api/courses/nope/slides")
        self.assertEqual((st, err), (404, {"error": "course not found"}))
        self.assertEqual(self.get("/api/courses/nope/slides/w01-intro.pdf")[0], 404)
        self.assertEqual(self.get("/api/courses/nope/slides/w01-intro/pages/1.png")[0], 404)
        self.assertEqual(self.get("/api/courses/ma1-test/slidez")[0], 404)
        self.assertEqual(self.req("POST", BASE, headers={"Content-Type": "application/json"}, body=b"{}")[0], 404)       # lecture seule
        self.assertEqual(self.req("PUT", BASE, headers={"Content-Type": "application/json"}, body=b"{}")[0], 405)
        self.assertEqual(self.get(BASE, headers={"Host": "evil.example"})[0], 403)

    def test_slides_folder_symlinked_outside_the_root_is_no_manifest(self):
        outside = self.tmp / "outside-slides"
        shutil.rmtree(outside, ignore_errors=True)
        outside.mkdir()
        (outside / "W01-intro.pdf").write_bytes(self.pdf1)
        (outside / "manifest.json").write_text(json.dumps({"version": 1, "decks": [
            {"id": "w01-intro", "file": "W01-intro.pdf", "weeks": [1], "pages": 12}]}), encoding="utf-8")
        self.move_slides_away()
        try:
            self.slides.symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest("liens symboliques indisponibles")
        self.addCleanup(self.slides.unlink)
        st, out, _ = self.get(BASE)
        self.assertEqual((st, out["available"], out["reason"]), (200, False, "no_manifest"))
        self.assertEqual(self.get(f"{BASE}/w01-intro.pdf")[0], 404)
        self.assertEqual(self.get(f"/api/quizzes/{QUIZ_ID}/slides/w01-intro.pdf")[0], 404)       # la route d'un quiz : même règle

    def test_a_manifest_symlinked_outside_the_slides_folder_is_invalid(self):
        outside = self.tmp / "outside-manifest.json"
        outside.write_text(json.dumps({"version": 1, "decks": []}), encoding="utf-8")
        manifest = self.slides / "manifest.json"
        manifest.unlink()
        try:
            manifest.symlink_to(outside)
        except OSError:
            manifest.write_text("{}", encoding="utf-8")
            self.skipTest("liens symboliques indisponibles")
        self.addCleanup(manifest.unlink)
        self.addCleanup(self.write_manifest, self.MANIFEST)
        st, out, _ = self.get(BASE)
        self.assertEqual((st, out["available"], out["reason"]), (200, False, "invalid_manifest"))


class TestCourseSlidesCanonicalUrls(CourseSlidesCase):
    def test_canonical_urls_answer(self):
        for path in (BASE, f"{BASE}/w01-intro.pdf", f"{BASE}/w02-industry.pdf"):
            self.assertEqual(self.raw(path), 200, path)

    @unittest.skipUnless(ts.HAVE_PDFTOPPM, "pdftoppm (poppler-utils) absent : rendu des pages non testé")
    def test_canonical_page_urls_answer(self):
        for path in (f"{BASE}/w01-intro/pages/3.png", f"{BASE}/w01-intro/pages/3.png?dpi=80&v=abc"):
            self.assertEqual(self.raw(path), 200, path)

    def test_aliases_are_404(self):
        for path in (f"{BASE}/", f"{BASE}//w01-intro.pdf", f"{BASE}/w01-intro.pdf/", f"{BASE}/w01%2Dintro.pdf", f"{BASE}/w01-intro//pages/3.png",
                     f"{BASE}/w01-intro/pages/003.png", f"{BASE}/w01-intro/pages/03.png", f"{BASE}/w01-intro/pages/3.png/",
                     f"{BASE}/w01-intro/pages/%33.png", f"{BASE}/w01-intro/pages/0.png", f"{BASE}/w01-intro/pages/00001.png",
                     f"{BASE}/w01-intro/pages/-3.png", "/api/courses//ma1-test/slides", "/api/courses/ma1%2Dtest/slides",
                     "/api//courses/ma1-test/slides", f"{BASE}/w01-intro/pages", f"{BASE}/w01-intro/pages/3.jpg", f"{BASE}/w01-intro",
                     f"{BASE}/w01-intro/other/3.png", f"{BASE}/.pdf", f"{BASE}/w01-intro.PDF"):
            self.assertEqual(self.raw(path), 404, path)

    @unittest.skipUnless(ts.HAVE_PDFTOPPM, "pdftoppm (poppler-utils) absent : rendu des pages non testé")
    def test_one_cache_entry_per_page(self):
        croot = self.root / ".course-quiz" / "slides-cache"
        shutil.rmtree(croot, True)
        self.assertEqual(self.raw(f"{BASE}/w01-intro/pages/3.png"), 200)
        self.assertEqual(self.raw(f"{BASE}/w01-intro/pages/003.png"), 404)
        self.assertEqual(len(list(croot.glob("*/*.png"))), 1)


class TestCourseSlidesPdf(CourseSlidesCase):
    URL = f"{BASE}/w01-intro.pdf"

    def test_full_file_and_headers(self):
        st, body, r = self.get(self.URL, parse=False)
        self.assertEqual((st, body, r.getheader("Content-Type")), (200, self.pdf1, "application/pdf"))
        self.assertEqual(r.getheader("Accept-Ranges"), "bytes")
        self.assertIn("W01-intro.pdf", r.getheader("Content-Disposition"))
        self.assertTrue(r.getheader("Content-Disposition").startswith("inline"))
        self.assertEqual(r.getheader("Cache-Control"), "private, max-age=300")
        self.assertEqual(r.getheader("X-Content-Type-Options"), "nosniff")
        st, body2, _ = self.get(f"{BASE}/w02-industry.pdf", parse=False)                          # un deck que le quiz W01 ne voit pas
        self.assertEqual((st, body2), (200, self.pdf2))

    def test_same_bytes_as_the_quiz_route(self):
        self.assertEqual(self.get(self.URL, parse=False)[1], self.get(f"/api/quizzes/{QUIZ_ID}/slides/w01-intro.pdf", parse=False)[1])

    def test_ranges(self):
        size = len(self.pdf1)
        st, body, r = self.get(self.URL, headers={"Range": "bytes=0-7"}, parse=False)
        self.assertEqual((st, body, r.getheader("Content-Range")), (206, self.pdf1[:8], f"bytes 0-7/{size}"))
        st, body, r = self.get(self.URL, headers={"Range": "bytes=-5"}, parse=False)
        self.assertEqual((st, body, r.getheader("Content-Range")), (206, self.pdf1[-5:], f"bytes {size - 5}-{size - 1}/{size}"))
        st, body, r = self.get(self.URL, headers={"Range": f"bytes={size - 3}-"}, parse=False)
        self.assertEqual((st, body), (206, self.pdf1[-3:]))
        st, body, r = self.get(self.URL, headers={"Range": f"bytes={size}-"}, parse=False)
        self.assertEqual((st, body, r.getheader("Content-Range")), (416, b"", f"bytes */{size}"))
        st, body, _ = self.get(self.URL, headers={"Range": "bytes=0-1,5-6"}, parse=False)       # plusieurs plages : tout le fichier
        self.assertEqual((st, body), (200, self.pdf1))

    def test_unknown_and_hostile_decks(self):
        for deck in ("w99", "w03-ghost", "..", "%2e%2e", "w01-intro%2f..", "BAD%20ID", "w01-intro.txt", "-w01"):
            self.assertEqual(self.get(f"{BASE}/{deck}.pdf", parse=False)[0], 404, deck)
        st, err, _ = self.get(f"{BASE}/w99.pdf")
        self.assertEqual((st, err), (404, {"error": "deck not found"}))

    def test_a_pdf_that_became_unreadable_is_a_500_without_the_path(self):
        pdf = self.slides / "W01-intro.pdf"
        original = pdf.read_bytes()
        self.addCleanup(pdf.write_bytes, original)
        pdf.chmod(0)
        self.addCleanup(pdf.chmod, 0o644)
        try:
            with open(pdf, "rb"):
                self.skipTest("lecture permise malgré chmod 0 (root ?)")
        except OSError:
            pass
        st, err, _ = self.get(self.URL)
        self.assertEqual((st, err), (500, {"error": "could not read the PDF"}))


@unittest.skipUnless(ts.HAVE_PDFTOPPM, "pdftoppm (poppler-utils) absent : rendu des pages non testé")
class TestCourseSlidesPages(CourseSlidesCase):
    def page(self, n, deck="w01-intro", query="", headers=None):
        return self.get(f"{BASE}/{deck}/pages/{n}.png{query}", parse=False, headers=headers)

    def width(self, body):
        return int.from_bytes(body[16:20], "big")

    def test_png_and_cache_layout(self):
        st, body, r = self.page(3)
        self.assertEqual((st, r.getheader("Content-Type"), body[:8]), (200, "image/png", ts.PNG))
        self.assertEqual(r.getheader("Cache-Control"), "private, max-age=3600")
        self.assertEqual((self.root / ".course-quiz" / "slides-cache" / ts.sha(self.pdf1) / "3-110.png").read_bytes(), body)
        self.assertEqual(self.width(body), 1467)
        st, body2, _ = self.page(24, deck="w02-industry")                                         # deck hors des semaines du quiz
        self.assertEqual((st, body2[:8]), (200, ts.PNG))

    def test_same_cache_and_bytes_as_the_quiz_route(self):
        """Les deux familles de routes partagent le rendu : un seul pdftoppm pour la même page."""
        calls = []
        real = subprocess.run

        def spy(cmd, *a, **kw):
            calls.append(cmd)
            return real(cmd, *a, **kw)

        shutil.rmtree(self.root / ".course-quiz" / "slides-cache", ignore_errors=True)
        with mock.patch.object(sl.subprocess, "run", spy):
            _, via_quiz, _ = self.get(f"/api/quizzes/{QUIZ_ID}/slides/w01-intro/pages/7.png", parse=False)
            _, via_course, _ = self.page(7)
        self.assertEqual(via_quiz, via_course)
        self.assertEqual(len(calls), 1)

    def test_dpi_is_bounded(self):
        sizes = {dpi: self.width(self.page(1, query=f"?dpi={dpi}")[1]) for dpi in ("60", "110", "200", "20", "999")}
        self.assertEqual((sizes["20"], sizes["999"]), (sizes["60"], sizes["200"]))
        self.assertLess(sizes["60"], sizes["110"])
        self.assertLess(sizes["110"], sizes["200"])
        for bad in ("abc", "1e3", "-5", "10.5", "1%20"):
            self.assertEqual(self.page(1, query=f"?dpi={bad}")[0], 400, bad)
        self.assertEqual(self.page(1, query="?dpi=")[0], 200)

    def test_page_bounds_and_hostile_decks(self):
        self.assertEqual(self.page(12)[0], 200)
        for n in ("0", "13", "00013", "99999", "100000", "-1", "1.5", "abc", "1e2"):
            self.assertEqual(self.page(n)[0], 404, n)
        self.assertEqual(self.page(24, deck="w02-industry")[0], 200)
        self.assertEqual(self.page(25, deck="w02-industry")[0], 404)
        for deck in ("..", "%2e%2e", "w01-intro%2f..", "w99", "w03-ghost", "%2e%2e%2f%2e%2e"):
            self.assertEqual(self.page(1, deck=deck)[0], 404, deck)

    def test_cross_site_get_neither_reads_the_manifest_nor_renders_nor_fills_the_cache(self):
        cache = self.root / ".course-quiz" / "slides-cache"
        shutil.rmtree(cache, ignore_errors=True)
        own = f"http://127.0.0.1:{self.port}"
        with mock.patch.object(sl.subprocess, "run", side_effect=AssertionError("pdftoppm lancé pour une requête inter-site")), \
                mock.patch.object(sl, "load_manifest", side_effect=AssertionError("manifest lu pour une requête inter-site")):
            for headers in ({"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"}, {"Origin": "http://evil.example"},
                            {"Sec-Fetch-Site": "cross-site", "Origin": own}):
                for query in ("", "?dpi=200"):
                    for deck in ("w01-intro", "w99"):                                            # même un deck inconnu : 403 d'abord
                        st, body, _ = self.get(f"{BASE}/{deck}/pages/6.png{query}", headers=headers)
                        self.assertEqual((st, body), (403, {"error": "cross-site requests are not allowed here"}), (headers, query, deck))
        self.assertFalse(cache.exists(), "le cache a été rempli par une requête inter-site")
        for headers in ({}, {"Sec-Fetch-Site": "same-origin"}, {"Sec-Fetch-Site": "none"}, {"Origin": own}):
            shutil.rmtree(cache, ignore_errors=True)
            st, body, r = self.page(6, headers=headers)
            self.assertEqual((st, body[:8], r.getheader("Content-Type")), (200, ts.PNG, "image/png"), headers)

    def test_the_pdf_route_is_not_cross_site_filtered(self):
        """Comme pour un quiz : le lecteur PDF du navigateur recharge le document par ses propres requêtes."""
        self.assertEqual(self.get(f"{BASE}/w01-intro.pdf", headers={"Sec-Fetch-Site": "cross-site"}, parse=False)[0], 200)

    def test_render_failures_have_the_same_statuses_as_the_quiz_route(self):
        """pdftoppm absent : 503 ; délai dépassé : 504 ; sortie en échec : 500 ; jamais de chemin dans la réponse ni de cache."""
        cache = self.root / ".course-quiz" / "slides-cache"
        for error, status in ((FileNotFoundError("pdftoppm"), 503), (subprocess.TimeoutExpired("pdftoppm", 30), 504)):
            shutil.rmtree(cache, ignore_errors=True)
            with mock.patch.object(sl.subprocess, "run", side_effect=error):
                st, err, _ = self.get(f"{BASE}/w01-intro/pages/9.png")
            self.assertEqual(st, status, err)
            self.assertNotIn(str(self.tmp), json.dumps(err))
            self.assertFalse(list(cache.glob("*/*.png")))
        self.assertEqual(self.page(9)[0], 200)                                                    # l'erreur ne reste pas


class TestQuizRoutesUnchanged(CourseSlidesCase):
    """Les routes d'un quiz gardent leur comportement (tests/test_slides.py le vérifie en détail, sans changement)."""

    def test_quiz_list_pdf_and_page_still_answer_and_unknown_quiz_is_404(self):
        st, out, _ = self.get(f"/api/quizzes/{QUIZ_ID}/slides")
        self.assertEqual((st, out["available"], out["detail"], [d["id"] for d in out["decks"]]), (200, True, False, ["w01-intro"]))
        self.assertEqual(self.get(f"/api/quizzes/{QUIZ_ID}/slides/w01-intro.pdf", parse=False)[1], self.pdf1)
        st, err, _ = self.get("/api/quizzes/nope/slides")
        self.assertEqual((st, err), (404, {"error": "quiz not found"}))
        self.assertEqual(self.get("/api/quizzes/nope/slides/w01-intro.pdf")[0], 404)
        self.assertEqual(self.get(f"/api/quizzes/{QUIZ_ID}/slides/w02-industry.pdf", parse=False)[1], self.pdf2)    # tout deck du manifest se sert

    def test_a_course_slug_is_not_a_quiz_id_and_vice_versa(self):
        self.assertEqual(self.get("/api/quizzes/ma1-test/slides")[0], 404)
        self.assertEqual(self.get(f"/api/courses/{QUIZ_ID}/slides")[0], 404)


class TestMultiPatternRoutes(unittest.TestCase):
    """serve.API_MODULE_ROUTES : une valeur est UN motif (tuple de chaînes) ou PLUSIEURS (tuple de tuples)."""

    def test_the_real_registry(self):
        self.assertEqual(serve.API_MODULE_ROUTES["slides"], (("quizzes", "*", "slides"), ("courses", "*", "slides")))
        self.assertEqual(serve.route_patterns("slides"), [("quizzes", "*", "slides"), ("courses", "*", "slides")])
        self.assertEqual(serve.route_patterns("cheatsheet"), [("courses", "*", "cheatsheet")])
        self.assertEqual(serve.route_patterns("unknown"), [])
        for parts in (["quizzes", "q", "slides"], ["quizzes", "q", "slides", "d.pdf"], ["courses", "c", "slides"],
                      ["courses", "c", "slides", "d", "pages", "1.png"]):
            self.assertTrue(serve.route_claimed("slides", parts), parts)
        for parts in (["courses", "c"], ["courses", "c", "cheatsheet"], ["quizzes", "q"], ["quizzes", "q", "notes"], ["courses"], []):
            self.assertFalse(serve.route_claimed("slides", parts), parts)

    def test_matches_claims_both_families_but_only_for_get(self):
        for parts in (["quizzes", "x", "slides"], ["quizzes", "x", "slides", "d.pdf"], ["courses", "x", "slides"],
                      ["courses", "x", "slides", "d", "pages", "2.png"]):
            self.assertTrue(sl.matches("GET", parts), parts)
            self.assertFalse(sl.matches("POST", parts), parts)
        for parts in (["quizzes", "x"], ["courses", "x"], ["courses", "x", "cheatsheet"], ["courses", "x", "notes"], ["other", "x", "slides"], []):
            self.assertFalse(sl.matches("GET", parts), parts)

    def test_patterns_one_or_several(self):
        routes = {"one": ("a", "*", "b"), "two": (("a", "*", "b"), ("c", "d")), "none": (), "empty": ((),)}
        with mock.patch.object(serve, "API_MODULE_ROUTES", routes):
            self.assertTrue(serve.route_claimed("one", ["a", "x", "b", "more"]))
            self.assertFalse(serve.route_claimed("one", ["c", "d"]))
            self.assertTrue(serve.route_claimed("two", ["a", "x", "b"]))
            self.assertTrue(serve.route_claimed("two", ["c", "d", "e"]))
            self.assertFalse(serve.route_claimed("two", ["c"]))
            self.assertFalse(serve.route_claimed("two", ["a", "x"]))
            self.assertFalse(serve.route_claimed("none", ["a"]))
            self.assertFalse(serve.route_claimed("empty", ["a"]))                                 # un motif vide ne revendique pas tout


class TestBrokenSlidesModuleBothFamilies(CourseSlidesCase):
    def test_a_broken_slides_module_answers_500_on_both_route_families_and_spares_the_rest(self):
        mods = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, mods, True)
        (mods / "slides.py").write_text("import dependance_inexistante_xyz\n", encoding="utf-8")
        saved = sys.modules.pop("slides", None)

        def restore():
            sys.modules.pop("slides", None)
            if saved is not None:
                sys.modules["slides"] = saved
            serve.reset_api_modules()

        self.addCleanup(restore)
        with mock.patch.object(serve, "API_MODULE_DIR", mods), mock.patch.object(serve, "API_MODULES", ("slides",)):
            serve.reset_api_modules()
            for path in (f"/api/quizzes/{QUIZ_ID}/slides", f"/api/quizzes/{QUIZ_ID}/slides/w01-intro.pdf", BASE, f"{BASE}/w01-intro.pdf",
                         f"{BASE}/w01-intro/pages/1.png", "/api/courses/anything/slides"):
                st, err, _ = self.get(path)
                self.assertEqual(st, 500, path)
                self.assertIn("slides", err["error"])
                self.assertIn("dependance_inexistante_xyz", err["error"])
            for path in ("/api/ping", "/api/index", "/api/stats", "/api/prefs"):
                self.assertEqual(self.get(path)[0], 200, path)                                   # le reste du serveur répond
            self.assertEqual(self.get("/api/quizzes/nope")[0], 404)                              # route intégrée voisine : pas de 500
            self.assertEqual(self.get("/api/courses/ma1-test/other")[0], 404)                    # pas revendiquée : 404, pas 500
            self.assertEqual(self.get("/api/courses/ma1-test")[0], 404)
            self.assertIn("slides", self.get("/api/ping")[1]["broken_modules"])
            sys.modules.pop("slides", None)


if __name__ == "__main__":
    unittest.main()

"""Fondation du serveur : assets génériques, coquille /c/<slug>/cheatsheet, registre de modules d'API,
DELETE, send_bytes / Range.

    python3 -m unittest discover -s tests -p 'test_foundation_serve.py'
"""
import http.client
import json
import os
import shutil
import sys
import tempfile
import textwrap
import threading
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
import serve  # noqa: E402

JS = "text/javascript; charset=utf-8"
CSS = "text/css; charset=utf-8"

# Module d'API factice : enregistre ses appels, répond selon le chemin. Les attributs sont lus par le serveur.
FAKE_MODULE = textwrap.dedent('''
    CALLS = []

    def matches(method, parts):
        return parts[:1] == ["fake"] or parts == ["ping"] and method == "GET" and PING_OVERRIDE

    PING_OVERRIDE = False

    def handle(h, method, parts):
        CALLS.append((method, list(parts), h.query()))
        if parts == ["fake", "boom"]:
            raise RuntimeError("boom")
        if parts == ["fake", "silent"]:
            return
        if parts == ["fake", "bytes"]:
            return h.send_bytes(200, b"0123456789", "image/png", {"Cache-Control": "private, max-age=60"})
        if parts == ["fake", "ranged"]:
            return h.send_ranged(b"0123456789", "application/pdf")
        if parts == ["fake", "ranged-cache"]:
            return h.send_ranged(b"0123456789", "application/pdf", {"Cache-Control": "max-age=5"})
        body = None
        if method in ("POST", "PUT", "PATCH") and h.headers.get("Content-Length", "0") != "0":
            body = h.read_json()
            if body is None:
                return
        h.send(200, {"module": "fake", "method": method, "parts": parts, "body": body})
''')


def write_module(directory, name, source):
    Path(directory, f"{name}.py").write_text(source, encoding="utf-8")


class ServerCase(unittest.TestCase):
    """Serveur sur un port éphémère, racine vide."""

    @classmethod
    def setUpClass(cls):
        os.environ["QUIZ_QUIET"] = "1"
        cls.tmp = Path(tempfile.mkdtemp())
        cls.server = serve.make_server(cls.tmp, 0)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        shutil.rmtree(cls.tmp)

    def req(self, method, path, body=None, headers=None, raw_body=None, parse=True):
        """(statut, corps décodé en JSON si possible, objet réponse). Host valide par défaut ; parse=False : octets."""
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        h = {"Host": f"127.0.0.1:{self.port}"}
        data = raw_body
        if body is not None:
            data = json.dumps(body).encode()
            h["Content-Type"] = "application/json"
        h.update(headers or {})
        c.request(method, path, body=data, headers=h)
        r = c.getresponse()
        content = r.read()
        c.close()
        try:
            return r.status, json.loads(content) if parse else content, r
        except ValueError:
            return r.status, content, r


class TestAssets(ServerCase):
    def setUp(self):
        self.assets = self.tmp / "assets-test"
        shutil.rmtree(self.assets, ignore_errors=True)
        self.assets.mkdir()
        for name in ("a.js", "b-c_d.css", "z9.js", "Upper.js", "dotted.name.js", "app.html", "note.txt", "x.js.map"):
            (self.assets / name).write_text("// ok", encoding="utf-8")
        (self.assets / "sub").mkdir()
        (self.assets / "sub" / "deep.js").write_text("// deep", encoding="utf-8")
        (self.assets / "dir.js").mkdir()
        self.patch = mock.patch.object(serve, "ASSETS", self.assets)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def test_whitelisted_names_served_with_mime(self):
        for name, mime in (("a.js", JS), ("b-c_d.css", CSS), ("z9.js", JS)):
            st, body, r = self.req("GET", f"/assets/{name}", parse=False)
            self.assertEqual((st, r.getheader("Content-Type"), body), (200, mime, b"// ok"), name)
            self.assertEqual(r.getheader("X-Content-Type-Options"), "nosniff")
        st, _, r = self.req("HEAD", "/assets/a.js")
        self.assertEqual((st, r.getheader("Content-Type")), (200, JS))

    def test_invalid_names_are_404(self):
        for path in ("/assets/Upper.js", "/assets/dotted.name.js", "/assets/app.html", "/assets/note.txt",
                     "/assets/x.js.map", "/assets/.js", "/assets/js", "/assets/sub/deep.js", "/assets/sub",
                     "/assets/dir.js", "/assets/", "/assets", "/assets/a.js%0a", "/assets/a%00.js",
                     "/assets/a.JS", "/assets/a.js%20", "/assets/%2e%2e%2fapp.js", "/assets/..%2fa.js",
                     "/assets/../a.js", "/assets/sub%2fdeep.js", "/assets/vendor/katex/katex.min.js"):
            self.assertEqual(self.req("GET", path)[0], 404, path)

    def test_trailing_or_doubled_slash_is_404(self):
        """Régression : /assets/a.js/ répondait 200 (path_parts() ignore les segments vides). Un « // » initial est déjà
        ramené à « / » par http.server lui-même."""
        self.assertEqual(self.req("GET", "/assets/a.js")[0], 200)
        for path in ("/assets/a.js/", "/assets//a.js", "/assets/a.js//", "/assets/a.js/?x=1"):
            self.assertEqual(self.req("GET", path)[0], 404, path)
        self.assertEqual(self.req("GET", "/assets/a.js?v=3")[0], 200)            # query string : toujours ignorée

    def test_missing_valid_name_is_404(self):
        self.assertEqual(self.req("GET", "/assets/absent.js")[0], 404)
        self.assertEqual(self.req("GET", "/assets/absent.css")[0], 404)

    def test_symlink_out_of_assets_is_404(self):
        secret = self.tmp / "secret.js"
        secret.write_text("secret", encoding="utf-8")
        try:
            (self.assets / "evil.js").symlink_to(secret)
        except OSError:
            self.skipTest("liens symboliques indisponibles")
        self.assertEqual(self.req("GET", "/assets/evil.js")[0], 404)

    def test_wrong_host_is_403(self):
        self.assertEqual(self.req("GET", "/assets/a.js", headers={"Host": "evil.example"})[0], 403)


class TestShell(ServerCase):
    def test_cheatsheet_shell(self):
        for path in ("/c/ma1-test/cheatsheet", "/c/ma1-test/cheatsheet?x=1", "/c/x.y:z/cheatsheet"):
            st, body, _ = self.req("GET", path)
            self.assertEqual(st, 200, path)
            self.assertIn(b"app.js", body)
        for path in ("/c/ma1-test/cheatsheet/x", "/c/ma1-test/Cheatsheet", "/c/a%20b/cheatsheet",
                     "/c/ma1-test/cheat", "/c/ma1-test/quiz"):
            self.assertEqual(self.req("GET", path)[0], 404, path)

    def test_is_shell_pure(self):
        self.assertTrue(serve.is_shell(["c", "ma1-x", "cheatsheet"]))
        self.assertFalse(serve.is_shell(["c", "ma1-x", "cheatsheet", "extra"]))
        self.assertFalse(serve.is_shell(["c", "bad slug", "cheatsheet"]))
        for old in (["c", "s"], ["c", "s", "themes"], ["c", "s", "thematiques", "t"], ["q", "id", "deep"]):
            self.assertTrue(serve.is_shell(old), old)


class TestApiModules(ServerCase):
    """Registre API_MODULES : module factice écrit dans un dossier temporaire (jamais dans scripts/)."""

    def setUp(self):
        self.mods = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.mods)
        write_module(self.mods, "fakeapi", FAKE_MODULE)
        write_module(self.mods, "fakeboom", "import dependance_inexistante_xyz\n")
        write_module(self.mods, "fakebad", "def matches(method, parts):\n    return False\n")  # sans handle()
        for patch in (mock.patch.object(serve, "API_MODULES", ("ghost", "fakeapi")),
                      mock.patch.object(serve, "API_MODULE_DIR", self.mods)):
            patch.start()
            self.addCleanup(patch.stop)
        serve.reset_api_modules()
        self.addCleanup(serve.reset_api_modules)
        self.addCleanup(lambda: [sys.modules.pop(n, None) for n in ("fakeapi", "fakeboom", "fakebad", "ghost")])
        sys.modules.pop("fakeapi", None)
        self.fake = serve.load_api_module("fakeapi")

    def calls(self):
        return self.fake.CALLS

    def test_absent_module_is_ignored(self):
        """« ghost » n'existe pas : ignoré, « fakeapi » (après lui) répond, les routes intégrées restent là."""
        st, body, _ = self.req("GET", "/api/fake/x?y=1")
        self.assertEqual((st, body["module"], body["parts"]), (200, "fake", ["fake", "x"]))
        self.assertEqual(self.calls()[0], ("GET", ["fake", "x"], {"y": "1"}))      # parts = après « api »
        self.assertEqual(self.req("GET", "/api/ping")[1]["app"], "course-quiz")
        self.assertEqual(self.req("GET", "/api/nope")[0], 404)

    def test_module_wins_over_builtin(self):
        self.assertEqual(self.req("GET", "/api/ping")[1]["app"], "course-quiz")
        self.fake.PING_OVERRIDE = True
        self.assertEqual(self.req("GET", "/api/ping")[1]["module"], "fake")

    def test_other_import_error_is_not_masked(self):
        """Un module cassé répond 500 {error} sur les routes qu'il revendique : jamais ignoré en silence."""
        routes = {"fakeboom": ("boomroute",), "fakebad": ("badroute",)}
        with mock.patch.object(serve, "API_MODULES", ("fakeboom", "fakeapi")), \
                mock.patch.object(serve, "API_MODULE_ROUTES", routes):
            st, err, _ = self.req("GET", "/api/boomroute/x")
            self.assertEqual(st, 500)
            self.assertIn("ModuleNotFoundError", err["error"])
            self.assertIn("dependance_inexistante_xyz", err["error"])
            self.assertIn("fakeboom", err["error"])
            self.assertNotIn("fakeboom", sys.modules)          # un import raté ne laisse rien derrière lui
            self.assertEqual(self.req("POST", "/api/boomroute/x", {})[0], 500)       # ... ni ne passe en cache de succès
        with mock.patch.object(serve, "API_MODULES", ("fakebad", "fakeapi")), \
                mock.patch.object(serve, "API_MODULE_ROUTES", routes):
            st, err, _ = self.req("GET", "/api/badroute/x")
        self.assertEqual(st, 500)
        self.assertIn("handle", err["error"])

    def test_broken_module_does_not_take_down_the_others(self):
        """Régression : un module qui n'importe pas ne doit pas faire répondre 500 à /api/ping, aux routes intégrées
        ni à l'autre module (schema.md : « sans empêcher les autres »), et doit rester visible dans /api/ping."""
        for order in (("fakeboom", "fakeapi"), ("fakeapi", "fakeboom"), ("fakebad", "fakeapi")):
            broken = next(n for n in order if n != "fakeapi")
            with self.subTest(order=order), mock.patch.object(serve, "API_MODULES", order), \
                    mock.patch.object(serve, "API_MODULE_ROUTES", {broken: ("brokenroute",)}):
                st, ping, _ = self.req("GET", "/api/ping")
                self.assertEqual((st, ping["app"]), (200, "course-quiz"))
                self.assertEqual(list(ping["broken_modules"]), [broken])
                self.assertIn("dependance_inexistante_xyz" if broken == "fakeboom" else "handle",
                              ping["broken_modules"][broken])
                self.assertEqual(self.req("GET", "/api/index")[0], 200)
                self.assertEqual(self.req("GET", "/api/stats")[0], 200)
                self.assertEqual(self.req("GET", "/api/prefs")[0], 200)
                self.assertEqual(self.req("GET", "/api/nope")[0], 404)           # route inconnue : 404, pas 500
                st, body, _ = self.req("GET", "/api/fake/x")                     # l'autre module répond
                self.assertEqual((st, body["module"]), (200, "fake"))
                self.assertEqual(self.req("POST", "/api/fake/x", {})[0], 200)
                self.assertEqual(self.req("GET", "/api/brokenroute")[0], 500)    # seule sa propre route est en erreur
            serve.reset_api_modules()
            self.fake = serve.load_api_module("fakeapi")

    def test_real_module_names_broken_slides_keeps_cheatsheet_and_builtin_routes(self):
        """Le scénario relevé : scripts/slides.py casse à l'import, scripts/cheatsheet.py est sain."""
        write_module(self.mods, "slides", "import dependance_inexistante_xyz\n")
        write_module(self.mods, "cheatsheet", textwrap.dedent("""
            def matches(method, parts):
                return parts[:1] == ["courses"] and parts[2:3] == ["cheatsheet"]
            def handle(h, method, parts):
                h.send(200, {"module": "cheatsheet", "parts": parts})
        """))
        for name in ("slides", "cheatsheet"):          # les vrais modules (autres tests, phases suivantes) sont mis de côté
            self.addCleanup(lambda n=name, kept=sys.modules.pop(name, None): (
                sys.modules.pop(n, None), kept is None or sys.modules.__setitem__(n, kept)))
        with mock.patch.object(serve, "API_MODULES", ("slides", "cheatsheet")):
            serve.reset_api_modules()
            for path in ("/api/ping", "/api/index", "/api/stats"):
                self.assertEqual(self.req("GET", path)[0], 200, path)
            st, body, _ = self.req("GET", "/api/courses/ma1-x/cheatsheet")
            self.assertEqual((st, body["module"]), (200, "cheatsheet"))
            st, err, _ = self.req("GET", "/api/quizzes/abc/slides")
            self.assertEqual(st, 500)
            self.assertIn("slides", err["error"])
            self.assertIn("dependance_inexistante_xyz", err["error"])
            self.assertEqual(self.req("GET", "/api/quizzes/abc")[0], 404)        # route intégrée voisine : pas de 500
            self.assertIn("slides", self.req("GET", "/api/ping")[1]["broken_modules"])

    def test_broken_module_is_not_reimported_until_its_file_changes(self):
        """Pas de ré-import à chaque requête (sinon le coût d'un import raté frappe toutes les routes) ; corriger le
        fichier suffit, sans redémarrer."""
        counter = self.mods / "imports.txt"
        write_module(self.mods, "fakeflaky",
                     f"with open({str(counter)!r}, 'a') as f:\n    f.write('x')\nimport dependance_inexistante_xyz\n")
        self.addCleanup(sys.modules.pop, "fakeflaky", None)
        with mock.patch.object(serve, "API_MODULES", ("fakeflaky", "fakeapi")), \
                mock.patch.object(serve, "API_MODULE_ROUTES", {"fakeflaky": ("flaky",)}):
            for _ in range(3):
                self.assertEqual(self.req("GET", "/api/flaky")[0], 500)
                self.assertEqual(self.req("GET", "/api/ping")[0], 200)
            self.assertEqual(counter.read_text(), "x")                          # un seul import tenté
            write_module(self.mods, "fakeflaky", "def matches(m, p):\n    return p == ['flaky']\n"
                                                 "def handle(h, m, p):\n    h.send(200, {'flaky': 'fixed'})\n")
            self.assertEqual(self.req("GET", "/api/flaky"), (200, {"flaky": "fixed"}, mock.ANY))
            self.assertNotIn("broken_modules", self.req("GET", "/api/ping")[1])

    def test_matches_error_is_contained(self):
        """matches() qui lève : 500 seulement sur la route qu'il revendique, jamais sur les autres."""
        write_module(self.mods, "fakematch", "def matches(m, p):\n    raise RuntimeError('matches cassé')\n"
                                             "def handle(h, m, p):\n    pass\n")
        self.addCleanup(sys.modules.pop, "fakematch", None)
        with mock.patch.object(serve, "API_MODULES", ("fakematch", "fakeapi")), \
                mock.patch.object(serve, "API_MODULE_ROUTES", {"fakematch": ("matchroute", "*")}):
            self.assertEqual(self.req("GET", "/api/ping")[0], 200)
            self.assertEqual(self.req("GET", "/api/fake/x")[0], 200)
            st, err, _ = self.req("GET", "/api/matchroute/a/b")
            self.assertEqual(st, 500)
            self.assertIn("matches cassé", err["error"])
            self.assertEqual(self.req("GET", "/api/matchroute")[0], 404)       # préfixe trop court : non revendiqué

    def test_route_claimed(self):
        with mock.patch.object(serve, "API_MODULE_ROUTES", {"m": ("quizzes", "*", "slides")}):
            self.assertTrue(serve.route_claimed("m", ["quizzes", "q1", "slides"]))
            self.assertTrue(serve.route_claimed("m", ["quizzes", "q1", "slides", "d", "pages", "3.png"]))
            self.assertFalse(serve.route_claimed("m", ["quizzes", "q1"]))
            self.assertFalse(serve.route_claimed("m", ["quizzes", "q1", "other"]))
            self.assertFalse(serve.route_claimed("m", []))
            self.assertFalse(serve.route_claimed("unknown", ["quizzes", "q1", "slides"]))
        self.assertTrue(serve.route_claimed("slides", ["quizzes", "q1", "slides"]))
        self.assertTrue(serve.route_claimed("slides", ["courses", "ma1-x", "slides", "d.pdf"]))         # slides : deux motifs
        self.assertTrue(serve.route_claimed("cheatsheet", ["courses", "ma1-x", "cheatsheet", "jobs", "j1"]))
        self.assertFalse(serve.route_claimed("cheatsheet", ["courses", "ma1-x", "quizzes"]))
        self.assertTrue(serve.route_claimed("notes", ["courses", "ma1-x", "notes", "abcdefghij", "append"]))
        self.assertFalse(serve.route_claimed("notes", ["courses", "ma1-x", "cheatsheet"]))
        with mock.patch.object(serve, "API_MODULE_ROUTES", {"m": (("quizzes", "*", "slides"), ("courses", "*", "slides"))}):
            self.assertTrue(serve.route_claimed("m", ["quizzes", "q1", "slides"]))                       # plusieurs motifs : un seul suffit
            self.assertTrue(serve.route_claimed("m", ["courses", "c1", "slides", "d"]))
            self.assertFalse(serve.route_claimed("m", ["courses", "c1", "notes"]))
            self.assertFalse(serve.route_claimed("m", ["quizzes", "q1"]))

    def test_module_added_later_is_picked_up(self):
        """Pas de cache négatif : un module écrit après le démarrage est vu sans redémarrer."""
        with mock.patch.object(serve, "API_MODULES", ("late",)):
            self.assertEqual(self.req("GET", "/api/late")[0], 404)
            write_module(self.mods, "late", "def matches(m, p):\n    return p == ['late']\n"
                                            "def handle(h, m, p):\n    h.send(200, {'late': True})\n")
            self.addCleanup(sys.modules.pop, "late", None)
            self.assertEqual(self.req("GET", "/api/late"), (200, {"late": True}, mock.ANY))

    def test_host_and_origin_checked_before_delegation(self):
        for method in ("GET", "POST", "PUT", "PATCH", "DELETE"):
            body = {} if method in ("POST", "PUT", "PATCH") else None
            self.assertEqual(self.req(method, "/api/fake/x", body, {"Host": "evil.example"})[0], 403, method)
            if method != "GET":
                self.assertEqual(self.req(method, "/api/fake/x", body, {"Origin": "http://evil.example"})[0], 403, method)
                self.assertEqual(self.req(method, "/api/fake/x", body, {"Origin": "http://evil.example:%d" % self.port})[0],
                                 403, method)
        self.assertEqual(self.calls(), [])
        for origin in (f"http://127.0.0.1:{self.port}", f"http://localhost:{self.port}"):
            self.assertEqual(self.req("POST", "/api/fake/x", {}, {"Origin": origin})[0], 200)

    def test_write_methods_reach_the_module(self):
        for method in ("POST", "PUT", "PATCH"):
            st, body, _ = self.req(method, "/api/fake/w", {"k": 1})
            self.assertEqual((st, body["method"], body["body"]), (200, method, {"k": 1}), method)
        st, body, _ = self.req("DELETE", "/api/fake/w")
        self.assertEqual((st, body["method"], body["body"]), (200, "DELETE", None))

    def test_content_type_415(self):
        for method in ("POST", "PUT", "PATCH"):
            for ctype in ("text/plain", "application/x-www-form-urlencoded", "application/jsonx"):
                st, err, _ = self.req(method, "/api/fake/w", raw_body=b'{"a": 1}', headers={"Content-Type": ctype})
                self.assertEqual(st, 415, (method, ctype))
                self.assertIn("error", err)
            # sans corps ni Content-Type : BODY_REQUIRED (vrai par défaut) → 415 ; avec JSON → accepté
            self.assertEqual(self.req(method, "/api/fake/w")[0], 415, method)
            self.assertEqual(self.req(method, "/api/fake/w", {}, {"Content-Type": "application/json; charset=utf-8"})[0], 200)
        self.assertEqual(self.calls(), [(m, ["fake", "w"], {}) for m in ("POST", "PUT", "PATCH")])

    def test_body_required_false(self):
        """POST sans corps possible si le module le dit ; un corps annoncé reste soumis à application/json."""
        self.fake.BODY_REQUIRED = False
        for method in ("POST", "PUT", "PATCH"):
            st, body, _ = self.req(method, "/api/fake/undo")
            self.assertEqual((st, body["body"]), (200, None), method)
            st, _, _ = self.req(method, "/api/fake/undo", raw_body=b"x", headers={"Content-Type": "text/plain"})
            self.assertEqual(st, 415, method)
        self.assertEqual(self.req("POST", "/api/fake/undo", {})[0], 200)

    def test_body_required_callable(self):
        """BODY_REQUIRED peut être une fonction (method, parts) : exigence route par route."""
        self.fake.BODY_REQUIRED = lambda method, parts: parts[-1] != "undo"
        self.assertEqual(self.req("POST", "/api/fake/undo")[0], 200)
        self.assertEqual(self.req("POST", "/api/fake/add")[0], 415)
        self.assertEqual(self.req("POST", "/api/fake/add", {})[0], 200)

    def test_delete_with_body_needs_json(self):
        self.assertEqual(self.req("DELETE", "/api/fake/x", raw_body=b"zz", headers={"Content-Type": "text/plain"})[0], 415)
        self.fake.BODY_REQUIRED = True
        self.assertEqual(self.req("DELETE", "/api/fake/x")[0], 415)
        self.assertEqual(self.req("DELETE", "/api/fake/x", {})[0], 200)

    def test_body_too_large_413_without_reading(self):
        for method in ("POST", "PUT", "PATCH", "DELETE"):
            st, _, _ = self.req(method, "/api/fake/x", raw_body=b"{}",
                                headers={"Content-Type": "application/json", "Content-Length": str(serve.MAX_BODY + 1)})
            self.assertEqual(st, 413, method)
        self.assertEqual(self.req("POST", "/api/fake/x", raw_body=b"{}",
                                  headers={"Content-Type": "application/json", "Content-Length": "abc"})[0], 413)
        self.assertEqual(self.calls(), [])

    def test_suspicious_segments_are_404(self):
        for path in ("/api/fake/%2e%2e", "/api/fake/%2e", "/api/fake/a%2fb", "/api/fake/a%5cb", "/api/fake/a%0ab",
                     "/api/fake/a%00b", "/api/%2e%2e/fake"):
            self.assertEqual(self.req("GET", path)[0], 404, path)
            self.assertEqual(self.req("DELETE", path)[0], 404, path)
        self.assertEqual(self.calls(), [])

    def test_module_failures_are_500(self):
        st, err, _ = self.req("GET", "/api/fake/boom")
        self.assertEqual(st, 500)
        self.assertIn("boom", err["error"])
        st, err, _ = self.req("GET", "/api/fake/silent")
        self.assertEqual(st, 500)
        self.assertIn("sent no response", err["error"])

    def test_head_goes_through_get(self):
        st, _, r = self.req("HEAD", "/api/fake/x")
        self.assertEqual(st, 200)
        self.assertEqual(self.calls()[-1][0], "GET")

    def test_send_bytes_single_cache_control(self):
        st, body, r = self.req("GET", "/api/fake/bytes", parse=False)
        self.assertEqual((st, body, r.getheader("Content-Type")), (200, b"0123456789", "image/png"))
        self.assertEqual([v for k, v in r.getheaders() if k.lower() == "cache-control"], ["private, max-age=60"])
        self.assertEqual(r.getheader("Accept-Ranges"), "bytes")
        self.assertEqual(r.getheader("X-Content-Type-Options"), "nosniff")

    def test_send_ranged(self):
        def get(rng=None, path="/api/fake/ranged"):
            st, body, r = self.req("GET", path, headers={"Range": rng} if rng else None, parse=False)
            return st, body, r.getheader("Content-Range"), r

        st, body, crange, r = get()
        self.assertEqual((st, body, crange), (200, b"0123456789", None))
        self.assertEqual([v for k, v in r.getheaders() if k.lower() == "cache-control"], ["no-store"])
        self.assertEqual(get("bytes=2-4")[:3], (206, b"234", "bytes 2-4/10"))
        self.assertEqual(get("bytes=7-")[:3], (206, b"789", "bytes 7-9/10"))
        self.assertEqual(get("bytes=-3")[:3], (206, b"789", "bytes 7-9/10"))
        self.assertEqual(get("bytes=0-99")[:3], (206, b"0123456789", "bytes 0-9/10"))
        self.assertEqual(get("bytes=0-0")[:3], (206, b"0", "bytes 0-0/10"))
        for bad in ("bytes=10-", "bytes=10-20", "bytes=-0"):
            st, body, crange, _ = get(bad)
            self.assertEqual((st, body, crange), (416, b"", "bytes */10"), bad)
        for ignored in ("bytes=5-2", "bytes=0-1,4-5", "items=0-1", "bytes=", "bytes=-", "garbage"):
            self.assertEqual(get(ignored)[:3], (200, b"0123456789", None), ignored)
        st, _, _, r = get("bytes=1-2", "/api/fake/ranged-cache")
        self.assertEqual([v for k, v in r.getheaders() if k.lower() == "cache-control"], ["max-age=5"])
        self.assertEqual(r.getheader("Content-Length"), "2")


class TestParseRange(unittest.TestCase):
    def test_cases(self):
        pr = serve.parse_range
        self.assertIsNone(pr(None, 10))
        self.assertIsNone(pr("", 10))
        self.assertEqual(pr("bytes=0-3", 10), (0, 3))
        self.assertEqual(pr(" bytes = 4 - ", 10), (4, 9))
        self.assertEqual(pr("bytes=-4", 10), (6, 9))
        self.assertEqual(pr("bytes=-40", 10), (0, 9))
        self.assertEqual(pr("bytes=9-12", 10), (9, 9))
        self.assertEqual(pr("bytes=10-12", 10), "unsatisfiable")
        self.assertEqual(pr("bytes=0-", 0), "unsatisfiable")
        self.assertEqual(pr("bytes=-1", 0), "unsatisfiable")
        self.assertIsNone(pr("bytes=3-1", 10))

    def test_numbers_beyond_int_conversion_limit_never_raise(self):
        """int() refuse plus de 4300 chiffres (ValueError → 500 avec le texte de l'exception) : un nombre démesuré est borné,
        pas converti tel quel. Le sens reste celui de la RFC : début au-delà du fichier → 416, fin ou longueur démesurées →
        tout le fichier."""
        pr = serve.parse_range
        huge = "9" * 5000
        self.assertEqual(pr(f"bytes={huge}-", 10), "unsatisfiable")
        self.assertEqual(pr(f"bytes={huge}-{huge}", 10), "unsatisfiable")
        self.assertEqual(pr(f"bytes=0-{huge}", 10), (0, 9))
        self.assertEqual(pr(f"bytes=-{huge}", 10), (0, 9))
        self.assertEqual(pr(f"bytes=-{huge}", 0), "unsatisfiable")
        zeros = "0" * 5000
        self.assertEqual(pr(f"bytes={zeros}3-{zeros}5", 10), (3, 5))              # des zéros de tête ne font pas un grand nombre
        self.assertEqual(pr(f"bytes=-{zeros}", 10), "unsatisfiable")
        self.assertEqual(pr(f"bytes=-{zeros}4", 10), (6, 9))


class TestUnreadableJsonBodies(ServerCase):
    """Un corps JSON que json.loads ne sait pas lire répond 400 « invalid JSON » (et non une connexion coupée sans réponse ou
    un 500) : entier de plus de 4300 chiffres (ValueError), imbrication de dizaines de milliers de niveaux (RecursionError),
    octets qui ne sont pas de l'UTF-8, JSON tronqué. Les corps restent sous MAX_BODY : seule la forme est en cause.
    (Les routes de la cheat sheet utilisent le même read_json : voir test_cheatsheet.py.)"""
    BODIES = {
        "deep array": b"[" * 100_000 + b"]" * 100_000,
        "deep object": b'{"a":' * 50_000 + b"1" + b"}" * 50_000,
        "huge integer": b'{"x":' + b"9" * 5000 + b"}",
        "not utf-8": b'{"x":"\xff\xfe"}',          # octets 0xFF 0xFE (pas une séquence d'échappement JSON) : UnicodeDecodeError
        "truncated": b'{"archived": [',
    }

    def test_every_unreadable_body_is_400_on_a_builtin_route(self):
        for name, raw in self.BODIES.items():
            st, body, _ = self.req("PUT", "/api/prefs", headers={"Content-Type": "application/json"}, raw_body=raw)
            self.assertEqual((st, body), (400, {"error": "invalid JSON"}), name)

    def test_server_keeps_answering_after_them(self):
        self.req("PUT", "/api/prefs", headers={"Content-Type": "application/json"}, raw_body=self.BODIES["deep array"])
        self.assertEqual(self.req("GET", "/api/ping")[0], 200)


class TestBuiltinDelete(ServerCase):
    def test_delete_outside_api_is_405(self):
        for path in ("/", "/q/x", "/assets/app.js", "/nope"):
            self.assertEqual(self.req("DELETE", path)[0], 405, path)

    def test_delete_inside_api_reaches_api_delete(self):
        self.assertEqual(self.req("DELETE", "/api/quizzes/x")[0], 404)
        self.assertEqual(self.req("DELETE", "/api/prefs")[0], 405)
        seen = []
        with mock.patch.object(serve.Handler, "api_delete", lambda h, parts: (seen.append(parts), h.send(200, {"ok": 1}))):
            self.assertEqual(self.req("DELETE", "/api/quizzes/abc")[0], 200)
        self.assertEqual(seen, [["quizzes", "abc"]])

    def test_delete_guards(self):
        self.assertEqual(self.req("DELETE", "/api/quizzes/x", headers={"Host": "evil.example"})[0], 403)
        self.assertEqual(self.req("DELETE", "/api/quizzes/x", headers={"Origin": "http://evil.example"})[0], 403)

    def test_real_registry_has_no_fake_modules(self):
        """Avec les vrais API_MODULES, l'absence de scripts/slides.py ou cheatsheet.py ne casse aucune route."""
        serve.reset_api_modules()
        self.assertEqual(serve.API_MODULES, ("slides", "cheatsheet", "notes"))
        self.assertEqual(self.req("GET", "/api/ping")[0], 200)


if __name__ == "__main__":
    unittest.main()

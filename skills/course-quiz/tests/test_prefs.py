"""Préférences de l'interface (scripts/prefs.py, GET / PUT /api/prefs) :
python3 -m unittest discover -s tests -p 'test_prefs.py'

Tout s'écrit dans une racine temporaire (<tmp>/.course-quiz/prefs.json)."""
import http.client
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
import prefs  # noqa: E402
import serve  # noqa: E402


class TestPrefsModule(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_load_tolerant(self):
        self.assertEqual(prefs.load(self.tmp), {"archived": []})
        self.assertFalse((self.tmp / ".course-quiz").exists())  # lire ne crée rien
        path = prefs.path_for(self.tmp)
        self.assertEqual(path, self.tmp / ".course-quiz" / "prefs.json")
        path.parent.mkdir()
        for content in ("{pas du json", "[1, 2]", '{"archived": "ma1-x"}'):
            path.write_text(content, encoding="utf-8")
            self.assertEqual(prefs.load(self.tmp), {"archived": []}, content)
        path.write_text(json.dumps({"archived": ["ma1-x", 3, "a b", "ma1-x", "ba3-y"]}), encoding="utf-8")
        self.assertEqual(prefs.load(self.tmp), {"archived": ["ma1-x", "ba3-y"]})

    def test_parse_archived(self):
        self.assertEqual(prefs.parse_archived(["b", "a", "b"]), ["b", "a"])
        self.assertEqual(prefs.parse_archived([]), [])
        for bad in (None, "ma1-x", {"ma1-x": True}, [1], ["a b"], [""], ["x" * 121], ["a/b"],
                    [f"c{i}" for i in range(prefs.MAX_ARCHIVED + 1)]):
            with self.assertRaises(ValueError, msg=repr(bad)[:60]):
                prefs.parse_archived(bad)

    def test_save_keeps_unknown_fields(self):
        path = prefs.path_for(self.tmp)
        path.parent.mkdir()
        path.write_text(json.dumps({"archived": ["old"], "sidebar": {"open": ["ma1-x"]}}), encoding="utf-8")
        self.assertEqual(prefs.save_archived(self.tmp, ["ma1-x", "ma1-x"]), ["ma1-x"])
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")),
                         {"archived": ["ma1-x"], "sidebar": {"open": ["ma1-x"]}})
        self.assertEqual([p.name for p in path.parent.iterdir()], ["prefs.json"])  # pas de fichier temporaire laissé


class TestPrefsHttp(unittest.TestCase):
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

    def setUp(self):
        shutil.rmtree(self.tmp / ".course-quiz", ignore_errors=True)

    def req(self, method, path, body=None, headers=None, ctype="application/json"):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        h = {"Host": f"127.0.0.1:{self.port}"}
        data = None
        if body is not None:
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            h["Content-Type"] = ctype
        h.update(headers or {})
        c.request(method, path, body=data, headers=h)
        r = c.getresponse()
        content = r.read()
        c.close()
        try:
            return r.status, json.loads(content)
        except ValueError:
            return r.status, content

    @property
    def file(self):
        return self.tmp / ".course-quiz" / "prefs.json"

    def test_get_empty_then_put(self):
        self.assertEqual(self.req("GET", "/api/prefs"), (200, {"archived": []}))
        self.assertFalse(self.file.exists())
        st, body = self.req("PUT", "/api/prefs", {"archived": ["ma1-corpstrat", "ba3-x", "ma1-corpstrat"]})
        self.assertEqual((st, body), (200, {"archived": ["ma1-corpstrat", "ba3-x"]}))
        self.assertEqual(json.loads(self.file.read_text(encoding="utf-8")), {"archived": ["ma1-corpstrat", "ba3-x"]})
        self.assertEqual(self.req("GET", "/api/prefs"), (200, {"archived": ["ma1-corpstrat", "ba3-x"]}))
        self.assertEqual(self.req("PUT", "/api/prefs", {"archived": []}), (200, {"archived": []}))
        self.assertEqual(self.req("GET", "/api/prefs")[1], {"archived": []})

    def test_unknown_fields_kept(self):
        self.file.parent.mkdir(parents=True)
        self.file.write_text(json.dumps({"archived": ["a"], "theme": "dark"}), encoding="utf-8")
        self.assertEqual(self.req("PUT", "/api/prefs", {"archived": ["b"], "ignored": 1})[0], 200)
        self.assertEqual(json.loads(self.file.read_text(encoding="utf-8")), {"archived": ["b"], "theme": "dark"})

    def test_bad_bodies_400(self):
        for body in ({}, {"archived": None}, {"archived": "ma1-x"}, {"archived": [1]}, {"archived": ["a b"]},
                     {"archived": ["../x"]}, {"archived": [f"c{i}" for i in range(501)]}):
            st, err = self.req("PUT", "/api/prefs", body)
            self.assertEqual(st, 400, body)
            self.assertIn("error", err)
        self.assertEqual(self.req("PUT", "/api/prefs", b"[]")[0], 400)
        self.assertEqual(self.req("PUT", "/api/prefs", b"{oops")[0], 400)
        self.assertFalse(self.file.exists())

    def test_guards(self):
        self.assertEqual(self.req("PUT", "/api/prefs", b'{"archived": []}', ctype="text/plain")[0], 415)
        self.assertEqual(self.req("PUT", "/api/prefs", {"archived": []}, {"Origin": "http://evil.example"})[0], 403)
        self.assertEqual(self.req("PUT", "/api/prefs", {"archived": []}, {"Host": "evil.example"})[0], 403)
        self.assertEqual(self.req("GET", "/api/prefs", headers={"Host": "evil.example"})[0], 403)
        for origin in (f"http://127.0.0.1:{self.port}", f"http://localhost:{self.port}"):
            self.assertEqual(self.req("PUT", "/api/prefs", {"archived": ["ok"]}, {"Origin": origin})[0], 200)
        # taille annoncée trop grande : 413 sans lire le corps (un vrai corps de 1 Mo ferait échouer l'envoi
        # côté client par intermittence, le serveur fermant la connexion avant de l'avoir reçu)
        self.assertEqual(self.req("PUT", "/api/prefs", b"{}", {"Content-Length": str(serve.MAX_BODY + 1)})[0], 413)
        self.assertEqual(self.req("PUT", "/api/quizzes/x", {"archived": []})[0], 405)
        self.assertEqual(self.req("DELETE", "/api/prefs")[0], 405)
        self.assertEqual(self.req("POST", "/api/prefs", {"archived": []})[0], 404)


if __name__ == "__main__":
    unittest.main()

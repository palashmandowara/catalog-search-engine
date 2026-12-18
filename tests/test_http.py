import json
import unittest
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.request import urlopen

from catalog_search.engine import Product
from catalog_search.server import Handler, Reader
from catalog_search.storage import Store


class HttpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name))
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Handler, reader=Reader(self.store)))
        self.thread = Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def get(self, path, code=200):
        try:
            with urlopen(self.base + path, timeout=3) as response:
                self.assertEqual(response.status, code)
                return response.read()
        except HTTPError as exc:
            self.assertEqual(exc.code, code)
            with exc:
                return exc.read()

    def test_no_snapshot_and_home_shell(self):
        self.assertIn(b"Catalog Search", self.get("/"))
        self.assertIn("No intact index", json.loads(self.get("/healthz", 503))["error"])

    def test_reloaded_generation_without_server_restart(self):
        first = self.store.build([Product("a", "Pine lamp", "lights")])
        self.assertEqual(json.loads(self.get("/api/search?q=lamp"))["generation"], first.ref["id"])
        second = self.store.apply([{"op": "delete", "id": "a"}])
        result = json.loads(self.get("/api/search?q=lamp"))
        self.assertEqual(result["hits"], [])
        self.assertEqual(result["generation"], second.ref["id"])

    def test_invalid_parameter_and_no_static_leak(self):
        self.store.build([])
        self.get("/api/search?k=99&q=lamp", 400)
        self.get("/CURRENT", 404)

    def test_discovery_apis_share_generation_and_reject_bad_parameters(self):
        self.store.build([Product("a", "Pine lamp", "lights"), Product("b", "Pine bag", "travel")])
        cats = json.loads(self.get("/api/categories"))
        suggestions = json.loads(self.get("/api/suggest?q=pi&k=3"))
        result = json.loads(self.get("/api/search?q=pine&category=lights&explain=1"))
        self.assertEqual(cats["generation"], suggestions["generation"])
        self.assertEqual(cats["generation"], result["generation"])
        self.assertEqual([x["name"] for x in cats["categories"]], ["lights", "travel"])
        self.assertEqual(suggestions["suggestions"], [{"term": "pine", "documents": 2}])
        self.assertEqual([x["id"] for x in result["hits"]], ["a"])
        self.assertEqual(result["hits"][0]["explanation"][0]["document_frequency"], 2)
        self.get("/api/search?q=pine&explain=yes", 400)
        self.get("/api/suggest?q=pi&k=99", 400)

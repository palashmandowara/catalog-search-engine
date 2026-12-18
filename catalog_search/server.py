"""Read-only local demo. The CLI remains the sole writer."""

from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock
from urllib.parse import parse_qs, urlsplit

from .storage import StoreError, json_bytes


class Reader:
    def __init__(self, store):
        self.store = store
        self.lock = Lock()
        self.seen = None
        self.loaded = None

    def snapshot(self):
        with self.lock:
            manifest = self.store.manifest()
            if self.seen != manifest:
                opened = self.store.open(manifest)
                self.loaded, self.seen = opened, manifest
            return self.loaded


class Handler(BaseHTTPRequestHandler):
    def __init__(self, *args, reader, **kwargs):
        self.reader = reader
        super().__init__(*args, **kwargs)

    def respond(self, code, data, mime="application/json; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
        )
        self.end_headers()
        self.wfile.write(data)

    def data(self, code, data):
        self.respond(code, json_bytes(data))

    def do_GET(self):
        if len(self.path) > 4096:
            return self.data(414, {"error": "Request is too long."})
        try:
            parts = urlsplit(self.path)
        except ValueError:
            return self.data(400, {"error": "Malformed request URL."})
        if parts.path == "/":
            page = (Path(__file__).parent / "demo.html").read_bytes()
            return self.respond(200, page, "text/html; charset=utf-8")
        if parts.path not in {"/api/search", "/api/suggest", "/api/categories", "/healthz"}:
            return self.data(404, {"error": "Not found."})
        try:
            snapshot = self.reader.snapshot()
        except (OSError, StoreError):
            return self.data(
                503, {"error": "No intact index is available. Run build or check the storage directory."}
            )
        info = {
            "generation": snapshot.ref["id"],
            "recovered": snapshot.recovered,
            "documents": len(snapshot.index.docs),
        }
        if parts.path == "/healthz":
            return self.data(200, info)
        if parts.path == "/api/categories":
            categories = [
                {"name": name, "documents": count}
                for name, count in sorted(snapshot.index.category_counts.items())
            ]
            return self.data(200, dict(**info, categories=categories))
        try:
            args = parse_qs(parts.query, keep_blank_values=True, max_num_fields=8)
            query = args.get("q", [""])[0]
            if parts.path == "/api/suggest":
                limit = int(args.get("k", ["8"])[0])
                return self.data(200, dict(**info, suggestions=snapshot.index.suggest(query, limit)))
            limit = int(args.get("k", ["10"])[0])
            option = args.get("explain", ["0"])[0]
            if option not in {"0", "1"}:
                raise ValueError("Explain must be 0 or 1.")
            result = snapshot.index.search(
                query, limit, category=args.get("category", [""])[0], explain=option == "1"
            )
        except ValueError as exc:
            return self.data(400, {"error": str(exc)})
        return self.data(200, dict(**info, **result))


def serve(store, port):
    handler = partial(Handler, reader=Reader(store))
    with ThreadingHTTPServer(("127.0.0.1", port), handler) as server:
        print(f"Catalog Search: http://127.0.0.1:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass

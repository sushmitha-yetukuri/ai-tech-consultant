"""A tiny local 'help center' (real HTTP, in a thread) used by the end-to-end tests."""
from __future__ import annotations

import threading
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def article_html(n: int) -> str:
    return f"""<html><head><title>Article {n} | Fake Help</title></head><body>
<nav><a href="/">Home</a></nav>
<main><article><h1>Article {n}</h1>
<p>This is the help article number {n}. It explains one setting of the product in plain words.</p>
<h2>Steps</h2><ol><li>Open settings page {n}.</li><li>Change the value and press Save.</li></ol>
<img src="/img/{n}.png" alt="Settings page {n}"></article></main>
<footer>Fake Help Inc.</footer></body></html>"""


class FakeSite:
    def __init__(self, n_pages: int = 20, lastmod: str = "2026-11-01") -> None:
        self.n_pages = n_pages
        self.lastmod = lastmod
        self.hits: Counter[str] = Counter()
        self._lock = threading.Lock()
        site = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: object) -> None:  # silence
                pass

            def do_GET(self) -> None:  # noqa: N802
                path = self.path.split("?")[0]
                with site._lock:
                    site.hits[path] += 1
                if path == "/robots.txt":
                    return self._send(200, "text/plain", "User-agent: *\nDisallow: /private/\n")
                if path == "/sitemap.xml":
                    return self._send(200, "application/xml", site.sitemap())
                if path.startswith("/articles/"):
                    n = int(path.rsplit("/", 1)[-1])
                    if 1 <= n <= site.n_pages:
                        return self._send(200, "text/html; charset=utf-8", article_html(n))
                self._send(404, "text/plain", "not found")

            def _send(self, status: int, ctype: str, body: str) -> None:
                data = body.encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self._server.server_address[1]}"

    def url(self, n: int) -> str:
        return f"{self.base}/articles/{n}"

    def sitemap(self) -> str:
        rows = "".join(f"<url><loc>{self.url(n)}</loc><lastmod>{self.lastmod}</lastmod></url>"
                       for n in range(1, self.n_pages + 1))
        return ('<?xml version="1.0" encoding="UTF-8"?>'
                f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{rows}</urlset>')

    def article_hits(self) -> Counter[str]:
        with self._lock:
            return Counter({p: c for p, c in self.hits.items() if p.startswith("/articles/")})

    def __enter__(self) -> "FakeSite":
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._server.shutdown()
        self._server.server_close()

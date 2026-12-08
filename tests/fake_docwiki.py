"""A stand-in for DocWiki, written from the docwiki-api skill's references/api.md.

It serves the API over HTTPS with a certificate from its own test
certificate authority (made with openssl for each test), and /ca.crt over
plain HTTP on a second port, as DocWiki does on port 80. Tests trust the
test root the way the wiki trusts DocWiki's: nothing switches checking off."""
from __future__ import annotations

import io
import json
import ssl
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

TOKEN = "dwk_test_3f9c1e7a5b2d4c6e8f0a1b3c5d7e9f00"


def make_ca(folder: Path) -> None:
    """A root and a leaf for localhost and 127.0.0.1 (not for 127.0.0.2)."""
    folder.mkdir(parents=True, exist_ok=True)
    run = lambda *a: subprocess.run(["openssl", *a], cwd=folder, check=True, capture_output=True)
    ec = ["-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes"]
    run("req", "-x509", *ec, "-keyout", "ca.key", "-out", "ca.crt", "-days", "2",
        "-subj", f"/CN=Fake DocWiki Root {folder.name}",
        "-addext", "basicConstraints=critical,CA:TRUE", "-addext", "keyUsage=critical,keyCertSign,cRLSign")
    run("req", *ec, "-keyout", "leaf.key", "-out", "leaf.csr", "-subj", "/CN=localhost")
    (folder / "ext.cnf").write_text(
        "subjectAltName=DNS:localhost,IP:127.0.0.1\nbasicConstraints=CA:FALSE\n"
        "keyUsage=critical,digitalSignature\nextendedKeyUsage=serverAuth\n"
        "subjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid,issuer\n")
    run("x509", "-req", "-in", "leaf.csr", "-CA", "ca.crt", "-CAkey", "ca.key", "-CAcreateserial",
        "-out", "leaf.crt", "-days", "2", "-extfile", "ext.cnf")


def fingerprint(pem: str) -> str:
    import base64, hashlib
    body = pem.split("-----BEGIN CERTIFICATE-----")[1].split("-----END CERTIFICATE-----")[0]
    digest = hashlib.sha256(base64.b64decode("".join(body.split()))).hexdigest().upper()
    return ":".join(digest[i:i + 2] for i in range(0, len(digest), 2))


def jpeg() -> bytes:
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", (60, 80), (240, 240, 230)).save(out, "JPEG")
    return out.getvalue()


class FakeDocWiki:
    def __init__(self, tmp: Path):
        self.tmp = tmp
        self.token = TOKEN
        self.docs: dict[int, dict] = {}
        self.nas_ok = True
        self.force: int | None = None       # answer every API request with this status
        self.claude = "ok"                  # ok | no_key | cap
        self.requests: list[tuple[str, str]] = []   # (method, path?query) of every API request
        self.bad_tokens = 0
        self.ask_calls: list[str] = []
        self.summary_calls: list[dict] = []
        self.ask_result: dict | None = None
        self.roots = 0
        self._https = self._http = None
        self.port = 0
        self._new_ca()
        self._start_http()
        self._start_https()

    # ---- certificates and servers
    def _new_ca(self) -> None:
        self.roots += 1
        self.ca_dir = self.tmp / f"ca{self.roots}"
        make_ca(self.ca_dir)
        self.ca_pem = (self.ca_dir / "ca.crt").read_text()
        self.ca_file = self.ca_dir / "ca.crt"
        self.root_sha256 = fingerprint(self.ca_pem)

    def _start_https(self) -> None:
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            def log_message(self, *a): pass
            def do_GET(self): fake._api(self, "GET")
            def do_POST(self): fake._api(self, "POST")
            def do_PATCH(self): fake._api(self, "PATCH")

        ThreadingHTTPServer.allow_reuse_address = True
        self._https = ThreadingHTTPServer(("0.0.0.0", self.port), Handler)
        self._https.daemon_threads = True
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(self.ca_dir / "leaf.crt", self.ca_dir / "leaf.key")
        self._https.socket = ctx.wrap_socket(self._https.socket, server_side=True)
        self.port = self._https.server_address[1]
        threading.Thread(target=self._https.serve_forever, daemon=True).start()

    def _start_http(self) -> None:
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_GET(self):
                if self.path == "/ca.crt":
                    body = fake.ca_pem.encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/x-pem-file")
                else:                       # everything else on port 80 is sent to https
                    body = b""
                    self.send_response(308)
                    self.send_header("Location", fake.url + self.path)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self._http = ThreadingHTTPServer(("0.0.0.0", 0), Handler)
        self._http.daemon_threads = True
        self.http_port = self._http.server_address[1]
        threading.Thread(target=self._http.serve_forever, daemon=True).start()

    @property
    def url(self) -> str:
        return f"https://localhost:{self.port}"

    def rebuild(self) -> None:
        """DocWiki's container was rebuilt: same address, a new root."""
        self._https.shutdown(); self._https.server_close()
        self._new_ca()
        self._start_https()

    def stop_https(self) -> None:
        self._https.shutdown(); self._https.server_close()

    def stop(self) -> None:
        for s in (self._https, self._http):
            try:
                s.shutdown(); s.server_close()
            except Exception:
                pass

    # ---- data
    def add(self, doc_id: int, title: str, pages: list[str], *, date="2024-03-14", tags=(), local_only=False,
            updated_at="2024-03-15T10:00:00Z", correspondent="Riverside Water Company", status="done") -> dict:
        tags = list(tags) + (["local_only"] if local_only else [])
        self.docs[doc_id] = {
            "id": doc_id, "title": title, "summary": f"Summary of {title}.", "document_date": date,
            "correspondent": correspondent, "doc_type": "invoice", "tags": tags, "local_only": local_only,
            "status": status, "needs_review": False, "page_count": len(pages),
            "created_at": updated_at, "updated_at": updated_at,
            "links": {"self": f"/api/v1/documents/{doc_id}", "original": f"/api/v1/documents/{doc_id}/original",
                      "archive": f"/api/v1/documents/{doc_id}/archive", "web": f"/documents/{doc_id}"},
            "_pages": pages}
        return self.docs[doc_id]

    @staticmethod
    def _entry(doc: dict) -> dict:
        return {k: v for k, v in doc.items() if not k.startswith("_")}

    # ---- the API
    def _send(self, h, status: int, body=None, kind="application/json", raw: bytes | None = None) -> None:
        data = raw if raw is not None else json.dumps(body).encode()
        h.send_response(status)
        h.send_header("Content-Type", kind)
        h.send_header("Content-Length", str(len(data)))
        h.end_headers()
        h.wfile.write(data)

    def _api(self, h, method: str) -> None:
        parts = urlsplit(h.path)
        path, query = parts.path, {k: v[0] for k, v in parse_qs(parts.query).items()}
        length = int(h.headers.get("Content-Length") or 0)
        body = json.loads(h.rfile.read(length) or b"{}") if length else {}
        if path == "/ca.crt":
            return self._send(h, 200, raw=self.ca_pem.encode(), kind="application/x-pem-file")
        if not path.startswith("/api/v1/"):
            return self._send(h, 404, {"detail": "Not found"})
        self.requests.append((method, h.path))
        if self.bad_tokens >= 20:
            return self._send(h, 429, {"detail": "Too many requests with a bad token. Try again later."})
        if h.headers.get("Authorization") != f"Bearer {self.token}":
            self.bad_tokens += 1
            return self._send(h, 401, {"detail": "Invalid or missing token"})
        if self.force:
            return self._send(h, self.force, {"detail": "forced by the test"})
        path = path[len("/api/v1"):]
        seg = path.strip("/").split("/")

        if method == "GET" and path == "/status":
            return self._send(h, 200, {
                "version": "0.2.0", "api_version": "1.1.0",
                "nas": {"ok": self.nas_ok, "reason": "" if self.nas_ok else "share not mounted"},
                "claude": {"state": self.claude, "spent_usd": 0.42, "cap_usd": 10.0},
                "documents": {"done": len(self.docs), "pending": 0}, "needs_review": 0,
                "tls": {"root_sha256": self.root_sha256, "names": ["localhost", "127.0.0.1"],
                        "leaf_expires": "2026-12-08T13:20:11Z"}})
        if method == "GET" and path == "/documents":
            words = query.get("q", "").casefold().split()
            found = []
            for doc in sorted(self.docs.values(), key=lambda d: d["id"]):
                text = (doc["title"] + " " + " ".join(doc["_pages"])).casefold()
                if words and not all(w in text for w in words):
                    continue
                if query.get("tag") and query["tag"] not in doc["tags"]:
                    continue
                if query.get("updated_since") and not doc["updated_at"] > query["updated_since"]:
                    continue
                entry = self._entry(doc)
                if words:
                    page = next((p for p in doc["_pages"] if words[0] in p.casefold()), doc["title"])
                    at = page.casefold().find(words[0])
                    hit = page[at:at + len(words[0])] if at >= 0 else ""
                    esc = lambda s: s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                    entry["snippet"] = page[:120]
                    entry["snippet_html"] = (esc(page[:at]) + "<mark>" + esc(hit) + "</mark>"
                                             + esc(page[at + len(hit):120])) if at >= 0 else esc(page[:120])
                found.append(entry)
            limit, offset = int(query.get("limit", 50)), int(query.get("offset", 0))
            return self._send(h, 200, {"documents": found[offset:offset + limit], "limit": limit,
                                       "offset": offset, "has_more": offset + limit < len(found)})
        if seg[0] == "documents" and len(seg) >= 2 and seg[1].isdigit():
            doc = self.docs.get(int(seg[1]))
            if doc is None:
                return self._send(h, 404, {"detail": "No such document"})
            if method == "GET" and len(seg) == 2:
                full = self._entry(doc)
                full.update(original_name="scan.pdf", media_type="application/pdf", entities=[],
                            suggested_wiki_links=[], review_reasons=[], pages=[
                                {"page_no": n, "text": text, "raw_text": text, "corrected": False,
                                 "confidence": 93.1, "source": "tesseract", "handwritten": False,
                                 "image": f"/api/v1/documents/{doc['id']}/pages/{n}/image"}
                                for n, text in enumerate(doc["_pages"], 1)])
                return self._send(h, 200, full)
            if method == "GET":                     # original, archive, pages/N/image
                if not self.nas_ok:
                    return self._send(h, 503, {"detail": "The NAS is not available"})
                if seg[2] == "pages" and len(seg) == 5 and seg[4] == "image":
                    if not 1 <= int(seg[3]) <= len(doc["_pages"]):
                        return self._send(h, 404, {"detail": "No such page"})
                    return self._send(h, 200, raw=jpeg(), kind="image/jpeg")
                if seg[2] in ("original", "archive"):
                    return self._send(h, 200, raw=b"%PDF-1.4 fake " + seg[2].encode(), kind="application/pdf")
            if method == "PATCH":
                doc.update(body)
                return self._send(h, 200, self._entry(doc))
        if method == "POST" and path == "/ask":
            self.ask_calls.append(body.get("question", ""))
            if self.ask_result is not None:
                return self._send(h, 200, dict(self.ask_result, question=body.get("question", "")))
            return self._send(h, 200, {"id": len(self.ask_calls), "question": body.get("question", ""),
                                       "status": "no_match", "answer": "", "note": "", "cited": [],
                                       "retrieved": [], "withheld_local_only": 0})
        if method == "POST" and path == "/summaries":
            self.summary_calls.append(body)
            if self.claude != "ok":
                return self._send(h, 503, {"detail": "The spend cap is reached"})
            docs = [self._entry(d) for d in self.docs.values() if body.get("value") in d["tags"]]
            if not docs:
                return self._send(h, 404, {"detail": "No usable documents"})
            return self._send(h, 200, {
                "kind": body.get("kind"), "value": body.get("value"),
                "markdown": f"Papers about {body.get('value')}.\n\n## Water\n\nSee [[doc:{docs[0]['id']}]].\n",
                "note": f"Written from {len(docs)} documents.", "documents": docs, "withheld_local_only": 0,
                "model": "claude-sonnet-5-5", "prompt": "summary.v1"})
        return self._send(h, 404, {"detail": "Not found"})

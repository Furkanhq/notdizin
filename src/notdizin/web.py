"""The local web interface: one page, a small JSON API and the original files.

Notes are private. So the server listens on 127.0.0.1 only, and it answers only requests that call
it by this address. Otherwise any website could point its own name at 127.0.0.1 and read the notes
through the browser (DNS rebinding). Nothing can be changed: there are only GET and HEAD.

    /                                      the page, web.html
    /api/durum                             numbers, courses and the name of the folder
    /api/konular?ders=                     topics
    /api/belgeler?ders=&konu=              documents
    /api/ara?q=&ders=&konu=&tur=&limit=    search; without q, all passages of the topic
    /api/ozet?hedef=&cumle=&ders=          summary of a document, a topic or a question
    /belge/<id>[/<path>]                   the original: a PDF as it is, a note with line numbers

Without ``ders`` all courses count, an empty one means the files directly in the folder. Every
request opens the index anew, so what a scan has changed in the meantime is visible at once. Only
the id finds a document. The path is compared with it, because a scan from zero gives out new ids
and a page with the old ones can still be open: it must not lead to another document.
"""

from __future__ import annotations

import base64
import errno
import hashlib
import html
import json
import os
import re
import sys
import textwrap
import threading
import time
import traceback
import webbrowser
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from socketserver import TCPServer
from typing import BinaryIO
from urllib.parse import parse_qs, quote, unquote

from notdizin.indexer import INDEX_DIR, source_file
from notdizin.jsondata import document_data, hit_data, summary_data, topics_data
from notdizin.markdown import decode, plain_text
from notdizin.models import Hit, NotdizinError
from notdizin.search import missing, search, suggest
from notdizin.store import Store
from notdizin.summarize import summarize

_HOST = "127.0.0.1"
_OWN_NAME = re.compile(r"(127\.0\.0\.1|localhost)(:\d+)?", re.I | re.A)
_DOCUMENT = re.compile(r"/belge/(\d{1,18})(?:/(.+))?")
_SNIPPET = 240

_HEADERS = {
    "Cache-Control": "no-store",  # the next scan can change every answer
    # For all but the main page. A note is shown with a few styles of ours.
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'"
    ),
    "Cross-Origin-Resource-Policy": "same-origin",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}


_NOTE_PAGE = """\
<!doctype html>
<meta charset="utf-8">
<title>{name}</title>
<style>
:root {{ color-scheme: light dark; }}
pre {{ margin: 1rem 1rem 1rem 4.5rem; font: .875rem/1.6 ui-monospace, Menlo, Consolas, monospace;
  white-space: pre-wrap; overflow-wrap: anywhere; counter-reset: line; }}
span {{ counter-increment: line; }}
span::before {{ content: counter(line); display: inline-block; width: 3.5rem; margin-left: -4.5rem;
  padding-right: 1rem; text-align: right; color: CanvasText; opacity: .5; }}
:target {{ background: Mark; color: MarkText; scroll-margin-top: 30vh; }}
</style>
<pre>
{lines}</pre>
"""


class _Problem(Exception):
    """The reason, in Turkish, why a request is refused."""

    def __init__(self, status: HTTPStatus, message: str, **headers: str) -> None:
        super().__init__(message)
        self.status = status
        self.headers = {name.replace("_", "-"): value for name, value in headers.items()}


@dataclass(slots=True)
class _Reply:
    body: BinaryIO
    length: int
    content_type: str
    status: HTTPStatus = HTTPStatus.OK
    headers: dict[str, str] = field(default_factory=dict)


def serve(root: Path, *, port: int = 8765, open_browser: bool = True) -> None:
    """Show the notes of a scanned folder in the browser until Ctrl+C."""
    server = create_server(root, port)
    url = f"http://{_HOST}:{server.server_port}/"
    print(f"notdizin açık: {url}\nKapatmak için Ctrl+C.", flush=True)
    if open_browser:  # in a thread, because a browser inside the terminal would hold us up
        threading.Thread(target=webbrowser.open, args=[url], daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def create_server(root: Path, port: int) -> ThreadingHTTPServer:
    """A server that is listening already; ``port`` 0 takes a free one."""
    root = root.resolve()
    Store(root / INDEX_DIR / "index.db", readonly=True).close()  # complains if there is no index
    try:
        return _Server(root, port)
    except OverflowError:
        raise NotdizinError("Port 65535'ten büyük olamaz.") from None
    except OSError as error:
        if error.errno == errno.EADDRINUSE:
            raise NotdizinError(
                f"{port} numaralı port dolu. notdizin zaten açıksa http://{_HOST}:{port}/ "
                f"adresine gidin, değilse başka bir port seçin: notdizin web --port {port + 1}"
            ) from error
        raise NotdizinError(f"{port} numaralı port açılamadı ({error.strerror}).") from error


class _Server(ThreadingHTTPServer):
    allow_reuse_address = os.name != "nt"  # on Windows, a second server could take over the port
    request_queue_size = 128  # with the usual 5, connections get lost when a browser opens several

    def __init__(self, root: Path, port: int) -> None:
        self.root = root
        self.page = Path(__file__).with_name("web.html").read_text(encoding="utf-8")
        self.page_policy = _page_policy(self.page)
        super().__init__((_HOST, port), _Handler)

    def server_bind(self) -> None:
        """Without the name lookup of HTTPServer, which can ask the network and take seconds."""
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def handle_error(self, request: object, client_address: object) -> None:
        # The browser hangs up when somebody types on or closes a tab. That is not an error.
        if not isinstance(sys.exc_info()[1], ConnectionError):
            super().handle_error(request, client_address)


def _page_policy(page: str) -> str:
    """Allow nothing but the script and the styles of the page and requests to this server."""

    def own(tag: str) -> str:
        texts = re.findall(rf"<{tag}>(.*?)</{tag}>", page, re.S)
        digests = [base64.b64encode(hashlib.sha256(text.encode()).digest()) for text in texts]
        return " ".join(f"'sha256-{digest.decode()}'" for digest in digests)

    return (
        f"default-src 'none'; script-src {own('script')}; style-src {own('style')}; "
        "connect-src 'self'; img-src data:; "
        "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    )


class _Handler(BaseHTTPRequestHandler):
    server: _Server
    protocol_version = "HTTP/1.1"

    def do_GET(self) -> None:
        try:
            reply = self._reply()
        except _Problem as problem:
            reply = self._refusal(problem)
        except NotdizinError as error:  # no usable index, for example while it is being rebuilt
            reply = self._refusal(_Problem(HTTPStatus.SERVICE_UNAVAILABLE, str(error)))
        except Exception:
            traceback.print_exc()
            message = "Beklenmeyen bir hata oldu. Ayrıntısı notdizin'in çalıştığı terminalde."
            reply = self._refusal(_Problem(HTTPStatus.INTERNAL_SERVER_ERROR, message))
        self._send(reply)

    do_HEAD = do_GET

    def _reply(self) -> _Reply:
        if not _OWN_NAME.fullmatch(self.headers.get("Host", "")):
            address = f"http://{_HOST}:{self.server.server_port}/"
            raise _Problem(HTTPStatus.FORBIDDEN, f"Notlar yalnızca {address} adresinden açılır.")
        # Browsers escape Turkish letters in an address, curl sends them as they are.
        target = self.path.encode("iso-8859-1").decode(errors="replace")
        path, _, query = target.partition("?")
        if path == "/":
            policy = {"Content-Security-Policy": self.server.page_policy}
            return _text_reply(self.server.page, "text/html", headers=policy)
        document = _DOCUMENT.fullmatch(path)
        answer = _API.get(path)
        if not document and not answer:
            raise _Problem(HTTPStatus.NOT_FOUND, "Böyle bir sayfa yok.")
        with Store(self.server.root / INDEX_DIR / "index.db", readonly=True) as store:
            if document:
                return _document(store, self.server.root, document, self.headers.get("Range", ""))
            fields = parse_qs(query, keep_blank_values=True)
            return _json_reply(answer(store, {name: values[-1] for name, values in fields.items()}))

    def _refusal(self, problem: _Problem) -> _Reply:
        if "text/html" in self.headers.get("Accept", ""):  # a file that was opened in a tab
            return _text_reply(str(problem), "text/plain", problem.status, problem.headers)
        return _json_reply({"error": str(problem)}, problem.status, problem.headers)

    def _send(self, reply: _Reply) -> None:
        headers = {"Content-Type": reply.content_type, "Content-Length": str(reply.length)}
        with reply.body:
            self.send_response(reply.status)
            for name, value in (headers | _HEADERS | reply.headers).items():
                self.send_header(name, value)
            self.end_headers()
            left = reply.length if self.command != "HEAD" else 0
            while left and (block := reply.body.read(min(left, 1 << 16))):
                self.wfile.write(block)
                left -= len(block)
        if left:  # the file has become shorter
            self.close_connection = True

    def send_error(self, code: int, message: str | None = None, explain: str | None = None) -> None:
        """Answer what never gets to do_GET: other methods and requests that make no sense."""
        self.headers = {}  # there may be none yet
        problem = _Problem(HTTPStatus(code), "Anlaşılmayan istek.", Connection="close")
        if code == HTTPStatus.NOT_IMPLEMENTED:
            problem = _Problem(
                HTTPStatus.METHOD_NOT_ALLOWED,
                "Bu sunucudan yalnızca okunur.",
                Allow="GET, HEAD",
                Connection="close",  # the rest of the request has not been read
            )
        self._send(self._refusal(problem))

    def version_string(self) -> str:
        return "notdizin"

    def log_message(self, *_: object) -> None:
        """Keep what somebody searches for out of the terminal."""


def _text_reply(
    text: str,
    kind: str,
    status: HTTPStatus = HTTPStatus.OK,
    headers: dict[str, str] | None = None,
) -> _Reply:
    body = text.encode()
    return _Reply(BytesIO(body), len(body), f"{kind}; charset=utf-8", status, headers or {})


def _json_reply(
    data: object, status: HTTPStatus = HTTPStatus.OK, headers: dict[str, str] | None = None
) -> _Reply:
    return _text_reply(json.dumps(data, ensure_ascii=False), "application/json", status, headers)


# --- The original files ---------------------------------------------------------------------------


def _document(store: Store, root: Path, link: re.Match[str], wanted: str) -> _Reply:
    """The file of a document, or the part of it that a PDF viewer asks for."""
    row = store.document(int(link[1]))
    if row is None or (link[2] and unquote(link[2]) != row["path"]):
        raise _Problem(HTTPStatus.NOT_FOUND, "Bu bağlantı eskimiş. Yeniden arayın.")
    missing = _Problem(
        HTTPStatus.NOT_FOUND,
        f"{row['path']} açılamadı. Taşınmış, silinmiş ya da okuma izni kaldırılmış olabilir; "
        "klasörü yeniden tarayın.",
    )
    # The path comes from the index, which can be forged, and the file can be a link by now.
    source = Path(os.path.realpath(source_file(root, row["path"])))
    if not source.is_relative_to(root):
        raise missing
    try:
        if row["kind"] != "pdf":
            return _text_reply(_note_page(source), "text/html")
        body = source.open("rb")
    except OSError as error:
        raise missing from error
    size = body.seek(0, os.SEEK_END)
    start, end = 0, size
    status = HTTPStatus.OK
    headers = {
        "Accept-Ranges": "bytes",
        "Content-Disposition": f"inline; filename*=UTF-8''{quote(source.name, safe='')}",
    }
    if part := _byte_range(wanted, size):
        start, end = part
        if start < end:
            status = HTTPStatus.PARTIAL_CONTENT
            headers["Content-Range"] = f"bytes {start}-{end - 1}/{size}"
        else:
            start = end = 0
            status = HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE
            headers["Content-Range"] = f"bytes */{size}"
    body.seek(start)
    return _Reply(body, end - start, "application/pdf", status, headers)


def _note_page(source: Path) -> str:
    """A note as it is, but with numbered lines, so that a link can lead to the cited one."""
    # Decoded and cut into lines in the same way as for the index.
    lines = html.escape(decode(source.read_bytes())).replace("\r\n", "\n").replace("\r", "\n")
    return _NOTE_PAGE.format(
        name=html.escape(source.name),
        lines="\n".join(
            f'<span id="satir-{number}">{line}</span>'
            for number, line in enumerate(lines.split("\n"), 1)
        ),
    )


def _byte_range(wanted: str, size: int) -> tuple[int, int] | None:
    """Start and end of a Range header; None if it is missing or not a single, sensible range."""
    match = re.fullmatch(r"bytes=(\d{0,18})-(\d{0,18})", wanted)
    if not match or match[0] == "bytes=-":
        return None
    first, last = match.groups()
    if not first:  # "-500": the last 500 bytes
        return max(0, size - int(last)), size
    if last and int(last) < int(first):
        return None
    return int(first), min(int(last) + 1, size) if last else size


# --- The API --------------------------------------------------------------------------------------


def _status(store: Store, _: dict[str, str]) -> dict[str, object]:
    return {
        "stats": store.stats(),
        "courses": [{"name": name, "documents": count} for name, count in store.courses()],
        "root": store.path.parents[1].name,
    }


def _topics(store: Store, params: dict[str, str]) -> list[dict[str, object]]:
    return topics_data(store.topics(params.get("ders")))


def _documents(store: Store, params: dict[str, str]) -> list[dict[str, object]]:
    rows = store.documents(params.get("ders"), params.get("konu") or None)
    return [document_data(row) for row in rows]


def _search(store: Store, params: dict[str, str]) -> dict[str, object]:
    started = time.perf_counter()
    query, topic = params.get("q", "").strip(), params.get("konu") or None
    course, kind = params.get("ders"), params.get("tur") or None
    if kind not in (None, "pdf", "md"):
        raise _Problem(HTTPStatus.BAD_REQUEST, "“tur” yalnızca pdf ya da md olabilir.")
    limit = _number(params, "limit", 20, highest=100)
    if topic and not query:
        hits = _passages(store, topic, limit, course, kind)
    else:
        hits = search(store, query, limit=limit, course=course, topic=topic, kind=kind)
    suggestion = suggest(store, query)
    return {
        "hits": [hit_data(hit) if query else {**hit_data(hit), "partial": False} for hit in hits],
        "suggestion": suggestion,
        "missing": missing(store, suggestion or query),
        "ms": round((time.perf_counter() - started) * 1000, 1),
    }


def _passages(
    store: Store, topic: str, limit: int, course: str | None, kind: str | None
) -> list[Hit]:
    """The passages of a topic: first those that name it, the best ones on top, then the others."""
    hits = search(store, topic, limit=limit, course=course, topic=topic, kind=kind)
    found = {hit.chunk.id for hit in hits}
    for chunk in store.chunks(topic=topic, course=course):
        if len(hits) == limit:
            break
        if chunk.id in found or kind not in (None, "pdf" if chunk.citation.page else "md"):
            continue
        snippet = textwrap.shorten(plain_text(chunk.text), _SNIPPET, placeholder="…")
        hits.append(Hit(chunk, 0, snippet, chunk.citation, store.topics_of_chunk(chunk.id)))
    return hits


def _summary(store: Store, params: dict[str, str]) -> dict[str, object]:
    count = _number(params, "cumle", 7, highest=30)
    try:
        summary = summarize(
            store, params.get("hedef", ""), sentences=count, course=params.get("ders")
        )
    except NotdizinError as error:
        raise _Problem(HTTPStatus.NOT_FOUND, str(error)) from error
    data = summary_data(summary)
    ids = {row["path"]: row["id"] for row in store.documents()}
    for sentence in data["sentences"]:
        for citation in sentence["citations"]:
            citation["document_id"] = ids.get(citation["path"])
    return data


def _number(params: dict[str, str], name: str, default: int, highest: int) -> int:
    text = params.get(name) or str(default)
    if not re.fullmatch(r"\d{1,4}", text) or not 1 <= int(text) <= highest:
        message = f"“{name}” 1 ile {highest} arasında bir sayı olmalı."
        raise _Problem(HTTPStatus.BAD_REQUEST, message)
    return int(text)


_API = {
    "/api/durum": _status,
    "/api/konular": _topics,
    "/api/belgeler": _documents,
    "/api/ara": _search,
    "/api/ozet": _summary,
}

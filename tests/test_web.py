import base64
import hashlib
import html
import json
import os
import queue
import re
import socket
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from html.parser import HTMLParser
from http.client import HTTPConnection
from typing import NamedTuple
from urllib.parse import quote

import pytest

from notdizin import web
from notdizin.indexer import INDEX_DIR, scan
from notdizin.models import NotdizinError

SECRET = "gizli günlük"

NOTES = {
    "analiz/türev.md": """\
---
tags: [türev]
---
# Türev

## Tanım

Türev, bir fonksiyonun anlık değişim hızıdır. Geometrik olarak teğetin eğimini verir.

## Zincir kuralı

Bileşke fonksiyonun türevi zincir kuralı ile bulunur. Önce dıştaki fonksiyonun türevi alınır.
""",
    "analiz/limit.md": """\
---
tags: [limit, vize]
---
# Limit

Limit, fonksiyonun bir noktaya yaklaşırken aldığı değerdir. Süreklilik limit ile tanımlanır.
""",
    "giriş.md": "# Giriş\n\nBu dönem iki ders var, notlar haftalık tutuluyor.\n",
}


class Reply(NamedTuple):
    status: int
    headers: dict
    body: bytes

    @property
    def text(self):
        return self.body.decode()

    @property
    def json(self):
        assert self.headers["Content-Type"] == "application/json; charset=utf-8"
        return json.loads(self.body)


def write(root, path, text):
    file = root / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text, encoding="utf-8")
    return file


def write_pdf(root, path, *pages):
    from reportlab.pdfgen.canvas import Canvas

    (root / path).parent.mkdir(parents=True, exist_ok=True)
    canvas = Canvas(str(root / path))
    for text in pages:
        canvas.drawString(72, 720, text)
        canvas.showPage()
    canvas.save()


def send(connection, path, method="GET", **headers):
    connection.request(method, quote(path, safe="/?=&%"), headers=headers)
    response = connection.getresponse()
    return Reply(response.status, dict(response.getheaders()), response.read())


def ask(port, path, method="GET", **headers):
    with closing(HTTPConnection("127.0.0.1", port, timeout=10)) as connection:
        return send(connection, path, method, **headers)


def document_id(port, path):
    return next(row["id"] for row in ask(port, "/api/belgeler").json if row["path"] == path)


def lines_of(note):
    """The lines that the page of a note shows."""
    spans = re.findall(r'<span id="satir-(\d+)">(.*)</span>', note.text)
    assert [int(number) for number, _ in spans] == list(range(1, len(spans) + 1))
    return [html.unescape(line) for _, line in spans]


def paths(hits):
    return {hit["citation"]["path"] for hit in hits}


@contextmanager
def running(root):
    server = web.create_server(root, 0)
    threading.Thread(target=server.serve_forever, args=[0.01], daemon=True).start()
    try:
        yield server.server_port
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture(scope="module")
def notes(tmp_path_factory):
    """A scanned folder, which the tests only read."""
    root = tmp_path_factory.mktemp("notlar") / "Ders Notları"
    for path, text in NOTES.items():
        write(root, path, text)
    (root / "fizik").mkdir()
    (root / "fizik/ışık.md").write_bytes("# Işık\n\nIşık gölge düşürür.\n".encode("cp1254"))
    write_pdf(root, "fizik/dalga.pdf", "Dalga boyu metre ile verilir.", "Frekans hertz iledir.")
    with pytest.MonkeyPatch.context() as patch:
        patch.delattr("__main__.__file__", raising=False)  # see test_indexer.py
        scan(root, ocr=False)
    return root


@pytest.fixture(scope="module")
def port(notes):
    """The server of this folder."""
    with running(notes) as port:
        yield port


@pytest.fixture
def root(tmp_path):
    """A scanned folder that a test may change."""
    folder = tmp_path / "Ders Notları"
    for path, text in NOTES.items():
        write(folder, path, text)
    scan(folder)
    return folder


# --- The page -------------------------------------------------------------------------------------


class Page(HTMLParser):
    """The scripts and styles of a page as a browser sees them, and all attributes."""

    def __init__(self, text):
        super().__init__()
        self.open, self.inline, self.attributes = "", [], []
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        self.attributes += attrs
        self.open = tag
        if tag in ("script", "style"):
            self.inline.append("")

    def handle_endtag(self, tag):
        self.open = ""

    def handle_data(self, data):
        if self.open in ("script", "style"):
            self.inline[-1] += data


def test_browser_accepts_the_scripts_and_styles_of_the_page(port):
    reply = ask(port, "/")
    page, policy = Page(reply.text), reply.headers["Content-Security-Policy"]
    assert len(page.inline) == 2
    for text in page.inline:
        digest = base64.b64encode(hashlib.sha256(text.encode()).digest()).decode()
        assert f"'sha256-{digest}'" in policy
    assert "unsafe" not in policy
    # The policy would switch these off without a word.
    assert not [name for name, _ in page.attributes if name == "style" or name.startswith("on")]


def test_page_loads_nothing_from_elsewhere_and_never_turns_text_into_html(port):
    page = Page(ask(port, "/").text)
    addresses = [value for name, value in page.attributes if name in ("src", "href", "action")]
    assert addresses
    assert all(re.match("/(?!/)|data:", address) for address in addresses)
    code = "".join(page.inline)
    assert not re.search(r"https?://|@import|url\(", code)
    assert not re.search(r"(inner|outer|adjacent)HTML|document\.write|\beval\(|Function\(", code)


def test_page_asks_only_for_what_the_server_has(port):
    names = set(re.findall(r'\bapi\("(\w+)"', ask(port, "/").text))
    assert names == {"durum", "konular", "belgeler", "ara", "ozet"}
    for name in names:
        assert ask(port, f"/api/{name}?hedef=türev").status == 200


# --- Who may read ---------------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/", "/api/durum", "/api/ara?q=türev", "/belge/1", "/yok"])
@pytest.mark.parametrize(
    "host",
    [
        "kotu.example",
        "kotu.example:8765",
        "127.0.0.1.kotu.example",
        "localhost.kotu.example:80",
        "127.0.0.1@kotu.example",
        "0.0.0.0",
        "",
    ],
)
def test_other_host_names_are_refused(port, path, host):
    reply = ask(port, path, Host=host)
    assert reply.status == 403
    assert reply.json == {"error": f"Notlar yalnızca http://127.0.0.1:{port}/ adresinden açılır."}


def test_request_without_host_is_refused(port):
    with closing(HTTPConnection("127.0.0.1", port, timeout=10)) as connection:
        connection.putrequest("GET", "/api/durum", skip_host=True)
        connection.endheaders()
        assert connection.getresponse().status == 403


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "LOCALHOST:{port}", "127.0.0.1:{port}"])
def test_own_names_are_accepted(port, host):
    assert ask(port, "/api/durum", Host=host.format(port=port)).status == 200


def test_listens_on_this_computer_only(notes):
    with closing(web.create_server(notes, 0).socket) as listening:
        assert listening.getsockname()[0] == "127.0.0.1"


def test_other_sites_can_neither_read_nor_embed(port):
    for path in ("/", "/api/durum", f"/belge/{document_id(port, 'fizik/dalga.pdf')}", "/yok"):
        headers = ask(port, path, Origin="https://kotu.example").headers
        assert "Access-Control-Allow-Origin" not in headers
        assert headers["Cross-Origin-Resource-Policy"] == "same-origin"
        assert headers["X-Content-Type-Options"] == "nosniff"
        assert headers["Referrer-Policy"] == "no-referrer"
        assert headers["Cache-Control"] == "no-store"
        assert "default-src 'none'" in headers["Content-Security-Policy"]
        assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE", "OPTIONS", "TRACE", "BLA"])
def test_nothing_can_be_changed(port, method):
    reply = ask(port, "/api/durum", method)
    assert reply.status == 405
    assert reply.headers["Allow"] == "GET, HEAD"
    assert reply.json == {"error": "Bu sunucudan yalnızca okunur."}


def test_body_of_a_refused_request_is_not_taken_for_the_next_one(port):
    hidden = b"GET /api/durum HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n"
    head = f"POST / HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: {len(hidden)}\r\n\r\n".encode()
    with closing(socket.create_connection(("127.0.0.1", port), timeout=10)) as connection:
        connection.sendall(head + hidden)
        answer = b""
        while block := connection.recv(65536):
            answer += block
    assert answer.count(b"HTTP/1.1 ") == 1


# --- HTTP -----------------------------------------------------------------------------------------


def test_head_answers_like_get_without_a_body(port):
    for path in ("/", "/api/durum", f"/belge/{document_id(port, 'fizik/dalga.pdf')}", "/yok"):
        get, head = ask(port, path), ask(port, path, "HEAD")
        assert head.status == get.status
        assert head.body == b""
        assert head.headers["Content-Length"] == str(len(get.body))


def test_one_connection_serves_many_requests(port):
    """An answer with a wrong length would shift all answers that follow."""
    pdf = f"/belge/{document_id(port, 'fizik/dalga.pdf')}"
    with closing(HTTPConnection("127.0.0.1", port, timeout=10)) as connection:
        expected = send(connection, "/api/durum").body
        line = connection.sock
        for path, method, headers, status in [
            ("/", "HEAD", {}, 200),
            ("/yok", "GET", {}, 404),
            (pdf, "GET", {"Range": "bytes=10-20"}, 206),
            (pdf, "HEAD", {"Range": "bytes=10-20"}, 206),
            (pdf, "GET", {"Range": "bytes=99999999-"}, 416),
            ("/api/ara?q=türev&limit=0", "GET", {}, 400),
            ("/api/ozet?hedef=zzz", "HEAD", {}, 404),
            ("/", "GET", {"Host": "kotu.example"}, 403),
        ]:
            assert send(connection, path, method, **headers).status == status
            assert send(connection, "/api/durum").body == expected
        assert connection.sock is line


def test_many_requests_at_once(port):
    requests = ["/api/ara?q=türev", "/api/konular", "/api/ozet?hedef=analiz/türev.md", "/belge/1"]
    expected = [ask(port, path).body for path in requests]

    def body(path):
        return re.sub(rb'"ms": [\d.]+', b"", ask(port, path).body)

    with ThreadPoolExecutor(16) as pool:
        answers = list(pool.map(body, requests * 20))
    assert answers == [re.sub(rb'"ms": [\d.]+', b"", answer) for answer in expected] * 20


# --- The API --------------------------------------------------------------------------------------


def test_status_names_courses_but_not_where_the_folder_is(port, notes):
    reply = ask(port, "/api/durum")
    assert reply.json["root"] == "Ders Notları"
    assert reply.json["stats"]["documents"] == 5
    assert {row["name"]: row["documents"] for row in reply.json["courses"]} == {
        "": 1,
        "analiz": 2,
        "fizik": 2,
    }
    assert str(notes.parent) not in reply.text


def test_documents_and_topics_by_course(port):
    def titles(query):
        return {row["title"] for row in ask(port, f"/api/belgeler{query}").json}

    assert titles("?ders=analiz") == {"Türev", "Limit"}
    assert titles("?ders=") == {"Giriş"}  # the files directly in the folder
    assert titles("?konu=limit") == {"Limit"}
    assert titles("?ders=fizik&konu=limit") == titles("?ders=yok") == set()
    topics = {row["label"] for row in ask(port, "/api/konular?ders=analiz").json}
    assert topics >= {"türev", "limit"}
    assert not topics & {row["label"] for row in ask(port, "/api/konular?ders=fizik").json}


def test_search_gives_the_place_of_every_hit(port):
    answer = ask(port, "/api/ara?q=zincir kuralı").json
    hit = answer["hits"][0]
    source = NOTES["analiz/türev.md"].splitlines()
    assert source[hit["citation"]["line"] - 1].startswith("Bileşke fonksiyonun türevi")
    assert hit["citation"]["path"] == "analiz/türev.md"
    assert hit["citation"]["heading"][-1] == "Zincir kuralı"
    assert hit["document_id"] == document_id(port, "analiz/türev.md")
    assert "\x02zincir\x03" in hit["snippet"]
    assert not hit["partial"]

    page = ask(port, "/api/ara?q=frekans").json["hits"][0]["citation"]
    assert (page["path"], page["page"]) == ("fizik/dalga.pdf", 2)
    assert "s. 2" in page["label"]


def test_search_filters(port):
    def found(query):
        return paths(ask(port, f"/api/ara?{query}").json["hits"])

    assert found("q=fonksiyon") == {"analiz/türev.md", "analiz/limit.md"}
    assert found("q=fonksiyon&konu=limit") == {"analiz/limit.md"}
    assert found("q=fonksiyon&ders=fizik") == set()
    assert found("q=verilir&tur=pdf") == {"fizik/dalga.pdf"}
    assert found("q=verilir&tur=md") == set()
    assert len(ask(port, "/api/ara?q=fonksiyon&limit=1").json["hits"]) == 1


def test_hits_with_only_some_of_the_words_say_so(port):
    answer = ask(port, "/api/ara?q=zincir frekans").json
    assert answer["hits"]
    assert all(hit["partial"] for hit in answer["hits"])
    assert answer["missing"] == []  # both words occur, but not together
    assert ask(port, "/api/ara?q=zincir fotosentez").json["missing"] == ["fotosentez"]


def test_typing_error_gives_a_suggestion(port):
    answer = ask(port, "/api/ara?q=geometirk").json
    assert answer["suggestion"] == "geometrik"
    assert paths(answer["hits"]) == {"analiz/türev.md"}


def test_topic_without_a_question_shows_all_its_passages(port):
    topics = ask(port, "/api/konular").json
    assert "vize" in {topic["label"] for topic in topics}  # a tag, the word is not in the text
    for topic in topics:
        hits = ask(port, f"/api/ara?konu={topic['label']}").json["hits"]
        assert len(hits) == topic["chunks"] > 0
        assert all(topic["label"] in hit["topics"] and not hit["partial"] for hit in hits)
    assert len(ask(port, "/api/ara?konu=türev&limit=1").json["hits"]) == 1
    assert ask(port, "/api/ara?konu=vize&tur=pdf").json["hits"] == []
    assert ask(port, "/api/ara").json["hits"] == []  # neither a topic nor a question


def test_turkish_letters_in_an_address_need_no_escapes(port):
    """Browsers escape them, curl does not."""
    with closing(socket.create_connection(("127.0.0.1", port), timeout=10)) as connection:
        request = "GET /api/belgeler?konu=türev HTTP/1.0\r\nHost: 127.0.0.1\r\n\r\n"
        connection.sendall(request.encode())
        answer = connection.makefile("rb").read()
    assert [row["title"] for row in json.loads(answer.partition(b"\r\n\r\n")[2])] == ["Türev"]


def test_every_sentence_of_a_summary_has_a_source_that_opens(port):
    answer = ask(port, "/api/ozet?hedef=analiz/türev.md&cumle=2").json
    assert len(answer["sentences"]) == 2
    for sentence in answer["sentences"]:
        assert sentence["citations"]
        for citation in sentence["citations"]:
            lines = lines_of(ask(port, f"/belge/{citation['document_id']}"))
            assert sentence["text"] in lines[citation["line"] - 1]


@pytest.mark.parametrize(
    ("path", "problem"),
    [
        ("/api/ara?q=türev&limit=0", "“limit” 1 ile 100 arasında bir sayı olmalı."),
        ("/api/ara?q=türev&limit=101", "“limit” 1 ile 100 arasında bir sayı olmalı."),
        ("/api/ara?q=türev&limit=-5", "“limit” 1 ile 100 arasında bir sayı olmalı."),
        ("/api/ara?q=türev&limit=²", "“limit” 1 ile 100 arasında bir sayı olmalı."),
        ("/api/ara?q=türev&limit=" + "9" * 5000, "“limit” 1 ile 100 arasında bir sayı olmalı."),
        ("/api/ozet?hedef=türev&cumle=on", "“cumle” 1 ile 30 arasında bir sayı olmalı."),
        ("/api/ara?q=türev&tur=exe", "“tur” yalnızca pdf ya da md olabilir."),
    ],
)
def test_senseless_parameters(port, path, problem):
    reply = ask(port, path)
    assert (reply.status, reply.json) == (400, {"error": problem})


@pytest.mark.parametrize("query", ['"', "AND OR NOT", "a*", "%00", "%ff", "x" * 5000, "'; --", "("])
def test_strange_questions_are_no_errors(port, query):
    assert ask(port, f"/api/ara?q={query}").status == 200


def test_summary_of_nothing_explains_itself(port):
    reply = ask(port, "/api/ozet?hedef=zzz")
    assert reply.status == 404
    assert "zzz" in reply.json["error"]


# --- The original files ---------------------------------------------------------------------------


def test_note_is_shown_with_numbered_lines(port):
    reply = ask(port, f"/belge/{document_id(port, 'analiz/türev.md')}")
    assert lines_of(reply) == NOTES["analiz/türev.md"].split("\n")
    assert reply.headers["Content-Type"] == "text/html; charset=utf-8"
    assert "<title>türev.md</title>" in reply.text


def test_nothing_in_a_note_becomes_part_of_the_page(root):
    lines = ["# Not", "", "<script>alert(1)</script> </pre> {lines} &lt;", '<img src="x">', "Son"]
    (root / ("<b>&.md" if os.name != "nt" else "&.md")).write_bytes("\r\n".join(lines).encode())
    (root / "eski.md").write_bytes("\r".join(lines).encode())  # the line breaks of old Macs
    scan(root)
    with running(root) as port:
        for row in ask(port, "/api/belgeler").json:
            if "/" not in row["path"] and row["path"] != "giriş.md":
                reply = ask(port, f"/belge/{row['id']}")
                assert lines_of(reply) == lines
                assert not re.search(r"<(?!/?(?:!doctype|meta|title|style|pre|span)\b)", reply.text)
                assert "default-src 'none'" in reply.headers["Content-Security-Policy"]
                assert "script-src" not in reply.headers["Content-Security-Policy"]


def test_link_from_before_a_scan_does_not_open_another_document(root):
    with running(root) as port:
        links = {row["path"]: f"/belge/{row['id']}" for row in ask(port, "/api/belgeler").json}
        write(root, "analiz/100%25 #1.md", "# Alıştırma\n\n" + "Uzun bir not. " * 50)
        scan(root, force=True)  # gives out new numbers, the first one to the biggest file
        for path, link in links.items():
            reply = ask(port, f"{link}/{quote(path)}")
            assert reply.status == 404 or lines_of(reply) == NOTES[path].split("\n")
        assert any(
            lines_of(ask(port, link)) != NOTES[path].split("\n") for path, link in links.items()
        )
        for row in ask(port, "/api/belgeler").json:
            reply = ask(port, f"/belge/{row['id']}/{quote(row['path'])}")
            text = (root / row["path"]).read_text(encoding="utf-8")
            assert lines_of(reply) == text.split("\n")


def test_note_in_an_old_encoding_is_readable(port):
    reply = ask(port, f"/belge/{document_id(port, 'fizik/ışık.md')}")
    assert lines_of(reply) == ["# Işık", "", "Işık gölge düşürür.", ""]


@pytest.mark.parametrize(
    ("wanted", "part"),
    [
        (None, None),
        ("bytes=0-99", slice(0, 100)),
        ("bytes=100-", slice(100, None)),
        ("bytes=-100", slice(-100, None)),
        ("bytes=0-99999999", slice(0, None)),
        ("bytes=-99999999", slice(0, None)),
        ("bytes=5-4", None),  # what makes no sense is ignored
        ("bytes=-", None),
        ("bytes=0-1,5-6", None),
        ("seiten=1-2", None),
    ],
)
def test_pdf_whole_or_in_parts(port, notes, wanted, part):
    content = (notes / "fizik/dalga.pdf").read_bytes()
    headers = {"Range": wanted} if wanted else {}
    reply = ask(port, f"/belge/{document_id(port, 'fizik/dalga.pdf')}", **headers)
    assert reply.headers["Content-Type"] == "application/pdf"
    assert reply.headers["Accept-Ranges"] == "bytes"
    assert reply.body == content[part or slice(None)]
    if part:
        first = len(content) - len(content[part]) if part.stop is None else part.start
        last = first + len(content[part]) - 1
        assert reply.status == 206
        assert reply.headers["Content-Range"] == f"bytes {first}-{last}/{len(content)}"
    else:
        assert reply.status == 200
        assert "Content-Range" not in reply.headers


@pytest.mark.parametrize("wanted", ["bytes=99999999-", "bytes=-0"])
def test_part_behind_the_end_of_a_pdf(port, notes, wanted):
    size = (notes / "fizik/dalga.pdf").stat().st_size
    reply = ask(port, f"/belge/{document_id(port, 'fizik/dalga.pdf')}", Range=wanted)
    assert (reply.status, reply.body) == (416, b"")
    assert reply.headers["Content-Range"] == f"bytes */{size}"


@pytest.mark.parametrize(
    "path",
    [
        "/belge",
        "/belge/",
        "/belge/0",
        "/belge/999",
        "/belge/-1",
        "/belge/1/",
        "/belge/" + "9" * 40,
        "/belge/1/yok.md",
        "/belge/analiz/türev.md",
        "/belge/../giriş.md",
        "/belge/%2e%2e%2fgiriş.md",
        "/analiz/",
        "/analiz/türev.md",
        "/_notdizin/index.db",
        "/web.py",
        "/api",
        "/api/",
        "/api/yok",
    ],
)
def test_there_is_nothing_else_to_find(port, path):
    reply = ask(port, path)
    assert reply.status == 404
    assert set(reply.json) == {"error"}


@pytest.fixture
def outside(root):
    """A file next to the folder, which is nobody's business."""
    return write(root.parent, "günlük.md", SECRET)


@pytest.mark.parametrize(
    "forged", ["../günlük.md", "{outside}", "analiz/../../günlük.md", "..", "analiz"]
)
def test_forged_index_does_not_open_other_files(root, outside, forged):
    with closing(sqlite3.connect(root / INDEX_DIR / "index.db")) as database, database:
        database.execute(
            "UPDATE documents SET path = ? WHERE path = 'giriş.md'",
            [forged.format(outside=outside)],
        )
    with running(root) as port:
        answers = [ask(port, f"/belge/{number}") for number in (1, 2, 3)]
    assert sorted(answer.status for answer in answers) == [200, 200, 404]
    assert not any(SECRET in answer.text for answer in answers)


def test_note_that_has_become_a_link_to_another_place_is_not_opened(root, outside):
    note = root / "giriş.md"
    note.unlink()
    try:
        note.symlink_to(outside)
    except OSError:
        pytest.skip("no links without special rights on Windows")
    with running(root) as port:
        reply = ask(port, f"/belge/{document_id(port, 'giriş.md')}")
    assert reply.status == 404
    assert SECRET not in reply.text


def test_deleted_file_explains_what_to_do(root):
    (root / "giriş.md").unlink()
    with running(root) as port:
        number = document_id(port, "giriş.md")
        reply = ask(port, f"/belge/{number}")
        in_a_tab = ask(port, f"/belge/{number}", Accept="text/html,*/*")
    assert reply.status == in_a_tab.status == 404
    assert "yeniden tarayın" in reply.json["error"]
    assert str(root) not in reply.text
    assert in_a_tab.text == reply.json["error"]  # not JSON, a person is looking at it
    assert in_a_tab.headers["Content-Type"] == "text/plain; charset=utf-8"


# --- While the server is running ------------------------------------------------------------------


def test_scan_shows_up_without_a_restart(root):
    with running(root) as port:
        assert ask(port, "/api/ara?q=entropi").json["hits"] == []
        write(root, "fizik/ısı.md", "# Isı\n\nEntropi her zaman artar.\n")
        (root / "giriş.md").unlink()
        scan(root)
        assert paths(ask(port, "/api/ara?q=entropi").json["hits"]) == {"fizik/ısı.md"}
        assert ask(port, "/api/ara?q=haftalık").json["hits"] == []
        scan(root, force=True)  # makes a new index
        assert paths(ask(port, "/api/ara?q=entropi").json["hits"]) == {"fizik/ısı.md"}


def test_missing_index_is_no_dead_end(root):
    index = root / INDEX_DIR / "index.db"
    with running(root) as port:
        index.rename(index.with_suffix(".old"))
        reply = ask(port, "/api/durum")
        assert reply.status == 503
        assert "notdizin tara" in reply.json["error"]
        assert ask(port, "/").status == 200
        index.with_suffix(".old").rename(index)
        assert ask(port, "/api/durum").status == 200


def test_unexpected_error_is_told_in_the_terminal_only(port, monkeypatch, capsys):
    def broken(*_):
        raise RuntimeError("/Users/ayşe/gizli")

    monkeypatch.setitem(web._API, "/api/durum", broken)
    reply = ask(port, "/api/durum")
    assert reply.status == 500
    assert "gizli" not in reply.text
    assert "RuntimeError" not in reply.text
    assert "RuntimeError: /Users/ayşe/gizli" in capsys.readouterr().err


def test_nobody_reads_in_the_terminal_what_was_searched(port, capsys):
    ask(port, "/api/ara?q=sınav kaygısı")
    ask(port, "/api/ara?q=sınav kaygısı", "POST")
    assert capsys.readouterr() == ("", "")


def test_closed_tab_is_no_error(port, monkeypatch, capsys):
    handlers, gone = queue.Queue(), threading.Event()

    def late(*_):
        handlers.put(threading.current_thread())
        gone.wait(10)
        return "x" * 10_000_000

    monkeypatch.setitem(web._API, "/api/durum", late)
    with closing(socket.create_connection(("127.0.0.1", port))) as connection:
        connection.sendall(b"GET /api/durum HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        handler = handlers.get(timeout=10)
    gone.set()
    handler.join(10)
    assert not handler.is_alive()
    assert capsys.readouterr() == ("", "")


# --- Starting and stopping ------------------------------------------------------------------------


def test_used_port_leads_to_a_free_one(notes, port):
    with pytest.raises(NotdizinError, match=f"{port} numaralı port dolu.*--port {port + 1}"):
        web.create_server(notes, port)


def test_impossible_port(notes):
    with pytest.raises(NotdizinError, match="65535"):
        web.create_server(notes, 70000)


def test_folder_without_an_index(tmp_path):
    with pytest.raises(NotdizinError, match="notdizin tara"):
        web.create_server(tmp_path, 0)


def test_serve_opens_the_browser_and_ends_with_ctrl_c(notes, monkeypatch, capsys):
    opened = queue.Queue()
    monkeypatch.setattr(web.webbrowser, "open", opened.put)

    def until_ctrl_c(server):
        raise KeyboardInterrupt

    monkeypatch.setattr(web._Server, "serve_forever", until_ctrl_c)
    web.serve(notes, port=0)
    address = opened.get(timeout=10)
    assert address in capsys.readouterr().out
    used = int(address.rstrip("/").rpartition(":")[2])
    web.create_server(notes, used).server_close()  # the port is free again

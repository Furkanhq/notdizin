import os
import sqlite3
import subprocess
import sys
import threading
import unicodedata
from contextlib import closing
from itertools import cycle

import pytest

from notdizin import store as store_module
from notdizin.models import Chunk, Document, NotdizinError, Page
from notdizin.store import Store, delete_database


@pytest.fixture
def path(tmp_path):
    return tmp_path / "Ders Notları" / "_notdizin" / "index.db"


@pytest.fixture
def store(path):
    with Store(path) as opened:
        yield opened


def save(store, path, *texts, title="Not", headings=(("Bölüm",),), tags=(), warnings=(), **changes):
    """Save a document with one chunk (and, for a PDF, one page) per text."""
    kind = "pdf" if path.endswith(".pdf") else "md"
    places = [(i, None) if kind == "pdf" else (None, [4 * i]) for i in range(1, len(texts) + 1)]
    chunks = [
        Chunk(i, heading, text, page, lines)
        for i, (text, (page, lines), heading) in enumerate(zip(texts, places, cycle(headings)))
    ]
    pages = [Page(page, text) for text, (page, _) in zip(texts, places, strict=True)]
    details = {
        "course": path.split("/")[0] if "/" in path else "",
        "sha256": "0" * 64,
        "size": 100,
        "mtime_ns": 1_765_000_000_000_000_000,
        "candidates": {},
    }
    document = Document(title, kind, pages, list(tags), list(warnings))
    return store.save_document(path, document, chunks, **(details | changes))


def paths(rows):
    return [row["path"] for row in rows]


def found(store, query, **options):
    """The texts that a full-text query returns, best first."""
    chunks = store.chunks_by_ids(chunk_id for chunk_id, _ in store.match(query, **options))
    return [chunk.text for chunk in chunks]


def assert_search_index_in_sync(path):
    """Every chunk has exactly one full-text row and the full-text index is sound."""
    with closing(sqlite3.connect(path)) as db:
        chunks = db.execute("SELECT id FROM chunks ORDER BY id").fetchall()
        assert db.execute("SELECT rowid FROM chunks_fts ORDER BY rowid").fetchall() == chunks
        db.execute("INSERT INTO chunks_fts (chunks_fts) VALUES ('integrity-check')")
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


# --- documents and chunks ---------------------------------------------------------------------


def test_text_and_source_survive_unchanged(store):
    text = "IŞIK hızı: $c = 3\\cdot10^8$\n\n| ğ | ü |\n|---|---|\n| “şöyle” | ﬁ 😀 |"
    pdf = save(store, "Fizik/ışık.pdf", "ilk", text, title="Optik", headings=[("Işık", "Kırılma")])
    note = save(store, "özet.md", "ilk", "ikinci")

    second = store.chunks(document_id=pdf)[1]
    assert second.text == text
    assert second.title == "Optik"
    assert second.citation.heading == ("Işık", "Kırılma")
    assert second.citation.label() == "Fizik/ışık.pdf, s. 2 › Kırılma"
    assert store.chunks(document_id=note)[1].citation.label() == "özet.md, satır 8 › Bölüm"


def test_document_row_has_decoded_lists_and_counts(store):
    pdf = save(store, "a/1.pdf", "bir iki", "üç", tags=["Optik"], warnings=["2. sayfa okunamadı"])
    note = save(store, "b.md", "dört beş altı")

    row = store.document(pdf)
    assert (row["kind"], row["course"], row["page_count"], row["word_count"]) == ("pdf", "a", 2, 3)
    assert row["warnings"] == ["2. sayfa okunamadı"]
    assert row["author_tags"] == row["topics"] == ["Optik"]
    assert (store.document(note)["page_count"], store.document(note)["topics"]) == (0, [])
    assert store.document(99) is None
    assert store.stats() == {
        "documents": 2,
        "chunks": 3,
        "topics": 1,
        "pages": 2,
        "words": 6,
        "warnings": 1,
    }


def test_saving_again_replaces_the_content_but_keeps_the_id(store, path):
    first = save(store, "a.pdf", "eski kuantum", "eski", "eski", tags=["Eskimiş"])
    save(store, "b.pdf", "komşu kuantum")
    again = save(store, "a.pdf", "yeni", title="Yeni Başlık")

    assert again == first
    assert [chunk.text for chunk in store.chunks(document_id=first)] == ["yeni"]
    assert store.document(first)["title"] == "Yeni Başlık"
    assert found(store, "kuantum") == ["komşu kuantum"]
    assert store.topics() == []
    assert_search_index_in_sync(path)


def test_deleting_leaves_nothing_behind(store, path):
    save(store, "a.pdf", "türev", "integral", title="Silinecek", tags=["Analiz"])
    store.delete_document("a.pdf")
    store.save_topics({})

    with closing(sqlite3.connect(path)) as db:
        for table in ("documents", "chunks", "topics", "document_topics", "chunk_topics"):
            assert db.execute(f"SELECT COUNT(*) FROM {table}").fetchone() == (0,), table
    assert_search_index_in_sync(path)


def test_id_of_a_deleted_document_is_not_given_away(store):
    old = save(store, "a.pdf", "bir")
    store.delete_document("a.pdf")
    assert save(store, "b.pdf", "iki") != old


@pytest.mark.parametrize("interruption", [KeyboardInterrupt, ValueError])
def test_interrupted_save_keeps_the_previous_version(store, path, interruption):
    doc_id = save(store, "a.pdf", "eski kuantum", "eski")

    def broken_chunks():
        yield Chunk(0, (), "yeni", 1)
        raise interruption

    with pytest.raises(interruption):
        store.save_document(
            "a.pdf",
            Document("Yeni", "pdf", [Page(1, "yeni")]),
            broken_chunks(),
            course="",
            sha256="1",
            size=1,
            mtime_ns=1,
            candidates={},
        )
    assert store.document(doc_id)["title"] == "Not"
    assert found(store, "kuantum") == ["eski kuantum"]
    assert found(store, "yeni") == []
    assert_search_index_in_sync(path)
    save(store, "b.pdf", "sonraki belge")  # the store is still usable


def test_full_disk_is_reported_and_loses_nothing(store, path):
    save(store, "a.pdf", "ilk belge")
    store._db.execute("PRAGMA max_page_count = 60")
    with pytest.raises(NotdizinError, match="yer kalmadı"):
        save(store, "b.pdf", *(f"uzun metin {i} " * 50 for i in range(500)))
    assert paths(store.documents()) == ["a.pdf"]
    assert_search_index_in_sync(path)


def test_file_name_that_is_not_unicode_is_refused(store):
    with pytest.raises(NotdizinError, match="geçersiz karakter"):
        save(store, "notlar\udcfd.pdf", "metin")  # what os.walk gives for a Latin-5 name
    assert store.documents() == []


def test_files_known_to_the_indexer(store):
    doc_id = save(store, "a.pdf", "metin", sha256="ab", size=5, mtime_ns=2**60, candidates={"x": 1})
    assert store.known_files() == {"a.pdf": (doc_id, 5, 2**60, "ab")}
    store.touch_document(doc_id, 6, 2**60 + 1)
    assert store.known_files() == {"a.pdf": (doc_id, 6, 2**60 + 1, "ab")}
    assert store.all_candidates() == {doc_id: {"x": 1}}


def test_natural_order_with_files_of_the_root_folder_last(store):
    for name in ("Analiz/hafta10.pdf", "bilgi.md", "Analiz/hafta2.pdf", "Çizge/1.pdf"):
        save(store, name, f"birinci {name}", f"ikinci {name}")
    expected = ["Analiz/hafta2.pdf", "Analiz/hafta10.pdf", "Çizge/1.pdf", "bilgi.md"]
    assert paths(store.documents()) == expected
    assert [chunk.text for chunk in store.chunks()] == [
        f"{place} {name}" for name in expected for place in ("birinci", "ikinci")
    ]
    assert store.courses() == [("Analiz", 2), ("Çizge", 1), ("", 1)]


def test_refresh_stays_pending_until_it_is_done(path):
    with Store(path) as store:
        assert store.needs_refresh()  # a new index, nothing has been scanned
        store.mark_refreshed()
        save(store, "a.pdf", "metin")
        store.save_topics({})
        assert store.needs_refresh()
    with Store(path) as store:  # the scan was interrupted before mark_refreshed()
        assert store.needs_refresh()
        store.mark_refreshed()
        assert not store.needs_refresh()
        store.delete_document("a.pdf")
        assert store.needs_refresh()


# --- filters ----------------------------------------------------------------------------------


@pytest.fixture
def library(store):
    """Four documents that all contain "limit"; only some of them have it as a topic."""
    ids = {
        name: save(store, name, f"limit tanımı {name}", "başka bir konu: integral")
        for name in ("Analiz/1.pdf", "Analiz/2.md", "Olasılık/1.pdf", "kök.md")
    }
    store.save_topics(
        {
            ids["Analiz/1.pdf"]: [("limit", 0.9), ("integral", 0.5)],
            ids["Analiz/2.md"]: [("integral", 1.0)],
            ids["Olasılık/1.pdf"]: [("limit", 0.7)],
        }
    )
    return store


@pytest.mark.parametrize(
    ("filters", "expected"),
    [
        ({}, ["Analiz/1.pdf", "Analiz/2.md", "kök.md", "Olasılık/1.pdf"]),
        ({"course": "Analiz"}, ["Analiz/1.pdf", "Analiz/2.md"]),
        ({"course": ""}, ["kök.md"]),
        ({"kind": "md"}, ["Analiz/2.md", "kök.md"]),
        ({"topic": "limit"}, ["Analiz/1.pdf", "Olasılık/1.pdf"]),
        ({"path": "Analiz/2.md"}, ["Analiz/2.md"]),
        ({"course": "Analiz", "topic": "limit"}, ["Analiz/1.pdf"]),
        ({"course": "Analiz", "topic": "limit", "kind": "pdf"}, ["Analiz/1.pdf"]),
        ({"course": "Analiz", "topic": "limit", "path": "Analiz/1.pdf"}, ["Analiz/1.pdf"]),
        ({"course": "Analiz", "kind": "md", "topic": "limit"}, []),
        ({"course": "Analiz", "path": "Olasılık/1.pdf"}, []),
        ({"course": "yok"}, []),
        ({"topic": "yok"}, []),
    ],
)
def test_search_filters_can_be_combined(library, filters, expected):
    texts = found(library, "limit", **filters)
    assert sorted(texts) == sorted(f"limit tanımı {name}" for name in expected)


def test_chunk_filters_can_be_combined(library):
    def texts(**filters):
        return [chunk.text for chunk in library.chunks(**filters)]

    assert texts(topic="limit") == ["limit tanımı Analiz/1.pdf", "limit tanımı Olasılık/1.pdf"]
    assert texts(topic="limit", course="Olasılık") == ["limit tanımı Olasılık/1.pdf"]
    assert texts(course="") == ["limit tanımı kök.md", "başka bir konu: integral"]
    assert paths(library.documents(topic="integral", course="Analiz")) == [
        "Analiz/1.pdf",
        "Analiz/2.md",
    ]


@pytest.mark.parametrize("typed", ["Olasılık", "OLASILIK", "olasilik"])
def test_course_is_found_however_it_is_typed(library, typed):
    assert paths(library.documents(course=typed)) == ["Olasılık/1.pdf"]


def test_course_of_a_folder_with_a_decomposed_name(store):
    save(store, unicodedata.normalize("NFD", "Türev Çözümleri/1.pdf"), "metin")
    assert len(store.documents(course="Türev Çözümleri")) == 1


# --- topics -----------------------------------------------------------------------------------


def test_author_tags_cover_the_document_and_automatic_topics_their_mentions(store):
    doc_id = save(store, "a.pdf", "Türev tanımı", "Limit tanımı", tags=["Analiz"])
    store.save_topics({doc_id: [("limit", 0.4), ("türev", 0.8)]})

    first, second = store.chunks(document_id=doc_id)
    assert store.topics_of_chunk(first.id) == ["Analiz", "türev"]
    assert store.topics_of_chunk(second.id) == ["Analiz", "limit"]
    assert store.document(doc_id)["topics"] == ["Analiz", "türev", "limit"]


def test_main_heading_is_not_a_mention_in_every_section(store):
    main = "Limit, Türev ve Süreklilik"
    doc_id = save(
        store,
        "a.pdf",
        "Önsöz",
        "Bu derste üç konu var.",
        "Dıştakinin türevi alınır.",
        "Sol ve sağ değerler eşit olmalı.",
        headings=[(), (main,), (main, "Zincir kuralı"), (main, "Limit tanımı")],
    )
    store.save_topics({doc_id: [("türev", 1.0), ("limit", 0.9), ("süreklilik", 0.5)]})

    def pages(topic):
        return [chunk.citation.page for chunk in store.chunks(topic=topic)]

    assert pages("türev") == [3]
    assert pages("limit") == [4]
    assert pages("süreklilik") == [1, 2, 3, 4]  # only in the main heading: the whole document


def test_new_topics_replace_the_automatic_ones_only(store):
    tagged = save(store, "a.pdf", "türev ve limit", tags=["Analiz"])
    other = save(store, "b.pdf", "türev ve limit")
    assert [label for label, _, _ in store.topics()] == ["Analiz"]  # visible during the scan
    store.save_topics({tagged: [("türev", 0.9)], other: [("türev", 0.9)]})
    store.save_topics({tagged: [("limit", 0.9)]})

    assert store.topics() == [("Analiz", 1, 1), ("limit", 1, 1)]
    assert store.document(other)["topics"] == []
    assert store.stats()["topics"] == 2


def test_later_scans_give_the_same_topics_as_a_fresh_index(tmp_path):
    def scan(store, texts, topics):
        for path, chunks in texts.items():
            save(store, path, *chunks)
        ids = {path: known[0] for path, known in store.known_files().items()}
        store.save_topics(
            {ids[path]: [(label, 0.5) for label in labels] for path, labels in topics.items()}
        )

    def linked(store, topic):
        return [(chunk.citation.path, chunk.citation.page) for chunk in store.chunks(topic=topic)]

    def result(store):
        return store.topics(), {label: linked(store, label) for label, _, _ in store.topics()}

    with Store(tmp_path / "grown.db") as grown, Store(tmp_path / "fresh.db") as fresh:
        b, c = ["limit", "integral"], ["türev", "limit"]
        scan(
            grown,
            {"a.pdf": ["limit", "türev"], "b.pdf": b, "c.pdf": c},
            {"a.pdf": ["limit", "türev"], "b.pdf": ["limit"], "c.pdf": ["limit", "türev"]},
        )
        # Only the text of a.pdf changes. b.pdf gains a topic, c.pdf loses one that a.pdf keeps.
        topics = {"a.pdf": ["limit"], "b.pdf": ["limit", "integral"], "c.pdf": ["türev"]}
        scan(grown, {"a.pdf": ["başka", "türev", "limit"]}, topics)
        scan(fresh, {"a.pdf": ["başka", "türev", "limit"], "b.pdf": b, "c.pdf": c}, topics)
        assert result(grown) == result(fresh)
        assert linked(grown, "limit") == [("a.pdf", 3), ("b.pdf", 1)]


def test_topic_is_found_by_an_inflected_form(store):
    doc_id = save(store, "a.pdf", "türev alma kuralları")
    store.save_topics({doc_id: [("türev", 1.0)]})
    for typed in ("türev", "Türevler", "TÜREV", "turev"):
        assert paths(store.documents(topic=typed)) == ["a.pdf"], typed
        assert len(store.chunks(topic=typed)) == 1, typed


def test_tag_without_letters_is_not_a_topic(store):
    doc_id = save(store, "a.pdf", "metin", tags=["💡", "Optik"])
    assert store.document(doc_id)["topics"] == ["Optik"]
    assert store.documents(topic="💡") == []


def test_author_decides_the_spelling_of_a_shared_topic(store):
    automatic = save(store, "a.pdf", "türev alma")
    tagged = save(store, "b.pdf", "giriş", "türev alma", tags=["Türev"])
    store.save_topics({automatic: [("türev", 0.9)], tagged: [("türev", 0.9)]})

    assert store.topics() == [("Türev", 2, 3)]
    assert store.document(automatic)["topics"] == store.document(tagged)["topics"] == ["Türev"]


def test_topic_counts_by_course(library):
    assert library.topics() == [("integral", 2, 2), ("limit", 2, 2)]
    assert library.topics("Olasılık") == [("limit", 1, 1)]
    assert library.topics("yok") == []


# --- search -----------------------------------------------------------------------------------


def test_index_holds_folded_words(store):
    save(store, "a.pdf", "IŞIK Işığın Türkiye'nin İĞNE")
    for query in ("isik", "isigin", "turkiye", "igne", "isi*", '"isik isigin"'):
        assert len(store.match(query)) == 1, query


def test_weights_decide_between_title_heading_and_body(store):
    save(store, "gövde.pdf", "entropi")
    save(store, "başlık.pdf", "metin", headings=[("Entropi",)])
    save(store, "ad.pdf", "metin", title="Entropi")

    def order(*weights):
        ids = [chunk_id for chunk_id, _ in store.match("entropi", weights=weights)]
        return [chunk.citation.path for chunk in store.chunks_by_ids(ids)]

    assert order(1.0, 1.0, 50.0)[0] == "gövde.pdf"
    assert order(50.0, 1.0, 1.0)[0] == "ad.pdf"
    assert order(1.0, 50.0, 1.0)[0] == "başlık.pdf"
    ranks = [rank for _, rank in store.match("entropi", weights=(50.0, 5.0, 1.0))]
    assert ranks == sorted(ranks) and ranks[-1] < 0
    assert len(store.match("entropi", limit=2)) == 2


def test_malformed_query_is_a_bug_and_not_hidden(store):
    save(store, "a.pdf", "türev")
    with pytest.raises(sqlite3.OperationalError):
        store.match('"türev')


def test_chunks_by_ids_keeps_the_order_and_skips_removed_ones(store):
    save(store, "a.pdf", "bir", "iki", "üç")
    ids = {chunk.text: chunk.id for chunk in store.chunks()}
    chunks = store.chunks_by_ids([ids["üç"], 999, ids["bir"]])
    assert [chunk.text for chunk in chunks] == ["üç", "bir"]
    assert store.chunks_by_ids([]) == []


# --- several processes, interruptions, broken files -------------------------------------------


def test_reader_sees_whole_documents_while_a_scan_writes(path):
    versions = {"eski": 3, "yeni": 40}
    with Store(path) as store:
        save(store, "a.pdf", *["eski"] * 3)
    written, enough = [], threading.Event()

    def scan():
        with Store(path) as writer:
            while not enough.is_set():
                for text, count in versions.items():
                    written.append(save(writer, "a.pdf", *[text] * count))

    thread = threading.Thread(target=scan)
    thread.start()
    try:
        for _ in range(40):
            with Store(path, readonly=True) as reader:
                texts = [chunk.text for chunk in reader.chunks()]
            assert texts == [texts[0]] * versions[texts[0]]
    finally:
        enough.set()
        thread.join()
    assert len(written) > 2


KILLED_SCAN = """
import sys, time
from pathlib import Path
from notdizin.store import Store

store = Store(Path(sys.argv[1]))
store._db.execute("PRAGMA cache_spill = 1")  # worst moment: the file is already half overwritten
store._db.execute("PRAGMA cache_size = 1")
store._db.execute("BEGIN IMMEDIATE")
store._db.execute("UPDATE chunks SET text = 'yarım'")
print("writing", flush=True)
time.sleep(60)
"""


def test_index_is_readable_after_a_scan_was_killed(path):
    texts = [f"sağlam {i} " * 100 for i in range(200)]
    with Store(path) as store:
        save(store, "a.pdf", *texts)
    before = path.read_bytes()
    scan = subprocess.Popen([sys.executable, "-c", KILLED_SCAN, path], stdout=subprocess.PIPE)
    scan.stdout.readline()
    scan.kill()
    scan.communicate()
    assert path.read_bytes() != before

    with Store(path, readonly=True) as store:
        assert [chunk.text for chunk in store.chunks()] == texts


def test_second_writer_is_told_to_wait(path, monkeypatch):
    with Store(path) as first:
        monkeypatch.setattr(store_module, "_BUSY_SECONDS", 0.01)
        with Store(path) as second, first._transaction():
            with pytest.raises(NotdizinError, match="kullanılıyor"):
                save(second, "a.pdf", "metin")
            assert second.documents() == []  # reading still works


def test_readonly_store_never_writes(path):
    with pytest.raises(NotdizinError, match="Klasör yerinde yok"):
        Store(path, readonly=True)
    path.parents[1].mkdir(parents=True)
    with pytest.raises(NotdizinError, match="henüz taranmamış"):
        Store(path, readonly=True)
    assert not path.parent.exists()

    with Store(path) as store:
        save(store, "a.pdf", "metin")
    with Store(path, readonly=True) as reader:
        with pytest.raises(NotdizinError, match="yazma izni yok"):
            reader.delete_document("a.pdf")
        assert paths(reader.documents()) == ["a.pdf"]


def test_write_protected_index_can_be_read(path):
    with Store(path) as store:
        save(store, "a.pdf", "metin")
    path.chmod(0o444)
    path.parent.chmod(0o555)
    try:
        with Store(path, readonly=True) as reader:
            assert found(reader, "metin") == ["metin"]
    finally:
        path.parent.chmod(0o755)
        path.chmod(0o644)


@pytest.mark.parametrize("version", ["0", "999", None])
def test_index_of_another_version_is_rebuilt_by_a_scan(path, version):
    with Store(path) as store:
        save(store, "a.pdf", "eski kuantum", tags=["Eski"])
    with closing(sqlite3.connect(path)) as db:
        if version:
            db.execute("UPDATE meta SET value = ? WHERE key = 'schema_version'", (version,))
        else:
            db.execute("DROP TABLE meta")
        db.execute("CREATE TABLE gelecekten_gelen (x REFERENCES documents (id))")
        db.commit()

    with pytest.raises(NotdizinError, match="yeniden tarayın"):
        Store(path, readonly=True)
    with Store(path) as store:
        assert store.documents() == store.match("kuantum") == []
        save(store, "a.pdf", "yeni")
    with Store(path, readonly=True) as store:
        assert found(store, "yeni") == ["yeni"]
    assert_search_index_in_sync(path)


def overwrite(path, start, content):
    with path.open("r+b") as file:
        file.seek(start)
        file.write(content)


def replace(path, old, new):
    content = path.read_bytes()
    assert old in content
    path.write_bytes(content.replace(old, new))


DAMAGE = {
    "not a database": lambda path: path.write_bytes(b"bu bir dizin degil\n" * 500),
    "pages overwritten": lambda path: overwrite(path, 8192, b"\xa5" * (path.stat().st_size - 8192)),
    "cut off": lambda path: os.truncate(path, path.stat().st_size // 2),
    "text is not UTF-8": lambda path: replace(path, b"metin 7 ", b"metin \xff "),
    "broken JSON": lambda path: replace(path, '["Bölüm"]'.encode(), '["Bölüm",'.encode()),
}


@pytest.mark.parametrize("damage", DAMAGE.values(), ids=DAMAGE.keys())
def test_damaged_index_is_explained_and_can_be_replaced(path, damage):
    with Store(path) as store:
        save(store, "a.pdf", *(f"metin {i} " * 80 for i in range(100)))
    damage(path)

    for readonly in (True, False):
        with pytest.raises(NotdizinError) as error, Store(path, readonly) as store:
            store.documents()
            store.chunks()
            store.match("metin")
            save(store, "a.pdf", "yeni")
        assert f'notdizin tara "{path.parent.parent}" --bastan' in str(error.value)

    path.with_name("index.db-journal").write_bytes(b"old")
    delete_database(path)
    assert list(path.parent.iterdir()) == []
    with Store(path) as store:
        save(store, "a.pdf", "yeni")
        assert found(store, "yeni") == ["yeni"]


def test_empty_file_counts_as_not_scanned(path):
    path.parent.mkdir(parents=True)
    path.touch()
    with pytest.raises(NotdizinError, match="yeniden tarayın"):
        Store(path, readonly=True)
    with Store(path) as store:
        assert store.stats()["documents"] == 0

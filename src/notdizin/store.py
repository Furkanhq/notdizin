"""The index: one SQLite file with documents, searchable chunks and topics.

``Store(path)`` opens it for writing and creates (or silently rebuilds) it when needed.
``Store(path, readonly=True)`` needs an existing, current index. Both are context managers.
A store belongs to the thread that opened it. Opening is cheap (< 1 ms): open one per request.

Reading:

    documents(course=None, topic=None) -> list[sqlite3.Row]         natural order, root files last
    document(doc_id) -> sqlite3.Row | None
    chunks(*, document_id=None, topic=None, course=None) -> list[StoredChunk]
    chunks_by_ids(ids) -> list[StoredChunk]                         in the order of ``ids``
    topics(course=None) -> list[tuple[str, int, int]]               label, documents, chunks
    courses() -> list[tuple[str, int]]                              name, documents; same order
    topics_of_chunk(chunk_id) -> list[str]
    stats() -> dict[str, int]               documents, chunks, topics, pages, words, warnings
    unread() -> list[tuple[str, str]]       path and reason of what the last scan could not read

  Document rows have: id, path, kind, title, course, sha256, size, mtime_ns, page_count (0 for
  Markdown), word_count, indexed_at (ISO 8601) and three lists, decoded from JSON: warnings,
  author_tags and topics (highest weight first).
  Filters: ``None`` means no filter, "" is the course of files directly in the root folder. Courses
  match without regard to case and Turkish letters, topics match through ``topics.topic_key``.

Full-text search:

    match(query, *, limit=100, weights=(4.0, 2.0, 1.0),
          course=None, topic=None, kind=None, path=None) -> list[tuple[int, float]]
        (chunk id, bm25) for an FTS5 query over the FOLDED columns title, heading and body. Best
        first: the more negative, the better. ``weights`` are for these three columns. ``kind`` is
        "pdf" or "md", ``path`` the exact path of one document. A malformed query raises
        sqlite3.OperationalError.

Writing (every call is one transaction):

    known_files() -> dict[str, tuple[int, int, int, str]]
        {path: (id, size, mtime_ns, sha256)}
    save_document(path, document, chunks, *, course, sha256, size, mtime_ns, candidates) -> int
        Inserts, or replaces the entry with the same path and keeps its id.
    touch_document(doc_id, size, mtime_ns) -> None
    delete_document(path) -> None
    all_candidates() -> dict[int, dict[str, dict]]
    save_topics(topics: dict[int, list[tuple[str, float]]]) -> None
        Replaces the automatic topics of ALL documents; tags written by the author stay. A topic
        is linked to the chunks that mention it below the main heading, else to all chunks.
    needs_refresh() -> bool
        True for a new index, and if documents were saved or deleted since the last
        mark_refreshed(), also when that scan was interrupted: topics and output files have to be
        rebuilt.
    mark_refreshed() -> None
    save_unread(files: list[tuple[str, str]]) -> None

    delete_database(path) -> None
        Module function. Start from zero (``tara --bastan``): call it before ``Store(path)``. The
        only way out when the file is damaged.

A damaged, locked, missing (readonly) or outdated (readonly) index raises NotdizinError.
"""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from datetime import datetime
from itertools import takewhile
from pathlib import Path

from notdizin.models import Chunk, Citation, Document, NotdizinError, StoredChunk
from notdizin.text import fold, words
from notdizin.topics import chunk_mentions, topic_key

# Raise it whenever _SCHEMA or a stored value changes, also by fold(), topic_key() and
# extract_candidates(): files that stay the same are not read again.
SCHEMA_VERSION = "2"
_BUSY_SECONDS = 10.0

_SCHEMA = (
    "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    # AUTOINCREMENT: the id of a deleted document is never given to another one, because open
    # browser pages link to it.
    """CREATE TABLE documents (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        path TEXT NOT NULL UNIQUE,
        sort_key TEXT NOT NULL,
        kind TEXT NOT NULL,
        title TEXT NOT NULL,
        course TEXT NOT NULL,
        course_key TEXT NOT NULL,
        sha256 TEXT NOT NULL,
        size INTEGER NOT NULL,
        mtime_ns INTEGER NOT NULL,
        page_count INTEGER NOT NULL,
        word_count INTEGER NOT NULL,
        indexed_at TEXT NOT NULL,
        warnings JSON NOT NULL,
        author_tags JSON NOT NULL,
        candidates JSON NOT NULL
    )""",
    """CREATE TABLE chunks (
        id INTEGER PRIMARY KEY,
        document_id INTEGER NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
        ordinal INTEGER NOT NULL,
        page INTEGER,
        lines JSON,
        heading JSON NOT NULL,
        text TEXT NOT NULL,
        UNIQUE (document_id, ordinal)
    )""",
    # Holds folded text, so the tokenizer has nothing left to do for Turkish. Searches look up word
    # stems as prefixes, mostly of 4 to 6 letters. Its Unicode version has no such sign yet: ₺85,40.
    """CREATE VIRTUAL TABLE chunks_fts USING fts5 (
        title, heading, body, prefix = '4 5 6', tokenize = "unicode61 separators '₺₽₿'"
    )""",
    """CREATE TRIGGER chunks_deleted AFTER DELETE ON chunks BEGIN
        DELETE FROM chunks_fts WHERE rowid = old.id;
    END""",
    "CREATE TABLE topics (id INTEGER PRIMARY KEY, key TEXT NOT NULL UNIQUE, label TEXT NOT NULL)",
    """CREATE TABLE document_topics (
        document_id INTEGER NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
        topic_id INTEGER NOT NULL REFERENCES topics (id) ON DELETE CASCADE,
        weight REAL NOT NULL,
        source TEXT NOT NULL CHECK (source IN ('yazar', 'otomatik')),
        PRIMARY KEY (document_id, topic_id)
    ) WITHOUT ROWID""",
    "CREATE INDEX document_topics_by_topic ON document_topics (topic_id)",
    """CREATE TABLE chunk_topics (
        chunk_id INTEGER NOT NULL REFERENCES chunks (id) ON DELETE CASCADE,
        topic_id INTEGER NOT NULL REFERENCES topics (id) ON DELETE CASCADE,
        PRIMARY KEY (chunk_id, topic_id)
    ) WITHOUT ROWID""",
    "CREATE INDEX chunk_topics_by_topic ON chunk_topics (topic_id)",
)

# At equal weight "source DESC" puts the tags of the author ('yazar') before automatic topics.
_DOCUMENTS = """
    SELECT d.id, d.path, d.kind, d.title, d.course, d.sha256, d.size, d.mtime_ns, d.page_count,
        d.word_count, d.indexed_at, d.warnings, d.author_tags,
        (SELECT json_group_array(label) FROM (
            SELECT t.label FROM document_topics dt JOIN topics t ON t.id = dt.topic_id
            WHERE dt.document_id = d.id ORDER BY dt.weight DESC, dt.source DESC, t.label
        )) AS "topics [JSON]"
    FROM documents d"""
_CHUNKS = """
    SELECT c.id, c.document_id, d.title, c.text, d.path, c.page, c.lines, c.heading
    FROM chunks c JOIN documents d ON d.id = c.document_id"""
# Course by course, files directly in the root folder last.
_ORDER = "d.course = '', d.sort_key, d.path"

# Filters for _where(); d = documents, c = chunks.
_COURSE = "d.course_key = ?"
_DOCUMENT_TOPIC = """d.id IN (SELECT dt.document_id FROM document_topics dt
    JOIN topics t ON t.id = dt.topic_id WHERE t.key = ?)"""
_CHUNK_TOPIC = """c.id IN (SELECT ct.chunk_id FROM chunk_topics ct
    JOIN topics t ON t.id = ct.topic_id WHERE t.key = ?)"""

_NOT_SCANNED = "Bu klasör henüz taranmamış. Önce tarayın: {scan}"
_GONE = "Klasör yerinde yok: {folder}\nTaşıdıysanız yeni yerini tarayın."
_OUTDATED = (
    "Dizin eksik ya da notdizin'in başka bir sürümüyle oluşturulmuş. "
    "Klasörü yeniden tarayın: {scan}"
)
_DAMAGED = "Dizin dosyası bozuk: {path}\nYeniden oluşturmak için: {scan} --bastan"
_INVALID_TEXT = "Dosya adı veya metin geçersiz karakterler içeriyor."
# A scan with --bastan takes the file away from another one.
_OTHER_SCAN = "Aynı anda başka bir tarama çalışıyorsa bitmesini bekleyip yeniden deneyin."
# SQLite messages that the user can do something about.
_SQLITE_ERRORS = {
    "is locked": "Dizin şu anda başka bir notdizin işlemi tarafından kullanılıyor. "
    "Bitmesini bekleyip yeniden deneyin.",
    "disk is full": "Diskte yer kalmadı, dizin yazılamadı.",
    "readonly database": "Dizin dosyasına yazma izni yok: {path}\n" + _OTHER_SCAN,
    "unable to open": "Dizin dosyası açılamadı: {path}",
    "disk I/O error": "Dizin dosyası okunurken veya yazılırken disk hatası oluştu: {path}\n"
    + _OTHER_SCAN,
    "no such module: fts5": "Bu Python kurulumundaki SQLite, tam metin aramayı (FTS5) içermiyor. "
    "Python'u python.org'dan veya uv ile kurup yeniden deneyin.",
    "Could not decode": _DAMAGED,
}

# Columns declared as JSON come back as Python lists and dicts.
sqlite3.register_converter("JSON", json.loads)


def delete_database(path: Path) -> None:
    """Remove the index file, whatever its state."""
    try:
        path.unlink(missing_ok=True)
        path.with_name(path.name + "-journal").unlink(missing_ok=True)
    except OSError as error:
        raise NotdizinError(
            f"Dizin dosyası silinemedi: {path}\nAçık bir notdizin varsa kapatıp yeniden deneyin."
        ) from error


class Store:
    """See the module documentation for all methods."""

    def __init__(self, path: Path, readonly: bool = False) -> None:
        self.path = Path(path)
        if readonly and not self.path.is_file():
            raise self._error(_NOT_SCANNED if self.path.parents[1].is_dir() else _GONE)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            raise NotdizinError(f"Klasöre yazılamıyor: {self.path.parent}") from error
        with self._user_errors():
            self._db = sqlite3.connect(
                self.path,
                timeout=_BUSY_SECONDS,
                isolation_level=None,
                detect_types=sqlite3.PARSE_DECLTYPES | sqlite3.PARSE_COLNAMES,
            )
        try:
            self._prepare(readonly)
        except BaseException:
            self.close()
            raise

    def _prepare(self, readonly: bool) -> None:
        self._db.row_factory = sqlite3.Row
        if readonly:
            # Not the URI flag mode=ro: that one cannot recover from a scan that was killed.
            self._execute("PRAGMA query_only = ON")
            if self._schema_version() != SCHEMA_VERSION:
                raise self._error(_OUTDATED)
            return
        if self._schema_version() != SCHEMA_VERSION:
            self._create_schema()
        self._execute("PRAGMA foreign_keys = ON")
        # Keep big transactions in memory. Spilled to the file, they lock readers out for seconds.
        self._execute("PRAGMA cache_spill = OFF")

    def __enter__(self) -> Store:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        self._db.close()

    # --- reading -------------------------------------------------------------------------------

    def documents(self, course: str | None = None, topic: str | None = None) -> list[sqlite3.Row]:
        where, values = _where({_COURSE: _course_key(course), _DOCUMENT_TOPIC: _topic_key(topic)})
        return self._execute(f"{_DOCUMENTS} WHERE {where} ORDER BY {_ORDER}", values)

    def document(self, doc_id: int) -> sqlite3.Row | None:
        return next(iter(self._execute(f"{_DOCUMENTS} WHERE d.id = ?", [doc_id])), None)

    def chunks(
        self, *, document_id: int | None = None, topic: str | None = None, course: str | None = None
    ) -> list[StoredChunk]:
        where, values = _where(
            {
                "c.document_id = ?": document_id,
                _CHUNK_TOPIC: _topic_key(topic),
                _COURSE: _course_key(course),
            }
        )
        sql = f"{_CHUNKS} WHERE {where} ORDER BY {_ORDER}, c.ordinal"
        return _stored_chunks(self._execute(sql, values))

    def chunks_by_ids(self, ids: Iterable[int]) -> list[StoredChunk]:
        """Chunks in the order of ``ids``. Ids that a running scan has just removed are skipped."""
        ids = list(ids)
        sql = f"{_CHUNKS} WHERE c.id IN (SELECT value FROM json_each(?))"
        found = {chunk.id: chunk for chunk in _stored_chunks(self._execute(sql, [json.dumps(ids)]))}
        return [found[chunk_id] for chunk_id in ids if chunk_id in found]

    def topics(self, course: str | None = None) -> list[tuple[str, int, int]]:
        """Label, number of documents and number of chunks of every topic, most used first."""
        where, values = _where({_COURSE: _course_key(course)})
        rows = self._execute(
            f"""SELECT t.label, COUNT(*) AS documents, COALESCE(SUM(linked.chunks), 0) AS chunks
            FROM document_topics dt
            JOIN documents d ON d.id = dt.document_id
            JOIN topics t ON t.id = dt.topic_id
            LEFT JOIN (
                SELECT c.document_id, ct.topic_id, COUNT(*) AS chunks
                FROM chunk_topics ct JOIN chunks c ON c.id = ct.chunk_id
                GROUP BY c.document_id, ct.topic_id
            ) linked ON linked.document_id = dt.document_id AND linked.topic_id = dt.topic_id
            WHERE {where}
            GROUP BY t.id ORDER BY documents DESC, chunks DESC, t.key""",
            values,
        )
        return [tuple(row) for row in rows]

    def courses(self) -> list[tuple[str, int]]:
        rows = self._execute(
            """SELECT course, COUNT(*) FROM documents
            GROUP BY course ORDER BY course = '', MIN(sort_key)"""
        )
        return [tuple(row) for row in rows]

    def topics_of_chunk(self, chunk_id: int) -> list[str]:
        rows = self._execute(
            """SELECT t.label FROM chunks c
            JOIN chunk_topics ct ON ct.chunk_id = c.id
            JOIN document_topics dt
                ON dt.document_id = c.document_id AND dt.topic_id = ct.topic_id
            JOIN topics t ON t.id = ct.topic_id
            WHERE c.id = ? ORDER BY dt.weight DESC, dt.source DESC, t.label""",
            [chunk_id],
        )
        return [row["label"] for row in rows]

    def stats(self) -> dict[str, int]:
        rows = self._execute(
            """SELECT COUNT(*) AS documents,
                (SELECT COUNT(*) FROM chunks) AS chunks,
                (SELECT COUNT(DISTINCT topic_id) FROM document_topics) AS topics,
                COALESCE(SUM(page_count), 0) AS pages,
                COALESCE(SUM(word_count), 0) AS words,
                COALESCE(SUM(json_array_length(warnings)), 0) AS warnings
            FROM documents"""
        )
        return dict(rows[0])

    def unread(self) -> list[tuple[str, str]]:
        rows = self._execute("SELECT value FROM meta WHERE key = 'unread'")
        with self._user_errors():
            return [tuple(file) for file in json.loads(rows[0]["value"])] if rows else []

    # --- reading, for search.py ----------------------------------------------------------------

    def match(
        self,
        query: str,
        *,
        limit: int = 100,
        weights: tuple[float, float, float] = (4.0, 2.0, 1.0),
        course: str | None = None,
        topic: str | None = None,
        kind: str | None = None,
        path: str | None = None,
    ) -> list[tuple[int, float]]:
        """Run an FTS5 query and return ``(chunk id, bm25)``, best (most negative) first."""
        where, values = _where(
            {
                _COURSE: _course_key(course),
                _CHUNK_TOPIC: _topic_key(topic),
                "d.kind = ?": kind,
                "d.path = ?": path,
            }
        )
        # CROSS JOIN fixes the order: the full-text query runs once and the filters check its rows.
        rows = self._execute(
            f"""SELECT f.rowid, f.rank FROM chunks_fts f
            CROSS JOIN chunks c ON c.id = f.rowid
            CROSS JOIN documents d ON d.id = c.document_id
            WHERE f.chunks_fts MATCH ? AND f.rank MATCH ? AND {where}
            ORDER BY f.rank LIMIT ?""",
            [query, f"bm25({', '.join(f'{weight:f}' for weight in weights)})", *values, limit],
        )
        return [tuple(row) for row in rows]

    # --- writing, for indexer.py ---------------------------------------------------------------

    def known_files(self) -> dict[str, tuple[int, int, int, str]]:
        rows = self._execute("SELECT path, id, size, mtime_ns, sha256 FROM documents")
        return {path: (doc_id, size, mtime_ns, sha) for path, doc_id, size, mtime_ns, sha in rows}

    def save_document(
        self,
        path: str,
        document: Document,
        chunks: list[Chunk],
        *,
        course: str,
        sha256: str,
        size: int,
        mtime_ns: int,
        candidates: dict[str, dict],
    ) -> int:
        """Insert a converted file or replace its previous version. Returns the document id."""
        with self._transaction():
            known = self._execute("SELECT id FROM documents WHERE path = ?", [path])
            self._execute("DELETE FROM documents WHERE path = ?", [path])
            record = {
                "id": known[0]["id"] if known else None,  # links to the document stay valid
                "path": path,
                "sort_key": _sort_key(path),
                "kind": document.kind,
                "title": document.title,
                "course": course,
                "course_key": _course_key(course),
                "sha256": sha256,
                "size": size,
                "mtime_ns": mtime_ns,
                "page_count": max((page.number or 0 for page in document.pages), default=0),
                "word_count": sum(len(words(page.markdown)) for page in document.pages),
                "indexed_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                "warnings": _json(document.warnings),
                "author_tags": _json(document.tags),
                "candidates": _json(candidates),
            }
            columns, marks = ", ".join(record), ", ".join(f":{name}" for name in record)
            doc_id = self._insert(f"INSERT INTO documents ({columns}) VALUES ({marks})", record)
            for chunk in chunks:
                self._save_chunk(doc_id, document.title, chunk)
            self._name_topics(document.tags)
            self._add_topics(doc_id, [(tag, 1.0) for tag in document.tags], "yazar")
            self._execute(
                """INSERT INTO chunk_topics SELECT c.id, dt.topic_id
                FROM document_topics dt JOIN chunks c ON c.document_id = dt.document_id
                WHERE dt.document_id = ?""",
                [doc_id],
            )
            self._set_stale(True)
        return doc_id

    def touch_document(self, doc_id: int, size: int, mtime_ns: int) -> None:
        with self._transaction():
            self._execute(
                "UPDATE documents SET size = ?, mtime_ns = ? WHERE id = ?", [size, mtime_ns, doc_id]
            )

    def delete_document(self, path: str) -> None:
        with self._transaction():
            self._execute("DELETE FROM documents WHERE path = ?", [path])
            self._set_stale(True)

    def all_candidates(self) -> dict[int, dict[str, dict]]:
        return dict(map(tuple, self._execute("SELECT id, candidates FROM documents ORDER BY id")))

    def save_topics(self, topics: dict[int, list[tuple[str, float]]]) -> None:
        """Replace the automatic topics of all documents. Ids that are not in the index are ignored.

        Tags written by the author stay and apply to the whole document, an automatic topic to the
        chunks that mention it. When both name the same topic, the author's spelling wins.
        """
        with self._transaction():
            documents = self._execute(
                "SELECT id, author_tags FROM documents ORDER BY sort_key, path"
            )
            names = [tag for _, tags in documents for tag in tags]
            names += [label for labels in topics.values() for label, _ in labels]
            self._name_topics(names)
            # A topic that a document already has keeps its links, so a scan with few changes stays
            # fast. The links are still right: replacing the text of a document removes them.
            linked = {
                (doc_id, key)
                for doc_id, key in self._execute(
                    """SELECT dt.document_id, t.key
                    FROM document_topics dt JOIN topics t ON t.id = dt.topic_id"""
                )
            }
            self._execute("DELETE FROM document_topics WHERE source = 'otomatik'")
            for doc_id, _ in documents:
                labels = topics.get(doc_id, [])
                self._add_topics(doc_id, labels, "otomatik")
                new = [label for label, _ in labels if (doc_id, topic_key(label)) not in linked]
                self._link_mentions(doc_id, new)
            self._execute(
                """DELETE FROM chunk_topics WHERE NOT EXISTS (
                    SELECT 1 FROM chunks c JOIN document_topics dt ON dt.document_id = c.document_id
                    WHERE c.id = chunk_topics.chunk_id AND dt.topic_id = chunk_topics.topic_id
                )"""
            )
            self._execute(
                "DELETE FROM topics WHERE id NOT IN (SELECT topic_id FROM document_topics)"
            )

    def needs_refresh(self) -> bool:
        return bool(self._execute("SELECT 1 FROM meta WHERE key = 'stale'"))

    def mark_refreshed(self) -> None:
        with self._transaction():
            self._set_stale(False)

    def save_unread(self, files: list[tuple[str, str]]) -> None:
        self._execute("INSERT OR REPLACE INTO meta VALUES ('unread', ?)", [_json(files)])

    # --- internals -----------------------------------------------------------------------------

    def _save_chunk(self, doc_id: int, title: str, chunk: Chunk) -> None:
        chunk_id = self._insert(
            "INSERT INTO chunks (document_id, ordinal, page, lines, heading, text) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            [
                doc_id,
                chunk.ordinal,
                chunk.page,
                chunk.lines and _json(chunk.lines),
                _json(chunk.heading),
                chunk.text,
            ],
        )
        self._insert(
            "INSERT INTO chunks_fts (rowid, title, heading, body) VALUES (?, ?, ?, ?)",
            [chunk_id, fold(title), fold("\n".join(chunk.heading)), fold(chunk.text)],
        )

    def _name_topics(self, labels: list[str]) -> None:
        """Create or rename topics. Of several labels with the same key the first one counts."""
        names = {topic_key(label): label for label in reversed(labels)}
        names.pop("", None)  # nothing to look up, e.g. an emoji as a tag
        self._db.executemany(
            "INSERT INTO topics (key, label) VALUES (?, ?) "
            "ON CONFLICT (key) DO UPDATE SET label = excluded.label",
            names.items(),
        )

    def _add_topics(self, doc_id: int, topics: list[tuple[str, float]], source: str) -> None:
        """Give a document topics that it does not have yet."""
        self._db.executemany(
            "INSERT OR IGNORE INTO document_topics SELECT ?, id, ?, ? FROM topics WHERE key = ?",
            [(doc_id, weight, source, topic_key(label)) for label, weight in topics],
        )

    def _link_mentions(self, doc_id: int, labels: list[str]) -> None:
        """Link topics of a document to those of its chunks that mention them."""
        if not labels:
            return
        chunks = self._execute(
            """SELECT c.id, c.heading, f.body FROM chunks c
            CROSS JOIN chunks_fts f ON f.rowid = c.id WHERE c.document_id = ?""",
            [doc_id],
        )
        # The main heading stands above every chunk, so it does not count as a mention.
        shared = _shared_headings([heading for _, heading, _ in chunks if heading])
        sections = {
            chunk_id: fold("\n".join(heading[shared:])) + "\n" + body
            for chunk_id, heading, body in chunks
        }
        links = []
        for label in labels:
            mentions = [i for i, folded in sections.items() if chunk_mentions(folded, label)]
            # Named in the title or main heading only: it is the topic of the whole document.
            links += [(chunk_id, topic_key(label)) for chunk_id in mentions or sections]
        self._db.executemany(
            "INSERT OR IGNORE INTO chunk_topics SELECT ?, id FROM topics WHERE key = ?", links
        )

    def _set_stale(self, stale: bool) -> None:
        if stale:
            self._execute("INSERT OR REPLACE INTO meta VALUES ('stale', '1')")
        else:
            self._execute("DELETE FROM meta WHERE key = 'stale'")

    def _schema_version(self) -> str | None:
        if not self._execute("SELECT 1 FROM sqlite_master WHERE name = 'meta'"):
            return None
        rows = self._execute("SELECT value FROM meta WHERE key = 'schema_version'")
        return rows[0]["value"] if rows else None

    def _create_schema(self) -> None:
        """Create all tables, dropping those of another version."""
        with self._transaction():
            if self._schema_version() == SCHEMA_VERSION:
                return  # another process was faster
            # Virtual tables first: they take their own helper tables with them.
            for (name,) in self._execute(
                """SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'
                ORDER BY sql LIKE 'CREATE VIRTUAL%' DESC"""
            ):
                self._execute(f'DROP TABLE IF EXISTS "{name}"')
            for statement in _SCHEMA:
                self._execute(statement)
            self._execute("INSERT INTO meta VALUES ('schema_version', ?)", [SCHEMA_VERSION])
            self._set_stale(True)  # nothing has been read yet

    def _execute(self, sql: str, values: Iterable[object] = ()) -> list[sqlite3.Row]:
        """Run one statement. Always reads all rows, an open cursor would block the writer."""
        with self._user_errors():
            return self._db.execute(sql, values).fetchall()

    def _insert(self, sql: str, values: object) -> int:
        with self._user_errors():
            return self._db.execute(sql, values).lastrowid

    @contextmanager
    def _transaction(self) -> Iterator[None]:
        """Commit everything or, on any exception including Ctrl+C, nothing."""
        with self._user_errors(), self._db:
            self._db.execute("BEGIN IMMEDIATE")
            yield

    @contextmanager
    def _user_errors(self) -> Iterator[None]:
        try:
            yield
        except (sqlite3.DatabaseError, ValueError, MemoryError) as error:
            explanation = _explain(error)
            if explanation is None:
                raise
            raise self._error(explanation) from error

    def _error(self, message: str) -> NotdizinError:
        folder = self.path.absolute().parents[1]
        scan = f'notdizin tara "{folder}"'
        return NotdizinError(message.format(path=self.path, folder=folder, scan=scan))


def _explain(error: Exception) -> str | None:
    """The message for an error that the user can act on, None for a bug."""
    if isinstance(error, UnicodeEncodeError):  # e.g. a file name that is not valid UTF-8
        return _INVALID_TEXT
    for fragment, message in _SQLITE_ERRORS.items():
        if fragment in str(error):
            return message
    # A plain DatabaseError is SQLITE_CORRUPT or SQLITE_NOTADB. SQLite has no checksums: damage
    # inside a value shows up only when the value is read and decoded.
    decoding = isinstance(error, (UnicodeDecodeError, json.JSONDecodeError, MemoryError))
    return _DAMAGED if decoding or type(error) is sqlite3.DatabaseError else None


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False)


def _where(filters: dict[str, object]) -> tuple[str, list[object]]:
    """Join the conditions that have a value."""
    active = {condition: value for condition, value in filters.items() if value is not None}
    return " AND ".join(active) or "1", list(active.values())


def _plain(name: str) -> str:
    # File names can be decomposed (macOS, zip files), typed names are not.
    return fold(unicodedata.normalize("NFC", name))


def _sort_key(path: str) -> str:
    """Natural order: hafta2 comes before hafta10."""
    return re.sub(r"\d+", lambda number: number.group().zfill(20), _plain(path))


def _shared_headings(paths: list[list[str]]) -> int:
    """Number of leading headings that all heading paths have in common."""
    return len(list(takewhile(lambda level: len(set(level)) == 1, zip(*paths, strict=False))))


def _course_key(course: str | None) -> str | None:
    return None if course is None else _plain(course)


def _topic_key(topic: str | None) -> str | None:
    return None if topic is None else topic_key(topic)


def _stored_chunks(rows: Iterable[sqlite3.Row]) -> list[StoredChunk]:
    return [
        StoredChunk(
            id=row["id"],
            document_id=row["document_id"],
            title=row["title"],
            text=row["text"],
            citation=Citation(
                row["path"], row["page"], row["lines"] and row["lines"][0], tuple(row["heading"])
            ),
            lines=row["lines"],
        )
        for row in rows
    ]

"""Scans a folder and keeps its index up to date.

Converting is slow, so it happens in parallel processes and only for files that have changed. All
writing happens here, one file at a time: first the Markdown output, then the database entry, which
says that this version of the file is done. So a scan can be interrupted at any moment and the next
one continues where it stopped.
"""

from __future__ import annotations

import hashlib
import json
import multiprocessing
import os
import re
import shutil
import signal
import stat
import tempfile
import time
import unicodedata
from collections import defaultdict, deque
from collections.abc import Callable, Collection, Iterator
from contextlib import closing, contextmanager, suppress
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from multiprocessing.connection import Connection, wait
from multiprocessing.process import BaseProcess
from pathlib import Path
from sqlite3 import Row
from urllib.parse import quote

from notdizin.chunking import LONGEST_HEADING, chunk_document
from notdizin.markdown import convert_markdown
from notdizin.models import Chunk, Document, NotdizinError
from notdizin.ocr import readers
from notdizin.store import Store, delete_database
from notdizin.text import tr_lower
from notdizin.topics import assign_topics, extract_candidates

INDEX_DIR = "_notdizin"
_DATABASE = "index.db"
_MARKDOWN = "markdown"
_TOPIC_INDEX = "KONULAR.md"
_IGNORE_FILE = ".notdizinignore"

_KINDS = {".pdf": "pdf", ".md": "md", ".markdown": "md"}
_OFFICE = {".doc", ".docx", ".ppt", ".pptx"}
_SKIPPED_FOLDERS = {INDEX_DIR, "node_modules", "__pycache__", "venv"}
_FRONT_MATTER_END = "\n---\n"

_CHANGED = "Dosya okunurken değişti; son hâli için yeniden tarayın."
_CRASHED = "Dosya işlenirken program çöktü; dosya bozuk olabilir."
_INVALID_NAME = "Dosya adında geçersiz karakterler var; adını değiştirip yeniden tarayın."
_IN_CLOUD = (
    "Yalnızca iCloud'da, bu bilgisayarda değil. Finder'da sağ tıklayıp “Şimdi İndir”i seçin, "
    "inince yeniden tarayın."
)

OFFICE_FILE = "Word ve PowerPoint dosyaları okunmaz. PDF olarak kaydedip yeniden tarayın."

_MAX_PROCESSES = 30  # Windows cannot wait for more than 63 things at once: two for each of them
_WORTH_A_PROCESS = 100_000  # bytes of notes; converting less is faster than starting a process


@dataclass(slots=True)
class ScanReport:
    """What a scan has done. The numbers count files."""

    added: int = 0
    updated: int = 0
    removed: int = 0
    unchanged: int = 0
    failed: list[tuple[str, str]] = field(default_factory=list)  # path, reason
    skipped: list[str] = field(default_factory=list)  # files of Word and PowerPoint
    warnings: list[tuple[str, str]] = field(default_factory=list)  # path, warning
    seconds: float = 0.0


@dataclass(slots=True)
class _File:
    """A note found in the folder."""

    path: str  # relative to the folder, with "/" and composed letters (NFC)
    source: Path  # the real name on disk, which can have decomposed letters (NFD)
    size: int
    mtime_ns: int
    in_cloud: bool = False  # reading it would start a download
    doc_id: int | None = None  # if it is in the index
    known_sha256: str = ""  # of the version in the index, if that one is complete


@dataclass(slots=True)
class _Result:
    """What reading a file gave. Without a document and an error, the content is unchanged."""

    sha256: str = ""
    document: Document | None = None
    chunks: list[Chunk] = field(default_factory=list)
    candidates: dict[str, dict] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    error: str = ""
    size: int = 0
    mtime_ns: int = 0


def find_index(start: Path) -> Path | None:
    """The nearest folder that has an index: ``start`` or one of its parents."""
    start = start.resolve()
    for folder in (start, *start.parents):
        if os.path.isfile(folder / INDEX_DIR / _DATABASE):
            return folder
    return None


def source_file(root: Path, path: str) -> Path:
    """The original file of a document.

    The index has composed letters (NFC) in its paths. Files that come from a Mac can have
    decomposed ones, and Linux does not treat these names as equal.
    """
    source = root / path
    if os.path.exists(source):
        return source
    source = root
    for name in path.split("/"):
        with suppress(OSError):
            name = next((entry for entry in os.listdir(source) if _nfc(entry) == name), name)
        source /= name
    return source


def scan(
    root: Path,
    *,
    ocr: bool = True,
    force: bool = False,
    jobs: int | None = None,
    progress: Callable[[int, int, str], None] | None = None,
) -> ScanReport:
    """Bring the index of a folder up to date, or build it from zero with ``force``.

    ``progress(done, total, path)`` is called after each file that had to be read.
    """
    started = time.perf_counter()
    root = root.resolve()
    if not os.path.isdir(root):
        raise NotdizinError(f"Böyle bir klasör yok: {root}")
    files, unreadable, office = _find_files(root)
    index = root / INDEX_DIR
    if not files and not unreadable and not index.exists():
        hint = f"\n{OFFICE_FILE}" if office else ""
        raise NotdizinError(f"Bu klasörde PDF ya da Markdown dosyası bulunamadı: {root}{hint}")
    # Old outputs are deleted. Behind a link these could be files of the user.
    if link := next((path for path in (index, *index.rglob("*")) if path.is_symlink()), None):
        raise NotdizinError(
            f"{link} bir bağlantı. notdizin notlarınızın bulunduğu klasörün dışına yazmaz; "
            "bağlantıyı silip yeniden tarayın."
        )
    if force:
        delete_database(index / _DATABASE)
    report = ScanReport(failed=list(unreadable.items()), skipped=sorted(office))
    with Store(index / _DATABASE) as store:
        changed = _compare(store, index, files, _has_ocr(ocr), report)
        with closing(_convert_all(changed, ocr, jobs)) as results:
            for done, (file, result) in enumerate(results, 1):
                _accept(store, index, file, result, report)
                if progress:
                    progress(done, len(changed), file.path)
        if store.needs_refresh() or not (index / _TOPIC_INDEX).exists():
            _refresh(store, index, files)
        report.failed.sort()
        report.warnings.sort()
        store.save_unread(report.failed + [(path, OFFICE_FILE) for path in report.skipped])
    report.seconds = time.perf_counter() - started
    return report


def _compare(
    store: Store,
    index: Path,
    files: dict[str, _File],
    has_ocr: bool,
    report: ScanReport,
) -> list[_File]:
    """Remove what is gone from the index and return the files that have to be read."""
    known = store.known_files()
    # So far, only paths that cannot be opened have failed. What is in them may still be there.
    closed = tuple(f"{path}/" for path, _ in report.failed)
    kept = {path for path in known if f"{path}/".startswith(closed)}
    complete = _remove_stale_outputs(index / _MARKDOWN, files.keys() | kept)
    for path in known.keys() - files.keys() - kept:
        store.delete_document(path)
        report.removed += 1
    changed = []
    for path, file in files.items():
        if path in known:
            file.doc_id, size, mtime_ns, sha256 = known[path]
            if path in complete:
                file.known_sha256 = sha256
                same = (size, mtime_ns) == (file.size, file.mtime_ns)
                if same and (sha256 or not has_ocr):  # without a hash, it waits for OCR: see _read
                    report.unchanged += 1
                    continue
        if file.in_cloud:  # what the index knows of it stays
            report.failed.append((path, _IN_CLOUD))
        else:
            changed.append(file)
    return sorted(changed, key=lambda file: -file.size)  # no big file alone at the end


# --- finding files --------------------------------------------------------------------------------


def _find_files(root: Path) -> tuple[dict[str, _File], dict[str, str], list[str]]:
    """All notes in a folder, the reason for each path that could not be looked at, and the files
    of Word and PowerPoint.

    Links to folders are not followed: inside the root, the folder is found at its real place.
    """
    patterns = _ignore_patterns(root)
    files: dict[str, _File] = {}
    unreadable: dict[str, str] = {}
    office: list[str] = []

    def relative(source: Path) -> str:
        return _nfc(source.relative_to(root).as_posix())

    def is_wanted(source: Path) -> bool:
        return not source.name.startswith(".") and not _is_ignored(relative(source), patterns)

    def report(error: OSError) -> None:
        folder = Path(error.filename)
        if folder == root:
            raise NotdizinError(f"Klasör açılamadı: {root}\n{_explain(error)}") from error
        unreadable[relative(folder)] = _explain(error)

    for folder, folders, names in os.walk(root, onerror=report):
        folders[:] = [
            name
            for name in folders
            if name not in _SKIPPED_FOLDERS and is_wanted(Path(folder, name))
        ]
        for source in (Path(folder, name) for name in names if _kind(name) or _is_office(name)):
            if not is_wanted(source) or (source.is_symlink() and not _is_inside(source, root)):
                continue
            path = relative(source)
            if _is_office(source.name):
                office.append(path.encode(errors="replace").decode())
                continue
            try:
                path.encode()
                info = source.stat()
            except FileNotFoundError:
                continue  # just deleted, or a broken link
            except UnicodeEncodeError:  # possible on Linux, for example after unpacking a zip file
                unreadable[path.encode(errors="replace").decode()] = _INVALID_NAME
            except OSError as error:
                unreadable[path] = _explain(error)
            else:
                if stat.S_ISREG(info.st_mode):
                    files[path] = _File(path, source, *_stamp(info), _is_in_cloud(info))
    return files, unreadable, office


def _is_in_cloud(info: os.stat_result) -> bool:
    """macOS lists such a file like any other one, but its content is not on the disk."""
    return bool(getattr(info, "st_flags", 0) & 0x40000000)  # SF_DATALESS


def _ignore_patterns(root: Path) -> list[str]:
    try:
        text = (root / _IGNORE_FILE).read_text(encoding="utf-8-sig", errors="replace")
    except FileNotFoundError:
        return []
    except OSError as error:
        raise NotdizinError(f"{_IGNORE_FILE} dosyası okunamadı. {_explain(error)}") from error
    lines = (line.strip() for line in _nfc(text).splitlines())
    return [line.rstrip("/") for line in lines if line and not line.startswith("#")]


def _is_ignored(path: str, patterns: list[str]) -> bool:
    """A pattern with a slash describes the whole path, any other one a name at any depth."""
    name = path.rpartition("/")[2]
    return any(
        fnmatchcase(path, pattern.lstrip("/")) if "/" in pattern else fnmatchcase(name, pattern)
        for pattern in patterns
    )


def _is_inside(link: Path, root: Path) -> bool:
    return Path(os.path.realpath(link)).is_relative_to(root)  # resolve() can fail for a loop


def _kind(path: str) -> str | None:
    return _KINDS.get(os.path.splitext(path)[1].lower())


def _is_office(name: str) -> bool:
    """A file of Word or PowerPoint, but not the ``~$`` file that marks one as open."""
    return os.path.splitext(name)[1].lower() in _OFFICE and not name.startswith("~$")


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


# --- converting -----------------------------------------------------------------------------------


def _convert_all(
    files: list[_File], ocr: bool, jobs: int | None
) -> Iterator[tuple[_File, _Result | None]]:
    """Convert files and yield each one as soon as it is ready."""
    size = sum(file.size for file in files)
    if size < _WORTH_A_PROCESS and all(_kind(file.path) == "md" for file in files):
        yield from ((file, _convert(file, ocr)) for file in files)
    else:
        # Even a single PDF gets a process: if it kills it, it would do so again in every scan.
        jobs = jobs or (os.cpu_count() or 1) - 1
        count = min(jobs, _MAX_PROCESSES, len(files), 1 + size // _WORTH_A_PROCESS)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
            yield from _convert_in_processes(files, ocr, max(1, count), temporary)


def _convert_in_processes(
    files: list[_File], ocr: bool, count: int, temporary: str
) -> Iterator[tuple[_File, _Result | None]]:
    """Convert files in ``count`` processes, which put their temporary files into a common folder.

    Every process has its own pipe. With the shared queue of a ProcessPoolExecutor, one file that
    kills its process takes the others with it, and stopping in the middle of a transfer hangs.
    """
    waiting = deque(files)
    processes: dict[Connection, BaseProcess] = {}
    busy: dict[Connection, _File] = {}

    def give_work(connection: Connection) -> None:
        busy[connection] = waiting.popleft()
        with suppress(OSError):  # the process has just died: reading from it will tell
            connection.send((busy[connection], ocr))

    try:
        while waiting or busy:
            while waiting and len(processes) < count:
                connection, process = _start_process(temporary)
                processes[connection] = process
                give_work(connection)
            ends = {processes[connection].sentinel: connection for connection in busy}
            for connection in {ends.get(ready, ready) for ready in wait([*busy, *ends])}:
                file = busy.pop(connection)
                try:
                    if not connection.poll():  # dead, but its end of the pipe is open (Windows)
                        raise EOFError
                    result = connection.recv()
                except (EOFError, OSError):
                    result = _Result(error=_CRASHED)
                    del processes[connection]
                else:
                    if waiting:
                        give_work(connection)
                yield file, result
    finally:
        for process in processes.values():
            process.terminate()
        for process in processes.values():
            process.join()


def _start_process(temporary: str) -> tuple[Connection, BaseProcess]:
    context = multiprocessing.get_context("spawn")  # the only method that is safe everywhere
    connection, other_end = context.Pipe()
    process = context.Process(target=_serve, args=(other_end, temporary), daemon=True)
    # A new Python looks for its modules in the current folder first. If somebody scans the folder
    # they are in, it would run a "struct.py" or a "signal.py" that lies between the notes.
    folder = os.getcwd()
    os.chdir(temporary)
    try:
        with _without_ctrl_c():
            process.start()
    finally:
        os.chdir(folder)
    other_end.close()  # otherwise we would not notice when the process dies
    return connection, process


@contextmanager
def _without_ctrl_c() -> Iterator[None]:
    """Hold back Ctrl+C, also in processes that are started here, until they are ready for it."""
    if not hasattr(signal, "pthread_sigmask"):  # Windows
        yield
        return
    mask = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGINT})
    try:
        yield
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, mask)


def _serve(connection: Connection, temporary: str) -> None:
    """Convert the files that arrive, until the scan is over."""
    tempfile.tempdir = temporary  # deleted by the scan, even if this process is stopped suddenly
    # Ctrl+C is for the main process, which then stops this one. But it must not be blocked or
    # ignored here, because text recognition would inherit that and go on after the scan stopped.
    signal.signal(signal.SIGINT, lambda *_: None)
    if hasattr(signal, "pthread_sigmask"):
        signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGINT})
    with suppress(EOFError, OSError):
        while True:
            connection.send(_convert(*connection.recv()))


def _convert(file: _File, ocr: bool) -> _Result | None:
    """Read one file, whatever is wrong with it. ``None`` if it has disappeared."""
    try:
        before = _stamp(file.source.stat())
        try:
            result = _read(file, ocr)
        except Exception as error:
            result = _Result(error=_explain(error).removeprefix(f"{file.source.name}: "))
        after = _stamp(file.source.stat())
    except OSError:
        return None
    if after != before and result.error:
        result.error = _CHANGED
    elif after != before:
        result.warnings.append(_CHANGED)
    # With the older values, the next scan notices that the file has changed since.
    result.size, result.mtime_ns = before
    return result


def _read(file: _File, ocr: bool) -> _Result:
    sha256 = _sha256(file.source)
    if sha256 == file.known_sha256:
        return _Result(sha256)
    if _kind(file.path) == "pdf":
        from notdizin.pdf import convert_pdf  # slow to import, and only needed here

        document = convert_pdf(file.source, ocr=ocr)
        if document.warnings and not _has_ocr(ocr):
            sha256 = ""  # so that a scan with OCR will read it again, although it has not changed
    else:
        document = convert_markdown(file.source)
    document.title = document.title[:LONGEST_HEADING]  # is stored with every passage
    # Characters that cannot be stored must fail here, where they cost only this file.
    f"{document.title}{_body(document)}".encode()
    chunks = chunk_document(document)
    candidates = extract_candidates(document.title, chunks)
    return _Result(sha256, document, chunks, candidates, list(document.warnings))


def _has_ocr(ocr: bool) -> bool:
    """Whether scanned pages can be read: it is wanted and there is a program for it."""
    return ocr and bool(readers())


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(1 << 20):
            digest.update(block)
    return digest.hexdigest()


def _stamp(info: os.stat_result) -> tuple[int, int]:
    """Size and time of the last change."""
    return info.st_size, info.st_mtime_ns % 2**63  # SQLite has no room for dates like 1601


def _explain(error: Exception) -> str:
    if isinstance(error, NotdizinError):
        return str(error)
    if isinstance(error, PermissionError):
        return "Okuma izni yok."
    if isinstance(error, OSError):
        return f"Okunamadı ({error.strerror or error})."
    return f"Dönüştürülemedi ({type(error).__name__}: {error})."


# --- writing --------------------------------------------------------------------------------------


def _accept(
    store: Store,
    index: Path,
    file: _File,
    result: _Result | None,
    report: ScanReport,
) -> None:
    """Take over the result for one file."""
    if result and result.document:
        result.error = _save(store, index, file, result)
    if result is None or result.error:
        with suppress(OSError):
            _output(index, file.path).unlink()
        if file.doc_id:
            store.delete_document(file.path)
        if result:
            report.failed.append((file.path, result.error))
        elif file.doc_id:
            report.removed += 1
        return
    if not result.document:
        store.touch_document(file.doc_id, result.size, result.mtime_ns)
        report.unchanged += 1
    elif file.doc_id:
        report.updated += 1
    else:
        report.added += 1
    report.warnings += [(file.path, warning) for warning in result.warnings]


def _save(store: Store, index: Path, file: _File, result: _Result) -> str:
    """Store a converted file. Returns the reason if this file cannot be stored."""
    try:
        # The front matter is filled in at the end, when the topics are known.
        _write(_output(index, file.path), f"---{_FRONT_MATTER_END}\n{_body(result.document)}")
    except OSError as error:  # for example: the name is too long for another ".md"
        return f"Markdown çıktısı yazılamadı ({error.strerror})."
    folder, slash, _ = file.path.partition("/")
    store.save_document(
        file.path,
        result.document,
        result.chunks,
        course=folder if slash else "",
        sha256=result.sha256,
        size=result.size,
        mtime_ns=result.mtime_ns,
        candidates=result.candidates,
    )
    return ""


def _refresh(store: Store, index: Path, files: dict[str, _File]) -> None:
    """Bring up to date what depends on all documents: topics, front matter, topic index."""
    store.save_topics(assign_topics(store.all_candidates()))
    documents = store.documents()
    root = index.parent
    links = {path: file.source.relative_to(root).as_posix() for path, file in files.items()}
    try:
        for row in documents:
            with suppress(FileNotFoundError):  # just deleted: the next scan writes it again
                _write_front_matter(_output(index, row["path"]), row)
        _write(index / _TOPIC_INDEX, _topic_index(store, documents, links))
    except OSError as error:
        path = error.filename2 or error.filename  # two if a temporary file could not be renamed
        raise NotdizinError(f"Yazılamadı: {path} ({error.strerror})") from error
    store.mark_refreshed()


def _output(index: Path, path: str) -> Path:
    return index / _MARKDOWN / f"{path}.md"  # keeps a.pdf and a.md apart


def _remove_stale_outputs(folder: Path, wanted: Collection[str]) -> set[str]:
    """Delete the outputs of files that are gone. Returns the paths that still have one.

    This has to come before any writing: when a folder is renamed from "Analiz" to "analiz", the
    old and the new output are the same file on most Macs and Windows PCs.
    """
    present = set()
    for directory, _, names in os.walk(folder, topdown=False):
        for name in names:
            listed, composed = _spellings(folder, Path(directory, name))
            path, suffix = os.path.splitext(composed.relative_to(folder).as_posix())
            if suffix != ".md" or not _kind(path):
                continue  # somebody else has put it here
            if path in wanted and os.path.exists(composed):
                present.add(path)
                continue
            for output in (listed, composed):
                with suppress(OSError):
                    output.unlink()
        for path in _spellings(folder, Path(directory)):
            with suppress(OSError):
                if all(name == ".DS_Store" or name.startswith("._") for name in os.listdir(path)):
                    shutil.rmtree(path)
    return present


def _spellings(folder: Path, path: Path) -> tuple[Path, Path]:
    """An output as it is listed, and with composed letters, as it should have been written.

    Outputs that were copied from a Mac to Linux can have decomposed names. And on a USB stick, a
    Mac lists all names decomposed, but only deletes what is spelled as it was written.
    """
    return path, folder / _nfc(path.relative_to(folder).as_posix())


def _write(path: Path, text: str) -> None:
    """Replace a file in one step. A scan that is killed must not leave half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{os.getpid()}.tmp")
    try:
        temporary.write_text(text, encoding="utf-8", newline="\n")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _body(document: Document) -> str:
    parts = []
    for page in document.pages:
        if page.number:
            parts.append(f"<!-- sayfa: {page.number} -->")
        if page.markdown:
            parts.append(page.markdown)
    return "\n\n".join(parts) + "\n"


def _write_front_matter(output: Path, row: Row) -> None:
    fields = {
        "baslik": row["title"],
        "kaynak": row["path"],
        "tur": row["kind"],
        "ders": row["course"],
        "sayfa_sayisi": row["page_count"],
        "konular": row["topics"],
    }
    if row["kind"] == "md":
        del fields["sayfa_sayisi"]
    # JSON is valid YAML, whatever the title contains.
    lines = [f"{key}: {json.dumps(value, ensure_ascii=False)}" for key, value in fields.items()]
    front_matter = "\n".join(["---", *lines])
    text = output.read_text(encoding="utf-8", errors="replace")
    old, end, body = text.partition(_FRONT_MATTER_END)
    if end and old != front_matter:
        _write(output, front_matter + end + body)


# --- topic index ----------------------------------------------------------------------------------

_ALPHABET = "abcçdefgğhıijklmnoöpqrsştuüvwxyz"


def _topic_index(store: Store, documents: list[Row], links: dict[str, str]) -> str:
    """All topics with their documents, as links to the original files."""
    by_topic: dict[str, list[Row]] = defaultdict(list)
    for row in documents:
        for topic in row["topics"]:
            by_topic[topic].append(row)
    lines = [
        "# Konular",
        "",
        f"{len(documents)} belge, {len(by_topic)} konu. Bu dosyayı notdizin yazar; elle yapılan "
        "değişiklikler sonraki taramada silinir.",
    ]
    for topic in sorted(by_topic, key=_alphabetical):
        pages: dict[int, set[int]] = defaultdict(set)
        for chunk in store.chunks(topic=topic):
            if chunk.citation.page:
                pages[chunk.document_id].add(chunk.citation.page)
        lines += ["", f"## {topic}", ""]
        for row in by_topic[topic]:
            link = "../" + quote(links.get(row["path"], row["path"]))
            lines.append(_topic_entry(row, link, pages[row["id"]]))
    return "\n".join(lines) + "\n"


def _alphabetical(topic: str) -> list[int]:
    return [_ALPHABET.find(char) for char in tr_lower(topic)]


def _topic_entry(row: Row, link: str, pages: set[int]) -> str:
    title = re.sub(r"([\\<\[\]])", r"\\\1", row["title"])
    entry = f"- [{title}]({link})"
    if row["course"]:
        entry += f" ({row['course']})"
    if pages:
        ranges = []
        for first, last in _ranges(pages):
            text = str(first) if first == last else f"{first}–{last}"
            ranges.append(f"[{text}]({link}#page={first})")
        entry += ", s. " + ", ".join(ranges)
    return entry


def _ranges(pages: set[int]) -> list[tuple[int, int]]:
    """``{3, 4, 5, 9}`` -> ``[(3, 5), (9, 9)]``"""
    ranges: list[tuple[int, int]] = []
    for page in sorted(pages):
        if ranges and ranges[-1][1] == page - 1:
            ranges[-1] = (ranges[-1][0], page)
        else:
            ranges.append((page, page))
    return ranges

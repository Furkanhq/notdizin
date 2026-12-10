"""The command line: reads the arguments, asks the engine and prints the answer in Turkish.

The engine is imported inside the commands. Loading it takes longer than showing a help text, and
every process that a scan starts loads this module again.
"""

from __future__ import annotations

import argparse
import errno
import json
import os
import re
import shutil
import sys
import textwrap
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from datetime import datetime
from itertools import groupby
from pathlib import Path
from typing import TYPE_CHECKING, NoReturn

from notdizin import __version__
from notdizin.models import Citation, Hit, NotdizinError, NothingFound, Summary

if TYPE_CHECKING:
    from sqlite3 import Row

    from notdizin.indexer import ScanReport
    from notdizin.store import Store


def main(argv: list[str] | None = None) -> int:
    """Run one command and return the exit code.

    0: done, 1: nothing found or some files failed, 2: wrong call or an error that is explained.
    """
    for stream in (sys.stdout, sys.stderr):
        # On Windows, files and pipes get an old code page. A letter that it lacks must not stop us.
        stream.reconfigure(errors="replace")
    try:
        code = _run(sys.argv[1:] if argv is None else argv)
        sys.stdout.flush()
        return code
    except NothingFound as error:
        _complain(str(error))
        return 1
    except NotdizinError as error:
        _complain(f"Hata: {error}")
        return 2
    except KeyboardInterrupt as stop:
        _complain(f"\n{str(stop) or 'Durduruldu.'}")
        return 130
    except OSError as error:
        # Python writes the rest of the output when it exits, which must not fail once more.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        if _lost_reader(error):
            return 141  # what a shell reports for other programs in this case
        _complain(f"Hata: {error}")  # the disk is full, our folder was deleted, …
        return 2


def _complain(text: str) -> None:
    print("\n".join(_CONTROLS.sub("?", line) for line in text.split("\n")), file=sys.stderr)


def _lost_reader(error: OSError) -> bool:
    """Whether the program behind a pipe has ended: ``notdizin ara türev | head -3``"""
    on_windows = sys.platform == "win32" and error.errno == errno.EINVAL
    return on_windows or isinstance(error, BrokenPipeError)


def _run(argv: list[str]) -> int:
    if not argv:
        _build_parser().print_help()
        return 2
    try:
        args = _parse(argv)
    except SystemExit:  # --help and --version have printed their answer
        return 0
    return args.run(args, _Screen())


# --- Commands ------------------------------------------------------------------------------------


def _scan(args: argparse.Namespace, screen: _Screen) -> int:
    from notdizin.indexer import scan

    root = _folder(args.folder)
    screen.show("Dosyalar inceleniyor…")
    try:
        report = scan(
            root, ocr=args.ocr, force=args.force, jobs=args.jobs, progress=screen.show_progress
        )
    except KeyboardInterrupt:
        how = "--bastan olmadan başlatırsanız" if args.force else "Yeniden başlattığınızda"
        raise KeyboardInterrupt(f"Tarama yarıda kaldı. {how} kaldığı yerden sürer.") from None
    finally:
        screen.show("")
    _remember(root)
    with _open(str(root)) as (_, store):
        _print_report(report, store.stats(), root, args.force, screen)
    return 1 if report.failed else 0


def _search(args: argparse.Namespace, screen: _Screen) -> int:
    from notdizin.search import missing, search, suggest

    query = _query(args.words)
    if not re.sub(r'-("[^"]*"|\S+)', "", query).strip():  # only words to exclude
        raise NotdizinError("Aranacak bir sözcük yazın. Başında “-” olanlar sonuçlardan çıkarılır.")
    with _open(args.folder) as (root, store):
        _check_filters(store, args.course, args.topic)
        started = time.perf_counter()
        hits = search(
            store, query, limit=args.limit, course=args.course, topic=args.topic, kind=args.kind
        )
        suggestion = suggest(store, query)
        unknown = missing(store, suggestion or query)
        milliseconds = (time.perf_counter() - started) * 1000
    if args.json:
        from notdizin.jsondata import hit_data

        found = [{**hit_data(hit), "snippet": _MARKS.sub("", hit.snippet)} for hit in hits]
        answer = {"hits": found, "suggestion": suggestion, "missing": unknown}
        _print_json({**answer, "ms": round(milliseconds, 1)})
        return 0 if hits else 1
    if suggestion:
        print(f"“{query}” notlarda geçmiyor, “{screen.paint(suggestion, 'title')}” arandı.\n")
    if hits:
        _print_hits(hits, unknown, root, screen)
        more = f" (daha fazlası için -n {4 * args.limit})" if len(hits) == args.limit else ""
        footer = f"{len(hits)} sonuç{more} · {milliseconds:.0f} ms · {_short(root)}"
        print(screen.paint(footer, "quiet"))
    else:
        filters = {"--ders": args.course, "--konu": args.topic, "--tur": args.kind}
        used = ", ".join(name for name, value in filters.items() if value is not None)
        hint = f" {used} olmadan da deneyin." if used else ""
        print(f"“{query}” için sonuç yok.{hint}")
        print(screen.paint(_short(root), "quiet"))
    return 0 if hits else 1


def _summarize(args: argparse.Namespace, screen: _Screen) -> int:
    from notdizin.summarize import OLLAMA_URL, recipient, summarize

    if args.ollama_url and not args.ollama:
        raise NotdizinError("--ollama-url tek başına kullanılmaz, --ollama MODEL de yazın.")
    url = args.ollama_url or OLLAMA_URL
    with _open(args.folder) as (root, store):
        _check_filters(store, args.course)
        if args.ollama:
            if place := recipient(args.ollama, url):
                notice = f"Not metni bu bilgisayarın dışına, {place} adresine gönderilir."
                print(notice, file=sys.stderr)
            screen.show(f"{args.ollama} özeti yazıyor, birkaç dakika sürebilir…")
        try:
            summary = summarize(
                store,
                _query(args.words),
                sentences=args.sentences,
                course=args.course,
                ollama_model=args.ollama,
                ollama_url=url,
            )
        finally:
            screen.show("")
    if args.json:
        from notdizin.jsondata import summary_data

        _print_json(summary_data(summary))
    else:
        _print_summary(summary, args.sentences, root, screen)
    return 0


def _topics(args: argparse.Namespace, screen: _Screen) -> int:
    with _open(args.folder) as (_, store):
        _check_filters(store, args.course)
        topics = store.topics(args.course)
    if args.json:
        from notdizin.jsondata import topics_data

        _print_json(topics_data(topics))
    elif topics:
        width = max(len(label) for label, _, _ in topics)
        print(screen.paint(f"{'konu':<{width}}  belge  geçtiği yer", "quiet"))
        for label, documents, chunks in topics:
            print(f"{screen.paint(label):<{width}}  {documents:>5}  {chunks:>11}")
    else:
        print("Konu bulunamadı.")
    return 0 if topics else 1


def _documents(args: argparse.Namespace, screen: _Screen) -> int:
    with _open(args.folder) as (root, store):
        _check_filters(store, args.course, args.topic)
        rows = store.documents(args.course, args.topic)
    if args.json:
        from notdizin.jsondata import document_data

        _print_json([document_data(row) for row in rows])
    elif rows:
        _print_documents(rows, root, screen)
    else:
        print("Belge bulunamadı.")
    return 0 if rows else 1


def _status(args: argparse.Namespace, screen: _Screen) -> int:
    with _open(args.folder) as (root, store):
        stats, courses, rows = store.stats(), store.courses(), store.documents()
        unread = store.unread()
    pdfs = sum(row["kind"] == "pdf" for row in rows)
    changed = max((row["indexed_at"] for row in rows), default="")
    fields = {
        "Klasör": str(root),
        "Belge": f"{len(rows)} ({pdfs} PDF, {len(rows) - pdfs} Markdown)",
        "Uzunluk": f"{_thousands(stats['words'])} sözcük, {_thousands(stats['pages'])} PDF sayfası",
        "Konu": _thousands(stats["topics"]),
        "Ders": ", ".join(f"{name or _NO_COURSE} ({count})" for name, count in courses),
        "Son değişiklik": changed and f"{datetime.fromisoformat(changed):%d.%m.%Y %H:%M}",
    }
    for name, value in fields.items():
        if value:
            print(f"{screen.paint(f'{name:<16}', 'quiet')}{screen.wrap(value, 16).lstrip()}")
    print()
    warnings = [(row["path"], warning) for row in rows for warning in row["warnings"]]
    _print_messages("Uyarılar", warnings, "warning", screen)
    _print_messages("Okunmayan dosyalar", unread, "error", screen)
    return 0


def _web(args: argparse.Namespace, screen: _Screen) -> int:
    from notdizin.web import serve

    serve(_find_root(args.folder), port=args.port, open_browser=args.open_browser)
    return 0


# --- Finding the index ---------------------------------------------------------------------------


@contextmanager
def _open(folder: str | None) -> Iterator[tuple[Path, Store]]:
    """The folder to read and its index."""
    from notdizin.indexer import INDEX_DIR
    from notdizin.store import Store

    root = _find_root(folder)
    with Store(root / INDEX_DIR / "index.db", readonly=True) as store:
        if store.needs_refresh():
            print(
                "Uyarı: Son tarama tamamlanmamış, sonuçlar eksik olabilir. "
                f'Tamamlamak için: notdizin tara "{root}"',
                file=sys.stderr,
            )
        yield root, store


def _find_root(folder: str | None) -> Path:
    """The given folder, else the one we are in, else the one scanned last."""
    from notdizin.indexer import find_index

    if folder is not None:
        start = _folder(folder)
        return find_index(start) or start  # opening it explains that it has not been scanned
    last = _last_folder()
    for start in (Path.cwd(), last):
        if start and (root := find_index(start)):
            return root
    if last and not last.exists():
        raise NotdizinError(
            f"En son taranan klasör yerinde yok: {_short(last)}\n"
            "Taşıdıysanız yeni yerini tarayın: notdizin tara KLASÖR"
        )
    raise NotdizinError(
        "Taranmış bir klasör bulunamadı. Önce notlarınızın klasörünü tarayın: notdizin tara KLASÖR"
    )


def _folder(name: str) -> Path:
    folder = os.path.expanduser(name)
    if os.path.isfile(folder):
        raise NotdizinError(f"“{name}” bir dosya. İçinde bulunduğu klasörü yazın.")
    if not os.path.isdir(folder):  # also an empty name, which Path takes for the current folder
        raise NotdizinError(
            f"“{name}” diye bir klasör yok. Adında boşluk varsa düz tırnak içine alın."
        )
    return Path(folder).resolve()


def _state_file() -> Path:
    return Path(os.environ.get("NOTDIZIN_STATE") or os.path.expanduser("~/.notdizin.json"))


def _remember(root: Path) -> None:
    with suppress(OSError):  # only a convenience
        _state_file().write_text(json.dumps({"klasor": str(root)}), encoding="utf-8")


def _last_folder() -> Path | None:
    """The folder scanned last. It can be gone by now."""
    with suppress(OSError, ValueError, LookupError, TypeError):
        return Path(json.loads(_state_file().read_text(encoding="utf-8"))["klasor"]).resolve()
    return None


def _check_filters(store: Store, course: str | None, topic: str | None = None) -> None:
    """A misspelled filter is a wrong call and not an empty result."""
    from notdizin.text import fold

    if course is not None and not store.documents(course=course):
        names = ", ".join(name for name, _ in store.courses() if name)
        hint = f"Dersler: {names}" if names else "Her alt klasör bir derstir, burada hiç yok."
        raise NotdizinError(f"“{course or _NO_COURSE}” adında bir ders yok. {hint}")
    if topic is not None and not store.documents(topic=topic):
        similar = [label for label, _, _ in store.topics() if fold(topic) in fold(label)]
        everything = f'Tümü: notdizin konular -k "{store.path.parents[1]}"'
        hint = f"Benzerleri: {', '.join(similar[:5])}" if similar else everything
        raise NotdizinError(f"“{topic}” adında bir konu yok. {hint}")


# --- Printing ------------------------------------------------------------------------------------

_STYLES = {
    "title": "1",  # bold
    "source": "36",  # cyan
    "match": "30;43",  # black on yellow, readable on light and dark backgrounds
    "quiet": "2",  # faint
    "warning": "33",  # yellow
    "error": "31",  # red
}
_NO_COURSE = "ana klasör"  # the name of the folder itself where courses are listed
_MARKS = re.compile("[\x02\x03]")  # around the matches in a snippet
_CONTROLS = re.compile(r"[^\x02\x03\x20-\x7e\xa0-\U0010ffff]")


class _Screen:
    """What stdout can show. Files and pipes get plain text with one line for each paragraph."""

    def __init__(self) -> None:
        self.is_terminal = sys.stdout.isatty() and _understands_escapes()
        self.has_colour = self.is_terminal and not os.environ.get("NO_COLOR")
        self.width = min(shutil.get_terminal_size().columns, 100) if self.is_terminal else 0

    def paint(self, text: str, style: str = "") -> str:
        text = _CONTROLS.sub("?", text)  # a file name must not control the terminal
        return f"\x1b[{_STYLES[style]}m{text}\x1b[0m" if style and self.has_colour else text

    def source(self, citation: Citation, root: Path) -> str:
        return self.link(citation.label(), root, citation.path)

    def link(self, text: str, root: Path, path: str) -> str:
        """Text that opens a note when it is clicked, in terminals that know OSC 8."""
        from notdizin.indexer import source_file

        text = self.paint(text, "source")
        if not self.is_terminal:
            return text
        return f"\x1b]8;;{source_file(root, path).as_uri()}\x1b\\{text}\x1b]8;;\x1b\\"

    def wrap(self, text: str, indent: int = 0, style: str = "") -> str:
        """An indented paragraph."""
        lines = [text]
        if self.width:
            lines = textwrap.wrap(text, max(self.width - indent, 20), break_on_hyphens=False)
        return "\n".join(" " * indent + self.paint(line, style) for line in lines)

    def show(self, text: str) -> None:
        """Replace the last line, for someone who is waiting in front of a terminal."""
        if self.is_terminal:
            print(f"\r\x1b[K{self.paint(text[: self.width - 1])}", end="", flush=True)

    def show_progress(self, done: int, total: int, path: str) -> None:
        if self.is_terminal:
            bar = "█" * (20 * done // total)
            self.show(f"{bar:░<20} {done}/{total}  {path}")
        else:
            print(f"[{done}/{total}] {self.paint(path)}", flush=True)


def _understands_escapes() -> bool:
    if sys.platform != "win32":
        return os.environ.get("TERM") != "dumb"
    import ctypes

    # Older consoles print escape codes as text unless they are told to follow them.
    kernel32 = ctypes.windll.kernel32
    return bool(kernel32.SetConsoleMode(kernel32.GetStdHandle(-11), 7))


def _print_report(
    report: ScanReport, stats: dict, root: Path, from_zero: bool, screen: _Screen
) -> None:
    """The summary comes last, where it can be seen without scrolling."""
    from notdizin.indexer import INDEX_DIR, OFFICE_FILE

    _print_messages("Uyarılar", report.warnings, "warning", screen)
    _print_messages("Okunamayan dosyalar", report.failed, "error", screen)
    skipped = [(path, OFFICE_FILE) for path in report.skipped]
    _print_messages("Atlanan dosyalar", skipped, "warning", screen)
    counts = {
        "okundu" if from_zero else "yeni": report.added,
        "güncellendi": report.updated,
        "silindi": report.removed,
        "değişmedi": report.unchanged,
        "okunamadı": len(report.failed),
        "atlandı": len(report.skipped),
    }
    changes = ", ".join(f"{_thousands(count)} {name}" for name, count in counts.items() if count)
    seconds = f"{report.seconds:.1f}".replace(".", ",")
    documents, topics = _thousands(stats["documents"]), _thousands(stats["topics"])
    print(f"{screen.paint('Tarama bitti:', 'title')} {changes or 'not bulunamadı'} ({seconds} sn)")
    print(f"Dizinde {documents} belge ve {topics} konu var.")
    print(f"Temiz Markdown metinler ve konu dizini: {_short(root / INDEX_DIR)}")
    if stats["warnings"] > len(report.warnings):
        print(f'Önceki taramaların uyarıları için: notdizin durum -k "{root}"')


def _print_messages(
    heading: str, messages: list[tuple[str, str]], style: str, screen: _Screen
) -> None:
    if not messages:
        return
    print(screen.paint(f"{heading} ({len(messages)})", style))
    paths: dict[str, list[str]] = {}
    for path, message in messages:
        paths.setdefault(message, []).append(path)
    for message, names in paths.items():
        for name in names:
            print(f"  {screen.paint(name, 'title')}")
        print(screen.wrap(message, 4))
    print()


def _print_hits(hits: list[Hit], unknown: list[str], root: Path, screen: _Screen) -> None:
    complete = True
    for number, hit in enumerate(hits, 1):
        if complete and hit.score < 1:
            complete = False
            heading = "Sözcüklerin yalnızca bir kısmını içerenler:"
            if unknown:
                names = ", ".join(f"“{word}”" for word in unknown)
                heading = f"{names} notlarda geçmiyor. Öteki sözcükleri içerenler:"
            print(screen.paint(heading, "quiet") + "\n")
        print(f"{number:>2}  {screen.paint(hit.chunk.title, 'title')}")
        print(f"    {screen.source(hit.citation, root)}")
        print(_highlight(screen.wrap(hit.snippet, 4), screen))
        if hit.topics:
            print(screen.wrap(", ".join(hit.topics), 4, "quiet"))
        print()


def _highlight(text: str, screen: _Screen) -> str:
    """Paint the matches, word by word because a line can end inside of them."""

    def paint(match: re.Match[str]) -> str:
        return re.sub(r"\S+", lambda word: screen.paint(word[0], "match"), match[1])

    return re.sub("\x02(.*?)\x03", paint, text, flags=re.S)


def _print_summary(summary: Summary, wanted: int, root: Path, screen: _Screen) -> None:
    print(screen.paint(summary.title, "title"))
    for note in summary.notes:
        print(screen.wrap(note, style="quiet"))
    print()
    for sentence in summary.sentences:
        for line in sentence.text.split("\n"):  # a list has several
            print(screen.wrap(line, 2))
        for citation in sentence.citations:
            print(f"    {screen.source(citation, root)}")
        print()
    _, _, model = summary.method.partition("ollama:")
    origin = f"{model} modeli yazdı, kaynağından denetleyin" if model else "notlardan aynen alındı"
    count = f"{len(summary.sentences)} cümle"
    if len(summary.sentences) < wanted and not model:
        count += ", uygun başkası yok"
    footer = f"{count} · {origin} · {_short(root)}"
    print(screen.paint(footer, "quiet"))


def _print_documents(rows: list[Row], root: Path, screen: _Screen) -> None:
    for course, documents in groupby(rows, key=lambda row: row["course"]):
        print(screen.paint(course or _NO_COURSE, "title"))
        for row in documents:
            size = f", {row['page_count']} sayfa" if row["kind"] == "pdf" else ""
            print(f"  {screen.paint(row['title'])}")
            print(f"    {screen.link(row['path'] + size, root, row['path'])}")
            if row["topics"]:
                print(screen.wrap(", ".join(row["topics"]), 4, "quiet"))
            for warning in row["warnings"]:
                print(screen.wrap(f"Uyarı: {warning}", 4, "warning"))
        print()
    print(screen.paint(f"{_thousands(len(rows))} belge", "quiet"))


def _thousands(number: int) -> str:
    return f"{number:,}".replace(",", ".")


def _short(path: Path) -> str:
    """``~/Dersler`` instead of ``/home/ada/Dersler``"""
    with suppress(ValueError):
        return str("~" / path.relative_to(os.path.expanduser("~")))
    return str(path)


def _print_json(data: object) -> None:
    is_utf8 = sys.stdout.encoding.lower().replace("-", "") == "utf8"
    print(json.dumps(data, ensure_ascii=not is_utf8, indent=2))


# --- Arguments -----------------------------------------------------------------------------------


# The words of argparse that can appear with our options.
_HEADINGS = {"positional arguments": "Argümanlar", "options": "Seçenekler"}
_MESSAGES = {
    r".* required: KLASÖR": "Notlarınızın klasörünü yazın, örneğin: notdizin tara ~/Dersler",
    r".* required: SORGU": "Ne arayacağınızı yazın, örneğin: notdizin ara zincir kuralı",
    r".* required: HEDEF": "Neyi özetleyeceğinizi yazın, örneğin: notdizin ozetle integral.pdf",
    r"^argument KOMUT: invalid choice: (['\"])(.*?)\1.*": r"“\2” diye bir komut yok. "
    r"Komutlar: tara, ara, ozetle, konular, belgeler, durum, web\nAramak için: notdizin ara \2",
    r"expected one argument": "bir değer yazın",
    r"ignored explicit argument .*": "değer almaz",
    r"^argument ": "",
}


class _Formatter(argparse.RawDescriptionHelpFormatter):
    def add_usage(self, usage, actions, groups, prefix="Kullanım: "):
        super().add_usage(usage, actions, groups, prefix)

    def start_section(self, heading):
        super().start_section(_HEADINGS.get(heading, heading))


class _Parser(argparse.ArgumentParser):
    """argparse in Turkish."""

    def __init__(self, *, epilog: str = "", **options) -> None:
        super().__init__(
            add_help=False,
            allow_abbrev=False,
            formatter_class=_Formatter,
            epilog=textwrap.dedent(epilog),
            **options,
        )

    def error(self, message: str) -> NoReturn:
        for english, turkish in _MESSAGES.items():
            message = re.sub(english, turkish, message)
        raise NotdizinError(f"{message}\nYardım: {self.prog} --help")


def _build_parser() -> _Parser:
    help_option = {"action": "help", "help": "Bu yardımı gösterir"}
    parser = _Parser(
        prog="notdizin",
        description="PDF ve Markdown ders notlarınızı bu bilgisayarda aranabilir hâle getirir,\n"
        "konularına göre etiketler ve kaynak göstererek özetler.",
        epilog="""\
            Örnekler:
              notdizin tara ~/Dersler
              notdizin ara zincir kuralı
              notdizin ozetle integral.pdf
              notdizin web
            """,
    )
    commands = parser.add_subparsers(
        title="Komutlar",
        metavar="KOMUT",
        dest="command",
        help="Ayrıntısı için: notdizin KOMUT --help",
    )
    options = parser.add_argument_group("Seçenekler")
    options.add_argument("-h", "--help", **help_option)
    options.add_argument(
        "--version", action="version", version=f"notdizin {__version__}", help="Sürümü gösterir"
    )

    def add(run: Callable, names: str, text: str, details: str = "") -> _Parser:
        name, *aliases = names.split()
        command = commands.add_parser(
            name, aliases=aliases, help=text, description=f"{text}.", epilog=details
        )
        command.set_defaults(run=run)
        command.add_argument("-h", "--help", **help_option)
        return command

    scan = add(
        _scan,
        "tara index",
        "Bir klasördeki notları okur ve aranabilir hâle getirir",
        """\
        Sonraki taramalar yalnızca yeni ve değişen dosyaları okur. Notlarınız değiştirilmez;
        temiz Markdown metinler ve konu dizini klasörün içindeki _notdizin klasörüne yazılır.

        Örnekler:
          notdizin tara ~/Dersler
          notdizin tara "~/Ders Notları" --bastan
        """,
    )
    scan.add_argument("folder", metavar="KLASÖR", help="Notlarınızın bulunduğu klasör")
    scan.add_argument(
        "--ocr-yok",
        dest="ocr",
        action="store_false",
        help="Fotoğraf ya da görüntü olan sayfalardaki metni tanımaz (OCR yapmaz)",
    )
    scan.add_argument(
        "--bastan",
        dest="force",
        action="store_true",
        help="Değişmeyenler dâhil bütün dosyaları yeniden okur",
    )
    scan.add_argument(
        "--is",
        dest="jobs",
        type=_number(1000),
        metavar="SAYI",
        help="Aynı anda okunacak dosya sayısı (verilmezse işlemciye göre)",
    )

    search = add(
        _search,
        "ara search",
        "Notlarda arar",
        """\
        Sözcükler çekimli hâlleriyle de bulunur, Türkçe harf kullanmak gerekmez. Soru işareti,
        kesme işareti ya da parantez varsa sorguyu çift tırnak içine alın.

        Örnekler:
          notdizin ara zincir kuralı
          notdizin ara "Bayes'in teoremi nedir?"
          notdizin ara türev -integral            (“integral” geçen yerler hariç)
          notdizin ara "merkezi limit" teoremi    (“merkezi limit” yan yana)
          notdizin ara '"merkezi limit"'          (tek ifade; macOS ve Linux'ta)
          notdizin ara olasılık --ders istatistik --tur pdf -n 20
        """,
    )
    search.add_argument("words", nargs="+", metavar="SORGU", help="Aranacak sözcükler")
    search.add_argument(
        "-n",
        dest="limit",
        type=_number(1000),
        default=5,
        metavar="SAYI",
        help="En çok bu kadar sonuç gösterir (varsayılan: %(default)s)",
    )

    summarize = add(
        _summarize,
        "ozetle summarize",
        "Bir dosyayı ya da konuyu özetler, bir soruya uyan cümleleri toplar",
        """\
        Özet, notlardan aynen alınan cümlelerden oluşur. --ollama ile bu bilgisayardaki bir dil
        modeli yazar; geçerli kaynak göstermeyen cümleler atılır. Dosya adını uzantısıyla yazın:
        “integral.pdf” o dosyadır, “integral” ise bütün notlardaki o konu. Soru işareti, kesme
        işareti ya da parantez varsa sorguyu çift tırnak içine alın.

        Örnekler:
          notdizin ozetle integral.pdf
          notdizin ozetle merkezi limit teoremi -c 5
          notdizin ozetle "sayfa hatası nasıl oluşur?"
        """,
    )
    summarize.add_argument(
        "words", nargs="+", metavar="HEDEF", help="Dosya adı, konu ya da aranacak sözcükler"
    )
    summarize.add_argument(
        "-c",
        dest="sentences",
        type=_number(1000),
        default=7,
        metavar="SAYI",
        help="Cümle sayısı; kısa bir liste tek cümle sayılır (varsayılan: %(default)s)",
    )
    summarize.add_argument(
        "--ollama",
        metavar="MODEL",
        help="Özeti bu Ollama modeline yazdırır; adı “cloud” ile biten modellerde not metni "
        "ollama.com'a gönderilir",
    )
    summarize.add_argument(
        "--ollama-url",
        metavar="ADRES",
        help="Ollama'nın adresi; başka bir bilgisayarsa not metni oraya gönderilir",
    )

    topics = add(_topics, "konular topics", "Konuları ve kaç belgede geçtiklerini gösterir")
    documents = add(_documents, "belgeler docs", "Dizindeki belgeleri konularıyla gösterir")
    status = add(_status, "durum status", "Taranan klasörü, belge sayılarını ve uyarıları gösterir")

    web = add(
        _web,
        "web",
        "Notları tarayıcıda açar; sayfaya yalnızca bu bilgisayardan erişilir",
    )
    web.add_argument(
        "--port",
        type=_number(65535),
        default=8765,
        metavar="SAYI",
        help="Bağlantı noktası (varsayılan: %(default)s)",
    )
    web.add_argument(
        "--tarayici-acma",
        dest="open_browser",
        action="store_false",
        help="Tarayıcıyı açmaz, yalnızca adresi yazar",
    )

    for command in (search, summarize, topics, documents):
        command.add_argument(
            "--ders",
            dest="course",
            type=_course,
            metavar="DERS",
            help="Yalnızca bu ders (taranan klasörün hemen içindeki klasörün adı)",
        )
    for command in (search, documents):
        command.add_argument("--konu", dest="topic", metavar="KONU", help="Yalnızca bu konu")
    search.add_argument(
        "--tur", dest="kind", type=_kind, metavar="TÜR", help="Yalnızca bu dosya türü: pdf ya da md"
    )
    for command in (search, summarize, topics, documents):
        command.add_argument("--json", action="store_true", help="Sonucu JSON olarak yazar")
    for command in (search, summarize, topics, documents, status, web):
        command.add_argument(
            "-k",
            "--klasor",
            dest="folder",
            metavar="KLASÖR",
            help="Taranmış klasör (verilmezse içinde bulunduğunuz, yoksa en son taranan)",
        )
    return parser


def _number(most: int) -> Callable[[str], int]:
    def convert(text: str) -> int:
        if text.isdecimal() and 1 <= int(text) <= most:
            return int(text)
        raise argparse.ArgumentTypeError(f"1 ile {most} arasında bir sayı yazın, “{text}” değil")

    return convert


def _course(text: str) -> str:
    """The files directly in the folder are listed as a course without a name."""
    return "" if text.lower() == _NO_COURSE else text


def _kind(text: str) -> str:
    if text.lower() in ("pdf", "md"):
        return text.lower()
    raise argparse.ArgumentTypeError(f"pdf ya da md yazın, “{text}” değil")


_ASCII = str.maketrans("çğıöşü", "cgiosu")
_MINUS = "\0"  # cannot be part of an argument
_COMMANDS = ("tara", "ara", "ozetle", "konular", "belgeler", "durum", "web")
_COUNT_OPTIONS = {"ara": "n", "search": "n", "ozetle": "c", "summarize": "c"}
# "-ders" would mean "without the word ders", and "—" is what some programs make of "--".
_ONE_DASH = re.compile(r"[-–—]((?:ders|konu|tur|json|klasor|ollama|ollama-url)(?:=.*)?)")


def _parse(argv: list[str]) -> argparse.Namespace:
    args, rest = _build_parser().parse_known_args(_prepare(argv))
    words = getattr(args, "words", None)
    unknown = [word for word in rest if words is None or word.startswith("-")]
    if unknown:
        command = f" {args.command}" if args.command else ""
        hint = "" if unknown[0].startswith("-") else " Boşluk içeren adları düz tırnak içine alın."
        if hint and args.command not in ("tara", "index"):
            hint = f" Önüne seçeneğini yazın, örneğin -k KLASÖR.{hint}"
        raise NotdizinError(
            f"Tanınmayan argüman: {' '.join(unknown)}.{hint}\nYardım: notdizin{command} --help"
        )
    if words:  # what follows an option belongs to the query too: ara türev --json limit
        args.words = [word.replace(_MINUS, "-") for word in words + rest]
    return args


def _prepare(argv: list[str]) -> list[str]:
    """Allow what argparse does not: ``özetle --klasör`` and words to exclude (``-integral``)."""
    if argv[0].startswith("-") and argv[0] not in ("-h", "--help", "--version"):
        raise NotdizinError(
            f"Önce komutu, sonra seçenekleri yazın: notdizin KOMUT … {argv[0]} …\n"
            "Yardım: notdizin --help"
        )
    argv = [re.sub("^--[^=]+", lambda name: name[0].translate(_ASCII), word) for word in argv]
    if (command := argv[0].lower().translate(_ASCII)) in _COMMANDS:  # Özetle
        argv[0] = command
    count = _COUNT_OPTIONS.get(argv[0])
    if count:  # "-n5" is an option, "-normal" is a word
        for word in argv:
            if option := _ONE_DASH.fullmatch(word.translate(_ASCII)):
                raise NotdizinError(f"Seçeneğin başında iki tire olur: --{option[1]}")
        excluded = rf'^-(?!{count}\d)(?=[^\W_]{{2}}|")'
        argv = [re.sub(excluded, _MINUS, word) for word in argv]
    return argv


def _query(words: list[str]) -> str:
    """One query from the arguments. The shell has removed the quotes of ``"merkezi limit" z``."""
    if len(words) == 1:
        return words[0]
    return " ".join(re.sub(r'^(-?)([^"]*\s[^"]*)$', r'\1"\2"', word) for word in words)

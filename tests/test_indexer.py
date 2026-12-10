import json
import multiprocessing
import os
import re
import signal
import subprocess
import sys
import time
import unicodedata
from pathlib import Path
from urllib.parse import unquote

import pytest
from fixtures.tesseract import install_tesseract, without_text_recognition

from notdizin import indexer
from notdizin.indexer import INDEX_DIR, find_index, scan, source_file
from notdizin.models import Document, NotdizinError, Page
from notdizin.store import Store
from notdizin.text import fold

TERM = "kuantum dolanıklığı"


@pytest.fixture(autouse=True)
def light_processes(monkeypatch):
    """New processes load the main script again. Here that is pytest, which they do not need."""
    monkeypatch.delattr("__main__.__file__", raising=False)


@pytest.fixture
def root(tmp_path):
    folder = tmp_path / "Ders Notları"
    folder.mkdir()
    return folder


def write(root, path, text="# Başlık\n\nBir cümle."):
    file = root / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text, encoding="utf-8")
    return file


def write_pdf(root, path, *pages):
    from reportlab.pdfgen.canvas import Canvas

    file = root / path
    file.parent.mkdir(parents=True, exist_ok=True)
    canvas = Canvas(str(file))
    for heading, text in pages:
        canvas.setFont("Helvetica-Bold", 20)
        canvas.drawString(72, 760, heading)
        canvas.setFont("Helvetica", 11)
        for number, line in enumerate(text.split("\n")):
            canvas.drawString(72, 720 - 16 * number, line)
        canvas.showPage()
    canvas.save()
    return file


def write_scanned_pdf(root, path, pages=1):
    from PIL import Image

    image = Image.new("L", (600, 800), 200)
    image.save(root / path, "PDF", save_all=True, append_images=[image] * (pages - 1))


def indexed(root):
    """The document rows by path."""
    with Store(root / INDEX_DIR / "index.db", readonly=True) as store:
        return {row["path"]: row for row in store.documents()}


def text_of(root, path):
    with Store(root / INDEX_DIR / "index.db", readonly=True) as store:
        doc_id = next(row["id"] for row in store.documents() if row["path"] == path)
        return "\n".join(chunk.text for chunk in store.chunks(document_id=doc_id))


def outputs(root):
    folder = root / INDEX_DIR / "markdown"
    return {file.relative_to(folder).as_posix() for file in folder.rglob("*") if file.is_file()}


def read_output(root, path):
    """Front matter as a dict, and the body."""
    text = (root / INDEX_DIR / "markdown" / f"{path}.md").read_text(encoding="utf-8")
    _, front_matter, body = re.split(r"^---\n", text, maxsplit=2, flags=re.M)
    fields = (line.split(": ", 1) for line in front_matter.splitlines())
    return {key: json.loads(value) for key, value in fields}, body


def topic_index(root):
    return (root / INDEX_DIR / "KONULAR.md").read_text(encoding="utf-8")


def counts(report):
    return report.added, report.updated, report.removed, report.unchanged


# --- what a scan produces -------------------------------------------------------------------------


def test_scan_writes_index_and_markdown(root):
    write(root, "Fizik/hafta 1/optik.md", f'# Optik: "ışık"\n\n## {TERM.title()}\n\nFotonlar.')
    write(root, "özet.md", "---\ntags: [tekrar]\n---\n# Özet\n\nKısa.")

    report = scan(root)
    assert counts(report) == (2, 0, 0, 0)
    assert report.failed == report.warnings == []
    rows = indexed(root)
    assert {path: row["course"] for path, row in rows.items()} == {
        "Fizik/hafta 1/optik.md": "Fizik",
        "özet.md": "",
    }
    fields, body = read_output(root, "Fizik/hafta 1/optik.md")
    assert fields == {
        "baslik": 'Optik: "ışık"',
        "kaynak": "Fizik/hafta 1/optik.md",
        "tur": "md",
        "ders": "Fizik",
        "konular": rows["Fizik/hafta 1/optik.md"]["topics"],
    }
    assert TERM in fields["konular"]
    assert body.strip() == f'# Optik: "ışık"\n\n## {TERM.title()}\n\nFotonlar.'
    assert read_output(root, "özet.md")[0]["konular"] == ["tekrar"]


def test_pdf_pages_are_marked_and_linked(root):
    write_pdf(  # without Turkish letters, which Helvetica does not have
        root,
        "fizik/ders (1).pdf",
        ("Kuantum Tuneli", "Kuantum tuneli her yerde.\nKuantum tuneli onemli."),
        ("Giris", "Bu sayfada kuantum tuneli var."),
        ("Baska", "Burada bambaska bir sey anlatilir."),
        ("Son", "Kuantum tuneli yine burada."),
    )
    write(root, "fizik/ders (1).md")
    assert counts(scan(root)) == (2, 0, 0, 0)
    assert outputs(root) == {"fizik/ders (1).pdf.md", "fizik/ders (1).md.md"}

    fields, body = read_output(root, "fizik/ders (1).pdf")
    assert (fields["tur"], fields["sayfa_sayisi"]) == ("pdf", 4)
    assert re.findall(r"<!-- sayfa: (\d) -->", body) == ["1", "2", "3", "4"]
    assert body.index("sayfa: 3") < body.index("bambaska") < body.index("sayfa: 4")
    link = "../fizik/ders%20%281%29.pdf"
    section = topic_index(root).split("## kuantum tuneli\n")[1].split("\n## ")[0]
    assert section.strip().endswith(f"(fizik), s. [1–2]({link}#page=1), [4]({link}#page=4)")


def test_every_link_of_the_topic_index_opens_the_original(root):
    names = ["Hafta 1 (özet).md", "50% [taslak] #2.md", "a&b+c'd/İĞÜŞ ıö.md", "düz.md"]
    files = {write(root, name, f"# {name} <int> \\\\\n\n## {TERM}\n\nMetin.") for name in names}
    scan(root)

    text = topic_index(root)
    links = re.findall(r"^- \[.* \\<int> \\\\\]\((\S+)\)", text, flags=re.M)
    assert len(links) == text.count("\n- ") > 0
    assert "#" not in "".join(links)  # would be taken for the place inside the file
    targets = {(root / INDEX_DIR / unquote(link)).resolve(strict=True) for link in links}
    assert {os.stat(target).st_ino for target in targets} == {os.stat(f).st_ino for f in files}


def test_decomposed_file_names_are_stored_composed_and_still_open(root):
    name = "türev ığdır çözümü.md"
    write(root, unicodedata.normalize("NFD", name), f"# Not\n\n## {TERM}\n\nMetin.")
    assert counts(scan(root)) == (1, 0, 0, 0)

    assert list(indexed(root)) == [name]
    assert "Metin." in source_file(root, name).read_text(encoding="utf-8")
    link = re.search(r"\((\.\./\S+)\)", topic_index(root))[1]
    assert (root / INDEX_DIR / unquote(link)).exists()
    assert counts(scan(root)) == (0, 0, 0, 1)


# --- which files are scanned ----------------------------------------------------------------------


def test_only_visible_notes_are_scanned(root):
    write(root, "Not.MD")
    write(root, "a/b/uzun.Markdown")
    for path in (
        "belge.txt",
        ".gizli.md",
        ".obsidian/not.md",
        "site/node_modules/paket/README.md",
        "venv/lib/not.md",
        "alt/_notdizin/markdown/eski.md.md",
    ):
        write(root, path)
    scan(root)
    assert set(indexed(root)) == {"Not.MD", "a/b/uzun.Markdown"}


def test_links_must_not_lead_out_of_the_folder(root, tmp_path):
    outside = write(tmp_path, "başka/özel.md")
    write(root, "asıl/not.md")
    try:
        (root / "dışarı.md").symlink_to(outside)
        (root / "dışarı").symlink_to(outside.parent, target_is_directory=True)
        (root / "kopuk.md").symlink_to(root / "yok.md")
        (root / "döngü").symlink_to(root, target_is_directory=True)
        (root / "içeri.md").symlink_to(root / "asıl/not.md")
        (root / "kendisi.md").symlink_to(root / "kendisi.md")
    except OSError:
        pytest.skip("symbolic links are not allowed here")
    assert [path for path, _ in scan(root).failed] == ["kendisi.md"]
    assert set(indexed(root)) == {"asıl/not.md", "içeri.md"}


@pytest.mark.parametrize("linked", ["", "markdown", "markdown/Fizik"])
@pytest.mark.parametrize("force", [False, True])
def test_index_folder_behind_a_link_is_refused(root, tmp_path, linked, force):
    write(root, "Fizik/not.md")
    scan(root)
    other = tmp_path / "başka"
    (root / INDEX_DIR / linked).rename(other)
    mine = write(other, "markdown/ödev.pdf.md", "bana ait")
    try:
        (root / INDEX_DIR / linked).symlink_to(other, target_is_directory=True)
    except OSError:
        pytest.skip("symbolic links are not allowed here")
    with pytest.raises(NotdizinError, match="bağlantı"):
        scan(root, force=force)
    assert mine.read_text("utf-8") == "bana ait"


@pytest.mark.parametrize(
    ("pattern", "ignored"),
    [
        ("Arşiv/", {"Arşiv/a.md", "ders/Arşiv/b.md"}),
        ("/Arşiv", {"Arşiv/a.md"}),
        ("*taslak*", {"ders/c taslak.md"}),
        ("ders/*.md", {"ders/Arşiv/b.md", "ders/c taslak.md"}),
        ("# Arşiv\n\n  d.md  \n", {"d.md"}),
    ],
)
def test_ignore_file(root, pattern, ignored):
    paths = {"Arşiv/a.md", "ders/Arşiv/b.md", "ders/c taslak.md", "d.md"}
    for path in paths:
        write(root, path)
    write(root, ".notdizinignore", unicodedata.normalize("NFD", pattern))
    scan(root)
    assert set(indexed(root)) == paths - ignored


def test_folder_without_notes_is_left_alone(root):
    write(root, "resim.txt")
    with pytest.raises(NotdizinError, match="bulunamadı"):
        scan(root)
    with pytest.raises(NotdizinError, match="Böyle bir klasör yok"):
        scan(root / "resim.txt")
    assert os.listdir(root) == ["resim.txt"]


# --- later scans ----------------------------------------------------------------------------------


def test_unchanged_files_are_not_read_again(root):
    note = write(root, "a.md", "eski metin")
    scan(root)
    info = note.stat()
    note.write_text("yeni metin", encoding="utf-8")
    os.utime(note, ns=(info.st_atime_ns, info.st_mtime_ns))
    written = [root / INDEX_DIR / name for name in ("KONULAR.md", "markdown/a.md.md")]
    for path in written:
        os.utime(path, (10**9, 10**9))

    assert counts(scan(root)) == (0, 0, 0, 1)
    assert text_of(root, "a.md") == "eski metin"
    assert [path.stat().st_mtime for path in written] == [10**9] * 2  # nothing is written again


def test_new_time_with_the_same_content_costs_one_look(root, monkeypatch):
    note = write(root, "a.md")
    scan(root)
    os.utime(note, ns=(1, 1_700_000_000_000_000_000))
    monkeypatch.setattr(indexer, "convert_markdown", None)  # would fail

    assert counts(scan(root)) == (0, 0, 0, 1)
    assert indexed(root)["a.md"]["mtime_ns"] == 1_700_000_000_000_000_000


def test_changed_file_replaces_its_entry(root):
    write(root, "a.md", "eski metin")
    scan(root)
    doc_id = indexed(root)["a.md"]["id"]
    write(root, "a.md", "# Yeni\n\nyepyeni metin")

    assert counts(scan(root)) == (0, 1, 0, 0)
    row = indexed(root)["a.md"]
    assert (row["id"], row["title"], text_of(root, "a.md")) == (doc_id, "Yeni", "yepyeni metin")
    fields, body = read_output(root, "a.md")
    assert fields["baslik"] == "Yeni"
    assert "eski" not in body


def test_deleted_and_moved_files_leave_nothing_behind(root):
    write(root, "Eski Ders/a.md", f"# A\n\n## {TERM}\n\nMetin.")
    write(root, "b.md")
    write(root, "c.md")
    scan(root)
    (root / "b.md").unlink()
    (root / "Eski Ders").rename(root / "Yeni Ders")

    assert counts(scan(root)) == (1, 0, 2, 1)
    assert set(indexed(root)) == {"Yeni Ders/a.md", "c.md"}
    assert outputs(root) == {"Yeni Ders/a.md.md", "c.md.md"}
    assert not (root / INDEX_DIR / "markdown/Eski Ders").exists()
    assert "Eski" not in topic_index(root)


def test_folder_that_only_changes_its_case(root):
    write(root, "Analiz/a.md")
    scan(root)
    write(root, f"{INDEX_DIR}/markdown/Analiz/.DS_Store")  # Finder was here
    (root / "Analiz").rename(root / "analiz")

    assert counts(scan(root)) == (1, 0, 1, 0)
    assert outputs(root) == {"analiz/a.md.md"}
    assert counts(scan(root)) == (0, 0, 0, 1)


def test_deleted_output_is_written_again(root):
    write(root, "a.md")
    write(root, "b.md")
    scan(root)
    (root / INDEX_DIR / "markdown/a.md.md").unlink()
    (root / INDEX_DIR / "KONULAR.md").unlink()

    scan(root)
    assert outputs(root) == {"a.md.md", "b.md.md"}
    assert read_output(root, "a.md")[0]["baslik"] == "Başlık"
    assert topic_index(root).startswith("# Konular")


def test_outputs_with_decomposed_names(root):
    """As after copying the folder from a Mac to Linux, where such names are different ones."""
    write(root, "Çözümler/türev.md")
    write(root, "Çözümler/eski ödev.md")
    scan(root)
    folder = root / INDEX_DIR / "markdown"
    for path in (
        folder / "Çözümler/türev.md.md",
        folder / "Çözümler/eski ödev.md.md",
        folder / "Çözümler",
    ):
        path.rename(path.with_name(unicodedata.normalize("NFD", path.name)))
    (root / "Çözümler/eski ödev.md").unlink()

    assert scan(root).failed == []
    assert read_output(root, "Çözümler/türev.md")[0]["baslik"] == "Başlık"
    assert len(outputs(root)) == 1


def test_files_of_the_user_in_the_output_folder_survive(root):
    write(root, "a/a.md")
    scan(root)
    own = {".obsidian/app.json", "a/kendi notum.md"}
    for path in own:
        write(root, f"{INDEX_DIR}/markdown/{path}")
    (root / "a/a.md").rename(root / "b.md")
    scan(root)
    assert outputs(root) == {"b.md.md"} | own


def test_python_files_between_the_notes_are_not_run(root, monkeypatch):
    """A new process looks for its modules in the folder that the scan was started in."""
    for module in ("multiprocessing", "struct"):
        write(root, f"{module}.py", f"open('{module} çalıştı', 'w')\nraise SystemExit")
    write_pdf(root, "a.pdf", ("Optik", "Fotonlar."))
    monkeypatch.chdir(root)
    assert counts(scan(root)) == (1, 0, 0, 0)
    assert not list(root.glob("*çalıştı"))
    assert os.path.samefile(os.getcwd(), root)


def test_overlong_title_is_cut(root):
    write(root, "a.md", f"---\ntitle: {'uzun başlık ' * 1000}\n---\nMetin.")
    scan(root)
    assert len(indexed(root)["a.md"]["title"]) == 300


def test_topics_of_other_documents_reach_their_front_matter(root):
    write(root, "a.md", "# Not\n\n## turev\n\nturev kurali")
    scan(root)
    assert "turev" in read_output(root, "a.md")[0]["konular"]
    # The same topic, spelled properly and more often: the label changes everywhere.
    write(root, "b.md", "# Not\n\n## türev\n\ntürev alınır, türev bulunur, türev yazılır, türev")
    scan(root)
    for path in ("a.md", "b.md"):
        assert "türev" in read_output(root, path)[0]["konular"]
    assert "bulunur" not in read_output(root, "a.md")[1]


def test_start_from_zero(root):
    write(root, "a.md")
    write(root, "b.md")
    scan(root)
    (root / "b.md").unlink()
    (root / INDEX_DIR / "index.db").write_bytes(b"bozuk" * 1000)

    with pytest.raises(NotdizinError, match="--bastan"):
        scan(root)
    assert counts(scan(root, force=True)) == (1, 0, 0, 0)
    assert outputs(root) == {"a.md.md"}


# --- trouble --------------------------------------------------------------------------------------


def test_files_of_word_and_powerpoint_are_named(root):
    for name in ("Hafta 5.docx", "slayt/Hafta 6.PPTX", "~$Hafta 5.docx", "taslak/a.doc"):
        write(root, name)
    write(root, ".notdizinignore", "taslak\n")
    with pytest.raises(NotdizinError, match="PDF olarak kaydedip"):
        scan(root)
    assert not (root / INDEX_DIR).exists()

    write(root, "a.md")
    report = scan(root)
    assert counts(report) == (1, 0, 0, 0)
    assert (report.skipped, report.failed) == (["Hafta 5.docx", "slayt/Hafta 6.PPTX"], [])


def test_what_could_not_be_read_is_remembered(root):
    write(root, "a.md")
    write(root, "b.docx")
    write(root, "bozuk.pdf", "bu bir PDF değil")
    [failure] = scan(root).failed
    with Store(root / INDEX_DIR / "index.db", readonly=True) as store:
        assert store.unread() == [failure, ("b.docx", indexer.OFFICE_FILE)]
    (root / "bozuk.pdf").unlink()
    (root / "b.docx").unlink()
    scan(root)
    with Store(root / INDEX_DIR / "index.db", readonly=True) as store:
        assert store.unread() == []


def test_broken_file_is_reported_dropped_and_tried_again(root):
    write(root, "iyi.md")
    write_pdf(root, "a.pdf", ("Baslik", "Metin"))
    write(root, "b.pdf", "bu bir PDF değil")
    report = scan(root)
    assert counts(report) == (2, 0, 0, 0)
    [(path, reason)] = report.failed
    assert path == "b.pdf"
    assert path not in reason  # whoever shows the report puts the path in front

    write(root, "a.pdf", "artık bu da değil")
    write_pdf(root, "b.pdf", ("Baslik", "Duzeltilmis"))
    report = scan(root)
    assert counts(report) == (1, 0, 0, 1)
    assert [path for path, _ in report.failed] == ["a.pdf"]
    assert set(indexed(root)) == {"b.pdf", "iyi.md"}
    assert outputs(root) == {"b.pdf.md", "iyi.md.md"}


def test_file_that_is_only_in_the_cloud_is_not_read(root, monkeypatch):
    in_cloud = set()
    monkeypatch.setattr(indexer, "_is_in_cloud", lambda info: info.st_ino in in_cloud)
    old = write(root, "eski.md", f"# Eski\n\n{TERM}")
    write(root, "a.md")
    scan(root)
    in_cloud |= {old.stat().st_ino, write(root, "yeni.md").stat().st_ino}
    assert counts(scan(root)) == (0, 0, 0, 2)  # nothing has to be read for the old one
    old.write_text("# Eski\n\nYeni hâli.", encoding="utf-8")
    report = scan(root)
    assert counts(report) == (0, 0, 0, 1)
    assert [path for path, reason in report.failed if "iCloud" in reason] == ["eski.md", "yeni.md"]
    with Store(root / INDEX_DIR / "index.db", readonly=True) as store:
        assert store.match(f'"{fold(TERM)}"')  # the index keeps what it knows
    in_cloud.clear()
    assert counts(scan(root)) == (1, 1, 0, 1)


def test_text_that_cannot_be_stored_fails_only_its_file(root, monkeypatch):
    for name in ("title.md", "text.md", "iyi.md"):
        write(root, name)

    def convert(path):
        title, text = ("\ud835" if path.stem == part else "x" for part in ("title", "text"))
        return Document(title, "md", [Page(0, text)])

    monkeypatch.setattr(indexer, "convert_markdown", convert)
    report = scan(root)
    assert counts(report) == (1, 0, 0, 0)
    assert [path for path, _ in report.failed] == ["text.md", "title.md"]


@pytest.mark.skipif(os.name == "nt", reason="the stand-in is a shell script")
def test_scanned_pdf_is_read_again_when_there_is_ocr(root, tmp_path, monkeypatch):
    """The warning tells people to install tesseract. Afterwards, a normal scan has to be enough."""
    write_scanned_pdf(root, "tarama.pdf")
    without_text_recognition(monkeypatch)
    assert [path for path, _ in scan(root).warnings] == ["tarama.pdf"]
    assert counts(scan(root)) == (0, 0, 0, 1)

    install_tesseract(tmp_path, monkeypatch, (100, 100, "Entropi her zaman artar."))
    assert counts(scan(root, ocr=False)) == (0, 0, 0, 1)
    report = scan(root)
    assert counts(report) == (0, 1, 0, 0)
    assert "OCR" in report.warnings[0][1]
    assert "Entropi her zaman artar." in text_of(root, "tarama.pdf")
    assert counts(scan(root)) == (0, 0, 0, 1)


class _Deadly(type(Path())):
    """Kills the process that receives it."""

    def __reduce__(self):
        return os._exit, (1,)


def test_file_that_kills_its_process_harms_nothing_else(root, monkeypatch):
    write(root, "öldürür.pdf", "x" * 1000)  # the biggest file comes first
    for number in range(6):
        write(root, f"{number}.md")
    find_files = indexer._find_files

    def find(root):
        files, *rest = find_files(root)
        files["öldürür.pdf"].source = _Deadly(files["öldürür.pdf"].source)
        return files, *rest

    monkeypatch.setattr(indexer, "_find_files", find)
    monkeypatch.setattr(indexer, "_WORTH_A_PROCESS", 1)
    report = scan(root, jobs=2)
    assert counts(report) == (6, 0, 0, 0)
    assert report.failed == [("öldürür.pdf", indexer._CRASHED)]


def test_processes_that_die_at_the_start_do_not_hang_the_scan(root, monkeypatch):
    monkeypatch.setattr(indexer, "_serve", _Deadly())
    for path in ("a.pdf", "b.pdf"):  # few and small, but still not read in this process
        write(root, path)
    assert scan(root).failed == [(path, indexer._CRASHED) for path in ("a.pdf", "b.pdf")]


def test_interrupted_scan_stops_at_once_and_is_continued(root, monkeypatch):
    for number in range(8):
        write(root, f"{number}.md", f"# Not {number}\n\n## {TERM}\n\nMetin {number}.")

    def interrupt(done, total, path):
        if done == 3:
            raise KeyboardInterrupt

    with monkeypatch.context() as patch, pytest.raises(KeyboardInterrupt):
        patch.setattr(indexer, "_WORTH_A_PROCESS", 1)
        scan(root, jobs=2, progress=interrupt)
    assert multiprocessing.active_children() == []
    assert len(indexed(root)) == 3

    calls = []
    report = scan(root, progress=lambda *call: calls.append(call))
    assert counts(report) == (5, 0, 0, 3)
    assert [(done, total) for done, total, _ in calls] == [(n, 5) for n in range(1, 6)]
    assert all(read_output(root, path)[0]["konular"] for path in indexed(root))


def test_ctrl_c_during_ocr_leaves_nothing_behind(root, tmp_path, monkeypatch):
    started, temporary = tmp_path / "started", tmp_path / "temporary"
    temporary.mkdir()
    monkeypatch.setenv("TMPDIR", str(temporary))
    hang_once = f"[ -e '{started}' ] || {{ echo > '{started}'; exec /bin/sleep 60; }}"
    install_tesseract(tmp_path, monkeypatch, command=hang_once)
    write_scanned_pdf(root, "tarama.pdf", pages=3)
    code = f"from pathlib import Path; from notdizin.indexer import scan; scan(Path({str(root)!r}))"
    process = subprocess.Popen(
        [sys.executable, "-c", code], stderr=subprocess.PIPE, text=True, start_new_session=True
    )
    assert eventually(started.exists)
    os.killpg(process.pid, signal.SIGINT)  # what a terminal does

    _, errors = process.communicate(timeout=30)
    assert errors.count("Traceback") == errors.count("KeyboardInterrupt") == 1
    assert os.listdir(temporary) == []
    assert eventually(lambda: not is_running(process.pid))


def is_running(group):
    """Whether a process group has any process left."""
    try:
        os.killpg(group, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass  # how a Mac answers for processes that have just ended
    return True


def eventually(condition):
    deadline = time.monotonic() + 30
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.01)
    return condition()


def test_interruption_before_the_topics_is_made_up_for(root, monkeypatch):
    write(root, "a.md", f"# Not\n\n## {TERM}\n\nMetin.")

    def interrupt(_):
        raise KeyboardInterrupt

    with monkeypatch.context() as patch, pytest.raises(KeyboardInterrupt):
        patch.setattr(indexer, "assign_topics", interrupt)
        scan(root)

    assert counts(scan(root)) == (0, 0, 0, 1)
    assert TERM in read_output(root, "a.md")[0]["konular"]
    assert TERM in topic_index(root)


def test_file_changed_while_it_is_read(root, monkeypatch):
    note = write(root, "a.md", "ilk hâli")
    convert = indexer.convert_markdown

    def slow_convert(path):
        document = convert(path)
        note.write_text("son hâli, daha uzun", encoding="utf-8")
        return document

    with monkeypatch.context() as patch:
        patch.setattr(indexer, "convert_markdown", slow_convert)
        report = scan(root)
    assert counts(report) == (1, 0, 0, 0)
    assert report.warnings == [("a.md", indexer._CHANGED)]
    assert counts(scan(root)) == (0, 1, 0, 0)
    assert text_of(root, "a.md") == "son hâli, daha uzun"


def test_file_deleted_while_it_is_read(root, monkeypatch):
    write(root, "kalan.md")
    note = write(root, "giden.md")
    scan(root)
    write(root, "giden.md", "değişti")
    convert = indexer.convert_markdown
    monkeypatch.setattr(indexer, "convert_markdown", lambda path: (note.unlink(), convert(path)))

    report = scan(root)
    assert (counts(report), report.failed) == ((0, 0, 1, 1), [])
    assert set(indexed(root)) == {"kalan.md"}
    assert outputs(root) == {"kalan.md.md"}


def test_missing_permissions(root):
    secret = write(root, "gizli.md")
    write(root, "kapalı/not.md")
    write(root, "açık.md")
    scan(root)
    write(root, "gizli.md", "değişti")
    secret.chmod(0)
    (root / "kapalı").chmod(0)
    try:
        if os.access(secret, os.R_OK):
            pytest.skip("permissions are not enforced here")
        report = scan(root)
        assert report.failed == [("gizli.md", "Okuma izni yok."), ("kapalı", "Okuma izni yok.")]
        # Nobody knows whether the notes in the closed folder still exist.
        assert set(indexed(root)) == {"açık.md", "kapalı/not.md"}
        assert outputs(root) == {"açık.md.md", "kapalı/not.md.md"}
    finally:
        secret.chmod(0o644)
        (root / "kapalı").chmod(0o755)
    assert counts(scan(root)) == (1, 0, 0, 2)


def test_file_name_that_is_not_unicode(root):
    write(root, "iyi.md")
    try:
        with open(os.fsencode(root) + b"/T\xfcrev.md", "wb") as file:  # from an old zip file
            file.write(b"metin")
    except (OSError, UnicodeError):
        pytest.skip("this file system accepts only Unicode names")
    report = scan(root)
    assert report.failed == [("T?rev.md", indexer._INVALID_NAME)]
    assert set(indexed(root)) == {"iyi.md"}


def test_find_index_looks_upwards(root):
    assert find_index(root) is None
    write(root, "ders/hafta 1/a.md")
    scan(root)
    for start in (root, root / "ders/hafta 1", root / INDEX_DIR / "markdown/ders"):
        assert find_index(start).samefile(root)
    assert find_index(root.parent) is None

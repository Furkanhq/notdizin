import io
import json
import re
import subprocess
import sys
from contextlib import redirect_stdout

import pytest

from notdizin import __version__, cli, indexer, summarize, web
from notdizin.cli import main
from notdizin.models import Citation, NotdizinError, Summary, SummarySentence

ESCAPES = re.compile(r"\x1b\[[0-9;]*[mK]|\x1b\]8;;.*?\x1b\\")
ARGPARSE_WORDS = re.compile(
    r"usage|positional|options|show this|error|argument|invalid|expected|required|choose", re.I
)

NOTES = {
    "fizik/optik.md": """\
---
tags: [optik]
---
# Işık ve Gölge

Işık doğrusal yayıldığı için cisimlerin arkasında gölge oluşur.

## Kırılma

Işık başka bir ortama geçerken yön değiştirir, buna kırılma denir. Kırılma indisi deneyle ölçülür.
""",
    "kimya/asit.md": """\
# Asitler

Güçlü asit çözeltisi iyonlaşır, ΔH < 0 olur. Derişim normal koşullarda titrasyon ile ölçülür.
""",
    "kimya/tampon.md": """\
# Tamponlar

Zayıf asit ile tuzu tampon çözelti oluşturur.
""",
    "giriş.md": "# Giriş\n\nBu dönem iki ders var.\n",
}


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """No test may read or change what the person who runs it has scanned."""
    monkeypatch.setenv("NOTDIZIN_STATE", str(tmp_path / "state.json"))
    monkeypatch.chdir(tmp_path)
    monkeypatch.delattr("__main__.__file__", raising=False)  # see test_indexer.py


@pytest.fixture(scope="module")
def notes(tmp_path_factory):
    """A scanned folder, which the tests only read."""
    root = tmp_path_factory.mktemp("notlar") / "Ders Notları"
    for path, text in NOTES.items():
        write(root, path, text)
    write_pdf(root, "fizik/dalga.pdf", "Dalga boyu metre ile verilir.", "Frekans hertz iledir.")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("NOTDIZIN_STATE", str(root.parent / "state.json"))
        patch.delattr("__main__.__file__", raising=False)
        assert main(["tara", str(root)]) == 0
    return root


@pytest.fixture
def run(capsys):
    def run(*argv):
        """Exit code, stdout and stderr, as a script sees them."""
        code = main([str(word) for word in argv])
        return code, *capsys.readouterr()

    return run


@pytest.fixture
def show(monkeypatch):
    monkeypatch.setattr(cli, "_understands_escapes", lambda: True)  # Windows asks the real console
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setenv("COLUMNS", "60")

    def show(*argv):
        """What a terminal gets."""
        stdout = io.TextIOWrapper(io.BytesIO(), encoding="utf-8", newline="\n")
        stdout.isatty = lambda: True
        with redirect_stdout(stdout):
            main([str(word) for word in argv])
        return stdout.buffer.getvalue().decode()

    return show


def write(root, path, text="# Başlık\n\nBir cümle."):
    file = root / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text, encoding="utf-8")


def write_pdf(root, path, *pages):
    from reportlab.pdfgen.canvas import Canvas

    canvas = Canvas(str(root / path))
    for text in pages:
        canvas.drawString(72, 720, text)
        canvas.showPage()
    canvas.save()


# --- searching and reading ------------------------------------------------------------------------


def test_scan_then_search(run, tmp_path):
    write(tmp_path, "Notlar/fizik/optik.md", NOTES["fizik/optik.md"])
    code, out, err = run("tara", "Notlar")
    assert (code, err) == (0, "")
    assert "[1/1] fizik/optik.md\n" in out
    assert "1 yeni" in out

    code, out, err = run("ara", "kırılma")  # finds the folder that was scanned last
    assert (code, err) == (0, "")
    title, source, snippet, *_ = out.splitlines()
    assert title.split() == ["1", "Işık", "ve", "Gölge"]
    assert source.strip() == "fizik/optik.md, satır 10 › Kırılma"
    assert "Kırılma indisi deneyle ölçülür." in snippet

    assert "1 değişmedi" in run("tara", "Notlar")[1]
    assert "1 okundu" in run("tara", "Notlar", "--bastan")[1]


def test_pdf_hits_name_the_page(run, notes):
    code, out, _ = run("ara", "frekans", "-k", notes)
    assert code == 0
    assert "fizik/dalga.pdf, s. 2" in out


def test_nothing_found(run, notes):
    code, out, err = run("ara", "zürafa", "--ders", "fizik", "-k", notes)
    assert (code, err) == (1, "")
    assert "“zürafa” için sonuç yok" in out
    assert "--ders" in out  # the filter may be the reason


@pytest.mark.parametrize(
    ("argv", "files"),
    [
        (["asit"], {"asit", "tampon"}),
        (["asit", "-normal"], {"tampon"}),  # and not "-n ormal"
        (["-tampon", "asit"], {"asit"}),
        (["-tampon asit"], {"asit"}),
        (["asit", "-n", "5", "-tampon"], {"asit"}),
        (["asit", '-"asit çözeltisi"'], {"tampon"}),
        (["asit", "-asit çözeltisi"], {"tampon"}),  # the shell has removed the quotes
        (["asit", "--ders", "kimya", "zayıf"], {"tampon"}),  # words on both sides of an option
        (["asit tuzu zayıf"], {"tampon"}),  # one argument in quotes: just words
        (["asit tuzu", "zayıf"], set()),  # several arguments: the quotes mean a phrase
        (["ölçülür"], {"optik", "asit"}),
        (["ölçülür", "--ders", "KİMYA"], {"asit"}),
        (["ölçülür", "--konu", "Optik"], {"optik"}),
        (["ölçülür", "--tur", "pdf"], set()),
        (["hertz", "--tür", "PDF"], {"dalga"}),
        (["ölçülür", "--tür=md"], {"optik", "asit"}),
    ],
)
def test_queries(run, notes, argv, files):
    hits = json.loads(run("ara", *argv, "--json", "-k", notes)[1])["hits"]
    paths = [hit["citation"]["path"] for hit in hits if not hit["partial"]]
    assert {re.split(r"[/.]", path)[-2] for path in paths} == files


def test_number_of_hits(run, notes):
    assert "2 sonuç" in run("ara", "asit", "-k", notes)[1]
    assert "1 sonuç" in run("ara", "asit", "-n1", "-k", notes)[1]
    assert "1 sonuç" in run("ara", "-n", "1", "asit", "-k", notes)[1]


def test_partial_hits_are_set_apart(run, notes):
    _, out, _ = run("ara", "zayıf", "asit", "-k", notes)
    complete, partial = out.split("Sözcüklerin yalnızca bir kısmını içerenler:")
    assert "kimya/tampon.md" in complete
    assert "kimya/asit.md" in partial


def test_words_that_the_notes_do_not_have_are_named(run, notes):
    _, out, _ = run("ara", "fotosentez", "ölçülür", "-k", notes)
    assert out.startswith("“fotosentez” notlarda geçmiyor. Öteki sözcükleri içerenler:\n")
    assert "kimya/asit.md" in out
    _, out, _ = run("ozetle", "fotosentez", "ölçülür", "-k", notes)
    assert "“fotosentez” notlarda geçmiyor.\n" in out


def test_misspelled_word(run, notes):
    code, out, _ = run("ara", "kırılam", "-k", notes)
    assert code == 0
    assert out.startswith("“kırılam” notlarda geçmiyor, “kırılma” arandı.\n")
    assert "fizik/optik.md, satır 10" in out


def test_summary_cites_every_sentence(run, notes):
    code, out, _ = run("özetle", "optik.md", "-k", notes)
    assert code == 0
    assert out.startswith("Işık ve Gölge\n")
    assert out.count("fizik/optik.md, satır ") == 2
    assert "2 cümle, uygun başkası yok · notlardan aynen alındı · " in out
    assert "1 cümle · notlardan" in run("ozetle", "optik.md", "-c", "1", "-k", notes)[1]

    _, out, _ = run("ozetle", "ölçülür", "--ders", "kimya", "-k", notes)
    assert "kimya/asit.md" in out
    assert "fizik/" not in out

    code, out, err = run("ozetle", "zürafa", "-k", notes)
    assert (code, out) == (1, "")
    assert "zürafa" in err


@pytest.mark.parametrize(
    ("target", "hint"),
    [
        ("optikk.md", "Benzeri: fizik/optik.md"),
        ("kimya/optik.md", "Benzeri: fizik/optik.md"),
        ("ölçülür.pdf", "yeniden tarayın"),  # the word is in the notes
    ],
)
def test_a_file_that_is_missing_is_not_replaced_by_a_search(run, notes, target, hint):
    code, out, err = run("ozetle", target, "-k", notes)
    assert (code, out) == (1, "")
    assert f"“{target}” adında bir dosya yok" in err
    assert hint in err


def test_summary_of_a_model_says_so(run, notes, monkeypatch):
    citation = Citation("fizik/optik.md", None, 10, ["Kırılma"])
    sentence = SummarySentence("Işık kırılır.", [citation])
    summary = Summary("optik", [sentence], "ollama:qwen3:8b", 1, ["1 cümle atıldı."])
    monkeypatch.setattr(summarize, "summarize", lambda *_, **__: summary)
    _, out, _ = run("ozetle", "optik", "--ollama", "qwen3:8b", "-k", notes)
    assert out.startswith("optik\n1 cümle atıldı.\n\n  Işık kırılır.\n")
    assert "qwen3:8b modeli yazdı, kaynağından denetleyin" in out


def test_it_is_said_before_the_notes_leave_the_computer(run, notes, monkeypatch):
    def fail(*_, **__):
        raise NotdizinError("Model yanıt vermedi.")

    monkeypatch.setattr(summarize, "summarize", fail)
    _, _, err = run("ozetle", "optik", "--ollama", "gpt-oss:120b-cloud", "-k", notes)
    assert "Not metni bu bilgisayarın dışına, ollama.com adresine gönderilir." in err
    _, _, err = run("ozetle", "optik", "--ollama", "qwen3:8b", "-k", notes)
    assert "dışına" not in err


def test_lists(run, notes):
    code, out, _ = run("belgeler", "-k", notes)
    assert code == 0
    assert re.findall(r"^\S.*", out, re.M) == ["fizik", "kimya", "ana klasör", "5 belge"]
    assert "fizik/dalga.pdf, 2 sayfa" in out
    _, out, _ = run("belgeler", "--ders", "fizik", "--konu", "optik", "-k", notes)
    assert re.findall(r"\S+/\S+", out) == ["fizik/optik.md"]
    _, out, _ = run("belgeler", "--ders", "Ana klasör", "-k", notes)
    assert re.findall(r"\S+\.md", out) == ["giriş.md"]

    code, out, _ = run("konular", "--ders", "Fizik", "-k", notes)
    assert code == 0
    assert re.search(r"^optik +1 +2$", out, re.M)
    assert "asit" not in out

    code, out, _ = run("durum", "-k", notes)
    assert code == 0
    assert "5 (1 PDF, 4 Markdown)" in out
    assert "fizik (2), kimya (2), ana klasör (1)" in out


# --- JSON -----------------------------------------------------------------------------------------


def test_json(run, notes):
    _, out, _ = run("ara", "kırılma", "--json", "-k", notes)
    answer = json.loads(out)
    assert answer.keys() == {"hits", "suggestion", "missing", "ms"}
    hit = answer["hits"][0]
    assert hit["citation"] == {
        "path": "fizik/optik.md",
        "page": None,
        "line": 10,
        "heading": ["Işık ve Gölge", "Kırılma"],
        "label": "fizik/optik.md, satır 10 › Kırılma",
    }
    assert hit["title"] == "Işık ve Gölge"
    assert hit["snippet"] in hit["text"]  # without the marks of the matches

    _, out, _ = run("ozetle", "optik.md", "--json", "-k", notes)
    assert json.loads(out)["sentences"][0]["citations"][0]["path"] == "fizik/optik.md"

    _, out, _ = run("konular", "--json", "-k", notes)
    assert {"label": "optik", "documents": 1, "chunks": 2} in json.loads(out)

    _, out, _ = run("belgeler", "--ders", "fizik", "--json", "-k", notes)
    assert {(row["path"], row["kind"], row["pages"]) for row in json.loads(out)} == {
        ("fizik/dalga.pdf", "pdf", 2),
        ("fizik/optik.md", "md", 0),
    }


def test_json_without_hits(run, notes):
    code, out, _ = run("ara", "zürafa", "--json", "-k", notes)
    assert code == 1
    assert json.loads(out)["hits"] == []
    assert json.loads(out)["missing"] == ["zürafa"]


@pytest.mark.parametrize("encoding", ["cp1254", "ascii"])
def test_letters_that_stdout_lacks(notes, encoding):
    """As on Windows when the output goes to a file. JSON must not lose anything there."""

    def output(*options):
        stdout = io.TextIOWrapper(io.BytesIO(), encoding=encoding)
        with redirect_stdout(stdout):
            assert main(["ara", "iyonlaşır", "-k", str(notes), *options]) == 0
        return stdout.buffer.getvalue().decode(encoding)

    assert "?H < 0 olur" in output()
    assert "iyonlaşır, ΔH < 0 olur" in json.loads(output("--json"))["hits"][0]["text"]


# --- terminals ------------------------------------------------------------------------------------


def test_terminal_gets_links_and_marks(show, notes):
    out = show("ara", "kırılma", "-k", notes)
    link = f"\x1b]8;;{(notes / 'fizik/optik.md').resolve().as_uri()}\x1b\\"
    assert "Ders%20Notlar%C4%B1/fizik/optik.md" in link
    assert link in out
    assert re.search(r"\x1b\[[0-9;]+mKırılma\x1b\[0m indisi", out)

    _, _, *snippet, _, _, _ = ESCAPES.sub("", out).splitlines()
    assert len(snippet) > 1
    assert all(line.startswith("    ") and len(line) <= 60 for line in snippet)


def test_terminal_without_colour(show, notes, monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    out = show("ara", "kırılma", "-k", notes)
    assert "\x1b[" not in out
    assert "\x1b]8;;file://" in out


def test_files_and_pipes_get_plain_text(run, notes):
    assert "\x1b" not in run("ara", "kırılma", "-k", notes)[1]


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no such file names")
def test_file_names_do_not_control_the_terminal(show, tmp_path):
    write(tmp_path, "Notlar/a\x1b[2Jb.md")
    for command in (["tara", "Notlar"], ["belgeler"], ["ara", "cümle"]):
        out = show(*command)
        assert "a?[2Jb.md" in out
        assert "\x1b[2J" not in out


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no such file names")
def test_folder_names_in_an_error_do_not_control_the_terminal(run, tmp_path):
    write(tmp_path, "Notlar/kimya\x1b]0;başlık\x07/a.md")
    run("tara", "Notlar")
    _, _, err = run("ara", "cümle", "--ders", "fizik")
    assert "Dersler: kimya?]0;başlık?" in err


def test_live_progress(show, tmp_path):
    for name in "abc":
        write(tmp_path, f"Notlar/{name}.md")
    *frames, report = show("tara", "Notlar").split("\r\x1b[K")
    assert re.findall(r"\d/3", "".join(frames)) == ["1/3", "2/3", "3/3"]
    assert "\n" not in "".join(frames)
    assert ESCAPES.sub("", report).startswith("Tarama bitti: 3 yeni")


# --- problems while scanning ----------------------------------------------------------------------


def test_warnings_and_failures_are_reported(run, tmp_path):
    from PIL import Image

    write(tmp_path, "Notlar/iyi.md")
    write(tmp_path, "Notlar/bozuk.pdf", "%PDF-1.4 bozuk")
    Image.new("L", (600, 800), 200).save(tmp_path / "Notlar/tarama.pdf", "PDF")

    code, out, err = run("tara", "Notlar", "--ocr-yok")
    assert (code, err) == (1, "")
    warnings, failures = out.split("Okunamayan dosyalar (1)\n")
    assert re.search(r"Uyarılar \(1\)\n  tarama\.pdf\n    .*s\. 1\b", warnings)
    assert failures.startswith("  bozuk.pdf\n    PDF ")
    assert "2 yeni, 1 okunamadı" in failures

    # The next scan does not read the page again, but it must not hide the problem.
    _, out, _ = run("tara", "Notlar", "--ocr-yok")
    assert "Uyarılar" not in out
    assert f'notdizin durum -k "{(tmp_path / "Notlar").resolve()}"' in out
    assert re.search(r"Uyarılar \(1\)\n  tarama\.pdf\n", run("durum")[1])


def test_interrupted_scan(run, tmp_path, monkeypatch):
    for name in "abc":
        write(tmp_path, f"Notlar/{name}.md", "# Entropi\n\nEntropi artar.")

    def press_ctrl_c(*_):
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(cli._Screen, "show_progress", press_ctrl_c)
        code, _, err = run("tara", "Notlar")
        assert code == 130
        assert "Yeniden başlattığınızda kaldığı yerden sürer" in err
        code, _, err = run("tara", "Notlar", "--bastan")
        assert code == 130
        assert "--bastan olmadan başlatırsanız kaldığı yerden sürer" in err

    code, out, err = run("ara", "entropi", "-k", "Notlar")
    assert code == 0
    assert "1 sonuç" in out
    assert "Son tarama tamamlanmamış" in err

    assert "2 yeni, 1 değişmedi" in run("tara", "Notlar")[1]
    _, out, err = run("ara", "entropi")
    assert "3 sonuç" in out
    assert err == ""


# --- which folder ---------------------------------------------------------------------------------


def test_folder_we_are_in_comes_first(run, tmp_path, monkeypatch):
    write(tmp_path, "A/ders/a.md")
    write(tmp_path, "B/b.md")
    run("tara", "A")
    run("tara", "B")
    assert "b.md" in run("belgeler")[1]
    monkeypatch.chdir(tmp_path / "A" / "ders")
    assert "ders/a.md" in run("belgeler")[1]
    assert "b.md" in run("belgeler", "-k", tmp_path / "B")[1]


@pytest.mark.parametrize("state", [None, "", "{", "[]", '{"klasor": 5}', '{"klasor": "/yok"}'])
def test_no_folder_is_known(run, tmp_path, state):
    if state is not None:
        (tmp_path / "state.json").write_text(state)
    code, out, err = run("durum")
    assert (code, out) == (2, "")
    assert "notdizin tara KLASÖR" in err


def test_the_last_folder_is_named_when_it_is_gone(run, tmp_path):
    write(tmp_path, "Notlar/a.md")
    run("tara", "Notlar")
    (tmp_path / "Notlar").rename(tmp_path / "Yeni")
    code, out, err = run("ara", "cümle")
    assert (code, out) == (2, "")
    assert "yerinde yok" in err
    assert str((tmp_path / "Notlar").relative_to(tmp_path.parent)) in err


def test_unread_files_are_listed_later(run, tmp_path):
    write(tmp_path, "Notlar/a.md")
    write(tmp_path, "Notlar/bozuk.pdf", "%PDF-1.4 bozuk")
    write(tmp_path, "Notlar/Hafta 5.docx")
    code, out, _ = run("tara", "Notlar")
    assert code == 1
    assert "1 yeni, 1 okunamadı, 1 atlandı" in out
    assert "Atlanan dosyalar (1)\n  Hafta 5.docx\n    Word ve PowerPoint" in out
    assert "Okunmayan dosyalar (2)\n  bozuk.pdf\n    PDF " in run("durum")[1]
    assert "“bozuk.pdf” dizinde yok. PDF açılamadı" in run("ozetle", "bozuk.pdf")[2]
    assert "PDF olarak kaydedip" in run("ozetle", "hafta 5.docx")[2]


def test_scan_succeeds_when_its_folder_cannot_be_remembered(run, tmp_path, monkeypatch):
    monkeypatch.setenv("NOTDIZIN_STATE", str(tmp_path / "yok" / "state.json"))
    write(tmp_path, "Notlar/a.md")
    assert run("tara", "Notlar")[0] == 0


# --- wrong calls and help -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("argv", "hint"),
    [
        (["türev"], "notdizin ara türev"),
        (["l'hôpital"], "notdizin ara l'hôpital"),
        (["özet", "integral"], "Komutlar: tara, ara, ozetle"),
        (["ara"], "Ne arayacağınızı yazın"),
        (["ozetle"], "Neyi özetleyeceğinizi yazın"),
        (["ara", "-integral", '-"merkezi limit"'], "Aranacak bir sözcük yazın"),
        (["ara", ""], "Aranacak bir sözcük yazın"),
        (["ara", "x", "-n"], "-n: bir değer yazın"),
        (["ara", "x", "-n", "0"], "1 ile 1000 arasında"),
        (["ara", "x", "--tur", "doc"], "pdf ya da md"),
        (["ara", "x", "--json=1"], "--json: değer almaz"),
        (["ara", "x", "--limit", "5"], "--limit"),
        (["tara"], "Notlarınızın klasörünü yazın"),
        (["tara", ""], "“” diye bir klasör yok"),  # it must not scan the folder we are in
        (["tara", "Ders", "Notları"], "tırnak içine"),
        (["ara", "türev", "-k", "Ders", "Notları"], "tırnak içine"),
        (["tara", "state.json"], "“state.json” bir dosya"),
        (["web", "Notlar"], "-k KLASÖR"),
        (["konular", "fizik"], "-k KLASÖR"),
        (["-k", "Notlar", "ara", "türev"], "Önce komutu"),
        (["ara", "türev", "-ders", "hukuk"], "iki tire olur: --ders"),
        (["ara", "türev", "-tür=pdf"], "iki tire olur: --tur=pdf"),
        (["ara", "türev", "—klasör", "Notlar"], "iki tire olur: --klasor"),
        (["ozetle", "türev", "-ollama", "qwen3:8b"], "iki tire olur: --ollama"),
        (["durum", "-k", "yok"], "“yok” diye bir klasör yok"),
        (["durum", "-k", "."], "notdizin tara"),
        (["web", "--port", "70000"], "65535"),
        (["web", "-k", "."], "notdizin tara"),
        (["ozetle", "x", "--ollama-url", "http://localhost:1"], "--ollama MODEL"),
    ],
)
def test_wrong_calls_are_explained(run, tmp_path, argv, hint):
    (tmp_path / "state.json").write_text("{}")
    code, out, err = run(*argv)
    assert (code, out) == (2, "")
    assert err.startswith("Hata: ")
    assert hint in err
    assert not ARGPARSE_WORDS.search(err)


def test_unknown_filters_are_explained(run, notes, tmp_path):
    code, _, err = run("konular", "--ders", "fizk", "-k", notes)
    assert code == 2
    assert "Dersler: fizik, kimya" in err
    code, _, err = run("ara", "ölçülür", "--konu", "opt", "-k", notes)
    assert code == 2
    assert "Benzerleri: optik" in err
    code, _, err = run("ara", "ölçülür", "--konu", "zürafa", "-k", notes)
    assert f'notdizin konular -k "{notes.resolve()}"' in err

    write(tmp_path, "Notlar/a.md")
    run("tara", "Notlar")
    code, _, err = run("ara", "cümle", "--ders", "fizik")
    assert code == 2
    assert "alt klasör" in err

    write(tmp_path, "Yalnızca dersler/fizik/a.md")
    run("tara", "Yalnızca dersler")
    code, _, err = run("ara", "cümle", "--ders", "ana klasör")
    assert code == 2
    assert "“ana klasör” adında bir ders yok. Dersler: fizik" in err


@pytest.mark.parametrize(
    "command", ["", "tara", "ara", "ozetle", "konular", "belgeler", "durum", "web"]
)
def test_help_is_turkish(run, command):
    code, out, err = run(*command.split(), "--help")
    assert (code, err) == (0, "")
    assert ESCAPES.sub("", out).startswith(f"Kullanım: notdizin {command}".rstrip())
    assert not ARGPARSE_WORDS.search(out)


def test_call_without_arguments_shows_the_help(run):
    assert run() == (2, run("--help")[1], "")
    assert run("--version") == (0, f"notdizin {__version__}\n", "")


# --- the rest -------------------------------------------------------------------------------------


def test_scan_passes_its_options_on(run, tmp_path, monkeypatch):
    calls = []

    def scan(root, *, progress, **options):
        calls.append((root, options))
        raise NotdizinError("yeter")

    monkeypatch.setattr(indexer, "scan", scan)
    run("tara", ".")
    run("tara", ".", "--ocr-yok", "--baştan", "--iş", "2")
    assert calls == [
        (tmp_path.resolve(), {"ocr": True, "force": False, "jobs": None}),
        (tmp_path.resolve(), {"ocr": False, "force": True, "jobs": 2}),
    ]


def test_web_passes_its_options_on(run, notes, monkeypatch):
    calls = []
    monkeypatch.setattr(web, "serve", lambda root, **options: calls.append((root, options)))
    assert run("web", "-k", notes)[0] == 0
    assert run("web", "-k", notes, "--port", "9000", "--tarayici-acma")[0] == 0
    assert calls == [
        (notes.resolve(), {"port": 8765, "open_browser": True}),
        (notes.resolve(), {"port": 9000, "open_browser": False}),
    ]


def test_reader_that_stops_early(notes):
    """As in ``notdizin belgeler | head -1``."""
    command = [sys.executable, "-m", "notdizin", "belgeler", "-k", str(notes)]
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
        process.stdout.close()
        assert process.stderr.read() == b""
    assert process.returncode == 141

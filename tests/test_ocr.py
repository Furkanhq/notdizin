import json
import subprocess
import sys

import pytest
from fixtures.tesseract import install_tesseract, without_text_recognition
from PIL import Image, ImageDraw, ImageFont

from notdizin.ocr import OcrError, TextBox, readers


def test_no_program(monkeypatch):
    without_text_recognition(monkeypatch)
    assert readers() == []


def test_a_program_in_the_current_folder_is_not_trusted(monkeypatch):
    """Windows looks there first, and the folder can be somebody else's notes."""
    found = {"tesseract": ".\\tesseract.EXE"}
    monkeypatch.setattr("shutil.which", lambda name, path=None: found.get(name))
    assert readers() == []


def test_lines_of_tesseract(tmp_path, monkeypatch):
    install_tesseract(
        tmp_path, monkeypatch, (100, 140, "Entropi her zaman"), (500, 700, 'artar "1')
    )
    [read] = readers()
    first, second = read("sayfa.png")
    assert first == TextBox(
        "Entropi her zaman", 0.1, 0.1, pytest.approx(0.304), pytest.approx(0.8 / 7)
    )
    assert second[:3] == ('artar "1', 0.5, 0.5)
    assert (tmp_path / "calls").read_text().split() == [
        *("sayfa.png", "stdout", "-l", "tur+eng", "--psm", "3", "tsv")
    ]


def test_cells_of_a_table_row_stay_apart(tmp_path, monkeypatch):
    install_tesseract(tmp_path, monkeypatch, (100, 140, "Madde" + " " * 6 + "Yoğunluk"))
    [read] = readers()
    assert [box.text for box in read("sayfa.png")] == ["Madde", "Yoğunluk"]


@pytest.mark.parametrize(
    ("options", "message"),
    [
        ({"languages": "deu osd"}, "dil paketi bulunamadı"),
        ({"command": "exit 1"}, "tesseract: CalledProcessError"),
    ],
)
def test_tesseract_that_does_not_work(tmp_path, monkeypatch, options, message):
    install_tesseract(tmp_path, monkeypatch, **options)
    [read] = readers()
    with pytest.raises(OcrError, match=message):
        read("sayfa.png")


def test_english_is_enough(tmp_path, monkeypatch):
    install_tesseract(tmp_path, monkeypatch, languages="eng osd")
    [read] = readers()
    assert read("sayfa.png") == []
    assert " -l eng " in (tmp_path / "calls").read_text()


def test_a_mac_uses_vision_first(tmp_path, monkeypatch):
    install_tesseract(tmp_path, monkeypatch)
    answer = json.dumps([[1, "Entropi", 0.1, 0.2, 0.3, 0.25], [0.3, "~|", 0.5, 0.5, 0.6, 0.6]])
    program = tmp_path / "osascript"
    program.write_text(f"#!/bin/sh\necho '{answer}'\n")
    program.chmod(0o755)
    monkeypatch.setattr(sys, "platform", "linux")
    assert len(readers()) == 1
    monkeypatch.setattr(sys, "platform", "darwin")
    vision, _ = readers()
    assert vision("sayfa.png") == [TextBox("Entropi", 0.1, 0.2, 0.3, 0.25)]


@pytest.mark.skipif(sys.platform == "win32", reason="the stand-in is a shell script")
def test_a_mac_does_not_prepare_vision_several_times(tmp_path):
    """It would do so for all processes that read their first page at the same time."""
    program, log = tmp_path / "osascript", tmp_path / "log"
    program.write_text(f"#!/bin/sh\necho on >> '{log}'\nsleep 0.2\necho off >> '{log}'\necho []\n")
    program.chmod(0o755)
    code = f"from notdizin import ocr; ocr._read_with_vision({str(program)!r}, '')"
    processes = [subprocess.Popen([sys.executable, "-c", code]) for _ in range(3)]
    assert [process.wait() for process in processes] == [0, 0, 0]
    assert log.read_text().split() == ["on", "off"] * 3


@pytest.mark.skipif(not readers(), reason="no text recognition on this computer")
def test_real_text_recognition(tmp_path):
    picture = Image.new("L", (1240, 1754), 255)
    font = ImageFont.load_default(40)
    for y, text in [(200, "Entropi her zaman artar."), (1000, "Second law of thermodynamics")]:
        ImageDraw.Draw(picture).text((150, y), text, fill=0, font=font)
    path = tmp_path / "sayfa.png"
    picture.save(path)
    first, second = readers()[0](str(path))
    assert (first.text, second.text) == ("Entropi her zaman artar.", "Second law of thermodynamics")
    assert (first.x0, first.top) == pytest.approx((150 / 1240, 210 / 1754), abs=0.02)
    assert second.bottom == pytest.approx(1045 / 1754, abs=0.02)

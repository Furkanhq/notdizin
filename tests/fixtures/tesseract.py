"""A stand-in for tesseract: a shell script that gives the same answer for every picture."""

import sys

import pytest

HEADER = "level page_num block_num par_num line_num word_num left top width height conf text"


def without_text_recognition(monkeypatch):
    """As on a computer without any program for it. Not in the processes of a scan on Windows, which
    sets PROGRAMFILES again for every new process."""
    monkeypatch.setenv("PATH", "")
    monkeypatch.setenv("PROGRAMFILES", "")


def table(*lines):
    """What ``tesseract … tsv`` prints for (x, y, text) lines on a picture of 1000 x 1400 pixels."""
    rows = [HEADER.split(), [1, 1, 0, 0, 0, 0, 0, 0, 1000, 1400, -1, ""]]
    for number, (x, y, text) in enumerate(lines, 1):
        rows.append([4, 1, number, 1, 1, 0, x, y, 12 * len(text), 20, -1, ""])
        for position, word in enumerate(text.split(" "), 1):
            rows.append([5, 1, number, 1, 1, position, x, y, 12 * len(word), 20, 96.5, word])
            x += 12 * (len(word) + 1)
    return "".join("\t".join(map(str, row)) + "\n" for row in rows)


def install_tesseract(folder, monkeypatch, *lines, languages="eng osd tur", command=""):
    """Make it the only program on the PATH. How it is called is written to ``folder/calls``."""
    if sys.platform == "win32":
        pytest.skip("the stand-in is a shell script")
    (folder / "table").write_text(table(*lines), encoding="utf-8")
    program = folder / "tesseract"
    program.write_text(
        f"""#!/bin/sh
if [ "$1" = --list-langs ]; then
    printf '%s\\n' 'List of available languages (3):' {languages}
    exit
fi
echo "$@" >> '{folder}/calls'
{command}
/bin/cat '{folder}/table'
"""
    )
    program.chmod(0o755)
    monkeypatch.setenv("PATH", str(folder))

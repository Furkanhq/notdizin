"""Reads the text in pictures of pages, with what the computer has for it.

On a Mac that is Vision, which is part of the system and also reads handwriting. Everywhere else it
is tesseract, if it is installed.
"""

from __future__ import annotations

import csv
import io
import json
import os
import shutil
import subprocess
import sys
from collections import defaultdict
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from functools import partial
from itertools import pairwise
from typing import NamedTuple

NOT_INSTALLED = (
    "Okunması için tesseract programını (Türkçe dil paketiyle) kurup klasörü yeniden tarayın."
)
_NO_LANGUAGE = (
    "tesseract için Türkçe (tur) ya da İngilizce (eng) dil paketi bulunamadı. "
    "Kurup klasörü yeniden tarayın."
)
_TIMEOUT = 300  # seconds for one page; a Mac prepares Vision for half a minute before its first use


class TextBox(NamedTuple):
    """A line of text and its place, in fractions of the width and the height of the picture."""

    text: str
    x0: float
    top: float
    x1: float
    bottom: float


class OcrError(Exception):
    """A picture could not be read. The message is Turkish and can be shown to the user."""


def readers() -> list[Callable[[str], list[TextBox]]]:
    """The ways to read a picture file on this computer, best first. They raise OcrError."""
    found: list[Callable[[str], list[TextBox]]] = []
    if sys.platform == "darwin" and (program := shutil.which("osascript")):
        found.append(partial(_read_with_vision, program))
    if program := _find_tesseract():
        found.append(partial(_read_with_tesseract, program))
    return found


def _find_tesseract() -> str | None:
    folders = os.environ.get("PATH", os.defpath)
    if sys.platform == "win32":  # the installer does not put its folder on the PATH
        folders += os.pathsep + os.path.join(os.environ.get("PROGRAMFILES", ""), "Tesseract-OCR")
    program = shutil.which("tesseract", path=folders)
    # Windows also finds programs in the current folder, which can be somebody else's notes. Their
    # paths are relative.
    return program if program and os.path.isabs(program) else None


def _run(command: list[str]) -> str:
    name = os.path.basename(command[0])
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            check=True,
            timeout=_TIMEOUT,
            # Several documents are read at the same time, so one thread each is fastest overall.
            env={**os.environ, "OMP_THREAD_LIMIT": "1"},
        )
    except (subprocess.SubprocessError, OSError) as error:
        raise OcrError(f"Metin tanıma hata verdi ({name}: {type(error).__name__}).") from error
    return result.stdout.decode("utf-8", "replace")


# --- macOS ----------------------------------------------------------------------------------------

# Revision 2 is not the newest one, and Turkish is not on its list of languages. But it reads
# Turkish print as well as English, while revision 3 does not work at all on some Macs.
_VISION = """
ObjC.import("Vision");
function run([path]) {
  const Request = $.VNRecognizeTextRequest, request = Request.alloc.init;
  if (Request.supportedRevisions.containsIndex(2)) request.revision = 2;
  const picture = $.VNImageRequestHandler.alloc.initWithURLOptions(
    $.NSURL.fileURLWithPath(path), $.NSDictionary.dictionary);
  const error = $();
  if (!picture.performRequestsError($.NSArray.arrayWithObject(request), error))
    throw new Error(ObjC.unwrap(error.localizedDescription));
  const lines = [];
  for (let i = 0; i < request.results.count; i++) {
    const line = request.results.objectAtIndex(i), {origin, size} = line.boundingBox;
    const best = line.topCandidates(1).objectAtIndex(0);
    lines.push([best.confidence, ObjC.unwrap(best.string),
      origin.x, 1 - origin.y - size.height, origin.x + size.width, 1 - origin.y]);
  }
  return JSON.stringify(lines);
}
"""
_VISION_IS_GUESSING = 0.4  # it only answers 0.3, 0.5 or 1; drawings give many lines of 0.3
_had_a_turn = False


def _read_with_vision(program: str, picture: str) -> list[TextBox]:
    with _in_turn():
        lines = json.loads(_run([program, "-l", "JavaScript", "-e", _VISION, picture]))
    return [TextBox(*line) for sure, *line in lines if sure > _VISION_IS_GUESSING]


@contextmanager
def _in_turn() -> Iterator[None]:
    """Let the processes of a scan read their first page one after the other.

    Before its first use, and after the system has cleared its caches, a Mac prepares Vision for
    half a minute. It does so again for every process that asks in the meantime.
    """
    global _had_a_turn
    if _had_a_turn:
        yield
        return
    _had_a_turn = True
    import fcntl  # not on Windows

    with open(__file__, "rb") as lock:  # any file that all processes know
        with suppress(OSError):
            fcntl.flock(lock, fcntl.LOCK_EX)
        yield


# --- tesseract ------------------------------------------------------------------------------------

_WIDE_GAP = 2.0  # line heights; tesseract puts the cells of a table row into one line


def _read_with_tesseract(program: str, picture: str) -> list[TextBox]:
    installed = _run([program, "--list-langs"]).split()
    languages = "+".join(language for language in ("tur", "eng") if language in installed)
    if not languages:
        raise OcrError(_NO_LANGUAGE)
    table = _run([program, picture, "stdout", "-l", languages, "--psm", "3", "tsv"])
    page_width = page_height = 0
    lines: dict[tuple[str, ...], list[TextBox]] = defaultdict(list)
    for row in csv.DictReader(io.StringIO(table), delimiter="\t", quoting=csv.QUOTE_NONE):
        left, top, width, height = (int(row[key]) for key in ("left", "top", "width", "height"))
        if not page_width:  # the first row describes the whole picture
            page_width, page_height = width, height
        elif float(row["conf"]) >= 0 and (text := row["text"].strip()):
            x0, x1 = left / page_width, (left + width) / page_width
            word = TextBox(text, x0, top / page_height, x1, (top + height) / page_height)
            lines[row["block_num"], row["par_num"], row["line_num"]].append(word)
    aspect = page_height / page_width if page_width else 1.0
    return [line for words in lines.values() for line in _join_words(words, aspect)]


def _join_words(words: list[TextBox], aspect: float) -> list[TextBox]:
    """Put the words of a line together, up to each wide gap."""
    reach = _WIDE_GAP * aspect * sorted(word.bottom - word.top for word in words)[len(words) // 2]
    parts = [[words[0]]]
    for word, following in pairwise(words):
        if following.x0 - word.x1 > reach:
            parts.append([])
        parts[-1].append(following)
    return [
        TextBox(
            " ".join(word.text for word in part),
            min(word.x0 for word in part),
            min(word.top for word in part),
            max(word.x1 for word in part),
            max(word.bottom for word in part),
        )
        for part in parts
    ]

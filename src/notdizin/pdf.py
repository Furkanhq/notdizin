"""PDF pages to clean Markdown.

PDFium delivers glyphs with position and font. They are joined to lines, the lines are put in
reading order (tables and columns first), and headings, lists, code and paragraphs are told apart
by size, weight and position, always relative to the whole document.

Inside this module x grows to the right and y grows downwards; ``y`` of a line is its baseline.
"""

from __future__ import annotations

import ctypes
import math
import os
import re
import tempfile
import unicodedata
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field
from functools import cache
from itertools import chain, groupby, pairwise
from pathlib import Path
from statistics import median
from typing import NamedTuple

import pypdfium2 as pdfium
import pypdfium2.raw as raw

from notdizin.models import Document, NotdizinError, Page
from notdizin.ocr import NOT_INSTALLED, OcrError, TextBox, readers
from notdizin.text import detect_language, fold

# Distances are multiples of the font size unless the name ends in _PT.
_WORD_GAP = 0.17  # TeX writes no space characters; its narrowest word gap is about 0.2
_WIDE_GAP = 0.85  # a wider gap may be a column gutter or a table column
_SAME_LINE = 0.2  # baselines closer than this belong to one line
_RULING_PT = 3.0  # rulings closer than this are one ruling


def convert_pdf(path: Path, *, ocr: bool = True) -> Document:
    """Convert one PDF file. The text of scanned pages comes from text recognition (OCR)."""
    pdf = _open(path)
    warnings = []
    try:
        layouts, broken = _read_pages(pdf)
        if len(broken) == len(layouts):
            raise NotdizinError(f"{path.name}: hiçbir sayfası okunamadı, dosya bozuk görünüyor.")
        if broken:
            warnings.append(f"Okunamayan sayfalar atlandı: s. {_ranges(broken)}")
        _repair_turkish(layouts)
        scans = [number for number, layout in enumerate(layouts, 1) if layout.scan]
        pictures = [number for number, layout in enumerate(layouts, 1) if layout.pictures]
        wanted = sorted(scans + pictures)
        boxes, reason = _recognize(pdf, wanted) if ocr and wanted else ({}, "")
        metadata_title = pdf.get_metadata_value("Title")
    finally:
        pdf.close()
    for numbers, what in (
        (scans, "Metni okunamayan sayfalar (görüntüden oluşuyor ya da yazı tipi bozuk)"),
        (pictures, "Büyük resimlerindeki yazılar okunamayan sayfalar"),
    ):
        if missing := [number for number in numbers if number not in boxes]:
            why = reason or "Metin tanıma (OCR) kapalı."
            warnings.append(f"{what}: s. {_ranges(missing)}. {why}")
    for number in set(pictures) & set(boxes):
        boxes[number] = [box for box in boxes[number] if _is_in_picture(box, layouts[number - 1])]
    if boxes := {number: found for number, found in boxes.items() if found}:
        warnings.append(
            f"Görüntüden okunan sayfalar (OCR), metinde hatalar olabilir: s. {_ranges([*boxes])}."
        )
    pages = []
    for number, blocks in enumerate(_structure_all(layouts, boxes), 1):
        markdown = unicodedata.normalize("NFC", _markdown(blocks))
        markdown = markdown.replace("i\u0307", "i")  # from İ.lower()
        pages.append(Page(number, markdown, ocr=number in boxes))
    return Document(_title(metadata_title, pages, path), "pdf", pages, warnings=warnings)


def _open(path: Path) -> pdfium.PdfDocument:
    try:
        return pdfium.PdfDocument(path)
    except pdfium.PdfiumError as error:
        if raw.FPDF_GetLastError() == raw.FPDF_ERR_PASSWORD:
            message = "PDF parola korumalı, önce parolasını kaldırın."
        else:
            message = "PDF açılamadı, dosya bozuk görünüyor."
        raise NotdizinError(f"{path.name}: {message}") from error
    except OSError as error:
        raise NotdizinError(f"{path.name}: dosya okunamadı.") from error


def _ranges(numbers: list[int]) -> str:
    """[1, 2, 3, 7] -> "1–3, 7"."""
    parts = []
    for _, group in groupby(enumerate(numbers), key=lambda pair: pair[1] - pair[0]):
        run = [number for _, number in group]
        parts.append(f"{run[0]}–{run[-1]}" if len(run) > 1 else str(run[0]))
    return ", ".join(parts)


# --------------------------------------------------------------------------------------- glyphs


class _Style(NamedTuple):
    size: float
    bold: bool
    mono: bool


class _Glyph(NamedTuple):
    char: str
    x0: float
    x1: float
    y: float
    style: _Style
    space: int  # before it: 0 none, 1 guessed by PDFium, 2 a real space character


class _Font(NamedTuple):
    style: _Style
    turn: int  # quarter turns of the text, -1 when slanted (watermarks)
    encoding: str  # of fonts whose codes are not Unicode, see _character


_BOLD = re.compile(
    r"bo?ld|-bd|\.bi?$|black|heavy|demi(?!a)|medi$|^cm(ss)?bx|^cmb\d|^(sf|ec|tc|la)(bx|sx|rb|bi)\d",
    re.I,
)
_MONO = re.compile(r"mono|courier|consol|menlo|monaco|typewriter|^cm\w*tt|^(sf|ec)(tt|st)\d", re.I)
_FLAG_MONO, _FLAG_BOLD = 1 << 0, 1 << 18


def _turned(turn: int, left: float, bottom: float, right: float, top: float):
    """PDF coordinates -> (x0, y0, x1, y1) as seen by someone reading text turned by 90° steps."""
    if turn == 1:
        return bottom, left, top, right
    if turn == 2:
        return -right, bottom, -left, top
    if turn == 3:
        return -top, -right, -bottom, -left
    return left, -top, right, -bottom


def _read_glyphs(page: pdfium.PdfPage) -> tuple[list[_Glyph], int, bool]:
    """The glyphs of the main text direction, that direction, and whether the text is garbled."""
    textpage = page.get_textpage()
    handle = textpage.raw
    by_turn: dict[int, list[_Glyph]] = defaultdict(list)
    fonts: dict[int, _Font] = {}  # by text object
    bitmap_fonts: dict[int, tuple[str, float]] = {}
    x, y, box = ctypes.c_double(), ctypes.c_double(), raw.FS_RECTF()
    space = high = unknown = 0
    for index in range(raw.FPDFText_CountChars(handle)):
        code = raw.FPDFText_GetUnicode(handle, index)
        if code < 32 and raw.FPDFText_IsGenerated(handle, index):
            continue  # line break
        if code in (32, 0xA0) or 0x2000 <= code <= 0x200A:
            space = max(space, 1 if raw.FPDFText_IsGenerated(handle, index) else 2)
            continue
        if 0xD800 <= code < 0xDC00:  # first half of a character beyond U+FFFF
            high = code
            continue
        if 0xDC00 <= code < 0xE000:
            code = 0x10000 + ((high - 0xD800) << 10) + code - 0xDC00
        pointer = raw.FPDFText_GetTextObject(handle, index)
        address = ctypes.addressof(pointer.contents) if pointer else 0
        if address not in fonts:
            fonts[address] = _read_font(handle, index, pointer, bitmap_fonts)
        style, turn, encoding = fonts[address]
        if encoding == "OMX" and not (
            code == 0 or chr(code).isalpha() or _is_raw_code(handle, index)
        ):
            encoding = ""
        unknown += encoding == "unknown"
        char = _character(code, encoding)
        if not char:
            continue
        raw.FPDFText_GetCharOrigin(handle, index, x, y)
        raw.FPDFText_GetLooseCharBox(handle, index, box)
        x1 = _turned(turn, box.left, box.bottom, box.right, box.top)[2]
        x0, baseline, _, _ = _turned(turn, x.value, y.value, x.value, y.value)
        if encoding == "OMX":  # these hang from their origin, but their middle is that of the line
            baseline = _middle(handle, index, turn) + 0.25 * style.size
        by_turn[turn].append(_Glyph(char, x0, x1, baseline, style, space))
        space = 0
    textpage.close()
    turn = max(range(4), key=lambda t: len(by_turn[t]))
    text = "".join(glyph.char for glyph in by_turn[turn])
    # Codes of unknown meaning can be ASCII all the same. Then there are vowels or digits.
    readable = len(re.findall("[aeıioöuü0-9]", text, re.I))
    garbled = unknown > max(20, 0.5 * len(text)) and readable <= 0.2 * unknown
    return by_turn[turn], turn, garbled


def _read_font(handle, index: int, pointer, bitmap_fonts: dict[int, tuple[str, float]]) -> _Font:
    matrix, name, flags = raw.FS_MATRIX(), ctypes.create_string_buffer(128), ctypes.c_int()
    raw.FPDFText_GetMatrix(handle, index, matrix)
    raw.FPDFText_GetFontInfo(handle, index, name, len(name), flags)
    size = raw.FPDFText_GetFontSize(handle, index) * math.hypot(matrix.c, matrix.d)
    bold, mono, encoding = _font_kind(name.value, flags.value)
    if not encoding and pointer and _is_raw_code(handle, index):
        encoding = "unknown"
        if not name.value:
            if not bitmap_fonts:
                bitmap_fonts.update(_bitmap_fonts(handle))
            encoding, measured = bitmap_fonts[_font_address(pointer)]
            size = size if size > 2 else measured
    if (
        pointer
        and raw.FPDFTextObj_GetTextRenderMode(pointer) == raw.FPDF_TEXTRENDERMODE_FILL_STROKE
    ):
        bold = True
    angle = math.degrees(math.atan2(matrix.b, matrix.a)) / 90
    turn = round(angle) % 4 if abs(angle - round(angle)) < 0.03 else -1
    return _Font(_Style(max(0.5, round(size, 1)), bold, mono), turn, encoding)


def _is_raw_code(handle, index: int) -> bool:
    """Is the "Unicode" value of a glyph only its code in the font?"""
    return raw.FPDFText_HasUnicodeMapError(handle, index) == 1


def _middle(handle, index: int, turn: int) -> float:
    left, right, bottom, top = (ctypes.c_double() for _ in range(4))
    raw.FPDFText_GetCharBox(handle, index, left, right, bottom, top)
    box = _turned(turn, left.value, bottom.value, right.value, top.value)
    return (box[1] + box[3]) / 2


@cache
def _font_kind(name: bytes, flags: int) -> tuple[bool, bool, str]:
    """Is the font bold, is it monospaced, and which encoding of its own does it have?"""
    font = re.sub(r"^[A-Z]{6}\+", "", name.decode("utf-8", "replace"))
    encoding = next((e for start, e in _ENCODINGS.items() if font.lower().startswith(start)), "")
    bold = bool(_BOLD.search(font)) or bool(flags & _FLAG_BOLD)
    return bold, bool(_MONO.search(font)) or bool(flags & _FLAG_MONO), encoding


def _bitmap_fonts(handle) -> dict[int, tuple[str, float]]:
    """Encoding and measured size of the page's fonts that have no Unicode values.

    These are TeX's bitmap fonts. Files made with dvips may set them at a nominal size of one
    pixel, so the size is taken from the height of the letters.
    """
    codes, heights = defaultdict(list), defaultdict(list)
    left, right, bottom, top = (ctypes.c_double() for _ in range(4))
    for index in range(raw.FPDFText_CountChars(handle)):
        if pointer := raw.FPDFText_GetTextObject(handle, index):
            font = _font_address(pointer)
            raw.FPDFText_GetCharBox(handle, index, left, right, bottom, top)
            heights[font].append(top.value - bottom.value)
            codes[font].append(raw.FPDFText_GetUnicode(handle, index))
    return {
        font: (
            "OT1" if not _OT1_ONLY.isdisjoint(codes[font]) else "T1",
            1.45 * sorted(heights[font])[int(0.85 * len(heights[font]))],  # mostly capital height
        )
        for font in codes
    }


def _font_address(text_object) -> int:
    return ctypes.addressof(raw.FPDFTextObj_GetFont(text_object).contents)


# Beginnings of font names
_ENCODINGS = {"symbol": "symbol", "wingdings": "wingdings", "cmsy": "OMS", "cmbsy": "OMS"}
_ENCODINGS.update({"lmmathsy": "OMS", "cmmi": "OML", "lmmathit": "OML"})
_ENCODINGS.update({"cmex": "OMX", "lmmathex": "OMX"})

# Symbol fonts often come without Unicode values: U+F000 plus the code of the glyph.
_SYMBOL = dict(
    zip(
        [*range(0x41, 0x5B), *range(0x61, 0x7B)],
        "ΑΒΧΔΕΦΓΗΙϑΚΛΜΝΟΠΘΡΣΤΥςΩΞΨΖαβχδεφγηιϕκλμνοπθρστυϖωξψζ",
        strict=True,
    )
)
_SYMBOL.update(
    {0x22: "∀", 0x24: "∃", 0x2D: "−", 0xA2: "′", 0xA3: "≤", 0xA5: "∞", 0xAB: "↔", 0xAC: "←"}
)
_SYMBOL.update(zip(range(0xAE, 0xBD), "→↓°±″≥×∝∂•÷≠≡≈…", strict=True))
_SYMBOL.update(zip(range(0xC4, 0xD2), "⊗⊕∅∩∪⊃⊇⊄⊂⊆∈∉∠∇", strict=True))
_SYMBOL.update(zip(range(0xD5, 0xE0), "∏√⋅¬∧∨⇔⇐⇑⇒⇓", strict=True))
_SYMBOL.update({0xE5: "∑", 0xF2: "∫"})
_WINGDINGS = {0xE0: "→", 0xE8: "→", 0xF0: "→", 0xFC: "✓"}


# Glyphs of TeX's bitmap fonts arrive with the code they have in TeX's own encodings.
_OT1 = {0x0B: "ff", 0x0C: "fi", 0x0D: "fl", 0x0E: "ffi", 0x0F: "ffl", 0x10: "ı", 0x12: "`"}
_OT1.update({0x13: "´", 0x14: "ˇ", 0x15: "˘", 0x18: "¸", 0x19: "ß", 0x5F: "˙", 0x7F: "¨"})
_T1 = {0x10: "“", 0x11: "”", 0x15: "–", 0x16: "—", 0x19: "ı", 0x1B: "ff", 0x1C: "fi", 0x1D: "fl"}
_T1.update({0x1E: "ffi", 0x1F: "ffl", 0x87: "Ğ", 0x93: "Ş", 0x9D: "İ", 0xA7: "ğ", 0xB3: "ş"})
_OT1_ONLY = {code for code in _OT1 if code not in _T1 and code != 0x5F}
# TeX's symbols (OMS), letters (OML) and large symbols (OMX) are known for arriving as ASCII:
# "x 2 A" for x ∈ A, "X" for ∑. Characters that can be meant as they are have no entry here.
_OMS = dict(zip(range(0x21, 0x41), "→↑↓↔↗↘≃⇐⇒⇑⇓⇔↖↙∝′∞∈∋△▽/↦∀∃¬∅ℜℑ⊤⊥ℵ", strict=True))
_OMS.update(zip(range(0x5D, 0x7B), "⊎∧∨⊢⊣⌊⌋⌈⌉{}⟨⟩|‖↕⇕\\≀√⨿∇∫⊔⊓⊑⊒§†‡", strict=True))
_OML = {0x3A: ".", 0x3B: ",", 0x3D: "/", 0x3F: "⋆", 0x40: "∂"}
_OMX = dict(enumerate("()[]⌊⌋⌈⌉{}⟨⟩|‖/\\()()[]⌊⌋⌈⌉{}⟨⟩/\\()[]⌊⌋⌈⌉{}⟨⟩/\\/\\"))
_OMX.update(zip(range(0x44, 0x62), "⟨⟩⊔⊔∮∮⨀⨀⨁⨁⨂⨂∑∏∫⋃⋂⨄⋀⋁∑∏∫⋃⋂⨄⋀⋁∐∐", strict=True))
_OMX.update(zip(range(0x68, 0x74), "[]⌊⌋⌈⌉{}√√√√", strict=True))
_TEX = {"OT1": _OT1, "T1": _T1, "OMS": _OMS, "OML": _OML, "OMX": _OMX}


@cache
def _character(code: int, encoding: str) -> str:
    """The text of one glyph, "" if it has no meaning as text."""
    if encoding == "wingdings":
        return _WINGDINGS.get(code & 0xFF, "•")
    if encoding in _TEX:
        return _TEX[encoding].get(code) or ("" if encoding == "OMX" else _character(code, ""))
    if 0xF020 <= code <= 0xF0FF:
        code -= 0xF000
        return _SYMBOL.get(code, chr(code) if code < 0x7F else "") if encoding else "•"
    if code in (0x02, 0xAD, 0x2010, 0x2011):  # 2 is PDFium's hyphen at the end of a line
        return "-"
    if 0x1D400 <= code < 0x1D800 or 0xFB00 <= code < 0xFB07 or code == 0x210E:
        return unicodedata.normalize("NFKC", chr(code))  # math italics, ligatures
    return "" if unicodedata.category(chr(code)) in ("Cc", "Cf", "Cn", "Co", "Cs") else chr(code)


# ------------------------------------------------------------------------------- Turkish letters

# Spacing accents and the combining characters they stand for.
_ACCENTS = {"¸": 0x327, "˘": 0x306, "¨": 0x308, "˙": 0x307, "ˆ": 0x302, "´": 0x301, "`": 0x300}
_ACCENTS = {accent: chr(code) for accent, code in _ACCENTS.items()}
_LOOSE_ACCENTS = {"¸": "cCsS", "˘": "gG", "¨": "oOuU", "˙": "I", "ˆ": "aAiıuU"}
_LATIN5 = str.maketrans("ýþðÝÞÐ", "ışğİŞĞ")
_NOT = "\u0338"  # the stroke through ≠ and ∉, which TeX draws before the sign


def _compose(glyphs: list[_Glyph]) -> list[_Glyph]:
    """Join accents that are drawn over or under a letter as separate glyphs (TeX's OT1 fonts)."""
    result: list[_Glyph] = []
    waiting: _Glyph | None = None  # an accent that comes before its letter
    for glyph in glyphs:
        if unicodedata.combining(glyph.char[0]) and glyph.char != _NOT and result:
            result[-1] = _with_accent(result[-1], glyph)
        elif glyph.char in _ACCENTS or glyph.char == _NOT:
            if result and _is_over(glyph, result[-1]):
                result[-1] = _with_accent(result[-1], glyph)
            else:
                waiting = glyph
                continue
        else:
            if waiting:
                if _is_over(waiting, glyph):
                    glyph = _with_accent(glyph, waiting)
                else:
                    result.append(waiting)
            result.append(glyph)
        waiting = None
    return result + ([waiting] if waiting else [])


def _is_over(accent: _Glyph, letter: _Glyph) -> bool:
    return (
        letter.x0 < (accent.x0 + accent.x1) / 2 < letter.x1
        and abs(accent.y - letter.y) < 0.4 * letter.style.size
        and (letter.char.isalpha() or accent.char == _NOT)
    )


def _with_accent(letter: _Glyph, accent: _Glyph) -> _Glyph:
    base = "i" if letter.char == "ı" else letter.char
    char = unicodedata.normalize("NFC", base + _ACCENTS.get(accent.char, accent.char))
    return letter._replace(char=char, space=max(letter.space, accent.space))


_RTL = re.compile("[\u0590-\u08ff]")  # Hebrew and Arabic
_MIRRORED = str.maketrans("()[]{}«»", ")(][}{»«")


def _join_rtl(glyphs: list[_Glyph]) -> list[_Glyph]:
    """Make one glyph of each phrase that runs from right to left."""
    if not _RTL.search("".join(glyph.char for glyph in glyphs)):
        return glyphs
    result: list[_Glyph] = []
    phrase: _Glyph | None = None
    for baseline, group in groupby(
        glyphs, key=lambda glyph: round(glyph.y) if _RTL.match(glyph.char) else None
    ):
        if baseline is None:
            group = list(group)
            tail = []  # PDFium has also turned round the punctuation that follows a phrase
            while (
                phrase and group and abs(group[0].y - phrase.y) < 1 and not group[0].char.isalnum()
            ):
                mark = group.pop(0)
                tail.append(mark._replace(char=mark.char.translate(_MIRRORED), space=1))
            result += sorted(tail, key=lambda glyph: glyph.x0) + group
            continue
        phrase = None
        for letter in sorted(group, key=lambda glyph: -glyph.x0):  # some files store them mirrored
            gap = (phrase.x0 - letter.x1) / letter.style.size if phrase else math.inf
            if gap > _WIDE_GAP:
                result += [phrase] if phrase else []
                phrase = letter
            else:
                text = phrase.char + " " * (gap > _WORD_GAP) + letter.char
                phrase = phrase._replace(char=text, x0=letter.x0)
        result.append(phrase)
    return result


def _repair_turkish(layouts: list[_Layout]) -> None:
    """Repair accents next to their letter and Latin-5 text that was read as Latin-1."""
    lines = [line for layout in layouts for line in layout.lines]
    sample = "\n".join(line.text for line in lines)
    if _is_latin5(sample):
        for line in lines:
            line.text = line.text.translate(_LATIN5)
    if not any(accent in sample for accent in _LOOSE_ACCENTS):
        return
    before = "|".join(f"{accent}[{letters}]" for accent, letters in _LOOSE_ACCENTS.items())
    after = "|".join(f"[{letters}]{accent}" for accent, letters in _LOOSE_ACCENTS.items())
    # The same accent can fit the letter on both sides; the document's usual order decides.
    patterns = sorted((before, after), key=lambda p: -len(re.findall(p, sample)))
    for line in lines:
        for pattern in patterns:
            line.text = re.sub(pattern, _join_accent, line.text)


def _join_accent(match: re.Match[str]) -> str:
    accent, letter = sorted(match.group(), key=str.isalpha)
    letter = "i" if letter == "ı" else letter
    return unicodedata.normalize("NFC", letter + _ACCENTS[accent])


def _is_latin5(text: str) -> bool:
    wrong = sum(text.count(char) for char in "ýþðÝÞÐ")
    icelandic = sum(text.count(char) for char in "áéíóúæÁÉÍÓÚÆ")
    return wrong > 1 and icelandic < 0.1 * wrong and detect_language(text) == "tr"


# ------------------------------------------------------------------------------ glyphs -> lines


@dataclass(slots=True)
class _Run:
    """Neighbouring glyphs of one style on one baseline."""

    text: str
    x0: float
    x1: float
    y: float
    style: _Style
    space: int
    shift: int = 0  # 1 superscript, -1 subscript


@dataclass(slots=True)
class _Line:
    """A line of text, or a finished table (``table`` set, ``text`` is Markdown)."""

    text: str
    x0: float
    x1: float
    top: float
    y: float
    size: float
    bold: bool = False
    mono: bool = False
    table: bool = False
    tab: float = 0.0  # where the text goes on after a wide gap, as in a list of terms
    hang: float = 0.0  # where the text after a list marker starts
    level: int = 0  # of a heading


def _runs(glyphs: list[_Glyph]) -> list[_Run]:
    runs, start = [], 0
    for index in range(1, len(glyphs) + 1):
        if index == len(glyphs) or _breaks(glyphs[index - 1], glyphs[index]):
            runs.append(_make_run(glyphs[start:index]))
            start = index
    return runs


def _breaks(a: _Glyph, b: _Glyph) -> bool:
    size = a.style.size
    return (
        a.style != b.style
        or abs(a.y - b.y) > 0.1 * size
        or b.x0 - a.x1 > _WIDE_GAP * size
        or b.x0 < a.x0 - 0.1 * size
    )


def _make_run(glyphs: list[_Glyph]) -> _Run:
    first, style = glyphs[0], glyphs[0].style
    gaps = [b.x0 - a.x1 for a, b in pairwise(glyphs)]
    if len(gaps) > 5 and not style.mono and all(glyph.space < 2 for glyph in glyphs[1:]):
        spread = sorted(gaps)[len(gaps) // 5]
        if spread > 0.08 * style.size and sum(g.char.isalpha() for g in glyphs) > 0.8 * len(glyphs):
            gaps = [gap - spread for gap in gaps]  # s p a c e d  l e t t e r s
    parts = [first.char]
    for (previous, glyph), gap in zip(pairwise(glyphs), gaps, strict=True):
        if _is_space(previous.char, glyph.char, glyph.space, gap / style.size):
            parts.append(_spaces(gap, glyph.x1 - glyph.x0) if style.mono else " ")
        parts.append(glyph.char)
    x1 = max(glyph.x1 for glyph in glyphs)
    return _Run("".join(parts), first.x0, x1, first.y, style, first.space)


def _is_space(before: str, after: str, space: int, gap: float) -> bool:
    """Is the gap (in font sizes) between two glyphs a word gap?"""
    if before[-1] == "f" and space and after[0].isalnum():
        return gap > (-0.02 if space == 2 else 0.04)  # "f" leans over the space after it
    if space == 2:
        return abs(gap) > 0.05  # some printer drivers write spaces and take them back
    if before[-1] == "f" or (space == 1 and after[0] not in ".,;:)]"):
        return gap > 0.1  # letters that lean over make the gap smaller
    return gap > _WORD_GAP


def _spaces(gap: float, char_width: float) -> str:
    return " " * max(1, round(gap / char_width)) if char_width > 0 else " "


def _lines(glyphs: list[_Glyph]) -> list[_Line]:
    """Lines of text. A wide gap splits a line, _rejoin puts it together again within a column."""
    rows: list[list[_Run]] = []
    for run in sorted(_runs(glyphs), key=lambda run: run.y):
        if rows and run.y - rows[-1][0].y <= _SAME_LINE * min(
            run.style.size, rows[-1][0].style.size
        ):
            rows[-1].append(run)
        else:
            rows.append([run])
    _attach_scripts(rows)
    return [line for row in rows for line in _split_row(row)]


def _attach_scripts(rows: list[list[_Run]]) -> None:
    """Move sub- and superscripts into the row of the text they belong to."""
    for index, row in enumerate(rows):
        near = [r for r in rows[max(0, index - 4) : index + 5] if r is not row]
        row.sort(key=lambda run: run.x0)
        last = target = None
        for run in [run for run in row if not run.shift]:
            follows = last is not None and abs(run.x0 - last.x1) <= 0.5 * last.style.size
            if not follows:  # a script can consist of several runs: n, -, 1
                hosts = [
                    (abs(run.y - h.y), n)
                    for n, r in enumerate(near)
                    for h in r
                    if _is_script(run, h)
                ]
                target = near[min(hosts)[1]] if hosts else None
            if target is None:
                last = None
                continue
            run.shift = 1 if run.y < target[0].y else -1
            row.remove(run)
            target.append(run)
            last = run


def _is_script(run: _Run, host: _Run) -> bool:
    size = host.style.size
    if host.shift or not 0.45 * size <= run.style.size <= 0.85 * size:
        return False
    if host.text[-1] in _LARGE:
        return abs(run.y - host.y) <= 1.5 * size and -0.8 * size <= run.x0 - host.x1 <= 0.6 * size
    return -0.75 * size <= run.y - host.y <= 0.55 * size and (
        -0.3 * size <= run.x0 - host.x1 <= 0.35 * size
        or (run.y < host.y and 0 <= host.x0 - run.x1 <= 0.35 * size)
    )


def _join_scripts(runs: list[_Run]) -> list[_Run]:
    """Make one run of the parts of a script: n, −, 1, or −x with an exponent of its own."""
    joined: list[_Run] = []
    for run in runs:
        last = joined[-1] if joined else None
        if (
            last
            and run.shift
            and run.shift == last.shift
            and run.x0 - last.x1 < 0.5 * run.style.size
        ):
            if run.style.size <= 0.85 * last.style.size and run.y != last.y:
                run.shift = 1 if run.y < last.y else -1
                run.text = _script_text(run, last.text)
            last.text, last.x1 = last.text + run.text, run.x1
        else:
            joined.append(run)
    return joined


_SUPER = str.maketrans(
    "0123456789+-−=()abcdefghijklmnoprstuvwxyzT◦∘",
    "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁻⁼⁽⁾ᵃᵇᶜᵈᵉᶠᵍʰⁱʲᵏˡᵐⁿᵒᵖʳˢᵗᵘᵛʷˣʸᶻᵀ°°",
)
_SUB = str.maketrans("0123456789+-−=()aehijklmnoprstuvx", "₀₁₂₃₄₅₆₇₈₉₊₋₋₌₍₎ₐₑₕᵢⱼₖₗₘₙₒₚᵣₛₜᵤᵥₓ")


def _script_text(run: _Run, host: str) -> str:
    """Write x² and xₙ if Unicode has the characters, else x^(a/b) and x_max."""
    text = re.sub(r"\s*([^\w\s])\s*", r"\1", run.text)
    letters = re.findall(r"[^\W\d_]+", text)
    table = _SUPER if run.shift > 0 else _SUB
    if all(ord(char) in table for char in text) and len("".join(letters)) < 2:
        return text.translate(table)
    is_word = len([word for word in letters if len(word) > 1]) > 1  # a small text, no script
    is_ordinal = re.search(r"\d$", host) and text.isalpha()  # 19th
    if is_word or is_ordinal or not text.strip("*†‡§¶®™°′″"):
        return run.text
    if len(text) > 1 and not re.fullmatch(r"[a-zçğıöşüA-Z\d]+", text):
        text = f"({text})"
    return f"{'^' if run.shift > 0 else '_'}{text}"


_LETTER = re.compile(r"[^\W\d_]")
_BULLET = "•●○◦▪▫■□◆◇❖▶►▸➢➤➔✓✔☑★∙·‣⁃"
_LONE_MARKER = re.compile(
    rf"[{_BULLET}o*–—−-]|\(?(\d{{1,2}}|[a-zA-Z])[.)]|\d{{1,2}}(\.\d{{1,2}})*\.?"
)


def _split_row(row: list[_Run]) -> Iterator[_Line]:
    """Cut a row at wide gaps, but keep list markers and section numbers with their text."""
    part: list[_Run] = []
    before = -math.inf  # end of the part before this one
    for run in sorted(row, key=lambda run: run.x0 - 0.3 * run.style.size * (run.shift < 0)):
        if part:
            end, size = max(r.x1 for r in part), max(run.style.size, part[-1].style.size)
            if run.text == part[-1].text and abs(run.x0 - part[-1].x0) < 0.3 * size:
                continue  # bold or shadow drawn by printing twice
            marker = (
                len(part) == 1
                and _LONE_MARKER.fullmatch(part[0].text)
                and (part[0].text[-1] in ".)" or _LETTER.search(run.text))  # "12  55" is a table
                and part[0].x0 - before > 2 * size
                and run.x0 - end < 5 * size
            )
            if run.x0 - end > _WIDE_GAP * size and not marker:
                yield _make_line(part)
                part, before = [], end
        part.append(run)
    if part:
        yield _make_line(part)


def _make_line(runs: list[_Run]) -> _Line:
    runs = _join_scripts(runs)
    main = [run for run in runs if not run.shift] or runs
    sizes: Counter[float] = Counter()
    for run in [run for run in main if not run.style.mono] or main:
        sizes[run.style.size] += len(run.text)
    size = sizes.most_common(1)[0][0]
    total = sum(len(run.text) for run in main)
    bold = sum(len(run.text) for run in main if run.style.bold) >= 0.9 * total
    mono = all(run.style.mono for run in main)
    hang = 0.0
    if len(runs) > 1 and not mono and _LONE_MARKER.fullmatch(runs[0].text):
        hang = runs[1].x0
        if runs[0].text == "o":
            runs[0].text = "•"  # second level bullet of Word
    text = ""
    for previous, run in pairwise([None, *runs]):
        if previous is not None:
            gap = run.x0 - previous.x1
            if _is_space(previous.text, run.text, run.space, gap / size):
                width = (run.x1 - run.x0) / len(run.text)
                text += _spaces(gap, width) if mono else " "
        text += _script_text(run, text) if run.shift else run.text
    if text.isupper() and re.fullmatch(r"\w(?: \w){3,}", text):
        text = text.replace(" ", "")  # Ö N S Ö Z
    baseline = main[0].y
    x1 = max(run.x1 for run in runs)
    top = baseline - 0.8 * size
    return _Line(text, runs[0].x0, x1, top, baseline, size, bold, mono, hang=hang)


# -------------------------------------------------------------------------------------- drawings


class _Ruling(NamedTuple):
    at: float  # y of a horizontal, x of a vertical ruling
    start: float
    end: float


@dataclass(slots=True)
class _Drawings:
    horizontal: list[_Ruling] = field(default_factory=list)
    vertical: list[_Ruling] = field(default_factory=list)
    shading: _Drawings | None = None  # the edges of coloured areas
    dots: list[tuple[float, float, float, float]] = field(default_factory=list)  # bullets?
    images: list[tuple[float, float, float, float]] = field(default_factory=list)
    shapes: int = 0


_Matrix = tuple[float, float, float, float, float, float]
_MAX_SEGMENTS = 400  # of one path; more than this is an illustration, not a table


def _read_drawings(page: pdfium.PdfPage, turn: int) -> _Drawings:
    """Rulings, bullet-like dots and the total image area of a page."""
    drawings = _Drawings(shading=_Drawings())
    page_width, page_height = page.get_size()
    for pointer, kind, matrix in _objects(page.raw, None):
        if kind not in (raw.FPDF_PAGEOBJ_PATH, raw.FPDF_PAGEOBJ_IMAGE):
            continue
        box = _bounds(pointer, matrix, turn)
        if box is None:
            continue
        x0, y0, x1, y1 = box
        if kind == raw.FPDF_PAGEOBJ_IMAGE:
            drawings.images.append(box)
            continue
        drawings.shapes += 1
        width, height = x1 - x0, y1 - y0
        if height <= _RULING_PT and width > 2 * height + 1:
            drawings.horizontal.append(_Ruling((y0 + y1) / 2, x0, x1))
        elif width <= _RULING_PT and height > 2 * _RULING_PT:
            drawings.vertical.append(_Ruling((x0 + x1) / 2, y0, y1))
        elif width < 12 and height < 12:
            if 0.7 * height < width < 1.4 * height:
                drawings.dots.append(box)
        elif _is_stroked(pointer):
            _add_path(drawings, pointer, matrix, turn)
        elif min(width / page_width, height / page_height) < 0.5 and not _is_white(pointer):
            # Not the background of the page, nor the white that text from the web brings along
            _add_path(drawings.shading, pointer, matrix, turn)
    return drawings


def _is_stroked(path) -> bool:
    fill, stroke = ctypes.c_int(), ctypes.c_int()
    return bool(raw.FPDFPath_GetDrawMode(path, fill, stroke)) and bool(stroke.value)


def _is_white(path) -> bool:
    red, green, blue, alpha = (ctypes.c_uint() for _ in range(4))
    raw.FPDFPageObj_GetFillColor(path, red, green, blue, alpha)
    return min(red.value, green.value, blue.value) > 250


def _objects(page, form, matrix: _Matrix | None = None, depth: int = 0):
    """All page objects with the matrix of the form they are in (None outside of forms)."""
    if form is None:
        count, get = raw.FPDFPage_CountObjects(page), lambda i: raw.FPDFPage_GetObject(page, i)
    else:
        count = raw.FPDFFormObj_CountObjects(form)
        get = lambda i: raw.FPDFFormObj_GetObject(form, i)  # noqa: E731
    for index in range(count):
        pointer = get(index)
        kind = raw.FPDFPageObj_GetType(pointer)
        if kind == raw.FPDF_PAGEOBJ_FORM:
            if depth < 4:
                inner = _matrix_of(pointer)
                yield from _objects(
                    page, pointer, _multiply(inner, matrix) if matrix else inner, depth + 1
                )
        else:
            yield pointer, kind, matrix


def _matrix_of(pointer) -> _Matrix:
    m = raw.FS_MATRIX()
    raw.FPDFPageObj_GetMatrix(pointer, m)
    return m.a, m.b, m.c, m.d, m.e, m.f


def _multiply(first: _Matrix, then: _Matrix) -> _Matrix:
    a, b, c, d, e, f = first
    g, h, i, j, k, l = then  # noqa: E741
    return (
        a * g + b * i,
        a * h + b * j,
        c * g + d * i,
        c * h + d * j,
        e * g + f * i + k,
        e * h + f * j + l,
    )


def _apply(matrix: _Matrix, x: float, y: float) -> tuple[float, float]:
    a, b, c, d, e, f = matrix
    return a * x + c * y + e, b * x + d * y + f


def _bounds(pointer, matrix: _Matrix | None, turn: int):
    left, bottom, right, top = (ctypes.c_float() for _ in range(4))
    if not raw.FPDFPageObj_GetBounds(pointer, left, bottom, right, top):
        return None
    corners = [(left.value, bottom.value), (right.value, top.value)]
    if matrix:
        corners = [_apply(matrix, *corner) for corner in corners]
    (x0, y0), (x1, y1) = corners
    return _turned(turn, min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))


def _add_path(drawings: _Drawings, pointer, matrix: _Matrix | None, turn: int) -> None:
    """Add the horizontal and vertical edges of one path."""
    count = raw.FPDFPath_CountSegments(pointer)
    if not 2 <= count <= _MAX_SEGMENTS:
        return
    own = _matrix_of(pointer)
    matrix = _multiply(own, matrix) if matrix else own
    x, y = ctypes.c_float(), ctypes.c_float()
    start = previous = None
    for index in range(count):
        segment = raw.FPDFPath_GetPathSegment(pointer, index)
        raw.FPDFPathSegment_GetPoint(segment, x, y)
        point = _apply(matrix, x.value, y.value)
        point = _turned(turn, *point, *point)[:2]
        kind = raw.FPDFPathSegment_GetType(segment)
        if kind == raw.FPDF_SEGMENT_MOVETO:
            start = point
        elif kind == raw.FPDF_SEGMENT_LINETO and previous:
            _add_edge(drawings, previous, point)
        previous = point
        if raw.FPDFPathSegment_GetClose(segment) and start:
            _add_edge(drawings, point, start)
            previous = start


def _add_edge(drawings: _Drawings, a: tuple[float, float], b: tuple[float, float]) -> None:
    width, height = abs(a[0] - b[0]), abs(a[1] - b[1])
    if height < 1 and width > 2 * _RULING_PT:
        drawings.horizontal.append(_Ruling(a[1], min(a[0], b[0]), max(a[0], b[0])))
    elif width < 1 and height > 2 * _RULING_PT:
        drawings.vertical.append(_Ruling(a[0], min(a[1], b[1]), max(a[1], b[1])))


# -------------------------------------------------------------------------------------- formulas

_LARGE = "∑∏∐∫∬∭∮⋃⋂⋀⋁⨀⨁⨂⨄"
_LIMIT_WORDS = ("lim", "max", "min", "sup", "inf")
_OPERAND = re.compile(r"√?(?:[^\W\d_]+|\d+(?:[.,]\d+)?|\([^()]*\)[²³]?)")  # needs no parentheses

_Found = tuple[list[int], _Glyph]  # places of the glyphs that go, and the glyph that replaces them


def _write_formulas(glyphs: list[_Glyph], bars: list[_Ruling]) -> list[_Glyph]:
    """Write in one line what is stacked on the page: (a + b)/c, √(a + b), lim_(x→0)."""
    places: dict[int, _Glyph] = dict(enumerate(glyphs))
    _attach_limits(places)
    order = sorted(places, key=lambda i: places[i].y)
    heights = [places[i].y for i in order]
    for bar in 2 * sorted(bars, key=lambda bar: bar.end - bar.start):  # inner ones first
        start, end = bisect_left(heights, bar.at - 40), bisect_right(heights, bar.at + 40)
        near = {i: places[i] for i in sorted(order[start:end]) if i in places}
        if found := _find_root(near, bar) or _find_fraction(near, bar):
            for i in found[0]:
                del places[i]
            places[min(found[0])] = found[1]
    return [places[i] for i in sorted(places)]


def _attach_limits(places: dict[int, _Glyph]) -> None:
    """Put what stands over and under ∑ or lim behind it."""
    sizes = Counter(glyph.style.size for glyph in places.values())
    body = sizes.most_common(1)[0][0] if sizes else 0
    small = {i: glyph for i, glyph in places.items() if glyph.style.size <= 0.85 * body}
    if not small:
        return
    for end, glyph in list(places.items()):
        if glyph.char in _LARGE and glyph.char not in "∫∬∭∮":
            first = glyph
        elif glyph.char in "mxnpf" and end > 1:
            word = "".join(places[i].char for i in range(end - 2, end + 1) if i in places)
            if word not in _LIMIT_WORDS:
                continue
            first = places[end - 2]
        else:
            continue
        for shift in (-1, 1):
            limit = _find_limit(small, first.x0, glyph, shift)
            if limit:
                run = _Run(_cell_text([small[i] for i in limit]), 0, 0, 0, glyph.style, 0, shift)
                right = max(places[end].x1, *(small[i].x1 for i in limit))
                text = places[end].char + _script_text(run, "")
                places[end] = places[end]._replace(char=text, x1=right)
                for i in limit:
                    del places[i], small[i]


def _find_limit(small: dict[int, _Glyph], x0: float, operator: _Glyph, shift: int) -> list[int]:
    """Places of the small glyphs that stand centred over (1) or under (-1) an operator."""
    size, center = operator.style.size, (x0 + operator.x1) / 2
    level = [
        i
        for i, g in small.items()
        if g.style.size <= 0.85 * size and 0.4 * size < shift * (operator.y - g.y) < 1.8 * size
    ]
    part: list[int] = []
    for i in [*sorted(level, key=lambda i: small[i].x0), None]:
        if part and (i is None or small[i].x0 - small[part[-1]].x1 > 0.6 * size):
            if abs((small[part[0]].x0 + small[part[-1]].x1) / 2 - center) < 0.3 * size:
                return part
            part = []
        part.append(i)
    return []


def _find_root(near: dict[int, _Glyph], bar: _Ruling) -> _Found | None:
    for place, sign in near.items():
        size = sign.style.size
        if sign.char != "√" or abs(sign.x1 - bar.start) > 0.3 * size:
            continue
        under = {
            i: g for i, g in near.items() if _is_within(g, bar) and 0 < g.y - bar.at < 1.6 * size
        }
        under.pop(place, None)
        if under and -0.3 * size < sign.y - bar.at < 1.6 * size:
            main = max(under.values(), key=lambda g: g.style.size)
            text = f"√{_operand(list(under.values()))}"
            return [place, *under], main._replace(
                char=text, x0=sign.x0, x1=bar.end, space=sign.space
            )
    return None


def _find_fraction(near: dict[int, _Glyph], bar: _Ruling) -> _Found | None:
    """A fraction bar runs at half the height of the letters of its line, close to one of them."""
    line = next((glyph for glyph in near.values() if _is_beside(glyph, bar)), None)
    if line is None:
        return None
    size = line.style.size
    above = {  # nearer to the bar is text written on the line of an exercise
        i: g
        for i, g in near.items()
        if _is_within(g, bar) and 0.12 * size < bar.at - g.y < 1.05 * size
    }
    below = {i: g for i, g in near.items() if _is_within(g, bar) and 0 < g.y - bar.at < 1.4 * size}
    if not above or not below:
        return None
    heights = {round(g.y) for g in (*above.values(), *below.values())}
    for glyph in near.values():
        large = glyph.style.size > 0.9 * size
        if large and _is_within(glyph, bar) and abs(glyph.y - line.y) < 0.15 * size:
            return None  # struck out text
        aside = max(bar.start - glyph.x1, glyph.x0 - bar.end)
        if large and 0 < aside < 0.25 * size and round(glyph.y) in heights:
            return None  # part of a line that is longer than the bar
    text = f"{_operand(list(above.values()))}/{_operand(list(below.values()))}"
    return [*above, *below], line._replace(char=text, x0=bar.start, x1=bar.end, space=2)


def _is_within(glyph: _Glyph, bar: _Ruling) -> bool:
    return bar.start - 1 < (glyph.x0 + glyph.x1) / 2 < bar.end + 1


def _is_beside(glyph: _Glyph, bar: _Ruling) -> bool:
    size = glyph.style.size
    gap = max(bar.start - glyph.x1, glyph.x0 - bar.end)
    return 0.05 * size < glyph.y - bar.at < 0.45 * size and -0.2 * size < gap < 0.7 * size


def _operand(glyphs: list[_Glyph]) -> str:
    text = _cell_text(glyphs)
    return text if _OPERAND.fullmatch(text) else f"({text})"


# ---------------------------------------------------------------------------------------- tables

_MAX_RULINGS = 600  # per page and direction; plots and maps have more
_CELL_GAP = 0.45  # the texts of two cells are never closer than this


@dataclass(slots=True)
class _Grid:
    xs: list[float]
    ys: list[float]
    horizontal: list[_Ruling]
    vertical: list[_Ruling]

    def cell(self, x: float, y: float) -> tuple[int, int] | None:
        row, column = bisect_right(self.ys, y) - 1, bisect_right(self.xs, x) - 1
        if 0 <= row < len(self.ys) - 1 and 0 <= column < len(self.xs) - 1:
            return row, column
        return None


def _merge_rulings(rulings: list[_Ruling]) -> list[_Ruling]:
    """Join pieces of one ruling: cell borders are often drawn one by one or twice."""
    merged: list[_Ruling] = []
    group: list[_Ruling] = []
    for ruling in [*sorted(rulings), None]:
        if group and (ruling is None or ruling.at - group[-1].at > _RULING_PT):
            at = median(r.at for r in group)
            start = end = None
            for piece in sorted(group, key=lambda r: r.start):
                if end is None or piece.start > end + _RULING_PT:
                    if end is not None:
                        merged.append(_Ruling(at, start, end))
                    start, end = piece.start, piece.end
                end = max(end, piece.end)
            merged.append(_Ruling(at, start, end))
            group = []
        if ruling is not None:
            group.append(ruling)
    return merged


def _find_grids(horizontal: list[_Ruling], vertical: list[_Ruling]) -> list[_Grid]:
    """Groups of crossing rulings that enclose at least 2 x 2 cells."""
    grids, free = [], set(range(len(vertical)))
    while free:
        columns, rows, queue = set(), set(), [free.pop()]
        while queue:  # everything reachable over crossings belongs to one table
            column = queue.pop()
            columns.add(column)
            for index, row in enumerate(horizontal):
                if index not in rows and _crosses(row, vertical[column]):
                    rows.add(index)
                    found = {c for c in free if _crosses(row, vertical[c])}
                    free -= found
                    queue.extend(found)
        grid = _make_grid([horizontal[i] for i in rows], [vertical[i] for i in columns])
        if len(grid.xs) > 2 and len(grid.ys) > 2:
            grids.append(grid)
    return grids


def _crosses(row: _Ruling, column: _Ruling) -> bool:
    return (
        row.start - _RULING_PT <= column.at <= row.end + _RULING_PT
        and column.start - _RULING_PT <= row.at <= column.end + _RULING_PT
    )


def _make_grid(horizontal: list[_Ruling], vertical: list[_Ruling]) -> _Grid:
    """Tables without an outer border get one where their rulings end."""
    xs, ys = sorted({r.at for r in vertical}), sorted({r.at for r in horizontal})
    if xs and ys:
        for edges, crossing in ((xs, horizontal), (ys, vertical)):
            start, end = min(r.start for r in crossing), max(r.end for r in crossing)
            if start < edges[0] - 3 * _RULING_PT:
                edges.insert(0, start)
            if end > edges[-1] + 3 * _RULING_PT:
                edges.append(end)
    return _Grid(xs, ys, horizontal, vertical)


def _ruled_tables(glyphs: list[_Glyph], grids: list[_Grid]) -> tuple[list[_Line], list[_Glyph]]:
    """Return the tables and the glyphs outside of them."""
    tables = []
    for grid in grids:
        if _is_crossed(grid, glyphs):
            continue
        cells, rest = defaultdict(list), []
        for glyph in glyphs:
            place = grid.cell((glyph.x0 + glyph.x1) / 2, glyph.y - 0.3 * glyph.style.size)
            (cells[place] if place else rest).append(glyph)
        if markdown := _grid_markdown(grid, cells):
            glyphs = rest
            size = median(g.style.size for cell in cells.values() for g in cell)
            x0, x1, top, bottom = grid.xs[0], grid.xs[-1], grid.ys[0], grid.ys[-1]
            tables.append(_Line(markdown, x0, x1, top, bottom, size, table=True))
    return tables, glyphs


def _is_crossed(grid: _Grid, glyphs: list[_Glyph]) -> bool:
    """Does text run on across the columns? Then the rulings are underlines, colours or a chart."""
    lines, crossed = set(), set()
    for a, b in pairwise(glyphs):
        size, middle = a.style.size, a.y - 0.3 * a.style.size
        if not grid.ys[0] < middle < grid.ys[-1]:
            continue
        lines.add(round(a.y))
        if abs(a.y - b.y) > 0.1 * size or not -0.5 * size < b.x0 - a.x1 < _CELL_GAP * size:
            continue
        left, right = (a.x0 + a.x1) / 2, (b.x0 + b.x1) / 2
        inside = any(left < r.at < right and r.start < middle < r.end for r in grid.vertical)
        # Two full cells can be as close as two words, but no other text is that close to a table.
        outside = any(left < edge < right for edge in (grid.xs[0], grid.xs[-1]))
        if outside or (inside and b.x0 - a.x1 < 0.3 * size):
            crossed.add(round(a.y))
    return len(crossed) > 0.05 * len(lines)


def _grid_markdown(grid: _Grid, cells: dict[tuple[int, int], list[_Glyph]]) -> str:
    """Markdown of a ruled table, "" when the rulings are something else (a box, a chart)."""
    owner: dict[tuple[int, int], tuple[int, int]] = {}
    merged: dict[tuple[int, int], list[_Glyph]] = defaultdict(list)
    for row, (top, bottom) in enumerate(pairwise(grid.ys)):
        for column, (left, right) in enumerate(pairwise(grid.xs)):
            x, y = (left + right) / 2, (top + bottom) / 2
            place = (row, column)
            if column and not any(r.at == left and r.start < y < r.end for r in grid.vertical):
                place = owner[row, column - 1]
            elif row and not any(r.at == top and r.start < x < r.end for r in grid.horizontal):
                place = owner[row - 1, column]
            owner[row, column] = place
            merged[place] += cells.get((row, column), [])
    return _table_markdown(
        [
            [_cell_text(merged.get((row, column), [])) for column in range(len(grid.xs) - 1)]
            for row in range(len(grid.ys) - 1)
        ]
    )


def _cell_text(glyphs: list[_Glyph]) -> str:
    return " ".join(line.text.strip() for line in _lines(glyphs)) if glyphs else ""


def _table_markdown(rows: list[list[str]]) -> str:
    rows = [row for row in rows if any(row)]
    columns = [column for column in zip(*rows, strict=True) if any(column)]
    if len(rows) < 2 or len(columns) < 2:
        return ""
    if all(sum(map(bool, row)) < 2 for row in rows):
        return ""  # decoration: no two texts stand beside each other
    texts = [text for column in columns for text in column if text]
    if len(texts) < 0.4 * len(rows) * len(columns) or max(map(len, texts)) > 1200:
        return ""
    rows = [[text.replace("|", "\\|") for text in row] for row in zip(*columns, strict=True)]
    rows.insert(1, ["---"] * len(columns))
    return "\n".join(f"| {' | '.join(row)} |" for row in rows)


def _open_tables(lines: list[_Line], rulings: list[_Ruling], sides: list[_Ruling]) -> list[_Line]:
    """Replace tables that have horizontal rulings only, as in LaTeX books and on web pages."""
    same: list[list[_Ruling]] = []
    for ruling in rulings:
        for group in same:
            if abs(group[0].start - ruling.start) < 4 and abs(group[0].end - ruling.end) < 4:
                group.append(ruling)
                break
        else:
            same.append([ruling])
    groups = [part for group in same for part in _cut_between_boxes(group, sides)]
    while groups:
        group = groups.pop()
        if len(group) < 3:
            continue
        top, bottom, x0, x1 = group[0].at, group[-1].at, group[0].start, group[0].end
        near = [line for line in lines if x0 - 3 < line.x0 and line.x1 < x1 + 3]
        rows = _text_rows([line for line in near if top < line.y - 0.3 * line.size < bottom])
        above = [row for row in _text_rows(near) if top - 2 * row[0].size < row[0].y <= top]
        if rows and above and len(above[-1]) == max(map(len, rows)) > 1:
            rows.insert(0, above[-1])  # without a ruling over the header
        if len(parts := _cut_at_text(group, rows, 0.5)) > 1:
            groups += parts
        elif markdown := _open_table_markdown(rows):
            found = {id(line) for row in rows for line in row}
            table = _Line(markdown, x0, x1, rows[0][0].top, bottom, rows[0][0].size, table=True)
            lines = [line for line in lines if id(line) not in found] + [table]
        elif len(parts := _cut_at_text(group, rows, 0)) > 1:
            groups += parts
    return lines


def _cut_between_boxes(group: list[_Ruling], sides: list[_Ruling]) -> list[list[_Ruling]]:
    """Separate boxes, which have lines at both sides, from the text between them."""
    parts: list[list[_Ruling]] = [[group[0]]]
    was_box = None
    for a, b in pairwise(group):
        middle = (a.at + b.at) / 2
        beside = [side.at for side in sides if side.start < middle < side.end]
        is_box = all(any(abs(at - edge) < 4 for at in beside) for edge in (a.start, a.end))
        if was_box not in (None, is_box):
            parts.append([a])
        parts[-1].append(b)
        was_box = is_box
    return parts if len(parts) > 2 else [group]  # the head of a table can be a box, too


def _cut_at_text(group: list[_Ruling], rows: list[list[_Line]], share: float) -> list[list]:
    """Separate the rulings of tables with running text (more than ``share``) between them."""
    parts = [[group[0]]]
    for a, b in pairwise(group):
        between = [row for row in rows if a.at < row[0].y - 0.3 * row[0].size < b.at]
        wide = [row for row in between if max(x.x1 - x.x0 for x in row) > 0.8 * (a.end - a.start)]
        if len(wide) > share * len(between):
            parts.append([])
        parts[-1].append(b)
    return parts


def _open_table_markdown(rows: list[list[_Line]]) -> str:
    if not rows or median(len(line.text) for row in rows for line in row) > 40:
        return ""
    columns = _columns(rows)
    if sum(len(row) > 1 for row in rows) < 0.7 * len(rows):
        # Rows with one text only: a name over a group of rows, or the second line of a cell?
        first = [row for row in rows if min(line.x0 for line in row) < columns[0][1]]
        across = sum(any(_spans(line, columns) for line in row) for row in rows)
        if (
            sum(len(row) > 1 for row in first) < 0.7 * len(first)
            or len(first) <= 0.2 * len(rows)
            or across > 0.18 * len(rows)
        ):
            return ""  # text, code or exercises between lines
    table: list[list[str]] = []
    for row in rows:
        cells = [""] * len(columns)
        for line in sorted(row, key=lambda line: line.x0):
            overlaps = [min(x1, line.x1) - max(x0, line.x0) for x0, x1 in columns]
            column = overlaps.index(max(overlaps))
            cells[column] = f"{cells[column]} {line.text}".strip()
        if (
            table
            and not cells[0]
            and (len(columns) == 2 or len(row) < len(columns) - 1)
            # Numbers start a row of their own unless their places are still free.
            and not any(
                a and b and not _LETTER.search(b) for a, b in zip(table[-1], cells, strict=True)
            )
        ):
            table[-1] = [f"{a} {b}".strip() for a, b in zip(table[-1], cells, strict=True)]
        else:
            table.append(cells)
    if max(len(cell) for row in table for cell in row) > 300:
        return ""  # text between lines
    return _table_markdown(table)


def _spans(line: _Line, columns: list[list[float]]) -> bool:
    """Does the line stand in two columns or more?"""
    reach = 0.3 * line.size
    return sum(min(line.x1, x1) - max(line.x0, x0) > reach for x0, x1 in columns) > 1


def _columns(rows: list[list[_Line]]) -> list[list[float]]:
    """Start and end of the columns: between them is a gap that runs through (almost) all rows."""
    lines = sorted((line for row in rows for line in row), key=lambda line: line.x0)
    few = max(0.15 * len(rows), len(rows) > 3)  # for headers that stand over several columns
    columns: list[list[float]] = []
    for start, end in pairwise(sorted({x for line in lines for x in (line.x0, line.x1)})):
        if sum(line.x0 <= start and end <= line.x1 for line in lines) > few:
            if columns and columns[-1][1] == start:
                columns[-1][1] = end
            else:
                columns.append([start, end])
    sparse: list[list[_Line]] = []  # columns that have a header and few texts
    for line in lines:
        if any(line.x0 < x1 and x0 < line.x1 for x0, x1 in columns):
            continue
        if sparse and line.x0 < max(other.x1 for other in sparse[-1]):
            sparse[-1].append(line)
        else:
            sparse.append([line])
    columns += [[c[0].x0, max(line.x1 for line in c)] for c in sparse if len(c) > 1 or not columns]
    return sorted(columns)


# --------------------------------------------------------------------------------- reading order

_HAS_BULLET = re.compile(rf"[{_BULLET}]")
_ANSWER = re.compile(r"\(?[A-Ea-e]\)\s")


def _add_bullets(lines: list[_Line], dots: list[tuple[float, float, float, float]]) -> None:
    """Browsers draw list bullets as small shapes instead of glyphs."""
    for x0, y0, x1, y1 in dots:
        for line in lines:
            height = (line.y - (y0 + y1) / 2) / line.size
            if 0.1 < height < 0.6 and 0 < line.x0 - x1 < 2.5 * line.size:
                line.text, line.x0 = f"• {line.text}", x0
                break


def _reading_order(lines: list[_Line], rulings: list[_Ruling]) -> list[list[_Line]]:
    """Split a page into flows (columns or full-width parts) to be read one after the other."""
    edge = _find_gutter(lines)
    if edge is None:
        return [_rejoin(lines)] if lines else []
    flows: list[list[_Line]] = []
    single: list[_Line] = []
    for band in _bands(lines, edge):
        if not _are_columns(*_sides(band, edge), edge):
            single += band
            continue
        flows += _reading_order(single, rulings)
        single = []
        for part in _parts(band, rulings):
            for side in _sides(part, edge):
                flows += _reading_order(side, rulings)
    return flows + _reading_order(single, rulings)


def _find_gutter(lines: list[_Line]) -> float | None:
    """Left edge of a right-hand column: lines start there and hardly any runs over it."""
    if len(lines) < 4:
        return None
    start = min(line.x0 for line in lines)
    starts = Counter(round(line.x0) for line in lines if line.x0 > start + 4 * line.size)
    x0s, x1s = sorted(line.x0 for line in lines), sorted(line.x1 for line in lines)
    across = {edge: bisect_left(x0s, edge - 2) - bisect_right(x1s, edge - 2) for edge in starts}
    best, best_score = None, 0
    for edge in {*dict(starts.most_common(8)), *sorted(across, key=across.__getitem__)[:8]}:
        score = 0
        for band in _bands(lines, edge):
            left, right = _sides(band, edge)
            if _are_columns(left, right, edge):
                score += min(sum(len(line.text) for line in side) for side in (left, right))
        if score > best_score:
            best, best_score = edge, score
    return best


def _bands(lines: list[_Line], edge: float) -> Iterator[list[_Line]]:
    """Vertical slices of the page, cut where a line crosses the gutter."""
    band: list[_Line] = []
    for line in sorted(lines, key=lambda line: line.top):
        if line.x0 < edge - 2 and line.x1 > edge - 2:
            if band:
                yield band
            yield [line]
            band = []
        else:
            band.append(line)
    if band:
        yield band


def _parts(band: list[_Line], rulings: list[_Ruling]) -> Iterator[list[_Line]]:
    """Columns end at a ruling over their full width, such as the one below two abstracts."""
    x0, x1 = min(line.x0 for line in band) + 10, max(line.x1 for line in band) - 10
    cuts = sorted(ruling.at for ruling in rulings if ruling.start < x0 and ruling.end > x1)
    band.sort(key=lambda line: line.y)
    for _, part in groupby(band, key=lambda line: bisect_left(cuts, line.y)):
        yield list(part)


def _sides(band: list[_Line], edge: float) -> tuple[list[_Line], list[_Line]]:
    left = [line for line in band if line.x1 <= edge - 2]
    return left, [line for line in band if line.x1 > edge - 2]


def _are_columns(left: list[_Line], right: list[_Line], edge: float) -> bool:
    """Columns of running text, as opposed to the cells of table-like rows."""
    beside = min(_count_beside(left, right), _count_beside(right, left))
    if beside < 2 or any(len(_text_rows(side)) < 2 for side in (left, right)):
        return False  # pieces of a single row are no column
    gutter = (edge - max(line.x1 for line in left)) / right[0].size
    if gutter < 2 and beside < 6:
        return False  # wide word gaps of justified text
    if any(_HAS_BULLET.match(line.text) for line in right):
        return True
    if _is_running_text(left) and _is_running_text(right):
        return True
    small, large = sorted((left, right), key=len)
    near = sum(b.top - a.top < 2 * a.size for a, b in pairwise(small))
    if small is left and near < 0.3 * len(small):
        return False  # labels beside the text they belong to
    paired = sum(any(abs(a.y - b.y) < 0.1 * a.size for b in large) for a in small)
    return paired < 0.6 * len(small)


def _is_running_text(lines: list[_Line]) -> bool:
    length, right = median(len(line.text) for line in lines), max(line.x1 for line in lines)
    wrapped = sum(b.text[0].islower() and not _has_room(a, b, right) for a, b in pairwise(lines))
    return length >= 25 or (length >= 15 and wrapped >= 0.3 * len(lines))


def _has_room(line: _Line, following: _Line, right: float) -> bool:
    """Would the first word of the following line have fitted behind this one?"""
    word = following.text.split(maxsplit=1)[0]
    width = (following.x1 - following.x0) / len(following.text)
    return right - line.x1 > 1.25 * width * (len(word) + 1)


def _count_beside(lines: list[_Line], others: list[_Line]) -> int:
    """How many of the lines stand at the height of the others."""
    if not others:
        return 0
    top, bottom = min(line.top for line in others), max(line.y for line in others)
    return sum(line.y > top and line.top < bottom for line in lines)


def _text_rows(lines: list[_Line]) -> list[list[_Line]]:
    """Group the pieces that stand on one baseline."""
    rows: list[list[_Line]] = []
    for line in sorted(lines, key=lambda line: line.y):
        last = rows[-1][0] if rows else None
        if last and not (last.table or line.table) and line.y - last.y < 0.3 * last.size:
            rows[-1].append(line)
        else:
            rows.append([line])
    return rows


def _rejoin(lines: list[_Line]) -> list[_Line]:
    """Put the pieces of each text row of one column together again."""
    joined = []
    for row in _text_rows(lines):
        row.sort(key=lambda line: line.x0)
        first, start = row[0], row[0].x0
        gaps = [(b.x0 - a.x1) / a.size for a, b in pairwise(row)]
        justified = len(gaps) > 1 and max(gaps) < min(3, 1.3 * min(gaps))
        for piece in row[1:]:
            if _ANSWER.match(first.text) and _ANSWER.match(piece.text):
                joined.append(first)
                first, piece.x0 = piece, start  # A) … and B) … side by side
                continue
            gap = " "
            if first.mono and piece.mono:
                gap = _spaces(piece.x0 - first.x1, (piece.x1 - piece.x0) / len(piece.text))
            if piece.x0 - first.x1 > 2 * first.size and not justified:
                first.tab = piece.x0
            first.text += gap + piece.text
            first.x1 = max(first.x1, piece.x1)
            first.bold = first.bold and piece.bold
            first.mono = first.mono and piece.mono
        joined.append(first)
    return joined


# ----------------------------------------------------------------------------------- whole pages


@dataclass(slots=True)
class _Layout:
    """Everything the document-wide steps need to know about one page."""

    lines: list[_Line] = field(default_factory=list)
    rulings: list[_Ruling] = field(default_factory=list)  # horizontal
    width: float = 0.0
    height: float = 0.0
    scan: bool = False  # the text has to come from an image of the page
    pictures: list[tuple[float, float, float, float]] = field(default_factory=list)  # to be read


def _read_pages(pdf: pdfium.PdfDocument) -> tuple[list[_Layout], list[int]]:
    """Return the layout of every page and the numbers of the pages that cannot be read."""
    layouts, broken = [], []
    for index in range(len(pdf)):
        try:
            page = pdf[index]
            try:
                layouts.append(_read_page(page))
            finally:
                page.close()  # keeps the memory of long documents bounded
        except Exception:  # one damaged page must not lose the document
            layouts.append(_Layout())
            broken.append(index + 1)
    return layouts, broken


def _read_page(page: pdfium.PdfPage) -> _Layout:
    glyphs, turn, garbled = _read_glyphs(page)
    left, top, right, bottom = _turned(turn, *page.get_bbox())
    glyphs = [g for g in glyphs if left <= g.x0 <= right and top <= g.y <= bottom + g.style.size]
    glyphs = _join_rtl(_compose(glyphs))
    drawings = _read_drawings(page, turn)
    rulings, tables = _merge_rulings(drawings.horizontal), []
    if len(rulings) <= _MAX_RULINGS:
        # Not the merged ones: the bar of a fraction can be very close to that of a root below it.
        glyphs = _write_formulas(glyphs, drawings.horizontal)
    # Colour alone makes a table only where no rulings do: it may cover any part of the cells.
    for colour in [_Drawings()] + [drawings.shading] * bool(drawings.shading.vertical):
        rows = _merge_rulings(drawings.horizontal + colour.horizontal)
        columns = _merge_rulings(drawings.vertical + colour.vertical)
        if max(len(rows), len(columns)) <= _MAX_RULINGS:
            found, glyphs = _ruled_tables(glyphs, _find_grids(rows, columns))
            rulings, tables = rows, tables + found
    if len(rulings) > _MAX_RULINGS:
        rulings = []
    sides = _merge_rulings(drawings.vertical)
    lines = _open_tables(_lines(glyphs), rulings, sides) + tables
    _add_bullets(lines, drawings.dots)
    for line in lines:  # measure from the page corner
        line.x0, line.x1 = line.x0 - left, line.x1 - left
        line.top, line.y = line.top - top, line.y - top
        line.hang = line.hang - left if line.hang else 0.0
    rulings = [_Ruling(r.at - top, r.start - left, r.end - left) for r in rulings]
    width, height = right - left, bottom - top
    images = [
        (max(x0 - left, 0), max(y0 - top, 0), min(x1 - left, width), min(y1 - top, height))
        for x0, y0, x1, y1 in drawings.images
    ]
    share = [(x1 - x0) * (y1 - y0) / (width * height) for x0, y0, x1, y1 in images]
    empty = not glyphs and not tables
    little = len(glyphs) < 50 and not tables and sum(share) > 0.3
    scan = (little and sum(share) > 0.7) or (empty and sum(share) > 0.02)
    outlines = empty and drawings.shapes > 50  # text converted to paths
    if scan or outlines or garbled:
        return _Layout([] if garbled else lines, rulings, width, height, scan=True)
    # A picture with text over it is a background, or a scan whose text is already in the file.
    pictures = [
        image
        for image, part in zip(images, share, strict=True)
        if part > (0.02 if little else 0.3)
        and sum(len(line.text) for line in lines if _is_drawn_on(line, image)) < 50
    ]
    return _Layout(lines, rulings, width, height, pictures=pictures)


def _is_drawn_on(line: _Line, image: tuple[float, float, float, float]) -> bool:
    x0, y0, x1, y1 = image
    return x0 < (line.x0 + line.x1) / 2 < x1 and y0 < (line.top + line.y) / 2 < y1


# ------------------------------------------------------------------------- the normal in a document


@dataclass(slots=True)
class _Profile:
    """What is normal in this document."""

    size: float = 10.0  # font size of the running text
    pitch: float = 1.2  # baseline distance in font sizes
    mono: bool = False  # the running text itself is monospaced
    slides: bool = False
    words: set[str] = field(default_factory=set)


def _profile(layouts: list[_Layout], least_pitch: float) -> _Profile:
    sizes: Counter[float] = Counter()
    mono = 0
    distances = []
    words: set[str] = set()
    for layout in layouts:
        lines = [line for line in layout.lines if not line.table]
        hyphen = ""
        for line in lines:
            sizes[line.size] += len(line.text)
            mono += len(line.text) * line.mono
            # Halves of hyphenated words are no words.
            whole = re.sub(r"^\w+" if hyphen else r"\w+-$", "", re.sub(r"\w+-$", "", line.text))
            words.update(re.findall(r"[^\W\d_]+(?:-[^\W\d_]+)*", fold(whole)))
            hyphen = line.text[-1:] == "-"
        distances += _distances(lines)
    landscape = sum(layout.width > 1.1 * layout.height for layout in layouts)
    return _Profile(
        size=sizes.most_common(1)[0][0] if sizes else 10.0,
        pitch=max(least_pitch, median(distances)) if distances else 1.2,
        mono=mono > 0.5 * sizes.total(),
        slides=landscape > 0.5 * len(layouts) and sizes.total() < 1500 * len(layouts),
        words=words,
    )


def _distances(lines: list[_Line]) -> list[float]:
    """Baseline distances within paragraphs in font sizes: after lines that are full."""
    right = max((line.x1 for line in lines), default=0.0)
    distances = [
        (b.y - a.y) / a.size
        for a, b in pairwise(lines)
        if a.size == b.size and abs(a.x0 - b.x0) < a.size and not _has_room(a, b, right)
    ]
    return [distance for distance in distances if 0.8 < distance < 3]


# -------------------------------------------------------------------- running headers and footers

# Date and address of a file that browsers print on every page
_STAMP = re.compile(r"file://\S+|\d{1,2}[./]\d{1,2}[./]\d{2,4},? \d{1,2}:\d{2}(?: [AP]M)?")
_PAGE_NUMBER = re.compile(
    r"[-–—|\[]?\s*(?:sayfa|page|slayt|slide|s\.|p\.)?\s*(\d{1,4}|#)\s*"
    r"(?:(?:/|\||of|-)\s*[\d#]{1,4})?\s*[-–—|\]]?",
    re.I,
)
_LONE_NUMBER = re.compile(r"\W*(\d+|[ivxlc]+)\W*")


def _drop_margins(layouts: list[_Layout], body_size: float) -> None:
    """Remove running headers, footers and page numbers.

    A place (height and font size) at the edge of the page is a running one if most texts in it
    come back at the same height on nearby pages. Digits may differ, but not in large or bold type:
    "Hafta 1" and "Hafta 2" are headings.
    """
    margins = []
    for page, layout in enumerate(layouts):
        for line in _margin_lines(layout):
            text = fold(line.text)
            number = _LONE_NUMBER.fullmatch(text)
            if line.size < 1.15 * body_size and (number or not line.bold):
                text = "#" if number else re.sub(r"\d+", "#", text)
            elif number and line.size < 1.5 * body_size:  # larger is the number of a chapter
                text = f"#{_value(number[1]) - page}"  # stays the same if it counts the pages
            margins.append((page, line, text))
    heights = {(text, page): line.y for page, line, text in margins}
    pages_with = Counter(text for text, _ in heights)
    places: dict[tuple[int, float], list[bool]] = defaultdict(list)
    needed = 2 if len(layouts) > 3 else 1
    for page, line, text in margins:
        nearby = sum(
            abs(heights.get((text, other), math.inf) - line.y) < 3
            for other in range(page - 4, page + 5)
            if other != page
        )
        # Slides in a row often have the same title, that is no running header.
        small = line.size < 1.15 * body_size or text.startswith("#")
        often = small or pages_with[text] > 0.6 * len(layouts)
        places[round(line.y / 3), line.size].append(nearby >= needed and often)
    for page, line, text in margins:
        repeated = places[round(line.y / 3), line.size]
        own = page == 0 and pages_with[text] == 1  # such as how to cite the article
        if sum(repeated) >= 0.5 * len(repeated) and not own:
            line.text = ""
    for page, layout in enumerate(layouts, 1):
        lines = [line for line in _margin_lines(layout) if line.size < 1.15 * body_size]
        rows = [line.y for line in lines if _is_page_mark(line.text, page)]
        for line in lines:
            beside = any(abs(line.y - y) < 1 for y in rows) and line.size < 0.95 * body_size
            if beside or _is_page_mark(line.text, page):
                line.text = ""
        layout.lines = [line for line in layout.lines if line.text]


def _value(number: str) -> int:
    """Of an Arabic or a Roman numeral in lower case."""
    if number.isdigit():
        return int(number)
    values = [{"i": 1, "v": 5, "x": 10, "l": 50, "c": 100}[letter] for letter in number]
    return sum(-a if a < b else a for a, b in zip(values, [*values[1:], 0], strict=True))


def _is_page_mark(text: str, page: int) -> bool:
    """Is it the number of this page or something that a browser has printed there?"""
    number = _PAGE_NUMBER.fullmatch(text)
    return bool(_STAMP.match(text)) or (number is not None and number[1] == str(page))


def _margin_lines(layout: _Layout) -> list[_Line]:
    """Up to three rows at the top and at the bottom of a page."""
    rows = [
        row
        for row in _text_rows(layout.lines)
        if not row[0].table or row[0].y - row[0].top < 0.1 * layout.height
    ]
    outer = []
    for place, edge in enumerate((0.175, 0.15, 0.15)):  # the outermost row may stand farther in
        first, last = rows[place : place + 1], rows[::-1][place : place + 1]
        outer += [row for row in first if row[0].y < edge * layout.height]
        outer += [row for row in last if row[0].y > (1 - edge) * layout.height]
    return [
        line
        for row in outer
        if len(row) < 4  # not the cells of a table
        for line in row
        if re.search(r"[^\W\d]{2}", line.text)
        or _PAGE_NUMBER.fullmatch(line.text)
        or re.fullmatch(r"[ivxlc]+", line.text)
    ]


# --------------------------------------------------------------------------------------- headings

_NUMBERED = re.compile(r"(\d{1,2}(?:\.\d{1,2})*)[.)]?\s+\S")
_LEADER = re.compile(r"\s*(?:(?:[.·…]\s*){4,}|\ufffd[\ufffd\s]*)")  # dots of a table of contents
_ENTRY = re.compile(_LEADER.pattern + r"[\w.-]{0,8}$")


def _mark_headings(pages: list[list[list[_Line]]], profile: _Profile) -> None:
    """Set ``level`` of all heading lines, in the same way for the whole document."""
    groups = [
        [group for flow in flows for group in _heading_groups(flow, profile)] for flows in pages
    ]
    if profile.slides:
        for page in groups:
            title = max(page, key=lambda group: group[0].size, default=None)
            for group in page:
                _set_level(group, 1 if group is title else 2)
        return
    headings = [group for page in groups for group in page]
    headings = _without_text_styles(headings, pages, profile)
    ranks = _ranks(headings)
    counts = Counter(ranks)
    # A rare style, such as that of the author on the cover, gets no level of its own.
    title = min(ranks[:5], default=None)
    needed = max(2, 0.01 * len(ranks))
    levels = sorted(rank for rank in counts if counts[rank] >= needed or rank == title)
    for group, rank in zip(headings, ranks, strict=True):
        _set_level(group, min(4, 1 + bisect_left(levels, rank)))


def _set_level(group: list[_Line], level: int) -> None:
    for line in group:
        line.level = level


def _heading_groups(flow: list[_Line], profile: _Profile) -> Iterator[list[_Line]]:
    """Runs of one to a few lines that stand out by size, weight or capitals."""
    start = 0
    for end in range(1, len(flow) + 1):
        if end < len(flow) and _same_heading(flow[end - 1], flow[end], profile.pitch):
            continue
        before = flow[start - 1] if start else None
        after = flow[end] if end < len(flow) else None
        if _is_heading(flow[start:end], before, after, profile):
            yield flow[start:end]
        start = end


def _same_heading(line: _Line, following: _Line, pitch: float) -> bool:
    centre = line.x0 + line.x1 - following.x0 - following.x1
    aligned = abs(line.x0 - following.x0) < 2 or abs(centre) < 4
    return (
        not (line.table or following.table)
        and abs(line.size - following.size) < 0.03 * line.size
        and (line.bold, line.mono) == (following.bold, following.mono)
        and 0 < following.y - line.y < (max(1.5, 1.05 * pitch) if aligned else 1.5) * line.size
        and not _ITEM.match(following.text)
        and not _NUMBERED.match(following.text)
    )


def _complete_headings(flows: list[list[_Line]], profile: _Profile) -> None:
    """Take back the short last line of a wide heading, which looks like a part of a column."""
    for above, below in pairwise(flows):
        while (
            len(below) > 1
            and below[0].size >= 1.07 * profile.size
            and _same_heading(above[-1], below[0], profile.pitch)
        ):
            above.append(below.pop(0))


def _is_heading(
    group: list[_Line], before: _Line | None, after: _Line | None, profile: _Profile
) -> bool:
    first, text = group[0], " ".join(line.text for line in group)
    if (
        first.table
        or (first.mono and not profile.mono)
        or len(group) > 4
        or len(text) > 200
        or any(line.tab for line in group)
        or _ENTRY.search(text)
        or not re.search(r"[^\W\d_]{2}", text)
    ):
        return False
    reach = 2 * profile.pitch * first.size
    if item := _ITEM.match(text):
        beside = [line for line in (before, after) if line and abs(line.y - first.y) < reach]
        if not item["number"] or any(
            _ITEM.match(line.text) and line.size == first.size for line in beside
        ):
            return False
    if before and _ends_sentence_of(before, first):
        return False
    if profile.slides and len(text) > 80 and text[-1] == ".":
        return False
    if first.size >= 1.07 * profile.size:
        return True
    capitals = text.isupper() and re.search(r"[^\W\d_]{4}", text) and "=" not in text
    if not (first.bold or capitals) or first.size < 0.95 * profile.size or profile.slides:
        return False
    # At the size of the running text a heading must also stand alone.
    reach = 1.2 * profile.pitch * first.size
    return (
        ((first.bold and capitals) or (len(group) < 3 and len(text) < 120))
        and text[-1] not in ".,;:"
        and not (after and after.text[:1].islower() and after.y - group[-1].y < reach)
        and not (before and before.text[-1:].isalnum() and 0 < first.y - before.y < reach)
    )


def _ends_sentence_of(before: _Line, line: _Line) -> bool:
    """Does the line go on with a sentence? On slides the rest may be bold or farther away."""
    return (
        abs(before.size - line.size) < 0.03 * line.size
        and line.text[0].islower()
        and not _ENDS_SENTENCE.search(before.text)
        and 0 < line.y - before.y < 2.5 * line.size
    )


def _without_text_styles(
    headings: list[list[_Line]], pages: list[list[list[_Line]]], profile: _Profile
) -> list[list[_Line]]:
    """Drop styles that are only a bit larger and mostly used for running text."""
    total: Counter[float] = Counter()
    for line in (line for flows in pages for flow in flows for line in flow if not line.bold):
        total[line.size] += len(line.text)
    as_heading: Counter[float] = Counter()
    for line in (line for group in headings for line in group if not line.bold):
        as_heading[line.size] += len(line.text)
    return [
        group
        for group in headings
        if group[0].bold
        or group[0].size < 1.07 * profile.size
        or as_heading[group[0].size] > 0.5 * total[group[0].size]
    ]


def _ranks(headings: list[list[_Line]]) -> list[tuple[float, bool, int]]:
    """Sort keys of headings: larger first, then bold, then by the depth of the numbering."""
    merged: dict[float, float] = {}  # sizes that differ by less than 6 % are the same
    for size in sorted({group[0].size for group in headings}, reverse=True):
        near = next((other for other in merged.values() if size > 0.94 * other), size)
        merged[size] = near
    styles = [(-merged[group[0].size], not group[0].bold) for group in headings]
    depths = []
    for group in headings:
        number = _NUMBERED.match(group[0].text)
        depths.append(number[1].count(".") + 1 if number else 0)
    lowest: dict[tuple[float, bool], int] = {}
    for style, depth in zip(styles, depths, strict=True):
        if depth:
            lowest[style] = min(depth, lowest.get(style, depth))
    return [
        (*style, max(0, depth - lowest.get(style, depth)))
        for style, depth in zip(styles, depths, strict=True)
    ]


# --------------------------------------------------------------------------------- lines -> blocks


@dataclass(slots=True)
class _Block:
    kind: str  # "heading", "text", "item", "code" or "table"
    text: str
    size: float = 0.0
    x0: float = 0.0  # from the left edge of the column
    marker: str = ""  # of a list item: "-" or "3."
    level: int = 0  # of a heading


_ITEM = re.compile(  # in worksheets often without a space: "10.What is …"
    rf"(?:(?P<bullet>[{_BULLET}])\s*|(?P<dash>[*–—−-])\s+"
    r"|(?P<number>\d{1,3})(?:[.)]\s+|\.(?=[^\W\d_a-zçğıöşü]{1,2}[’'\s\w]|__))"
    r"|(?P<label>\(?(?:\d{1,2}|[a-zçğışöüA-Z]|[ivx]{1,4})\))\s+)(?=\S)"
)
_LABEL = re.compile(r"(?:\(?([^\W_]{1,4})[.)]|([*–—−-]))\s+\S")
_SERIES = [
    "abcdefghijklmnopqrstuvwxyz",
    "abcçdefgğhıijklmnoöprsştuüvyz",
    "i ii iii iv v vi vii viii ix x".split(),
    [str(number) for number in range(1, 100)],
]
_NEIGHBOURS = {pair for series in _SERIES for pair in pairwise(series)}
_NEIGHBOURS |= {(a.upper(), b.upper()) for a, b in _NEIGHBOURS} | {(dash,) * 2 for dash in "*–—−-"}
_ENDS_SENTENCE = re.compile(r"[.!?:;…][\"'”’)\]]*$")
_BROKEN_WORD = re.compile(r"\w-$")
_CODE = re.compile(r"[{}();=<>\[\]$#\\|/_]")


def _structure(layouts: list[_Layout], least_pitch: float = 1.0) -> list[list[_Block]]:
    """Return the blocks of each page in reading order."""
    profile = _profile(layouts, least_pitch)
    _drop_margins(layouts, profile.size)
    pages = [_reading_order(layout.lines, layout.rulings) for layout in layouts]
    for flows in pages:
        _complete_headings(flows, profile)
    _mark_headings(pages, profile)
    result: list[list[_Block]] = []
    for flows in pages:
        blocks: list[_Block] = []
        for flow in flows:
            following = _blocks(flow, profile)
            if blocks and _goes_on(blocks[-1], following[0]):  # in the next column
                text = _join_lines(blocks[-1].text, following.pop(0).text, profile.words)
                blocks[-1].text = text
            blocks += following
        if result and result[-1] and blocks:
            _complete_word(result[-1][-1], blocks, profile.words)
        result.append(blocks)
    return result


def _complete_word(last: _Block, following: list[_Block], words: set[str]) -> None:
    """Put a word that is broken at the end of a page on that page."""
    if _BROKEN_WORD.search(last.text) and _goes_on(last, following[0]):
        rest, _, following[0].text = following[0].text.partition(" ")
        last.text = _join_lines(last.text, rest, words)
        if not following[0].text:
            del following[0]


def _goes_on(block: _Block, following: _Block) -> bool:
    return (
        block.kind in ("text", "item")
        and following.kind == "text"
        and abs(block.size - following.size) < 0.08 * block.size
        and not _ENDS_SENTENCE.search(block.text)
        and (following.text[0].islower() or _BROKEN_WORD.search(block.text) is not None)
    )


def _blocks(flow: list[_Line], profile: _Profile) -> list[_Block]:
    blocks: list[_Block] = []
    pitch, distances = profile.pitch, _distances(flow)
    if len(distances) > 2:
        pitch = min(median(distances), 1.35 * profile.pitch)
    left = min(line.x0 for line in flow)
    first = previous = None  # first line of the current block, previous line
    for index, line in enumerate(flow):
        block = blocks[-1] if blocks else None
        x0 = line.x0 - left
        if line.table:
            blocks.append(_Block("table", line.text))
        elif line.level:
            if block and block.kind == "heading" and _same_heading(previous, line, profile.pitch):
                block.text = _join_lines(block.text, line.text, profile.words)
            else:
                blocks.append(_Block("heading", line.text, line.size, x0, level=line.level))
        elif line.mono and not profile.mono:
            if block and block.kind == "code" and line.y - previous.y < 4 * line.size:
                _extend_code(block, previous, line, x0, pitch)
            else:
                blocks.append(_Block("code", line.text, line.size, x0))
        elif _ENTRY.search(line.text):
            entry = _LEADER.sub(" … ", line.text)
            if entry.startswith(" …") and block and block.kind in ("text", "item"):
                block.kind, block.marker, block.text = "item", "-", block.text + entry
            else:
                blocks.append(_Block("item", entry, line.size, x0, "-"))
        else:
            goes_on = (
                block is not None
                and block.kind in ("text", "item")
                and _continues(flow, index, first, block, pitch)
            )
            item = _split_item(line.text) or _split_step(line, blocks)
            in_series = _is_in_series(flow, index)
            if in_series and not item:
                item = "-", line.text  # "b." stays in the text
            if item and (not goes_on or in_series or _is_next_item(line, item[0], block)):
                blocks.append(_Block("item", item[1], line.size, x0, item[0]))
                first = line
            elif goes_on:
                block.text = _join_lines(block.text, line.text, profile.words)
            else:
                blocks.append(_Block("text", line.text, line.size, x0))
                first = line
        previous = line
    return blocks


def _split_item(text: str) -> tuple[str, str] | None:
    """Split a list item into its Markdown marker and its text."""
    item = _ITEM.match(text)
    if not item:
        return None
    if item["label"]:
        return "-", text  # a) and (ii) stay in the text
    return f"{item['number']}." if item["number"] else "-", text[item.end() :]


def _split_step(line: _Line, blocks: list[_Block]) -> tuple[str, str] | None:
    """The same for steps like "3 Click on …" that are numbered without a full stop."""
    step = re.match(r"(\d{1,2})\s+(?=[^\W\d])", line.text)
    if not step or not line.hang:
        return None
    number = int(step[1])
    earlier = next((b.marker for b in reversed(blocks) if b.marker[:1].isdigit()), None)
    if number == 1 or (number and earlier in (None, f"{number - 1}.")):
        return f"{number}.", line.text[step.end() :]
    return None


def _label(text: str) -> str:
    """The "b" of "b) …", the "3" of "3. …" or the dash of "– …"."""
    label = _LABEL.match(text)
    return (label[1] or label[2]) if label else ""


def _is_in_series(flow: list[_Line], index: int) -> bool:
    """Does the label before or after that of this line ("a." for "b.") start a line nearby?"""
    line = flow[index]
    label = _label(line.text)
    return bool(label) and any(
        {(label, near), (near, label)} & _NEIGHBOURS
        for near in (
            _label(other.text)
            for other in flow[max(0, index - 8) : index + 9]
            if other is not line and abs(other.x0 - line.x0) < 5
        )
    )


def _is_next_item(line: _Line, marker: str, block: _Block) -> bool:
    """Is this the item after the current one, rather than a line that only starts like one?"""
    if marker != "-":
        return block.marker == f"{int(marker[:-1]) - 1}."
    return line.text[0] in _BULLET or (block.kind == "item" and block.marker == "-")


def _extend_code(block: _Block, previous: _Line, line: _Line, x0: float, pitch: float) -> None:
    width = max(1.0, (line.x1 - line.x0) / len(line.text))
    if x0 < block.x0 - width / 2:  # further left than all lines so far
        shift = " " * round((block.x0 - x0) / width)
        block.text = "\n".join(shift + old if old else old for old in block.text.split("\n"))
        block.x0 = x0
    blank = "\n" if line.y - previous.y > 1.6 * pitch * line.size else ""
    indent = " " * round((x0 - block.x0) / width)
    block.text += f"\n{blank}{indent}{line.text}"


def _continues(flow: list[_Line], index: int, first: _Line, block: _Block, pitch: float) -> bool:
    """Does this line go on with the paragraph of the previous line?"""
    previous, line = flow[index - 1], flow[index]
    size = line.size
    lower = line.text[0].islower() or _BROKEN_WORD.search(previous.text)
    ended = _ENDS_SENTENCE.search(previous.text)
    shift = (line.x0 - previous.x0) / size
    within = lower and not ended  # in the middle of a sentence
    below_item = previous is first and block.kind == "item" and 0 < shift < 4
    reach = 1.5 if within and (abs(shift) < 0.5 or below_item) else 1.18
    if (
        abs(size - previous.size) > 0.08 * size
        or not 0 < line.y - previous.y <= reach * pitch * size
        or line.tab
        or (previous.tab and abs(line.x0 - previous.tab) > 0.5 * size)
        or _ENTRY.search(previous.text)
        or (line.bold != previous.bold and not lower and not _fills_item(flow, index, first))
    ):
        return False
    if (column := first.hang or first.tab) and abs(line.x0 - column) < 0.3 * size and not ended:
        return True
    left, right = min(other.x0 for other in flow), max(other.x1 for other in flow)
    near = [other for other in flow[max(0, index - 5) : index + 5] if other.size == previous.size]
    margin = max(other.x1 for other in near)
    room = _has_room(previous, line, margin) and (
        ended or margin - previous.x1 > 0.12 * (right - left)
    )
    if previous is first:
        if shift > 0.5 and room and block.kind == "text":
            return False  # indented, and the line before was not full
        if shift < -4 and not lower:
            return False  # centred lines
    elif abs(shift) > 0.6:
        return False
    return within or (not room and previous.x1 > left + 0.55 * (right - left))


def _fills_item(flow: list[_Line], index: int, first: _Line) -> bool:
    """Is this the text of a list item whose bold beginning fills the line before?"""
    previous, line = flow[index - 1], flow[index]
    right = max(other.x1 for other in flow)
    return abs(line.x0 - first.hang) < 0.3 * line.size and right - previous.x1 < line.size


_CUT_ADDRESS = re.compile(r"(?:https?://|www\.)\S*[/_?&=]$")


def _join_lines(text: str, following: str, words: set[str]) -> str:
    """Join two lines of a paragraph and undo hyphenation."""
    if _CUT_ADDRESS.search(text):
        return text + following
    head = re.search(r"(\w+)-$", text)
    tail = re.match(r"\w+", following)
    if not head or not tail:
        return f"{text} {following}"
    joined, hyphenated = fold(head[1] + tail[0]), fold(f"{head[1]}-{tail[0]}")
    if joined in words:
        return text[:-1] + following
    compound = min(len(head[1]), len(tail[0])) > 3 and {fold(head[1]), fold(tail[0])} <= words
    if compound or hyphenated in words or len(head[1]) == 1 or not following[0].islower():
        return text + following  # self-evident, e-posta, Yılmaz-Kaya
    return text[:-1] + following


# ------------------------------------------------------------------------------ blocks -> Markdown

# Characters that Markdown would take for emphasis, code or HTML tags
_SPECIAL = re.compile(r"`|\*(?=\S)|(?<=\S)\*|<(?=[a-zA-Z/!])|&(?=#?\w+;)")
_BACKSLASH = r"\\\g<0>"
_SPECIAL_START = re.compile(r"([#>+-]|\d{1,9}(?=[.)]))(?=[.)#]*\s)")


def _markdown(blocks: list[_Block]) -> str:
    parts: list[str] = []
    indents: list[float] = []  # x positions of the open list levels
    for block in blocks:
        separator = "\n\n"
        if block.kind == "item":
            if indents:
                separator = "\n"
            while indents and block.x0 < indents[-1] - 0.5 * block.size:
                indents.pop()
            if not indents or block.x0 > indents[-1] + 0.5 * block.size:
                indents.append(block.x0)
            text = f"{'    ' * (len(indents) - 1)}{block.marker} {_escape(block.text)}"
        else:
            indents = []
            text = _block_markdown(block)
        parts += [separator, text]
    return "".join(parts[1:])


def _block_markdown(block: _Block) -> str:
    if block.kind == "table":
        return block.text
    if block.kind == "heading":
        return f"{'#' * block.level} {_SPECIAL.sub(_BACKSLASH, block.text)}"
    if block.kind == "code" and ("\n" in block.text or _CODE.search(block.text)):
        return f"```\n{block.text}\n```"
    return _escape(block.text)


def _escape(text: str) -> str:
    text = _SPECIAL.sub(_BACKSLASH, " ".join(text.split()))
    if start := _SPECIAL_START.match(text):
        cut = start.end() if start[1][0].isdigit() else 0
        text = f"{text[:cut]}\\{text[cut:]}"
    return text


# ------------------------------------------------------------------------------------ scanned pages


def _recognize(pdf: pdfium.PdfDocument, numbers: list[int]) -> tuple[dict[int, list[TextBox]], str]:
    """Read pictures of pages. Return the text by page number and the reason for gaps."""
    found: dict[int, list[TextBox]] = {}
    reason = NOT_INSTALLED
    with tempfile.TemporaryDirectory() as folder:
        picture = os.path.join(folder, "page.png")
        for read in readers():
            for number in (number for number in numbers if number not in found):
                try:
                    _render(pdf[number - 1], picture)
                    found[number] = read(picture)
                except (pdfium.PdfiumError, OSError):
                    reason = "Sayfanın görüntüsü oluşturulamadı."
                except OcrError as error:
                    reason = str(error)
                    if not found:
                        break  # it does not work here, and every try can take half a minute
    return dict(sorted(found.items())), reason


def _render(page: pdfium.PdfPage, picture: str) -> None:
    """Draw the page at 300 dpi, less if it is larger than A3."""
    scale = min(300 / 72, 5000 / max(page.get_size()))
    page.render(scale=scale, grayscale=True).to_pil().save(picture)
    page.close()


def _structure_all(layouts: list[_Layout], boxes: dict[int, list[TextBox]]) -> list[list[_Block]]:
    """Return the blocks of each page. What is normal in scanned pages is so only for them."""
    heights = [
        (box.bottom - box.top) * layouts[number - 1].height
        for number, found in boxes.items()
        for box in found
    ]
    scanned, labels = [_Layout() for _ in layouts], [[] for _ in layouts]
    for number, found in boxes.items():
        layout = layouts[number - 1]
        lines = _scanned_lines(found, layout, median(heights))
        if layout.scan or median(len(line.text) for line in lines) > 30:
            scanned[number - 1] = _Layout(lines, width=layout.width, height=layout.height)
        else:
            labels[number - 1] = _rows_of_labels(lines)
    texts = [
        _Layout() if layout.scan and number in boxes else layout
        for number, layout in enumerate(layouts, 1)
    ]
    recognized = _structure(scanned, least_pitch=1.2)  # formulas and handwriting stand closer
    for layout, blocks in zip(layouts, recognized, strict=True):
        for block in blocks:
            if block.kind == "heading" and not layout.scan:
                block.kind = "text"  # says nothing about the structure of the document
    return [a + b + c for a, b, c in zip(_structure(texts), recognized, labels, strict=True)]


def _is_in_picture(box: TextBox, layout: _Layout) -> bool:
    """Is the text in a picture, and not beside it or drawn over it?"""
    x0, x1 = box.x0 * layout.width, box.x1 * layout.width
    y = (box.top + box.bottom) / 2 * layout.height
    if not any(a < (x0 + x1) / 2 < b and top < y < end for a, top, b, end in layout.pictures):
        return False
    beside = [line for line in layout.lines if line.top < y < line.y + 0.25 * line.size]
    covered = sum(max(0, min(x1, line.x1) - max(x0, line.x0)) for line in beside)
    return covered < 0.3 * (x1 - x0)


def _rows_of_labels(lines: list[_Line]) -> list[_Block]:
    """Texts of a pictured table or diagram. The cells of a row have to stay together."""
    rows: list[list[_Line]] = []
    for line in sorted(lines, key=lambda line: line.y):
        if rows and line.y - rows[-1][0].y < 0.5 * line.size:
            rows[-1].append(line)
        else:
            rows.append([line])
    texts = [[line.text for line in sorted(row, key=lambda line: line.x0)] for row in rows]
    return [_Block("item", " | ".join(row), marker="-") for row in texts]


def _scanned_lines(boxes: list[TextBox], layout: _Layout, height: float) -> list[_Line]:
    """All lines get the same size. Their real heights depend on letters like "ğ" too much."""
    size = 0.8 * height
    lines = []
    for box in boxes:
        y = (box.top + box.bottom) / 2 * layout.height + 0.35 * size
        x0, x1 = box.x0 * layout.width, box.x1 * layout.width
        lines.append(_Line(" ".join(box.text.split()), x0, x1, y - 0.8 * size, y, size))
    return lines


# -------------------------------------------------------------------------------------------- title

_NO_TITLE = re.compile(
    # What programs write into the metadata when nobody chose a title
    r"microsoft (word|powerpoint)|\.(docx?|pptx?|pdf|tex|dvi|odt|odp|indd|html?|rtf)\b"
    r"|https?:|www\.|^(untitled|adsiz|basliksiz|belge|document|presentation|sunu|slayt|slide"
    r"|powerpoint( presentation| sunusu)?)[ \d]*$"
    # parts of a document
    r"|^(\d+[.)]? ?)?(icindekiler|contents|table of contents|onsoz|preface|oz|ozet|abstract|giris"
    r"|introduction|(kabul ve )?onay( sayfasi)?)$"
)
_AROUND_TITLE = re.compile(  # of a thesis or an article
    r"^t\. ?c\.|(universitesi|enstitusu|fakultesi|dali|bolumu|programi|university|institute"
    r"|faculty|programme?|dergisi|journal)$|^journal of\b|\b(prof|doc|dr|yrd|ars|ogr)\."
    r"|^\(?(doktora|yuksek lisans|master'?s?|phd|doctoral) (tezi|thesis)|\b\d{4}[,;] \d+ ?\(\d+\)"
)
_PUBLICATION = re.compile(
    r"\b((doktora|lisans|uzmanlik|bitirme) tezi|(master'?s?|phd|doctoral) thesis|dissertation"
    r"|dergisi|journal|issn|doi)\b"
)


def _title(metadata: str, pages: list[Page], path: Path) -> str:
    """Title from the metadata if it fits the document, else the main heading or the file name."""
    title = unicodedata.normalize("NFC", " ".join(metadata.split()))
    if _is_latin5(title):
        title = title.translate(_LATIN5)
    written = [page for page in pages[:5] if page.markdown]
    text = fold("\n".join([path.stem, *(page.markdown for page in written[:3])]))
    words = re.findall(r"\w{3,}", fold(title))
    if words and _can_be_title(title, text):
        known = sum(word in text for word in words)
        if known >= 0.5 * len(words) or not written:
            return title
    headings = [_possible_titles(page.markdown) for page in written]
    for page, found in zip(written[:2], headings, strict=False):
        if not _PUBLICATION.search(fold(page.markdown)):
            if page.ocr:
                continue  # perhaps only the logo of the university
            break
        # Names, places and the journal are in large type too, but shorter. The translation of the
        # title is not, but it comes second.
        longest = max((len(heading) for _, heading in found), default=0)
        for _, heading in found:
            if len(heading) > 0.6 * longest and len(re.findall(r"\w{2,}", heading)) > 3:
                return heading
    # The name of a school often stands over the title, in the same type.
    by_rank = [
        sorted(found, key=lambda found: (found[0], _is_around(found[1]))) for found in headings
    ]
    first = min(chain.from_iterable(by_rank), key=lambda found: found[0], default=None)
    return first[1] if first else unicodedata.normalize("NFC", path.stem)


def _possible_titles(page: str) -> list[tuple[int, str]]:
    """Level and text of the headings of a page, without footnote signs."""
    return [
        (len(marks), re.sub(r"\\([^\w\s])", r"\1", heading).rstrip(" *†‡¹²³"))
        for marks, heading in re.findall(r"^(#+) (.+)$", page, re.M)
        if _can_be_title(heading, fold(page))
    ]


def _can_be_title(text: str, page: str) -> bool:
    return not _NO_TITLE.search(fold(text)) and not (_PUBLICATION.search(page) and _is_around(text))


def _is_around(text: str) -> bool:
    return bool(_AROUND_TITLE.search(fold(text)))

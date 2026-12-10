"""Turns a Markdown note into clean Markdown that still knows its original line numbers.

Every cleaning step keeps the number of lines: whatever is removed leaves its line breaks behind.
So the position of a line is its original line number, until the last step drops surplus blank
lines together with their numbers.
"""

from __future__ import annotations

import codecs
import html
import re
import unicodedata
from itertools import pairwise
from pathlib import Path

from notdizin.models import Document, NotdizinError, Page
from notdizin.text import fold, tr_lower

# --- Blocks (also used by chunking.py) --------------------------------------------------------

_LEAD = r"[ \t>]*(?:(?:[-*+]|\d{1,3}[.)])[ \t]+)?"  # indentation, quote marks, list marker
# An unclosed fence runs to the end of the text, as in every Markdown viewer.
_FENCE = (
    rf"^{_LEAD}(?P<fence>`{{3,}}(?!.*`)|~{{3,}}).*$(?s:.*?)"
    r"(?:^[ \t>]*(?P=fence)[`~]*[ \t]*$|\Z)"
)
# Before a blank line "$$" is the end of a formula that began in the middle of a line.
_MATH_SIGN = r"\$\$(?![ \t]*(?:\n[ \t]*\n|\n?\Z))"
# A stray "$$" must not swallow the next section, so there are no headings inside.
_MATH = (
    rf"^{_LEAD}{_MATH_SIGN}(?s:(?!\$\$|^[#]{{1,6}}[ ]).)+\$\$"
    r"(?:[ \t.,;]|\([^()\n]{1,12}\))*$"  # equation number
)
_TABLE_HEAD = r"[^|\n]*\|.*\n(?=.*\|)(?=.*-)[ \t>|:-]+$"
_TABLE = rf"^{_TABLE_HEAD}(?:\n.*\|.*$)*"
_NEXT_BLOCK = (
    rf"{_LEAD}(?:`{{3,}}(?!.*`)|~{{3,}}|{_MATH_SIGN})|[ ]{{0,3}}[#]{{1,6}}[ \t]+\S|{_TABLE_HEAD}"
)

# Walks over Markdown block by block; only blank lines are left out.
#   solid          fenced code, display math or a table: kept verbatim, never cut
#   level, title   a heading: its "#" signs and its text
#   text           anything else up to a blank line or the next block: paragraph, list, quote
BLOCK = re.compile(
    rf"(?P<solid>{_FENCE}|{_MATH}|{_TABLE})"
    r"|^[ ]{0,3}(?P<level>[#]{1,6})[ \t]+(?P<title>\S.*?)(?<![ \t])(?:[ \t]+[#]+)?[ \t]*$"
    rf"|(?P<text>^.*\S.*$(?:\n(?!{_NEXT_BLOCK}).*\S.*$)*)",
    re.M,
)
LIST_ITEM = re.compile(r"^(?P<indent>[ \t>]*)(?:[-*+•]|\d{1,3}[.)])[ \t]+\S", re.M)
_INDENTED_CODE = re.compile(r"(?:(?: {4}|\t).*(?:\n|\Z))+")
_INDENTATION = re.compile(r"^[ \t]+", re.M)
_SETEXT = re.compile(
    r"(?P<before>\A\n*|(?<=[=-]\n))[ ]{0,3}(?![>|]|(?:[-*+]|\d+[.)])[ \t])"
    r"(?=.*\w)(?P<title>\S.{0,150}?)[ \t]*\n[ ]{0,3}(?P<line>={2,}|-{2,})[ \t]*$",
    re.M,
)

# --- Inline elements --------------------------------------------------------------------------

_CODE_SPAN = r"(?<!`)(?P<ticks>`+)(?!`)(?s:(?!\n[ \t]*\n).)+?(?<!`)(?P=ticks)(?!`)"
_INVISIBLE = re.compile(
    rf"(?P<keep>{_FENCE}|{_CODE_SPAN})"
    r"|(?<![ \t])[ \t]*(?:<!--(?s:.*?)-->|<(?P<name>style|script)\b[^>]*>(?s:.*?)</(?P=name)\s*>)",
    re.M | re.I,
)

# Tags that sit inside words (H<sub>2</sub>O) and tags that separate words (a<br>b).
_INNER = (
    "a abbr b big cite code del dfn em font i ins kbd mark s samp small span strong sub sup tt u "
    "var wbr"
).split()
_OUTER = (
    "article aside audio br caption center col colgroup dd details div dl dt figcaption figure "
    "footer h[1-6] header hr iframe img li main nav ol p picture section source summary table "
    "tbody td tfoot th thead tr ul video"
).split()
# Attributes need a "=", otherwise "a<b ve c>d" would lose text.
_VALUE = r"""(?:"[^"]*"|'[^']*'|[^\s"'<>]+)"""
_ATTRIBUTES = rf"(?:\s+[\w:.-]+\s*=\s*{_VALUE}|\s+(?:open|controls|allowfullscreen))*"
_TAG = rf"</?(?:{'|'.join(_INNER + _OUTER)}){_ATTRIBUTES}\s*/?>"
_TAG_LINE = re.compile(rf"^[ \t]*{_TAG}", re.M | re.I)
_INNER_TAGS = re.compile(rf"(?:</?(?:{'|'.join(_INNER)})\b[^>]*>)+", re.I)

# LaTeX in \(…\), \[…\] or \begin{…}…\end{…}. Words may be in escaped brackets too: \[1\].
_SIGN = r"\\[^()\[\]]"
_FORMULA = rf"(?=[^\\^_=]*(?:[\^_=]|{_SIGN}))(?:[^\\]|{_SIGN})+"
_LATEX = (
    rf"\\\({_FORMULA}\\\) | \\\[{_FORMULA}\\\]"
    r"| \\begin\{(?P<name>[a-z]+\*?)\}.{1,3000}?\\end\{(?P=name)\}"
)

_INLINE = re.compile(
    rf"""
    (?<![ \t])[ \t]*(?P<embed>
        !\[\[[^\]\n]*\]\]                                     # Obsidian image or note
      | !\[[^\]\n]*\]\([ ]*<?data:[^)\n]*\)                   # image stored inside the text
      | ^\[[^\]\n]+\]:[ ]*<?data:\S+ )
    | (?P<keep> {_CODE_SPAN}
      | \$\$.+?\$\$ | (?<!\\)\$(?=\S)[^$]*?[^\s$\\]\$         # math, but not "5 $ ve 10 $"
      | {_LATEX}
      | \\(?:<|&(?=[#]?\w+;))                                 # no tag, no sign: \<div>, \&lt;
      | \]\([^()\n]*\)                                        # link target
      | ^[ ]{{0,3}}\[[^\]\n]+\]:[ ]+\S+ )
    | \[\[(?P<link>[^\[\]\n]+)\]\](?!\()
    | ^[ \t]*<h(?P<level>[1-6]){_ATTRIBUTES}\s*>[ \t]*(?=[^\s<])
    | <sup>(?P<power>[^<>\n]+)</sup>
    | <sub>(?P<index>[^<>\n]+)</sub>
    | (?<![ \t])(?P<html>[ \t]*{_TAG}[ \t]*(?:(?!<su[bp]>){_TAG}[ \t]*)*)
    | (?P<entity>&(?!lt;|gt;)(?:[#]\d+|[#]x[\da-f]+|[a-z]+\d*);)
    | \\(?P<escaped>[-+=.!&])
    | ^(?P<quote>[ \t]*>[ \t>]*)\[![\w-]+\][+-]?[ \t]*        # > [!note] Title
    | (?:^|(?<=[\s(,;]))[#](?P<tag>\w+(?:[/-]+\w+)*)
    """,
    re.X | re.M | re.S | re.I,
)
_HEADING_ID = re.compile(r"(?<!\s)\s*\{[#.][^{}]*\}$")  # # Title {#id}
_HEX_COLOUR = re.compile(r"[\da-f]{3}|[\da-f]{6}|[\da-f]{8}", re.I)
_TARGET = r"\((?:[^()]|\([^()]*\))*\)"
_IMAGE = rf"!\[[^\]]*\](?:{_TARGET}|\[[^\]]*\])"
_MARKUP = re.compile(
    rf"""
    (?P<code> {_CODE_SPAN})
    | (?P<math> \$\$(?s:.+?)\$\$ | \$(?=\S)[^$]*?[^\s$\\]\$ | (?s:{_LATEX}))
    | \\(?P<escaped> [^\w\s]|_)
    | &(?P<entity> lt|gt);
    | (?P<break> <br\s*/?>)                                   # only in tables
    | (?P<image> {_IMAGE})
    | \[(?P<link> (?:[^\[\]]|{_IMAGE})*)\]{_TARGET}
    # An ending can follow, as in "**süreç**ler", but "x**2 + y**2" is a formula. Without a limit,
    # a long line of code with many signs would take minutes.
    | (?<![\w*])(?P<stars> \*{{1,3}})(?=\S)(?P<starred> .{{0,999}}?[^\s*]\**)(?P=stars)(?![*\d])
    | (?<![\w_])(?P<lines> _{{1,3}})(?=\S)(?P<lined> .{{0,999}}?[^\s_]_*)(?P=lines)(?![\w_])
    | (?<!\w)(?P<signs> ~~|==)(?=\S)(?P<signed> .{{1,999}}?)(?<=\S)(?P=signs)
    """,
    re.X,
)

# --- Front matter -----------------------------------------------------------------------------

_FRONT_MATTER = re.compile(r"\A---[ \t]*\n(?P<yaml>(?s:.*?))^(?:---|\.\.\.)[ \t]*$", re.M)
_KEY = re.compile(r"(?P<key>[^\s:#-][^:]*?)[ \t]*:(?:[ \t]+(?P<value>.*))?")
_YAML_COMMENT = re.compile(r"(?:^|\s)#\s.*")
_LIST_VALUE = re.compile(r"""\s*(?:"([^"]*)"|'([^']*)'|((?:(?!\s\#)[^,\[\]])+))""")
_TITLE_KEYS = ("title", "baslik")
_TAG_KEYS = ("tags", "tag", "etiketler", "etiket", "keywords", "anahtar kelimeler")

# Invisible characters break words, lines and the search markers. Control characters, soft hyphens,
# zero-width spaces and byte order marks are dropped; what looks like a blank becomes a space.
_CHARACTERS = {
    **dict.fromkeys([*range(9), *range(14, 32), 0xAD, 0x200B, 0xFEFF]),
    **dict.fromkeys([0x0B, 0x0C, 0x85, 0xA0, 0x2028, 0x2029], " "),
}
_VERBATIM = "\0"  # marks lines that must not be trimmed; cannot occur in the text itself


def convert_markdown(path: Path) -> Document:
    """Read one Markdown file. The result has a single page with ``source_lines``."""
    text = _read(path)
    broken = text.count("\ufffd")
    title, tags, text = _take_front_matter(text)
    text = _INVISIBLE.sub(lambda match: match["keep"] or _line_breaks(match), text)
    lines = _tidy_lines(_clean_blocks(text, tags))
    markdown = "\n".join(line for _, line in lines)
    return Document(
        title=title or _first_heading(markdown) or unicodedata.normalize("NFC", path.stem),
        kind="md",
        pages=[Page(None, markdown, source_lines=[number for number, _ in lines])],
        tags=_unique(tags),
        warnings=[f"Kodlaması bozuk {broken} karakter okunamadı."] if broken else [],
    )


def plain_text(markdown: str) -> str:
    """One line without images, links, emphasis and code marks."""
    return " ".join(_MARKUP.sub(_without_markup, markdown).split())


def _without_markup(match: re.Match[str]) -> str:
    if match["code"]:
        return match["code"].strip("`")
    if match["entity"]:
        return "<" if match["entity"] == "lt" else ">"
    if match["break"]:
        return " "
    if verbatim := match["math"] or match["escaped"]:
        return verbatim
    inner = match["link"] or match["starred"] or match["lined"] or match["signed"] or ""
    return _MARKUP.sub(_without_markup, inner)


def _read(path: Path) -> str:
    try:
        data = path.read_bytes()
    except OSError as error:
        raise NotdizinError(
            "Dosya okunamadı; taşınmış, izni kapalı ya da buluttan indirilmemiş olabilir."
        ) from error
    text = decode(data).replace("\r\n", "\n").replace("\r", "\n")
    return unicodedata.normalize("NFC", text).translate(_CHARACTERS)


def decode(data: bytes) -> str:
    """The text of a file in one of the encodings that notes come in."""
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16", "replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        text = data.decode("utf-8", "replace")
        # A few broken bytes do not turn a UTF-8 file into a cp1254 one.
        mostly_intact = text.count("\ufffd") * 2 < sum(char > "\x7f" for char in text)
        return text if mostly_intact else data.decode("cp1254", "replace")


def _take_front_matter(text: str) -> tuple[str, list[str], str]:
    """Return the title, the tags and the text with the front matter lines blanked."""
    match = _FRONT_MATTER.match(text)
    fields = _front_matter_fields(match["yaml"]) if match else {}
    if not fields:
        return "", [], text
    title = " ".join(next((fields[key] for key in _TITLE_KEYS if key in fields), []))
    title = re.sub(r"^[>|][+-]?\s+", "", title.strip())  # folded over several lines
    if title[:1] in ("'", '"') and title.endswith(title[0]):
        title = title[1:-1]
    tags = []
    for value in (value for key in _TAG_KEYS for value in fields.get(key, [])):
        for parts in _LIST_VALUE.findall(re.sub(r"^-\s+", "", value)):
            tags.append("".join(parts).strip().lstrip("#"))
    return plain_text(title), tags, _line_breaks(match) + text[match.end() :]


def _front_matter_fields(yaml: str) -> dict[str, list[str]]:
    """Map every top-level key to its value lines; empty if this is not front matter."""
    fields: dict[str, list[str]] = {}
    values: list[str] = []
    for line in yaml.split("\n"):
        if match := _KEY.fullmatch(line):
            values = fields.setdefault(fold(match["key"]), [])
            line = match["value"] or ""
        elif line[:1] not in ("", " ", "-", "#", "]"):
            return {}  # prose between two horizontal rules
        values.append(_YAML_COMMENT.sub("", line).strip())
    return fields


def _clean_blocks(text: str, tags: list[str]) -> str:
    """Clean everything but code, math and tables. Inline tags are added to ``tags``."""
    in_list = False

    def clean(block: re.Match[str]) -> str:
        nonlocal in_list
        content = block.group()
        if block["level"]:
            in_list = False
            title = _HEADING_ID.sub("", _clean_inline(block["title"]).strip())
            return f"{block['level']} {title}" if title else ""
        if block["text"]:
            if content[0] not in " \t":
                in_list = bool(LIST_ITEM.search(content))
            # Indented text is code, unless it belongs to a list item above it.
            if in_list or not _INDENTED_CODE.fullmatch(content):
                cleaned = _clean_inline(content, tags)
                if not in_list and _TAG_LINE.search(content):
                    cleaned = _INDENTATION.sub("", cleaned)  # without the tag it would mean code
                return _SETEXT.sub(_atx_heading, cleaned)
        return "\n".join(_VERBATIM + line for line in content.split("\n"))

    return BLOCK.sub(clean, text)


def _clean_inline(text: str, tags: list[str] | None = None) -> str:
    def clean(match: re.Match[str]) -> str:
        kind = match.lastgroup or ""
        value = match[kind]
        if kind == "link":
            target, _, alias = value.partition("|")
            return alias.strip() or target.strip("# ").replace("#", " > ")
        if kind == "level":
            return "#" * int(value) + " "
        if kind == "power":
            return _power(value)
        if kind == "index":
            return _index(match)
        if kind == "html":
            return _without_tags(match)
        if kind == "entity":
            char = html.unescape(value)
            return " " if char.isspace() else char
        if kind in ("escaped", "quote"):
            return value
        if kind == "tag" and tags is not None and _is_tag(value):
            tags.append(value)
        return "" if kind == "embed" else match.group()

    return _INLINE.sub(clean, text)


def _without_tags(match: re.Match[str]) -> str:
    """What remains of one or more HTML tags: words must neither be glued nor split."""
    run = match["html"]
    if "\n" in run:
        return _line_breaks(match)
    if match.start() == 0 or match.string[match.start() - 1] == "\n":
        return run[: len(run) - len(run.lstrip())]  # indentation
    return "" if _INNER_TAGS.fullmatch(run) else " "


def _power(text: str) -> str:
    """Superscript as plain text: 10<sup>-3</sup> is 10^-3, but 1<sup>st</sup> is 1st."""
    if re.fullmatch(r"[+−-]?(?:\d+|\w)", text):
        return f"^{text}"
    return f"^({text})" if re.search(r"\w\s*[+−*/-]|\d[a-z]", text) else text


def _index(match: re.Match[str]) -> str:
    """Subscript as plain text: H<sub>2</sub>O is H2O, but 1010<sub>2</sub> is 1010_2."""
    text, line = match["index"], match.string
    before = line[max(0, match.start() - 1) : match.start()]
    after = line[match.end() : match.end() + 1]
    if re.search(r"\w\s*[+−*/-]", text) or after.isdigit():
        return f"_({text})"
    return f"_{text}" if before.isdigit() else text


def _is_tag(name: str) -> bool:
    return any(char.isalpha() for char in name) and not _HEX_COLOUR.fullmatch(name)


def _atx_heading(match: re.Match[str]) -> str:
    level = "#" if match["line"][0] == "=" else "##"
    return f"{match['before']}{level} {_HEADING_ID.sub('', match['title'])}\n"


def _tidy_lines(text: str) -> list[tuple[int, str]]:
    """Pair each line with its number, trimmed and with at most one blank line in a row."""
    lines: list[tuple[int, str]] = []
    for number, (line, following) in enumerate(pairwise([*text.split("\n"), ""]), 1):
        if line.startswith(_VERBATIM):
            lines.append((number, line[1:]))
        elif line.strip():
            break_mark = "  " if line.endswith("  ") and following.strip() else ""
            lines.append((number, line.rstrip() + break_mark))
        elif lines and lines[-1][1].strip():
            lines.append((number, ""))
    while lines and not lines[-1][1].strip():
        lines.pop()
    return lines or [(1, "")]


def _first_heading(markdown: str) -> str:
    blocks = BLOCK.finditer(markdown)
    titles = (plain_text(block["title"]) for block in blocks if block["level"] == "#")
    return next(filter(None, titles), "")


def _line_breaks(match: re.Match[str]) -> str:
    return "\n" * match.group().count("\n")


def _unique(tags: list[str]) -> list[str]:
    first_spelling: dict[str, str] = {}
    for tag in filter(None, tags):
        first_spelling.setdefault(tr_lower(tag), tag)
    return list(first_spelling.values())

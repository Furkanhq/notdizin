"""Cuts clean Markdown into the passages that are searched, tagged and cited.

A chunk is always an unchanged slice of the page's Markdown. That keeps every word in exactly one
chunk and makes the cited line a matter of counting line breaks.
"""

from __future__ import annotations

import re
from collections import deque
from collections.abc import Iterator
from dataclasses import dataclass, field
from itertools import accumulate, pairwise, zip_longest

from notdizin.markdown import BLOCK, LIST_ITEM, plain_text
from notdizin.models import Chunk, Document
from notdizin.text import split_sentences

TARGET = 900  # characters
LIMIT = 1600  # only exceeded by a single table, code or formula block
TINY = 300  # shorter pieces are joined with a neighbour
LONGEST_HEADING = 300  # every chunk below a heading repeats it, so a whole text must not be one

_WORD = re.compile(r"[^\W_]")


@dataclass(slots=True, frozen=True)
class _Span:
    """Part of a page's Markdown."""

    start: int
    end: int
    solid: bool = False  # code, table or formula: must not be cut

    def __len__(self) -> int:
        return self.end - self.start


@dataclass(slots=True)
class _Section:
    """A heading and the blocks below it. ``level`` is 0 for text before the first heading."""

    level: int = 0
    title: str = ""
    start: int = 0
    blocks: list[_Span] = field(default_factory=list)


def chunk_document(document: Document) -> list[Chunk]:
    """Split a document into chunks, page by page."""
    chunks: list[Chunk] = []
    path: list[tuple[int, str]] = []  # open headings (level, title), carried over to the next page
    for page in document.pages:
        line = position = 0
        for start, text in _passages(page.markdown, path):
            line += page.markdown.count("\n", position, start)
            position = start
            following = line + text.count("\n") + 1
            chunks.append(
                Chunk(
                    ordinal=len(chunks),
                    heading=tuple(title for _, title in path),
                    text=text,
                    page=page.number,
                    lines=page.source_lines and page.source_lines[line:following],
                )
            )
    return chunks


def _passages(markdown: str, path: list[tuple[int, str]]) -> Iterator[tuple[int, str]]:
    """Yield offset and text of each chunk on a page. ``path`` is kept up to date meanwhile."""
    sections = _sections(markdown)
    for section, following in zip_longest(sections, sections[1:]):
        if section.level:
            while path and path[-1][0] >= section.level:
                path.pop()
            if section.title:
                path.append((section.level, section.title))
        for span in _pack(markdown, section.blocks):
            yield span.start, markdown[span.start : span.end]
        # An empty heading must stay findable; one with subheadings is found through their path.
        has_subheading = following is not None and following.level > section.level
        if section.title and not section.blocks and not has_subheading:
            yield section.start, section.title


def _sections(markdown: str) -> list[_Section]:
    sections = [_Section()]
    for match in BLOCK.finditer(markdown):
        if match["level"] and len(match["title"]) <= LONGEST_HEADING:
            title = plain_text(match["title"])
            if not _WORD.search(title):  # only a picture
                title = ""
            sections.append(_Section(len(match["level"]), title, match.start()))
        elif _WORD.search(match.group()):  # skips rulers and stray symbols
            sections[-1].blocks.append(_Span(*match.span(), solid=bool(match["solid"])))
    return sections


def _pack(markdown: str, blocks: list[_Span]) -> list[_Span]:
    """Join neighbouring blocks to spans of about TARGET characters, cutting the long ones."""
    packed: list[_Span] = []
    queue = deque(blocks)
    while queue:
        block = queue.popleft()
        joined = _Span(packed[-1].start, block.end) if packed else block
        tiny = bool(packed) and len(packed[-1]) < TINY
        closer = bool(packed) and len(joined) - TARGET <= TARGET - len(packed[-1])
        if len(joined) <= LIMIT and (tiny or closer):
            packed[-1] = joined
        elif (tiny or len(block) > LIMIT) and (pieces := _cut(markdown, block)):
            queue.extendleft(reversed(pieces))
        elif tiny:  # a short lead-in stays with its long table
            packed[-1] = joined
        else:
            packed.append(block)
    if len(packed) > 1 and len(packed[-1]) < TINY:
        joined = _Span(packed[-2].start, packed[-1].end)
        if len(joined) <= LIMIT or len(packed[-2]) > LIMIT:
            packed[-2:] = [joined]
    return packed


def _cut(markdown: str, block: _Span) -> list[_Span]:
    """Cut a block at the best boundaries it has; empty if it cannot be cut."""
    if block.solid:
        return []
    text = markdown[block.start : block.end]
    for boundaries in _boundaries(text):
        cuts = [0, *(cut for cut in boundaries if cut), len(text)]
        if len(cuts) > 2:
            return [
                _Span(block.start + start, block.start + start + len(text[start:end].rstrip()))
                for start, end in pairwise(cuts)
            ]
    return []


def _boundaries(text: str) -> Iterator[list[int]]:
    """Offsets where a text may be cut, from the best kind to the worst."""
    items = [(len(item["indent"]), item.start()) for item in LIST_ITEM.finditer(text)]
    if items:
        outer = min(items)[0]
        yield [offset for indent, offset in items if indent == outer]
        yield [offset for _, offset in items]
    words = [word.start() for word in re.finditer(r"\S+", text)]
    word_counts = (len(sentence.split()) for sentence in split_sentences(text))
    yield [words[index] for index in accumulate(word_counts) if index < len(words)]
    yield [line.end() for line in re.finditer("\n", text)]
    yield words

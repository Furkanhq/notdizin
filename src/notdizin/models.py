"""Plain data types passed between the pipeline stages."""

from __future__ import annotations

from dataclasses import dataclass, field


class NotdizinError(Exception):
    """An error with a message that is safe and useful to show to the user (Turkish)."""


class NothingFound(NotdizinError):
    """The notes have nothing on what was asked for."""


@dataclass(slots=True)
class Page:
    """Clean Markdown of one PDF page, or of a whole Markdown file.

    ``number`` is the 1-based physical PDF page, ``None`` for Markdown files.
    ``source_lines`` maps each line of ``markdown.split("\\n")`` to its 1-based line in the
    original file. It is set for Markdown files only.
    """

    number: int | None
    markdown: str
    source_lines: list[int] | None = None
    ocr: bool = False


@dataclass(slots=True)
class Document:
    """Result of converting one source file."""

    title: str
    kind: str  # "pdf" | "md"
    pages: list[Page]
    tags: list[str] = field(default_factory=list)  # written by the author (front matter)
    warnings: list[str] = field(default_factory=list)  # Turkish, shown to the user


@dataclass(slots=True)
class Chunk:
    """Smallest searchable and citable unit. Never crosses a PDF page boundary."""

    ordinal: int  # 0-based position in the document
    heading: tuple[str, ...]  # path, e.g. ("Türev", "Zincir Kuralı")
    text: str  # Markdown without the heading line itself
    page: int | None = None  # 1-based, PDF only
    lines: list[int] | None = None  # where each line of the text is in a Markdown file, 1-based


@dataclass(slots=True, frozen=True)
class Citation:
    """Points back to the exact place in the ORIGINAL file."""

    path: str  # relative to the indexed folder, always with "/"
    page: int | None = None
    line: int | None = None
    heading: tuple[str, ...] = ()

    def label(self) -> str:
        """Human readable source, e.g. ``analiz/hafta3.pdf, s. 12 › Zincir Kuralı``."""
        place = self.path
        if self.page is not None:
            place += f", s. {self.page}"
        elif self.line is not None:
            place += f", satır {self.line}"
        return f"{place} › {self.heading[-1]}" if self.heading else place


@dataclass(slots=True)
class StoredChunk:
    """A chunk read back from the database together with its document."""

    id: int
    document_id: int
    title: str
    text: str
    citation: Citation  # with the first one of the lines
    lines: list[int] | None = None


@dataclass(slots=True)
class Hit:
    """One search result. ``snippet`` marks matches as ``\\x02match\\x03``."""

    chunk: StoredChunk
    score: float  # higher is better
    snippet: str
    citation: Citation  # with the line of the match, that of the chunk is its first one
    topics: list[str] = field(default_factory=list)


@dataclass(slots=True)
class SummarySentence:
    text: str
    citations: list[Citation]


@dataclass(slots=True)
class Summary:
    title: str  # what was summarised
    sentences: list[SummarySentence]
    method: str  # "extractive" | "ollama:<model>"
    chunk_count: int  # how many chunks were read
    notes: list[str] = field(default_factory=list)  # Turkish caveats for the user

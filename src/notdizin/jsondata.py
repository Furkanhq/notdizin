"""What the command line (``--json``) and the web interface answer in JSON."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import asdict
from sqlite3 import Row

from notdizin.models import Citation, Hit, Summary


def hit_data(hit: Hit) -> dict:
    return {
        "document_id": hit.chunk.document_id,
        "title": hit.chunk.title,
        "text": hit.chunk.text,
        "snippet": hit.snippet,
        "topics": hit.topics,
        "partial": hit.score < 1,  # some of the words are missing
        "citation": citation_data(hit.citation),
    }


def summary_data(summary: Summary) -> dict:
    sentences = [
        {"text": sentence.text, "citations": [citation_data(c) for c in sentence.citations]}
        for sentence in summary.sentences
    ]
    return {**asdict(summary), "sentences": sentences}


def citation_data(citation: Citation) -> dict:
    return {**asdict(citation), "label": citation.label()}


def document_data(row: Row) -> dict:
    return {
        "id": row["id"],
        "title": row["title"],
        "path": row["path"],
        "kind": row["kind"],
        "course": row["course"],
        "pages": row["page_count"],
        "words": row["word_count"],
        "topics": row["topics"],
        "warnings": row["warnings"],
    }


def topics_data(topics: Iterable[tuple[str, int, int]]) -> list[dict]:
    return [dict(zip(("label", "documents", "chunks"), topic, strict=True)) for topic in topics]

"""Measures the ranking on the example notes: is the right section among the first hits?

``python tests/test_search_quality.py [queries.json ...]`` prints the numbers and every miss.

A query file is a list of ``{"query", "type", "expected"}``. Expected is a list of sections that
answer the query, each with a path and a heading (Markdown) or a page (PDF). The queries in
``queries-2.json`` were not used to improve the ranking.
"""

import json
import shutil
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

import pytest

from notdizin.indexer import INDEX_DIR, scan
from notdizin.search import search
from notdizin.store import Store

QUERIES = [Path(__file__).parent / "eval" / name for name in ("queries.json", "queries-2.json")]
NOTES = Path(__file__).parents[1] / "examples" / "notlar"

# hit@1, hit@3 and MRR. One query more may fail than today. "synonym" is a known limit: these
# queries share no word with the notes.
MINIMUM = {
    "all": (0.83, 0.90, 0.86),
    "keyword": (0.6, 1.0, 0.8),
    "inflected": (0.75, 1.0, 0.87),
    "ascii": (0.75, 1.0, 0.87),
    "typo": (0.75, 1.0, 0.87),
    "question": (0.6, 0.8, 0.7),
    "english": (0.66, 1.0, 0.83),
    "phrase": (0.66, 1.0, 0.83),
    "synonym": (0, 0, 0),
}


def build_index(folder: Path) -> Path:
    """Scan a copy of the example notes and return the path of the index."""
    notes = folder / "notlar"
    shutil.copytree(NOTES, notes, ignore=shutil.ignore_patterns(INDEX_DIR))
    report = scan(notes, ocr=False)
    assert report.added and not report.failed
    return notes / INDEX_DIR / "index.db"


def is_answer(citation, section):
    if citation.path != section["path"]:
        return False
    if "page" in section:
        return citation.page == section["page"]
    return citation.heading[-1:] == (section["heading"],)


def evaluate(store, queries):
    """Return the rank of the first answer by type (0: not among the first ten) and the misses."""
    ranks, misses = defaultdict(list), []
    for item in queries:
        found = [hit.chunk.citation for hit in search(store, item["query"])]
        answers = (
            rank
            for rank, citation in enumerate(found, 1)
            if any(is_answer(citation, section) for section in item["expected"])
        )
        rank = next(answers, 0)
        ranks["all"].append(rank)
        ranks[item["type"]].append(rank)
        if rank != 1:
            misses.append((rank, item["query"], [citation.label() for citation in found[:3]]))
    return ranks, misses


def scores(ranks):
    """hit@1, hit@3 and the mean reciprocal rank."""
    hits = [sum(0 < rank <= depth for rank in ranks) / len(ranks) for depth in (1, 3)]
    return (*hits, sum(1 / rank for rank in ranks if rank) / len(ranks))


@pytest.fixture(scope="module")
def results(tmp_path_factory):
    with Store(build_index(tmp_path_factory.mktemp("quality")), readonly=True) as store:
        return [evaluate(store, json.loads(path.read_text("utf-8"))) for path in QUERIES]


@pytest.mark.parametrize("kind", MINIMUM)
def test_the_right_section_is_among_the_first_hits(results, kind):
    ranks, misses = results[0]
    reached = scores(ranks[kind])
    assert all(a >= b for a, b in zip(reached, MINIMUM[kind], strict=True)), (reached, misses)


def test_queries_that_were_not_used_for_tuning(results):
    ranks, misses = results[1]
    reached = scores(ranks["all"])
    assert all(a >= b for a, b in zip(reached, (0.83, 0.93, 0.87), strict=True)), (reached, misses)


def main(paths):
    with tempfile.TemporaryDirectory() as folder, Store(build_index(Path(folder))) as store:
        for path in map(Path, paths):
            show(path.name, *evaluate(store, json.loads(path.read_text("utf-8"))))


def show(name, ranks, misses):
    print(f"\n{name:17}  n  hit@1  hit@3    MRR")
    for kind, found in ranks.items():
        print(f"{kind:16} {len(found):3}" + "".join(f"  {score:5.3f}" for score in scores(found)))
    for rank, query, labels in misses:
        print(f"\n{rank or '-'}: {query}", *labels, sep="\n     ")


if __name__ == "__main__":
    main(sys.argv[1:] or QUERIES)

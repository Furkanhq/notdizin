"""Searches the notes and ranks what it finds.

A query has words, ``"exact phrases"`` and ``-excluded`` words. Words are also found in other
inflections. First come the chunks with all words, then those with some of them.

The ranking has two steps. SQLite proposes the best chunks by word statistics (bm25). These few are
compared again by what bm25 cannot see: is the section about the query (its heading, a term that it
defines), do the words stand close together, and are they written as in the query?

All comparing is done on folded text, see text.py.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, replace
from functools import lru_cache
from itertools import pairwise
from string import ascii_lowercase

from notdizin.markdown import plain_text
from notdizin.models import Citation, Hit, StoredChunk
from notdizin.store import Store
from notdizin.text import (
    detect_language,
    en_lower,
    fold,
    is_stopword,
    search_forms,
    tr_lower,
    words,
)
from notdizin.topics import short_stems, topic_key

_MAX_QUERY = 300  # characters; enough for a pasted exam question
_POOL = 60  # chunks that are ranked again
_WEIGHTS = (1.0, 2.0, 1.0)  # title, heading, body
_PER_SECTION = 3  # hits from the same page or section before all others had a chance
_NEAR = 15  # a gap of this many characters between two words halves their closeness
_SNIPPET = 240

_TOKEN = re.compile(r'(?P<minus>-)?(?:"(?P<phrase>[^"]+)"|(?P<word>[^\s"]+))')
_QUOTES = dict.fromkeys(map(ord, "“”„‟«»"), '"')
_WORD = re.compile(r"[^\W_]+")
_NUMBER = re.compile(r"\W*(\d+(?:[.,/:-]\d+)+)(?:['’ʼ]\w+)?\W*")  # 4.15, 2026-10-07, 3.2'deki
_START, _END = r"(?<![^\W_])", r"(?![^\W_])"
_QUESTION = re.compile(r"\b(?:nasil|ne|neden|nicin|niye|nerede|kac|hangi|kim)\b")
# Notes define a term in bold or before a colon: "- **Mutex:** tek anahtarlı kilit".
_LABEL = re.compile(r"^(?:[^\w\n]|\d)*([^:|\n]{2,60}):|\*\*([^*\n]{2,60})\*\*", re.M)


@dataclass(frozen=True, slots=True)
class _Term:
    """A word or an exact phrase of the query."""

    text: str  # as typed
    query: str  # finds it in the index
    pattern: re.Pattern[str]  # finds it in a folded text
    is_phrase: bool = False


def search(
    store: Store,
    query: str,
    *,
    limit: int = 10,
    course: str | None = None,
    topic: str | None = None,
    kind: str | None = None,
    path: str | None = None,
) -> list[Hit]:
    """Return the best chunks, best first.

    Hits with all words score 1 or more, hits with some of them less. Only if no chunk has all
    words, misspelled ones are corrected as ``suggest`` does.
    """
    wanted, excluded = _parse(query)
    if not wanted:
        return []
    without = f" NOT {_any(excluded)}" if excluded else ""

    def find(expression: str) -> dict[int, float]:
        return dict(
            store.match(
                f"({expression}){without}",
                limit=max(_POOL, limit),
                weights=_WEIGHTS,
                course=course,
                topic=topic,
                kind=kind,
                path=path,
            )
        )

    complete = find(_all(wanted))
    if not complete:
        query = suggest(store, query) or query
        wanted = [_known_part(store, term) for term in _parse(query)[0]]
        complete = find(_all(wanted))
    ranked = _rank(store, wanted, complete)
    if len(ranked) < limit and len(wanted) > 1:
        partial = find(_some(wanted, query))
        rest = {chunk_id: bm25 for chunk_id, bm25 in partial.items() if chunk_id not in complete}
        ranked += [(score - 1, chunk) for score, chunk in _rank(store, wanted, rest)]
    return [
        Hit(
            chunk,
            score,
            _snippet(wanted, chunk.text),
            _cite(wanted, chunk),
            store.topics_of_chunk(chunk.id),
        )
        for score, chunk in ranked[:limit]
    ]


def suggest(store: Store, query: str) -> str | None:
    """The query without its spelling mistakes, or None if there is nothing to correct.

    A word is a mistake if it does not occur in the notes but a similar one does.
    """
    wanted, _ = _parse(query)
    if not wanted or store.match(_all(wanted), limit=1):
        return None
    terms = [part for term in wanted for part in _single_words(term)]
    known = [term for term in terms if store.match(term.query, limit=1)]
    context = "".join(f"{term.query} AND " for term in known)
    corrections = {t.text: _correct(store, t, context) for t in terms if t not in known}
    if not any(corrections.values()):
        return None
    corrected = _WORD.sub(lambda word: corrections.get(word[0]) or word[0], _clean(query))
    # "nedir" was not meant if it stands there instead of "nehir", without any other word.
    return None if all(map(is_stopword, words(corrected))) else corrected


def missing(store: Store, query: str) -> list[str]:
    """The words and phrases of a query that the notes do not have in any inflection."""
    terms = [_known_part(store, term) for term in _parse(query)[0]]
    return [term.text for term in terms if not store.match(term.query, limit=1)]


# --- Reading the query ---------------------------------------------------------------------------


def _clean(query: str) -> str:
    return unicodedata.normalize("NFC", query[:_MAX_QUERY]).translate(_QUOTES)


def _parse(query: str) -> tuple[list[_Term], list[_Term]]:
    """Return the wanted and the excluded terms. Stop words only count if there is nothing else."""
    wanted: list[_Term] = []
    excluded: list[_Term] = []
    for token in _TOKEN.finditer(_clean(query)):
        text = token["phrase"] or token["word"]
        found = words(text)
        if found and (token["phrase"] or (token["minus"] and len(found) > 1)):
            terms = [_phrase(text)]
        elif number := _NUMBER.fullmatch(text):  # its digits stand together, but it may be missing
            terms = [_number(number[1])]
        else:
            terms = [_word(word, excluded=bool(token["minus"])) for word in found]
        (excluded if token["minus"] else wanted).extend(terms)
    content = [term for term in wanted if term.is_phrase or not is_stopword(term.text)]
    return list({term.query: term for term in content or wanted}.values()), excluded


def _phrase(text: str, end: str = _END) -> _Term:
    tokens = _WORD.findall(fold(text))
    pattern = _START + r"[\W_]+".join(tokens) + end
    return _Term(text, f'"{" ".join(tokens)}"', re.compile(pattern), is_phrase=True)


def _number(text: str) -> _Term:
    """A number, also with the unit directly behind it: 9,81 and 9,81m/s², but not 9,812."""
    term = _phrase(text, r"(?!\d)")
    longer = " OR ".join(f'{term.query[:-1]}{digit}"*' for digit in range(10))
    query = f"({term.query} OR ({term.query}* NOT ({longer})))"
    return replace(term, query=query, is_phrase=False)


# Short nouns with another last letter in some cases, folded. "kab" as the beginning of a word would
# also find "kabul" and "kabuk".
_CHANGED_NOUNS = {
    "cep": "cebi cebin cebini cebine cebinde cebinden cebinin",
    "dip": "dibi dibin dibini dibine dibinde dibinden dibinin",
    "gok": "gogu gogun gogunu gogune gogunde gogunden gogunun",
    "kap": "kabi kabin kabini kabina kabinda kabindan kabinin",
    "ret": "reddi reddin reddini reddine reddinde reddinden reddinin",
    "tat": "tadi tadin tadini tadina tadinda tadindan tadinin",
    "tip": "tibbin tibbini tibba tibbina tibbinda tibbindan tibbinin",  # "tıbbi" is another word
    "zit": "ziddi ziddin ziddini ziddina ziddinda ziddindan ziddinin",
}


# What can follow a short noun: kan-lar-ımız, kan-ı-nda, açı-sı-yla
_NOUN_ENDING = re.compile(
    r"(?:l[ae]r)?(?:"
    r"(?:[iu]?(?:m|m[iu]z|n[iu]z))?"
    r"(?:(?:(?<=[aeiou])y)?(?:[iu]|[ae]|l[ae])|(?:(?<=[aeiou])n)?[iu]n|[dt][ae]n?)?"
    r"|(?:(?<=[aeiou])s)?[iu](?:n(?:[iu]n?|[ae]|[dt][ae]n?)|yl[ae])?)"
    r"(?:ki)?"
)


def _word(text: str, excluded: bool = False) -> _Term:
    exact, prefixes = search_forms(text)
    if len(exact) < 3 or is_stopword(text):
        return _term(text, exact, ())
    key = topic_key(text)
    for noun, forms in _CHANGED_NOUNS.items():
        if exact == noun:
            return _term(text, noun, [noun], forms.split())
        if exact in forms.split():  # here the beginning "kap" would also find "kapı"
            return _term(text, exact, (), [noun, *forms.split()])
    if prefixes and len(key) > 3:
        # Nouns that lose a vowel: metin for metni and the other way round
        prefixes += (key, *(stem for stem in short_stems(key) if len(stem) > 3))
    # As the beginning of a word, the short noun in "kanın" would find too much. "-posta" must not
    # exclude what is about POS.
    has_noun = len(key) == 3 and len(exact) > 4 and exact.startswith(key) and not is_stopword(key)
    if has_noun and not excluded and _NOUN_ENDING.fullmatch(exact, 3):  # no "dün" for "dünya"
        return _term(text, exact, prefixes, [key])
    return _term(text, exact, prefixes)


def _term(text: str, exact: str, prefixes: Iterable[str], whole: Iterable[str] = ()) -> _Term:
    shortest = [p for p in set(prefixes) if not any(p != q and p.startswith(q) for q in prefixes)]
    queries = [f'"{prefix}"*' for prefix in sorted(shortest)]
    patterns = [rf"{prefix}[^\W_]*" for prefix in sorted(shortest)]
    if not exact.startswith(tuple(shortest)) or not shortest:
        queries.append(f'"{exact}"')
        patterns.append(exact + _END)
    for word in whole:
        queries.append(f'"{word}"')
        patterns.append(word + _END)
    return _Term(text, f"({' OR '.join(queries)})", re.compile(f"{_START}(?:{'|'.join(patterns)})"))


def _all(terms: list[_Term]) -> str:
    return " AND ".join(term.query for term in terms)


def _any(terms: list[_Term]) -> str:
    return f"({' OR '.join(term.query for term in terms)})"


def _some(terms: list[_Term], query: str) -> str:
    """Finds chunks with any of the words. Phrases are required, and so is a word of the topic.

    What follows the question word is not the topic: "heapify nasıl çalışır".
    """
    parts = [term.query for term in terms if term.is_phrase]
    before = _QUESTION.split(fold(_clean(query)), maxsplit=1)[0]
    topic = [term for term in terms if term.pattern.search(before)]
    if topic and len(topic) < len(terms):
        parts.append(_any(topic))
    return " AND ".join([*parts, _any(terms)])


# --- Words that are not in the notes -------------------------------------------------------------


# Endings of Turkish words, which follow each other: dolaş-ıl-ma-sı, vergi-len-dir-me
_ENDINGS = re.compile(
    r"(?:[iu][lmnprs]|[iu]yor|[iu]c[iu]|[iu]nt[iu]|[ae][nr]|y?[ae]bil|y?[ae]c[ae][gk]|y?[ae]r[ae]k"
    r"|[dt][iu][gkr]?|n?[dt][ae]n?|l[ae][nrst]?|l[iu][gk]?|m[ae]k?|m[ae]l[iu]|m[iu][sz]|n[iu][nz]"
    r"|s[ae]l?|s[iu]z?|c[aeiu]|y[ae]n?|ki|ken|(?<=m[ae])kt[ae]|[aeiu])*"
)


def _single_words(term: _Term) -> list[_Term]:
    return [_word(word) for word in words(term.text)] if term.is_phrase else [term]


def _known_part(store: Store, term: _Term) -> _Term:
    """The term itself, or a word without the endings that the notes do not have.

    "dolaşılması" finds "dolaşma". But "fotosentez" does not find "fotoğraf": the rest of a word
    that is no ending belongs to another word.
    """
    exact = fold(term.text)
    if term.is_phrase or store.match(term.query, limit=1):
        return term
    if not exact.isalpha() or len(exact) > 30:
        return term
    for length in range(len(exact) - 1, 4, -1):
        if _ENDINGS.fullmatch(exact, length):
            shorter = _term(term.text, exact[:length], [exact[:length]])
            if store.match(shorter.query, limit=1):
                return shorter
    return term


def _correct(store: Store, term: _Term, context: str) -> str:
    """The word of the notes that was meant: one letter differs, or a space is missing."""
    typed = fold(term.text)
    if not typed.isalpha() or not 4 <= len(typed) <= 30:
        return ""
    found = []
    for candidate in _similar(typed):
        if rows := store.match(f'"{candidate}"', limit=1000):
            # The right one is seen most often together with the rest of the query.
            together = store.match(f'{context}"{candidate}"', limit=1000)
            found.append((len(together), len(rows), candidate, (together or rows)[0][0]))
    if not found:
        return ""
    *_, spelling, chunk_id = max(found)
    [chunk] = store.chunks_by_ids([chunk_id])
    text = "\n".join([chunk.title, *chunk.citation.heading, chunk.text])
    place = _phrase(spelling).pattern.search(fold(text))
    if not place:  # the index reads over a lone accent inside the word, the pattern does not
        return spelling
    original = " ".join(text[place.start() : place.end()].split())
    if "ı" in term.text or ("i" not in term.text and detect_language(text) == "tr"):
        return tr_lower(original)
    return en_lower(original)  # "Beveridge" in Turkish notes


def _similar(word: str) -> list[str]:
    """Everything that one typing mistake turns into ``word``."""
    cuts = [(word[:i], word[i:]) for i in range(len(word) + 1)]
    similar = {a + b[1:] for a, b in cuts if b}
    similar |= {a + b[1] + b[0] + b[2:] for a, b in cuts if len(b) > 1}
    similar |= {a + c + b[1:] for a, b in cuts if b for c in ascii_lowercase}
    similar |= {a + c + b for a, b in cuts for c in ascii_lowercase}
    spaced = [f"{a} {b}" for a, b in cuts if len(a) > 2 and len(b) > 2]
    return [*spaced, *sorted(similar - {word})]


# --- Ranking -------------------------------------------------------------------------------------


def _rank(
    store: Store, terms: list[_Term], found: dict[int, float]
) -> list[tuple[float, StoredChunk]]:
    """Score the chunks from 1 to 2, best first, without giving one page or section all places."""
    chunks = store.chunks_by_ids(found)
    scored = [(_relevance(terms, chunk, -found[chunk.id]), chunk) for chunk in chunks]
    scored.sort(key=lambda pair: pair[0], reverse=True)
    seen: Counter = Counter()
    first, surplus = [], []
    for relevance, chunk in scored:
        place = (chunk.document_id, chunk.citation.page or chunk.citation.heading)
        seen[place] += 1
        group = first if seen[place] <= _PER_SECTION else surplus
        group.append((1 + relevance / (1 + relevance), chunk))
    return first + surplus


def _relevance(terms: list[_Term], chunk: StoredChunk, bm25: float) -> float:
    heading = chunk.citation.heading[-1] if chunk.citation.heading else chunk.title
    places, likeness = _find(terms, f"{heading}\n{chunk.text}")
    found = [value for value in likeness if value]
    # Without any place, the words are only in the title or in a heading further up.
    form = sum(found) / len(found) if found else 0.5
    labels = [_similarity(terms, label[1] or label[2]) for label in _LABEL.finditer(chunk.text)]
    topic = _similarity(terms, heading) + max(labels, default=0.0) / 2
    return bm25 * form * (1 + topic + _closeness(places))


def _find(terms: list[_Term], text: str) -> tuple[list[list[tuple[int, int]]], list[float]]:
    """For every term its places in the text, and how like the typed word the best one is.

    Other words that only start alike (süreç for süresi) count if there is nothing better.
    """
    folded = fold(text)
    places, likeness = [], []
    for term in terms:
        spans = [match.span() for match in term.pattern.finditer(folded)]
        values = [_likeness(term, text[start:end]) for start, end in spans]
        best = max(values, default=0.0)
        threshold = min(best, 0.7)
        likeness.append(best)
        places.append([s for s, value in zip(spans, values, strict=True) if value >= threshold])
    return places, likeness


def _similarity(terms: list[_Term], heading: str) -> float:
    """From 0 to 1: how much of the query and the heading is the same (Dice coefficient)."""
    folded = fold(heading)
    common = sum(bool(term.pattern.search(folded)) for term in terms)
    if not common:
        return 0.0
    size = sum(not word.isdigit() and not is_stopword(word) for word in words(heading))
    return 2 * common / (len(terms) + max(size, common))


def _closeness(places: list[list[tuple[int, int]]]) -> float:
    """From 0 to 1: how close neighbouring words of the query come to each other in the text."""
    total = 0.0
    for left, right in pairwise(places):
        both = sorted([(*span, 0) for span in left] + [(*span, 1) for span in right])
        gaps = [b[0] - a[1] for a, b in pairwise(both) if a[2] != b[2]]
        if gaps:
            total += 1 / (1 + max(min(gaps), 0) / _NEAR)
    return total / max(len(places) - 1, 1)


def _likeness(term: _Term, found: str) -> float:
    return 1.0 if term.is_phrase else _word_likeness(term.text, found)


@lru_cache(maxsize=4096)
def _word_likeness(typed: str, found: str) -> float:
    word, other = tr_lower(typed), tr_lower(found)
    if word == other:
        return 1.0
    if _NUMBER.fullmatch(word):  # 2,75 is the same as 2.75, but "2 + 75" is not
        return 0.9 if word.replace(",", ".") == other.replace(",", ".") else 0.1
    if fold(word) == fold(other):  # sinir for sınır
        likeness = 0.9
    else:
        likeness = 0.7 if topic_key(word) == topic_key(other) else 0.5
    # Who types Turkish letters or capitals means them: "açı" is not "acı" and "SUT" is not "süt".
    # Only the last letter may differ: süreç, süreci.
    is_exact = typed.isupper() or word != fold(word)
    letters = zip(word[:-1], other, strict=False)
    if is_exact and any(a != b and fold(a) == fold(b) for a, b in letters):
        return likeness / 2
    return likeness


# --- Citations and snippets ----------------------------------------------------------------------


def _cite(terms: list[_Term], chunk: StoredChunk) -> Citation:
    """The citation of a chunk with the line that has most words of the query."""
    if not chunk.lines:
        return chunk.citation
    lines = fold(chunk.text).split("\n")
    found = [sum(bool(term.pattern.search(line)) for term in terms) for line in lines]
    return replace(chunk.citation, line=chunk.lines[found.index(max(found))])


_FORMULA = re.compile(r"\$\$(?s:.+?)\$\$")
_INLINE_MATH = re.compile(r"\$(?!\s)([^$\\\n]+)(?<!\s)\$(?!\d)")
_LINE_START = re.compile(r"^[ \t>]*(?:#{1,6}[ \t]+)?", re.M)
# The fence of a code block, a horizontal rule or the line below the head of a table.
_RULES = re.compile(r"^(?:(?:`{3}|~{3}).*|(?=[-*_|: \t]*[-*_]{3})[-*_|: \t]+)$", re.M)
# An item of a list (perhaps with a checkbox) or a row of a table.
_ITEM = re.compile(r"^(?:[-*+][ \t]+(?:\[[ xX]\][ \t]+)?|\|[ \t]*)", re.M)
_ROW_END = re.compile(r"(?<![ \t])[ \t]*\|[ \t]*$", re.M)
_SENTENCE = re.compile(r"(?<=[.!?…:•] )(?=\S)")


def _snippet(terms: list[_Term], markdown: str) -> str:
    """About 240 characters of the original text with the matches between \\x02 and \\x03."""
    text = _readable(markdown)
    matches = _matches(_find(terms, text)[0])
    start, end = _window(text, matches)
    parts, position = ["…" if start and text[start] != "…" else ""], start
    for left, right, _ in matches:
        if position <= left and right <= end:
            parts += [text[position:left], "\x02", text[left:right], "\x03"]
            position = right
    if end == len(text):
        return "".join([*parts, text[position:]])
    return "".join([*parts, text[position:end].rstrip("… "), "…"])


def _readable(markdown: str) -> str:
    """The text in one line, without the signs of Markdown and without displayed formulas."""
    text = _RULES.sub("", _LINE_START.sub("", _FORMULA.sub("…", markdown)))
    text = _ITEM.sub("• ", _ROW_END.sub("", text))
    return plain_text(_INLINE_MATH.sub(r"\1", text))


def _matches(places: list[list[tuple[int, int]]]) -> list[tuple[int, int, int]]:
    """Start, end and number of the term for every place, in reading order, without overlaps."""
    found = sorted(
        (start, -end, number) for number, spans in enumerate(places) for start, end in spans
    )
    matches: list[tuple[int, int, int]] = []
    for start, minus_end, number in found:
        if not matches or start >= matches[-1][1]:
            matches.append((start, -minus_end, number))
    return matches


def _window(text: str, matches: list[tuple[int, int, int]]) -> tuple[int, int]:
    """The part of the text to show: where most terms stand closest together."""
    if len(text) <= _SNIPPET:
        return 0, len(text)
    best, start, last = (0, 0), 0, 0
    for i, (left, _, _) in enumerate(matches):
        first: dict[int, tuple[int, int]] = {}  # place of every term from here on
        for begin, end, number in matches[i : i + _SNIPPET]:  # more do not fit
            if end > left + _SNIPPET:
                break
            first.setdefault(number, (begin, end))
        if not first:
            continue
        value = len(first), left - max(first.values())[0]
        if value > best:
            best, start, last = value, left, max(first.values())[1]
    earliest = max(0, last - _SNIPPET)
    sentences = [m.start() for m in _SENTENCE.finditer(text, earliest, start + 1)]
    if earliest == 0:
        start = 0
    elif sentences:
        start = sentences[0]
    else:
        start = text.find(" ", (earliest + start) // 2, start) + 1 or start
    end = start + _SNIPPET
    if end < len(text):
        end = max(text.rfind(" ", start, end + 1), last)
    return start, min(end, len(text))

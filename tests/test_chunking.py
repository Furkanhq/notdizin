"""Chunks must lose nothing, repeat nothing and point back to the exact place in the source."""

import itertools
import random
import re

import pytest

from notdizin.chunking import LIMIT, TARGET, TINY, chunk_document
from notdizin.markdown import convert_markdown
from notdizin.models import Document, Page

SENTENCE = (
    "Osmanlı İmparatorluğu’nda 19. yüzyılda başlayan yenileşme hareketi toplumu derinden etkiledi."
)


def pdf(*pages):
    return Document("Ders", "pdf", [Page(number, text) for number, text in enumerate(pages, 1)])


def note(tmp_path, text):
    path = tmp_path / "not.md"
    path.write_text(text, encoding="utf-8")
    return convert_markdown(path)


class Writer:
    """Writes random pages in which no body word occurs twice, and remembers where each one is."""

    def __init__(self, seed, pages):
        self.rng = random.Random(seed)
        self.numbers = itertools.count(1)
        self.path = []
        self.words = {}  # word -> (page, line, heading path)
        self.titles = {}  # heading title -> (page, line)
        self.pages = []
        for self.page in range(1, pages + 1):
            self.lines = []
            for _ in range(self.rng.randint(1, 12)):
                write = self.rng.choice(
                    [self.heading] * 3
                    + [self.paragraph] * 3
                    + [self.wrapped, self.bullets, self.table, self.code, self.formula, self.rule]
                )
                write()
                self.lines += [""] * self.rng.choice([1, 1, 1, 2, 4])
            self.pages.append("\n".join(self.lines))

    def add(self, line):
        self.lines.append(line)
        for word in re.findall(r"[Kk]\d+", line):
            titles = tuple(title for _, title in self.path)
            self.words[word] = (self.page, len(self.lines), titles)

    def text(self, count):
        """Words in sentences of different length."""
        out, start = [], True
        for _ in range(count):
            end = self.rng.random() < 0.1
            out.append(f"{'K' if start else 'k'}{next(self.numbers)}{'.' if end else ''}")
            start = end
        return " ".join(out)

    def heading(self):
        level, title = self.rng.randint(1, 4), f"Bölüm {next(self.numbers)}"
        self.path = [entry for entry in self.path if entry[0] < level] + [(level, title)]
        self.lines.append(f"{'#' * level} {title}")
        self.titles[title] = (self.page, len(self.lines))

    def paragraph(self):
        self.add(self.text(self.rng.choice([1, 8, 40, 150, 700])))

    def wrapped(self):
        for _ in range(self.rng.choice([2, 10, 60])):
            self.add(self.text(9))

    def bullets(self):
        if self.rng.random() < 0.5:
            self.add(self.text(5) + ":")
        for _ in range(self.rng.choice([2, 9, 30])):
            indent = self.rng.choice(["", "", "  ", "    "])
            self.add(f"{indent}- {self.text(self.rng.choice([2, 15, 15, 300]))}")

    def table(self):
        self.add(f"| {self.text(1)} | {self.text(1)} |")
        self.add("| --- | :---: |")
        for _ in range(self.rng.randint(1, 6)):
            self.add(f"| {self.text(2)} | {self.text(3)} |")

    def code(self):
        for line in ("```python", f"# {self.text(2)}", "", "", f"    x = {self.text(1)}", "```"):
            self.add(line)

    def formula(self):
        for line in ("$$", f"{self.text(1)} = {self.text(1)}", "$$"):
            self.add(line)

    def rule(self):
        self.add("---")


def check(chunks, writer):
    """Every word is in exactly one chunk, in order, with the right page and heading path."""
    found = []
    for chunk in chunks:
        words = re.findall(r"[Kk]\d+", chunk.text)
        found += words
        assert {writer.words[word][0] for word in words} <= {chunk.page or 1}
        assert {writer.words[word][2] for word in words} <= {chunk.heading}
        assert len(chunk.text) <= LIMIT  # the blocks that cannot be cut are all short here
    assert found == list(writer.words)
    assert [chunk.ordinal for chunk in chunks] == list(range(len(chunks)))
    assert set(writer.titles) == {title for chunk in chunks for title in chunk.heading}
    for left, right in itertools.pairwise(chunks):
        if (left.page, left.heading) == (right.page, right.heading):
            small, total = sorted([len(left.text), len(right.text)])[0], len(left.text + right.text)
            assert small >= TINY or total > LIMIT - 20, "a tiny piece was left next to a neighbour"


@pytest.mark.parametrize("seed", range(60))
def test_every_word_of_a_pdf_is_in_exactly_one_chunk(seed):
    writer = Writer(seed, pages=4)
    chunks = chunk_document(pdf(*writer.pages))
    check(chunks, writer)
    assert all(chunk.lines is None for chunk in chunks)


@pytest.mark.parametrize("seed", range(60))
def test_every_line_of_a_chunk_knows_its_place_in_the_note(seed, tmp_path):
    writer = Writer(seed, pages=1)
    writer.pages[0] = "---\ntitle: Not\n---\n" + writer.pages[0]
    chunks = chunk_document(note(tmp_path, writer.pages[0]))
    check(chunks, writer)
    source = (tmp_path / "not.md").read_text(encoding="utf-8").split("\n")
    for chunk in chunks:
        assert chunk.page is None
        for line, number in zip(chunk.text.split("\n"), chunk.lines, strict=True):
            assert line in source[number - 1]


def test_slides_give_one_chunk_per_page():
    chunks = chunk_document(
        pdf(
            "# Olasılık\n\n## Hafta 3\n\nDr. Ayşe Yılmaz",
            "# Beklenen Değer",
            "## Tanım\n\nKesikli bir $X$ için:\n\n$$E[X] = \\sum_x x\\,p(x)$$\n\n- Doğrusaldır",
            "",
            "- Aynı başlık altında devam eden sayfa",
            "# Teşekkürler",
        )
    )
    assert [(chunk.page, chunk.heading) for chunk in chunks] == [
        (1, ("Olasılık", "Hafta 3")),
        (2, ("Beklenen Değer",)),
        (3, ("Beklenen Değer", "Tanım")),
        (5, ("Beklenen Değer", "Tanım")),
        (6, ("Teşekkürler",)),
    ]
    assert chunks[1].text == "Beklenen Değer"
    assert chunks[2].text.startswith("Kesikli") and chunks[2].text.endswith("Doğrusaldır")


def test_empty_heading_is_findable_but_parent_headings_are_not_repeated(tmp_path):
    chunks = chunk_document(
        note(
            tmp_path,
            "# Türev\n\n## Boş\n\n## Dolu\n\n### **Zincir** [Kuralı](x.md)\n\nMetin.\n\n# Son",
        )
    )
    assert [(chunk.heading, chunk.text, chunk.lines) for chunk in chunks] == [
        (("Türev", "Boş"), "Boş", [3]),
        (("Türev", "Dolu", "Zincir Kuralı"), "Metin.", [9]),
        (("Son",), "Son", [11]),
    ]


def test_picture_only_heading_adds_nothing_to_the_path():
    chunks = chunk_document(pdf("# ![](logo.png)\n\nMetin.\n\n## ---\n\n## Konu\n\nDevam."))
    assert [(chunk.heading, chunk.text) for chunk in chunks] == [
        ((), "Metin."),
        (("Konu",), "Devam."),
    ]


def test_text_that_became_a_heading_is_found_but_not_repeated():
    """As in files whose line breaks were lost. Every chunk below would carry the whole text."""
    text = "# " + " ".join([SENTENCE] * 40)
    chunks = chunk_document(pdf(f"{text}\n\n## Konu\n\nMetin."))
    assert " ".join(chunk.text for chunk in chunks) == f"{text} Metin."
    assert {chunk.heading for chunk in chunks} == {(), ("Konu",)}


def test_long_paragraph_is_cut_between_sentences():
    text = " ".join([SENTENCE] * 40)
    chunks = chunk_document(pdf(text))
    assert " ".join(chunk.text for chunk in chunks) == text
    for chunk in chunks:
        assert chunk.text.startswith("Osmanlı") and chunk.text.endswith("etkiledi.")
        assert TARGET * 0.7 < len(chunk.text) < TARGET * 1.3


def test_paragraph_within_the_limit_stays_whole():
    paragraph = " ".join([SENTENCE] * 14)
    assert TARGET < len(paragraph) < LIMIT
    chunks = chunk_document(pdf(f"{paragraph}\n\n{paragraph}"))
    assert [chunk.text for chunk in chunks] == [paragraph, paragraph]


@pytest.mark.parametrize("mark", ["-", "1.", "•"])
def test_list_is_cut_between_its_main_items(mark):
    item = f"{mark} {SENTENCE} {SENTENCE}\n  - {SENTENCE}\n  - {SENTENCE}"
    chunks = chunk_document(pdf("Maddeler:\n" + "\n".join([item] * 10)))
    assert len(chunks) > 3
    assert all(chunk.text.startswith(f"{mark} ") for chunk in chunks[1:])


def test_long_item_is_cut_between_its_own_items():
    item = f"  - {SENTENCE} {SENTENCE}"
    chunks = chunk_document(pdf("- Nedenler\n" + "\n".join([item] * 20)))
    assert len(chunks) > 3
    assert all(chunk.text.startswith("  - ") for chunk in chunks[1:])


@pytest.mark.parametrize(
    "block",
    [
        "| Yıl | Olay |\n| --- | --- |\n" + "\n".join(f"| {y} | {SENTENCE} |" for y in range(40)),
        "```\n" + "\n\n".join([SENTENCE] * 40) + "\n# yorum\n```",
        "$$\n" + "\\\\\n".join(["a_{ij} = \\frac{1}{2}"] * 200) + "\n$$",
    ],
    ids=["table", "code", "formula"],
)
def test_long_solid_block_stays_whole_and_keeps_its_caption(block):
    caption = "Tablo 1. Önemli olaylar:"
    text = " ".join([SENTENCE] * 8)
    chunks = chunk_document(pdf(f"# Olaylar\n\n{caption}\n\n{block}\n\n{text}"))
    assert [chunk.text for chunk in chunks] == [f"{caption}\n\n{block}", text]
    assert {chunk.heading for chunk in chunks} == {("Olaylar",)}
    source = f"{block}\n\nKaynak: TÜİK."
    assert [chunk.text for chunk in chunk_document(pdf(source))] == [source]


def test_text_without_punctuation_respects_the_limit():
    index = "\n".join(f"terim{number} açıklama" for number in range(400))
    chunks = chunk_document(pdf(index, "kelime " * 900))
    assert all(len(chunk.text) <= LIMIT for chunk in chunks)
    assert all(re.fullmatch(r"(terim\d+ açıklama\n?)+", c.text) for c in chunks if c.page == 1)


def test_endless_word_is_neither_cut_nor_lost():
    assert [chunk.text for chunk in chunk_document(pdf("x" * 5000))] == ["x" * 5000]


def test_document_without_text_has_no_chunks(tmp_path):
    assert chunk_document(pdf("", "\n\n", "---")) == []
    assert chunk_document(note(tmp_path, "---\ntitle: Boş\n---\n")) == []

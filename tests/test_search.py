"""Finding, ranking and quoting. test_search_quality.py measures the ranking on real notes."""

import random
import re
import time
from itertools import pairwise

import pytest

from notdizin.models import Chunk, Document, Page
from notdizin.search import missing, search, suggest
from notdizin.store import Store


@pytest.fixture
def store(tmp_path):
    """An index with some unrelated notes: the ranking needs to know which words are rare."""
    with Store(tmp_path / "index.db") as opened:
        texts = [f"Bahçedeki {n}. fidan sulandı, toprağı gübrelendi." for n in range(30)]
        save(opened, "bahce.md", *texts, heading="Bahçe işleri")
        yield opened


def save(store, path, *texts, heading="Notlar", title="Ders notu", tags=()):
    """Save a document with one chunk per text. ``(heading, text)`` or ``(page, text)`` is fine."""
    chunks = []
    for number, text in enumerate(texts):
        place, text = text if isinstance(text, tuple) else (heading, text)
        page = place if isinstance(place, int) else None
        lines = None if page else [10 * number + 2 * n + 1 for n in range(text.count("\n") + 1)]
        chunks.append(Chunk(number, (heading if page else place,), text, page, lines))
    document = Document(title, path.rpartition(".")[2], [Page(None, "")], list(tags))
    course = path.partition("/")[0] if "/" in path else ""
    details = {"course": course, "sha256": "0", "size": 1, "mtime_ns": 1, "candidates": {}}
    store.save_document(path, document, chunks, **details)


def texts(hits):
    return [hit.chunk.text for hit in hits]


def marked(snippet):
    return re.findall("\x02(.*?)\x03", snippet)


def unmarked(snippet):
    return snippet.replace("\x02", "").replace("\x03", "")


# --- Finding -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("query", "text"),
    [
        ("olasılık", "Koşullu olasılığın tanımı"),
        ("olasılığın", "Toplam olasılık"),
        ("kitap", "Ders kitabının sonu"),
        ("farkı", "Aradaki fark nedir"),
        ("veri yapısı", "Veri yapıları"),
        ("alanların hesabı", "alan hesaplama"),
        ("metni", "Metin türleri"),
        ("metin", "Metnin ögeleri"),
        ("resim", "Resmi inceleyin"),
        ("kanın grubu", "Dört kan grubu vardır"),
        ("açısını", "Ölçülen açı"),
        ("genlerin tanımı", "Gen: kalıtım birimi, tanım"),
        ("kap basıncı", "Kabın dibindeki basınç"),
        ("kabın dibi", "Kap, dip"),
        ("tıp tarihi", "Tıbbın tarihi"),
        ("zıddı", "Anlamca zıt sözcükler"),
        ("ret kararı", "Davanın reddine karar verildi"),
        ("uçlardaki", "Fiyat uçlarda oynar"),
        ("kullanmaktadır", "Kullanma kılavuzu"),
        ("edilmektedir", "Kabul edilmez"),
        ("şekil 3.2'deki", "Şekil 3.2 Su döngüsü"),
        ("9,81 ivmesi", "Yerçekimi ivmesi 9,81m/s² alınır"),
        ("85,40", "Kişi başı fiyat: ₺85,40"),
        ("99.7", "Verilerin yüzde 99,7 kadarı"),
        ("(2026-10-07)", "Sınav: 2026-10-07 saat 10"),
        ("TÜREVİN", "ikinci türev"),
        ("ışık hızı", "ISIK HIZI"),
        ("isik hizi", "Işığın hızı"),
        ("Bayes'in teoremi", "Bayes teoremi"),
        ("Bayes teoremi", "Bayes’in teoremi"),
        ("l'hopital", "L’Hôpital kuralı"),
        ("queues", "a queue of people"),
        ("tu\u0308rev", "Türev"),  # typed on a Mac, letter and dots are two characters
        ("H2O", "h2o molekülü"),
        ("TCP/IP", "TCP ve IP"),
        ("türev ile integral nedir?", "Türev, integral"),
        ("ne nasıl", "Ne ve nasıl"),  # nothing but stop words
    ],
)
def test_finds_other_inflections_and_spellings(store, query, text):
    save(store, "not.md", text)

    [hit] = search(store, query)

    assert hit.chunk.text == text
    assert hit.score >= 1
    assert marked(hit.snippet)
    assert suggest(store, query) is None


@pytest.mark.parametrize(
    ("query", "text"),
    [
        ("t dağılımı", "Test sonuçlarının dağılımı"),
        ("12", "Yıl 2012, sayfa 123"),
        ("ile", "İletişim ağları"),
        ("türü", "Türevin tanımı"),
        ("kanın", "Kanal açma yöntemi"),  # kan is only looked for as a whole word
        ("hastane", "She has finished the work"),
        ("yapısı", "Önce özeti yap, sonra soruları çöz"),
        ("dünya", "Dün birinci ünite bitti"),
        ("9,81", "Ölçülen değer 9,812 oldu"),
        ("sık görülen", "Sigorta şirketinde görülen"),
        ("net", "Bunun nedeni"),
        ("kap", "Kabul edilen kabuk kuramı"),
        ("kabın", "Kapıyı açan kapalı devre"),
        ("tıbbi", "İkinci tip hata"),
        ("tablo 4.15", "Tablo 4, satır 15"),
        ("2026-10-07", "2026-12-10, 07"),
        ("L'Hôpital", "L harfi"),
        ('"limit teoremi"', "Teoremi limit ile kanıtla"),
        ('"limit teoremi"', "Limit teoreminin kanıtı"),
        ("limit -türev", "Limit ve türevin tanımı"),
        ('limit -"tek taraflı"', "Tek taraflı limit"),
        ("-türev", "Limit"),
        ('"" - " "', "Limit"),
        ("!? … ()", "Limit"),
        ("", "Limit"),
    ],
)
def test_does_not_find(store, query, text):
    save(store, "not.md", text)
    save(store, "diğer.md", "t, 12")

    assert text not in texts(hit for hit in search(store, query) if hit.score >= 1)


def test_a_minus_inside_a_word_does_not_exclude(store):
    save(store, "not.md", "Newton-Leibniz formülü", "Leibniz kuralı", "Newton yöntemi")

    assert len(search(store, "Newton-Leibniz")) == 3
    assert texts(search(store, "leibniz -newton")) == ["Leibniz kuralı"]
    assert texts(search(store, "newton -Newton-Leibniz")) == ["Newton yöntemi"]


def test_a_minus_excludes_nothing_but_the_word(store):
    save(store, "not.md", "Kartla ödeme POS cihazıyla alınır", "Ödeme postayla gelir")

    assert texts(search(store, "ödeme -posta")) == ["Kartla ödeme POS cihazıyla alınır"]


def test_a_phrase_is_required_and_the_words_around_it_are_not(store):
    save(store, "not.md", "Merkezi limit teoremi", "Limit teoremi", "Merkezi sinir sistemi")

    assert texts(search(store, '"merkezi limit" ispatı')) == ["Merkezi limit teoremi"]
    assert texts(search(store, "“merkezi limit” teoremi")) == ["Merkezi limit teoremi"]
    assert search(store, '"olmayan ifade" limit') == []


def test_a_short_word_is_not_taken_for_an_inflected_shorter_one(store):
    save(store, "not.md", "Önce yap, sonra bırak", "Verinin yapısı")

    assert texts(search(store, "yapı")) == ["Verinin yapısı"]


def test_a_number_is_found_with_and_without_a_unit_behind_it(store):
    found = ["Yerçekimi ivmesi 9,81 alınır", "İvme 9,81m/s² olur"]
    save(store, "not.md", *found, "Ölçülen ivme 9,812 oldu")

    assert sorted(texts(search(store, "9,81"))) == sorted(found)


def test_a_number_that_does_not_occur_is_not_required(store):
    save(store, "not.md", "Birinci Dünya Savaşı'nın nedenleri")

    assert len(search(store, "1914-1918 savaş nedenleri")) == 1
    assert search(store, '"1914-1918" savaş nedenleri') == []


def test_the_line_of_the_match_is_cited(store):
    save(store, "a.md", "Giriş.\n\n- Simetri: kuyruk kısa\n- Sağ **kuyruk**, simetri yok\n\nSon.")
    save(store, "b.pdf", (4, "Giriş.\n\nSağ kuyruk ve simetri"))
    save(store, "c.md", "Yalnızca başlığı uyan metin\nİkinci satır", heading="Sağ kuyruk simetri")

    places = {hit.citation.path: hit.citation for hit in search(store, "sağ kuyruk simetri")}

    assert (places["a.md"].line, places["a.md"].page) == (7, None)  # the fourth line of the text
    assert (places["b.pdf"].line, places["b.pdf"].page) == (None, 4)
    assert places["c.md"].line == 1


def test_filters(store):
    save(store, "analiz/türev.md", "Türev kuralları", tags=["teğet"])
    save(store, "fizik/hız.pdf", (1, "Konumun türevi hızdır"))

    def paths(**filters):
        return {hit.chunk.citation.path for hit in search(store, "türev kural", **filters)}

    assert paths() == {"analiz/türev.md", "fizik/hız.pdf"}
    assert paths(course="Fizik") == {"fizik/hız.pdf"}
    assert paths(topic="teğet") == {"analiz/türev.md"}
    assert paths(kind="pdf") == {"fizik/hız.pdf"}
    assert paths(path="analiz/türev.md") == {"analiz/türev.md"}
    # a word that only another course has is no spelling mistake
    assert search(store, "kural", course="fizik") == []


def test_limit(store):
    save(store, "not.md", *(f"Türev örneği {n}" for n in range(80)), heading="Türev")

    assert len(search(store, "türev", limit=1)) == 1
    assert len(search(store, "türev", limit=75)) == 75
    assert search(store, "türev", limit=0) == []


def test_empty_index(tmp_path):
    with Store(tmp_path / "index.db") as store:
        assert search(store, "türev") == []
        assert suggest(store, "türev") is None


# --- Ranking -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("query", "better", "worse"),
    [
        # all words before some words
        ("limit teoremi", "Teoremi limit ile yazarız", "Limit, limit ve yine limit"),
        # the typed form before other forms, and these before other words
        ("türev", "Burada türev var", "Burada türevi var"),
        ("süresi", "Bekleme süreleri uzun", "Bekleyen süreçler uzun"),
        # the typed letters before similar ones
        ("diş", "Burada diş var", "Burada dış var"),
        ("dış", "Burada dış var", "Burada diş var"),
        ("açının", "Bir açı çizilir", "Bir acı duyulur"),
        ("SUT", "Fiyatı SUT belirler", "Sütü, sütü ve yine sütü"),
        ("2,75", "Ölçümlerin ortalaması 2.75 metre çıktı", "2 + 75, 2 + 75"),
        # words side by side before words far apart
        (
            "etkin süre",
            "Önce giriş. Sonra etkin süre. En son hesap ve sonuç yazılır.",
            "Önce etkin giriş. Sonra. En son hesap ve sonuç yazılır. Süre.",
        ),
        (
            "etkin süre",
            "Önce giriş. Sonra etkin süre. En son hesap ve sonuç yazılır.",
            "Önce etkin etkin giriş. Sonra. En son hesap ve sonuç yazılır. Süre.",
        ),
        # a definition before a mention
        ("mutex", "- **Mutex:** tek anahtarlı kilit", "- Tek anahtarlı kilit: mutex"),
        ("mutex", "Buna **mutex** deniyor, kilittir", "Buna göre mutex deniyor, kilittir"),
        # a topic before the verb of the question
        ("MMU ne işe yarar", "MMU adres çevirir", "Yaramaz bir işe yarar bulma işi"),
    ],
)
def test_order(store, query, better, worse):
    for path, notes in (("a.md", [better, worse]), ("b.md", [worse, better])):
        save(store, path, *notes)
        assert texts(search(store, query, path=path))[0] == better


def test_a_section_about_the_query_comes_first(store):
    headings = ["3.2 Zincir kuralı", "Zincir kuralı örnekleri", "Türev alma kuralları", "Kaynaklar"]
    save(store, "not.md", *((heading, "Zincir kuralı budur.") for heading in reversed(headings)))

    hits = search(store, "zincir kuralı")

    assert [hit.chunk.citation.heading[0] for hit in hits] == headings


def test_scores_tell_complete_hits_from_partial_ones(store):
    save(store, "not.md", "Limit teoremi", "Limit tanımı", "Pisagor teoremi")

    hits = search(store, "limit teoremi")

    assert [hit.score >= 1 for hit in hits] == [True, False, False]
    assert all(a.score >= b.score for a, b in pairwise(hits))


def test_one_page_does_not_take_all_places(store):
    page = [(1, f"Limit {word}") for word in ("bir", "iki", "üç", "dört", "beş")]
    save(store, "limit.pdf", *page, heading="Limit")
    save(store, "diğer.md", "Ayrıca bakınız: tek taraflı limit ve süreklilik")

    pages = [hit.chunk.citation.page for hit in search(store, "limit")]

    assert pages == [1, 1, 1, None, 1, 1]


# --- Snippets ------------------------------------------------------------------------------------


def snippet(store, query, text):
    save(store, "not.md", text)
    return search(store, query, path="not.md")[0].snippet


def test_snippet_is_readable_text_with_whole_words_marked(store):
    text = (
        "## Kurallar\n> **Zincir kuralının** _özeti_, bkz. [ders 3](ders3.md) ve `f(g(x))`\n\n"
        "$$\nf'(x) = \\frac{1}{2}\n$$\n\n| Kural | Türev |\n|---|:---:|\n| zincir | $x^2$ |\n\n"
        "```python\nprint(x)\n```\n\n---\n- [x] bitti"
    )

    assert snippet(store, "zincir kural", text) == (
        "\x02Kurallar\x03 \x02Zincir\x03 \x02kuralının\x03 özeti, bkz. ders 3 ve f(g(x)) … "
        "• \x02Kural\x03 | Türev • \x02zincir\x03 | x^2 print(x) • bitti"
    )


def test_snippet_shows_the_place_where_the_words_meet(store):
    filler = "Bu cümlede aranan şey yok, sadece yer kaplıyor. " * 20
    text = f"Teorem önemlidir. {filler}İşte limit teoremi budur. {filler}Limit biter. {filler}"

    found = snippet(store, "limit teorem", text)

    assert marked(found) == ["limit", "teoremi"]
    assert re.match("…[A-ZİÖÜÇŞ]", found) and found.endswith("…")  # starts with a sentence
    assert unmarked(found).strip("…") in text
    assert 180 <= len(unmarked(found)) <= 242


def test_snippet_starts_at_the_beginning_if_the_match_is_near(store):
    text = "Türevin dördüncü kuralı budur. Zincir kuralı iç içe işlevler içindir. " + "Örnek. " * 60

    assert unmarked(snippet(store, "zincir kuralı", text)).startswith("Türevin dördüncü kuralı")


def test_snippet_without_spaces_or_sentences_is_still_short(store):
    for text in ("x" * 900 + " limit " + "y" * 900, "a,limit," * 300, "limit" + "z" * 900):
        assert len(unmarked(snippet(store, "limit*", text))) <= 242


def test_snippet_of_a_text_with_a_very_long_rule(store):
    rule = 1000 * " " + 50_000 * "-" + 50_000 * " " + "x"
    started = time.perf_counter()
    assert marked(snippet(store, "limit", f"limit\n{rule}")) == ["limit"]
    assert time.perf_counter() - started < 2


def test_snippet_marks_a_phrase_as_one_and_only_the_best_form(store):
    assert marked(snippet(store, '"limit teoremi"', "Limit\nteoremi ile limit")) == [
        "Limit teoremi"
    ]
    assert marked(snippet(store, "süresi", "Süreç, bekleme süresi ve süreler")) == [
        "süresi",
        "süreler",
    ]


def test_snippet_of_a_hit_in_the_heading_is_the_beginning(store):
    save(store, "not.md", ("Pisagor teoremi", "Dik üçgende kenarlar arasındaki bağıntı. " * 20))

    [hit] = search(store, "pisagor")

    assert hit.snippet.startswith("Dik üçgende") and not marked(hit.snippet)


# --- Spelling mistakes ---------------------------------------------------------------------------


@pytest.fixture
def notes(store):
    save(
        store,
        "not.md",
        ("Merkezi Limit Teoremi", "Merkezi limit teoremi örneklem ortalamasını anlatır."),
        ("Hash Table", "A hash table stores key-value pairs. If two keys collide, it probes."),
        ("OLASILIK AĞACI", "Ağaç dolaşma yolları. Dallar çarpılır."),
        ("INFORMATION GAIN", "It is the difference of two entropies."),
        *(("Alıştırmalar", f"lim x, soru {n}") for n in range(9)),
    )
    return store


@pytest.mark.parametrize(
    ("query", "correct"),
    [
        ("merkezi limt teoremi", "merkezi limit teoremi"),
        ("limt", "lim"),  # without other words the most frequent one is the best guess
        ("entropies limt", "entropies lim"),  # also if none of them stands with the other words
        ("Merkezi (limti) -ağaç", "Merkezi (limit) -ağaç"),
        ("olaslık ağacı", "olasılık ağacı"),
        ("infromation gain", "information gain"),
        ("key vlaue", "key value"),
        ("hashtable", "hash table"),
        ('"merkezi limti" teorem', '"merkezi limit" teorem'),
    ],
)
def test_corrects_a_spelling_mistake(notes, query, correct):
    assert suggest(notes, query) == correct
    assert suggest(notes, correct) is None
    assert texts(search(notes, query)) == texts(search(notes, correct)) != []


@pytest.mark.parametrize("query", ["kuantum", "xqzwv", "merkezi ağaç", "dolaşılması", "a1b2"])
def test_does_not_correct_what_is_not_a_mistake(notes, query):
    assert suggest(notes, query) is None


def test_does_not_correct_to_a_word_that_is_ignored(store):
    save(store, "not.md", "Entropi nedir ve aynı sonucu verir mi")

    assert suggest(store, "nehir") is suggest(store, "ayna nehir") is None
    assert search(store, "nehir") == []
    assert suggest(store, "entropi nedri") == "entropi nedir"


def test_corrects_to_a_word_with_a_lone_accent(store):
    save(store, "not.md", "Bir kub\N{COMBINING MACRON}it iki durumludur")

    assert suggest(store, "kubt") == "kubit"
    assert len(search(store, "kubt")) == 1


def test_a_correction_keeps_the_letters_of_a_foreign_name(store):
    save(
        store, "not.md", "BEVERIDGE modeli, sosyal güvenliği vergilerle karşılar ve herkesi kapsar"
    )

    assert suggest(store, "beverige modeli") == "beveridge modeli"


def test_an_ending_that_does_not_occur_is_ignored(notes):
    [hit] = search(notes, "ağacın dolaşılması")

    assert hit.score >= 1
    assert marked(hit.snippet) == ["Ağaç", "dolaşma"]


def test_only_endings_are_ignored(store):
    """ "Fotosentez" begins like "fotosunu", but the rest of it is no ending."""
    save(store, "not.md", "Öğrenciler fotosunu yükledi", "Fotoğrafı inceleyin")

    assert search(store, "fotosentez") == []
    assert missing(store, "fotosentez") == ["fotosentez"]


def test_a_word_that_does_not_occur_makes_all_hits_partial(notes):
    [hit] = search(notes, "entropies xqzwv")

    assert hit.chunk.citation.heading == ("INFORMATION GAIN",)
    assert hit.score < 1
    assert search(notes, "xqzwv") == []


def test_missing_words(notes):
    assert missing(notes, "entropies xqzwv") == ["xqzwv"]
    assert missing(notes, '"merkezi ağaç" limit') == ["merkezi ağaç"]
    assert missing(notes, "ağacın dolaşılması") == missing(notes, "") == []


# --- Strange input -------------------------------------------------------------------------------

STRANGE = [
    '"', '""', '"""', '"a', 'a"b"c', "'", "*", "a*", "-", "--a", "- a", "-a", '-"', '-"a b"',
    "AND", "OR OR", "NOT a", "a NOT", "NEAR(a b, 5)", "a AND (b OR", ")(", "^a", "{a b}: c", "a+b",
    "title: a", "title : türev", "a:b", "\\", "%", "_", "a_b", "a; DROP TABLE chunks;--",
    "\x00", "a\x00b", "\x02a\x03", "\n\t", "\N{ZERO WIDTH SPACE}", "\N{COMBINING ACUTE ACCENT}",
    "e\N{COMBINING ACUTE ACCENT}", "\ud800", "a\udcffb", "😀", "türev 😀", "İ", "ı", "ß", "ﬁ", "x²",
    "½", "٣", "漢字", "한국어", "ا ب", "ve", "ve ile", "’", "a’b", "L’", "…",
]  # fmt: skip


@pytest.mark.parametrize("query", STRANGE)
def test_strange_queries_are_harmless(notes, query):
    for hit in search(notes, query):
        assert re.fullmatch("([^\x02\x03]|\x02[^\x02\x03]+\x03)*", hit.snippet)
    suggest(notes, query)


def test_random_queries_are_harmless(notes):
    chance = random.Random(1)
    parts = [*STRANGE, "limit", "limt", "teoremi", "hash", " ", " ", " ", '"', "-"]
    for _ in range(80):
        query = "".join(chance.choices(parts, k=chance.randint(2, 8)))
        search(notes, query)
        suggest(notes, query)


@pytest.mark.parametrize(
    "part", ["a", "limit ", "a ", "-a ", '"', '"a" ', "x'", "ğ", "(", "ve ", "1"]
)
def test_very_long_queries_are_cut(notes, part):
    started = time.perf_counter()
    search(notes, part * 10_000)
    suggest(notes, part * 10_000)
    assert time.perf_counter() - started < 2

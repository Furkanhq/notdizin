import pytest

from notdizin.text import (
    detect_language,
    fold,
    is_stopword,
    search_forms,
    split_sentences,
    tr_lower,
    words,
)


def test_turkish_lower_case():
    assert tr_lower("IŞIK İntegral") == "ışık integral"


def test_fold_is_keyboard_independent_and_keeps_length():
    assert fold("IŞIK") == fold("ışık") == fold("isik") == "isik"
    text = "İĞNE Çöğür kâğıt ﬁ ß Δx → ∑ 😀"
    assert len(fold(text)) == len(text)


def test_digits_above_and_below_the_line_are_digits():
    assert fold("H₂O x²") == "h2o x2"


def test_words_drop_apostrophe_suffix():
    text = "Euler'in formülü, Türkiye’nin 3 ili, X'lerin"
    assert words(text) == ["Euler", "formülü", "Türkiye", "3", "ili", "X"]
    assert words("L'Hôpital'in kuralı, d’Alembert") == ["Hôpital", "kuralı", "Alembert"]


@pytest.mark.parametrize(
    ("query", "indexed"),
    [
        ("türev", "türevlerinin"),
        ("türevlerin", "türev"),
        ("fonksiyonlar", "fonksiyonu"),
        ("fonksiyon", "fonksiyonların"),
        ("dağılımlar", "dağılımı"),
        ("olasılık", "olasılığı"),
        ("kitap", "kitabın"),
        ("turevi", "türevin"),
        ("yapısı", "yapılar"),
        ("alanların", "alan"),
        ("enzimlerin", "enzim"),
        ("derivatives", "derivative"),
        ("OLASILIK", "olasılıklar"),
    ],
)
def test_query_forms_reach_other_inflections(query, indexed):
    exact, prefixes = search_forms(query)
    target = fold(indexed)
    assert target == exact or any(target.startswith(p) for p in prefixes)


def test_sentences_respect_ordinals_and_abbreviations():
    text = (
        "19. yüzyılda Prof. Dr. Cauchy limiti tanımladı. "
        "Örn. Şekil 2’ye bakın! Sonuç doğru mu? Evet."
    )
    assert split_sentences(text) == [
        "19. yüzyılda Prof. Dr. Cauchy limiti tanımladı.",
        "Örn. Şekil 2’ye bakın!",
        "Sonuç doğru mu?",
        "Evet.",
    ]


def test_sentences_that_start_or_end_unusually():
    text = "Ocağı II. Mahmud kaldırdı. `heapq` yığın tutar. $x$ bir sayıdır. **Kilit** önemlidir."
    assert split_sentences(text) == [
        "Ocağı II. Mahmud kaldırdı.",
        "`heapq` yığın tutar.",
        "$x$ bir sayıdır.",
        "**Kilit** önemlidir.",
    ]


def test_language_and_stopwords():
    assert detect_language("Bir fonksiyonun türevi, o noktadaki değişim oranıdır.") == "tr"
    assert (
        detect_language("The derivative of a function is the rate of change at that point.") == "en"
    )
    assert is_stopword("İçin") and is_stopword("The") and not is_stopword("türev")

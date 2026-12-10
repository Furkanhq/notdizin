import json
import random
import time

import pytest

from notdizin.models import Chunk
from notdizin.text import fold
from notdizin.topics import assign_topics, chunk_mentions, extract_candidates, topic_key


def note(title, *sections):
    """Candidates of one document, written as ``(heading, text)`` pairs."""
    chunks = [Chunk(i, (heading,), text) for i, (heading, text) in enumerate(sections)]
    return extract_candidates(title, chunks)


def labels(title, *sections):
    """Labels of a document that is alone in the index, strongest first."""
    return [label for label, _ in assign_topics({1: note(title, *sections)})[1]]


PROBABILITY = (
    "Olasılık Dersi 5. Hafta",
    (
        "Merkezi Limit Teoremi",
        "Merkezi limit teoremi, örneklem ortalamasının dağılımını verir. Örneklem büyüdükçe "
        "örneklem ortalaması normal dağılıma yaklaşır. Bu nedenle merkezi limit teoremi çok "
        "kullanılır. Merkezi Limit Teoremi'nin ispatı verilmeyecektir.",
    ),
    (
        "Büyük Sayılar Yasası",
        "Büyük sayılar yasası, örneklem ortalamasının beklenen değere yakınsadığını söyler. "
        "Normal dağılım burada gerekmez.",
    ),
    ("Örnek 1: Asansör", "Asansör 10 kişiliktir. Asansör dolu. Asansör kaç kg taşır? Asansör!"),
    ("Sonuç ve Özet", "Bu bölümde önemli tanımlar ve örnekler verildi. Haftaya sınav yapılacak."),
)


# --- topic_key and chunk_mentions -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("label", "inflections"),
    [
        ("türev", "Türevin|türevler|türevlerinden|TÜREV|turev"),
        ("zincir kuralı", "Zincir Kuralları|zincir kuralını|zincir kuralının"),
        ("ağaç", "ağacı|ağacın|ağaçlar|ağaçlarda"),
        ("olasılık", "olasılığı|olasılıklar|olasılığının"),
        ("hacim", "hacmi|hacminden|hacimler"),
        ("sinir ağı", "sinir ağları|sinir ağlarının|sinir ağında"),
        ("limit teoremi", "limit teoreminin|limit teoremleri"),
        ("su", "suyun|suda|suyu"),
        ("güneş", "güneşi|güneşin|güneşini|güneşte"),
        ("düzen", "düzeni|düzenin|düzeninde|düzenler"),
        ("Newton", "Newton'un|Newton’un|newtonun"),
        ("theory", "theories"),
        ("stack", "stacks"),
    ],
)
def test_inflections_share_a_key(label, inflections):
    keys = {form: topic_key(form) for form in inflections.split("|")}
    assert keys == dict.fromkeys(keys, topic_key(label))


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ("kanun", "kan"),
        ("ısı", "iş"),
        ("türev", "tür"),
        ("sayı", "sayfa"),
        ("varyans", "vardır"),
        ("olay", "olan"),
        ("katsayı", "kat"),
        ("düzen", "düzey"),
        ("güneş", "güney"),
        ("matris", "mat"),
        ("yazılım", "yazı"),
        ("anayasa", "ana"),
        ("normal dağılım", "dağılım"),
    ],
)
def test_different_topics_have_different_keys(one, other):
    assert topic_key(one) != topic_key(other)


def test_mentions_are_whole_words_in_any_inflection():
    text = fold("Bileşke Fonksiyonlar\nZincir kuralını kullanın. Kanunun hükmü Newton'a uyar.")
    assert chunk_mentions(text, "zincir kuralı")
    assert chunk_mentions(text, "fonksiyon")
    assert chunk_mentions(text, "newton")
    assert chunk_mentions(text, "kanun")
    assert not chunk_mentions(text, "kan")
    assert not chunk_mentions(text, "kural zinciri")
    assert not chunk_mentions(text, "")


# --- Labels of one document -----------------------------------------------------------------------


def test_a_student_recognises_the_note():
    found = labels(*PROBABILITY)
    assert found[0] == "merkezi limit teoremi"
    assert {"örneklem ortalaması", "büyük sayılar yasası", "normal dağılım"} <= set(found)


def test_long_term_replaces_its_parts():
    found = set(labels(*PROBABILITY))
    assert not found & {"limit", "teorem", "teoremi", "merkezi limit", "limit teoremi", "yasa"}


def test_word_that_is_also_used_alone_stays():
    found = labels(
        "Ağaçlar",
        ("İkili Arama Ağacı", "İkili arama ağacı sıralıdır. Bir ağaç boş olabilir."),
        ("Yükseklik", "Ağacın yüksekliği önemlidir. Her ağaç dengeli değildir. Ağaca bakın."),
    )
    assert {"ikili arama ağacı", "ağaç"} <= set(found)


@pytest.mark.parametrize(
    ("text", "label"),
    [
        ("Türevi bulun. Bir türev aldık. Türevler ve türevin işareti.", "türev"),
        ("Olasılığı bulun, olasılığın toplamı birdir.", "olasılık"),
        ("Cismin kütlesi ile cisme etki. Katı cisim ve katı cismin hareketi.", "katı cisim"),
        ("Matrisler ve matrislerin çarpımı.", "matrisler"),
        ("Interrupt gelince interrupt tablosu okunur.", "interrupt"),
        ("Dağın yamacı diktir. Dağlar yüksek, dağın zirvesi karlıdır.", "dağ"),
        ("Yanma tepkimesi hızlıdır. Her tepkimesi yazılır, tepkimesi ölçülür.", "tepkime"),
        ("İhtilal öncesi ve ihtilal. Fransız İhtilali ile Fransız İhtilali.", "fransız ihtilali"),
    ],
)
def test_labels_show_the_base_form(text, label):
    assert label in labels("Ders 1", ("Giriş", text))


def test_words_with_the_same_stem_keep_their_own_label():
    text = "Beş besin grubu vardır. Besinler enerji verir. Besinlerin beş türü var, beş gün."
    assert "besin" in labels("Ders 1", ("Giriş", text))


def test_acronyms_stay_and_shouted_headings_do_not():
    found = labels(
        "3. DNA VE PROTEİN SENTEZİ",
        ("TRANSKRİPSİYON", "DNA'dan mRNA yazılır. Transkripsiyon çekirdekte olur."),
        ("mRNA", "mRNA tek zincirlidir. Protein sentezi ribozomda olur."),
    )
    assert set(found) == {"DNA", "protein sentezi", "mRNA", "transkripsiyon"}


def test_foreign_name_in_capitals_is_spelled_as_in_the_text():
    text = "Durkheim'a göre intihar toplumsal bir olgudur. Kıymetli bir kaynak."
    found = labels("SOSYOLOJİ", ("DURKHEIM'IN İNTİHAR KURAMI", text), ("SINIRLILIKLAR", text))
    assert "durkheim'ın intihar kuramı" in found
    assert "sınırlılıklar" in found


def test_frame_words_verbs_and_exercises_are_not_topics():
    found = labels(
        "Hafta 3 - Giriş ve Tanımlar (2)",
        ("Örnek", "Bu örnekte türev alınır ve sonuç bulunur. Bu örnek önemlidir."),
        ("Sonuç", "Sonuç olarak sonuç bulunur. Derste türev alındı. Türev alınır ve bulunur."),
        ("Hatırlatma", "Geçen hafta türev tanımı verildi. Bu hafta türevin anlamı verilecek."),
        ("Örnek 4: Duvar kenarı", "Duvar boyunca duvar ve duvar; duvar, duvar ya da duvar."),
        ("Ders Notu Hakkında", "Dr. Öğr. Üyesi bu ders notunu, ders için hazırladı. Ders biter."),
    )
    assert found == ["türev", "duvar"]


@pytest.mark.parametrize(
    "noun",
    "baz hak açı gelir emek alacak altın besin yağ gecekondu kütleçekim mutasyon komedi".split(),
)
def test_nouns_that_look_like_verbs_or_fillers_are_topics(noun):
    assert labels(f"{noun.capitalize()} Konusu", (noun, f"Her {noun} farklıdır.")) == [noun]


@pytest.mark.parametrize(
    "word",
    "hemen daima yaygın basit önceki bulduk taşır geçerken olmadı mümkünse kJ a1b2c3d".split(),
)
def test_common_words_are_not_topics(word):
    text = f"Türev {word}. Bu türev {word} ve {word}; {word}, {word}. Bir türev daha."
    assert labels("Ders 1", ("Giriş", text)) == ["türev"]


@pytest.mark.parametrize(
    ("text", "terms"),
    [
        (
            "Bu derste {0} anlatılacak, {0} için sorular var.",
            "örnek uzay|sayfa tablosu|ipek yolu|tüzel kişi|bağlı liste|çift bağlı liste|t testi|"
            "ikinci dereceden denklemler|çok katlı integral|iki boyutlu dizi|uzaktan algılama|"
            "insan hakları|belirli integral|en kısa yol|kısa vadeli yabancı kaynaklar|"
            "çok biçimlilik|tahrik edici kuvvet|kanıta dayalı tıp|öz düzenleme|"
            "bilgisayar destekli öğretim yöntemleri",
        ),
        (
            "The {0} is used when we use the {0}.",
            "unit vector|null hypothesis|mean value theorem|law of large numbers|center of mass|"
            "integration by parts",
        ),
    ],
)
def test_terms_with_generic_words_are_found(text, terms):
    found = {term: labels("Ders 5", (term, text.format(term)))[:1] for term in terms.split("|")}
    assert found == {term: [term] for term in found}


def test_words_that_need_the_one_before_them_do_not_start_a_topic():
    text = "Proje tabanlı öğrenme kitapta yer alan metinler içindir. "
    found = labels("Ders 1", ("Proje Tabanlı Öğrenme", text * 3))
    assert set(found) == {"proje tabanlı öğrenme", "metinler"}


def test_heading_with_a_genitive_is_one_topic():
    text = "Teorem, türev ile integral arasında bağ kurar. Fonksiyonun değeri hesaplanır."
    found = labels("İntegral", ("2.1. Analizin Temel Teoremi", text), ("Fonksiyonun Değeri", text))
    assert "analizin temel teoremi" in found
    assert not {"temel teorem", "temel teoremi", "teorem"} & set(found)


def test_adjective_of_a_heading_stays_only_if_the_rest_needs_it():
    found = labels(
        "Ders 1",
        ("Genel Fotosentez", "Fotosentez ışıkla olur. Fotosentez için su gerekir."),
        ("Eş Zamanlılık Problemleri", "Bu bölümde örnekler var."),
    )
    assert set(found) == {"fotosentez", "eş zamanlılık problemleri"}


def test_note_without_headings_has_more_topics_than_its_title():
    found = labels(
        "Ceza Hukuku",
        (
            "",
            "Suç, kusurlu bir davranıştır. Kast, suçun bilerek işlenmesidir. Meşru savunmada ceza "
            "verilmez. Kast ile taksir farklıdır. Taksir dikkatsizliktir. Meşru savunma için "
            "saldırı gerekir.",
        ),
    )
    assert found[0] == "ceza hukuku"
    assert {"suç", "kast", "taksir", "meşru savunma"} <= set(found)


def test_code_formulas_and_links_are_ignored():
    found = labels(
        "Yığın",
        (
            "Yığın",
            "Yığın son gireni ilk çıkarır. Yığın için [kuyruk](kuyruk_dosyasi.md) notuna bakın.\n"
            "```python\nsayac = sayac + 1\nprint(sayac, sayac)\n```\n"
            "`liste` ve `liste` $alfa + alfa$ https://example.org/adres/adres 12x 12x λi λi",
        ),
    )
    assert found == ["yığın"]


def test_long_link_does_not_cut_its_text():
    url = "https://example.org/" + "a" * 100
    text = f"[kuyruk veri yapısı]({url}) ve [kuyruk veri yapısı]({url}) ![ekran resmi]({url})"
    assert labels("Ders 1", ("Giriş", text)) == ["kuyruk veri yapısı"]


def test_title_page_is_not_a_topic():
    found = labels(
        "10. Sınıf Biyoloji Ders Notları",
        ("KIYI ÜNİVERSİTESİ", "Fen Fakültesi"),
        ("Dr. Öğr. Üyesi Ayşe YILMAZ", "ayse@example.org"),
        ("2023-2024 Güz Dönemi", "BIO101"),
        ("Hücre Zarı", "Hücre zarı seçici geçirgendir. Hücre zarından su geçer."),
    )
    assert found == ["hücre zarı", "biyoloji"]


def test_lines_of_a_slide_are_separate_phrases():
    slide = "Normalizasyon Nedir\nVeri Tekrarı\nGüncelleme Anomalisi\nFonksiyonel Bağımlılık"
    found = labels("slayt", ("", slide), ("", slide))
    assert "fonksiyonel bağımlılık" in found
    assert not [label for label in found if "tekrarı güncelleme" in label or "nedir" in label]


def test_file_name_as_title():
    sections = ("", "Kalıtım ve kalıtımın yasaları. Kalıtım genlerle olur.")
    assert labels("kalitim-ve-genetik", sections)[0] == "kalıtım"
    assert labels("hafta3_slayt_v2 (1)", sections)[0] == "kalıtım"
    assert labels("Bio101_102 final", sections) == ["kalıtım"]


def test_english_note():
    found = labels(
        "Lecture 4: Dynamic Programming",
        ("Memoization", "Memoization stores the results of subproblems. Use memoization."),
        ("Optimal Substructure", "The problem has an optimal substructure. It stores the results."),
        ("The Rate of Change", "The rate of change is low."),
    )
    assert found[0] == "dynamic programming"
    assert set(found[1:]) == {"memoization", "optimal substructure", "rate of change"}


def test_english_verbs_and_adjectives_are_not_topics():
    text = (
        "We rotate the disk and you rotate a wheel. The disk is slippery. It is slippery here. "
        "Must something rotate? The wheel can rotate. Everybody sees the wheel, the disk."
    )
    assert set(labels("Notes", ("", text))) == {"wheel", "disk"}


def test_english_noun_after_to():
    """ "To" does not make a verb: "exposure to radiation"."""
    found = labels(
        "Safety in the laboratory",
        ("", "The response of the body to radiation depends on the dose."),
        ("", "Workers are exposed to radiation. Long exposure to radiation is harmful."),
        ("", "Children are sensitive to radiation."),
    )
    assert "radiation" in found


def test_turkish_name_in_an_english_note():
    text = "The İznik study and the İznik test: they are about the İznik of readers. "
    assert "iznik" in " ".join(labels("The İznik Study", ("", text * 3))).split()


@pytest.mark.parametrize("text", ["", "   \n", "12 % 3.4 x", "```\nprint(1)\n```"])
def test_document_without_words_has_no_topics(text):
    candidates = note("12", ("", text))
    assert candidates == {}
    assert assign_topics({1: candidates, 2: note(*PROBABILITY)})[1] == []


@pytest.mark.parametrize("text", ["a", "lar", "a-", "[", "![", "<a ", "a ", "ab cd ", "AB\n", "1."])
def test_hostile_text_is_not_slow(text):
    start = time.process_time()
    note(text * 5000, (text * 5000, text * 20_000))
    assert time.process_time() - start < 3


# --- Labels of several documents ------------------------------------------------------------------


def test_candidates_survive_json():
    candidates = note(*PROBABILITY)
    stored = json.loads(json.dumps(candidates))
    assert assign_topics({1: stored}) == assign_topics({1: candidates})


def test_weights_are_relative_to_the_best_topic():
    topics = assign_topics({1: note(*PROBABILITY)}, per_document=3)[1]
    weights = [weight for _, weight in topics]
    assert len(topics) == 3
    assert weights[0] == 1.0
    assert weights == sorted(weights, reverse=True)
    assert all(0 < weight <= 1 for weight in weights)


def test_topic_has_the_same_label_everywhere():
    documents = {
        1: note("Sinir Ağları", ("", "Sinir ağlarının eğitimi. Sinir ağları öğrenir.")),
        2: note("Derin Öğrenme", ("Sinir Ağı", "Bir sinir ağı kurulur. Sinir ağını eğitin.")),
        3: note("Görüntü İşleme", ("Sinir Ağlarıyla Sınıflandırma", "Sinir ağı katmanlıdır.")),
    }
    for topics in assign_topics(documents).values():
        assert "sinir ağı" in [label for label, _ in topics]


def test_plural_with_case_ending_alone():
    text = "Maden işçilerine ödeme yapılır."
    found = labels("Ders 1", ("Maden İşçilerine Ödeme", text))
    assert "maden işçileri" in found


def test_label_shows_the_base_form_if_any_document_has_it():
    documents = {
        1: note("Ders 3", ("", "Küme elemanı, küme farkı ve küme boyutu. Küme işlemi yapılır.")),
        2: note("Graf", ("", "Kenarlar kümesi, düğümler ve kümesi. Sonlu kümesi, boş kümesi.")),
    }
    found = assign_topics(documents)
    assert "küme" in [label for label, _ in found[1]]
    assert "küme" in [label for label, _ in found[2]]


def test_order_of_documents_does_not_matter():
    documents = {i: note(f"Konu {i}", *PROBABILITY[i:]) for i in range(1, 5)}
    backwards = dict(reversed(documents.items()))
    assert assign_topics(backwards) == assign_topics(documents)


def test_text_that_is_in_most_documents_is_not_a_topic():
    subjects = "Türev İntegral Matris Vektör Olasılık Graf".split()
    documents = {
        i: note(
            "Mühendislik Matematiği",
            ("Mühendislik Matematiği", "Ayşe Yılmaz anlatır. Ayşe Yılmaz, oda 214."),
            (subject, f"{subject} konusu. Her {subject} için bir {subject} vardır."),
            *([("Determinant", "Determinant ve determinant.")] if i < 2 else []),
        )
        for i, subject in enumerate(subjects)
    }
    topics = {i: [label for label, _ in found] for i, found in assign_topics(documents).items()}
    assert topics[0] == ["türev", "determinant"]
    assert topics[5] == ["graf"]


def test_copies_of_one_note_keep_their_topics():
    documents = dict.fromkeys(range(6), note(*PROBABILITY))
    assert all(
        found[0][0] == "merkezi limit teoremi" for found in assign_topics(documents).values()
    )


def test_two_thousand_documents_in_five_seconds():
    rng = random.Random(1)
    words = [f"{a}{b}{c}" for a in "bcdfgk" for b in ("alma", "erne", "ister") for c in "klmnprst"]
    pool = []
    for _ in range(5000):
        label = " ".join(rng.sample(words, rng.choice((1, 2, 3))))
        phrase = {"n": 3.5, "h": rng.randint(0, 4), "f": {label: 2, f"{label}ler": 1}}
        pool.append((topic_key(label), phrase))
    documents = {i: dict(rng.sample(pool, 150)) for i in range(2000)}
    start = time.process_time()
    assert len(assign_topics(documents)) == 2000
    assert time.process_time() - start < 5

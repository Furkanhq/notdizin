"""Turkish-aware text helpers shared by indexing, search, tagging and summarising.

The search index stores *folded* text: lower case, without diacritics. ``IŞIK``, ``ışık`` and
``isik`` all become ``isik``, so notes are found no matter which keyboard the query was typed on.
Folding keeps the string length, so an offset in folded text is valid in the original text too.
"""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

import snowballstemmer

_TR_LOWER = str.maketrans({"I": "ı", "İ": "i"})
_FOLD_SPECIAL = {"ı": "i", "ø": "o", "ł": "l", "đ": "d", "’": "'", "ʼ": "'"}
_WORD = re.compile(r"[^\W_]+", re.UNICODE)
_SUFFIX = re.compile(r"(?<=\w)['’ʼ][^\W\d_]+", re.UNICODE)  # Türkiye'nin -> Türkiye
# L'Hôpital, d'Alembert: here the main word follows the apostrophe. X'lerin has an ending as usual.
_ARTICLE = re.compile(r"(?<![^\W_])[^\W\d_]['’ʼ](?!l[ae]r)(?=[^\W\d_]{5})")
_HARD_TO_SOFT = {"p": "b", "ç": "c", "t": "d", "k": "ğ"}  # kitap -> kitabı, olasılık -> olasılığı
_MIN_PREFIX = 4
# Plural, possessive and case of Turkish nouns: cuts yapısı, yapıların and yapılarda to yapı.
_ENDING = re.compile(
    r"(?:l[ae]r)?(?:"
    r"(?:(?<=[aeiou])s|(?<![aeiou]))[iu](?:n[aeiu]|nd[ae]n?|n[iu]n|yl[ae])?"
    r"|(?<=[aeiou])(?:y[aeiu]|d[ae]n?|n[iu]n|yl[ae])"
    r"|(?<![aeiou])(?:[ae]|[dt][ae]n?|[iu]n|l[ae])"
    r")?$"
)

_stem_tr = snowballstemmer.stemmer("turkish")
_stem_en = snowballstemmer.stemmer("english")

STOPWORDS_TR = frozenset(
    """acaba ama ancak artık asla aslında az bana bazen bazı belki ben beni benim beri bile bir
    biraz biri birkaç birçok birşey biz bize bizi bizim bu buna bunda bundan bunlar bunları
    bunların bunu bunun burada böyle böylece da daha dahi de defa değil diğer diye dolayı
    dolayısıyla eden ederek
    edilen edilir edilmesi ediyor eğer en et etmek etti ettiği fakat gerek gibi göre hala halde
    hangi hatta hem henüz hep hepsi her herhangi herkes hiç hiçbir için içinde ile ilgili ise işte
    itibaren kadar karşın kaç kendi kendine kendini kez ki kim kimse mi mu mü mı nasıl ne neden
    nedenle nerede nereye niçin niye o olan olarak oldu olduğu olduğunu olmak olması olsa olsun olup
    olur olursa oluyor on ona ondan onlar onları onların onu onun oysa öyle pek rağmen sadece sanki
    sen siz sonra şekilde şey şeyler şu şuna şunu tarafından tüm üzere üzerinde var vardır ve veya
    ya yani yapılan yapılır yapmak yerine yine yok yoksa zaten arasında aynı başka bulunan burda çok
    çünkü dır dir dur dür denir verilen verilir örneğin vb vs ilk iki üç olabilir olacak nedir
    bağlı durumda fazla farklı önce sıra mıdır midir mudur neler nelerdir hangisi olunca arasındaki
    arasından""".split()
)
STOPWORDS_EN = frozenset(
    """a about above after again all also an and any are as at be because been before being below
    between both but by can could did do does doing down during each few for from further had has
    have having he her here hers him his how i if in into is it its itself just let me more most my
    must no nor not now of off on once only or other our out over own same she should so some such
    than that the their them then there these they this those through to too under until up use used
    using very was we were what when where which while who whom why will with would you your
    anybody anyone anything everybody everyone everything nobody nothing somebody someone
    something""".split()
)


def tr_lower(text: str) -> str:
    """Lower case with the Turkish rules for I/ı and İ/i."""
    return text.translate(_TR_LOWER).lower()


def en_lower(text: str) -> str:
    """Lower case with the English rules. ``"İ".lower()`` alone is two characters long."""
    return text.replace("İ", "i").lower()


@lru_cache(maxsize=4096)
def _fold_char(char: str) -> str:
    low = {"I": "ı", "İ": "i"}.get(char, char.lower())
    if low in _FOLD_SPECIAL:
        return _FOLD_SPECIAL[low]
    if low.isdigit():
        return str(unicodedata.digit(low))  # H₂O is found as h2o
    base = unicodedata.normalize("NFD", low)[:1]
    return base if len(low) == 1 and base else char


def fold(text: str) -> str:
    """Lower case and strip diacritics, keeping ``len(fold(s)) == len(s)``.

    Pass NFC text (everything stored by notdizin is NFC), otherwise combining marks survive.
    """
    return "".join(map(_fold_char, text))


def words(text: str) -> list[str]:
    """Words in their original spelling. Apostrophe suffixes are dropped (``Euler'in`` -> Euler)."""
    return _WORD.findall(_SUFFIX.sub("", _ARTICLE.sub(" ", text)))


def is_stopword(word: str) -> bool:
    return tr_lower(word) in STOPWORDS_TR or en_lower(word) in STOPWORDS_EN


def detect_language(text: str) -> str:
    """Return ``"tr"`` or ``"en"`` by counting function words and Turkish letters."""
    sample = words(text[:20000])
    turkish = sum(tr_lower(w) in STOPWORDS_TR for w in sample)
    turkish += sum(any(c in "çğışöüÇĞİŞÖÜ" for c in w) for w in sample)
    english = sum(w.lower() in STOPWORDS_EN for w in sample)
    return "en" if english > turkish else "tr"


@lru_cache(maxsize=65536)
def stem(word: str, language: str = "tr") -> str:
    """Folded stem. Use it to group inflected forms, not for display."""
    if language == "en":
        return fold(_stem_en.stemWord(en_lower(word)))
    return fold(_stem_tr.stemWord(tr_lower(word)))


@lru_cache(maxsize=4096)
def search_forms(word: str) -> tuple[str, tuple[str, ...]]:
    """Return ``(exact, prefixes)`` for one query word, all folded.

    Snowball's Turkish stems are not consistent between inflections (``dağılım`` -> ``dağıl`` but
    ``dağılımlar`` -> ``dağılım``). So only the query is stemmed, and the stem is used as a prefix:
    that matches every inflection in the index whatever its own stem would be. A final hard
    consonant also gets its softened form (``olasılık`` must find ``olasılığı``), and the endings
    that the stemmer misses are cut as well (``yapısı`` must find ``yapılar``).
    """
    exact = fold(word)
    if any(c.isdigit() for c in word):
        return exact, ()
    lowered = tr_lower(word)
    turkish = _stem_tr.stemWord(lowered)
    stems = {turkish, _stem_en.stemWord(en_lower(word))}
    if len(turkish) > 3 and turkish[-1] in _HARD_TO_SOFT:  # "sık" is not the beginning of "sığ"
        stems.add(turkish[:-1] + _HARD_TO_SOFT[turkish[-1]])
    prefixes = {fold(s) for s in stems} | {exact[: _ENDING.search(exact, _MIN_PREFIX).start()]}
    return exact, tuple(sorted(p for p in prefixes if len(p) >= min(_MIN_PREFIX, len(exact))))


_ABBREVIATIONS = frozenset(
    "vb vs vd örn bkz dr prof doç yrd öğr gör sn st no nr şek fig eq ed eds etc al dk sa yy s ss c "
    "bl böl md yak mad çev haz cm mm km kg gr hz tl i.e e.g m.ö m.s cf ca pp".split()
)
_ROMAN = re.compile(r"[IVXLC]{2,}")  # II. Mahmud
_SENTENCE_END = re.compile(
    r"[.!?…]+[\"'”’)\]]*(?=\s+(?:[$`]|[\"'“‘(\[*_]*[^\W_a-zçğıöşü]))", re.UNICODE
)


def split_sentences(text: str) -> list[str]:
    """Split running text into sentences.

    Ordinals (``19. yüzyıl``), initials and common abbreviations do not end a sentence.
    """
    text = re.sub(r"\s+", " ", text).strip()
    sentences, start = [], 0
    for match in _SENTENCE_END.finditer(text):
        token = text[start : match.start()].rpartition(" ")[2].lstrip("([\"'“‘")
        if match.group().startswith(".") and (
            tr_lower(token) in _ABBREVIATIONS
            or (len(token) == 1 and token.isalpha())
            or (token.isdigit() and len(token) <= 2)
            or _ROMAN.fullmatch(token)
        ):
            continue
        sentences.append(text[start : match.end()].strip())
        start = match.end()
    sentences.append(text[start:].strip())
    return [s for s in sentences if s]

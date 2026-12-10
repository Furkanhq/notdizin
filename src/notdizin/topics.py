"""Topic labels from word statistics. No model, no downloads.

Two steps, so that unchanged files are never read again:

1. ``extract_candidates`` reads one document and returns the phrases that could be a topic.
2. ``assign_topics`` compares all documents and gives each one its best labels.
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from functools import lru_cache

from notdizin.models import Chunk
from notdizin.text import detect_language, en_lower, fold, is_stopword, tr_lower

# --- Keys: one form for all inflections of a topic ------------------------------------------------
#
# Snowball's Turkish stems split one noun into several groups (teorem/teoremler, yapı/yapısı) and
# merge others (kanun/kan). Grouping needs the opposite, so nouns are reduced here by repeatedly
# removing plural, possessive and case endings. This works on folded text: a chunk stored in the
# index and a topic typed without Turkish letters give the same key. Keys are never displayed.

_SUFFIX = re.compile(r"(?<=\w\w)'[^\W\d_]+")  # newton'un -> newton

# Nouns that lose a vowel before an ending (hacim -> hacmi), and nouns that only look inflected.
_DROPPED_VOWEL = {
    noun[:-2] + noun[-1]: noun
    for noun in (
        "hacim beyin isim sekil haciz fesih beyit nesir vakif hukum nehir sehir cisim metin zihin "
        "izin kesir akil fikir nesil kisim emir agiz burun sahis nakil omur asil ilim resim vakit "
        "kesif seyir tavir hapis nefis rahim zehir cebir fetih bahis nabiz nutuk boyun gogus gonul "
        "atif"
    ).split()
} | {"akd": "akit", "kayd": "kayit", "kayb": "kayip", "suy": "su", "suda": "su"}
_WHOLE = frozenset(_DROPPED_VOWEL.values()) | frozenset(
    """altin anayasa baskan derin duzen duzey evren eylemsi fayda gunes guney kaside katsayi kimya
    koni kurulus kutle maliye olay payda roman varyans vatandas yagis""".split()
)


def _noun_endings() -> list[tuple[int, re.Pattern[str]]]:
    """``(shortest allowed stem, pattern)``. The first one that fits is removed."""
    d = "(?:(?<=[fhkpstc])t|(?<![fhkpst])d)"  # -da after a voiced letter, -ta after a voiceless one
    whole = "|".join(sorted(_WHOLE))
    rules = [
        # "evrenin" is evren+in, not evre+nin, but "altında" is not about gold.
        (4, rf"(?!altinda)({whole})(?:[ae]|d[ae]n?|[iu](?:n(?:[aeiu]|[iu]n|d[ae]n?)?|yl[ae])?)"),
        (2, r"(ag|ek)(?:i(?:n(?:[iae]|in|d[ae]n?)?|yl[ae])?|[ae]|[dt][ae]n?|l[ae])"),  # ağ, ek
        (2, r"(.+)[dt][ae]ki"),
        (2, r"(.+?)l[ae]r(?:i(?:n(?:[iae]|in|d[ae]n?)?|yl[ae])?|[ae]|[dl][ae]n?|dir)?"),
    ]
    for vowels, h in (("aei", "i"), ("ou", "u")):  # vowel harmony, as far as folding keeps it
        case = f"n(?:[ae{h}]|{h}n|d[ae]n?)|yl[ae]"
        after_vowel = f"s{h}(?:{case})?|y[ae{h}]|n{h}n|yl[ae]|d{h}r|d[ae]n"
        after_consonant = f"{h}(?:{case})?|{h}n|{d}[ae]n?|{d}{h}r|l[ae]"
        rules.append((3, rf"(.*[{vowels}])(?:{after_vowel})"))
        rules.append((3, rf"(.*?[{vowels}][^aeiou]+?)(?:{after_consonant})"))
    rules += [
        (4, r"(.*[aeiou])d[ae]"),
        (4, r"(.*[^aeiou])[ae]"),
        (3, r"(.*[^aeiou])(?:ies|y)"),  # theories, theory
        (3, r"(.*[aeiou])[nys]"),  # alanın is alan+ın or ala+nın, so both have to end as "ala"
        (3, r"(.*([^aeiou]))\2"),  # hakkı -> hak
        (3, r"(.*[bdgkmptwy])s"),  # keys, sets
        (4, r"(.*)s"),
    ]
    return [(shortest, re.compile(rule)) for shortest, rule in rules]


_NOUN_ENDINGS = _noun_endings()


def _shorten(word: str) -> str:
    for noun in (word, word[:-1]):
        if noun in _DROPPED_VOWEL:
            return _DROPPED_VOWEL[noun]
    for shortest, ending in _NOUN_ENDINGS:
        if (match := ending.fullmatch(word)) and len(match[1]) >= shortest:
            return match[1]
    return word


@lru_cache(maxsize=1 << 17)
def _stem(word: str) -> str:
    """Stem of one folded word."""
    while word not in _WHOLE and (shorter := _shorten(word)) != word:
        word = shorter
    if len(word) > 3 and word[-1] in "bdg":  # kitabı -> kitab -> kitap
        word = word[:-1] + {"b": "p", "d": "t", "g": "k"}[word[-1]]
    return word


# --- Word classes ---------------------------------------------------------------------------------

# What a word can do in a label. Course words are ignored around a topic ("Türev Ders Notu"), frame
# words and adjectives need another word after them, heads need one before them ("zincir kuralı"),
# and only the rest can be a topic alone.
_NEVER, _COURSE, _FRAME, _PLAIN_ADJECTIVE, _ADJECTIVE, _HEAD, _TOPIC = range(7)


def _folded(text: str) -> frozenset[str]:
    return frozenset(map(fold, text.split()))


def _stems(text: str) -> frozenset[str]:
    return frozenset(map(_stem, _folded(text)))


# Words that carry no topic, in addition to the stop words. Exact forms, because their stems are
# those of real nouns (hakkında/hak, sayın/sayı, beş/besin).
_FILLER = _folded(
    """önemli gerekli yeterli uygun çeşitli ilgili olası mümkün benzer bazı birçok kimi istenen
    istenilen bilinen denilen isimli bulunan kullanılan oluşan içeren sağlayan gösteren alınan
    sayılan yapan veren kalan gereken gelen giden eden edilen çıkan geçen hatalı genellikle
    genelde özellikle ayrıca yalnızca yalnız mutlaka kesinlikle yaklaşık tamamen doğrudan önceden
    sonradan birlikte beraber tekrar yeniden şimdi bugün sırasıyla lütfen teşekkürler merhaba
    karşı karşılık boyunca hakkında yüzünden sayesinde sırasında sonucunda sonucu nedeniyle
    yoluyla yardımıyla aracılığıyla halinde açısından bakımından yönelik itibarıyla çoğu azı
    artar azalır verir alır kalır çıkar olur içerir gösterir sağlar belirler oluşur bilir ister
    demek böyle şöyle öyle asıl bütün tüm hep biri sayın adet tane yüzde an anda anı anında art
    ardı arda azar elde elinde elindeki adı adına bura burada şurada orada varsa yoksa vardı
    uyarı uyarılar eksi artı aşağı yukarı sola sağa dışarı içeri ileri arada birden yüzden öncesi
    sonrası ayakta elden içteki dıştaki aklımda satın alma alması olma etme etmesi verme vermesi
    yapma yapması gelme gelmesi bulma bulması dört beş altı yedi sekiz dokuz cm mm km kg gr litre
    saniye dakika saat metre ms kb mb gb tb hz mhz ghz log ln sin cos tan lim max min exp det
    sinx cosx tanx lnx xdx neler neye nereden kimler fazlası dr prof doç arş öğr gör yrd ünite
    içindekiler başına gayet epey epeyce fazlaca biraz birazcık hemen derhal ansızın aniden
    yavaşça hızlıca kolayca kısaca açıkça sıkça sıklıkla nadiren daima çoğunlukla mesela kısacası
    nihayet öncelikle ilkin üstelik dahası nitekim zira halbuki aksine tersine ötürü dek değin
    değilse lazım gerekir yeter yarın yarısı kere önceki sonraki şimdiki bugünkü başlar biter
    sürer geçer döner taşır bırakır atar çeker iter düşer girer açar kapar yaklaşır uzaklaşır
    biten süren taşıyan tutan koruyan bulduk aldık verdik yaptık ettik gördük kullandık gösterdik
    yazdık baştan aşağıdaki yukarıdaki yandaki günümüzdeki içerisindeki notum notlarım aldı
    istedi dedi büyüdü okudu alıp verip bulup yapıp yazıp geçip gidip gelip çıkıp girip düşüp
    tutup seçip çözüp çarpıp bölüp görüp olup edip dönüp açıp bulur yapar çizer seçer çözer
    toplar çarpar böler sayar görür durur söyler büyür korur üretir tüketir satar öder kurar
    inceler uygular bulan çizen seçen çözen gören duran giren düşen gelişen öğrenen büyüyen
    değiştiği oluştuğu geliştiği düştüğü yahut lakin oysaki madem şayet keşke meğer öyleyse neyse
    gerçi galiba herhalde muhtemelen elbette tabii evet hayır tamam peki haydi ertesi evvelki
    mümkünse eskiden yirmi otuz kırk elli altmış yetmiş seksen doksan bin milyon milyar trilyon
    buçuk dair ait özgü dahil hariç böylelikle vasıtasıyla itibariyle uğruna herhangi olmalı
    yapmalı etmeli vermeli almalı bulmalı kullanmalı veyahut mademki üzeri üstü ayırt tespit
    meydana ortaya ele maruz terk sahip ilave kpa mpa gpa kwh khz kev mev ppm ilişkin lehine
    lehinde aleyhine aleyhinde

    important various several many different certain following given called give show shown find
    found use used using make made take taken let suppose assume consider define defined compute
    computed denote obtain obtained means hold holds apply applies get want need needs know ask
    see say go come start started increase increases decrease decreases depend depends contain
    contains include includes allow allows require requires provide provides describe determine
    explain discuss prove note usually often always never sometimes today last next better best
    larger smaller greater less good bad new old high low able however therefore thus hence since
    whether versus vs per without within across along around among another every much like also
    well back still yet built build solve solved store stores stored avoid avoids fill extend
    match skip raise raises raised fall falls lower tend bear react divided possible toward
    towards shift shifts proceed proceeds occur occurs exist exists lead leads one two three four
    five int char void printf scanf stdio const float bool def elif print len str endl cout std
    println slide slides copy copies scan almost quite rather moreover furthermore meanwhile
    otherwise instead besides shows finds gives gave takes took makes uses becomes became led
    moves adds removes inserts deletes reads writes wrote written runs ran grows grew works
    reaches keeps kept held meant said sees saw seen lot six seven eight nine ten hundred
    thousand million fourth fifth sixth etc ago calculate evaluate sketch draw write recall mention
    choose identify analyze analyse compare encourage discourage argue reduce improve achieve create
    produce develop ensure configure specify learn understand went came got told asked tell speak
    going coming doing getting put putting via"""
)
_EMPTY_NOUNS = _stems(
    """yapılma bulunma kullanılma edilme verilme alınma sağlama gösterme kullanma hesaplama
    hesaplanma belirleme belirlenme inceleme incelenme oluşma oluşturma kurulma konulma sunulma
    geliştirilme uygulanma değerlendirilme karşılaştırılma"""
)
# Adjectives that say little: "düşük değer" is not a topic, "doğrusal denklem" is one.
_PLAIN_ADJECTIVES = _folded(
    """genel temel ana özel alt üst iç dış sağ sol ön arka orta büyük küçük yeni eski tam hızlı
    yavaş yüksek düşük uzun kısa ağır hafif kapalı ters eş tek çift sıcak soğuk birinci ikinci
    üçüncü dördüncü beşinci son iyi kötü kolay zor güzel toplam ortak karşılıklı artan azalan
    değişen gelecek geçmiş geri aşırı pratik teorik maksimum minimum sık nadir boş dolu yarı
    aykırı kırmızı mavi yeşil sarı beyaz siyah belirli yaygın yakın uzak geniş dar net sade yoğun
    hassas zengin fakir geçici kalıcı seyrek yanlış zıt yaşlı genç kalın ince sığ parlak koyu
    kuru sert yumuşak etkili başarılı ünlü orijinal güncel ilkel üstün alçak asgari azami karışık
    temiz kirli tehlikeli faydalı eksik yarım ayrı bitişik keyfi görece olağan sıradan özgün
    eşsiz çeyrek günlük haftalık aylık yıllık eşit yan ara yüz altıncı yedinci sekizinci
    dokuzuncu onuncu

    first second third main general basic special simple common total close long short large
    small other maximum minimum single double full empty null true false import least big tiny
    huge narrow wide shallow quick slow fast early late recent usual rare frequent specific
    particular entire whole correct incorrect wrong right actual necessary sufficient essential
    crucial major minor easy hard difficult heavy dark bright hot cold warm cool dry wet clean
    dirty safe similar opposite separate distinct individual personal former latter original
    additional extra preceding"""
)
# These need the word before them: "tahrik edici", "öğrenci merkezli", "probleme dayalı".
_COMPLETED = frozenset(
    """edici dayalı temelli tabanlı odaklı merkezli eksenli destekli amaçlı kaynaklı içerikli
    konulu""".split()
)
_ADJECTIVES = _folded(" ".join(_COMPLETED)) | _folded(
    """normal standart pozitif negatif aktif pasif yerel dik ayrık sıralı bağımsız bağımlı mutlak
    yapay derin rastgele yazılı sözlü resmi hukuki siyasi askeri iktisadi ticari idari mali milli
    dini cezai nispi adli ahlaki fiziki organik inorganik iyonik kovalent klasik analitik
    sentetik periyodik manyetik bağlı yönlü yüklü kısmi dereceden uzaktan basit karmaşık kesin
    gerçek yatay dikey düşey düz düzgün eğik ideal ardışık yakınsak ıraksak tekil çoğul somut
    soyut öznel nesnel homojen heterojen izole özdeş paralel sonlu dengeli canlı zayıf güçlü
    esnek doğal anormal uluslararası sosyal kültürel politik modern çağdaş optimal optimum çoklu
    ikili üçlü tekli yalın bileşik karma saf toplu birleşik serbest göreli durağan olağanüstü
    yabancı lineer

    horizontal angular linear circular regular irregular digital online offline black white red
    green blue yellow

    standard positive negative independent absolute virtual mutual valid invalid random deep
    partial real complex joint social cultural visual weak strong equal equivalent initial
    ancient modern complete incomplete elastic inelastic public private"""
)
_COURSE_WORDS = _stems(
    """hafta ders slayt kaynakça önsöz alıştırma vize final quiz bütünleme not hoca profesör
    fakülte üniversite güz yarıyıl yayınevi salı çarşamba perşembe cuma cumartesi pazartesi
    hatırlatma tarihçe adsız taslak devam kazanım müfredat izlence tyt ayt yks lgs kpss dgs ales
    yds pdf pts

    lecture chapter week figure homework exam quiz contents course professor university
    department semester note lec ch draft untitled syllabus cont contd continued outline overview
    review recap bibliography midterm intro guide"""
)
# These can start a term: "örnek uzay", "çözüm kümesi", "sayfa tablosu".
_FRAME_WORDS = _stems(
    """örnek tanım konu giriş sonuç bölüm başlık özet şekil çizim soru cevap çözüm ödev rapor
    sunum kopya öğrenci üye görevli doktor lisans akademik yazar kitap cilt amaç hedef kapsam
    önem özellik avantaj dezavantaj karşılaştırma benzerlik anlam açıklama kavram terim isim ad
    adım kısım husus sebep neden tarz taraf gün yıl ay birey insan sıfır ocak şubat mart nisan
    mayıs haziran temmuz ağustos eylül ekim kasım kullanım sınav gündem sabah akşam öğle gece
    okul öğretmen defter kalem ünvan anlatım

    example definition introduction summary conclusion result question answer exercise assignment
    reference student goal objective topic concept term name step case way kind reason cause side
    end beginning percentage character choice item idea thing practice document background
    purpose aim teacher detail fact"""
)
# Too vague alone.
_HEAD_WORDS = _stems(
    """sistem yöntem metot teknik model yapı işlem süreç değer sayı kural yasa teorem denklem
    eşitlik formül ilke prensip kuram teori yaklaşım görüş düşünce anlayış birim eleman öge öğe
    grup alan bölge olay madde nokta kaynak tablo analiz düzey seviye derece oran miktar etki
    koşul şart kriter ölçüt faktör unsur yüzey parça biçim form boyut uzunluk yükseklik genişlik
    ilişki bağlantı test tip hat merkez mekanizma işlev görev çalışma araştırma uygulama bilgi
    veri büyüklük zaman yüzyıl dönem dünya ülke yer yön ortam çevre değişim değişiklik gelişim
    gelişme oluşum geçiş hesap problem grafik algoritma katman durum aşama çizgi hareket işaret
    cisim girdi çıktı gösterim düzeltme sınıflandırma sabit aralık artış azalış azalma artma fark
    plan program ifade hata dikkat açık doğru ek yol hal kişi yanıt eğitim öğretim pazar bahar
    enstitü sayfa başlangıç kullanıcı tür çeşit sefer satır sütun süre nitelik nicelik katkı rol
    fikir yorum söz konum kayıt bulgu

    system method technique model structure operation process value number rule law theorem
    equation formula principle theory approach element group area point table analysis level rate
    amount effect condition factor form size relation function time set data information line
    curve test algorithm solution problem substructure property unit change section type spring
    page call key part piece sort place day month year hour minute motivation notation return
    mean layer"""
)

_DEBRIS = re.compile(  # dx, 12x, 5kg and identifiers: a1b2c3d
    r"\w{1,2}|\d+[^\W\d_]{1,2}|(?=[a-f]*\d)[\da-f]{7,}(?:-[\da-f]+)*"
)
_SHORT_WORDS = frozenset("ağ ay ek iş öz su pi le".split())  # no debris ("Le Chatelier")

# Verbs, pronouns and postpositions by their form. All patterns here see folded words.
_NO_NOUN = re.compile(
    "|".join(
        (
            r".+[iu]yor\w*",  # buluyor
            r".{2,}[ae]c[ae](?:k(?:t[iu]r?|l[ae]r\w*|s[ae])?|g[iu]\w*)",  # bulacak, bulacağı
            r".+[ae]bil(?:ir\w{0,4}|d[iu]\w*|m[ae]k\w*)",  # bulabilir
            r".{2,}m[ae](?:k|kt[ae]\w*|z|zs[ae]|zl[ae]r|d[ae]n)",  # bulmak, bulmaz, bulmadan
            r".+[iu][ln]m[ae]li",  # kullanılmalı, but not "uygulamalı"
            r".{2,}(?:[lnrz]|l[ae])d[iu](?:l[ae]r)?|.{2,}l[ae]d[iu]k",  # buldu, hesapladık
            r".{2,}[ktpc]t[iu]|.+[^aeiou][iu]st[iu]|.{2,}m[ae]d[iu]",  # yaptı, oluştu, bulunmadı
            r".+(?:d|[kptfhc]t)[iu](?:g[iu]\w*|kl[ae]r[iu]\w*|kc[ae])",  # bulduğu, buldukça
            r".{2,}(?:[iu][lns]|[ae]n)[iu]r(?:l[ae]r|s[ae])?|.{2,}[aeiu]rs[ae]",  # bulunur, bulursa
            r".{2,}(?:[iu]l|[iu]n|l[ae]n|[ae]y)[ae]n",  # bulunan
            r".{2,}(?:[ae]r[ae]k|[iu]nc[ae])",  # bularak, bulunca
            r".+(?:[aeiu]r|m[ae]z|m[iu]s|yok|gil)ken",  # bulurken, but not "değişken"
            r".{2,}(?:[aeiu]y|[iu][lnrs]|[ae][nt])[iu]p",  # hesaplayıp, kullanıp
            r".{2,}(?:[iu]n[iu]z|[ae]lim|l[ae]y[iu]n)",  # bulunuz, bulalım, planlayın
            r"(?:ara|ic|ust|alt|uzer|on|arka|dis|yan|son|taraf|bas|karsi|sonra|once|etraf)s?[iu]n"
            r"(?:d?[ae]|d[ae]n|d[ae]ki)",  # içinde, arasındaki
            r"(?:kendi|birbir|diger|oteki|hangi|herkes|kimse|hicbir|birkac)\w*|(?:bu|su|o)dur",
            r"(?:bun|sun|on)(?:lar\w*|unla)|(?:bi|si)z(?:im|in|e|i|de|den|ler\w*)",  # bunlardan
            r"(?:hep(?:si|imiz)|ikisi|bazi(?:si|lari)|tamami|tumu)\w*|(?:bir)?cogu(?:n(?:un?|d?a|dan))?",
            r"bir(?:is\w*|iler\w*|iyle|in(?:in?|e|de|den))|(?:kim|ney)(?:in?|e|de|den|le|ler\w*)",
        )
    )
)
_NOUN = re.compile(  # nouns that look like one of these
    r"alaca[kg]|gecekondu|tumdengelim|yonelim|hatt|dusunce|arketip|.*komedi"
    r"|(?:basa|par|ir|ek|ye|cak|kay|da|merci|tok|yu)m[ae]k$"
)
_ADJECTIVE_ENDING = re.compile(
    r"(?!osmanli|selcuklu|fransiz)"
    r".{2,}(?:.(?:s[ae]l|[^aeiou]l[iu]|s[iu]z|[ae]bil(?:en|ir)|m[iu]s|(?:[iu]l|[iu]n|l[ae][nst])[ae]n)"
    r"|(?:loj|metr|nom)ik)"
)
_WORDLIKE = re.compile(r"[^\W\d_]{2}|\d[^\W\d_]")  # DNA and 3NF, but not x, 12 or P1
_SYMBOL = re.compile(r"[iıvx]{2,}|(.)\1|.*[α-ω].*")  # roman numbers, AA, λi
_ENGLISH_ADVERB = re.compile(r"(?!assembly|anomaly|family|supply|.*poly).{4,}ly")
_ENGLISH_ADJECTIVE = re.compile(
    r"(?!derivative|variable|perspective|incentive|archive)"
    r".{2,}(?:[^e]ed|.(?:ous|ful|less|able|ible|ical|ive)|(?:metr|nom|net|gan|am|at|on|ist)ic"
    r"|(?:ment|nent|ion|ur)al)"
)


# --- Step 1: candidates of one document -----------------------------------------------------------

_NOT_PROSE = re.compile(
    r"\S{60,}"  # encoded data, dotted lines; this also keeps the other patterns fast
    r"|```.*?(?:```|\Z)|~~~.*?(?:~~~|\Z)|\$\$.*?\$\$|\$[^$\n]+\$|`[^`\n]*`|<[^<>\n]*>"
    r"|https?://\S+|www\.\S+|\S+@\S+"
    # "MAT 101", "Mat101", "Fizik-1", "9. Sınıf"; "1. Sınıf Diyagramları" can be a numbered heading.
    r"|\b(?:[A-ZÇĞİÖŞÜ]{2,5}[ -]?|[^\W\d_]{2,5})\d{3,4}\b|(?<=[^\W\d_]{4})-\d\b"
    r"|\b(?:[5-9]|1[0-2]|(?<=\w )[1-4])\. ?(?:[Ss]ınıf|SINIF)\b"
    r"|\b(?:[Yy]er al|YER AL)\w+",  # no "alan" in "kitapta yer alan metinler"
    re.DOTALL,
)
_LINK = re.compile(r"(!?)\[([^\]]{0,200})\]\([^)]{0,300}\)")  # with "!": an image
_WORD = re.compile(r"[^\W_]+(?:[-'’ʼ][^\W_]+)*")
_NAME = re.compile(r"(.+)['’ʼ](?!s$)([a-zçğıöşü]+)")  # Lozan'dan, but not L'Hôpital or Euler's
_NUMBERING = re.compile(
    r"^\s*(?:(?:\d+\.)*\d+[.):]?|(?:[IVX]+|[A-Za-z])[.):])\s+(?=\S)(?!(?:[Ss]ınıf|SINIF)\b)"
)
# Headings that do not tell what the note is about. The pattern sees folded text.
_SIDE_HEADING = re.compile(
    r"\b(?:ornek|soru|alistirma|example|exercise|question)\s*[\d:.)–—-]"  # "Örnek 3: Duvar"
    r"|\bproblem \d|^problem:|^(?:ogrenme (?:hedef|cikti)|learning (?:objective|outcome|goal))"
    r"|^(?:prof|doc|dr|yrd|ars|ogr)\b|\b(?:universitesi|fakultesi|enstitusu|guz|bahar)\b|bolumu$"
    r"|\b(?:university|faculty|department|institute)\b"  # title page
    r"|microsoft word (?:-|belgesi)|powerpoint (?:-|sunusu|presentation)"  # file names
    r"|camscanner|whatsapp|ekran (?:resmi|goruntusu)|screenshot"
)
_ENGLISH_I = re.compile(r"^ı(?=[dfmnopt])")  # tr_lower makes "ınterrupt" of "Interrupt"
_FOREIGN_I = re.compile(r"ı.*[eoöü]|[eoöü].*ı")  # and "durkheım" of "DURKHEIM"
_COPULA = re.compile(r"(?<=\w{4})(?:(?<=[fstkçşhp])t|(?<![fstkçşhp])d)[ıiuü]r(?:l[ae]r)?$")

# Endings of a Turkish noun. Plural and possessive stay in a label ("veri yapıları"), case does not.
_ENDING = re.compile(
    r"((?:l[ae]r)?s?[ıiuü])(n[ıiuüae]|n[ıiuü]n|nd[ae](?:n|ki)?|yl[ae]|)"
    r"|(l[ae]r|)([ıiuü]n|y?[ae]|y[ıiuü]|n[ıiuü]n|[dt][ae](?:n|ki)?|y?l[ae]|)"
)
_GENITIVE = re.compile(r"n?[ıiuü]n")
_POSSESSED = ("ları", "leri", "sı", "si", "su", "sü")
# "Analizin Temel Teoremi", where "analiz" is not in the text. Vowel harmony excludes "protein".
_LIKE_GENITIVE = re.compile(r".{2,}(?:[aı]\wın|[ei]\win|[ou]\wun|[öü]\wün)")
# An ending for certain, even if the document does not show the base form.
_SURE_ENDING = re.compile(
    r"(.{3,}m[ae])s[ıi](?:n(?:[ıiae]|[ıi]n|d[ae](?:n|ki)?)|yl[ae])?"  # tepkimesini -> tepkime
    r"|(.{2,}l[ae]r)(?:[ıi]n|[ae]|[dl][ae](?:n|ki)?)|(.{3,}[ıiuü])n(?:[ıiuü]n|d[ae](?:n|ki)?)"
    r"|(.{2,}l[ae]r[ıi])n[ıiae]|(.{4,})[dt][ae](?:n|ki)|(.{2,}[ıiuü]ğ)[ıiuüae]"
)
_COMPOUND = re.compile(r".{3,}(?:ağacı|altı|aşımı|kuşağı|üstü)")  # soyağacı: not soyağaç + ı
_VOWELS = "aeıioöuü"
_HARD = str.maketrans("bcdğ", "pçtk")  # kitabı -> kitap, ağacı -> ağaç, olasılığı -> olasılık

_SMALL_WORDS = ("en", "çok", "iki", "üç", "dört")  # can start "en kısa yol", "iki katlı integral"
_LINKS = ("of", "by")  # "rate of change"
# With an adjective in -li these are one word: "kısa vadeli", "tek yönlü".
_MEASURES = frozenset(
    """bir iki üç dört tek çift eş kısa uzun yüksek düşük büyük küçük geniş dar ince kalın sıcak
    soğuk""".split()
)
# English verbs and adjectives give themselves away by their neighbours: "to argue", "argue that".
_BEFORE_VERB = frozenset(
    """can could should shall will would may might must cannot not we you they i he she it who is
    are was were be been being am very too""".split()
)
_AFTER_VERB = frozenset(
    "the a an your his her its their our my this these each how what whether if".split()
)
_MAX_WORDS = 3
_MAX_CANDIDATES = 150


@dataclass(slots=True)
class _Word:
    rank: int
    base: str  # dictionary form, as far as the document shows it: the label of a single word
    form: str  # spelling inside a phrase
    last: str  # spelling at the end of a phrase: plural and possessive kept, no case ending
    ending: str = ""  # "possessive" (or accusative, they look the same), "genitive" or "case"


@dataclass(slots=True)
class _Phrase:
    words: list[_Word]
    places: Counter[int] = field(default_factory=Counter)  # chunk or heading -> count
    weight: int = 0  # title and headings
    whole: bool = False  # is all that a heading talks about
    spellings: Counter[str] = field(default_factory=Counter)

    @property
    def count(self) -> int:
        return self.places.total()

    @property
    def spread(self) -> float:
        """A count that prefers a word from all over the document to one from a single example."""
        return sum(map(math.sqrt, self.places.values()))

    @property
    def is_genitive(self) -> bool:
        return len(self.words) > 1 and self.words[0].ending == "genitive"

    @property
    def is_loose(self) -> bool:
        """True for "felsefe kant": only the title (place 0) has these two nouns side by side."""
        nouns = [word for word in self.words[-2:] if word.rank >= _HEAD]
        return self.places.keys() == {0} and len(nouns) == 2 and not _is_possessed(nouns[1])

    def is_candidate(self) -> bool:
        ranks = [word.rank for word in self.words]
        if self.is_genitive:  # "analizin temel teoremi", but not "fonksiyonun değeri"
            return self.whole
        if ranks == [_HEAD]:  # "Süreçler" as the heading of a note that is about nothing else
            return self.whole and self.count > 4
        if ranks == [_TOPIC] and self.words[0].base in _SHORT_WORDS:
            return self.whole
        if len(self.words[0].form) == 1:  # "t testi", but not "x değeri" among formulas
            return self.whole
        if _TOPIC not in ranks and _ADJECTIVE not in ranks:
            # "hareket yasası" and "en kısa yol", but not "yeni yapı"
            return self.whole and (ranks.count(_HEAD) > 1 or ranks[0] == _NEVER)
        if ranks[0] < _HEAD:
            return self.count > 1 or (self.weight > 1 and ranks[0] == _ADJECTIVE)
        return self.count > 1 or self.weight > 0


def extract_candidates(title: str, chunks: list[Chunk]) -> dict[str, dict]:
    """Phrases of 1-3 words, not counting "of" or "en", that could be a topic of this document.

    Returns ``key -> {"n": damped count, "h": heading weight, "f": {spelling: count}}``, which can
    be stored as JSON.
    """
    english = detect_language(" ".join([title, *(chunk.text for chunk in chunks)])) == "en"
    texts = [*_headings(title, chunks), *((chunk.text, 0) for chunk in chunks)]
    runs: list[tuple[list[str], int, int]] = []
    totals: Counter[str] = Counter()
    verbs: Counter[str] = Counter()  # words in the place of a verb
    for place, (text, weight) in enumerate(texts):
        for run, ends_sentence in _runs(text, en_lower if english else tr_lower):
            runs.append((run, weight, place))
            totals.update(run)
            if not weight and english:
                verbs.update(_english_verbs(run))
            elif not weight and ends_sentence and len(run) > 2:
                verbs[run[-1]] += 1
    words = (_describe_english if english else _describe_turkish)(totals, verbs)
    described = [([words[word] for word in run], weight, place) for run, weight, place in runs]
    found = _count(described, english=english)
    scores = {key: _score(key, phrase["n"], phrase["h"]) for key, phrase in found.items()}
    best = sorted(found, key=lambda key: (-scores[key], key))[:_MAX_CANDIDATES]
    return {key: found[key] for key in best}


def _headings(title: str, chunks: list[Chunk]) -> list[tuple[str, int]]:
    """The title and all different headings, each with its weight."""
    title = re.sub(r"\(\d+\)|_", " ", title).strip()
    if " " not in title:  # a file name: "veri-yapilari"
        title = re.sub(r"[-.]+", " ", title)
    headings = [(title, 2), *((heading, 1) for chunk in chunks for heading in chunk.heading)]
    found: dict[str, tuple[str, int]] = {}
    for heading, weight in headings:
        folded = fold(heading).strip()
        if not _SIDE_HEADING.search(folded):
            found.setdefault(folded, (_NUMBERING.sub("", heading), weight))
    return list(found.values())


def _runs(text: str, lower: Callable[[str], str]) -> Iterator[tuple[list[str], bool]]:
    """Yield ``(words, ends_sentence)`` for each stretch of text without punctuation."""
    text = _LINK.sub(lambda match: " | " if match[1] else match[2], text)
    text = _NOT_PROSE.sub(" | ", text).replace("*", "")
    text = "\n".join(lower(line) if _is_shouting(line) else line for line in text.split("\n"))
    run: list[str] = []
    end = 0
    for match in _WORD.finditer(text):
        gap = text[end : match.start()]
        # Lines of a slide often have no punctuation, but they start with a capital letter.
        is_new_line = "\n\n" in gap or ("\n" in gap and match[0][0].isupper())
        if run and (gap.strip() or is_new_line):
            yield run, gap[0] in ".!?"
            run = []
        run.append(match[0])
        end = match.end()
    if run:
        yield run, text[end : end + 1] in (".", "!", "?")


def _is_shouting(line: str) -> bool:
    return line.isupper() and re.search(r"[^\W\d_]{4}", line) is not None


def _acronyms(names: Counter[str]) -> dict[str, str]:
    """``dna -> DNA``, ``mrna -> mRNA`` for all words that mostly have these capital letters."""
    spellings: dict[str, Counter[str]] = defaultdict(Counter)
    for name, count in names.items():
        spellings[fold(name)][name if _is_acronym(name) else ""] += count
    common = {
        key: max(counts, key=lambda name: (counts[name], name)) for key, counts in spellings.items()
    }
    return {key: name for key, name in common.items() if name}


def _is_acronym(word: str) -> bool:
    if re.fullmatch(r"(?!pH)[a-z][A-Z]", word):  # a unit: kJ, dL
        return False
    parts = word.split("-")
    if word.isupper():
        return max(map(len, parts)) <= 5
    return any(c.isupper() for part in parts for c in part[1:])


def _is_debris(word: str) -> bool:
    return _DEBRIS.fullmatch(word) is not None and word not in _SHORT_WORDS


def _english_verbs(run: list[str]) -> Iterator[str]:
    lowered = [en_lower(word) for word in run]
    for before, word, after in zip(["", *lowered], run, [*lowered[1:], ""], strict=False):
        if before in _BEFORE_VERB or after in _AFTER_VERB:
            yield word


def _describe_english(surfaces: Counter[str], verbs: Counter[str]) -> dict[str, _Word]:
    acronyms = _acronyms(surfaces)
    totals: Counter[str] = Counter()
    as_verb: Counter[str] = Counter()
    for surface, count in surfaces.items():
        totals[en_lower(surface)] += count
        as_verb[en_lower(surface)] += verbs[surface]
    words = {}
    for surface in surfaces:
        lowered = en_lower(surface)
        word = acronyms.get(fold(surface), lowered)
        name, _, suffix = en_lower(word).replace("’", "'").partition("'")
        is_noise = suffix not in ("", "s") or (word.islower() and _is_debris(word))
        is_noise |= word == lowered and as_verb[lowered] * 2 > totals[lowered]
        words[surface] = _Word(_NEVER if is_noise else _rank(name, english=True), word, word, word)
    return words


def _describe_turkish(surfaces: Counter[str], verbs: Counter[str]) -> dict[str, _Word]:
    parts = {}  # surface -> lower case word, suffix after the apostrophe
    names: Counter[str] = Counter()
    totals: Counter[str] = Counter()
    at_end: Counter[str] = Counter()
    known = {tr_lower(_NAME.sub(r"\1", surface)) for surface in surfaces}
    for surface, count in surfaces.items():
        match = _NAME.fullmatch(surface)
        name, suffix = match.groups() if match else (surface, "")
        lowered = _ENGLISH_I.sub("i", tr_lower(name))
        if _FOREIGN_I.search(lowered) and (dotted := lowered.replace("ı", "i")) in known:
            lowered = dotted
        word = _COPULA.sub("", lowered)
        parts[surface] = word, suffix
        names[name] += count
        totals[word] += count
        if word == lowered and not suffix:
            at_end[word] += verbs[surface]
    ranks = {
        # Mostly the last word of a sentence: a verb.
        word: _NEVER if at_end[word] * 2 > count else _rank(word, english=False)
        for word, count in totals.items()
    }
    bases = _base_forms({word: totals[word] for word, rank in ranks.items() if rank != _NEVER})
    acronyms = _acronyms(names)
    words = {}
    for surface, (word, suffix) in parts.items():
        if acronym := acronyms.get(fold(word)):
            described = _Word(ranks[word], acronym, acronym, acronym)
        else:
            described = _turkish_word(word, ranks[word], bases.get(word, word))
        if suffix:
            described.form += "'" + suffix
            described.ending = "genitive" if _GENITIVE.fullmatch(suffix) else "case"
        words[surface] = described
    return words


def _turkish_word(word: str, rank: int, base: str) -> _Word:
    if rank in (_PLAIN_ADJECTIVE, _ADJECTIVE):
        return _Word(rank, word, word, word)  # "dereceden" has no case ending in "2. dereceden"
    if _is_debris(word):
        rank = _NEVER
    elif rank == _TOPIC and _rank(base, english=False) == _PLAIN_ADJECTIVE:
        rank = _HEAD  # "ortası", "tersi"
    return _Word(rank, base, word, *_split_ending(word, base))


def _base_forms(counts: dict[str, int]) -> dict[str, str]:
    """``word -> base form`` for all inflected nouns of the document."""
    groups: dict[str, Counter[str]] = defaultdict(Counter)
    for word, count in counts.items():
        groups[_stem(fold(word))][word] = count
    bases = {}
    for key, group in groups.items():
        while group:  # "beş" and "besin" have the same folded stem, but not the same base form
            base = _base_form(key, group)
            for word in [word for word in group if _find_stem(base, word)] or list(group):
                bases[word] = base
                del group[word]
    return bases


def _base_form(key: str, spellings: Counter[str]) -> str:
    """The shortest form that explains all spellings, e.g. ``türev`` for ``türevi`` + ``türevin``.

    An attested form is preferred, so a word like ``makine`` is not cut to ``mak`` (+ine).
    """
    if exact := [word for word in spellings if fold(word) == key]:
        return max(exact, key=lambda word: (spellings[word], not word.isascii()))
    shortest = min(spellings, key=lambda word: (len(word), word))
    if _COMPOUND.fullmatch(shortest):
        return shortest
    if match := _SURE_ENDING.fullmatch(shortest):
        shortest = _harden(next(filter(None, match.groups())))
    candidates = [shortest, *(_harden(shortest[:n]) for n in range(len(key), len(shortest)))]
    return next((b for b in candidates if all(_explains(b, w) for w in spellings)), shortest)


def _harden(stem: str) -> str:
    """``olasılığ`` -> ``olasılık``, but ``dağ`` stays."""
    return stem if len(stem) < 4 and stem[-1] == "ğ" else stem[:-1] + stem[-1].translate(_HARD)


def _explains(base: str, word: str) -> bool:
    """True if ``word`` is ``base`` with a regular ending."""
    stem, ending = word[: len(base)], word[len(base) :]
    if not stem or _harden(stem) != _harden(base):
        return False
    if ending and ending[0] not in "ldt" and (ending[0] in "syn") != (base[-1] in _VOWELS):
        return False
    return _ENDING.fullmatch(ending) is not None


def _find_stem(base: str, word: str) -> str:
    """The part of ``word`` that stands for ``base``: ``cism`` in ``cismin`` (base ``cisim``)."""
    if _explains(base, word):
        return base
    short = base[:-2] + base[-1]
    return short if fold(base) in _WHOLE and _explains(short, word) else ""


def _split_ending(word: str, base: str) -> tuple[str, str]:
    """``kuralını`` (base ``kural``) -> ``("kuralı", "case")``."""
    if word == base:
        return word, "genitive" if _LIKE_GENITIVE.fullmatch(word) else ""
    stem = _find_stem(base, word)
    if not stem:
        return word, ""
    match = _ENDING.fullmatch(word[len(stem) :])
    possessive, case = match[1], match[2] or match[4]
    last = base + match[3] if possessive is None else word[: len(stem)] + possessive
    if case:
        return last, "genitive" if _GENITIVE.fullmatch(case) else "case"
    return last, "possessive" if possessive else ""


def _rank(word: str, *, english: bool) -> int:
    folded = fold(word).rstrip("0123456789")  # hafta3, ch02
    stem = _stem(folded)
    if (
        (is_stopword(word) and word != "bağlı")
        or not _WORDLIKE.search(folded)
        or _SYMBOL.fullmatch(folded)
    ):
        return _NEVER
    if folded in _PLAIN_ADJECTIVES:
        return _PLAIN_ADJECTIVE
    if folded in _FILLER or stem in _EMPTY_NOUNS:
        return _NEVER
    ending = _ENGLISH_ADJECTIVE if english else _ADJECTIVE_ENDING
    if folded in _ADJECTIVES or ending.fullmatch(folded):
        return _ADJECTIVE
    if _ENGLISH_ADVERB.fullmatch(folded) if english else _is_no_noun(folded):
        return _NEVER
    if stem in _COURSE_WORDS:
        return _COURSE
    if stem in _FRAME_WORDS:
        return _FRAME
    return _HEAD if stem in _HEAD_WORDS else _TOPIC


def _is_no_noun(folded: str) -> bool:
    return _NO_NOUN.fullmatch(folded) is not None and not _NOUN.match(folded)


def _count(runs: list[tuple[list[_Word], int, int]], *, english: bool) -> dict[str, dict]:
    found: dict[str, _Phrase] = {}
    spans = []
    for run, weight, place in runs:
        keys = {}
        for start, end in _phrases(run):
            words = run[start:end]
            label = _label(words)
            keys[start, end] = key = topic_key(label)
            phrase = found.setdefault(key, _Phrase(words))
            phrase.places[place] += 1
            # "bellek yönetim | birimi" lacks a possessive: it does not show the real spelling.
            is_cut = len(words) > 1 and end < len(run) and run[end].rank >= _HEAD
            phrase.spellings[label] += english or bool(words[-1].ending) or not is_cut
            if weight and not _belongs(run, start, end):
                whole = _is_whole(run, start, end)
                phrase.weight += weight * 2 if whole else weight
                phrase.whole |= whole
        spans.append(keys)
    found = {
        key: phrase
        for key, phrase in found.items()
        if (phrase.is_candidate() and (english or not phrase.is_loose)) or _is_uncut(key, found)
    }
    free = _count_free(spans, found)
    return {
        key: {"n": round(phrase.spread, 2), "h": phrase.weight, "f": dict(phrase.spellings)}
        for key, phrase in found.items()
        if phrase.whole or free[key] * 3 > phrase.count
    }


def _is_uncut(key: str, found: dict[str, _Phrase]) -> bool:
    """True for "eş zamanlılık problemleri", if the second half is never used without "eş"."""
    phrase, rest = found[key], found.get(key.partition(" ")[2])
    if not phrase.whole or phrase.words[0].rank != _PLAIN_ADJECTIVE:
        return False
    if rest is None:
        return _binds(*phrase.words[:2])
    return rest.count == phrase.count and rest.is_candidate()


def _phrases(run: list[_Word]) -> Iterator[tuple[int, int]]:
    """Yield the ``(start, end)`` of everything in a run that has the form of a topic."""
    for start, first in enumerate(run):
        if first.rank <= _COURSE and not _opens(run, start):
            continue
        if first.rank == _TOPIC or (first.rank == _HEAD and _stands_alone(run, start)):
            yield start, start + 1
        if first.form in _COMPLETED or (start and _binds(run[start - 1], first)):
            continue
        following = run[start + 1].form if start + 1 < len(run) else ""
        # "probleme dayalı öğrenme", but not "probleme çözüm"
        ending = "" if following in ("dayalı", "bağlı") else first.ending
        if ending in ("possessive", "case"):
            continue
        size = 1
        for end in range(start + 2, len(run) + 1):
            last = run[end - 1]
            if end == start + 2 and last.form in _LINKS and first.rank >= _HEAD:
                continue
            size += not _binds(run[end - 2], last)  # "kısa vadeli" counts as one word
            if last.rank <= _COURSE or size > _MAX_WORDS:
                break
            if last.rank >= _HEAD and (not ending or _is_possessed(last)):
                yield start, end
            if last.ending in ("genitive", "case"):
                break


def _opens(run: list[_Word], index: int) -> bool:
    """True for "en" in "en kısa yol", "iki" in "iki katlı integral" and "t" in "t testi"."""
    word = run[index]
    is_small = word.form in _SMALL_WORDS or _is_letter(word)
    return is_small and index + 1 < len(run) and _binds(word, run[index + 1])


def _is_letter(word: _Word) -> bool:
    """True for "t" in "t testi", but not for "o" in "o kural" and "a" in "a rule"."""
    return len(word.form) == 1 and word.form.isalpha() and not is_stopword(word.form)


def _stands_alone(run: list[_Word], index: int) -> bool:
    """False for "kuralı" in "zincir kuralı" and "z tablosu"."""
    before = run[index - 1] if index else None
    return not before or before.ending in ("genitive", "case") or _is_gap(before)


def _is_gap(word: _Word) -> bool:
    """True for "ve" and "için", but not for "bağlı" in "bağlı liste" and other unusable words."""
    return word.rank == _NEVER and is_stopword(word.form)


def _binds(before: _Word, word: _Word) -> bool:
    """True for "en | kısa" and "iki | katlı": a phrase that starts with the second is cut."""
    if _is_letter(before):
        return _is_possessed(word)
    if word.form in _COMPLETED or before.form == "öz":  # öz değerlendirme
        return True
    if word.form == "bağlı":  # "sıcaklığa bağlı", "çift bağlı liste"
        return before.ending == "case" or before.form in ("tek", "çift")
    with_li = word.form.endswith(("li", "lı", "lu", "lü"))
    with_lilik = re.search(r"l[ıiuü]l[ıiuü]k$", word.form) is not None  # "çok | biçimlilik"
    if before.form in ("en", "daha", "çok", "az"):
        return with_li or with_lilik or word.rank in (_PLAIN_ADJECTIVE, _ADJECTIVE)
    if before.form in _MEASURES:
        return with_li or with_lilik
    return with_li and before.form.isdigit()


def _is_possessed(word: _Word) -> bool:
    return word.form[-1] in "ıiuü"


def _label(words: list[_Word]) -> str:
    if len(words) == 1:
        return words[0].base
    # "zincir kuralı" needs its possessive, "alt ağacı" (of a node) does not.
    is_bare = all(word.rank in (_PLAIN_ADJECTIVE, _ADJECTIVE) for word in words[:-1])
    last = words[-1].base if is_bare else words[-1].last
    return " ".join([*(word.form for word in words[:-1]), last])


def _belongs(run: list[_Word], start: int, end: int) -> bool:
    """True for "kurulması" in "sözleşmenin kurulması" and for "hakları" in "insan hakları"."""
    if not start:
        return False
    before, word = run[start - 1], run[end - 1]
    if before.ending == "genitive" or _is_letter(before):
        return _is_possessed(word)
    # More care without a genitive: "ders notu psikoloji" is about "psikoloji".
    is_possessed = word.ending == "possessive" or word.form.endswith(_POSSESSED)
    return end == start + 1 and before.rank in (_COURSE, _FRAME) and is_possessed


def _is_whole(run: list[_Word], start: int, end: int) -> bool:
    """True if this part of the heading talks about nothing but the phrase."""
    if end < len(run) and run[end].form in _LINKS:  # "center | of mass"
        return False
    if start > 1 and run[start - 1].form in _LINKS and run[start - 2].rank == _TOPIC:
        return False
    left, right = start, end
    while left and run[left - 1].rank in (_COURSE, _FRAME):
        left -= 1
    while right < len(run) and run[right].rank in (_COURSE, _FRAME):
        right += 1
    starts = left == 0 or run[left - 1].ending == "case" or _is_gap(run[left - 1])
    ends = right == len(run) or run[right - 1].ending == "case" or _is_gap(run[right])
    return starts and ends


def _count_free(runs: list[dict[tuple[int, int], str]], found: dict[str, _Phrase]) -> Counter[str]:
    """Occurrences that are not just a part of a longer candidate."""
    free: Counter[str] = Counter()
    for keys in runs:
        spans = {span: key for span, key in keys.items() if key in found}
        covered = {
            (s, e)
            for (start, end), key in spans.items()
            if not found[key].is_genitive
            for s in range(start, end)
            for e in range(s + 1, end + 1)
            if e - s < end - start
        }
        free.update(key for span, key in spans.items() if span not in covered)
    return free


def topic_key(label: str) -> str:
    """Same key for every inflection of a topic: ``Zincir Kuralları`` and ``zincir kuralını``."""
    return _stems_of(fold(label))


def short_stems(key: str) -> tuple[str, ...]:
    """``metn`` for the key ``metin``: how "metni" and "metnin" begin."""
    return tuple(stem for stem, noun in _DROPPED_VOWEL.items() if noun == key)


def chunk_mentions(folded: str, label: str) -> bool:
    """True if the folded heading and text of a chunk contain the topic in any inflection."""
    return f" {topic_key(label)} " in f" {_stems_of(folded)} "


@lru_cache(maxsize=8192)  # callers ask about all topics of a document, chunk by chunk
def _stems_of(folded: str) -> str:
    return " ".join(map(_stem, re.findall(r"[^\W_]{1,40}", _SUFFIX.sub("", folded))))


# --- Step 2: labels for all documents -------------------------------------------------------------

# Limit for a topic, relative to the strongest one if title and headings did not count. Compared to
# the title itself, nothing else in a note without headings would be strong enough.
_MIN_SHARE = 0.5
_REPEATED = 0.7  # factor for a topic that contains a chosen one or is a part of it


def assign_topics(
    candidates: dict[int, dict[str, dict]], per_document: int = 8
) -> dict[int, list[tuple[str, float]]]:
    """Best topics of every document as ``(label, weight)``, weight 1.0 for the strongest one."""
    total = len(candidates)
    in_text = Counter(key for found in candidates.values() for key in found)
    in_headings = Counter(
        key for found in candidates.values() for key, phrase in found.items() if phrase["h"]
    )

    def is_boilerplate(key: str, phrase: dict) -> bool:
        seen = in_headings if phrase["h"] else in_text
        return total > 4 and seen[key] > 0.6 * total

    chosen = {}
    for doc_id, found in candidates.items():
        own = {key: p for key, p in found.items() if not is_boilerplate(key, p)} or found
        rarity = {key: 0.5 + math.log(1 + total / in_text[key], 1 + total) for key in own}
        scores = {key: rarity[key] * _score(key, p["n"], p["h"]) for key, p in own.items()}
        in_body = [rarity[key] * _score(key, p["n"], 0) for key, p in own.items()]
        central = {key for key, p in own.items() if p["h"] > 3}
        least = _MIN_SHARE * max(in_body, default=0)
        chosen[doc_id] = _choose(scores, central, least, per_document)
    labels = _labels(candidates, {key for topics in chosen.values() for key, _ in topics})
    return {
        doc_id: [(labels[key], round(weight, 3)) for key, weight in topics]
        for doc_id, topics in chosen.items()
    }


def _score(key: str, count: float, heading_weight: int) -> float:
    """Strength of a phrase inside its document."""
    length = (1.0, 1.4, 1.5)[min(key.count(" "), 2)]
    return math.log2(1 + count + 2 * min(heading_weight, 6)) * length


def _choose(
    scores: dict[str, float], central: set[str], least: float, limit: int
) -> list[tuple[str, float]]:
    """The strongest topics. One that repeats a chosen one has to be stronger, or central."""
    top = max(scores.values(), default=0)
    chosen: list[tuple[str, float]] = []
    repeated = set(central)
    while scores and len(chosen) < limit:
        best = min(scores, key=lambda key: (-scores[key], key))
        score = scores.pop(best)
        if score < least:
            break
        chosen.append((best, score / top))
        for key in scores.keys() - repeated:
            if f" {key} " in f" {best} " or f" {best} " in f" {key} ":
                scores[key] *= _REPEATED
                repeated.add(key)
    return chosen


def _labels(candidates: dict[int, dict[str, dict]], keys: set[str]) -> dict[str, str]:
    """One spelling per topic for all documents."""
    spellings: dict[str, Counter[str]] = defaultdict(Counter)
    for found in candidates.values():
        for key in keys & found.keys():
            spellings[key].update(found[key]["f"])
    return {key: _best_spelling(counts) for key, counts in spellings.items()}


def _best_spelling(counts: Counter[str]) -> str:
    """The shortest spelling that is not an exception, so ``türev`` rather than ``türevler``."""
    merged: dict[str, Counter[str]] = defaultdict(Counter)  # DNA and dna, türev and turev
    for spelling, count in counts.items():
        merged[fold(spelling)][spelling] += count
    most = max(variants.total() for variants in merged.values())
    share = 0.5 if any(" " in spelling for spelling in counts) else 0.1
    common = [variants for variants in merged.values() if variants.total() >= share * most]
    variants = min(common, key=lambda v: (len(min(v)), min(v)))
    return min(variants, key=lambda word: (-variants[word], word.isascii(), word))

"""PDF conversion.

Whole documents come from fixtures/pdf (made by fixtures/make_pdfs.py), single behaviours from
small PDFs drawn here. Expected texts were written from the source, not from the output.
"""

import re
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path

import pytest
from fixtures.make_pdfs import TWO_COLUMNS
from fixtures.tesseract import without_text_recognition
from PIL import Image
from pypdfium2 import PdfDocument
from reportlab.lib.pdfencrypt import StandardEncryption
from reportlab.lib.utils import ImageReader, simpleSplit
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

from notdizin.models import NotdizinError
from notdizin.ocr import OcrError, TextBox, readers
from notdizin.pdf import _BOLD, _compose, _Glyph, _is_space, _Style, convert_pdf
from notdizin.text import fold

FIXTURES = Path(__file__).parent / "fixtures" / "pdf"
WIDTH, HEIGHT = 420, 595
LEFT = 50

pdfmetrics.registerFont(TTFont("Vera", "Vera.ttf"))
pdfmetrics.registerFont(TTFont("VeraBd", "VeraBd.ttf"))

FILLER = (
    "Bu paragraf sayfadaki olağan metni temsil eder. Yazı boyutunun ve satır aralığının "
    "belirlenebilmesi için birkaç satır sürmesi gerekir, bu yüzden biraz uzatılmıştır."
)


@pytest.fixture
def convert(tmp_path):
    """Convert a PDF with one drawing function per page."""

    def run(*pages, size=(WIDTH, HEIGHT), name="belge.pdf", title="", encrypt=None, **options):
        path = tmp_path / name
        canvas = Canvas(str(path), pagesize=size, encrypt=encrypt)
        canvas.setTitle(title)
        for draw in pages:
            draw(canvas)
            canvas.showPage()
        canvas.save()
        return convert_pdf(path, **options)

    return run


def write(canvas, top, *lines, x=LEFT, size=10, font="Vera", pitch=1.4):
    """Draw lines below each other, the first ``top`` points below the upper edge."""
    canvas.setFont(font, size)
    for row, line in enumerate(lines):
        canvas.drawString(x, HEIGHT - top - row * pitch * size, line)
    return top + len(lines) * pitch * size


def paragraph(canvas, top, text, x=LEFT, width=WIDTH - 2 * LEFT, size=10, font="Vera"):
    return write(canvas, top, *simpleSplit(text, font, size, width), x=x, size=size, font=font) + 8


def justified(canvas, top, text, width, size=10, font="Vera"):
    words = text.split()
    widths = [pdfmetrics.stringWidth(word, font, size) for word in words]
    gap, x = (width - sum(widths)) / (len(words) - 1), LEFT
    for word, word_width in zip(words, widths, strict=True):
        write(canvas, top, word, x=x, size=size, font=font)
        x += word_width + gap


def line(canvas, x0, top0, x1, top1):
    canvas.line(x0, HEIGHT - top0, x1, HEIGHT - top1)


def blocks(markdown):
    return markdown.split("\n\n")


# ------------------------------------------------------------------------------- whole documents

ARTICLE = [
    """\
# Deprem Dalgaları

Bir deprem sırasında açığa çıkan enerjinin bir bölümü, odaktan her yöne yayılan esnek dalgalar \
biçiminde taşınır. Bu dalgaların hızları ve izledikleri yollar, geçtikleri kayaçların yoğunluğuna \
ve esnekliğine bağlıdır; bu nedenle sismologlar yerkabuğunun derinliklerini görmeden \
inceleyebilirler.

## 1. Cisim Dalgaları

Cisim dalgaları yerin içinde ilerler ve kayıt istasyonlarına yüzey dalgalarından önce ulaşır. \
İki türü vardır:

- P dalgaları boyuna dalgalardır; tanecikler yayılma doğrultusunda titreşir.
    - En hızlı dalgalardır ve sismograma ilk onlar kaydedilir.
    - Katılarda, sıvılarda ve gazlarda ilerleyebilirler.
- S dalgaları enine dalgalardır ve sıvılardan geçemez.

### 1.1 Hızların karşılaştırılması

Üst kabukta ölçülen tipik değerler aşağıdaki çizelgede verilmiştir.

| Kayaç | P hızı (km/s) | S hızı (km/s) |
| --- | --- | --- |
| Granit | 5,6 | 3,3 |
| Bazalt | 6,4 | 3,6 |
| Kumtaşı, suya doygun | 3,9 | 2,1 |

Su, S dalgalarını iletmediğinden gözeneklerdeki H₂O miktarı iki hızın oranını değiştirir. \
Kırıntılı kayaçlarda bu etki belirgindir.""",
    """\
## 2. Yüzey Dalgaları

Yüzey dalgaları yalnızca yerin yüzeyine yakın bölümde yayılır. Genlikleri büyük, periyotları \
uzundur; yapılardaki hasarın önemli bir bölümünden bu dalgalar sorumludur. Love dalgaları zemini \
yatay düzlemde sağa sola sallar, Rayleigh dalgaları ise su yüzeyindeki dalgalar gibi yuvarlanarak \
ilerler.

### 2.1 Odak uzaklığının bulunması

1. Sismogramda P ve S dalgalarının varış zamanları işaretlenir.
2. İki varış arasındaki süre ölçülür.
3. Süre, bölge için hazırlanmış zaman-uzaklık eğrisinde yerine konur ve istasyonun odağa \
uzaklığı okunur.

Üç istasyonun uzaklık çemberleri tek bir noktada kesişir. Bu nokta, depremin dış merkezidir.""",
    """\
## 3. Büyüklük ve Şiddet

Büyüklük, odakta açığa çıkan enerjinin ölçüsüdür ve her deprem için tektir. Şiddet ise depremin \
belirli bir yerdeki etkisini anlatır; uzaklığa ve zemine göre değişir.

| Özellik | Büyüklük | Şiddet |
| --- | --- | --- |
| Neyi ölçer? | enerjiyi | etkiyi |
| Ölçek | moment | Mercalli |
| Yere göre değişir mi? | hayır | evet |

Büyüklükteki bir birimlik artış, yer hareketinin genliğinde 10 kat, enerjide ise yaklaşık 32 kat \
artış demektir.""",
]


def test_article_printed_by_a_browser():
    document = convert_pdf(FIXTURES / "makale.pdf")
    assert [page.markdown for page in document.pages] == ARTICLE
    assert [page.number for page in document.pages] == [1, 2, 3]
    assert (document.title, document.kind, document.warnings) == ("Deprem Dalgaları", "pdf", [])


def test_two_column_page_reads_like_its_source():
    document = convert_pdf(FIXTURES / "iki-sutun.pdf")
    source = re.sub(r"<[^>]+>", " ", TWO_COLUMNS.split("</head>")[1])
    text = re.sub(r"(?m)^(#+|-) ", "", document.pages[0].markdown)
    assert text.split() == source.split()
    assert document.title == "Liman Kentlerinde Su Yönetimi"  # not "Adsız belge"


def test_slides():
    document = convert_pdf(FIXTURES / "slayt.pdf")
    assert document.title == "Hücre Bölünmesi"  # not "PowerPoint Sunusu"
    assert [page.markdown for page in document.pages] == [
        "# Hücre Bölünmesi\n\nGenel Biyoloji, 5. hafta",
        "# Mitozun evreleri\n\n"
        "- Profaz: kromozomlar kısalıp kalınlaşır\n"
        "- Metafaz: kromozomlar ortada dizilir\n"
        "    - Sayım için en uygun evredir\n"
        "- Anafaz: kardeş kromatitler ayrılır\n"
        "- Telofaz: iki çekirdek oluşur",
        "# Mayoz neden gereklidir?\n\n"
        "- Kromozom sayısı yarıya iner\n"
        "- Krossing over çeşitlilik sağlar, çünkü homolog kromozomlar arasında parça değişimi olur",
        "# Özet\n\nMitoz aynı, mayoz farklı hücreler üretir.",
    ]


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        (
            "latex-ot1.pdf",  # ¸ and s are separate glyphs at the same place
            "Başlangıç koşulları değişince çözüm de değişir. Şekil ve Çizelge İncelenirken ölçeğe "
            "dikkat edilmelidir; ağırlık, uzunluğun küpüyle büyür. YAĞMUR, GÜNEŞ ve ÖĞRENCİ gibi "
            "büyük harfli sözcükler de doğru okunmalıdır.",
        ),
        (
            "latex-bitmap.pdf",  # only codes of TeX's own encoding, no Unicode values
            "Olasılık dağılımı, bir değişkenin alabileceği değerlerin ne sıklıkta görüldüğünü "
            "tanımlar. İki değişkenin bağımsız olması fikri, ortak dağılımın çarpım biçiminde "
            "yazılmasıdır. Şimdi bunu örneklerle görelim.",
        ),
        (
            "latex-formul.pdf",
            "Ölçüm n kez yinelenirse ortalama:\n\n"
            "m = 1/n ∑ᵢ₌₁ⁿxᵢ ∫ₐᵇ f(x)dx\n\n"
            "Her x ∈ A için f → 0 olur.",
        ),
        # ö as o¨, a ligature, Arabic from left to right, x as one letter of two UTF-16 units
        ("unicode.pdf", "Köşe fikir (بسم) besmele x"),
    ],
)
def test_fonts_that_store_letters_in_their_own_way(name, expected):
    assert convert_pdf(FIXTURES / name).pages[0].markdown == expected


# ------------------------------------------------------------------------------- Turkish letters


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "De˘gi¸sken ¨ol¸c¨um¨u, ¸cal¸sma ve ˙I¸slem",  # accent first
            "Değişken ölçümü, çalşma ve İşlem",
        ),
        ("Deg˘is¸ken o¨lc¸u¨mu¨, bag˘ımsız", "Değişken ölçümü, bağımsız"),  # letter first
    ],
)
def test_accents_beside_their_letter(convert, text, expected):
    document = convert(lambda c: write(c, 60, text))
    assert document.pages[0].markdown == expected


def test_stroke_before_its_sign():
    """TeX draws the stroke of ≠ first and the equals sign over it. The places are real ones."""
    places = [("x", 194, 200), ("\u0338", 203, 210), ("=", 203, 212), ("2", 215, 220)]
    style = _Style(11, False, False)
    composed = _compose([_Glyph(char, x0, x1, 500, style, 0) for char, x0, x1 in places])
    assert [glyph.char for glyph in composed] == ["x", "≠", "2"]


def test_latin5_text_read_as_latin1_is_repaired(convert):
    text = "Baðýmsýz deðiþkenler için þu ölçüm ve Ýstanbul iþareti bir arada kullanýlýr."
    document = convert(lambda c: paragraph(c, 60, text, font="Helvetica"))
    expected = "Bağımsız değişkenler için şu ölçüm ve İstanbul işareti bir arada kullanılır."
    assert document.pages[0].markdown == expected


@pytest.mark.parametrize(
    ("before", "after", "space", "gap", "expected"),
    [
        ("f", "ö", 1, 0.07, True),  # "sınıf öğrencileri": the "f" leans over the space
        ("f", "ö", 2, 0.0, True),
        ("f", "e", 2, -0.05, False),  # "different" with a space that is taken back
        ("f", "e", 0, 0.06, False),
        ("n", "ö", 1, 0.07, False),
    ],
)
def test_space_after_an_f(before, after, space, gap, expected):
    assert _is_space(before, after, space, gap) is expected


def test_names_of_bold_fonts():
    assert all(map(_BOLD.search, ["Arial-BoldMT", "AdvTT1a2b3c4d.B", "CMBX12", "X.BI"]))
    assert not any(map(_BOLD.search, ["ArialMT", "AdvTT1a2b3c4d", "AdvTT1a2b3c4d.I", "CMR10"]))


def test_icelandic_letters_stay(convert):
    text = "Það er gott að lesa íslenskar sögur á kvöldin, því þær eru góðar."
    assert convert(lambda c: write(c, 60, text, size=8)).pages[0].markdown == text


# ------------------------------------------------------------------------------------ paragraphs


@pytest.mark.parametrize(
    ("first", "second", "expected"),
    [
        (
            "Bu satırın sonunda bölünen bir sözcük var, adı karşılaş-",
            "tırma olan.",
            "karşılaştırma",
        ),
        ("Derste tartışılan konulardan birinin adı da neden-", "sonuç ilişkisi", "neden-sonuç"),
        ("Yazışmalar artık kâğıt yerine çoğunlukla e-", "posta ile yürütülüyor.", "e-posta"),
        ("Bu kuram ilk kez iki araştırmacının, yani Yılmaz-", "Kaya ikilisinin", "Yılmaz-Kaya"),
    ],
)
def test_hyphen_at_the_end_of_a_line(convert, first, second, expected):
    def page(canvas):
        top = write(canvas, 60, first, second)
        write(canvas, top + 20, "Her neden bir sonuç doğurur, her sonuç da bir neden ister.")

    words = re.split(r"[ ,.]+", convert(page).pages[0].markdown)
    assert expected in words


def test_word_broken_across_pages_stays_on_the_first(convert):
    first, second = convert(
        lambda c: write(c, 500, "Bu sayfanın son satırındaki sözcük bölünmüştür: karşılaş-"),
        lambda c: write(c, 60, "tırma burada sürer ve cümle biter."),
    ).pages
    assert first.markdown.endswith("karşılaştırma")
    assert second.markdown == "burada sürer ve cümle biter."


def test_where_paragraphs_end(convert):
    indented = "Girintili satır bir paragraf başlatır ve sürdüğü için"
    short = "burada, satırın ortasından sonra biter."

    def page(canvas):
        top = paragraph(canvas, 60, FILLER)  # followed by a wider gap
        top = write(canvas, top, *simpleSplit(FILLER, "Vera", 10, 320))  # by an indented line
        top = write(canvas, top, indented, x=LEFT + 20)
        top = write(canvas, top, short)  # by nothing but the room left on its last line
        write(canvas, top, "Bu satır yeni bir paragrafa aittir.")

    expected = [FILLER, FILLER, f"{indented} {short}", "Bu satır yeni bir paragrafa aittir."]
    assert blocks(convert(page).pages[0].markdown) == expected


def test_wide_word_gaps_of_justified_lines(convert):
    lines = ["Dar sütunlarda iki yana", "yaslanan satırların sözcük", "araları çok açılır."]

    def page(canvas):
        paragraph(canvas, 60, FILLER)
        justified(canvas, 150, lines[0], 170)  # gaps of about two ems
        justified(canvas, 164, lines[1], 170)
        write(canvas, 178, lines[2])

    assert blocks(convert(page).pages[0].markdown) == [FILLER, " ".join(lines)]


def test_axis_of_a_chart_above_a_justified_line(convert):
    """Both rows have gaps at the same place, but one row of numbers is no column."""

    def page(canvas):
        paragraph(canvas, 60, FILLER)
        for number in range(7):
            write(canvas, 150, str(number), x=LEFT + 28 * (number + 1), size=7.5)
        justified(canvas, 164, "Gen sayısı arttıkça basamaklar küçülür.", 235)

    found = blocks(convert(page).pages[0].markdown)
    assert found[1:] == ["0 1 2 3 4 5 6", "Gen sayısı arttıkça basamaklar küçülür."]


def test_abstracts_side_by_side_above_two_columns(convert):
    texts = [
        "Bu çalışma kıyı kentlerinin suyu nasıl bulduğunu ve sakladığını belgelerle inceler.",
        "This study uses old records to examine how coastal towns found and stored water.",
        FILLER,
        "İkinci sütun ilk sütunun bitmesini bekler, çünkü okuma sırası ancak böyle doğru olur.",
    ]

    def page(canvas):
        for number, text in enumerate(texts):
            column, part = number % 2, number // 2
            paragraph(canvas, 60 + 100 * part, text, x=LEFT + 170 * column, width=150, size=9)
        line(canvas, LEFT, 145, LEFT + 320, 145)

    assert blocks(convert(page).pages[0].markdown) == texts


def test_lines_of_a_paragraph_that_start_like_a_list_item(convert):
    lines = ["Sınav bu dönem de her zamanki gibi ayın, yani ocağın", "15. gününde yapılır; geç"]
    document = convert(lambda c: write(c, 60, *lines, "kalan öğrenci alınmaz."))
    assert document.pages[0].markdown == " ".join([*lines, "kalan öğrenci alınmaz."])


def test_characters_with_a_meaning_in_markdown_are_escaped(convert):
    def page(canvas):
        paragraph(canvas, 60, "1923. yıl, a*b*c çarpımı, `x` ve &lt; düz metindir, <b> de.")
        write(canvas, 120, "# işareti de öyle")

    assert blocks(convert(page).pages[0].markdown) == [
        r"1923\. yıl, a\*b\*c çarpımı, \`x\` ve \&lt; düz metindir, \<b> de.",
        r"\# işareti de öyle",
    ]


def test_spaced_letters_and_double_printing(convert):
    def page(canvas):
        canvas.setFont("Vera", 10)
        canvas.drawString(LEFT, HEIGHT - 60, "Önsöz ve aralıklı yazı", charSpace=1.5)
        write(canvas, 100, "Gölgeli")
        write(canvas, 100.3, "Gölgeli", x=LEFT + 0.3)

    assert blocks(convert(page).pages[0].markdown) == ["Önsöz ve aralıklı yazı", "Gölgeli"]


# -------------------------------------------------------------------------------------- headings


def test_headings_follow_size_and_weight_in_the_whole_document(convert):
    def page(title, section):
        def draw(canvas):
            top = write(canvas, 70, title, size=18, font="VeraBd") + 10
            top = paragraph(canvas, top, FILLER) + 8
            top = write(canvas, top, section, size=13) + 4
            top = paragraph(canvas, top, FILLER) + 8
            top = write(canvas, top, "Kalın ara başlık", font="VeraBd") + 4
            paragraph(canvas, top, FILLER)

        return draw

    document = convert(page("Birinci Bölüm", "Amaç"), page("İkinci Bölüm", "Yöntem"))
    for number, names in enumerate([("Birinci Bölüm", "Amaç"), ("İkinci Bölüm", "Yöntem")]):
        found = re.findall(r"^#.*", document.pages[number].markdown, re.M)
        assert found == [f"# {names[0]}", f"## {names[1]}", "### Kalın ara başlık"]
    assert document.title == "Birinci Bölüm"


def test_heading_of_two_lines_with_the_line_spacing_of_the_text(convert):
    def page(canvas):
        top = write(canvas, 60, "Güneş Panellerinde", "Verim Kayıpları", size=18, pitch=1.6)
        write(canvas, top, *simpleSplit(FILLER, "Vera", 10, 320), pitch=1.6)

    expected = ["# Güneş Panellerinde Verim Kayıpları", FILLER]
    assert blocks(convert(page).pages[0].markdown) == expected


def test_heading_over_two_columns_with_a_short_last_line(convert):
    def page(canvas):
        write(canvas, 60, "Kıyı Kentlerinde Isı Adası", "Etkisinin", size=20)
        for x in (LEFT, 225):
            for part in range(3):
                paragraph(canvas, 120 + 100 * part, FILLER, x=x, width=145, size=8)

    assert blocks(convert(page).pages[0].markdown)[0] == "# Kıyı Kentlerinde Isı Adası Etkisinin"


def test_title_in_bold_capitals_at_the_size_of_the_text(convert):
    title = (
        "KIYI KENTLERİNDE ISI ADASI ETKİSİNİN",
        "UYDU GÖRÜNTÜLERİYLE İNCELENMESİ VE",
        "YEŞİL ALANLARIN SICAKLIĞA ETKİSİ",
    )

    def page(canvas):
        top = write(canvas, 60, *title, font="VeraBd") + 10
        paragraph(canvas, top, FILLER)

    assert blocks(convert(page).pages[0].markdown) == ["# " + " ".join(title), FILLER]


def test_bold_words_and_sentences_are_no_headings(convert):
    def page(canvas):
        top = paragraph(canvas, 60, FILLER)
        top = write(canvas, top, "Dikkat: bu kalın yazı bir cümledir.", font="VeraBd") + 8
        write(canvas, top, "Kalın", font="VeraBd")
        write(canvas, top, "başlayan satır da başlık değildir.", x=LEFT + 38)

    assert "#" not in convert(page).pages[0].markdown


def test_second_half_of_a_sentence_is_no_heading(convert):
    def slide(canvas):
        write(canvas, 60, "Riskin paylaşılması", size=24)
        write(canvas, 120, "• Ambarda bozulan tahıl, köydeki evler", size=15)
        write(canvas, 148, "arasında paylaşılırdı.", size=15)
        paragraph(canvas, 200, FILLER, size=12, width=600)

    found = blocks(convert(slide, size=(800, HEIGHT)).pages[0].markdown)
    assert found[0] == "# Riskin paylaşılması"
    assert not any(block.startswith("#") for block in found[1:])


def test_slightly_larger_running_text_is_no_heading(convert):
    def page(canvas):
        top = paragraph(canvas, 60, FILLER + " " + FILLER, size=11)
        top = paragraph(canvas, top, "Özetin kısa bir paragrafı da vardır.", size=11)
        for _ in range(4):
            top = paragraph(canvas, top, FILLER)

    assert "#" not in convert(page).pages[0].markdown


def test_running_headers_go_but_numbered_titles_stay(convert):
    def page(number):
        def draw(canvas):
            write(canvas, 30, "Fizik II Ders Notları", size=8)
            write(canvas, 30, f"Hafta {number}", size=8, x=330)
            top = write(canvas, 70, f"Hafta {number}", size=18) + 10
            paragraph(canvas, top, FILLER)
            write(canvas, 570, f"- {number} -", size=8, x=200)

        return draw

    for number, result in enumerate(convert(*map(page, range(1, 6))).pages, 1):
        assert blocks(result.markdown) == [f"# Hafta {number}", FILLER]


def test_page_numbers_go_but_the_numbers_of_chapters_stay(convert):
    """Both come back at the same place, but the number of a chapter is large."""

    def page(number):
        def draw(canvas):
            if number % 2:  # a chapter begins, as usual without a page number
                write(canvas, 50, str(number // 2), size=22)
            else:
                write(canvas, 565, str(number), size=12, x=340)
            paragraph(canvas, 130, FILLER)

        return draw

    for number, result in enumerate(convert(*map(page, range(31, 41))).pages, 31):
        expected = [str(number // 2), FILLER] if number % 2 else [FILLER]
        assert blocks(result.markdown) == expected


def test_numbers_at_the_edge_that_do_not_count_the_pages_stay(convert):
    def page(year):
        def draw(canvas):
            write(canvas, 50, str(year), size=12)
            paragraph(canvas, 130, FILLER)

        return draw

    years = [1914, 1919, 1920, 1923]
    pages = convert(*map(page, years)).pages
    assert [blocks(page.markdown)[0] for page in pages] == [str(year) for year in years]


def test_page_numbers_go_when_a_sheet_shows_two_pages(convert):
    def sheet(number):
        def draw(canvas):
            paragraph(canvas, 130, FILLER)
            write(canvas, 565, str(2 * number), size=9)
            write(canvas, 565, str(2 * number + 1), size=9, x=340)

        return draw

    pages = convert(*map(sheet, range(6, 12))).pages
    assert [page.markdown for page in pages] == [FILLER] * 6


def test_worksheet_titles_in_bold_are_no_running_headers(convert):
    def page(number):
        def draw(canvas):
            write(canvas, 60, f"TEST {number}. Boşlukları doldurun.", font="VeraBd")
            paragraph(canvas, 90, FILLER)

        return draw

    for number, result in enumerate(convert(*map(page, range(1, 6))).pages, 1):
        assert f"TEST {number}. Boşlukları doldurun." in result.markdown


def test_headers_of_a_journal(convert):
    def page(number):
        def draw(canvas):
            write(canvas, 98, "Aksoy ve Toprak" if number % 2 else "Göllerde Yaşam", size=9)
            if number == 1:
                write(canvas, 60, "Aksoy, B. (2021). Göllerde yaşam. Göl Dergisi, 4(1), 1-23.")
            paragraph(canvas, 130, FILLER)
            for top in (500, 515, 530):  # the footer looks like a table
                line(canvas, LEFT, top, 350, top)
            write(canvas, 511, "Cilt 4", size=8)
            write(canvas, 511, "Sayı 1", size=8, x=250)
            write(canvas, 526, "Volume 4", size=8)
            write(canvas, 526, "Issue 1", size=8, x=250)
            write(canvas, 560, f"[{3117 + number}]", size=12, x=190)

        return draw

    first, *others = convert(*map(page, range(1, 7))).pages
    assert "Aksoy, B. (2021)" in first.markdown
    assert [page.markdown for page in others] == [FILLER] * 5


def test_web_addresses_at_the_edge_of_a_page_stay(convert):
    def page(canvas):
        paragraph(canvas, 60, FILLER)
        write(canvas, 560, "https://doi.org/10.1234/kaynakca", size=9)

    document = convert(page, lambda canvas: paragraph(canvas, 60, "Başka bir sayfanın metni."))
    assert "https://doi.org/10.1234/kaynakca" in document.pages[0].markdown


# ------------------------------------------------------------------------------------ lists, code


def test_lists(convert):
    def page(canvas):
        top = write(canvas, 60, "• Birinci madde uzun olduğu için ikinci satıra")
        top = write(canvas, top, "taşar ve orada biter.", x=LEFT + 11)
        top = write(canvas, top, "– alt madde", x=LEFT + 20)
        top = write(canvas, top, "• İkinci madde") + 20
        top = write(canvas, top, "a) ilk seçenek", "b) ikinci seçenek") + 20
        top = write(canvas, top, "a. yatay geçiş", "b. dikey geçiş") + 20
        write(canvas, top, "1. Dosyayı açın.", "2. Kaydedin.")

    assert convert(page).pages[0].markdown == (
        "- Birinci madde uzun olduğu için ikinci satıra taşar ve orada biter.\n"
        "    - alt madde\n"
        "- İkinci madde\n"
        "- a) ilk seçenek\n"
        "- b) ikinci seçenek\n"
        "- a. yatay geçiş\n"
        "- b. dikey geçiş\n"
        "1. Dosyayı açın.\n"
        "2. Kaydedin."
    )


def test_answers_beside_each_other(convert):
    def page(canvas):
        top = write(canvas, 60, "1. Aşağıdakilerden hangisi kimyasal bir özelliktir?")
        for left, right in [("A) Yoğunluk", "B) Yanıcılık"), ("C) Sertlik", "D) İletkenlik")]:
            write(canvas, top, left, x=LEFT + 15)
            top = write(canvas, top, right, x=LEFT + 150)

    assert convert(page).pages[0].markdown == (
        "1. Aşağıdakilerden hangisi kimyasal bir özelliktir?\n"
        "    - A) Yoğunluk\n"
        "    - B) Yanıcılık\n"
        "    - C) Sertlik\n"
        "    - D) İletkenlik"
    )


@pytest.mark.parametrize(
    ("items", "expected"),
    [
        (["1. Dosyayı açın.", "2. Kaydedin."], ["1. Dosyayı açın.", "2. Kaydedin."]),
        (["– Nüfus artışı", "– Göç"], ["- Nüfus artışı", "- Göç"]),
        (["• Nüfus artışı", "• Göç"], ["- Nüfus artışı", "- Göç"]),
        (["a) Bitkiler", "b) Hayvanlar"], ["- a) Bitkiler", "- b) Hayvanlar"]),
        (["ii. Bitkiler", "iii. Hayvanlar"], ["- ii. Bitkiler", "- iii. Hayvanlar"]),
    ],
)
def test_short_items_below_a_longer_line(convert, items, expected):
    intro = "Bu başlık altında sırasıyla şunlar ele alınacaktır:"
    document = convert(lambda c: write(c, 60, intro, *items))
    assert blocks(document.pages[0].markdown) == [intro, "\n".join(expected)]


def test_long_items_whose_last_line_is_full(convert):
    sentence = "Bu maddenin bütün satırları sütunu tam olarak doldurur."
    text = [sentence] * 10
    document = convert(lambda c: write(c, 60, f"1. {sentence}", *text, f"2. {sentence}", *text))
    item = " ".join([sentence, *text])
    assert document.pages[0].markdown == f"1. {item}\n2. {item}"


def test_steps_with_numbers_in_a_column_of_their_own(convert):
    def page(canvas):
        paragraph(canvas, 60, FILLER)
        steps = ["Menüden Dosya komutunu seçin.", "Adı yazın.", "Tamam düğmesine basın."]
        for number, step in enumerate(steps, 1):
            write(canvas, 120 + 14 * number, str(number))
            write(canvas, 120 + 14 * number, step, x=LEFT + 20)

    expected = "1. Menüden Dosya komutunu seçin.\n2. Adı yazın.\n3. Tamam düğmesine basın."
    assert blocks(convert(page).pages[0].markdown) == [FILLER, expected]


def test_item_with_a_bold_beginning_that_fills_the_line(convert):
    def page(canvas):
        write(canvas, 60, "Giriş ........ 2")  # no paragraph that could go on
        write(canvas, 74, "Temel kavramlar nelerdir?", font="VeraBd")
        write(canvas, 180, "•")
        write(canvas, 180, "Sigorta, benzer riskleri taşıyan çok kişinin", font="VeraBd", x=64)
        write(canvas, 194, "Ortak bir havuza prim ödemesidir.", x=64)

    found = blocks(convert(page).pages[0].markdown)
    assert found[-1] == (
        "- Sigorta, benzer riskleri taşıyan çok kişinin Ortak bir havuza prim ödemesidir."
    )


def test_numbers_without_a_space(convert):
    def page(canvas):
        write(canvas, 60, "9. Birinci soru budur.")
        write(canvas, 72, "10.İkinci sorunun numarası bitişik.")
        write(canvas, 84, "a) evet", x=LEFT + 20)
        write(canvas, 96, "b) hayır", x=LEFT + 20)
        write(canvas, 108, "11.______ boşluğunu doldurun.")
        paragraph(canvas, 150, "Uzunluk yaklaşık 2.5 metredir. " * 6)

    assert convert(page).pages[0].markdown.split("\n")[:5] == [
        "9. Birinci soru budur.",
        "10. İkinci sorunun numarası bitişik.",
        "    - a) evet",
        "    - b) hayır",
        "11. ______ boşluğunu doldurun.",
    ]


def test_blanks_of_an_exercise_stay(convert):
    items = [f"{n}. ____ kartal, ____ serçeden {n} kat hızlı uçar ____ ." for n in range(1, 5)]

    def page(canvas):
        write(canvas, 60, *items)

    assert convert(page).pages[0].markdown == "\n".join(items)


def test_table_of_contents_keeps_names_and_pages(convert):
    def page(canvas):
        write(canvas, 60, "1. Giriş ........................ 3", "1.1 Amaç ................... 12")

    assert convert(page).pages[0].markdown == "- 1\\. Giriş … 3\n- 1.1 Amaç … 12"


def test_code_keeps_lines_and_indentation(convert):
    code = [
        "def topla(a, b):",
        "    # iki sayi",
        "    return a + b",
        "",
        "topla(1, 2)",
    ]

    def page(canvas):
        paragraph(canvas, 60, FILLER)
        canvas.setFillGray(0.95)
        canvas.rect(LEFT, HEIGHT - 210, 300, 90, stroke=0, fill=1)
        canvas.setFillGray(0)
        write(canvas, 135, *code, font="Courier", x=LEFT + 8)

    assert convert(page).pages[0].markdown == "\n".join([FILLER, "", "```", *code, "```"])


# ---------------------------------------------------------------------------------------- tables


def test_ruled_table_with_merged_and_wrapped_cells(convert):
    def page(canvas):
        paragraph(canvas, 60, FILLER)
        for top in (140, 160, 200, 220):
            line(canvas, LEFT, top, 350, top)
        for x in (LEFT, 350):
            line(canvas, x, 140, x, 220)
        line(canvas, 150, 160, 150, 220)  # the first row is one cell
        line(canvas, 250, 160, 250, 220)
        write(canvas, 154, "Ölçüm sonuçları", x=55)
        write(canvas, 174, "Uzun", "hücre", x=55)
        write(canvas, 174, "a|b", x=155)
        write(canvas, 214, "Son", x=55)
        write(canvas, 214, "2", x=155)
        write(canvas, 214, "3", x=255)
        paragraph(canvas, 250, "Tablodan sonra metin sürer.")

    assert blocks(convert(page).pages[0].markdown)[1:] == [
        "| Ölçüm sonuçları |  |  |\n"
        "| --- | --- | --- |\n"
        "| Uzun hücre | a\\|b |  |\n"
        "| Son | 2 | 3 |",
        "Tablodan sonra metin sürer.",
    ]


def test_table_in_a_form_object(convert):
    """Programs wrap whole pages or pictures of other PDFs in forms."""

    def page(canvas):
        paragraph(canvas, 60, FILLER)
        canvas.beginForm("tablo")
        for top in (140, 160, 180):
            line(canvas, LEFT, top, 250, top)
        for x in (LEFT, 150, 250):
            line(canvas, x, 140, x, 180)
        rows_of(canvas, (154, "Madde", "Hız"), (174, "Su", "1480"))
        canvas.endForm()
        canvas.doForm("tablo")

    assert blocks(convert(page).pages[0].markdown)[1] == (
        "| Madde | Hız |\n| --- | --- |\n| Su | 1480 |"
    )


def rows_of(table, *rows, xs=(55, 155, 255), size=10):
    """Write the cells of a table: rows_of(canvas, (top, "a", "b", "c"), …)."""
    for top, *cells in rows:
        for x, cell in zip(xs, cells, strict=False):
            write(table, top, cell, x=x, size=size)


def test_shading_behind_the_text_of_cells_adds_no_rows(convert):
    def page(canvas):
        for top in (140, 170, 200):
            line(canvas, LEFT, top, 250, top)
        for x in (LEFT, 150, 250):
            line(canvas, x, 140, x, 200)
        canvas.setFillGray(0.9)
        for top in (144, 157):  # Word shades each line of a cell
            canvas.rect(55, HEIGHT - top - 12, 90, 12, stroke=0, fill=1)
        canvas.setFillGray(0)
        rows_of(canvas, (154, "Karşılaştırma", "Sonuç"), (167, "başlığı"), (190, "Deney", "12"))

    table = "| Karşılaştırma başlığı | Sonuç |\n| --- | --- |\n| Deney | 12 |"
    assert convert(page).pages[0].markdown == table


def test_table_whose_cells_are_coloured_areas(convert):
    def page(canvas):
        for row in range(3):
            for column in range(2):
                canvas.setFillGray(0.8 if row == 0 else 0.93)
                canvas.rect(LEFT + 100 * column, HEIGHT - 160 - 20 * row, 98, 18, stroke=0, fill=1)
        canvas.setFillGray(0)
        rows_of(canvas, (154, "Gaz", "Oran"), (174, "Azot", "%78"), (194, "Oksijen", "%21"))

    table = "| Gaz | Oran |\n| --- | --- |\n| Azot | %78 |\n| Oksijen | %21 |"
    assert convert(page).pages[0].markdown == table


def test_borders_drawn_in_many_pieces(convert):
    def page(canvas):
        for row in range(17):
            for x in range(LEFT, 250, 5):  # 680 pieces
                line(canvas, x, 140 + 20 * row, x + 5, 140 + 20 * row)
            if row:
                rows_of(canvas, (134 + 20 * row, f"Gün {row}", f"%{row}"))
        for x in (LEFT, 150, 250):
            line(canvas, x, 140, x, 460)

    rows = [f"| Gün {row} | %{row} |" for row in range(1, 17)]
    expected = "\n".join([rows[0], "| --- | --- |", *rows[1:]])
    assert convert(page).pages[0].markdown == expected


def test_tables_with_horizontal_rulings_only(convert):
    """As in theses: no vertical lines, a header over two columns, text between two tables."""

    def page(canvas):
        for top, end in ((100, 350), (117, 349.6), (172, 350)):  # not all of the same length
            line(canvas, LEFT, top, end, top)
        rows_of(canvas, (112, "Gruplar", "Puanlar", "", "U"), xs=(55, 155, 0, 310))
        rows_of(canvas, (130, "Deney", "30", "28,40"), xs=(55, 150, 200))
        write(canvas, 137, "412,5", x=305)  # belongs to both rows
        rows_of(canvas, (144, "Kontrol", "32", "33,10"), xs=(55, 150, 200))
        rows_of(canvas, (158, "Toplam", "62", "61,50"), xs=(55, 150, 200))
        paragraph(canvas, 190, FILLER, width=300)
        for top in (270, 287, 318):
            line(canvas, LEFT, top, 350, top)
        rows_of(canvas, (282, "Gaz", "Oran"), (299, "Azot", "%78"), (313, "Oksijen", "%21"))

    found = blocks(convert(page).pages[0].markdown)
    assert found == [
        "| Gruplar | Puanlar |  | U |\n| --- | --- | --- | --- |\n| Deney | 30 | 28,40 | 412,5 |\n"
        "| Kontrol | 32 | 33,10 |  |\n| Toplam | 62 | 61,50 |  |",
        FILLER,
        "| Gaz | Oran |\n| --- | --- |\n| Azot | %78 |\n| Oksijen | %21 |",
    ]


def test_table_whose_head_is_in_a_box(convert):
    rows = [("Element", "Sayı"), ("Helyum", "2"), ("Bor", "5"), ("Neon", "10"), ("Argon", "18")]

    def page(canvas):
        canvas.rect(LEFT, HEIGHT - 120, 300, 20)
        for row, cells in enumerate(rows):
            rows_of(canvas, (114 + 20 * row, *cells), xs=(56, 210))
        line(canvas, LEFT, 200, LEFT + 300, 200)

    head, *body = ["| " + " | ".join(cells) + " |" for cells in rows]
    assert convert(page).pages[0].markdown == "\n".join([head, "| --- | --- |", *body])


@pytest.mark.parametrize(
    "rows",
    [
        [
            ("Element", "Sembol", "Durum"),
            ("Hidrojen", "H", "gaz"),
            ("Lityum", "Li", "katı"),
            ("Berilyum", "Be", "katı"),
            ("Azot", "N", "gaz"),
        ],
        [
            ("Terim", "Tanım", "Örnek"),
            ("eş anlamlı", "anlamları aynı sözcükler", "al ve kırmızı"),
            ("zıt anlamlı", "anlamları zıt sözcükler", "uzun ve kısa"),
            ("eş sesli", "yazılışı aynı sözcükler", "yüz ve yüz"),
        ],
    ],
)
def test_table_whose_columns_are_as_wide_as_the_longest_text(convert, rows):
    """Excel leaves less than 2 points between the text and the lines."""
    bottom = 60 + 15 * len(rows)

    def page(canvas):
        edges = [LEFT]
        for column in zip(*rows, strict=True):
            longest = max(pdfmetrics.stringWidth(text, "Vera", 11) for text in column)
            edges.append(edges[-1] + longest + 3.75)
        for row, cells in enumerate(rows):
            line(canvas, LEFT, 60 + 15 * row, edges[-1], 60 + 15 * row)
            rows_of(canvas, (71 + 15 * row, *cells), xs=[x + 1.875 for x in edges], size=11)
        line(canvas, LEFT, bottom, edges[-1], bottom)
        for x in edges:
            line(canvas, x, 60, x, bottom)

    head, *body = ["| " + " | ".join(cells) + " |" for cells in rows]
    assert convert(page).pages[0].markdown == "\n".join([head, "| --- | --- | --- |", *body])


def test_blanks_between_the_boxes_of_an_exercise_are_no_table(convert):
    parts = [
        (["yüz", "sıfır", "suda"], ["Su", "Buz", "Tuz"], ["derecede kaynar.", "erir.", "çözünür."]),
        (
            ["kanı", "havayı", "besini"],
            ["Kalp", "Burun", "Mide"],
            ["pompalar.", "ısıtır.", "öğütür."],
        ),
    ]

    def page(canvas):
        top = paragraph(canvas, 50, FILLER)
        for words, before, after in parts:
            canvas.rect(LEFT, HEIGHT - top - 16, 320, 16)  # the words to choose from
            rows_of(canvas, (top + 11, *words), xs=(62, 142, 222))
            for row, (left, right) in enumerate(zip(before, after, strict=True)):
                rows_of(canvas, (top + 34 + 15 * row, left, right), xs=(LEFT, 160))
                line(canvas, 85, top + 36 + 15 * row, 155, top + 36 + 15 * row)
            top += 90

    markdown = convert(page).pages[0].markdown
    assert not re.search(r"^\|.*(?:kaynar|çözünür|pompalar|öğütür)", markdown, re.M)
    assert re.search(r"^Su .*derecede kaynar\.", markdown, re.M)


def test_names_over_groups_of_rows_in_a_table(convert):
    def page(canvas):
        for top in (100, 117, 220):
            line(canvas, LEFT, top, 350, top)
        rows_of(canvas, (112, "Cinsiyet", "", "f"), (130, "", "Kız", "9"), (144, "", "Erkek", "14"))
        rows_of(canvas, (158, "Kardeş sayısı"), (172, "", "Yok", "6"), (186, "", "Bir", "10"))
        rows_of(canvas, (200, "", "Çok", "7"))

    assert convert(page).pages[0].markdown == (
        "| Cinsiyet |  | f |\n| --- | --- | --- |\n|  | Kız | 9 |\n|  | Erkek | 14 |\n"
        "| Kardeş sayısı |  |  |\n|  | Yok | 6 |\n|  | Bir | 10 |\n|  | Çok | 7 |"
    )


def test_decorated_title_is_no_table(convert):
    def page(canvas):
        canvas.setFillGray(0.4)
        for column, row in ((0, 0), (1, 0), (0, 1), (2, 1), (1, 2)):  # squares around a title
            canvas.rect(LEFT + 24 * column, HEIGHT - 80 - 24 * row, 24, 24, stroke=0, fill=1)
        canvas.rect(LEFT + 48, HEIGHT - 104, 300, 48, stroke=0, fill=1)
        canvas.setFillGray(1)
        write(canvas, 88, "SAĞLIK SİGORTASI", size=22, x=LEFT + 30)
        canvas.setFillGray(0)
        paragraph(canvas, 180, FILLER)

    assert blocks(convert(page).pages[0].markdown) == ["# SAĞLIK SİGORTASI", FILLER]


def test_frame_around_a_text_is_no_table(convert):
    def page(canvas):
        canvas.rect(LEFT - 8, HEIGHT - 130, WIDTH - 2 * LEFT + 16, 90)
        paragraph(canvas, 60, FILLER)

    assert convert(page).pages[0].markdown == FILLER


@pytest.mark.parametrize("shade", [0.96, 1.0])  # the grey of inline code, white of a web page
def test_coloured_background_of_words_is_no_table(convert, shade):
    def page(canvas):
        canvas.setFillGray(shade)
        for row in range(5):  # boxes that touch each other, as behind "a b c"
            canvas.rect(LEFT + 60, HEIGHT - 64 - 14 * row, 70, 14, stroke=0, fill=1)
            canvas.rect(LEFT + 130, HEIGHT - 64 - 14 * row, 50, 14, stroke=0, fill=1)
        canvas.setFillGray(0)
        paragraph(canvas, 60, FILLER)

    assert convert(page).pages[0].markdown == FILLER


def test_terms_beside_their_explanation_are_no_columns(convert):
    def page(canvas):
        for row, (term, text) in enumerate(
            [("Hücre", "Canlının en küçük birimi."), ("Doku", "Benzer hücrelerin topluluğu.")] * 4
        ):
            write(canvas, 60 + 16 * row, term)
            write(canvas, 60 + 16 * row, text, x=LEFT + 90)

    found = blocks(convert(page).pages[0].markdown)
    assert found[:2] == ["Hücre Canlının en küçük birimi.", "Doku Benzer hücrelerin topluluğu."]


# -------------------------------------------------------------------------------------- formulas


def test_fraction_is_written_in_one_line(convert):
    def page(canvas):
        paragraph(canvas, 60, FILLER)
        write(canvas, 150, "v =")
        write(canvas, 143, "x + y", x=75)
        line(canvas, 74, 146.5, 104, 146.5)
        write(canvas, 157, "2t", x=83)
        write(canvas, 150, "olur ve x", x=108)
        write(canvas, 146, "2", x=152, size=7)

    assert blocks(convert(page).pages[0].markdown)[1] == "v = (x + y)/(2t) olur ve x²"


def test_words_written_on_the_line_of_an_exercise_are_no_fraction(convert):
    def page(canvas):
        paragraph(canvas, 60, FILLER)
        write(canvas, 152, "Sor:")
        line(canvas, 75, 151, 170, 151)
        write(canvas, 150, "Bana gelir misin?", x=77)
        write(canvas, 164, "Yanıtını da yaz.", x=77)

    assert "/" not in convert(page).pages[0].markdown


def test_words_under_a_syllable_like_an_operator_are_no_limit(convert):
    def page(canvas):
        paragraph(canvas, 60, FILLER)
        start, middle = (pdfmetrics.stringWidth(text, "Vera", 8) for text in ("An ", "inf"))
        write(canvas, 150, "An informative text", size=8)
        write(canvas, 160, "The", size=8, x=LEFT + start + middle / 2 - 7)
        write(canvas, 160, "reader learns", size=8, x=LEFT + 60)

    assert "An informative text" in convert(page).pages[0].markdown


def test_root(convert):
    def page(canvas):
        paragraph(canvas, 60, FILLER)
        write(canvas, 150, "Kenar c = √")
        write(canvas, 150, "a + b", x=110)
        line(canvas, 108, 140, 138, 140)
        write(canvas, 150, "olur.", x=143)

    assert blocks(convert(page).pages[0].markdown)[1] == "Kenar c = √(a + b) olur."


def test_root_below_the_line_of_a_fraction(convert):
    """The two lines are so close that they could be one."""

    def page(canvas):
        paragraph(canvas, 60, FILLER)
        canvas.setLineWidth(0.4)
        write(canvas, 150, "Eğim")
        line(canvas, 80, 147, 120, 147)
        write(canvas, 143, "2x", x=94)
        line(canvas, 87, 149.4, 120, 149.4)
        write(canvas, 158, "√", x=80)
        write(canvas, 158, "x + 4", x=87)
        write(canvas, 150, "olur.", x=125)

    assert blocks(convert(page).pages[0].markdown)[1] == "Eğim (2x)/√(x + 4) olur."


def test_underlined_and_struck_out_text_is_no_fraction(convert):
    def page(canvas):
        top = paragraph(canvas, 60, FILLER)
        write(
            canvas, top, "Bu sözcükler altı çizili ve üstü çizili yazılmıştır,", "satır da sürer."
        )
        line(canvas, LEFT + 18, top + 1.5, LEFT + 70, top + 1.5)
        line(canvas, LEFT + 80, top - 3.5, LEFT + 130, top - 3.5)

    text = "Bu sözcükler altı çizili ve üstü çizili yazılmıştır, satır da sürer."
    assert blocks(convert(page).pages[0].markdown)[1] == text


# ---------------------------------------------------------------------------------- turned pages


def test_landscape_page_drawn_sideways(convert):
    def page(canvas):
        canvas.rotate(90)
        canvas.setFont("Vera", 10)
        for row, text in enumerate(simpleSplit(FILLER, "Vera", 10, 480)):
            canvas.drawString(50, -80 - 14 * row, text)

    assert convert(page).pages[0].markdown == FILLER


# ----------------------------------------------------------------------------------------- scans


@pytest.fixture
def ocr(monkeypatch):
    """Replace text recognition by functions that get the number of their call."""

    def install(*answers):
        calls = []

        def reader(number, answer):
            def read(_):
                calls.append(number)
                return answer(calls.count(number))

            return read

        found = [reader(number, answer) for number, answer in enumerate(answers)]
        monkeypatch.setattr("notdizin.pdf.readers", lambda: found)
        return calls

    return install


def scan(canvas):
    """Draw a page that is nothing but a picture."""
    canvas.drawImage(ImageReader(Image.new("L", (60, 85), 200)), 0, 0, WIDTH, HEIGHT)


def recognized(*lines, x=0.1, top=0.2, pitch=0.025):
    """Lines of text as the recognition gives them, with the uneven heights that it gives."""
    places = [(top + row * pitch, 0.018 + 0.004 * (row % 2)) for row in range(len(lines))]
    return [
        TextBox(text, x, y, x + 0.011 * len(text), y + height)
        for text, (y, height) in zip(lines, places, strict=True)
    ]


def fails(_):
    raise OcrError("Metin tanıma hata verdi.")


def test_scanned_pages_without_text_recognition_are_named(convert, ocr):
    ocr()
    document = convert(lambda c: paragraph(c, 60, FILLER), scan, scan)
    assert [page.markdown for page in document.pages] == [FILLER, "", ""]
    assert not any(page.ocr for page in document.pages)
    [warning] = document.warnings
    assert "s. 2–3" in warning and "tesseract" in warning


def test_scanned_pages_are_read(convert, ocr):
    lines = [
        "Taranmış sayfanın ilk satırı uzun bir sözcüğün ortasında böl-",
        "ünmüş olarak biter ve paragraf burada sürer.",
        "• madde",
    ]
    ocr(lambda _: recognized(*lines))
    document = convert(lambda c: paragraph(c, 60, FILLER), scan)
    assert [page.ocr for page in document.pages] == [False, True]
    assert document.pages[0].markdown == FILLER
    assert blocks(document.pages[1].markdown) == [
        "Taranmış sayfanın ilk satırı uzun bir sözcüğün ortasında bölünmüş olarak biter ve "
        "paragraf burada sürer.",
        "- madde",
    ]
    [warning] = document.warnings
    assert "OCR" in warning and "s. 2." in warning


def test_columns_and_running_headers_of_scanned_pages(convert, ocr):
    def page(number):
        left = [f"sol sütunun {row}. satırı, sayfa {number}," for row in range(1, 9)]
        right = [f"sağ sütunun {row}. satırı, sayfa {number}," for row in range(1, 9)]
        header = recognized("Termodinamik Ders Notu", top=0.04)
        # The recognition does not know the columns. It can give their lines in any order.
        return header + recognized(*right, x=0.55) + recognized(*left, x=0.1)

    ocr(page)
    for number, page in enumerate(convert(scan, scan, scan).pages, 1):
        assert "Ders Notu" not in page.markdown
        rows = re.findall(r"(sol|sağ) sütunun (\d). satırı, sayfa (\d)", page.markdown)
        expected = [(side, str(row), str(number)) for side in ("sol", "sağ") for row in range(1, 9)]
        assert rows == expected


def picture(canvas, top, height, width=WIDTH - 2 * LEFT):
    grey = ImageReader(Image.new("L", (60, 85), 200))
    canvas.drawImage(grey, LEFT, HEIGHT - top - height, width, height)


def test_table_pasted_as_a_picture(convert, ocr):
    def page(canvas):
        write(canvas, 60, "Sulama yöntemleri", size=18)
        picture(canvas, 100, 350)

    cells = [("Yöntem", "Maliyet", "Verim"), ("Karık", "Orta", "Zayıf"), ("Damla", "Yüksek", "İyi")]
    calls = ocr(
        lambda _: [
            *recognized("Sulama yöntemleri", top=0.08),  # is in the file already
            *recognized(*(row[0] for row in cells), x=0.2, top=0.3, pitch=0.08),
            *recognized(*(row[1] for row in cells), x=0.4, top=0.3, pitch=0.08),
            *recognized(*(row[2] for row in cells), x=0.7, top=0.3, pitch=0.08),
            *recognized("Kaynak: ders kitabı", top=0.9),  # not in the picture
        ]
    )
    document = convert(page, lambda c: paragraph(c, 60, FILLER))
    assert document.pages[0].ocr and not document.pages[1].ocr and calls == [0]
    assert document.pages[0].markdown == (
        "# Sulama yöntemleri\n\n- Yöntem | Maliyet | Verim\n- Karık | Orta | Zayıf\n"
        "- Damla | Yüksek | İyi"
    )
    document = convert(page, ocr=False)
    assert document.pages[0].markdown == "Sulama yöntemleri"
    assert "resim" in document.warnings[0] and "s. 1" in document.warnings[0]


def test_text_in_a_picture_gives_no_headings(convert, ocr):
    def page(canvas):
        write(canvas, 60, "Ek 1. İzin belgesi")
        picture(canvas, 100, 350)

    text = simpleSplit(FILLER, "Vera", 10, 220)
    ocr(
        lambda _: [
            *recognized(*text, x=0.2, top=0.25),
            *recognized("GÖREV YAZISI", x=0.3, top=0.45),
            *recognized(*text, x=0.2, top=0.5),
        ]
    )
    markdown = convert(page).pages[0].markdown
    assert "GÖREV YAZISI" in markdown and "#" not in markdown


def test_pictures_behind_text_and_small_ones_are_not_read(convert, ocr):
    def scanned_with_text(canvas):
        scan(canvas)
        paragraph(canvas, 60, FILLER)

    def logo(canvas):
        picture(canvas, 400, 60, 60)
        paragraph(canvas, 60, FILLER)

    calls = ocr(lambda _: recognized("metin"))
    for page in (scanned_with_text, logo):
        document = convert(page)
        assert (document.pages[0].markdown, document.warnings) == (FILLER, [])
    assert calls == []


def test_wrapped_items_of_a_scanned_exam(convert, ocr):
    formulas = [f"F = ma = {number} N, x = vt, v = at, p = mv" for number in range(10, 19)]
    ocr(
        lambda _: [
            *recognized("- Cevaplar yalnız ayrılan", top=0.2),
            *recognized("kutulara yazılmalıdır.", top=0.227, x=0.12),
            *recognized(*formulas, top=0.5, pitch=0.018),
        ]
    )
    assert "Cevaplar yalnız ayrılan kutulara yazılmalıdır." in convert(scan).pages[0].markdown


def test_text_recognition_can_be_switched_off(convert, ocr):
    calls = ocr(lambda _: recognized("metin"))
    document = convert(scan, ocr=False)
    assert (document.pages[0].markdown, document.pages[0].ocr, calls) == ("", False, [])
    assert "s. 1" in document.warnings[0] and "kapalı" in document.warnings[0]


def test_text_recognition_that_never_works_is_given_up(convert, ocr):
    calls = ocr(fails, lambda _: recognized("metin"))
    assert [page.markdown for page in convert(scan, scan).pages] == ["metin", "metin"]
    assert calls == [0, 1, 1]
    calls = ocr(fails)
    document = convert(lambda c: paragraph(c, 60, FILLER), scan, scan)
    assert document.pages[0].markdown == FILLER
    assert "s. 2–3" in document.warnings[0] and "hata verdi" in document.warnings[0]
    assert calls == [0]


def test_one_page_that_cannot_be_recognized(convert, ocr):
    ocr(lambda call: fails(call) if call == 2 else recognized(f"sayfa {call}"))
    document = convert(scan, scan, scan)
    assert [page.markdown for page in document.pages] == ["sayfa 1", "", "sayfa 3"]
    assert ["s. 2." in document.warnings[0], "s. 1, 3." in document.warnings[1]] == [True, True]


@pytest.mark.skipif(not readers(), reason="no text recognition on this computer")
def test_real_text_recognition_reads_two_columns(tmp_path):
    source = FIXTURES / "iki-sutun.pdf"
    pages = [page.render(scale=200 / 72).to_pil() for page in PdfDocument(source)]
    path = tmp_path / "tarama.pdf"
    pages[0].save(path, save_all=True, append_images=pages[1:], resolution=200)
    scanned, original = convert_pdf(path), convert_pdf(source)
    for page, expected in zip(scanned.pages, original.pages, strict=True):
        assert page.ocr
        found, wanted = (re.findall(r"\w+", fold(p.markdown)) for p in (page, expected))
        assert SequenceMatcher(None, found, wanted, autojunk=False).ratio() > 0.9


def test_font_without_meaningful_codes_is_reported(convert, tmp_path, monkeypatch):
    without_text_recognition(monkeypatch)
    # Codes are given in order of appearance. Only /ToUnicode says what they mean.
    pdfmetrics.registerFont(TTFont("VeraIt", "VeraIt.ttf", asciiReadable=0))
    assert convert(lambda c: paragraph(c, 60, FILLER, font="VeraIt")).pages[0].markdown == FILLER
    path = tmp_path / "belge.pdf"
    path.write_bytes(path.read_bytes().replace(b"/ToUnicode", b"/XoUnicode"))
    document = convert_pdf(path)
    assert document.pages[0].markdown == ""  # rather than a page of nonsense
    assert "s. 1" in document.warnings[0]


# --------------------------------------------------------------------------------- damaged files


def test_password(convert):
    page = lambda c: paragraph(c, 60, FILLER)  # noqa: E731
    with pytest.raises(NotdizinError, match=r"gizli\.pdf.*parola"):
        convert(page, name="gizli.pdf", encrypt=StandardEncryption("parola"))
    # Files that only forbid printing or copying open without a password.
    document = convert(page, encrypt=StandardEncryption("", "sahip", canCopy=0))
    assert document.pages[0].markdown == FILLER


@pytest.mark.parametrize("damage", [lambda d: b"", lambda d: b"PDF degil", lambda d: d[:400]])
def test_damaged_file(convert, tmp_path, damage):
    convert(lambda c: paragraph(c, 60, FILLER))
    path = tmp_path / "belge.pdf"
    path.write_bytes(damage(path.read_bytes()))
    with pytest.raises(NotdizinError, match=r"belge\.pdf.*bozuk"):
        convert_pdf(path)


def test_damaged_page_does_not_lose_the_others(convert, tmp_path):
    texts = ["İlk sayfa okunur.", "Bu sayfa bozulacak.", "Son sayfa da okunur."]
    convert(*[lambda c, text=text: write(c, 60, text) for text in texts])
    path = tmp_path / "belge.pdf"
    pages = [m.start() for m in re.finditer(rb"/Type /Page\b", path.read_bytes())]
    data = bytearray(path.read_bytes())
    start = data.rindex(b" obj", 0, pages[1])
    data[start + 4 : data.index(b"endobj", start)] = b" " * (
        data.index(b"endobj", start) - start - 4
    )
    path.write_bytes(data)
    document = convert_pdf(path)
    assert [page.markdown for page in document.pages] == [texts[0], "", texts[2]]
    assert document.warnings == ["Okunamayan sayfalar atlandı: s. 2"]


def test_empty_page_keeps_its_number(convert):
    document = convert(lambda c: write(c, 60, "Bir"), lambda c: None, lambda c: write(c, 60, "Üç"))
    found = [(page.number, page.markdown) for page in document.pages]
    assert found == [(1, "Bir"), (2, ""), (3, "Üç")]
    assert document.warnings == []


# ----------------------------------------------------------------------------------------- title


@pytest.mark.parametrize(
    ("metadata", "heading", "expected"),
    [
        ("Termodinamiğe Giriş", "Termodinamiğe Giriş Dersi", "Termodinamiğe Giriş"),
        ("Microsoft Word - ders1.docx", "Termodinamik", "Termodinamik"),
        ("Geçen yılın sunusu", "Termodinamik", "Termodinamik"),  # left over from another file
        ("", "İçindekiler", "Işık Ölçümü"),
        ("untitled", "", "Işık Ölçümü"),
    ],
)
def test_title(convert, metadata, heading, expected):
    def page(canvas):
        write(canvas, 60, heading, size=18)
        paragraph(canvas, 100, FILLER)

    name = unicodedata.normalize("NFD", "Işık Ölçümü.pdf")  # as archives from a Mac have it
    assert convert(page, name=name, title=metadata).title == expected


@pytest.mark.parametrize(
    "title",
    ["Türkçe Dersi Öğretim Programı", "Sindirim Kanalının İlk Bölümü", "The Apollo Program"],
)
def test_title_with_the_words_of_an_institution(convert, title):
    def page(canvas):
        top = write(canvas, 60, title, size=18) + 10
        for section in ("Temel Kavramlar", "Genel Amaçlar"):
            top = paragraph(canvas, write(canvas, top, section, size=14) + 6, FILLER) + 4

    assert convert(page).title == title


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        (  # the title page of a thesis
            [
                ("T.C.", 12),
                ("KIYI ÜNİVERSİTESİ", 20),
                ("FEN BİLİMLERİ ENSTİTÜSÜ", 20),
                ("Kıyı Kentlerinde Isı Adası Etkisinin İncelenmesi", 14),
                ("Deniz AKSOY", 16),
                ("DOKTORA TEZİ", 16),
                ("Danışman: Prof. Dr. Ali Rıza Toprak Yıldırım", 14),
                ("İzmir, Haziran 2021", 14),
            ],
            "Kıyı Kentlerinde Isı Adası Etkisinin İncelenmesi",
        ),
        (  # the first page of an article
            [
                ("Kıyı ve Kent", 20),
                ("Cilt 4, ISSN 1300-0000", 10),
                ("Kıyı Kentlerinde Isı Adası Etkisi*", 14),
                ("The Urban Heat Island Effect in Coastal Cities", 14),
            ],
            "Kıyı Kentlerinde Isı Adası Etkisi",
        ),
    ],
)
def test_title_between_names_and_places(convert, lines, expected):
    def page(canvas):
        top = 50
        for text, size in lines:
            top = write(canvas, top, text, size=size) + 14
        paragraph(canvas, top, FILLER)

    assert convert(page, title="Aksoy ve Toprak, 2021, 4(1), 1-23").title == expected

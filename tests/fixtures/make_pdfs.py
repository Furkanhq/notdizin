"""Build the PDF files in tests/fixtures/pdf.

Run with ``uv run python tests/fixtures/make_pdfs.py [path of Chrome]``.

makale, iki-sutun and slayt are printed by Chrome, because real files have quirks that a PDF
library does not produce: one text object per glyph, rounded positions, bullets drawn as shapes.
The latex-* files imitate what TeX writes. All texts were written for this project. The only
embedded font is Bitstream Vera, which comes with ReportLab and may be redistributed.
"""

from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

import reportlab
from reportlab.pdfbase import _fontdata

OUTPUT = Path(__file__).parent / "pdf"
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
FONTS = Path(reportlab.__file__).parent / "fonts"

# ------------------------------------------------------------------------------ printed by Chrome

STYLE = f"""
@font-face {{ font-family: Vera; src: url({(FONTS / "Vera.ttf").as_uri()}); }}
@font-face {{ font-family: Vera; src: url({(FONTS / "VeraBd.ttf").as_uri()}); font-weight: bold; }}
@font-face {{ font-family: Vera; src: url({(FONTS / "VeraIt.ttf").as_uri()}); font-style: italic; }}
body {{ font: 10pt/1.45 Vera; margin: 0; hyphens: manual; }}
p {{ text-align: justify; margin: 0 0 7pt; }}
"""

ARTICLE = """<html lang="tr"><head><title>Deprem Dalgaları</title><style>
@page { size: A4; margin: 24mm 22mm;
  @top-left { content: "Yerbilimlerine Giriş"; font: 8pt Vera; }
  @top-right { content: "Güz Dönemi"; font: 8pt Vera; }
  @bottom-center { content: counter(page); font: 8pt Vera; } }
h1 { font-size: 20pt; } h2 { font-size: 14pt; } h3 { font-size: 11.5pt; }
table { border-collapse: collapse; margin: 8pt 0; }
.cizgili td, .cizgili th { border: 0.7pt solid black; padding: 3pt 6pt; }
.acik tr { border-bottom: 0.7pt solid #888; } .acik td, .acik th { padding: 3pt 14pt 3pt 0; }
.acik { border-top: 0.7pt solid #888; } th { text-align: left; }
.sayfa { break-before: page; }
</style></head><body>
<h1>Deprem Dalgaları</h1>
<p>Bir deprem sırasında açığa çıkan enerjinin bir bölümü, odaktan her yöne yayılan esnek dalgalar
biçiminde taşınır. Bu dalgaların hızları ve izledikleri yollar, geçtikleri kayaçların yoğunluğuna
ve esnekliğine bağlıdır; bu nedenle sismologlar yerkabuğunun derinliklerini görmeden
inceleyebilirler.</p>
<h2>1. Cisim Dalgaları</h2>
<p>Cisim dalgaları yerin içinde ilerler ve kayıt istasyonlarına yüzey dalgalarından önce ulaşır.
İki türü vardır:</p>
<ul><li><b>P dalgaları</b> boyuna dalgalardır; tanecikler yayılma doğrultusunda titreşir.
<ul><li>En hızlı dalgalardır ve sismograma ilk onlar kaydedilir.</li>
<li>Katılarda, sıvılarda ve gazlarda ilerleyebilirler.</li></ul></li>
<li><b>S dalgaları</b> enine dalgalardır ve sıvılardan geçemez.</li></ul>
<h3>1.1 Hızların karşılaştırılması</h3>
<p>Üst kabukta ölçülen tipik değerler aşağıdaki çizelgede verilmiştir.</p>
<table class="cizgili"><tr><th>Kayaç</th><th>P hızı (km/s)</th><th>S hızı (km/s)</th></tr>
<tr><td>Granit</td><td>5,6</td><td>3,3</td></tr><tr><td>Bazalt</td><td>6,4</td><td>3,6</td></tr>
<tr><td>Kumtaşı, suya doygun</td><td>3,9</td><td>2,1</td></tr></table>
<p>Su, S dalgalarını iletmediğinden gözeneklerdeki H<sub>2</sub>O miktarı iki hızın oranını
değiştirir. Kırıntılı kayaçlarda bu etki belirgindir.</p>
<h2 class="sayfa">2. Yüzey Dalgaları</h2>
<p>Yüzey dalgaları yalnızca yerin yüzeyine yakın bölümde yayılır. Genlikleri büyük, periyotları
uzundur; yapılardaki hasarın önemli bir bölümünden bu dalgalar sorumludur. Love dalgaları zemini
yatay düzlemde sağa sola sallar, Rayleigh dalgaları ise su yüzeyindeki dalgalar gibi yuvarlanarak
ilerler.</p>
<h3>2.1 Odak uzaklığının bulunması</h3>
<ol><li>Sismogramda P ve S dalgalarının varış zamanları işaretlenir.</li>
<li>İki varış arasındaki süre ölçülür.</li>
<li>Süre, bölge için hazırlanmış zaman-uzaklık eğrisinde yerine konur ve istasyonun odağa uzaklığı
okunur.</li></ol>
<p>Üç istasyonun uzaklık çemberleri tek bir noktada kesişir. Bu nokta, depremin dış merkezidir.</p>
<h2 class="sayfa">3. Büyüklük ve Şiddet</h2>
<p>Büyüklük, odakta açığa çıkan enerjinin ölçüsüdür ve her deprem için tektir. Şiddet ise depremin
belirli bir yerdeki etkisini anlatır; uzaklığa ve zemine göre değişir.</p>
<table class="acik"><tr><th>Özellik</th><th>Büyüklük</th><th>Şiddet</th></tr>
<tr><td>Neyi ölçer?</td><td>enerjiyi</td><td>etkiyi</td></tr>
<tr><td>Ölçek</td><td>moment</td><td>Mercalli</td></tr>
<tr><td>Yere göre değişir mi?</td><td>hayır</td><td>evet</td></tr></table>
<p>Büyüklükteki bir birimlik artış, yer hareketinin genliğinde 10 kat, enerjide ise yaklaşık
32 kat artış demektir.</p>
</body></html>"""

TWO_COLUMNS = """<html lang="tr"><head><title>Adsız belge</title><style>
@page { size: A5; margin: 17mm 13mm;
  @bottom-left { content: "Kent Tarihi Notları"; font: 8pt Vera; }
  @bottom-right { content: "Sayfa " counter(page) " / " counter(pages); font: 8pt Vera; } }
body { font-size: 8.5pt; } h1 { font-size: 16pt; text-align: center; margin: 0 0 4pt; }
.yazar { text-align: center; } .ozet { font-style: italic; margin: 0 12mm 12pt; }
.metin { columns: 2; column-gap: 8mm; column-fill: auto; }
h2 { font-size: 11pt; margin: 8pt 0 4pt; }
</style></head><body>
<h1>Liman Kentlerinde Su Yönetimi</h1>
<p class="yazar">Bahar dönemi ders notu</p>
<p class="ozet">Bu notta, liman kentlerinin içme suyunu nasıl sağladığı ve dağıttığı üç başlık
altında özetlenir.</p>
<div class="metin">
<h2>Kaynaklar</h2>
<p>Kıyıya kurulan kentlerin çoğunda yeraltı suyu tuzludur. Kuyular açıldıkça deniz suyu kıyı
akiferine sokulur ve birkaç mevsim sonra kuyudan çekilen su içilemez duruma gelir. Bu yüzden
kentler suyu ya uzaktaki pınarlardan getirmiş ya da yağmuru sarnıçlarda biriktirmiştir. İki
yöntem çoğu zaman birlikte kullanılmış, kuşatma ve kuraklık günlerinde sarnıçlar yedek görevi
görmüştür.</p>
<p>Pınardan gelen su kanalda serbestçe akar. Kanalın eğimi bütün yol boyunca küçük ve düzenli
tutulmalıdır; eğim artarsa su duvarları aşındırır, azalırsa tortu birikir. Vadiler kemerlerle
geçilir, tepeler tünellerle delinir.</p>
<h2>Dağıtım</h2>
<p>Kente ulaşan su önce bir dağıtım havuzunda toplanır. Havuzun değişik yükseklikteki çıkışları
öncelik sırasını belirler: su azaldığında önce özel konutların, ardından hamamların, en son sokak
çeşmelerinin suyu kesilir. Böylece kimsenin karar vermesine gerek kalmadan ortak kullanım
korunur.</p>
<ul><li>Sokak çeşmeleri en alttaki çıkıştan beslenir.</li>
<li>Hamamlar ortadaki çıkışa bağlıdır.</li>
<li>Konut bağlantıları en üstte yer alır ve ücrete bağlıdır.</li></ul>
<p>Borular kurşundan ya da pişmiş topraktan yapılırdı. Toprak boru ucuzdu ve kolay onarılıyordu,
ancak basınca dayanamadığı için yalnızca eğimin az olduğu yerlerde kullanılıyordu.</p>
<h2>Atık Su</h2>
<p>Dağıtılan her kova su sonunda kentten uzaklaştırılmalıdır. Liman kentlerinde bu iş denize doğru
eğimli kanallarla yapılır. Ancak kanal ağzı rıhtımın içine açılırsa liman kısa sürede çamurla dolar;
bu nedenle geç dönemde kanallar rıhtımın dışına uzatılmış ve ağızlarına çökeltme havuzları
eklenmiştir.</p>
<p>Havuzlardan çıkan çamurun düzenli olarak temizlenmesi, kanalların kendisi kadar önemliydi. Bakım
kayıtları, işin yılda iki kez ve çoğunlukla gece yapıldığını gösterir.</p>
</div></body></html>"""

SLIDES = """<html lang="tr"><head><title>PowerPoint Sunusu</title><style>
@page { size: 960px 540px; margin: 0; }
section { position: relative; box-sizing: border-box; width: 960px; height: 540px;
  padding: 40px 60px; break-after: page; }
h1 { font-size: 34px; margin: 0 0 22px; } li { font-size: 21px; margin: 9px 0; }
li li { font-size: 18px; } p { font-size: 21px; text-align: left; }
footer { position: absolute; left: 60px; right: 60px; bottom: 18px; font-size: 12px; }
footer b { float: right; font-weight: normal; }
</style></head><body>
<section><h1>Hücre Bölünmesi</h1><p>Genel Biyoloji, 5. hafta</p>
<footer>Genel Biyoloji<b>1</b></footer></section>
<section><h1>Mitozun evreleri</h1><ul><li>Profaz: kromozomlar kısalıp kalınlaşır</li>
<li>Metafaz: kromozomlar ortada dizilir<ul><li>Sayım için en uygun evredir</li></ul></li>
<li>Anafaz: kardeş kromatitler ayrılır</li><li>Telofaz: iki çekirdek oluşur</li></ul>
<footer>Genel Biyoloji<b>2</b></footer></section>
<section><h1>Mayoz neden gereklidir?</h1><ul><li>Kromozom sayısı yarıya iner</li>
<li>Krossing over çeşitlilik sağlar, çünkü homolog kromozomlar arasında parça değişimi
olur</li></ul><footer>Genel Biyoloji<b>3</b></footer></section>
<section><h1>Özet</h1><p>Mitoz aynı, mayoz farklı hücreler üretir.</p>
<footer>Genel Biyoloji<b>4</b></footer></section>
</body></html>"""


def hyphenate(html: str) -> str:
    """Add soft hyphens between the syllables of all longer words in paragraphs."""

    def syllables(word: re.Match[str]) -> str:
        return re.sub(r"(?<=\w\w)(?=[^\Waeıioöuü\d_][aeıioöuü]\w)", "&shy;", word[0])

    def paragraph(match: re.Match[str]) -> str:
        return re.sub(r"(?<![<\w/])\w{6,}", syllables, match[0])

    return re.sub(r"<p>.*?</p>", paragraph, html, flags=re.S)


def print_html(chrome: str, name: str, html: str) -> None:
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder, "source.html")
        source.write_text(html.replace("<style>", f"<meta charset='utf-8'><style>{STYLE}", 1))
        options = ["--headless", "--disable-gpu", "--no-pdf-header-footer"]
        options += [f"--user-data-dir={folder}/profile", f"--print-to-pdf={OUTPUT / name}"]
        subprocess.run([chrome, *options, source.as_uri()], check=True, capture_output=True)


# ----------------------------------------------------------------------------------- TeX imitations

Font = Callable[[Callable[[bytes], int]], bytes]  # gets a function that adds an object to the file


def write_pdf(name: str, content: str, fonts: dict[str, Font]) -> None:
    """Write a PDF with one page. Octal escapes in the content are codes of the fonts."""
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"",
    ]

    def add(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    numbers = {font: add(make(add)) for font, make in fonts.items()}
    resources = " ".join(f"/{font} {number} 0 R" for font, number in numbers.items())
    number = add(stream(content))
    objects[2] = (
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 420 300] "
        f"/Contents {number} 0 R /Resources << /Font << {resources} >> >> >>"
    ).encode()
    file, offsets = b"%PDF-1.4\n", []
    for number, body in enumerate(objects, 1):
        offsets.append(len(file))
        file += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    table = "".join(f"{offset:010} 00000 n \n" for offset in offsets)
    trailer = (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{len(file)}\n%%EOF\n"
    )
    file += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n{table}{trailer}".encode()
    (OUTPUT / name).write_bytes(file)


def stream(content: str) -> bytes:
    return f"<< /Length {len(content)} >>\nstream\n{content}\nendstream".encode("ascii")


TIMES = _fontdata.widthsByFontGlyph["Times-Roman"]
WIN_ANSI = _fontdata.encodings["WinAnsiEncoding"]
OT1_NAMES = {0x0C: "fi", 0x10: "dotlessi", 0x15: "breve", 0x18: "cedilla", 0x5F: "dotaccent"}
OT1_NAMES[0x7F] = "dieresis"
OT1_CODES = {"ı": 0x10, "ﬁ": 0x0C}
OT1_ACCENTS = {"ş": (0x18, "s"), "Ş": (0x18, "S"), "ç": (0x18, "c"), "Ç": (0x18, "C")}
OT1_ACCENTS.update({"ğ": (0x15, "g"), "Ğ": (0x15, "G"), "İ": (0x5F, "I")})
OT1_ACCENTS.update({"ö": (0x7F, "o"), "Ö": (0x7F, "O"), "ü": (0x7F, "u"), "Ü": (0x7F, "U")})


def show(font: str, size: float, x: float, y: float, codes: list[int]) -> str:
    text = "".join(f"\\{code:03o}" for code in codes)
    return f"BT /{font} {size} Tf {x:.3f} {y:.3f} Td ({text}) Tj ET\n"


def times_width(code: int) -> float:
    return TIMES.get(OT1_NAMES.get(code) or WIN_ANSI[code], 500) / 1000


def ot1_font(add: Callable[[bytes], int]) -> bytes:
    """Times with the accents of TeX's OT1 encoding: it has no ş or ğ, but ¸ and ˘."""
    names = " ".join(f"{code} /{name}" for code, name in OT1_NAMES.items())
    return (
        "<< /Type /Font /Subtype /Type1 /BaseFont /Times-Roman "
        f"/Encoding << /BaseEncoding /WinAnsiEncoding /Differences [{names}] >> >>"
    ).encode()


def ot1_line(y: float, text: str, size: float = 11) -> str:
    """Accents are drawn first and the letter over them, as TeX does. Spaces are only gaps."""
    content, x = "", 40.0
    for char in text:
        if char == " ":
            x += 0.28 * size
            continue
        accent, letter = OT1_ACCENTS.get(char, (None, char))
        code = OT1_CODES.get(letter, ord(letter))
        width = times_width(code) * size
        if accent:
            raised = 0.2 * size if letter.isupper() and accent != 0x18 else 0
            left = x + (width - times_width(accent) * size) / 2
            content += show("F", size, left, y + raised, [accent])
        content += show("F", size, x, y, [code])
        x += width
    return content


def write_ot1() -> None:
    lines = [
        "Başlangıç koşulları değişince çözüm de değişir. Şekil ve Çizelge",
        "İncelenirken ölçeğe dikkat edilmelidir; ağırlık, uzunluğun küpüyle",
        "büyür. YAĞMUR, GÜNEŞ ve ÖĞRENCİ gibi büyük harﬂi sözcükler de",
        "doğru okunmalıdır.",
    ]
    lines = [line.replace("ﬂ", "fl") for line in lines]
    content = "".join(ot1_line(250 - 14 * row, line) for row, line in enumerate(lines))
    write_pdf("latex-ot1.pdf", content, {"F": ot1_font})


T1_CODES = {"ğ": 0xA7, "ş": 0xB3, "ı": 0x19, "İ": 0x9D, "Ş": 0x93, "ﬁ": 0x1C}


def bitmap_font(codes: dict[int, tuple[float, float]], unit: float) -> Font:
    """A Type 3 font like TeX's bitmap fonts: glyphs have no names, only codes."""

    def make(add: Callable[[bytes], int]) -> bytes:
        procedures, widths = "", []
        for code in range(256):
            width, height = (round(value / unit, 1) for value in codes.get(code, (0, 0)))
            widths.append(str(width))
            if width:
                box = f"0 0 {width - 2:.1f} {height} "
                procedures += f"/a{code} {add(stream(f'{width} 0 {box}d1 {box}re f'))} 0 R "
        names = " ".join(f"{code} /a{code}" for code in codes)
        return (
            f"<< /Type /Font /Subtype /Type3 /FontMatrix [{unit} 0 0 {unit} 0 0] "
            f"/FontBBox [0 0 {1 / unit:.0f} {1 / unit:.0f}] /CharProcs << {procedures}>> "
            f"/Encoding << /Type /Encoding /Differences [{names}] >> "
            f"/FirstChar 0 /LastChar 255 /Widths [{' '.join(widths)}] /Resources << >> >>"
        ).encode()

    return make


def write_bitmap() -> None:
    """Text in a bitmap font in T1 encoding, set at a nominal size of 1 as dvips does."""
    lines = [
        "Olasılık dağılımı, bir değişkenin alabileceği değerlerin ne",
        "sıklıkta görüldüğünü tanımlar. İki değişkenin bağımsız olması",
        "ﬁkri, ortak dağılımın çarpım biçiminde yazılmasıdır. Şimdi",
        "bunu örneklerle görelim.",
    ]
    size, codes, content = 10.0, {}, ""
    for row, line in enumerate(lines):
        x = 40.0
        for char in line:
            if char == " ":
                x += 0.3 * size
                continue
            code = T1_CODES.get(char, ord(char))
            tall = char.isupper() or char in "bdfhkltğiöüﬁ"
            codes[code] = (0.5 * size, (0.7 if tall else 0.45) * size)
            content += show("F", 1, x, 250 - 12 * row, [code])
            x += 0.5 * size
    write_pdf("latex-bitmap.pdf", content, {"F": bitmap_font(codes, 0.12)})


def named_font(name: str, width: int) -> Font:
    """A symbol font that arrives with the letters its codes have in ASCII."""
    widths = " ".join([str(width)] * 95)
    body = f"<< /Type /Font /Subtype /Type1 /BaseFont /{name} /Encoding /WinAnsiEncoding "
    return lambda add: f"{body}/FirstChar 32 /LastChar 126 /Widths [{widths}] >>".encode()


def large_symbols(add: Callable[[bytes], int]) -> bytes:
    """TeX's CMEX10: the glyphs have names that no list knows, and hang from the baseline."""
    glyphs = {0x58: ("summationdisplay", 1444, 1400), 0x5A: ("integraldisplay", 556, 2222)}
    procedures = ""
    for name, width, depth in glyphs.values():
        box = f"56 {-depth} {width - 100} {depth}"
        content = f"{width} 0 56 {-depth} {width} 0 d1 {box} re f"
        procedures += f"/{name} {add(stream(content))} 0 R "
    names = " ".join(f"{code} /{name}" for code, (name, _, _) in glyphs.items())
    widths = " ".join(str(glyphs.get(code, (0, 0))[1]) for code in range(0x58, 0x5B))
    return (
        "<< /Type /Font /Subtype /Type3 /BaseFont /ABCDEF+CMEX10 /Name /CMEX10 "
        "/FontBBox [0 -3000 1500 100] /FontMatrix [0.001 0 0 0.001 0 0] "
        f"/CharProcs << {procedures}>> /Encoding << /Type /Encoding /Differences [{names}] >> "
        f"/FirstChar 88 /LastChar 90 /Widths [{widths}] /Resources << >> >>"
    ).encode()


def write_formulas() -> None:
    def text(font: str, size: float, x: float, y: float, chars: str) -> str:
        return show(font, size, x, y, [ord(char) for char in chars])

    content = [
        text("R", 10, 50, 260, "Ölçüm n kez yinelenirse ortalama:"),
        # m = 1/n ∑ x, with limits over and under the symbol
        *(text("I", 10, 150, 220, "m"), text("R", 10, 162, 220, "=")),
        *(
            text("R", 10, 173, 226.8, "1"),
            "172 222.3 8 0.4 re f\n",
            text("I", 10, 173.5, 213.1, "n"),
        ),
        *(text("X", 10, 183, 229.5, "X"), text("I", 7, 188, 231.5, "n")),
        *(text("I", 7, 185, 208, "i"), text("R", 7, 187.5, 208, "=1")),
        *(text("M", 10, 199, 220, "x"), text("I", 7, 204, 218.5, "i")),
        # ∫ f(x)dx from a to b
        *(text("X", 10, 240, 233.5, "Z"), text("I", 7, 250, 230.5, "b")),
        *(text("I", 7, 246, 210.5, "a"), text("I", 10, 257, 220, "f(x)dx")),
        # letters and symbols of fonts whose codes mean something else in ASCII
        *(text("R", 10, 50, 180, "Her"), text("M", 10, 70, 180, "x")),
        *(text("S", 10, 78, 180, "2"), text("I", 10, 87, 180, "A"), text("R", 10, 96, 180, "için")),
        *(text("M", 10, 115, 180, "f"), text("S", 10, 124, 180, "!"), text("R", 10, 134, 180, "0")),
        text("R", 10, 142, 180, "olur."),
    ]
    roman = b"<< /Type /Font /Subtype /Type1 /BaseFont /Times-%s /Encoding /WinAnsiEncoding >>"
    fonts = {
        "R": lambda add: roman % b"Roman",
        "I": lambda add: roman % b"Italic",
        "S": named_font("CMSY10", 667),
        "M": named_font("CMMI10", 500),
        "X": large_symbols,
    }
    write_pdf("latex-formul.pdf", "".join(content), fonts)


def write_unicode() -> None:
    """Letters that a PDF stores in other ways than plain text has them: an o and a combining
    diaeresis as on macOS, a ligature, Arabic from left to right as in Chrome's files, and the
    italic x of formulas, which takes two UTF-16 units."""
    chars = {0x80: "\u0308", 0x81: "\u0327", 0x82: "\ufb01", 0x83: "م", 0x84: "س", 0x86: "ب"}
    chars[0x87] = "\U0001d465"
    utf16 = {code: char.encode("utf-16-be").hex() for code, char in chars.items()}
    mapping = "\n".join(f"<{code:02x}> <{units}>" for code, units in utf16.items())
    cmap = (
        "/CIDInit /ProcSet findresource begin 12 dict begin begincmap /CMapName /X def "
        "/CMapType 2 def 1 begincodespacerange <00> <ff> endcodespacerange "
        f"{len(chars)} beginbfchar\n{mapping}\nendbfchar endcmap end end"
    )

    def font(add: Callable[[bytes], int]) -> bytes:
        widths = " ".join(["500"] * 96 + ["0", "0"] + ["500"] * 6)
        return (
            "<< /Type /Font /Subtype /Type1 /BaseFont /Times-Roman /Encoding /WinAnsiEncoding "
            f"/FirstChar 32 /LastChar 135 /Widths [{widths}] /ToUnicode {add(stream(cmap))} 0 R >>"
        ).encode()

    words = ["Ko\x80s\x81e", "\x82kir", "(\x83\x84\x86)", "besmele", "\x87"]
    content = show("F", 10, 40, 250, [ord(char) for char in " ".join(words)])
    write_pdf("unicode.pdf", content, {"F": font})


def main() -> None:
    OUTPUT.mkdir(exist_ok=True)
    chrome = sys.argv[1] if len(sys.argv) > 1 else CHROME
    print_html(chrome, "makale.pdf", hyphenate(ARTICLE))
    print_html(chrome, "iki-sutun.pdf", hyphenate(TWO_COLUMNS))
    print_html(chrome, "slayt.pdf", SLIDES)
    write_ot1()
    write_bitmap()
    write_formulas()
    write_unicode()


if __name__ == "__main__":
    main()

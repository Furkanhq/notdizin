"""Build the four sample PDFs in examples/notlar.

Run with ``uv run python examples/make_pdfs.py``. The output is byte-for-byte reproducible.

The texts are original and written for this project. The font is Bitstream Vera: it ships with
ReportLab, covers Turkish, and its licence allows embedding and redistribution.

Source markup, blocks are separated by blank lines:
``#``/``##`` headings, ``-`` bullets, ``1.`` steps, ``=`` formula, ``|`` table row (cells split at
`` | ``), ``---`` page break, ``[[name]]`` figure, anything else is a paragraph. Inline: ReportLab
tags such as <b> and <super>, and ``∫[a;b]`` for an integral with limits.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path

from reportlab import rl_config
from reportlab.graphics.shapes import Circle, Drawing, Line, Polygon, Rect, String
from reportlab.lib.colors import HexColor, white
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import (
    BaseDocTemplate,
    Flowable,
    Frame,
    FrameBreak,
    NextPageTemplate,
    PageBreak,
    PageTemplate,
    Paragraph,
    Spacer,
    Table,
)

OUTPUT = Path(__file__).parent / "notlar"
GREY = HexColor("#5f6672")
LINE = HexColor("#9aa1ad")
SLIDE = (960, 540)  # 16:9, the default slide size of office suites

Styles = dict[str, ParagraphStyle]
Decorator = Callable[[Canvas, int], None]


# --- rendering -------------------------------------------------------------------------------


def register_fonts() -> None:
    files = {"Vera": "Vera", "Vera-Bold": "VeraBd", "Vera-Italic": "VeraIt", "Vera-BI": "VeraBI"}
    for name, file in files.items():
        pdfmetrics.registerFont(TTFont(name, f"{file}.ttf"))
    pdfmetrics.registerFontFamily("Vera", "Vera", "Vera-Bold", "Vera-Italic", "Vera-BI")


def make_styles(size: float, accent: str, *, h1: float, h2: float, align: int = TA_LEFT) -> Styles:
    """Paragraph styles of one document, derived from its body size and accent colour."""
    body = ParagraphStyle(
        "body",
        fontName="Vera",
        fontSize=size,
        leading=size * 1.5,
        spaceAfter=size * 0.7,
        alignment=align,
        splitLongWords=0,
        bulletFontName="Vera",
        bulletFontSize=size,
    )
    heading = ParagraphStyle(
        "heading", body, fontName="Vera-Bold", textColor=HexColor(accent), alignment=TA_LEFT
    )
    return {
        "body": body,
        "item": ParagraphStyle("item", body, leftIndent=size * 1.9, spaceAfter=size * 0.35),
        "formula": ParagraphStyle("formula", body, alignment=TA_CENTER, spaceBefore=size * 0.3),
        "cell": ParagraphStyle(
            "cell", body, fontSize=size * 0.92, leading=size * 1.3, spaceAfter=0, alignment=TA_LEFT
        ),
        "#": ParagraphStyle(
            "h1", heading, fontSize=h1, leading=h1 * 1.3, spaceBefore=h1 * 0.8, keepWithNext=1
        ),
        "##": ParagraphStyle(
            "h2", heading, fontSize=h2, leading=h2 * 1.35, spaceBefore=h2 * 0.5, keepWithNext=1
        ),
        "title": ParagraphStyle(
            "title", heading, fontSize=h1 * 1.45, leading=h1 * 1.9, spaceAfter=h1 * 0.4
        ),
    }


def inline(text: str) -> str:
    """Join wrapped source lines and expand the integral shorthand."""
    return re.sub(r"∫\[(.+?);(.+?)\]", r"∫<sub>\1</sub><super>\2</super>", " ".join(text.split()))


def soft_hyphens(text: str) -> str:
    """Let words break between Turkish syllables, as word processors do in narrow columns.

    A syllable starts at the consonant directly before a vowel, so a break is allowed there. Keep
    bold at the start of such paragraphs: further on, ReportLab loses the space in front of it.
    """
    consonant, vowel = "[bcçdfgğhjklmnprsştvyz]", "[aeıioöuü]"
    syllable = re.compile(rf"(?<=\w\w)(?={consonant}{vowel})")
    return re.sub(
        r"<[^>]+>|[^\W\d_]+",
        lambda m: m[0] if m[0].startswith("<") else syllable.sub("\u00ad", m[0]),
        text,
    )


def make_table(block: str, styles: Styles, width: float) -> Table:
    """Ruled table with a header row; columns are as wide as needed, shrunk to fit ``width``."""
    rows = [line.strip().strip("|").split(" | ") for line in block.splitlines()]
    cell = styles["cell"]
    plain = [[re.sub(r"<[^>]+>", "", text.strip()) for text in row] for row in rows]
    widths = [
        max(pdfmetrics.stringWidth(text, "Vera-Bold", cell.fontSize) for text in column) + 14
        for column in zip(*plain, strict=True)
    ]
    shrink = min(1, width / sum(widths))
    content = [
        [Paragraph(inline(f"<b>{t}</b>" if i == 0 else t), cell) for t in row]
        for i, row in enumerate(rows)
    ]
    table = Table(
        content,
        colWidths=[w * shrink for w in widths],
        spaceBefore=cell.fontSize * 0.5,
        spaceAfter=cell.fontSize * 1.2,
    )
    table.setStyle(
        [
            ("GRID", (0, 0), (-1, -1), 0.6, LINE),
            ("BACKGROUND", (0, 0), (-1, 0), HexColor("#e9edf3")),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ("NOSPLIT", (0, 0), (-1, -1)),
        ]
    )
    return table


def render(
    source: str,
    styles: Styles,
    width: float,
    figures: dict[str, Flowable] | None = None,
    transform: Callable[[str], str] = str,
) -> list[Flowable]:
    """Turn marked-up source text into flowables. ``transform`` is applied to running text."""
    flow: list[Flowable] = []
    for block in re.split(r"\n\s*\n", source.strip()):
        if block == "---":
            flow.append(PageBreak())
        elif block.startswith("[["):
            flow.append((figures or {})[block.strip("[]")])
        elif block.startswith("#"):
            marks, text = block.split(" ", 1)
            flow.append(Paragraph(inline(text), styles[marks]))
        elif block.startswith("= "):
            flow.append(Paragraph(inline(block[2:]), styles["formula"]))
        elif block.startswith("|"):
            flow.append(make_table(block, styles, width))
        elif re.match(r"(-|\d+\.) ", block):
            for mark, text in re.findall(r"^(-|\d+\.) (.+(?:\n  .+)*)", block, re.MULTILINE):
                bullet = "•" if mark == "-" else mark
                flow.append(Paragraph(transform(inline(text)), styles["item"], bulletText=bullet))
            flow.append(Spacer(1, styles["item"].spaceAfter))
        else:
            flow.append(Paragraph(transform(inline(block)), styles["body"]))
    return flow


def build(
    name: str,
    story: list[Flowable],
    templates: list[tuple[list[Frame], Decorator]],
    *,
    pagesize: tuple[float, float] = A4,
    pages: int,
    title: str,
) -> None:
    """Write one PDF. ``pages`` is asserted because footers and the search benchmark rely on it."""
    path = OUTPUT / name
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = BaseDocTemplate(str(path), pagesize=pagesize, title=title, author="Ders notları")
    for i, (frames, decorate) in enumerate(templates):
        doc.addPageTemplates(
            PageTemplate(str(i), frames, onPage=lambda c, d, draw=decorate: draw(c, d.page))
        )
    doc.build(story)
    if doc.page != pages:
        raise SystemExit(f"{name}: {doc.page} sayfa oldu, {pages} bekleniyordu")
    print(f"{name}: {doc.page} sayfa, {path.stat().st_size / 1024:.0f} KB")


def label(
    canvas: Canvas, x: float, y: float, text: str, size: float = 8.5, align: str = "left"
) -> None:
    canvas.setFont("Vera", size)
    draw = {"left": "drawString", "center": "drawCentredString", "right": "drawRightString"}
    getattr(canvas, draw[align])(x, y, text)


# --- 1. Analiz: plain single-column handout --------------------------------------------------

INTEGRAL = """
MAT 102, 1.–4. hafta. Türev notunun devamı: orada eğrinin eğimini bulmuştuk, burada eğrinin altında
biriken alanı buluyoruz.

# 1. Riemann toplamı

Eğri altındaki alanı bulmak için [a, b] aralığını n eşit parçaya böler, her parçanın üstüne bir
dikdörtgen koyarız. Parça genişliği ∆x = (b − a) / n olur. Dikdörtgenin yüksekliği, parçanın
içinden seçilen bir noktadaki fonksiyon değeridir. Alanların toplamına Riemann toplamı denir:

= S<sub>n</sub> = f(x<sub>1</sub>) ∆x + f(x<sub>2</sub>) ∆x + … + f(x<sub>n</sub>) ∆x

Yükseklik parçanın sol ucundan, sağ ucundan ya da ortasından alınabilir. Artan bir fonksiyonda sağ
uçlar alanı olduğundan büyük, sol uçlar küçük gösterir. Orta nokta çoğu zaman ikisinden de iyidir.

<b>Örnek:</b> f(x) = x² fonksiyonunun [0, 1] aralığındaki alanı. Sağ uçlarla toplam (n + 1)(2n + 1)
/ (6n²) çıkıyor. Parça sayısı arttıkça değer 1/3’e yaklaşıyor:

| Parça sayısı | Riemann toplamı
| 4 | 0,4688
| 10 | 0,3850
| 100 | 0,3384
| 1000 | 0,3338

# 2. Belirli integralin tanımı

n sonsuza giderken Riemann toplamlarının limiti varsa ve limit, seçilen noktalara bağlı değilse f
fonksiyonu [a, b] üzerinde integrallenebilir denir. Bu limit f’nin a’dan b’ye belirli integralidir.
Kapalı aralıkta sürekli olan her fonksiyon integrallenebilir, sonlu sayıda sıçrama da sorun
çıkarmaz.

- <b>Doğrusallık:</b> toplamın integrali integrallerin toplamıdır, sabit çarpan dışarı alınır.
- <b>Aralık ekleme:</b> a’dan b’ye ve b’den c’ye integrallerin toplamı, a’dan c’ye integraldir.
- <b>Sınır değiştirme:</b> sınırların yeri değişirse sonuç eksi ile çarpılır.
- x ekseninin altında kalan alan negatif sayılır. Geometrik alan isteniyorsa mutlak değer alınmalı!

---

# 3. Analizin temel teoremi

Fundamental theorem of calculus. Türev ile integralin birbirinin tersi olduğunu söyler, iki parçası
var.

## 3.1 Birinci kısım

f sürekli olsun ve F(x) = ∫[a;x] f(t) dt tanımlansın. O zaman F türevlenebilirdir ve F'(x) = f(x)
olur. Yani alanın büyüme hızı, eğrinin o noktadaki yüksekliğidir.

Üst sınır x yerine bir fonksiyon ise zincir kuralı da gerekir. Örnek: G(x) = ∫[0;x²] cos t dt ise
G'(x) = 2x cos(x²).

## 3.2 İkinci kısım (Newton-Leibniz formülü)

F, f’nin herhangi bir ilkel fonksiyonu ise:

= ∫[a;b] f(x) dx = F(b) − F(a)

Böylece limit hesabına gerek kalmaz, ilkel fonksiyonu bulup uçlardaki değerlerini çıkarmak yeter.

1. ∫[0;2] (3x² + 2x) dx = (8 + 4) − 0 = 12
2. ∫[0;π] sin x dx = −cos π + cos 0 = 2
3. ∫[1;e] (1/x) dx = ln e − ln 1 = 1

## 3.3 İlkel fonksiyon tablosu

| f(x) | İlkel fonksiyon
| x<super>n</super> (n ≠ −1) | x<super>n+1</super> / (n + 1) + C
| 1/x | ln |x| + C
| e<super>x</super> | e<super>x</super> + C
| cos x | sin x + C
| sin x | −cos x + C
| 1 / (1 + x²) | arctan x + C

Belirsiz integralde + C yazmayı unutma, hoca unutulan her C için puan kırıyor. Belirli integralde
C’ler birbirini götürdüğü için yazılmaz.

---

# 4. İntegral alma yöntemleri

## 4.1 Değişken değiştirme

Zincir kuralının tersidir (substitution). İçeride bir fonksiyon, dışarıda da onun türevi çarpan
olarak görünüyorsa u = g(x) ve du = g'(x) dx yazılır.

<b>Örnek:</b> ∫ 2x √(x² + 1) dx için u = x² + 1 ve du = 2x dx seçilir. Geriye ∫ √u du kalır, sonuç
(2/3)(x² + 1)<super>3/2</super> + C olur.

Belirli integralde <b>sınırlar da değiştirilir</b>. x 0’dan 1’e giderken u = x² + 1 ifadesi 1’den
2’ye gider: ∫[0;1] 2x (x² + 1)³ dx = ∫[1;2] u³ du = (16 − 1) / 4 = 3,75.

## 4.2 Kısmi integrasyon

Çarpım kuralının tersidir (integration by parts):

= ∫ u dv = u v − ∫ v du

Hangisine u diyeceğime LAPTÜ sırasıyla karar veriyorum, listede önce gelen u olur:

1. Logaritma
2. Ark fonksiyonları (ters trigonometrik)
3. Polinom
4. Trigonometrik
5. Üstel

<b>Örnek:</b> ∫ x e<super>x</super> dx için u = x ve dv = e<super>x</super> dx alınır, sonuç x
e<super>x</super> − e<super>x</super> + C. Aynı yolla ∫ ln x dx = x ln x − x + C bulunur, burada dv
yalnızca dx’tir.

Çarpım e<super>x</super> sin x gibi bir şeyse yöntem iki kez uygulanır. Baştaki integral geri gelir
ve denklem gibi çözülür.

## 4.3 Basit kesirlere ayırma

Payda çarpanlarına ayrılıyorsa kesir daha basit kesirlerin toplamı olarak yazılır (partial
fractions). Payın derecesi paydanınkinden küçük değilse önce polinom bölmesi yapılır.

<b>Örnek:</b> 1 / (x² − 1) = (1/2) [1 / (x − 1) − 1 / (x + 1)] olduğu için integral (1/2) ln |(x −
1) / (x + 1)| + C çıkar.

---

# 5. Alan ve hacim hesabı

## 5.1 İki eğri arasındaki alan

Üstteki fonksiyondan alttaki çıkarılır, farkın integrali alınır.

1. Eğrileri eşitleyip kesişim noktalarını bul, sınırlar bunlardır.
2. Arada bir x değeri deneyip hangisinin üstte olduğunu belirle.
3. Üst eksi altın integralini hesapla.
4. Eğriler arada yer değiştiriyorsa aralığı böl, her parçayı ayrı hesapla.

[[alan]]

<b>Örnek:</b> y = x ile y = x² eğrileri x = 0 ve x = 1 noktalarında kesişir, arada y = x üsttedir.
Alan ∫[0;1] (x − x²) dx = 1/2 − 1/3 = 1/6 olur.

## 5.2 Dönel cisimlerin hacmi

Bir bölge x ekseni etrafında döndürülünce oluşan cisim ince disklerin toplamı gibi düşünülür (disk
yöntemi). Her diskin yarıçapı f(x) olduğundan:

= V = π ∫[a;b] f(x)² dx

<b>Örnek:</b> y = √x eğrisi 0 ile 4 arasında döndürülürse V = π ∫[0;4] x dx = 8π. Cismin ortası
boşsa dış yarıçapın karesinden iç yarıçapın karesi çıkarılır (halka yöntemi). Farkın karesi değil,
karelerin farkı!

## 5.3 Fonksiyonun ortalama değeri

İntegral aralığın uzunluğuna bölünür. Örneğin sin x fonksiyonunun [0, π] aralığındaki ortalama
değeri 2/π, yani yaklaşık 0,637.

---

# 6. Genelleştirilmiş integral

Sınırlardan biri sonsuzsa ya da fonksiyon aralıkta sınırsız büyüyorsa integral limitle tanımlanır
(improper integral). Limit sonluysa integral yakınsak, değilse ıraksaktır.

- ∫[1;∞] (1/x²) dx = 1, yakınsak
- ∫[1;∞] (1/x) dx = ∞, ıraksak
- Genel kural: 1 / x<super>p</super> fonksiyonunun 1’den sonsuza integrali yalnızca p > 1 ise
  yakınsar.

İki grafik de sıfıra iniyor ama ikincisi yeterince hızlı inmiyor. Fonksiyonun sıfıra gitmesi
yakınsaklık için tek başına yetmez.

# 7. Sayısal integral

Bazı fonksiyonların ilkeli bildiğimiz fonksiyonlarla yazılamaz. En ünlüsü e<super>−x²</super>,
olasılık dersindeki normal dağılım eğrisinin özü. Böyle durumlarda alan yaklaşık hesaplanır.

## 7.1 Yamuk kuralı

Dikdörtgen yerine yamuk kullanılır (trapezoidal rule). Uç noktalar bir kez, aradakiler iki kez
sayılır:

= T = (∆x / 2) [f(x<sub>0</sub>) + 2f(x<sub>1</sub>) + … + 2f(x<sub>n−1</sub>) + f(x<sub>n</sub>)]

## 7.2 Simpson kuralı

Noktalardan parabol geçirilir, bu yüzden parça sayısı çift olmalıdır. Katsayılar 1, 4, 2, 4, …, 4,
1 diye gider, toplam ∆x / 3 ile çarpılır. Aşağıda e<super>−x²</super> fonksiyonunun [0, 1]
aralığındaki integrali var, gerçek değer 0,746824:

| Parça sayısı | Yamuk kuralı | Simpson kuralı
| 2 | 0,731370 | 0,747180
| 4 | 0,742984 | 0,746855
| 8 | 0,745866 | 0,746826

Parça sayısı iki katına çıkınca yamuk kuralının hatası yaklaşık dörtte birine iniyor. Simpson dört
parçada bile dört basamağı doğru veriyor.
"""


def area_figure() -> Drawing:
    """The region between y = x and y = x² on [0, 1]."""
    size, x0, y0 = 120, 150, 12
    steps = [i / 20 for i in range(21)]
    curve = [(x0 + size * t, y0 + size * t * t) for t in steps]
    d = Drawing(420, 150)
    d.add(
        Polygon(
            [v for point in [*curve, (x0, y0)] for v in point],
            fillColor=HexColor("#cfe0f5"),
            strokeColor=HexColor("#1f4e8c"),
        )
    )
    d.add(Line(x0 - 8, y0, x0 + size + 22, y0, strokeColor=GREY))
    d.add(Line(x0, y0 - 8, x0, y0 + size + 14, strokeColor=GREY))
    d.add(String(x0 + 32, y0 + 66, "y = x", fontName="Vera", fontSize=9))
    d.add(String(x0 + 92, y0 + 44, "y = x²", fontName="Vera", fontSize=9))
    return d


def build_integral() -> None:
    width, height = A4
    margin = 68

    def decorate(c: Canvas, page: int) -> None:
        c.setFillColor(GREY)
        label(c, margin, height - 42, "MAT 102 Analiz II")
        label(c, width - margin, height - 42, "Bahar dönemi ders notları", align="right")
        c.setStrokeColor(LINE)
        c.line(margin, height - 49, width - margin, height - 49)
        label(c, width / 2, 34, f"Sayfa {page}", align="center")

    styles = make_styles(10.8, "#1f4e8c", h1=15, h2=12)
    story = [
        Paragraph("Belirli İntegral ve Uygulamaları", styles["title"]),
        *render(INTEGRAL, styles, width - 2 * margin, {"alan": area_figure()}),
    ]
    frame = Frame(margin, 52, width - 2 * margin, height - 108, 0, 0, 0, 0)
    build("analiz/integral.pdf", story, [([frame], decorate)], pages=5, title="Belirli İntegral")


# --- 2. İşletim sistemleri: landscape slide deck ---------------------------------------------

BELLEK = """
# Bellek Yönetimi

Dersin slaytlarını kısalttım, örnekleri kendim yeniden çözdüm. Süreçler ve zamanlama ayrı notta.

Bu sunuda:

- Mantıksal adres, fiziksel adres ve MMU
- Bir sürecin bellekteki düzeni: yığın, öbek, veri, kod
- Bitişik yer ayırma ve parçalanma
- Sayfalama ve sayfa tablosu
- TLB ile adres çevirmeyi hızlandırma
- Sanal bellek ve sayfa hatası
- Sayfa değiştirme algoritmaları ve thrashing

Vizede en çok puan getiren soru tipi: verilen mantıksal adresi fiziksel adrese çevirmek.

---

# Mantıksal ve fiziksel adres

- <b>Mantıksal adres:</b> CPU’nun ürettiği, programın gördüğü adres (logical / virtual address)
- <b>Fiziksel adres:</b> verinin RAM üzerindeki gerçek yeri (physical address)
- Çeviriyi çalışma anında bellek yönetim birimi yapar (MMU, memory management unit)
- En basit yöntem taban ve sınır yazmaçları: mantıksal adres sınırdan küçükse tabanla toplanır
- Amaç hem koruma (süreç başkasının belleğine erişemez) hem de yer değiştirme kolaylığı

| Taban | Sınır | Mantıksal adres | Sonuç
| 21000 | 5000 | 730 | 21000 + 730 = 21730
| 21000 | 5000 | 5600 | 5600 ≥ 5000, koruma hatası (trap)

---

# Bir sürecin bellek düzeni

[[duzen]]

---

# Bitişik yer ayırma ve parçalanma

- Her süreç bellekte tek parça, bitişik bir alana yerleştirilir
- <b>Dış parçalanma:</b> boş alan toplamda yeter ama küçük parçalar hâlinde dağınıktır
- <b>İç parçalanma:</b> sürece istediğinden büyük blok verilir, artan kısım boşa gider
- Sıkıştırma (compaction) süreçleri kaydırıp boşlukları birleştirir, ama pahalıdır

Örnek: boş alanlar sırayla 150, 600, 250, 350 ve 700 KB. 230 KB isteyen süreç nereye konur?

| Yöntem | Kural | Seçilen alan
| İlk uygun (first fit) | yeterli olan ilk alan | 600 KB
| En uygun (best fit) | yeterli olan en küçük alan | 250 KB
| En kötü uygun (worst fit) | en büyük alan | 700 KB

---

# Sayfalama (paging)

- Mantıksal bellek eşit boyda <b>sayfalara</b>, fiziksel bellek aynı boyda <b>çerçevelere</b>
  (frame) bölünür
- Sayfalar bellekte yan yana durmak zorunda değildir, bu yüzden dış parçalanma olmaz
- <b>Sayfa tablosu</b> her sayfanın hangi çerçevede durduğunu tutar, her sürecin tablosu ayrıdır
- Mantıksal adres iki kısımdır: sayfa numarası ve sayfa içi konum (offset)
- Son sayfa tam dolmayabilir, yani az da olsa iç parçalanma kalır

Örnek: sayfa boyu 4 KB (4096 bayt), mantıksal adres 8200, 2. sayfa 5. çerçevede duruyor

1. 8200 / 4096 işleminde bölüm 2, kalan 8. Demek ki sayfa 2, konum 8.
2. Tablodan çerçeve numarası okunur: 5.
3. Fiziksel adres = 5 × 4096 + 8 = 20488.

---

# TLB ve etkin erişim süresi

- Sayfa tablosu da bellekte durur: önlem alınmazsa her erişim iki bellek erişimi demektir
- <b>TLB</b> (translation lookaside buffer) son kullanılan çevirileri tutan küçük ve hızlı
  bellektir
- <b>İsabet</b> (TLB hit): çerçeve numarası hemen bulunur
- <b>Iska</b> (TLB miss): sayfa tablosuna gidilir, bulunan çeviri TLB’ye yazılır

Örnek: TLB araması 10 ns, bellek erişimi 100 ns, isabet oranı %90

= Etkin erişim süresi = 0,90 × (10 + 100) + 0,10 × (10 + 100 + 100) = 99 + 21 = 120 ns

- Tek düzeyli tablo çok yer kaplar: 32 bit adres, 4 KB sayfa ve 4 baytlık kayıtla süreç başına 4 MB
- Çözüm çok düzeyli sayfa tablosu (multi-level page table): kullanılmayan bölgelere tablo açılmaz

---

# Sanal bellek ve sayfa hatası

Sanal bellek, sürecin tamamı RAM’de olmadan çalışabilmesidir. Sayfa ancak ilk erişildiğinde diskten
getirilir (demand paging). Getirilmemiş sayfaya erişilirse sayfa hatası (page fault) oluşur:

1. Donanım kesme üretir, denetim işletim sistemine geçer.
2. Erişimin geçerli olup olmadığına bakılır, geçersizse süreç sonlandırılır.
3. Boş çerçeve bulunur, yoksa bir sayfa bellekten çıkarılır.
4. İstenen sayfa diskten okunur, bu sırada CPU başka sürece verilir.
5. Sayfa tablosu güncellenir, geçerli biti 1 yapılır.
6. Yarıda kalan komut baştan çalıştırılır.

Bellek erişimi 100 ns, diskten getirme 5 ms ise binde birlik hata oranı bile ortalama erişimi
yaklaşık 50 kat yavaşlatır.

---

# Sayfa değiştirme algoritmaları

- <b>FIFO:</b> en önce yüklenen sayfa çıkarılır. Basit, ama çerçeve artınca hata da artabilir
  (Belady anomalisi)
- <b>LRU:</b> en uzun süredir kullanılmayan sayfa çıkarılır. Geçmişe bakar, donanım desteği ister
- <b>Optimal:</b> en uzun süre kullanılmayacak sayfa çıkarılır. Geleceği bilmek gerekir, yalnızca
  kıyas için

Başvuru dizisi 1 2 3 4 1 2 5 1 2 3 4 5 için sayfa hatası sayısı:

| Algoritma | 3 çerçeve | 4 çerçeve
| FIFO | 9 | 10
| LRU | 10 | 8
| Optimal | 7 | 6

<b>Thrashing:</b> süreçlere yeterli çerçeve düşmezse sistem iş yapmak yerine sürekli sayfa taşır,
CPU kullanımı düşer. Çözüm: her sürece çalışma kümesi (working set) kadar çerçeve vermek ya da bazı
süreçleri askıya almak.
"""

DUZEN = """
- <b>Yığın (stack):</b> fonksiyon çağrıları, yerel değişkenler, dönüş adresleri. Aşağı doğru büyür.
- <b>Öbek (heap):</b> malloc ya da new ile çalışma anında alınan bellek. Yukarı doğru büyür.
- <b>Veri (data):</b> global ve statik değişkenler
- <b>Kod (text):</b> makine komutları, genellikle salt okunur
- <b>Yığın taşması</b> (stack overflow): sonu gelmeyen özyineleme yığını bitirir
- <b>Bellek sızıntısı</b> (memory leak): öbekten alınan alan geri verilmez, süreç zamanla şişer
- Her iş parçacığının kendi yığını vardır, öbek ortaktır
"""


def memory_figure() -> Drawing:
    """Address space of a process: code at the bottom, stack at the top."""
    parts = [
        ("Kod", 46, "#d7dce5"),
        ("Veri", 46, "#c9ddf2"),
        ("Öbek", 62, "#cdeacb"),
        ("boş alan", 96, "#ffffff"),
        ("Yığın", 62, "#f6ddc4"),
    ]
    d = Drawing(250, 330)
    y = 4
    for text, height, colour in parts:
        d.add(Rect(20, y, 200, height, fillColor=HexColor(colour), strokeColor=GREY))
        d.add(
            String(120, y + height / 2 - 6, text, fontName="Vera", fontSize=16, textAnchor="middle")
        )
        y += height
    return d


def build_bellek() -> None:
    width, height = SLIDE
    margin = 54

    def decorate(c: Canvas, page: int) -> None:
        c.setFillColor(HexColor("#17324d"))
        c.rect(0, height - 34, width, 34, stroke=0, fill=1)
        c.setFillColor(white)
        label(c, margin, height - 22, "BİL 304 İşletim Sistemleri", 12)
        c.setFillColor(GREY)
        label(c, margin, 20, "Bellek Yönetimi, 8. ve 9. hafta", 11)
        label(c, width - margin, 20, f"{page} / 8", 11, align="right")

    styles = make_styles(16, "#17324d", h1=28, h2=20)
    styles["#"].spaceBefore = 0
    layout = Table(
        [[render(DUZEN, styles, 540), memory_figure()]],
        colWidths=[580, 272],
        style=[("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (0, 0), 0)],
    )
    story = render(BELLEK, styles, width - 2 * margin, {"duzen": layout})
    frame = Frame(margin, 40, width - 2 * margin, height - 92, 0, 0, 0, 0)
    build(
        "isletim-sistemleri/bellek-yonetimi.pdf",
        story,
        [([frame], decorate)],
        pagesize=SLIDE,
        pages=8,
        title="Bellek Yönetimi",
    )


# --- 3. Biyoloji: two-column handout with end-of-line hyphenation ----------------------------

KALITIM = """
# 1. Temel kavramlar

Gen, DNA üzerinde belirli bir ürünün (protein ya da RNA) bilgisini taşıyan bölümdür. Aynı genin
farklı biçimlerine alel denir. İnsan çoğu genden iki alel taşır: biri anneden, biri babadan gelir.

- <b>Genotip:</b> bireyin taşıdığı aleller, örneğin AA ya da Aa.
- <b>Fenotip:</b> dışarıdan gözlenen özellik.
- <b>Homozigot:</b> iki alel aynıdır (AA ya da aa).
- <b>Heterozigot:</b> iki alel farklıdır (Aa).
- <b>Baskın alel</b> tek kopyayla etkisini gösterir.
- <b>Çekinik alel</b> ancak iki kopya birden varsa görünür.

Fenotip yalnız genlere bağlı değildir. Aynı genotipteki iki bitki farklı toprakta farklı boya
ulaşır.

# 2. Mayoz neden önemli

Kalıtımın kuralları mayoz bölünmeden çıkar. Mayozda DNA bir kez eşlenir ama hücre iki kez bölünür,
böylece kromozom sayısı yarıya iner. İnsanda vücut hücreleri 2n = 46, gametler n = 23
kromozomludur.

| Özellik | Mitoz | Mayoz
| Bölünme | 1 | 2
| Oluşan hücre | 2 | 4
| Kromozom sayısı | aynı kalır | yarıya iner
| Parça değişimi | beklenmez | profaz I
| Görevi | büyüme, onarım | gamet üretimi

Mayoz çeşitliliği iki yoldan artırır. Birincisi parça değişimi (crossing over): profaz I evresinde
eşleşen homolog kromozomlar karşılıklı parça değiştirir. İkincisi homolog çiftlerin metafaz I
evresinde rastgele dizilmesidir. Yalnızca bu diziliş 2<super>23</super>, yani 8 milyondan fazla
farklı gamet demektir.

Kromozomlar düzgün ayrılmazsa (nondisjunction) gamette fazla ya da eksik kromozom bulunur. Down
sendromunda 21. kromozomdan üç tane vardır (trizomi 21).

# 3. Mendel yasaları

Mendel bezelyelerle çalıştı, çünkü bezelye çabuk yetişir, kendi kendini tozlaştırabilir ve yuvarlak
ya da buruşuk tohum gibi kolay ayırt edilen karakterleri vardır.

<b>Ayrılma yasası:</b> Gamet oluşurken bir karakterin iki aleli birbirinden ayrılır, her gamete
yalnız biri gider. İki heterozigot çaprazlanınca (Aa × Aa) Punnett karesi:

| Gamet | A | a
| A | AA | Aa
| a | Aa | aa

Genotip oranı 1:2:1, fenotip oranı 3:1 olur.

<b>Bağımsız dağılım yasası:</b> Farklı karakterlerin alelleri gametlere birbirinden bağımsız
dağılır. AaBb × AaBb çaprazlamasında fenotip oranı 9:3:3:1 çıkar. Yasa farklı kromozomlardaki
genler için geçerlidir. Aynı kromozomda birbirine yakın duran bağlı genler çoğunlukla birlikte
aktarılır.

Parça değişiminin sıklığı iki genin uzaklığını gösterir. %1 oranında yeni birleşim (rekombinasyon)
1 santimorgan (cM) kabul edilir, gen haritaları böyle çıkarılmıştır.

<b>Kısa yol:</b> Büyük Punnett karesi çizmek yerine her karakteri ayrı hesaplayıp çarpıyorum
(olasılık dersindeki bağımsız olaylar). AaBb × AaBb çiftinden aabb doğma olasılığı 1/4 × 1/4 =
1/16.

<b>Kontrol çaprazlaması (test cross):</b> Baskın fenotipli bireyin AA mı Aa mı olduğunu anlamak
için aa ile çaprazlanır. Yavrulardan biri bile çekinik çıkarsa birey kesin Aa’dır.

# 4. Mendel oranlarının değiştiği durumlar

<b>Eksik baskınlık:</b> Heterozigot birey ara fenotip gösterir. Kırmızı ve beyaz akşamsefası
çaprazlanınca pembe çiçek çıkar. Pembeler kendi aralarında çaprazlanırsa 1 kırmızı, 2 pembe, 1
beyaz oranı gelir.

<b>Eş baskınlık (kodominans):</b> İki alel de etkisini tam gösterir. AB0 kan grubunda A ve B
alelleri eş baskın, 0 aleli çekiniktir.

| Kan grubu | Genotip
| A | AA ya da A0
| B | BB ya da B0
| AB | AB
| 0 | 00

A0 anne ile B0 babanın çocuğunda dört kan grubunun her biri 1/4 olasılıkla görülür.

<b>X’e bağlı kalıtım:</b> Kırmızı-yeşil renk körlüğünün aleli X kromozomundadır ve çekiniktir.
Erkekte tek X olduğu için bir kusurlu alel yeter, kadında ikisinin de kusurlu olması gerekir. Bu
yüzden erkeklerde çok daha sık görülür: Avrupa kökenli toplumlarda erkeklerde yaklaşık %8,
kadınlarda yaklaşık %0,5. Taşıyıcı anne ile renk körü olmayan babanın erkek çocuklarının yarısının
renk körü olması, kızlarının yarısının taşıyıcı olması beklenir.

# 5. Soyağacı analizi

Soyağacı (pedigree) bir özelliğin aile içinde nasıl aktarıldığını gösterir. Kare erkek, daire
kadın, içi dolu şekil özelliği gösteren bireydir.

[[soyagaci]]

Şekildeki ailede sağlıklı anne babanın hasta kızı var. Demek ki özellik çekinik, anne baba da
taşıyıcı. Genel ipuçları:

- Sağlıklı anne babadan hasta çocuk doğuyorsa özellik çekiniktir.
- Hasta kızın babası sağlıklıysa özellik X’e bağlı çekinik olamaz.
- Özellik her kuşakta görülüyorsa büyük ihtimalle baskındır.
- Yalnız babadan oğula geçiyorsa Y kromozomuna bağlıdır.

# 6. Çok genli kalıtım ve normal dağılım

Boy uzunluğu, ten rengi ve kan basıncı tek genle açıklanamaz. Her biri küçük etki yapan çok sayıda
gen ve çevre birlikte belirler (polygenic traits). Böyle bir özellik “var” ya da “yok” değildir,
sürekli değişir.

Basit model: üç gen çifti olsun, her büyük harf boyu aynı miktarda uzatsın. AaBbCc × AaBbCc
çaprazlamasında büyük harf sayısı 0 ile 6 arasında değişir. 64 olasılık şöyle dağılır:

= 1 : 6 : 15 : 20 : 15 : 6 : 1

[[histogram]]

Gen sayısı arttıkça basamaklar küçülür. Çevrenin etkisi de eklenince toplumdaki dağılım normal
dağılıma yaklaşır. İstatistikteki merkezi limit teoreminin canlı örneği.

<b>Kalıtılabilirlik</b> (heritability), popülasyondaki toplam varyansın ne kadarının genetik
farklardan geldiğini söyler. Tek bir bireye uygulanamaz, ortam değişince değeri de değişir.

# 7. Hardy-Weinberg dengesi

Popülasyonda A alelinin sıklığı p, a alelinin sıklığı q olsun. Popülasyon çok büyükse, eşleşme
rastgeleyse, mutasyon, göç ve doğal seçilim yoksa bu sıklıklar kuşaktan kuşağa değişmez:

= p + q = 1

= p² + 2pq + q² = 1

Burada p² AA, 2pq Aa, q² aa genotipinin oranıdır.

<b>Örnek:</b> Çekinik bir hastalık 2500 doğumda bir görülüyor. q² = 1/2500 olduğundan q = 0,02 ve p
= 0,98. Taşıyıcı oranı 2pq = 0,0392, yani yaklaşık 25 kişiden biri hastalığı göstermeden taşır.
Taşıyıcılar hastalardan yaklaşık 100 kat fazladır.

Denge bozuluyorsa popülasyon evrimleşiyor demektir. Küçük popülasyonda alel sıklığı yalnızca şansla
da değişir, buna genetik sürüklenme (genetic drift) denir. Popülasyonun birden küçülmesi (şişe
boynu etkisi) ve birkaç bireyin yeni bir topluluk kurması (kurucu etkisi) sürüklenmeyi güçlendirir.

# 8. Çözümlü sorular

<b>Soru 1.</b> Uzun boylu ve mor çiçekli bir bezelye (AaBb), kısa ve beyaz çiçekli bir bezelyeyle
(aabb) çaprazlanıyor. Fenotip oranı nedir?

Çekinik birey yalnız ab gameti üretir, sonucu öteki bireyin gametleri belirler: AB, Ab, aB ve ab
eşit olasılıklı. Dört fenotip 1:1:1:1 oranında çıkar. İki fenotip ötekilerden belirgin biçimde sık
geliyorsa genler bağlıdır.

<b>Soru 2.</b> A grubu anne ile B grubu babanın 0 grubu bir çocuğu var. İkinci çocuğun AB grubu
olma olasılığı?

0 grubu çocuk 00 genotipindedir, demek ki anne A0, baba B0. AB olasılığı 1/2 × 1/2 = 1/4. İlk
çocuğun grubu ikinciyi etkilemez, olaylar bağımsızdır.

<b>Soru 3.</b> Dengedeki bir popülasyonda çekinik fenotip %36. Heterozigotların oranı?

q² = 0,36 ise q = 0,6 ve p = 0,4. Heterozigot oranı 2 × 0,4 × 0,6 = 0,48. En sık hata %36’yı
doğrudan q saymak, karekök almayı unutmak.
"""


def pedigree_figure() -> Drawing:
    """Healthy parents with a healthy son and an affected daughter."""
    ink = HexColor("#2e6b3f")
    d = Drawing(230, 96)
    outline = {"strokeColor": ink, "strokeWidth": 1.2}
    lines = [(86, 78, 134, 78), (110, 78, 110, 48), (80, 48, 140, 48)]
    lines += [(80, 48, 80, 34), (140, 48, 140, 34)]
    for line in lines:
        d.add(Line(*line, **outline))
    d.add(Rect(62, 66, 24, 24, fillColor=white, **outline))
    d.add(Circle(146, 78, 12, fillColor=white, **outline))
    d.add(Rect(68, 10, 24, 24, fillColor=white, **outline))
    d.add(Circle(140, 22, 12, fillColor=ink, **outline))
    return d


def histogram_figure() -> Drawing:
    """Offspring by number of height-increasing alleles, out of 64."""
    d = Drawing(230, 104)
    for i, count in enumerate((1, 6, 15, 20, 15, 6, 1)):
        x = 18 + i * 28
        bar = Rect(x, 16, 26, count * 3.6, fillColor=HexColor("#b9d9c0"), strokeColor=GREY)
        d.add(bar)
        d.add(String(x + 13, 4, str(i), fontName="Vera", fontSize=7.5, textAnchor="middle"))
    return d


def build_kalitim() -> None:
    width, height = A4
    margin, gap, top = 50, 24, height - 62
    column = (width - 2 * margin - gap) / 2

    def decorate(c: Canvas, page: int) -> None:
        c.setFillColor(GREY)
        label(c, margin, height - 38, "BİY 110 Genel Biyoloji, 6.–8. hafta")
        label(c, width - margin, height - 38, "Kalıtım", align="right")
        label(c, width / 2, 28, f"– {page} –", align="center")

    def columns(frame_top: float) -> list[Frame]:
        left = [margin, margin + column + gap]
        return [Frame(x, 46, column, frame_top - 46, 0, 0, 0, 0) for x in left]

    styles = make_styles(10.6, "#2e6b3f", h1=13.5, h2=11, align=TA_JUSTIFY)
    title_height = 44
    banner = Frame(margin, top - title_height, width - 2 * margin, title_height, 0, 0, 0, 0)
    figures = {"soyagaci": pedigree_figure(), "histogram": histogram_figure()}
    story = [
        NextPageTemplate("1"),
        Paragraph("Kalıtım ve Popülasyon Genetiği", styles["title"]),
        FrameBreak(),
        *render(KALITIM, styles, column, figures, transform=soft_hyphens),
    ]
    templates = [([banner, *columns(top - title_height)], decorate), (columns(top), decorate)]
    title = "Kalıtım ve Popülasyon Genetiği"
    build("biyoloji/kalitim-ve-genetik.pdf", story, templates, pages=3, title=title)


# --- 4. Hukuk: justified text with numbered headings -----------------------------------------

SOZLESME = """
Madde numaraları 6098 sayılı Türk Borçlar Kanunu’na (TBK) aittir. Sınava kanun metniyle giriliyor,
o yüzden ezber yerine maddenin nerede olduğunu bilmek önemli. Bu bir ders notudur, hukuki
danışmanlık yerine geçmez.

# 1. Borç ilişkisi

## 1.1 Borcun kaynakları

Borç ilişkisi, bir tarafın ötekinden belirli bir davranışı (edim) isteyebildiği hukuki bağdır.
Başlıca üç kaynağı var:

- <b>Sözleşme:</b> tarafların karşılıklı ve birbirine uygun irade açıklaması (m. 1)
- <b>Haksız fiil:</b> kusurlu ve hukuka aykırı bir davranışla başkasına zarar vermek (m. 49)
- <b>Sebepsiz zenginleşme:</b> haklı bir sebep olmadan başkasının malvarlığından zenginleşmek (m.
  77)

Üçü için birer örnek: arabamı satarsam sözleşmeden, park ederken yandaki arabayı çizersem haksız
fiilden, hesabıma yanlışlıkla para gelirse sebepsiz zenginleşmeden borç doğar.

## 1.2 Sözleşme özgürlüğü

Taraflar sözleşme yapıp yapmamakta, karşı tarafı seçmekte ve içeriği belirlemekte kural olarak
serbesttir (m. 26). Sınırı emredici hükümler, ahlak, kamu düzeni ve kişilik hakları çizer (m. 27).

# 2. Sözleşmenin kurulması

## 2.1 Öneri ve kabul

Sözleşme öneri ve kabul ile kurulur. Önce yapılan açıklama öneri, ona uygun cevap kabuldür.
Açıklama açık ya da örtülü olabilir, örneğin otobüse binip kart basmak da kabul sayılır. Taraflar
esaslı noktalarda anlaşmışsa ikinci derecedeki noktalar konuşulmamış olsa bile sözleşme kurulmuş
sayılır (m. 2). Öneriyi değiştirerek verilen cevap kabul değil, yeni bir öneridir.

## 2.2 Öneriye davet

Açıklamayı yapanın bağlanma niyeti yoksa ortada öneri değil, öneriye davet vardır. “Kiralık daire,
fiyatta anlaşırız” ilanı buna örnektir. Buna karşılık fiyatı gösterilerek vitrinde sergilenen mal,
aksi açıkça anlaşılmadıkça öneri sayılır (m. 8).

## 2.3 Öneriyle bağlılık

Öneren, önerisinden hemen dönemez. Ne kadar süre bağlı kalacağı duruma göre değişir:

| Durum | Öneri ne zamana kadar bağlar?
| Süre belirtilmişse | Sürenin sonuna kadar (m. 3)
| Hazır olanlar arasında (yüz yüze, telefonda) | Hemen kabul edilmezse biter (m. 4)
| Hazır olmayanlar arasında (mektup, e-posta) | Cevabın ulaşabileceği ana kadar (m. 5)

Hazır olmayanlar arasındaki sözleşme, kabul önerene ulaşınca kurulur ama hükümlerini kabulün
gönderildiği andan başlayarak doğurur (m. 11). Geri alma açıklaması karşı tarafa öneriden önce ya
da öneriyle aynı anda ulaşırsa öneri hiç yapılmamış sayılır (m. 10).

# 3. Sözleşmenin şekli

Kural şekil serbestliğidir: kanun özel bir şekil aramıyorsa sözlü anlaşma da geçerlidir (m. 12).
Kanunun aradığı şekil ise kural olarak geçerlilik şartıdır, uyulmazsa sözleşme hüküm doğurmaz.

- <b>Yazılı şekil:</b> metin ve borç altına girenlerin imzası. Güvenli elektronik imza, el
  yazısıyla atılan imzayla aynı sonucu doğurur (m. 14 ve 15).
- <b>Nitelikli yazılı şekil:</b> kefalette kefil, sorumlu olduğu en yüksek miktarı ve kefalet
  tarihini kendi el yazısıyla yazmak zorundadır (m. 583).
- <b>Resmî şekil:</b> taşınmaz satışı tapu müdürlüğünde ya da noterde resmî senetle yapılır (m.
  237). Elden imzalanan “satış sözleşmesi” mülkiyeti geçirmez.

Geçerlilik şekli ile ispat şeklini karıştırma. Arkadaşıma elden verdiğim borç için kâğıt yapmamış
olmam ödünç sözleşmesini geçersiz kılmaz, yalnızca mahkemede ispatı zorlaştırır.

# 4. Geçersizlik

## 4.1 Kesin hükümsüzlük

Sözleşme emredici hükümlere, ahlaka, kamu düzenine ya da kişilik haklarına aykırıysa veya konusu
baştan imkânsızsa kesin hükümsüzdür (butlan, m. 27). Kimsenin bunu ayrıca ileri sürmesi gerekmez,
hâkim kendiliğinden dikkate alır. Örnek: organ satışı için yapılan sözleşme.

Sakatlık yalnız bir maddedeyse sözleşmenin geri kalanı ayakta kalır (kısmi hükümsüzlük). O madde
olmadan sözleşmenin hiç yapılmayacağı açıkça anlaşılıyorsa tamamı düşer.

## 4.2 Muvazaa

Tarafların, üçüncü kişileri yanıltmak için gerçek iradelerine uymayan bir işlem yapmasıdır.
Görünürdeki işlem geçersizdir, çünkü taraflar onu aslında istememiştir (m. 19). Klasik örnek:
mirasçılardan mal kaçırmak için bağışı satış gibi göstermek. Konu taşınmazsa gizlenen bağış da
resmî şekle uymadığı için geçersiz olur.

## 4.3 İptal edilebilirlik ile farkı

| Ölçüt | Kesin hükümsüzlük | İptal edilebilirlik
| Sebep | Emredici kurala ya da ahlaka aykırılık, imkânsızlık | İrade bozukluğu
| Kim ileri sürer | İlgili herkes, hâkim de kendiliğinden bakar | Yalnız iradesi sakatlanan taraf
| Süre | Süreye bağlı değil | Bir yıl (m. 39)
| Süre geçerse | Geçerli hâle gelmez | Sözleşme onanmış sayılır

Sınavda önce hangi tür geçersizlik olduğunu yazmak, sonra süreyi tartışmak gerekiyor. Tersini
yapınca puan kırılıyor.

# 5. İrade bozuklukları

## 5.1 Yanılma, aldatma, korkutma

- <b>Yanılma</b> (m. 30-35): esaslı olmalıdır. Kiralamak isterken satın alma belgesini imzalamak ya
  da 15.000 yerine 1.500 yazmak esaslı yanılmadır. Basit hesap yanlışı sözleşmeyi bozmaz, yalnızca
  düzeltilir.
- <b>Aldatma</b> (m. 36): karşı taraf bilerek yanlış bilgi verir ya da söylemesi gerekeni saklar.
  Yanılma esaslı olmasa bile aldatılan taraf sözleşmeyle bağlı değildir. Örnek: kilometresi
  düşürülmüş araba.
- <b>Korkutma</b> (m. 37 ve 38): kişi, kendisinin ya da yakınlarının ağır ve yakın bir zarar
  göreceği tehdidiyle imza atar.

İradesi sakatlanan taraf bir yıl içinde sözleşmeyle bağlı olmadığını bildirmezse sözleşmeyi onamış
sayılır. Süre yanılma ve aldatmada öğrenmeyle, korkutmada korkunun etkisi geçince başlar (m. 39).

## 5.2 Aşırı yararlanma

Edimler arasında açık bir oransızlık varsa ve bu durum, karşı tarafın zor durumda kalmasından,
düşüncesizliğinden ya da deneyimsizliğinden yararlanılarak yaratılmışsa zarar gören korunur (m.
28). İki seçeneği vardır:

1. Sözleşmeyle bağlı olmadığını bildirip verdiğini geri istemek
2. Sözleşmeyi ayakta tutup oransızlığın giderilmesini istemek

Süre bir yıldır, her hâlde sözleşmenin kurulmasından başlayarak beş yıl geçince hak düşer. Örnek:
ameliyat parası için evini değerinin dörtte birine satan kişi.

# 6. Borçlunun temerrüdü

Muaccel bir borç ödenmezse borçlu, alacaklının ihtarıyla temerrüde düşer. Ödeme günü sözleşmede
belirlenmişse ihtara gerek yoktur, günün geçmesi yeter (m. 117). Karşılıklı borç yükleyen
sözleşmelerde alacaklı önce uygun bir ek süre verir (m. 123). Borç yine ifa edilmezse üç yoldan
birini seçer (m. 125):

1. Borcun ifasını ve gecikme yüzünden uğradığı zararı istemek
2. İfadan vazgeçip borcun ifa edilmemesinden doğan zararı istemek
3. Sözleşmeden dönüp verdiğini geri almak

Para borçlarında ayrıca temerrüt faizi işler (m. 120).

# 7. Zamanaşımı

Süre dolunca borç sona ermez, ama borçlu bu savunmayı ileri sürerse alacak dava yoluyla alınamaz.
Hâkim zamanaşımını kendiliğinden dikkate almaz (m. 161).

| Alacak | Süre
| Genel kural | 10 yıl (m. 146)
| Kira, faiz, ücret gibi dönemsel alacaklar | 5 yıl (m. 147)
| Haksız fiil tazminatı | öğrenmeden 2 yıl, her hâlde 10 yıl (m. 72)
| Sebepsiz zenginleşme | öğrenmeden 2 yıl, her hâlde 10 yıl (m. 82)

Borçlunun borcu kabul etmesi ya da bir kısmını ödemesi, alacaklının dava açması veya icra takibi
başlatması zamanaşımını keser. Kesilince süre baştan işlemeye başlar (m. 154 ve 156).

# 8. Örnek olay

Ayşe, “kazasız” diye ilan verilen arabayı Mert’ten noterde satın alıyor. İki ay sonra ağır hasar
kaydını buluyor, Mert’in bunu bildiği ortaya çıkıyor.

1. Sözleşme kurulmuş, şekil de tamam (tescilli araç satışı noterde yapılır).
2. Mert bildiği kazayı sakladı, yani aldatma var (m. 36).
3. Ayşe öğrendiği günden başlayarak bir yıl içinde sözleşmeyle bağlı olmadığını bildirir, arabayı
  verip parasını geri ister.
"""


def build_sozlesme() -> None:
    width, height = A4
    margin, pages = 70, 4

    def decorate(c: Canvas, page: int) -> None:
        c.setFillColor(GREY)
        label(
            c, width - margin, height - 40, "HUK 205 Borçlar Hukuku Genel Hükümler", align="right"
        )
        c.setStrokeColor(LINE)
        c.line(margin, 48, width - margin, 48)
        label(c, margin, 34, "Güz dönemi ders notları")
        label(c, width - margin, 34, f"Sayfa {page} / {pages}", align="right")

    styles = make_styles(10.8, "#6b2a2a", h1=14.5, h2=11.8, align=TA_JUSTIFY)
    story = [
        Paragraph("Sözleşmenin Kurulması ve Geçerliliği", styles["title"]),
        *render(SOZLESME, styles, width - 2 * margin),
    ]
    frame = Frame(margin, 56, width - 2 * margin, height - 112, 0, 0, 0, 0)
    build(
        "hukuk/sozlesmenin-kurulmasi.pdf",
        story,
        [([frame], decorate)],
        pages=pages,
        title="Sözleşmenin Kurulması ve Geçerliliği",
    )


def main() -> None:
    rl_config.invariant = 1  # no timestamps, the same source always gives the same file
    rl_config.useA85 = 0  # plain binary streams are 20 % smaller
    register_fonts()
    build_integral()
    build_bellek()
    build_kalitim()
    build_sozlesme()


if __name__ == "__main__":
    main()

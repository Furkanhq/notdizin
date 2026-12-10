"""The converter must clean notes without losing text or the original line numbers."""

import re
import time
import unicodedata

import pytest

from notdizin.markdown import convert_markdown, plain_text
from notdizin.models import NotdizinError

NOTE = """\
---
title: "Analiz I: Türev"
tags: [matematik, 'limit', "zincir kuralı"]   # yorum
---

<!-- birinci yorum
     ikinci satır -->


# **Türev** nedir?

Teğetin eğimi [[limit|limiti]] ile bulunur; bkz. [[Süreklilik]].
![[grafik.png|300]]
Konu #analiz/türev ile ilgilidir.



Zincir Kuralı
-------------

Bileşke fonksiyonun türevi <b>çarpım</b> olur.

```python
# kod satırı <!-- kalır -->


sonuç = 1  # [[kalır]]
```


| Fonksiyon | Karşılığı |
|-----------|-----------|
| sinüs     | [[kosinüs]] |

<div align="center"
     class="kutu">
Kutudaki metin
</div>

Son<br>paragraf.
"""


@pytest.fixture
def convert(tmp_path):
    def write_and_convert(text, encoding="utf-8", name="not.md"):
        path = tmp_path / name
        path.write_bytes(text if isinstance(text, bytes) else text.encode(encoding))
        return convert_markdown(path)

    return write_and_convert


def body(document):
    return document.pages[0].markdown


@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"])
@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "cp1254", "utf-16"])
def test_every_line_knows_its_original_line(convert, tmp_path, encoding, newline):
    document = convert(NOTE.replace("\n", newline), encoding)
    original = (tmp_path / "not.md").read_text(encoding=encoding).split("\n")
    assert original == NOTE.split("\n")
    page = document.pages[0]
    lines = page.markdown.split("\n")
    assert page.number is None
    assert len(lines) == len(page.source_lines)
    for line, number in zip(lines, page.source_lines, strict=True):
        assert all(word in original[number - 1] for word in re.findall(r"\w+", line))
    place = dict(zip(lines, page.source_lines, strict=True))
    assert place["# **Türev** nedir?"] == 10
    assert place["Konu #analiz/türev ile ilgilidir."] == 14
    assert place["## Zincir Kuralı"] == 18
    assert place["sonuç = 1  # [[kalır]]"] == 27
    assert place["Kutudaki metin"] == 37
    assert place["Son paragraf."] == 40


def test_note_is_cleaned_as_a_whole(convert):
    document = convert(NOTE)
    assert document.title == "Analiz I: Türev"
    assert document.tags == ["matematik", "limit", "zincir kuralı", "analiz/türev"]
    assert document.kind == "md" and document.warnings == []
    assert (
        body(document)
        == """\
# **Türev** nedir?

Teğetin eğimi limiti ile bulunur; bkz. Süreklilik.

Konu #analiz/türev ile ilgilidir.

## Zincir Kuralı

Bileşke fonksiyonun türevi çarpım olur.

```python
# kod satırı <!-- kalır -->


sonuç = 1  # [[kalır]]
```

| Fonksiyon | Karşılığı |
|-----------|-----------|
| sinüs     | [[kosinüs]] |

Kutudaki metin

Son paragraf."""
    )


@pytest.mark.parametrize(
    ("front_matter", "title", "tags"),
    [
        ("title: Ağ Güvenliği\ntags: ağ, veri tabanı", "Ağ Güvenliği", ["ağ", "veri tabanı"]),
        (
            "Başlık: 'Ağ: Giriş'\nEtiketler:\n  - ağ\n  - \"IP, TCP\"",
            "Ağ: Giriş",
            ["ağ", "IP, TCP"],
        ),
        ("etiketler:\n- '#ağ'\n- Ağ\nkeywords: [tcp]", "Dosya Adı", ["ağ", "tcp"]),
        (
            "title: >-\n  Uzun bir\n  başlık\ntags: [\n  a1,\n  b2\n]",
            "Uzun bir başlık",
            ["a1", "b2"],
        ),
        ("date: 2025-10-12\ntags: []\naliases:\n  - ağlar", "Dosya Adı", []),
        ("title:\ntags: #ağ #tcp", "Dosya Adı", ["ağ", "tcp"]),
        ("# yorum\ntag: a1\netiket: b2\nAnahtar Kelimeler: c3", "Dosya Adı", ["a1", "b2", "c3"]),
    ],
)
@pytest.mark.parametrize("end", ["---", "..."])
def test_front_matter(convert, front_matter, title, tags, end):
    document = convert(f"---\n{front_matter}\n{end}\nMetin.", name="Dosya Adı.md")
    assert (document.title, document.tags, body(document)) == (title, tags, "Metin.")


@pytest.mark.parametrize(
    "text",
    [
        "---\n\nİki çizgi arasında: düz bir metin.\nAnahtar gibi görünmüyor.\n\n---\n\nDevam.",
        "---\ntitle: Kapanmayan\n\nMetin.",
    ],
)
def test_text_after_a_horizontal_rule_is_not_front_matter(convert, text):
    document = convert(text)
    assert document.title == "not"
    assert re.findall(r"\w+", body(document)) == re.findall(r"\w+", text)


def test_title_falls_back_to_first_main_heading_and_then_to_the_file_name(convert):
    assert convert("## Alt\n\n```\n# kod\n```\n\n# [Asıl](a.md) *Başlık*").title == "Asıl Başlık"
    assert convert("Ana Başlık\n=====\nMetin").title == "Ana Başlık"
    assert convert("giriş\n# Boşluksuz\nmetin").title == "Boşluksuz"
    assert convert("# ![](logo.png)\n\n# Proje").title == "Proje"
    name = unicodedata.normalize("NFD", "Çizge Teorisi.md")
    assert convert("## Yalnız alt başlık", name=name).title == "Çizge Teorisi"


@pytest.mark.parametrize(
    ("text", "tags"),
    [
        ("#türev, (#limit), #ders/analiz-1. #not-", ["türev", "limit", "ders/analiz-1", "not"]),
        ("> #alıntı\n- #madde\n\n    - #iç", ["alıntı", "madde", "iç"]),
        ("#Türev #TÜREV #İntegral #integral", ["Türev", "İntegral"]),
        ("## Başlık #değil\n\n#### Bu da", []),
        ("Renk #fff, #ff8800 ve #ff8800cc, soru #12, C#dili, a#b", []),
        ("`#kod` ve ``#kod ` `` $#formül$", []),
        ("```c\n#include <stdio.h>\n```\n\n    #define X 1\n\n~~~\n#kod\n~~~", []),
        ("- [Giriş](#giriş)\n- <a href='#son'>Son</a>\n\n[son]: #son", []),
        ("<!-- #gizli -->", []),
    ],
)
def test_inline_tags(convert, text, tags):
    assert convert(text).tags == tags


@pytest.mark.parametrize(
    ("text", "clean"),
    [
        ("[[Limit]]ler ve [[a/b|takma ad]]", "Limitler ve takma ad"),
        ("[[Limit#Tanım]], [[#Örnek]], [[Limit|]]", "Limit > Tanım, Örnek, Limit"),
        ("önce ![[resim.png]]\n![[not]]", "önce"),
        ("[[1]](https://a.b/c_(d)) kalır", "[[1]](https://a.b/c_(d)) kalır"),
        ("H<sub>2</sub>O, x<sup>2</sup>, 10<sup>\u22123</sup>", "H2O, x^2, 10^\u22123"),
        ("2<sup>n-1</sup>, e<sup>2x</sup>, 1<sup>st</sup>", "2^(n-1), e^(2x), 1st"),
        ("m<i>v</i><sup>2</sup>, SO<sub>4</sub><sup>2-</sup>", "mv^2, SO4^(2-)"),
        ("1010<sub>2</sub>, log<sub>2</sub>8, a<sub>n+1</sub>", "1010_2, log_(2)8, a_(n+1)"),
        ("Ca<sub>3</sub>(PO<sub>4</sub>)<sub>2</sub>", "Ca3(PO4)2"),
        ("bir<br>iki<br/>\nüç <b>dört</b>, beş", "bir iki\nüç dört, beş"),
        ('<td width="3">a</td><td>b</td>', "a b"),
        ("<h2 align='center'>Konu</h2>", "## Konu"),
        ("<h2>\nKonu\n</h2>", "Konu"),
        ("# <img src='a.png'>\n<h1><img src='b.png'></h1>\nmetin", "metin"),
        ("<details open>\n<summary>Soru</summary>\ncevap\n</details>", "Soru\ncevap"),
        ("- madde\n\n  <b>devamı</b>", "- madde\n\n  devamı"),
        ("a<b ve c>d ise List<String> olur", "a<b ve c>d ise List<String> olur"),
        ("$a<b$ ve $c>d$, $$ a <b> c $$ <b>", "$a<b$ ve $c>d$, $$ a <b> c $$"),
        ("`[[a]]\n[[b]]` ``c`[[d]]`` [[e]]", "`[[a]]\n[[b]]` ``c`[[d]]`` e"),
        ("```[[a]]``` [[b]]", "```[[a]]``` b"),
        ("```\n[[a]]\n`````\n[[b]]", "```\n[[a]]\n`````\nb"),
        ("T&uuml;rev&nbsp;al, 3 &lt; 5 &amp; 6", "Türev al, 3 &lt; 5 & 6"),
        (r"\<div> ve `<hr>` <b>etiketi</b>", r"\<div> ve `<hr>` etiketi"),
        (r"\&nbsp; A\&B", r"\&nbsp; A&B"),
        (r"a \+ b \= c\. \[x\] \* $\!$", r"a + b = c. \[x\] \* $\!$"),
        (r"\_\_init\_\_ \- \~", r"\_\_init\_\_ - \~"),  # would be bold without the backslashes
        (
            r"\(P\!\left(A\right)\) \[c\_1 \= 3\] \(a\-b\)",
            r"\(P\!\left(A\right)\) \[c\_1 \= 3\] \(a\-b\)",
        ),
        ("\\begin{bmatrix}1\\\\-1\n\\end{bmatrix}\\-", "\\begin{bmatrix}1\\\\-1\n\\end{bmatrix}-"),
        ("> [!note]- Dikkat\n> metin", "> Dikkat\n> metin"),
        ("bir <!-- yorum --> iki `<!--` üç `-->` <!-- açık", "bir iki `<!--` üç `-->` <!-- açık"),
        ("<style>\n.a { color: red }\n</style>\nmetin<script>\nx()\n</script>", "metin"),
        ("tü\u00adr\x02ev\u200b\ufeff ve\u2028limit\x0cx\xa0y", "türev ve limit x y"),
        ("Tu\u0308rev", "T\u00fcrev"),
        ("# Konu ##\n\n  ## Giriş {#giris .x}", "# Konu\n\n## Giriş"),
        ("satır  \n\n\n\n\nson \t\n\n\n", "satır\n\nson"),
        ("A) bir   \nB) iki \nC) üç  ", "A) bir  \nB) iki\nC) üç"),  # a line break in Markdown
        ("<p align='center'>\n    bir\n    <b>iki</b>\n</p>", "bir\niki"),
        ("- [[a]]\n  - [[b]]\n    <b>c</b>", "- a\n  - b\n    c"),
        ("", ""),
    ],
)
def test_cleaning(convert, text, clean):
    assert body(convert(text)) == clean


@pytest.mark.parametrize(
    ("text", "clean"),
    [
        ("Başlık\n===\nAlt\n---\nmetin", "# Başlık\n\n## Alt\n\nmetin"),
        ("<a name='x'></a>\nBaşlık\n-----", "## Başlık"),
        ("Ders | Konu\n---", "## Ders | Konu"),
        ("iki satırlık\nparagraf\n---\nson", None),
        ("- madde\n---\n\n> alıntı\n---\n\nmetin\n\n---", None),
        ("a | b\n--- | ---\n1 | 2", None),
        ("metin\n\n---\n---\n\nmetin", None),
    ],
)
def test_underlined_headings(convert, text, clean):
    assert body(convert(text)) == (text if clean is None else clean)


@pytest.mark.parametrize("gap", ["\n", "\n\n"])
@pytest.mark.parametrize(
    "block",
    [
        "```html\n<div>[[a]]</div>  \n\n\n# yorum\n```",
        "1. ~~~ `x`\n   <b>#x</b>\n\n   ```\n   ~~~",
        "> ```\n> <b>#x</b>\n\n> ```",
        "```\nkapanmayan <b>kod</b>\n\n#x",
        "$$\na <b> c\n\n\n[[d]]\n$$ (3.1).",
        "| [[a\\|b]] | <b>c</b> |  \n|---|:-:|\n| #x | $|a|$ |",
        "> | a | b |\n> |---|---|\n> | #x | <b>c</b> |",
    ],
    ids=["fence", "list", "quote", "open fence", "formula", "table", "quoted table"],
)
def test_code_math_and_tables_are_kept_verbatim(convert, block, gap):
    document = convert(f"Önce{gap}{block}")
    assert body(document) == f"Önce{gap}{block}"
    assert document.tags == []


def test_indented_code_is_kept_verbatim_but_not_the_text_of_a_list(convert):
    code = "# Konu\n\n    <b>kod</b>  \n\t#include"
    assert body(convert(f"- madde\n\n{code}")) == f"- madde\n\n{code}"
    assert body(convert("- madde\n\n    <b>devamı</b>  ")) == "- madde\n\n    devamı"


def test_unclosed_formula_does_not_swallow_the_next_section(convert):
    document = convert("Fiyat:\n\n$$ a = b\n\n# Sonraki\n\n[[c]] $$")
    assert document.title == "Sonraki"
    assert body(document).endswith("c $$")


def test_formulas_that_begin_at_the_end_of_a_line(convert):
    formula = "şöyle tanımlanır: $$\nx^2 [[a]]\n$$\n\nAradaki #metin [[b]].\n\n"
    document = convert(formula * 2)
    assert body(document) == (formula * 2).replace("[[b]]", "b").strip()
    assert document.tags == ["metin"]


def test_embedded_pictures_are_dropped(convert):
    data = "data:image/png;base64," + "iVBORw0KGgo/+" * 5000
    document = convert(f"Önce ![şekil]({data}) sonra ![][image1]\n\n[image1]: <{data}>")
    assert body(document) == "Önce sonra ![][image1]"


def test_broken_bytes_do_not_spoil_the_rest_of_the_file(convert):
    document = convert("Işık hızı çok büyüktür. ".encode() + b"\xff" + " Öyle ki ölçülür.".encode())
    assert body(document) == "Işık hızı çok büyüktür. \ufffd Öyle ki ölçülür."
    assert document.warnings == ["Kodlaması bozuk 1 karakter okunamadı."]
    assert body(convert("a \ufffd b")) == "a \ufffd b"


@pytest.mark.parametrize(
    "text",
    [f"# a{' ' * 100_000}b", "*a " * 40_000, "==a " * 30_000, "\\(" * 60_000, "\\[a " * 30_000],
)
def test_hostile_text_is_not_slow(convert, text):
    start = time.process_time()
    convert(text)
    plain_text(text)
    assert time.process_time() - start < 3


def test_unreadable_file_is_a_readable_error(tmp_path):
    with pytest.raises(NotdizinError, match="Dosya okunamadı"):
        convert_markdown(tmp_path / "yok.md")


@pytest.mark.parametrize(
    ("markdown", "plain"),
    [
        ("**Zincir** [Kuralı](a(b).md) _ve_ `f(x)`", "Zincir Kuralı ve f(x)"),
        ("***Önemli*** ==not== ~~eski~~", "Önemli not eski"),
        ("Proje [![durum](a.svg)](b) ![logo](c.png)", "Proje"),
        (r"snake_case_ad, 2*3*4, $a_1 \cdot b_1$", r"snake_case_ad, 2*3*4, $a_1 \cdot b_1$"),
        (r"1\. Giriş \*, \*yıldız\*, 5 \$", "1. Giriş *, *yıldız*, 5 $"),
        (r"\[1\] \(bkz. s. 4\) \_\_init\_\_", "[1] (bkz. s. 4) __init__"),
        ("\\(a\\,b\\) \\[\nc = 3\n\\]", "\\(a\\,b\\) \\[ c = 3 \\]"),
        ("Önce ![][image1] sonra ![şekil][2].", "Önce sonra ."),
        ("**Süreç**ler ve `__init__`, `a[i](x)`", "Süreçler ve __init__, a[i](x)"),
        ("***Çok* önemli** bir konu", "Çok önemli bir konu"),
        ("**En *çok*** ve ***bu***", "En çok ve bu"),
        ("x**2 + y**2 ve f(*a, **b)", "x**2 + y**2 ve f(*a, **b)"),
        ("2*3 ve 4*, *5 ve 6*7", "2*3 ve 4*, *5 ve 6*7"),
        ("| ilk<br>son |", "| ilk son |"),
        (r"\<br> `<br>` &lt;p&gt; `&lt;` \&gt;", "<br> <br> <p> &lt; &gt;"),
    ],
)
def test_plain_text(markdown, plain):
    assert plain_text(markdown) == plain

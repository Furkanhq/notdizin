# notdizin

[![CI](https://github.com/Furkanhq/notdizin/actions/workflows/ci.yml/badge.svg)](https://github.com/Furkanhq/notdizin/actions/workflows/ci.yml)
[English](README.en.md)

PDF ve Markdown ders notlarınızı kendi bilgisayarınızda aranabilir hâle getirir:

- PDF'leri **temiz Markdown'a**, yani her düzenleyicide açılan düz metne çevirir. Başlıklar, listeler
  ve tablolar korunur, iki sütunlu ve taranmış sayfalar da okunur.
- Her belgeyi **konularına göre etiketler**.
- Notlarda **arar** ve her sonucun dosyasını, sayfasını ya da satırını gösterir.
- Bir dosyayı ya da konuyu **özetler**, bir soruya uyan cümleleri bir araya getirir. Her cümle
  notlarınızdan aynen alınır ve altında kaynağı yazar.

Kurulduktan sonra internet bağlantısı, hesap ya da dil modeli gerekmez. Siz bir bulut modeli seçmedikçe
notlarınız bilgisayarınızdan çıkmaz.

![“sayfa hatası” araması: solda sayfa numaraları, sağda bölümlerin konuları](docs/arama.png)

## Kurulum

Windows, macOS ve Linux'ta çalışır. Önce
[uv](https://docs.astral.sh/uv/getting-started/installation/) kurun, sonra:

```bash
uv tool install https://github.com/Furkanhq/notdizin/archive/main.zip
```

Yeni sürüme `uv tool upgrade notdizin` ile geçilir.

uv yerine [pipx](https://pipx.pypa.io/) de olur, o zaman Python 3.10 ya da daha yenisi kurulu olmalı:
`pipx install https://github.com/Furkanhq/notdizin/archive/main.zip`

## Kullanım

```console
$ notdizin tara ~/Dersler
Tarama bitti: 10 yeni (0,7 sn)
Dizinde 10 belge ve 83 konu var.
Temiz Markdown metinler ve konu dizini: ~/Dersler/_notdizin

$ notdizin ara sayfa hatası -n 1
 1  Bellek Yönetimi
    isletim-sistemleri/bellek-yonetimi.pdf, s. 7 › Sanal bellek ve sayfa hatası
    Sanal bellek, sürecin tamamı RAM’de olmadan çalışabilmesidir. Sayfa ancak ilk erişildiğinde
    diskten getirilir (demand paging). Getirilmemiş sayfaya erişilirse sayfa hatası (page
    fault) oluşur: 1. Donanım kesme üretir, denetim işletim…
    sayfa hatası, sanal bellek

1 sonuç (daha fazlası için -n 4) · 3 ms · ~/Dersler

$ notdizin ozetle kilitlenme -c 2
kilitlenme

  Deadlock: iki ya da daha fazla süreç birbirinin elindeki kaynağı bekler, hiçbiri ilerleyemez.
    isletim-sistemleri/surecler-ve-zamanlama.md, satır 101 › Kilitlenme

  Dört koşulun aynı anda sağlanması gerekir:
  1. Karşılıklı dışlama: kaynağı aynı anda tek süreç kullanabilir.
  2. Tut ve bekle: süreç elindekini bırakmadan yeni kaynak ister.
  3. Geri alınamazlık: kaynak sahibinden zorla alınamaz.
  4. Döngüsel bekleme: P1, P2'yi; P2, P3'ü; P3 de P1'i bekler.
    isletim-sistemleri/surecler-ve-zamanlama.md, satır 101 › Kilitlenme

2 cümle · notlardan aynen alındı · ~/Dersler
```

Taradığınız notlarda `notdizin web` ile tarayıcıda da arayabilir ve özet alabilirsiniz. Önce denemek
isterseniz bu depoyu indirip içindeki `examples/notlar` klasörünü tarayın, kurulumla gelmez.

![“kilitlenme” konusunun özeti: her cümlenin yanında satırı ve kaynağı](docs/ozet.png)

| Komut | Ne yapar |
| --- | --- |
| `tara KLASÖR` | Klasördeki notları okur. Sonraki taramalar yalnızca yeni ve değişen dosyaları okur |
| `ara SORGU` | Arar. `--ders`, `--konu` ve `--tur pdf` ile daraltılır |
| `ozetle HEDEF` | Bir dosyayı ya da konuyu özetler, bir soruya uyan cümleleri toplar. `-c 5` en çok 5 cümle verir, kısa bir liste tek cümle sayılır |
| `konular`, `belgeler` | Konuları ve belgeleri listeler |
| `durum` | Taranan klasörü, belge sayılarını, okunamayan dosya ve sayfaları gösterir |
| `web` | Tarayıcıda arar ve özetler |

Seçeneklerin tamamı `notdizin KOMUT --help` ile görünür. Komutların İngilizce adları da vardır:
`index`, `search`, `summarize`, `topics`, `docs`, `status`.

- **Ders**, taradığınız klasörün hemen içindeki klasörün adıdır: `Dersler/analiz/integral.pdf` için
  `analiz`.
- **Yan yana ya da hariç:** `ara "merkezi limit" teoremi` ilk iki sözcüğü yan yana arar,
  `ara türev -integral` integral geçen yerleri çıkarır.
- **Soru işareti, kesme işareti ya da parantez** varsa sorgunun tamamını tırnak içine alın:
  `notdizin ozetle "sayfa hatası nasıl oluşur?"`. Tırnağı unutup `quote>` satırında kalırsanız
  Ctrl+C'ye basın.
- **Dosya mı, konu mu:** `ozetle integral.pdf` o dosyayı, `ozetle integral` bütün notlardaki konuyu
  özetler.
- **Klasör:** `-k` ile vermezseniz içinde bulunduğunuz, o da taranmamışsa en son taradığınız klasör
  kullanılır.
- **Atlanacak dosyalar:** klasörünüze `.notdizinignore` adlı bir dosya koyup her satıra bir ad ya da
  kalıp yazın: `arsiv`, `taslak*.md`.

## Klasörünüzde ne oluşur

```text
Dersler/
├── analiz/integral.pdf                    değişmez
└── _notdizin/
    ├── KONULAR.md                         konu dizini, özgün dosyalara bağlantılı
    ├── markdown/analiz/integral.pdf.md    temiz metin
    └── index.db                           arama dizini
```

Notlarınıza dokunulmaz. `_notdizin` klasörünü silerseniz yalnızca dizin gider, yeniden tarayınca
oluşur. Temiz metinler birer kopyadır: resimler ve başka dosyalara giden bağlantılar yalnızca özgün
dosyada çalışır.

## Nasıl çalışır

- **Temiz Markdown.** Bir PDF çoğu zaman yalnızca harflerin yerini, boyutunu ve çizgileri tutar.
  notdizin bunlardan satırları, sütunları, başlıkları, listeleri ve tabloları yeniden kurar; yinelenen
  sayfa başlıklarını atar, satır sonunda bölünen sözcükleri birleştirir, LaTeX'in ve eski yazı
  tiplerinin bozduğu Türkçe harfleri onarır.
- **Konular.** Başlıklarda ve metinde öne çıkan terimler bütün belgeler karşılaştırılarak seçilir,
  belge başına en çok 8 tane. Kendi etiketleriniz (dosya başındaki `tags:` ya da `etiketler:`, metindeki
  `#etiket`) korunur ve belgenin tamamına uygulanır.
- **Arama.** “türevi” yazınca türev ve türevin, “dagilim” yazınca dağılım da bulunur. Tek harfi yanlış
  bir sözcük düzeltilir: “integrl” yerine “integral” aranır. Notlarda hiç geçmeyen sözcükler ekranda
  yazar. Altyapısı SQLite FTS5'tir.
- **Özet.** En çok bilgi veren cümleler seçilir ama yeniden yazılmaz, bu yüzden özette notlarınızda
  olmayan bir bilgi bulunmaz. Akıcı bir metin isterseniz özeti bilgisayarınızdaki bir
  [Ollama](https://ollama.com) modeline yazdırabilirsiniz:
  `notdizin ozetle integral.pdf --ollama gemma3:4b`. Denemelerde `qwen3:4b` daha doğru yazdı, ama ekran
  kartı olmayan bir bilgisayarda uzun notlarda 10 dakikalık sınırı aşabilir. Geçerli kaynak göstermeyen
  cümleler atılır, yine de modelin yazdığını kaynağından denetleyin.

## Taranmış sayfalar ve el yazısı

Mac'te kurulum gerekmez, sistemin metin tanıması kullanılır. İlk kullanımda ve sistem önbelleğini
temizledikten sonra hazırlanması yarım dakika kadar sürebilir. El yazısını da okur ama sözcüklerin
yaklaşık üçte birini yanlış okuyabilir, formülleri çoğunlukla bozar. Windows ve Linux'ta
[tesseract](https://tesseract-ocr.github.io/tessdoc/Installation.html) programını Türkçe dil paketiyle
kurun. Slaytlardaki büyük resimlerin içindeki yazılar da okunur. Görüntüden okunan sayfalar tarama
raporunda ve `durum` çıktısında yazar, çünkü hatalı harfler olabilir.

## Hız ve doğruluk

Apple M4 işlemcili bir Mac'te:

| İş | Süre |
| --- | --- |
| 45 PDF, 3.791 sayfa: slaytlar, tezler, makaleler, çalışma kâğıtları (metin tanıma dâhil) | 26 sn |
| 4.234 sayfalık tek bir PDF | 50 sn |
| 121 kısa not (120 Markdown, 1 PDF) | 1 sn |
| Hiçbir dosya değişmemişse yeniden tarama | 0,1 sn |
| 45 PDF'lik klasörde bir arama (programın açılışı hariç) | 10–90 ms |

Arama, örnek notlarda 30 sorguyla ölçülür: çekimli, Türkçe harfsiz ve yanlış yazılmış sözcükler,
sorular, İngilizce terimler. Doğru bölüm sorguların %87'sinde ilk sırada, %93'ünde ilk üçtedir.
Aramayı ayarlamak için kullanılmayan 30 sorguluk ikinci bir kümede bu oranlar %87 ve %97 çıktı.
İndirdiğiniz depoda kendiniz ölçebilirsiniz: `uv run python tests/test_search_quality.py`

## Sınırlar

- **Eş anlamlı sözcükleri bilmez.** “şartlı ihtimal”, “koşullu olasılık” bölümünü bulmaz; Türkçe bir
  sorgu da İngilizce notu bulmaz.
- **Konuları anlamadan seçer.** Düzenli başlıkları olan notlarda sonuç iyidir. Makalelerde, sınav ve
  alıştırma kâğıtlarında, dil kitaplarında ve el yazısı taramalarda fazla genel ya da konu olmayan
  sözcükler de çıkar.
- **PDF'den çıkan karmaşık tablolar ve formüller bozulabilir.** Markdown notlardaki LaTeX formülleri
  ekranda kod olarak görünür.
- **Word ve PowerPoint dosyalarını okumaz,** tarama bunların adını yazar. Önce PDF olarak kaydedin.
  Parolalı PDF'ler de okunmaz.
- **iCloud'da olup bilgisayara inmemiş dosyalar okunmaz.** Tarama bunların adını yazar; Finder'da
  indirip yeniden tarayın.

## Gizlilik

- `web` sayfası yalnızca kendi bilgisayarınızdan açılır ve notlarınızı değiştiremez.
- Not metni ancak siz `--ollama` ile bir bulut modeli ya da `--ollama-url` ile başka bir bilgisayar
  seçerseniz dışarı gider. Nereye gideceği, gönderilmeden önce ekranda yazar.
- notdizin, not klasörünüzün dışında yalnızca `~/.notdizin.json` dosyasını bırakır: en son taradığınız
  klasörün yolu.

## Geliştirme

```bash
git clone https://github.com/Furkanhq/notdizin
cd notdizin
uv sync
uv run pytest
```

Testler Linux, macOS ve Windows'ta, Python 3.10 ve 3.14 ile çalışır.

## Lisans

[MIT](LICENSE)

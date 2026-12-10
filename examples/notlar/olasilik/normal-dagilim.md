---
title: Normal Dağılım ve Merkezi Limit Teoremi
tags: [normal dağılım, merkezi limit teoremi, istatistik]
---

# Normal Dağılım ve Merkezi Limit Teoremi

İST 202, 9. ve 10. hafta. Finalin yarısı buradan geliyormuş, z tablosu sınavda veriliyor ama formüller verilmiyor.

## Yoğunluk fonksiyonu ve özellikleri

Ortalaması $\mu$, varyansı $\sigma^2$ olan normal dağılım $X \sim N(\mu, \sigma^2)$ diye yazılır. Yoğunluk fonksiyonu:

$$
f(x) = \frac{1}{\sigma\sqrt{2\pi}}\, e^{-\frac{(x-\mu)^2}{2\sigma^2}}
$$

- Grafik çan biçimindedir ve $\mu$ etrafında simetriktir. Ortalama, medyan ve mod aynı noktadadır.
- $\mu$ eğriyi sağa sola kaydırır, $\sigma$ büyüdükçe eğri yayvanlaşır.
- Eğrinin altında kalan toplam alan 1'dir, olasılık demek alan demektir.
- Tek bir noktanın olasılığı sıfırdır. Bu yüzden $P(X \le a)$ ile $P(X < a)$ arasında fark yoktur.
- Bağımsız normal değişkenlerin toplamı da normaldir. Ortalamalar toplanır, **varyanslar** toplanır; standart sapmalar toplanmaz!

## 68-95-99,7 kuralı

| Aralık | Verinin payı |
|---|---|
| ortalama ± 1 standart sapma | yaklaşık %68,3 |
| ortalama ± 2 standart sapma | yaklaşık %95,4 |
| ortalama ± 3 standart sapma | yaklaşık %99,7 |

Tablosuz tahmin için çok işe yarıyor. Ortalama ± 3 standart sapmanın dışında kalan ölçüm binde üçten az beklenir, kalite kontrolde alarm sınırı bu yüzden orada.

## Standartlaştırma ve z tablosu

Her normal değişken, ortalaması 0 ve varyansı 1 olan standart normale çevrilebilir:

$$
Z = \frac{X - \mu}{\sigma}
$$

z değeri "ortalamadan kaç standart sapma uzaktayım" sorusunun cevabı. Tablo $\Phi(z) = P(Z \le z)$ değerini, yani soldaki alanı verir. Sık kullandıklarım:

| z | Φ(z) |
|---|---|
| 0,00 | 0,5000 |
| 1,00 | 0,8413 |
| 1,28 | 0,8997 |
| 1,645 | 0,9500 |
| 1,96 | 0,9750 |
| 2,33 | 0,9901 |
| 2,58 | 0,9951 |

Tabloyu kullanma sırası:

1. Önce değeri z'ye çevir, sonra tabloya bak.
2. Sağ kuyruk isteniyorsa 1'den çıkar: $P(Z > z) = 1 - \Phi(z)$.
3. Negatif z için simetri: $\Phi(-z) = 1 - \Phi(z)$.
4. Aralık için iki değeri çıkar: $P(a < Z < b) = \Phi(b) - \Phi(a)$.

### Çözümlü örnek: sınav notları

Notlar ortalaması 62, standart sapması 10 olan normal dağılıma uyuyor.

- 75'ten yüksek alanların oranı: z = (75 − 62) / 10 = 1,3 ve 1 − 0,9032 = 0,0968. Yaklaşık her on kişiden biri.
- En iyi %10'a girmek için gereken not: tabloda 0,90'a en yakın değer z = 1,28, buradan 62 + 1,28 · 10 = 74,8.

Python ile kontrol:

```python
from statistics import NormalDist

notlar = NormalDist(mu=62, sigma=10)
print(1 - notlar.cdf(75))    # 0.0968
print(notlar.inv_cdf(0.90))  # 74.8
```

## Merkezi limit teoremi

Central limit theorem (CLT). Ortalaması $\mu$, varyansı $\sigma^2$ ve sonlu olan **herhangi bir** dağılımdan çekilen $n$ bağımsız gözlemin ortalaması, $n$ büyüdükçe normal dağılıma yaklaşır:

$$
\bar{X} \approx N\left(\mu, \frac{\sigma^2}{n}\right)
$$

Teoremin gücü şurada: ham verinin normal olması gerekmiyor. Zar atışı da olsa, bekleme süresi de olsa ortalamalar çan eğrisine oturuyor.

- $\sigma / \sqrt{n}$ değerine **standart hata** (standard error) denir. Hatayı yarıya indirmek için örneklemi dört katına çıkarmak gerekir.
- $n \ge 30$ sadece pratik bir kural. Çok çarpık yığınlarda 30 yetmeyebilir; yığın zaten normalse küçük örneklem de olur.

Terim notu: hoca "yığın" diyor, kitap "ana kütle" yazıyor, internette "popülasyon" geçiyor, hepsi aynı şey. Veri yapılarındaki yığınla (stack) ilgisi yok.

### Çözümlü örnek: asansör

Asansör 16 kişilik, taşıma sınırı 1250 kg. Kişi ağırlığının ortalaması 72 kg, standart sapması 14 kg. Rastgele 16 kişinin sınırı aşma olasılığı?

- Toplam ağırlığın ortalaması: 16 · 72 = 1152 kg
- Toplam ağırlığın standart sapması: √16 · 14 = 56 kg (16 · 14 değil!)
- z = (1250 − 1152) / 56 = 1,75 ve 1 − 0,9599 = 0,0401

Dolu asansörde yaklaşık %4 ihtimalle sınır aşılır.

## Binom dağılımına normal yaklaşım

$X \sim B(n, p)$ için $np \ge 5$ ve $n(1-p) \ge 5$ ise binom dağılımı, ortalaması $np$ ve varyansı $np(1-p)$ olan normal dağılımla yaklaşık hesaplanabilir.

Kesikli bir dağılımı sürekli bir eğriyle yaklaştırdığımız için yarım birimlik **süreklilik düzeltmesi** (continuity correction) yapılır: "en az 60" yerine 59,5 alınır.

**Örnek:** 100 atışta en az 60 tura gelme olasılığı. Ortalama 50, standart sapma 5, z = (59,5 − 50) / 5 = 1,9 ve sonuç 1 − 0,9713 = 0,0287. Tam değer 0,0284, yaklaşım gayet iyi. Düzeltmeyi yapmasaydım 0,0228 bulacaktım.

## Güven aralığı

Standart sapma biliniyorken yığın ortalaması için %95 güven aralığı (confidence interval):

$$
\bar{x} \pm 1.96 \cdot \frac{\sigma}{\sqrt{n}}
$$

**Örnek:** n = 36, örneklem ortalaması 50, standart sapma 12 ise 50 ± 3,92, yani 46,08 ile 53,92 arası.

Yorumu sınavda soruyor:

- Yanlış: "Gerçek ortalama %95 olasılıkla bu aralıktadır."
- Doğru: "Aynı yöntemle çok sayıda aralık hesaplasak bunların yaklaşık %95'i gerçek ortalamayı içerir."

## Standart sapma bilinmiyorsa

Gerçekte yığının standart sapması neredeyse hiç bilinmez, yerine örneklemden hesaplanan $s$ konur. Bu tahmin de hata taşıdığı için normal yerine Student'ın **t dağılımı** kullanılır.

- Biçimi normale benzer ama kuyrukları daha kalındır, uç değerlere daha çok olasılık verir.
- Tek parametresi serbestlik derecesidir (degrees of freedom), burada $n - 1$.
- Örneklem büyüdükçe normal dağılıma yaklaşır. %95 güven için çarpan 10 gözlemde 2,262 iken çok büyük örneklemde 1,96'ya iner.

## Diğer derslerle bağlantı

- Biyolojide boy uzunluğu gibi çok genli özellikler toplumda yaklaşık normal dağılıyor. Sebebi yine merkezi limit teoremi: çok sayıda küçük etkinin toplamı.
- Her şey normal değil. Gelir dağılımı sağa çarpık, iki olay arasındaki bekleme süresi üstel dağılıma uyar.

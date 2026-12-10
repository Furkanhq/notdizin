Koşullu Olasılık ve Bayes Teoremi
=================================

İST 202, 3. ve 4. hafta. Bu konuyu ilk derste anlamamıştım, ağaç ve tablo çizince oturdu.

<!-- el yazısı notlarda eksik kalan yer: Bayes'in k parçalı genel hâli, kitaptan tamamla -->

## Koşullu olasılık

$B$ olayının gerçekleştiğini biliyorsak örnek uzay $B$'ye daralır:

$$
P(A \mid B) = \frac{P(A \cap B)}{P(B)}, \qquad P(B) > 0
$$

Aynı eşitlikten **çarpma kuralı** çıkar: $P(A \cap B) = P(B)\,P(A \mid B)$.

**Örnek:** İki zar atılıyor. Toplamın en az 10 olma olasılığı normalde 6/36 = 1/6. İlk zarın 5 geldiğini öğrenirsek ikinci zarın 5 ya da 6 olması yeter, olasılık 2/6 = 1/3 olur. Yeni bilgi olasılığı iki katına çıkardı.

## Bağımsız olaylar

$P(A \mid B) = P(A)$ ise $B$'yi bilmek $A$ hakkında bir şey söylemez, olaylar bağımsızdır. Eşdeğer tanım: $P(A \cap B) = P(A)\,P(B)$.

Bağımsız ile ayrık aynı şey değil, sınavda mutlaka tuzak olarak geliyor:

- **Ayrık** (mutually exclusive) olaylar birlikte gerçekleşemez, kesişimin olasılığı 0'dır.
- Olasılığı sıfırdan büyük iki ayrık olay bağımsız **olamaz**, çünkü biri gerçekleşince ötekinin olasılığı sıfıra iner.

**Örnek:** Birbirinden bağımsız iki yedek pompanın bozulma olasılıkları 0,1 ve 0,2 olsun. İkisinin birden bozulması 0,1 · 0,2 = 0,02, en az birinin çalışması 0,98.

## Olasılık ağacı

Art arda yapılan deneylerde ağaç çizmek en güvenli yol. Kural basit: dallar boyunca **çarp**, yollar arasında **topla**.

Torbada 5 kırmızı, 3 mavi top var, geri koymadan iki top çekiliyor:

```text
5/8 kırmızı ─┬─ 4/7 kırmızı   → 20/56
             └─ 3/7 mavi      → 15/56
3/8 mavi ────┬─ 5/7 kırmızı   → 15/56
             └─ 2/7 mavi      →  6/56
```

- İkisi de kırmızı: 20/56 = 5/14
- Farklı renkler: 15/56 + 15/56 = 15/28
- Kontrol: bütün yolların toplamı 56/56 olmalı.

Bu ağaç veri yapılarındaki ağaçla karışmasın. Burada kök deneyin başlangıcı, her yaprak da bir sonuç dizisi.

## Toplam olasılık kuralı

$B_1, \dots, B_k$ örnek uzayı örtüşmeden kaplıyorsa:

$$
P(A) = \sum_{i=1}^{k} P(A \mid B_i)\, P(B_i)
$$

**Örnek (fabrika):** Parçaların %60'ı A makinesinden, %40'ı B makinesinden çıkıyor. Hata oranları sırayla %2 ve %5. Rastgele bir parçanın hatalı olma olasılığı 0,60 · 0,02 + 0,40 · 0,05 = 0,032.

## Bayes teoremi

Sonuçtan sebebe gitmek için kullanılır:

$$
P(B \mid A) = \frac{P(A \mid B)\, P(B)}{P(A)}
$$

| Terim | Adı | Anlamı |
|---|---|---|
| P(B) | önsel (prior) | kanıtı görmeden önceki olasılık |
| P(A∣B) | olabilirlik (likelihood) | B doğruysa bu kanıtı görme olasılığı |
| P(B∣A) | sonsal (posterior) | kanıttan sonra güncellenen olasılık |

Fabrika örneğinin devamı: elimdeki parça hatalıysa B makinesinden gelmiş olma olasılığı 0,020 / 0,032 = 0,625. B üretimin yalnızca %40'ını yapıyor ama hatalı parçaların %62,5'i ondan geliyor.

### Çözümlü örnek: hastalık testi

Hastalık toplumda %1 oranında görülüyor. Test, hastaların %99'unu yakalıyor (duyarlılık, sensitivity) ve sağlamların %95'ine doğru biçimde negatif diyor (özgüllük, specificity). Testi pozitif çıkan biri ne olasılıkla hastadır?

Formül yerine 10.000 kişilik tablo çizmek çok daha kolay:

| | Test pozitif | Test negatif | Toplam |
|---|---|---|---|
| Hasta | 99 | 1 | 100 |
| Sağlam | 495 | 9405 | 9900 |
| Toplam | 594 | 9406 | 10000 |

99 / 594 ≈ 0,167. Yani pozitif çıkan altı kişiden yalnızca biri gerçekten hasta! Hastalık nadir olduğu için sağlam insanlardan gelen yanlış pozitifler (false positive) sayıca çok fazla. Bu hataya taban oranı yanılgısı (base rate fallacy) deniyor.

Birincisinden bağımsız ikinci bir test de pozitif gelirse önsel olasılık artık 1/6 alınır ve sonuç yaklaşık %80'e çıkar. Doktorların testi tekrarlatmasının sebebi bu.

### Çözümlü örnek: spam filtresi

Gelen postaların %40'ı spam olsun. "Bedava" kelimesi spam postaların %25'inde, normal postaların %1'inde geçsin. İçinde bu kelime geçen postanın spam olma olasılığı 0,100 / (0,100 + 0,006) ≈ 0,94. Naive Bayes sınıflandırıcısı aynı hesabı bütün kelimeler için, kelimeleri birbirinden bağımsız sayarak yapıyor.

## Monty Hall problemi

Üç kapı var, birinin arkasında araba, ikisinin arkasında keçi. Ben bir kapı seçiyorum. Arabanın yerini bilen sunucu, kalan kapılardan arkasında keçi olan birini açıyor ve "değiştirmek ister misin?" diye soruyor.

Değiştirmek kazanma olasılığını 1/3'ten 2/3'e çıkarır. İlk seçimim 2/3 olasılıkla keçidir ve bu durumda sunucu bana arabanın yerini fiilen göstermiş olur. İnanmayan simülasyonu çalıştırsın:

```python
import random

def oyna(degistir):
    araba, secim = random.randrange(3), random.randrange(3)
    acilan = next(k for k in range(3) if k not in (araba, secim))
    if degistir:
        secim = next(k for k in range(3) if k not in (secim, acilan))
    return secim == araba

deneme = 100_000
print(sum(oyna(True) for _ in range(deneme)) / deneme)  # yaklaşık 0.667
```

## Hangi soruda hangi formül

Soruyu okurken cümlenin kalıbına bakıyorum:

- "... bilindiğine göre", "... olduğu görülüyorsa" → koşullu olasılık, örnek uzayı daralt.
- "Rastgele seçilen bir parçanın hatalı olma olasılığı" ve birden fazla kaynak var → toplam olasılık kuralı.
- "Hatalı olduğu biliniyor, hangi makineden gelmiştir?" → sonuç verilmiş, sebep soruluyor, Bayes teoremi.
- "Art arda", "geri koymadan" → olasılık ağacı.
- "En az bir" → tersini hesapla, 1'den çıkar. Üç zar atışında en az bir 6 gelme olasılığı 1 − (5/6)³ = 91/216 ≈ 0,42.

## Sık yapılan hatalar

- $P(A \mid B)$ ile $P(B \mid A)$ değerlerini karıştırmak. Mahkemedeki adı savcı yanılgısı (prosecutor's fallacy): "Masum birinde bu DNA eşleşmesinin çıkma olasılığı milyonda bir" demek, "sanığın masum olma olasılığı milyonda bir" demek değildir.
- Bağımsızlığı kontrol etmeden olasılıkları çarpmak.
- Önsel olasılığı hiç hesaba katmamak.
- Geri koymadan çekilişte ikinci paydayı azaltmayı unutmak.

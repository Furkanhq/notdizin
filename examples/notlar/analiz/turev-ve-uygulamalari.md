# Türev ve Uygulamaları

MAT 101, 5.–7. hafta. Tahtaya yazılanlar artı kitaptan eklediğim örnekler. Vizede bu konudan iki soru geldi, finalde de kesin çıkar.

## Türevin tanımı

Bir $f$ fonksiyonunun $a$ noktasındaki türevi, fark oranının (difference quotient) limitidir:

$$
f'(a) = \lim_{h \to 0} \frac{f(a+h) - f(a)}{h}
$$

Bu limit varsa $f$ fonksiyonu $a$ noktasında **türevlenebilir** denir. Aynı sayının üç yorumu var:

- **Geometrik:** eğriye $(a, f(a))$ noktasında çizilen teğetin eğimi
- **Fiziksel:** konumun türevi anlık hız, hızın türevi ivme
- **Genel:** $f$'nin $x$'e göre anlık değişim oranı

Tanımdan en az bir hesap yapabilmek lazım, "limit tanımını kullanarak bulunuz" diye sorabiliyor. $f(x) = x^2$ için:

$$
f'(x) = \lim_{h \to 0} \frac{(x+h)^2 - x^2}{h} = \lim_{h \to 0} (2x + h) = 2x
$$

### Türevlenebilirlik ve süreklilik

Bir noktada türevi olan fonksiyon o noktada süreklidir. Tersi doğru değil: $f(x) = |x|$ sıfırda sürekli, ama soldan türev $-1$, sağdan türev $+1$ çıktığı için sıfırda türevi yok. Grafikte sivri köşe, sıçrama ya da dik teğet gördüğüm yerde türev aramıyorum.

## Türev alma kuralları

| Fonksiyon | Türevi |
|---|---|
| $x^n$ | $n x^{n-1}$ |
| $e^x$ | $e^x$ |
| $\ln x$ | $1/x$ |
| $\sin x$ | $\cos x$ |
| $\cos x$ | $-\sin x$ |
| $\tan x$ | $1/\cos^2 x$ |
| $\arctan x$ | $1/(1+x^2)$ |

Trigonometrik fonksiyonlarda "co" ile başlayanın (cos, cot) türevi eksi işaretli, böyle aklımda kalıyor.

- Çarpım kuralı: $(fg)' = f'g + fg'$
- Bölüm kuralı: $\left(\frac{f}{g}\right)' = \frac{f'g - fg'}{g^2}$ (önce payın türevi gelir, sırayı bozarsan işaret ters çıkar)

### Zincir kuralı

Bileşke fonksiyonun türevi (chain rule): dıştakinin türevi içi aynen kalarak yazılır, sonra içtekinin türeviyle çarpılır.

$$
(f \circ g)'(x) = f'(g(x)) \cdot g'(x)
$$

1. $y = (3x^2 + 1)^5$ ise $y' = 5(3x^2+1)^4 \cdot 6x = 30x(3x^2+1)^4$
2. $y = \sin(x^2)$ ise $y' = 2x\cos(x^2)$
3. $y = e^{-x^2/2}$ ise $y' = -x e^{-x^2/2}$

En sık yaptığım hata içteki fonksiyonun türeviyle çarpmayı unutmak.

### Kapalı türev

$y$ yalnız bırakılamıyorsa eşitliğin iki tarafının da $x$'e göre türevi alınır (implicit differentiation). $y$ içeren her terimden zincir kuralı gereği bir $y'$ çarpanı gelir.

**Örnek:** $x^2 + y^2 = 25$ çemberinin $(3, 4)$ noktasındaki teğeti.

$$
2x + 2y\,y' = 0 \;\Rightarrow\; y' = -\frac{x}{y} = -\frac{3}{4}
$$

Teğet doğrusu: $y - 4 = -\frac{3}{4}(x - 3)$.

## Ortalama değer teoremi

$f$ fonksiyonu $[a,b]$ aralığında sürekli, $(a,b)$ aralığında türevlenebilir ise öyle bir $c \in (a,b)$ vardır ki

$$
f'(c) = \frac{f(b) - f(a)}{b - a}
$$

Geometrik anlamı: uçları birleştiren kirişe paralel en az bir teğet bulunur. $f(a) = f(b)$ özel hâline **Rolle teoremi** denir, o zaman arada $f'(c) = 0$ olan bir nokta vardır.

Hocanın örneği aklımda kaldı: iki gişe arasındaki 120 km'yi tam 1 saatte alan sürücü, yolun bir anında mutlaka 120 km/sa hızla gitmiştir. Ortalama hız cezasının mantığı bu.

**Örnek:** $f(x) = x^2$ ve $[1, 3]$ için kirişin eğimi $(9-1)/2 = 4$. $2c = 4$ denkleminden $c = 2$.

Teoremin iki önemli sonucu:

- Bir aralıkta $f' > 0$ ise $f$ artan, $f' < 0$ ise azalandır.
- Bir aralıkta $f' = 0$ ise $f$ sabittir. İntegraldeki $+C$ buradan geliyor.

## Ekstremum problemleri

Yerel maksimum ve minimum ancak **kritik noktalarda** olabilir: $f'(x) = 0$ olan ya da türevin bulunmadığı noktalar. Kritik noktayı bulmak yetmez, ne olduğunu test etmek gerekir.

- **Birinci türev testi:** $f'$ işareti artıdan eksiye geçiyorsa yerel maksimum, eksiden artıya geçiyorsa yerel minimum.
- **İkinci türev testi:** $f'(c) = 0$ iken $f''(c) < 0$ ise maksimum, $f''(c) > 0$ ise minimum. $f''(c) = 0$ çıkarsa test sonuç vermez, birinci teste dönülür.
- Kapalı aralıkta mutlak maksimum aranıyorsa **uç noktalara da bakılır**.

### Çözümlü örnek: duvar kenarına bahçe

Elimde 100 m tel var, bir kenarı duvar olan dikdörtgen bir bahçe çevireceğim. Alan en çok kaç metrekare olur?

1. Duvara dik kenarlara $x$ dersem duvara paralel kenar $100 - 2x$ kalır.
2. $A(x) = x(100 - 2x) = 100x - 2x^2$, burada $0 \le x \le 50$.
3. $A'(x) = 100 - 4x = 0$ denkleminden $x = 25$.
4. $A''(x) = -4 < 0$, yani maksimum.
5. Kenarlar 25 m ve 50 m, alan 1250 metrekare.

Uçlarda $A(0) = A(50) = 0$ olduğu için bulduğumuz değer mutlak maksimum.

## Bükeylik ve büküm noktası

Grafik çizerken ikinci türev eğrinin hangi yöne büküldüğünü söyler:

- $f'' > 0$ olan aralıkta grafik yukarı bükeydir (çukur, su tutar).
- $f'' < 0$ olan aralıkta grafik aşağı bükeydir (tepe, su tutmaz).
- $f''$ işaretinin değiştiği nokta **büküm noktasıdır** (inflection point). Yalnızca $f'' = 0$ olması yetmez: $f(x) = x^4$ için $f''(0) = 0$ ama sıfırda büküm yok.

**Örnek:** $f(x) = x^3 - 3x$ için $f'(x) = 3x^2 - 3$ ve $f''(x) = 6x$. Yerel maksimum $(-1, 2)$, yerel minimum $(1, -2)$, büküm noktası $(0, 0)$.

Grafik sorusunda sıram hep aynı: tanım kümesi, eksenleri kesen noktalar, asimptotlar, birinci türev tablosu, ikinci türev tablosu, çizim.

## L'Hôpital kuralı

Limitte $\frac{0}{0}$ ya da $\frac{\infty}{\infty}$ belirsizliği çıkıyorsa payın ve paydanın türevi **ayrı ayrı** alınır. Bölüm kuralı uygulanmaz!

$$
\lim_{x \to a} \frac{f(x)}{g(x)} = \lim_{x \to a} \frac{f'(x)}{g'(x)} \quad \text{(sağdaki limit varsa)}
$$

- $\lim_{x \to 0} \frac{\sin x}{x} = \lim_{x \to 0} \frac{\cos x}{1} = 1$
- $\lim_{x \to 0} \frac{e^x - 1 - x}{x^2} = \lim_{x \to 0} \frac{e^x - 1}{2x} = \lim_{x \to 0} \frac{e^x}{2} = \frac{1}{2}$ (kural iki kez uygulandı)
- $0 \cdot \infty$ biçimindeki belirsizlik önce kesre çevrilir: $x \ln x = \frac{\ln x}{1/x}$, limiti $x \to 0^+$ için $0$.

> Dikkat: Belirsizlik yoksa kural kullanılmaz. $\lim_{x \to 0} \frac{\cos x}{x + 1}$ doğrudan 1'dir, türev alırsan yanlışlıkla 0 bulursun.

## Newton yöntemi

$f(x) = 0$ denkleminin kökünü teğetlerle yaklaşık bulma yolu (Newton-Raphson). Tahmin noktasında teğet çizilir, teğetin $x$ eksenini kestiği yer yeni tahmin olur:

$$
x_{n+1} = x_n - \frac{f(x_n)}{f'(x_n)}
$$

Karekök 2 için $f(x) = x^2 - 2$ ve $x_0 = 1$ alınca sırayla 1,5 sonra 1,41667 sonra 1,414216 geliyor. Üç adımda virgülden sonra beş basamak doğru.

```python
def newton(f, df, x, tol=1e-10, max_adim=50):
    for _ in range(max_adim):
        yeni = x - f(x) / df(x)
        if abs(yeni - x) < tol:
            return yeni
        x = yeni
    raise ValueError("yakınsamadı")
```

Türevin sıfıra çok yakın olduğu yerde yöntem çöker, kötü bir başlangıç değeri de ıraksamaya yol açabilir.

## Final öncesi yapılacaklar

- [x] Türev tablosunu ezberden yaz
- [x] Zincir kuralından on alıştırma
- [ ] Kapalı türevle teğet bulma, en az beş soru
- [ ] Geçen yılın final sorularını süre tutarak çöz

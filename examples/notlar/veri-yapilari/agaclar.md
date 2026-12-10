# Ağaçlar: İkili Arama Ağacı, AVL ve Heap

#veri-yapıları #ikili-arama-ağacı

Liste, yığın ve kuyruk doğrusal yapılardı (bkz. [[stacks-queues-hashing]]). Ağaç ise hiyerarşik: her düğümün bir ebeveyni, birden çok çocuğu olabiliyor. Dosya sistemi, HTML belgesi, şirket şeması hep ağaç.

## Temel kavramlar

- **Kök (root):** ebeveyni olmayan tek düğüm
- **Yaprak (leaf):** çocuğu olmayan düğüm
- **Derinlik:** düğümün köke uzaklığı, kökün derinliği 0
- **Yükseklik:** en derindeki yaprağın derinliği
- **Alt ağaç:** bir düğüm ve onun bütün torunları

İki bilgi sürekli lazım oluyor: $n$ düğümlü ağacın tam $n - 1$ kenarı vardır ve yüksekliği $h$ olan ikili ağaçta en fazla $2^{h+1} - 1$ düğüm bulunur.

## Ağaç dolaşma yöntemleri

Aşağıdaki ağaç için (50, 30, 70, 20, 40, 60, 80 sırasıyla eklendi):

```text
        50
      /    \
    30      70
   /  \    /  \
  20  40  60  80
```

| Yöntem | Sıra | Çıktı |
|---|---|---|
| Preorder | kök, sol, sağ | 50 30 20 40 70 60 80 |
| Inorder | sol, kök, sağ | 20 30 40 50 60 70 80 |
| Postorder | sol, sağ, kök | 20 40 30 60 80 70 50 |
| Level order | seviye seviye | 50 30 70 20 40 60 80 |

Ezberlemek yerine: ad, kökün ne zaman yazıldığını söylüyor. Inorder çıktısı ikili arama ağacında her zaman **sıralı** gelir, ağacın doğru kurulup kurulmadığını böyle kontrol ediyorum. Level order için kuyruk, diğer üçü için özyineleme yeterli.

## İkili arama ağacı

Binary search tree (BST). Kural: her düğümde sol alt ağaçtaki anahtarların hepsi düğümden küçük, sağ alt ağaçtakilerin hepsi büyüktür. Yalnızca doğrudan çocuklara bakmak yetmez, kural bütün alt ağaç için geçerli olmalı.

```python
class Dugum:
    def __init__(self, anahtar):
        self.anahtar = anahtar
        self.sol = None
        self.sag = None


def ekle(dugum, anahtar):
    if dugum is None:
        return Dugum(anahtar)
    if anahtar < dugum.anahtar:
        dugum.sol = ekle(dugum.sol, anahtar)
    elif anahtar > dugum.anahtar:
        dugum.sag = ekle(dugum.sag, anahtar)
    return dugum  # aynı anahtar ikinci kez eklenmez
```

Arama da aynı mantıkla her adımda bir alt ağacı eler. Anahtarlar karışık sırada gelirse yükseklik ortalama $O(\log n)$ olur. Sıralı veri eklenirse ağaç tek kola uzar, bağlı listeye döner ve arama $O(n)$ olur.

### Düğüm silme

Üç durum var:

1. **Yaprak:** doğrudan kaldırılır.
2. **Tek çocuklu düğüm:** çocuğu onun yerine geçer.
3. **İki çocuklu düğüm:** sağ alt ağacın en küçüğü (inorder successor) bulunur, değeri silinen düğümün yerine yazılır, sonra o küçük düğüm eski yerinden silinir. En küçük düğümün sol çocuğu olamayacağı için bu ikinci silme hep ilk iki duruma düşer.

Yukarıdaki ağaçtan 50 silinirse köke 60 gelir. Sol alt ağacın en büyüğünü (40) almak da doğru, hangisini kullandığını sınavda yaz.

## AVL ağacı

Kendini dengeleyen ikili arama ağacı. Her düğümde **denge faktörü** = sol yükseklik − sağ yükseklik yalnızca −1, 0 ya da 1 olabilir. Ekleme ya da silme bunu bozarsa döndürme (rotation) yapılır:

| Bozulma | Ne zaman | Çözüm |
|---|---|---|
| LL | sol çocuğun soluna ekleme | sağa döndür |
| RR | sağ çocuğun sağına ekleme | sola döndür |
| LR | sol çocuğun sağına ekleme | önce sola, sonra sağa |
| RL | sağ çocuğun soluna ekleme | önce sağa, sonra sola |

**Örnek:** 10, 20, 30 sırayla eklenince RR bozulması olur. Sola döndürünce 20 kök, 10 ve 30 onun çocukları olur.

Yükseklik en kötü durumda bile yaklaşık $1{,}44 \log_2 n$ ile sınırlı, yani arama her zaman $O(\log n)$. Bedeli: her düğümde yükseklik bilgisi tutmak ve eklemede ek iş. Kütüphanelerde daha çok kırmızı-siyah ağaç (red-black tree) kullanılıyor, dengesi daha gevşek ama daha az döndürme yapıyor.

## Heap ve öncelik kuyruğu

Heap, son seviyesi soldan doldurulan ikili ağaçtır. Min-heap'te her düğüm çocuklarından küçük ya da onlara eşittir, yani **en küçük eleman hep köktedir**. Türkçe kaynaklarda "yığın ağacı" ya da "öbek" diye geçiyor. Kardeşler arasında sıra yoktur, o yüzden heap içinde arama yapmak $O(n)$.

Boşluksuz dolduğu için düğüm nesnesi gerekmez, dizide tutulur. İndis 0'dan başlarsa $i$. elemanın çocukları $2i + 1$ ve $2i + 2$, ebeveyni $\lfloor (i-1)/2 \rfloor$.

- **Ekleme:** sona koy, ebeveyninden küçük olduğu sürece yukarı taşı. `[5, 9, 12, 20]` dizisine 7 eklenince `[5, 7, 12, 20, 9]` olur.
- **En küçüğü çıkarma:** kökü al, son elemanı köke koy, aşağı doğru yerine indir.
- **Heapify:** hazır bir diziyi heap'e çevirmek $O(n)$, tek tek eklemek $O(n \log n)$.

Öncelik kuyruğu (priority queue) geliş sırasına göre değil önceliğe göre eleman verir. Acil servisteki triyaj gibi. Genelde heap ile yazılır; Python'da `heapq` modülü var. Kullanıldığı yerler: Dijkstra'nın en kısa yol algoritması, Huffman kodlaması ve işletim sistemindeki [[surecler-ve-zamanlama|öncelikli zamanlama]].

## Karmaşıklık özeti

| Yapı | Arama | Ekleme | Silme |
|---|---|---|---|
| İkili arama ağacı (ortalama) | O(log n) | O(log n) | O(log n) |
| İkili arama ağacı (en kötü) | O(n) | O(n) | O(n) |
| AVL ağacı | O(log n) | O(log n) | O(log n) |
| Min-heap | O(n) | O(log n) | O(log n), yalnız kök |
| Sıralı dizi | O(log n) | O(n) | O(n) |

## Kendime sorular

- [ ] Verilen preorder ve inorder çıktısından ağacı çiz.
- [ ] 1'den 7'ye kadar sayılar AVL ağacına sırayla eklenirse kaç döndürme olur?
- [x] Heap sort neden ek bellek istemez?

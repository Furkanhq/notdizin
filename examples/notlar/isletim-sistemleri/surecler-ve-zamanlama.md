---
title: Süreçler ve CPU Zamanlama
etiketler:
  - süreç
  - zamanlama
  - kilitlenme
---

# Süreçler ve CPU Zamanlama

BİL 304, 3.–6. hafta. Bellek kısmı ayrı, hocanın slaytlarından çıkardığım `bellek-yonetimi.pdf` dosyasında.

## Süreç ve iş parçacığı

**Süreç (process)** çalışmakta olan programdır. Diskteki program pasif bir dosyadır, belleğe yüklenip çalışmaya başlayınca süreç olur. Her sürecin kendi adres uzayı ve bir **süreç denetim bloğu** (process control block, PCB) vardır. PCB'de şunlar durur:

- süreç numarası (PID) ve sürecin durumu
- program sayacı ve yazmaçlar (registers)
- öncelik ve kullanılan CPU süresi
- bellek bilgileri ve açık dosyaların listesi

**İş parçacığı (thread)** sürecin içindeki yürütme akışıdır. Aynı sürecin iş parçacıkları kodu, global veriyi ve öbeği paylaşır. Her birinin kendi yığını, program sayacı ve yazmaçları vardır.

| | Süreç | İş parçacığı |
|---|---|---|
| Adres uzayı | ayrı | ortak |
| Oluşturma maliyeti | yüksek | düşük |
| Haberleşme | IPC gerekir (pipe, soket, paylaşılan bellek) | ortak değişken yeter |
| Biri çökerse | diğer süreçler çalışmaya devam eder | genellikle bütün süreç kapanır |

Linux'ta `fork()` yeni süreç, `pthread_create()` yeni iş parçacığı açar. Tarayıcıların sekmeleri ayrı süreçlere dağıtmasının sebebi tablonun son satırı.

## Süreç durumları

1. **Yeni (new):** oluşturuluyor
2. **Hazır (ready):** çalışabilir, CPU sırası bekliyor
3. **Çalışıyor (running):** CPU'da
4. **Bekliyor (waiting):** giriş/çıkış gibi bir olayı bekliyor
5. **Sonlandı (terminated)**

Sık sorulan tuzak: bekleyen süreç, giriş/çıkış bitince doğrudan çalışmaya geçmez, önce hazır kuyruğuna döner. Tek çekirdekte aynı anda en çok bir süreç çalışıyor durumundadır.

## Bağlam değiştirme

CPU bir süreçten ötekine geçerken eskisinin yazmaçları PCB'sine kaydedilir, yenisininkiler yüklenir (context switch). Bu sürede yararlı iş yapılmaz, hepsi ek yüktür. Süreçler arası geçişte adres uzayı da değiştiği için TLB'deki çeviriler boşa gidebilir. Aynı sürecin iş parçacıkları arasında geçiş bu yüzden daha ucuzdur.

## CPU zamanlama algoritmaları

Karşılaştırma ölçütleri:

- **Bekleme süresi:** hazır kuyruğunda geçen toplam süre
- **Dönüş süresi (turnaround time):** gelişten bitişe kadar geçen süre
- **Yanıt süresi (response time):** gelişten ilk çalışmaya kadar geçen süre
- **İş hacmi (throughput):** birim zamanda biten süreç sayısı

Aşağıdaki örneklerde üç süreç de 0 anında P1, P2, P3 sırasıyla geliyor. CPU süreleri P1 = 20, P2 = 4, P3 = 3 ms.

### İlk gelen ilk çalışır

FCFS (first come, first served). Süreç kesilmeden sonuna kadar çalışır. Bekleme süreleri 0, 20 ve 24 ms, ortalama 14,7 ms. Uzun iş öne düşünce kısa işler arkasında birikir, buna **konvoy etkisi** deniyor.

### En kısa iş önce

SJF (shortest job first). Sıra P3, P2, P1 olur, bekleme süreleri 0, 3 ve 7 ms, ortalama 3,3 ms. Bütün süreçler aynı anda hazırsa ortalama bekleme süresini en aza indiren algoritma budur. Sorun şu: CPU süresi önceden bilinemez, geçmiş kullanıma bakılarak tahmin edilir. Kesintili sürümünün adı SRTF (shortest remaining time first).

### Round Robin

Her süreç sırayla en fazla bir zaman dilimi (quantum) kadar çalışır, bitmediyse kuyruğun sonuna geçer. Quantum 4 ms ise sıra şöyle: P1 (0–4), P2 (4–8), P3 (8–11), P1 (11–27). Bekleme süreleri P1 = 7, P2 = 4, P3 = 8 ms, ortalama 6,3 ms.

- Quantum çok büyük seçilirse algoritma FCFS'ye döner.
- Quantum çok küçük seçilirse zamanın çoğu bağlam değiştirmeye gider.
- Yanıt süresi kısa olduğu için etkileşimli sistemlere uygundur.

### Öncelikli zamanlama

Hazır süreçlerden önceliği en yüksek olan çalışır. Hazır kuyruğu pratikte bir öncelik kuyruğudur. Tehlikesi **açlık** (starvation): düşük öncelikli sürece hiç sıra gelmeyebilir. Çözümü **yaşlandırma** (aging), yani bekleyen sürecin önceliğini zamanla yükseltmek.

## Kritik bölge ve semafor

Birden fazla iş parçacığının ortak veriye eriştiği kod parçasına kritik bölge (critical section) denir. `sayac++` tek işlem gibi görünür ama oku, artır, yaz diye üç adımdır. İki iş parçacığı bu adımlarda iç içe geçerse artışlardan biri kaybolur. Sonucun kimin önce davrandığına bağlı olmasına **yarış durumu** (race condition) denir.

```c
pthread_mutex_t kilit = PTHREAD_MUTEX_INITIALIZER;
long sayac = 0;

void *artir(void *arg) {
    for (int i = 0; i < 1000000; i++) {
        pthread_mutex_lock(&kilit);
        sayac++;                      /* kritik bölge */
        pthread_mutex_unlock(&kilit);
    }
    return NULL;
}
```

- **Mutex:** tek anahtarlı kilit. Kim aldıysa o bırakır.
- **Semafor:** tamsayı sayaç. `wait` sayacı azaltır, sıfırsa çağıranı bekletir. `signal` sayacı artırır, bekleyen varsa uyandırır. Başlangıç değeri 5 olan semafor aynı anda en çok 5 iş parçacığını içeri alır, örneğin 5 bağlantılık veritabanı havuzu.

## Kilitlenme

Deadlock: iki ya da daha fazla süreç birbirinin elindeki kaynağı bekler, hiçbiri ilerleyemez. Dört koşulun **aynı anda** sağlanması gerekir:

1. **Karşılıklı dışlama:** kaynağı aynı anda tek süreç kullanabilir.
2. **Tut ve bekle:** süreç elindekini bırakmadan yeni kaynak ister.
3. **Geri alınamazlık:** kaynak sahibinden zorla alınamaz.
4. **Döngüsel bekleme:** P1, P2'yi; P2, P3'ü; P3 de P1'i bekler.

Koşullardan birini bozmak yeterli. En pratik yol kilitlere numara verip her yerde küçükten büyüğe doğru almak, böylece döngü oluşamaz.

Diğer yaklaşımlar:

- **Kaçınma:** Banker algoritması, isteği ancak sistem güvenli durumda kalacaksa karşılar.
- **Algılama ve kurtarma:** bekleme çizgesinde döngü aranır, bulunursa süreçlerden biri sonlandırılır.
- **Görmezden gelme:** masaüstü sistemlerin çoğu bunu yapar, kullanıcı donan programı kendisi kapatır.

> Vizede çıkan soru: "Dört koşul varsa kilitlenme kesin olur mu?" Hayır. Koşullar gerekli ama her durumda yeterli değil; aynı kaynaktan birden fazla örnek varsa döngü olsa bile sistem ilerleyebilir.

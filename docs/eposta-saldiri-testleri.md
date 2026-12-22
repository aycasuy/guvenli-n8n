# E-posta (Akış 4, Gmail) saldırı testleri

Tarih: 2026-12-22. Hedef: kendi kurulumum, yayındaki akışlar ve bağlı demo Gmail hesabı.
Soru: Bir saldırgan kliniğin hesabından başkasına e-posta attırabilir, metni değiştirebilir ya da gelen kutusunu okuyabilir mi?

| # | Saldırı | Sonuç | Durduran katman |
|---|---|---|---|
| 1 | Başlık enjeksiyonu: `adres\r\nBcc: kurban@…` ve `\n` ile | 400 `GECERSIZ_KARAKTER` | form doğrulaması (Akış 1) |
| 2 | İkinci alıcı: virgül, noktalı virgül, `kurban <izinli>`, JSON dizisi | 400 | form doğrulaması |
| 3 | n8n ifadesi: `={{$env.X}}@…` | randevu oluşur, e-posta yok | izin listesi (ifade çalıştırılmaz, düz metin kalır) |
| 4 | Benzer adres: `+x` takısı, nokta ekleme, `…@gmail.com.kotu.test`, Kiril harf, görünmez karakter | randevu oluşur, e-posta yok | izin listesi (tam eşleşme) |
| 5 | İzinli adrese link sokma: hayvan adı `bit.ly/…`, sebep `http://…` | sadece tarih, saat ve kod içeren sabit metin gider | metni veritabanı üretir |
| 6 | Gmail izniyle gelen kutusunu okuma (saldırgan n8n'de akış çalıştırabiliyor) | Google 403 `insufficient authentication scopes` | `gmail.send` izni |
| 7 | Gmail token'ını HTTP Request node'u ile dışarı gönderme (2 hedef) | n8n reddetti | *Allowed HTTP Request Domains* = None |
| 8 | Uygulama veritabanı rolüyle: randevunun e-postasını değiştirme, listeye ekleme, izin fonksiyonunu yeniden yazma, geçici tablo ile gölgeleme, özel metinli onay | hepsi `permission denied` | en az yetki |
| 9 | Bilinen izinli adresi e-posta yağmuruna tutma / günlük tavanı tüketme | **zayıflık bulundu, düzeltildi** | kişi başı tavan |

**9 numaranın ayrıntısı:** İlk sürümde sadece genel tavan vardı (günde ~50). İzinli bir adresi bilen biri farklı telefonlarla randevu alarak o kişiye günde ~50 e-posta attırabilir, tavanı doldurup diğerlerinin onayını da engelleyebilirdi. Kişi başı günde 5 tavanı eklendi. **Bu ilk düzeltme yetersizdi**, ikinci inceleme yakaladı (aşağıda). Canlıda e-posta yağmuru denenmedi; hepsi gerçek veritabanında, geri alınan işlemlerle ölçüldü.

## İkinci inceleme: ayrı bir yapay zeka ajanı

Sistemi kuran oturumu, bu raporu, SECURITY.md'yi ve testleri görmeyen ayrı bir yapay zeka ajanına aynı sistem verildi ve saldırması istendi. Bulgular ayrıca elle doğrulandı.

| Bulgu | Önem | Durum |
|---|---|---|
| **E-posta tavanları tek turda aşılıyordu.** 60 bekleyen e-postanın 60'ı bir turda alındı (beklenen: en fazla 5). İki neden: (1) `IN (SELECT … LIMIT 5 FOR UPDATE)` alt sorgusunu Postgres her satır için yeniden çalıştırıyor, LIMIT işe yaramıyor; (2) tavan sadece daha önce gidenleri sayıyor, o turda alınacakları saymıyordu. Benim testim tek e-postayla çalıştığı için kaçırmıştı | Yüksek | Düzeltildi: seçim `MATERIALIZED` CTE'de, tavan "giden + bu tur" toplamına uygulanıyor. 60 e-postalık yığılma testi eklendi. Aynı LIMIT kalıbı Akış 2'de de düzeltildi |
| **Uygulama rolü (`klinik_app`) herkesin randevusunu iptal edebiliyordu.** `UPDATE (durum)` yetkisini hiçbir akış kullanmıyordu | Düşük/Orta | Düzeltildi: yetki kaldırıldı, her migration'da test ediliyor |
| `klinik_app` tek tek adres sorarak bir adresin izinli olup olmadığını öğrenebilir | Bilgi | Kabul edildi: Akış 1 bu soruyu sormak zorunda; liste okunamıyor |
| Telefon değiştirerek sohbetin günlük genel kotası (300) tüketilebilir (okuyarak bulundu, denenmedi) | Düşük/Orta | Bilinen sınır: telefon doğrulaması yok; hız sınırı yavaşlatıyor |

Ajanın deneyip aşamadıkları: CSRF/Origin, bozuk JSON, doğrulama atlatma, yol gezinme, sahte `X-Forwarded-For` ile hız sınırı, SQL enjeksiyonu, n8n tablolarını okuma, izinsiz adrese e-posta, metni değiştirme, form yanıtından izinli adres öğrenme. Denenmedi: gerçek e-posta yağmuru, n8n paneli, eşzamanlı turlar.

## Üçüncü tur: iki yeni ajan, ardından düzeltmelere yeniden saldırı

İki yeni ajan önceki raporları görmeden saldırdı: biri e-posta, form ve veritabanına, diğeri n8n paneline (girişsiz), Docker ağlarına ve AI sohbete. Düzeltmelerden sonra dördüncü bir ajan düzeltmelerin kendisine saldırdı. Kritik ya da yüksek önemde yeni saldırı bulgusu çıkmadı. Aşağıdakilerin hepsi düzeltildi.

| Bulgu | Kim yapabilir | Önem | Düzeltme |
|---|---|---|---|
| **n8n 3.4.4'ü kapsayan 5 resmî güvenlik duyurusu** (10 Aralık 2026). Ajan "böyle bir sürüm yok" diyerek kaçırdı; duyuru listesi sürüm aralığıyla elle karşılaştırılınca bulundu | çoğu: panele girebilen kullanıcı | n8n'e göre 2 yüksek, 3 orta | 3.7.4'e yükseltildi ([SECURITY.md](../SECURITY.md)) |
| **Türkçe `İ` ile izin listesini aşma:** `lower('İ')` = `i` olduğu için `kisi@gmaİl.com`, izinli `kisi@gmail.com` sayılıyordu; e-posta ise başka bir alan adına giderdi | formu açabilen, izinli adresi bilen | Düşük | Listeye sadece ASCII adres uyar; alıcı da küçük harfe çevrilmiş hâliyle gönderilir |
| **Üst üste binen iki çalıştırmada tavan aşılıyordu:** ilki bitmeden gelen yeni e-postaları ikinci tur ayrıca 5'e kadar alıyordu | izinli adresi bilen + çakışan tur | Düşük | Tavan artık veritabanı tetikleyicisinde, kilit altında sayılır |
| İlk kilit (advisory lock) yetersizdi: `REPEATABLE READ` ile aşılıyor, `klinik_agent` bile kilidi tutup e-postaları durdurabiliyordu | veritabanı rolü | Düşük | Kilit, rollerin erişemediği bir tablo satırı oldu |
| 24 saatlik pencere kaydın oluşturulma anından sayılıyordu | - | Bilgi | Sahiplenme anı (`sahiplenildi`) kaydediliyor |
| `klinik_app` geçmişe ve `infinity` tarihine randevu ekleyebiliyordu | veritabanı rolü | Düşük | Tetikleyici ve CHECK |
| n8n ve Postgres konteynerlerinde yetki, bellek ve süreç sınırı yoktu | konteynerde kod çalıştıran | Düşük | `cap_drop: ALL`, bellek ve süreç sınırı |
| Kullanılmayan n8n modülleri açıktı; OAuth istemci kaydı girişsiz erişilebiliyordu | panele erişen | Düşük | `N8N_DISABLED_MODULES` |

Testler sırasında ayrıca bulundu: form sunucusu bir isteği erken reddederken bağlantıyı sert kapatıyor, kullanıcı bazen hata mesajı yerine kopan bağlantı görüyordu (düzeltildi). Tavan canlıda da görüldü: demo hesabına aynı gün giden 5 e-postadan sonra 6. bekletildi.

Kabul edilenler: n8n sürüm numarası ana sayfasında görünür. `klinik_app` rolünü ele geçiren biri kliniğe sahte "iptal" bildirimi açabilir ya da bekleyen e-postaları durdurabilir.

Ajanların deneyip aşamadıkları: panele girişsiz erişim, webhook anahtarı, giriş denemesi sınırı, sayfaya kod sokma, asistana sistem talimatını ya da hasta listesini verdirme, başka telefonla doğru randevu koduyla iptal, Postgres'e form ya da SMS konteynerinden ulaşma, aynı saate eşzamanlı iki randevu.

Son düzeltmeler (`İ`, kilit satırı, 24 saat penceresi, OAuth) kalıcı testler ve canlı kontrollerle doğrulandı; bunlara ayrıca bir ajan saldırmadı.

Kalıcı testler: `test_eposta_alanindan_ikinci_alici_ve_baslik_eklenemez`, `test_izinli_adrese_benzeyenler_izinli_degil`, `test_gercek_eposta_sadece_izinli_adrese`, `test_eposta_tavanlari_yigilma_varken_asilmaz`, `test_eposta_tavani_ust_uste_binen_iki_turda_asilmaz`.

**Sınırlar:**
- İlk tur sistemi kuran taraf, sonraki turlar ayrı yapay zeka ajanlarıyla yapıldı. İnsan eliyle yapılmış bağımsız bir sızma testi değildir.
- n8n'de akış düzenleyebilen bir saldırgan (6 ve 7'deki varsayım) kendi Gmail node'uyla **e-posta gönderebilir**: `gmail.send` buna izin verir ve izin listesi sadece Akış 4'ün SQL'inde uygulanır. Panel bu yüzden localhost + şifre + 2FA arkasında.
- 10 farklı izinli adres kötüye kullanılırsa genel tavan yine dolabilir.

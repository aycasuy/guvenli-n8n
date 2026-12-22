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

Kalıcı testler: `test_eposta_alanindan_ikinci_alici_ve_baslik_eklenemez`, `test_izinli_adrese_benzeyenler_izinli_degil`, `test_gercek_eposta_sadece_izinli_adrese`, `test_eposta_tavanlari_yigilma_varken_asilmaz`.

**Sınırlar:**
- İlk tur sistemi kuran taraf, ikinci tur ayrı bir yapay zeka ajanı tarafından yapıldı. İnsan eliyle yapılmış bağımsız bir sızma testi değildir.
- n8n'de akış düzenleyebilen bir saldırgan (6 ve 7'deki varsayım) kendi Gmail node'uyla **e-posta gönderebilir**: `gmail.send` buna izin verir ve izin listesi sadece Akış 4'ün SQL'inde uygulanır. Panel bu yüzden localhost + şifre + 2FA arkasında.
- 10 farklı izinli adres kötüye kullanılırsa genel tavan yine dolabilir.

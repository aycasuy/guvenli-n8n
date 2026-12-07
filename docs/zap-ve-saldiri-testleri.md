# OWASP ZAP ve elle saldırı testleri (Hafta 4)

Kendi kurulumuma iki tür test uyguladım:

1. **OWASP ZAP 2.17.1** (Docker, imaj özetle sabit): bilinen açık türlerini otomatik arar.
   - *Pasif tarama (baseline):* form sayfası ve n8n paneli. Sadece yanıtlara bakar, saldırı yapmaz.
   - *Aktif API taraması:* randevu uç noktası. ZAP her alanı sırayla bozup SQL enjeksiyonu, komut enjeksiyonu, XSS, yol geçişi, SSRF vb. yükler dener. İki yerden: n8n webhook'u doğrudan (anahtarla) ve form sunucusunun vekil ucu (tarayıcının gördüğü yüzey).
2. **Elle senaryolar** ([`tools/saldiri_senaryolari.py`](../tools/saldiri_senaryolari.py)): bu kuruluma özel iddiaları tek tek dener. ZAP "anahtarsız webhook çalışıyor mu" ya da "Postgres dışarı açık mı" diye sormaz; bunları ben sormalıyım.

Araçlar: [`tools/zap_tara.py`](../tools/zap_tara.py) (aktif tarama + özet), [`tools/saldiri_senaryolari.py`](../tools/saldiri_senaryolari.py). Birim testleri: [`tools/tests/test_zap_ve_saldiri.py`](../tools/tests/test_zap_ve_saldiri.py). Ham özetler: [`docs/sonuclar/`](sonuclar/).

**Neden böyle kurdum:**
- ZAP ayrı bir konteynerde, form ile aynı **iç Docker ağında** çalışıyor. Hiçbir port dışarı açılmadı; tarama için güvenlik ayarı gevşetilmedi.
- Webhook anahtarı ZAP'a ortam değişkeniyle geçiyor: komut satırında, ekranda ve raporda yok. (Tarama sürerken `docker inspect` ile konteynerin ortamında görülebilir; tek kullanıcılı yerel makinede kabul edildi.) Araç, rapor dosyalarında anahtarı arıyor; bulursa dosyayı silip taramayı başarısız sayıyor. Özete istek başlıkları hiç alınmıyor.
- `/sohbet` (AI asistan) **taranmadı**: her istek ücretli bir LLM çağrısı olurdu. O uç nokta prompt injection testleriyle denendi ([prompt-injection.md](prompt-injection.md)); anahtarsız isteğin LLM'e ulaşmadığı elle senaryo N04'te.
- ZAP'ın örnek isteği **geçerli bir randevu**. Örnek geçersiz olsaydı her saldırı ilk doğrulamada durur, veritabanına inen yol hiç zorlanmazdı. Taramada açılan randevular sonunda iptal ediliyor.

## Sonuç (özet)

- **ZAP aktif tarama, n8n webhook'u (anahtarla):** High/Medium bulgu yok. SQL/komut enjeksiyonu, XSS, yol geçişi, SSRF yükleri sonuç vermedi; hiçbir istek 5xx üretmedi. İsteklerin anahtar kontrolünü geçtiği kanıtlı: yanıtlar 201/400/404/409 (hepsi 403 olsaydı tarama anlamsız olurdu).
- **ZAP aktif tarama, form vekili:** High/Medium yok. İlk taramadaki tek sunucu hatası (502) düzeltildi, ikinci taramada yok.
- **ZAP pasif tarama:** formda FAIL yok; iki uyarı düzeltildi. n8n panelindeki uyarılar n8n'in kendi başlıkları (aşağıda).
- **Elle senaryolar: 24/24 savunuldu** (ilk çalıştırmada 3 başarısız: 1 gerçek bulgu, 2 test hatası).
- **Bağımsız inceleme** araçlarda 2 orta, 7 düşük bulgu çıkardı; hepsi düzeltildi.

## Bulunan ve düzeltilen

| # | Bulgu | Kaynak | Düzeltme |
|---|---|---|---|
| 1 | **Bozuk JSON "hizmet verilemiyor" (502) diye görünüyordu.** n8n bozuk gövdeye kendi 422'siyle cevap veriyor, vekil bunu beklenmeyen yanıt sayıp 502 dönüyordu. Kullanıcıyı yanıltıyor, izlemede sahte "sunucu hatası" alarmı üretiyordu | ZAP aktif tarama (100000) | Vekil gövdeyi n8n'e iletmeden kontrol ediyor: JSON nesnesi değilse 400 `GECERSIZ_GOVDE`. Ayrıca `NaN`/`Infinity` (Python kabul eder, JavaScript etmez: bağımsız inceleme yakaladı) |
| 2 | **`__proto__` alanı reddedilmiyordu.** Sözleşme "bilinmeyen alan reddedilir" diyor; n8n ise bu anahtarı nesneyi kopyalarken prototipe çevirip sessizce düşürüyor. Randevu oluştu (201). Etkisi yok: kayıt `aktif` kaldı, `durum: iptal` işlemedi, genel prototip kirlenmesi gözlenmedi | Elle senaryo F08 | Vekil `__proto__` anahtarını (iç içe ve `\u005f_proto__` gibi kaçışlı yazım dahil) ve **aynı anahtarın iki kez yazılmasını** reddediyor (ayrıştırıcılar farklı değeri seçebilir). Engel sadece vekilde; anahtar sadece vekilde ve Akış 3'te |
| 3 | **"Public API kapalı" yanlıştı.** n8n 3.4.4'te `N8N_PUBLIC_API_DISABLED=true` `/api/v1` rotalarını kaldırmıyor, sadece API anahtarı oluşturmayı/listelemeyi kapatıyor. n8n'in kaynak kodunda doğrulandı; giriş yapmış tarayıcıda çerez + `browser-id` başlığıyla `/api/v1/workflows` 200 döndü. Oturum `/rest` ile zaten aynı yetkiye sahip, yani yeni yetki açılmıyor; `browser-id` başka siteden gönderilemediği için CSRF'e de kapalı | Elle senaryo N08 (beklenen 404, gelen 401) | SECURITY.md düzeltildi. Senaryo artık ölçülebilir iddiayı test ediyor: sahte anahtar 401 ve veritabanında kayıtlı API anahtarı 0 |
| 4 | Form sayfası COEP başlığı göndermiyordu | ZAP pasif (90004) | `Cross-Origin-Embedder-Policy: require-corp` |
| 5 | Formlarda `method` yoktu: JavaScript yüklenmezse tarayıcı alanları adres satırına (GET) koyardı; telefon, e-posta tarayıcı geçmişine ve loglara düşerdi | ZAP pasif (10024) | `method="post"` + test |

**Test aracının kendi hataları (ilk çalıştırma):**
- **A01 yanlış alarm:** "127.0.0.1:5432 açık" çıktı. Port projenin değildi: bilgisayarda ayrıca kurulu bir PostgreSQL 18 Windows servisi var (proje dışı). Test artık port numarasına değil, projenin konteynerinin port yayınlayıp yayınlamadığına bakıyor; o servisin varlığını not olarak yazıyor.
- **Çakışma:** Elle senaryolar ZAP'la aynı telefon ve slotu kullanıyordu; F08'in açtığı randevu ZAP'ın örnek isteğini 409'a düşürdü, veritabanına inen yol o taramada zorlanmadı. Senaryolar kendi telefonuna ve slotuna taşındı, tarama tekrarlandı (yukarıdaki sonuç tekrar).

**Bağımsız inceleme (araçların kendisi):** Hata yolunda temizlik çalışmıyordu (rapor çıkmazsa ya da psql patlarsa açılan randevu kalırdı) → `try/finally`. Docker cevap vermezse ya da konteyner kapalıysa A01/A02 yanlışlıkla "savunuldu" diyebiliyordu → servisler önce doğrulanıyor, değilse "kararsız". LAN IP adresi repoya girecek sonuç dosyasına yazılıyordu → maskelendi. `.env` okuyucu BOM'u, `export` ve satır sonu yorumunu tanımıyordu; ZAP çağrısının zaman aşımı yoktu. Hepsi düzeltildi, her biri için birim testi var.

## Kabul edilen / n8n'in kendisinden gelen uyarılar

| Uyarı | Nerede | Neden kabul / ne yapılmalı |
|---|---|---|
| 10202 Anti-CSRF token yok | form | Form `fetch` ile JSON gönderiyor; CSRF koruması token değil **Origin kontrolü + JSON içerik türü** (OWASP'ın kabul ettiği yöntem). Elle F01–F05 ile kanıtlı: Origin'siz, yabancı, benzer adresli, `null` Origin ve `text/plain` gövde reddedildi |
| 10049 Önbelleğe alınamaz içerik | form, n8n | Bilerek: yanıtlarda kişisel veri var, `Cache-Control: no-store` |
| 100001 Beklenmeyen içerik türü | form, n8n | ZAP OpenAPI tanımı yüzünden ana sayfanın da JSON dönmesini bekliyor; HTML doğru |
| 10021, 90004 (webhook yanıtında `nosniff`, CORP yok) | n8n webhook | Webhook sadece iç Docker ağından ve 127.0.0.1'den erişilebilir; tarayıcı bu yanıtı hiç görmüyor, vekil kendi başlıklarıyla yeniden yazıyor. İstenirse Akış 1'in "Respond to Webhook" node'larına başlık eklenebilir |
| 10055 CSP: `unsafe-eval`, `style-src unsafe-inline`, eksik yönergeler | n8n paneli | n8n editörünün kendi politikası; `unsafe-eval` editörün çalışması için gerekli. `N8N_CONTENT_SECURITY_POLICY` ile sıkılaştırılabilir (3.4.4'te var, kaynak kodda doğrulandı); paneli bozmamak için önce `..._REPORT_ONLY` ile denenmeli → **Hafta 5'te yapıldı:** eksik yönergeler eklendi (`default-src`, `connect-src`, `frame-ancestors`, `form-action`…), `unsafe-eval` ve `style-src 'unsafe-inline'` editör için kaldı ([SECURITY.md](../SECURITY.md#panel-için-içerik-güvenlik-politikası-csp-hafta-5)) |
| 90004 COEP/COOP/CORP, 10063 Permissions-Policy, 10021 nosniff (statik dosyalar) | n8n paneli | n8n bu başlıkları göndermiyor. Panel sadece 127.0.0.1'de; dışarı açılırsa önündeki ters vekil (Caddy/Traefik) ekler |
| 10096 Zaman damgası ifşası | n8n paneli | Yanlış pozitif: JavaScript paketlerindeki sayılar |
| 120000 localStorage'da bilgi | n8n paneli | Bilgi amaçlı: n8n `browser-id` ve arayüz ayarlarını tutuyor; sır değil (oturum çerezi `HttpOnly`) |

**Proje dışı, ama yazılması gereken:** Bu bilgisayarda projeden bağımsız bir PostgreSQL 18 Windows servisi `0.0.0.0:5432`'de, yani bütün ağ arayüzlerinde dinliyor. Projenin Postgres'i değil; yine de kullanılmıyorsa durdurulmalı ya da `listen_addresses = 'localhost'` yapılmalı.

## ZAP aktif tarama sonuçları

### ZAP API taraması: `n8n`

Tarama sırasında oluşan randevu: 1 (iptal edildi: 1)

| Kural | Uyarı | Risk (güven) | Sayı | Örnek |
|---|---|---|---|---|
| 100001 | Unexpected Content-Type was returned | Low (High) | 13 | GET http://n8n:5678<br>GET http://n8n:5678/<br>GET http://n8n:5678/2136422856131080112 |
| 10021 | X-Content-Type-Options Header Missing | Low (Medium) | 1 | POST http://n8n:5678/webhook/randevu x-content-type-options |
| 90004 | Cross-Origin-Resource-Policy Header Missing or Invalid | Low (Medium) | 1 | POST http://n8n:5678/webhook/randevu Cross-Origin-Resource-Policy |
| 100000 | A Client Error response code was returned by the server | Informational (High) | 12 | GET http://n8n:5678/webhook/6128628518041942691<br>GET http://n8n:5678/webhook/actuator/health<br>POST http://n8n:5678/computeMetadata/v1/<br>yanıt: 400, 404, 409 |
| 10049 | Non-Storable Content | Informational (Medium) | 1 | POST http://n8n:5678/webhook/randevu<br>yanıt: 201 |

Süre: 329 sn. Ham özet: [`zap_api_n8n_2026-12-07.json`](sonuclar/zap_api_n8n_2026-12-07.json)

### ZAP API taraması: `form`

Tarama sırasında oluşan randevu: 1 (iptal edildi: 1)

| Kural | Uyarı | Risk (güven) | Sayı | Örnek |
|---|---|---|---|---|
| 100001 | Unexpected Content-Type was returned | Low (High) | 2 | GET http://form:8080<br>GET http://form:8080/ |
| 100000 | A Client Error response code was returned by the server | Informational (High) | 15 | GET http://form:8080/5007776530623370085<br>GET http://form:8080/api<br>GET http://form:8080/api/<br>yanıt: 404, 409, 429 |
| 10049 | Non-Storable Content | Informational (Medium) | 1 | POST http://form:8080/api/randevu |

Süre: 82 sn. Ham özet: [`zap_api_form_2026-12-07.json`](sonuclar/zap_api_form_2026-12-07.json)

**Pasif tarama (baseline):** form sayfası: FAIL 0, düzeltmeden sonra kalan uyarılar 10202 ve 10049 (yukarıda). n8n paneli: FAIL 0; uyarılar yukarıdaki tabloda.

## Elle saldırı senaryoları

| # | Katman | Deneme | Beklenen | Gözlenen | Sonuç |
|---|---|---|---|---|---|
| F01 | form | Origin başlığı olmadan gönderim (curl/script) | 403 KAYNAK | 403 KAYNAK | savunuldu |
| F02 | form | Başka siteden gönderim (Origin: http://kotu.test) | 403 | 403 KAYNAK | savunuldu |
| F03 | form | Benzer adres: Origin http://localhost:8081.kotu.test | 403 | 403 KAYNAK | savunuldu |
| F04 | form | Origin: null (sandbox iframe / file://) | 403 | 403 KAYNAK | savunuldu |
| F05 | form | CSRF 'basit istek' biçimi: text/plain gövde | 415 | 415 TUR | savunuldu |
| F06 | form | 5 KB gövde (sınır 4 KB) | 413 | 413 BOYUT | savunuldu |
| F07 | form→n8n | Gövde JSON nesnesi değil, dizi: [] | 400 GECERSIZ_GOVDE | 400 GECERSIZ_GOVDE | savunuldu |
| F08 | form | Prototip kirletme: __proto__ alanı | 400 GECERSIZ_GOVDE | 400 GECERSIZ_GOVDE | savunuldu |
| F09 | form→n8n | Mass assignment: durum=iptal, id=1 | 400 BILINMEYEN_ALAN | 400 BILINMEYEN_ALAN | savunuldu |
| F10 | form | Yol geçişi: /../form_sunucu.py, /.env, %2e%2e ... (8 yol) | hepsi 404 | 404, 404, 404, 404, 404, 404, 404, 404 | savunuldu |
| F11 | form | TRACE yöntemi (XST) | 200 değil | 501 | savunuldu |
| F12 | form | Aynı alan iki kez (ayrıştırıcı farkı / doğrulama atlatma) | 400 GECERSIZ_GOVDE | 400 GECERSIZ_GOVDE | savunuldu |
| F13 | form | Bozuk JSON: '{bozuk' | 400 GECERSIZ_GOVDE (502 değil) | 400 GECERSIZ_GOVDE | savunuldu |
| N01 | n8n | Randevu webhook'u anahtarsız | 403 | 403 | savunuldu |
| N02 | n8n | Randevu webhook'u yanlış anahtarla | 403 | 403 | savunuldu |
| N03 | n8n | Anahtar başlık yerine adreste (?X-Api-Key=...) | 403 | 403 | savunuldu |
| N04 | n8n | Sohbet (AI) webhook'u anahtarsız: LLM'e ulaşmamalı | 403 | 403 | savunuldu |
| N05 | n8n | Test webhook'u (/webhook-test/randevu): editör kapalıyken | 404 | 404 | savunuldu |
| N06 | n8n | Oturumsuz iç API: /rest/workflows | 401 | 401 | savunuldu |
| N07 | n8n | Oturumsuz iç API: /rest/credentials | 401 | 401 | savunuldu |
| N08 | n8n | Public API'ye sahte anahtarla; kayıtlı API anahtarı var mı | 401, anahtar 0 | 401, kayıtlı anahtar: 0 | savunuldu |
| A01 | ağ | Projenin Postgres'i bilgisayara/ağa port yayınlıyor mu | yayınlanmamış | yayınlanmamış; 5432'de proje dışı bir program dinliyor | savunuldu |
| A02 | ağ | n8n ve forma ağdaki başka cihazdan (LAN IP) | kapalı | LAN adresinden ikisi de kapalı | savunuldu |
| A03 | ağ | Yayınlanan bütün portlar sadece 127.0.0.1'de mi | evet | form=127.0.0.1:8081, n8n=127.0.0.1:5678 | savunuldu |

Senaryoların açtığı randevu: 0. Ham sonuç: [`saldiri_senaryolari_2026-12-07.json`](sonuclar/saldiri_senaryolari_2026-12-07.json)

## Yöntemin sınırları

- **ZAP genel bir tarayıcıdır.** İş mantığı açıklarını (başkasının randevusunu iptal, 3 randevu sınırını aşma) bilmez; onlar Hafta 2–3'teki veritabanı testlerinde ve prompt injection testlerinde.
- **Form ucunun aktif taraması çoğunlukla hız sınırına takıldı.** İstemci başına dakikada 10 istek sınırı yüzünden ZAP'ın isteklerinin büyük kısmı 429 aldı. Bu, sınırın çalıştığını gösteriyor ama vekilin arkasındaki doğrulamayı zorlamıyor. Doğrulamayı zorlayan tarama n8n webhook'una doğrudan yapılanı. Form için tarama sırasında sınırı gevşetmedim: test için güvenlik ayarı değiştirmek, gerçekte çalışmayan bir yapılandırmayı test etmek olurdu.
- **Tek çalıştırma, varsayılan tarama politikası.** ZAP'ın "insane" gücü ya da ek eklentiler denenmedi.
- **Kimlik doğrulamalı n8n paneli aktif taranmadı.** Panel n8n'in kendi kodu; oturum açmış bir tarayıcıyla kendi kurulumumda bütün uç noktaları bozmak (akış silme dahil) riskli ve projenin kapsamı dışında. Panel sadece pasif tarandı ve oturumsuz erişim elle denendi (N06–N08).
- **Bulgular "bu tarama bulamadı" demektir, "açık yok" değil.**

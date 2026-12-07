# Güvenlik Notları (taslak, Hafta 1)

Bu belge, kurulumda alınan her önlemin **hangi riski** azalttığını açıklar.
Ayar adları ve varsayılanları n8n'in resmi dokümanından doğrulandı (2026-12-06, n8n **3.4.4**).

> Kapsam: tek kişilik, yerel (localhost) bir demo kurulumu. İnternete açık bir üretim sistemi için
> ek önlemler gerekir (HTTPS, reverse proxy, WAF, yedekleme, izleme). Bkz. "Bilinen sınırlar".

## Tehdit modeli (kısa)

| Saldırgan | Ne isteyebilir | Ana savunma |
|---|---|---|
| İnternetten kimliği doğrulanmamış kişi | Form/webhook açığıyla dosya okuma, oturum sahteleme, RCE (Ni8mare) | Panel internete kapalı, güncel sürüm, webhook kimlik doğrulama (Hafta 2) |
| Akış düzenleme yetkisi olan kullanıcı | İfade (expression) sandbox kaçışı ile sunucuda kod çalıştırma | Güncel sürüm, tek güvenilir kullanıcı, riskli node'lar kapalı, env erişimi kapalı |
| Sızdırılmış repo / yanlış commit | Şifre, şifreleme anahtarı | `.env` git dışında, Gitleaks (yerel + CI) |
| Ele geçirilmiş n8n süreci | Veritabanının tamamı, diğer sistemler | n8n DB'ye superuser olmadan bağlanır, Postgres dış ağa kapalı, `no-new-privileges` |

## 2025–2026 n8n açıkları → önlemler

| Açık | CVSS | Ön koşul | Düzeltildiği sürüm | Bu kurulumdaki önlem |
|---|---|---|---|---|
| **CVE-2026-21858 "Ni8mare"**: Form webhook'unda Content-Type karışıklığı ile sunucudaki dosyaları okuma; araştırmacılar bunu admin oturumu sahteleme ve komut çalıştırmaya zincirledi | 10.0 | **Kimlik doğrulama yok**; ağdan erişilebilen ve dosya işleyen bir Form akışı | 1.121.0 | 3.4.4 kullanılıyor; port sadece `127.0.0.1`; `executeCommand`/`readWriteFile`/`localFileTrigger` kapalı (zincirin son halkaları); `N8N_BLOCK_FILE_ACCESS_TO_N8N_FILES=true` |
| **CVE-2025-68613**: İfade değerlendirmesinde yetersiz izolasyon ile n8n süreci yetkisinde kod çalıştırma (CISA KEV listesinde) | 8.8 (NVD) / 9.9 (GitHub) | Akış oluşturma/düzenleme yetkisi | 1.120.4 / 1.121.1 / 1.122.0 | Güncel sürüm; tek kullanıcı (sahip); env erişimi kapalı |
| **CVE-2026-25049**: 68613 yamasının **atlatılması**; ifadelerle sistem komutu çalıştırma | 9.9 | Akış düzenleme yetkisi | 1.123.17 / 2.5.2 | Güncel sürüm; aynı yetki kısıtı |
| **CVE-2025-68668**: Python Code node (Pyodide) sandbox kaçışı | 9.9 | Akış düzenleme yetkisi | 2.0.0 | Güncel sürüm (2.0+ ile task runner tabanlı sandbox varsayılan) |
| **CVE-2026-21877**: Git node ile keyfi dosya yazma ile RCE | 9.9 | Kimliği doğrulanmış kullanıcı | 1.121.3 | Güncel sürüm; `n8n-nodes-base.git` kapalı; `N8N_GIT_NODE_DISABLE_BARE_REPOS=true` |
| **GHSA-9p7v-45m2-wxgj**: Eski Function / Function Item / LangChain Code node'ları ana süreçte kod çalıştırıyor | 8.7 (CVSS 4.0) | Akış düzenleme yetkisi | 2.42.6 / 2.43.3 / 3.0.1 | Güncel sürüm; bu üç node `NODES_EXCLUDE` ile kapalı |
| **GHSA-w6f8-8qh4-h3j4**: İfade sandbox'ından (V8 isolate) ana sürece kaçış | 7.7 (CVSS 4.0) | Akış oluşturup çalıştırabilme | 3.4.0 | 3.4.4 kullanılıyor |

**Ders:** İfade sandbox'ı kaçışları üst üste geldi (68613 → 25049 → w6f8). Yani "akışı düzenleyebilen kişi sunucuyu ele geçirebilir" varsayımıyla hareket etmek gerekir.
Asıl savunma şunlar: **sürümü güncel tutmak**, **düzenleme yetkisini sadece güvenilir kişilere vermek** ve **ele geçirilme durumunda hasarı sınırlamak**
(az yetkili DB kullanıcısı, izole ağ, kapalı riskli node'lar, env erişiminin kapalı olması).
Advisory'lerin kendisi de geçici önlemlerin riski "tamamen ortadan kaldırmadığını" belirtiyor.

## Uygulanan ayarlar

### Docker / ağ
- **Sabit imaj sürümleri** (`n8nio/n8n:3.4.4`, `postgres:18.7-alpine`): `latest` etiketi habersiz major yükseltme yapabilir ve tekrarlanabilirliği bozar. Güncelleme bilinçli yapılır: sürüm notları ve advisory'ler okunur, etiket değiştirilir.
- **Port sadece `127.0.0.1:5678`**: Panel ve webhook'lar yerel ağdan bile erişilemez. Ni8mare gibi kimlik doğrulamasız açıkların ön koşulu "ağdan erişim"dir.
- **Postgres'in portu dışarıya hiç açılmaz** ve `internal: true` ağdadır (dış dünyaya çıkışı yoktur).
- **`no-new-privileges`**: Konteyner içindeki bir süreç setuid ile yetki yükseltemez.

### Veritabanı
- n8n, superuser ile değil, `init-data.sh` ile oluşturulan **ayrı ve yetkisiz bir kullanıcıyla** bağlanır (en az yetki ilkesi).

### Sırlar
- Tüm şifreler ve `N8N_ENCRYPTION_KEY` `.env` dosyasındadır. Bu dosya `.gitignore` ile git'e girmez. Değerler `scripts/new-env.ps1` ile kriptografik rastgele üretilir ve ekrana basılmaz.
- `N8N_ENCRYPTION_KEY` sabittir. Varsayılan durumda n8n anahtarı ilk açılışta kendisi üretir. Volume kaybolursa kayıtlı credential'lar çözülemez hale gelir.
- `N8N_ENFORCE_SETTINGS_FILE_PERMISSIONS=true`: Ayar dosyası `0600` izniyle tutulur.
- **Gitleaks** her commit öncesinde yerelde, her push ve PR'da CI'da çalışır.

### n8n sertleştirme

| Ayar | Değer | Neden |
|---|---|---|
| `NODES_EXCLUDE` | executeCommand, ssh, localFileTrigger, readWriteFile, git, function, functionItem, langchain code | Komut çalıştırma, disk erişimi ve ana süreçte kod çalıştırma yüzeyini kapatır. **Dikkat:** Bu değişken varsayılan listeyi *değiştirir*. Varsayılanda kapalı olan iki node (executeCommand, localFileTrigger) bu yüzden listede tekrar yazılı. |
| `N8N_BLOCK_ENV_ACCESS_IN_NODE` | `true` | Code node ve ifadeler `$env` üzerinden DB şifresini veya şifreleme anahtarını okuyamaz. Varsayılan zaten `true`; açıkça yazılması yanlışlıkla açılmasını önler. |
| `N8N_BLOCK_RUNNER_ENV_ACCESS` | `true` | Aynı koruma, Python task runner için. |
| `N8N_RESTRICT_FILE_ACCESS_TO` | `/home/node/n8n-files` | Dosya node'ları sadece bu klasöre erişebilir. |
| `N8N_BLOCK_FILE_ACCESS_TO_N8N_FILES` | `true` | `.n8n` klasörüne (config, anahtar) erişim kapalı. |
| `N8N_PUBLIC_API_DISABLED` / `..._SWAGGERUI_DISABLED` | `true` | Kullanılmayan REST API yüzeyi kapalı. |
| `N8N_DIAGNOSTICS_ENABLED` | `false` | Telemetri kapalı. Ayrıca Code node'daki "Ask AI" da kapanır. |
| `N8N_TEMPLATES_ENABLED`, `N8N_PERSONALIZATION_ENABLED`, `N8N_HIRING_BANNER_ENABLED` | `false` | Dışarıya giden gereksiz bağlantıları ve yüzeyi azaltır. |
| `N8N_VERSION_NOTIFICATIONS_ENABLED` | `true` (**bilerek**) | Yeni güvenlik sürümlerinden haberdar olmak, sürüm bilgisini api.n8n.io ile paylaşmanın küçük gizlilik maliyetinden daha önemli. |

> Not: `function` ve `functionItem` node dosyaları 3.4.4 imajında bulunamadı (büyük olasılıkla kaldırılmışlar).
> Eski bir imaja dönülürse diye listede bırakıldılar.

## Doğrulama (2026-12-06, çalışan kurulumda)

Ayarların gerçekten uygulandığını aşağıdaki testlerle doğruladım:

| Test | Sonuç |
|---|---|
| `http://127.0.0.1:5678/healthz` | `{"status":"ok"}` |
| `docker port` ile n8n portunun bağlandığı adres | `127.0.0.1:5678` (sadece localhost) |
| Bilgisayarın ağ IP'sinden (192.168.x.x) `:5678` erişimi | Erişilemiyor ✅ |
| n8n'in Postgres'e hangi kullanıcıyla bağlandığı (`pg_stat_activity`) | `n8n_app`, superuser **değil** ✅ |
| Postgres konteynerinden internete çıkış (`wget http://1.1.1.1`) | `Network unreachable` ✅ |
| `NODES_EXCLUDE` içindeki adlar imajdaki gerçek node'larla eşleşiyor mu | executeCommand, ssh, localFileTrigger, readWriteFile, git: dosyaları mevcut, adlar doğru ✅ |
| Owner hesabında 2FA: çıkış yapıp tekrar giriş | Şifreden sonra TOTP kodu soruluyor ✅ |
| Python task runner | Başlamadı ("Python 3 is missing"): Python Code node yüzeyi bu kurulumda kapalı |

### Randevu verisi (Hafta 2)
Kaynak: [`db/001_klinik_randevular.sql`](db/001_klinik_randevular.sql). Kurulum: `scripts\db-migrate.ps1`.

- **Ayrı şema ve en az yetkili rol:** n8n akışları veritabanına `klinik_app` ile bağlanır. Bu rol n8n'in iç tablolarını (kullanıcılar, şifreli credential'lar) **göremez**. Akışta SQL injection olsa bile saldırgan sadece randevu tablosuna erişebilir.
- **Sütun seviyesinde yetki:**
  - `INSERT` sadece sözleşmedeki 8 alana açık. `durum`, `takip_kodu`, `olusturuldu` ve `hatirlatma_gonderildi` veritabanında belirlenir. Böylece mass assignment'a karşı uygulamadaki kontrolün yanında veritabanında ikinci bir kilit var.
  - `UPDATE` sadece `durum` ve `hatirlatma_gonderildi` sütunlarında açık. Ad, telefon ve zaman sonradan değiştirilemez.
  - **Silme yetkisi yok.** İptal, durumun `iptal` yapılmasıyla olur.
- **Önce sıfırla, sonra ver:** Migration her çalıştığında `klinik_app`'in tablo ve şema yetkilerini önce tamamen geri alır, sonra sadece gerekenleri verir. Elle eklenmiş fazladan bir yetki bir sonraki çalıştırmada temizlenir.
- **Varsayılan PUBLIC yetkileri kapalı:** Postgres'te varsayılan olarak herkes her veritabanına bağlanabilir ve geçici tablo açabilir. `n8n`, `postgres` ve `template1` veritabanlarında bu kaldırıldı; `klinik_app` sadece `n8n` veritabanına bağlanabilir.
- **Kurallar veritabanında da var (son savunma hattı):** telefon biçimi (`+905xxxxxxxxx`), mesai saati (Pzt–Cmt 09:00–17:30, İstanbul), 30 dakikalık slot, KVKK onayı zorunlu.
- **Çift randevu engeli bir UNIQUE index ile:** n8n'de "önce boş mu bak, sonra yaz" yöntemi aynı anda gelen iki istekte (race condition) ikisini de geçirir. Veritabanı kısıtı bunu atomik olarak engeller. İptal edilen slot tekrar alınabilir (partial index).
- **Minimum kişisel veri:** ad, telefon, isteğe bağlı e-posta. TC kimlik, adres ve doğum tarihi tutulmuyor.
- **Tahmin edilemez takip kodu (UUID):** Dışarıya sıralı `id` değil `takip_kodu` gösterilir. Böylece numarayı bir artırarak başkasının randevusuna ulaşmak (IDOR) zorlaşır.
- **Bağlantı sınırı:** `klinik_app` en fazla 10 bağlantı açabilir. Bu sunucu tarafında zorlanır.
- **Sorgu süresi sınırı:** `statement_timeout=5s` sadece akışlardaki **kazara** takılan sorgulara karşıdır, **güvenlik sınırı değildir**. Postgres'te her rol kendi oturum ayarını değiştirebilir; SQL injection yapabilen bir saldırgan `SET statement_timeout = 0` diyebilir.
- **Hata mesajları kişisel veri içerir:** Postgres kısıt hataları satırın tamamını (telefon dahil) `DETAIL` alanında döner. Akış 1 bu metni hiçbir yere taşımaz (aşağıya bak).

**Kalan riskler (bilerek kabul edilen):**
- **Kendi şifresini değiştirme:** `klinik_app` kendi şifresini değiştirebilir (Postgres'te her rol yapabilir). SQL injection ile n8n'in bağlantısı kilitlenebilir; bu bir hizmet kesintisi riskidir. Asıl savunma, akışlarda SQL injection olmamasıdır (parametreli sorgular, Hafta 2 akışları).
- **Saat dilimi farkı:** Python sabit UTC+3 kullanıyor, veritabanı `Europe/Istanbul`. Türkiye yaz saatine dönerse ikisi ayrışır.

**Doğrulama:** `scripts\db-migrate.ps1` her çalıştığında 27 testi **otomatik** çalıştırır ve beklenmeyen bir sonuçta hata koduyla çıkar. Testlerin tamamı `BEGIN … ROLLBACK` içinde çalışır; yetki yanlışlıkla açılmış olsa bile kalıcı değişiklik olmaz.
- Testin gerçekten hata yakaladığı da doğrulandı: `GRANT DELETE` elle verildiğinde test "beklenen=RED gelen=IZIN" deyip başarısız oldu. (Migration'a "önce sıfırla" adımı bu deneme sonucunda eklendi.)

| Test (`klinik_app` olarak) | Beklenen | Sonuç (2026-12-07) |
|---|---|---|
| `public."user"` ve `public.credentials_entity` okuma | red | ✅ |
| Randevu silme, telefon değiştirme, tablo silme, sütun ekleme | red | ✅ |
| `klinik` şemasında tablo oluşturma, geçici tablo oluşturma | red | ✅ |
| INSERT ile `durum` ya da `takip_kodu` belirleme | red | ✅ |
| Randevu okuma, sözleşme alanlarıyla ekleme, iptal etme | izin | ✅ |
| Bildirim silme, metnini değiştirme ya da INSERT'te metin yazma, durumunu/gönderim zamanını elle belirleme, gönderilmişi geri alma | red | ✅ |
| "Yeni randevu" bildirimini SMS kanalına yazma | kısıt ihlali | ✅ |
| Bildirim okuma, gönderildi işaretleme, randevu + bildirimi tek komutta yazma | izin | ✅ |
| Yanlış şifreyle bağlantı, `postgres` veritabanına bağlantı | red | ✅ |
| `klinik_app` ve `n8n_app` kendi veritabanına bağlantı | izin | ✅ |

Tablo kuralları (çift randevu, Pazar, mesai dışı, slot dışı, telefon, KVKK) `tools/tests/test_entegrasyon_db.py` ile gerçek veritabanına karşı test edilir. Bu testler Python kurallarının kabul ettiği her verinin veritabanından da geçtiğini doğrular.

### Akış 1: randevu webhook'u (Hafta 2)
Akış: [`n8n/akis1_randevu.json`](n8n/akis1_randevu.json) (`n8n/akis1_olustur.py` ile üretilir). Doğrulama kodu: [`n8n/akis1_dogrulama.js`](n8n/akis1_dogrulama.js). Sözleşme: [`docs/randevu-api.md`](docs/randevu-api.md).

```
Webhook (X-Api-Key) → Dogrula (Code) → Gecerli mi? ─hayır→ 400 {hata, mesaj}
                                            └─evet→ Randevu Kaydet (Postgres, klinik_app; randevu + bildirim tek komutta)
                                                      ├─ satır döndü → 201 {takip_kodu}
                                                      ├─ 0 satır (ON CONFLICT) → 409 SLOT_DOLU
                                                      └─ DB hatası ya da başka her durum → 500 SUNUCU_HATASI (ayrıntısız)
```

- **Kliniğe bildirim (transactional outbox):** Randevu ve `klinik.bildirimler` tablosuna "yeni randevu" kaydı **tek SQL komutunda** yazılır ([`db/002`](db/002_klinik_bildirimler.sql)). Bildirim yazılamazsa randevu da yazılmaz (500), böylece "randevu var ama klinik habersiz" durumu oluşmaz. Mesajı asıl gönderecek adım (SMS/WhatsApp mock) Akış 2'de bu tablodan okuyacak.
- **Bildirim metnini uygulama yazamaz:** `klinik_app` sadece randevu, tür ve kanalı seçebilir; metni veritabanı (trigger) şablondan üretir. Aksi halde bu rolle SQL çalıştırabilen biri (ör. kandırılmış bir AI agent aracı) müşterilere "ödeme için şu linke tıklayın" SMS'i attırabilirdi (ikinci bağımsız gözden geçirmede bulundu). Mesajda sahibin adı, telefonu ve e-postası **yok**. Tür–kanal eşleşmesi kısıtlı (yeni randevu sadece kliniğe, hatırlatma sadece SMS/e-postayla). Bildirim silinemez, metni değiştirilemez, gönderilmiş bildirim "bekliyor"a geri alınamaz (toplu tekrar gönderim engeli); gönderim zamanını veritabanı yazar.
- **Kimlik doğrulama:** Header Auth (`X-Api-Key`). Credential'ın "Allowed HTTP Request Domains" ayarı **None**: anahtar bir HTTP Request node'uyla dışarı gönderilemez.
- **SQL injection yok:** Sorgu metni sabit. Değerler `$1..$8` yer tutucularına Postgres node'u tarafından (pg-promise kütüphanesi) kaçışlanarak yerleştirilir; gerçek "bind parameter" değil, ama kullanıcı verisi komut olarak çalışamaz. Node v2.9'da her ifade tek değerdir, metindeki virgüller değerleri bölmez.
- **DB hata metni sızmaz:** Çift randevu `ON CONFLICT DO NOTHING` ile hata değil 0 satır olur. Diğer DB hataları node'un hata çıkışından sabit bir 500 mesajına gider.
- **Hata mesajı istemcinin gönderdiği değeri yansıtmaz;** bilinmeyen alanın adı bile yazılmaz.
- **DoS:** 4 KB sınırı gzip ile açılmış gövdeye de uygulanır (`Content-Length`'e tek başına güvenilmez). Metin kırpma regex yerine döngüyle yapılır: regex'li sürüm 154 baytlık gzip'li bir istekte 16 saniye CPU harcıyordu (bağımsız gözden geçirmede bulundu). Akış zaman aşımı 30 sn.
- **Kişisel veri ve anahtar kayıtlarda:** Başarılı çalıştırmalar kaydedilmez (`saveDataSuccessExecution: none`), manuel çalıştırmalar da. (Bu ayardan önce kaydedilmiş iki manuel deneme çalıştırmasında anahtar vardı; silindi.)

**Doğrulama (2026-12-07, yayındaki akışa karşı):**

| Test | Beklenen | Sonuç |
|---|---|---|
| `tools/fake_data.py gonder`: 50 geçerli, 40 hatalı (her hata kodu), 3 çift randevu | 201 / 400 + doğru kod / 409 | ✅ 93/93 |
| Anahtar yok / yanlış anahtar | 403 | ✅ |
| Bozuk JSON / GET isteği | 422 / 404 (n8n) | ✅ |
| 459 baytlık gzip → 300 KB gövde | 400 `GECERSIZ_GOVDE`, < 0,1 sn | ✅ |
| Adda `x'); DROP TABLE klinik.randevular;--`, sebepte virgüller | düz metin olarak kaydedilir | ✅ |
| DB hatası (`klinik_app`'in INSERT yetkisi geçici olarak alındı) | 500 `SUNUCU_HATASI`; telefon ve Postgres metni yanıtta yok | ✅ |
| 50 geçerli randevu → bildirim sayısı; mesajlarda `+90` ya da `@` | 50 bildirim, bildirimsiz randevu yok, kişisel veri yok | ✅ |
| Bildirim yazma yetkisi geçici olarak alındı | 500 ve randevu da kaydedilmez (atomik) | ✅ |
| JS doğrulaması = Python kuralları (`test_n8n_dogrulama.py`, ~8.000 girdi) | aynı sonuç | ✅ (koda bilerek konan 19 hatanın 19'u yakalandı) |

**Kalan riskler:**
- **Kaydedilmeyen çalıştırmalar kısa süre durur:** n8n başarılı çalıştırmayı "silindi" diye işaretler, veriyi (telefon, e-posta ve `x-api-key` başlığı dahil) silme turunda siler. Tur varsayılan 15 dakikada birdi; `EXECUTIONS_DATA_PRUNE_HARD_DELETE_INTERVAL=1` ile 1 dakikaya indirildi. Ölçüldü (2026-12-07): istekten sonra 59 saniyede veritabanında veri kalmadı. Hatalı çalıştırmalar hata ayıklama için tutulur (`EXECUTIONS_DATA_MAX_AGE=168`, 14 gün yerine 7 gün); veritabanına erişen biri bunları görebilir.
- **Hatırlatma kaydı erkenden eklenebilir:** `klinik_app` herhangi bir randevu için (sabit metinli) hatırlatma kaydı ekleyebilir; UNIQUE kısıtı yüzünden gerçek hatırlatma sonra eklenemez. Akış 2'de yazıcı (Akış 1) ve gönderici için ayrı roller düşünülecek.
- **İki kopya kural:** Kurallar hem JS'de hem Python'da var. Farklılaşmayı differential test yakalar, ama ikisi aynı hatayı yaparsa yakalamaz (bu yüzden sözleşme seviyesinde ayrıca testler var).

### Hesap
- Tek kullanıcı (owner), güçlü ve benzersiz bir şifreyle.
- **2FA (TOTP) etkin:** Settings > Personal > Two-factor authentication. Community Edition 3.4.4'te mevcut olduğu doğrulandı (2026-12-06): çıkış yapıp tekrar girişte şifreden sonra doğrulama kodu soruluyor.
- Kurulumda mail sunucusu (SMTP) yok. Bu yüzden "şifremi unuttum" akışı çalışmaz ve hesap kurtarma 2FA kurtarma kodlarıyla yapılır. Kodlar şifre yöneticisinde saklanır.
- Owner hesabında gerçek kişisel veri kullanılmaz (demo ad/e-posta).

## Bilinen sınırlar / sonraki adımlar
- **HTTP (TLS yok):** Sadece localhost'ta kabul edilebilir. Dışarı açılırsa reverse proxy (Caddy/Traefik) ile HTTPS zorunlu.
- **Task runner "internal" modunda:** Dokümana göre bu mod kullanımdan kaldırılacak. Daha güçlü izolasyon için ayrı `n8nio/runners` konteyneriyle "external" moda geçmek ileriki bir adım.
- **Yedekleme** (pg_dump + şifreleme anahtarı) henüz yok.
- **`.env` kısa süre OneDrive'da kaldı:** Proje ilk gün OneDrive'a senkronize olan bir klasördeydi. Bu yüzden `.env` birkaç saat boyunca Microsoft bulutuna kopyalanmış olabilir. Proje 2026-12-06'da senkronize olmayan `C:\projeler\` klasörüne taşındı. Kalan risk düşük (hesap 2FA'lı, servis sadece localhost'ta). Sırların yenilenmesi (rotation) ertelendi: `N8N_ENCRYPTION_KEY`'i değiştirmek, owner hesabındaki şifreli 2FA sırrını da okunamaz hale getirir.
- Bu tablo GitHub advisory listesinin yalnızca ilk sayfasına ve NVD kayıtlarına dayanıyor. Eksiksiz bir CVE envanteri değildir.

## Kaynaklar
- n8n güvenlik ortam değişkenleri: https://docs.n8n.io/hosting/configuration/environment-variables/security/
- Node engelleme: https://docs.n8n.io/hosting/securing/blocking-nodes/
- Nodes ortam değişkenleri: https://docs.n8n.io/hosting/configuration/environment-variables/nodes/
- Deployment ortam değişkenleri: https://docs.n8n.io/hosting/configuration/environment-variables/deployment/
- Veritabanı ortam değişkenleri: https://docs.n8n.io/hosting/configuration/environment-variables/database/
- Task runner'lar: https://docs.n8n.io/hosting/configuration/environment-variables/task-runners/
- Telemetri: https://docs.n8n.io/hosting/securing/telemetry-opt-out/
- n8n güvenlik advisory'leri: https://github.com/n8n-io/n8n/security/advisories
- CVE-2026-21858: https://github.com/n8n-io/n8n/security/advisories/GHSA-v4pr-fm98-w9pg · https://www.cyera.com/research-labs/ni8mare-unauthenticated-remote-code-execution-in-n8n-cve-2026-21858
- CVE-2025-68613: https://github.com/n8n-io/n8n/security/advisories/GHSA-v98v-ff95-f3cp
- CVE-2026-25049: https://github.com/n8n-io/n8n/security/advisories/GHSA-6cqr-8cfr-67f8
- CVE-2025-68668: https://github.com/n8n-io/n8n/security/advisories/GHSA-62r4-hw23-cc8v
- CVE-2026-21877: https://github.com/n8n-io/n8n/security/advisories/GHSA-v364-rw7m-3263
- GHSA-9p7v-45m2-wxgj: https://github.com/n8n-io/n8n/security/advisories/GHSA-9p7v-45m2-wxgj
- GHSA-w6f8-8qh4-h3j4: https://github.com/n8n-io/n8n/security/advisories/GHSA-w6f8-8qh4-h3j4
- NVD kayıtları: https://nvd.nist.gov/vuln/detail/CVE-2026-21858 (diğerleri aynı biçimde)

## Güvenlik açığı bildirimi
Bu bir portfolyo/demo projesidir. Bir sorun bulursanız GitHub Issues üzerinden bildirebilirsiniz.

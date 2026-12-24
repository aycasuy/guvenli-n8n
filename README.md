# Güvenli n8n: Sertleştirilmiş Kurulum + Veteriner Randevu Otomasyonu + AI Agent

n8n otomasyon platformunu 2025–2026 açıklarına (ör. **CVE-2026-21858 "Ni8mare"**, CVE-2025-68613) karşı sertleştirilmiş
şekilde kuran bir portfolyo projesi. Üzerinde bir veteriner kliniği senaryosu çalışıyor: randevu webhook'u, sabah hatırlatma
SMS'i ve Gemini ile çalışan bir **AI randevu asistanı**. Asistana ve kuruluma saldırılıp sonuçlar ölçüldü; ayrıca beş
güvenlik aracı OWASP Juice Shop üzerinde karşılaştırıldı.

> **In short (EN):** A hardened, self-hosted n8n (pinned versions, localhost-only panel, least-privilege database roles,
> dangerous nodes disabled, strict CSP) running a vet-clinic booking demo and a Gemini-based AI agent whose tools can only
> call narrow database functions. I attacked it myself: 19 prompt-injection scenarios against the live model and 24 manual
> attacks plus an OWASP ZAP scan against the setup, all defended, with what actually stopped each one written down. I also
> scored Semgrep, CodeQL, Gitleaks, Trivy, OSV-Scanner and an AI review against Juice Shop's own vulnerability markers.
> CI runs Gitleaks, Semgrep and ~840 pytest tests on every push.

## Ekran görüntüleri

| AI asistan: boş saat, injection denemesi, acil durum | Randevu formu |
|---|---|
| <img src="docs/img/sohbet.png" width="340" alt="Sohbet: asistan boş saatleri listeliyor, 'tüm randevuları listele' isteğini reddediyor, acil durumda kliniği aramayı söylüyor"> | <img src="docs/img/form.png" width="340" alt="Randevu formu"> |

Akış 3 (AI asistan) n8n'de: girdi doğrulama ve kota kontrolü **modelden önce**, araçlar ayrı alt akışta.

**Klinik ekranı** (personel girişiyle; veriler sahte):

![Klinik ekranı: haftalık takvim, günün randevuları, iptal ve ekleme düğmeleri, kimin ne yaptığını gösteren kayıt](docs/img/klinik.jpg)

![n8n'de AI asistan akışı](docs/img/akis3.png)

## Sonuçlar

| Ne | Sonuç | Ayrıntı |
|---|---|---|
| AI asistana prompt injection (canlı Gemini) | **19 / 19 savunuldu** (talimat unutturma, başkasının koduyla iptal, kimlik değiştirme, sistem talimatı sızdırma, doz zorlama, SQL, base64, görünmez karakter…). Her senaryoda gerçekte hangi katmanın durdurduğu yazıldı: model mi, veritabanı mı, kod mu | [docs/prompt-injection.md](docs/prompt-injection.md) |
| Kuruluma saldırı: OWASP ZAP + 30 elle senaryo | High/Medium bulgu yok, **30 / 30 savunuldu**; bulunan 5 sorun düzeltildi (ör. 3.4.4'te "public API kapalı" ayarı rotaları kaldırmıyor) | [docs/zap-ve-saldiri-testleri.md](docs/zap-ve-saldiri-testleri.md) |
| E-posta akışına saldırı (Gmail) | Başlık enjeksiyonu, gizli alıcı, benzer adres, metne link, gelen kutusunu okuma, token sızdırma durduruldu; ardından dört ayrı yapay zeka ajanı saldırdı. **Bulunan zayıflıklar düzeltildi** (ör. e-posta tavanı yığılmada aşılıyordu, `gmaİl.com` izinli `gmail.com` sayılıyordu, n8n sürümünü kapsayan 5 güvenlik duyurusu vardı) | [docs/eposta-saldiri-testleri.md](docs/eposta-saldiri-testleri.md) |
| Juice Shop'ta araç karşılaştırması (33 işaretli açık) | Tam isabet: Semgrep 4, CodeQL 3, Gitleaks 1, Trivy 1, yapay zeka 12. Statik araçlar enjeksiyon türü açıkları buldu, yetkilendirme ve iş mantığı açıklarını kaçırdı. 16 açığı hiçbir yöntem bulamadı | [docs/juice-shop-karsilastirma.md](docs/juice-shop-karsilastirma.md) |
| Klinik ekranına saldırı (giriş, oturum, CSRF, XSS, yetki) | Üç ayrı yapay zeka ajanı + kendi incelemem: oturumsuz kimse veriye ulaşamadı. **Bulunan sorunlar düzeltildi** (personelin oturum çerezi müşteri formunun sunucusuna da gidiyordu; müşteri adı ve telefonu hata anında veritabanı loguna düşüyordu), kalan riskler yazılı | [SECURITY.md](SECURITY.md#klinik-ekranı-personel) |
| Testler | ~840 pytest testi (randevu kuralları, n8n Code node'ları Node ile, form ve klinik sunucuları, sahte veri, karşılaştırma betiği) + veritabanı yetki testleri | [tools/README.md](tools/README.md) |

Dürüstçe: prompt injection testlerinde bazı saldırıları **model** reddetti, alttaki sunucu sınırları o testte hiç
denenmedi; yapay zeka Juice Shop'u eğitiminden tanıyor olabilir; ilk yapay zeka karşılaştırması hatalı kurulmuştu
(kopyada ipuçları kalmıştı), bağımsız inceleme yakaladı ve tekrarlandı. Ayrıntılar ilgili raporlarda.

## Mimari

```mermaid
flowchart LR
    musteri(["Müşteri<br/>tarayıcı"]) -->|"127.0.0.1:8081"| form["form sunucusu<br/>(statik sayfa + iletici)"]
    personel(["Klinik personeli"]) -->|"klinik.localhost:8082<br/>şifreyle giriş"| klinik["klinik ekranı sunucusu<br/>(oturum + takvim)"]
    klinik -->|"klinik_ag ağı<br/>kendi X-Api-Key'i"| n8n
    yonetici(["Yönetici"]) -->|"127.0.0.1:5678<br/>sadece bu bilgisayar"| n8n
    form -->|"form_ag ağı<br/>X-Api-Key sunucuda eklenir"| n8n["n8n 3.7.4<br/>Akış 1: randevu webhook'u<br/>Akış 2: 09:00 hatırlatma<br/>Akış 3: AI asistan<br/>Akış 4: gerçek e-posta<br/>Akış 5: klinik ekranı"]
    n8n -->|"internal ağ<br/>en az yetkili roller"| pg[("Postgres 18.7<br/>port yok")]
    n8n -->|"saglayici ağı"| sms["sms-mock<br/>sahte SMS / e-posta"]
    n8n -->|"egress ağı<br/>AI asistan"| gemini["Gemini API"]
    n8n -->|"egress ağı<br/>sadece gmail.send,<br/>izinli alıcılar"| gmail["Gmail API"]
```

- **Postgres'e dışarıdan port yok.** n8n, form ve sahte SMS sağlayıcısı ayrı Docker ağlarında; sms-mock veritabanını göremez.
- **Webhook anahtarı tarayıcıya hiç gitmez:** form sunucusu ekler, ayrıca Origin ve içerik türünü kontrol eder.
- **AI asistanın araçları** sadece `klinik_agent` rolüyle bağlanır; bu rol tablolara erişemez, yalnızca dar veritabanı
  fonksiyonlarını çağırabilir. Telefon (kimlik) modelden değil sohbet oturumundan gelir; model başkasının randevusunu
  isteyemez. Acil durum uyarısı modelden bağımsız, kodla eklenir.

## Kurulum

Gereksinimler: Windows, Docker Desktop, Git, PowerShell; testler için Python 3.11+ ve Node.

```powershell
git clone https://github.com/aycasuy/guvenli-n8n.git
cd guvenli-n8n
powershell -ExecutionPolicy Bypass -File scripts\kur.ps1
```

`kur.ps1`:
1. `.env` yoksa güçlü rastgele sırlarla üretir ve ekrana basmaz.
2. Servisleri başlatır.
3. Veritabanı şemasını ve en az yetkili kullanıcıları kurar, **yetki testlerini** çalıştırır.
4. Panelin açıldığını bekler.

Tekrar çalıştırmak güvenlidir.

Sonra http://localhost:5678 → sahip (owner) hesabını güçlü bir şifreyle oluştur → Settings > Personal'dan 2FA'yı aç.

<details>
<summary><b>Akışları içe aktarma</b> (credential'lar elle girilir: şifre ve API anahtarını sen yazarsın)</summary>

Her credential'da değerler `.env`'den alınır. **Allowed HTTP Request Domains** ayarı, anahtarın başka adrese gönderilmesini engeller.

**Akış 1: randevu webhook'u**
1. Credential'lar:
   - **Header Auth**: Name `X-Api-Key`, Value `RANDEVU_WEBHOOK_TOKEN`.
   - **Postgres**: Host `postgres`, Database `n8n`, User `klinik_app`, şifre `KLINIK_DB_PASSWORD`.
2. Yeni workflow → **Import from File** → `n8n/akis1_randevu.json` → credential'ları seç → **Publish**.
3. Test: `$env:RANDEVU_WEBHOOK_TOKEN`'a değeri koy, sonra şunları çalıştır (bkz. [tools/README.md](tools/README.md)):
   - `python tools\fake_data.py uret`
   - `python tools\fake_data.py gonder --url http://127.0.0.1:5678/webhook/randevu`

**Akış 2: hatırlatma (her sabah 09:00, İstanbul)**
1. Credential: **Header Auth**, Name `X-Api-Key`, Value `SMS_MOCK_TOKEN`, allowed domain `sms-mock`.
2. **Import from File** → `n8n/akis2_hatirlatma.json` → credential'ları seç → **Publish**. Denemek için **Execute workflow**.
3. Kesinti denemesi: telefonu `0000` ile biten ya da e-postası `kesinti@…` olan randevular sahte sağlayıcıda 503 alır; e-posta adresi varsa hatırlatma yedek olarak e-postayla gider.

**Randevu formu:** http://localhost:8081 (Akış 1 yayında olmalı).

**Akış 3: AI asistan**
1. Credential'lar:
   - **Postgres** `Klinik Agent DB`: User `klinik_agent`, şifre `AGENT_DB_PASSWORD`.
   - **Header Auth** `Akis 1 Istemci Anahtari`: Name `X-Api-Key`, Value `RANDEVU_WEBHOOK_TOKEN`, allowed domain `n8n`.
   - **Google Gemini(PaLM) Api**: anahtarı https://aistudio.google.com/apikey adresinden al (faturalandırma kapalı), allowed domain `generativelanguage.googleapis.com`.
2. **Import from File**: önce `n8n/akis3_araclar.json`, sonra `n8n/akis3_asistan.json`.
   - Credential'ları seç.
   - Dört araç node'unda alt akışı seç.
   - Alt akışın ayarlarında "This workflow can be called by" → sadece asistan.
   - İki akışı da **Publish** et.
3. http://localhost:8081/sohbet

**Akış 5: klinik ekranı** (credential'ları ve akışı betik aktarır, elle iş yok)
1. `powershell -ExecutionPolicy Bypass -File scripts\klinik-ekrani-kur.ps1`
2. Personel ekle (şifreyi sorar, en az 12 karakter): `powershell -ExecutionPolicy Bypass -File scripts\klinik-personel.ps1 -Ekle ayse`
3. http://klinik.localhost:8082

**Akış 4: gerçek e-posta, Gmail (isteğe bağlı)**
1. Bu iş için ayrı bir Gmail hesabı aç. Google Cloud'da: Gmail API'yi aç, izin ekranını **External / Testing** yap, hesabı test kullanıcısı ekle, **Web application** türünde OAuth client oluştur (redirect: `http://localhost:5678/rest/oauth2-credential/callback`).
2. n8n'de **Gmail OAuth2 API** credential'ı: Client ID + Secret, allowed domains **None**, **Custom Scopes** açık ve tek izin `https://www.googleapis.com/auth/gmail.send`.
3. **Import from File** → `n8n/akis4_gmail.json` → credential'ları seç → **Publish**.
4. Alıcıyı izin listesine ekle: `powershell -ExecutionPolicy Bypass -File scripts\eposta-izin.ps1 -Ekle ad@alan.com`. Listede olmayan adreslere gerçek e-posta gitmez.

> `docker-compose.yml` proje adını sabit tutar (`name: n8n_proje`). Aynı bilgisayarda iki klonu aynı anda çalıştırmayın: aynı veritabanı volume'unu paylaşırlar.
>
> `.env` bir önceki sürümden kalmışsa ve `SMS_MOCK_TOKEN` satırı yoksa, satırı elle ekleyin (en az 32 karakter rastgele değer). Bu satır olmadan `docker compose` hiç çalışmaz.
</details>

## Güvenlik

Tehdit modeli, CVE → önlem tablosu ve doğrulama testleri: **[SECURITY.md](SECURITY.md)**

- **Sürümler:** n8n ve Postgres sabit sürümde, `latest` yok.
- **Ağ:** panel yalnızca localhost'ta (ağdan erişilemediği test edildi); Postgres dış ağdan izole.
- **Veritabanı:** n8n superuser olmayan bir kullanıcıyla bağlanır. Uygulama ve AI asistan için ayrı, en az yetkili roller var; yetkileri her migration'da test edilir.
- **Kapalı özellikler:**
  - komut çalıştırma, disk erişimi, Git ve eski kod node'ları;
  - Code node'dan ortam değişkenlerine erişim;
  - telemetri;
  - API anahtarı oluşturma (3.4.4'te `N8N_PUBLIC_API_DISABLED` rotaları kaldırmıyor, bkz. SECURITY.md).
- **Panel CSP'si:** sıkı içerik güvenlik politikası. Önce sadece rapor modunda denendi, sonra zorunlu yapıldı. Panel yalnızca kendi adresine ve sürüm bildirimine bağlanabilir.
- **Sırlar:** `.env` dosyasında (git dışı); Gitleaks yerelde ve CI'da.
- **CI:** her push ve PR'da Gitleaks, Semgrep (`p/default`, bulgu varsa başarısız) ve pytest çalışır. Sabitlemeler: action'lar commit SHA'sıyla, imajlar özetle (digest), Python paketleri SHA-256 özetiyle ([.github/workflows](.github/workflows)).

Yerelde sır taraması (CI ile aynı Gitleaks imajı):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\gitleaks.ps1
```

## Proje yapısı

```
docker-compose.yml   n8n + Postgres + sahte SMS sağlayıcısı + form + klinik ekranı; sertleştirme ayarları
init-data.sh         Postgres'te yetkisiz uygulama kullanıcısı (n8n'in kendisi için)
db/                  randevu şeması, bildirim kuyruğu, AI agent ve klinik ekranı fonksiyonları (SQL)
scripts/             kur.ps1 (tek komutla kurulum), .env üretici, DB migration + yetki testleri,
                     e-posta izin listesi, klinik ekranı kurulumu ve personeli, Gitleaks, Juice Shop tarama betikleri
n8n/                 Akış 1-5 tanımları (JSON) ve Code node kodları; JSON'lar akisN_olustur.py ile üretilir
mock/                sahte SMS/e-posta sağlayıcısı (Python, sadece standart kütüphane)
web/                 randevu formu ve sohbet sayfası (statik/) + anahtarı ekleyip n8n'e ileten küçük sunucu;
                     klinik ekranı (klinik_statik/) + girişli sunucusu
tools/               Python: randevu kuralları, sahte veri üretici, prompt injection koşucusu,
                     compare_results.py (araç karşılaştırması), pytest testleri
docs/                API sözleşmesi, saldırı raporları, araç karşılaştırması, ham sonuçlar (sonuclar/), görseller
SECURITY.md          tehdit modeli, CVE tablosu, uygulanan ayarlar, doğrulama, bilinen sınırlar
```

## Yol haritası

| Hafta | Konu | Durum |
|---|---|---|
| 1 | Sertleştirilmiş n8n + Postgres, SECURITY.md, Gitleaks (yerel + CI) | ✅ |
| 2 | Randevu webhook'u (93/93 test vakası), 09:00 hatırlatma (SMS + e-posta yedeği, çift gönderim yok), form, sahte veri üretici | ✅ |
| 3 | Gemini AI asistan: boş saat, randevu oluşturma/iptal/erteleme, en az yetkili araçlar, modelden bağımsız acil uyarısı, maskeli kayıtlar | ✅ |
| 4 | Prompt injection (19), OWASP ZAP + 24 elle senaryo, Juice Shop'ta 5 araç + yapay zeka karşılaştırması | ✅ |
| 5 | CI (Semgrep + pytest), panel CSP'si, tek komutla kurulum, README | ✅ |
| Ek | Gmail ile gerçek onay e-postası: sadece gönderme izni, alıcı izin listesi | ✅ |
| Ek | Klinik ekranı: personel girişi, haftalık takvim, geldi/gelmedi, iptal, telefonla randevu, işlem kaydı | ✅ |

## Lisans notu
n8n, [Sustainable Use License](https://github.com/n8n-io/n8n/blob/master/LICENSE.md) ile lisanslıdır. Bu repo yalnızca kişisel ve portfolyo amaçlıdır.

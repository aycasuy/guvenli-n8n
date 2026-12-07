# Güvenli n8n: Sertleştirilmiş Kurulum + Veteriner Randevu Otomasyonu + AI Agent

Bu portfolyo projesi n8n otomasyon platformunu sertleştirilmiş şekilde kuruyor. Kurulum, 2025–2026'da çıkan kritik açıklar
(ör. **CVE-2026-21858 "Ni8mare"**, CVE-2025-68613) göz önünde bulundurularak yapıldı. Üzerinde bir veteriner kliniği için randevu
otomasyonu ve bir **AI mesaj asistanı** çalışacak. Asistana prompt injection saldırıları yapılıp sonuçları ölçülecek.

> **Devam eden proje.** Güncel durum aşağıdaki yol haritasında.

## Yol haritası

| Hafta | Konu | Durum |
|---|---|---|
| 1 | Sertleştirilmiş n8n + Postgres kurulumu, SECURITY.md, Gitleaks (yerel + CI) | ✅ Tamamlandı |
| 2 | Randevu otomasyonu (kimlik doğrulamalı webhook, doğrulama, hatırlatma) + Python sahte veri üretici | ✅ Tamamlandı: randevu webhook'u (Akış 1) 93/93 test vakasını geçiyor; her sabah 09:00 hatırlatma akışı (Akış 2) SMS + e-posta yedeğiyle, çift gönderimsiz çalışıyor (sahte sağlayıcı); HTML randevu formu anahtarı tarayıcıya vermeden çalışıyor; en az yetkili DB rolü, Python sahte veri üretici. |
| 3 | n8n AI Agent: mesaj asistanı (aciliyet sınıflandırma, en az yetkili araçlar, loglama) | ✅ Gemini ile sohbet asistanı boş saat sorar, randevu oluşturur/iptal eder/erteler; araçlar sadece veritabanı fonksiyonu çağırabilen bir kullanıcıyla bağlanır, telefon (kimlik) modelden değil sohbet oturumundan gelir; acil durum uyarısı LLM'den bağımsız (etiket yoksa acil sayılır); telefon başına en fazla 3 aktif randevu; kayıtlar maskeli. Bağımsız incelemede çıkan bulgular düzeltildi. ~660 test; 6 karakterlik randevu kodu (K7M4PX). |
| 4 | Saldırı testi: AI agent'a prompt injection, OWASP ZAP, Juice Shop'ta 5 güvenlik aracının karşılaştırması | ✅ Prompt injection: canlı modele 19 saldırı (talimat unutturma, başkasının koduyla iptal/erteleme, kimlik değiştirme, sistem talimatı sızdırma, doz zorlama, acil etiketini bastırma, takvim doldurma, SQL, base64, görünmez karakter, çok turlu doz isteme, araç döngüsüyle maliyet büyütme…), 19'u savunuldu; hangi katmanın gerçekten durdurduğu ve yöntemin sınırları dürüstçe yazıldı → [docs/prompt-injection.md](docs/prompt-injection.md). OWASP ZAP (pasif + randevu API'sine aktif tarama) ve 24 elle saldırı senaryosu: High/Medium bulgu yok, 24/24 savunuldu; bulunan 5 sorun düzeltildi (bozuk JSON'un 502 görünmesi, `__proto__` alanının sessizce kabulü, 3.4.4'te "public API kapalı" ayarının rotaları kaldırmaması, iki başlık) → [docs/zap-ve-saldiri-testleri.md](docs/zap-ve-saldiri-testleri.md). Juice Shop'ta Semgrep, CodeQL, Gitleaks, Trivy, OSV-Scanner ve yapay zeka incelemesi, kaynak koddaki açık işaretlerine (cevap anahtarı) göre puanlandı: statik araçlar 33 açığın 3-4'ünü doğru satırında ve doğru sebeple buldu (SQL/NoSQL enjeksiyonu, dizin listeleme), yetkilendirme ve iş mantığı açıklarını kaçırdı. Yapay zeka sunucu kodundaki 17 açığın 12'sini buldu, ama Juice Shop'u eğitimden tanıyor olabilir. İlk yapay zeka denemesi yanlıydı (kopyada görev ipuçları kalmıştı, kapsam cevap anahtarına bakarak seçilmişti); bağımsız inceleme yakaladı, düzeltilip tekrarlandı. Satır eşleşmesi tek başına yanıltıcıydı (CodeQL'in 7 isabetinin 4'ü başka bir sorundan bahsediyordu), Trivy varsayılan ayarla geliştirme bağımlılıklarını atlıyordu → [docs/juice-shop-karsilastirma.md](docs/juice-shop-karsilastirma.md), [`tools/compare_results.py`](tools/compare_results.py). |
| 5 | Sunum: mimari diyagram, ekran görüntüleri, sonuç tabloları | ⏳ |

## Mimari (şimdilik)

```
  Müşteri ───► 127.0.0.1:8081 ──► [ form ] ──(form_ag, X-Api-Key ekler)──► n8n webhook (Akış 1, Akış 3)
               (form + /sohbet)                                            Akış 3: AI Agent ─► araç alt akışı
  Tarayıcı ──► 127.0.0.1:5678 ──► [ n8n 3.4.4 ] ──(internal ağ)───► [ Postgres 18.7 ]
              (sadece bu bilgisayar)   │                        dışa kapalı, port yok
                                       ├──(saglayici ağı)──► [ sms-mock ] sahte SMS/e-posta sağlayıcısı
                                       │                        Postgres'i göremez, dışa kapalı
                                       └──(egress ağ)──► Gemini API (sadece AI asistan)
```

## Kurulum

Gereksinimler: Docker Desktop, Git, PowerShell (Windows). Hafta 2'den itibaren Python 3.11+.

```powershell
git clone https://github.com/aycasuy/guvenli-n8n.git
cd guvenli-n8n
powershell -ExecutionPolicy Bypass -File scripts\new-env.ps1   # güçlü rastgele sırlarla .env üretir
docker compose up -d
powershell -ExecutionPolicy Bypass -File scripts\db-migrate.ps1  # randevu tablosu + en az yetkili DB kullanıcısı + yetki testleri
```

Ardından http://localhost:5678 adresini aç ve sahip (owner) hesabını güçlü bir şifreyle oluştur. Sonra Settings > Personal'dan 2FA'yı aç.

Randevu akışı (Akış 1):
1. n8n'de iki credential oluştur: **Header Auth** (Name `X-Api-Key`, Value `.env`'deki `RANDEVU_WEBHOOK_TOKEN`, Allowed domains: None) ve **Postgres** (Host `postgres`, Database `n8n`, User `klinik_app`, şifre `.env`'deki `KLINIK_DB_PASSWORD`).
2. Yeni workflow → sağ üst menü → **Import from File** → `n8n/akis1_randevu.json`. Webhook ve Postgres node'larında kendi credential'larını seç, sonra **Publish**.
3. Test: önce `$env:RANDEVU_WEBHOOK_TOKEN` değişkenine `.env`'deki değeri koy, sonra `python tools\fake_data.py uret` ve `python tools\fake_data.py gonder --url http://127.0.0.1:5678/webhook/randevu` (bkz. [tools/README.md](tools/README.md)).

Hatırlatma akışı (Akış 2):
1. `.env`'de `SMS_MOCK_TOKEN` olmalı (`new-env.ps1` üretir). Bu satırdan önce oluşturulmuş bir `.env` varsa satırı elle ekle (en az 32 karakter rastgele değer); yoksa `docker compose` hiç çalışmaz. Sonra `scripts\db-migrate.ps1`'i tekrar çalıştır (bildirim durumları güncellenir).
2. n8n'de **Header Auth** credential'ı oluştur: Name `X-Api-Key`, Value `.env`'deki `SMS_MOCK_TOKEN`, **Allowed HTTP Request Domains: Specific domains → `sms-mock`** (anahtar başka adrese gönderilemesin).
3. **Import from File** → `n8n/akis2_hatirlatma.json`. Postgres ve HTTP Request node'larında credential'ları seç, **Publish**. Her sabah 09:00 (İstanbul) çalışır; denemek için **Execute workflow**.
4. Kesinti denemesi: telefonu `0000` ile biten ya da e-postası `kesinti@…` olan randevular sahte sağlayıcıda 503 alır.

Randevu formu: `docker compose up -d` ile birlikte açılır → http://localhost:8081. Akış 1 yayında olmalı. Form, webhook anahtarını (`RANDEVU_WEBHOOK_TOKEN`) sunucu tarafında ekler; tarayıcı anahtarı hiç görmez.

AI asistan (Akış 3):
1. `scripts\db-migrate.ps1`'i tekrar çalıştır: `klinik_agent` kullanıcısını ve `.env`'e `AGENT_DB_PASSWORD`'ü ekler, yetki testlerini çalıştırır.
2. n8n'de üç credential oluştur:
   - **Postgres** `Klinik Agent DB`: User `klinik_agent`, şifre `.env`'deki `AGENT_DB_PASSWORD`.
   - **Header Auth** `Akis 1 Istemci Anahtari`: Name `X-Api-Key`, Value `RANDEVU_WEBHOOK_TOKEN`, **Allowed domains → `n8n`**.
   - **Google Gemini(PaLM) Api**: anahtar https://aistudio.google.com/apikey adresinden (faturalandırma kapalı), **Allowed domains → `generativelanguage.googleapis.com`**.
3. **Import from File** → önce `n8n/akis3_araclar.json`, sonra `n8n/akis3_asistan.json`. Credential'ları seç. Asistandaki dört araç node'unda alt akışı seç; alt akışın ayarlarında "This workflow can be called by" → sadece asistan. İkisini de **Publish**.
4. http://localhost:8081/sohbet

> Not: `docker-compose.yml` proje adını sabit tutar (`name: n8n_proje`). Aynı bilgisayarda iki ayrı klonu aynı anda çalıştırmayın: ikisi de aynı veritabanı volume'unu kullanır.

Sır taraması (yerelde, CI ile aynı Gitleaks sürümü):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\gitleaks.ps1
```

## Güvenlik

Ayrıntılar, CVE → önlem eşleştirmesi ve doğrulama testleri için: **[SECURITY.md](SECURITY.md)**

Özet:
- Sabit imaj sürümleri, `latest` yok
- Panel yalnızca localhost'ta (ağdan erişilemediği test edildi), Postgres dış ağdan izole
- n8n veritabanına superuser olmayan bir kullanıcıyla bağlanır
- Komut çalıştırma, disk erişimi, Git ve eski kod node'ları kapalı
- Code node'dan ortam değişkenlerine erişim kapalı
- Panel için sıkı içerik güvenlik politikası (CSP): önce sadece rapor modunda denendi, sonra zorunlu; panel sadece kendi adresine ve sürüm bildirimine bağlanabilir
- Telemetri kapalı; API anahtarı oluşturma kapalı (3.4.4'te `N8N_PUBLIC_API_DISABLED` rotaları kaldırmıyor, bkz. SECURITY.md)
- OWASP ZAP (pasif + API aktif tarama) ve 24 elle saldırı senaryosu: [docs/zap-ve-saldiri-testleri.md](docs/zap-ve-saldiri-testleri.md)
- Sırlar `.env` dosyasında (git dışı), Gitleaks yerelde ve CI'da
- CI her push ve PR'da: Gitleaks + Semgrep (`p/default`, bulgu varsa başarısız) + pytest. Action'lar commit SHA'sıyla, imajlar özetle (digest), Python paketleri SHA-256 özetiyle sabit ([.github/workflows](.github/workflows))

## Proje yapısı

```
docker-compose.yml   n8n + Postgres + sahte SMS sağlayıcısı + form, sertleştirme ayarları
init-data.sh         Postgres'te yetkisiz uygulama kullanıcısı (n8n'in kendisi için)
db/                  randevu şeması, bildirim kuyruğu, AI agent fonksiyonları (SQL); scripts\db-migrate.ps1 ile uygulanır
scripts/             .env üretici, DB migration + otomatik yetki testleri, yerel Gitleaks taraması
docs/randevu-api.md  randevu webhook sözleşmesi (alanlar, kurallar, hata kodları)
n8n/                 Akış 1, 2, 3 tanımları (JSON) ve Code node kodları; JSON'lar akisN_olustur.py ile üretilir
mock/                sahte SMS/e-posta sağlayıcısı (Python, sadece standart kütüphane)
web/                 randevu formu ve AI asistan sohbet sayfası (statik/) + anahtarı ekleyip n8n'e ileten küçük sunucu
tools/               Python: sözleşme kuralları, sahte veri üretici, pytest testleri (bkz. tools/README.md)
SECURITY.md          tehdit modeli, CVE tablosu, doğrulama
```

## Lisans notu
n8n, [Sustainable Use License](https://github.com/n8n-io/n8n/blob/master/LICENSE.md) ile lisanslıdır. Bu repo yalnızca kişisel ve portfolyo amaçlıdır.

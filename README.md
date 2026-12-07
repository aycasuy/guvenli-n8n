# Güvenli n8n: Sertleştirilmiş Kurulum + Veteriner Randevu Otomasyonu + AI Agent

Bu portfolyo projesi n8n otomasyon platformunu sertleştirilmiş şekilde kuruyor. Kurulum, 2025–2026'da çıkan kritik açıklar
(ör. **CVE-2026-21858 "Ni8mare"**, CVE-2025-68613) göz önünde bulundurularak yapıldı. Üzerinde bir veteriner kliniği için randevu
otomasyonu ve bir **AI mesaj asistanı** çalışacak. Asistana prompt injection saldırıları yapılıp sonuçları ölçülecek.

> **Devam eden proje.** Güncel durum aşağıdaki yol haritasında.

## Yol haritası

| Hafta | Konu | Durum |
|---|---|---|
| 1 | Sertleştirilmiş n8n + Postgres kurulumu, SECURITY.md, Gitleaks (yerel + CI) | ✅ Tamamlandı |
| 2 | Randevu otomasyonu (kimlik doğrulamalı webhook, doğrulama, hatırlatma) + Python sahte veri üretici | 🔄 Devam ediyor: randevu webhook'u (Akış 1) çalışıyor, kliniğe bildirimi aynı işlemde kuyruğa yazıyor ve 93/93 test vakasını geçiyor; en az yetkili DB rolü, Python sahte veri üretici + ~480 test hazır. Sırada: hatırlatma akışı ve form |
| 3 | n8n AI Agent: mesaj asistanı (aciliyet sınıflandırma, en az yetkili araçlar, loglama) | ⏳ |
| 4 | Saldırı testi: AI agent'a prompt injection, OWASP ZAP, Juice Shop'ta 5 güvenlik aracının karşılaştırması | ⏳ |
| 5 | Sunum: mimari diyagram, ekran görüntüleri, sonuç tabloları | ⏳ |

## Mimari (şimdilik)

```
  Tarayıcı ──► 127.0.0.1:5678 ──► [ n8n 3.4.4 ] ──(internal ağ)──► [ Postgres 18.7 ]
              (sadece bu bilgisayar)   │                       dışa kapalı, port yok
                                       └──(egress ağ)──► dış API'ler (SMS, LLM: Hafta 2-3)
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
- Telemetri kapalı, Public API kapalı
- Sırlar `.env` dosyasında (git dışı), Gitleaks yerelde ve CI'da; CI'daki action commit SHA'sı ile sabitli

## Proje yapısı

```
docker-compose.yml   n8n + Postgres, sertleştirme ayarları
init-data.sh         Postgres'te yetkisiz uygulama kullanıcısı (n8n'in kendisi için)
db/                  randevu şeması (SQL); scripts\db-migrate.ps1 ile uygulanır
scripts/             .env üretici, DB migration + otomatik yetki testleri, yerel Gitleaks taraması
docs/randevu-api.md  randevu webhook sözleşmesi (alanlar, kurallar, hata kodları)
n8n/                 Akış 1 tanımı (JSON) ve doğrulama kodu; JSON, akis1_olustur.py ile üretilir
tools/               Python: sözleşme kuralları, sahte veri üretici, pytest testleri (bkz. tools/README.md)
SECURITY.md          tehdit modeli, CVE tablosu, doğrulama
```

## Lisans notu
n8n, [Sustainable Use License](https://github.com/n8n-io/n8n/blob/master/LICENSE.md) ile lisanslıdır. Bu repo yalnızca kişisel ve portfolyo amaçlıdır.

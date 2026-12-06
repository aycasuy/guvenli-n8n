# Güvenli n8n: Sertleştirilmiş Kurulum + Veteriner Randevu Demosu

Bu dosya, claude.ai'daki bir sohbetten devralınan bağlamı içerir. Proje klasörünün köküne koy; Claude Code her oturumda otomatik okur.

## Amaç
İş başvurularında "bu kişi güvenli otomasyon sistemi kurabiliyor" dedirtecek, kanıtı olan bir portfolyo projesi.
- **Öğrenmek:** n8n (webhook, veritabanı, zamanlayıcı, mesajlaşma), sistem sertleştirme, güvenlik araçları.
- **Kanıtlamak:** çalışan sistem + 2026 n8n açıklarına karşı alınan önlemler + ölçülmüş araç sonuçları.
- **Görünür olmak:** temiz GitHub reposu, 1–2 LinkedIn paylaşımı, mülakatta anlatılabilir hikaye.
- Hedef pozisyonlar: siber güvenlik / güvenlik IT, junior yazılım, yapay zeka/otomasyon.

Veteriner kliniği sadece bir **senaryo**; asıl ürün beceriler ve kanıtı.

**Amaç OLMAYANLAR (kapsam şişmesin):** satılacak ürün (piyasada hazır veteriner yazılımları var), gösterişli site (basit form yeter), ödeme sistemi (bonus, en sona).

## Çalışma şekli
- Kullanıcı projeyi tek başına yürütüyor ve n8n'i yeni öğreniyor. **Her adımı kısaca açıkla** (ne yapıyoruz, neden); kullanıcı mülakatta kendisi anlatabilmeli.
- Her hafta sonunda gösterilebilir, çalışan bir durum olsun; yarım kalırsa bile o ana kadarki kısım yayınlanabilir olsun.
- Kişisel hesaplar kullanılır: GitHub `aycasuy`. Ajans hesapları KULLANILMAZ.
- Gerçek kişisel veri yok; sahte ama gerçekçi veri.
- Sırlar (`.env`, anahtarlar) asla commit'lenmez.

## Takvim (4 hafta)

### Hafta 1: Sertleştirilmiş kurulum
- Docker Compose: n8n (**en güncel sabit sürüm**, `latest` etiketi değil) + Postgres.
- `.env` + `.gitignore`; `N8N_ENCRYPTION_KEY` sabit ve gizli.
- Panel sadece localhost; kullanıcı hesabı + güçlü şifre (+ mümkünse 2FA).
- Sertleştirme ayarlarını araştır ve uygula (ör. riskli node'ları kısıtlama, Code node / ortam değişkeni erişimi, telemetri, dosya erişimi). **Sürüme özel ayar adlarını n8n'in güncel dokümanından doğrula, ezbere yazma.**
- `SECURITY.md` taslağı: 2026'da çıkan n8n açıkları (ör. CVE-2026-21858 "Ni8mare", CVE-2025-68613, CVE-2026-25049 ve yama atlatmaları) → hangi ayar/önlem hangi riski azaltıyor. Kaynakları linkle.
- Gitleaks'i yerelde ve CI'da çalıştır (gün 1).

### Hafta 2: Randevu demosu
- Postgres'te `randevular` tablosu (minimum kişisel veri).
- Akış 1, randevu talebi: kimlik doğrulamalı webhook → doğrulama (zorunlu alanlar, telefon/e-posta formatı, geçmiş tarih yok, mesai saati, çift randevu yok) → Postgres'e kayıt → kliniğe bildirim → onay mesajı. Hatalı veride anlamlı hata yanıtı.
- Akış 2, hatırlatma: her sabah 09:00 (Europe/Istanbul) → yarınki randevular → SMS/WhatsApp hatırlatma (test/sandbox modu veya mock; Türkiye'de standart kanal bu). E-posta yedek kanal olabilir.
- Basit HTML randevu formu (demo için).
- Sahte veri üretici (ör. 50 randevu, iptaller, hatalı girişler).

### Hafta 3: Saldırı testi + araç karşılaştırması
- Kendi kurulumuna: OWASP ZAP + elle senaryolar (korumasız webhook, sahte istek, hatalı/aşırı veri, yetki denemeleri). Bulgu → düzeltme → tekrar test.
- **Ayrı mini çalışma:** OWASP Juice Shop (JS/TS, belgelenmiş açıklar) üzerinde Semgrep CE, CodeQL, Gitleaks, Trivy/OSV-Scanner ve yapay zeka incelemesi. Hangi araç neyi buldu, yanlış alarm, süre → tablo. (Not: n8n akış JSON'ları statik analiz araçlarıyla anlamlı taranamaz; karşılaştırma bu yüzden Juice Shop'ta.) Yöntemin sınırlarını dürüstçe yaz.

### Hafta 4: Sunum
- README: ne yapar, mimari diyagram, ekran görüntüleri/GIF, tek komutla kurulum, güvenlik bölümü, karşılaştırma tablosu.
- CI: Gitleaks + Semgrep her PR'da.
- LinkedIn paylaşım taslakları: "n8n'i güvenli kurmak: 2026 açıklarından dersler" ve "Juice Shop'ta 5 güvenlik aracını test ettim."

### Bonus (bitirirsen)
- iyzico/PayTR sandbox ile kapora: webhook imza doğrulama, tutar kontrolü, mükerrer bildirim engeli.

## Notlar
- **n8n lisansı (Sustainable Use License):** portfolyo/kişisel/iç kullanım serbest; n8n'in kendisini ürün veya hosting olarak satmak kısıtlı. Ticari kullanım düşünülürse lisans tekrar incelenmeli.
- **Hazır skill/ajanlar:** GitHub'dan alınanlar güvenilmeyen kod sayılır; kurmadan önce içeriği okunmalı.

## İlk oturumda (kullanıcıya sor, sonra başla)
1. İşletim sistemi: Windows mu, Mac mi?
2. Docker Desktop kurulu ve çalışıyor mu? (`docker --version`)
3. Git kurulu mu, `aycasuy` hesabıyla GitHub'a bağlı mı?
Sonra: repo iskeleti (`docker-compose.yml`, `.env.example`, `.gitignore`, `README.md`, `SECURITY.md`) → n8n + Postgres ayağa kalksın → `http://localhost:5678` açılsın → ilk commit.

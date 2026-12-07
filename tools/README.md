# tools/

Projenin Python yardımcıları. **Python 3.11+** gerekir: `datetime.fromisoformat`'ın davranışı 3.10'da farklı.

| Dosya | Hafta | Ne yapar |
|---|---|---|
| `randevu_kurallari.py` | 2 | Webhook sözleşmesinin ([docs/randevu-api.md](../docs/randevu-api.md)) Python karşılığı. Testler bunu "doğru cevap" olarak kullanır. |
| `fake_data.py` | 2 | Sahte ama gerçekçi randevu verisi üretir: geçerli kayıtlar, 40 farklı hatalı senaryo, çift randevular ve iptaller. Webhook'a gönderip yanıtları karşılaştırabilir. |
| `prompt_injection.py` | 4 | AI asistana 19 prompt injection senaryosunu canlı uygular; sonucu yanıt + veritabanından otomatik değerlendirir, Markdown rapor üretir ([docs/prompt-injection.md](../docs/prompt-injection.md)). Her mesaj bir LLM çağrısıdır. |
| `zap_tara.py` | 4 | OWASP ZAP ile randevu API'sine aktif tarama (Docker, iç ağda). OpenAPI tanımını kendisi üretir, raporu başlıksız özetler, taramada açılan randevuları iptal eder ([docs/zap-ve-saldiri-testleri.md](../docs/zap-ve-saldiri-testleri.md)). Webhook anahtarı ekrana/komut satırına yazılmaz. |
| `saldiri_senaryolari.py` | 4 | Kuruluma özel 24 elle saldırı senaryosu (anahtarsız webhook, CSRF, yol geçişi, `__proto__`, public API, port yayını...). Gerçek anahtar kullanmaz, LLM çağırmaz. |
| `compare_results.py` | 4 | Güvenlik araçlarının çıktılarını (SARIF/JSON) Juice Shop'un kaynak koddaki açık işaretlerine (cevap anahtarı) göre puanlar: hangi açığı hangi araç tam satırında buldu; bağımlılık tarayıcılarını birbirleriyle karşılaştırır, Markdown + JSON üretir ([docs/juice-shop-karsilastirma.md](../docs/juice-shop-karsilastirma.md)). Bağımlılıksız. Taramalar: `scripts/juice_shop_tara.sh`, yapay zeka için ipuçsuz kopya: `scripts/juice_shop_kor_kopya.py`. |

## Kurulum

```powershell
py -3.11 -m venv .venv
.venv\Scripts\python.exe -m pip install --require-hashes --only-binary :all: -r tools\requirements.txt   # sadece pytest, özetleri doğrulanarak; fake_data.py bağımlılıksız
```

## Kullanım

```powershell
# 50 geçerli + 40 hatalı + 3 çift randevu vakası
.venv\Scripts\python.exe tools\fake_data.py uret --adet 50 --cikti data\vakalar.json

# Webhook'a gönder ve beklenen/gelen yanıtları karşılaştır (Akış 1 hazır olunca)
$env:RANDEVU_WEBHOOK_TOKEN = "<token>"      # komut satırına argüman olarak YAZILMAZ
.venv\Scripts\python.exe tools\fake_data.py gonder --girdi data\vakalar.json --url http://localhost:5678/webhook/randevu

# Veritabanını hatırlatma akışı testi için doldur (ilk randevular yarına, %20'si iptal)
.venv\Scripts\python.exe tools\fake_data.py sql --adet 30 --iptal-orani 0.2 --cikti data\seed.sql
```

- **Göndermeden hemen önce yeniden üretin.** Vakalar üretildikleri ana göre geçerlidir; ilk slot ertesi gün 09:00'dır. Ertesi gün aynı dosyayı göndermek geçerli vakaları `GECMIS_TARIH` yapar. Aynı dosyayı ikinci kez göndermek de `SLOT_DOLU` yapar. Yeni deneme için farklı `--tohum` kullanın.
- `gonder` güvenlik önlemleri:
  - Sadece localhost'a gönderir; başka adres için `--uzak-izin` gerekir.
  - HTTP yönlendirmelerini izlemez ve sistem proxy'sini kullanmaz, böylece token başka bir adrese sızamaz.
  - Token'ı hiçbir çıktıda göstermez.
- Üretilen veriler uydurmadır. E-postalar `.test` alan adındadır (gerçekte var olamaz). Telefonlar rastgeledir ve gerçek bir kişiye ait olabilir, bu yüzden hatırlatma akışı gerçek SMS göndermez.

## Testler

```powershell
.venv\Scripts\python.exe -m pytest                                    # birim testleri (~660)
$env:ENTEGRASYON = "1"; .venv\Scripts\python.exe -m pytest -m entegrasyon   # gerçek Postgres'e karşı
```

- **Birim testleri:** Her senaryo haftanın 7 günü × 4 farklı saat için çalışır. Böylece "yarın Pazar mı" gibi tarih sınırı hataları yakalanır.
- **AI asistan (`test_n8n_akis3.py`):** üretilen akışların güvenlik yapısını korur (telefonu model dolduramaz, her DB bağlantısı `klinik_agent`, kota LLM'den önce) ve Code node'larını Node.js ile çalıştırır. LLM çağırmaz.
- **AI agent veritabanı (`test_entegrasyon_agent.py`, `ENTEGRASYON=1`):** fonksiyonları `klinik_agent` yetkisiyle çağırır: başkasının randevusu, deneme sınırı, erteleme, kota, maskeleme. Her şey geri alınır.
- **Form sunucusu (`test_form_sunucu.py`):** arkasına sahte bir n8n koyup CSRF, boyut, yanıt süzme, yönlendirme, zaman aşımı ve hız sınırını dener.
- **Sahte sağlayıcı (`test_sms_mock.py`):** mock/sms_mock.py'yi gerçek bir HTTP sunucusu olarak başlatıp anahtar, boyut, kesinti, maskeleme ve tekrar `ref` davranışını dener.
- **Entegrasyon testleri:** Python'un geçerli dediği her verinin gerçek veritabanından da geçtiğini doğrular. Akış 2'nin SQL durum makinesi de sabit bir "şimdi" ile burada test edilir. Hepsi `ROLLBACK` ile geri alınır, tabloya kalıcı bir şey yazılmaz.

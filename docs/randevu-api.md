# Randevu webhook sözleşmesi (v1)

Bu belge Akış 1'in (randevu talebi) kabul ettiği veriyi ve verdiği yanıtları tanımlar.
`tools/randevu_kurallari.py` bu kuralların Python karşılığıdır. Sahte veri üreticisi ve testleri buna dayanır.
Veritabanındaki CHECK kısıtları ([db/001](../db/001_klinik_randevular.sql)) aynı kuralların son savunma hattıdır.

## İstek

`POST /webhook/randevu` · `Content-Type: application/json` · Başlık: `X-Api-Key: <token>`

```json
{
  "sahip_adi": "Ayşe Yılmaz",
  "telefon": "+905321234567",
  "eposta": "ayse@ornek.test",
  "hayvan_adi": "Pamuk",
  "hayvan_turu": "kedi",
  "sebep": "Yıllık aşı",
  "randevu_zamani": "2026-12-14T10:00:00+03:00",
  "kvkk_onay": true
}
```

| Alan | Zorunlu | Kural |
|---|---|---|
| `sahip_adi` | evet | metin, boşluklar kırpıldıktan sonra 2–60 karakter |
| `telefon` | evet | `+905` ile başlayan 13 karakter (`+905XXXXXXXXX`) |
| `eposta` | hayır | `null`, ya da en fazla 254 karakterlik basit e-posta biçimi |
| `hayvan_adi` | evet | metin, kırpıldıktan sonra 1–40 karakter |
| `hayvan_turu` | evet | tam olarak şunlardan biri: `kedi`, `kopek`, `kus`, `tavsan`, `diger` |
| `sebep` | hayır | `null`, ya da en fazla 200 karakter |
| `randevu_zamani` | evet | Tam olarak `YYYY-AA-GGTSS:DD:ss` + isteğe bağlı `.kesir` (1–6 hane) + `Z` veya `±SS:DD`. Gelecekte, en fazla 60 gün ileride. Pzt–Cmt 09:00–17:30 (İstanbul). Dakika 00 veya 30, saniye 00. Diğer ISO 8601 yazımları (hafta tarihi `2026-W50-2`, virgüllü kesir, boşlukla ayrılmış tarih-saat, `+0300`) **kabul edilmez** |
| `kvkk_onay` | evet | JSON `true` (`"true"` metni kabul edilmez) |

Kaydetmeden önce temizleme yapılır:
- Tüm metinler baştan ve sondan kırpılır: boşluklar ve görünmez karakterler (U+200B–U+200D, U+2060, U+FEFF). Uzunluk sınırları kırpılmış değere uygulanır. Sadece görünmez karakterden oluşan zorunlu alan "boş" sayılır.
- İsteğe bağlı bir alan boş metinse (`""`, formlar boş alanı böyle gönderir) `null` olarak kaydedilir.
- `randevu_zamani` İstanbul saatine çevrilip tek biçimde kaydedilir (`2026-12-08T10:00:00+03:00`).

Ek kurallar:
- **Bilinmeyen alan reddedilir.** Fazladan gönderilen alan (ör. `durum`, `id`) sessizce yok sayılmaz, hata döner. Böylece istemci, veritabanında kendisinin belirlememesi gereken alanları (ör. `durum: "iptal"`) gönderemez (mass assignment).
- Metin alanlarında şunlar kabul edilmez (`GECERSIZ_KARAKTER`):
  - Kontrol karakterleri: C0 (`\x00`–`\x1f`), DEL ve C1 (`\x7f`–`\x9f`)
  - Unicode satır/paragraf ayırıcıları (U+2028, U+2029)
  - Yön değiştirme karakterleri (U+202A–U+202E, U+2066–U+2069)
  - Tek başına kalmış UTF-16 vekil kodları

  Sebebi: log enjeksiyonu, metni ters gösterip kandırma ve veritabanına yazılamayan geçersiz Unicode.
- JSON en fazla makul derinlikte olmalı; aşırı iç içe gövde `GECERSIZ_GOVDE` döner.
- İstek gövdesi en fazla 4 KB olmalıdır.

## Yanıtlar

| Durum | Gövde | Ne zaman |
|---|---|---|
| `201` | `{"takip_kodu": "K7M4PX", "randevu_zamani": "..."}` | Randevu oluşturuldu. `takip_kodu` 6 karakterlik randevu kodudur (2-9 ve I/O hariç büyük harfler, en az bir harf ve bir rakam); iptal/erteleme bununla yapılır |
| `400` | `{"hata": "<KOD>", "mesaj": "<Türkçe açıklama>"}` | Doğrulama hatası |
| `403` | `Authorization data is wrong!` (n8n'in kendi yanıtı) | Token yok veya yanlış |
| `409` | `{"hata": "SLOT_DOLU", "mesaj": "..."}` | O saatte aktif bir randevu zaten var |
| `409` | `{"hata": "COK_RANDEVU", "mesaj": "..."}` | Bu telefonun zaten 3 aktif, gelecekteki randevusu var |
| `422` | (n8n'in kendi yanıtı) | Gövde JSON olarak çözülemedi (n8n, akış başlamadan reddeder) |
| `500` | `{"hata": "SUNUCU_HATASI", "mesaj": "..."}` | Veritabanına yazılamadı (ayrıntı yanıta konmaz) |

**Hata yanıtları asla veritabanı hata metnini içermez.** Postgres hata ayrıntısı satırın tamamını (telefon dahil) içerdiği için yanıtlara konmaz.

### Hata kodları

| Kod | Anlam |
|---|---|
| `GECERSIZ_GOVDE` | Gövde JSON nesnesi değil veya 4 KB'tan büyük |
| `EKSIK_ALAN` | Zorunlu alan yok veya boş |
| `BILINMEYEN_ALAN` | Sözleşmede olmayan bir alan gönderildi |
| `GECERSIZ_TIP` | Alanın türü yanlış (ör. `kvkk_onay: "true"`) |
| `ALAN_COK_UZUN` / `ALAN_COK_KISA` | Uzunluk sınırı aşıldı |
| `GECERSIZ_KARAKTER` | Kontrol karakteri var |
| `GECERSIZ_TELEFON` / `GECERSIZ_EPOSTA` / `GECERSIZ_TUR` | Biçim hatası |
| `GECERSIZ_ZAMAN` | ISO 8601 değil veya saat dilimi yok |
| `GECMIS_TARIH` / `COK_ILERI_TARIH` | Geçmişte veya 60 günden ileride |
| `MESAI_DISI` | Pazar günü ya da 09:00–17:30 dışı |
| `SLOT_DISI` | Dakika 00 veya 30 değil, ya da saniye var |
| `KVKK_ONAY_YOK` | `kvkk_onay` `true` değil |
| `SLOT_DOLU` | Çift randevu (409) |
| `COK_RANDEVU` | Telefon başına en fazla 3 aktif gelecek randevu (409) |

Bir istekte birden fazla hata varsa **ilk** hata döner. Kontrol sırası:
1. Gövde
2. Bilinmeyen alan
3. Eksik zorunlu alan (`null`, ya da kırpılınca boş metin)
4. Alanlar, istek tablosundaki sırayla. Her alanda önce tür, sonra karakter, sonra uzunluk, sonra biçim kontrol edilir. Zaman alanı için ayrıca geçmiş/ileri tarih, mesai ve slot kontrolleri yapılır.

`COK_RANDEVU` ve `SLOT_DOLU` en son, veritabanına yazarken ortaya çıkar (önce `COK_RANDEVU` bakılır).
Telefon başına sınırı veritabanındaki tetikleyici de zorlar (`db/001`): aynı telefondan aynı anda
gelen isteklerden sınırı aşan, sorgudaki ön kontrolü geçse bile tetikleyiciye takılır ve `500` alır.

### n8n'e özgü davranışlar (canlı test edildi)

- **Bozuk JSON** akışa hiç ulaşmaz: n8n `422` döner. **Boş gövde** n8n'de `{}` olur, bu yüzden `EKSIK_ALAN` döner.
- **Sıkıştırılmış gövde** (`Content-Encoding: gzip`): n8n gövdeyi açar ama `Content-Length` sıkıştırılmış boyutu gösterir.
  Bu yüzden 4 KB sınırı açılmış gövdeye de uygulanır (459 baytlık gzip, 300 KB'lık metne açılıyordu → `GECERSIZ_GOVDE`).
- Akış: [n8n/akis1_randevu.json](../n8n/akis1_randevu.json), doğrulama kodu: [n8n/akis1_dogrulama.js](../n8n/akis1_dogrulama.js).

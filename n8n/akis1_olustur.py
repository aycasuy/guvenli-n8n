"""n8n/akis1_randevu.json'u üretir: Akış 1'in (randevu talebi) n8n workflow tanımı.

Code node'unun içeriği n8n/akis1_dogrulama.js'ten alınır, böylece testlerden geçen kod ile
n8n'e yüklenen kod aynı kalır. Çalıştır:  python n8n/akis1_olustur.py
Çıktıda sır yoktur: credential'lar sadece ID ve adla anılır (değerleri n8n'de şifreli durur).
"""

import json
from pathlib import Path

KLASOR = Path(__file__).resolve().parent
WEBHOOK_CRED = {"httpHeaderAuth": {"id": "j9BOwkp5JjyiZnlz", "name": "Randevu Webhook Anahtari"}}
DB_CRED = {"postgres": {"id": "8NFGGIwHbRITf2Ft", "name": "Klinik DB (klinik_app)"}}

INSERT = """-- Sorgu metni sabit; değerler $1..$8 yer tutucularına node tarafından (pg-promise) kaçışlanarak
-- yerleştirilir. Kullanıcı verisi SQL komutu olarak çalışamaz (SQL injection yok).
-- Tek komut (transactional outbox): randevu, kliniğe "yeni randevu" ve müşteriye onay bildirimi
-- birlikte yazılır ya da hiçbiri yazılmaz (db/002_klinik_bildirimler.sql).
-- ON CONFLICT (slot) DO NOTHING: slot doluysa hata yerine boş takip_kodu döner, sonraki If 409 verir.
-- Hedef açıkça yazılı: başka bir benzersizlik çakışması (randevu kodu, çok nadir) "slot dolu" diye
-- yutulmasın, hata çıkışına (500) gitsin.
-- Böylece Postgres hata metni (telefon dahil satırın tamamını içerir) hiçbir yere taşınmaz.
-- Telefon başına en fazla 3 aktif gelecek randevu (db/001, tetikleyici). Sorgu sayıyı
-- önceden bakar ki kullanıcı anlamlı bir 409 alsın; aynı anda gelen iki istekte sayım
-- yarışını tetikleyicideki kilit kapatır (o durumda hata çıkışı, 500).
WITH sayi AS (
  SELECT count(*) AS n FROM klinik.randevular
   WHERE telefon = $2 AND durum = 'aktif' AND randevu_zamani > now()
), yeni AS (
  INSERT INTO klinik.randevular
    (sahip_adi, telefon, eposta, hayvan_adi, hayvan_turu, sebep, randevu_zamani, kvkk_onay)
  SELECT $1, $2, $3, $4, $5, $6, $7::timestamptz, $8
   WHERE (SELECT n FROM sayi) < 3
  ON CONFLICT (randevu_zamani) WHERE durum = 'aktif' DO NOTHING
  RETURNING id, kisa_kod
), bildirim AS (
  -- Mesaj metnini veritabanı şablondan üretir (trigger); akış sadece türü ve kanalı söyler.
  INSERT INTO klinik.bildirimler (randevu_id, tur, kanal)
  SELECT id, 'yeni_randevu', 'klinik' FROM yeni
), onay AS (
  -- Müşteriye onay e-postası (Akış 4 gönderir): sadece izin listesindeki adreslere (db/004).
  INSERT INTO klinik.bildirimler (randevu_id, tur, kanal)
  SELECT id, 'onay', 'eposta' FROM yeni WHERE klinik.eposta_izinli_mi($3)
)
-- Her zaman tek satır: takip_kodu (yazıldıysa; kullanıcıya gösterilen 6 karakterlik randevu
-- kodu, db/001) ve cok_randevu (sınır doluysa true).
-- takip_kodu boş ve cok_randevu false ise slot doludur (ON CONFLICT), 409 SLOT_DOLU.
SELECT (SELECT y.kisa_kod FROM yeni y) AS takip_kodu,
       (SELECT n FROM sayi) >= 3 AS cok_randevu;"""

PARAMS = ("={{ [ $json.veri.sahip_adi, $json.veri.telefon, $json.veri.eposta, $json.veri.hayvan_adi, "
          "$json.veri.hayvan_turu, $json.veri.sebep, $json.veri.randevu_zamani, $json.veri.kvkk_onay ] }}")


def kosul(sol: str, tip: str, islem: str) -> dict:
    return {
        "conditions": {
            "options": {"caseSensitive": True, "leftValue": "", "typeValidation": "strict", "version": 2},
            "conditions": [{"id": "k1", "leftValue": sol, "rightValue": "",
                            "operator": {"type": tip, "operation": islem, "singleValue": True}}],
            "combinator": "and",
        },
        "options": {},
    }


def yanit(ad: str, kod: int, govde: str, konum: list) -> dict:
    return {"name": ad, "type": "n8n-nodes-base.respondToWebhook", "typeVersion": 1.5, "position": konum,
            "parameters": {"respondWith": "json", "responseBody": "={{ JSON.stringify(" + govde + ") }}",
                           "options": {"responseCode": kod}}}


def olustur() -> dict:
    nodes = [
        {"name": "Webhook", "type": "n8n-nodes-base.webhook", "typeVersion": 2.2, "position": [0, 0],
         "webhookId": "ccf3b18c-8b1f-49b3-b57e-b7fcf0742297", "credentials": WEBHOOK_CRED,
         "parameters": {"httpMethod": "POST", "path": "randevu", "authentication": "headerAuth",
                        "responseMode": "responseNode", "options": {}}},
        {"name": "Dogrula", "type": "n8n-nodes-base.code", "typeVersion": 2, "position": [240, 0],
         "parameters": {"mode": "runOnceForEachItem", "language": "javaScript",
                        "jsCode": (KLASOR / "akis1_dogrulama.js").read_text(encoding="utf-8")}},
        {"name": "Gecerli mi?", "type": "n8n-nodes-base.if", "typeVersion": 2.4, "position": [480, 0],
         "parameters": kosul("={{ $json.gecerli }}", "boolean", "true")},
        yanit("400 Hatali Istek", 400, "{ hata: $json.hata, mesaj: $json.mesaj }", [720, 200]),
        {"name": "Randevu Kaydet", "type": "n8n-nodes-base.postgres", "typeVersion": 2.9, "position": [720, -100],
         "credentials": DB_CRED, "alwaysOutputData": True, "onError": "continueErrorOutput",
         "parameters": {"operation": "executeQuery", "query": INSERT,
                        "options": {"queryReplacement": PARAMS}}},
        {"name": "Kaydedildi mi?", "type": "n8n-nodes-base.if", "typeVersion": 2.4, "position": [960, -200],
         # Sorgu her zaman bir satır döner; takip_kodu null ise kayıt yapılmadı.
         "parameters": kosul("={{ typeof $json.takip_kodu === 'string' && $json.takip_kodu.length > 0 }}",
                             "boolean", "true")},
        yanit("201 Olusturuldu", 201,
              "{ takip_kodu: $json.takip_kodu, randevu_zamani: $('Dogrula').item.json.veri.randevu_zamani }",
              [1200, -300]),
        # 409'lar sadece olumlu kanıtla: sorgunun cok_randevu sütunu true ya da false olmalı.
        # Node sorgudan önce hata verirse (ör. credential okunamadı) girdi öğesi aynen çıkar
        # (cok_randevu yok); o durumda "slot dolu" demek yanlış olur, 500 döner.
        {"name": "Sinir Dolu mu?", "type": "n8n-nodes-base.if", "typeVersion": 2.4, "position": [1200, -100],
         "parameters": kosul("={{ $json.cok_randevu === true }}", "boolean", "true")},
        yanit("409 Cok Randevu", 409,
              "{ hata: 'COK_RANDEVU', mesaj: 'Bu telefonla en fazla 3 aktif randevu alınabilir. "
              "Yeni randevu için önce birini iptal edin.' }",
              [1440, -150]),
        {"name": "Slot Dolu mu?", "type": "n8n-nodes-base.if", "typeVersion": 2.4, "position": [1440, 0],
         "parameters": kosul("={{ $json.cok_randevu === false }}", "boolean", "true")},
        yanit("409 Slot Dolu", 409,
              "{ hata: 'SLOT_DOLU', mesaj: 'Bu saatte başka bir randevu var, lütfen başka bir saat seçin.' }",
              [1680, -50]),
        yanit("500 Sunucu Hatasi", 500,
              "{ hata: 'SUNUCU_HATASI', mesaj: 'Randevu şu an kaydedilemedi, lütfen daha sonra tekrar deneyin.' }",
              [960, 100]),
    ]
    baglanti = lambda *hedefler: {"main": [[{"node": h, "type": "main", "index": 0}] if h else [] for h in hedefler]}
    connections = {
        "Webhook": baglanti("Dogrula"),
        "Dogrula": baglanti("Gecerli mi?"),
        "Gecerli mi?": baglanti("Randevu Kaydet", "400 Hatali Istek"),
        "Randevu Kaydet": baglanti("Kaydedildi mi?", "500 Sunucu Hatasi"),
        "Kaydedildi mi?": baglanti("201 Olusturuldu", "Sinir Dolu mu?"),
        "Sinir Dolu mu?": baglanti("409 Cok Randevu", "Slot Dolu mu?"),
        "Slot Dolu mu?": baglanti("409 Slot Dolu", "500 Sunucu Hatasi"),
    }
    settings = {
        "executionOrder": "v1",
        "timezone": "Europe/Istanbul",
        # Başarılı çalıştırmalar kaydedilmez: kayıtta telefon/e-posta ve X-Api-Key başlığı olurdu.
        "saveDataSuccessExecution": "none",
        "saveDataErrorExecution": "all",
        "saveManualExecutions": False,
        "executionTimeout": 30,
    }
    return {"name": "Akis 1 - Randevu Talebi", "nodes": nodes, "connections": connections, "settings": settings}


if __name__ == "__main__":
    hedef = KLASOR / "akis1_randevu.json"
    hedef.write_text(json.dumps(olustur(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"yazıldı: {hedef}")

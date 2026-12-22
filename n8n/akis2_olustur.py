"""n8n/akis2_hatirlatma.json'u üretir: Akış 2'nin (randevu hatırlatma) n8n workflow tanımı.

Her sabah 09:00 (Europe/Istanbul):
  1. Şimdiden yarın gece yarısına kadarki aktif randevular için klinik.bildirimler'e
     "hatırlatma / sms" satırı ekle (outbox). Pencere "yarın" değil "şimdi..yarının sonu":
     09:00 çalışması kaçarsa (n8n kapalıydı) ya da randevu 09:00'dan sonra alındıysa,
     sonraki (elle) çalıştırma eksiği tamamlar.
  2. Bekleyen SMS'leri SAHİPLEN ("gonderiliyor"), sonra gönder. Başarılı -> "gonderildi".
     Hata -> "hata" + e-postası olan müşteri için "hatırlatma / eposta" satırı (yedek kanal).
  3. Bekleyen e-postaları aynı şekilde sahiplenip sahte sağlayıcıya gönder. İzin listesindeki
     (gerçek) adreslerin e-postasını bu akış değil, Akış 4 (Gmail) gönderir.

Önce sahiplen, sonra gönder: aynı anda iki çalıştırma (ör. 09:00 + elle) aynı satırı alamaz;
gönderimden sonra çöken bir çalıştırmanın satırı "gonderiliyor"da kalır, tekrar gönderilmez.
Yani teslim "en fazla bir kez": çift SMS yerine (nadiren) eksik SMS tercih edildi.

Mesaj metnini veritabanı şablondan üretir (db/002); akış metin yazamaz, sadece gönderir.
Çalıştır:  python n8n/akis2_olustur.py
Çıktıda sır yoktur: credential'lar sadece ID ve adla anılır.
"""

import json
from pathlib import Path

KLASOR = Path(__file__).resolve().parent
DB_CRED = {"postgres": {"id": "8NFGGIwHbRITf2Ft", "name": "Klinik DB (klinik_app)"}}
SMS_CRED = {"httpHeaderAuth": {"id": "E6mLKptVDpBEnmtc", "name": "SMS Mock Anahtari"}}
SAGLAYICI = "http://sms-mock:8080"
# İzin listesindeki adreslere gerçek e-posta gider (Akış 4, Gmail); bu akış onları almaz.
GERCEK_DEGIL = "\n    AND NOT klinik.eposta_izinli_mi(r2.eposta)"
EN_FAZLA = 200  # bir çalıştırmada kanal başına en fazla gönderim (kaçak döngüye karşı tavan)

# "Yarının sonu" (İstanbul saatiyle). Pencere: şimdiden yarın gece yarısına kadar.
# Aralık sorgusu randevular_zaman_idx indeksini kullanır.
YARIN_SONU = "(date_trunc('day', now() AT TIME ZONE 'Europe/Istanbul') + interval '2 day') AT TIME ZONE 'Europe/Istanbul'"

OLUSTUR = f"""-- Yarının sonuna kadarki her aktif randevu için bir SMS hatırlatması. Mesajı trigger yazar.
-- UNIQUE (randevu_id, tur, kanal) + ON CONFLICT: akış tekrar çalışsa da ikinci satır oluşmaz.
INSERT INTO klinik.bildirimler (randevu_id, tur, kanal)
SELECT id, 'hatirlatma', 'sms'
FROM klinik.randevular
WHERE durum = 'aktif'
  AND randevu_zamani > now()
  AND randevu_zamani < {YARIN_SONU}
ON CONFLICT DO NOTHING;"""


def sahiplen(kanal: str, alici: str, ek_kosul: str = "") -> str:
    return f"""-- Gönderilmeyi bekleyen {kanal} hatırlatmalarını SAHİPLEN ("gonderiliyor") ve döndür.
-- FOR UPDATE SKIP LOCKED + "durum = 'bekliyor'" yeniden kontrolü: aynı anda çalışan iki akış
-- aynı satırı alamaz. İptal edilen ya da saati geçmiş randevuya mesaj gitmez.
-- Sadece gönderim için gereken alanlar döner (ad, sebep vb. yok).
-- En üstte SELECT var: n8n 0 satırda hiç öğe üretmez, gönderim node'u çalışmaz.
-- MATERIALIZED şart: LIMIT + FOR UPDATE doğrudan IN (...) içinde olursa Postgres alt sorguyu
-- yeniden çalıştırıp LIMIT'i aşabilir.
WITH secilen AS MATERIALIZED (
  SELECT b2.id
  FROM klinik.bildirimler b2
  JOIN klinik.randevular r2 ON r2.id = b2.randevu_id
  WHERE b2.tur = 'hatirlatma' AND b2.kanal = '{kanal}' AND b2.durum = 'bekliyor'
    AND r2.durum = 'aktif' AND r2.{alici} IS NOT NULL{ek_kosul}
    AND r2.randevu_zamani > now()
    AND r2.randevu_zamani < {YARIN_SONU}
  ORDER BY b2.id
  LIMIT {EN_FAZLA}
  FOR UPDATE OF b2 SKIP LOCKED
), alinan AS (
  UPDATE klinik.bildirimler b SET durum = 'gonderiliyor'
  FROM klinik.randevular r
  WHERE r.id = b.randevu_id AND b.durum = 'bekliyor' AND b.id IN (SELECT id FROM secilen)
  RETURNING b.id, r.{alici} AS alici, b.mesaj
)
SELECT id, alici, mesaj FROM alinan ORDER BY id;"""


# Sadece bu çalıştırmanın sahiplendiği ("gonderiliyor") satır işaretlenir.
GONDERILDI = "UPDATE klinik.bildirimler SET durum = 'gonderildi' WHERE id = $1 AND durum = 'gonderiliyor';"
HATA = "UPDATE klinik.bildirimler SET durum = 'hata' WHERE id = $1 AND durum = 'gonderiliyor';"

SMS_HATA_YEDEK = """-- SMS gitmedi: satırı "hata" yap ve müşterinin e-postası varsa e-posta hatırlatması ekle.
-- Tek komut: ya ikisi birden olur ya hiçbiri (yedek kaybolmaz).
WITH hata AS (
  UPDATE klinik.bildirimler SET durum = 'hata'
  WHERE id = $1 AND durum = 'gonderiliyor'
  RETURNING randevu_id
)
INSERT INTO klinik.bildirimler (randevu_id, tur, kanal)
SELECT r.id, 'hatirlatma', 'eposta'
FROM hata h JOIN klinik.randevular r ON r.id = h.randevu_id
WHERE r.eposta IS NOT NULL AND r.durum = 'aktif'
ON CONFLICT DO NOTHING;"""


def postgres(ad: str, sorgu: str, konum: list, parametre: str | None = None, bir_kez: bool = False) -> dict:
    node = {"name": ad, "type": "n8n-nodes-base.postgres", "typeVersion": 2.9, "position": konum,
            "credentials": DB_CRED,
            "parameters": {"operation": "executeQuery", "query": sorgu,
                           "options": {"queryReplacement": parametre} if parametre else {}}}
    if bir_kez:
        # Girdi kaç öğe olursa olsun sorgu bir kez çalışır.
        node["executeOnce"] = True
    return node


def gonder(ad: str, yol: str, konum: list) -> dict:
    """Sağlayıcıya tek mesaj gönderen HTTP Request node'u. Hata 2. çıkışa gider (akış durmaz)."""
    govde = ("={{ JSON.stringify({ to: $json.alici, text: $json.mesaj, ref: String($json.id) }) }}")
    return {"name": ad, "type": "n8n-nodes-base.httpRequest", "typeVersion": 4.2, "position": konum,
            "credentials": SMS_CRED, "onError": "continueErrorOutput",
            "parameters": {
                "method": "POST", "url": f"{SAGLAYICI}/{yol}",
                # Anahtar credential'dan gelir. Credential'ın "Allowed HTTP Request Domains" ayarı
                # sadece "sms-mock" (n8n'de elle ayarlanır, README); başka adrese gönderilemez.
                "authentication": "genericCredentialType", "genericAuthType": "httpHeaderAuth",
                "sendBody": True, "specifyBody": "json", "jsonBody": govde,
                "options": {
                    "timeout": 5000,
                    # Aynı anda en fazla 5 istek (sağlayıcıyı ve mock'un iş parçacıklarını boğmamak için).
                    "batching": {"batch": {"batchSize": 5, "batchInterval": 200}},
                    # Yönlendirme izlenmez: anahtar başka bir adrese taşınamasın.
                    "redirect": {"redirect": {"followRedirects": False}},
                },
            }}


def ref(kaynak: str) -> str:
    """İşaretlenecek bildirim id'si: HTTP yanıtı değil, gönderilen öğenin kendisi (paired item)."""
    return "={{ [ $('" + kaynak + "').item.json.id ] }}"


def olustur() -> dict:
    nodes = [
        {"name": "Her Sabah 09:00", "type": "n8n-nodes-base.scheduleTrigger", "typeVersion": 1.2,
         "position": [0, 0],
         "parameters": {"rule": {"interval": [{"field": "days", "triggerAtHour": 9}]}}},
        postgres("Hatirlatmalari Olustur", OLUSTUR, [240, 0], bir_kez=True),
        # --- 1. aşama: SMS (üstte). n8n v1 sırası: üstteki dal tamamen biter, sonra alttaki başlar.
        postgres("Gonderilecek SMSler", sahiplen("sms", "telefon"), [480, -200], bir_kez=True),
        gonder("SMS Gonder", "sms", [720, -200]),
        postgres("SMS Gonderildi", GONDERILDI, [960, -300], ref("Gonderilecek SMSler")),
        postgres("SMS Hatasi + E-posta Yedegi", SMS_HATA_YEDEK, [960, -100], ref("Gonderilecek SMSler")),
        # --- 2. aşama: e-posta (altta). SMS aşamasında oluşan yedekleri de görür.
        postgres("Gonderilecek E-postalar", sahiplen("eposta", "eposta", GERCEK_DEGIL), [480, 200], bir_kez=True),
        gonder("E-posta Gonder", "eposta", [720, 200]),
        postgres("E-posta Gonderildi", GONDERILDI, [960, 100], ref("Gonderilecek E-postalar")),
        postgres("E-posta Hatasi", HATA, [960, 300], ref("Gonderilecek E-postalar")),
        # --- Ayrı dal (en altta, hatırlatmalardan sonra çalışır): AI asistan kayıtlarının saklama
        # süresi. Sohbet olmayan günlerde de eski kayıtlar silinsin (db/003, agent.temizle).
        # klinik_app sadece bu fonksiyonu çağırabilir, kayıtları okuyamaz. Hata hatırlatmaları
        # etkilemez: dal bağımsız ve hata olursa akış devam eder.
        dict(postgres("Agent Kayitlarini Temizle", "SELECT agent.temizle() AS silinen;", [240, 500],
                      bir_kez=True), onError="continueRegularOutput"),
    ]
    baglanti = lambda *cikislar: {"main": [[{"node": h, "type": "main", "index": 0} for h in c] for c in cikislar]}
    connections = {
        "Her Sabah 09:00": baglanti(["Hatirlatmalari Olustur", "Agent Kayitlarini Temizle"]),
        "Hatirlatmalari Olustur": baglanti(["Gonderilecek SMSler", "Gonderilecek E-postalar"]),
        "Gonderilecek SMSler": baglanti(["SMS Gonder"]),
        "SMS Gonder": baglanti(["SMS Gonderildi"], ["SMS Hatasi + E-posta Yedegi"]),
        "Gonderilecek E-postalar": baglanti(["E-posta Gonder"]),
        "E-posta Gonder": baglanti(["E-posta Gonderildi"], ["E-posta Hatasi"]),
    }
    settings = {
        "executionOrder": "v1",
        "timezone": "Europe/Istanbul",
        # Başarılı çalıştırmalar kaydedilmez: kayıtta telefon ve e-posta olurdu. Hatalı çalıştırmalar
        # hata ayıklama için 7 gün tutulur ve telefon/e-posta İÇERİR (SECURITY.md, kalan riskler).
        "saveDataSuccessExecution": "none",
        "saveDataErrorExecution": "all",
        "saveManualExecutions": False,
        "executionTimeout": 300,
    }
    return {"name": "Akis 2 - Randevu Hatirlatma", "nodes": nodes, "connections": connections,
            "settings": settings}


if __name__ == "__main__":
    hedef = KLASOR / "akis2_hatirlatma.json"
    hedef.write_text(json.dumps(olustur(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"yazıldı: {hedef}")

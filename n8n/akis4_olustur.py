"""n8n/akis4_gmail.json'u üretir: Akış 4 (gerçek e-posta, Gmail) n8n workflow tanımı.

Her dakika: izin listesindeki adreslere (db/004) bekleyen onay ve hatırlatma e-postalarını
sahiplen, Gmail ile gönder, sonucu işaretle. Metni veritabanı üretir (db/002); akış sadece
sabit konu satırını seçer. Liste boşsa hiçbir şey gönderilmez.
Akış 2'deki gibi "önce sahiplen, sonra gönder": aynı e-posta iki kez gitmez.
Çalıştır:  python n8n/akis4_olustur.py
"""

import json
from pathlib import Path

from akis2_olustur import GONDERILDI, HATA, postgres, ref

KLASOR = Path(__file__).resolve().parent
# n8n'de "Custom Scopes" açık, tek izin gmail.send: hesap ele geçse bile gelen kutusu okunamaz.
GMAIL_CRED = {"gmailOAuth2": {"id": "F8K2GvIueYBWyoP3", "name": "Klinik Gmail (sadece gonderme)"}}
GUNLUK_TAVAN = 50  # kötüye kullanımda Gmail hesabı kapanmasın
# Kişi başı: izinli adresi bilen biri formu doldurup durarak o kişiyi e-posta yağmuruna tutamasın ve
# günlük tavanı tüketip başkalarının e-postasını engelleyemesin.
KISI_BASI_TAVAN = 5
KAYNAK = "Bekleyen Gercek E-postalar"

SAHIPLEN = f"""-- Sadece izin listesindeki adresler, gelecekteki aktif randevular, son 1 günün bildirimleri.
-- Tavanlar "daha önce giden + bu turda alınacak" toplamına uygulanır: kişi başı {KISI_BASI_TAVAN}, toplam {GUNLUK_TAVAN}
-- (son 24 saat) ve tur başına 5. Yarım kalan ve hatalı gönderimler de sayılır (gitmiş olabilir).
-- MATERIALIZED şart: "IN (SELECT ... LIMIT 5 FOR UPDATE)" yazılırsa Postgres alt sorguyu her satır
-- için yeniden çalıştırabilir ve LIMIT aşılır (bağımsız saldırı testinde bulundu: 60 satırın 60'ı alındı).
WITH giden AS MATERIALIZED (
  SELECT lower(btrim(rg.eposta)) AS adres
  FROM klinik.bildirimler g JOIN klinik.randevular rg ON rg.id = g.randevu_id
  WHERE g.kanal = 'eposta' AND g.durum <> 'bekliyor'
    AND coalesce(g.sahiplenildi, g.gonderildi, g.olusturuldu) > now() - interval '1 day'
    AND klinik.eposta_izinli_mi(rg.eposta)
), kilitli AS MATERIALIZED (
  SELECT b2.id, lower(btrim(r2.eposta)) AS adres
  FROM klinik.bildirimler b2
  JOIN klinik.randevular r2 ON r2.id = b2.randevu_id
  WHERE b2.kanal = 'eposta' AND b2.tur IN ('onay', 'hatirlatma') AND b2.durum = 'bekliyor'
    AND b2.olusturuldu > now() - interval '1 day'
    AND r2.durum = 'aktif' AND r2.randevu_zamani > now()
    AND klinik.eposta_izinli_mi(r2.eposta)
  FOR UPDATE OF b2 SKIP LOCKED
), kisi AS (
  SELECT id, adres, row_number() OVER (PARTITION BY adres ORDER BY id) AS sira FROM kilitli
), toplam AS (
  SELECT k.id, row_number() OVER (ORDER BY k.id) AS sira FROM kisi k
  WHERE k.sira + (SELECT count(*) FROM giden g WHERE g.adres = k.adres) <= {KISI_BASI_TAVAN}
), secilen AS MATERIALIZED (
  SELECT id FROM toplam
  WHERE sira <= 5 AND sira + (SELECT count(*) FROM giden) <= {GUNLUK_TAVAN}
), alinan AS (
  UPDATE klinik.bildirimler b SET durum = 'gonderiliyor'
  FROM klinik.randevular r
  WHERE r.id = b.randevu_id AND b.durum = 'bekliyor' AND b.id IN (SELECT id FROM secilen)
  RETURNING b.id, lower(btrim(r.eposta)) AS alici, b.tur, b.mesaj
)
SELECT id, alici, tur, mesaj FROM alinan ORDER BY id;"""


def olustur() -> dict:
    nodes = [
        {"name": "Her Dakika", "type": "n8n-nodes-base.scheduleTrigger", "typeVersion": 1.2,
         "position": [0, 0],
         "parameters": {"rule": {"interval": [{"field": "minutes", "minutesInterval": 1}]}}},
        postgres(KAYNAK, SAHIPLEN, [240, 0], bir_kez=True),
        {"name": "Gmail Gonder", "type": "n8n-nodes-base.gmail", "typeVersion": 2.2, "position": [480, 0],
         "credentials": GMAIL_CRED, "onError": "continueErrorOutput",
         "parameters": {
             "resource": "message", "operation": "send",
             "sendTo": "={{ $json.alici }}",
             "subject": "={{ $json.tur === 'onay' ? 'Randevunuz alındı' : 'Randevu hatırlatması' }}",
             "emailType": "text", "message": "={{ $json.mesaj }}",
             # Varsayılan true: e-postanın altına n8n reklamı ekler.
             # senderName YOK: node o zaman profil okur, gmail.send izni yetmez.
             "options": {"appendAttribution": False}}},
        postgres("Gonderildi", GONDERILDI, [720, -100], ref(KAYNAK)),
        postgres("Hata", HATA, [720, 100], ref(KAYNAK)),
    ]
    baglanti = lambda *cikislar: {"main": [[{"node": h, "type": "main", "index": 0}] for h in cikislar]}
    connections = {
        "Her Dakika": baglanti(KAYNAK),
        KAYNAK: baglanti("Gmail Gonder"),
        "Gmail Gonder": baglanti("Gonderildi", "Hata"),
    }
    settings = {
        "executionOrder": "v1", "timezone": "Europe/Istanbul",
        # Kayıtta e-posta adresi olurdu; sadece hatalı çalıştırmalar 7 gün tutulur.
        "saveDataSuccessExecution": "none", "saveDataErrorExecution": "all",
        "saveManualExecutions": False, "executionTimeout": 120,
    }
    return {"name": "Akis 4 - Gercek E-posta (Gmail)", "nodes": nodes, "connections": connections,
            "settings": settings}


if __name__ == "__main__":
    hedef = KLASOR / "akis4_gmail.json"
    hedef.write_text(json.dumps(olustur(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"yazıldı: {hedef}")

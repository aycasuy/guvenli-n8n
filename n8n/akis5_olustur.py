"""n8n/akis5_klinik.json'u üretir: Akış 5, klinik ekranının (web/klinik_sunucu.py) veriye eriştiği kapı.

Kurallar burada değil veritabanında (db/005): akış, isteği tek bir fonksiyona parametre olarak verir.
Kullanıcı adını klinik sunucusu oturumdan ekler; webhook anahtarı sadece o sunucudadır.
Çalıştır:  python n8n/akis5_olustur.py
"""

import json
from pathlib import Path

from akis1_olustur import yanit

KLASOR = Path(__file__).resolve().parent
WEBHOOK_CRED = {"httpHeaderAuth": {"id": "KlinikEkranKey01", "name": "Klinik Ekrani Anahtari"}}
DB_CRED = {"postgres": {"id": "KlinikEkranDb001", "name": "Klinik Ekrani DB (klinik_personel)"}}

# Değerler parametre: istek metni SQL komutu olarak çalışamaz.
SORGU = "SELECT personel.calistir($1, $2) AS yanit;"
PARAMS = "={{ [ String($json.body.kullanici ?? ''), JSON.stringify($json.body.istek ?? null) ] }}"


def olustur() -> dict:
    nodes = [
        {"name": "Webhook", "type": "n8n-nodes-base.webhook", "typeVersion": 2.2, "position": [0, 0],
         "webhookId": "5b0c2f3e-7c1d-4b52-9a63-1f0de8a4c705", "credentials": WEBHOOK_CRED,
         "parameters": {"httpMethod": "POST", "path": "klinik", "authentication": "headerAuth",
                        "responseMode": "responseNode", "options": {}}},
        {"name": "Klinik Islemi", "type": "n8n-nodes-base.postgres", "typeVersion": 2.9, "position": [240, 0],
         "credentials": DB_CRED, "onError": "continueErrorOutput",
         "parameters": {"operation": "executeQuery", "query": SORGU, "options": {"queryReplacement": PARAMS}}},
        yanit("200 Yanit", 200, "$json.yanit", [480, -100]),
        yanit("500 Sunucu Hatasi", 500, "{ hata: 'SUNUCU_HATASI' }", [480, 100]),
    ]
    hedef = lambda *h: {"main": [[{"node": x, "type": "main", "index": 0}] for x in h]}
    return {"name": "Akis 5 - Klinik Ekrani", "nodes": nodes,
            "connections": {"Webhook": hedef("Klinik Islemi"),
                            "Klinik Islemi": hedef("200 Yanit", "500 Sunucu Hatasi")},
            "settings": {"executionOrder": "v1", "timezone": "Europe/Istanbul",
                         # Kayıtta müşteri adı ve telefonu olurdu: hiçbir çalıştırma saklanmaz.
                         "saveDataSuccessExecution": "none", "saveDataErrorExecution": "none",
                         "saveManualExecutions": False, "executionTimeout": 15}}


if __name__ == "__main__":
    dosya = KLASOR / "akis5_klinik.json"
    dosya.write_text(json.dumps(olustur(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"yazıldı: {dosya}")

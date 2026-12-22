"""n8n/akis4_gmail.json (Akış 4, gerçek e-posta) yapısal testleri. SQL: test_entegrasyon_db.py."""

import json
import sys
from pathlib import Path

KLASOR = Path(__file__).resolve().parents[2] / "n8n"
sys.path.insert(0, str(KLASOR))
import akis4_olustur as a4  # noqa: E402

AKIS = json.loads((KLASOR / "akis4_gmail.json").read_text(encoding="utf-8"))
DUGUM = {n["name"]: n for n in AKIS["nodes"]}


def test_akis_json_guncel():
    assert AKIS == a4.olustur(), "python n8n/akis4_olustur.py ile yeniden üret"


def test_baglantilar():
    cikis = {ad: [[h["node"] for h in c] for c in b["main"]] for ad, b in AKIS["connections"].items()}
    assert cikis == {"Her Dakika": [[a4.KAYNAK]], a4.KAYNAK: [["Gmail Gonder"]],
                     "Gmail Gonder": [["Gonderildi"], ["Hata"]]}


def test_alici_sadece_izin_listesinden():
    sorgu = DUGUM[a4.KAYNAK]["parameters"]["query"]
    assert "AND klinik.eposta_izinli_mi(r2.eposta)" in sorgu
    assert "{{" not in sorgu and "FOR UPDATE OF b2 SKIP LOCKED" in sorgu and "LIMIT" not in sorgu.split("WITH giden")[1]
    assert "b.id IN (SELECT id FROM secilen)" in sorgu and "secilen AS MATERIALIZED" in sorgu
    assert f"<= {a4.GUNLUK_TAVAN}\n" in sorgu and f"<= {a4.KISI_BASI_TAVAN}\n" in sorgu
    # n8n 0 satırda sadece SELECT ile biten sorguda öğe üretmez.
    assert sorgu.splitlines()[-1].startswith("SELECT id, alici, tur, mesaj FROM alinan")
    assert DUGUM[a4.KAYNAK]["executeOnce"] is True


def test_gmail_dugumu():
    d = DUGUM["Gmail Gonder"]
    p = d["parameters"]
    assert (p["resource"], p["operation"], p["emailType"]) == ("message", "send", "text")
    assert p["sendTo"] == "={{ $json.alici }}" and p["message"] == "={{ $json.mesaj }}"
    # cc/bcc/replyTo/senderName/ek yok; n8n reklamı kapalı.
    assert p["options"] == {"appendAttribution": False}
    assert d["onError"] == "continueErrorOutput"


def test_akis2_izinli_adresleri_almaz():
    akis2 = json.loads((KLASOR / "akis2_hatirlatma.json").read_text(encoding="utf-8"))
    sorgu = {n["name"]: n["parameters"].get("query", "") for n in akis2["nodes"]}
    assert "AND NOT klinik.eposta_izinli_mi(r2.eposta)" in sorgu["Gonderilecek E-postalar"]
    assert "eposta_izinli_mi" not in sorgu["Gonderilecek SMSler"]


def test_kayit_ve_sir():
    assert AKIS["settings"]["saveDataSuccessExecution"] == "none"
    metin = json.dumps(AKIS)
    assert "@gmail.com" not in metin and "clientSecret" not in metin

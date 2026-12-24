"""n8n/akis5_klinik.json: üreticiyle aynı mı, güvenlik ayarları yerinde mi."""

import json
import re
import sys
from pathlib import Path

KOK = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(KOK / "n8n"))
import akis5_olustur as a5  # noqa: E402

AKIS = json.loads((KOK / "n8n" / "akis5_klinik.json").read_text(encoding="utf-8"))
NODE = {n["name"]: n for n in AKIS["nodes"]}


def test_json_ureticiyle_ayni():
    assert AKIS == a5.olustur()


def test_webhook_kimlik_dogrulamali_ve_kendi_anahtari_var():
    w = NODE["Webhook"]
    assert w["parameters"]["authentication"] == "headerAuth"
    form = json.loads((KOK / "n8n" / "akis1_randevu.json").read_text(encoding="utf-8"))
    form_cred = next(n for n in form["nodes"] if n["type"].endswith(".webhook"))["credentials"]
    assert w["credentials"]["httpHeaderAuth"]["id"] != form_cred["httpHeaderAuth"]["id"]


def test_sorgu_parametreli_ve_tek_fonksiyon():
    p = NODE["Klinik Islemi"]["parameters"]
    assert p["query"] == "SELECT personel.calistir($1, $2) AS yanit;"
    assert "{{" not in p["query"]


def test_calistirma_kaydi_tutulmaz_ve_sir_yok():
    s = AKIS["settings"]
    assert s["saveDataSuccessExecution"] == s["saveDataErrorExecution"] == "none"
    assert not re.search(r"password|value\"", json.dumps([n.get("credentials") for n in AKIS["nodes"]]))


def test_hata_kolu_genel_yanit_doner():
    kollar = AKIS["connections"]["Klinik Islemi"]["main"]
    assert [k[0]["node"] for k in kollar] == ["200 Yanit", "500 Sunucu Hatasi"]
    assert "error" not in json.dumps(NODE["500 Sunucu Hatasi"]["parameters"])

"""n8n/akis2_hatirlatma.json (Akış 2, hatırlatma) yapısal testleri.

SQL davranışı gerçek Postgres'te test_entegrasyon_db.py::test_akis2_hatirlatma_durum_makinesi ile
test edilir. Burada akışın bağlantıları, sırası ve güvenlik ayarları kontrol edilir.
"""

import importlib.util
import json
from pathlib import Path

KLASOR = Path(__file__).resolve().parents[2] / "n8n"


def _akis():
    return json.loads((KLASOR / "akis2_hatirlatma.json").read_text(encoding="utf-8"))


def _dugum(akis, ad):
    [d] = [n for n in akis["nodes"] if n["name"] == ad]
    return d


def _cikislar(akis, ad):
    return [[h["node"] for h in cikis] for cikis in akis["connections"][ad]["main"]]


def test_akis_json_guncel():
    spec = importlib.util.spec_from_file_location("akis2_olustur", KLASOR / "akis2_olustur.py")
    modul = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modul)
    assert _akis() == modul.olustur(), "python n8n/akis2_olustur.py ile yeniden üret"


def test_baglantilar():
    a = _akis()
    assert _cikislar(a, "Her Sabah 09:00") == [["Hatirlatmalari Olustur", "Agent Kayitlarini Temizle"]]
    # Temizlik dalı en altta (n8n v1: üstteki dal önce biter) ve hata verse de akış sürer.
    temizle = _dugum(a, "Agent Kayitlarini Temizle")
    assert temizle["position"][1] > max(n["position"][1] for n in a["nodes"] if n is not temizle)
    assert temizle["onError"] == "continueRegularOutput" and "agent.temizle()" in temizle["parameters"]["query"]
    assert _cikislar(a, "Hatirlatmalari Olustur") == [["Gonderilecek SMSler", "Gonderilecek E-postalar"]]
    assert _cikislar(a, "Gonderilecek SMSler") == [["SMS Gonder"]]
    # 1. çıkış: başarı, 2. çıkış: hata (onError = continueErrorOutput)
    assert _cikislar(a, "SMS Gonder") == [["SMS Gonderildi"], ["SMS Hatasi + E-posta Yedegi"]]
    assert _cikislar(a, "Gonderilecek E-postalar") == [["E-posta Gonder"]]
    assert _cikislar(a, "E-posta Gonder") == [["E-posta Gonderildi"], ["E-posta Hatasi"]]
    # Bağlantısı olmayan düğüm yok; bağlantılar sadece var olan düğümlere gider.
    adlar = {n["name"] for n in a["nodes"]}
    hedefler = {h for d in a["connections"] for c in _cikislar(a, d) for h in c}
    assert hedefler | {"Her Sabah 09:00"} == adlar
    assert set(a["connections"]) <= adlar


def test_sms_dali_e_posta_dalindan_once_calisir():
    """n8n v1 sırası: aynı düğümden çıkan dallardan üstteki (küçük y) tamamen biter, sonra
    alttaki başlar (n8n-core workflow-execute: nodesToAdd konuma göre sıralanır). E-posta aşaması
    SMS aşamasında oluşan yedekleri görebilmek için SMS'ten SONRA çalışmalı."""
    a = _akis()
    assert a["settings"]["executionOrder"] == "v1"
    sms_y = _dugum(a, "Gonderilecek SMSler")["position"][1]
    eposta_y = _dugum(a, "Gonderilecek E-postalar")["position"][1]
    assert sms_y < eposta_y


def test_sahiplenme_sorgulari():
    """Önce sahiplen, sonra gönder. Sorgu en üstte SELECT ile bitmeli: n8n 0 satırda
    sadece SELECT sorgularında boş döner; UPDATE ... RETURNING olsaydı {success: true}
    öğesi çıkar ve gönderim node'u alıcısız çalışırdı (n8n Postgres v2 isSelectQuery)."""
    a = _akis()
    for ad, kanal in (("Gonderilecek SMSler", "sms"), ("Gonderilecek E-postalar", "eposta")):
        sorgu = _dugum(a, ad)["parameters"]["query"]
        assert "SET durum = 'gonderiliyor'" in sorgu and "FOR UPDATE OF b2 SKIP LOCKED" in sorgu
        assert f"b2.kanal = '{kanal}'" in sorgu and "LIMIT 200" in sorgu
        assert sorgu.splitlines()[-1].startswith("SELECT id, alici, mesaj FROM alinan")


def test_liste_sorgulari_bir_kez_calisir():
    a = _akis()
    for ad in ("Hatirlatmalari Olustur", "Gonderilecek SMSler", "Gonderilecek E-postalar"):
        assert _dugum(a, ad).get("executeOnce") is True, ad


def test_sorgular_sabit_ve_isaretlemeler_gonderilen_ogeye_bagli():
    a = _akis()
    for n in a["nodes"]:
        if n["type"] == "n8n-nodes-base.postgres":
            assert "{{" not in n["parameters"]["query"], n["name"]  # SQL'e ifade gömülmez
    beklenen = {
        "SMS Gonderildi": "Gonderilecek SMSler",
        "SMS Hatasi + E-posta Yedegi": "Gonderilecek SMSler",
        "E-posta Gonderildi": "Gonderilecek E-postalar",
        "E-posta Hatasi": "Gonderilecek E-postalar",
    }
    for ad, kaynak in beklenen.items():
        d = _dugum(a, ad)
        assert d["parameters"]["options"]["queryReplacement"] == "={{ [ $('" + kaynak + "').item.json.id ] }}"
        sorgu = d["parameters"]["query"]
        # Sadece bu çalıştırmanın sahiplendiği satır işaretlenir.
        assert "WHERE id = $1 AND durum = 'gonderiliyor'" in sorgu, ad
        assert sorgu.count("$") == 1, ad  # tek parametre


def test_gonderim_dugumleri():
    a = _akis()
    for ad, yol in (("SMS Gonder", "sms"), ("E-posta Gonder", "eposta")):
        d = _dugum(a, ad)
        p = d["parameters"]
        assert d["onError"] == "continueErrorOutput"
        assert p["url"] == f"http://sms-mock:8080/{yol}"
        assert p["authentication"] == "genericCredentialType" and p["genericAuthType"] == "httpHeaderAuth"
        assert d["credentials"] == {"httpHeaderAuth": {"id": "E6mLKptVDpBEnmtc", "name": "SMS Mock Anahtari"}}
        assert p["options"]["redirect"]["redirect"]["followRedirects"] is False
        assert 0 < p["options"]["timeout"] <= 10000
        assert 1 <= p["options"]["batching"]["batch"]["batchSize"] <= 10
        # Gövde sadece alıcı, veritabanının ürettiği metin ve kayıt numarası.
        assert p["jsonBody"] == "={{ JSON.stringify({ to: $json.alici, text: $json.mesaj, ref: String($json.id) }) }}"
        assert not p.get("sendHeaders") and not p.get("sendQuery")


def test_ayarlar_ve_zamanlama():
    a = _akis()
    assert a["settings"]["timezone"] == "Europe/Istanbul"
    assert a["settings"]["saveDataSuccessExecution"] == "none"
    assert a["settings"]["saveManualExecutions"] is False
    tetik = _dugum(a, "Her Sabah 09:00")
    assert tetik["parameters"]["rule"]["interval"] == [{"field": "days", "triggerAtHour": 9}]
    # Sırlar JSON'a girmez: sadece credential ID ve adı.
    metin = json.dumps(a)
    assert "X-Api-Key" not in metin and "password" not in metin.lower()

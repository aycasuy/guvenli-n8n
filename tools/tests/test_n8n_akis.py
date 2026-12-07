"""n8n/akis1_randevu.json, kaynaklarıyla (akis1_olustur.py + akis1_dogrulama.js) aynı mı?

n8n'e yüklenen akış elle değiştirilip repo güncellenmezse ya da doğrulama kodu değişip akış
yeniden üretilmezse bu test başarısız olur.
"""

import importlib.util
import json
import re
from pathlib import Path

KLASOR = Path(__file__).resolve().parents[2] / "n8n"


def _olustur():
    spec = importlib.util.spec_from_file_location("akis1_olustur", KLASOR / "akis1_olustur.py")
    modul = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modul)
    return modul.olustur()


def test_akis_json_guncel():
    kayitli = json.loads((KLASOR / "akis1_randevu.json").read_text(encoding="utf-8"))
    assert kayitli == _olustur(), "python n8n/akis1_olustur.py ile yeniden üret"


def test_code_node_testlerden_gecen_kodla_ayni():
    akis = json.loads((KLASOR / "akis1_randevu.json").read_text(encoding="utf-8"))
    [kod] = [n for n in akis["nodes"] if n["type"] == "n8n-nodes-base.code"]
    assert kod["parameters"]["jsCode"] == (KLASOR / "akis1_dogrulama.js").read_text(encoding="utf-8")


def _akis():
    return json.loads((KLASOR / "akis1_randevu.json").read_text(encoding="utf-8"))


def _cikis(akis, dugum, no):
    hedefler = akis["connections"][dugum]["main"][no]
    return [h["node"] for h in hedefler]


def test_dallar_dogru_yere_baglı():
    a = _akis()
    assert _cikis(a, "Webhook", 0) == ["Dogrula"]
    assert _cikis(a, "Dogrula", 0) == ["Gecerli mi?"]
    assert _cikis(a, "Gecerli mi?", 0) == ["Randevu Kaydet"]      # true: geçerli → kaydet
    assert _cikis(a, "Gecerli mi?", 1) == ["400 Hatali Istek"]
    assert _cikis(a, "Randevu Kaydet", 0) == ["Kaydedildi mi?"]
    assert _cikis(a, "Randevu Kaydet", 1) == ["500 Sunucu Hatasi"]  # hata çıkışı
    assert _cikis(a, "Kaydedildi mi?", 0) == ["201 Olusturuldu"]
    assert _cikis(a, "Kaydedildi mi?", 1) == ["Sinir Dolu mu?"]
    assert _cikis(a, "Sinir Dolu mu?", 0) == ["409 Cok Randevu"]    # sadece cok_randevu === true
    assert _cikis(a, "Sinir Dolu mu?", 1) == ["Slot Dolu mu?"]
    assert _cikis(a, "Slot Dolu mu?", 0) == ["409 Slot Dolu"]       # sadece cok_randevu === false
    assert _cikis(a, "Slot Dolu mu?", 1) == ["500 Sunucu Hatasi"]


def test_her_dal_bir_yanitla_biter():
    a = _akis()
    tipler = {n["name"]: n["type"] for n in a["nodes"]}
    for ad, tip in tipler.items():
        if tip.endswith("respondToWebhook"):
            continue
        for cikis in a["connections"][ad]["main"]:
            assert cikis, f"{ad} node'unun boş bir çıkışı var (n8n varsayılan yanıt döner)"


def test_sorgu_sabit_ve_hata_metni_sizmaz():
    a = _akis()
    dugum = {n["name"]: n for n in a["nodes"]}
    db = dugum["Randevu Kaydet"]
    sorgu = db["parameters"]["query"]
    assert "{{" not in sorgu and "$8" in sorgu  # değerler sorgu metnine ifadeyle gömülmez
    assert db["onError"] == "continueErrorOutput"
    # Yanıt gövdeleri sadece izin verilen alanları okuyabilir (ör. $json.message, $json.error,
    # JSON.stringify($json) hata metnini/satırı sızdırırdı).
    izinli = {"$json.hata", "$json.mesaj", "$json.takip_kodu", "$('Dogrula').item.json.veri.randevu_zamani"}
    for n in a["nodes"]:
        if n["type"].endswith("respondToWebhook"):
            govde = n["parameters"]["responseBody"]
            okunan = set(re.findall(r"\$(?:json|\('[^']+'\))[\w.]*", govde))
            assert okunan <= izinli, (n["name"], okunan - izinli)
    assert a["settings"]["saveDataSuccessExecution"] == "none"
    assert a["settings"]["saveManualExecutions"] is False

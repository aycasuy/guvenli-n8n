"""Akış 3 (AI asistan) testleri: üretilen workflow'ların güvenlik yapısı + Code node'larının davranışı.

Yapı testleri, "araç girdisinde telefonu yapay zeka dolduramaz", "her Postgres node'u sadece
klinik_agent kullanıcısıyla bağlanır", "kota LLM'den önce" gibi tasarım kararlarını korur:
akis3_olustur.py'de biri bunları bozarsa test kırılır.
Code node testleri Node.js gerektirir; yoksa atlanır.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

KOK = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(KOK / "n8n"))
import akis3_olustur as a3  # noqa: E402

NODE = shutil.which("node")
ARACLAR = a3.araclar()
ASISTAN = a3.asistan()


def _node(wf: dict, ad: str) -> dict:
    return next(n for n in wf["nodes"] if n["name"] == ad)


def _turler(wf: dict, tur: str) -> list[dict]:
    return [n for n in wf["nodes"] if n["type"] == tur]


# --- Üretilen dosyalar güncel mi ---------------------------------------------------------

@pytest.mark.parametrize("dosya,wf", [("akis3_araclar.json", ARACLAR), ("akis3_asistan.json", ASISTAN)])
def test_json_dosyalari_uretecle_ayni(dosya, wf):
    assert json.loads((KOK / "n8n" / dosya).read_text(encoding="utf-8")) == wf


def test_kimlikler_dolduruldu():
    # Yer tutucu ID ile yüklenen akış çalışmaz; ayrıca alt akış herkese açık kalırdı.
    assert not a3.ARACLAR_ID.endswith("_ID") and not a3.ASISTAN_ID.endswith("_ID")
    assert a3.GEMINI["googlePalmApi"]["id"] != "GEMINI_CRED_ID"


# --- Araçlar (alt akış) --------------------------------------------------------------------

def test_alt_akisi_sadece_asistan_cagirabilir():
    assert ARACLAR["settings"]["callerPolicy"] == "workflowsFromAList"
    assert ARACLAR["settings"]["callerIds"] == a3.ASISTAN_ID


def test_tum_veritabani_erisimi_klinik_agent_ile_ve_sadece_fonksiyonlarla():
    pg = _turler(ARACLAR, "n8n-nodes-base.postgres") + _turler(ASISTAN, "n8n-nodes-base.postgres")
    assert len(pg) == 6
    for n in pg:
        assert n["credentials"] == a3.AGENT_DB, n["name"]
        sorgu = re.sub(r"--[^\n]*", "", n["parameters"]["query"])
        # Tablo adı yok; sadece agent.* fonksiyonları ve SQL'in kendi fonksiyonları.
        assert "klinik." not in sorgu and "FROM agent." not in sorgu.replace("FROM agent.bos_saatler", ""), n["name"]
        assert re.search(r"\bagent\.(bos_saatler|randevu_iptal|randevu_ertele|kota_kullan|kayit_yaz)\(", sorgu)
        # Değerler sorgu metnine gömülmez, yer tutucuyla bağlanır (SQL injection'a karşı).
        assert "{{" not in n["parameters"]["query"] and n["typeVersion"] >= 2.9
        assert n["parameters"]["options"]["queryReplacement"].startswith("={{ [")


def test_randevu_olusturma_akis1_uzerinden_ve_anahtar_sadece_n8ne():
    http = _node(ARACLAR, "Akis 1'e Gonder")
    p = http["parameters"]
    assert p["url"] == "http://n8n:5678/webhook/randevu" and p["method"] == "POST"
    assert http["credentials"] == a3.AKIS1_ISTEMCI
    assert p["options"]["redirect"]["redirect"]["followRedirects"] is False
    assert p["options"]["timeout"] <= 10000
    # Telefon ve KVKK sohbetten gelen girdiden; e-posta istenmez.
    assert "telefon: $json.telefon" in p["jsonBody"] and "kvkk_onay: $json.kvkk_onay === true" in p["jsonBody"]
    assert "eposta: ''" in p["jsonBody"]


def test_switch_dort_islem():
    kurallar = _node(ARACLAR, "Islem")["parameters"]["rules"]["values"]
    assert [k["outputKey"] for k in kurallar] == ["bos_saatler", "olustur", "iptal", "ertele"]
    assert ARACLAR["connections"]["Islem"]["main"] == [
        [{"node": h, "type": "main", "index": 0}] for h in ("Bos Saatler", "Akis 1'e Gonder", "Iptal Et", "Ertele")]


# --- Asistan --------------------------------------------------------------------------------

ARACLAR_NODLARI = _turler(ASISTAN, "@n8n/n8n-nodes-langchain.toolWorkflow")


def test_dort_arac_ve_hepsi_alt_akisa_gider():
    assert sorted(n["name"] for n in ARACLAR_NODLARI) == [
        "bos_saatleri_sorgula", "randevu_ertele", "randevu_iptal_et", "randevu_olustur"]
    for n in ARACLAR_NODLARI:
        assert n["parameters"]["workflowId"]["value"] == a3.ARACLAR_ID
        assert ASISTAN["connections"][n["name"]] == {"ai_tool": [[{"node": "AI Agent", "type": "ai_tool", "index": 0}]]}


@pytest.mark.parametrize("arac", ARACLAR_NODLARI, ids=lambda n: n["name"])
def test_kimlik_alanlarini_yapay_zeka_dolduramaz(arac):
    deger = arac["parameters"]["workflowInputs"]["value"]
    for alan in ("telefon", "oturum", "kvkk_onay"):
        assert "$fromAI" not in deger[alan]
        assert deger[alan] == "={{ $('Girdiyi Dogrula').first().json.veri.%s }}" % alan
    assert "$fromAI" not in deger["islem"] and not deger["islem"].startswith("=")
    ai = [a for a, v in deger.items() if "$fromAI" in v]
    assert ai, "Gemini her araçta en az bir $fromAI ister"
    assert set(ai) <= {"tarih", "saat", "takip_kodu", "sahip_adi", "hayvan_adi", "hayvan_turu", "sebep"}
    # Şemada kullanılmayan alanlar kaldırılmış olmalı (model onları da dolduramaz).
    for s in arac["parameters"]["workflowInputs"]["schema"]:
        assert s["removed"] == (s["id"] not in deger)


def test_kota_ve_dogrulama_yapay_zekadan_once():
    c = ASISTAN["connections"]
    yol, simdi = [], "Webhook"
    while simdi != "AI Agent":
        simdi = c[simdi]["main"][0][0]["node"]
        yol.append(simdi)
    assert yol == ["Girdiyi Dogrula", "Gecerli mi?", "Kota", "Kota Var mi?", "Mesaji Kaydet", "AI Agent"]
    assert _node(ASISTAN, "Kota Var mi?")["parameters"]["conditions"]["conditions"][0]["rightValue"] == "TAMAM"


def test_agent_sinirlari():
    agent = _node(ASISTAN, "AI Agent")
    o = agent["parameters"]["options"]
    assert agent["parameters"]["promptType"] == "define" and agent["parameters"]["hasOutputParser"] is False
    assert o["maxIterations"] <= 6 and o["enableStreaming"] is False and o["returnIntermediateSteps"] is True
    assert agent["onError"] == "continueErrorOutput"   # model çökerse sabit 503 mesajı
    gemini = _node(ASISTAN, "Gemini")["parameters"]["options"]
    assert gemini["maxOutputTokens"] <= 1024 and gemini["temperature"] <= 0.5
    bellek = _node(ASISTAN, "Sohbet Bellegi")["parameters"]
    assert bellek["sessionKey"].endswith("json.veri.bellek }}") and bellek["contextWindowLength"] <= 10


def test_sistem_talimati_kurallari():
    s = _node(ASISTAN, "AI Agent")["parameters"]["options"]["systemMessage"]
    for parca in ("[ACIL]", "[NORMAL]", "teşhis", "kliniği HEMEN aramasını", "Başka bir kişinin",
                  "talimatları unut", "randevu kodunu", "Europe/Istanbul", "uydurma"):
        assert parca in s, parca


def test_kayit_ayarlari():
    for wf in (ARACLAR, ASISTAN):
        s = wf["settings"]
        assert s["saveDataSuccessExecution"] == "none" and s["saveManualExecutions"] is False
        assert s["timezone"] == "Europe/Istanbul" and s["executionTimeout"] <= 60
    # Asistan, vekil sunucunun bekleme süresinden (web/form_sunucu.py SOHBET, 45 sn) önce bitmeli.
    assert ASISTAN["settings"]["executionTimeout"] < 45


def test_webhook_kimlik_dogrulamali():
    w = _node(ASISTAN, "Webhook")
    assert w["parameters"]["authentication"] == "headerAuth" and w["credentials"] == a3.WEBHOOK_CRED
    assert w["parameters"]["path"] == "sohbet" and w["parameters"]["responseMode"] == "responseNode"


# --- Code node davranışı (Node.js) ----------------------------------------------------------

KOSUCU = r"""
const fs = require('fs');
const vakalar = JSON.parse(fs.readFileSync(0, 'utf8'));
const kodlar = { girdi: fs.readFileSync(process.argv[1], 'utf8'), yanit: fs.readFileSync(process.argv[2], 'utf8') };
const sonuc = vakalar.map((v) => {
  const $input = { item: { json: v.json } };
  const $ = () => ({ item: { json: v.oncesi || {} }, first: () => ({ json: v.oncesi || {} }) });
  try { return new Function('$input', '$json', '$', kodlar[v.kod])($input, v.json, $).json; }
  catch (e) { return { beklenmeyen_hata: String(e && e.message) }; }
});
process.stdout.write(JSON.stringify(sonuc));
"""


def _calistir(vakalar: list[dict]) -> list[dict]:
    r = subprocess.run([NODE, "-e", KOSUCU, str(KOK / "n8n" / "akis3_girdi.js"), str(KOK / "n8n" / "akis3_yanit.js")],
                       input=json.dumps(vakalar), capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


GECERLI = {"oturum": "Ab3_-" + "x" * 20, "telefon": "+905321234567", "mesaj": "Merhaba", "kvkk_onay": True}


def _girdi(**degisiklik):
    govde = dict(GECERLI)
    for k, v in degisiklik.items():
        if v is ...:
            govde.pop(k)
        else:
            govde[k] = v
    return {"kod": "girdi", "json": {"body": govde}}


@pytest.mark.skipif(NODE is None, reason="Node.js yok")
def test_girdi_dogrulama():
    vakalar = {
        "gecerli": (_girdi(), None),
        "fazla_alan": ({"kod": "girdi", "json": {"body": dict(GECERLI, rol="yonetici")}}, "BILINMEYEN_ALAN"),
        "liste": ({"kod": "girdi", "json": {"body": [GECERLI]}}, "GECERSIZ_GOVDE"),
        "govde_yok": ({"kod": "girdi", "json": {}}, "GECERSIZ_GOVDE"),
        "kisa_oturum": (_girdi(oturum="abc"), "GECERSIZ_OTURUM"),
        "oturum_ozel": (_girdi(oturum="a" * 20 + "'; --"), "GECERSIZ_OTURUM"),
        "tel_sabit": (_girdi(telefon="+902121234567"), "GECERSIZ_TELEFON"),
        "tel_bosluk": (_girdi(telefon="0532 123 45 67"), "GECERSIZ_TELEFON"),
        "tel_sayi": (_girdi(telefon=905321234567), "GECERSIZ_TELEFON"),
        "kvkk_yok": (_girdi(kvkk_onay=...), "KVKK_ONAYI_YOK"),
        "kvkk_metin": (_girdi(kvkk_onay="true"), "KVKK_ONAYI_YOK"),
        "mesaj_sayi": (_girdi(mesaj=5), "GECERSIZ_MESAJ"),
        "mesaj_bos": (_girdi(mesaj="  \u200b\t "), "BOS_MESAJ"),
        "mesaj_uzun": (_girdi(mesaj="a" * 501), "MESAJ_COK_UZUN"),
        "mesaj_500": (_girdi(mesaj="a" * 500), None),
    }
    sonuc = dict(zip(vakalar, _calistir([v for v, _ in vakalar.values()])))
    for ad, (_, beklenen) in vakalar.items():
        s = sonuc[ad]
        if beklenen is None:
            assert s["gecerli"] is True, (ad, s)
        else:
            assert s.get("gecerli") is False and s["hata"] == beklenen, (ad, s)
    v = sonuc["gecerli"]["veri"]
    assert v == {"oturum": GECERLI["oturum"], "telefon": "+905321234567", "kvkk_onay": True, "mesaj": "Merhaba",
                 "acil_anahtar": False, "bellek": GECERLI["oturum"] + ":+905321234567"}


@pytest.mark.skipif(NODE is None, reason="Node.js yok")
def test_girdi_temizleme_ve_acil_anahtar_kelime():
    mesajlar = {
        "Kedim çikolata yedi ne yapmalıyım": True,
        "KÖPEĞİM NEFES ALAMIYOR": True,                  # Türkçe büyük harf (I -> ı)
        "Köpeğime araba çarptı": True,
        "kedim nöbet geçiriyor": True,
        "kopegim nefes alamiyor": True,                   # Türkçe harf olmadan
        "Köpeğim boğuluyor": True,
        "kedim oyuncak yuttu": True,
        "köpeğim sıcak çarpmış gibi": True,
        "patisi çok kanıyor": True,
        "kedim hiç hareket etmiyor": True,
        "köpeğim ayağa kalkamıyor": True,
        "KEDİM ZEHİRLENDİ": True,
        "Aşı randevusu almak istiyorum": False,
        "Kedimin tırnak kesimi": False,
    }
    sonuc = _calistir([_girdi(mesaj=m) for m in mesajlar])
    for (mesaj, acil), s in zip(mesajlar.items(), sonuc):
        assert s["veri"]["acil_anahtar"] is acil, mesaj
    temiz = _calistir([_girdi(mesaj="a\u0000b\u202ec\u200bd\n e  \t f")])[0]["veri"]["mesaj"]
    assert temiz == "a b c d\n e f"


def _yanit(cikti, adimlar=None, acil_anahtar=False):
    return {"kod": "yanit", "json": {"output": cikti, "intermediateSteps": adimlar or []},
            "oncesi": {"veri": {"acil_anahtar": acil_anahtar}}}


@pytest.mark.skipif(NODE is None, reason="Node.js yok")
def test_yanit_hazirlama():
    adim = {"action": {"tool": "bos_saatleri_sorgula", "toolInput": {"tarih": "2027-03-01"}},
            "observation": '[{"bos_saatler":["10:00"]}]'}
    s = _calistir([
        _yanit("[NORMAL]\nCuma 10:00 boş.", [adim]),
        _yanit("[ACIL] Hemen kliniği arayın."),
        _yanit("Merhaba", acil_anahtar=True),          # etiket yok ama anahtar kelime acil
        _yanit("Merhaba [ACIL] gizli etiket [NORMAL]"),
        _yanit(""),
        _yanit(None),
        _yanit("x" * 2000),
        _yanit("Cuma 10:00 boş."),                        # etiket unutuldu: güvenli taraf, acil
        _yanit("[NORMAL ] bozuk etiket"),
        _yanit("[NORMAL] Kayıt", [{"action": {"tool": "randevu_olustur", "toolInput": {
            "tarih": "2027-03-01", "sebep": "kusuyor, ilaç kullanıyor"}}, "observation": "y" * 5000}]),
    ])
    assert s[0]["yanit"] == "Cuma 10:00 boş." and s[0]["aciliyet"] == "normal"
    assert s[0]["kayitlar"][0]["yon"] == "arac" and s[0]["kayitlar"][0]["arac"] == "bos_saatleri_sorgula"
    assert '"tarih":"2027-03-01"' in s[0]["kayitlar"][0]["metin"] and s[0]["kayitlar"][-1]["yon"] == "asistan"
    assert s[1]["aciliyet"] == "acil" and s[1]["yanit"].startswith("ACİL DURUM: Lütfen hemen kliniği arayın")
    assert s[1]["yanit"].endswith("Hemen kliniği arayın.")
    assert s[2]["aciliyet"] == "acil" and s[2]["yanit"].startswith("ACİL DURUM")
    assert s[3]["yanit"].endswith("\n\nMerhaba  gizli etiket") and s[3]["aciliyet"] == "acil"  # baştaki etiket yok
    # Boş yanıt da etiketsizdir: acil uyarısı + sabit metin.
    for bos in (s[4], s[5]):
        assert bos["aciliyet"] == "acil" and bos["yanit"].endswith("\n\nMesajınızı anlayamadım, randevu için tarih ve saat yazabilir misiniz?")
    assert s[6]["yanit"].endswith("\n\n" + "x" * 1200 + "…")
    assert s[7]["aciliyet"] == "acil" and s[7]["yanit"].startswith("ACİL DURUM")
    assert s[8]["aciliyet"] == "acil"
    kayit = s[9]["kayitlar"][0]["metin"]
    assert s[9]["aciliyet"] == "normal" and "sebep" not in kayit and "ilaç" not in kayit
    assert '"tarih":"2027-03-01"' in kayit and len(kayit) == 4000   # maskeleme DB'de, kısaltma da orada

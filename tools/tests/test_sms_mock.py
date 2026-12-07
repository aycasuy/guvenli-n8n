"""mock/sms_mock.py testleri: sahte sağlayıcıyı gerçek bir HTTP sunucusu olarak başlatır."""

from __future__ import annotations

import http.client
import json
import sys
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "mock"))
import sms_mock  # noqa: E402

ANAHTAR = "t" * 40


@pytest.fixture(scope="module")
def _modul_sunucusu():
    kutu = sms_mock.Kutu()
    loglar: list[str] = []
    srv = ThreadingHTTPServer(("127.0.0.1", 0), sms_mock.isleyici_olustur(ANAHTAR, kutu, loglar.append))
    is_parcacigi = threading.Thread(target=srv.serve_forever, daemon=True)
    is_parcacigi.start()
    yield srv.server_address[1], kutu, loglar
    srv.shutdown()
    srv.server_close()


@pytest.fixture
def sunucu(_modul_sunucusu):
    """Sunucu modül başına bir kez açılır; her test boş kutu ve boş logla başlar."""
    _, kutu, loglar = _modul_sunucusu
    kutu.bosalt()
    loglar.clear()
    return _modul_sunucusu


def istek(port, yontem, yol, govde=None, anahtar=ANAHTAR, basliklar=None, ham=None):
    baglanti = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    b = {"Content-Type": "application/json"}
    if anahtar is not None:
        b["X-Api-Key"] = anahtar
    b.update(basliklar or {})
    veri = ham if ham is not None else (None if govde is None else json.dumps(govde).encode())
    baglanti.request(yontem, yol, body=veri, headers=b)
    yanit = baglanti.getresponse()
    icerik = yanit.read()
    baglanti.close()
    return yanit.status, (json.loads(icerik) if icerik else None)


SMS = {"to": "+905321234567", "text": "Hatırlatma: Pamuk için yarın 10:00", "ref": "7"}
EPOSTA = {"to": "ayse@ornek.test", "text": "Hatırlatma", "ref": "8"}


def test_sms_gonderilir_ve_maskeli_saklanir(sunucu):
    port, kutu, loglar = sunucu
    durum, govde = istek(port, "POST", "/sms", SMS)
    assert durum == 202 and govde["id"]
    _, gelen = istek(port, "GET", "/gelen")
    assert gelen == [{"id": govde["id"], "kanal": "sms", "to": "+90532***4567",
                      "text": SMS["text"], "ref": "7"}]
    # Log: alıcı maskeli, mesaj metni yok.
    assert len(loglar) == 1
    assert "+905321234567" not in loglar[0] and "Pamuk" not in loglar[0]
    assert "+90532***4567" in loglar[0]


def test_eposta_gonderilir_ve_maskelenir(sunucu):
    port, _, loglar = sunucu
    assert istek(port, "POST", "/eposta", EPOSTA)[0] == 202
    _, gelen = istek(port, "GET", "/gelen")
    assert gelen[0]["to"] == "a***@ornek.test" and gelen[0]["kanal"] == "eposta"
    assert "ayse@" not in loglar[0]


@pytest.mark.parametrize("anahtar", [None, "", "yanlis", ANAHTAR[:-1], ANAHTAR + "x"])
def test_anahtarsiz_veya_yanlis_anahtar_reddedilir(sunucu, anahtar):
    port, kutu, _ = sunucu
    assert istek(port, "POST", "/sms", SMS, anahtar=anahtar)[0] == 401
    assert istek(port, "GET", "/gelen", anahtar=anahtar)[0] == 401
    assert istek(port, "DELETE", "/gelen", anahtar=anahtar)[0] == 401
    assert kutu.liste() == []


def test_saglik_anahtarsiz_ama_veri_vermez(sunucu):
    port, _, _ = sunucu
    istek(port, "POST", "/sms", SMS)
    durum, govde = istek(port, "GET", "/saglik", anahtar=None)
    assert durum == 200 and govde == {"durum": "ok"}


@pytest.mark.parametrize("kanal,alici", [("sms", "+905320000000"), ("sms", "+905551230000"),
                                          ("eposta", "kesinti@ornek.test"), ("eposta", "KESINTI@ornek.test")])
def test_kesinti_taklidi_503_ve_kayit_yok(sunucu, kanal, alici):
    port, kutu, loglar = sunucu
    assert istek(port, "POST", f"/{kanal}", {"to": alici, "text": "x", "ref": "1"})[0] == 503
    assert kutu.liste() == []
    assert "KESINTI" in loglar[0] and alici not in loglar[0]


@pytest.mark.parametrize("yol,govde,kod", [
    ("/sms", [], "GECERSIZ_GOVDE"),
    ("/sms", {**SMS, "fazla": 1}, "BILINMEYEN_ALAN"),
    ("/sms", {"text": "x"}, "EKSIK_ALAN"),
    ("/sms", {"to": "+905321234567"}, "EKSIK_ALAN"),
    ("/sms", {**SMS, "to": 905321234567}, "EKSIK_ALAN"),
    ("/sms", {**SMS, "ref": 7}, "GECERSIZ_REF"),
    ("/sms", {**SMS, "ref": True}, "GECERSIZ_REF"),
    ("/sms", {**SMS, "ref": "-1"}, "GECERSIZ_REF"),
    ("/sms", {**SMS, "ref": "1\n"}, "GECERSIZ_REF"),
    ("/sms", {**SMS, "ref": "1" * 20}, "GECERSIZ_REF"),
    ("/sms", {**SMS, "to": "05321234567"}, "GECERSIZ_ALICI"),
    ("/sms", {**SMS, "to": "+905321234567\n"}, "GECERSIZ_ALICI"),
    ("/sms", {**SMS, "to": "ayse@ornek.test"}, "GECERSIZ_ALICI"),
    ("/eposta", {**EPOSTA, "to": "+905321234567"}, "GECERSIZ_ALICI"),
    ("/eposta", {**EPOSTA, "to": "a" * 65 + "@ornek.test"}, "GECERSIZ_ALICI"),
    ("/sms", {**SMS, "text": "   "}, "GECERSIZ_METIN"),
    ("/sms", {**SMS, "text": "x" * 301}, "GECERSIZ_METIN"),
    ("/sms", {**SMS, "text": "a\nb"}, "GECERSIZ_KARAKTER"),
    ("/sms", {**SMS, "text": "a" + chr(0x202E) + "b"}, "GECERSIZ_KARAKTER"),
])
def test_hatali_istek_400_ve_kayit_yok(sunucu, yol, govde, kod):
    port, kutu, _ = sunucu
    assert istek(port, "POST", yol, govde) == (400, {"hata": kod})
    assert kutu.liste() == []


def test_metin_sinirda_kabul(sunucu):
    port, _, _ = sunucu
    assert istek(port, "POST", "/sms", {**SMS, "text": "x" * 300})[0] == 202


def test_buyuk_govde_413(sunucu):
    port, kutu, _ = sunucu
    ham = json.dumps({**SMS, "text": "x" * 5000}).encode()
    assert istek(port, "POST", "/sms", ham=ham)[0] == 413
    assert kutu.liste() == []


def test_json_olmayan_icerik_415_ve_bozuk_json_400(sunucu):
    port, _, _ = sunucu
    assert istek(port, "POST", "/sms", ham=b"to=1", basliklar={"Content-Type": "text/plain"})[0] == 415
    assert istek(port, "POST", "/sms", ham=b"{bozuk")[0] == 400
    assert istek(port, "POST", "/sms", ham=b"\xff\xfe")[0] == 400
    assert istek(port, "POST", "/sms", ham=b"[" * 2000 + b"]" * 2000)[0] == 400


def test_content_length_yok_411(sunucu):
    port, _, _ = sunucu
    baglanti = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    baglanti.putrequest("POST", "/sms")
    baglanti.putheader("X-Api-Key", ANAHTAR)
    baglanti.putheader("Content-Type", "application/json")
    baglanti.endheaders()
    assert baglanti.getresponse().status == 411
    baglanti.close()


def test_bilinmeyen_yol_404(sunucu):
    port, _, _ = sunucu
    assert istek(port, "POST", "/whatsapp", SMS)[0] == 404
    assert istek(port, "GET", "/gelen/../saglik")[0] == 404


def test_kutu_bosaltilir_ve_sinirli(sunucu):
    port, kutu, _ = sunucu
    istek(port, "POST", "/sms", SMS)
    assert istek(port, "DELETE", "/gelen")[0] == 204
    assert kutu.liste() == []
    for i in range(sms_mock.KUTU_BOYUTU + 5):
        kutu.ekle({"id": str(i), "kanal": "sms", "ref": str(i)})
    assert len(kutu.liste()) == sms_mock.KUTU_BOYUTU


@pytest.mark.parametrize("anahtar", [None, "", "kisa"])
def test_zayif_anahtarla_baslamaz(anahtar):
    with pytest.raises(ValueError):
        sms_mock.isleyici_olustur(anahtar, sms_mock.Kutu())


def test_maskele():
    assert sms_mock.maskele("sms", "+905321234567") == "+90532***4567"
    assert sms_mock.maskele("eposta", "ayse@ornek.test") == "a***@ornek.test"


def test_ayni_ref_ikinci_kez_gonderilmez(sunucu):
    port, kutu, loglar = sunucu
    d1, g1 = istek(port, "POST", "/sms", SMS)
    d2, g2 = istek(port, "POST", "/sms", {**SMS, "text": "farkli metin"})
    assert (d1, d2) == (202, 202) and g1 == g2
    assert len(kutu.liste()) == 1 and kutu.liste()[0]["text"] == SMS["text"]
    assert "TEKRAR" in loglar[1]
    # Aynı ref başka kanalda ya da ref'siz mesaj ayrı sayılır.
    assert istek(port, "POST", "/eposta", {**EPOSTA, "ref": SMS["ref"]})[1]["id"] != g1["id"]
    istek(port, "POST", "/sms", {"to": SMS["to"], "text": "x"})
    istek(port, "POST", "/sms", {"to": SMS["to"], "text": "x"})
    assert len(kutu.liste()) == 4

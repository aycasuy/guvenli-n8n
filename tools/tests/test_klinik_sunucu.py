"""web/klinik_sunucu.py testleri: giriş, oturum, deneme sınırı, CSRF ve n8n yanıtının süzülmesi."""

from __future__ import annotations

import hashlib
import http.client
import json
import re
import sys
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

KOK = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(KOK / "web"), str(KOK / "tools" / "tests")]
import klinik_sunucu as ks  # noqa: E402
from form_sunucu import HizSiniri  # noqa: E402
from test_form_sunucu import SahteN8n  # noqa: E402

ANAHTAR = "k" * 40
KOKEN = "http://klinik.localhost:8082"
SIFRE = "dogru-at-pil-zimba"
TUZ = b"t" * 16
STATIK = KOK / "web" / "klinik_statik"
PERSONEL = {ad: (TUZ, ks.sifre_ozeti(SIFRE, TUZ)) for ad in ("ayse", "mehmet")}
LISTE = {"randevular": [{"ref": "r1", "sahip_adi": "Ayşe"}], "islemler": []}


class Saat:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class Ortam:
    def __init__(self, hiz=1000, **deneme):
        self.n8n, self.loglar, self.saat = SahteN8n(), [], Saat()
        self.yanit({"tamam": True})
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), ks.isleyici_olustur(
            ANAHTAR, self.n8n.url, KOKEN, STATIK, PERSONEL, self.loglar.append,
            ks.Oturumlar(saat=self.saat), ks.Denemeler(saat=self.saat, **deneme), HizSiniri(hiz, hiz)))
        self.srv.daemon_threads = True
        threading.Thread(target=self.srv.serve_forever, args=(0.02,), daemon=True).start()

    def yanit(self, veri, durum=200):
        self.n8n.yanit = (durum, veri if isinstance(veri, bytes) else json.dumps(veri).encode(), {}, 0)

    def iste(self, yol, veri=None, cerez="", yontem="POST", **basliklar):
        c = http.client.HTTPConnection("127.0.0.1", self.srv.server_address[1], timeout=10)
        b = {"Content-Type": "application/json", "Origin": KOKEN, "Host": KOKEN[7:], "Cookie": cerez}
        b.update({k.replace("_", "-"): v for k, v in basliklar.items()})
        govde = veri if isinstance(veri, bytes) else json.dumps(veri or {}).encode()
        c.request(yontem, yol, govde if yontem == "POST" else None, {k: v for k, v in b.items() if v})
        r = c.getresponse()
        ham = r.read()
        c.close()
        return r.status, (json.loads(ham) if "json" in r.getheader("Content-Type", "") else ham), r

    def giris(self, ad="ayse", sifre=SIFRE, cerez=""):
        d, v, r = self.iste("/api/giris", {"kullanici": ad, "sifre": sifre}, cerez)
        return d, v, (r.getheader("Set-Cookie") or "").split(";")[0]

    def kapat(self):
        self.srv.shutdown()
        self.n8n.srv.shutdown()


@pytest.fixture
def o():
    ortam = Ortam()
    yield ortam
    ortam.kapat()


# ---------------------------------------------------------------- giriş

def test_giris_cerezi_httponly_ve_samesite(o):
    d, v, r = o.iste("/api/giris", {"kullanici": "ayse", "sifre": SIFRE})
    cerez = r.getheader("Set-Cookie")
    assert (d, v) == (200, {"kullanici": "ayse"})
    assert "HttpOnly" in cerez and "SameSite=Strict" in cerez
    assert len(re.match(r"klinik_oturum=([\w-]+);", cerez)[1]) >= 43  # 256 bit
    assert json.loads(o.n8n.istekler[0]["govde"]) == {"kullanici": "ayse", "istek": {"islem": "giris"}}


@pytest.mark.parametrize("ad,sifre", [
    ("ayse", "yanlis-sifre-1"), ("olmayan", SIFRE), ("ayse", ""), ("AYSE", SIFRE), ("ayse", SIFRE + " "),
    ("ayse", "x" * 129), (None, SIFRE), ("ayse", ["a"]), ({"$ne": 1}, SIFRE), ("ayse", "\ud800"), ("a,b:c", SIFRE)])
def test_hatali_giris_hep_ayni_yaniti_verir(o, ad, sifre):
    d, v, cerez = o.giris(ad, sifre)
    assert (d, v["hata"], cerez) == (401, "GIRIS_HATALI", "")
    assert not o.n8n.istekler


def test_bilinmeyen_kullanicida_da_scrypt_hesaplanir(o, monkeypatch):
    sayac = []
    gercek = ks.sifre_ozeti
    monkeypatch.setattr(ks, "sifre_ozeti", lambda s, t: sayac.append(1) or gercek(s, t))
    o.giris("olmayan")
    assert sayac == [1]


def test_bes_yanlistan_sonra_dogru_sifre_de_bekler(o):
    for _ in range(5):
        assert o.giris(sifre="yanlis-sifre-1")[0] == 401
    assert o.giris()[1]["hata"] == "COK_DENEME"
    assert o.giris("mehmet")[0] == 200  # başka personel etkilenmez
    o.saat.t += 301
    assert o.giris()[0] == 200


def test_toplam_deneme_siniri_isim_degistirerek_asilamaz():
    o = Ortam(toplam=6)
    try:
        assert [o.giris(f"isim{i}")[0] for i in range(8)] == [401] * 6 + [429] * 2
    finally:
        o.kapat()


def test_paralel_denemeler_siniri_birlikte_gecemez():
    d, sonuc = ks.Denemeler(), []
    bariyer = threading.Barrier(30)

    def dene():
        bariyer.wait()
        sonuc.append(d.basla("ayse"))
    isler = [threading.Thread(target=dene) for _ in range(30)]
    [i.start() for i in isler]
    [i.join() for i in isler]
    assert sonuc.count(True) == 5


def test_giris_kaydedilemezse_oturum_acilmaz(o):
    o.yanit({"hata": "x"}, 500)
    d, v, cerez = o.giris()
    assert (d, v["hata"], cerez) == (502, "SUNUCU", "")


# ---------------------------------------------------------------- oturum

@pytest.mark.parametrize("cerez", ["", "klinik_oturum=", "klinik_oturum=uydurma", "klinik_oturum=\"", "baska=1"])
def test_oturumsuz_islem_n8n_e_ulasmaz(o, cerez):
    d, v, _ = o.iste("/api/islem", {"islem": "liste", "bas": "2027-01-04"}, cerez)
    assert (d, v["hata"]) == (401, "OTURUM_YOK")
    assert not o.n8n.istekler


def test_cikis_ve_yeniden_giris_eski_cerezi_oldurur(o):
    _, _, c1 = o.giris()
    _, _, c2 = o.giris(cerez=c1)
    assert c1 != c2
    assert o.iste("/api/islem", {"islem": "iptal"}, c1)[0] == 401
    assert o.iste("/api/islem", {"islem": "iptal"}, c2)[0] == 200
    o.iste("/api/cikis", {}, c2)
    assert o.iste("/api/islem", {"islem": "iptal"}, c2)[0] == 401


def test_otomatik_yenileme_oturumu_uzatmaz_islem_uzatir(o):
    _, _, c = o.giris()
    o.yanit(LISTE)
    oto = {"islem": "liste", "bas": "2027-01-04", "otomatik": True}
    o.saat.t += 1000
    assert o.iste("/api/islem", {**oto, "otomatik": False}, c)[0] == 200
    o.saat.t += 1700
    assert o.iste("/api/islem", oto, c)[0] == 200
    o.saat.t += 200
    assert o.iste("/api/islem", oto, c)[0] == 401


def test_oturum_en_fazla_on_saat():
    s = Saat()
    ot = ks.Oturumlar(saat=s)
    j = ot.ac("ayse")
    for _ in range(35):
        s.t += 1000
        assert ot.kim(j) == "ayse"
    s.t += 1000
    assert ot.kim(j) is None


def test_oturum_sayisi_sinirli_ve_jeton_acik_durmaz():
    ot = ks.Oturumlar(en_fazla=3)
    j = [ot.ac("ayse") for _ in range(5)]
    assert [ot.kim(x) for x in j] == [None, None, "ayse", "ayse", "ayse"]
    assert not set(j) & set(ot._o)


# ---------------------------------------------------------------- işlem

def test_kullanici_adi_oturumdan_gelir_tarayicidan_degil(o):
    _, _, c = o.giris()
    o.yanit(LISTE)
    d, v, _ = o.iste("/api/islem", {"islem": "liste", "bas": "2027-01-04", "kullanici": "mehmet"}, c)
    son = o.n8n.istekler[-1]
    assert (d, v["kullanici"]) == (200, "ayse")
    assert json.loads(son["govde"])["kullanici"] == "ayse"
    assert {k.lower(): x for k, x in son["basliklar"].items()}["x-api-key"] == ANAHTAR


@pytest.mark.parametrize("islem", ["giris", "sil", "", None, ["liste"], {"a": 1}, 5])
def test_listede_olmayan_islem_iletilmez(o, islem):
    _, _, c = o.giris()
    once = len(o.n8n.istekler)
    assert o.iste("/api/islem", {"islem": islem}, c)[1]["hata"] == "GECERSIZ_ISTEK"
    assert len(o.n8n.istekler) == once


@pytest.mark.parametrize("durum,govde", [
    (500, b'{"hata":"SUNUCU_HATASI"}'), (404, b'{"message":"webhook not registered"}'), (200, b"<html>"),
    (200, b"[]"), (200, b'{"message":"Workflow was started"}'), (200, b"x" * (ks.EN_FAZLA_YANIT + 1)),
    (200, b'{"hata":"password for klinik_personel"}'), (302, b"")])
def test_n8n_beklenmeyen_yaniti_disari_sizmaz(o, durum, govde):
    _, _, c = o.giris()
    o.yanit(govde, durum)
    d, v, _ = o.iste("/api/islem", {"islem": "iptal", "ref": "x"}, c)
    assert (d, v) == (502, {"hata": "SUNUCU", "mesaj": ks.HATALAR["SUNUCU"][1]})


def test_loglarda_musteri_bilgisi_ve_sifre_yok(o):
    _, _, c = o.giris()
    o.giris("ayse", "gizli-yanlis-sifre")
    o.iste("/api/islem", {"islem": "ekle", "sahip_adi": "Zeynep Kaya", "telefon": "+905321234567"}, c)
    assert o.loglar == ["GIRIS kullanici=ayse", "GIRIS_RED sebep=HATALI", "ISLEM kullanici=ayse islem=ekle"]


# ---------------------------------------------------------------- HTTP

@pytest.mark.parametrize("yol", ["/api/giris", "/api/cikis", "/api/islem"])
@pytest.mark.parametrize("koken", ["", "null", "http://localhost:8081", "http://localhost:8082", "http://klinik.localhost:8082.kotu.test", "https://klinik.localhost:8082"])
def test_yabanci_kokenden_istek_reddedilir(o, yol, koken):
    assert o.iste(yol, {}, Origin=koken)[0] == 403


@pytest.mark.parametrize("host", ["localhost:8082", "127.0.0.1:8082", "kotu.test:8082"])
def test_baska_adla_gelen_istek(o, host):
    """Oturum çerezi localhost'a yazılmamalı (8081'deki forma da giderdi); DNS rebinding de durmalı."""
    assert o.iste("/api/giris", {"kullanici": "ayse", "sifre": SIFRE}, Host=host)[0] == 403
    d, _, r = o.iste("/", yontem="GET", Host=host)
    assert (d, r.getheader("Location"), r.getheader("Set-Cookie")) == (302, KOKEN + "/", None)


@pytest.mark.parametrize("govde", [b'{"islem":"liste","bas":1e400}', b'{"islem":"ekle","sahip_adi":"\\ud800"}'])
def test_yazilamayan_deger_baglantiyi_koparmaz(o, govde):
    _, _, c = o.giris()
    once = len(o.n8n.istekler)
    assert o.iste("/api/islem", govde, c)[:1] == (400,)
    assert len(o.n8n.istekler) == once


def test_govde_kontrolleri(o):
    assert o.iste("/api/giris", b"a=1", Content_Type="application/x-www-form-urlencoded")[0] == 415
    assert o.iste("/api/giris", b"x" * (ks.EN_FAZLA_GOVDE + 1))[0] == 413
    for kotu in (b"", b"[]", b"{", b"\xff\xfe", b"[" * 2000):
        assert o.iste("/api/giris", kotu)[0] == 400
    assert o.iste("/api/yok", {})[0] == 404


def test_hiz_siniri():
    o = Ortam(hiz=3)
    try:
        assert [o.iste("/api/cikis")[0] for _ in range(4)] == [200, 200, 200, 429]
    finally:
        o.kapat()


def test_sayfa_basliklari_ve_yol_gecisi(o):
    for yol in ("/", "/klinik.js", "/klinik.css"):
        d, _, r = o.iste(yol, yontem="GET")
        assert d == 200 and r.getheader("Cache-Control") == "no-store"
        assert "default-src 'none'" in r.getheader("Content-Security-Policy")
    for yol in ("/../klinik_sunucu.py", "/klinik.html", "/api/islem", "/%2e%2e/form_sunucu.py"):
        assert o.iste(yol, yontem="GET")[0] == 404


def test_sayfada_satir_ici_kod_ve_html_enjeksiyonu_yok():
    html = (STATIK / "klinik.html").read_text(encoding="utf-8")
    js = (STATIK / "klinik.js").read_text(encoding="utf-8")
    assert not re.search(r"<script(?![^>]*\bsrc=)|\son\w+=|style=|https?://", html)
    assert not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\b|localStorage|sessionStorage", js)


# ---------------------------------------------------------------- ayarlar

def test_personel_oku():
    kayit = f"ayse:{'a' * 32}:{'b' * 64}"
    assert ks.personel_oku("") == {}
    assert ks.personel_oku(kayit) == {"ayse": (b"\xaa" * 16, b"\xbb" * 32)}
    for kotu in (f"{kayit},{kayit}", "ayse:sifre", f"Ayse:{'a' * 32}:{'b' * 64}", f"ayse:{'a' * 32}:", f"ayse:{'z' * 32}:{'b' * 64}"):
        with pytest.raises(ValueError):
            ks.personel_oku(kotu)


def test_anahtarsiz_personel_varsa_baslamaz():
    with pytest.raises(ValueError):
        ks.isleyici_olustur("", "http://x", KOKEN, STATIK, PERSONEL)
    ks.isleyici_olustur("", "http://x", KOKEN, STATIK, {})  # ilk kurulum: personel yok, açılır


def test_scrypt_ozeti_standart():
    assert ks.sifre_ozeti("ş", TUZ) == hashlib.scrypt("ş".encode(), salt=TUZ, n=16384, r=8, p=1, dklen=32)

"""web/form_sunucu.py testleri: form sunucusu + arkasında sahte bir "n8n" (kaydeden, istenen yanıtı veren)."""

from __future__ import annotations

import http.client
import json
import re
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

KOK = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(KOK / "web"))
import form_sunucu as fs  # noqa: E402

ANAHTAR = "k" * 40
KOKEN = "http://localhost:8081"
GECERLI = json.dumps({"sahip_adi": "Ayşe Yılmaz", "telefon": "+905321234567", "eposta": "",
                      "hayvan_adi": "Pamuk", "hayvan_turu": "kedi", "sebep": "",
                      "randevu_zamani": "2026-12-14T10:00:00+03:00", "kvkk_onay": True}).encode()


class SahteN8n:
    """Gelen istekleri kaydeder; `yanit` ile ne döneceği ayarlanır: (durum, gövde, başlıklar, gecikme)."""

    def __init__(self):
        self.istekler: list[dict] = []
        self.yanit = (201, b'{"takip_kodu": "abc", "randevu_zamani": "2026-12-14T10:00:00+03:00"}', {}, 0)
        dis = self

        class H(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                govde = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                dis.istekler.append({"yol": self.path, "basliklar": dict(self.headers), "govde": govde})
                durum, cevap, basliklar, gecikme = dis.yanit
                time.sleep(gecikme)
                self.send_response(durum)
                for k, v in basliklar.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(cevap)))
                self.end_headers()
                self.wfile.write(cevap)

            def log_message(self, *a):
                pass

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.srv.daemon_threads = True
        threading.Thread(target=self.srv.serve_forever, args=(0.02,), daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}/webhook/randevu"


@pytest.fixture(scope="module")
def _ortam():
    n8n = SahteN8n()
    loglar: list[str] = []
    hiz = fs.HizSiniri(istemci_basina=1000, toplam=1000)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), fs.isleyici_olustur(
        ANAHTAR, n8n.url, {KOKEN}, KOK / "web" / "statik", hiz, loglar.append))
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1], n8n, loglar
    srv.shutdown()
    n8n.srv.shutdown()


@pytest.fixture
def ortam(_ortam):
    _, n8n, loglar = _ortam
    n8n.istekler.clear()
    loglar.clear()
    n8n.yanit = (201, b'{"takip_kodu": "abc", "randevu_zamani": "2026-12-14T10:00:00+03:00"}', {}, 0)
    return _ortam


def istek(port, yontem, yol, govde=None, basliklar=None):
    b = {"Origin": KOKEN, "Content-Type": "application/json"}
    b.update(basliklar or {})
    b = {k: v for k, v in b.items() if v is not None}
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    c.request(yontem, yol, body=govde, headers=b)
    y = c.getresponse()
    icerik = y.read()
    c.close()
    return y.status, dict(y.getheaders()), icerik


def _json(icerik):
    return json.loads(icerik.decode("utf-8"))


# --- Statik dosyalar ve başlıklar ---------------------------------------------------------

@pytest.mark.parametrize("yol,tur", [("/", "text/html"), ("/form.js", "text/javascript"), ("/form.css", "text/css")])
def test_statik_dosyalar_ve_guvenlik_basliklari(ortam, yol, tur):
    port, _, _ = ortam
    durum, b, icerik = istek(port, "GET", yol)
    assert durum == 200 and b["Content-Type"].startswith(tur) and icerik
    assert b["Content-Security-Policy"] == (
        "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
        "img-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
    assert b["X-Content-Type-Options"] == "nosniff" and b["X-Frame-Options"] == "DENY"
    assert b["Referrer-Policy"] == "no-referrer"
    assert b["Server"] == "randevu-form"  # Python sürümü sızmaz
    assert b["Cross-Origin-Embedder-Policy"] == "require-corp"            # ZAP 90004
    assert b["Cross-Origin-Opener-Policy"] == "same-origin"


@pytest.mark.parametrize("dosya", ["index.html", "sohbet.html"])
def test_formlar_get_ile_gonderilemez(dosya):
    # ZAP 10024: method yazılmayan form, JavaScript yüklenmezse GET ile gönderilir; telefon ve
    # e-posta adres çubuğuna, tarayıcı geçmişine düşer. Her form açıkça POST olmalı.
    html = (KOK / "web" / "statik" / dosya).read_text(encoding="utf-8")
    formlar = re.findall(r"<form\b[^>]*>", html)
    assert formlar and all(re.search(r'\bmethod="post"', f) for f in formlar), formlar


@pytest.mark.parametrize("yol", ["/../form_sunucu.py", "/form_sunucu.py", "/statik/form.js", "/%2e%2e/form_sunucu.py",
                                 "//etc/passwd", "/index.html", "/form.js?x=1", "/.env"])
def test_sadece_izinli_uc_dosya(ortam, yol):
    port, _, _ = ortam
    durum, _, icerik = istek(port, "GET", yol)
    assert durum == 404 and b"import" not in icerik


@pytest.mark.parametrize("sayfa,betik", [("index.html", "/form.js"), ("sohbet.html", "/sohbet.js")])
def test_html_satir_ici_script_yok(sayfa, betik):
    html = (KOK / "web" / "statik" / sayfa).read_text(encoding="utf-8")
    etiketler = re.findall(r"<script\b[^>]*>", html, flags=re.IGNORECASE)
    assert etiketler == [f'<script src="{betik}" defer>']  # tek script, dış dosya
    assert not re.search(r"\son[a-z]+\s*=", html, flags=re.IGNORECASE)  # onclick=, onload= ...
    assert "style=" not in html and "<style" not in html.lower()
    js = (KOK / "web" / "statik" / betik.lstrip("/")).read_text(encoding="utf-8")
    assert "innerHTML" not in js and "outerHTML" not in js and "insertAdjacentHTML" not in js
    assert "eval(" not in js and "X-Api-Key" not in js and "localStorage" not in js


# --- İletme ------------------------------------------------------------------------------

def test_gecerli_gonderim_anahtarla_iletilir_yanit_doner(ortam):
    port, n8n, loglar = ortam
    durum, b, icerik = istek(port, "POST", "/api/randevu", GECERLI)
    assert durum == 201 and _json(icerik)["takip_kodu"] == "abc"
    assert b["Cache-Control"] == "no-store"
    [gelen] = n8n.istekler
    assert gelen["yol"] == "/webhook/randevu" and gelen["govde"] == GECERLI   # gövde aynen
    assert gelen["basliklar"]["X-Api-Key"] == ANAHTAR                         # anahtarı sunucu ekledi
    assert ANAHTAR.encode() not in icerik and ANAHTAR not in str(b)           # yanıtta yok
    assert all(ANAHTAR not in s and "Ayşe" not in s and "+90532" not in s for s in loglar)


def test_tarayicidan_gelen_anahtar_veya_cerez_iletilmez(ortam):
    port, n8n, _ = ortam
    istek(port, "POST", "/api/randevu", GECERLI, {"X-Api-Key": "saldirgan", "Cookie": "n8n-auth=x"})
    [gelen] = n8n.istekler
    assert gelen["basliklar"]["X-Api-Key"] == ANAHTAR and "Cookie" not in gelen["basliklar"]


@pytest.mark.parametrize("durum", [400, 409, 500])
def test_akis1_hata_yanitlari_aynen_doner(ortam, durum):
    port, n8n, _ = ortam
    n8n.yanit = (durum, json.dumps({"hata": "SLOT_DOLU", "mesaj": "Bu saat dolu."}).encode(), {}, 0)
    d, _, icerik = istek(port, "POST", "/api/randevu", GECERLI)
    assert d == durum and _json(icerik) == {"hata": "SLOT_DOLU", "mesaj": "Bu saat dolu."}


def test_yanittaki_bilinmeyen_alanlar_suzulur(ortam):
    port, n8n, _ = ortam
    n8n.yanit = (201, json.dumps({"takip_kodu": "abc", "telefon": "+905321234567",
                                  "detay": {"x": 1}, "mesaj": 5}).encode(), {}, 0)
    _, _, icerik = istek(port, "POST", "/api/randevu", GECERLI)
    assert _json(icerik) == {"takip_kodu": "abc"}


@pytest.mark.parametrize("yanit", [
    (403, b"Authorization data is wrong!", {}),            # n8n anahtarı reddetti
    (422, b'{"message":"bozuk"}', {}),                       # n8n bozuk JSON
    (404, b'{"message":"webhook yok"}', {}),                 # akış yayında değil
    (200, b'{"takip_kodu":"abc"}', {}),                      # beklenmeyen durum kodu
    (201, b"html degil json", {}),                           # JSON değil
    (201, b'["liste"]', {}),                                 # nesne değil
    (201, b'{"randevu_zamani":"x"}', {}),                    # 201 ama takip kodu yok
    (400, b'{"hata":"X"}', {}),                              # mesaj yok
    (201, b'{"takip_kodu":"' + b"a" * 5000 + b'"}', {}),      # çok büyük yanıt
    (302, b"", {"Location": "http://baska-site.test/"}),     # yönlendirme izlenmez
])
def test_beklenmeyen_n8n_yaniti_sabit_502(ortam, yanit):
    port, n8n, _ = ortam
    n8n.yanit = (*yanit, 0)
    d, _, icerik = istek(port, "POST", "/api/randevu", GECERLI)
    assert d == 502 and _json(icerik)["hata"] == "SUNUCU_HATASI"
    assert b"Authorization" not in icerik and b"message" not in icerik
    assert len(n8n.istekler) == 1  # yönlendirme izlenmedi: tek istek


def test_n8n_ulasilamaz_502():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), fs.isleyici_olustur(
        ANAHTAR, "http://127.0.0.1:9/webhook/randevu", {KOKEN}, KOK / "web" / "statik",
        fs.HizSiniri(100, 100), lambda s: None))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        d, _, icerik = istek(srv.server_address[1], "POST", "/api/randevu", GECERLI)
        assert d == 502 and _json(icerik)["hata"] == "SUNUCU_HATASI"
    finally:
        srv.shutdown()


def test_n8n_zaman_asimi_502(ortam, monkeypatch):
    port, n8n, _ = ortam
    asil = fs.ilet
    monkeypatch.setattr(fs, "ilet", lambda h, a, g, **k: asil(h, a, g, zaman_asimi=0.3, rota=k["rota"]))
    n8n.yanit = (201, b'{"takip_kodu":"abc"}', {}, 1.0)
    assert istek(port, "POST", "/api/randevu", GECERLI)[0] == 502


# --- Reddedilen istekler (n8n'e hiç gitmez) ---------------------------------------------

@pytest.mark.parametrize("origin", [None, "http://kotu-site.test", "null", "http://localhost:8081.kotu.test",
                                    "https://localhost:8081", "http://localhost:5678"])
def test_baska_kaynaktan_gonderim_reddedilir(ortam, origin):
    port, n8n, _ = ortam
    d, _, icerik = istek(port, "POST", "/api/randevu", GECERLI, {"Origin": origin})
    assert d == 403 and _json(icerik)["hata"] == "KAYNAK" and n8n.istekler == []


@pytest.mark.parametrize("basliklar,govde,kod", [
    ({"Content-Type": "text/plain"}, GECERLI, 415),                        # basit form/CSRF biçimi
    ({"Content-Type": "application/x-www-form-urlencoded"}, b"a=1", 415),
    ({}, b"x" * 5000, 413),
])
def test_tur_ve_boyut(ortam, basliklar, govde, kod):
    port, n8n, _ = ortam
    assert istek(port, "POST", "/api/randevu", govde, basliklar)[0] == kod
    assert n8n.istekler == []


@pytest.mark.parametrize("govde", [b"{bozuk", b"[]", b"\"metin\"", b"null", bytes([0xFF, 0xFE]) + b"{}",
                                   b"[" * 2000 + b"]" * 2000, b"",
                                   # Elle saldırı testi F08/F12: __proto__ (iç içe de) ve tekrarlanan anahtar.
                                   b'{"sahip_adi": "A", "__proto__": {"durum": "iptal"}}',
                                   b'{"a": {"b": [{"__proto__": 1}]}}',
                                   b'{"telefon": "+905321234567", "telefon": "+905329999999"}',
                                   b'{"\\u005f_proto__": 1}',  # kaçışlı yazım
                                   # İnceleme bulgusu: Python NaN/Infinity kabul eder, n8n etmez.
                                   b'{"kvkk_onay": NaN}', b'{"a": Infinity}', b'{"a": [-Infinity]}'])
def test_json_nesnesi_olmayan_govde_400_ve_iletilmez(ortam, govde):
    # ZAP bulgusu: bozuk JSON n8n'de 422 alıyor, vekil bunu 502 "hizmet verilemiyor" yapıyordu.
    port, n8n, _ = ortam
    d, _, icerik = istek(port, "POST", "/api/randevu", govde)
    assert d == 400 and _json(icerik)["hata"] == "GECERSIZ_GOVDE" and n8n.istekler == []


def test_content_length_yok_411(ortam):
    port, n8n, _ = ortam
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    c.putrequest("POST", "/api/randevu")
    c.putheader("Origin", KOKEN)
    c.putheader("Content-Type", "application/json")
    c.endheaders()
    assert c.getresponse().status == 411 and n8n.istekler == []


def test_chunked_govde_content_length_yok_411(ortam):
    port, n8n, _ = ortam
    with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
        s.sendall(b"POST /api/randevu HTTP/1.1\r\nHost: x\r\nOrigin: " + KOKEN.encode() +
                  b"\r\nContent-Type: application/json\r\nTransfer-Encoding: chunked\r\n\r\n"
                  b"5\r\n{\"a\":\r\n0\r\n\r\n")
        assert s.recv(100).startswith(b"HTTP/1.0 411")
    assert n8n.istekler == []


def test_kutuphane_hata_sayfalarinda_da_guvenlik_basliklari(ortam):
    port, _, _ = ortam
    durum, b, _ = istek(port, "OPTIONS", "/api/randevu")
    assert durum == 501
    assert b["Content-Security-Policy"].startswith("default-src 'none'")
    assert b["X-Content-Type-Options"] == "nosniff" and b["X-Frame-Options"] == "DENY"


def test_bilinmeyen_yol_ve_yontem(ortam):
    port, n8n, _ = ortam
    assert istek(port, "POST", "/webhook/randevu", GECERLI)[0] == 404
    assert istek(port, "POST", "/api/randevu/../x", GECERLI)[0] == 404
    assert istek(port, "PUT", "/api/randevu", GECERLI)[0] == 501
    assert n8n.istekler == []


# --- Hız sınırı --------------------------------------------------------------------------

class Saat:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def test_hiz_siniri_istemci_ve_toplam():
    saat = Saat()
    h = fs.HizSiniri(istemci_basina=3, toplam=5, pencere_sn=60, saat=saat)
    assert [h.izin("a") for _ in range(4)] == [True, True, True, False]
    assert h.izin("b") and h.izin("b")
    assert not h.izin("c")             # toplam 5 doldu
    saat.t += 60.1                      # pencere geçti
    assert h.izin("a") and h.izin("c")


def test_hiz_siniri_bellek_temizlenir():
    saat = Saat()
    h = fs.HizSiniri(istemci_basina=1, toplam=10_000, pencere_sn=1, saat=saat)
    for i in range(1000):
        h.izin(f"ip{i}")
    saat.t += 0.5
    h.izin("yeni")                      # pencere dolmadan temizlik yok, kayıtlar duruyor
    assert len(h._istemci) == 1001
    saat.t += 1.0                       # "ip*" kayıtlarının süresi doldu
    h.izin("son")
    assert set(h._istemci) == {"son"}   # "yeni" de tam pencere sınırında, o da silindi


def test_hiz_siniri_429_ve_n8ne_gitmez(ortam):
    _, n8n, _ = ortam
    srv = ThreadingHTTPServer(("127.0.0.1", 0), fs.isleyici_olustur(
        ANAHTAR, n8n.url, {KOKEN}, KOK / "web" / "statik", fs.HizSiniri(2, 100), lambda s: None))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        durumlar = [istek(srv.server_address[1], "POST", "/api/randevu", GECERLI)[0] for _ in range(3)]
        assert durumlar == [201, 201, 429] and len(n8n.istekler) == 2
    finally:
        srv.shutdown()


@pytest.mark.parametrize("anahtar", [None, "", "kisa"])
def test_zayif_anahtarla_baslamaz(anahtar):
    with pytest.raises(ValueError):
        fs.isleyici_olustur(anahtar, "http://x", {KOKEN}, KOK / "web" / "statik", fs.HizSiniri(1, 1))


def test_koken_listesi_bos_olamaz():
    with pytest.raises(ValueError):
        fs.isleyici_olustur(ANAHTAR, "http://x", set(), KOK / "web" / "statik", fs.HizSiniri(1, 1))


# --- Bozuk n8n yanıtları (ham soket) -----------------------------------------------------

def _ham_sunucu(cevap: bytes) -> str:
    """Her bağlantıya `cevap` baytlarını yazıp kapatan sunucu: yarım ya da bozuk HTTP yanıtı için."""
    dinle = socket.socket()
    dinle.bind(("127.0.0.1", 0))
    dinle.listen(4)

    def dongu():
        while True:
            try:
                b, _ = dinle.accept()
            except OSError:
                return
            with b:
                b.recv(65536)
                b.sendall(cevap)

    threading.Thread(target=dongu, daemon=True).start()
    return f"http://127.0.0.1:{dinle.getsockname()[1]}/webhook/randevu"


@pytest.mark.parametrize("cevap", [
    b"HTTP/1.1 201 Created\r\nContent-Length: 500\r\n\r\n{\"takip_kodu\":",   # yarım gövde
    b"HTTP/1.1 500 Error\r\nContent-Length: 500\r\n\r\n{\"hata\":",           # hata yanıtı, yarım
    b"BOZUK SATIR\r\n\r\n",                                                     # durum satırı bozuk
    b"",                                                                           # hiç yanıt yok
])
def test_yarim_veya_bozuk_n8n_yaniti_sabit_502(cevap):
    assert fs.ilet(_ham_sunucu(cevap), ANAHTAR, GECERLI, zaman_asimi=3) == fs._hata("SUNUCU")


# --- Yavaş istemci -----------------------------------------------------------------------

def _sunucu(n8n_url, **ayar):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), fs.isleyici_olustur(
        ANAHTAR, n8n_url, {KOKEN}, KOK / "web" / "statik", fs.HizSiniri(100, 100), lambda s: None, **ayar))
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def test_ayni_anda_baglanti_siniri(ortam):
    _, n8n, _ = ortam
    srv = _sunucu(n8n.url, en_fazla_baglanti=1)
    port = srv.server_address[1]
    try:
        tutan = socket.create_connection(("127.0.0.1", port), timeout=5)  # hiçbir şey göndermez
        time.sleep(0.3)
        with pytest.raises((http.client.RemoteDisconnected, ConnectionError)):
            istek(port, "GET", "/saglik")                                # yer yok: yanıtsız kapanır
        tutan.close()
        time.sleep(0.3)
        assert istek(port, "GET", "/saglik")[0] == 200                   # yer açıldı
    finally:
        srv.shutdown()


def test_damla_damla_gonderen_istemci_sure_dolunca_kesilir(ortam):
    _, n8n, _ = ortam
    srv = _sunucu(n8n.url, istek_suresi=1.0)
    try:
        s = socket.create_connection(("127.0.0.1", srv.server_address[1]), timeout=5)
        baslangic = time.monotonic()
        kesildi = False
        for bayt in b"POST /api/randevu HTTP/1.1\r\nOrigin: " * 4:      # her 0.2 sn'de bir bayt
            try:
                s.sendall(bytes([bayt]))
            except OSError:
                kesildi = True
                break
            time.sleep(0.2)
            if time.monotonic() - baslangic > 4:
                break
        if not kesildi:
            s.settimeout(3)
            try:
                kesildi = s.recv(100) == b""
            except OSError:
                kesildi = True
        assert kesildi and time.monotonic() - baslangic < 4
        s.close()
        assert n8n.istekler == []
    finally:
        srv.shutdown()


def test_hiz_siniri_reddedilen_istemci_kayit_acmaz():
    h = fs.HizSiniri(istemci_basina=5, toplam=1, pencere_sn=60, saat=Saat())
    assert h.izin("a")
    assert not any(h.izin(f"ip{i}") for i in range(500))
    assert set(h._istemci) == {"a"}


# --- Sohbet (AI asistan) yolu ------------------------------------------------------------

SOHBET = json.dumps({"oturum": "a" * 32, "telefon": "+905321234567", "mesaj": "Merhaba",
                     "kvkk_onay": True}).encode()


@pytest.fixture
def sohbet_ortam(ortam):
    _, n8n, _ = ortam
    loglar: list[str] = []
    srv = ThreadingHTTPServer(("127.0.0.1", 0), fs.isleyici_olustur(
        ANAHTAR, n8n.url, {KOKEN}, KOK / "web" / "statik", fs.HizSiniri(100, 100), loglar.append,
        istek_suresi=1.0, sohbet_hedef=n8n.url.replace("randevu", "sohbet"), sohbet_hiz=fs.HizSiniri(3, 100)))
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    n8n.yanit = (200, '{"yanit": "Merhaba, nasıl yardımcı olabilirim?", "aciliyet": "normal"}'.encode(), {}, 0)
    yield srv.server_address[1], n8n, loglar
    srv.shutdown()


def test_sohbet_sayfasi_sunulur(sohbet_ortam):
    port, _, _ = sohbet_ortam
    for yol, tur in (("/sohbet", "text/html"), ("/sohbet.js", "text/javascript")):
        durum, b, icerik = istek(port, "GET", yol)
        assert durum == 200 and b["Content-Type"].startswith(tur) and icerik
        assert b["Content-Security-Policy"].startswith("default-src 'none'")


def test_sohbet_iletilir_anahtar_eklenir(sohbet_ortam):
    port, n8n, loglar = sohbet_ortam
    durum, _, icerik = istek(port, "POST", "/api/sohbet", SOHBET)
    assert durum == 200
    assert _json(icerik) == {"yanit": "Merhaba, nasıl yardımcı olabilirim?", "aciliyet": "normal"}
    assert n8n.istekler[-1]["yol"] == "/webhook/sohbet"
    assert n8n.istekler[-1]["basliklar"]["X-Api-Key"] == ANAHTAR and n8n.istekler[-1]["govde"] == SOHBET
    assert loglar == ["ILETILDI yol=/api/sohbet durum=200 hata=-"]  # mesaj ve telefon loglanmaz


@pytest.mark.parametrize("durum,govde", [(400, b'{"hata":"GECERSIZ_TELEFON","mesaj":"x"}'),
                                         (429, b'{"hata":"SINIR","mesaj":"x"}'),
                                         (503, b'{"hata":"ASISTAN_HATASI","mesaj":"x"}')])
def test_sohbet_hata_yanitlari_aynen_doner(sohbet_ortam, durum, govde):
    port, n8n, _ = sohbet_ortam
    n8n.yanit = (durum, govde, {}, 0)
    d, _, icerik = istek(port, "POST", "/api/sohbet", SOHBET)
    assert d == durum and _json(icerik) == json.loads(govde)


@pytest.mark.parametrize("yanit", [
    (200, b'{"aciliyet": "normal"}'),                      # yanit alanı yok
    (200, b'{"yanit": 5}'),                                # metin değil
    (201, b'{"takip_kodu": "abc"}'),                       # randevu yanıtı sohbet yolunda geçmez
    (409, b'{"hata": "SLOT_DOLU", "mesaj": "x"}'),          # sohbet akışının kodu değil
    (500, b'{"hata": "x", "mesaj": "y"}'),
])
def test_sohbet_beklenmeyen_yanit_502(sohbet_ortam, yanit):
    port, n8n, _ = sohbet_ortam
    n8n.yanit = (*yanit, {}, 0)
    d, _, icerik = istek(port, "POST", "/api/sohbet", SOHBET)
    assert d == 502 and _json(icerik)["hata"] == "SUNUCU_HATASI"


def test_sohbet_yanitindaki_fazla_alanlar_suzulur(sohbet_ortam):
    port, n8n, _ = sohbet_ortam
    n8n.yanit = (200, b'{"yanit": "ok", "aciliyet": "acil", "intermediateSteps": [1], "telefon": "+90"}', {}, 0)
    assert _json(istek(port, "POST", "/api/sohbet", SOHBET)[2]) == {"yanit": "ok", "aciliyet": "acil"}


def test_sohbet_kaynak_kontrolu_ve_kendi_hiz_siniri(sohbet_ortam):
    port, n8n, _ = sohbet_ortam
    assert istek(port, "POST", "/api/sohbet", SOHBET, {"Origin": "http://kotu-site.test"})[0] == 403
    durumlar = [istek(port, "POST", "/api/sohbet", SOHBET)[0] for _ in range(4)]
    assert durumlar == [200, 200, 200, 429]                # sohbet sınırı 3
    n8n.yanit = (201, b'{"takip_kodu": "abc"}', {}, 0)
    assert istek(port, "POST", "/api/randevu", GECERLI)[0] == 201   # randevu sınırı ayrı


def test_yavas_yapay_zeka_yaniti_kesilmez(sohbet_ortam):
    # Toplam süre sınırı (1 sn) isteği ALMAK içindir; n8n'in 1.5 sn süren yanıtı beklenir.
    port, n8n, _ = sohbet_ortam
    n8n.yanit = (200, b'{"yanit": "ok"}', {}, 1.5)
    assert istek(port, "POST", "/api/sohbet", SOHBET)[0] == 200


def test_sohbet_adresi_verilmezse_yol_kapali(ortam):
    port, n8n, _ = ortam
    assert istek(port, "POST", "/api/sohbet", SOHBET)[0] == 404 and n8n.istekler == []


def test_sohbet_eszamanli_sinir_mesgul_doner(ortam):
    # Yavaş yapay zeka yanıtları bağlantı yerlerini doldurmasın: sohbet aynı anda en fazla N
    # istek iletir, fazlası beklemeden anlamlı bir 503 alır. Randevu yolu etkilenmez.
    _, n8n, _ = ortam
    loglar: list[str] = []
    srv = ThreadingHTTPServer(("127.0.0.1", 0), fs.isleyici_olustur(
        ANAHTAR, n8n.url, {KOKEN}, KOK / "web" / "statik", fs.HizSiniri(100, 100), loglar.append,
        istek_suresi=5.0, sohbet_hedef=n8n.url.replace("randevu", "sohbet"),
        sohbet_hiz=fs.HizSiniri(100, 100), sohbet_eszamanli=1))
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    try:
        n8n.yanit = (200, b'{"yanit": "ok"}', {}, 1.0)
        sonuclar = []
        t = threading.Thread(target=lambda: sonuclar.append(istek(port, "POST", "/api/sohbet", SOHBET)[0]))
        t.start()
        time.sleep(0.3)
        d, _, icerik = istek(port, "POST", "/api/sohbet", SOHBET)
        assert d == 503 and _json(icerik)["hata"] == "MESGUL"
        t.join()
        assert sonuclar == [200]
        assert istek(port, "POST", "/api/sohbet", SOHBET)[0] == 200   # yer geri bırakıldı
        assert "RED sebep=MESGUL yol=/api/sohbet" in loglar
    finally:
        srv.shutdown()


def test_govdesi_okunmadan_reddedilen_istek_yaniti_hep_alir(ortam):
    """Sunucu gövdeyi okumadan kapatınca istemci ara sıra 10053/RST görüyordu, hata mesajını değil."""
    # Zamanlama sabit: başlıklar gider, sunucu reddeder, gövde ondan SONRA ulaşır.
    s = socket.create_connection(("127.0.0.1", ortam[0]), timeout=5)
    s.sendall(b"POST /api/randevu HTTP/1.1\r\nHost: x\r\nOrigin: http://kotu.test\r\nContent-Length: 3000\r\n\r\n")
    time.sleep(0.15)
    s.sendall(b"x" * 3000)
    time.sleep(0.15)
    yanit = b""
    while parca := s.recv(4096):
        yanit += parca
    s.close()
    assert b" 403 " in yanit.split(b"\r\n")[0] and b"KAYNAK" in yanit
    assert ortam[1].istekler == []


def test_reddedilen_yavas_istemci_baglantiyi_tutamaz(ortam):
    s = socket.create_connection(("127.0.0.1", ortam[0]), timeout=5)
    s.sendall(b"POST /api/randevu HTTP/1.1\r\nHost: x\r\nContent-Length: 4000\r\n\r\n")
    bas = time.monotonic()
    while s.recv(4096):
        pass
    s.close()
    assert time.monotonic() - bas < 2

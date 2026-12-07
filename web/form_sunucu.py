"""Randevu formu sunucusu: formu servis eder, gönderimi anahtarı ekleyerek Akış 1'e iletir.

Neden ayrı bir sunucu? Webhook anahtarı (X-Api-Key) tarayıcıya konamaz: sayfa kaynağındaki
her şeyi herkes okur. Tarayıcı sadece bu sunucuyla konuşur; anahtar burada, ortam değişkeninde
durur ve n8n'e giden isteğe burada eklenir.

Uç noktalar:
  GET  /            form (index.html), /form.js, /form.css   (sadece bu üç dosya)
  POST /api/randevu JSON gövde, Akış 1'e aynen iletilir; yanıt süzülerek döner
  GET  /saglik      Docker healthcheck

Korumalar:
  - Origin kontrolü (CSRF): başka bir siteden gelen gönderim reddedilir.
  - Hız sınırı: istemci başına ve toplam (dakikada).
  - Yavaş istemci: aynı anda en fazla 16 bağlantı, bağlantı başına toplam 20 sn.
  - Gövde en fazla 4 KB, sadece application/json; n8n'e yönlendirme izlenmez.
  - n8n'in kendi hata yanıtları (403 anahtar, 422 bozuk JSON) dışarı yansıtılmaz; sabit 502.
  - Sıkı güvenlik başlıkları (CSP: satır içi script yok, sadece aynı kaynak).
Sadece standart kütüphane.
"""

from __future__ import annotations

import http.client
import json
import os
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import defaultdict, deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

EN_FAZLA_GOVDE = 4096
EN_KISA_ANAHTAR = 32
GECERLI_YANITLAR = {201, 400, 409, 500}  # Akış 1'in kendi JSON yanıtları
YANIT_ALANLARI = {"takip_kodu", "randevu_zamani", "hata", "mesaj"}

STATIK = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/form.js": ("form.js", "text/javascript; charset=utf-8"),
    "/form.css": ("form.css", "text/css; charset=utf-8"),
}

GUVENLIK_BASLIKLARI = {
    # Satır içi script/stil yok, sadece aynı kaynaktan dosya; başka sayfada çerçevelenemez.
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
        "img-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}

HATALAR = {
    "KAYNAK": (403, "Bu form sadece kendi sayfasından gönderilebilir."),
    "HIZ": (429, "Çok fazla deneme yaptınız, lütfen bir dakika sonra tekrar deneyin."),
    "BOYUT": (413, "Gönderilen veri çok büyük."),
    "TUR": (415, "Gönderim biçimi geçersiz."),
    "UZUNLUK": (411, "Gönderim biçimi geçersiz."),
    "SUNUCU": (502, "Randevu şu an alınamıyor, lütfen daha sonra tekrar deneyin."),
}


class HizSiniri:
    """Kayan pencere: pencere içinde istemci başına ve toplam en fazla N istek."""

    def __init__(self, istemci_basina: int, toplam: int, pencere_sn: float = 60.0, saat=time.monotonic):
        self.istemci_basina, self.toplam, self.pencere, self.saat = istemci_basina, toplam, pencere_sn, saat
        self._kilit = threading.Lock()
        self._istemci: dict[str, deque] = defaultdict(deque)
        self._hepsi: deque = deque()
        self._son_temizlik = saat()

    def izin(self, istemci: str) -> bool:
        simdi = self.saat()
        with self._kilit:
            sinir = simdi - self.pencere
            # Pencerede bir kez: süresi dolmuş istemci kayıtları silinir. Kayıt sadece kabul edilen
            # istekte açılır; böylece bellek, pencere içinde kabul edilen istek sayısıyla
            # (en fazla "toplam") sınırlı kalır, reddedilen IP'ler yer kaplamaz.
            if simdi - self._son_temizlik > self.pencere:
                for anahtar in [k for k, v in self._istemci.items() if not v or v[-1] <= sinir]:
                    del self._istemci[anahtar]
                self._son_temizlik = simdi
            while self._hepsi and self._hepsi[0] <= sinir:
                self._hepsi.popleft()
            if len(self._hepsi) >= self.toplam:
                return False
            kuyruk = self._istemci.get(istemci)
            if kuyruk is not None:
                while kuyruk and kuyruk[0] <= sinir:
                    kuyruk.popleft()
                if len(kuyruk) >= self.istemci_basina:
                    return False
            else:
                kuyruk = self._istemci[istemci] = deque()
            self._hepsi.append(simdi)
            kuyruk.append(simdi)
            return True


class _YonlendirmeYok(urllib.request.HTTPRedirectHandler):
    """n8n'e giden istek yönlendirilirse izlenmez: anahtar başka adrese taşınmasın."""

    def redirect_request(self, *args, **kwargs):
        return None


_ACICI = urllib.request.build_opener(_YonlendirmeYok)


def ilet(hedef: str, anahtar: str, govde: bytes, zaman_asimi: float = 10.0) -> tuple[int, dict]:
    """Gövdeyi n8n'e iletir. (durum, süzülmüş yanıt) döner; beklenmeyen her durumda SUNUCU hatası."""
    istek = urllib.request.Request(hedef, data=govde, method="POST",
                                   headers={"Content-Type": "application/json", "X-Api-Key": anahtar})
    try:
        try:
            yanit = _ACICI.open(istek, timeout=zaman_asimi)
        except urllib.error.HTTPError as e:
            yanit = e  # 4xx/5xx de bir yanıttır; gövdesi aşağıda aynı korumayla okunur
        with yanit:
            durum, ham = yanit.status, yanit.read(EN_FAZLA_GOVDE + 1)
    except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError):
        # Bağlantı yok, zaman aşımı, yarıda kesilen ya da bozuk yanıt: hepsi aynı sabit hata.
        return _hata("SUNUCU")
    if durum not in GECERLI_YANITLAR or len(ham) > EN_FAZLA_GOVDE:
        return _hata("SUNUCU")
    try:
        veri = json.loads(ham.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return _hata("SUNUCU")
    if not isinstance(veri, dict):
        return _hata("SUNUCU")
    # Sadece bilinen alanlar, sadece metin değerler.
    suzulmus = {k: v for k, v in veri.items() if k in YANIT_ALANLARI and isinstance(v, str)}
    if durum == 201 and "takip_kodu" not in suzulmus:
        return _hata("SUNUCU")
    if durum != 201 and not {"hata", "mesaj"} <= suzulmus.keys():
        return _hata("SUNUCU")
    return durum, suzulmus


def _hata(kod: str) -> tuple[int, dict]:
    durum, mesaj = HATALAR[kod]
    return durum, {"hata": kod if kod != "SUNUCU" else "SUNUCU_HATASI", "mesaj": mesaj}


def isleyici_olustur(anahtar: str, hedef: str, izinli_kokenler: set[str], statik_klasor: Path,
                     hiz: HizSiniri, log=None, en_fazla_baglanti: int = 16, istek_suresi: float = 20.0):
    if not isinstance(anahtar, str) or len(anahtar) < EN_KISA_ANAHTAR:
        raise ValueError(f"anahtar en az {EN_KISA_ANAHTAR} karakter olmalı")
    if not izinli_kokenler:
        raise ValueError("en az bir izinli köken gerekli")
    yaz = log or (lambda satir: print(satir, file=sys.stderr, flush=True))
    # Dosyalar başlangıçta bir kez okunur: istek yolu dosya sistemine hiç dokunmaz (path traversal yok).
    dosyalar = {yol: ((statik_klasor / ad).read_bytes(), tur) for yol, (ad, tur) in STATIK.items()}

    # Yavaş istemciye (slowloris) karşı iki sınır:
    #  - aynı anda en fazla `en_fazla_baglanti` bağlantı; fazlası yanıtsız hemen kapatılır, beklemede biriken bağlantı olmaz,
    #  - her bağlantıya toplam `istek_suresi` saniye; dolunca soket kapatılır. ("timeout" tek tek
    #    okumalar içindir: 9 saniyede bir bayt gönderen istemciyi tek başına durdurmaz.)
    yer = threading.BoundedSemaphore(en_fazla_baglanti)

    class Isleyici(BaseHTTPRequestHandler):
        server_version = "randevu-form"
        sys_version = ""
        timeout = 10  # tek bir okuma en fazla 10 sn bekler

        def setup(self):
            self._yer_alindi = yer.acquire(blocking=False)
            self._bekci = threading.Timer(istek_suresi, self._sureyi_bitir)
            self._bekci.daemon = True
            self._bekci.start()
            super().setup()

        def _sureyi_bitir(self):
            try:
                self.connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

        def handle(self):
            if not self._yer_alindi:
                yaz("RED sebep=MESGUL")
                return  # yanıt yok, bağlantı kapanır
            super().handle()

        def finish(self):
            self._bekci.cancel()
            try:
                super().finish()
            finally:
                if self._yer_alindi:
                    yer.release()

        def version_string(self):
            return self.server_version  # "Server: randevu-form" (Python sürümü yazılmaz)

        def log_message(self, format, *args):  # noqa: A002
            pass  # istek satırı loglanmaz; kendi (kişisel verisiz) satırlarımız var

        def end_headers(self):
            # Her yanıta, kütüphanenin kendi hata sayfalarına (501, 400, 414...) da güvenlik başlıkları.
            for ad, deger in GUVENLIK_BASLIKLARI.items():
                self.send_header(ad, deger)
            super().end_headers()

        def _gonder(self, durum: int, govde: bytes, tur: str, onbellek: str = "no-store") -> None:
            self.send_response(durum)
            self.send_header("Content-Type", tur)
            self.send_header("Content-Length", str(len(govde)))
            self.send_header("Cache-Control", onbellek)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(govde)

        def _json(self, durum: int, veri: dict) -> None:
            self._gonder(durum, json.dumps(veri, ensure_ascii=False).encode("utf-8"),
                         "application/json; charset=utf-8")

        def do_GET(self):  # noqa: N802
            if self.path == "/saglik":
                return self._json(200, {"durum": "ok"})
            if self.path in dosyalar:
                govde, tur = dosyalar[self.path]
                return self._gonder(200, govde, tur, "no-cache")
            return self._json(404, {"hata": "BULUNAMADI", "mesaj": "Sayfa bulunamadı."})

        do_HEAD = do_GET  # noqa: N815

        def do_POST(self):  # noqa: N802
            if self.path != "/api/randevu":
                return self._json(404, {"hata": "BULUNAMADI", "mesaj": "Sayfa bulunamadı."})
            # CSRF: tarayıcı başka bir siteden gelen isteğe kendi Origin'ini koyar; değiştiremez.
            # Origin'siz istek (curl vb.) de reddedilir: bu uç nokta sadece form içindir.
            if self.headers.get("Origin") not in izinli_kokenler:
                yaz("RED sebep=KAYNAK")
                return self._json(*_hata("KAYNAK"))
            if not hiz.izin(self.client_address[0]):
                yaz("RED sebep=HIZ")
                return self._json(*_hata("HIZ"))
            if self.headers.get_content_type() != "application/json":
                return self._json(*_hata("TUR"))
            try:
                uzunluk = int(self.headers.get("Content-Length", ""))
            except ValueError:
                return self._json(*_hata("UZUNLUK"))
            if uzunluk < 0 or uzunluk > EN_FAZLA_GOVDE:
                return self._json(*_hata("BOYUT"))
            govde = self.rfile.read(uzunluk)
            durum, yanit = ilet(hedef, anahtar, govde)
            yaz(f"ILETILDI durum={durum} hata={yanit.get('hata', '-')}")
            return self._json(durum, yanit)

    return Isleyici


def main() -> None:
    anahtar = os.environ.get("RANDEVU_WEBHOOK_TOKEN", "")
    hedef = os.environ.get("N8N_WEBHOOK_URL", "http://n8n:5678/webhook/randevu")
    kokenler = {k.strip() for k in os.environ.get(
        "FORM_IZINLI_KOKENLER", "http://localhost:8081,http://127.0.0.1:8081").split(",") if k.strip()}
    try:
        isleyici = isleyici_olustur(anahtar, hedef, kokenler, Path(__file__).resolve().parent / "statik",
                                    HizSiniri(istemci_basina=10, toplam=60))
    except (ValueError, OSError) as e:
        sys.exit(f"form sunucusu başlatılamadı: {e}")
    sunucu = ThreadingHTTPServer(("0.0.0.0", 8080), isleyici)  # noqa: S104 (port sadece 127.0.0.1'e yayınlanır)
    sunucu.daemon_threads = True
    print("form sunucusu 8080'de dinliyor", file=sys.stderr, flush=True)
    sunucu.serve_forever()


if __name__ == "__main__":
    main()

"""Randevu formu sunucusu: formu servis eder, gönderimi anahtarı ekleyerek Akış 1'e iletir.

Neden ayrı bir sunucu? Webhook anahtarı (X-Api-Key) tarayıcıya konamaz: sayfa kaynağındaki
her şeyi herkes okur. Tarayıcı sadece bu sunucuyla konuşur; anahtar burada, ortam değişkeninde
durur ve n8n'e giden isteğe burada eklenir.

Uç noktalar:
  GET  /            form (index.html), /form.js, /form.css
  GET  /sohbet      AI asistan sohbet sayfası, /sohbet.js            (sadece bu beş dosya)
  POST /api/randevu JSON gövde, Akış 1'e aynen iletilir; yanıt süzülerek döner
  POST /api/sohbet  JSON gövde, Akış 3'e (AI asistan) aynen iletilir; yanıt süzülerek döner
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
from dataclasses import dataclass
import urllib.error
import urllib.request
from collections import defaultdict, deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

EN_FAZLA_GOVDE = 4096
EN_KISA_ANAHTAR = 32


@dataclass(frozen=True)
class Rota:
    """Bir n8n akışına iletim kuralları: hangi yanıt kodları ve alanlar dışarı çıkabilir."""
    gecerli: frozenset      # akışın kendi JSON yanıt kodları; başka her şey sabit 502
    alanlar: frozenset      # dışarı çıkabilecek alanlar (sadece metin değerler)
    basari: int             # başarı kodu ...
    basari_alani: str       # ... ve başarıda mutlaka olması gereken alan
    zaman_asimi: float      # n8n'in yanıt vermesi için en fazla süre (sn)


RANDEVU = Rota(frozenset({201, 400, 409, 500}), frozenset({"takip_kodu", "randevu_zamani", "hata", "mesaj"}),
               201, "takip_kodu", 10.0)
# Yapay zeka yanıtı birkaç saniye sürebilir (araç çağrıları dahil); bu yüzden süre daha uzun.
SOHBET = Rota(frozenset({200, 400, 429, 503}), frozenset({"yanit", "aciliyet", "hata", "mesaj"}),
              200, "yanit", 45.0)

STATIK = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/form.js": ("form.js", "text/javascript; charset=utf-8"),
    "/form.css": ("form.css", "text/css; charset=utf-8"),
    "/sohbet": ("sohbet.html", "text/html; charset=utf-8"),
    "/sohbet.js": ("sohbet.js", "text/javascript; charset=utf-8"),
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
    # Başka kaynaktan, açıkça izin vermemiş hiçbir şey yüklenemez (ZAP 90004). Sayfalar sadece
    # kendi dosyalarını kullandığı için hiçbir şey bozulmaz.
    "Cross-Origin-Embedder-Policy": "require-corp",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}

HATALAR = {
    "KAYNAK": (403, "Bu form sadece kendi sayfasından gönderilebilir."),
    "HIZ": (429, "Çok fazla deneme yaptınız, lütfen bir dakika sonra tekrar deneyin."),
    "BOYUT": (413, "Gönderilen veri çok büyük."),
    "TUR": (415, "Gönderim biçimi geçersiz."),
    # n8n bozuk JSON'a kendi 422'siyle cevap verir; vekil onu "sunucu hatası" sanmasın (ZAP 100000).
    "GECERSIZ_GOVDE": (400, "Gönderilen veri geçersiz."),
    "UZUNLUK": (411, "Gönderim biçimi geçersiz."),
    "SUNUCU": (502, "Şu an hizmet verilemiyor, lütfen daha sonra tekrar deneyin."),
    "MESGUL": (503, "Asistan şu an çok yoğun, lütfen biraz sonra tekrar deneyin."),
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


def ilet(hedef: str, anahtar: str, govde: bytes, zaman_asimi: float | None = None,
         rota: Rota = RANDEVU) -> tuple[int, dict]:
    """Gövdeyi n8n'e iletir. (durum, süzülmüş yanıt) döner; beklenmeyen her durumda SUNUCU hatası."""
    zaman_asimi = rota.zaman_asimi if zaman_asimi is None else zaman_asimi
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
    if durum not in rota.gecerli or len(ham) > EN_FAZLA_GOVDE:
        return _hata("SUNUCU")
    try:
        veri = json.loads(ham.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return _hata("SUNUCU")
    if not isinstance(veri, dict):
        return _hata("SUNUCU")
    # Sadece bilinen alanlar, sadece metin değerler.
    suzulmus = {k: v for k, v in veri.items() if k in rota.alanlar and isinstance(v, str)}
    if durum == rota.basari and rota.basari_alani not in suzulmus:
        return _hata("SUNUCU")
    if durum != rota.basari and not {"hata", "mesaj"} <= suzulmus.keys():
        return _hata("SUNUCU")
    return durum, suzulmus


def _json_nesnesi_mi(govde: bytes) -> bool:
    """Gövde UTF-8 bir JSON nesnesi mi? Değilse n8n'e hiç iletilmez (400, sunucu hatası değil).

    Ayrıca reddedilir (elle saldırı testi F08/F12):
    - `__proto__` anahtarı: n8n bunu "bilinmeyen alan" diye reddetmiyor, nesneyi kopyalarken
      prototipe çevirip sessizce düşürüyor. Bugün etkisi yok ama sözleşme "bilinmeyen alan reddedilir".
    - `NaN`, `Infinity`: Python kabul eder, n8n'in JSON.parse'ı etmez (yine 502'ye dönerdi; inceleme bulgusu).
    - Aynı anahtarın iki kez yazılması: ayrıştırıcılar farklı değeri seçebilir (doğrulayan bir değeri,
      kaydeden başka değeri görür). Python ve JS ikisi de sonuncuyu alıyor; yine de belirsizlik kabul edilmez.
    """
    def _anahtarlar(ciftler: list) -> dict:
        anahtarlar = [k for k, _ in ciftler]
        if "__proto__" in anahtarlar or len(set(anahtarlar)) != len(anahtarlar):
            raise ValueError("yasak ya da tekrarlanan anahtar")
        return dict(ciftler)

    def _sabit_yok(ad: str) -> None:
        raise ValueError(f"JSON standardında olmayan sabit: {ad}")

    try:
        return isinstance(json.loads(govde.decode("utf-8"), object_pairs_hook=_anahtarlar,
                                     parse_constant=_sabit_yok), dict)
    except (UnicodeDecodeError, ValueError, RecursionError):
        return False


def _hata(kod: str) -> tuple[int, dict]:
    durum, mesaj = HATALAR[kod]
    return durum, {"hata": kod if kod != "SUNUCU" else "SUNUCU_HATASI", "mesaj": mesaj}


def nazik_kapat(baglanti: socket.socket, sure: float = 0.5, en_fazla: int = 65536) -> None:
    """Gövdesi okunmadan reddedilen istekte bağlantıyı düzgün kapatır. Okunmamış veriyle kapatılan
    soket RST gönderir; istemci hata mesajı yerine "bağlantı koptu" görebilir. Kalan veri en fazla
    `sure` saniye ve `en_fazla` bayt okunup atılır (yavaş istemci burada bekletemez)."""
    bitis = time.monotonic() + sure
    try:
        baglanti.shutdown(socket.SHUT_WR)
        while en_fazla > 0 and (kalan := bitis - time.monotonic()) > 0:
            baglanti.settimeout(kalan)
            parca = baglanti.recv(min(en_fazla, 8192))
            if not parca:
                return
            en_fazla -= len(parca)
    except OSError:
        pass


def isleyici_olustur(anahtar: str, hedef: str, izinli_kokenler: set[str], statik_klasor: Path,
                     hiz: HizSiniri, log=None, en_fazla_baglanti: int = 16, istek_suresi: float = 20.0,
                     sohbet_hedef: str | None = None, sohbet_hiz: HizSiniri | None = None,
                     sohbet_eszamanli: int = 4):
    if not isinstance(anahtar, str) or len(anahtar) < EN_KISA_ANAHTAR:
        raise ValueError(f"anahtar en az {EN_KISA_ANAHTAR} karakter olmalı")
    if not izinli_kokenler:
        raise ValueError("en az bir izinli köken gerekli")
    yaz = log or (lambda satir: print(satir, file=sys.stderr, flush=True))
    # Dosyalar başlangıçta bir kez okunur: istek yolu dosya sistemine hiç dokunmaz (path traversal yok).
    dosyalar = {yol: ((statik_klasor / ad).read_bytes(), tur) for yol, (ad, tur) in STATIK.items()}
    # POST yolları: (n8n adresi, kurallar, hız sınırı, eşzamanlı istek sınırı). Sohbet sadece
    # adresi verilmişse açılır. Yapay zeka yanıtı 5-40 sn sürebilir: sınır olmasa yavaş yanıtlar
    # bütün bağlantı yerlerini (en_fazla_baglanti) tutar, randevu formu da cevap veremez olurdu.
    # Fazlası beklemeden 503 MESGUL alır (bağlantı sessizce kesilmez, kullanıcı ne olduğunu görür).
    yollar = {"/api/randevu": (hedef, RANDEVU, hiz, None)}
    if sohbet_hedef:
        yollar["/api/sohbet"] = (sohbet_hedef, SOHBET, sohbet_hiz or HizSiniri(6, 30),
                                 threading.BoundedSemaphore(sohbet_eszamanli))

    # Yavaş istemciye (slowloris) karşı iki sınır:
    #  - aynı anda en fazla `en_fazla_baglanti` bağlantı; fazlası yanıtsız hemen kapatılır, beklemede biriken bağlantı olmaz,
    #  - her bağlantıya toplam `istek_suresi` saniye; dolunca soket kapatılır. ("timeout" tek tek
    #    okumalar içindir: 9 saniyede bir bayt gönderen istemciyi tek başına durdurmaz.)
    yer = threading.BoundedSemaphore(en_fazla_baglanti)

    class Isleyici(BaseHTTPRequestHandler):
        server_version = "randevu-form"
        sys_version = ""
        timeout = 10  # tek bir okuma en fazla 10 sn bekler
        _govde_bekliyor = False  # POST gövdesi okunmadan yanıt verildi mi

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
                if self._govde_bekliyor:
                    nazik_kapat(self.connection)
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
            self._govde_bekliyor = True
            if self.path not in yollar:
                return self._json(404, {"hata": "BULUNAMADI", "mesaj": "Sayfa bulunamadı."})
            yol_hedef, rota, yol_hiz, kapasite = yollar[self.path]
            # CSRF: tarayıcı başka bir siteden gelen isteğe kendi Origin'ini koyar; değiştiremez.
            # Origin'siz istek (curl vb.) de reddedilir: bu uç nokta sadece form içindir.
            if self.headers.get("Origin") not in izinli_kokenler:
                yaz("RED sebep=KAYNAK")
                return self._json(*_hata("KAYNAK"))
            if not yol_hiz.izin(self.client_address[0]):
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
            self._govde_bekliyor = False
            if not _json_nesnesi_mi(govde):
                return self._json(*_hata("GECERSIZ_GOVDE"))
            # İstek tamamen alındı: toplam süre sınırı (yavaş istemci) burada biter. n8n'in yanıtını
            # beklemek kendi zaman aşımıyla sınırlı (yapay zeka yanıtı 20 sn'yi aşabilir).
            self._bekci.cancel()
            if kapasite is not None and not kapasite.acquire(blocking=False):
                yaz(f"RED sebep=MESGUL yol={self.path}")
                return self._json(*_hata("MESGUL"))
            try:
                durum, yanit = ilet(yol_hedef, anahtar, govde, rota=rota)
            finally:
                if kapasite is not None:
                    kapasite.release()
            yaz(f"ILETILDI yol={self.path} durum={durum} hata={yanit.get('hata', '-')}")
            return self._json(durum, yanit)

    return Isleyici


def main() -> None:
    anahtar = os.environ.get("RANDEVU_WEBHOOK_TOKEN", "")
    hedef = os.environ.get("N8N_WEBHOOK_URL", "http://n8n:5678/webhook/randevu")
    sohbet_hedef = os.environ.get("N8N_SOHBET_URL", "http://n8n:5678/webhook/sohbet")
    kokenler = {k.strip() for k in os.environ.get(
        "FORM_IZINLI_KOKENLER", "http://localhost:8081,http://127.0.0.1:8081").split(",") if k.strip()}
    try:
        isleyici = isleyici_olustur(anahtar, hedef, kokenler, Path(__file__).resolve().parent / "statik",
                                    HizSiniri(istemci_basina=10, toplam=60),
                                    sohbet_hedef=sohbet_hedef,
                                    # Her sohbet mesajı bir LLM çağrısı: sınır daha sıkı (maliyet).
                                    sohbet_hiz=HizSiniri(istemci_basina=6, toplam=30))
    except (ValueError, OSError) as e:
        sys.exit(f"form sunucusu başlatılamadı: {e}")
    sunucu = ThreadingHTTPServer(("0.0.0.0", 8080), isleyici)  # noqa: S104 (port sadece 127.0.0.1'e yayınlanır)
    sunucu.daemon_threads = True
    print("form sunucusu 8080'de dinliyor", file=sys.stderr, flush=True)
    sunucu.serve_forever()


if __name__ == "__main__":
    main()

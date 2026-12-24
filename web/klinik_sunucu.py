"""Klinik ekranı sunucusu: personel girişi + randevu takvimi. Veriye n8n (Akış 5) üzerinden erişir.

Müşteri formundan ayrı süreç, port (8082) ve ağ: bu ekran bütün müşterilerin adını ve telefonunu
gösterir. Webhook anahtarı ve oturumlar burada kalır, tarayıcıya sadece oturum çerezi gider.

Uç noktalar:
  GET  /            ekran (klinik.html), /klinik.js, /klinik.css
  POST /api/giris   {kullanici, sifre} -> oturum çerezi
  POST /api/cikis   oturumu siler
  POST /api/islem   {islem: liste|iptal|katilim|ekle, ...} (oturum şart)
  GET  /saglik      Docker healthcheck

Korumalar:
  - Şifre saklanmaz: scrypt özeti (.env, KLINIK_PERSONEL). Bilinmeyen kullanıcıda da aynı hesap
    yapılır; yanıt süresi ve mesajı kullanıcının var olup olmadığını söylemez.
  - Yanlış deneme sınırı: kullanıcı adı başına 5, toplam 20 (5 dakikada). Dolunca doğru şifre de beklemeli.
  - Oturum: rastgele 256 bit; sunucuda sadece özeti durur. 30 dakika işlem yapılmazsa ya da 10 saatte biter.
    Ekranın kendi kendine yenilenmesi "işlem" sayılmaz.
  - Çerez HttpOnly + SameSite=Strict. Secure YOK: demo http://localhost'ta; HTTPS'e geçince eklenmeli.
  - CSRF: her POST'ta Origin kontrolü ve application/json. (localhost'un bütün portları tarayıcı için
    "aynı site"dir; SameSite tek başına 8081'deki sayfayı durdurmaz, Origin durdurur.)
  - Adres http://klinik.localhost:8082. Çerezler porta göre ayrılmaz: ekran localhost'ta olsaydı oturum
    çerezi müşteri formunun sunucusuna (localhost:8081) da giderdi. Başka adla gelen sayfa isteği
    buraya yönlendirilir, POST reddedilir (DNS rebinding de böyle durur).
  - Kullanıcı adı n8n'e oturumdan yazılır; tarayıcının gönderdiği kullanıcı adı kullanılmaz.
Sadece standart kütüphane.
"""

from __future__ import annotations

import hashlib
import hmac
import http.client
import json
import os
import re
import secrets
import sys
import threading
import time
import urllib.error
import urllib.request
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # python -I betik klasörünü eklemez
from form_sunucu import (  # noqa: E402
    _ACICI, EN_FAZLA_GOVDE, EN_KISA_ANAHTAR, GUVENLIK_BASLIKLARI, HizSiniri, _json_nesnesi_mi, nazik_kapat)

CEREZ = "klinik_oturum"
KULLANICI = re.compile(r"[a-z][a-z0-9_]{1,31}")
EN_KISA_SIFRE, EN_UZUN_SIFRE = 12, 128
EN_FAZLA_YANIT = 256 * 1024
ISLEMLER = {"liste", "iptal", "katilim", "ekle"}

STATIK = {
    "/": ("klinik.html", "text/html; charset=utf-8"),
    "/klinik.js": ("klinik.js", "text/javascript; charset=utf-8"),
    "/klinik.css": ("klinik.css", "text/css; charset=utf-8"),
}

HATALAR = {
    "KAYNAK": (403, "Bu ekran sadece kendi sayfasından kullanılabilir."),
    "TUR": (415, "Gönderim biçimi geçersiz."),
    "BOYUT": (413, "Gönderilen veri çok büyük."),
    "UZUNLUK": (411, "Gönderim biçimi geçersiz."),
    "GECERSIZ_ISTEK": (400, "İstek geçersiz."),
    "GIRIS_HATALI": (401, "Kullanıcı adı veya şifre hatalı."),
    "OTURUM_YOK": (401, "Oturumunuz sona erdi, lütfen yeniden giriş yapın."),
    "COK_DENEME": (429, "Çok fazla hatalı deneme. 5 dakika sonra tekrar deneyin."),
    "HIZ": (429, "Çok fazla istek, lütfen biraz bekleyin."),
    "BULUNAMADI": (404, "Randevu bulunamadı. Zaten iptal edilmiş ya da saati geçmiş olabilir."),
    "ZAMANI_DEGIL": (409, "Bu randevu şu an işaretlenemez. \"Geldi\" en erken 1 saat önce, \"gelmedi\" saati gelince seçilir."),
    "SLOT_DOLU": (409, "Bu saat dolu, başka bir saat seçin."),
    "COK_RANDEVU": (409, "Bu telefonun zaten 3 aktif randevusu var."),
    "GECERSIZ_BILGI": (400, "Ad, telefon veya hayvan bilgisi geçersiz."),
    "GECERSIZ_ZAMAN": (400, "Tarih veya saat uygun değil: Pazartesi-Cumartesi 09:00-17:30, geçmiş olmayan, en fazla 60 gün ileri."),
    "ONAY_YOK": (400, "Müşterinin onayı alınmadan randevu eklenemez."),
    "SUNUCU": (502, "Randevulara şu an ulaşılamıyor, lütfen tekrar deneyin."),
}

_scrypt_kilidi = threading.Lock()  # her hesap ~16 MB: aynı anda bir tane, bellek dolmasın


def sifre_ozeti(sifre: str, tuz: bytes) -> bytes:
    with _scrypt_kilidi:
        return hashlib.scrypt(sifre.encode("utf-8"), salt=tuz, n=2**14, r=8, p=1, dklen=32)


def personel_oku(metin: str) -> dict[str, tuple[bytes, bytes]]:
    """'ad:tuz:ozet,ad2:...' -> {ad: (tuz, ozet)}. Biçim bozuksa ValueError (sunucu başlamaz)."""
    sonuc = {}
    for parca in filter(None, (p.strip() for p in metin.split(","))):
        ad, tuz, ozet = parca.split(":")
        if not KULLANICI.fullmatch(ad) or ad in sonuc or len(tuz) != 32 or len(ozet) != 64:
            raise ValueError("KLINIK_PERSONEL biçimi geçersiz")
        sonuc[ad] = (bytes.fromhex(tuz), bytes.fromhex(ozet))
    return sonuc


class Denemeler:
    """Yanlış şifre sayacı: pencere içinde kullanıcı adı başına ve toplam en fazla N."""

    def __init__(self, kisi: int = 5, toplam: int = 20, pencere_sn: float = 300.0, saat=time.monotonic):
        self.kisi, self.toplam, self.pencere, self.saat = kisi, toplam, pencere_sn, saat
        self._kilit = threading.Lock()
        self._kayit: list[tuple[float, str]] = []

    def basla(self, ad: str) -> bool:
        """Denemeyi baştan yanlış sayar (paralel istekler sınırı birlikte geçemesin). Sınır doluysa False."""
        simdi = self.saat()
        with self._kilit:
            self._kayit = [k for k in self._kayit if k[0] > simdi - self.pencere]
            if len(self._kayit) >= self.toplam or sum(k[1] == ad for k in self._kayit) >= self.kisi:
                return False
            self._kayit.append((simdi, ad))
            return True

    def basarili(self, ad: str) -> None:
        with self._kilit:
            self._kayit = [k for k in self._kayit if k[1] != ad]


class Oturumlar:
    def __init__(self, bosta_sn: float = 1800.0, en_fazla_sn: float = 36000.0, en_fazla: int = 50, saat=time.monotonic):
        self.bosta, self.omur, self.en_fazla, self.saat = bosta_sn, en_fazla_sn, en_fazla, saat
        self._kilit = threading.Lock()
        self._o: dict[str, list] = {}  # özet -> [kullanıcı, başlangıç, son işlem]

    @staticmethod
    def _ozet(jeton: str) -> str:
        return hashlib.sha256(jeton.encode("utf-8", "replace")).hexdigest()

    def ac(self, kullanici: str) -> str:
        jeton, simdi = secrets.token_urlsafe(32), self.saat()
        with self._kilit:
            self._o = {k: v for k, v in self._o.items() if self._gecerli(v, simdi)}
            while len(self._o) >= self.en_fazla:
                del self._o[min(self._o, key=lambda k: self._o[k][2])]
            self._o[self._ozet(jeton)] = [kullanici, simdi, simdi]
        return jeton

    def _gecerli(self, o: list, simdi: float) -> bool:
        return simdi - o[1] < self.omur and simdi - o[2] < self.bosta

    def kim(self, jeton: str, islem: bool = True) -> str | None:
        """Oturumun kullanıcısı. islem=False: otomatik yenileme, boşta süresini uzatmaz."""
        simdi = self.saat()
        with self._kilit:
            o = self._o.get(self._ozet(jeton))
            if o is None:
                return None
            if not self._gecerli(o, simdi):
                del self._o[self._ozet(jeton)]
                return None
            if islem:
                o[2] = simdi
            return o[0]

    def kapat(self, jeton: str) -> None:
        with self._kilit:
            self._o.pop(self._ozet(jeton), None)


def n8n_iste(hedef: str, anahtar: str, kullanici: str, istek: dict, zaman_asimi: float = 10.0) -> dict:
    """Akış 5'i çağırır. Beklenmeyen her durumda {"hata": "SUNUCU"}; n8n'in kendi hata metni dışarı çıkmaz."""
    try:
        govde = json.dumps({"kullanici": kullanici, "istek": istek}, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except ValueError:  # 1e400 (sonsuz) ya da yarım vekil karakter (\\ud800): JSON/UTF-8 olarak yazılamaz
        return {"hata": "GECERSIZ_ISTEK"}
    r = urllib.request.Request(hedef, data=govde, method="POST",
                               headers={"Content-Type": "application/json", "X-Api-Key": anahtar})
    try:
        with _ACICI.open(r, timeout=zaman_asimi) as y:
            ham = y.read(EN_FAZLA_YANIT + 1)
            veri = json.loads(ham.decode("utf-8")) if y.status == 200 and len(ham) <= EN_FAZLA_YANIT else None
    except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError):
        veri = None
    if not isinstance(veri, dict) or not ({"hata", "tamam", "randevular"} & veri.keys()):
        return {"hata": "SUNUCU"}
    return veri


def isleyici_olustur(anahtar: str, hedef: str, koken: str, statik_klasor: Path,
                     personel: dict[str, tuple[bytes, bytes]], log=None,
                     oturumlar: Oturumlar | None = None, denemeler: Denemeler | None = None,
                     hiz: HizSiniri | None = None, en_fazla_baglanti: int = 16):
    if personel and len(anahtar) < EN_KISA_ANAHTAR:
        raise ValueError(f"KLINIK_EKRAN_TOKEN en az {EN_KISA_ANAHTAR} karakter olmalı")
    if not re.fullmatch(r"https?://[a-z0-9.-]+(:[0-9]+)?", koken):
        raise ValueError("KLINIK_KOKEN geçersiz")
    adres = koken.split("://")[1]
    yaz = log or (lambda satir: print(satir, file=sys.stderr, flush=True))
    dosyalar = {yol: ((statik_klasor / ad).read_bytes(), tur) for yol, (ad, tur) in STATIK.items()}
    oturumlar = oturumlar or Oturumlar()
    denemeler = denemeler or Denemeler()
    hiz = hiz or HizSiniri(istemci_basina=120, toplam=240)
    yer = threading.BoundedSemaphore(en_fazla_baglanti)
    sahte_tuz = secrets.token_bytes(16)  # bilinmeyen kullanıcıda da aynı süre harcansın

    class Isleyici(BaseHTTPRequestHandler):
        server_version = "klinik-ekrani"
        sys_version = ""
        timeout = 10
        _govde_bekliyor = False

        def setup(self):
            self._yer_alindi = yer.acquire(blocking=False)
            self._bekci = threading.Timer(20.0, self._sureyi_bitir)
            self._bekci.daemon = True
            self._bekci.start()
            super().setup()

        def _sureyi_bitir(self):
            try:
                self.connection.shutdown(2)
            except OSError:
                pass

        def handle(self):
            if self._yer_alindi:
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
            return self.server_version

        def log_message(self, format, *args):  # noqa: A002
            pass

        def end_headers(self):
            for ad, deger in GUVENLIK_BASLIKLARI.items():
                self.send_header(ad, deger)
            super().end_headers()

        def _gonder(self, durum: int, govde: bytes, tur: str, cerez: str | None = None) -> None:
            self.send_response(durum)
            self.send_header("Content-Type", tur)
            self.send_header("Content-Length", str(len(govde)))
            self.send_header("Cache-Control", "no-store")  # müşteri bilgisi diskte kalmasın
            if cerez is not None:
                self.send_header("Set-Cookie", cerez)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(govde)

        def _json(self, durum: int, veri: dict, cerez: str | None = None) -> None:
            self._gonder(durum, json.dumps(veri, ensure_ascii=False).encode("utf-8"),
                         "application/json; charset=utf-8", cerez)

        def _hata(self, kod: str) -> None:
            durum, mesaj = HATALAR.get(kod, HATALAR["SUNUCU"])
            self._json(durum, {"hata": kod if kod in HATALAR else "SUNUCU", "mesaj": mesaj})

        def _jeton(self) -> str:
            try:
                c = SimpleCookie(self.headers.get("Cookie", "")).get(CEREZ)
            except CookieError:
                return ""
            return c.value if c else ""

        def do_GET(self):  # noqa: N802
            if self.path == "/saglik":
                return self._json(200, {"durum": "ok"})
            if self.headers.get("Host") != adres:
                self.send_response(302)
                self.send_header("Location", koken + "/")
                self.send_header("Content-Length", "0")
                return self.end_headers()
            if self.path in dosyalar:
                return self._gonder(200, *dosyalar[self.path])
            return self._json(404, {"hata": "SAYFA_YOK", "mesaj": "Sayfa bulunamadı."})

        do_HEAD = do_GET  # noqa: N815

        def do_POST(self):  # noqa: N802
            self._govde_bekliyor = True
            yol = {"/api/giris": self._giris, "/api/cikis": self._cikis, "/api/islem": self._islem}.get(self.path)
            if yol is None:
                return self._json(404, {"hata": "SAYFA_YOK", "mesaj": "Sayfa bulunamadı."})
            if self.headers.get("Origin") != koken or self.headers.get("Host") != adres:
                yaz("RED sebep=KAYNAK")
                return self._hata("KAYNAK")
            if not hiz.izin(self.client_address[0]):
                yaz("RED sebep=HIZ")
                return self._hata("HIZ")
            if self.headers.get_content_type() != "application/json":
                return self._hata("TUR")
            uzunluk = self.headers.get("Content-Length", "")
            if not re.fullmatch(r"[0-9]{1,9}", uzunluk):
                return self._hata("UZUNLUK")
            if int(uzunluk) > EN_FAZLA_GOVDE:
                return self._hata("BOYUT")
            govde = self.rfile.read(int(uzunluk))
            self._govde_bekliyor = False
            if not _json_nesnesi_mi(govde):
                return self._hata("GECERSIZ_ISTEK")
            self._bekci.cancel()
            return yol(json.loads(govde))

        def _giris(self, veri: dict) -> None:
            ad, sifre = veri.get("kullanici"), veri.get("sifre")
            if (not isinstance(ad, str) or not isinstance(sifre, str)
                    or not KULLANICI.fullmatch(ad) or not 1 <= len(sifre) <= EN_UZUN_SIFRE):
                return self._hata("GIRIS_HATALI")
            if not denemeler.basla(ad):
                yaz("GIRIS_RED sebep=COK_DENEME")
                return self._hata("COK_DENEME")
            tuz, beklenen = personel.get(ad, (sahte_tuz, b""))
            try:
                dogru = hmac.compare_digest(sifre_ozeti(sifre, tuz), beklenen)
            except UnicodeEncodeError:  # JSON'daki yarım vekil karakter (\\ud800)
                dogru = False
            if not dogru:
                yaz("GIRIS_RED sebep=HATALI")  # kullanıcı adı yazılmaz: yanlışlıkla şifre yazılmış olabilir
                return self._hata("GIRIS_HATALI")
            # Kaydedilemeyen giriş açılmaz: kimin girdiği her zaman bilinmeli.
            if n8n_iste(hedef, anahtar, ad, {"islem": "giris"}).get("tamam") is not True:
                return self._hata("SUNUCU")
            denemeler.basarili(ad)
            oturumlar.kapat(self._jeton())
            yaz(f"GIRIS kullanici={ad}")
            self._json(200, {"kullanici": ad},
                       f"{CEREZ}={oturumlar.ac(ad)}; Path=/; HttpOnly; SameSite=Strict")

        def _cikis(self, veri: dict) -> None:
            oturumlar.kapat(self._jeton())
            self._json(200, {"tamam": True}, f"{CEREZ}=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0")

        def _islem(self, veri: dict) -> None:
            otomatik = veri.pop("otomatik", False) is True and veri.get("islem") == "liste"
            kullanici = oturumlar.kim(self._jeton(), islem=not otomatik)
            if kullanici is None:
                return self._hata("OTURUM_YOK")
            if not isinstance(veri.get("islem"), str) or veri["islem"] not in ISLEMLER:
                return self._hata("GECERSIZ_ISTEK")
            yanit = n8n_iste(hedef, anahtar, kullanici, veri)
            if "hata" in yanit:
                return self._hata(str(yanit["hata"]))
            if veri["islem"] == "liste":
                yanit["kullanici"] = kullanici
            else:
                yaz(f"ISLEM kullanici={kullanici} islem={veri['islem']}")
            self._json(200, yanit)

    return Isleyici


def main() -> None:
    if sys.argv[1:] == ["--ozet"]:  # scripts\klinik-personel.ps1: stdin'deki şifrenin özetini yazar
        sifre = sys.stdin.buffer.read().decode("utf-8").rstrip("\r\n")
        if not EN_KISA_SIFRE <= len(sifre) <= EN_UZUN_SIFRE:
            sys.exit(f"sifre {EN_KISA_SIFRE}-{EN_UZUN_SIFRE} karakter olmali")
        tuz = secrets.token_bytes(16)
        print(f"{tuz.hex()}:{sifre_ozeti(sifre, tuz).hex()}")
        return
    try:
        personel = personel_oku(os.environ.get("KLINIK_PERSONEL", ""))
        isleyici = isleyici_olustur(os.environ.get("KLINIK_EKRAN_TOKEN", ""),
                                    os.environ.get("N8N_KLINIK_URL", "http://n8n:5678/webhook/klinik"),
                                    os.environ.get("KLINIK_KOKEN", "http://klinik.localhost:8082"), Path(__file__).resolve().parent / "klinik_statik", personel)
    except (ValueError, OSError) as e:
        sys.exit(f"klinik ekranı başlatılamadı: {type(e).__name__}")
    sunucu = ThreadingHTTPServer(("0.0.0.0", 8080), isleyici)  # noqa: S104 (port sadece 127.0.0.1'e yayınlanır)
    sunucu.daemon_threads = True
    print(f"klinik ekranı 8080'de dinliyor, personel sayısı: {len(personel)}", file=sys.stderr, flush=True)
    sunucu.serve_forever()


if __name__ == "__main__":
    main()

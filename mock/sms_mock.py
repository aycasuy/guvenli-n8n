"""Sahte SMS / e-posta sağlayıcısı (Akış 2'nin test ortamı).

Gerçek bir SMS sağlayıcısının (Netgsm, Twilio vb.) yerine geçer: mesajı "gönderir"
ama sadece belleğe yazar. Gerçek API'lerdeki gibi anahtar ister, girdiyi doğrular
ve hata durumlarını taklit eder.

Uç noktalar (hepsi X-Api-Key ister, /saglik hariç):
  POST /sms     {"to": "+905XXXXXXXXX", "text": "...", "ref": "123"}   -> 202 {"id": "..."}
  POST /eposta  {"to": "ad@alan.test",  "text": "...", "ref": "123"}   -> 202 {"id": "..."}
  ref: isteğe bağlı, gönderenin kendi kayıt numarası (sadece rakam, metin olarak).
       Aynı kanal + ref tekrar gelirse mesaj İKİNCİ KEZ gönderilmez, ilk id döner
       (gerçek sağlayıcılardaki "idempotency key"; son 500 mesaj için geçerli).
  GET  /gelen   -> 200 [{"kanal", "to" (maskeli), "text", "ref"}]   (testler için)
  DELETE /gelen -> 204 (kutuyu boşalt)
  GET  /saglik  -> 200 (Docker healthcheck)

Kesinti taklidi (Akış 2'nin e-posta yedeğini test etmek için):
  - Telefonu 0000 ile biten SMS          -> 503
  - E-postanın kullanıcı adı "kesinti"   -> 503

Güvenlik:
  - Anahtar sabit zamanlı karşılaştırılır (hmac.compare_digest).
  - Gövde en fazla 4 KB; Content-Length zorunlu; sadece JSON nesnesi, bilinmeyen alan yok.
  - Loglarda alıcı maskelenir, mesaj metni hiç loglanmaz.
  - Kutu en fazla 500 mesaj tutar (bellek tükenmesin).

Sadece standart kütüphane: konteynerde pip install gerekmez.
"""

from __future__ import annotations

import hmac
import json
import os
import re
import socket
import sys
import time
import threading
import uuid
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

EN_FAZLA_GOVDE = 4096
EN_FAZLA_METIN = 300
KUTU_BOYUTU = 500
EN_KISA_ANAHTAR = 32

TELEFON_RE = re.compile(r"\+905[0-9]{9}")
EPOSTA_RE = re.compile(r"[^@\s]{1,64}@[^@\s]+\.[^@\s]+")
# C0/C1 kontrol karakterleri, satır/paragraf ayırıcı, yön değiştirme karakterleri.
YASAK_RE = re.compile("[\x00-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069]")
ALANLAR = {"to", "text", "ref"}
REF_RE = re.compile(r"[0-9]{1,19}")


def maskele(kanal: str, alici: str) -> str:
    """+905321234567 -> +90532***4567 ; ayse@ornek.test -> a***@ornek.test"""
    if kanal == "sms":
        return alici[:6] + "***" + alici[-4:]
    ad, _, alan = alici.partition("@")
    return ad[:1] + "***@" + alan


def kesinti_mi(kanal: str, alici: str) -> bool:
    if kanal == "sms":
        return alici.endswith("0000")
    return alici.partition("@")[0].lower() == "kesinti"


class Kutu:
    """İş parçacığı güvenli, sınırlı mesaj kutusu."""

    def __init__(self) -> None:
        self._kilit = threading.Lock()
        self._mesajlar: deque[dict] = deque(maxlen=KUTU_BOYUTU)

    def ekle(self, kayit: dict) -> str:
        """Kaydı ekler ve id'sini döner. Aynı kanal + ref zaten varsa eklemez, eskisinin id'sini döner."""
        with self._kilit:
            if kayit.get("ref") is not None:
                for eski in self._mesajlar:
                    if eski.get("ref") == kayit["ref"] and eski.get("kanal") == kayit.get("kanal"):
                        return eski["id"]
            self._mesajlar.append(kayit)
            return kayit["id"]

    def liste(self) -> list[dict]:
        with self._kilit:
            return list(self._mesajlar)

    def bosalt(self) -> None:
        with self._kilit:
            self._mesajlar.clear()


def dogrula(kanal: str, veri: object) -> str | None:
    """Hata kodu döner; geçerliyse None."""
    if not isinstance(veri, dict):
        return "GECERSIZ_GOVDE"
    if set(veri) - ALANLAR:
        return "BILINMEYEN_ALAN"
    alici, metin, ref = veri.get("to"), veri.get("text"), veri.get("ref")
    if not isinstance(alici, str) or not isinstance(metin, str):
        return "EKSIK_ALAN"
    if ref is not None and not (isinstance(ref, str) and REF_RE.fullmatch(ref)):
        return "GECERSIZ_REF"
    desen = TELEFON_RE if kanal == "sms" else EPOSTA_RE
    if len(alici) > 254 or not desen.fullmatch(alici):
        return "GECERSIZ_ALICI"
    if not metin.strip() or len(metin) > EN_FAZLA_METIN:
        return "GECERSIZ_METIN"
    if YASAK_RE.search(metin):
        return "GECERSIZ_KARAKTER"
    return None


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


def isleyici_olustur(anahtar: str, kutu: Kutu, log=None):
    """Anahtar ve kutu ile yapılandırılmış istek işleyici sınıfı döner (testler kendi
    anahtarıyla çalıştırabilsin diye)."""
    if not isinstance(anahtar, str) or len(anahtar) < EN_KISA_ANAHTAR:
        raise ValueError(f"anahtar en az {EN_KISA_ANAHTAR} karakter olmalı")
    anahtar_b = anahtar.encode()
    yaz = log or (lambda satir: print(satir, file=sys.stderr, flush=True))

    class Isleyici(BaseHTTPRequestHandler):
        server_version = "sms-mock"
        sys_version = ""
        # Yavaş istemci (slowloris) bağlantıyı sonsuza kadar tutmasın.
        timeout = 10

        def log_message(self, format, *args):  # noqa: A002 (stdlib imzası)
            # Varsayılan log istek satırını yazar; bizim satırlar zaten maskeli.
            pass

        def _yanit(self, kod: int, govde: object | None = None) -> None:
            veri = b"" if govde is None else json.dumps(govde).encode()
            self.send_response(kod)
            if govde is not None:
                self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(veri)))
            self.end_headers()
            if veri:
                self.wfile.write(veri)

        def _yetkili(self) -> bool:
            gelen = self.headers.get("X-Api-Key", "").encode()
            return hmac.compare_digest(gelen, anahtar_b)

        def do_GET(self):  # noqa: N802
            if self.path == "/saglik":
                return self._yanit(200, {"durum": "ok"})
            if not self._yetkili():
                return self._yanit(401, {"hata": "YETKISIZ"})
            if self.path == "/gelen":
                return self._yanit(200, kutu.liste())
            return self._yanit(404, {"hata": "BULUNAMADI"})

        def do_DELETE(self):  # noqa: N802
            if not self._yetkili():
                return self._yanit(401, {"hata": "YETKISIZ"})
            if self.path == "/gelen":
                kutu.bosalt()
                return self._yanit(204)
            return self._yanit(404, {"hata": "BULUNAMADI"})

        def finish(self):
            super().finish()
            if self._govde_bekliyor:
                nazik_kapat(self.connection)

        _govde_bekliyor = False

        def do_POST(self):  # noqa: N802
            self._govde_bekliyor = True
            kanal = {"/sms": "sms", "/eposta": "eposta"}.get(self.path)
            if kanal is None:
                return self._yanit(404, {"hata": "BULUNAMADI"})
            if not self._yetkili():
                yaz(f"RED kanal={kanal} sebep=YETKISIZ")
                return self._yanit(401, {"hata": "YETKISIZ"})
            try:
                uzunluk = int(self.headers.get("Content-Length", ""))
            except ValueError:
                return self._yanit(411, {"hata": "UZUNLUK_GEREKLI"})
            if uzunluk < 0 or uzunluk > EN_FAZLA_GOVDE:
                return self._yanit(413, {"hata": "GOVDE_COK_BUYUK"})
            if self.headers.get_content_type() != "application/json":
                return self._yanit(415, {"hata": "SADECE_JSON"})
            try:
                govde = self.rfile.read(uzunluk)
                self._govde_bekliyor = False
                veri = json.loads(govde.decode("utf-8"))
            except (UnicodeDecodeError, ValueError, RecursionError):
                return self._yanit(400, {"hata": "GECERSIZ_GOVDE"})
            hata = dogrula(kanal, veri)
            if hata:
                yaz(f"RED kanal={kanal} sebep={hata}")
                return self._yanit(400, {"hata": hata})
            maskeli = maskele(kanal, veri["to"])
            if kesinti_mi(kanal, veri["to"]):
                yaz(f"KESINTI kanal={kanal} alici={maskeli} ref={veri.get('ref')}")
                return self._yanit(503, {"hata": "SAGLAYICI_KESINTISI"})
            yeni = str(uuid.uuid4())
            kimlik = kutu.ekle({"id": yeni, "kanal": kanal, "to": maskeli,
                                "text": veri["text"], "ref": veri.get("ref")})
            if kimlik != yeni:
                yaz(f"TEKRAR kanal={kanal} alici={maskeli} ref={veri.get('ref')} (ikinci kez gonderilmedi)")
            else:
                yaz(f"GONDERILDI kanal={kanal} alici={maskeli} ref={veri.get('ref')} uzunluk={len(veri['text'])}")
            return self._yanit(202, {"id": kimlik})

    return Isleyici


def main() -> None:
    anahtar = os.environ.get("SMS_MOCK_TOKEN", "")
    try:
        isleyici = isleyici_olustur(anahtar, Kutu())
    except ValueError as e:
        sys.exit(f"SMS_MOCK_TOKEN hatalı: {e}")
    sunucu = ThreadingHTTPServer(("0.0.0.0", 8080), isleyici)  # noqa: S104 (sadece iç Docker ağı)
    sunucu.daemon_threads = True
    print("sms-mock 8080'de dinliyor", file=sys.stderr, flush=True)
    sunucu.serve_forever()


if __name__ == "__main__":
    main()

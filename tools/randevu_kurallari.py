"""Randevu webhook sözleşmesinin (docs/randevu-api.md) Python karşılığı.

Saf fonksiyonlar, dış bağımlılık yok. Sahte veri üreticisi ve testler bunu
"doğru cevap" (oracle) olarak kullanır: üretilen her hatalı vakanın gerçekten
beklenen hata koduyla reddedildiği burada kontrol edilir.

Temel ilke: buradan geçen (ve temizle() ile normalleştirilen) her veri,
veritabanındaki CHECK kısıtlarını da geçmelidir. Aksi halde kullanıcı 500 alır.
Bu, tools/tests/test_entegrasyon_db.py ile gerçek Postgres'e karşı test edilir.

Python 3.11+ gerekir (datetime.fromisoformat davranışı 3.10'da farklıdır).
"""

from __future__ import annotations

import json
import re
from datetime import datetime, time, timedelta, timezone

# Türkiye 2016'dan beri yaz saati uygulamıyor: sabit UTC+3.
# Veritabanı ise 'Europe/Istanbul' bölgesini kullanır. Türkiye yaz saatine dönerse
# ikisi ayrışır; o zaman zoneinfo + tzdata paketine geçilmeli.
# (zoneinfo Windows'ta ek "tzdata" paketi ister; sabit ofset bağımlılık gerektirmez.)
ISTANBUL = timezone(timedelta(hours=3), name="Europe/Istanbul")

ALANLAR = ("sahip_adi", "telefon", "eposta", "hayvan_adi", "hayvan_turu",
           "sebep", "randevu_zamani", "kvkk_onay")
ZORUNLU = ("sahip_adi", "telefon", "hayvan_adi", "hayvan_turu",
           "randevu_zamani", "kvkk_onay")
HAYVAN_TURLERI = ("kedi", "kopek", "kus", "tavsan", "diger")

MESAI_BASLANGIC = time(9, 0)
SON_SLOT = time(17, 30)
EN_FAZLA_GUN_ILERI = 60
EN_FAZLA_GOVDE_BAYT = 4096

# [0-9] sadece ASCII rakam (Arapça-Hint, tam genişlik rakamlar eşleşmez).
TELEFON_RE = re.compile(r"\+905[0-9]{9}")
EPOSTA_RE = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")

# Sadece tek bir ISO 8601 yazımı kabul edilir. fromisoformat çok daha fazlasını
# kabul ediyor (hafta tarihi "2026-W50-2", virgüllü kesir "10:00:00,0" ...);
# Postgres bunları reddettiği için kullanıcı 500 alırdı.
ZAMAN_RE = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]{1,6})?(Z|[+-][0-9]{2}:[0-9]{2})"
)

# Reddedilen karakterler:
#  - C0/C1 kontrol karakterleri, DEL     (log enjeksiyonu, NUL Postgres'te hata)
#  - U+2028/U+2029 satır/paragraf ayırıcı (görünmez satır sonu)
#  - Yön değiştirme (bidi) karakterleri   (metni ters gösterip kandırma, "Trojan Source")
#  - Tek başına kalmış UTF-16 vekil (surrogate) kodları (geçersiz Unicode; DB'ye yazılamaz)
YASAK_KARAKTER_RE = re.compile(
    "[\x00-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069\ud800-\udfff]"
)
# Kırpılırken boşluk sayılan görünmez karakterler (sadece bunlardan oluşan ad "boş"tur).
GORUNMEZ = "\u200b\u200c\u200d\u2060\ufeff"

# str.strip()'in boşluk saydığı tüm karakterler + görünmez karakterler.
_KIRPILAN = "".join(chr(c) for c in range(0x3001) if chr(c).isspace()) + GORUNMEZ

# alan: (en az, en çok) — kırpılmış uzunluk
UZUNLUK = {
    "sahip_adi": (2, 60),
    "eposta": (0, 254),
    "hayvan_adi": (1, 40),
    "sebep": (0, 200),
}


class Hata(Exception):
    """Sözleşme ihlali. kod: docs/randevu-api.md'deki hata kodu."""

    def __init__(self, kod: str, alan: str | None = None):
        super().__init__(kod if alan is None else f"{kod}: {alan}")
        self.kod = kod
        self.alan = alan


def kirp(metin: str) -> str:
    """Baştaki/sondaki boşlukları VE görünmez karakterleri tek kümede kırpar.

    Tek küme: "\u200b \u200b" gibi sırayla dizilmiş karışık değer de tamamen boşalır
    (sözleşme: sadece görünmez karakterden oluşan alan boştur).
    """
    return metin.strip(_KIRPILAN)


def _bos_mu(deger: object) -> bool:
    return deger is None or (isinstance(deger, str) and not kirp(deger))


def govde_boyutu_uygun(ham: bytes) -> bool:
    return len(ham) <= EN_FAZLA_GOVDE_BAYT


def zamani_coz(deger: str) -> datetime:
    """Sözleşmedeki tek ISO 8601 biçimini datetime'a çevirir. Saat dilimi zorunlu."""
    if not ZAMAN_RE.fullmatch(deger):
        raise Hata("GECERSIZ_ZAMAN", "randevu_zamani")
    try:
        dt = datetime.fromisoformat(deger)  # Python 3.11+: "Z" kabul edilir
    except ValueError as e:  # ör. 2026-02-30, 25:00
        raise Hata("GECERSIZ_ZAMAN", "randevu_zamani") from e
    return dt


def _metin_kontrol(veri: dict, alan: str) -> None:
    deger = veri.get(alan)
    if deger is None:
        return
    # bool, int'in alt sınıfı; metin alanında hiçbir sayı/bool kabul edilmez.
    if not isinstance(deger, str):
        raise Hata("GECERSIZ_TIP", alan)
    if YASAK_KARAKTER_RE.search(deger):
        raise Hata("GECERSIZ_KARAKTER", alan)
    if alan in UZUNLUK:
        en_az, en_cok = UZUNLUK[alan]
        uzunluk = len(kirp(deger))
        if uzunluk > en_cok:
            raise Hata("ALAN_COK_UZUN", alan)
        if uzunluk < en_az:
            raise Hata("ALAN_COK_KISA", alan)


def dogrula(veri: object, simdi: datetime) -> None:
    """Sözleşmeye uymayan ilk durumda Hata fırlatır; uygunsa None döner.

    Kontrol sırası docs/randevu-api.md'de tanımlıdır:
    gövde → bilinmeyen alan → eksik/boş zorunlu alan → alanlar sözleşme sırasıyla.
    SLOT_DOLU burada kontrol edilmez (veritabanının işi).
    """
    if simdi.tzinfo is None:
        raise ValueError("simdi saat dilimli olmalı")
    if not isinstance(veri, dict):
        raise Hata("GECERSIZ_GOVDE")

    for alan in veri:
        if alan not in ALANLAR:
            raise Hata("BILINMEYEN_ALAN", str(alan))
    for alan in ZORUNLU:
        if _bos_mu(veri.get(alan)):
            raise Hata("EKSIK_ALAN", alan)

    _metin_kontrol(veri, "sahip_adi")

    _metin_kontrol(veri, "telefon")
    if not TELEFON_RE.fullmatch(veri["telefon"]):
        raise Hata("GECERSIZ_TELEFON", "telefon")

    _metin_kontrol(veri, "eposta")
    eposta = veri.get("eposta")
    if not _bos_mu(eposta) and not EPOSTA_RE.fullmatch(kirp(eposta)):
        raise Hata("GECERSIZ_EPOSTA", "eposta")

    _metin_kontrol(veri, "hayvan_adi")

    _metin_kontrol(veri, "hayvan_turu")
    if veri["hayvan_turu"] not in HAYVAN_TURLERI:
        raise Hata("GECERSIZ_TUR", "hayvan_turu")

    _metin_kontrol(veri, "sebep")

    _metin_kontrol(veri, "randevu_zamani")
    zaman = zamani_coz(veri["randevu_zamani"])
    if zaman <= simdi:
        raise Hata("GECMIS_TARIH", "randevu_zamani")
    if zaman > simdi + timedelta(days=EN_FAZLA_GUN_ILERI):
        raise Hata("COK_ILERI_TARIH", "randevu_zamani")
    yerel = zaman.astimezone(ISTANBUL)
    if yerel.isoweekday() == 7 or not (MESAI_BASLANGIC <= yerel.time() <= SON_SLOT):
        raise Hata("MESAI_DISI", "randevu_zamani")
    if yerel.minute not in (0, 30) or yerel.second or yerel.microsecond:
        raise Hata("SLOT_DISI", "randevu_zamani")

    kvkk = veri["kvkk_onay"]
    if not isinstance(kvkk, bool):
        raise Hata("GECERSIZ_TIP", "kvkk_onay")
    if kvkk is not True:
        raise Hata("KVKK_ONAY_YOK", "kvkk_onay")


def temizle(veri: dict) -> dict:
    """Doğrulanmış veriyi veritabanına yazılacak hale getirir.

    - Metinler kırpılır (boşluk + görünmez karakterler). DB'deki uzunluk
      kısıtları kırpılmış değere göre.
    - Boş isteğe bağlı metin ("") null olur: formlar boş alanı "" gönderir,
      DB'deki e-posta CHECK'i ise "" kabul etmez.
    - randevu_zamani İstanbul saatiyle tek biçimde yazılır (2026-12-08T10:00:00+03:00).
    Önce dogrula() çağrılmış olmalı.
    """
    temiz = {}
    for alan in ALANLAR:
        deger = veri.get(alan)
        if isinstance(deger, str):
            deger = kirp(deger)
            if not deger and alan not in ZORUNLU:
                deger = None
        temiz[alan] = deger
    temiz["randevu_zamani"] = (
        zamani_coz(temiz["randevu_zamani"]).astimezone(ISTANBUL).isoformat(timespec="seconds")
    )
    return temiz


def dogrula_ham(ham: bytes, simdi: datetime) -> dict:
    """Ham HTTP gövdesini (bayt) kontrol edip çözülmüş veriyi döner."""
    if not govde_boyutu_uygun(ham):
        raise Hata("GECERSIZ_GOVDE")
    try:
        veri = json.loads(ham.decode("utf-8"))
    # RecursionError: 4 KB içinde bile "[[[[..." ile çok derin iç içe JSON yazılabilir.
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as e:
        raise Hata("GECERSIZ_GOVDE") from e
    dogrula(veri, simdi)
    return veri

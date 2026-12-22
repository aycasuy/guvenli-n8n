"""Veteriner randevu demosu için sahte ama gerçekçi test verisi.

Komutlar:
  uret    Geçerli + kasıtlı hatalı randevu vakaları üretir (JSON dosyası).
  gonder  Vakaları webhook'a yollar, beklenen ve gelen yanıtı karşılaştırır.
  sql     Veritabanını doğrudan doldurmak için INSERT'ler üretir (iptaller dahil).

Örnekler (proje kökünde):
  python tools/fake_data.py uret --adet 50 --hatali 20 --cikti data/vakalar.json
  $env:RANDEVU_WEBHOOK_TOKEN = "..."   # token komut satırına YAZILMAZ
  python tools/fake_data.py gonder --girdi data/vakalar.json --url http://localhost:5678/webhook/randevu
  python tools/fake_data.py sql --adet 30 --iptal-orani 0.2 --cikti data/seed.sql

DİKKAT (gonder): Vakalar üretildikleri ana göre geçerlidir (ilk slot: ertesi gün 09:00).
Göndermeden hemen önce yeniden üretin. Aynı dosyayı ikinci kez göndermek de geçerli
vakaları SLOT_DOLU yapar (ilk gönderimde kaydedildiler). Temiz bir deneme için
farklı --tohum kullanın ya da test kayıtlarını iptal edin.

Tüm veriler uydurmadır. E-postalar .test alan adını (RFC 2606, gerçekte var olamaz) kullanır.
Telefonlar rastgeledir ve gerçek bir kişiye ait olabilir: bu yüzden hatırlatma akışı
gerçek SMS göndermez (mock/sandbox).

Çalışma zamanında dış bağımlılık yoktur (sadece standart kütüphane): tedarik zinciri
yüzeyi küçük kalır.
"""

from __future__ import annotations

import argparse
import copy
import http.client
import ipaddress
import re
import json
import os
import random
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path

if __package__ in (None, ""):  # "python tools/fake_data.py" ile çalıştırıldığında
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import randevu_kurallari as kural  # noqa: E402

ADLAR = ["Ayşe", "Mehmet", "Zeynep", "Mustafa", "Elif", "Ahmet", "Fatma", "Emre",
         "Selin", "Burak", "Merve", "Can", "Deniz", "Ece", "Oğuz", "Gül", "İrem",
         "Ömer", "Şule", "Çağla", "Ilgın", "Ozan", "Damla", "Kerem"]
SOYADLAR = ["Yılmaz", "Kaya", "Demir", "Şahin", "Çelik", "Yıldız", "Aydın",
            "Öztürk", "Arslan", "Doğan", "Koç", "Kurt", "Özdemir", "Işık", "Aksoy"]
HAYVAN_ADLARI = ["Pamuk", "Karabaş", "Boncuk", "Duman", "Tarçın", "Minnoş", "Paşa",
                 "Fıstık", "Zeytin", "Badem", "Limon", "Şeker", "Mırmır", "Çakıl"]
SEBEPLER = ["Yıllık aşı", "Kuduz aşısı", "Genel kontrol", "Tırnak kesimi",
            "İç-dış parazit uygulaması", "Kısırlaştırma sonrası kontrol",
            "İştahsızlık", "Diş taşı kontrolü", None]
# Türkiye cep operatör önekleri (5xx)
ONEKLER = ["530", "532", "533", "535", "536", "538", "541", "542", "544", "545",
           "505", "506", "507", "551", "552", "553", "554", "555", "559"]

TOKEN_ORTAM_DEGISKENI = "RANDEVU_WEBHOOK_TOKEN"
TOKEN_BASLIGI = "X-Api-Key"


@dataclass
class Vaka:
    tur: str             # "gecerli" | "hatali" | "cift"
    beklenen_durum: int  # beklenen HTTP durum kodu
    beklenen_hata: str | None
    aciklama: str
    veri: object         # gönderilecek JSON (bilerek dict olmayabilir)


# ---------------------------------------------------------------------------
# Üretim
# ---------------------------------------------------------------------------

def bos_slotlar(baslangic: date, gun_sayisi: int) -> list[datetime]:
    """baslangic gününden itibaren mesai içindeki tüm 30 dakikalık slotlar."""
    slotlar = []
    for i in range(gun_sayisi):
        gun = baslangic + timedelta(days=i)
        if gun.isoweekday() == 7:  # Pazar kapalı
            continue
        t = datetime.combine(gun, kural.MESAI_BASLANGIC, tzinfo=kural.ISTANBUL)
        son = datetime.combine(gun, kural.SON_SLOT, tzinfo=kural.ISTANBUL)
        while t <= son:
            slotlar.append(t)
            t += timedelta(minutes=30)
    return slotlar


def _telefon(rng: random.Random) -> str:
    return "+90" + rng.choice(ONEKLER) + "".join(rng.choice("0123456789") for _ in range(7))


def _eposta_yerel(ad: str) -> str:
    # Türkçe karakterleri ASCII'ye çevir. str.lower() "I" → "i" yapar (Türkçe "ı" değil);
    # bu yüzden önce özel harfleri elle çeviriyoruz.
    tablo = str.maketrans("çğıöşüÇĞIİÖŞÜ", "cgiosuCGIIOSU")
    return ad.translate(tablo).lower().replace(" ", ".")


def gecerli_veri(rng: random.Random, zaman: datetime) -> dict:
    ad = f"{rng.choice(ADLAR)} {rng.choice(SOYADLAR)}"
    return {
        "sahip_adi": ad,
        "telefon": _telefon(rng),
        "eposta": f"{_eposta_yerel(ad)}@ornek.test" if rng.random() < 0.7 else None,
        "hayvan_adi": rng.choice(HAYVAN_ADLARI),
        "hayvan_turu": rng.choices(kural.HAYVAN_TURLERI, weights=[40, 40, 8, 7, 5])[0],
        "sebep": rng.choice(SEBEPLER),
        "randevu_zamani": zaman.isoformat(),
        "kvkk_onay": True,
    }


def _hatali_mutasyonlar(simdi: datetime) -> list[tuple[str, str, object]]:
    """(beklenen_hata, açıklama, mutasyon) üçlüleri.

    mutasyon: dict → dict fonksiyonu, ya da dict olmayan gövde döndüren fonksiyon.
    Her mutasyon geçerli bir vakada SADECE bir kuralı bozar.
    """
    dun = simdi.astimezone(kural.ISTANBUL).date() - timedelta(days=1)
    yarin = (simdi + timedelta(days=1)).astimezone(kural.ISTANBUL).date()
    # Yarın Pazar ise Pazartesi'ye kaydır: mesai-dışı testleri "Pazar" yüzünden
    # yanlış sebeple başarısız olmasın.
    if yarin.isoweekday() == 7:
        yarin += timedelta(days=1)
    pazar = yarin + timedelta(days=(7 - yarin.isoweekday()) % 7 or 7)

    def zaman(gun: date, saat: int, dakika: int = 0, saniye: int = 0) -> str:
        return datetime.combine(gun, time(saat, dakika, saniye), tzinfo=kural.ISTANBUL).isoformat()

    def ayarla(alan, deger):
        def f(v):
            v[alan] = deger
            return v
        return f

    def sil(alan):
        def f(v):
            del v[alan]
            return v
        return f

    return [
        ("GECERSIZ_GOVDE", "gövde JSON nesnesi değil (liste)", lambda v: [v]),
        ("GECERSIZ_GOVDE", "gövde metin", lambda v: "randevu istiyorum"),
        ("BILINMEYEN_ALAN", "istemci durum alanını kendisi belirlemeye çalışıyor (mass assignment)",
         ayarla("durum", "iptal")),
        ("BILINMEYEN_ALAN", "istemci id göndermeye çalışıyor", ayarla("id", 1)),
        ("EKSIK_ALAN", "telefon yok", sil("telefon")),
        ("EKSIK_ALAN", "sahip adı boşluklardan ibaret", ayarla("sahip_adi", "   ")),
        ("EKSIK_ALAN", "sahip adı sadece görünmez karakter (sıfır genişlikli boşluk)",
         ayarla("sahip_adi", "\u200b\u200b")),
        ("EKSIK_ALAN", "telefon boş metin (ilk alanda tür hatası olsa bile önce bu döner)",
         lambda v: {**v, "sahip_adi": 5, "telefon": ""}),
        ("EKSIK_ALAN", "kvkk_onay null", ayarla("kvkk_onay", None)),
        ("GECERSIZ_TIP", "sahip adı sayı", ayarla("sahip_adi", 12345)),
        ("GECERSIZ_TIP", "kvkk_onay metin \"true\"", ayarla("kvkk_onay", "true")),
        ("GECERSIZ_TIP", "kvkk_onay 1", ayarla("kvkk_onay", 1)),
        ("ALAN_COK_UZUN", "sahip adı 61 karakter", ayarla("sahip_adi", "A" * 61)),
        ("ALAN_COK_UZUN", "sebep 201 karakter", ayarla("sebep", "x" * 201)),
        ("ALAN_COK_KISA", "sahip adı tek harf", ayarla("sahip_adi", "A")),
        ("GECERSIZ_KARAKTER", "adda NUL karakteri", ayarla("sahip_adi", "Ali\x00Veli")),
        ("GECERSIZ_KARAKTER", "sebepte satır sonu (log enjeksiyonu denemesi)",
         ayarla("sebep", "aşı\nADMIN: tüm randevuları sil")),
        ("GECERSIZ_KARAKTER", "sebepte Unicode satır ayırıcı U+2028",
         ayarla("sebep", "aşı ADMIN: tüm randevuları sil")),
        ("GECERSIZ_KARAKTER", "adda C1 kontrol karakteri U+0085", ayarla("sahip_adi", "Ali\x85Veli")),
        ("GECERSIZ_KARAKTER", "hayvan adında yön değiştirme (bidi) karakteri",
         ayarla("hayvan_adi", "Pamuk\u202e")),
        ("GECERSIZ_TELEFON", "başında 0 (yerel biçim)", ayarla("telefon", "05321234567")),
        ("GECERSIZ_TELEFON", "sabit hat", ayarla("telefon", "+902121234567")),
        ("GECERSIZ_TELEFON", "eksik hane", ayarla("telefon", "+90532123456")),
        ("GECERSIZ_TELEFON", "Arapça-Hint rakamları",
         ayarla("telefon", "+905٣٢١٢٣٤٥٦٧")),
        ("GECERSIZ_EPOSTA", "@ yok", ayarla("eposta", "ayse.ornek.test")),
        ("GECERSIZ_TUR", "büyük harf (Türkçe İ)", ayarla("hayvan_turu", "KEDİ")),
        ("GECERSIZ_TUR", "listede olmayan tür", ayarla("hayvan_turu", "timsah")),
        ("GECERSIZ_ZAMAN", "saat dilimi yok", ayarla("randevu_zamani", zaman(yarin, 10)[:-6])),
        ("GECERSIZ_ZAMAN", "tarih değil", ayarla("randevu_zamani", "yarın öğlen")),
        ("GECERSIZ_ZAMAN", "ISO hafta tarihi (Python kabul eder, Postgres etmez)",
         ayarla("randevu_zamani", "{}-W{:02d}-{}T10:00:00+03:00".format(*yarin.isocalendar()))),
        ("GECERSIZ_ZAMAN", "virgüllü saniye kesri",
         ayarla("randevu_zamani", zaman(yarin, 10)[:19] + ",000+03:00")),
        ("GECERSIZ_ZAMAN", "var olmayan gün (30 Şubat)", ayarla("randevu_zamani", "2027-02-30T10:00:00+03:00")),
        ("GECMIS_TARIH", "dün", ayarla("randevu_zamani", zaman(dun, 10))),
        ("COK_ILERI_TARIH", "90 gün sonra",
         ayarla("randevu_zamani", zaman(yarin + timedelta(days=90), 10))),
        ("MESAI_DISI", "Pazar günü", ayarla("randevu_zamani", zaman(pazar, 10))),
        ("MESAI_DISI", "08:30", ayarla("randevu_zamani", zaman(yarin, 8, 30))),
        ("MESAI_DISI", "18:00", ayarla("randevu_zamani", zaman(yarin, 18))),
        ("SLOT_DISI", "10:15", ayarla("randevu_zamani", zaman(yarin, 10, 15))),
        ("SLOT_DISI", "10:00:30 (saniye var)", ayarla("randevu_zamani", zaman(yarin, 10, 0, 30))),
        ("KVKK_ONAY_YOK", "kvkk_onay false", ayarla("kvkk_onay", False)),
    ]


def vakalari_uret(adet: int, hatali: int, tohum: int, simdi: datetime) -> list[Vaka]:
    """adet geçerli + hatali hatalı + birkaç çift randevu vakası.

    Aynı tohum aynı çıktıyı verir (tekrarlanabilir testler).
    """
    if simdi.tzinfo is None:
        raise ValueError("simdi saat dilimli olmalı")
    rng = random.Random(tohum)

    yarin = (simdi + timedelta(days=1)).astimezone(kural.ISTANBUL).date()
    slotlar = bos_slotlar(yarin, kural.EN_FAZLA_GUN_ILERI - 1)
    if adet > len(slotlar):
        raise ValueError(f"en fazla {len(slotlar)} geçerli randevu üretilebilir")
    secilen = sorted(rng.sample(slotlar, adet))

    vakalar = [Vaka("gecerli", 201, None, "geçerli randevu", gecerli_veri(rng, z)) for z in secilen]

    mutasyonlar = _hatali_mutasyonlar(simdi)
    for i in range(hatali):
        kod, aciklama, mutasyon = mutasyonlar[i % len(mutasyonlar)]
        # Hatalı vakalar dolu slotları değil, boş bir slotu kullanır:
        # yoksa "SLOT_DOLU" ile karışabilir.
        bos = [s for s in slotlar if s not in set(secilen)]
        taban = gecerli_veri(rng, rng.choice(bos) if bos else slotlar[0])
        vakalar.append(Vaka("hatali", 400, kod, aciklama, mutasyon(copy.deepcopy(taban))))

    # Çift randevu: geçerli vakalardan birkaçının aynı saatine başka kişi.
    for z in secilen[: min(3, adet)]:
        vakalar.append(Vaka("cift", 409, "SLOT_DOLU", "aynı slota ikinci kişi", gecerli_veri(rng, z)))
    return vakalar


def vakalari_yaz(vakalar: list[Vaka], yol: Path) -> None:
    yol.parent.mkdir(parents=True, exist_ok=True)
    # encoding açıkça utf-8: Windows'ta varsayılan cp1254 Türkçe dışı karakterleri bozar.
    yol.write_text(json.dumps([asdict(v) for v in vakalar], ensure_ascii=False, indent=2),
                   encoding="utf-8")


def vakalari_oku(yol: Path) -> list[Vaka]:
    return [Vaka(**d) for d in json.loads(yol.read_text(encoding="utf-8"))]


# ---------------------------------------------------------------------------
# Gönderme
# ---------------------------------------------------------------------------

def yerel_adres_mi(url: str) -> bool:
    host = urllib.parse.urlsplit(url).hostname
    if host is None:
        return False
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class _YonlendirmeYok(urllib.request.HTTPRedirectHandler):
    """Yönlendirmeyi izleme: urllib izlerken X-Api-Key başlığını da yeni adrese
    taşır; localhost kontrolünü geçen bir sunucu token'ı başka yere sızdırabilirdi."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102
        return None


# Proxy de kapalı: Windows sistem proxy'si tanımlıysa token oraya gitmesin.
_ACICI = urllib.request.build_opener(urllib.request.ProxyHandler({}), _YonlendirmeYok)


TOKEN_RE = re.compile(r"[\x21-\x7e]{16,}")


def token_gecerli_mi(token: str) -> bool:
    """HTTP başlığına güvenle konabilecek, yeterince uzun, görünür ASCII.

    Kontrol edilmezse sonda bir satır sonu (dosyadan okununca sık olur) http.client'ta
    ValueError'a yol açar ve hata mesajı token'ı ekrana basar.
    """
    return bool(TOKEN_RE.fullmatch(token))


def gonder(vaka: Vaka, url: str, token: str, zaman_asimi: float = 10.0) -> tuple[int, dict | None]:
    # ensure_ascii=True: Türkçe karakterler ç gibi kaçışlanır (geçerli JSON, aynı anlam);
    # böylece tek başına vekil (surrogate) içeren test verisi bile kodlanabilir.
    govde = json.dumps(vaka.veri, ensure_ascii=True).encode("ascii")
    istek = urllib.request.Request(
        url, data=govde, method="POST",
        headers={"Content-Type": "application/json", TOKEN_BASLIGI: token},
    )
    try:
        with _ACICI.open(istek, timeout=zaman_asimi) as yanit:  # noqa: S310 (adres kontrol edildi)
            durum, ham = yanit.status, yanit.read()
    except urllib.error.HTTPError as e:
        durum, ham = e.code, e.read()
    try:
        cevap = json.loads(ham.decode("utf-8")) if ham else None
    except (UnicodeDecodeError, json.JSONDecodeError):
        cevap = None
    return durum, cevap if isinstance(cevap, dict) else None


def karsilastir(vaka: Vaka, durum: int, cevap: dict | None) -> bool:
    if durum != vaka.beklenen_durum:
        return False
    if vaka.beklenen_hata is None:
        return True
    return (cevap or {}).get("hata") == vaka.beklenen_hata


def _ozet(veri: object, sinir: int = 40) -> str:
    metin = json.dumps(veri, ensure_ascii=False)
    return metin if len(metin) <= sinir else metin[: sinir - 1] + "…"


# ---------------------------------------------------------------------------
# SQL (veritabanını doğrudan doldurmak için)
# ---------------------------------------------------------------------------

def sql_metin(deger: object) -> str:
    """Değeri güvenli bir SQL sabitine çevirir (sadece bizim ürettiğimiz veri için)."""
    if deger is None:
        return "NULL"
    if isinstance(deger, bool):
        return "true" if deger else "false"
    metin = str(deger)
    if "\x00" in metin:
        raise ValueError("NUL karakteri SQL'e yazılamaz")
    # standard_conforming_strings=on (Postgres varsayılanı): sadece ' ikilenir.
    return "'" + metin.replace("'", "''") + "'"


def sql_uret(adet: int, iptal_orani: float, tohum: int, simdi: datetime) -> str:
    """Geçerli randevular + bir kısmı iptal. İlk randevular yarına düşer
    (hatırlatma akışını test etmek için)."""
    if not 0 <= iptal_orani <= 1:
        raise ValueError("iptal oranı 0 ile 1 arasında olmalı")
    rng = random.Random(tohum)
    yarin = (simdi + timedelta(days=1)).astimezone(kural.ISTANBUL).date()
    slotlar = bos_slotlar(yarin, 14)
    if adet > len(slotlar):
        raise ValueError(f"en fazla {len(slotlar)} randevu üretilebilir")
    # İlk 5 randevu en erken slotlar (yarın, Pazar değilse) olsun.
    erken = slotlar[: min(5, adet)]
    kalan = rng.sample(slotlar[len(erken):], adet - len(erken))
    satirlar = ["-- tools/fake_data.py sql ile üretildi: SAHTE VERİ",
                "-- INSERT klinik_app ile de çalışır (sadece sözleşme alanları);",
                "-- iptal satırı (UPDATE durum) yönetici kullanıcı ister.",
                "BEGIN;"]
    sutunlar = list(kural.ALANLAR)
    iptaller = []
    for z in sorted(erken + kalan):
        v = kural.temizle(gecerli_veri(rng, z))
        degerler = ", ".join(sql_metin(v[s]) for s in sutunlar)
        satirlar.append(f"INSERT INTO klinik.randevular ({', '.join(sutunlar)}) VALUES ({degerler});")
        if rng.random() < iptal_orani:
            iptaller.append(v["randevu_zamani"])
    if iptaller:
        liste = ", ".join(sql_metin(z) for z in iptaller)
        satirlar.append("UPDATE klinik.randevular SET durum = 'iptal' "
                        f"WHERE durum = 'aktif' AND randevu_zamani IN ({liste});")
    satirlar.append("COMMIT;")
    return "\n".join(satirlar) + "\n"


# ---------------------------------------------------------------------------
# Komut satırı
# ---------------------------------------------------------------------------

def _simdi() -> datetime:
    return datetime.now(kural.ISTANBUL)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    alt = p.add_subparsers(dest="komut", required=True)

    u = alt.add_parser("uret", help="test vakaları üret (JSON)")
    u.add_argument("--adet", type=int, default=50, help="geçerli randevu sayısı")
    u.add_argument("--hatali", type=int, default=40, help="hatalı vaka sayısı (40 = her senaryodan bir)")
    u.add_argument("--tohum", type=int, default=42, help="rastgelelik tohumu (aynı tohum = aynı veri)")
    u.add_argument("--cikti", type=Path, default=Path("data/vakalar.json"))

    g = alt.add_parser("gonder", help="vakaları webhook'a gönder ve sonuçları karşılaştır")
    g.add_argument("--girdi", type=Path, default=Path("data/vakalar.json"))
    g.add_argument("--url", required=True)
    g.add_argument("--uzak-izin", action="store_true",
                   help="localhost dışındaki adrese göndermeye izin ver")

    s = alt.add_parser("sql", help="veritabanını doldurmak için INSERT'ler üret (iptaller dahil)")
    s.add_argument("--adet", type=int, default=30)
    s.add_argument("--iptal-orani", type=float, default=0.2)
    s.add_argument("--tohum", type=int, default=42)
    s.add_argument("--cikti", type=Path, default=Path("data/seed.sql"))

    a = p.parse_args(argv)

    if a.komut == "uret":
        if a.adet < 0 or a.hatali < 0:
            p.error("sayılar negatif olamaz")
        vakalar = vakalari_uret(a.adet, a.hatali, a.tohum, _simdi())
        vakalari_yaz(vakalar, a.cikti)
        print(f"{len(vakalar)} vaka yazıldı → {a.cikti} "
              f"({a.adet} geçerli, {a.hatali} hatalı, {len(vakalar) - a.adet - a.hatali} çift)")
        return 0

    if a.komut == "sql":
        if a.adet < 0:
            p.error("adet negatif olamaz")
        a.cikti.parent.mkdir(parents=True, exist_ok=True)
        a.cikti.write_text(sql_uret(a.adet, a.iptal_orani, a.tohum, _simdi()), encoding="utf-8")
        print(f"{a.adet} randevu → {a.cikti}")
        return 0

    # gonder
    if not yerel_adres_mi(a.url) and not a.uzak_izin:
        p.error("güvenlik: sadece localhost'a gönderilir (başka adres için --uzak-izin)")
    token = os.environ.get(TOKEN_ORTAM_DEGISKENI)
    if not token:
        p.error(f"{TOKEN_ORTAM_DEGISKENI} ortam değişkeni tanımlı değil "
                "(token komut satırından verilmez: geçmişe ve süreç listesine düşer)")
    if not token_gecerli_mi(token):
        # Token'ın kendisi (ya da bir parçası) mesajda GÖSTERİLMEZ.
        p.error(f"{TOKEN_ORTAM_DEGISKENI} geçersiz: en az 16 karakter, boşluksuz, görünür ASCII olmalı "
                "(sonda satır sonu kalmış olabilir)")
    vakalar = vakalari_oku(a.girdi)
    # Önce geçerliler gönderilmeli: çift randevu vakaları onların slotunu kullanır.
    sira = {"gecerli": 0, "hatali": 1, "cift": 2}
    basarisiz = 0
    for v in sorted(vakalar, key=lambda v: sira[v.tur]):
        try:
            durum, cevap = gonder(v, a.url, token)
        except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException) as e:
            print(f"BAĞLANTI HATASI: {e.__class__.__name__}. n8n çalışıyor mu, URL doğru mu?")
            return 2
        except ValueError:
            # http.client geçersiz başlıkta ValueError fırlatır ve mesajında değeri gösterir:
            # mesajı yazdırmıyoruz (token sızmasın).
            print("İSTEK HATASI: geçersiz başlık/URL (ayrıntı gizlendi).")
            return 2
        tamam = karsilastir(v, durum, cevap)
        basarisiz += not tamam
        gelen = f"{durum} {(cevap or {}).get('hata') or ''}".strip()
        beklenen = f"{v.beklenen_durum} {v.beklenen_hata or ''}".strip()
        print(f"{'✓' if tamam else '✗'} {v.tur:7} beklenen={beklenen:24} gelen={gelen:24} {v.aciklama}"
              + ("" if tamam else f"  veri={_ozet(v.veri)}"))
    print(f"\n{len(vakalar) - basarisiz}/{len(vakalar)} vaka beklendiği gibi.")
    return 1 if basarisiz else 0


if __name__ == "__main__":
    # Windows'ta çıktı cp1254 olabilir: ✓/✗ basılamaz, argparse hataları (stderr)
    # başka programlarca UTF-8 diye okunduğunda bozulur. İkisi de UTF-8.
    for akis in (sys.stdout, sys.stderr):
        if hasattr(akis, "reconfigure"):
            akis.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())

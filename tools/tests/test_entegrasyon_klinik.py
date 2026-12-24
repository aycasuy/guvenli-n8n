"""db/005_klinik_ekrani.sql davranışı (gerçek Postgres, hepsi tek transaction, sonunda ROLLBACK).

Test verisi yönetici olarak eklenir; fonksiyon klinik_personel yetkisiyle çağrılır.
"""

from __future__ import annotations

import json
import os

import pytest

from test_entegrasyon_agent import _gun, _pazar, _yonetici_psql

pytestmark = [
    pytest.mark.entegrasyon,
    pytest.mark.skipif(os.environ.get("ENTEGRASYON") != "1", reason="ENTEGRASYON=1 değil"),
]
GUN = _gun(40)
TEL = "+905550000021"


def _ekle(**k):
    return {"islem": "ekle", "tarih": GUN, "saat": "10:00", "sahip_adi": "Test Kişi", "telefon": TEL,
            "hayvan_adi": "Çakıl", "hayvan_turu": "kedi", "sebep": "aşı", "kvkk_onay": True, **k}


def _satir(ad: str, zaman: str, dakika: int) -> str:
    """Yönetici olarak, göreli zamanda randevu (CHECK'ler geçici kapalı: şu an mesai dışı olabilir)."""
    return ("INSERT INTO klinik.randevular (sahip_adi, telefon, hayvan_adi, hayvan_turu, randevu_zamani, kvkk_onay) "
            f"VALUES ('Test', '+90555000003{dakika}', 'P', 'kedi', now() + interval '{zaman}', true) "
            f"RETURNING takip_kodu AS {ad} \\gset\n")


@pytest.fixture(scope="module")
def s():
    adimlar: list[str] = []

    def cagir(ad: str, istek, kullanici: str = "ayse", ham: bool = False) -> None:
        metin = istek if ham else json.dumps(istek, ensure_ascii=False)
        govde = "'" + metin.replace("'", "''") + "'"
        for d in ("gelecek", "yakin", "gecmis", "eski"):
            govde = govde.replace(f"@{d}", f"' || :'{d}' || '")
        adimlar.append(f"SELECT '{ad}=' || personel.calistir('{kullanici}', {govde})::text;\n")

    cagir("ekle", _ekle())
    cagir("dolu", _ekle(telefon="+905550000022"))
    cagir("ucuncu", _ekle(saat="10:30"))
    cagir("dorduncu", _ekle(saat="11:00"))
    cagir("besinci", _ekle(saat="11:30"))
    for ad, k in {"onaysiz": {"kvkk_onay": "true"}, "pazar": {"tarih": _pazar()}, "gecmis_ekle": {"tarih": "2026-01-05"},
                  "uzak": {"tarih": _gun(70)}, "mesai": {"saat": "18:00"}, "ara": {"saat": "10:15"}, "saat": {"saat": "24:00"},
                  "tarih": {"tarih": "2027-02-30"}, "sonsuz": {"tarih": "infinity"}, "telefon": {"telefon": "5321234567"},
                  "ad": {"sahip_adi": "a\u202eb"}, "satir": {"hayvan_adi": "a\nb"}, "uzun": {"sebep": "x" * 201},
                  "tur": {"hayvan_turu": "yilan"}, "bosluk": {"sahip_adi": "\u00a0\u00a0"}, "gizli": {"hayvan_adi": "a\u061c"}, "dizi": {"sahip_adi": None}}.items():
        cagir("k_" + ad, _ekle(**{"telefon": "+905550000023", "saat": "14:00", **k}))
    cagir("liste", {"islem": "liste", "bas": GUN})
    cagir("liste2", {"islem": "liste", "bas": GUN})
    cagir("liste_eski", {"islem": "liste", "bas": "2024-01-01"})
    cagir("liste_kotu", {"islem": "liste", "bas": "2027-1-1"})
    for ref in ("gelecek", "gecmis"):
        cagir(f"iptal_{ref}", {"islem": "iptal", "ref": f"@{ref}"})
    cagir("iptal_tekrar", {"islem": "iptal", "ref": "@gelecek"})
    for ref, deger in (("yakin", "geldi"), ("yakin", "geri_al"), ("yakin", "gelmedi"), ("gecmis", "gelmedi"),
                       ("eski", "geldi"), ("gelecek", "geldi"), ("gecmis", "aktif")):
        cagir(f"kat_{ref}_{deger}", {"islem": "katilim", "ref": f"@{ref}", "deger": deger})
    for ad, ham in {"bos": "", "null": "null", "dizi": "[]", "sayi": "5", "enj": "'; DROP TABLE x;--",
                    "nul": '{"islem":"\\u0000"}', "ref": '{"islem":"iptal","ref":"1 OR 1=1"}', "refsiz": '{"islem":"iptal"}'}.items():
        cagir("h_" + ad, ham, ham=True)
    cagir("kul", {"islem": "giris"}, kullanici="Ayşe Yılmaz")
    cagir("giris", {"islem": "giris"})

    kisitlar = ("SELECT string_agg(format('ALTER TABLE klinik.randevular DROP CONSTRAINT %I', conname), ';') AS dusur "
                "FROM pg_constraint WHERE conrelid = 'klinik.randevular'::regclass AND contype = 'c' "
                "AND pg_get_constraintdef(oid) LIKE '%randevu_zamani%' \\gset\n")
    cikti = _yonetici_psql(
        "BEGIN;\n"
        f"UPDATE klinik.randevular SET durum = 'iptal' WHERE randevu_zamani::date = '{GUN}'::date AND durum = 'aktif';\n"
        "SET ROLE klinik_personel;\n" + "".join(a for a in adimlar if "@" not in a and "|| :'" not in a) + "RESET ROLE;\n"
        # Göreli zamanlı satırlar için mesai kısıtları sadece bu transaction'da kaldırılır (ROLLBACK geri getirir).
        "SAVEPOINT kisit;\n" + kisitlar + ":dusur;\n"
        + _satir("gelecek", "3 days", 1) + _satir("yakin", "30 minutes", 2)
        + _satir("gecmis", "-1 hour", 3) + _satir("eski", "-8 days", 4)
        + "SET ROLE klinik_personel;\n" + "".join(a for a in adimlar if "|| :'" in a) + "RESET ROLE;\n"
        # Müşteri kliniğe geldi: sohbet asistanı üzerinden iptal ve erteleme artık olmaz.
        "SELECT kisa_kod AS kod, telefon AS tel FROM klinik.randevular WHERE takip_kodu = :'yakin' \\gset\n"
        "UPDATE klinik.randevular SET katilim = 'geldi' WHERE takip_kodu = :'yakin';\nSET ROLE klinik_agent;\n"
        "SELECT 'geldi_iptal=' || agent.randevu_iptal(:'tel', :'kod')::text;\n"
        f"SELECT 'geldi_ertele=' || agent.randevu_ertele(:'tel', :'kod', '{GUN}', '16:00')::text;\nRESET ROLE;\n"
        "UPDATE klinik.randevular SET katilim = NULL WHERE takip_kodu = :'yakin';\nSET ROLE klinik_agent;\n"
        "SELECT 'gelmeden_iptal=' || agent.randevu_iptal(:'tel', :'kod')::text;\nRESET ROLE;\n"
        "SELECT 'kayit=' || json_agg(islem || coalesce(':' || length(kisa_kod), '') ORDER BY id)::text "
        "FROM personel.islem_kaydi WHERE kullanici = 'ayse' AND zaman = now();\n"
        "SELECT 'durum=' || json_build_object('gelecek', (SELECT durum FROM klinik.randevular WHERE takip_kodu = :'gelecek'), "
        "'gecmis', (SELECT katilim FROM klinik.randevular WHERE takip_kodu = :'gecmis'))::text;\n"
        "ROLLBACK;\n")
    sonuc = {}
    for satir in cikti.splitlines():
        ad, _, deger = satir.partition("=")
        if deger[:1] in "{[":
            sonuc[ad] = json.loads(deger)
    assert "kayit" in sonuc and "durum" in sonuc, cikti[-1500:]
    return sonuc


def test_ekleme_ve_cakisma(s):
    assert s["ekle"]["tamam"] is True and len(s["ekle"]["kod"]) == 6
    assert s["dolu"] == {"hata": "SLOT_DOLU"}
    assert s["ucuncu"]["tamam"] and s["dorduncu"]["tamam"]
    assert s["besinci"] == {"hata": "COK_RANDEVU"}


@pytest.mark.parametrize("ad,hata", [
    ("onaysiz", "ONAY_YOK"), ("pazar", "GECERSIZ_ZAMAN"), ("gecmis_ekle", "GECERSIZ_ZAMAN"), ("uzak", "GECERSIZ_ZAMAN"),
    ("mesai", "GECERSIZ_ZAMAN"), ("ara", "GECERSIZ_ZAMAN"), ("saat", "GECERSIZ_ZAMAN"), ("tarih", "GECERSIZ_ZAMAN"),
    ("sonsuz", "GECERSIZ_ZAMAN"), ("telefon", "GECERSIZ_BILGI"), ("ad", "GECERSIZ_BILGI"), ("satir", "GECERSIZ_BILGI"),
    ("uzun", "GECERSIZ_BILGI"), ("bosluk", "GECERSIZ_BILGI"), ("gizli", "GECERSIZ_BILGI"), ("tur", "GECERSIZ_BILGI"), ("dizi", "GECERSIZ_BILGI")])
def test_gecersiz_ekleme(s, ad, hata):
    assert s["k_" + ad] == {"hata": hata}


def test_liste(s):
    kayit = next(r for r in s["liste"]["randevular"] if r["telefon"] == TEL)
    assert (kayit["tarih"], kayit["saat"], kayit["hayvan_adi"], kayit["gecti"]) == (GUN, "10:00", "Çakıl", False)
    assert "eposta" not in kayit
    assert "giris" not in {i["islem"] for i in s["liste"]["islemler"]}
    assert s["liste_eski"] == s["liste_kotu"] == {"hata": "GECERSIZ_ISTEK"}


def test_iptal_sadece_gelecekteki_aktif_randevu(s):
    assert s["iptal_gelecek"] == {"tamam": True}
    assert s["iptal_tekrar"] == s["iptal_gecmis"] == {"hata": "BULUNAMADI"}
    assert s["durum"]["gelecek"] == "iptal"


def test_katilim_zaman_kurallari(s):
    tamam, red = {"tamam": True}, {"hata": "ZAMANI_DEGIL"}
    assert s["kat_yakin_geldi"] == s["kat_yakin_geri_al"] == s["kat_gecmis_gelmedi"] == tamam
    assert s["kat_yakin_gelmedi"] == s["kat_eski_geldi"] == s["kat_gelecek_geldi"] == red
    assert s["kat_gecmis_aktif"] == {"hata": "GECERSIZ_ISTEK"}
    assert s["durum"]["gecmis"] == "gelmedi"


@pytest.mark.parametrize("ad", ["bos", "null", "dizi", "sayi", "enj", "nul", "ref"])
def test_bozuk_istek_hata_firlatmaz(s, ad):
    assert s["h_" + ad] == {"hata": "GECERSIZ_ISTEK"}


def test_refsiz_iptal_hicbir_seyi_iptal_etmez(s):
    assert s["h_refsiz"] == {"hata": "BULUNAMADI"}


def test_islem_kaydi_sadece_basarili_islemler(s):
    assert s["kul"] == {"hata": "GECERSIZ_ISTEK"}
    assert s["kayit"] == ["ekle:6", "ekle:6", "ekle:6", "goruntule", "giris", "iptal:6", "geldi:6", "geri_al:6", "gelmedi:6"]


def test_gelen_musteri_sohbetten_iptal_edemez(s):
    assert s["geldi_iptal"] == s["geldi_ertele"] == {"sonuc": "BULUNAMADI"}
    assert s["gelmeden_iptal"]["sonuc"] == "IPTAL_EDILDI"

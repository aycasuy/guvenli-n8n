"""Sözleşme kurallarının sınır değer testleri (docs/randevu-api.md)."""

from datetime import datetime, timedelta

import pytest

import randevu_kurallari as kural
from randevu_kurallari import Hata

SIMDI = datetime(2026, 12, 7, 12, 0, tzinfo=kural.ISTANBUL)  # Pazartesi öğlen


def gecerli(**degisiklik):
    v = {
        "sahip_adi": "Ayşe Yılmaz",
        "telefon": "+905321234567",
        "eposta": "ayse@ornek.test",
        "hayvan_adi": "Pamuk",
        "hayvan_turu": "kedi",
        "sebep": "Aşı",
        "randevu_zamani": "2026-12-08T10:00:00+03:00",  # Salı
        "kvkk_onay": True,
    }
    v.update(degisiklik)
    return v


def kod(veri):
    with pytest.raises(Hata) as e:
        kural.dogrula(veri, SIMDI)
    return e.value.kod


def test_gecerli_ornek_kabul_edilir():
    kural.dogrula(gecerli(), SIMDI)


def test_istege_bagli_alanlar_yok_veya_null():
    v = gecerli()
    del v["eposta"]
    v["sebep"] = None
    kural.dogrula(v, SIMDI)


@pytest.mark.parametrize("zaman", [
    "2026-12-08T09:00:00+03:00",   # ilk slot
    "2026-12-08T17:30:00+03:00",   # son slot
    "2026-12-12T12:30:00+03:00",   # Cumartesi açık
    "2026-12-08T07:00:00Z",        # UTC ile yazılmış 10:00
    "2026-12-08T07:00:00+00:00",
])
def test_sinir_zamanlar_kabul(zaman):
    kural.dogrula(gecerli(randevu_zamani=zaman), SIMDI)


@pytest.mark.parametrize("zaman, beklenen", [
    ("2026-12-08T08:30:00+03:00", "MESAI_DISI"),
    ("2026-12-08T18:00:00+03:00", "MESAI_DISI"),
    ("2026-12-08T17:31:00+03:00", "MESAI_DISI"),
    ("2026-12-13T10:00:00+03:00", "MESAI_DISI"),   # Pazar
    ("2026-12-08T10:15:00+03:00", "SLOT_DISI"),
    ("2026-12-08T10:00:01+03:00", "SLOT_DISI"),
    ("2026-12-08T10:00:00.5+03:00", "SLOT_DISI"),
    ("2026-12-08T10:00:00", "GECERSIZ_ZAMAN"),     # saat dilimi yok
    ("2026-12-08", "GECERSIZ_ZAMAN"),
    ("yarın", "GECERSIZ_ZAMAN"),
    # fromisoformat kabul eder, Postgres etmez → sözleşme dışı (incelemede bulundu)
    ("2026-W50-2T10:00:00+03:00", "GECERSIZ_ZAMAN"),
    ("2026-12-08T10:00:00,000+03:00", "GECERSIZ_ZAMAN"),
    ("20261208T100000+0300", "GECERSIZ_ZAMAN"),
    ("2026-12-08T10:00:00+03:00:00", "GECERSIZ_ZAMAN"),
    ("2026-12-08 10:00:00+03:00", "GECERSIZ_ZAMAN"),
    ("2026-12-08T10:00+03:00", "GECERSIZ_ZAMAN"),
    ("2026-12-08T10:00:00.1234567+03:00", "GECERSIZ_ZAMAN"),
    ("2026-02-30T10:00:00+03:00", "GECERSIZ_ZAMAN"),
    ("２０２６-12-08T10:00:00+03:00", "GECERSIZ_ZAMAN"),
    ("2026-12-07T12:00:00+03:00", "GECMIS_TARIH"),  # tam şimdi
    ("2026-12-06T10:00:00+03:00", "GECMIS_TARIH"),
    ("2027-02-06T10:00:00+03:00", "COK_ILERI_TARIH"),  # 61 gün
])
def test_zaman_hatalari(zaman, beklenen):
    assert kod(gecerli(randevu_zamani=zaman)) == beklenen


def test_tam_60_gun_ileri_kabul():
    sinir = SIMDI + timedelta(days=60)  # 2027-02-05 Cuma 12:00
    kural.dogrula(gecerli(randevu_zamani=sinir.isoformat()), SIMDI)


@pytest.mark.parametrize("degisiklik, beklenen", [
    ({"telefon": "05321234567"}, "GECERSIZ_TELEFON"),
    ({"telefon": "+90532123456"}, "GECERSIZ_TELEFON"),
    ({"telefon": "+9053212345678"}, "GECERSIZ_TELEFON"),
    ({"telefon": " +905321234567"}, "GECERSIZ_TELEFON"),
    ({"telefon": "+905321234567\n"}, "GECERSIZ_KARAKTER"),
    ({"telefon": "+905٣٢١٢٣٤٥٦٧"}, "GECERSIZ_TELEFON"),
    ({"telefon": "+905３２１２３４５６７"}, "GECERSIZ_TELEFON"),  # tam genişlik rakam
    ({"eposta": "ayse"}, "GECERSIZ_EPOSTA"),
    ({"eposta": "a@b"}, "GECERSIZ_EPOSTA"),
    ({"eposta": "a b@c.d"}, "GECERSIZ_EPOSTA"),
    ({"hayvan_turu": "Kedi"}, "GECERSIZ_TUR"),
    ({"hayvan_turu": "KEDİ"}, "GECERSIZ_TUR"),
    ({"hayvan_turu": "kedi "}, "GECERSIZ_TUR"),
    ({"sahip_adi": "A"}, "ALAN_COK_KISA"),
    ({"sahip_adi": " A "}, "ALAN_COK_KISA"),
    ({"sahip_adi": "A" * 61}, "ALAN_COK_UZUN"),
    ({"hayvan_adi": "x" * 41}, "ALAN_COK_UZUN"),
    ({"sebep": "x" * 201}, "ALAN_COK_UZUN"),
    ({"eposta": "a" * 250 + "@b.cd"}, "ALAN_COK_UZUN"),
    ({"sahip_adi": "Ali\x00"}, "GECERSIZ_KARAKTER"),
    ({"sahip_adi": "Ali\x7f"}, "GECERSIZ_KARAKTER"),
    ({"sebep": "a\rb"}, "GECERSIZ_KARAKTER"),
    ({"sahip_adi": True}, "GECERSIZ_TIP"),
    ({"sahip_adi": ["Ali"]}, "GECERSIZ_TIP"),
    ({"kvkk_onay": "true"}, "GECERSIZ_TIP"),
    ({"kvkk_onay": 1}, "GECERSIZ_TIP"),
    ({"kvkk_onay": False}, "KVKK_ONAY_YOK"),
    ({"kvkk_onay": None}, "EKSIK_ALAN"),
    ({"sahip_adi": ""}, "EKSIK_ALAN"),
    ({"hayvan_adi": "  "}, "EKSIK_ALAN"),
    # Görünmez / tehlikeli Unicode (incelemede bulundu)
    ({"sahip_adi": "\u200b\u200b"}, "EKSIK_ALAN"),
    ({"hayvan_adi": "\ufeff"}, "EKSIK_ALAN"),
    ({"sahip_adi": "\u200bA\u200b"}, "ALAN_COK_KISA"),
    ({"hayvan_adi": "\ud800"}, "GECERSIZ_KARAKTER"),
    ({"sahip_adi": "Ali\x85Veli"}, "GECERSIZ_KARAKTER"),
    ({"sebep": "a b"}, "GECERSIZ_KARAKTER"),
    ({"sebep": "a b"}, "GECERSIZ_KARAKTER"),
    ({"hayvan_adi": "Pamuk\u202e"}, "GECERSIZ_KARAKTER"),
    ({"sahip_adi": "Ali\u2066Veli"}, "GECERSIZ_KARAKTER"),
    # Tür hatası olan alanlar zorunlu-alan kontrolünden SONRA (sözleşmedeki sıra)
    ({"sahip_adi": 5, "telefon": ""}, "EKSIK_ALAN"),
    ({"telefon": 905321234567}, "GECERSIZ_TIP"),
    ({"hayvan_turu": 1}, "GECERSIZ_TIP"),
    ({"randevu_zamani": 1765180800}, "GECERSIZ_TIP"),
    ({"durum": "iptal"}, "BILINMEYEN_ALAN"),
    ({"__proto__": {}}, "BILINMEYEN_ALAN"),
])
def test_alan_hatalari(degisiklik, beklenen):
    assert kod(gecerli(**degisiklik)) == beklenen


def test_tam_sinir_uzunluklar_kabul():
    kural.dogrula(gecerli(sahip_adi="A" * 60, hayvan_adi="x" * 40, sebep="x" * 200,
                          eposta="a" * 244 + "@ornek.tst"), SIMDI)


@pytest.mark.parametrize("govde", [[], "metin", 5, None, True])
def test_dict_olmayan_govde(govde):
    assert kod(govde) == "GECERSIZ_GOVDE"


def test_ham_govde_boyut_ve_json():
    with pytest.raises(Hata) as e:
        kural.dogrula_ham(b"{" + b" " * 5000 + b"}", SIMDI)
    assert e.value.kod == "GECERSIZ_GOVDE"
    with pytest.raises(Hata) as e:
        kural.dogrula_ham(b"{bozuk", SIMDI)
    assert e.value.kod == "GECERSIZ_GOVDE"
    with pytest.raises(Hata) as e:
        kural.dogrula_ham("{}".encode("utf-16"), SIMDI)
    assert e.value.kod == "GECERSIZ_GOVDE"


def test_cok_derin_json_cokmeden_reddedilir():
    with pytest.raises(Hata) as e:
        kural.dogrula_ham(b"[" * 2048 + b"]" * 2048, SIMDI)
    assert e.value.kod == "GECERSIZ_GOVDE"


def test_temizle_zamani_istanbul_saatine_normallestirir():
    t = kural.temizle(gecerli(randevu_zamani="2026-12-08T07:00:00Z"))
    assert t["randevu_zamani"] == "2026-12-08T10:00:00+03:00"
    t = kural.temizle(gecerli(randevu_zamani="2026-12-08T10:00:00.000000+03:00"))
    assert t["randevu_zamani"] == "2026-12-08T10:00:00+03:00"


def test_temizle_gorunmez_karakterleri_kirpar():
    t = kural.temizle(gecerli(sahip_adi="\ufeffAyşe\u200b"))
    assert t["sahip_adi"] == "Ayşe"


def test_ham_govde_gecerli():
    import json
    veri = kural.dogrula_ham(json.dumps(gecerli(), ensure_ascii=False).encode("utf-8"), SIMDI)
    assert veri["sahip_adi"] == "Ayşe Yılmaz"


def test_birden_fazla_hata_ilkini_doner():
    # bilinmeyen alan, eksik alandan önce gelir
    v = gecerli(durum="iptal")
    del v["telefon"]
    assert kod(v) == "BILINMEYEN_ALAN"


def test_temizle_kirpar_ve_bos_istege_bagliyi_null_yapar():
    t = kural.temizle(gecerli(sahip_adi="  Ayşe  ", eposta="", sebep="   "))
    assert t["sahip_adi"] == "Ayşe"
    assert t["eposta"] is None
    assert t["sebep"] is None
    assert set(t) == set(kural.ALANLAR)


def test_saat_dilimsiz_simdi_reddedilir():
    with pytest.raises(ValueError):
        kural.dogrula(gecerli(), datetime(2026, 12, 7, 12, 0))

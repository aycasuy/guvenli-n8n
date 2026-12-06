"""Sahte veri üreticisinin testleri.

Ana fikir: üretilen her vakayı randevu_kurallari ile doğrula. Geçerli dediğimiz
gerçekten geçerli mi, hatalı dediğimiz gerçekten o hata koduyla mı reddediliyor?
"""

import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest

import fake_data as fd
import randevu_kurallari as kural
from randevu_kurallari import Hata


def test_gecerli_ve_cift_vakalar_kurallara_uyar(simdi):
    for v in fd.vakalari_uret(50, 0, 1, simdi):
        kural.dogrula(v.veri, simdi)  # Hata fırlatmamalı


def test_hatali_vakalar_beklenen_kodla_reddedilir(simdi):
    hatalilar = [v for v in fd.vakalari_uret(5, 64, 1, simdi) if v.tur == "hatali"]
    assert len(hatalilar) == 64
    for v in hatalilar:
        with pytest.raises(Hata) as e:
            kural.dogrula(v.veri, simdi)
        assert e.value.kod == v.beklenen_hata, v.aciklama


def test_tum_hata_kodlari_en_az_bir_kez_uretilir(simdi):
    mutasyonlar = fd._hatali_mutasyonlar(simdi)
    uretilen = {v.beklenen_hata for v in fd.vakalari_uret(1, len(mutasyonlar), 1, simdi)
                if v.tur == "hatali"}
    sozlesmedeki = {"GECERSIZ_GOVDE", "EKSIK_ALAN", "BILINMEYEN_ALAN", "GECERSIZ_TIP",
                    "ALAN_COK_UZUN", "ALAN_COK_KISA", "GECERSIZ_KARAKTER", "GECERSIZ_TELEFON",
                    "GECERSIZ_EPOSTA", "GECERSIZ_TUR", "GECERSIZ_ZAMAN", "GECMIS_TARIH",
                    "COK_ILERI_TARIH", "MESAI_DISI", "SLOT_DISI", "KVKK_ONAY_YOK"}
    assert uretilen == sozlesmedeki


def test_gecerli_slotlar_tekil_ve_cift_vakalar_cakisir(simdi):
    vakalar = fd.vakalari_uret(50, 10, 7, simdi)
    gecerli_zamanlar = [v.veri["randevu_zamani"] for v in vakalar if v.tur == "gecerli"]
    assert len(gecerli_zamanlar) == len(set(gecerli_zamanlar)) == 50
    for v in vakalar:
        if v.tur == "cift":
            assert v.veri["randevu_zamani"] in gecerli_zamanlar
            assert (v.beklenen_durum, v.beklenen_hata) == (409, "SLOT_DOLU")


def test_hatali_vakalar_dolu_slotu_kullanmaz(simdi):
    vakalar = fd.vakalari_uret(50, 40, 3, simdi)
    dolu = {v.veri["randevu_zamani"] for v in vakalar if v.tur == "gecerli"}
    for v in vakalar:
        if v.tur == "hatali" and isinstance(v.veri, dict):
            assert v.veri.get("randevu_zamani") not in dolu, v.aciklama


def test_ayni_tohum_ayni_cikti(simdi):
    a = fd.vakalari_uret(20, 10, 99, simdi)
    b = fd.vakalari_uret(20, 10, 99, simdi)
    c = fd.vakalari_uret(20, 10, 100, simdi)
    assert a == b
    assert a != c


def test_cok_fazla_gecerli_istenirse_hata(simdi):
    with pytest.raises(ValueError):
        fd.vakalari_uret(10_000, 0, 1, simdi)


def test_eposta_turkce_karakter_ascii(simdi):
    for v in fd.vakalari_uret(50, 0, 5, simdi):
        e = v.veri["eposta"]
        if e is not None:
            assert e.isascii() and e.endswith("@ornek.test"), e


def test_eposta_yerel_turkce_i():
    assert fd._eposta_yerel("İrem Işık") == "irem.isik"
    assert fd._eposta_yerel("Ilgın Çağla") == "ilgin.cagla"


def test_json_utf8_gidis_donus(tmp_path, simdi):
    vakalar = fd.vakalari_uret(10, 32, 1, simdi)
    yol = tmp_path / "alt" / "vakalar.json"
    fd.vakalari_yaz(vakalar, yol)
    ham = yol.read_bytes()
    assert "Ş".encode("utf-8") in ham or "ş".encode("utf-8") in ham or "ı".encode("utf-8") in ham
    assert fd.vakalari_oku(yol) == vakalar


# --- SQL ---

def test_sql_metin_kacis():
    assert fd.sql_metin("O'Brien") == "'O''Brien'"
    assert fd.sql_metin("a\\'; DROP TABLE x; --") == "'a\\''; DROP TABLE x; --'"
    assert fd.sql_metin(None) == "NULL"
    assert fd.sql_metin(True) == "true"
    with pytest.raises(ValueError):
        fd.sql_metin("a\x00b")


def test_sql_uret_iptal_ve_yarin(simdi):
    sql = fd.sql_uret(30, 0.5, 1, simdi)
    satirlar = [s for s in sql.splitlines() if s.startswith("INSERT")]
    assert len(satirlar) == 30
    iptal = [s for s in sql.splitlines() if s.startswith("UPDATE")]
    assert len(iptal) == 1
    # yaklaşık yarısı iptal: 0 < iptal sayısı < 30
    assert 0 < iptal[0].count("+03:00") < 30
    assert "BEGIN;" in sql.splitlines() and sql.rstrip().endswith("COMMIT;")


def test_sql_iptal_orani_sinirlari(simdi):
    hicbiri = fd.sql_uret(20, 0.0, 1, simdi)
    assert not [s for s in hicbiri.splitlines() if s.startswith("UPDATE")]
    hepsi = fd.sql_uret(20, 1.0, 1, simdi)
    assert [s for s in hepsi.splitlines() if s.startswith("UPDATE")][0].count("+03:00") == 20
    with pytest.raises(ValueError):
        fd.sql_uret(5, 1.5, 1, simdi)


# --- gönderme güvenliği ---

@pytest.mark.parametrize("url, yerel", [
    ("http://localhost:5678/webhook/randevu", True),
    ("http://127.0.0.1:5678/x", True),
    ("http://127.8.9.10/x", True),
    ("http://[::1]:5678/x", True),
    ("http://example.com/x", False),
    ("http://localhost.example.com/x", False),
    ("http://127.0.0.1.nip.io/x", False),
    ("http://user@evil.com/x", False),
    ("http://localhost@evil.com/x", False),
    ("http://192.168.1.10/x", False),
    ("file:///etc/passwd", False),
    ("http:///x", False),
])
def test_yerel_adres_mi(url, yerel):
    assert fd.yerel_adres_mi(url) is yerel


def _cli(*args, env_ekle=None, cwd=None):
    import os
    env = {k: v for k, v in os.environ.items() if k != fd.TOKEN_ORTAM_DEGISKENI}
    env.update(env_ekle or {})
    betik = Path(fd.__file__)
    return subprocess.run([sys.executable, str(betik), *args], capture_output=True,
                          text=True, encoding="utf-8", env=env, cwd=cwd, timeout=60)


def test_cli_uzak_adresi_reddeder(tmp_path):
    r = _cli("gonder", "--girdi", str(tmp_path / "yok.json"), "--url", "http://example.com/x",
             env_ekle={fd.TOKEN_ORTAM_DEGISKENI: "gizli-deger-123"})
    assert r.returncode != 0
    assert "localhost" in r.stderr


def test_cli_tokensiz_calismaz(tmp_path):
    r = _cli("gonder", "--girdi", str(tmp_path / "yok.json"), "--url", "http://localhost:9/x")
    assert r.returncode != 0
    assert fd.TOKEN_ORTAM_DEGISKENI in r.stderr


def test_cli_token_ciktiya_sizmaz(tmp_path):
    yol = tmp_path / "v.json"
    fd.vakalari_yaz(fd.vakalari_uret(1, 1, 1, datetime.now(kural.ISTANBUL)), yol)
    # Port 9 (discard) kapalı: bağlantı hatası beklenir.
    r = _cli("gonder", "--girdi", str(yol), "--url", "http://127.0.0.1:9/x",
             env_ekle={fd.TOKEN_ORTAM_DEGISKENI: "gizli-deger-123"})
    assert r.returncode == 2
    assert "gizli-deger-123" not in r.stdout + r.stderr


@pytest.mark.parametrize("token", [
    "gizli-deger-1234567\n",      # dosyadan okununca sonda satır sonu
    "gizli deger 1234567890",      # boşluk
    "kisa",                        # çok kısa
    "gizli-değer-1234567890",      # ASCII dışı
])
def test_cli_gecersiz_token_reddedilir_ve_sizmaz(tmp_path, token):
    yol = tmp_path / "v.json"
    fd.vakalari_yaz(fd.vakalari_uret(1, 1, 1, datetime.now(kural.ISTANBUL)), yol)
    r = _cli("gonder", "--girdi", str(yol), "--url", "http://127.0.0.1:9/x",
             env_ekle={fd.TOKEN_ORTAM_DEGISKENI: token})
    assert r.returncode != 0
    assert "geçersiz" in r.stderr
    cikti = r.stdout + r.stderr
    assert token.strip() not in cikti
    assert "gizli" not in cikti and "Traceback" not in cikti


def test_gonder_dict_olmayan_ve_surrogate_veri_kodlanabilir():
    # ensure_ascii=True sayesinde tek başına vekil karakter bile JSON'a yazılabilir.
    v = fd.Vaka("hatali", 400, "GECERSIZ_KARAKTER", "x", {"hayvan_adi": "\ud800"})
    import json as _j
    assert "\\ud800" in _j.dumps(v.veri, ensure_ascii=True)


def test_sql_iptal_update_ile_yapilir(simdi):
    sql = fd.sql_uret(20, 1.0, 1, simdi)
    inserts = [s for s in sql.splitlines() if s.startswith("INSERT")]
    assert inserts and all("durum" not in s for s in inserts)
    assert "UPDATE klinik.randevular SET durum = 'iptal'" in sql


def test_cli_uret_ve_sql(tmp_path):
    r = _cli("uret", "--adet", "5", "--hatali", "3", "--cikti", str(tmp_path / "v.json"))
    assert r.returncode == 0, r.stderr
    assert len(json.loads((tmp_path / "v.json").read_text(encoding="utf-8"))) == 5 + 3 + 3
    r = _cli("sql", "--adet", "5", "--cikti", str(tmp_path / "s.sql"))
    assert r.returncode == 0, r.stderr
    r = _cli("uret", "--adet", "-1", "--cikti", str(tmp_path / "x.json"))
    assert r.returncode != 0

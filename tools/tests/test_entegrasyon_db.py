"""Python kuralları ile gerçek veritabanı kısıtları uyumlu mu?

Çalışan Docker Postgres'i gerektirir; varsayılan olarak atlanır.
Çalıştırmak (proje kökünde):  $env:ENTEGRASYON = "1"; .venv\\Scripts\\python -m pytest -m entegrasyon

Her şey tek bir transaction içinde yapılır ve sonunda ROLLBACK edilir: tabloya kalıcı
hiçbir şey yazılmaz. Bağlantı, n8n akışlarının kullanacağı en az yetkili klinik_app
rolüyle, ağ üzerinden (-h postgres) yapılır.
"""

import os
import re
import subprocess
from datetime import datetime
from pathlib import Path

import pytest

import fake_data as fd
import randevu_kurallari as kural

pytestmark = [
    pytest.mark.entegrasyon,
    pytest.mark.skipif(os.environ.get("ENTEGRASYON") != "1", reason="ENTEGRASYON=1 değil"),
]

KOK = Path(__file__).resolve().parents[2]


def _env_degeri(anahtar: str) -> str:
    for satir in (KOK / ".env").read_text(encoding="utf-8").splitlines():
        if satir.startswith(anahtar + "="):  # str.startswith büyük/küçük harf duyarlı
            return satir.split("=", 1)[1]
    raise KeyError(anahtar)


def _psql(sql: str) -> str:
    env = dict(os.environ, PGPASSWORD=_env_degeri("KLINIK_DB_PASSWORD"))
    r = subprocess.run(
        ["docker", "compose", "exec", "-T", "-e", "PGPASSWORD", "postgres",
         "psql", "-h", "postgres", "-U", _env_degeri("KLINIK_DB_USER"),
         "-d", _env_degeri("POSTGRES_DB"), "-v", "ON_ERROR_STOP=0", "-q", "-At"],
        input=sql, capture_output=True, text=True, encoding="utf-8", cwd=KOK, env=env, timeout=120,
    )
    return r.stdout + r.stderr


def _insert(etiket: str, veri: dict) -> str:
    sutunlar = list(kural.ALANLAR)
    degerler = ", ".join(fd.sql_metin(veri[s]) for s in sutunlar)
    # Her satır kendi savepoint'inde: biri hata verse de diğerleri denenir.
    # Sonuç psql'in :ERROR değişkeniyle stdout'a yazılır. stderr'i ayrıca okumak
    # sıralamayı kaybettirir (hatalar hangi satıra ait belli olmaz).
    return (f"SAVEPOINT s;\n"
            f"INSERT INTO klinik.randevular ({', '.join(sutunlar)}) VALUES ({degerler});\n"
            f"\\if :ERROR\n\\echo SONUC {etiket} HATA :LAST_ERROR_MESSAGE\nROLLBACK TO SAVEPOINT s;\n"
            f"\\else\n\\echo SONUC {etiket} OK\nRELEASE SAVEPOINT s;\n\\endif\n")


def _sonuclar(cikti: str) -> dict[str, str]:
    """etiket → 'OK' ya da 'HATA <mesaj>'."""
    sonuc = {}
    for satir in cikti.splitlines():
        if satir.startswith("SONUC "):
            _, etiket, durum = satir.split(" ", 2)
            sonuc[etiket] = durum
    return sonuc


def test_python_gecerli_dedigi_her_seyi_db_kabul_eder_ve_cifti_reddeder():
    simdi = datetime.now(kural.ISTANBUL)
    vakalar = fd.vakalari_uret(80, 0, 2026, simdi)
    sql = ["BEGIN;", "SET LOCAL statement_timeout = '30s';",
           # Tabloda zaten aktif randevu varsa slotlar çakışabilir. Testi atlamak yerine
           # (haftalarca sessizce atlanabilirdi) mevcutları bu transaction içinde iptal et;
           # sondaki ROLLBACK bunu da geri alır.
           "UPDATE klinik.randevular SET durum = 'iptal' WHERE durum = 'aktif';"]
    for i, v in enumerate(vakalar):
        kural.dogrula(v.veri, simdi)
        sql.append(_insert(f"{v.tur}-{i}", kural.temizle(v.veri)))
    sql.append("ROLLBACK;")
    cikti = _psql("\n".join(sql))

    sonuc = _sonuclar(cikti)
    assert len(sonuc) == len(vakalar), cikti[:2000]
    for etiket, durum in sonuc.items():
        if etiket.startswith("gecerli"):
            assert durum == "OK", f"{etiket}: {durum}"
        else:  # cift
            assert "randevular_aktif_slot_tekil" in durum, f"{etiket}: {durum}"


def test_sinir_degerler_db_ile_uyumlu():
    """Python'un kabul ettiği en uç değerler DB'de de kabul edilmeli."""
    simdi = datetime.now(kural.ISTANBUL)
    taban = fd.vakalari_uret(6, 0, 11, simdi)
    uclar = [
        {"sahip_adi": "Ş" * 60, "hayvan_adi": "ı" * 40, "sebep": "ğ" * 200},
        {"eposta": "a" * 244 + "@ornek.tst"},
        {"sahip_adi": "  Ali  ", "eposta": "", "sebep": "   "},  # temizle sonrası
        {"sahip_adi": "O'Brien \\ \"x\"", "hayvan_adi": "😺 Pati"},
        {"hayvan_turu": "diger", "eposta": None, "sebep": None},
        {"sahip_adi": "Zeynep Kaya"},  # bölünmez boşluk
    ]
    sql = ["BEGIN;", "UPDATE klinik.randevular SET durum = 'iptal' WHERE durum = 'aktif';"]
    for i, (v, degisiklik) in enumerate(zip(taban, uclar)):
        veri = {**v.veri, **degisiklik}
        kural.dogrula(veri, simdi)
        sql.append(_insert(f"uc-{i}", kural.temizle(veri)))
    sql.append("ROLLBACK;")
    sonuc = _sonuclar(_psql("\n".join(sql)))
    assert len(sonuc) == len(uclar) and all(d == "OK" for d in sonuc.values()), sonuc


def test_python_kabul_ettigi_her_zaman_yazimini_db_de_kabul_eder():
    """Bağımsız incelemede bulunan hata: fromisoformat'ın kabul edip Postgres'in
    reddettiği yazımlar. Python'un geçerli dediği her yazım DB'den geçmeli."""
    simdi = datetime.now(kural.ISTANBUL)
    taban = fd.vakalari_uret(1, 0, 3, simdi)[0].veri
    gun = datetime.fromisoformat(taban["randevu_zamani"])
    utc = gun.astimezone(kural.timezone.utc)
    adaylar = [
        gun.isoformat(),
        utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        utc.strftime("%Y-%m-%dT%H:%M:%S+00:00"),
        utc.strftime("%Y-%m-%dT%H:%M:%S.000000Z"),
        gun.strftime("%Y-%m-%dT%H:%M:%S.0+03:00"),
        gun.astimezone(kural.timezone(kural.timedelta(hours=-5))).isoformat(),
        gun.astimezone(kural.timezone(kural.timedelta(hours=5, minutes=30))).isoformat(),
        "{}-W{:02d}-{}T{}+03:00".format(*gun.isocalendar(), gun.strftime("%H:%M:%S")),
        gun.strftime("%Y-%m-%dT%H:%M:%S,000+03:00"),
        gun.strftime("%Y%m%dT%H%M%S+0300"),
        gun.strftime("%Y-%m-%d %H:%M:%S+03:00"),
    ]
    sql = ["BEGIN;", "UPDATE klinik.randevular SET durum = 'iptal' WHERE durum = 'aktif';"]
    kabul = []
    for i, z in enumerate(adaylar):
        veri = {**taban, "randevu_zamani": z}
        try:
            kural.dogrula(veri, simdi)
        except kural.Hata:
            continue
        kabul.append(z)
        # Her aday aynı slot: birini ekle, sonucu al, geri al.
        sql.append(_insert(f"zaman-{i}", kural.temizle(veri)).replace(
            "RELEASE SAVEPOINT s;", "ROLLBACK TO SAVEPOINT s;"))
        # Ham (temizlenmemiş) yazımı da dene: n8n normalleştirmeyi unutursa ne olur?
        ham = kural.temizle(veri)
        ham["randevu_zamani"] = z
        sql.append(_insert(f"ham-{i}", ham).replace("RELEASE SAVEPOINT s;", "ROLLBACK TO SAVEPOINT s;"))
    sql.append("ROLLBACK;")
    assert len(kabul) >= 6, kabul  # en az standart yazımlar kabul edilmeli
    sonuc = _sonuclar(_psql("\n".join(sql)))
    assert len(sonuc) == 2 * len(kabul), sonuc
    assert all(d == "OK" for d in sonuc.values()), sonuc


def test_seed_sql_calisir_ve_geri_alinir():
    simdi = datetime.now(kural.ISTANBUL)
    seed = fd.sql_uret(20, 0.3, 5, simdi).replace("COMMIT;", "")
    seed = seed.replace("BEGIN;", "BEGIN;\nUPDATE klinik.randevular SET durum = 'iptal' WHERE durum = 'aktif';", 1)
    cikti = _psql(seed + "\\echo SAYI\nSELECT count(*), count(*) FILTER (WHERE durum='iptal') "
                         "FROM klinik.randevular;\nROLLBACK;\n")
    assert "ERROR" not in cikti, cikti[:2000]
    m = re.search(r"SAYI\n(\d+)\|(\d+)", cikti)
    assert m and int(m.group(1)) >= 20 and int(m.group(2)) >= 1, cikti[:2000]


def _akis_sorgusu(veri: dict) -> str:
    """Akış 1'deki Postgres sorgusunu, $1..$8 yerine SQL metni koyarak döner."""
    import json
    akis = json.loads((KOK / "n8n" / "akis1_randevu.json").read_text(encoding="utf-8"))
    [db] = [n for n in akis["nodes"] if n["name"] == "Randevu Kaydet"]
    sorgu = db["parameters"]["query"]
    for i, alan in reversed(list(enumerate(kural.ALANLAR, 1))):  # $8'den başla: $1, $10'u bozmasın
        sorgu = sorgu.replace(f"${i}", fd.sql_metin(veri[alan]))
    return sorgu


def test_akis_sorgusu_randevu_ve_bildirimi_birlikte_yazar():
    simdi = datetime.now(kural.ISTANBUL)
    [vaka] = fd.vakalari_uret(1, 0, 7, simdi)[:1]
    veri = kural.temizle(vaka.veri)
    sorgu = _akis_sorgusu(veri)
    sql = ["BEGIN;", "UPDATE klinik.randevular SET durum = 'iptal' WHERE durum = 'aktif';",
           "\\echo SONUC ilk", sorgu,
           "\\echo SONUC ikinci", sorgu,  # aynı slot: hiçbir şey yazılmamalı
           "SELECT 'SAYI ' || count(*) FROM klinik.bildirimler b JOIN klinik.randevular r ON r.id = b.randevu_id"
           f" WHERE r.durum = 'aktif' AND r.telefon = {fd.sql_metin(veri['telefon'])}"
           f" AND r.randevu_zamani = {fd.sql_metin(veri['randevu_zamani'])}::timestamptz;",
           "SELECT 'MESAJ ' || mesaj FROM klinik.bildirimler ORDER BY id DESC LIMIT 1;",
           "ROLLBACK;"]
    cikti = _psql("\n".join(sql))
    satirlar = cikti.splitlines()
    ilk = satirlar[satirlar.index("SONUC ilk") + 1]
    assert re.fullmatch(r"[0-9a-f-]{36}", ilk), cikti           # takip kodu döndü
    ikinci_sonrasi = satirlar[satirlar.index("SONUC ikinci") + 1]
    assert ikinci_sonrasi.startswith("SAYI "), cikti            # ikinci komut satır döndürmedi
    assert "SAYI 1" in satirlar, cikti                           # tam bir bildirim
    mesaj = next(s for s in satirlar if s.startswith("MESAJ "))
    assert veri["telefon"] not in mesaj and veri["sahip_adi"] not in mesaj
    assert not veri["eposta"] or veri["eposta"] not in mesaj

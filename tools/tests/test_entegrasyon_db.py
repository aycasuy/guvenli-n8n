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
    """SQL'i klinik_app rolüyle çalıştırır. klinik_app randevu durumunu değiştiremez; testlerin
    hazırlık amaçlı "UPDATE klinik.randevular SET durum" komutları yönetici olarak çalışır."""
    # Hemen ardından hatası okunan (\\if :ERROR) komuttan sonra SET ROLE eklenmez: :ERROR değişirdi.
    sql = re.sub(r"UPDATE klinik\.randevular SET durum [^;]*;(?!\n\\if)", r"RESET ROLE;\n\g<0>\nSET ROLE klinik_app;", sql)
    sql = re.sub(r"UPDATE klinik\.randevular SET durum [^;]*;(?=\n\\if)", r"RESET ROLE;\n\g<0>", sql)
    return _psql_yonetici("SET ROLE klinik_app;\n" + sql)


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
    assert re.fullmatch(r"[2-9A-HJ-NP-Z]{6}\|f", ilk), cikti   # randevu kodu döndü, sınır dolu değil
    ikinci = satirlar[satirlar.index("SONUC ikinci") + 1]
    assert ikinci == "|f", cikti                                 # yazılmadı, sınır değil: SLOT_DOLU
    assert "SAYI 1" in satirlar, cikti                           # tam bir bildirim
    mesaj = next(s for s in satirlar if s.startswith("MESAJ "))
    assert veri["telefon"] not in mesaj and veri["sahip_adi"] not in mesaj
    assert not veri["eposta"] or veri["eposta"] not in mesaj


def test_telefon_basina_en_fazla_uc_aktif_randevu():
    simdi = datetime.now(kural.ISTANBUL)
    vakalar = [kural.temizle(v.veri) for v in fd.vakalari_uret(6, 0, 11, simdi)[:6]]
    zamanlar = sorted({v["randevu_zamani"] for v in vakalar})
    assert len(zamanlar) >= 5, "farklı 5 slot gerekli"
    tel = "+905990009999"
    vakalar = [{**v, "telefon": tel, "randevu_zamani": z} for v, z in zip(vakalar, zamanlar)]
    sql = ["BEGIN;", "UPDATE klinik.randevular SET durum = 'iptal' WHERE durum = 'aktif';",
           # Geçmişteki aktif randevu sayılmaz; sınır sadece gelecek randevular için. (Geçmiş kaydı
           # yönetici ekler: klinik_app geçmişe randevu yazamaz.)
           "RESET ROLE;",
           "INSERT INTO klinik.randevular (sahip_adi, telefon, hayvan_adi, hayvan_turu, randevu_zamani,"
           f" kvkk_onay) VALUES ('Test Kisi', '{tel}', 'Pamuk', 'kedi', '2026-01-05 10:00+03', true);", "SET ROLE klinik_app;"]
    for i, v in enumerate(vakalar[:3]):
        sql.append(_insert(f"r{i}", v))
    sql.append(_insert("dorduncu", vakalar[3]))
    sql += ["\\echo AKIS_SONUCU", _akis_sorgusu(vakalar[4])]
    # İptal edilince yer açılır; iptal edileni tekrar aktif yapmak da sınıra takılır (UPDATE OF durum).
    sql += [f"UPDATE klinik.randevular SET durum = 'iptal' WHERE telefon = '{tel}' AND randevu_zamani = "
            f"{fd.sql_metin(zamanlar[0])}::timestamptz;",
            _insert("iptal_sonrasi", vakalar[4]),
            f"UPDATE klinik.randevular SET durum = 'aktif' WHERE telefon = '{tel}' AND randevu_zamani = "
            f"{fd.sql_metin(zamanlar[0])}::timestamptz;",
            "\\if :ERROR\n\\echo SONUC geri_alma HATA :LAST_ERROR_MESSAGE\n\\else\n\\echo SONUC geri_alma OK\n\\endif",
            "ROLLBACK;"]
    cikti = _psql("\n".join(sql))
    s = _sonuclar(cikti)
    assert [s["r0"], s["r1"], s["r2"]] == ["OK"] * 3, cikti
    assert s["dorduncu"] == "HATA COK_RANDEVU", cikti            # tetikleyici, kişisel veri yok
    satirlar = cikti.splitlines()
    assert satirlar[satirlar.index("AKIS_SONUCU") + 1] == "|t", cikti   # Akış 1: 409 COK_RANDEVU
    assert s["iptal_sonrasi"] == "OK", cikti                     # biri iptal edilince yer açılır
    assert s["geri_alma"] == "HATA COK_RANDEVU", cikti


# --- Akış 2 (hatırlatma) sorguları -------------------------------------------------------
# Sorgular now() kullanır; test sabit bir "şimdi" koyar (2027-03-01 Pazartesi 09:00), böylece
# her gün aynı sonucu verir. Senaryo, akışın n8n'de yapacağı adımları sırayla taklit eder.
_AKIS2_SIMDI = "'2027-03-01 09:00:00+03'::timestamptz"


def _akis2_sorgulari() -> dict[str, str]:
    import json
    akis = json.loads((KOK / "n8n" / "akis2_hatirlatma.json").read_text(encoding="utf-8"))
    return {n["name"]: n["parameters"]["query"].replace("now()", _AKIS2_SIMDI)
            for n in akis["nodes"] if n["type"] == "n8n-nodes-base.postgres"}


def _randevu(telefon: str, eposta: str | None, zaman: str) -> str:
    return (f"INSERT INTO klinik.randevular (sahip_adi, telefon, eposta, hayvan_adi, hayvan_turu, "
            f"randevu_zamani, kvkk_onay) VALUES ('Test Kisi', '{telefon}', {fd.sql_metin(eposta)}, "
            f"'bit.ly/x Pamuk', 'kedi', '{zaman}', true);")


def _bolum(cikti: str, ad: str) -> list[str]:
    """'ADIM <ad>' satırından sonraki, bir sonraki ADIM/DURUM satırına kadarki satırlar."""
    satirlar = cikti.splitlines()
    i = satirlar.index(f"ADIM {ad}") + 1
    sonuc = []
    while i < len(satirlar) and not satirlar[i].startswith(("ADIM ", "DURUM ")):
        if satirlar[i]:
            sonuc.append(satirlar[i])
        i += 1
    return sonuc


def test_akis2_hatirlatma_durum_makinesi():
    q = _akis2_sorgulari()
    bildirim = lambda tel, kanal: (f"(SELECT b.id FROM klinik.bildirimler b JOIN klinik.randevular r "
                                   f"ON r.id = b.randevu_id WHERE r.telefon = '{tel}' AND b.kanal = '{kanal}')")
    adim = lambda ad, sorgu, tel=None, kanal="sms": (
        f"\\echo ADIM {ad}\n" + (sorgu.replace("$1", bildirim(tel, kanal)) if tel else sorgu))
    durumlar = ("SELECT 'DURUM ' || string_agg(right(r.telefon, 4) || ':' || b.kanal || ':' || b.durum, ',' "
                "ORDER BY r.telefon, b.kanal) FROM klinik.bildirimler b JOIN klinik.randevular r "
                "ON r.id = b.randevu_id WHERE r.telefon LIKE '+90599%' AND b.tur = 'hatirlatma';")
    sql = [
        "BEGIN;",
        # Var olan aktif randevular sonucu etkilemesin (hepsi ROLLBACK ile geri gelir).
        "UPDATE klinik.randevular SET durum = 'iptal' WHERE durum = 'aktif';",
        _randevu("+905990000001", "a@ornek.test", "2027-03-02 10:00+03"),   # normal
        _randevu("+905990010000", "b@ornek.test", "2027-03-02 10:30+03"),   # SMS kesintisi, e-posta var
        _randevu("+905990020000", None, "2027-03-02 11:00+03"),             # SMS kesintisi, e-posta yok
        _randevu("+905990000004", "d@ornek.test", "2027-03-02 11:30+03"),   # oluşturmadan önce iptal
        "UPDATE klinik.randevular SET durum = 'iptal' WHERE telefon = '+905990000004';",
        _randevu("+905990000005", "e@ornek.test", "2027-03-03 10:00+03"),   # öbür gün
        _randevu("+905990000006", "f@ornek.test", "2027-03-01 15:00+03"),   # bugün, daha sonra (kaçırılmış)
        _randevu("+905990000007", "g@ornek.test", "2027-03-02 09:00+03"),   # yarın ilk slot (sınır)
        _randevu("+905990000008", "h@ornek.test", "2027-03-02 17:30+03"),   # yarın son slot (sınır)
        _randevu("+905990000009", "i@ornek.test", "2027-03-02 12:00+03"),   # oluştuktan sonra iptal
        _randevu("+905990000010", "j@ornek.test", "2027-03-01 09:00+03"),   # saati geldi (geçmiş)
        # Önceki günlerden kalmış "bekliyor" satırlar: saati geçmiş (0010) ve öbür güne ait (0005)
        # hiçbir zaman sahiplenilmemeli.
        "INSERT INTO klinik.bildirimler (randevu_id, tur, kanal) SELECT id, 'hatirlatma', 'sms' "
        "FROM klinik.randevular WHERE telefon IN ('+905990000010', '+905990000005');",
        adim("olustur", q["Hatirlatmalari Olustur"]),
        "UPDATE klinik.randevular SET durum = 'iptal' WHERE telefon = '+905990000009';",
        durumlar,
        adim("sms_al", q["Gonderilecek SMSler"]),
        # Aynı anda ikinci bir çalıştırma (ya da gönderimden sonra çöken bir çalıştırmanın tekrarı)
        # sahiplenilmiş satırları ALAMAZ.
        adim("sms_al_ikinci", q["Gonderilecek SMSler"]),
        # Sahiplenilmemiş satır işaretlenemez (yanlış id ile bile).
        adim("sahipsiz_isaret", q["SMS Gonderildi"], "+905990000010"),
        adim("sms_ok1", q["SMS Gonderildi"], "+905990000001"),
        adim("sms_ok6", q["SMS Gonderildi"], "+905990000006"),
        adim("sms_ok7", q["SMS Gonderildi"], "+905990000007"),
        adim("sms_ok8", q["SMS Gonderildi"], "+905990000008"),
        adim("sms_hata_b", q["SMS Hatasi + E-posta Yedegi"], "+905990010000"),
        adim("sms_hata_c", q["SMS Hatasi + E-posta Yedegi"], "+905990020000"),
        durumlar,
        adim("eposta_al", q["Gonderilecek E-postalar"]),
        adim("eposta_ok_b", q["E-posta Gonderildi"], "+905990010000", "eposta"),
        # --- Tekrar çalıştırma: hiçbir şey yeniden gönderilmemeli ---
        adim("tekrar_olustur", q["Hatirlatmalari Olustur"]),
        adim("tekrar_sms", q["Gonderilecek SMSler"]),
        adim("tekrar_eposta", q["Gonderilecek E-postalar"]),
        # Gönderilmiş satır "hata"ya çekilemez, yedek e-posta da açılamaz.
        adim("gonderilmis_hata", q["SMS Hatasi + E-posta Yedegi"], "+905990000001"),
        adim("gonderilmis_epostahata", q["E-posta Hatasi"], "+905990010000", "eposta"),
        durumlar,
        "ROLLBACK;",
    ]
    cikti = _psql("\n".join(sql))
    assert "ERROR" not in cikti, cikti
    durum = [s[len("DURUM "):] for s in cikti.splitlines() if s.startswith("DURUM ")]
    # Oluşturma: şimdiden yarının sonuna kadarki aktif randevular (0001, 0006-0009, iki kesinti).
    # 0004 iptal, 0005 ve 0010 satırlarını test elle ekledi.
    assert durum[0] == ("0001:sms:bekliyor,0005:sms:bekliyor,0006:sms:bekliyor,0007:sms:bekliyor,"
                        "0008:sms:bekliyor,0009:sms:bekliyor,0010:sms:bekliyor,"
                        "0000:sms:bekliyor,0000:sms:bekliyor"), cikti
    sms = [s.split("|") for s in _bolum(cikti, "sms_al")]
    # Sahiplenme sırası id'ye göre; INSERT ... SELECT sırası garanti olmadığından kümeye bakılır.
    assert sorted(alici for _, alici, _ in sms) == ["+905990000001", "+905990000006", "+905990000007",
                                                   "+905990000008", "+905990010000", "+905990020000"], cikti
    for _, _, mesaj in sms:
        assert re.fullmatch(r"Hatırlatma: 0[12]\.03\.2027 saat [0-9]{2}:[0-9]{2} veteriner randevunuz var\. "
                            r"Kod: [2-9A-HJ-NP-Z]{6}", mesaj), cikti
        assert "Pamuk" not in mesaj and "bit.ly" not in mesaj and "Test Kisi" not in mesaj
    assert _bolum(cikti, "sms_al_ikinci") == [], cikti
    # SMS sonrası: kesintide e-postası olan için e-posta yedeği oluştu, olmayan için oluşmadı.
    # Sahiplenilmemiş 0010 "gonderildi" yapılamadı; iptal edilen 0009 hiç alınmadı.
    assert durum[1] == ("0001:sms:gonderildi,0005:sms:bekliyor,0006:sms:gonderildi,0007:sms:gonderildi,"
                        "0008:sms:gonderildi,0009:sms:bekliyor,0010:sms:bekliyor,"
                        "0000:eposta:bekliyor,0000:sms:hata,0000:sms:hata"), cikti
    assert [s.split("|")[1] for s in _bolum(cikti, "eposta_al")] == ["b@ornek.test"], cikti
    assert _bolum(cikti, "tekrar_sms") == [] and _bolum(cikti, "tekrar_eposta") == [], cikti
    assert durum[2] == ("0001:sms:gonderildi,0005:sms:bekliyor,0006:sms:gonderildi,0007:sms:gonderildi,"
                        "0008:sms:gonderildi,0009:sms:bekliyor,0010:sms:bekliyor,"
                        "0000:eposta:gonderildi,0000:sms:hata,0000:sms:hata"), cikti


# --- Akış 4 (Gmail) ve alıcı izin listesi -------------------------------------------------

def _psql_yonetici(sql: str) -> str:
    """İzin listesine klinik_app yazamaz: liste yönetici olarak hazırlanır, sonra SET ROLE."""
    r = subprocess.run(
        ["docker", "compose", "exec", "-T", "postgres", "sh", "-c",
         'psql -q -At -v ON_ERROR_STOP=0 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'],
        input=sql, capture_output=True, text=True, encoding="utf-8", cwd=KOK, timeout=60)
    return r.stdout + r.stderr


def test_gercek_eposta_sadece_izinli_adrese():
    import json
    akis4 = json.loads((KOK / "n8n" / "akis4_gmail.json").read_text(encoding="utf-8"))
    q4 = {n["name"]: n["parameters"].get("query") for n in akis4["nodes"]}
    q2 = _akis2_sorgulari()["Gonderilecek E-postalar"].replace(_AKIS2_SIMDI, "now()")
    simdi = datetime.now(kural.ISTANBUL)
    vakalar = [kural.temizle(v.veri) for v in fd.vakalari_uret(8, 0, 21, simdi)]
    benzersiz = list({v["randevu_zamani"]: v for v in vakalar}.values())[:3]
    assert len(benzersiz) == 3
    adresler = ["Izinli@Ornek.test", "yabanci@ornek.test", None]  # büyük harf: eşleşme duyarsız
    sql = ["BEGIN;", "UPDATE klinik.randevular SET durum = 'iptal' WHERE durum = 'aktif';",
           "DELETE FROM klinik.bildirimler WHERE kanal = 'eposta';", "DELETE FROM klinik.eposta_izinli;",
           "INSERT INTO klinik.eposta_izinli (eposta) VALUES ('izinli@ornek.test');",
           "SET LOCAL ROLE klinik_app;"]
    for i, (v, e) in enumerate(zip(benzersiz, adresler)):
        sql.append(_akis_sorgusu({**v, "eposta": e, "telefon": f"+90599111000{i}"}))
    sql += ["\\echo ADIM onaylar",
            "SELECT lower(r.eposta), b.mesaj FROM klinik.bildirimler b JOIN klinik.randevular r "
            "ON r.id = b.randevu_id WHERE b.tur = 'onay';",
            # Yabancı adrese elle onay satırı açılsa bile Akış 4 almaz.
            "INSERT INTO klinik.bildirimler (randevu_id, tur, kanal) SELECT id, 'onay', 'eposta' "
            "FROM klinik.randevular WHERE eposta = 'yabanci@ornek.test' AND durum = 'aktif';",
            "\\echo ADIM akis2", q2,
            "\\echo ADIM akis4", q4["Bekleyen Gercek E-postalar"],
            "\\echo ADIM akis4_tekrar", q4["Bekleyen Gercek E-postalar"],
            # Tavanlar (testte 1'e indirilir): bir gönderim sayılınca yeni e-posta alınmaz.
            "RESET ROLE;",
            "INSERT INTO klinik.bildirimler (randevu_id, tur, kanal) SELECT id, 'hatirlatma', 'eposta' "
            "FROM klinik.randevular WHERE lower(eposta) = 'izinli@ornek.test' AND durum = 'aktif';",
            "\\echo ADIM tavan", q4["Bekleyen Gercek E-postalar"].replace("<= 50\n", "<= 1\n"),
            "\\echo ADIM kisi_tavani", q4["Bekleyen Gercek E-postalar"].replace("<= 5\n", "<= 1\n"),
            "\\echo ADIM tavansiz", q4["Bekleyen Gercek E-postalar"], "ROLLBACK;"]
    cikti = _psql_yonetici("\n".join(sql))
    assert "ERROR" not in cikti, cikti
    [onay] = _bolum(cikti, "onaylar")
    assert re.fullmatch(r"izinli@ornek\.test\|Veteriner randevunuz alındı: \d\d\.\d\d\.\d{4} saat \d\d:\d\d\. "
                        r"Kod: [2-9A-HJ-NP-Z]{6}\. Bu randevuyu siz almadıysanız bu mesajı dikkate almayın\.",
                        onay), cikti
    assert _bolum(cikti, "akis2") == [], cikti
    [satir] = _bolum(cikti, "akis4")
    assert satir.split("|")[1].lower() == "izinli@ornek.test" and satir.split("|")[2] == "onay", cikti
    assert _bolum(cikti, "akis4_tekrar") == [], cikti
    assert _bolum(cikti, "tavan") == [], cikti
    assert _bolum(cikti, "kisi_tavani") == [], cikti
    assert len(_bolum(cikti, "tavansiz")) == 1, cikti  # aynı satır, tavan dolmamışken alınır


def test_izinli_adrese_benzeyenler_izinli_degil():
    benzer = ["izinli+x@ornek.test", "iz.inli@ornek.test", "izinli@ornek.test.kotu.test", "xizinli@ornek.test",
              "\u0456zinli@ornek.test", "\u0130zinli@ornek.test", "izinl\u0130@ornek.test", "izinli@ornek.test\u0130", "izinli\u200b@ornek.test", "izinli@ornek.test,kurban@ornek.test", "%", "", None]
    sql = ["BEGIN;", "INSERT INTO klinik.eposta_izinli (eposta) VALUES ('izinli@ornek.test');",
           "SET LOCAL ROLE klinik_app;",
           *(f"SELECT klinik.eposta_izinli_mi({fd.sql_metin(a)});" for a in ["IZINLI@ornek.test", *benzer]), "ROLLBACK;"]
    assert _psql_yonetici("\n".join(sql)).split() == ["t"] + ["f"] * len(benzer)


def test_eposta_tavanlari_yigilma_varken_asilmaz():
    """Bağımsız saldırı testinde bulundu: 60 bekleyen e-postanın 60'ı tek turda alınıyordu."""
    import json
    akis4 = json.loads((KOK / "n8n" / "akis4_gmail.json").read_text(encoding="utf-8"))
    [q] = [n["parameters"]["query"] for n in akis4["nodes"] if n["name"] == "Bekleyen Gercek E-postalar"]

    def turlar(sorgu: str, kisi: int, tur: int) -> list[int]:
        sql = f"""BEGIN;
UPDATE klinik.randevular SET durum = 'iptal' WHERE durum = 'aktif';
DELETE FROM klinik.bildirimler WHERE kanal = 'eposta';
INSERT INTO klinik.eposta_izinli (eposta) SELECT 'sel' || k || '@ornek.test' FROM generate_series(0, {kisi - 1}) k;
INSERT INTO klinik.randevular (sahip_adi, telefon, eposta, hayvan_adi, hayvan_turu, randevu_zamani, kvkk_onay)
SELECT 'Test Kisi', '+90599020' || lpad(i::text, 4, '0'), 'sel' || (i % {kisi}) || '@ornek.test', 'Pamuk', 'kedi',
  (date_trunc('week', now() AT TIME ZONE 'Europe/Istanbul') + interval '7 day' * (1 + i / 10)
   + interval '10 hour' + (i % 10) * interval '30 minute') AT TIME ZONE 'Europe/Istanbul', true
FROM generate_series(0, 59) i;
INSERT INTO klinik.bildirimler (randevu_id, tur, kanal)
SELECT id, 'onay', 'eposta' FROM klinik.randevular WHERE eposta LIKE 'sel%@ornek.test';
SET LOCAL ROLE klinik_app;
""" + "\n".join(f"\\echo ADIM t{i}\n{sorgu}" for i in range(tur)) + "\nROLLBACK;"
        cikti = _psql_yonetici(sql)
        assert "ERROR" not in cikti, cikti
        return [len(_bolum(cikti, f"t{i}")) for i in range(tur)]

    assert turlar(q, 1, 3) == [5, 0, 0]                                  # tek kişi: en fazla 5
    assert turlar(q, 3, 5) == [5, 5, 5, 0, 0]                            # 3 kişi: tur başına 5, toplam 15
    assert turlar(q.replace("<= 50\n", "<= 7\n"), 3, 3) == [5, 2, 0]     # genel tavan tur ortasında dolar


@pytest.mark.parametrize("yalitim", ["READ COMMITTED", "REPEATABLE READ"])
def test_eposta_tavani_ust_uste_binen_iki_turda_asilmaz(yalitim):
    """Saldırı testinde bulundu: ilk tur bitmeden başlayan ikinci tur, ilkinin gönderimlerini göremiyordu.
    Veri gerçekten kaydedilmeli; canlı Akış 4 görmesin diye geçici bir veritabanı kullanılır."""
    import json
    import threading
    akis4 = json.loads((KOK / "n8n" / "akis4_gmail.json").read_text(encoding="utf-8"))
    [q] = [n["parameters"]["query"] for n in akis4["nodes"] if n["name"] == "Bekleyen Gercek E-postalar"]
    db = f"klinik_test_{os.getpid()}"

    def calistir(komut: str, girdi: str = "") -> str:
        r = subprocess.run(["docker", "compose", "exec", "-T", "postgres", "sh", "-c", komut], input=girdi,
                           capture_output=True, text=True, encoding="utf-8", cwd=KOK, timeout=60)
        return r.stdout + r.stderr

    baglan = f'psql -q -At -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d {db}'
    ekle = """INSERT INTO klinik.randevular (sahip_adi, telefon, eposta, hayvan_adi, hayvan_turu, randevu_zamani, kvkk_onay)
SELECT 'Test Kisi', '+90599020' || lpad(i::text, 4, '0'), 'sel@ornek.test', 'Pamuk', 'kedi',
  (date_trunc('week', now() AT TIME ZONE 'Europe/Istanbul') + interval '7 day' * (1 + i / 10)
   + interval '10 hour' + (i % 10) * interval '30 minute') AT TIME ZONE 'Europe/Istanbul', true
FROM generate_series({0}, {1}) i;
INSERT INTO klinik.bildirimler (randevu_id, tur, kanal) SELECT id, 'onay', 'eposta' FROM klinik.randevular r
WHERE NOT EXISTS (SELECT 1 FROM klinik.bildirimler b WHERE b.randevu_id = r.id);"""
    try:
        cikti = calistir(f'createdb -U "$POSTGRES_USER" {db} && pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" '
                         f'--schema-only -n klinik | {baglan}')
        assert "ERROR" not in cikti, cikti
        cikti = calistir(baglan, "INSERT INTO klinik.eposta_kilit VALUES (true); INSERT INTO klinik.eposta_izinli (eposta) VALUES ('sel@ornek.test');" + ekle.format(0, 7))
        assert "ERROR" not in cikti, cikti
        ilk: list[str] = []
        t = threading.Thread(target=lambda: ilk.append(calistir(
            baglan, f"BEGIN ISOLATION LEVEL {yalitim}; SET LOCAL ROLE klinik_app;\n{q}\nSELECT pg_sleep(4); COMMIT;")))
        t.start()
        # İlk tur satırları sahiplenip beklerken yeni e-postalar gelir ve ikinci tur başlar.
        for _ in range(30):
            if "1" in calistir(baglan, "SELECT count(*) FROM pg_stat_activity WHERE wait_event = 'PgSleep' "
                                       "AND datname = current_database();"):
                break
        else:
            raise AssertionError("ilk tur beklemeye geçmedi")
        ikinci = calistir(baglan, ekle.format(8, 15) + f"\nBEGIN ISOLATION LEVEL {yalitim}; SET LOCAL ROLE klinik_app;\n{q}\nCOMMIT;")
        t.join()
        assert ilk[0].count("sel@ornek.test") == 5, ilk
        assert ikinci.count("sel@ornek.test") == 0, ikinci
        # REPEATABLE READ eski görüntüyle sayacağı için hata verip durmalı (e-posta gitmez).
        assert ("could not serialize" in ikinci) == (yalitim == "REPEATABLE READ"), ikinci
        assert calistir(baglan, "SELECT count(*) FROM klinik.bildirimler WHERE durum = 'gonderiliyor';").strip() == "5"
        # 24 saat, satırın oluşturulduğu değil sahiplenildiği andan sayılır.
        eski = calistir(baglan, "UPDATE klinik.bildirimler SET olusturuldu = now() - interval '25 hours' "
                                f"WHERE durum = 'gonderiliyor'; BEGIN; SET LOCAL ROLE klinik_app;\n{q}\nCOMMIT;")
        assert "ERROR" not in eski and eski.count("sel@ornek.test") == 0, eski
    finally:
        calistir(f'dropdb --force --if-exists -U "$POSTGRES_USER" {db}')

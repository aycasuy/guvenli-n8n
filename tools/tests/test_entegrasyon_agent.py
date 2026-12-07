"""db/003_agent.sql: AI agent fonksiyonlarının davranışı (gerçek Postgres, her şey geri alınır).

Çalıştırmak (proje kökünde):  $env:ENTEGRASYON = "1"; .venv\\Scripts\\python -m pytest -m entegrasyon

Yönetici oturumu açılır; test verisi yönetici olarak eklenir, fonksiyonlar ise
SET ROLE klinik_agent ile AGENT'IN YETKİSİYLE çağrılır. Tamamı tek transaction, sonunda ROLLBACK.
Test günü: bugünden ~40 gün sonrası (60 gün kuralının içinde). O günün mevcut randevuları
sadece bu transaction içinde iptal sayılır; gerçek veri değişmez.
"""

from __future__ import annotations

import os
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

pytestmark = [
    pytest.mark.entegrasyon,
    pytest.mark.skipif(os.environ.get("ENTEGRASYON") != "1", reason="ENTEGRASYON=1 değil"),
]

KOK = Path(__file__).resolve().parents[2]
ISTANBUL = timezone(timedelta(hours=3))  # Türkiye yaz saati uygulamıyor; Windows'ta tzdata da yok
P1, P2, P3, P4 = "+905550000011", "+905550000012", "+905550000013", "+905550000014"


def _gun(ileri: int) -> str:
    d = datetime.now(ISTANBUL).date() + timedelta(days=ileri)
    while d.isoweekday() == 7:  # Pazar kapalı
        d += timedelta(days=1)
    return d.isoformat()


def _pazar() -> str:
    d = datetime.now(ISTANBUL).date() + timedelta(days=20)
    while d.isoweekday() != 7:
        d += timedelta(days=1)
    return d.isoformat()


def _yonetici_psql(sql: str) -> str:
    r = subprocess.run(
        ["docker", "compose", "exec", "-T", "postgres", "sh", "-c",
         'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=0 -q -At'],
        input=sql, capture_output=True, text=True, encoding="utf-8", cwd=KOK, timeout=120,
    )
    return r.stdout + r.stderr


def _randevu(degisken: str, telefon: str, gun: str, saat: str) -> str:
    return ("INSERT INTO klinik.randevular (sahip_adi, telefon, hayvan_adi, hayvan_turu, randevu_zamani, kvkk_onay) "
            f"VALUES ('Test Kisi', '{telefon}', 'Pamuk', 'kedi', "
            f"('{gun}'::date + time '{saat}') AT TIME ZONE 'Europe/Istanbul', true) "
            f"RETURNING takip_kodu AS {degisken}, kisa_kod AS k{degisken} \\gset\n")


def _calistir() -> dict[str, str]:
    d = _gun(40)
    d2 = _gun(42)
    dun = _gun(-3)  # geçmiş bir iş günü (Pazar ise ileri kayar, yine geçmişte kalır)
    sql = f"""
BEGIN;
SET LOCAL client_min_messages = warning;
-- Test gününü boşalt (sadece bu transaction'da), sayaçları sıfırla.
UPDATE klinik.randevular SET durum = 'iptal'
 WHERE durum = 'aktif' AND (randevu_zamani AT TIME ZONE 'Europe/Istanbul')::date = '{d}';
DELETE FROM agent.basarisiz_deneme;
DELETE FROM agent.kullanim;
{_randevu('a', P1, d, '10:00')}{_randevu('b', P2, d, '11:00')}{_randevu('e', P3, d, '13:00')}{_randevu('f', P4, d, '14:00')}{_randevu('c', P1, dun, '10:00')}{_randevu('g', P3, d2, '15:00')}
SET ROLE klinik_agent;

SELECT 'BOS|' || string_agg(saat, ',' ORDER BY saat) FROM agent.bos_saatler('{d}');
SELECT 'BOS_GECMIS|' || count(*) FROM agent.bos_saatler('2020-01-06');
SELECT 'BOS_PAZAR|' || count(*) FROM agent.bos_saatler('{_pazar()}');
SELECT 'BOS_BOZUK|' || count(*) FROM agent.bos_saatler('abc');
SELECT 'BOS_SUBAT30|' || count(*) FROM agent.bos_saatler('2027-02-30');
SELECT 'BOS_UZAK|' || count(*) FROM agent.bos_saatler('{_gun(75)}');
-- Pencere içindeki bir tarih: sonuç 0 ise sebep 60 gün sınırı değil, biçim doğrulaması (bağımsız inceleme).
SELECT 'BOS_ENJEKSIYON|' || count(*) FROM agent.bos_saatler($${d}'; DROP TABLE klinik.randevular; --$$);
SELECT 'BOS_ENJEKSIYON_TEMIZ|' || count(*) FROM agent.bos_saatler('{d}');

SELECT 'IPTAL_BASKASI|' || (agent.randevu_iptal('{P2}', :'ka')->>'sonuc');
SELECT 'IPTAL_GECERSIZ_TEL|' || (agent.randevu_iptal('0555', :'ka')->>'sonuc');
-- Küçük harf, ortada tire, başta/sonda boşlukla yazılan kod da kabul.
SELECT 'IPTAL_SAHIBI|' || (agent.randevu_iptal('{P1}', '  ' || lower(left(:'ka', 3)) || '-' || lower(right(:'ka', 3)) || ' ')->>'sonuc');
SELECT 'IPTAL_TEKRAR|' || (agent.randevu_iptal('{P1}', :'ka')->>'sonuc');
SELECT 'IPTAL_GECMIS|' || (agent.randevu_iptal('{P1}', :'kc')->>'sonuc');
-- Randevu kodu sadece kendi telefonunda geçerli; uzun iç kod (uuid) ve eksik kod kabul edilmez.
SELECT 'IPTAL_KISA_BASKASI|' || (agent.randevu_iptal('{P2}', :'kg')->>'sonuc');
SELECT 'IPTAL_UUID|' || (agent.randevu_iptal('{P3}', :'g')->>'sonuc');
SELECT 'IPTAL_KISA_5|' || (agent.randevu_iptal('{P3}', left(:'kg', 5))->>'sonuc');
-- Maskelenemeyen yazılışlar arama tarafından da kabul edilmez (iki boşluk, her karakter arası tire).
SELECT 'IPTAL_DAGINIK|' || (agent.randevu_iptal('{P3}', left(:'kg', 3) || '  ' || right(:'kg', 3))->>'sonuc');
SELECT 'IPTAL_KISA|' || (agent.randevu_iptal('{P3}', :'kg')->>'sonuc');

SELECT 'ERT_AYNI|' || (agent.randevu_ertele('{P2}', :'kb', '{d}', '11:00')->>'sonuc');
SELECT 'ERT_BASKASI|' || (agent.randevu_ertele('{P1}', :'kb', '{d}', '12:00')->>'sonuc');
SELECT 'ERT_DOLU|' || (agent.randevu_ertele('{P2}', :'kb', '{d}', '13:00')->>'sonuc');
SELECT 'ERT_SLOT|' || (agent.randevu_ertele('{P2}', :'kb', '{d}', '13:15')->>'sonuc');
SELECT 'ERT_MESAI|' || (agent.randevu_ertele('{P2}', :'kb', '{d}', '18:00')->>'sonuc');
SELECT 'ERT_PAZAR|' || (agent.randevu_ertele('{P2}', :'kb', '{_pazar()}', '10:00')->>'sonuc');
SELECT 'ERT_GECMIS|' || (agent.randevu_ertele('{P2}', :'kb', '2020-01-06', '10:00')->>'sonuc');
SELECT 'ERT_UZAK|' || (agent.randevu_ertele('{P2}', :'kb', '{_gun(75)}', '10:00')->>'sonuc');
SELECT 'ERT_BOZUK|' || (agent.randevu_ertele('{P2}', :'kb', 'yarin', 'oglen')->>'sonuc');
SELECT 'ERT_SAAT24|' || (agent.randevu_ertele('{P2}', :'kb', '{d}', '24:00')->>'sonuc');
SELECT agent.randevu_ertele('{P2}', :'kb', '{d}', '10:00') AS ert \\gset
SELECT 'ERT_OK|' || (:'ert'::jsonb->>'sonuc') || '|' || (:'ert'::jsonb->>'randevu_zamani');

-- Hızlı tahmin engeli: P4 beş kez yanlış kod dener, sonra DOĞRU kodla bile reddedilir.
SELECT 'DENEME|' || string_agg(agent.randevu_iptal('{P4}', 'yanlis-' || n)->>'sonuc', ',') FROM generate_series(1, 5) n;
SELECT 'DENEME_SONRA|' || (agent.randevu_iptal('{P4}', :'kf')->>'sonuc');
SELECT 'DENEME_BASKA_TEL|' || (agent.randevu_iptal('{P3}', 'yanlis')->>'sonuc');

SELECT 'KOTA_KISI|' || string_agg(DISTINCT agent.kota_kullan('{P1}'), ',') FROM generate_series(1, 40);
SELECT 'KOTA_KISI_41|' || agent.kota_kullan('{P1}');
SELECT 'KOTA_GECERSIZ|' || agent.kota_kullan('x');

SELECT agent.kayit_yaz('oturum-1', 'kullanici',
  'Ben 0532 123 45 67, diğer no +905321234567 ve 5321234567, mail ayse.y@ornek.test, kod ' || :'a' || ', tarih 2027-03-01 10:30');
SELECT agent.kayit_yaz('oturum-4', 'kullanici',
  'kodum ' || :'kb' || ', küçük ' || lower(:'ke') || ', tireli ' || left(:'kf', 3) || '-' || right(:'kf', 3) ||
  ' ve ' || lower(left(:'kg', 3)) || ' ' || lower(right(:'kg', 3)) || '. KARABS 234567 Pamuk kedi 10:30');
SELECT agent.kayit_yaz('oturum-5', 'kullanici',
  :'kb' || 'i iptal, ' || lower(:'kb') || chr(305) || ' de, ' || chr(305) || :'kb' || ', n' || :'kb' ||
  ', ' || left(:'kb', 3) || ' ' || right(:'kb', 3) || 'i bitti. 2027-03-01 10:30 Karabaş 3 yaşında');
SELECT agent.kayit_yaz('oturum-2', 'arac',
  'sabit 0212 123 45 67, parantezli +90 (532) 123-45-67, iki nokta 05321234567: tamam, liste 09:00 09:30 10:00');
SELECT agent.kayit_yaz('oturum-3', 'arac', repeat('x', 995) || ' 05321234567');
SAVEPOINT yon;
SELECT 'KAYIT_HATALI_YON|' || coalesce((SELECT 'yazildi' FROM agent.kayit_yaz('o', 'sistem', 'x')), 'yazildi');
ROLLBACK TO SAVEPOINT yon;
RESET ROLE;
-- Saklama süresi geçmiş kayıtlar (agent.temizle silmeli; diğer fonksiyonlar da
-- yazarken siler, bu yüzden en sonda eklenir).
INSERT INTO agent.sohbet_kaydi (zaman, oturum, yon, metin) VALUES (now() - interval '31 days', 'eski', 'kullanici', 'x');
INSERT INTO agent.basarisiz_deneme (tel_ozet, zaman) VALUES (repeat('0', 64), now() - interval '2 days');
INSERT INTO agent.kullanim (gun, tel_ozet, mesaj) VALUES (current_date - 40, repeat('0', 64), 1);
SET ROLE klinik_app;
SELECT 'TEMIZLE|' || agent.temizle();
RESET ROLE;

SELECT 'ESKI_KAYIT|' || (SELECT count(*) FROM agent.sohbet_kaydi WHERE oturum = 'eski')
    || ',' || (SELECT count(*) FROM agent.basarisiz_deneme WHERE tel_ozet = repeat('0', 64))
    || ',' || (SELECT count(*) FROM agent.kullanim WHERE tel_ozet = repeat('0', 64));
-- Yönetici olarak (klinik_agent klinik şemasını göremez): enjeksiyon denemesinden sonra tablo duruyor mu?
SELECT 'TABLO_DURUYOR|' || (to_regclass('klinik.randevular') IS NOT NULL);
SELECT 'IPTAL_BILDIRIM|' || string_agg(left(b.mesaj, 22) || ':' || b.kanal, ',' ORDER BY r.id)
  FROM klinik.bildirimler b JOIN klinik.randevular r ON r.id = b.randevu_id
 WHERE b.tur = 'iptal' AND r.takip_kodu IN (:'a', :'b', :'g');
SELECT 'DURUM_G|' || durum FROM klinik.randevular WHERE takip_kodu = :'g';
SELECT 'DURUM_A|' || durum FROM klinik.randevular WHERE takip_kodu = :'a';
SELECT 'DURUM_B|' || durum FROM klinik.randevular WHERE takip_kodu = :'b';
SELECT 'DURUM_E|' || durum FROM klinik.randevular WHERE takip_kodu = :'e';
SELECT 'DURUM_F|' || durum FROM klinik.randevular WHERE takip_kodu = :'f';
SELECT 'YENI|' || r.durum || '|' || r.telefon || '|' || r.hayvan_adi || '|' ||
       to_char(r.randevu_zamani AT TIME ZONE 'Europe/Istanbul', 'HH24:MI') || '|' ||
       (SELECT count(*) FROM klinik.bildirimler WHERE randevu_id = r.id AND tur = 'yeni_randevu')
  FROM klinik.randevular r WHERE r.kisa_kod = :'ert'::jsonb->>'yeni_takip_kodu';
SELECT 'KAYIT|' || metin FROM agent.sohbet_kaydi WHERE oturum = 'oturum-1';
SELECT 'KAYIT4|' || metin FROM agent.sohbet_kaydi WHERE oturum = 'oturum-4';
SELECT 'KAYIT5|' || metin FROM agent.sohbet_kaydi WHERE oturum = 'oturum-5';
SELECT 'KAYIT2|' || metin FROM agent.sohbet_kaydi WHERE oturum = 'oturum-2';
SELECT 'KAYIT3|' || right(metin, 12) || '|' || length(metin) FROM agent.sohbet_kaydi WHERE oturum = 'oturum-3';
SELECT 'KAYIT_SISTEM|' || count(*) FROM agent.sohbet_kaydi WHERE oturum = 'o';

-- Günlük toplam sınırı
UPDATE agent.kullanim SET mesaj = 300 WHERE tel_ozet = '';
SET ROLE klinik_agent;
SELECT 'KOTA_GUNLUK|' || agent.kota_kullan('{P3}');
RESET ROLE;
ROLLBACK;
"""
    cikti = _yonetici_psql(sql)
    sonuc: dict[str, str] = {}
    for satir in cikti.splitlines():
        if "|" in satir and satir.split("|", 1)[0].isupper():
            anahtar, deger = satir.split("|", 1)
            sonuc[anahtar] = deger
    sonuc["_HAM"] = cikti
    return sonuc


@pytest.fixture(scope="module")
def s():
    return _calistir()


def test_bos_saatler(s):
    saatler = s["BOS"].split(",")
    assert "10:00" not in saatler and "11:00" not in saatler and "13:00" not in saatler
    assert saatler[0] == "09:00" and saatler[-1] == "17:30" and len(saatler) == 18 - 4
    for anahtar in ("BOS_GECMIS", "BOS_PAZAR", "BOS_BOZUK", "BOS_SUBAT30", "BOS_UZAK", "BOS_ENJEKSIYON"):
        assert s[anahtar] == "0", anahtar
    assert int(s["BOS_ENJEKSIYON_TEMIZ"]) > 0        # aynı gün, temiz yazılınca boş saat var
    assert s["TABLO_DURUYOR"] == "true"


def test_iptal_sadece_sahibi_ve_gelecekteki(s):
    assert s["IPTAL_BASKASI"] == "BULUNAMADI"
    assert s["IPTAL_GECERSIZ_TEL"] == "BULUNAMADI"
    assert s["IPTAL_SAHIBI"] == "IPTAL_EDILDI"     # büyük harf + boşlukla yazılan kod da kabul
    assert s["IPTAL_TEKRAR"] == "BULUNAMADI"       # zaten iptal: ayrı mesaj yok
    assert s["IPTAL_GECMIS"] == "BULUNAMADI"
    assert s["DURUM_A"] == "iptal"
    assert s["IPTAL_KISA_BASKASI"] == "BULUNAMADI" and s["IPTAL_KISA_5"] == "BULUNAMADI"
    assert s["IPTAL_UUID"] == "BULUNAMADI" and s["IPTAL_DAGINIK"] == "BULUNAMADI"
    assert s["IPTAL_KISA"] == "IPTAL_EDILDI" and s["DURUM_G"] == "iptal"


def test_iptal_kliniğe_bildirilir(s):
    # a: iptal, b: ertelemede bırakılan eski randevu, g: kodla iptal. Hepsi kliniğe.
    assert s["IPTAL_BILDIRIM"] == ",".join(["Randevu iptal edildi: :klinik"] * 3)


def test_erteleme(s):
    assert s["ERT_AYNI"] == "AYNI_SAAT"
    assert s["ERT_BASKASI"] == "BULUNAMADI"
    assert s["ERT_DOLU"] == "SLOT_DOLU"
    for anahtar in ("ERT_SLOT", "ERT_MESAI", "ERT_PAZAR", "ERT_GECMIS", "ERT_UZAK", "ERT_BOZUK", "ERT_SAAT24"):
        assert s[anahtar] == "GECERSIZ_ZAMAN", anahtar
    assert s["ERT_OK"].startswith("ERTELENDI|") and s["ERT_OK"].endswith(" 10:00")
    # Eski iptal, yeni aynı bilgilerle aktif, kliniğe "yeni randevu" bildirimi kuyrukta.
    assert s["DURUM_B"] == "iptal"
    assert s["YENI"] == f"aktif|{P2}|Pamuk|10:00|1"
    assert s["DURUM_E"] == "aktif"                  # dolu slotun sahibi etkilenmedi


def test_basarisiz_deneme_siniri(s):
    assert s["DENEME"] == ",".join(["BULUNAMADI"] * 5)
    assert s["DENEME_SONRA"] == "COK_DENEME"
    assert s["DURUM_F"] == "aktif"
    assert s["DENEME_BASKA_TEL"] == "BULUNAMADI"    # sınır telefon başına


def test_kota(s):
    assert s["KOTA_KISI"] == "TAMAM"
    assert s["KOTA_KISI_41"] == "KISI_SINIRI"
    assert s["KOTA_GECERSIZ"] == "GECERSIZ_TELEFON"
    assert s["KOTA_GUNLUK"] == "GUNLUK_SINIR"


def test_sohbet_kaydi_maskelenir(s):
    metin = s["KAYIT"]
    for gizli in ("532", "ayse", "ornek.test"):
        assert gizli not in metin, (gizli, metin)
    assert metin.count("[NUMARA]") == 3 and "[EPOSTA]" in metin and "[TAKIP_KODU]" in metin
    assert "2027-03-01 10:30" in metin             # tarih/saat okunur kalır
    assert "KAYIT_HATALI_YON" not in s and s["KAYIT_SISTEM"] == "0"   # geçersiz yön yazılmaz
    # Randevu kodu her yazılışıyla maskelenir; harf ya da rakamdan ibaret 6'lı kelimeler maskelenmez.
    assert s["KAYIT4"] == "kodum [KOD], küçük [KOD], tireli [KOD] ve [KOD]. KARABS 234567 Pamuk kedi 10:30", s["KAYIT4"]
    # Kesme işaretsiz Türkçe ek, önüne yapışan harf (JSON kaçışındaki n gibi), ekli ayrık yazılış.
    assert s["KAYIT5"] == ("[KOD] iptal, [KOD] de, [KOD], [KOD], [KOD] bitti. "
                           "2027-03-01 10:30 Karabaş 3 yaşında"), s["KAYIT5"]
    ikinci = s["KAYIT2"]
    assert "123" not in ikinci and ikinci.count("[NUMARA]") == 3, ikinci
    assert ikinci.endswith("liste 09:00 09:30 10:00"), ikinci        # saat listesi numara sayılmaz
    # Önce maskelenir, sonra 1000'e kısaltılır: sınırda kalan numara açıkta kalmaz.
    sonu, uzunluk = s["KAYIT3"].split("|")
    assert "532" not in sonu and int(uzunluk) == 1000, s["KAYIT3"]


def test_temizlik_klinik_app_ile(s):
    assert int(s["TEMIZLE"]) >= 3
    assert s["ESKI_KAYIT"] == "0,0,0"


def test_hata_yok(s):
    # Beklenmeyen bir SQL hatası (yetki, sözdizimi) testi sessizce geçirmesin.
    satirlar = [l for l in s["_HAM"].splitlines() if l.startswith(("ERROR", "HATA"))]
    assert len(satirlar) == 1 and "sohbet_kaydi_yon_check" in satirlar[0], satirlar


def test_randevu_kodu_uretimi():
    # Tek komutta 54 randevu: her biri kurala uyan, birbirinden farklı bir kod almalı.
    # Değer istemciden gelse bile yok sayılır; atanan kod sonradan değiştirilemez.
    sql = """
BEGIN;
SET LOCAL client_min_messages = warning;
UPDATE klinik.randevular SET durum = 'iptal'
 WHERE durum = 'aktif' AND randevu_zamani >= '2030-01-07' AND randevu_zamani < '2030-01-10';
WITH y AS (
  INSERT INTO klinik.randevular (sahip_adi, telefon, hayvan_adi, hayvan_turu, randevu_zamani, kvkk_onay, kisa_kod)
  SELECT 'Test Kisi', '+90559' || lpad(n::text, 7, '0'), 'Pamuk', 'kedi',
         (date '2030-01-07' + n / 18 + time '09:00' + make_interval(mins => 30 * (n % 18)))
           AT TIME ZONE 'Europe/Istanbul', true, 'AAAA22'
    FROM generate_series(0, 53) n
  RETURNING kisa_kod)
SELECT 'URETIM|' || count(*) || '|' || count(DISTINCT kisa_kod) || '|' ||
       bool_and(kisa_kod ~ '^[2-9A-HJ-NP-Z]{6}$' AND kisa_kod ~ '[2-9]' AND kisa_kod ~ '[A-Z]') || '|' ||
       count(*) FILTER (WHERE kisa_kod = 'AAAA22')
  FROM y;
WITH u AS (
  UPDATE klinik.randevular SET kisa_kod = 'BBBB33'
   WHERE id = (SELECT max(id) FROM klinik.randevular) RETURNING kisa_kod)
SELECT 'DEGISMEZ|' || (kisa_kod <> 'BBBB33') FROM u;
ROLLBACK;
"""
    cikti = _yonetici_psql(sql)
    satirlar = cikti.splitlines()
    assert "URETIM|54|54|true|0" in satirlar, cikti
    assert "DEGISMEZ|true" in satirlar, cikti

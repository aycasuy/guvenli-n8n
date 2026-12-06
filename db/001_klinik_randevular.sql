-- 001: klinik şeması, randevular tablosu ve en az yetkili uygulama rolü
-- Çalıştırma: scripts\db-migrate.ps1 (Postgres yönetici kullanıcısıyla)
--
-- Tasarım kararları:
--  * Ayrı şema + ayrı rol: n8n akışları n8n'in iç tablolarına (kullanıcılar,
--    şifreli credential'lar) erişemez. Akışta SQL injection olsa bile hasar
--    sadece bu tabloyla sınırlı kalır.
--  * Minimum kişisel veri (KVKK veri minimizasyonu): sadece ad, telefon,
--    isteğe bağlı e-posta. TC kimlik, adres, doğum tarihi YOK.
--  * DELETE yetkisi yok: iptal = durum 'iptal'. Kayıt izi korunur.
--  * Kurallar n8n'de de kontrol edilir; buradaki CHECK'ler son savunma hattıdır
--    (akışta hata olsa bile bozuk veri veritabanına giremez).

\set ON_ERROR_STOP on

BEGIN;

CREATE SCHEMA IF NOT EXISTS klinik;

CREATE TABLE IF NOT EXISTS klinik.randevular (
    id                      bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    -- Dışarıya gösterilen numara: sıralı id'yi tahmin ederek başkasının
    -- randevusuna ulaşmayı (IDOR) zorlaştırır.
    takip_kodu              uuid NOT NULL DEFAULT gen_random_uuid() UNIQUE,

    sahip_adi               varchar(60)  NOT NULL CHECK (length(btrim(sahip_adi)) >= 2),
    -- E.164 biçimi, Türkiye cep telefonu: +905xxxxxxxxx
    telefon                 varchar(13)  NOT NULL CHECK (telefon ~ '^\+905[0-9]{9}$'),
    eposta                  varchar(254)          CHECK (eposta IS NULL OR eposta ~* '^[^@\s]+@[^@\s]+\.[^@\s]+$'),

    hayvan_adi              varchar(40)  NOT NULL CHECK (length(btrim(hayvan_adi)) >= 1),
    hayvan_turu             varchar(10)  NOT NULL CHECK (hayvan_turu IN ('kedi', 'kopek', 'kus', 'tavsan', 'diger')),
    -- Kısa sebep; ayrıntılı tıbbi bilgi toplamıyoruz.
    sebep                   varchar(200),

    randevu_zamani          timestamptz  NOT NULL,
    durum                   varchar(10)  NOT NULL DEFAULT 'aktif' CHECK (durum IN ('aktif', 'iptal')),
    kvkk_onay               boolean      NOT NULL CHECK (kvkk_onay),

    hatirlatma_gonderildi   timestamptz,
    olusturuldu             timestamptz  NOT NULL DEFAULT now(),
    guncellendi             timestamptz  NOT NULL DEFAULT now(),

    -- Randevular 30 dakikalık slotlarda başlar (09:00, 09:30, ...).
    CONSTRAINT slot_30dk CHECK (
        extract(minute FROM randevu_zamani AT TIME ZONE 'Europe/Istanbul') IN (0, 30)
        AND extract(second FROM randevu_zamani) = 0
    ),
    -- Mesai: Pazartesi–Cumartesi 09:00–17:30 (son slot 17:30'da başlar), İstanbul saati.
    CONSTRAINT mesai_saati CHECK (
        extract(isodow FROM randevu_zamani AT TIME ZONE 'Europe/Istanbul') BETWEEN 1 AND 6
        AND (randevu_zamani AT TIME ZONE 'Europe/Istanbul')::time BETWEEN time '09:00' AND time '17:30'
    )
);

-- Çift randevu engeli: aynı slotta sadece BİR aktif randevu olabilir.
-- İptal edilen randevunun slotu tekrar alınabilir.
-- Bu kontrol veritabanında olmalı: n8n'de "önce bak, sonra yaz" yapmak,
-- aynı anda gelen iki istekte (race condition) ikisini de geçirir.
CREATE UNIQUE INDEX IF NOT EXISTS randevular_aktif_slot_tekil
    ON klinik.randevular (randevu_zamani)
    WHERE durum = 'aktif';

-- Hatırlatma akışı için: belirli bir gündeki aktif randevuları hızlı bulmak.
CREATE INDEX IF NOT EXISTS randevular_zaman_idx
    ON klinik.randevular (randevu_zamani)
    WHERE durum = 'aktif';

-- guncellendi sütununu otomatik güncelle
CREATE OR REPLACE FUNCTION klinik.guncellendi_ayarla() RETURNS trigger
    LANGUAGE plpgsql AS $$
BEGIN
    NEW.guncellendi := now();
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS randevular_guncellendi ON klinik.randevular;
CREATE TRIGGER randevular_guncellendi
    BEFORE UPDATE ON klinik.randevular
    FOR EACH ROW EXECUTE FUNCTION klinik.guncellendi_ayarla();

-- ---------------------------------------------------------------------------
-- En az yetkili rol: n8n akışları SADECE bununla bağlanır.
-- Şifre psql değişkeni olarak dışarıdan gelir (dosyada sır yok).
-- ---------------------------------------------------------------------------
SELECT format('CREATE ROLE klinik_app LOGIN PASSWORD %L', :'klinik_pass')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'klinik_app')
\gexec
ALTER ROLE klinik_app PASSWORD :'klinik_pass';

-- n8n'in iç tabloları (public şeması) n8n_app'e aittir ve kimseye yetki verilmemiştir;
-- klinik_app'e de vermiyoruz. Bunu scripts\db-migrate.ps1 sonunda test ediyoruz.
SELECT format('GRANT CONNECT ON DATABASE %I TO klinik_app', current_database())
\gexec
GRANT USAGE ON SCHEMA klinik TO klinik_app;
-- Okuma ve ekleme: VAR. Silme, tablo değiştirme: YOK.
GRANT SELECT, INSERT ON klinik.randevular TO klinik_app;
-- Güncelleme sadece iki sütunda (ad/telefon/zaman sonradan değiştirilemez):
GRANT UPDATE (durum, hatirlatma_gonderildi) ON klinik.randevular TO klinik_app;

ALTER ROLE klinik_app SET search_path = klinik;
-- Takılı kalan/çok uzun sorgular bağlantıyı tutmasın.
ALTER ROLE klinik_app SET statement_timeout = '5s';
ALTER ROLE klinik_app CONNECTION LIMIT 10;

COMMIT;

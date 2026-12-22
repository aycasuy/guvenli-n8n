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
--    (akışta hata olsa bile bozuk veri veritabanına giremez). İstisna: "en fazla 60 gün
--    ilerisi" bir iş kuralıdır, sadece Akış 1'de ve asistanın fonksiyonlarında denetlenir.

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

-- 'infinity' tarih kısıtlarından geçiyordu (saldırı testinde bulundu).
ALTER TABLE klinik.randevular DROP CONSTRAINT IF EXISTS zaman_sonlu;
ALTER TABLE klinik.randevular ADD CONSTRAINT zaman_sonlu CHECK (isfinite(randevu_zamani));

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

-- Telefon başına aktif randevu sınırı (aşağıdaki tetikleyici) ve asistanın kendi
-- randevusunu bulması için.
CREATE INDEX IF NOT EXISTS randevular_telefon_idx
    ON klinik.randevular (telefon)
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

-- Telefon başına en fazla 3 aktif, gelecekteki randevu. Yoksa biri numara değiştirerek
-- (form, API ya da asistan üzerinden) bütün takvimi doldurabilir (bağımsız inceleme, M2).
-- Kontrol veritabanında: her yol (Akış 1, Akış 3 ertelemesi, elle ekleme) aynı kurala takılır.
-- Aynı telefondan eşzamanlı iki istek sayımı birlikte geçmesin diye telefon başına
-- transaction kilidi alınır (advisory lock; transaction bitince kendiliğinden bırakılır).
-- Hata metni sabittir ve kişisel veri içermez; Akış 1 bu durumu sorguda ayrıca yakalayıp
-- 409 COK_RANDEVU döner, bu tetikleyici yarışta kalan istekler için son kilittir.
-- DİKKAT: telefon doğrulanmadığı sürece (demo) bu sınır numara değiştirene karşı zayıftır;
-- gerçek kullanımda numara WhatsApp/SMS ile doğrulanır (SECURITY.md).
CREATE OR REPLACE FUNCTION klinik.randevu_siniri() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
DECLARE
    sayi integer;
BEGIN
    IF NEW.durum <> 'aktif' OR (TG_OP = 'UPDATE' AND OLD.durum = 'aktif') THEN
        RETURN NEW;
    END IF;
    PERFORM pg_catalog.pg_advisory_xact_lock(4242, pg_catalog.hashtext(NEW.telefon));
    SELECT count(*) INTO sayi FROM klinik.randevular r
     WHERE r.telefon = NEW.telefon AND r.durum = 'aktif' AND r.randevu_zamani > pg_catalog.now()
       AND r.id IS DISTINCT FROM NEW.id;
    IF sayi >= 3 THEN
        RAISE EXCEPTION 'COK_RANDEVU' USING ERRCODE = 'VK001';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION klinik.randevu_siniri() FROM PUBLIC;

DROP TRIGGER IF EXISTS randevular_siniri ON klinik.randevular;
CREATE TRIGGER randevular_siniri
    BEFORE INSERT OR UPDATE OF durum ON klinik.randevular
    FOR EACH ROW EXECUTE FUNCTION klinik.randevu_siniri();

-- Uygulama geçmişe randevu ekleyemez (CHECK now() kullanamadığı için tetikleyici). Sadece
-- klinik_app için: yönetici eski kayıt aktarabilir, erteleme kendi kontrolünü yapar (db/003).
CREATE OR REPLACE FUNCTION klinik.gecmis_engeli() RETURNS trigger
    LANGUAGE plpgsql SET search_path = '' AS $$
BEGIN
    IF current_user = 'klinik_app' AND NEW.randevu_zamani <= pg_catalog.now() THEN
        RAISE EXCEPTION 'GECMIS_ZAMAN' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION klinik.gecmis_engeli() FROM PUBLIC;

DROP TRIGGER IF EXISTS randevular_gecmis_engeli ON klinik.randevular;
CREATE TRIGGER randevular_gecmis_engeli
    BEFORE INSERT ON klinik.randevular
    FOR EACH ROW EXECUTE FUNCTION klinik.gecmis_engeli();

-- ---------------------------------------------------------------------------
-- Randevu kodu: kullanıcıya gösterilen 6 karakterlik kod (ör. K7M4PX).
-- takip_kodu (uuid) içeride kalır; 36 karakteri telefonda yazmak zordu (kullanıcı geri bildirimi).
--  * Alfabe 32 karakter: 2-9 ve I/O hariç büyük harfler. 0/O ve 1/I karışmaz; 32 = 2^5
--    olduğu için rastgele bayttan seçim eşit dağılır (taraflılık yok).
--  * Rastgelelik gen_random_uuid()'den (Postgres'in kriptografik üreteci). UUID v4'ün ilk
--    6 baytı tamamen rastgeledir (sürüm/varyant bitleri 6. ve 8. bayttadır).
--  * Her kodda en az bir harf ve bir rakam olur: kayıtlarda maskelenebilir (db/003) ve
--    sıradan bir kelimeyle ("KARABAS") karışmaz. Bu kurala uyan ~880 milyon kod vardır.
--  * Kısa olması güvenliği zayıflatmaz: iptal/erteleme kodu SADECE o telefonun randevuları
--    içinde arar ve telefon başına saatte 5 yanlış deneme sınırı vardır (db/003).
--  * Kod tablonun tamamında benzersizdir (iptal edilenler dahil): eski bir kod yeni bir
--    randevuyu işaret edemez. Üretim sonrası değiştirilemez.
--  * Değeri istemci/akış belirleyemez: INSERT yetkisi bu sütunu kapsamaz, tetikleyici her
--    eklemede kendisi üretir.
-- ---------------------------------------------------------------------------
ALTER TABLE klinik.randevular ADD COLUMN IF NOT EXISTS kisa_kod varchar(6);

CREATE OR REPLACE FUNCTION klinik.kisa_kod_ata() RETURNS trigger
    LANGUAGE plpgsql SET search_path = '' AS $$
DECLARE
    alfabe constant text := '23456789ABCDEFGHJKLMNPQRSTUVWXYZ';
    b      bytea;
    kod    text;
BEGIN
    -- Bir kez atanan kod değişmez.
    IF TG_OP = 'UPDATE' AND OLD.kisa_kod IS NOT NULL THEN
        NEW.kisa_kod := OLD.kisa_kod;
        RETURN NEW;
    END IF;
    FOR deneme IN 1..50 LOOP
        b := pg_catalog.uuid_send(pg_catalog.gen_random_uuid());
        kod := '';
        FOR i IN 0..5 LOOP
            kod := kod || substr(alfabe, (get_byte(b, i) & 31) + 1, 1);
        END LOOP;
        -- Satır tetikleyicisi, aynı komutta daha önce eklenen satırları görür (çoklu ekleme).
        IF kod ~ '[2-9]' AND kod ~ '[A-Z]'
           AND NOT EXISTS (SELECT 1 FROM klinik.randevular r WHERE r.kisa_kod = kod) THEN
            NEW.kisa_kod := kod;
            RETURN NEW;
        END IF;
    END LOOP;
    RAISE EXCEPTION 'KISA_KOD_URETILEMEDI';
END;
$$;
REVOKE ALL ON FUNCTION klinik.kisa_kod_ata() FROM PUBLIC;

DROP TRIGGER IF EXISTS randevular_kisa_kod ON klinik.randevular;
CREATE TRIGGER randevular_kisa_kod
    BEFORE INSERT OR UPDATE OF kisa_kod ON klinik.randevular
    FOR EACH ROW EXECUTE FUNCTION klinik.kisa_kod_ata();

-- Bu sütundan önce açılmış randevulara da kod ver (NULL'a güncelleme tetikleyiciyi çalıştırır).
-- guncellendi tetikleyicisi bu sırada kapalı: kod atamak kaydın gerçek değişiklik zamanını bozmasın.
-- DİKKAT: sadece veriyi geri yükleme (pg_dump --data-only) INSERT tetikleyicisini çalıştırır ve
-- herkese yeni kod verir; tam yedek (şema + veri) etkilenmez, tetikleyiciler veriden sonra kurulur.
ALTER TABLE klinik.randevular DISABLE TRIGGER randevular_guncellendi;
UPDATE klinik.randevular SET kisa_kod = NULL WHERE kisa_kod IS NULL;
ALTER TABLE klinik.randevular ENABLE TRIGGER randevular_guncellendi;
ALTER TABLE klinik.randevular ALTER COLUMN kisa_kod SET NOT NULL;
ALTER TABLE klinik.randevular DROP CONSTRAINT IF EXISTS kisa_kod_bicim;
ALTER TABLE klinik.randevular ADD CONSTRAINT kisa_kod_bicim
    CHECK (kisa_kod ~ '^[2-9A-HJ-NP-Z]{6}$' AND kisa_kod ~ '[2-9]' AND kisa_kod ~ '[A-Z]');
CREATE UNIQUE INDEX IF NOT EXISTS randevular_kisa_kod_tekil ON klinik.randevular (kisa_kod);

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

-- Postgres varsayılanı: PUBLIC (herkes) her veritabanına bağlanabilir ve geçici tablo
-- açabilir. Bunu kapatıp bağlantı hakkını sadece gereken rollere veriyoruz.
-- (Superuser ve n8n_app'in DB üzerindeki ALL yetkisi init-data.sh'den gelir.)
SELECT format('REVOKE CONNECT, TEMPORARY ON DATABASE %I FROM PUBLIC', current_database())
\gexec
SELECT format('GRANT CONNECT ON DATABASE %I TO klinik_app', current_database())
\gexec
REVOKE CONNECT, TEMPORARY ON DATABASE postgres FROM PUBLIC;
REVOKE CONNECT ON DATABASE template1 FROM PUBLIC;
-- Large object fonksiyonları varsayılan olarak herkese açık: tablo yetkisi olmayan bir rol
-- bile veritabanında büyük nesne yaratıp diski doldurabilirdi. Kimse kullanmıyor; kapatıyoruz.
REVOKE EXECUTE ON FUNCTION pg_catalog.lo_creat(integer), pg_catalog.lo_create(oid),
    pg_catalog.lo_from_bytea(oid, bytea) FROM PUBLIC;

-- Önce sıfırla, sonra sadece gerekenleri ver: elle eklenmiş fazladan bir yetki
-- (ör. GRANT DELETE) her migration çalıştırmasında temizlenir.
REVOKE ALL ON klinik.randevular FROM klinik_app;
REVOKE ALL ON SCHEMA klinik FROM klinik_app;

GRANT USAGE ON SCHEMA klinik TO klinik_app;
GRANT SELECT ON klinik.randevular TO klinik_app;
-- Ekleme SADECE sözleşmedeki alanlara (docs/randevu-api.md). durum, takip_kodu, kisa_kod,
-- olusturuldu, hatirlatma_gonderildi veritabanında belirlenir; istemci/akış yazamaz
-- (mass assignment'a karşı veritabanı seviyesinde ikinci kilit).
REVOKE INSERT ON klinik.randevular FROM klinik_app;
GRANT INSERT (sahip_adi, telefon, eposta, hayvan_adi, hayvan_turu, sebep, randevu_zamani, kvkk_onay)
    ON klinik.randevular TO klinik_app;
-- Güncelleme ve silme YOK. İptal, asistanın dar fonksiyonlarıyla yapılır (db/003). Eskiden durum
-- sütunu açıktı ama hiçbir akış kullanmıyordu; bu rolle herkesin randevusu iptal edilebilirdi
-- (bağımsız saldırı testinde bulundu).
-- (hatirlatma_gonderildi sütunu artık kullanılmıyor: hatırlatmalar klinik.bildirimler'de
-- izleniyor, db/002. Kullanılmayan yetki verilmez; bağımsız gözden geçirmede bulundu.)
REVOKE UPDATE (durum) ON klinik.randevular FROM klinik_app;

ALTER ROLE klinik_app SET search_path = klinik;
-- Akışlardaki kazara uzun/takılı sorgulara karşı. DİKKAT: bu bir güvenlik sınırı
-- DEĞİLDİR; Postgres'te her rol kendi oturum ayarını (SET statement_timeout) değiştirebilir.
ALTER ROLE klinik_app SET statement_timeout = '5s';
-- Bu ise sunucu tarafında zorlanır (rolün kendisi değiştiremez).
ALTER ROLE klinik_app CONNECTION LIMIT 10;

COMMIT;

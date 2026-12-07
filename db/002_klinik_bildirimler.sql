-- 002: bildirim kuyruğu (outbox): kliniğe ve müşteriye gidecek mesajlar
-- Çalıştırma: scripts\db-migrate.ps1 (001'den sonra)
--
-- Tasarım kararları:
--  * Transactional outbox: Akış 1 randevuyu ve "yeni randevu" bildirimini TEK SQL
--    komutunda yazar. Ya ikisi birden kaydedilir ya hiçbiri; "randevu var ama
--    klinik habersiz" durumu oluşmaz. Mesajı asıl gönderecek adım (SMS/WhatsApp mock,
--    Akış 2) bu tablodan okuyacak.
--  * Mesaj metnini UYGULAMA YAZAMAZ, veritabanı şablondan üretir. Akış 2 bu tablodan
--    müşterilere SMS gönderecek: klinik_app serbest metin yazabilseydi, bu rolle SQL
--    çalıştırabilen biri (ör. kandırılmış bir AI agent aracı) herkese "ödeme için şu
--    linke tıklayın" SMS'i attırabilirdi (bağımsız gözden geçirmede bulundu).
--  * Mesajda minimum kişisel veri: zaman, hayvan adı/türü ve takip kodunun başı.
--    Sahibin adı ve telefonu YOK.
--  * Gönderilmiş bildirim "bekliyor"a geri alınamaz (toplu tekrar gönderim engeli);
--    gönderim zamanını da veritabanı yazar.

\set ON_ERROR_STOP on

BEGIN;

CREATE TABLE IF NOT EXISTS klinik.bildirimler (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    randevu_id    bigint       NOT NULL REFERENCES klinik.randevular (id),
    tur           varchar(20)  NOT NULL,
    kanal         varchar(10)  NOT NULL,
    mesaj         varchar(300) NOT NULL,
    durum         varchar(10)  NOT NULL DEFAULT 'bekliyor' CHECK (durum IN ('bekliyor', 'gonderildi', 'hata')),
    olusturuldu   timestamptz  NOT NULL DEFAULT now(),
    gonderildi    timestamptz,
    -- Hangi tür hangi kanaldan gidebilir: "yeni randevu" sadece kliniğe,
    -- hatırlatma sadece müşteriye (SMS veya e-posta).
    CONSTRAINT bildirim_tur_kanal CHECK (
        (tur = 'yeni_randevu' AND kanal = 'klinik')
        OR (tur = 'hatirlatma' AND kanal IN ('sms', 'eposta'))
    ),
    CONSTRAINT bildirim_gonderim_zamani CHECK ((durum = 'gonderildi') = (gonderildi IS NOT NULL)),
    -- Aynı randevu için aynı tür ve kanalda ikinci bildirim olamaz (mükerrer mesaj engeli).
    CONSTRAINT bildirim_tekil UNIQUE (randevu_id, tur, kanal)
);

-- Gönderici akışı için: bekleyen bildirimleri hızlı bulmak.
CREATE INDEX IF NOT EXISTS bildirimler_bekleyen_idx
    ON klinik.bildirimler (olusturuldu)
    WHERE durum = 'bekliyor';

-- Mesaj, randevu kaydından şablonla üretilir. Gönderilen değer (varsa) yok sayılır.
CREATE OR REPLACE FUNCTION klinik.bildirim_hazirla() RETURNS trigger
    LANGUAGE plpgsql AS $$
DECLARE
    r klinik.randevular%ROWTYPE;
BEGIN
    SELECT * INTO r FROM klinik.randevular WHERE id = NEW.randevu_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'randevu bulunamadı' USING ERRCODE = 'foreign_key_violation';
    END IF;
    IF NEW.tur = 'yeni_randevu' THEN
        NEW.mesaj := format('Yeni randevu: %s, %s (%s). Takip: %s',
            to_char(r.randevu_zamani AT TIME ZONE 'Europe/Istanbul', 'DD.MM.YYYY HH24:MI'),
            r.hayvan_adi, r.hayvan_turu, left(r.takip_kodu::text, 8));
    ELSE
        NEW.mesaj := format('Hatırlatma: %s için %s saat %s randevunuz var. Takip: %s',
            r.hayvan_adi,
            to_char(r.randevu_zamani AT TIME ZONE 'Europe/Istanbul', 'DD.MM.YYYY'),
            to_char(r.randevu_zamani AT TIME ZONE 'Europe/Istanbul', 'HH24:MI'),
            left(r.takip_kodu::text, 8));
    END IF;
    NEW.durum := 'bekliyor';
    NEW.gonderildi := NULL;
    NEW.olusturuldu := now();
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS bildirimler_hazirla ON klinik.bildirimler;
CREATE TRIGGER bildirimler_hazirla
    BEFORE INSERT ON klinik.bildirimler
    FOR EACH ROW EXECUTE FUNCTION klinik.bildirim_hazirla();

-- Durum geçişleri: gönderilmiş bildirim geri alınamaz; gönderim zamanını veritabanı yazar.
CREATE OR REPLACE FUNCTION klinik.bildirim_durum() RETURNS trigger
    LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.durum = 'gonderildi' AND NEW.durum IS DISTINCT FROM OLD.durum THEN
        RAISE EXCEPTION 'gönderilmiş bildirim değiştirilemez' USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF NEW.durum = 'gonderildi' AND OLD.durum <> 'gonderildi' THEN
        NEW.gonderildi := now();
    ELSIF NEW.durum <> 'gonderildi' THEN
        NEW.gonderildi := NULL;
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS bildirimler_durum ON klinik.bildirimler;
CREATE TRIGGER bildirimler_durum
    BEFORE UPDATE ON klinik.bildirimler
    FOR EACH ROW EXECUTE FUNCTION klinik.bildirim_durum();

-- Önce sıfırla, sonra sadece gerekenleri ver (001 ile aynı ilke).
REVOKE ALL ON klinik.bildirimler FROM klinik_app;
GRANT SELECT ON klinik.bildirimler TO klinik_app;
-- Ekleme sadece "hangi randevu, hangi tür, hangi kanal". Mesaj, durum ve zamanlar veritabanında.
GRANT INSERT (randevu_id, tur, kanal) ON klinik.bildirimler TO klinik_app;
-- Gönderici sadece durumu değiştirebilir (gönderim zamanını trigger yazar). Silme YOK.
GRANT UPDATE (durum) ON klinik.bildirimler TO klinik_app;

COMMIT;

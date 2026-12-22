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
--  * Mesajda minimum kişisel veri. Kliniğe giden: zaman, hayvan adı/türü, randevu kodu.
--    Müşteriye giden hatırlatma: sadece zaman ve randevu kodu. Sahibin adı ve telefonu YOK.
--  * Müşteriye giden hatırlatmada müşterinin YAZDIĞI hiçbir metin yok (hayvan adı dahil).
--    Telefon doğrulanmadığı için, randevu alan biri hayvan adına "bit.ly/..." yazıp kliniğin
--    adıyla başkasına SMS attırabilirdi (bağımsız gözden geçirmede bulundu).
--  * Durum makinesi: bekliyor -> gonderiliyor -> gonderildi | hata. Geri dönüş yok.
--    "gonderiliyor": gönderici satırı göndermeden ÖNCE sahiplenir. Aynı anda çalışan iki
--    gönderici ya da gönderimden sonra çöken bir çalıştırma aynı mesajı iki kez göndermez
--    (en fazla bir kez; çökmede satır "gonderiliyor"da kalır ve görünür).
--    Gönderilmiş ya da hatalı bildirim "bekliyor"a geri alınamaz (toplu tekrar gönderim engeli);
--    gönderim zamanını da veritabanı yazar.

\set ON_ERROR_STOP on

BEGIN;

CREATE TABLE IF NOT EXISTS klinik.bildirimler (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    randevu_id    bigint       NOT NULL REFERENCES klinik.randevular (id),
    tur           varchar(20)  NOT NULL,
    kanal         varchar(10)  NOT NULL,
    mesaj         varchar(300) NOT NULL,
    durum         varchar(12)  NOT NULL DEFAULT 'bekliyor',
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

-- Durum değerleri. Tablo önceden (3 durumla) oluşturulmuşsa da güncellenir: tekrar çalıştırılabilir.
-- (Tür sadece gerekiyorsa değişir: db/004'teki tetikleyici bu sütuna bağlıyken ALTER TYPE hata verir.)
DO $$ BEGIN
    IF (SELECT atttypmod FROM pg_attribute WHERE attrelid = 'klinik.bildirimler'::regclass AND attname = 'durum') <> 12 + 4 THEN
        ALTER TABLE klinik.bildirimler ALTER COLUMN durum TYPE varchar(12);
    END IF;
END $$;
ALTER TABLE klinik.bildirimler DROP CONSTRAINT IF EXISTS bildirimler_durum_check;
ALTER TABLE klinik.bildirimler DROP CONSTRAINT IF EXISTS bildirim_durum_gecerli;
ALTER TABLE klinik.bildirimler ADD CONSTRAINT bildirim_durum_gecerli
    CHECK (durum IN ('bekliyor', 'gonderiliyor', 'gonderildi', 'hata'));

-- Tür/kanal kuralları. "iptal" (Hafta 3): asistan bir randevuyu iptal edince ya da ertelerken
-- eskisini bırakınca kliniğe gider. Tablo önceden oluşturulmuşsa da güncellenir.
ALTER TABLE klinik.bildirimler DROP CONSTRAINT IF EXISTS bildirim_tur_kanal;
ALTER TABLE klinik.bildirimler ADD CONSTRAINT bildirim_tur_kanal CHECK (
    (tur IN ('yeni_randevu', 'iptal') AND kanal = 'klinik')
    OR (tur = 'hatirlatma' AND kanal IN ('sms', 'eposta'))
    OR (tur = 'onay' AND kanal = 'eposta')  -- randevu onayı: sadece izinli adreslere (db/004)
);

-- Göndericinin satırı aldığı an (trigger yazar). E-posta tavanı buna göre sayılır (db/004):
-- olusturuldu'ya bakılsaydı uzun beklemiş bir satır, gönderildiği an sayımdan düşerdi.
ALTER TABLE klinik.bildirimler ADD COLUMN IF NOT EXISTS sahiplenildi timestamptz;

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
        NEW.mesaj := format('Yeni randevu: %s, %s (%s). Kod: %s',
            to_char(r.randevu_zamani AT TIME ZONE 'Europe/Istanbul', 'DD.MM.YYYY HH24:MI'),
            r.hayvan_adi, r.hayvan_turu, r.kisa_kod);
    ELSIF NEW.tur = 'iptal' THEN
        NEW.mesaj := format('Randevu iptal edildi: %s, %s (%s). Kod: %s',
            to_char(r.randevu_zamani AT TIME ZONE 'Europe/Istanbul', 'DD.MM.YYYY HH24:MI'),
            r.hayvan_adi, r.hayvan_turu, r.kisa_kod);
    ELSIF NEW.tur = 'onay' THEN
        -- Müşteriye gider: hatırlatma gibi, sadece veritabanının ürettiği değerler.
        NEW.mesaj := format('Veteriner randevunuz alındı: %s saat %s. Kod: %s. '
            'Bu randevuyu siz almadıysanız bu mesajı dikkate almayın.',
            to_char(r.randevu_zamani AT TIME ZONE 'Europe/Istanbul', 'DD.MM.YYYY'),
            to_char(r.randevu_zamani AT TIME ZONE 'Europe/Istanbul', 'HH24:MI'),
            r.kisa_kod);
    ELSE
        -- Sadece veritabanının ürettiği değerler: tarih, saat, randevu kodu (bkz. tasarım kararları).
        NEW.mesaj := format('Hatırlatma: %s saat %s veteriner randevunuz var. Kod: %s',
            to_char(r.randevu_zamani AT TIME ZONE 'Europe/Istanbul', 'DD.MM.YYYY'),
            to_char(r.randevu_zamani AT TIME ZONE 'Europe/Istanbul', 'HH24:MI'),
            r.kisa_kod);
    END IF;
    NEW.durum := 'bekliyor';
    NEW.gonderildi := NULL;
    NEW.sahiplenildi := NULL;
    NEW.olusturuldu := now();
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS bildirimler_hazirla ON klinik.bildirimler;
CREATE TRIGGER bildirimler_hazirla
    BEFORE INSERT ON klinik.bildirimler
    FOR EACH ROW EXECUTE FUNCTION klinik.bildirim_hazirla();

-- Durum geçişleri: sadece ileri. bekliyor -> gonderiliyor | gonderildi | hata,
-- gonderiliyor -> gonderildi | hata. gonderildi ve hata son durumdur. Gönderim zamanını veritabanı yazar.
CREATE OR REPLACE FUNCTION klinik.bildirim_durum() RETURNS trigger
    LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.durum IS DISTINCT FROM OLD.durum AND NOT (
        (OLD.durum = 'bekliyor' AND NEW.durum IN ('gonderiliyor', 'gonderildi', 'hata'))
        OR (OLD.durum = 'gonderiliyor' AND NEW.durum IN ('gonderildi', 'hata'))
    ) THEN
        RAISE EXCEPTION 'izin verilmeyen durum geçişi' USING ERRCODE = 'insufficient_privilege';
    END IF;
    NEW.sahiplenildi := CASE WHEN OLD.durum = 'bekliyor' AND NEW.durum <> 'bekliyor' THEN now()
                             ELSE OLD.sahiplenildi END;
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

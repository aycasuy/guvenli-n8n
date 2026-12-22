-- 004: gerçek e-posta (Gmail) gönderimi için alıcı izin listesi
-- Çalıştırma: scripts\db-migrate.ps1. Adres ekleme: scripts\eposta-izin.ps1
--
-- Randevu formundaki e-posta doğrulanmıyor: biri başkasının adresini yazıp kliniğin hesabından
-- ona e-posta attırabilir. Bu yüzden gerçek e-posta SADECE bu listedeki adreslere gider (Akış 4).
-- Liste boşken hiçbir gerçek e-posta gitmez; diğer adresler Akış 2'de sahte sağlayıcıda kalır.
-- Adresler repoya yazılmaz, sadece bu tabloda durur.

\set ON_ERROR_STOP on

BEGIN;

CREATE TABLE IF NOT EXISTS klinik.eposta_izinli (
    eposta   varchar(254) PRIMARY KEY CHECK (eposta = lower(btrim(eposta)) AND eposta <> ''),
    eklendi  timestamptz  NOT NULL DEFAULT now()
);

-- Uygulama listeyi okuyamaz ve değiştiremez; sadece "bu adres izinli mi?" diye sorabilir.
CREATE OR REPLACE FUNCTION klinik.eposta_izinli_mi(p_eposta text) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    -- Sadece ASCII: lower('İ') = 'i' olduğu için "gmaİl.com" izinli "gmail.com" sayılıyor, e-posta ise
    -- başka bir alan adına gidiyordu (saldırı testinde bulundu).
    SELECT coalesce(btrim(p_eposta) COLLATE "C" ~ '^[!-~]+$', false)
       AND EXISTS (SELECT 1 FROM klinik.eposta_izinli WHERE eposta = lower(btrim(p_eposta)));
$$;

REVOKE ALL ON klinik.eposta_izinli FROM PUBLIC, klinik_app, klinik_agent, agent_islem;
REVOKE ALL ON FUNCTION klinik.eposta_izinli_mi(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION klinik.eposta_izinli_mi(text) TO klinik_app;

-- Gerçek e-posta tavanı (son 24 saat): kişi başı 5, toplam 50. Akış 4'ün sorgusu da aynı sınırları
-- uygular ama iki çalıştırma üst üste binerse birbirinin henüz kaydedilmemiş (commit) gönderimini
-- göremez ve sınır katlanır (saldırı testinde bulundu). Burada kilit alınıp yeniden sayılır; sınırı
-- aşan satır sahiplenilmez, "bekliyor"da kalır. Akışı atlayıp klinik_app ile yazan da buna takılır.
-- Kilit bir tablo satırıdır, advisory lock değil: advisory lock'u klinik_agent bile alıp e-postaları
-- durdurabiliyordu; ayrıca REPEATABLE READ'de eski görüntüyle sayılıp sınır aşılıyordu. Satır
-- güncellemesi o durumda hata verir, yani e-posta gitmez.
CREATE TABLE IF NOT EXISTS klinik.eposta_kilit (
    tek  boolean PRIMARY KEY DEFAULT true CHECK (tek),
    son  timestamptz
);
INSERT INTO klinik.eposta_kilit (tek) VALUES (true) ON CONFLICT DO NOTHING;
REVOKE ALL ON klinik.eposta_kilit FROM PUBLIC, klinik_app, klinik_agent, agent_islem;

CREATE OR REPLACE FUNCTION klinik.eposta_tavani() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
DECLARE
    v_ham    text;
    v_adres  text;
    v_kisi   integer;
    v_toplam integer;
BEGIN
    SELECT r.eposta, pg_catalog.lower(pg_catalog.btrim(r.eposta)) INTO v_ham, v_adres
      FROM klinik.randevular r WHERE r.id = NEW.randevu_id;
    IF NOT klinik.eposta_izinli_mi(v_ham) THEN
        RETURN NEW;  -- gerçek adres değil: sahte sağlayıcıya gider
    END IF;
    UPDATE klinik.eposta_kilit SET son = pg_catalog.now();
    -- Kilitten SONRA ayrı komut: önceki çalıştırmanın kaydettiklerini de görür.
    SELECT count(*) FILTER (WHERE pg_catalog.lower(pg_catalog.btrim(r.eposta)) = v_adres), count(*)
      INTO v_kisi, v_toplam
      FROM klinik.bildirimler b JOIN klinik.randevular r ON r.id = b.randevu_id
     WHERE b.kanal = 'eposta' AND b.durum <> 'bekliyor' AND b.id <> NEW.id
       AND coalesce(b.sahiplenildi, b.gonderildi, b.olusturuldu) > pg_catalog.now() - interval '1 day'
       AND klinik.eposta_izinli_mi(r.eposta);
    IF v_kisi >= 5 OR v_toplam >= 50 THEN
        RETURN NULL;
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION klinik.eposta_tavani() FROM PUBLIC;

DROP TRIGGER IF EXISTS bildirimler_eposta_tavani ON klinik.bildirimler;
CREATE TRIGGER bildirimler_eposta_tavani
    BEFORE UPDATE OF durum ON klinik.bildirimler
    FOR EACH ROW WHEN (OLD.durum = 'bekliyor' AND NEW.durum <> 'bekliyor' AND NEW.kanal = 'eposta')
    EXECUTE FUNCTION klinik.eposta_tavani();

COMMIT;

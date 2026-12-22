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
    SELECT EXISTS (SELECT 1 FROM klinik.eposta_izinli WHERE eposta = lower(btrim(p_eposta)));
$$;

REVOKE ALL ON klinik.eposta_izinli FROM PUBLIC, klinik_app, klinik_agent, agent_islem;
REVOKE ALL ON FUNCTION klinik.eposta_izinli_mi(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION klinik.eposta_izinli_mi(text) TO klinik_app;

COMMIT;

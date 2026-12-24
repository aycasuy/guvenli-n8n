-- 005: klinik ekranı (personelin randevu takvimi) için veritabanı katmanı
-- Çalıştırma: scripts\db-migrate.ps1 (001-004'ten sonra)
--
-- Tasarım kararları:
--  * Bu ekran bütün müşterilerin adını ve telefonunu gösterir: projedeki en hassas parça.
--    Bağlandığı kullanıcı (klinik_personel) yine de hiçbir tabloyu okuyamaz; sadece
--    personel.calistir() fonksiyonunu çağırabilir. Yapabileceği her şey bu dosyada yazılı.
--  * Bir istekte en fazla 7 gün döner; en fazla 1 yıl geri, 70 gün ileri bakılır. Bu toplu okumayı
--    engellemez, yavaşlatır ve iz bıraktırır: kimin hangi haftaya baktığı da kaydedilir (saatte bir).
--  * Her değişiklik kimin yaptığıyla birlikte kaydedilir (islem_kaydi). Kaydı uygulama
--    silemez ve değiştiremez; içinde müşteri adı ya da telefonu yoktur, randevu kodu vardır.
--  * Kullanıcı adı oturumdan gelir (web/klinik_sunucu.py), tarayıcının gönderdiği veriden değil.
--  * Silme yok. Personel ad/telefon değiştiremez; yanlışsa iptal edip yeniden ekler.

\set ON_ERROR_STOP on

BEGIN;

CREATE SCHEMA IF NOT EXISTS personel;

SELECT 'CREATE ROLE personel_islem NOLOGIN'
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'personel_islem')
\gexec
SELECT format('CREATE ROLE klinik_personel LOGIN PASSWORD %L', :'personel_pass')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'klinik_personel')
\gexec
ALTER ROLE klinik_personel PASSWORD :'personel_pass';
ALTER ROLE klinik_personel SET statement_timeout = '5s';
ALTER ROLE klinik_personel CONNECTION LIMIT 5;
ALTER ROLE klinik_personel SET search_path = personel;
SELECT format('GRANT CONNECT ON DATABASE %I TO klinik_personel', current_database())
\gexec

-- Müşteri geldi mi? Boş = henüz işaretlenmedi.
ALTER TABLE klinik.randevular ADD COLUMN IF NOT EXISTS katilim varchar(8);
ALTER TABLE klinik.randevular DROP CONSTRAINT IF EXISTS katilim_gecerli;
ALTER TABLE klinik.randevular ADD CONSTRAINT katilim_gecerli
    CHECK (katilim IS NULL OR katilim IN ('geldi', 'gelmedi'));

CREATE TABLE IF NOT EXISTS personel.islem_kaydi (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    zaman       timestamptz  NOT NULL DEFAULT now(),
    kullanici   varchar(32)  NOT NULL,
    islem       varchar(12)  NOT NULL,
    kisa_kod    char(6)
);
ALTER TABLE personel.islem_kaydi ADD COLUMN IF NOT EXISTS hafta date;  -- 'goruntule': bakılan haftanın ilk günü
ALTER TABLE personel.islem_kaydi DROP CONSTRAINT IF EXISTS islem_kaydi_islem_check;
ALTER TABLE personel.islem_kaydi ADD CONSTRAINT islem_kaydi_islem_check
    CHECK (islem IN ('giris', 'goruntule', 'ekle', 'iptal', 'geldi', 'gelmedi', 'geri_al'));
CREATE INDEX IF NOT EXISTS islem_kaydi_zaman_idx ON personel.islem_kaydi (zaman);

-- Kayıt yazar; bir yıldan eskileri siler.
CREATE OR REPLACE FUNCTION personel._kaydet(p_kullanici text, p_islem text, p_kod text) RETURNS void
    LANGUAGE sql SET search_path = '' AS $$
    INSERT INTO personel.islem_kaydi (kullanici, islem, kisa_kod) VALUES (p_kullanici, p_islem, p_kod);
    DELETE FROM personel.islem_kaydi WHERE zaman < now() - interval '1 year';
$$;

CREATE OR REPLACE FUNCTION personel._tarih(p text) RETURNS date
    LANGUAGE plpgsql IMMUTABLE SET search_path = '' AS $$
BEGIN
    IF p ~ '^20[0-9]{2}-[0-9]{2}-[0-9]{2}$' THEN RETURN p::date; END IF;
    RETURN NULL;
EXCEPTION WHEN datetime_field_overflow OR invalid_datetime_format THEN
    RETURN NULL;
END;
$$;

-- Metin alanı: kenar boşlukları atılır; kontrol/görünmez karakter varsa, sadece boşluksa ya da uzunluk uymuyorsa NULL.
CREATE OR REPLACE FUNCTION personel._metin(p text, en_az integer, en_fazla integer) RETURNS text
    LANGUAGE sql IMMUTABLE SET search_path = '' AS $$
    SELECT CASE WHEN length(btrim(p)) BETWEEN en_az AND en_fazla
                 AND p !~ '[\u0001-\u001f\u007f-\u009f\u00ad\u061c\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufeff]'
                 AND p !~ '^[[:space:]\u00a0\u1680\u2000-\u200a\u202f\u205f\u3000]*$'
                THEN btrim(p) END
$$;

DROP FUNCTION IF EXISTS personel._liste(jsonb);
CREATE OR REPLACE FUNCTION personel._liste(p_kullanici text, p jsonb) RETURNS jsonb
    LANGUAGE plpgsql SET search_path = '' AS $$
DECLARE
    v_bas date := personel._tarih(p->>'bas');
    v_t0  timestamptz;
    v_t1  timestamptz;
BEGIN
    IF v_bas IS NULL OR v_bas NOT BETWEEN current_date - 372 AND current_date + 70 THEN
        RETURN jsonb_build_object('hata', 'GECERSIZ_ISTEK');
    END IF;
    IF NOT EXISTS (SELECT 1 FROM personel.islem_kaydi k WHERE k.kullanici = p_kullanici AND k.islem = 'goruntule'
                     AND k.hafta = v_bas AND k.zaman > now() - interval '1 hour') THEN
        INSERT INTO personel.islem_kaydi (kullanici, islem, hafta) VALUES (p_kullanici, 'goruntule', v_bas);
    END IF;
    v_t0 := v_bas::timestamp AT TIME ZONE 'Europe/Istanbul';
    v_t1 := (v_bas + 7)::timestamp AT TIME ZONE 'Europe/Istanbul';
    RETURN jsonb_build_object(
        'randevular', coalesce((
            SELECT jsonb_agg(jsonb_build_object(
                'ref', r.takip_kodu, 'kod', r.kisa_kod,
                'tarih', to_char(r.randevu_zamani AT TIME ZONE 'Europe/Istanbul', 'YYYY-MM-DD'),
                'saat', to_char(r.randevu_zamani AT TIME ZONE 'Europe/Istanbul', 'HH24:MI'),
                'sahip_adi', r.sahip_adi, 'telefon', r.telefon, 'hayvan_adi', r.hayvan_adi,
                'hayvan_turu', r.hayvan_turu, 'sebep', r.sebep, 'katilim', r.katilim,
                'gecti', r.randevu_zamani <= now()) ORDER BY r.randevu_zamani)
            FROM klinik.randevular r
            WHERE r.durum = 'aktif' AND r.randevu_zamani >= v_t0 AND r.randevu_zamani < v_t1), '[]'::jsonb),
        'islemler', coalesce((
            SELECT jsonb_agg(jsonb_build_object(
                'zaman', to_char(k.zaman AT TIME ZONE 'Europe/Istanbul', 'DD.MM HH24:MI'),
                'kullanici', k.kullanici, 'islem', k.islem, 'kod', k.kisa_kod) ORDER BY k.id DESC)
            -- Girişler ve bakılan haftalar da kayıtlı ama ekranda sadece değişiklikler: aradığın iptal girişlerin arasında kaybolmasın.
            FROM (SELECT * FROM personel.islem_kaydi WHERE islem NOT IN ('giris', 'goruntule') ORDER BY id DESC LIMIT 10) k), '[]'::jsonb));
END;
$$;

-- İptal: sadece gelecekteki aktif randevu. Geçmiş randevu "gelmedi" diye işaretlenir.
CREATE OR REPLACE FUNCTION personel._iptal(p_kullanici text, p_ref uuid) RETURNS jsonb
    LANGUAGE plpgsql SET search_path = '' AS $$
DECLARE
    v_kod text;
BEGIN
    UPDATE klinik.randevular SET durum = 'iptal', katilim = NULL
     WHERE takip_kodu = p_ref AND durum = 'aktif' AND randevu_zamani > now()
    RETURNING kisa_kod INTO v_kod;
    IF v_kod IS NULL THEN RETURN jsonb_build_object('hata', 'BULUNAMADI'); END IF;
    PERFORM personel._kaydet(p_kullanici, 'iptal', v_kod);
    RETURN jsonb_build_object('tamam', true);
END;
$$;

-- Geldi / gelmedi / geri al. Randevudan en erken 1 saat önce, en geç 7 gün sonra; "gelmedi" ancak
-- saati gelince söylenebilir.
CREATE OR REPLACE FUNCTION personel._katilim(p_kullanici text, p_ref uuid, p_deger text) RETURNS jsonb
    LANGUAGE plpgsql SET search_path = '' AS $$
DECLARE
    v_kod text;
BEGIN
    IF p_deger IS NULL OR p_deger NOT IN ('geldi', 'gelmedi', 'geri_al') THEN
        RETURN jsonb_build_object('hata', 'GECERSIZ_ISTEK');
    END IF;
    UPDATE klinik.randevular SET katilim = nullif(p_deger, 'geri_al')
     WHERE takip_kodu = p_ref AND durum = 'aktif'
       AND randevu_zamani > now() - interval '7 days'
       AND randevu_zamani <= now() + CASE WHEN p_deger = 'gelmedi' THEN interval '0' ELSE interval '1 hour' END
    RETURNING kisa_kod INTO v_kod;
    IF v_kod IS NULL THEN RETURN jsonb_build_object('hata', 'ZAMANI_DEGIL'); END IF;
    PERFORM personel._kaydet(p_kullanici, p_deger, v_kod);
    RETURN jsonb_build_object('tamam', true);
END;
$$;

-- Telefonla arayan müşteri. Formdaki kurallarla aynı; e-posta alınmaz (onay e-postası gitmez).
CREATE OR REPLACE FUNCTION personel._ekle(p_kullanici text, p jsonb) RETURNS jsonb
    LANGUAGE plpgsql SET search_path = '' AS $$
DECLARE
    v_sahip  text := personel._metin(p->>'sahip_adi', 2, 60);
    v_hayvan text := personel._metin(p->>'hayvan_adi', 1, 40);
    v_sebep  text := nullif(btrim(coalesce(p->>'sebep', '')), '');
    v_gun    date := personel._tarih(p->>'tarih');
    v_zaman  timestamptz;
    v_kod    text;
    v_kisit  text;
BEGIN
    IF v_sahip IS NULL OR v_hayvan IS NULL
       OR (v_sebep IS NOT NULL AND personel._metin(v_sebep, 1, 200) IS NULL)
       OR coalesce(p->>'telefon', '') !~ '^\+905[0-9]{9}$'
       OR coalesce(p->>'hayvan_turu', '') NOT IN ('kedi', 'kopek', 'kus', 'tavsan', 'diger') THEN
        RETURN jsonb_build_object('hata', 'GECERSIZ_BILGI');
    END IF;
    IF p->'kvkk_onay' IS DISTINCT FROM 'true'::jsonb THEN
        RETURN jsonb_build_object('hata', 'ONAY_YOK');
    END IF;
    IF v_gun IS NULL OR coalesce(p->>'saat', '') !~ '^([01][0-9]|2[0-3]):[0-5][0-9]$' THEN
        RETURN jsonb_build_object('hata', 'GECERSIZ_ZAMAN');
    END IF;
    v_zaman := (v_gun + (p->>'saat')::time) AT TIME ZONE 'Europe/Istanbul';
    IF v_zaman <= now() OR v_zaman > now() + interval '60 days' THEN
        RETURN jsonb_build_object('hata', 'GECERSIZ_ZAMAN');
    END IF;
    BEGIN
        INSERT INTO klinik.randevular (sahip_adi, telefon, hayvan_adi, hayvan_turu, sebep, randevu_zamani, kvkk_onay)
        VALUES (v_sahip, p->>'telefon', v_hayvan, p->>'hayvan_turu', v_sebep, v_zaman, true)
        RETURNING kisa_kod INTO v_kod;
    EXCEPTION
        WHEN unique_violation THEN
            GET STACKED DIAGNOSTICS v_kisit = CONSTRAINT_NAME;
            IF v_kisit = 'randevular_aktif_slot_tekil' THEN
                RETURN jsonb_build_object('hata', 'SLOT_DOLU');
            END IF;
            RAISE;
        WHEN check_violation THEN
            RETURN jsonb_build_object('hata', 'GECERSIZ_ZAMAN');  -- mesai dışı / slot dışı
        WHEN SQLSTATE 'VK001' THEN
            RETURN jsonb_build_object('hata', 'COK_RANDEVU');
    END;
    PERFORM personel._kaydet(p_kullanici, 'ekle', v_kod);
    RETURN jsonb_build_object('tamam', true, 'kod', v_kod);
END;
$$;

-- Tek giriş kapısı: klinik_personel sadece bunu çağırabilir.
CREATE OR REPLACE FUNCTION personel.calistir(p_kullanici text, p_istek text) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
DECLARE
    p     jsonb;
    v_ref uuid;
BEGIN
    IF p_kullanici IS NULL OR p_kullanici !~ '^[a-z][a-z0-9_]{1,31}$' THEN
        RETURN jsonb_build_object('hata', 'GECERSIZ_ISTEK');
    END IF;
    BEGIN
        p := p_istek::jsonb;
        IF jsonb_typeof(p) IS DISTINCT FROM 'object' THEN
            RETURN jsonb_build_object('hata', 'GECERSIZ_ISTEK');
        END IF;
        v_ref := (p->>'ref')::uuid;
    EXCEPTION WHEN data_exception THEN
        RETURN jsonb_build_object('hata', 'GECERSIZ_ISTEK');
    END;
    CASE p->>'islem'
        WHEN 'liste'   THEN RETURN personel._liste(p_kullanici, p);
        WHEN 'iptal'   THEN RETURN personel._iptal(p_kullanici, v_ref);
        WHEN 'katilim' THEN RETURN personel._katilim(p_kullanici, v_ref, p->>'deger');
        WHEN 'ekle'    THEN RETURN personel._ekle(p_kullanici, p);
        WHEN 'giris'   THEN
            PERFORM personel._kaydet(p_kullanici, 'giris', NULL);
            RETURN jsonb_build_object('tamam', true);
        ELSE RETURN jsonb_build_object('hata', 'GECERSIZ_ISTEK');
    END CASE;
END;
$$;

-- ---------------------------------------------------------------------------
-- Yetkiler: önce sıfırla, sonra sadece gerekenleri ver
-- ---------------------------------------------------------------------------
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA personel FROM PUBLIC, klinik_personel, klinik_app, klinik_agent, agent_islem;
REVOKE ALL ON ALL TABLES IN SCHEMA personel FROM PUBLIC, klinik_personel, personel_islem, klinik_app, klinik_agent, agent_islem;
REVOKE ALL ON SCHEMA personel FROM PUBLIC, klinik_personel, personel_islem, klinik_app, klinik_agent, agent_islem;
REVOKE ALL ON ALL TABLES IN SCHEMA klinik FROM klinik_personel, personel_islem;
REVOKE ALL ON SCHEMA klinik FROM klinik_personel, personel_islem;

-- personel_islem: fonksiyonların sahibi, giriş yapamaz, sadece gereken sütunlar.
GRANT USAGE ON SCHEMA klinik, personel TO personel_islem;
GRANT SELECT, UPDATE (durum, katilim) ON klinik.randevular TO personel_islem;
GRANT INSERT (sahip_adi, telefon, hayvan_adi, hayvan_turu, sebep, randevu_zamani, kvkk_onay)
    ON klinik.randevular TO personel_islem;
GRANT SELECT, INSERT, DELETE ON personel.islem_kaydi TO personel_islem;

ALTER FUNCTION personel._kaydet(text, text, text) OWNER TO personel_islem;
ALTER FUNCTION personel._tarih(text) OWNER TO personel_islem;
ALTER FUNCTION personel._metin(text, integer, integer) OWNER TO personel_islem;
ALTER FUNCTION personel._liste(text, jsonb) OWNER TO personel_islem;
ALTER FUNCTION personel._iptal(text, uuid) OWNER TO personel_islem;
ALTER FUNCTION personel._katilim(text, uuid, text) OWNER TO personel_islem;
ALTER FUNCTION personel._ekle(text, jsonb) OWNER TO personel_islem;
ALTER FUNCTION personel.calistir(text, text) OWNER TO personel_islem;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA personel FROM PUBLIC;

GRANT USAGE ON SCHEMA personel TO klinik_personel;
GRANT EXECUTE ON FUNCTION personel.calistir(text, text) TO klinik_personel;

COMMIT;

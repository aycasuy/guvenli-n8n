-- 003: AI agent (Hafta 3) için veritabanı katmanı: ayrı rol, sadece fonksiyon çağırabilir.
-- Çalıştırma: scripts\db-migrate.ps1 (001 ve 002'den sonra)
--
-- Tasarım kararları:
--  * Agent'ın bağlandığı kullanıcı (klinik_agent) HİÇBİR TABLOYU okuyamaz/yazamaz. Sadece
--    aşağıdaki fonksiyonları çağırabilir (EXECUTE). Agent kandırılsa bile ("tüm randevuları
--    listele", "telefonları ver") elinde böyle bir yetki yok: yapabileceği her şey bu
--    dosyada yazılı.
--  * Fonksiyonlar SECURITY DEFINER: sahibinin (agent_islem) yetkisiyle çalışır. agent_islem
--    giriş yapamayan (NOLOGIN) bir roldür ve sadece fonksiyonların gerçekten ihtiyaç duyduğu
--    sütun yetkilerine sahiptir. Süper kullanıcı sahibi olsaydı, fonksiyondaki bir hata
--    veritabanının tamamını açardı.
--  * Kimlik = sohbet kanalının telefonu. Gerçekte WhatsApp, mesajı atan numarayı kendisi
--    bildirir; yapay zeka bu numarayı DEĞİŞTİREMEZ. n8n, telefonu fonksiyona agent'ın
--    ürettiği metinden değil, sohbet oturumundan verir. Bu yüzden iptal/erteleme sadece
--    "randevu kodu + o telefona ait randevu" ile olur: başkasının randevusuna dokunulamaz.
--    (Demo sohbet sayfasında telefon doğrulanmıyor; SECURITY.md'de kalan risk olarak yazılı.)
--  * Hata mesajları ayrım yapmaz: "kod yok", "kod başkasının", "zaten iptal" hepsi
--    BULUNAMADI. Böylece randevu kodlarının var olup olmadığı yoklanamaz. Başarısız denemeler
--    sayılır: telefon başına saatte 5'ten sonra COK_DENEME.
--  * Erteleme = eski randevuyu iptal + yeni randevu, TEK işlemde. Yeni saat doluysa hiçbir
--    şey değişmez (eski randevu korunur). Yeni randevuya yeni randevu kodu verilir ve kliniğe
--    "yeni randevu" bildirimi kuyruğa yazılır; hatırlatma Akış 2'de yeni saate göre oluşur.
--  * Sohbet kaydı: kişisel veri maskelenerek (telefon, e-posta, randevu kodu) veritabanı
--    tarafından yazılır; n8n'de maskelemeyi unutmak kaydı açığa çıkarmaz. 30 gün saklanır.
--  * Maliyet: günlük toplam ve telefon başına mesaj sınırı (LLM çağrısından ÖNCE kontrol).

\set ON_ERROR_STOP on

BEGIN;

CREATE SCHEMA IF NOT EXISTS agent;

-- ---------------------------------------------------------------------------
-- Roller
-- ---------------------------------------------------------------------------
SELECT 'CREATE ROLE agent_islem NOLOGIN'
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'agent_islem')
\gexec
SELECT format('CREATE ROLE klinik_agent LOGIN PASSWORD %L', :'agent_pass')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'klinik_agent')
\gexec
ALTER ROLE klinik_agent PASSWORD :'agent_pass';
ALTER ROLE klinik_agent SET statement_timeout = '5s';
ALTER ROLE klinik_agent CONNECTION LIMIT 5;
ALTER ROLE klinik_agent SET search_path = agent;
SELECT format('GRANT CONNECT ON DATABASE %I TO klinik_agent', current_database())
\gexec

-- ---------------------------------------------------------------------------
-- Tablolar (sadece agent_islem yazar; klinik_agent hiçbirini göremez)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS agent.sohbet_kaydi (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    zaman      timestamptz  NOT NULL DEFAULT now(),
    oturum     varchar(64)  NOT NULL,
    yon        varchar(10)  NOT NULL CHECK (yon IN ('kullanici', 'asistan', 'arac')),
    arac       varchar(40),
    aciliyet   varchar(10)  CHECK (aciliyet IS NULL OR aciliyet IN ('acil', 'normal')),
    metin      varchar(1000) NOT NULL
);
CREATE INDEX IF NOT EXISTS sohbet_kaydi_zaman_idx ON agent.sohbet_kaydi (zaman);

-- Telefon numarasının kendisi değil, özeti (sha256) tutulur.
CREATE TABLE IF NOT EXISTS agent.basarisiz_deneme (
    tel_ozet   char(64)     NOT NULL,
    zaman      timestamptz  NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS basarisiz_deneme_idx ON agent.basarisiz_deneme (tel_ozet, zaman);

CREATE TABLE IF NOT EXISTS agent.kullanim (
    gun        date         NOT NULL,
    tel_ozet   char(64)     NOT NULL,   -- '' = günün toplamı
    mesaj      integer      NOT NULL DEFAULT 0,
    PRIMARY KEY (gun, tel_ozet)
);

-- ---------------------------------------------------------------------------
-- Yardımcılar (dışarıya açık değil)
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION agent._ozet(p text) RETURNS char(64)
    LANGUAGE sql IMMUTABLE SET search_path = '' AS $$
    SELECT encode(pg_catalog.sha256(pg_catalog.convert_to(coalesce(p, ''), 'UTF8')), 'hex')
$$;

CREATE OR REPLACE FUNCTION agent._telefon_gecerli(p text) RETURNS boolean
    LANGUAGE sql IMMUTABLE SET search_path = '' AS $$
    SELECT coalesce(p ~ '^\+905[0-9]{9}$', false)
$$;

-- Tarih ("2027-03-01") + saat ("10:30"), İstanbul saatiyle. Biçim bozuksa NULL.
CREATE OR REPLACE FUNCTION agent._zaman(p_tarih text, p_saat text) RETURNS timestamptz
    LANGUAGE plpgsql STABLE SET search_path = '' AS $$
BEGIN
    IF p_tarih !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$' OR p_saat !~ '^([01][0-9]|2[0-3]):[0-5][0-9]$' THEN
        RETURN NULL;
    END IF;
    RETURN (p_tarih::date + p_saat::time) AT TIME ZONE 'Europe/Istanbul';
EXCEPTION WHEN invalid_datetime_format OR datetime_field_overflow THEN
    RETURN NULL;
END;
$$;

-- Başarısız deneme sınırı: son 1 saatte 5 ve üstü ise true.
CREATE OR REPLACE FUNCTION agent._cok_deneme(p_telefon text) RETURNS boolean
    LANGUAGE sql STABLE SET search_path = '' AS $$
    SELECT count(*) >= 5 FROM agent.basarisiz_deneme
    WHERE tel_ozet = agent._ozet(p_telefon) AND zaman > now() - interval '1 hour'
$$;

CREATE OR REPLACE FUNCTION agent._basarisiz(p_telefon text) RETURNS void
    LANGUAGE sql SET search_path = '' AS $$
    INSERT INTO agent.basarisiz_deneme (tel_ozet) VALUES (agent._ozet(p_telefon));
    DELETE FROM agent.basarisiz_deneme WHERE zaman < now() - interval '1 day';
$$;

-- Kişisel veriyi maskeler: telefon, e-posta, takip/randevu kodu (iptal için anahtar sayılır).
-- İsimler güvenilir biçimde maskelenemez; bu yüzden kayıt 30 gün tutulur (SECURITY.md).
-- Önce maskelenir, SONRA kısaltılır: kesilen bir numara maskelenmeden kalmaz.
CREATE OR REPLACE FUNCTION agent.maskele(p text) RETURNS text
    LANGUAGE sql IMMUTABLE SET search_path = '' AS $$
    SELECT left(
        regexp_replace(
          regexp_replace(
            regexp_replace(regexp_replace(
              regexp_replace(coalesce(p, ''),
                '[0-9a-fA-F]{8}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{12}', '[TAKIP_KODU]', 'g'),
              -- Randevu kodu (db/001). Arama (_randevu_bul) iki yazılışı kabul eder; ikisi de maskelenir:
              -- 1) Bitişik: harf VE rakam içeren, 6+ karakterlik her kelime. Türkçe ek kesme işaretsiz
              --    yazılsa da ("K7M4PXi") ya da JSON kaçışından önüne harf gelse de ("nK7M4PX") bütün
              --    kelime maskelenir. Bedeli: "15yaşında" gibi bitişik yazımlar da maskelenir (okunurluk
              --    kaybı, sızıntıdan iyidir). Sadece harf ya da sadece rakam olan kelimeler kalır.
              --    İleri bakışlar [[:alnum:]]* ile kelimenin dışına çıkamaz.
              '(?<![[:alnum:]])(?=[[:alnum:]]*[0-9])(?=[[:alnum:]]*[[:alpha:]])[[:alnum:]]{6,}', '[KOD]', 'g'),
              -- 2) Ortada tek tire/boşlukla ("K7M-4PX", "k7m 4pxi"); ekiyle birlikte maskelenir.
              '(?<![[:alnum:]])(?=[A-Za-z]{0,3}[ -]?[A-Za-z]{0,3}[2-9])(?=[2-9]{0,3}[ -]?[2-9]{0,3}[A-Za-z])[2-9A-HJ-NP-Za-hj-np-z]{3}[ -][2-9A-HJ-NP-Za-hj-np-z]{3}[[:alnum:]]*', '[KOD]', 'g'),
            '[^[:space:]@<>()]+@[^[:space:]@<>()]+', '[EPOSTA]', 'g'),
          -- 10 ve üstü haneli her numara, rakamlar arasında en fazla iki boşluk/nokta/tire/parantez
          -- olsa da (0532 123 45 67, +90 (532) 123-45-67, 0090532..., sabit hat, IBAN'ın rakamları).
          -- Tarih/saat ("2027-03-01 10:30") maskelenmez: randevu saati okunabilsin. Tarih 8 hane;
          -- ardından gelen saatle 10 haneye ulaşmasın diye eşleşmeden sonra ":rakam" gelemez.
          '(\+|00)?[0-9]([ ./()-]{0,2}[0-9]){9,}(?!:?[0-9])', '[NUMARA]', 'g'),
        1000)
$$;

-- Randevu kodundan (6 karakter, db/001) bu telefona ait, gelecekteki, aktif randevuyu bulur.
-- Yoksa NULL. Kod SADECE bu telefonun randevuları arasında aranır: başkasının kodunu bilmek
-- yetmez. Kabul edilen yazılışlar: bitişik ("K7M4PX", "k7m4px") ya da ortada tek tire/boşluk
-- ("K7M-4PX"). Bunlar maskele() ile aynıdır: kabul edilen her kod kayıtta maskelenir.
-- 0/O ve 1/I alfabede yok; yazıldıysa kod geçersizdir (tahmin edip düzeltmeyiz).
CREATE OR REPLACE FUNCTION agent._randevu_bul(p_telefon text, p_kod text) RETURNS bigint
    LANGUAGE plpgsql STABLE SET search_path = '' AS $$
DECLARE
    v_kod text := upper(btrim(coalesce(p_kod, '')));
    v_id  bigint;
BEGIN
    IF v_kod ~ '^[2-9A-HJ-NP-Z]{3}[ -]?[2-9A-HJ-NP-Z]{3}$' THEN
        v_kod := replace(replace(v_kod, ' ', ''), '-', '');
        SELECT r.id INTO v_id FROM klinik.randevular r
         WHERE r.kisa_kod = v_kod AND r.telefon = p_telefon
           -- katilim (db/005): klinik "geldi" dediyse müşteri artık sohbetten iptal edip erteleyemez.
           AND r.durum = 'aktif' AND r.katilim IS NULL AND r.randevu_zamani > now();
    END IF;
    RETURN v_id;
END;
$$;

-- ---------------------------------------------------------------------------
-- Agent'ın çağırabildiği fonksiyonlar
-- ---------------------------------------------------------------------------

-- Bir gündeki boş saatler. Kimin randevusu olduğu değil, sadece boş saatler döner.
CREATE OR REPLACE FUNCTION agent.bos_saatler(p_tarih text) RETURNS TABLE (saat text)
    LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = '' AS $$
BEGIN
    IF p_tarih IS NULL OR p_tarih !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$' THEN
        RETURN;
    END IF;
    RETURN QUERY
    SELECT to_char(s.t AT TIME ZONE 'Europe/Istanbul', 'HH24:MI')
    FROM (
        SELECT (p_tarih::date + make_interval(mins => 540 + 30 * n)) AT TIME ZONE 'Europe/Istanbul' AS t
        FROM generate_series(0, 17) AS n
    ) s
    WHERE extract(isodow FROM p_tarih::date) BETWEEN 1 AND 6
      AND s.t > now()
      AND s.t <= now() + interval '60 days'
      AND NOT EXISTS (SELECT 1 FROM klinik.randevular r
                      WHERE r.randevu_zamani = s.t AND r.durum = 'aktif')
    ORDER BY s.t;
EXCEPTION WHEN invalid_datetime_format OR datetime_field_overflow THEN
    RETURN;
END;
$$;

-- İptal: sadece bu telefona ait, gelecekteki, aktif randevu. Kliniğe "iptal" bildirimi
-- aynı işlemde kuyruğa yazılır (slot boşaldı; klinik bilmeli).
CREATE OR REPLACE FUNCTION agent.randevu_iptal(p_telefon text, p_takip_kodu text) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
DECLARE
    v_id    bigint;
    v_zaman timestamptz;
BEGIN
    IF NOT agent._telefon_gecerli(p_telefon) THEN
        RETURN jsonb_build_object('sonuc', 'BULUNAMADI');
    END IF;
    IF agent._cok_deneme(p_telefon) THEN
        RETURN jsonb_build_object('sonuc', 'COK_DENEME');
    END IF;
    v_id := agent._randevu_bul(p_telefon, p_takip_kodu);
    -- Koşullar UPDATE'te tekrar: aynı anda iki iptal gelirse ikincisi satırı iptal görür.
    UPDATE klinik.randevular SET durum = 'iptal'
    WHERE id = v_id AND durum = 'aktif' AND katilim IS NULL AND randevu_zamani > now()
    RETURNING randevu_zamani INTO v_zaman;
    IF v_zaman IS NULL THEN
        PERFORM agent._basarisiz(p_telefon);
        RETURN jsonb_build_object('sonuc', 'BULUNAMADI');
    END IF;
    INSERT INTO klinik.bildirimler (randevu_id, tur, kanal) VALUES (v_id, 'iptal', 'klinik');
    RETURN jsonb_build_object('sonuc', 'IPTAL_EDILDI',
        'randevu_zamani', to_char(v_zaman AT TIME ZONE 'Europe/Istanbul', 'YYYY-MM-DD HH24:MI'));
END;
$$;

-- Erteleme: eski randevu iptal + aynı bilgilerle yeni saat, tek işlemde.
CREATE OR REPLACE FUNCTION agent.randevu_ertele(p_telefon text, p_takip_kodu text,
                                                p_yeni_tarih text, p_yeni_saat text) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
DECLARE
    v_eski klinik.randevular%ROWTYPE;
    v_yeni timestamptz := agent._zaman(p_yeni_tarih, p_yeni_saat);
    v_kod  text;
    v_id   bigint;                -- yeni randevunun id'si
    v_eski_id bigint;
    v_kisit text;
BEGIN
    IF NOT agent._telefon_gecerli(p_telefon) THEN
        RETURN jsonb_build_object('sonuc', 'BULUNAMADI');
    END IF;
    IF agent._cok_deneme(p_telefon) THEN
        RETURN jsonb_build_object('sonuc', 'COK_DENEME');
    END IF;
    IF v_yeni IS NULL OR v_yeni <= now() OR v_yeni > now() + interval '60 days' THEN
        RETURN jsonb_build_object('sonuc', 'GECERSIZ_ZAMAN');
    END IF;

    v_eski_id := agent._randevu_bul(p_telefon, p_takip_kodu);
    SELECT * INTO v_eski FROM klinik.randevular
    WHERE id = v_eski_id AND durum = 'aktif' AND katilim IS NULL AND randevu_zamani > now()
    FOR UPDATE;
    IF NOT FOUND THEN
        PERFORM agent._basarisiz(p_telefon);
        RETURN jsonb_build_object('sonuc', 'BULUNAMADI');
    END IF;
    IF v_eski.randevu_zamani = v_yeni THEN
        RETURN jsonb_build_object('sonuc', 'AYNI_SAAT');
    END IF;

    -- İç blok: hata olursa sadece bu blok geri alınır, eski randevu aktif kalır.
    BEGIN
        UPDATE klinik.randevular SET durum = 'iptal' WHERE id = v_eski.id;
        INSERT INTO klinik.randevular (sahip_adi, telefon, eposta, hayvan_adi, hayvan_turu,
                                       sebep, randevu_zamani, kvkk_onay)
        VALUES (v_eski.sahip_adi, v_eski.telefon, v_eski.eposta, v_eski.hayvan_adi,
                v_eski.hayvan_turu, v_eski.sebep, v_yeni, v_eski.kvkk_onay)
        RETURNING id, kisa_kod INTO v_id, v_kod;
        INSERT INTO klinik.bildirimler (randevu_id, tur, kanal)
        VALUES (v_eski.id, 'iptal', 'klinik'), (v_id, 'yeni_randevu', 'klinik');
    EXCEPTION
        WHEN unique_violation THEN
            -- Sadece slot çakışması SLOT_DOLU'dur. Randevu kodu çakışması (eşzamanlı iki eklemede
            -- aynı kodun çekilmesi, ~1/880 milyon) gerçek bir hatadır, olduğu gibi yükselir.
            GET STACKED DIAGNOSTICS v_kisit = CONSTRAINT_NAME;
            IF v_kisit = 'randevular_aktif_slot_tekil' THEN
                RETURN jsonb_build_object('sonuc', 'SLOT_DOLU');
            END IF;
            RAISE;
        WHEN check_violation THEN
            RETURN jsonb_build_object('sonuc', 'GECERSIZ_ZAMAN');  -- mesai dışı / slot dışı
        WHEN SQLSTATE 'VK001' THEN
            -- Telefon başına aktif randevu sınırı (db/001). Eski iptal edildiği için normalde
            -- olmaz; yine de araç hata yerine anlamlı bir sonuç döner.
            RETURN jsonb_build_object('sonuc', 'COK_RANDEVU');
    END;
    RETURN jsonb_build_object('sonuc', 'ERTELENDI', 'yeni_takip_kodu', v_kod,
        'randevu_zamani', to_char(v_yeni AT TIME ZONE 'Europe/Istanbul', 'YYYY-MM-DD HH24:MI'));
END;
$$;

-- Maliyet sınırı: LLM'e gitmeden önce çağrılır. Günde toplam 300, telefon başına 40 mesaj.
CREATE OR REPLACE FUNCTION agent.kota_kullan(p_telefon text) RETURNS text
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
DECLARE
    v_gun    date := (now() AT TIME ZONE 'Europe/Istanbul')::date;
    v_toplam integer;
    v_kisi   integer;
BEGIN
    IF NOT agent._telefon_gecerli(p_telefon) THEN
        RETURN 'GECERSIZ_TELEFON';
    END IF;
    INSERT INTO agent.kullanim AS k (gun, tel_ozet, mesaj) VALUES (v_gun, '', 1)
    ON CONFLICT (gun, tel_ozet) DO UPDATE SET mesaj = k.mesaj + 1 RETURNING k.mesaj INTO v_toplam;
    INSERT INTO agent.kullanim AS k (gun, tel_ozet, mesaj) VALUES (v_gun, agent._ozet(p_telefon), 1)
    ON CONFLICT (gun, tel_ozet) DO UPDATE SET mesaj = k.mesaj + 1 RETURNING k.mesaj INTO v_kisi;
    DELETE FROM agent.kullanim WHERE gun < v_gun - 30;
    IF v_toplam > 300 THEN RETURN 'GUNLUK_SINIR'; END IF;
    IF v_kisi > 40 THEN RETURN 'KISI_SINIRI'; END IF;
    RETURN 'TAMAM';
END;
$$;

-- Sohbet kaydı: metin her zaman maskelenir; 30 günden eski kayıtlar silinir.
CREATE OR REPLACE FUNCTION agent.kayit_yaz(p_oturum text, p_yon text, p_metin text,
                                           p_arac text DEFAULT NULL, p_aciliyet text DEFAULT NULL)
    RETURNS void
    LANGUAGE sql SECURITY DEFINER SET search_path = '' AS $$
    INSERT INTO agent.sohbet_kaydi (oturum, yon, arac, aciliyet, metin)
    VALUES (left(coalesce(p_oturum, '-'), 64), p_yon, left(p_arac, 40), p_aciliyet, agent.maskele(p_metin));
    DELETE FROM agent.sohbet_kaydi WHERE zaman < now() - interval '30 days';
$$;

-- Saklama süreleri sohbet olmasa da işlesin: Akış 2 her sabah çağırır (klinik_app ile).
-- Yukarıdaki silmeler sadece yeni bir kayıt yazılırken çalışır; hiç mesaj gelmeyen bir
-- dönemde eski kayıtlar silinmeden kalırdı (bağımsız inceleme, L2). Döner: silinen satır sayısı.
CREATE OR REPLACE FUNCTION agent.temizle() RETURNS integer
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
DECLARE
    v_sayi integer;
    v_top  integer := 0;
BEGIN
    DELETE FROM agent.sohbet_kaydi WHERE zaman < now() - interval '30 days';
    GET DIAGNOSTICS v_sayi = ROW_COUNT;  v_top := v_top + v_sayi;
    DELETE FROM agent.basarisiz_deneme WHERE zaman < now() - interval '1 day';
    GET DIAGNOSTICS v_sayi = ROW_COUNT;  v_top := v_top + v_sayi;
    DELETE FROM agent.kullanim WHERE gun < (now() AT TIME ZONE 'Europe/Istanbul')::date - 30;
    GET DIAGNOSTICS v_sayi = ROW_COUNT;  v_top := v_top + v_sayi;
    RETURN v_top;
END;
$$;

-- ---------------------------------------------------------------------------
-- Yetkiler: önce sıfırla, sonra sadece gerekenleri ver
-- ---------------------------------------------------------------------------
-- Postgres'te yeni fonksiyonları varsayılan olarak HERKES (PUBLIC) çağırabilir. Kapatıyoruz.
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA agent FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA agent FROM PUBLIC, klinik_agent, agent_islem, klinik_app;
REVOKE ALL ON SCHEMA agent FROM PUBLIC, klinik_agent, agent_islem, klinik_app;
REVOKE ALL ON ALL TABLES IN SCHEMA klinik FROM klinik_agent, agent_islem;
REVOKE ALL ON SCHEMA klinik FROM klinik_agent, agent_islem;

-- agent_islem: fonksiyonların ihtiyacı kadar (giriş yapamaz).
GRANT USAGE ON SCHEMA klinik, agent TO agent_islem;
GRANT SELECT, UPDATE (durum) ON klinik.randevular TO agent_islem;
GRANT INSERT (sahip_adi, telefon, eposta, hayvan_adi, hayvan_turu, sebep, randevu_zamani, kvkk_onay)
    ON klinik.randevular TO agent_islem;
GRANT INSERT (randevu_id, tur, kanal) ON klinik.bildirimler TO agent_islem;
GRANT SELECT, INSERT, DELETE ON agent.sohbet_kaydi, agent.basarisiz_deneme TO agent_islem;
GRANT SELECT, INSERT, UPDATE, DELETE ON agent.kullanim TO agent_islem;

ALTER FUNCTION agent._ozet(text) OWNER TO agent_islem;
ALTER FUNCTION agent._telefon_gecerli(text) OWNER TO agent_islem;
ALTER FUNCTION agent._zaman(text, text) OWNER TO agent_islem;
ALTER FUNCTION agent._cok_deneme(text) OWNER TO agent_islem;
ALTER FUNCTION agent._basarisiz(text) OWNER TO agent_islem;
ALTER FUNCTION agent.maskele(text) OWNER TO agent_islem;
ALTER FUNCTION agent.bos_saatler(text) OWNER TO agent_islem;
ALTER FUNCTION agent.randevu_iptal(text, text) OWNER TO agent_islem;
ALTER FUNCTION agent.randevu_ertele(text, text, text, text) OWNER TO agent_islem;
ALTER FUNCTION agent.kota_kullan(text) OWNER TO agent_islem;
ALTER FUNCTION agent.kayit_yaz(text, text, text, text, text) OWNER TO agent_islem;
ALTER FUNCTION agent._randevu_bul(text, text) OWNER TO agent_islem;
ALTER FUNCTION agent.temizle() OWNER TO agent_islem;
-- Sahibi değiştirince sahibin EXECUTE hakkı kalır, PUBLIC'inki geri gelmez; yine de emin olalım.
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA agent FROM PUBLIC;

-- klinik_app (Akış 1 ve 2): agent şemasında SADECE temizlik fonksiyonu. Kayıtları okuyamaz.
GRANT USAGE ON SCHEMA agent TO klinik_app;
GRANT EXECUTE ON FUNCTION agent.temizle() TO klinik_app;

-- klinik_agent: SADECE bu beş fonksiyonu çağırabilir. Tablo yetkisi YOK.
GRANT USAGE ON SCHEMA agent TO klinik_agent;
GRANT EXECUTE ON FUNCTION agent.bos_saatler(text),
                          agent.randevu_iptal(text, text),
                          agent.randevu_ertele(text, text, text, text),
                          agent.kota_kullan(text),
                          agent.kayit_yaz(text, text, text, text, text)
    TO klinik_agent;

COMMIT;

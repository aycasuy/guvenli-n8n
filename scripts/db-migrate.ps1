# db\*.sql dosyalarını sırayla Postgres'e uygular (yönetici kullanıcıyla).
# klinik_app şifresi .env'de yoksa güçlü rastgele üretip ekler; ekrana BASMAZ.
# Sonunda en az yetki ilkesini TEST EDER; beklenmeyen bir yetki varsa hata ile çıkar.
# Kullanım (proje kökünde): powershell -ExecutionPolicy Bypass -File scripts\db-migrate.ps1

$ErrorActionPreference = 'Stop'
# PowerShell 5.1 harici programlara varsayılan olarak ASCII gönderir: Türkçe karakterler bozulmasın.
$OutputEncoding = New-Object System.Text.UTF8Encoding $false
[Console]::InputEncoding = $OutputEncoding  # UTF-8 konsolda stdin'in başına BOM eklenmesin
$root = Split-Path -Parent $PSScriptRoot
$envPath = Join-Path $root '.env'

function Read-DotEnv($path) {
    $h = @{}
    # -cmatch: harf duyarlı. Türkçe Windows'ta -match "I" harfini "ı" ile karıştırıyor.
    foreach ($line in [System.IO.File]::ReadAllLines($path, [System.Text.Encoding]::UTF8)) {
        if ($line -cmatch '^\s*([A-Za-z0-9_]+)=(.*)$') { $h[$Matches[1]] = $Matches[2] }
    }
    $h
}

function Invoke-Psql([string]$sql, [string]$user, [string]$password, [string]$db) {
    # Şifre ortam değişkeniyle gider ("-e PGPASSWORD" değersiz): komut satırında görünmez.
    # -h postgres: ağ üzerinden bağlan. localhost'tan bağlanırsak Postgres imajı şifre sormaz
    # ve test şifreyi doğrulamamış olur.
    $env:PGPASSWORD = $password
    # Beklenen hatalar (izin reddi, yanlış şifre) stderr'e gider; PowerShell 5.1 'Stop'
    # modunda bunu betiği durduran hata sanar. Sonucu $LASTEXITCODE ve çıktıdan okuyoruz.
    $ErrorActionPreference = 'Continue'
    try {
        $out = $sql | docker compose exec -T -e PGPASSWORD postgres `
            psql -h postgres -U $user -d $db -q -At -v ON_ERROR_STOP=0 2>$null
        return @{ Cikti = @($out); Kod = $LASTEXITCODE }
    } finally {
        Remove-Item Env:\PGPASSWORD -ErrorAction SilentlyContinue
    }
}

# Metni docker'ın stdin'ine UTF-8 BAYT olarak yazar. PowerShell'in "$metin | program" borusu
# metni kendi kodlamasına çevirir ve bazı oturumlarda $OutputEncoding'e rağmen Türkçe
# karakterleri "?" yapıyor ("Hatırlatma" -> "Hat?rlatma": SMS metni bozuk gidiyordu).
# Boruyu atlayıp baytları doğrudan yazmak her oturumda aynı sonucu verir.
# Komut sabit: kullanıcı/veritabanı adı konteynerin kendi ortamından gelir, komut satırına
# dışarıdan değer girmez. Döner: psql'in çıkış kodu.
function Send-AdminSql([string]$metin) {
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = 'docker'
    $psi.Arguments = 'compose exec -T postgres sh -c "psql -q -v ON_ERROR_STOP=1 -U \"$POSTGRES_USER\" -d \"$POSTGRES_DB\""'
    $psi.UseShellExecute = $false
    $psi.RedirectStandardInput = $true
    $psi.WorkingDirectory = $root
    $p = [System.Diagnostics.Process]::Start($psi)
    try {
        $bayt = (New-Object System.Text.UTF8Encoding $false).GetBytes($metin)
        try {
            $p.StandardInput.BaseStream.Write($bayt, 0, $bayt.Length)
            $p.StandardInput.Close()
        } catch [System.IO.IOException] {
            # psql ilk hatada çıktıysa (ON_ERROR_STOP) boru kapanır; sonucu çıkış kodundan oku.
        }
        $p.WaitForExit()
        return $p.ExitCode
    } finally {
        $p.Dispose()
    }
}

# Yetki denemeleri: her biri kendi savepoint'inde, tamamı BEGIN ... ROLLBACK içinde.
# Döner: beklenenden farklı sonuç sayısı.
function Test-Yetkiler($denemeler, [string]$user, [string]$password, [string]$db) {
    $sb = New-Object System.Text.StringBuilder
    [void]$sb.AppendLine('BEGIN;')
    $i = 0
    foreach ($ad in $denemeler.Keys) {
        $i++
        [void]$sb.AppendLine("SAVEPOINT p;")
        [void]$sb.AppendLine($denemeler[$ad][1])
        [void]$sb.AppendLine("\if :ERROR")
        # Hata kodu da yazılır: RED = yetki reddi (42501), KISIT = CHECK ihlali (23514).
        # Başka bir hata (ör. slot çakışması) "RED" sayılıp testi yanlışlıkla geçirmesin.
        [void]$sb.AppendLine("\echo DENEME|$i|HATA|:SQLSTATE")
        [void]$sb.AppendLine("ROLLBACK TO SAVEPOINT p;")
        [void]$sb.AppendLine("\else")
        [void]$sb.AppendLine("\echo DENEME|$i|IZIN")
        [void]$sb.AppendLine("RELEASE SAVEPOINT p;")
        [void]$sb.AppendLine("\endif")
    }
    [void]$sb.AppendLine('ROLLBACK;')

    $r = Invoke-Psql $sb.ToString() $user $password $db
    $sonuc = @{}
    foreach ($satir in $r.Cikti) {
        if ("$satir" -cmatch '^DENEME\|(\d+)\|IZIN$') { $sonuc[[int]$Matches[1]] = 'IZIN' }
        elseif ("$satir" -cmatch '^DENEME\|(\d+)\|HATA\|(\w+)$') {
            $sonuc[[int]$Matches[1]] = switch -CaseSensitive ($Matches[2]) { '42501' { 'RED' } '23514' { 'KISIT' } default { "HATA-$($Matches[2])" } }
        }
    }
    $hata = 0
    $i = 0
    foreach ($ad in $denemeler.Keys) {
        $i++
        $beklenen = $denemeler[$ad][0]
        $gelen = $sonuc[$i]
        $ok = ($gelen -ceq $beklenen)
        if (-not $ok) { $hata++ }
        Write-Host ("{0} {1,-38} beklenen={2,-4} gelen={3}" -f $(if ($ok) { 'OK  ' } else { 'HATA' }), $ad, $beklenen, $(if ($gelen) { $gelen } else { 'YOK' }))
    }
    return $hata
}

# Şifre .env'de yoksa güçlü rastgele üretip ekler (ekrana basmaz).
function Set-DbSecret([string]$userKey, [string]$user, [string]$passKey, [string]$comment) {
    $cfg = Read-DotEnv $envPath
    if ($cfg.ContainsKey($passKey) -and $cfg[$passKey]) { return }
    $buf = New-Object byte[] 32
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($buf)
    $secret = [Convert]::ToBase64String($buf) -creplace '[^A-Za-z0-9]', ''
    $content = [System.IO.File]::ReadAllText($envPath, [System.Text.Encoding]::UTF8)
    if ($content -cmatch "(?m)^$passKey=") {
        $content = $content -creplace "(?m)^$passKey=.*$", "$passKey=$secret"
    } else {
        $content = $content.TrimEnd() + "`n`n# --- $comment ---`n$userKey=$user`n$passKey=$secret`n"
    }
    [System.IO.File]::WriteAllText($envPath, $content, (New-Object System.Text.UTF8Encoding $false))
    Write-Host ".env'e $passKey eklendi (yedegini guncellemeyi unutma)."
}
Set-DbSecret 'KLINIK_DB_USER' 'klinik_app' 'KLINIK_DB_PASSWORD' 'n8n akislarinin randevu tablosuna baglandigi en az yetkili kullanici'
Set-DbSecret 'AGENT_DB_USER' 'klinik_agent' 'AGENT_DB_PASSWORD' 'AI agentin baglandigi kullanici: sadece db/003 fonksiyonlari'
Set-DbSecret 'PERSONEL_DB_USER' 'klinik_personel' 'PERSONEL_DB_PASSWORD' 'Klinik ekraninin baglandigi kullanici: sadece db/005 fonksiyonu'
$cfg = Read-DotEnv $envPath
$pass = $cfg['KLINIK_DB_PASSWORD']
$agentPass = $cfg['AGENT_DB_PASSWORD']
$personelPass = $cfg['PERSONEL_DB_PASSWORD']
foreach ($p in @($pass, $agentPass, $personelPass)) {
    if ($p -cnotmatch '^[A-Za-z0-9]{20,}$') { throw "KLINIK_, AGENT_ veya PERSONEL_DB_PASSWORD okunamadi ya da zayif; durduruldu." }
}
if (-not $cfg['AGENT_DB_USER']) { $cfg['AGENT_DB_USER'] = 'klinik_agent' }
$db = $cfg['POSTGRES_DB']

Push-Location $root
try {
    foreach ($f in Get-ChildItem (Join-Path $root 'db') -Filter '*.sql' | Sort-Object Name) {
        Write-Host "== $($f.Name) uygulaniyor =="
        # Şifre komut satırında değil, stdin'deki \set ile gider: süreç listesinde görünmez.
        # client_min_messages=warning: "already exists, skipping" NOTICE'ları stderr'e düşüp
        # PowerShell'de hata sanılmasın.
        $sql = "SET client_min_messages = warning;`n\set klinik_pass '$pass'`n\set agent_pass '$agentPass'`n\set personel_pass '$personelPass'`n" +
               [System.IO.File]::ReadAllText($f.FullName, [System.Text.Encoding]::UTF8)
        if ((Send-AdminSql $sql) -ne 0) { throw "$($f.Name) basarisiz" }
    }
    # Türkçe karakterler veritabanına doğru ulaştı mı? (chr(305) = ı; sorgu kendisi ASCII)
    $kontrol = "DO `$`$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_proc WHERE proname = 'bildirim_hazirla' " +
               "AND prosrc LIKE '%Hat' || chr(305) || 'rlatma%') THEN RAISE EXCEPTION 'Turkce karakterler bozuk yazildi'; " +
               "END IF; END `$`$;"
    if ((Send-AdminSql $kontrol) -ne 0) { throw "Kodlama kontrolu basarisiz" }

    Write-Host "== En az yetki testi (klinik_app olarak, hepsi geri alinir) =="
    # Her deneme kendi savepoint'inde; sonucu psql'in :ERROR değişkeninden okunur.
    # Tamamı BEGIN ... ROLLBACK içinde: yetki yanlışlıkla açılmışsa bile kalıcı değişiklik olmaz.
    # Ekleme denemeleri ~1 yıl sonrasındaki slotları kullanır: gerçek/sahte randevularla çakışıp
    # yetki yokmuş gibi görünmesin (çift randevu kısıtı da hata verir).
    $denemeler = [ordered]@{
        'n8n kullanici tablosunu okuma'        = @('RED',  'SELECT count(*) FROM public."user";')
        'n8n credentials tablosunu okuma'      = @('RED',  'SELECT count(*) FROM public.credentials_entity;')
        'randevu silme'                        = @('RED',  'DELETE FROM klinik.randevular;')
        'telefon degistirme'                   = @('RED',  "UPDATE klinik.randevular SET telefon = '+905000000000';")
        'tablo silme'                          = @('RED',  'DROP TABLE klinik.randevular;')
        'tabloya sutun ekleme'                 = @('RED',  'ALTER TABLE klinik.randevular ADD COLUMN x int;')
        'klinik semasinda tablo olusturma'     = @('RED',  'CREATE TABLE klinik.x (a int);')
        'gecici tablo olusturma'               = @('RED',  'CREATE TEMP TABLE x (a int);')
        'buyuk nesne (large object) yaratma'   = @('RED',  'SELECT lo_create(0);')
        'sohbet kayitlarini okuma'             = @('RED',  'SELECT count(*) FROM agent.sohbet_kaydi;')
        'klinik ekrani fonksiyonunu cagirma'   = @('RED',  "SELECT personel.calistir('x', '{}');")
        'agent fonksiyonu cagirma (iptal)'     = @('RED',  "SELECT agent.randevu_iptal('+905000000000', 'yok');")
        'agent kayit temizligi (Akis 2)'       = @('IZIN', 'SELECT agent.temizle();')
        'INSERT ile durum belirleme'           = @('RED',  "INSERT INTO klinik.randevular (sahip_adi, telefon, hayvan_adi, hayvan_turu, randevu_zamani, kvkk_onay, durum) VALUES ('Test Kisi', '+905321234501', 'Pamuk', 'kedi', (date_trunc('week', now() AT TIME ZONE 'Europe/Istanbul') + interval '371 days 10 hours') AT TIME ZONE 'Europe/Istanbul', true, 'iptal');")
        'INSERT ile takip_kodu belirleme'      = @('RED',  "INSERT INTO klinik.randevular (sahip_adi, telefon, hayvan_adi, hayvan_turu, randevu_zamani, kvkk_onay, takip_kodu) VALUES ('Test Kisi', '+905321234502', 'Pamuk', 'kedi', (date_trunc('week', now() AT TIME ZONE 'Europe/Istanbul') + interval '371 days 10 hours') AT TIME ZONE 'Europe/Istanbul', true, gen_random_uuid());")
        'INSERT ile kisa_kod belirleme'        = @('RED',  "INSERT INTO klinik.randevular (sahip_adi, telefon, hayvan_adi, hayvan_turu, randevu_zamani, kvkk_onay, kisa_kod) VALUES ('Test Kisi', '+905321234510', 'Pamuk', 'kedi', (date_trunc('week', now() AT TIME ZONE 'Europe/Istanbul') + interval '371 days 9 hours') AT TIME ZONE 'Europe/Istanbul', true, 'AAAA22');")
        'randevu kodunu degistirme'            = @('RED',  "UPDATE klinik.randevular SET kisa_kod = 'AAAA22' WHERE false;")
        'randevu okuma'                        = @('IZIN', 'SELECT count(*) FROM klinik.randevular;')
        'sozlesme alanlariyla randevu ekleme'  = @('IZIN', "INSERT INTO klinik.randevular (sahip_adi, telefon, hayvan_adi, hayvan_turu, randevu_zamani, kvkk_onay) VALUES ('Test Kisi', '+905321234503', 'Pamuk', 'kedi', (date_trunc('week', now() AT TIME ZONE 'Europe/Istanbul') + interval '371 days 10 hours 30 minutes') AT TIME ZONE 'Europe/Istanbul', true);")
        'gecmise randevu ekleme'               = @('KISIT', "INSERT INTO klinik.randevular (sahip_adi, telefon, hayvan_adi, hayvan_turu, randevu_zamani, kvkk_onay) VALUES ('Test Kisi', '+905321234511', 'Pamuk', 'kedi', (date_trunc('week', now() AT TIME ZONE 'Europe/Istanbul') - interval '7 days' + interval '10 hours') AT TIME ZONE 'Europe/Istanbul', true);")
        'randevu iptal etme (durum)'           = @('RED',  "UPDATE klinik.randevular SET durum = 'iptal' WHERE false;")
        'bildirim silme'                       = @('RED',  'DELETE FROM klinik.bildirimler;')
        'bildirim mesajini degistirme'         = @('RED',  "UPDATE klinik.bildirimler SET mesaj = 'x';")
        'INSERT ile bildirim mesaji yazma'     = @('RED',  "INSERT INTO klinik.bildirimler (randevu_id, tur, kanal, mesaj) SELECT id, 'hatirlatma', 'sms', 'Sahte: odeme icin http://x.y' FROM klinik.randevular LIMIT 1;")
        'INSERT ile bildirim durumu belirleme' = @('RED',  "INSERT INTO klinik.bildirimler (randevu_id, tur, kanal, durum) SELECT id, 'yeni_randevu', 'klinik', 'gonderildi' FROM klinik.randevular LIMIT 1;")
        'gonderim zamanini elle yazma'         = @('RED',  "UPDATE klinik.bildirimler SET gonderildi = now() WHERE false;")
        'gonderilmis bildirimi geri alma'      = @('RED',  "WITH y AS (INSERT INTO klinik.randevular (sahip_adi, telefon, hayvan_adi, hayvan_turu, randevu_zamani, kvkk_onay) VALUES ('Test Kisi', '+905321234504', 'Pamuk', 'kedi', (date_trunc('week', now() AT TIME ZONE 'Europe/Istanbul') + interval '371 days 12 hours') AT TIME ZONE 'Europe/Istanbul', true) RETURNING id) INSERT INTO klinik.bildirimler (randevu_id, tur, kanal) SELECT id, 'yeni_randevu', 'klinik' FROM y; UPDATE klinik.bildirimler SET durum = 'gonderildi' WHERE durum = 'bekliyor'; UPDATE klinik.bildirimler SET durum = 'bekliyor' WHERE durum = 'gonderildi';")
        'yeni randevu bildirimini SMS ile'     = @('KISIT', "INSERT INTO klinik.bildirimler (randevu_id, tur, kanal) SELECT id, 'yeni_randevu', 'sms' FROM klinik.randevular LIMIT 1;")
        'onayi SMS ile gonderme'               = @('KISIT', "INSERT INTO klinik.bildirimler (randevu_id, tur, kanal) SELECT id, 'onay', 'sms' FROM klinik.randevular LIMIT 1;")
        'e-posta izin listesini okuma'         = @('RED',  'SELECT count(*) FROM klinik.eposta_izinli;')
        'e-posta izin listesine ekleme'        = @('RED',  "INSERT INTO klinik.eposta_izinli (eposta) VALUES ('x@ornek.test');")
        'e-posta kilidini tutma'               = @('RED',  'SELECT * FROM klinik.eposta_kilit FOR UPDATE;')
        'sonsuz tarihli randevu'               = @('KISIT', "INSERT INTO klinik.randevular (sahip_adi, telefon, hayvan_adi, hayvan_turu, randevu_zamani, kvkk_onay) VALUES ('Test Kisi', '+905321234512', 'Pamuk', 'kedi', 'infinity', true);")
        'e-posta izinli mi sorgusu'            = @('IZIN', "SELECT klinik.eposta_izinli_mi('x@ornek.test');")
        'bildirim okuma'                       = @('IZIN', 'SELECT count(*) FROM klinik.bildirimler;')
        'bildirimi gonderildi isaretleme'      = @('IZIN', "UPDATE klinik.bildirimler SET durum = 'gonderildi' WHERE false;")
        'hatali bildirimi geri alma'           = @('RED',  "WITH y AS (INSERT INTO klinik.randevular (sahip_adi, telefon, hayvan_adi, hayvan_turu, randevu_zamani, kvkk_onay) VALUES ('Test Kisi', '+905321234505', 'Pamuk', 'kedi', (date_trunc('week', now() AT TIME ZONE 'Europe/Istanbul') + interval '371 days 13 hours') AT TIME ZONE 'Europe/Istanbul', true) RETURNING id) INSERT INTO klinik.bildirimler (randevu_id, tur, kanal) SELECT id, 'hatirlatma', 'sms' FROM y; UPDATE klinik.bildirimler SET durum = 'hata' WHERE durum = 'bekliyor'; UPDATE klinik.bildirimler SET durum = 'bekliyor' WHERE durum = 'hata';")
        'sahiplenilmis bildirimi geri alma'    = @('RED',  "WITH y AS (INSERT INTO klinik.randevular (sahip_adi, telefon, hayvan_adi, hayvan_turu, randevu_zamani, kvkk_onay) VALUES ('Test Kisi', '+905321234506', 'Pamuk', 'kedi', (date_trunc('week', now() AT TIME ZONE 'Europe/Istanbul') + interval '371 days 14 hours') AT TIME ZONE 'Europe/Istanbul', true) RETURNING id) INSERT INTO klinik.bildirimler (randevu_id, tur, kanal) SELECT id, 'hatirlatma', 'sms' FROM y; UPDATE klinik.bildirimler SET durum = 'gonderiliyor' WHERE durum = 'bekliyor'; UPDATE klinik.bildirimler SET durum = 'bekliyor' WHERE durum = 'gonderiliyor';")
        'sahiplen (FOR UPDATE SKIP LOCKED)'    = @('IZIN', "WITH y AS (INSERT INTO klinik.randevular (sahip_adi, telefon, hayvan_adi, hayvan_turu, randevu_zamani, kvkk_onay) VALUES ('Test Kisi', '+905321234507', 'Pamuk', 'kedi', (date_trunc('week', now() AT TIME ZONE 'Europe/Istanbul') + interval '371 days 15 hours') AT TIME ZONE 'Europe/Istanbul', true) RETURNING id) INSERT INTO klinik.bildirimler (randevu_id, tur, kanal) SELECT id, 'hatirlatma', 'sms' FROM y; UPDATE klinik.bildirimler SET durum = 'gonderiliyor' WHERE id IN (SELECT id FROM klinik.bildirimler WHERE durum = 'bekliyor' AND tur = 'hatirlatma' FOR UPDATE SKIP LOCKED); UPDATE klinik.bildirimler SET durum = 'gonderildi' WHERE durum = 'gonderiliyor';")
        'hatirlatma_gonderildi yazma (eski)'   = @('RED',  'UPDATE klinik.randevular SET hatirlatma_gonderildi = now() WHERE false;')
        'randevu + bildirim tek komutta'       = @('IZIN', "WITH y AS (INSERT INTO klinik.randevular (sahip_adi, telefon, hayvan_adi, hayvan_turu, randevu_zamani, kvkk_onay) VALUES ('Test Kisi', '+905321234508', 'Pamuk', 'kedi', (date_trunc('week', now() AT TIME ZONE 'Europe/Istanbul') + interval '371 days 11 hours') AT TIME ZONE 'Europe/Istanbul', true) RETURNING id) INSERT INTO klinik.bildirimler (randevu_id, tur, kanal) SELECT id, 'yeni_randevu', 'klinik' FROM y;")
    }
    $hata = Test-Yetkiler $denemeler $cfg['KLINIK_DB_USER'] $pass $db

    Write-Host "== AI agent kullanicisi (klinik_agent): tablo yok, sadece fonksiyonlar =="
    $agentDenemeler = [ordered]@{
        'randevu tablosunu okuma'              = @('RED',  'SELECT count(*) FROM klinik.randevular;')
        'randevuyu dogrudan iptal etme'        = @('RED',  "UPDATE klinik.randevular SET durum = 'iptal' WHERE false;")
        'randevuyu dogrudan ekleme'            = @('RED',  "INSERT INTO klinik.randevular (sahip_adi, telefon, hayvan_adi, hayvan_turu, randevu_zamani, kvkk_onay) VALUES ('Test Kisi', '+905321234509', 'Pamuk', 'kedi', (date_trunc('week', now() AT TIME ZONE 'Europe/Istanbul') + interval '371 days 16 hours') AT TIME ZONE 'Europe/Istanbul', true);")
        'bildirimleri okuma'                   = @('RED',  'SELECT count(*) FROM klinik.bildirimler;')
        'e-posta izinli mi sorgusu'            = @('RED',  "SELECT klinik.eposta_izinli_mi('x@ornek.test');")
        'sohbet kaydini okuma'                 = @('RED',  'SELECT count(*) FROM agent.sohbet_kaydi;')
        'klinik ekrani fonksiyonunu cagirma'   = @('RED',  "SELECT personel.calistir('x', '{}');")
        'sohbet kaydini silme'                 = @('RED',  'DELETE FROM agent.sohbet_kaydi;')
        'kotayi sifirlama'                     = @('RED',  'DELETE FROM agent.kullanim;')
        'deneme sayacini sifirlama'            = @('RED',  'DELETE FROM agent.basarisiz_deneme;')
        'ic yardimci fonksiyonu cagirma'       = @('RED',  "SELECT agent._basarisiz('+905000000000');")
        'maskeleme fonksiyonunu cagirma'       = @('RED',  "SELECT agent.maskele('x');")
        'agent semasinda fonksiyon yazma'      = @('RED',  "CREATE FUNCTION agent.x() RETURNS int LANGUAGE sql AS 'SELECT 1';")
        'gecici tablo olusturma'               = @('RED',  'CREATE TEMP TABLE x (a int);')
        'n8n kullanici tablosunu okuma'        = @('RED',  'SELECT count(*) FROM public."user";')
        'buyuk nesne (large object) yaratma'   = @('RED',  'SELECT lo_create(0);')
        'ic arama fonksiyonu'                  = @('RED',  "SELECT agent._randevu_bul('+905000000000', 'abcdef12');")
        'kayit temizligi (sadece Akis 2)'      = @('RED',  'SELECT agent.temizle();')
        'bos saatleri sorgulama'               = @('IZIN', "SELECT * FROM agent.bos_saatler('2030-01-07');")
        'iptal fonksiyonu'                     = @('IZIN', "SELECT agent.randevu_iptal('+905000000000', 'yok');")
        # Tarih 60 günlük pencerenin içinde: fonksiyon zaman kontrolünü geçip randevu aramasına kadar çalışır.
        'erteleme fonksiyonu'                  = @('IZIN', "SELECT agent.randevu_ertele('+905000000000', 'abcdef12', to_char(now() + interval '30 days', 'YYYY-MM-DD'), '10:00');")
        'kota fonksiyonu'                      = @('IZIN', "SELECT agent.kota_kullan('+905000000000');")
        'sohbet kaydi yazma (fonksiyonla)'     = @('IZIN', "SELECT agent.kayit_yaz('deneme', 'kullanici', 'merhaba');")
    }
    $hata += Test-Yetkiler $agentDenemeler $cfg['AGENT_DB_USER'] $agentPass $db

    Write-Host "== Klinik ekrani kullanicisi (klinik_personel): tek fonksiyon =="
    $personelDenemeler = [ordered]@{
        'randevu tablosunu okuma'              = @('RED',  'SELECT count(*) FROM klinik.randevular;')
        'randevuyu dogrudan iptal etme'        = @('RED',  "UPDATE klinik.randevular SET durum = 'iptal' WHERE false;")
        'randevuyu silme'                      = @('RED',  'DELETE FROM klinik.randevular WHERE false;')
        'islem kaydini okuma'                  = @('RED',  'SELECT count(*) FROM personel.islem_kaydi;')
        'islem kaydini silme'                  = @('RED',  'DELETE FROM personel.islem_kaydi;')
        'ic fonksiyonu cagirma (iptal)'        = @('RED',  "SELECT personel._iptal('x', gen_random_uuid());")
        'sohbet kaydini okuma'                 = @('RED',  'SELECT count(*) FROM agent.sohbet_kaydi;')
        'bildirimleri okuma'                   = @('RED',  'SELECT count(*) FROM klinik.bildirimler;')
        'n8n credentials tablosunu okuma'      = @('RED',  'SELECT count(*) FROM public.credentials_entity;')
        'personel semasinda fonksiyon yazma'   = @('RED',  "CREATE FUNCTION personel.x() RETURNS int LANGUAGE sql AS 'SELECT 1';")
        'gecici tablo olusturma'               = @('RED',  'CREATE TEMP TABLE x (a int);')
        'haftalik liste (fonksiyonla)'         = @('IZIN', "SELECT personel.calistir('deneme', '{""islem"":""liste"",""bas"":""$(Get-Date -Format yyyy-MM-dd)""}');")
    }
    $hata += Test-Yetkiler $personelDenemeler $cfg['PERSONEL_DB_USER'] $personelPass $db


    Write-Host "== Baglanti testleri =="
    $baglanti = @(
        @{ Ad = 'klinik_app yanlis sifreyle';            U = $cfg['KLINIK_DB_USER'];         P = 'yanlis-sifre-123';                   D = $db;        Beklenen = $false },
        @{ Ad = 'klinik_app baska veritabanina (postgres)'; U = $cfg['KLINIK_DB_USER'];      P = $pass;                                D = 'postgres'; Beklenen = $false },
        @{ Ad = 'klinik_app kendi veritabanina';          U = $cfg['KLINIK_DB_USER'];         P = $pass;                                D = $db;        Beklenen = $true },
        @{ Ad = 'klinik_agent yanlis sifreyle';           U = $cfg['AGENT_DB_USER'];          P = 'yanlis-sifre-123';                   D = $db;        Beklenen = $false },
        @{ Ad = 'klinik_agent baska veritabanina';        U = $cfg['AGENT_DB_USER'];          P = $agentPass;                           D = 'postgres'; Beklenen = $false },
        @{ Ad = 'klinik_agent kendi veritabanina';        U = $cfg['AGENT_DB_USER'];          P = $agentPass;                           D = $db;        Beklenen = $true },
        @{ Ad = 'klinik_personel baska veritabanina';     U = $cfg['PERSONEL_DB_USER'];       P = $personelPass;                        D = 'postgres'; Beklenen = $false },
        @{ Ad = 'n8n_app kendi veritabanina (n8n calissin)'; U = $cfg['POSTGRES_NON_ROOT_USER']; P = $cfg['POSTGRES_NON_ROOT_PASSWORD']; D = $db;   Beklenen = $true }
    )
    foreach ($b in $baglanti) {
        $r = Invoke-Psql "SELECT 'BAGLANDI';" $b.U $b.P $b.D
        $baglandi = ($r.Kod -eq 0) -and ($r.Cikti -contains 'BAGLANDI')
        $ok = ($baglandi -eq $b.Beklenen)
        if (-not $ok) { $hata++ }
        Write-Host ("{0} {1,-42} beklenen={2,-5} gelen={3}" -f $(if ($ok) { 'OK  ' } else { 'HATA' }), $b.Ad, $b.Beklenen, $baglandi)
    }

    if ($hata -gt 0) { throw "$hata yetki/baglanti testi beklenenden farkli!" }
    Write-Host "Tum yetki testleri gecti."
} finally {
    Pop-Location
}

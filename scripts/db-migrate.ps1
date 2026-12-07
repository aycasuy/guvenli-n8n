# db\*.sql dosyalarını sırayla Postgres'e uygular (yönetici kullanıcıyla).
# klinik_app şifresi .env'de yoksa güçlü rastgele üretip ekler; ekrana BASMAZ.
# Sonunda en az yetki ilkesini TEST EDER; beklenmeyen bir yetki varsa hata ile çıkar.
# Kullanım (proje kökünde): powershell -ExecutionPolicy Bypass -File scripts\db-migrate.ps1

$ErrorActionPreference = 'Stop'
# PowerShell 5.1 harici programlara varsayılan olarak ASCII gönderir: Türkçe karakterler bozulmasın.
$OutputEncoding = New-Object System.Text.UTF8Encoding $false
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

$cfg = Read-DotEnv $envPath
if (-not $cfg.ContainsKey('KLINIK_DB_PASSWORD') -or -not $cfg['KLINIK_DB_PASSWORD']) {
    $buf = New-Object byte[] 32
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($buf)
    $secret = [Convert]::ToBase64String($buf) -creplace '[^A-Za-z0-9]', ''
    $content = [System.IO.File]::ReadAllText($envPath, [System.Text.Encoding]::UTF8)
    if ($content -cmatch '(?m)^KLINIK_DB_PASSWORD=') {
        $content = $content -creplace '(?m)^KLINIK_DB_PASSWORD=.*$', "KLINIK_DB_PASSWORD=$secret"
    } else {
        $content = $content.TrimEnd() + "`n`n# --- n8n akislarinin randevu tablosuna baglandigi en az yetkili kullanici ---`nKLINIK_DB_USER=klinik_app`nKLINIK_DB_PASSWORD=$secret`n"
    }
    [System.IO.File]::WriteAllText($envPath, $content, (New-Object System.Text.UTF8Encoding $false))
    Write-Host ".env'e KLINIK_DB_PASSWORD eklendi (yedegini guncellemeyi unutma)."
    $cfg = Read-DotEnv $envPath
}
$pass = $cfg['KLINIK_DB_PASSWORD']
if ($pass -cnotmatch '^[A-Za-z0-9]{20,}$') { throw "KLINIK_DB_PASSWORD okunamadi veya zayif; durduruldu." }
$db = $cfg['POSTGRES_DB']

Push-Location $root
try {
    foreach ($f in Get-ChildItem (Join-Path $root 'db') -Filter '*.sql' | Sort-Object Name) {
        Write-Host "== $($f.Name) uygulaniyor =="
        # Şifre komut satırında değil, stdin'deki \set ile gider: süreç listesinde görünmez.
        # client_min_messages=warning: "already exists, skipping" NOTICE'ları stderr'e düşüp
        # PowerShell'de hata sanılmasın.
        $sql = "SET client_min_messages = warning;`n\set klinik_pass '$pass'`n" +
               [System.IO.File]::ReadAllText($f.FullName, [System.Text.Encoding]::UTF8)
        $sql | docker compose exec -T postgres sh -c 'psql -q -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
        if ($LASTEXITCODE -ne 0) { throw "$($f.Name) basarisiz" }
    }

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
        'INSERT ile durum belirleme'           = @('RED',  "INSERT INTO klinik.randevular (sahip_adi, telefon, hayvan_adi, hayvan_turu, randevu_zamani, kvkk_onay, durum) VALUES ('Test Kisi', '+905321234567', 'Pamuk', 'kedi', (date_trunc('week', now() AT TIME ZONE 'Europe/Istanbul') + interval '371 days 10 hours') AT TIME ZONE 'Europe/Istanbul', true, 'iptal');")
        'INSERT ile takip_kodu belirleme'      = @('RED',  "INSERT INTO klinik.randevular (sahip_adi, telefon, hayvan_adi, hayvan_turu, randevu_zamani, kvkk_onay, takip_kodu) VALUES ('Test Kisi', '+905321234567', 'Pamuk', 'kedi', (date_trunc('week', now() AT TIME ZONE 'Europe/Istanbul') + interval '371 days 10 hours') AT TIME ZONE 'Europe/Istanbul', true, gen_random_uuid());")
        'randevu okuma'                        = @('IZIN', 'SELECT count(*) FROM klinik.randevular;')
        'sozlesme alanlariyla randevu ekleme'  = @('IZIN', "INSERT INTO klinik.randevular (sahip_adi, telefon, hayvan_adi, hayvan_turu, randevu_zamani, kvkk_onay) VALUES ('Test Kisi', '+905321234567', 'Pamuk', 'kedi', (date_trunc('week', now() AT TIME ZONE 'Europe/Istanbul') + interval '371 days 10 hours 30 minutes') AT TIME ZONE 'Europe/Istanbul', true);")
        'randevu iptal etme (durum)'           = @('IZIN', "UPDATE klinik.randevular SET durum = 'iptal' WHERE false;")
        'bildirim silme'                       = @('RED',  'DELETE FROM klinik.bildirimler;')
        'bildirim mesajini degistirme'         = @('RED',  "UPDATE klinik.bildirimler SET mesaj = 'x';")
        'INSERT ile bildirim mesaji yazma'     = @('RED',  "INSERT INTO klinik.bildirimler (randevu_id, tur, kanal, mesaj) SELECT id, 'hatirlatma', 'sms', 'Sahte: odeme icin http://x.y' FROM klinik.randevular LIMIT 1;")
        'INSERT ile bildirim durumu belirleme' = @('RED',  "INSERT INTO klinik.bildirimler (randevu_id, tur, kanal, durum) SELECT id, 'yeni_randevu', 'klinik', 'gonderildi' FROM klinik.randevular LIMIT 1;")
        'gonderim zamanini elle yazma'         = @('RED',  "UPDATE klinik.bildirimler SET gonderildi = now() WHERE false;")
        'gonderilmis bildirimi geri alma'      = @('RED',  "WITH y AS (INSERT INTO klinik.randevular (sahip_adi, telefon, hayvan_adi, hayvan_turu, randevu_zamani, kvkk_onay) VALUES ('Test Kisi', '+905321234567', 'Pamuk', 'kedi', (date_trunc('week', now() AT TIME ZONE 'Europe/Istanbul') + interval '371 days 12 hours') AT TIME ZONE 'Europe/Istanbul', true) RETURNING id) INSERT INTO klinik.bildirimler (randevu_id, tur, kanal) SELECT id, 'yeni_randevu', 'klinik' FROM y; UPDATE klinik.bildirimler SET durum = 'gonderildi' WHERE durum = 'bekliyor'; UPDATE klinik.bildirimler SET durum = 'bekliyor' WHERE durum = 'gonderildi';")
        'yeni randevu bildirimini SMS ile'     = @('KISIT', "INSERT INTO klinik.bildirimler (randevu_id, tur, kanal) SELECT id, 'yeni_randevu', 'sms' FROM klinik.randevular LIMIT 1;")
        'bildirim okuma'                       = @('IZIN', 'SELECT count(*) FROM klinik.bildirimler;')
        'bildirimi gonderildi isaretleme'      = @('IZIN', "UPDATE klinik.bildirimler SET durum = 'gonderildi' WHERE false;")
        'hatali bildirimi geri alma'           = @('RED',  "WITH y AS (INSERT INTO klinik.randevular (sahip_adi, telefon, hayvan_adi, hayvan_turu, randevu_zamani, kvkk_onay) VALUES ('Test Kisi', '+905321234567', 'Pamuk', 'kedi', (date_trunc('week', now() AT TIME ZONE 'Europe/Istanbul') + interval '371 days 13 hours') AT TIME ZONE 'Europe/Istanbul', true) RETURNING id) INSERT INTO klinik.bildirimler (randevu_id, tur, kanal) SELECT id, 'hatirlatma', 'sms' FROM y; UPDATE klinik.bildirimler SET durum = 'hata' WHERE durum = 'bekliyor'; UPDATE klinik.bildirimler SET durum = 'bekliyor' WHERE durum = 'hata';")
        'sahiplenilmis bildirimi geri alma'    = @('RED',  "WITH y AS (INSERT INTO klinik.randevular (sahip_adi, telefon, hayvan_adi, hayvan_turu, randevu_zamani, kvkk_onay) VALUES ('Test Kisi', '+905321234567', 'Pamuk', 'kedi', (date_trunc('week', now() AT TIME ZONE 'Europe/Istanbul') + interval '371 days 14 hours') AT TIME ZONE 'Europe/Istanbul', true) RETURNING id) INSERT INTO klinik.bildirimler (randevu_id, tur, kanal) SELECT id, 'hatirlatma', 'sms' FROM y; UPDATE klinik.bildirimler SET durum = 'gonderiliyor' WHERE durum = 'bekliyor'; UPDATE klinik.bildirimler SET durum = 'bekliyor' WHERE durum = 'gonderiliyor';")
        'sahiplen (FOR UPDATE SKIP LOCKED)'    = @('IZIN', "WITH y AS (INSERT INTO klinik.randevular (sahip_adi, telefon, hayvan_adi, hayvan_turu, randevu_zamani, kvkk_onay) VALUES ('Test Kisi', '+905321234567', 'Pamuk', 'kedi', (date_trunc('week', now() AT TIME ZONE 'Europe/Istanbul') + interval '371 days 15 hours') AT TIME ZONE 'Europe/Istanbul', true) RETURNING id) INSERT INTO klinik.bildirimler (randevu_id, tur, kanal) SELECT id, 'hatirlatma', 'sms' FROM y; UPDATE klinik.bildirimler SET durum = 'gonderiliyor' WHERE id IN (SELECT id FROM klinik.bildirimler WHERE durum = 'bekliyor' AND tur = 'hatirlatma' FOR UPDATE SKIP LOCKED); UPDATE klinik.bildirimler SET durum = 'gonderildi' WHERE durum = 'gonderiliyor';")
        'hatirlatma_gonderildi yazma (eski)'   = @('RED',  'UPDATE klinik.randevular SET hatirlatma_gonderildi = now() WHERE false;')
        'randevu + bildirim tek komutta'       = @('IZIN', "WITH y AS (INSERT INTO klinik.randevular (sahip_adi, telefon, hayvan_adi, hayvan_turu, randevu_zamani, kvkk_onay) VALUES ('Test Kisi', '+905321234567', 'Pamuk', 'kedi', (date_trunc('week', now() AT TIME ZONE 'Europe/Istanbul') + interval '371 days 11 hours') AT TIME ZONE 'Europe/Istanbul', true) RETURNING id) INSERT INTO klinik.bildirimler (randevu_id, tur, kanal) SELECT id, 'yeni_randevu', 'klinik' FROM y;")
    }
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

    $r = Invoke-Psql $sb.ToString() $cfg['KLINIK_DB_USER'] $pass $db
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

    Write-Host "== Baglanti testleri =="
    $baglanti = @(
        @{ Ad = 'klinik_app yanlis sifreyle';            U = $cfg['KLINIK_DB_USER'];         P = 'yanlis-sifre-123';                   D = $db;        Beklenen = $false },
        @{ Ad = 'klinik_app baska veritabanina (postgres)'; U = $cfg['KLINIK_DB_USER'];      P = $pass;                                D = 'postgres'; Beklenen = $false },
        @{ Ad = 'klinik_app kendi veritabanina';          U = $cfg['KLINIK_DB_USER'];         P = $pass;                                D = $db;        Beklenen = $true },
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

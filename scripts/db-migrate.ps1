# db\*.sql dosyalarını sırayla Postgres'e uygular (yönetici kullanıcıyla).
# klinik_app şifresi .env'de yoksa güçlü rastgele üretip ekler; ekrana BASMAZ.
# Sonunda en az yetki ilkesini test eder.
# Kullanım (proje kökünde): powershell -ExecutionPolicy Bypass -File scripts\db-migrate.ps1

$ErrorActionPreference = 'Stop'
# PowerShell 5.1 harici programlara varsayılan olarak ASCII gönderir: Türkçe karakterler bozulmasın.
$OutputEncoding = New-Object System.Text.UTF8Encoding $false
$root = Split-Path -Parent $PSScriptRoot
$envPath = Join-Path $root '.env'

function Read-DotEnv($path) {
    $h = @{}
    foreach ($line in [System.IO.File]::ReadAllLines($path, [System.Text.Encoding]::UTF8)) {
        if ($line -cmatch '^\s*([A-Za-z0-9_]+)=(.*)$') { $h[$Matches[1]] = $Matches[2] }
    }
    $h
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

Push-Location $root
try {
    foreach ($f in Get-ChildItem (Join-Path $root 'db') -Filter '*.sql' | Sort-Object Name) {
        Write-Host "== $($f.Name) uygulaniyor =="
        # Şifre komut satırında değil, stdin'deki \set ile gider: süreç listesinde görünmez.
        $pass = $cfg['KLINIK_DB_PASSWORD']
        if ($pass -cnotmatch '^[A-Za-z0-9]{20,}$') { throw "KLINIK_DB_PASSWORD okunamadi veya zayif; durduruldu." }
        $sql = "\set klinik_pass '$pass'`n" + [System.IO.File]::ReadAllText($f.FullName, [System.Text.Encoding]::UTF8)
        $sql | docker compose exec -T postgres sh -c 'psql -q -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
        if ($LASTEXITCODE -ne 0) { throw "$($f.Name) basarisiz" }
    }

    Write-Host "== En az yetki testi (klinik_app olarak) =="
    $test = @'
\set ON_ERROR_STOP off
\echo '1) n8n kullanici tablosunu okuma (BASARISIZ olmali):'
SELECT count(*) FROM public."user";
\echo '2) credentials tablosunu okuma (BASARISIZ olmali):'
SELECT count(*) FROM public.credentials_entity;
\echo '3) randevu silme (BASARISIZ olmali):'
DELETE FROM klinik.randevular WHERE false;
\echo '4) telefon numarasini degistirme (BASARISIZ olmali):'
UPDATE klinik.randevular SET telefon = '+905000000000' WHERE false;
\echo '5) tablo silme (BASARISIZ olmali):'
DROP TABLE klinik.randevular;
\echo '6) randevu okuma (CALISMALI):'
SELECT count(*) AS randevu_sayisi FROM klinik.randevular;
'@
    # "-e PGPASSWORD" değersiz verilir: değer bu sürecin ortamından alınır, komut satırında görünmez.
    # -h postgres: ağ üzerinden bağlan (n8n de böyle bağlanır). localhost'tan bağlanırsak
    # Postgres imajı şifre sormaz ve test şifreyi doğrulamamış olur.
    $env:PGPASSWORD = $cfg['KLINIK_DB_PASSWORD']
    # Testlerdeki beklenen hatalar betiği durdurmasın:
    $ErrorActionPreference = 'Continue'
    $test | docker compose exec -T -e PGPASSWORD postgres `
        psql -h postgres -U klinik_app -d $cfg['POSTGRES_DB'] 2>&1 | ForEach-Object { "$_" }
    Write-Host "== Yanlis sifreyle baglanti (BASARISIZ olmali) =="
    $env:PGPASSWORD = 'yanlis-sifre'
    'SELECT 1;' | docker compose exec -T -e PGPASSWORD postgres `
        psql -h postgres -U klinik_app -d $cfg['POSTGRES_DB'] 2>&1 | ForEach-Object { "$_" }
} finally {
    Remove-Item Env:\PGPASSWORD -ErrorAction SilentlyContinue
    Pop-Location
}

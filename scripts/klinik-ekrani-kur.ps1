# Klinik ekranını n8n'e bağlar: anahtarı üretir, iki credential'ı ve Akış 5'i n8n'e aktarıp yayınlar.
# Değerler ekrana basılmaz; n8n'e stdin'den gider, konteynerdeki geçici dosya hemen silinir.
# Önce: scripts\kur.ps1 (ya da db-migrate.ps1) ve n8n'de sahip hesabı. Tekrar çalıştırmak güvenlidir.
# Kullanım (proje kökünde): powershell -ExecutionPolicy Bypass -File scripts\klinik-ekrani-kur.ps1

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$envPath = Join-Path $root '.env'
$utf8 = New-Object System.Text.UTF8Encoding $false
# Konsol UTF-8 (65001) ise .NET, stdin'in başına görünmez BOM ekler ve şifre bozulurdu.
[Console]::InputEncoding = $utf8

# Önce yan dosyaya yazar, sonra yer değiştirir: yarıda kesilirse .env (şifreleme anahtarı dahil) kaybolmaz.
function Save-Env([string]$metin) {
    [System.IO.File]::WriteAllText("$envPath.tmp", $metin, $utf8)
    [System.IO.File]::Replace("$envPath.tmp", $envPath, [NullString]::Value)
}

function Read-Deger([string]$ad) {
    $m = [regex]::Match([System.IO.File]::ReadAllText($envPath, $utf8), "(?m)^$ad=([^\r\n]*)")
    if ($m.Success) { $m.Groups[1].Value } else { '' }
}

# stdin'e UTF-8 bayt yazar (PowerShell borusu Türkçe karakterleri bozabiliyor; bkz. db-migrate.ps1).
function Send-N8n([string]$metin, [string]$komut) {
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = 'docker'
    $psi.Arguments = "compose exec -T n8n sh -c `"umask 077; f=`$(mktemp); cat > `$f; $komut --input=`$f > /dev/null; k=`$?; rm -f `$f; exit `$k`""
    $psi.UseShellExecute = $false
    $psi.RedirectStandardInput = $true
    $psi.WorkingDirectory = $root
    $p = [System.Diagnostics.Process]::Start($psi)
    $bayt = $utf8.GetBytes($metin)
    $p.StandardInput.BaseStream.Write($bayt, 0, $bayt.Length)
    $p.StandardInput.Close()
    $p.WaitForExit()
    if ($p.ExitCode -ne 0) { throw "n8n komutu basarisiz: $komut" }
}

if ((Read-Deger 'KLINIK_EKRAN_TOKEN') -cnotmatch '^[A-Za-z0-9]{32,}$') {
    $buf = New-Object byte[] 48
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($buf)
    $yeni = [Convert]::ToBase64String($buf) -creplace '[^A-Za-z0-9]', ''
    $icerik = [System.IO.File]::ReadAllText($envPath, $utf8)
    if ($icerik -cmatch '(?m)^KLINIK_EKRAN_TOKEN=') {
        $icerik = $icerik -creplace '(?m)^KLINIK_EKRAN_TOKEN=[^\r\n]*', "KLINIK_EKRAN_TOKEN=$yeni"
    } else {
        $icerik = $icerik.TrimEnd() + "`n`n# --- Klinik ekrani -> Akis 5 webhook anahtari ---`nKLINIK_EKRAN_TOKEN=$yeni`n"
    }
    Save-Env $icerik
    Write-Host ".env'e KLINIK_EKRAN_TOKEN eklendi (yedegini guncellemeyi unutma)."
}
$dbPass = Read-Deger 'PERSONEL_DB_PASSWORD'
if (-not $dbPass) { throw 'PERSONEL_DB_PASSWORD yok: once scripts\db-migrate.ps1' }

Push-Location $root
try {
    $cred = ConvertTo-Json -Depth 5 @(
        @{ id = 'KlinikEkranKey01'; name = 'Klinik Ekrani Anahtari'; type = 'httpHeaderAuth'
           data = @{ name = 'X-Api-Key'; value = (Read-Deger 'KLINIK_EKRAN_TOKEN'); allowedHttpRequestDomains = 'none' } },
        @{ id = 'KlinikEkranDb001'; name = 'Klinik Ekrani DB (klinik_personel)'; type = 'postgres'
           data = @{ host = 'postgres'; port = 5432; database = (Read-Deger 'POSTGRES_DB'); user = 'klinik_personel'
                     password = $dbPass; ssl = 'disable'; maxConnections = 4 } }
    )
    Send-N8n $cred 'n8n import:credentials'
    Write-Host 'Credential''lar n8n''e aktarildi.'

    $akis = [System.IO.File]::ReadAllText((Join-Path $root 'n8n\akis5_klinik.json'), $utf8)
    # Sabit id: tekrar çalıştırınca kopya oluşmaz, aynı akış güncellenir.
    Send-N8n ($akis -creplace '^\{', '{ "id": "Akis5KlinikEkran", "active": false,') 'n8n import:workflow'
    docker compose exec -T n8n n8n publish:workflow --id=Akis5KlinikEkran | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Akis 5 yayinlanamadi' }
    docker compose up -d klinik
    if ($LASTEXITCODE -ne 0) { throw 'klinik servisi baslamadi' }
} finally { Pop-Location }
Write-Host "Tamam. Personel ekle: powershell -ExecutionPolicy Bypass -File scripts\klinik-personel.ps1 -Ekle ad"
Write-Host "Sonra: http://klinik.localhost:8082"

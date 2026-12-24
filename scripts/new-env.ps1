# .env.example'dan güçlü rastgele değerlerle .env üretir.
# Değerleri ekrana BASMAZ. Var olan .env'nin üzerine yazmaz.
# Kullanım (proje kökünde):  powershell -ExecutionPolicy Bypass -File scripts\new-env.ps1

$ErrorActionPreference = 'Stop'  # .env.example okunamazsa boş .env yazıp "başarılı" demesin
$root = Split-Path -Parent $PSScriptRoot
$envPath = Join-Path $root '.env'
$examplePath = Join-Path $root '.env.example'

if (Test-Path $envPath) {
    Write-Host ".env zaten var; uzerine yazilmadi. (Sifreleme anahtari degisirse credential'lar okunamaz.)"
    exit 1
}

function New-Secret([int]$bytes = 32) {
    $buf = New-Object byte[] $bytes
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($buf)
    # URL/kabuk güvenli: sadece harf ve rakam kalacak şekilde base64'ü temizle
    ([Convert]::ToBase64String($buf) -creplace '[^A-Za-z0-9]', '')
}

# UTF-8 ile oku: PowerShell 5.1 varsayılanı (ANSI) Türkçe karakterleri bozar.
$content = [System.IO.File]::ReadAllText($examplePath, [System.Text.Encoding]::UTF8)
$content = $content -creplace '(?m)^(POSTGRES_PASSWORD)=.*$', "`$1=$(New-Secret)"
$content = $content -creplace '(?m)^(POSTGRES_NON_ROOT_PASSWORD)=.*$', "`$1=$(New-Secret)"
$content = $content -creplace '(?m)^(KLINIK_DB_PASSWORD)=.*$', "`$1=$(New-Secret)"
$content = $content -creplace '(?m)^(AGENT_DB_PASSWORD)=.*$', "`$1=$(New-Secret)"
$content = $content -creplace '(?m)^(PERSONEL_DB_PASSWORD)=.*$', "`$1=$(New-Secret)"
$content = $content -creplace '(?m)^(KLINIK_EKRAN_TOKEN)=.*$', "`$1=$(New-Secret)"
$content = $content -creplace '(?m)^(RANDEVU_WEBHOOK_TOKEN)=.*$', "`$1=$(New-Secret)"
$content = $content -creplace '(?m)^(SMS_MOCK_TOKEN)=.*$', "`$1=$(New-Secret)"
$content = $content -creplace '(?m)^(N8N_ENCRYPTION_KEY)=.*$', "`$1=$(New-Secret 48)"

# BOM'suz UTF-8 (Docker Compose BOM'lu dosyayı yanlış okuyabilir)
[System.IO.File]::WriteAllText($envPath, $content, (New-Object System.Text.UTF8Encoding $false))
Write-Host ".env olusturuldu. N8N_ENCRYPTION_KEY'i guvenli bir yere (sifre yoneticisi) yedekle."

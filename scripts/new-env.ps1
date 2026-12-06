# .env.example'dan güçlü rastgele değerlerle .env üretir.
# Değerleri ekrana BASMAZ. Var olan .env'nin üzerine yazmaz.
# Kullanım (proje kökünde):  powershell -ExecutionPolicy Bypass -File scripts\new-env.ps1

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
    ([Convert]::ToBase64String($buf) -replace '[^A-Za-z0-9]', '')
}

$content = Get-Content $examplePath -Raw
$content = $content -replace '(?m)^(POSTGRES_PASSWORD)=.*$', "`$1=$(New-Secret)"
$content = $content -replace '(?m)^(POSTGRES_NON_ROOT_PASSWORD)=.*$', "`$1=$(New-Secret)"
$content = $content -replace '(?m)^(N8N_ENCRYPTION_KEY)=.*$', "`$1=$(New-Secret 48)"

# BOM'suz UTF-8 (Docker Compose BOM'lu dosyayı yanlış okuyabilir)
[System.IO.File]::WriteAllText($envPath, $content, (New-Object System.Text.UTF8Encoding $false))
Write-Host ".env olusturuldu. N8N_ENCRYPTION_KEY'i guvenli bir yere (sifre yoneticisi) yedekle."

# Tek komutla kurulum: .env (yoksa) -> servisler -> veritabanı + yetki testleri -> panel kontrolü.
# Tekrar çalıştırmak güvenlidir: var olan .env'ye dokunmaz, migration'lar tekrar uygulanabilir.
# Credential'lar ve akışların içe aktarılması elle yapılır (şifreleri ve API anahtarını sen girersin): README.
# Kullanım (proje kökünde): powershell -ExecutionPolicy Bypass -File scripts\kur.ps1

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

function Invoke-Adim([string]$ad, [scriptblock]$is) {
    Write-Host "`n== $ad" -ForegroundColor Cyan
    & $is
    if ($LASTEXITCODE -ne 0) { throw "$ad basarisiz (cikis kodu $LASTEXITCODE)" }
}

if (-not (Test-Path (Join-Path $root '.env'))) {
    Invoke-Adim '.env uretiliyor (degerler ekrana basilmaz)' { powershell -NoProfile -ExecutionPolicy Bypass -File scripts\new-env.ps1 }
} else {
    Write-Host '.env zaten var, dokunulmadi.'
}

# --wait: healthcheck'i olan servisler (Postgres, form, sms-mock) sağlıklı olana kadar bekler.
Invoke-Adim 'Servisler baslatiliyor' { docker compose up -d --wait }
Invoke-Adim 'Veritabani + en az yetki testleri' { powershell -NoProfile -ExecutionPolicy Bypass -File scripts\db-migrate.ps1 }

Write-Host "`n== n8n paneli bekleniyor" -ForegroundColor Cyan
$hazir = $false
foreach ($i in 1..40) {
    try {
        if ((Invoke-WebRequest -UseBasicParsing -TimeoutSec 3 http://localhost:5678/healthz).StatusCode -eq 200) { $hazir = $true; break }
    } catch { }
    Start-Sleep -Seconds 3
}
if (-not $hazir) { throw 'n8n 2 dakikada acilmadi: docker compose logs n8n' }

Write-Host @'

Kurulum tamam.
  n8n paneli : http://localhost:5678  (ilk acilista owner hesabi olustur, sonra 2FA'yi ac)
  Form       : http://localhost:8081
  Sohbet     : http://localhost:8081/sohbet  (Akis 3 iceri aktarilip yayinlandiktan sonra)
Sonraki adim: README > "Akislari ice aktarma" (credential'lar + Import from File).
'@

# Yerelde Gitleaks taraması (CI ile aynı sürüm, Docker üzerinden; kurulum gerektirmez).
#   git    : commit geçmişini tarar
#   dir    : henüz commit'lenmemiş dosyaları da tarar (.gitignore'daki .env hariç tutulur)
# Kullanım (proje kökünde): powershell -ExecutionPolicy Bypass -File scripts\gitleaks.ps1

$root = Split-Path -Parent $PSScriptRoot
$image = 'ghcr.io/gitleaks/gitleaks@sha256:c00b6bd0aeb3071cbcb79009cb16a60dd9e0a7c60e2be9ab65d25e6bc8abbb7f'  # v8.30.1

Write-Host "== Commit gecmisi taraniyor =="
docker run --rm -v "${root}:/repo" -e GIT_CONFIG_COUNT=1 -e GIT_CONFIG_KEY_0=safe.directory -e GIT_CONFIG_VALUE_0=/repo $image git /repo --redact --verbose
$gitExit = $LASTEXITCODE

Write-Host "== Calisma klasoru taraniyor (git'e girecek dosyalar) =="
# Sadece git'in takip edeceği dosyaları kopyalayıp tara: .env gibi ignore edilenler dahil edilmez.
$tmp = Join-Path ([System.IO.Path]::GetTempPath()) ("gitleaks-" + [guid]::NewGuid())
New-Item -ItemType Directory $tmp | Out-Null
Push-Location $root
git ls-files --cached --others --exclude-standard | ForEach-Object {
    $dest = Join-Path $tmp $_
    New-Item -ItemType Directory -Force (Split-Path $dest) | Out-Null
    Copy-Item $_ $dest
}
Pop-Location
docker run --rm -v "${tmp}:/scan" $image dir /scan --redact --verbose
$dirExit = $LASTEXITCODE
Remove-Item -Recurse -Force $tmp

if ($gitExit -ne 0 -or $dirExit -ne 0) { Write-Host "SIR BULUNDU - commit'leme!"; exit 1 }
Write-Host "Temiz: sir bulunmadi."

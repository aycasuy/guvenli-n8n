# Gercek e-posta (Akis 4, Gmail) alabilecek adresleri yonetir (db/004). Adres repoya yazilmaz.
# Ekle    : powershell -ExecutionPolicy Bypass -File scripts\eposta-izin.ps1 -Ekle ad@alan.com
# Sil     : powershell -ExecutionPolicy Bypass -File scripts\eposta-izin.ps1 -Sil ad@alan.com
# Listele : powershell -ExecutionPolicy Bypass -File scripts\eposta-izin.ps1
param([string]$Ekle, [string]$Sil)

$ErrorActionPreference = 'Stop'
Set-Location (Split-Path -Parent $PSScriptRoot)

$adres = "$Ekle$Sil".Trim().ToLowerInvariant()
if ($Ekle -and $Sil) { throw 'Tek seferde ya -Ekle ya -Sil.' }
# Adres SQL metnine girer: tirnak, bosluk ve noktali virgul bu kaliptan gecemez.
if ($adres -and $adres -cnotmatch '\A[a-z0-9._%+-]{1,64}@[a-z0-9-]+(\.[a-z0-9-]+)+\z') { throw 'Gecersiz e-posta adresi.' }

$sql = if ($Ekle) { "INSERT INTO klinik.eposta_izinli (eposta) VALUES ('$adres') ON CONFLICT DO NOTHING;" }
       elseif ($Sil) { "DELETE FROM klinik.eposta_izinli WHERE eposta = '$adres';" }
       else { '' }
"$sql SELECT eposta FROM klinik.eposta_izinli ORDER BY 1;" |
    docker compose exec -T postgres sh -c 'psql -q -At -v ON_ERROR_STOP=1 -U $POSTGRES_USER -d $POSTGRES_DB'
if ($LASTEXITCODE -ne 0) { throw 'Basarisiz (servisler calisiyor mu, db-migrate.ps1 uygulandi mi?)' }
Write-Host '(yukarida: izinli adresler; bos ise gercek e-posta gitmez)'

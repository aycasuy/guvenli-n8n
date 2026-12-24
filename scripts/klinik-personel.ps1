# Klinik ekranına girebilen personeli yönetir. Şifre saklanmaz, sadece scrypt özeti .env'ye yazılır.
# Kullanım (proje kökünde), şifreyi sorar (en az 12 karakter, yazarken görünmez):
#   powershell -ExecutionPolicy Bypass -File scripts\klinik-personel.ps1 -Ekle ad     (varsa şifresi değişir)
#   powershell -ExecutionPolicy Bypass -File scripts\klinik-personel.ps1 -Sil ad
#   powershell -ExecutionPolicy Bypass -File scripts\klinik-personel.ps1              (listeler)
param([string]$Ekle, [string]$Sil, [switch]$SifreStdin)  # SifreStdin: otomatik testler için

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
$icerik = [System.IO.File]::ReadAllText($envPath, $utf8)
$m = [regex]::Match($icerik, '(?m)^KLINIK_PERSONEL=([^\r\n]*)')
$kayitlar = @($m.Groups[1].Value -split ',' | Where-Object { $_ })

$ad = if ($Ekle) { $Ekle } else { $Sil }
if (-not $ad) {
    if ($kayitlar.Count -eq 0) { Write-Host 'Kayitli personel yok.' }
    foreach ($k in $kayitlar) { Write-Host ($k -split ':')[0] }
    exit 0
}
# -cnotmatch: harf duyarlı (Türkçe Windows'ta I/ı karışmasın).
if ($ad -cnotmatch '^[a-z][a-z0-9_]{1,31}$') { throw 'Kullanici adi: kucuk harf ile baslar; kucuk harf, rakam, alt cizgi (2-32 karakter, Turkce harf yok).' }
$kalan = @($kayitlar | Where-Object { ($_ -split ':')[0] -cne $ad })
# Yazım hatasında "silindi" deyip hesabı açık bırakmasın.
if (-not $Ekle -and $kalan.Count -eq $kayitlar.Count) { throw "'$ad' kayitli degil, hicbir hesap silinmedi." }

if ($Ekle) {
    if ($SifreStdin) { $sifre = ([string][Console]::In.ReadLine()).TrimStart([char]0xFEFF) }
    else {
        $a = Read-Host "$ad icin sifre (en az 12 karakter)" -AsSecureString
        $b = Read-Host 'Sifre (tekrar)' -AsSecureString
        $sifre = (New-Object System.Net.NetworkCredential '', $a).Password
        if ($sifre -cne (New-Object System.Net.NetworkCredential '', $b).Password) { throw 'Sifreler ayni degil.' }
    }
    if ($sifre.Length -lt 12) { throw 'Sifre en az 12 karakter olmali.' }
    # Özet konteynerde hesaplanır (PowerShell 5.1'de scrypt yok). Şifre stdin'den gider, komut satırında görünmez.
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = 'docker'
    $psi.Arguments = 'compose exec -T klinik python -I /app/klinik_sunucu.py --ozet'
    $psi.UseShellExecute = $false
    $psi.RedirectStandardInput = $true
    $psi.RedirectStandardOutput = $true
    $psi.WorkingDirectory = $root
    $p = [System.Diagnostics.Process]::Start($psi)
    $bayt = $utf8.GetBytes($sifre)
    $p.StandardInput.BaseStream.Write($bayt, 0, $bayt.Length)
    $p.StandardInput.Close()
    $ozet = $p.StandardOutput.ReadToEnd().Trim()
    $p.WaitForExit()
    if ($p.ExitCode -ne 0 -or $ozet -cnotmatch '^[0-9a-f]{32}:[0-9a-f]{64}$') { throw 'Sifre ozeti hesaplanamadi (klinik servisi calisiyor mu?).' }
    $kalan += "${ad}:$ozet"
}
$satir = 'KLINIK_PERSONEL=' + ($kalan -join ',')
if ($m.Success) { $icerik = $icerik.Remove($m.Index, $m.Length).Insert($m.Index, $satir) }
else { $icerik = $icerik.TrimEnd() + "`n`n# --- Klinik ekranina girebilen personel (sifre degil, scrypt ozeti) ---`n$satir`n" }
Save-Env $icerik

Push-Location $root
# docker ilerlemeyi stderr'e yazar; PowerShell 5.1 'Stop' modunda bunu hata sanmasın.
try { $ErrorActionPreference = 'Continue'; docker compose up -d klinik; $kod = $LASTEXITCODE } finally { Pop-Location }
if ($kod -ne 0) { throw 'klinik servisi yeniden baslatilamadi' }
Write-Host $(if ($Ekle) { "$ad eklendi. Giris: http://klinik.localhost:8082" } else { "$ad silindi; acik oturumlar kapandi." })

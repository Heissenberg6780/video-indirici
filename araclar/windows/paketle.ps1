# Hasbik'in Windows paketini üretir: dist\windows\Hasbik-Windows.zip
#   Hasbik\Hasbik.exe        çift tıklanan başlatıcı (Pıtır simgeli)
#   Hasbik\python\           Python (python.org'un gömülebilir sürümü) + paketler + deno
#   Hasbik\app\              app.py, arayuz.html, ...
# Mac paketinde olduğu gibi tam Python taşınır: yt-dlp açılışta kendini güncelleyebilsin diye
# (PyInstaller gibi dondurulmuş paketlerde yeni yt-dlp devreye giremiyor).
# GitHub Actions (windows-latest) bunu çalıştırır; Windows'ta elle de çalışır:
#   powershell -ExecutionPolicy Bypass -File araclar\windows\paketle.ps1
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
Set-Location (Split-Path (Split-Path $PSScriptRoot -Parent) -Parent)  # proje kökü

$PY = "python"
$SURUM = & $PY -c "import sys; sys.path.insert(0, 'kaynak'); import surum; print(surum.SURUM)"
$PYV = & $PY -c "import sys; print('%d.%d.%d' % sys.version_info[:3])"
$KISA = & $PY -c "import sys; print('%d%d' % sys.version_info[:2])"
$CIKIS = "dist\windows"
$KOK = "$CIKIS\Hasbik"
Write-Host "Hasbik $SURUM Windows paketi (Python $PYV)"

if (Test-Path $CIKIS) { Remove-Item -Recurse -Force $CIKIS }
New-Item -ItemType Directory -Force "$KOK\python", "$KOK\app" | Out-Null

Write-Host "Python indiriliyor"
$zip = "$CIKIS\python-embed.zip"
Invoke-WebRequest "https://www.python.org/ftp/python/$PYV/python-$PYV-embed-amd64.zip" -OutFile $zip
Expand-Archive $zip "$KOK\python"
Remove-Item $zip
# Gömülebilir Python sadece ._pth dosyasındaki yollara bakar: paketler ve uygulama klasörü eklenir
Set-Content "$KOK\python\python$KISA._pth" -Encoding ascii -Value @(
    "python$KISA.zip", ".", "Lib\site-packages", "..\app", "import site")

Write-Host "Paketler kuruluyor"
& $PY -m pip install --disable-pip-version-check --no-warn-script-location --target "$KOK\python\Lib\site-packages" `
    "yt-dlp[default,curl-cffi]" imageio-ffmpeg deno pywebview certifi
if ($LASTEXITCODE -ne 0) { throw "pip install başarısız" }

# deno.exe Python'un yanına (secimli_indir PATH'e python klasörünü ekliyor)
$deno = Get-ChildItem -Recurse "$KOK\python\Lib\site-packages" -Filter deno.exe | Select-Object -First 1
if (-not $deno) { throw "deno.exe bulunamadı" }
Copy-Item $deno.FullName "$KOK\python\deno.exe"

Write-Host "Uygulama dosyaları"
$dosyalar = "app.py", "arayuz.html", "secimli_indir.py", "guncelleme.py", "surum.py", "sistem.py", "yer-imi.html", "hasbik.ico"
Copy-Item ($dosyalar | ForEach-Object { "kaynak\$_" }) "$KOK\app\"

Write-Host "Hasbik.exe derleniyor"
$csc = "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
& $csc /nologo /target:winexe /win32icon:kaynak\hasbik.ico "/out:$KOK\Hasbik.exe" /r:System.Windows.Forms.dll araclar\windows\Baslat.cs
if ($LASTEXITCODE -ne 0) { throw "Hasbik.exe derlenemedi" }

Write-Host "Kontrol"
& "$KOK\python\python.exe" -c "import sys; sys.path.insert(0, r'$KOK\app'); import yt_dlp, webview, imageio_ffmpeg, certifi, secimli_indir; print('yt-dlp', yt_dlp.version.__version__, '| ffmpeg', imageio_ffmpeg.get_ffmpeg_version()); import shutil; print('deno', shutil.which('deno'))"
if ($LASTEXITCODE -ne 0) { throw "paket kontrolü başarısız" }

Write-Host "Zip"
Compress-Archive -Path $KOK -DestinationPath "$CIKIS\Hasbik-Windows.zip" -CompressionLevel Optimal
$mb = [math]::Round((Get-Item "$CIKIS\Hasbik-Windows.zip").Length / 1MB)
Write-Host "Bitti: $CIKIS\Hasbik-Windows.zip ($mb MB)"

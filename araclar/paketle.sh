#!/bin/bash
# Hasbik'i paylaşılabilir tek parça uygulama olarak paketler.
# Çıktı: dist/Hasbik.app ve GitHub'a yüklenecek dist/VideoIndirici.zip
# (zip'in adı bilerek eski: eski sürümler güncellemeyi bu adla arıyor)
# Kullanım: bash araclar/paketle.sh   (Apple çipli Mac'te)
set -euo pipefail
cd "$(dirname "$0")/.."   # proje kökü: kaynak/, .venv, Hasbik.app ve dist burada

SURUM=$(sed -n 's/^SURUM = "\(.*\)"/\1/p' kaynak/surum.py)
PY_HEDEF=$(readlink .venv/bin/python)                    # .../cpython-3.13-macos-aarch64-none/bin/python3.13
PY_KOK=$(cd -P "$(dirname "$PY_HEDEF")/.." && pwd -P)   # uv kısayol (symlink) klasörünü gerçek klasöre çevir
SITE=.venv/lib/python3.13/site-packages
APP="dist/Hasbik.app"
R="$APP/Contents/Resources"
PYLIB="$R/python/lib/python3.13"

echo "▶ Hasbik v$SURUM paketleniyor..."
rm -rf dist
mkdir -p "$APP/Contents/MacOS" "$R/app"

echo "▶ Python kopyalanıyor ($PY_KOK)"
cp -R "$PY_KOK" "$R/python"
rm -rf "$PYLIB/test" "$PYLIB/idlelib" "$PYLIB/turtledemo" "$PYLIB/EXTERNALLY-MANAGED"

echo "▶ Paketler kopyalanıyor (yt-dlp, ffmpeg, pywebview...)"
cp -R "$SITE/." "$PYLIB/site-packages/"
rm -rf "$PYLIB/site-packages/_virtualenv."*
cp .venv/bin/deno "$R/python/bin/deno"

echo "▶ Uygulama dosyaları"
cp kaynak/{app.py,arayuz.html,secimli_indir.py,guncelleme.py,surum.py,sistem.py,yer-imi.html} "$R/app/"
cp "Hasbik.app/Contents/Resources/ikon.icns" "$R/"
cp "Hasbik.app/Contents/Info.plist" "$APP/Contents/Info.plist"
plutil -replace CFBundleShortVersionString -string "$SURUM" "$APP/Contents/Info.plist"
plutil -replace CFBundleVersion -string "$SURUM" "$APP/Contents/Info.plist"
cat > "$APP/Contents/MacOS/VideoIndirici" <<'EOS'
#!/bin/bash
R="$(cd "$(dirname "$0")/../Resources" && pwd)"
# Python'u paketin İÇİNDEKİ kısayoldan başlat: macOS süreci "Hasbik" olarak tanısın
# (kendi adıyla bildirim, Dock'ta doğru ad/simge). Kısayol: Contents/MacOS/hasbik-python
exec "$(dirname "$0")/hasbik-python" "$R/app/app.py" >> /tmp/video-indirici.log 2>&1
EOS
chmod +x "$APP/Contents/MacOS/VideoIndirici"
ln -s ../Resources/python/bin/python3 "$APP/Contents/MacOS/hasbik-python"

echo "▶ Kontrol"
"$R/python/bin/python3" -I -c "
import sys; sys.path.insert(0, '$R/app')
import webview, yt_dlp, imageio_ffmpeg, certifi, guncelleme, secimli_indir
assert guncelleme.paket_mi(), sys.executable
print('  python', sys.version.split()[0], '| yt-dlp', yt_dlp.version.__version__, '| ffmpeg', imageio_ffmpeg.get_ffmpeg_exe().split('/')[-1])
print('  indirme klasörü:', secimli_indir.OUT)"
echo "  deno $("$R/python/bin/deno" --version | head -1)"

echo "▶ İmzalama ve zip"
xattr -cr "$APP"
codesign --force --deep --sign - "$APP" 2>/dev/null || echo "  (uyarı: imzalama tamamlanamadı)"
ditto -c -k --sequesterRsrc --keepParent "$APP" dist/VideoIndirici.zip

BOYUT=$(du -sm "$APP" | cut -f1)
[ "$BOYUT" -gt 50 ] || { echo "❌ Uygulama çok küçük (${BOYUT} MB), bir şey eksik"; exit 1; }
echo "✅ Bitti: $(du -sh "$APP" | cut -f1) uygulama, $(du -sh dist/VideoIndirici.zip | cut -f1) zip → $(pwd)/dist"

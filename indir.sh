#!/bin/bash
# Hasbik (eski adı Video İndirici): YouTube, Instagram, TikTok, X vb. linklerden en yüksek kalitede video indirir.
# Kullanım:
#   ./indir.sh <link> [<link> ...]            -> normal indirme
#   ./indir.sh --chrome <link>                -> giriş gerektiren videolar için Chrome oturumunu kullanır
#   ./indir.sh --guncelle                     -> yt-dlp'yi günceller
# Videolar bu klasördeki "Videolar" klasörüne kaydedilir.
# VP9/AV1 gibi Mac'te (QuickTime) açılmayan formatlar otomatik olarak H.264'e dönüştürülür.

DIR="$(cd "$(dirname "$0")" && pwd)"
PY="$DIR/.venv/bin/python"
export PATH="$DIR/.venv/bin:$PATH"
OUT="$DIR/Videolar"
mkdir -p "$OUT"

if [ "$1" = "--guncelle" ]; then
  "$PY" -m pip install -q --upgrade yt-dlp imageio-ffmpeg && "$PY" -m yt_dlp --version
  exit $?
fi

COOKIES=()
if [ "$1" = "--chrome" ]; then
  COOKIES=(--cookies-from-browser chrome)
  shift
fi

if [ $# -eq 0 ]; then
  echo "Kullanım: $0 [--chrome] <link> [<link> ...]"
  exit 1
fi

FFMPEG="$("$PY" -c 'import imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())')"

LIST="$(mktemp)"
"$PY" -m yt_dlp \
  --ffmpeg-location "$FFMPEG" \
  -f "bv*+ba/b" \
  -S "res,fps,vcodec:h264,acodec:aac" \
  --merge-output-format mp4 \
  --no-playlist \
  -o "$OUT/%(uploader|Bilinmeyen).50s - %(title|video).80s [%(id)s].%(ext)s" \
  --print-to-file after_move:filepath "$LIST" \
  "${COOKIES[@]}" \
  "$@"
STATUS=$?

# Mac uyumluluğu: H.264/HEVC değilse dönüştür
while IFS= read -r F; do
  [ -f "$F" ] || continue
  INFO="$("$FFMPEG" -hide_banner -i "$F" 2>&1)"
  VLINE="$(echo "$INFO" | grep -m1 'Video:')"
  if echo "$VLINE" | grep -qE 'Video: (h264|hevc)'; then
    echo "HAZIR: $F"
    continue
  fi
  # Kaynak bit hızının 2 katı (en az 4 Mbps) ile donanım hızlandırmalı H.264
  KBPS="$(echo "$VLINE" | grep -oE '[0-9]+ kb/s' | head -1 | grep -oE '[0-9]+')"
  [ -z "$KBPS" ] && KBPS="$(echo "$INFO" | grep -oE 'bitrate: [0-9]+' | grep -oE '[0-9]+')"
  [ -z "$KBPS" ] && KBPS=4000
  BR=$(( KBPS * 2 )); [ $BR -lt 4000 ] && BR=4000
  TMP="${F%.*}.donusum.mp4"
  echo "Mac uyumlu formata dönüştürülüyor (H.264, ${BR}k)..."
  if "$FFMPEG" -hide_banner -loglevel error -y -i "$F" -map 0 -c:v h264_videotoolbox -b:v "${BR}k" \
       -pix_fmt yuv420p -c:a copy -movflags +faststart -tag:v avc1 "$TMP"; then
    mv -f "$TMP" "$F"
    echo "HAZIR: $F"
  else
    rm -f "$TMP"
    echo "UYARI: dönüştürme başarısız, orijinal dosya bırakıldı: $F"
  fi
done < "$LIST"
rm -f "$LIST"
exit $STATUS

"""Seçimli Video İndirici.

Link ister, videonun mevcut çözünürlüklerini ve altyazı dillerini listeler,
seçime göre indirir. Altyazı videoya gömülür ve ayrıca .srt olarak kaydedilir.
Mac'te açılmayan formatlar (VP9/AV1) otomatik olarak H.264'e dönüştürülür.
"""
import os
import re
import subprocess
import sys

import imageio_ffmpeg
import yt_dlp

DIR = os.path.dirname(os.path.abspath(__file__))
# İndirilenler klasörü (paylaşılan uygulamada da çalışsın diye proje klasörü değil)
OUT = os.path.join(os.path.expanduser("~/Downloads"), "Video İndirici")
FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
# YouTube için gereken deno, çalışan Python'un yanında (.venv/bin ya da .app içindeki python/bin)
os.environ["PATH"] = os.path.dirname(sys.executable) + os.pathsep + os.environ.get("PATH", "")

DIL_ADLARI = {
    "tr": "Türkçe", "en": "İngilizce", "de": "Almanca", "fr": "Fransızca",
    "es": "İspanyolca", "it": "İtalyanca", "ru": "Rusça", "ar": "Arapça",
    "ja": "Japonca", "ko": "Korece", "pt": "Portekizce", "zh": "Çince",
    "az": "Azerbaycanca", "uz": "Özbekçe", "nl": "Felemenkçe",
}
SES_SECENEGI = "Sadece ses (MP3)"
ALTYAZI_YOK = "Altyazı yok"


# ---------- macOS iletişim kutuları ----------

def _osa(script):
    r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
    return r.returncode, r.stdout.strip()


def _q(s):
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def link_sor():
    kod, cevap = _osa(
        'display dialog "Video linkini yapıştır:" default answer "" '
        'with title "Video İndirici" buttons {"İptal", "Devam"} default button "Devam"\n'
        "text returned of result"
    )
    return cevap if kod == 0 and cevap else None


def listeden_sec(baslik, mesaj, secenekler):
    liste = "{" + ", ".join(_q(s) for s in secenekler) + "}"
    kod, cevap = _osa(
        f"choose from list {liste} with title {_q(baslik)} with prompt {_q(mesaj)} "
        f"default items {{{_q(secenekler[0])}}} OK button name \"Seç\" cancel button name \"İptal\""
    )
    return None if kod != 0 or cevap == "false" else cevap


def bilgi_goster(mesaj):
    _osa(f'display dialog {_q(mesaj)} with title "Video İndirici" buttons {{"Tamam"}} default button "Tamam"')


# ---------- seçenekleri hazırlama ----------

STANDART = [144, 240, 360, 480, 720, 1080, 1440, 2160, 4320]
EKLER = {4320: " (8K)", 2160: " (4K)", 1440: " (2K)", 1080: " (Full HD)", 720: " (HD)"}


def kalite_sinifi(genislik, yukseklik):
    """YouTube'un kalite adı: geniş (sinema) videolarda genişliğe, dikey videolarda kısa kenara bakılır.
    Ör. 1920x800 -> 1080, 1280x534 -> 720, dikey 1080x1920 -> 1080."""
    if not genislik:
        return yukseklik
    kisa, uzun = min(genislik, yukseklik), max(genislik, yukseklik)
    esdeger = max(kisa, round(uzun * 9 / 16))
    return min(STANDART, key=lambda st: abs(st - esdeger))


def cozunurluk_secenekleri(info):
    """[(etiket, gerçek_yükseklik)] listesi, en iyi kalite önce. Sesin yüksekliği None."""
    siniflar = {}
    for f in info.get("formats") or []:
        h = f.get("height")
        if not h or f.get("vcodec") in (None, "none"):
            continue
        sinif = kalite_sinifi(f.get("width"), h)
        siniflar[sinif] = max(siniflar.get(sinif, 0), h)
    secenekler = [(f"{sinif}p{EKLER.get(sinif, '')}", h) for sinif, h in sorted(siniflar.items(), reverse=True)]
    if not secenekler:
        secenekler.append(("En iyi kalite", None))
    secenekler.append((SES_SECENEGI, None))
    return secenekler


def cozunurlukler(info):
    return [etiket for etiket, _ in cozunurluk_secenekleri(info)]


def _dil_adi(kod):
    return DIL_ADLARI.get(kod.split("-")[0].lower(), kod)


def altyazilar(info):
    """(etiket, dil_kodu, otomatik_mi) listesi döndürür. Türkçe en üstte."""
    secenekler = []
    elle = info.get("subtitles") or {}
    otomatik = info.get("automatic_captions") or {}
    for kod in elle:
        if kod == "live_chat":
            continue
        secenekler.append((f"{_dil_adi(kod)} ({kod})", kod, False))
    for kod in ("tr", "en"):
        if kod in otomatik and kod not in elle:
            secenekler.append((f"{_dil_adi(kod)} ({kod}) - otomatik", kod, True))
    secenekler.sort(key=lambda s: (not s[1].lower().startswith("tr"), s[2], s[0]))
    return secenekler


# ---------- Mac uyumluluğu ----------

def mac_uyumlu_yap(yol):
    bilgi = subprocess.run([FFMPEG, "-hide_banner", "-i", yol], capture_output=True, text=True).stderr
    vsatir = next((l for l in bilgi.splitlines() if "Video:" in l), "")
    if not vsatir or re.search(r"Video: (h264|hevc)", vsatir):
        return
    m = re.search(r"(\d+) kb/s", vsatir) or re.search(r"bitrate: (\d+)", bilgi)
    br = max(int(m.group(1)) * 2 if m else 4000, 4000)
    gecici = os.path.splitext(yol)[0] + ".donusum.mp4"
    print(f"Mac uyumlu formata dönüştürülüyor (H.264, {br}k)...")
    r = subprocess.run([
        FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-i", yol, "-map", "0",
        "-c:v", "h264_videotoolbox", "-b:v", f"{br}k", "-pix_fmt", "yuv420p",
        "-c:a", "copy", "-c:s", "mov_text", "-movflags", "+faststart", "-tag:v", "avc1", gecici,
    ])
    if r.returncode == 0:
        os.replace(gecici, yol)
    else:
        if os.path.exists(gecici):
            os.remove(gecici)
        print("UYARI: dönüştürme başarısız, orijinal dosya bırakıldı.")


# ---------- indirme ----------

def indir(url, cozunurluk, altyazi, hooks=None, adim=None):
    """hooks: yt-dlp progress_hooks listesi; adim: aşama bildirimi için fonksiyon (arayüz kullanır)."""
    os.makedirs(OUT, exist_ok=True)
    dosyalar = []

    def kancasi(d):
        if d.get("status") == "finished" and d.get("postprocessor") == "MoveFiles":
            dosyalar.append(d["info_dict"]["filepath"])

    ayar = {
        "outtmpl": os.path.join(OUT, "%(uploader|Bilinmeyen).50s - %(title|video).80s [%(id)s] %(height|ses)sp.%(ext)s"),
        "noplaylist": True,
        "ffmpeg_location": FFMPEG,
        "postprocessor_hooks": [kancasi],
        "postprocessors": [],
        "progress_hooks": hooks or [],
        "quiet": bool(hooks),
        "noprogress": bool(hooks),
    }

    if cozunurluk == SES_SECENEGI:
        ayar["format"] = "ba/b"
        ayar["postprocessors"].append(
            {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "0"})
    else:
        # cozunurluk: gerçek yükseklik (int, arayüzden) ya da "1080p (Full HD)" gibi etiket
        if isinstance(cozunurluk, int):
            h = cozunurluk
        else:
            m = re.match(r"(\d+)p", str(cozunurluk))
            h = int(m.group(1)) if m else None
        sinir = f"[height<={h}]" if h else ""
        ayar["format"] = f"bv*{sinir}+ba/b{sinir}/bv*+ba/b"
        ayar["format_sort"] = ["res", "fps", "vcodec:h264", "acodec:aac"]
        ayar["merge_output_format"] = "mp4"
        if altyazi:
            _, kod, oto = altyazi
            ayar.update({
                "subtitleslangs": [kod],
                "writesubtitles": not oto,
                "writeautomaticsub": oto,
                "subtitlesformat": "srt/vtt/best",
            })
            ayar["postprocessors"] += [
                {"key": "FFmpegSubtitlesConvertor", "format": "srt"},
                {"key": "FFmpegEmbedSubtitle", "already_have_subtitle": True},
            ]

    with yt_dlp.YoutubeDL(ayar) as ydl:
        ydl.download([url])

    if cozunurluk != SES_SECENEGI:
        for yol in dosyalar:
            if adim:
                adim("donusum")
            mac_uyumlu_yap(yol)
    return dosyalar


def main():
    url = sys.argv[1] if len(sys.argv) > 1 else link_sor()
    if not url:
        return
    print("Video bilgileri alınıyor...")
    try:
        with yt_dlp.YoutubeDL({"quiet": True, "noplaylist": True, "skip_download": True,
                               "ffmpeg_location": FFMPEG}) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as e:
        bilgi_goster(f"Bu linkten video bilgisi alınamadı.\n\n{str(e)[:300]}")
        return
    if info.get("_type") == "playlist":
        info = (info.get("entries") or [None])[0] or info

    baslik = info.get("title") or "Video"
    secenekler = dict(cozunurluk_secenekleri(info))
    cz = listeden_sec("Çözünürlük", f"{baslik[:80]}\n\nÇözünürlük seç:", list(secenekler))
    if not cz:
        return

    print(f"İndiriliyor: {baslik} | {cz}")
    _osa(f'display notification {_q(baslik[:100])} with title "İndirme başladı ({cz})" '
         'subtitle "Bitince haber vereceğim"')
    try:
        dosyalar = indir(url, secenekler.get(cz) or cz, None)
    except Exception as e:
        bilgi_goster(f"İndirme başarısız oldu.\n\n{str(e)[:300]}")
        return

    if dosyalar:
        subprocess.run(["open", "-R", dosyalar[-1]])
        bilgi_goster("İndirme tamamlandı:\n\n" + os.path.basename(dosyalar[-1]))


if __name__ == "__main__":
    main()

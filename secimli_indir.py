"""Seçimli Video İndirici.

Link ister, videonun mevcut çözünürlüklerini ve altyazı dillerini listeler,
seçime göre indirir. Altyazı videoya gömülür ve ayrıca .srt olarak kaydedilir.
Mac'te açılmayan formatlar (VP9/AV1) otomatik olarak H.264'e dönüştürülür.
"""
import os
import re
import subprocess
import sys
import time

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


def _fps_sinifi(fps):
    """48/50/60 fps -> 60 (YouTube'daki gibi "yüksek kare hızı"), gerisi 30."""
    return 60 if (fps or 0) > 35 else 30


def cozunurluk_secenekleri(info):
    """En iyi kalite önce. Her öğe: {"etiket", "h" (gerçek yükseklik), "fps", "sinif"}.
    Aynı çözünürlüğün hem 30 hem 60 fps'lisi varsa ikisi ayrı seçenek olur. Ses: h None."""
    siniflar = {}
    for f in info.get("formats") or []:
        h = f.get("height")
        if not h or f.get("vcodec") in (None, "none"):
            continue
        anahtar = (kalite_sinifi(f.get("width"), h), _fps_sinifi(f.get("fps")))
        siniflar[anahtar] = max(siniflar.get(anahtar, 0), h)
    secenekler = []
    for (sinif, fps), h in sorted(siniflar.items(), reverse=True):
        etiket = f"{sinif}p{60 if fps == 60 else ''}{EKLER.get(sinif, '')}"
        secenekler.append({"etiket": etiket, "h": h, "fps": fps, "sinif": sinif})
    if not secenekler:
        secenekler.append({"etiket": "En iyi kalite", "h": None, "fps": None, "sinif": None})
    secenekler.append({"etiket": SES_SECENEGI, "h": None, "fps": None, "sinif": None})
    return secenekler


# Çalma listesi / çoklu link: videoları tek tek bilmediğimiz için "en fazla şu kalite"
GENEL_KALITELER = [4320, 2160, 1440, 1080, 720, 480, 360]


def cozunurlukler(info):
    return [s["etiket"] for s in cozunurluk_secenekleri(info)]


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

class IptalEdildi(yt_dlp.utils.DownloadCancelled):
    """Kullanıcı iptal etti (yt-dlp bu hatayı yutmadan yukarı iletir)."""
    msg = "İptal edildi"


def _sure_sn(metin):
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", metin)
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else 0


def mac_uyumlu_yap(yol, ilerle=None, iptal=None, basladi=None):
    """VP9/AV1 videoyu QuickTime'ın açacağı biçime çevirir.
    4K'ya kadar H.264; daha büyüğünde (8K) H.264 kodlayıcı yetmediği için HEVC.
    ilerle(yuzde, kalan_sn): ilerleme bildirimi; iptal(): True dönerse durur;
    basladi(): dönüştürme gerçekten gerekiyorsa başlamadan önce çağrılır."""
    bilgi = subprocess.run([FFMPEG, "-hide_banner", "-i", yol], capture_output=True, text=True).stderr
    vsatir = next((l for l in bilgi.splitlines() if "Video:" in l), "")
    if not vsatir or re.search(r"Video: (h264|hevc)", vsatir):
        return
    m = re.search(r"(\d+) kb/s", vsatir) or re.search(r"bitrate: (\d+)", bilgi)
    kaynak = int(m.group(1)) if m else 0
    boyut = re.search(r", (\d{2,5})x(\d{2,5})", vsatir)
    buyuk = bool(boyut) and max(int(boyut.group(1)), int(boyut.group(2))) > 4096
    if buyuk:  # 8K: HEVC daha verimli, 1.5 kat yeter
        kod, etiket, br = "hevc_videotoolbox", "hvc1", max(int(kaynak * 1.5), 4000)
    else:
        kod, etiket, br = "h264_videotoolbox", "avc1", max(kaynak * 2, 4000)
    sure = _sure_sn(bilgi)
    if basladi:
        basladi()
    gecici = os.path.splitext(yol)[0] + ".donusum.mp4"
    if not ilerle:
        print(f"Mac uyumlu formata dönüştürülüyor ({kod}, {br}k)...")
    p = subprocess.Popen([
        FFMPEG, "-hide_banner", "-loglevel", "error", "-nostats", "-progress", "pipe:1", "-y",
        "-i", yol, "-map", "0",
        "-c:v", kod, "-b:v", f"{br}k", "-pix_fmt", "yuv420p",
        "-c:a", "copy", "-c:s", "mov_text", "-movflags", "+faststart", "-tag:v", etiket, gecici,
    ], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    basla = time.monotonic()
    iptal_oldu = False
    for satir in p.stdout:
        if iptal and iptal():
            p.kill()
            iptal_oldu = True
            break
        if ilerle and satir.startswith("out_time_us=") and sure:
            try:
                t = int(satir.split("=")[1]) / 1e6
            except ValueError:
                continue
            gecen = time.monotonic() - basla
            kalan = gecen / t * (sure - t) if t > 1 else None
            ilerle(min(t / sure * 100, 100), kalan)
    p.wait()
    if iptal_oldu:
        if os.path.exists(gecici):
            os.remove(gecici)
        raise IptalEdildi()
    if p.returncode == 0:
        os.replace(gecici, yol)
    else:
        if os.path.exists(gecici):
            os.remove(gecici)
        print("UYARI: dönüştürme başarısız, orijinal dosya bırakıldı.")


def donusum_gerekir_mi(vcodec):
    """yt-dlp'nin bildirdiği video kodeği Mac'te dönüştürme gerektirir mi?"""
    v = (vcodec or "").lower()
    return bool(v) and v != "none" and not v.startswith(("avc", "h264", "hev", "hvc", "h265"))


def yarim_dosyalari_sil(klasor, video_id):
    """İptal edilen indirmenin yarım parçalarını siler (tamamlanmış dosyalara dokunmaz)."""
    if not video_id or not os.path.isdir(klasor):
        return
    for ad in os.listdir(klasor):
        if f"[{video_id}]" not in ad:
            continue
        if (ad.endswith((".part", ".ytdl")) or ".part-Frag" in ad or ".temp." in ad
                or ".donusum." in ad or re.search(r"\.f[\w-]+\.\w{2,4}(\.part)?$", ad)):
            try:
                os.remove(os.path.join(klasor, ad))
            except OSError:
                pass


# ---------- indirme ----------

def format_ayari(cozunurluk):
    """Seçime göre yt-dlp "format" / "format_sort" ayarları (indirme ve boyut tahmini ortak kullanır)."""
    if cozunurluk == SES_SECENEGI:
        return {"format": "ba/b"}
    secim = cozunurluk if isinstance(cozunurluk, dict) else {}
    h = secim.get("h")
    if isinstance(cozunurluk, int):
        h = cozunurluk
    elif isinstance(cozunurluk, str):
        m = re.match(r"(\d+)p", cozunurluk)
        h = int(m.group(1)) if m else None
    if secim.get("genel"):
        # Video bilinmiyor: en kısa kenarı en fazla h olan en iyi görüntü (dikey/sinema videolarda da doğru)
        return {"format": "bv*+ba/b", "format_sort": [f"res:{h}" if h else "res", "fps", "vcodec:h264", "acodec:aac"]}
    sinir = f"[height<={h}]" if h else ""
    if secim.get("fps") == 30:  # aynı çözünürlüğün 60 fps'lisi varken 30'u seçildi
        sinir += "[fps<=?35]"
    return {"format": f"bv*{sinir}+ba/b{sinir}/bv*+ba/b", "format_sort": ["res", "fps", "vcodec:h264", "acodec:aac"]}


def _bit_hizi_kbps(f):
    return f.get("vbr") or f.get("tbr") or 0


def tahmini_boyut(info, cozunurluk):
    """İnecek (ve gerekirse Mac için dönüştürülecek) dosyanın yaklaşık boyutu, bayt. Bilinmiyorsa None."""
    sure = info.get("duration") or 0
    if cozunurluk == SES_SECENEGI:
        return int(sure * 245_000 / 8) if sure else None  # MP3 en iyi kalite ≈ 245 kbps
    try:
        with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, **format_ayari(cozunurluk)}) as ydl:
            secilen = ydl.process_ie_result(dict(info, formats=list(info.get("formats") or [])), download=False)
    except Exception:
        return None
    parcalar = secilen.get("requested_formats") or [secilen]
    toplam = 0
    for f in parcalar:
        boyut = f.get("filesize") or f.get("filesize_approx")
        if not boyut and sure and f.get("tbr"):
            boyut = f["tbr"] * 1000 / 8 * sure
        if not boyut:
            return None
        if f.get("vcodec") not in (None, "none") and donusum_gerekir_mi(f.get("vcodec")):
            # mac_uyumlu_yap ile aynı kural: 4K'ya kadar 2 kat, daha büyüğünde 1.5 kat, en az 4 Mbps
            carpan = 1.5 if max(f.get("width") or 0, f.get("height") or 0) > 4096 else 2
            hedef_kbps = max(_bit_hizi_kbps(f) * carpan, 4000)
            boyut = hedef_kbps * 1000 / 8 * sure if sure and _bit_hizi_kbps(f) else boyut * carpan
        toplam += boyut
    return int(toplam)


SABLON = "%(uploader|Bilinmeyen).50s - %(title|video).80s [%(id)s] %(height|ses)sp.%(ext)s"


def indir(url, cozunurluk, altyazi=None, hooks=None, adim=None, klasor=None, on_ek="",
          iptal=None, donusum_ilerle=None):
    """cozunurluk: SES_SECENEGI, {"h", "fps", "genel"} sözlüğü, yükseklik (int) ya da "1080p" gibi etiket.
    hooks: yt-dlp progress_hooks; adim(ad): aşama bildirimi ("birlestir", "donusum");
    klasor/on_ek: çalma listesi için alt klasör ve "01 - " gibi sıra öneki;
    iptal(): True dönerse indirme durur (IptalEdildi); donusum_ilerle(yuzde, kalan_sn)."""
    hedef = klasor or OUT
    os.makedirs(hedef, exist_ok=True)
    dosyalar = []

    def kancasi(d):
        if d.get("status") == "finished" and d.get("postprocessor") == "MoveFiles":
            dosyalar.append(d["info_dict"]["filepath"])
        elif d.get("status") == "started" and d.get("postprocessor") in ("Merger", "ExtractAudio") and adim:
            adim("birlestir")

    def iptal_kancasi(d):
        if iptal and iptal():
            raise IptalEdildi()

    ayar = {
        "outtmpl": os.path.join(hedef, on_ek + SABLON),
        "noplaylist": True,
        "ffmpeg_location": FFMPEG,
        "postprocessor_hooks": [kancasi],
        "postprocessors": [],
        "progress_hooks": [iptal_kancasi] + (hooks or []),
        "quiet": bool(hooks),
        "noprogress": bool(hooks),
    }

    ayar.update(format_ayari(cozunurluk))
    if cozunurluk == SES_SECENEGI:
        ayar["postprocessors"].append(
            {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "0"})
    else:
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
        info = ydl.extract_info(url, download=True)

    if not dosyalar and info:
        # Dosya zaten inmişse yt-dlp MoveFiles'ı çalıştırmaz; yolu bilgiden al
        for d in info.get("requested_downloads") or []:
            if d.get("filepath") and os.path.exists(d["filepath"]):
                dosyalar.append(d["filepath"])

    if cozunurluk != SES_SECENEGI:
        for yol in dosyalar:
            if iptal and iptal():
                raise IptalEdildi()
            mac_uyumlu_yap(yol, donusum_ilerle, iptal, basladi=(lambda: adim("donusum")) if adim else None)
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
    secenekler = {s["etiket"]: s for s in cozunurluk_secenekleri(info)}
    cz = listeden_sec("Çözünürlük", f"{baslik[:80]}\n\nÇözünürlük seç:", list(secenekler))
    if not cz:
        return

    print(f"İndiriliyor: {baslik} | {cz}")
    _osa(f'display notification {_q(baslik[:100])} with title "İndirme başladı ({cz})" '
         'subtitle "Bitince haber vereceğim"')
    try:
        sec = secenekler.get(cz) or {}
        dosyalar = indir(url, cz if cz == SES_SECENEGI else sec, None)
    except Exception as e:
        bilgi_goster(f"İndirme başarısız oldu.\n\n{str(e)[:300]}")
        return

    if dosyalar:
        subprocess.run(["open", "-R", dosyalar[-1]])
        bilgi_goster("İndirme tamamlandı:\n\n" + os.path.basename(dosyalar[-1]))


if __name__ == "__main__":
    main()

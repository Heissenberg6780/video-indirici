"""Hasbik'in indirme mantığı.

Link ister, videonun mevcut çözünürlüklerini ve altyazı dillerini listeler,
seçime göre indirir. Altyazı videoya gömülür ve ayrıca .srt olarak kaydedilir.
Mac'te açılmayan formatlar (VP9/AV1) otomatik olarak H.264'e dönüştürülür.
"""
import os
import re
import shutil
import subprocess
import sys
import threading
import unicodedata
import time

import imageio_ffmpeg
import yt_dlp

import sistem

DIR = os.path.dirname(os.path.abspath(__file__))
# İndirilenler klasörü (paylaşılan uygulamada da çalışsın diye proje klasörü değil)
OUT = os.path.join(sistem.indirilenler(), "Hasbik")


# ---------- YouTube oturumu (Premium hesapta 256 kbps ses) ----------
# Kullanıcı ayarlardan bir tarayıcı seçerse o tarayıcıdaki YouTube/Google çerezleri bir kez okunur ve SADECE bellekte
# tutulur (diske yazılmaz, başka siteye gönderilmez). Her YDL bu çerezlerin bir kopyasıyla çalışır.
_OTURUM = None


# Oturumun durduğu, izin istenen en dar klasör. Safari'de yalnız çerezler; Chrome profillerin hepsini tarar.
TARAYICI_KLASORU = {"safari": "~/Library/Containers/com.apple.Safari/Data/Library/Cookies",
                    "chrome": "~/Library/Application Support/Google/Chrome"}


def oturumu_yukle(tarayici):
    """tarayici: "chrome" | "safari" | None. Döner: "tamam" | "giris_yok" | "izin" | "sifre" | "yok" (tarayıcı/kayıt yok) | "kapali".
    sifre: Chrome çerezlerini Mac'in anahtar zincirindeki bir anahtarla kilitler; Mac o sırada bilgisayar şifresini
    sorar, kullanıcı reddederse hiçbir çerez açılamaz (Safari'de böyle bir adım yok)."""
    global _OTURUM
    if not tarayici:
        _OTURUM = None
        return "kapali"
    from yt_dlp.cookies import extract_cookies_from_browser, YoutubeDLCookieJar
    try:
        kavanoz = extract_cookies_from_browser(tarayici)
    except PermissionError:
        _OTURUM = None
        return "izin"   # Mac bu klasörü koruyor: kullanıcı izin vermeli (Api.izin_iste)
    except Exception as e:
        print("[oturum]", tarayici, type(e).__name__, e, flush=True)
        _OTURUM = None
        if "Operation not permitted" in str(e) or "ermission" in str(e) or _klasor_kapali(tarayici):
            return "izin"
        return "yok"
    yeni = YoutubeDLCookieJar()
    for c in kavanoz:
        if c.domain.lstrip(".").endswith(("youtube.com", "google.com")):
            yeni.set_cookie(c)
    girildi = any(c.name in ("SAPISID", "__Secure-3PAPISID", "LOGIN_INFO") and "youtube" in c.domain for c in yeni)
    _OTURUM = yeni if girildi else None
    if tarayici == "chrome" and sistem.MAC and not len(kavanoz):
        return "sifre"
    return "tamam" if girildi else "giris_yok"


def _klasor_kapali(tarayici):
    """Tarayıcının veri klasörü var ama macOS içine bakmamıza izin vermiyor mu?"""
    klasor = os.path.expanduser(TARAYICI_KLASORU.get(tarayici, ""))
    try:
        os.listdir(klasor)
        return False
    except PermissionError:
        return True
    except OSError:
        return False


class YDL(yt_dlp.YoutubeDL):
    """yt_dlp.YoutubeDL + (açıksa) YouTube oturumu."""
    def __init__(self, params=None, *a, **k):
        super().__init__(params, *a, **k)
        oturum = _OTURUM
        if oturum is not None:
            from yt_dlp.cookies import YoutubeDLCookieJar
            kopya = YoutubeDLCookieJar()
            for c in oturum:
                kopya.set_cookie(c)
            self.__dict__["cookiejar"] = kopya  # cached_property'yi önceden doldur
FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()


def _ffmpeg_klasoru():
    """yt-dlp bazı işlerde (ör. kırpma) ffmpeg'i "ffmpeg" adıyla arıyor; imageio'nunkinin adı uzun.
    Destek klasöründe "ffmpeg" adlı bir kısayol oluşturup o klasörü döndürür.
    (Windows'ta kısayol için yönetici izni gerekir: aynı diskteyse sabit bağlantı, değilse kopya "ffmpeg.exe".)"""
    klasor = os.path.join(sistem.destek_klasoru("Hasbik"), "ffmpeg")
    kisayol = os.path.join(klasor, "ffmpeg.exe" if sistem.WINDOWS else "ffmpeg")
    try:
        os.makedirs(klasor, exist_ok=True)
        if sistem.WINDOWS:
            if not os.path.exists(kisayol) or os.path.getsize(kisayol) != os.path.getsize(FFMPEG):
                if os.path.exists(kisayol):
                    os.remove(kisayol)
                try:
                    os.link(FFMPEG, kisayol)
                except OSError:
                    shutil.copy2(FFMPEG, kisayol)
        elif os.path.realpath(kisayol) != os.path.realpath(FFMPEG):
            if os.path.lexists(kisayol):
                os.remove(kisayol)
            os.symlink(FFMPEG, kisayol)
        return klasor
    except OSError:
        return FFMPEG


FFMPEG_YERI = _ffmpeg_klasoru()  # yt-dlp'ye verilen yer (klasör); doğrudan çalıştırmak için FFMPEG
# yt-dlp kırpmada ffmpeg'i ayarlardan değil PATH'ten arıyor (FFmpegFD.available)
if os.path.isdir(FFMPEG_YERI):
    os.environ["PATH"] = FFMPEG_YERI + os.pathsep + os.environ.get("PATH", "")
# YouTube için gereken deno, çalışan Python'un yanında (.venv/bin ya da .app içindeki python/bin)
# (Python paketteki bir kısayolla başlatıldığında gerçek klasör farklıdır: ikisini de ekle)
os.environ["PATH"] = os.pathsep.join(dict.fromkeys([os.path.dirname(sys.executable),
                                                   os.path.dirname(os.path.realpath(sys.executable)),
                                                   os.environ.get("PATH", "")]))

DIL_ADLARI = {
    "tr": "Türkçe", "en": "İngilizce", "de": "Almanca", "fr": "Fransızca",
    "es": "İspanyolca", "it": "İtalyanca", "ru": "Rusça", "ar": "Arapça",
    "ja": "Japonca", "ko": "Korece", "pt": "Portekizce", "zh": "Çince",
    "az": "Azerbaycanca", "uz": "Özbekçe", "nl": "Felemenkçe",
}
SES_SECENEGI = "Sadece ses (M4A)"
SES_YEDEK_KBPS = 192  # kaynak AAC değilse (ör. yalnız Opus varsa) M4A'ya bu bit hızıyla çevrilir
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
        'with title "Hasbik" buttons {"İptal", "Devam"} default button "Devam"\n'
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
    _osa(f'display dialog {_q(mesaj)} with title "Hasbik" buttons {{"Tamam"}} default button "Tamam"')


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


class Duraklatildi(yt_dlp.utils.DownloadCancelled):
    """Kullanıcı duraklattı: yarım parçalar (.part) silinmez, aynı indirme tekrar başlatılınca kaldığı yerden sürer."""
    msg = "Duraklatıldı"


def sure_yaz(sn):
    """Saniyeyi dosya adına uygun "1.20" / "1.02.05" biçimine çevirir."""
    sn = int(round(sn))
    sa, dk, s = sn // 3600, sn // 60 % 60, sn % 60
    return f"{sa}.{dk:02d}.{s:02d}" if sa else f"{dk}.{s:02d}"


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
    """yt-dlp'nin bildirdiği video kodeği Mac'te dönüştürme gerektirir mi?
    Windows 11'in oynatıcısı VP9/AV1'i zaten açıyor: orada dönüştürme yok (hem hızlı hem kayıpsız)."""
    if not sistem.MAC:
        return False
    v = (vcodec or "").lower()
    return bool(v) and v != "none" and not v.startswith(("avc", "h264", "hev", "hvc", "h265"))


def yarim_dosyalari_sil(klasor, video_id, kapak=False):
    """İptal edilen indirmenin yarım parçalarını siler (tamamlanmış dosyalara dokunmaz).
    kapak: müzikte şarkıya gömülmek için inen kapak resmi de silinir."""
    if not video_id or not os.path.isdir(klasor):
        return
    for ad in os.listdir(klasor):
        if f"[{video_id}]" not in ad:
            continue
        if (ad.endswith((".part", ".ytdl")) or ".part-Frag" in ad or ".temp." in ad
                or ".donusum." in ad or ".kirp.part" in ad or re.search(r"\.f[\w-]+\.\w{2,4}(\.part)?$", ad)
                or (kapak and ad.endswith(tuple(f"[{video_id}].{u}" for u in ("jpg", "jpeg", "webp", "png"))))):
            try:
                os.remove(os.path.join(klasor, ad))
            except OSError:
                pass


# ---------- indirme ----------

def format_ayari(cozunurluk):
    """Seçime göre yt-dlp "format" / "format_sort" ayarları (indirme ve boyut tahmini ortak kullanır)."""
    if cozunurluk == SES_SECENEGI:
        # Önce AAC (M4A) ses: hiç dönüştürmeden birebir kopyalanır. YouTube'da en iyi ses ~130 kbps.
        return {"format": "ba[acodec^=mp4a]/ba/b"}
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


SECIM_ALANLARI = {"requested_formats", "requested_downloads", "requested_subtitles", "format_id", "format",
                  "url", "ext", "protocol", "vcodec", "acodec", "width", "height", "fps", "resolution", "tbr",
                  "vbr", "abr", "asr", "filesize", "filesize_approx", "format_note", "http_headers", "dynamic_range"}


def tahmini_boyut(info, cozunurluk):
    """İnecek (ve gerekirse Mac için dönüştürülecek) dosyanın yaklaşık boyutu, bayt. Bilinmiyorsa None."""
    sure = info.get("duration") or 0
    try:
        with YDL({"quiet": True, "no_warnings": True, **format_ayari(cozunurluk)}) as ydl:
            # Bilgide ilk çıkarmada yapılan seçim (requested_formats vb.) kalırsa yt-dlp onu tekrar kullanıyor;
            # o yüzden seçimle ilgili alanları atıp yalnızca video bilgisini ve format listesini veriyoruz
            temiz = {k: v for k, v in info.items() if k not in SECIM_ALANLARI}
            secilen = ydl.process_ie_result(dict(temiz, formats=list(info.get("formats") or [])), download=False)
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
        if cozunurluk == SES_SECENEGI:
            if not str(f.get("acodec") or "").startswith("mp4a") and sure:  # AAC değil: 192 kbps'e çevrilecek
                boyut = SES_YEDEK_KBPS * 1000 / 8 * sure
        elif f.get("vcodec") not in (None, "none") and donusum_gerekir_mi(f.get("vcodec")):
            # mac_uyumlu_yap ile aynı kural: 4K'ya kadar 2 kat, daha büyüğünde 1.5 kat, en az 4 Mbps
            carpan = 1.5 if max(f.get("width") or 0, f.get("height") or 0) > 4096 else 2
            hedef_kbps = max(_bit_hizi_kbps(f) * carpan, 4000)
            boyut = hedef_kbps * 1000 / 8 * sure if sure and _bit_hizi_kbps(f) else boyut * carpan
        toplam += boyut
    return int(toplam)


SABLON = "%(uploader|Bilinmeyen).50s - %(title|video).80s [%(id)s] %(height|ses)sp.%(ext)s"
SES_SABLONU = "%(uploader|Bilinmeyen).50s - %(title|video).80s [%(id)s].%(ext)s"


def indir(url, cozunurluk, altyazi=None, hooks=None, adim=None, klasor=None, on_ek="",
          iptal=None, donusum_ilerle=None, aralik=None, duraklat=None, bilgi_geldi=None, parca=None, ad=None):
    """cozunurluk: SES_SECENEGI, {"h", "fps", "genel"} sözlüğü, yükseklik (int) ya da "1080p" gibi etiket.
    hooks: yt-dlp progress_hooks; adim(ad): aşama bildirimi ("birlestir", "donusum");
    klasor/on_ek: çalma listesi için alt klasör ve "01 - " gibi sıra öneki;
    iptal(): True dönerse indirme durur (IptalEdildi); donusum_ilerle(yuzde, kalan_sn);
    aralik: (baslangic_sn, bitis_sn) verilirse sadece o kısım iner (kırpma);
    duraklat(): True dönerse indirme durur ama yarım parçalar kalır (Duraklatildi);
    bilgi_geldi(info): indirme başlamadan hemen önce video bilgisiyle çağrılır (kimlik, başlık, kapak);
    parca: kaydırmalı Instagram gönderisinde sadece bu sıradaki (1'den başlar) öğe iner;
    ad: verilirse dosya adı (uzantısız) şablon yerine bu olur."""
    if aralik:  # kırpma: ilerlemeyi görebilmek için ffmpeg'i kendimiz çalıştırıyoruz
        return kirp_indir(url, cozunurluk, aralik, klasor=klasor, on_ek=on_ek, iptal=iptal,
                          ilerle=donusum_ilerle, bilgi_geldi=bilgi_geldi, adim=adim)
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
        if duraklat and duraklat():
            raise Duraklatildi()

    sablon = SES_SABLONU if cozunurluk == SES_SECENEGI else SABLON
    if ad:
        sablon = ad.replace("%", "%%") + ".%(ext)s"
    if aralik:  # kırpılan parça tam videonun üstüne yazmasın
        sablon = sablon.replace(".%(ext)s", f" [{sure_yaz(aralik[0])}-{sure_yaz(aralik[1])}].%(ext)s")

    ayar = {
        "outtmpl": os.path.join(hedef, on_ek + sablon),
        "noplaylist": True,
        "ffmpeg_location": FFMPEG_YERI,
        "postprocessor_hooks": [kancasi],
        "postprocessors": [],
        "progress_hooks": [iptal_kancasi] + (hooks or []),
        "quiet": bool(hooks),
        "noprogress": bool(hooks),
    }
    if parca:
        ayar.update({"noplaylist": False, "playlist_items": str(parca)})
    if bilgi_geldi:
        def suzgec(info, *, incomplete=False):  # yt-dlp'nin "indirmeden önce" kancası; None = indir
            if not incomplete:
                bilgi_geldi(info)
            return None
        ayar["match_filter"] = suzgec

    ayar.update(format_ayari(cozunurluk))
    if cozunurluk == SES_SECENEGI:
        ayar["postprocessors"].append(
            # Kaynak zaten AAC ise yt-dlp sesi dönüştürmeden kopyalar (kayıpsız); değilse AAC'ye çevirir
            {"key": "FFmpegExtractAudio", "preferredcodec": "m4a", "preferredquality": str(SES_YEDEK_KBPS)})
        # Müzik uygulamasında kapaklı ve düzgün isimli görünsün: kapak resmini göm
        ayar["writethumbnail"] = True
        ayar["postprocessors"].append({"key": "FFmpegThumbnailsConvertor", "format": "jpg", "when": "before_dl"})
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

    # Başlık, sanatçı (kanal), tarih ve açıklama dosyanın içine yazılır; ses dosyasına kapak en son gömülür
    ayar["postprocessors"].append({"key": "FFmpegMetadata", "add_metadata": True, "add_chapters": False})
    if cozunurluk == SES_SECENEGI:
        ayar["postprocessors"].append({"key": "EmbedThumbnail", "already_have_thumbnail": False})

    with YDL(ayar) as ydl:
        info = ydl.extract_info(url, download=True)

    if not dosyalar and info:
        # Dosya zaten inmişse yt-dlp MoveFiles'ı çalıştırmaz; yolu bilgiden al
        girdiler = [info] + [g for g in (info.get("entries") or []) if g]  # playlist_items (gönderi öğesi) → liste
        for d in (d for g in girdiler for d in (g.get("requested_downloads") or [])):
            if d.get("filepath") and os.path.exists(d["filepath"]):
                dosyalar.append(d["filepath"])

    if cozunurluk != SES_SECENEGI:
        for yol in dosyalar:
            if iptal and iptal():
                raise IptalEdildi()
            mac_uyumlu_yap(yol, donusum_ilerle, iptal, basladi=(lambda: adim("donusum")) if adim else None)
    return dosyalar


def _kapak_jpg(info, klasor):
    """Videonun kapak resmini indirip jpg'ye çevirir (M4A'ya gömmek için). Olmazsa None."""
    adres = info.get("thumbnail")
    if not adres:
        return None
    ham = os.path.join(klasor, f".kapak-{info.get('id', 'x')}.img")
    jpg = os.path.join(klasor, f".kapak-{info.get('id', 'x')}.jpg")
    try:
        with YDL({"quiet": True}) as ydl, ydl.urlopen(adres) as cevap, open(ham, "wb") as f:
            f.write(cevap.read())
        subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-i", ham, jpg], check=True)
        return jpg
    except Exception:
        return None
    finally:
        if os.path.exists(ham):
            os.remove(ham)


def _kutular(veri, bas=0, son=None):
    """MP4 kutularını (box) sırayla verir: (tür, kutu_başı, içerik_başı, kutu_sonu)."""
    son = len(veri) if son is None else son
    i = bas
    while i + 8 <= son:
        boyut = int.from_bytes(veri[i:i + 4], "big")
        tur = veri[i + 4:i + 8].decode("latin-1")
        ic = i + 8
        if boyut == 1:
            boyut = int.from_bytes(veri[i + 8:i + 16], "big")
            ic = i + 16
        elif boyut == 0:
            boyut = son - i
        if boyut < 8:
            return
        yield tur, i, ic, i + boyut
        i += boyut


def _sidx_coz(veri, ic):
    """sidx kutusu: hangi saniye dosyanın hangi baytında. Döndürür [(başlangıç_sn, bitiş_sn, bayt_başı, bayt_sonu)]."""
    surum = veri[ic]
    j = ic + 4 + 4  # sürüm/bayraklar + reference_ID
    olcek = int.from_bytes(veri[j:j + 4], "big"); j += 4
    if surum == 0:
        ilk_zaman = int.from_bytes(veri[j:j + 4], "big"); ilk_ofset = int.from_bytes(veri[j + 4:j + 8], "big"); j += 8
    else:
        ilk_zaman = int.from_bytes(veri[j:j + 8], "big"); ilk_ofset = int.from_bytes(veri[j + 8:j + 16], "big"); j += 16
    adet = int.from_bytes(veri[j + 2:j + 4], "big"); j += 4
    return olcek, ilk_zaman, ilk_ofset, adet, j


class _Sessiz:
    """yt-dlp'nin kayıtlarını sustur (arka plandaki parça indirmeleri ekrana/günlüğe yazmasın)."""
    def debug(self, *a): pass
    def warning(self, *a): pass
    def error(self, *a): pass


def _aralik_indir(info, f, a, b, yol):
    """f biçiminin [a, b] bayt aralığını yt-dlp'nin kendi indiricisiyle indirir. (YouTube, yt-dlp'nin indiricisinden
    gelen aralık isteklerini kabul ediyor; elle kurulan aynı istek 403 alıyor.) 10 MB'lık iç parçalama kapalı,
    aralığı zaten biz parçalıyoruz."""
    tek = {k: v for k, v in {**info, **f}.items() if k not in ("requested_formats", "downloader_options")}
    tek["http_headers"] = {**(f.get("http_headers") or info.get("http_headers") or {}), "Range": f"bytes={a}-{b}"}
    with YDL({"quiet": True, "no_warnings": True, "noprogress": True, "nopart": True,
                           "overwrites": True, "logger": _Sessiz()}) as ydl:
        ydl.dl(yol, tek)
    if not os.path.exists(yol) or os.path.getsize(yol) != b - a + 1:
        raise RuntimeError("parça eksik indi")


def _baytlari_indir(info, f, a, b, klasor, ilerle=None, iptal=None):
    """[a, b] bayt aralığını 4 MB'lık parçalarla, 4 bağlantıyla aynı anda indirir. Döndürür: sıralı geçici dosyalar."""
    from concurrent.futures import ThreadPoolExecutor
    parca = 4 * 1024 * 1024
    araliklar = [(x, min(x + parca, b + 1) - 1) for x in range(a, b + 1, parca)]
    toplam, indi, basla = b - a + 1, [0], time.monotonic()

    def indir_parca(n_ab):
        n, (x, y) = n_ab
        if iptal and iptal():
            raise IptalEdildi()
        parca_yol = os.path.join(klasor, f"p.{f['format_id']}.{n:05d}.bin")
        _aralik_indir(info, f, x, y, parca_yol)
        indi[0] += y - x + 1
        if ilerle:
            gecen = time.monotonic() - basla
            hiz = indi[0] / gecen if gecen > 0 else 0
            ilerle(indi[0] / toplam * 100, (toplam - indi[0]) / hiz if hiz else None)
        return parca_yol

    with ThreadPoolExecutor(max_workers=4) as havuz:
        return list(havuz.map(indir_parca, enumerate(araliklar)))


def _dosyaya_yaz(yol, bas_baytlar, parca_yollari):
    with open(yol, "wb") as dosya:
        dosya.write(bas_baytlar)
        for py in parca_yollari:
            with open(py, "rb") as d:
                shutil.copyfileobj(d, dosya)
            os.remove(py)


def _bas_oku(info, f, klasor, a=0, b=262143):
    """Dosyanın [a, b] baytlarını belleğe okur (içindekiler tablosu için)."""
    yol = os.path.join(klasor, f"bas.{f['format_id']}.{a}.bin")
    _aralik_indir(info, f, a, b, yol)
    with open(yol, "rb") as d:
        veri = d.read()
    os.remove(yol)
    return veri


def _mp4_parcasi(info, f, bas, bit, yol, klasor, ilerle, iptal, bas_veri):
    """DASH MP4: moov + sidx ("hangi saniye hangi baytta") ile sadece aralığa düşen parçaları indirir."""
    moov_sonu = sidx = None
    for tur, _, ic, k_son in _kutular(bas_veri):
        if tur == "moov":
            moov_sonu = k_son
        elif tur == "sidx":
            sidx = (ic, k_son)
            break
    if not moov_sonu or not sidx or sidx[1] > len(bas_veri):
        return False
    olcek, zaman, ofset, adet, j = _sidx_coz(bas_veri, sidx[0])
    konum = sidx[1] + ofset
    secilen = []
    for _ in range(adet):
        boyut = int.from_bytes(bas_veri[j:j + 4], "big") & 0x7FFFFFFF
        sure = int.from_bytes(bas_veri[j + 4:j + 8], "big")
        j += 12
        if (zaman + sure) / olcek > bas - 0.5 and zaman / olcek < bit + 0.5:
            secilen.append((konum, konum + boyut))
        zaman += sure
        konum += boyut
    if not secilen:
        return False
    parcalar = _baytlari_indir(info, f, secilen[0][0], secilen[-1][1] - 1, klasor, ilerle, iptal)
    _dosyaya_yaz(yol, bas_veri[:moov_sonu], parcalar)  # ftyp + moov (sidx'i atlıyoruz; bayt yerleri değişti)
    return True


def _ebml_sayi(veri, i, kimlik=False):
    """EBML değişken uzunluklu sayı. Döndürür (değer, sonraki_konum). Kimlikte işaret biti korunur."""
    ilk = veri[i]
    uzunluk = 1
    while uzunluk <= 8 and not ilk & (0x80 >> (uzunluk - 1)):
        uzunluk += 1
    if uzunluk > 8:
        raise ValueError("bozuk EBML")
    deger = ilk if kimlik else ilk & (0xFF >> uzunluk)
    for k in range(1, uzunluk):
        deger = (deger << 8) | veri[i + k]
    if not kimlik and deger == (1 << (7 * uzunluk)) - 1:
        deger = None  # bilinmeyen boyut
    return deger, i + uzunluk


def _ebml_ogeler(veri, i, son):
    """(kimlik, veri_başı, veri_sonu) — son taşarsa elde olan kadar."""
    while i < son and i < len(veri):
        try:
            kimlik, j = _ebml_sayi(veri, i, kimlik=True)
            boyut, j = _ebml_sayi(veri, j)
        except (ValueError, IndexError):
            return
        yield kimlik, j, (son if boyut is None else j + boyut)
        if boyut is None:
            return
        i = j + boyut


def _ebml_uint(veri, a, b):
    return int.from_bytes(veri[a:b], "big") if b > a else 0


def _webm_parcasi(info, f, bas, bit, yol, klasor, ilerle, iptal, bas_veri):
    """DASH WebM (VP9): Cues ("hangi saniye hangi küme/baytta") ile sadece aralığa düşen kümeleri indirir.
    Yerel dosya: EBML başlığı + boyutu bilinmeyen Segment + Info + Tracks + seçilen kümeler."""
    ebml = segment = None
    for kimlik, a, b in _ebml_ogeler(bas_veri, 0, len(bas_veri)):
        if kimlik == 0x1A45DFA3:
            ebml = bas_veri[:b]
        elif kimlik == 0x18538067:
            segment = a
            break
    if ebml is None or segment is None:
        return False
    olcek = 1_000_000  # ns
    info_ogesi = tracks = cues = None
    for kimlik, a, b in _ebml_ogeler(bas_veri, segment, len(bas_veri)):
        if kimlik == 0x1549A966:  # Info
            info_ogesi = (a, b)
            for k2, a2, b2 in _ebml_ogeler(bas_veri, a, b):
                if k2 == 0x2AD7B1:
                    olcek = _ebml_uint(bas_veri, a2, b2)
        elif kimlik == 0x1654AE6B:  # Tracks
            tracks = (a, b)
        elif kimlik == 0x1C53BB6B:  # Cues
            cues = (a, b)
        elif kimlik == 0x1F43B675:  # ilk Cluster: içindekiler bitti
            break
    if not info_ogesi or not tracks or not cues or cues[1] > len(bas_veri):
        return False
    noktalar = []  # (saniye, Segment'e göre bayt)
    for kimlik, a, b in _ebml_ogeler(bas_veri, cues[0], cues[1]):
        if kimlik != 0xBB:
            continue
        zaman = konum = None
        for k2, a2, b2 in _ebml_ogeler(bas_veri, a, b):
            if k2 == 0xB3:
                zaman = _ebml_uint(bas_veri, a2, b2) * olcek / 1e9
            elif k2 == 0xB7 and konum is None:
                for k3, a3, b3 in _ebml_ogeler(bas_veri, a2, b2):
                    if k3 == 0xF1:
                        konum = _ebml_uint(bas_veri, a3, b3)
        if zaman is not None and konum is not None:
            noktalar.append((zaman, konum))
    noktalar.sort()
    if not noktalar:
        return False
    once = [n for n in noktalar if n[0] <= bas - 0.5] or noktalar[:1]
    sonra = [n for n in noktalar if n[0] > bit + 0.5]
    ilk_bayt = segment + once[-1][1]
    son_bayt = (segment + sonra[0][1] - 1) if sonra else ((f.get("filesize") or 0) - 1)
    if son_bayt <= ilk_bayt:
        return False
    parcalar = _baytlari_indir(info, f, ilk_bayt, son_bayt, klasor, ilerle, iptal)

    def oge(kimlik_bayt, govde):  # EBML öğesi yaz (boyut 8 baytlık vint)
        return kimlik_bayt + (0x01 << 56 | len(govde)).to_bytes(8, "big") + govde
    baslik = (ebml + bytes.fromhex("18538067") + bytes.fromhex("01FFFFFFFFFFFFFF")  # Segment, boyutu bilinmiyor
              + oge(bytes.fromhex("1549A966"), bas_veri[info_ogesi[0]:info_ogesi[1]])
              + oge(bytes.fromhex("1654AE6B"), bas_veri[tracks[0]:tracks[1]]))
    _dosyaya_yaz(yol, baslik, parcalar)
    return True


def _parca_baytlari(info, f, bas, bit, yol, klasor, ilerle=None, iptal=None):
    """YouTube'un DASH dosyasından SADECE [bas, bit] aralığını indirir (MP4: sidx, WebM: Cues "içindekiler"i).
    Önce baştaki küçük kısmı okur, sonra o saniyelere düşen baytları 4 bağlantıyla paralel indirir.
    Döndürür True; biçim buna uygun değilse False (çağıran bütün dosyayı indirir)."""
    if f.get("ext") not in ("mp4", "m4a", "webm") or f.get("protocol") not in ("https", "http"):
        return False
    try:
        bas_veri = _bas_oku(info, f, klasor)
    except Exception:
        return False
    if f["ext"] == "webm":
        return _webm_parcasi(info, f, bas, bit, yol, klasor, ilerle, iptal, bas_veri)
    return _mp4_parcasi(info, f, bas, bit, yol, klasor, ilerle, iptal, bas_veri)


def _yerel_kopya(info, bicimler, klasor, ilerle=None, iptal=None):
    """Verilen biçimleri (ör. yalnız ses) yt-dlp'nin kendi indiricisiyle bütün olarak geçici klasöre indirir.
    YouTube bazı dosyaları (ör. M4A ses) parça parça okutmuyor (403); kırpma bunların yerel kopyasından yapılır.
    Video bilgisini yeniden çekmez (ilk çıkarılan adresler kullanılır). Döndürür: [yol];
    ilerle(yuzde, kalan) 0–100 arası indirme ilerlemesi."""
    parcalar = {}

    def kanca(d):
        if iptal and iptal():
            raise IptalEdildi()
        if d.get("status") not in ("downloading", "finished") or not ilerle:
            return
        fid = (d.get("info_dict") or {}).get("format_id") or d.get("filename")
        toplam = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
        parcalar[fid] = (toplam if d["status"] == "finished" else d.get("downloaded_bytes") or 0, toplam)
        hepsi = sum(t for _, t in parcalar.values())
        indi = sum(i for i, _ in parcalar.values())
        hiz = d.get("speed")
        ilerle(indi / hepsi * 100 if hepsi else 0, (hepsi - indi) / hiz if hiz and hepsi else None)

    ayar = {"quiet": True, "no_warnings": True, "noprogress": True, "progress_hooks": [kanca],
            "outtmpl": os.path.join(klasor, "kaynak.f%(format_id)s.%(ext)s")}
    yollar = []
    with YDL(ayar) as ydl:
        for f in bicimler:
            tek = {k: v for k, v in {**info, **f}.items() if k != "requested_formats"}
            yol = ydl.prepare_filename(tek)
            ydl.dl(yol, tek)
            yollar.append(yol)
    return yollar


def kirp_indir(url, cozunurluk, aralik, klasor=None, on_ek="", iptal=None, ilerle=None, bilgi_geldi=None, adim=None):
    """Videonun sadece [başlangıç, bitiş] aralığını indirir. yt-dlp'nin kendi kırpması ffmpeg'in ilerlemesini
    okumadığı için (çubuk boş kalıyordu) ffmpeg'i -progress ile kendimiz çalıştırıyoruz.
    Video: önce sadece aralığı internetten okumayı dener (hızlı); YouTube reddederse (403) bütününü indirip keser.
    Ses (M4A): bütün dosya küçük olduğu ve YouTube parça okumaya izin vermediği için önce indirir, sonra keser.
    Video tek geçişte Mac'in donanım kodlayıcısıyla hem kesilir hem Mac uyumlu olur; AAC ses kayıpsız kopyalanır.
    ilerle(yuzde, kalan_sn) ile ilerleme bildirilir; iptal() True olursa durur (IptalEdildi)."""
    bas, bit = float(aralik[0]), float(aralik[1])
    uzunluk = max(bit - bas, 0.5)
    hedef = klasor or OUT
    os.makedirs(hedef, exist_ok=True)
    ses = cozunurluk == SES_SECENEGI
    sablon = (SES_SABLONU if ses else SABLON).replace(".%(ext)s", f" [{sure_yaz(bas)}-{sure_yaz(bit)}].%(ext)s")
    ayar = {"quiet": True, "no_warnings": True, "noplaylist": True, "ffmpeg_location": FFMPEG_YERI,
            "outtmpl": os.path.join(hedef, on_ek + sablon), **format_ayari(cozunurluk)}
    with YDL(ayar) as ydl:
        info = ydl.extract_info(url, download=False)
        if bilgi_geldi:
            bilgi_geldi(info)
        bicimler = info.get("requested_formats") or [info]
        cikti = os.path.splitext(ydl.prepare_filename(info))[0] + (".m4a" if ses else ".mp4")

    def yerel_girdi(yol):
        # Sadece aralığın baytlarıyla kurulan dosya gerçek zamandan başlar (ör. 676,3. sn). ffmpeg girişteki -ss'yi
        # dosyanın başlangıcına EKLEDİĞİ için kesme noktasını başlangıca göre veriyoruz.
        cikti_ = subprocess.run([FFMPEG, "-hide_banner", "-i", yol], capture_output=True, text=True).stderr
        m = re.search(r"start: (-?[\d.]+)", cikti_)
        baslangic = float(m.group(1)) if m else 0.0
        return ["-ss", f"{max(bas - baslangic, 0):.3f}", "-to", f"{max(bit - baslangic, 0.5):.3f}", "-i", yol]

    def komut_kur(girdiler, kapak):
        komut = [FFMPEG, "-hide_banner", "-loglevel", "error", "-nostats", "-progress", "pipe:1", "-y"]
        for g in girdiler:
            komut += g
        video = next((i for i, f in enumerate(bicimler) if f.get("vcodec") not in (None, "none")), None)
        sesi = next((i for i, f in enumerate(bicimler) if f.get("acodec") not in (None, "none")), None)
        if ses:
            kaynak = bicimler[sesi if sesi is not None else 0]
            if kapak:
                komut += ["-i", kapak]
            komut += ["-map", f"{sesi or 0}:a:0"]
            komut += ["-c:a", "copy"] if str(kaynak.get("acodec") or "").startswith("mp4a") else ["-c:a", "aac", "-b:a", f"{SES_YEDEK_KBPS}k"]
            if kapak:
                komut += ["-map", f"{len(girdiler)}:v:0", "-c:v", "mjpeg", "-disposition:v:0", "attached_pic"]
        else:
            vf = bicimler[video if video is not None else 0]
            genislik, yukseklik = vf.get("width") or 0, vf.get("height") or 0
            kaynak_kbps = int(vf.get("vbr") or vf.get("tbr") or 0)
            kopyala = not donusum_gerekir_mi(vf.get("vcodec"))  # zaten H.264/HEVC: yeniden kodlamaya gerek yok
            if max(genislik, yukseklik) > 4096:  # 8K: H.264 kodlayıcı yetmez (mac_uyumlu_yap ile aynı kural)
                kod, etiket, br = "hevc_videotoolbox", "hvc1", max(int(kaynak_kbps * 1.5), 4000)
            else:
                kod, etiket, br = "h264_videotoolbox", "avc1", max(int(kaynak_kbps * 2), 4000)
            komut += ["-map", f"{video or 0}:v:0"]
            if sesi is not None:
                komut += ["-map", f"{sesi}:a:0"]
                af = bicimler[sesi]
                komut += ["-c:a", "copy"] if str(af.get("acodec") or "").startswith("mp4a") else ["-c:a", "aac", "-b:a", "192k"]
            if kopyala:
                # Kopyalarken kesim en yakın önceki anahtar kareden başlar (birkaç sn erken; seçilen kısım hep içinde)
                komut += ["-c:v", "copy", "-avoid_negative_ts", "make_zero"]
            else:
                komut += ["-c:v", kod, "-b:v", f"{br}k", "-pix_fmt", "yuv420p", "-tag:v", etiket]
        sanatci = info.get("artist") or info.get("uploader") or info.get("channel") or ""
        for anahtar, deger in (("title", info.get("title")), ("artist", sanatci), ("date", info.get("upload_date")),
                               ("comment", info.get("webpage_url"))):
            if deger:
                komut += ["-metadata", f"{anahtar}={deger}"]
        return komut + ["-movflags", "+faststart"]

    gecici = os.path.splitext(cikti)[0] + ".kirp.part" + os.path.splitext(cikti)[1]

    def calistir(komut, ilk, son):
        """ffmpeg'i çalıştırır; ilerlemeyi ilk–son yüzdesi arasına yayar. Döndürür: (başarılı, hata metni)."""
        p = subprocess.Popen(komut + [gecici], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        basla = time.monotonic()
        for satir in p.stdout:
            if iptal and iptal():
                p.kill()
                p.wait()
                raise IptalEdildi()
            if ilerle and satir.startswith("out_time_us="):
                try:
                    t = int(satir.split("=")[1]) / 1e6
                except ValueError:
                    continue
                gecen = time.monotonic() - basla
                ilerle(ilk + min(max(t, 0) / uzunluk, 1) * (son - ilk), gecen / t * (uzunluk - t) if t > 0.5 else None)
        p.wait()
        return p.returncode == 0 and os.path.exists(gecici), (p.stderr.read() or "").strip()

    import tempfile
    gecici_klasor = tempfile.mkdtemp(prefix=".kirp-", dir=hedef)
    kapak = None
    try:
        # Her parça (görüntü/ses) için: önce SADECE seçilen saniyelerin baytlarını indir (hızlı, az veri);
        # biçim buna uygun değilse bütün dosyayı indir. Sonra hepsi yerelde kesilir/birleştirilir.
        kapak = _kapak_jpg(info, gecici_klasor) if ses else None
        boyutlar = [f.get("filesize") or f.get("filesize_approx") or 1 for f in bicimler]
        tahmini = [b * min(uzunluk / (info.get("duration") or uzunluk), 1) for b in boyutlar]
        agirlik = [t / sum(tahmini) * 80 for t in tahmini]  # indirme %0–80, kesme %80–100
        # Görüntü ve ses AYNI ANDA iner: YouTube her dosyanın ilk isteğini birkaç saniye bekletiyor, üst üste binsin
        from concurrent.futures import ThreadPoolExecutor
        oranlar = [0.0] * len(bicimler)
        kalanlar = [None] * len(bicimler)

        def bildir():
            if ilerle:
                bilinen = [k for k in kalanlar if k is not None]
                ilerle(sum(o * w for o, w in zip(oranlar, agirlik)) / 100, max(bilinen) if bilinen else None)

        def hazirla(i):
            f = bicimler[i]

            def pay(y, k):
                oranlar[i], kalanlar[i] = y, k
                bildir()
            yol = os.path.join(gecici_klasor, f"kaynak.{i}.{f.get('ext') or 'mp4'}")
            if not _parca_baytlari(info, f, bas, bit, yol, gecici_klasor, pay, iptal):
                yol = _yerel_kopya(info, [f], gecici_klasor, pay, iptal)[0]
            oranlar[i], kalanlar[i] = 100, 0
            bildir()
            return yol

        with ThreadPoolExecutor(max_workers=len(bicimler)) as havuz:
            yollar = list(havuz.map(hazirla, range(len(bicimler))))
        tamam, hata = calistir(komut_kur([yerel_girdi(y) for y in yollar], kapak), 80, 100)
    except BaseException:
        if os.path.exists(gecici):
            os.remove(gecici)
        raise
    finally:
        shutil.rmtree(gecici_klasor, ignore_errors=True)
    if not tamam:
        if os.path.exists(gecici):
            os.remove(gecici)
        raise RuntimeError(("Seçilen parça indirilemedi. " + hata.splitlines()[-1][:160]) if hata else "Seçilen parça indirilemedi.")
    os.replace(gecici, cikti)
    return [cikti]



# ---------- Instagram gönderisi (fotoğraf / kaydırmalı) ----------
# yt-dlp gönderideki resimlerin adreslerini "thumbnails" olarak verir ama fotoğrafı kendisi indirmez
# ("There is no video in this post"). Biz gönderiyi işlemeden (process=False) okuyup fotoğrafları kendimiz indiririz.
INSTAGRAM_GONDERI = re.compile(r"https?://(?:www\.)?instagram\.com/(?:[\w.]+/)?p/([\w-]+)", re.I)
INSTAGRAM_BASLIK = {"Referer": "https://www.instagram.com/"}


def _gonderi_basligi(info):
    """Açıklamanın ilk satırı (dosya adı ve liste için kısa); yoksa "Gönderi"."""
    aciklama = (info.get("description") or "").strip().splitlines()
    ad = re.sub(r"\s+", " ", aciklama[0]).strip() if aciklama else ""
    if len(ad) > 60:
        ad = ad[:60].rsplit(" ", 1)[0] + "…"
    return ad or "Gönderi"


def _resim_boyu(r):
    """(genişlik, kırpılmış_mı). Boyut yazılmamışsa adresteki "stp=…_p1080x1080" / "s150x150" ipucundan okunur;
    hiç boyut ipucu olmayan adres orijinal (tam boy) resimdir. "c0.408.3280.3280a" = kare kırpılmış kopya."""
    if r.get("width"):
        return r["width"], False
    stp = (re.search(r"[?&]stp=([^&]+)", r.get("url") or "") or [None, ""])[1]
    kirpik = bool(re.match(r"c\d", stp))
    m = re.search(r"(?:^|_)[ps](\d+)x(\d+)", stp)
    return (int(m.group(1)) if m else 100000), kirpik


def _resim_puani(r):
    genislik, kirpik = _resim_boyu(r)
    return (not kirpik, genislik)


def gonderi_bilgisi(url):
    """Instagram gönderisindeki fotoğraf ve videolar: {id, baslik, kanal, ogeler: [{sira, tur, adres, kapak}]}.
    tur "foto" ise adres en büyük resmin adresidir (bir süre sonra geçersizleşir, gerekirse yeniden sorulur)."""
    with YDL({"quiet": True, "no_warnings": True, "skip_download": True, "ignore_no_formats_error": True}) as ydl:
        info = ydl.extract_info(url, download=False, process=False)
    girdiler = list(info.get("entries") or []) if info.get("_type") == "playlist" else [info]
    ogeler = []
    for sira, e in enumerate(girdiler, 1):
        resimler = [r for r in e.get("thumbnails") or [] if r.get("url")]
        if not resimler:
            continue
        buyuk = max(resimler, key=_resim_puani)
        kucukler = [r for r in resimler if _resim_boyu(r)[0] >= 150]
        kucuk = min(kucukler, key=lambda r: _resim_boyu(r)[0]) if kucukler else buyuk
        ogeler.append({"sira": sira, "tur": "video" if e.get("formats") else "foto",
                       "adres": buyuk["url"], "kapak": kucuk["url"], "id": e.get("id") or info.get("id")})
    return {"id": info.get("id"), "baslik": _gonderi_basligi(info),
            "kanal": info.get("channel") or info.get("uploader") or "", "ogeler": ogeler}


UZANTILAR = {"image/webp": "webp", "image/png": "png", "image/heic": "heic", "image/avif": "avif", "image/jpeg": "jpg",
             "audio/mpeg": "mp3", "audio/mp3": "mp3", "audio/mp4": "m4a", "audio/x-m4a": "m4a", "audio/aac": "aac",
             "audio/ogg": "ogg", "audio/opus": "opus", "audio/wav": "wav", "audio/x-wav": "wav"}


def foto_indir(adres, yol, iptal=None, ilerle=None):
    """Resmi indirir; uzantıyı sunucunun söylediği türe göre koyar (genelde .jpg). Dosyanın yolunu döndürür."""
    return dosya_indir(adres, yol, iptal, ilerle, varsayilan="jpg", basliklar=INSTAGRAM_BASLIK)


def dosya_indir(adres, yol, iptal=None, ilerle=None, varsayilan="jpg", basliklar=None):
    """Tek bir dosyayı doğrudan indirir; uzantı sunucunun söylediği türden (bilinmiyorsa adresten, o da yoksa
    varsayılan). Aynı adda dosya varsa " (2)" ekler. ilerle(inen, toplam, hız). Dosyanın yolunu döndürür."""
    with YDL({"quiet": True, "no_warnings": True}) as ydl:
        yanit = ydl.urlopen(yt_dlp.networking.Request(adres, headers=basliklar or {}))
        tur = (yanit.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        adresten = re.search(r"\.(mp3|m4a|aac|ogg|opus|wav|jpe?g|png|webp)(?:$|[?#])", yanit.url or adres, re.I)
        uzanti = UZANTILAR.get(tur) or (adresten.group(1).lower() if adresten else varsayilan)
        yol = f"{yol}.{uzanti}"
        sayi = 2
        while os.path.exists(yol):  # aynı gönderi ikinci kez inerse üstüne yazma
            yol = re.sub(r"(?: \(\d+\))?\.(\w+)$", f" ({sayi}).\\1", yol)
            sayi += 1
        toplam = int(yanit.headers.get("Content-Length") or 0)
        gecici, indi, basla = yol + ".part", 0, time.monotonic()
        try:
            with open(gecici, "wb") as f:
                while True:
                    if iptal and iptal():
                        raise IptalEdildi()
                    parca = yanit.read(65536)
                    if not parca:
                        break
                    f.write(parca)
                    indi += len(parca)
                    if ilerle:
                        gecen = time.monotonic() - basla
                        ilerle(indi, toplam, indi / gecen if gecen > 0 else 0)
        except BaseException:
            if os.path.exists(gecici):
                os.remove(gecici)
            raise
    os.replace(gecici, yol)
    return yol


# ---------- Spotify podcast'i (herkese açık RSS'ten) ----------
# Spotify'ın kendi ses dosyaları kilitli (DRM) ve bunu aşmıyoruz. Ama podcast'lerin çoğunu sahibi herkese açık bir RSS
# akışıyla da yayınlar; Spotify sadece onu gösterir. Spotify'ın açık "embed" sayfasından bölüm ve podcast adını okuyup
# Apple'ın açık podcast dizininden RSS'i buluyoruz, bölümün mp3'ünü oradan (sahibinin yayınladığı yerden) indiriyoruz.
SPOTIFY_PODCAST = re.compile(r"https?://open\.spotify\.com/(?:intl-[\w-]+/)?(episode|show)/(\w+)", re.I)


class PodcastBulunamadi(Exception):
    """Kullanıcıya gösterilecek Türkçe açıklamayla."""


def _getir(adres):
    with YDL({"quiet": True, "no_warnings": True}) as ydl:
        return ydl.urlopen(yt_dlp.networking.Request(adres)).read()


def _sade(metin):
    return re.sub(r"[\W_]+", "", (metin or "").casefold())


def spotify_podcast(url):
    """Spotify bölüm (ya da podcast: en yeni bölümü) linki -> {program, bolum, adres, boyut, kapak}."""
    import json
    import urllib.parse
    import xml.etree.ElementTree as ET
    from email.utils import parsedate_to_datetime
    from datetime import datetime

    tur, kimlik = SPOTIFY_PODCAST.match(url).groups()
    sayfa = _getir(f"https://open.spotify.com/embed/{tur.lower()}/{kimlik}").decode("utf-8", "replace")
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', sayfa, re.S)
    if not m:
        raise PodcastBulunamadi("Spotify sayfasını okuyamadım.")
    e = json.loads(m.group(1))["props"]["pageProps"]["state"]["data"]["entity"]
    if e.get("isAudiobook") or e.get("type") != "episode":
        raise PodcastBulunamadi("Bu bir podcast bölümü değil (sesli kitap ya da şarkı); Spotify bunları kilitli veriyor.")
    bolum, program = e.get("title") or e.get("name") or "", e.get("subtitle") or ""
    tarih = ((e.get("releaseDate") or {}).get("isoString") or "")[:10]
    kapaklar = sorted(e.get("relatedEntityCoverArt") or (e.get("coverArt") or {}).get("sources") or [],
                      key=lambda k: k.get("maxWidth") or 0)
    kapak = kapaklar[-1]["url"] if kapaklar else ""

    # Apple'ın herkese açık podcast dizini: podcast adı -> RSS adresi
    rss = None
    for ulke in ("tr", "us"):
        q = urllib.parse.urlencode({"media": "podcast", "term": program, "country": ulke, "limit": 25})
        for sonuc in json.loads(_getir(f"https://itunes.apple.com/search?{q}"))["results"]:
            if sonuc.get("feedUrl") and _sade(sonuc.get("collectionName")) == _sade(program):
                rss = sonuc["feedUrl"]
                break
        if rss:
            break
    if not rss:
        raise PodcastBulunamadi(f"\"{program}\" sadece Spotify'da yayınlanıyor; açık bir kaynağı yok, indiremiyorum.")

    kok = ET.fromstring(_getir(rss))
    ITUNES = "{http://www.itunes.com/dtds/podcast-1.0.dtd}"
    kanal_resmi = kok.find(f"channel/{ITUNES}image")
    kanal_kapagi = kanal_resmi.get("href") if kanal_resmi is not None else ""
    adaylar = []
    for oge in kok.iter("item"):
        ek = oge.find("enclosure")
        if ek is None or not ek.get("url"):
            continue
        baslik = oge.findtext("title") or ""
        try:
            gun = parsedate_to_datetime(oge.findtext("pubDate")).date().isoformat()
        except Exception:
            gun = ""
        adaylar.append((baslik, gun, ek.get("url"), None,
                        (oge.find(f"{ITUNES}image") is not None and oge.find(f"{ITUNES}image").get("href")) or ""))
    bulunan = next((a for a in adaylar if _sade(a[0]) == _sade(bolum)), None)
    if not bulunan and tarih:  # başlık biraz farklı yazılmış olabilir: aynı gün yayınlanan ve adı birbirini içeren
        bulunan = next((a for a in adaylar if a[1] == tarih and (_sade(bolum) in _sade(a[0]) or _sade(a[0]) in _sade(bolum))),
                       None)
    if not bulunan:
        raise PodcastBulunamadi(f"\"{bolum}\" bölümünü podcast'in açık yayınında bulamadım (sadece Spotify'a özel olabilir).")
    return {"program": program, "bolum": bolum, "adres": bulunan[2],
            "kapak": (kapaklar[0]["url"] if kapaklar else "") or bulunan[4] or kanal_kapagi,  # listede küçüğü yeter
            "kapakBuyuk": bulunan[4] or kanal_kapagi or kapak,  # dosyaya gömülecek: bölümün kendi kapağı (genelde 3000 px)
            "tarih": tarih, "enYeni": tur.lower() == "show"}


def ses_etiketle(yol, etiket=None, kapak_adresi=None, en_fazla=1400):
    """Ses dosyasına (mp3/m4a) kapak resmini ve başlık/sanatçı/albüm/tarih bilgisini gömer; ses yeniden
    kodlanmaz (-c copy). Kapak en fazla `en_fazla` piksele küçültülür. Bir şey ters giderse dosya olduğu gibi kalır."""
    kok, uzanti = os.path.splitext(yol)
    ham, jpg, gecici = kok + ".kapak.img", kok + ".kapak.jpg", kok + ".etiketli" + uzanti
    try:
        girdiler, haritalar, kapak_ayari = ["-i", yol], ["-map", "0:a"], []
        if kapak_adresi:
            try:
                with YDL({"quiet": True, "no_warnings": True}) as ydl, ydl.urlopen(kapak_adresi) as cevap, \
                        open(ham, "wb") as f:
                    f.write(cevap.read())
                subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-i", ham,
                                "-vf", f"scale='min({en_fazla},iw)':-2", "-q:v", "3", jpg], check=True, timeout=60)
                girdiler += ["-i", jpg]
                haritalar += ["-map", "1:0"]
                kapak_ayari = ["-disposition:v", "attached_pic"]
                if uzanti.lower() == ".mp3":
                    kapak_ayari += ["-metadata:s:v", "title=Album cover", "-metadata:s:v", "comment=Cover (front)"]
            except Exception as e:
                print("[etiket] kapak alınamadı:", e, flush=True)
        bilgiler = []
        for anahtar, deger in (etiket or {}).items():
            if deger:
                bilgiler += ["-metadata", f"{anahtar}={deger}"]
        if len(girdiler) == 2 and not bilgiler:
            return yol
        komut = [FFMPEG, "-hide_banner", "-loglevel", "error", "-y", *girdiler, *haritalar, "-c", "copy",
                 *kapak_ayari, *bilgiler]
        if uzanti.lower() == ".mp3":
            komut += ["-id3v2_version", "3"]
        subprocess.run(komut + [gecici], check=True, timeout=300)
        os.replace(gecici, yol)
    except Exception as e:
        print("[etiket] gömülemedi:", e, flush=True)
    finally:
        for f in (ham, jpg, gecici):
            if os.path.exists(f):
                os.remove(f)
    return yol


def dosya_kalitesi(yol):
    """İnen videonun gerçek kalitesi, YouTube adıyla: "1080p", "720p60", "2160p". Okunamazsa None."""
    bilgi = subprocess.run([FFMPEG, "-hide_banner", "-i", yol], capture_output=True, text=True).stderr
    satir = next((l for l in bilgi.splitlines() if "Video:" in l and "attached pic" not in l), "")
    boyut = re.search(r", (\d{2,5})x(\d{2,5})", satir)
    if not boyut:
        return None
    fps = re.search(r"([\d.]+) fps", satir)
    sinif = kalite_sinifi(int(boyut.group(1)), int(boyut.group(2)))
    return f"{sinif}p" + ("60" if fps and float(fps.group(1)) > 35 else "")


_SES_BASAMAKLARI = (48, 64, 96, 128, 160, 192, 256, 320)


def ses_kbps(yol):
    """M4A'nın gerçek bit hızı (kbps), dosyanın kendisinden okunur (1 ms). YouTube'un sesi tam 128/256 değil
    129,5 ya da 255 gibi gelir: bilinen basamağa çok yakınsa o yazılır, değilse ölçülen sayı. Okunamazsa None."""
    try:
        from mutagen.mp4 import MP4
        hiz = MP4(yol).info.bitrate / 1000
    except Exception:
        return None
    if hiz < 8:
        return None
    yakin = min(_SES_BASAMAKLARI, key=lambda b: abs(b - hiz))
    return yakin if abs(yakin - hiz) <= yakin * 0.05 else round(hiz)


def _kaliteli_yorum(yol):
    """Şarkının yorum etiketi: "256 kbps · <YouTube linki>". Finder'ın "Bilgi Ver"i bit hızını göstermez ama yorumu
    gösterir; kalite dosya adına yazılmadan orada görünsün diye. Ölçülemezse None (yorum olduğu gibi kalır)."""
    kbps = ses_kbps(yol)
    if not kbps:
        return None
    from mutagen.mp4 import MP4
    eski = ((MP4(yol).tags or {}).get("\xa9cmt") or [""])[0]
    eski = re.sub(r"^\d+ kbps(?: · )?", "", eski)
    return f"{kbps} kbps" + (f" · {eski}" if eski else "")


# ---------- müzik dosyalarına düzgün ad ve etiket ----------

_KLIP_EKLERI = re.compile(
    r"\s*[\(\[](?:official\s*(?:(?:music|hd|4k|animated)\s*)?(?:video|audio|visuali[sz]er|lyric\s*video)|lyric\s*video|lyrics?|"
    r"visuali[sz]er|audio|video\s*clip|videoclip|klip|resmi\s*klip|m/?v|hd|hq|4k(?:\s*remaster(?:ed)?)?)[^\)\]]*[\)\]]",
    re.IGNORECASE)


# Parantezsiz yazılmış klip ekleri: "Şarkı Official Video", "Şarkı | Resmi Klip", "Şarkı M/V"
_KLIP_KUYRUGU = re.compile(
    r"(?:\s*[|｜]\s*|\s+[-–—]\s+|\s+)(?:official\s+(?:music\s+|lyrics?\s+|video\s+)?(?:video|audio|visuali[sz]er|klip|clip|m/?v)|"
    r"(?:music|lyrics?)\s+video|(?:special|live)\s+clip|(?:resm[iî]|orijinal)\s+(?:video\s*)?(?:klip|video)|video\s*klip|m/?v)\s*$",
    re.IGNORECASE)
_KLIP_SOZU = re.compile(r"\b(?:m/?v|video|clip|klip|audio|visuali[sz]er|teaser|performance|practice|lyrics?)\b", re.IGNORECASE)
_TIRNAK_SONRASI = re.compile(r"[\s(\[|,]*(?:official|special|live|music|from|feat|ft|with|dance|resm[iî]|orijinal|" +
                             _KLIP_SOZU.pattern[len(r"\b(?:"):], re.IGNORECASE)
_TIRNAKLI = re.compile(r"(?:^|(?<=[\s)\]]))(?:'(.+)'|‘(.+)’|\"(.+)\"|“(.+)”|「(.+)」)(?=$|[\s(\[|,])")


def _tirnakli_sarki(metin):
    """(önündeki yazı, şarkı): "YUQI 'Stay' SPECIAL CLIP" → ("YUQI", "Stay"). K-pop kliplerinde şarkı adı tırnak içinde
    yazılır. Tırnak şarkı adının parçası da olabilir (Rock 'n' Roll), o yüzden ardından klip sözü gelmiyorsa None."""
    b = _TIRNAKLI.search(metin)
    if not b:
        return None
    on, sarki, son = metin[:b.start()].strip(), next(g for g in b.groups() if g), metin[b.end():]
    ikinci = re.search(r"['’\"”」][\s,].*?[\s,]['‘\"“「]", sarki)  # 'Şarkı' from 'Film' → ilki şarkı
    if ikinci:
        son, sarki = sarki[ikinci.start() + 1:] + son, sarki[:ikinci.start()]
    sarki = sarki.strip()
    if sarki.lower() in ("", "n") or on.count("(") > on.count(")"):
        return None
    if on or son.strip():  # başlık yalnız "Şarkı" değilse ardından klip sözü gelmeli; But A "G" Thang (Video) gibisi de elensin
        if not _KLIP_SOZU.search(son) or (on and not _TIRNAK_SONRASI.match(son)):
            return None
    return on, sarki


def muzik_bilgisi(info):
    """(sanatçı, şarkı, albüm). YouTube Music şarkı kayıtlarında artist/track/album gelir; resmî kliplerde gelmez,
    o zaman başlıktan çıkarılır ("Sanatçı - Şarkı (Official Video)", "Sanatçı 'Şarkı' M/V" → sanatçı, şarkı) ve klip
    ekleri atılır."""
    sanatci = info.get("artist") or ", ".join((info.get("artists") or [])[:3])
    sarki = info.get("track")
    if not (sanatci and sarki):
        ham = (info.get("title") or "").strip()
        baslik = _KLIP_EKLERI.sub("", ham).strip()
        baslik = _KLIP_KUYRUGU.sub("", baslik).strip() or baslik
        parca = re.split(r"\s+[-–—]\s+", baslik, maxsplit=1)
        ham_parca = re.split(r"\s+[-–—]\s+", ham, maxsplit=1)
        tirnakli = _tirnakli_sarki(ham_parca[-1])
        if tirnakli and (len(ham_parca) == 2 or tirnakli[0]):
            sanatci, sarki = sanatci or (ham_parca[0] if len(ham_parca) == 2 else tirnakli[0]), tirnakli[1]
        elif len(parca) == 2:
            sanatci, sarki = sanatci or parca[0], parca[1]
        else:
            kanal = re.sub(r"\s*-\s*Topic$|\s*(?:Official|VEVO|Music)$", "", info.get("uploader") or info.get("channel") or "",
                           flags=re.IGNORECASE).strip()
            sanatci, sarki = sanatci or kanal, baslik
    sarki = _KLIP_EKLERI.sub("", sarki or "").strip() or (info.get("title") or "şarkı")
    return (sanatci or "").strip(), sarki, (info.get("album") or "").strip()


_ad_kilidi = threading.Lock()  # aynı anda biten iki "Intro" aynı adı kapıp birbirinin üstüne yazmasın


def _ayni_adlilar(klasor, taban, uzanti, sarki):
    """Hasbik'in "Taban 1", "Taban 2"… diye numaraladığı dosyaların en büyük numarası; yoksa 0. Gerçek adı sayıyla
    biten şarkı ("Song 2") karışmasın diye dosyanın içindeki şarkı adına da bakılır: orada numara yazmaz."""
    from mutagen.mp4 import MP4
    duz = lambda m: unicodedata.normalize("NFC", m).casefold()
    kalip = re.compile(re.escape(duz(taban)) + r" ([1-9]\d*)" + re.escape(duz(uzanti)))
    adaylar = sorted(((int(m.group(1)), ad) for ad in os.listdir(klasor) if (m := kalip.fullmatch(duz(ad)))), reverse=True)
    for n, ad in adaylar:
        try:
            if duz(((MP4(os.path.join(klasor, ad)).tags or {}).get("\xa9nam") or [""])[0]) == duz(sarki):
                return n
        except Exception:
            continue
    return 0


def _numarali_hedef(yol, klasor, taban, uzanti, sarki, tasindi):
    """Yeni şarkının yolu. Adı tekse numarasız; aynı adda şarkı varsa ilki "Taban 1" yapılır, yenisi sıradaki numarayı alır."""
    hedef = os.path.join(klasor, taban + uzanti)
    numarali = lambda n: os.path.join(klasor, f"{taban} {n}{uzanti}")
    dolu = os.path.exists(hedef) and os.path.realpath(hedef) != os.path.realpath(yol)
    n = _ayni_adlilar(klasor, taban, uzanti, sarki)
    if not dolu and not n:
        return hedef
    def bos(n):
        while os.path.exists(numarali(n)):
            n += 1
        return n
    n = bos(n + 1)
    if dolu:
        try:
            os.rename(hedef, numarali(n))
            if tasindi:
                tasindi(hedef, numarali(n))
        except OSError as e:  # Windows'ta o an çalan şarkının adı değişmez: olduğu gibi kalsın
            print("[ad]", e, flush=True)
        n = bos(n + 1)
    return numarali(n)


def muzik_adi_ver(yol, info, on_ek="", sade=False, sira=None, tasindi=None):
    """İnen M4A'yı "Sanatçı - Şarkı.m4a" yapar ve etiketlerini (başlık, sanatçı, albüm) düzeltir; kapak korunur.
    sade: dosya adı yalnız "Şarkı.m4a" (sanatçı ve liste numarası adda yazmaz, etiketlerde durur).
    sira: (kaçıncı, toplam) çalma listesi sırası; parça numarası olarak dosyanın içine yazılır.
    Aynı adda dosya varsa ilki "Şarkı 1", yenisi "Şarkı 2" olur (tasindi(eski, yeni) ilkinin yeni yolunu bildirir).
    Yeni yolu döndürür; bir şey ters giderse eski yolu."""
    with _ad_kilidi:
        return _muzik_adi_ver(yol, info, on_ek, sade, sira, tasindi)


def _muzik_adi_ver(yol, info, on_ek, sade, sira, tasindi):
    sanatci, sarki, album = muzik_bilgisi(info)
    ad = f"{sanatci} - {sarki}" if sanatci and not sade else sarki
    on_ek = "" if sade else on_ek
    ad = re.sub(r'[/\\:*?"<>|]', "-", ad).strip(" .")[:150] or "şarkı"
    klasor, uzanti = os.path.dirname(yol), os.path.splitext(yol)[1]
    kirp = re.search(r" \[\d+\.\d\d(?:\.\d\d)?-\d+\.\d\d(?:\.\d\d)?\]$", os.path.splitext(yol)[0])  # kırpma aralığı kalsın
    taban = on_ek + ad + (kirp.group(0) if kirp else "")
    hedef = _numarali_hedef(yol, klasor, taban, uzanti, sarki, tasindi)
    gecici = hedef + ".etiket" + uzanti
    komut = [FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-i", yol, "-map", "0", "-c", "copy",
             "-metadata", f"title={sarki}", "-metadata", f"artist={sanatci}"]
    if album:
        komut += ["-metadata", f"album={album}"]
    if sira:
        komut += ["-metadata", f"track={sira[0]}/{sira[1]}"]
    yorum = _kaliteli_yorum(yol)
    if yorum:
        komut += ["-metadata", f"comment={yorum}"]
    r = subprocess.run(komut + [gecici])
    if r.returncode != 0 or not os.path.exists(gecici):
        if os.path.exists(gecici):
            os.remove(gecici)
        return yol
    os.replace(gecici, hedef)
    if os.path.realpath(hedef) != os.path.realpath(yol):
        os.remove(yol)
    return hedef


def main():
    url = sys.argv[1] if len(sys.argv) > 1 else link_sor()
    if not url:
        return
    print("Video bilgileri alınıyor...")
    try:
        with YDL({"quiet": True, "noplaylist": True, "skip_download": True,
                               "ffmpeg_location": FFMPEG_YERI}) as ydl:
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

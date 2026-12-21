"""Güncellemeler.

1) yt-dlp: Paketlenmiş uygulamada açılışta arka planda en yeni yt-dlp indirilir
   (~/Library/Application Support/Hasbik/yt-dlp-<sürüm>.zip) ve bir sonraki
   açılışta kullanılır. Böylece siteler değişince yeni uygulama sürümü gerekmez.
2) Uygulama: GitHub'daki son sürüm (surum.REPO) kontrol edilir; daha yeniyse
   arayüzde "Güncelle" çıkar, tıklanınca uygulama kendini yeniler ve yeniden açılır.
"""
import json
import os
import shutil
import ssl
import subprocess
import sys
import tempfile
import urllib.request

import certifi

import sistem
from surum import REPO, SURUM

AD = "Hasbik"  # uygulamanın adı (2026-11-30'a kadar "Video İndirici"ydi)
DESTEK = sistem.destek_klasoru(AD)
ESKI_DESTEK = sistem.destek_klasoru("Video İndirici")
INDIRME = os.path.join(sistem.indirilenler(), AD)
ESKI_INDIRME = os.path.join(sistem.indirilenler(), "Video İndirici")
YTDLP_ZIP = os.path.join(DESTEK, "yt-dlp.zip")
# GitHub sürümündeki dosya adları. Mac'inki DEĞİŞMEZ: eski Mac sürümleri güncellemeyi bu adla arıyor.
ZIP_ADI = "Hasbik-Windows.zip" if sistem.WINDOWS else "VideoIndirici.zip"
_SSL = ssl.create_default_context(cafile=certifi.where())


def _log(*a):
    print("[guncelleme]", *a, flush=True)


def paket_mi():
    """Paketlenmiş uygulamadan mı çalışıyoruz (geliştirme klasörü değil)?"""
    if sistem.WINDOWS:
        # Windows paketi: Hasbik\python\pythonw.exe + Hasbik\app\app.py (bkz. araclar/windows/paketle.ps1)
        return os.path.isfile(os.path.join(os.path.dirname(os.path.dirname(sys.executable)), "Hasbik.exe"))
    # Python paketin içindeki bir kısayolla (Contents/MacOS/hasbik-python) başlatılıyor; gerçek yere bak
    return "/Contents/Resources/" in os.path.realpath(sys.executable)


def app_yolu():
    yol = sys.executable
    i = yol.find(".app/Contents/")
    return yol[: i + 4] if i != -1 else None


def _surum_tuple(s):
    parcalar = []
    for p in s.lstrip("vV").split("."):
        sayi = "".join(ch for ch in p if ch.isdigit())
        parcalar.append(int(sayi) if sayi else 0)
    return tuple(parcalar)


def _getir(url, zaman=15):
    istek = urllib.request.Request(url, headers={"User-Agent": "Hasbik/" + SURUM,
                                                 "Accept": "application/vnd.github+json"})
    return urllib.request.urlopen(istek, timeout=zaman, context=_SSL)


def _indir(url, hedef, zaman=60):
    with _getir(url, zaman) as yanit, open(hedef, "wb") as f:
        shutil.copyfileobj(yanit, f)


# ---------- yt-dlp ----------

def eski_adi_tasi():
    """Uygulamanın eski adından ("Video İndirici") kalan klasörleri bir kez yeni ada taşır:
    ayarlar/geçmiş (Application Support) ve İndirilenler'deki klasör. Geçmiş ve ayarlardaki yollar da güncellenir.
    Diğer her şeyden (secimli_indir'in içe aktarılmasından) ÖNCE çağrılmalı. (Sadece Mac: Windows sürümü hep Hasbik'ti.)"""
    if not sistem.MAC:
        return
    try:
        if os.path.isdir(ESKI_DESTEK) and not os.path.exists(DESTEK):
            os.rename(ESKI_DESTEK, DESTEK)
        if os.path.isdir(ESKI_INDIRME) and not os.path.exists(INDIRME):
            os.rename(ESKI_INDIRME, INDIRME)
            import unicodedata
            eskiler = {ESKI_INDIRME, unicodedata.normalize("NFC", ESKI_INDIRME), unicodedata.normalize("NFD", ESKI_INDIRME)}
            for dosya in ("gecmis.json", "ayarlar.json"):
                yol = os.path.join(DESTEK, dosya)
                if not os.path.exists(yol):
                    continue
                with open(yol, encoding="utf-8") as f:
                    metin = f.read()
                yeni = metin
                for eski in eskiler:
                    yeni = yeni.replace(json.dumps(eski, ensure_ascii=False)[1:-1], json.dumps(INDIRME, ensure_ascii=False)[1:-1])
                if yeni != metin:
                    with open(yol, "w", encoding="utf-8") as f:
                        f.write(yeni)
    except OSError as e:
        _log("eski klasörler taşınamadı:", e)


def _ytdlp_zipleri():
    """İndirilmiş yt-dlp'ler, en yenisi önde: [(sürüm, yol)]. Eski adlı yt-dlp.zip'in sürümü bilinmez, en sona."""
    try:
        adlar = os.listdir(DESTEK)
    except OSError:
        return []
    zipler = [(_surum_tuple(a[len("yt-dlp-"):-len(".zip")]), os.path.join(DESTEK, a))
              for a in adlar if a.startswith("yt-dlp-") and a.endswith(".zip")]
    zipler.sort(reverse=True)
    if os.path.isfile(YTDLP_ZIP):
        zipler.append(((0,), YTDLP_ZIP))
    return zipler


def guncel_ytdlp_yukle():
    """yt_dlp import edilmeden ÖNCE çağrılmalı: indirilmiş en yeni yt-dlp'yi öne alır, eskilerini siler.
    Her sürüm kendi dosyasında durur: açık uygulamanın kullandığı zip'in üstüne ASLA yazılmaz (yazılırsa Python
    o zip'ten sonradan yüklediği modüllerde "bad local file header" hatası verir)."""
    if not paket_mi():
        return
    zipler = _ytdlp_zipleri()
    if not zipler:
        return
    try:  # uygulama güncellenince paketteki yt-dlp, eskiden indirilmiş zip'ten yeni olabilir: o zaman zip'i kullanma
        from importlib.metadata import version
        paketteki = _surum_tuple(version("yt-dlp"))
    except Exception:
        paketteki = None
    if paketteki and zipler[0][0] <= paketteki:
        kullanilacak = []
    else:
        kullanilacak = zipler[:1]
        sys.path.insert(0, zipler[0][1])
    for _, yol in zipler[len(kullanilacak):]:
        try:
            os.remove(yol)
        except OSError:
            pass


def ytdlp_guncelle():
    """Arka planda çalışır. Daha yeni yt-dlp varsa indirir, denetler, sonraki açılış için yerine koyar."""
    if not paket_mi():
        return
    try:
        import yt_dlp.version
        mevcut = yt_dlp.version.__version__
        with _getir("https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest") as y:
            son = json.load(y)["tag_name"]
        if _surum_tuple(son) <= _surum_tuple(mevcut):
            return
        os.makedirs(DESTEK, exist_ok=True)
        gecici = YTDLP_ZIP + ".yeni"
        _indir(f"https://github.com/yt-dlp/yt-dlp/releases/download/{son}/yt-dlp", gecici, 120)
        # Bozuk dosyayı devreye almamak için önce ayrı bir süreçte içe aktarmayı dene
        kod = ("import sys; sys.path.insert(0, sys.argv[1]); import yt_dlp, yt_dlp.version; "
               "print(yt_dlp.version.__version__)")
        r = subprocess.run([sys.executable, "-c", kod, gecici], capture_output=True, text=True, timeout=60)
        if r.returncode == 0 and r.stdout.strip() == son:
            os.replace(gecici, os.path.join(DESTEK, f"yt-dlp-{son}.zip"))
            _log("yt-dlp", mevcut, "->", son, "(sonraki açılışta)")
        else:
            os.remove(gecici)
            _log("yt-dlp denetimi başarısız:", r.stderr[-300:])
    except Exception as e:
        _log("yt-dlp güncellenemedi:", e)


# ---------- uygulama ----------

def yeni_surum():
    """Daha yeni sürüm varsa {"surum", "notlar", "url"} döndürür, yoksa None."""
    if not REPO:
        return None
    try:
        with _getir(f"https://api.github.com/repos/{REPO}/releases/latest") as y:
            veri = json.load(y)
        etiket = veri.get("tag_name", "")
        if _surum_tuple(etiket) <= _surum_tuple(SURUM):
            return None
        url = next((a["browser_download_url"] for a in veri.get("assets", []) if a["name"] == ZIP_ADI), None)
        if not url:
            return None
        return {"surum": etiket.lstrip("vV"), "notlar": (veri.get("body") or "")[:400], "url": url}
    except Exception as e:
        _log("sürüm kontrolü yapılamadı:", e)
        return None


def uygulamayi_guncelle(url):
    """Yeni sürümü indirip açar, eski uygulamayı kapanınca yenisiyle değiştiren betiği başlatır.
    Başarılıysa None, değilse kullanıcıya gösterilecek hata metni döndürür. Sonrasında pencere kapatılmalı."""
    eski = app_yolu()
    if not paket_mi() or not eski:
        return "Güncelleme sadece paketlenmiş uygulamada çalışır."
    if "/AppTranslocation/" in eski:
        return "Önce uygulamayı Finder'da Uygulamalar klasörüne sürükle, oradan aç ve tekrar dene."
    if not os.access(os.path.dirname(eski), os.W_OK):
        return "Uygulamanın bulunduğu klasöre yazılamıyor."
    try:
        klasor = tempfile.mkdtemp(prefix="hasbik-")
        zip_yol = os.path.join(klasor, ZIP_ADI)
        _indir(url, zip_yol, 600)
        subprocess.run(["ditto", "-x", "-k", zip_yol, klasor], check=True)
        yeni = next((os.path.join(klasor, a) for a in os.listdir(klasor) if a.endswith(".app")), None)
        if not yeni:
            return "İndirilen dosyada uygulama bulunamadı."
        subprocess.run(["xattr", "-dr", "com.apple.quarantine", yeni])
        hedef = os.path.join(os.path.dirname(eski), AD + ".app")
        if os.path.exists(hedef) and hedef != eski:
            hedef = eski  # aynı adda başka bir şey var: eski yere koy
        betik = os.path.join(klasor, "degistir.sh")
        with open(betik, "w") as f:
            f.write(f"""#!/bin/bash
while kill -0 {os.getpid()} 2>/dev/null; do sleep 0.3; done
YEDEK={_q(klasor + '/eski.app')}
if mv {_q(eski)} "$YEDEK" && mv {_q(yeni)} {_q(hedef)}; then
  rm -rf "$YEDEK"
  open {_q(hedef)}
else
  [ -d "$YEDEK" ] && [ ! -d {_q(eski)} ] && mv "$YEDEK" {_q(eski)}
  open {_q(eski)}
fi
""")
        subprocess.Popen(["/bin/bash", betik], start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return None
    except Exception as e:
        _log("uygulama güncellenemedi:", e)
        return "Güncelleme indirilemedi. İnternet bağlantını kontrol edip tekrar dene."


def _q(s):
    return "'" + s.replace("'", "'\\''") + "'"

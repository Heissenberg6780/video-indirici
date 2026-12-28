"""Hasbik: şirin arayüzlü video/müzik indirme uygulaması (pywebview). Eski adı "Video İndirici"."""
import contextlib
import itertools
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import sistem  # en başta: Windows'ta alt süreçlerin konsol penceresi açmasını engeller
from sistem import MAC, WINDOWS
import guncelleme

guncelleme.eski_adi_tasi()  # eski "Video İndirici" klasörlerini yeni ada taşı (en başta)
guncelleme.guncel_ytdlp_yukle()  # yt_dlp'den önce: indirilmiş yeni yt-dlp varsa onu kullan

import webview
import yt_dlp

import secimli_indir as s
from surum import SURUM

DIR = os.path.dirname(os.path.abspath(__file__))
GECMIS = os.path.join(guncelleme.DESTEK, "gecmis.json")
AYARLAR = os.path.join(guncelleme.DESTEK, "ayarlar.json")
VARSAYILAN_AYARLAR = {
    "klasor": s.OUT,        # indirmelerin gittiği klasör
    "kalite": "sor",        # akıllı mod: "sor" (her seferinde sor) | "en_iyi" | 2160 | 1080 | 720 | 480 | "ses"
    "ayni_anda": 3,         # aynı anda en fazla kaç video insin (gerisi sırada bekler)
    "bildirim": True,       # arka plandayken bitince Mac bildirimi
    "pano": True,           # açılışta panodaki linki kutuya koy
    "mod": "video",         # girişteki anahtar: "video" (kalite sorulur) | "muzik" (sormadan M4A)
    "sarki_adi": "sanatci",  # müzik dosyasının adı: "sanatci" (Sanatçı - Şarkı, listede başında sıra) | "sade" (Şarkı)
    "oto_muzik": False,     # YouTube Music'te şarkı linki kopyalanınca kendiliğinden indir, biteni ekrandan kaldır
    "tam_album": False,     # albüm linki: kapalı = yalnız ilk şarkı, açık = albümün hepsi (şarkı linki hep tek iner)
    "album_klasoru": True,  # albüm kendi klasörüne insin; kapalı = şarkılar doğrudan indirme klasörüne, başında sıra olmadan
    "tanitim": False,       # ilk açılış turu görüldü mü
    "oturum": "",           # YouTube hesabı hangi tarayıcıdan: "" (kapalı) | "chrome" | "safari" (Premium → 256 kbps ses)
}
GECMIS_SINIRI = 300
OTO_SOR_SINIRI = 50  # otomatik müzikte bundan uzun ÇALMA LİSTESİ önce sorulur; albüm ve kısa liste sormadan iner
OTO_KALDIR_SN = 5  # otomatik müzikte biten şarkı bu kadar saniye sonra ekrandan kalkar (Geçmiş'te durur)
AKTIF = ("sirada", "basliyor", "indiriliyor", "birlestir", "donusum")
# "duraklatildi": aktif sayılmaz (sıra yerini bırakır) ama yarım parçaları korunur


def ayarlari_oku():
    ayar = dict(VARSAYILAN_AYARLAR)
    try:
        with open(AYARLAR, encoding="utf-8") as f:
            kayitli = {k: v for k, v in json.load(f).items() if k in VARSAYILAN_AYARLAR}
        ayar.update(kayitli)
        if "tam_album" not in kayitli:  # ayar 1.3.1'den sonra geldi: otomatik müzikle albüm indirenin düzeni bozulmasın
            ayar["tam_album"] = bool(kayitli.get("oto_muzik"))
    except (OSError, ValueError):
        pass
    if not os.path.isdir(os.path.dirname(ayar["klasor"]) or "/"):
        ayar["klasor"] = VARSAYILAN_AYARLAR["klasor"]
    ayar["ayni_anda"] = max(1, min(5, int(ayar.get("ayni_anda") or 3)))
    if ayar.get("kalite") == "ses":  # akıllı moddaki "Sadece ses" artık Müzik modu
        ayar["kalite"], ayar["mod"] = "sor", "muzik"
    return ayar


TURKCE_KLASOR = {"Downloads": "İndirilenler", "Desktop": "Masaüstü", "Documents": "Belgeler",
                 "Movies": "Filmler", "Music": "Müzik", "Pictures": "Resimler"}


def klasor_adi(yol):
    """"/Users/x/Downloads/Hasbik" -> "İndirilenler › Hasbik" (Finder'daki gibi)."""
    ev = os.path.expanduser("~")
    if yol.startswith(ev + os.sep):
        parcalar = yol[len(ev) + 1:].split(os.sep)
        parcalar[0] = TURKCE_KLASOR.get(parcalar[0], parcalar[0])
        return " › ".join(parcalar)
    return yol


class Sira:
    """Aynı anda en fazla `sinir` indirme (sınır ayarlardan, çalışırken değişebilir)."""

    def __init__(self, sinir):
        self.sinir, self.calisan = sinir, 0
        self._kosul = threading.Condition()

    def gir(self, vazgec=lambda: False):
        with self._kosul:
            while self.calisan >= self.sinir and not vazgec():
                self._kosul.wait(0.5)
            if vazgec():
                return False
            self.calisan += 1
            return True

    def cik(self):
        with self._kosul:
            self.calisan -= 1
            self._kosul.notify_all()

    def sinir_degistir(self, sinir):
        with self._kosul:
            self.sinir = sinir
            self._kosul.notify_all()


def linkleri_bul(metin):
    """Yapıştırılan metindeki tüm linkler (yan yana yapışmış olsalar bile)."""
    metin = re.sub(r"(?=https?://)", " ", metin or "")
    # "www.youtube.com/…", "youtu.be/…" gibi başında https:// olmadan kopyalanan linkler
    metin = re.sub(r"(?<![\w/.:])((?:www\.|m\.|music\.)?(?:youtube\.com|youtu\.be|instagram\.com|tiktok\.com|"
                   r"x\.com|twitter\.com|facebook\.com|fb\.watch|vimeo\.com|dailymotion\.com|twitch\.tv)/)",
                   r"https://\1", metin)
    linkler = []
    for l in re.findall(r"https?://[^\s\"'<>]+", metin):
        if l not in linkler:
            linkler.append(l)
    return linkler


def oto_muzik_linki(metin):
    """Kopyalanan şey yalnızca YouTube Music linkiyse ("sarki", [video kimlikleri]) ya da ("liste", link); değilse None.
    İçinde başka yazı ya da başka site varsa (sohbet mesajı, normal YouTube videosu) dokunulmaz."""
    parcalar = (metin or "").split()
    if not parcalar or len(parcalar) > 50:
        return None
    sarkilar = []
    for p in parcalar:
        if not re.match(r"(?:https?://)?music\.youtube\.com/", p, re.I):
            return None
        u = urllib.parse.urlparse(p if "://" in p else "https://" + p)
        sorgu = urllib.parse.parse_qs(u.query)
        kimlik = (sorgu.get("v") or [""])[0]
        if u.path == "/watch" and re.fullmatch(r"[\w-]{11}", kimlik):
            sarkilar.append(kimlik)
        elif len(parcalar) == 1 and ((u.path == "/playlist" and sorgu.get("list"))
                                     or re.match(r"/browse/(?:VL|MPRE)", u.path)):
            return "liste", u.geturl()
        else:  # ana sayfa, arama, sanatçı sayfası…: inecek belli bir şey yok
            return None
    return "sarki", list(dict.fromkeys(sarkilar))


def album_linki_mi(link, baslik=""):
    """YouTube Music albümü mü (kişinin çalma listesi değil)? Albüm linki OLAK5uy_ listesi ya da /browse/MPRE… sayfası;
    yt-dlp albüm adının başına "Album - " ekler."""
    return bool(re.search(r"[?&]list=OLAK5uy_|/browse/MPRE", link or "")) or (baslik or "").startswith("Album - ")


def muzik_kalitesi(kalite, yol):
    """Kalite yazısına dosyadan ölçülen hızı ekler: "M4A · ✂ 0:10–0:40" → "M4A · 256 kbps · ✂ 0:10–0:40".
    Yalnız Hasbik'in içinde görünür, dosya adına yazılmaz."""
    if "kbps" in kalite:
        return kalite
    kbps = s.ses_kbps(yol)
    if not kbps:
        return kalite
    ilk, *gerisi = kalite.split(" · ")
    return " · ".join([ilk, f"{kbps} kbps", *gerisi])


def dosya_adi_temizle(ad):
    return re.sub(r'[/\\:*?"<>|]', "-", ad).strip(" .")[:80] or "Çalma listesi"


def gonderi_dosya_adi(is_, on_ek=True):
    """Instagram gönderisindeki fotoğraf/video: "1 - kanal - açıklama [kimlik]" (uzantısız; kimlik kesilmez)."""
    sec = is_.secim
    return (is_.on_ek if on_ek else "") + dosya_adi_temizle(sec.get("ad") or "Instagram")[:70].strip(" .…") + f" [{sec.get('id') or ''}]"


def kapak_sec(bilgi):
    if bilgi.get("thumbnail"):
        return bilgi["thumbnail"]
    kapaklar = bilgi.get("thumbnails") or []
    return kapaklar[-1].get("url", "") if kapaklar else ""


def hata_ozeti(e):
    """yt-dlp/ağ hatasını kullanıcının anlayacağı tek Türkçe cümleye çevirir; ham İngilizce metin sadece günlüğe."""
    ham = str(e).replace("ERROR: ", "")
    print("[hata]", ham[:500], flush=True)
    m = ham.lower()
    kaliplar = [
        (("errno 8", "nodename nor servname", "failed to resolve", "timed out", "network is unreachable",
          "connection refused", "connection reset", "no address associated", "temporary failure", "urlopen error"),
         "İnternete ulaşamadım. Bağlantını kontrol edip tekrar dene."),
        (("private video", "video is private"), "Bu video gizli; sadece sahibi izleyebiliyor."),
        (("video unavailable", "this video is unavailable", "has been removed", "no longer available",
          "account associated with this video has been terminated", "is not available"),
         "Bu video kaldırılmış ya da artık erişilemiyor."),
        (("sign in to confirm your age", "age-restricted", "inappropriate for some users"),
         "Bu video yaş sınırlı; giriş yapmadan indirilemiyor."),
        (("sign in", "login required", "members-only", "join this channel", "requires authentication",
          "you need to log in", "rate-limit reached or login required"),
         "Bu video giriş yapmayı istiyor; herkese açık değil."),
        (("not available in your country", "geo restrict", "geo-restricted"), "Bu video senin ülkende izlenemiyor."),
        (("there is no video in this post",),
         "Bu gönderide video yok. Fotoğraflar için gönderinin linkini tek başına yapıştır."),
        (("gönderiden kaldırılmış",), "Bu fotoğraf gönderiden kaldırılmış."),
        (("unsupported url",), "Bu sayfada indirilebilir bir video bulamadım."),
        (("premiere", "will begin in", "live event will begin"), "Bu yayın henüz başlamadı."),
        (("no space left",), "Diskte yer kalmadı. Biraz yer açıp tekrar dene."),
        (("http error 403", "403: forbidden"), "Site indirmeye izin vermedi. Birazdan tekrar dene."),
        (("http error 429", "too many requests"), "Site çok fazla istek aldı. Birkaç dakika sonra tekrar dene."),
        (("unable to rename file", "no such file or directory"), "Dosya kaydedilemedi. Tekrar dene."),
    ]
    for anahtarlar, metin in kaliplar:
        if any(a in m for a in anahtarlar):
            return metin
    return "Bir şeyler ters gitti. Tekrar dene; olmazsa linki kontrol et."


_PaylasimTemsilcisi = None


TURKCE_KLASOR.update({"OneDrive": "OneDrive", "Videos": "Videolar"})


def _telegram_eklentisini_kapat():
    """Takılı kalan Telegram paylaşım ekranını kapatır (en son açılan eklenti sürecini sonlandırır).
    Hiçbir şey gönderilmez; Telegram'ın kendisi açık kalır."""
    subprocess.run(["pkill", "-n", "-f", "TelegramShare.appex"])


def paylasim_temsilcisi(pencere, yol, ipucu=None):
    """Paylaş menüsünün ve seçilen hizmetin (Mail, Telegram…) temsilcisi.
    - Hizmete hangi pencereden açıldığını söyler; paylaşım ekranı pencereye bağlı açılır.
    - Telegram'ın paylaş eklentisinin (13.2) çarpısı ve Esc'i hiçbir uygulamada çalışmıyor
      (Finder'da da denendi). Kişi listesi doğrudan çıksın diye eklentiyi kullanıyoruz ama
      altına kendi "Vazgeç" düğmemizi koyuyoruz; basınca eklenti süreci kapatılır.
      Gönderilince ya da ekran başka yoldan kapanınca düğme kendiliğinden gider.
    ipucu(metin): arayüzde kısa bilgi göstermek için."""
    global _PaylasimTemsilcisi
    if _PaylasimTemsilcisi is None:
        import objc
        import AppKit
        from Foundation import NSObject, NSMakeRect
        from PyObjCTools import AppHelper

        class PaylasimTemsilcisi(NSObject, protocols=[objc.protocolNamed("NSSharingServicePickerDelegate"),
                                                      objc.protocolNamed("NSSharingServiceDelegate")]):
            def sharingServicePicker_delegateForSharingService_(self, secici, hizmet):
                return self

            def sharingService_sourceWindowForShareItems_sharingContentScope_(self, hizmet, ogeler, kapsam):
                return self.pencere

            def sharingServicePicker_didChooseSharingService_(self, secici, hizmet):
                if hizmet is not None and "telegram" in str(hizmet.title()).lower() and not self.telegram:
                    self.telegram = True
                    AppHelper.callLater(0.8, self.vazgecGoster)  # ekran açılınca altına yerleş

            def sharingService_willShareItems_(self, hizmet, ogeler):
                if "telegram" in str(hizmet.title()).lower() and not self.telegram:
                    self.telegram = True
                    AppHelper.callLater(0.8, self.vazgecGoster)

            def sharingService_didFailToShareItems_error_(self, hizmet, ogeler, hata):
                print("[paylas]", "vazgeçildi" if self.vazgecildi else f"olmadı: {hata}", flush=True)
                self.vazgecKaldir()

            def sharingService_didShareItems_(self, hizmet, ogeler):
                print("[paylas] paylaşıldı:", hizmet.title(), flush=True)
                self.vazgecKaldir()
                if self.ipucu and getattr(self, "telegram", False):
                    self.ipucu("Telegram'a gönderildi ✓")

            # ---------- "Vazgeç" düğmesi ----------

            def _sayfalar(self):
                return [w for w in (self.pencere.childWindows() or []) if w is not getattr(self, "panel", None)]

            def vazgecGoster(self):
                sayfalar = self._sayfalar()
                if getattr(self, "panel", None):
                    return
                if not sayfalar:  # Telegram ekranı henüz açılmadı: 5 sn'ye kadar tekrar dene
                    self.deneme = getattr(self, "deneme", 0) + 1
                    if self.deneme < 10:
                        AppHelper.callLater(0.5, self.vazgecGoster)
                    return
                # Telegram ekranı pencerenin ortasında, pencere boyutunda saydam bir katmanın içinde
                # çiziliyor; gerçek sınırları okunamıyor. Düğmeyi pencerenin altına, ortaya koyuyoruz:
                # ekranın altındaki boşluğa denk geliyor.
                pf = self.pencere.frame()
                g, y = 150, 40
                x = pf.origin.x + (pf.size.width - g) / 2
                alt = pf.origin.y + 24
                panel = AppKit.NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
                    NSMakeRect(x, alt, g, y),
                    AppKit.NSWindowStyleMaskBorderless | AppKit.NSWindowStyleMaskNonactivatingPanel,
                    AppKit.NSBackingStoreBuffered, False)
                panel.setLevel_(AppKit.NSPopUpMenuWindowLevel)
                panel.setOpaque_(False)
                panel.setBackgroundColor_(AppKit.NSColor.clearColor())
                panel.setHasShadow_(True)
                dugme = AppKit.NSButton.alloc().initWithFrame_(NSMakeRect(0, 0, g, y))
                dugme.setTitle_("✕  Vazgeç")
                dugme.setBezelStyle_(AppKit.NSBezelStyleRounded)
                dugme.setControlSize_(AppKit.NSControlSizeLarge)
                dugme.setFont_(AppKit.NSFont.systemFontOfSize_weight_(14, AppKit.NSFontWeightSemibold))
                dugme.setTarget_(self)
                dugme.setAction_("vazgecTiklandi:")
                panel.setContentView_(dugme)
                panel.orderFrontRegardless()
                self.panel = panel
                self.izle()

            def izle(self):
                """Telegram ekranı kendiliğinden kapanırsa (gönderildi vb.) düğmeyi de kaldır."""
                if not getattr(self, "panel", None):
                    return
                if not self._sayfalar():
                    self.vazgecKaldir()
                else:
                    AppHelper.callLater(0.5, self.izle)

            def vazgecTiklandi_(self, gonderen):
                self.vazgecildi = True
                _telegram_eklentisini_kapat()
                self.vazgecKaldir()

            def vazgecKaldir(self):
                panel = getattr(self, "panel", None)
                if panel:
                    panel.orderOut_(None)
                    self.panel = None

        _PaylasimTemsilcisi = PaylasimTemsilcisi
    t = _PaylasimTemsilcisi.alloc().init()
    t.pencere, t.yol, t.ipucu = pencere, yol, ipucu
    t.panel, t.telegram, t.vazgecildi = None, False, False
    return t


def _havuz():
    """Mac: arka plan thread'inde sürekli çağrılan sistem nesneleri bellekte birikmesin."""
    if MAC:
        import objc
        return objc.autorelease_pool()
    return contextlib.nullcontext()


class Is:
    """Sıradaki / inen tek bir video."""

    def __init__(self, no, url, secim, kalite, baslik="", kapak="", klasor=None, on_ek="", aralik=None,
                 sira=None, oto=False, album=""):
        self.no, self.url, self.secim, self.kalite = no, url, secim, kalite
        self.baslik, self.kapak, self.kanal = baslik, kapak, ""
        self.klasor, self.on_ek = klasor, on_ek
        self.aralik = tuple(aralik) if aralik else None  # (başlangıç_sn, bitiş_sn): kırpma
        self.sira = sira  # çalma listesinde (kaçıncı, toplam)
        self.album = album  # klasörsüz inen albümün adı: YouTube vermezse etikete bu yazılır
        self.oto = oto  # otomatik müzik: bitince ekrandan kendiliğinden kalkar
        self.durdur = False  # duraklat istendi
        self.durum = "sirada"
        self.yuzde = 0.0
        self.hiz = 0.0
        self.kalan = None
        self.hata = ""
        self.dosya = None
        self.boyut = 0
        self.iptal = False
        self.donusum_olacak = False
        self.video_id = None
        self._son_bildirim = 0.0

    def ozet(self):
        return {
            "no": self.no, "baslik": self.baslik or self.url, "kapak": self.kapak, "kalite": self.kalite,
            "durum": self.durum, "yuzde": round(self.yuzde, 1), "hiz": round(self.hiz),
            "kalan": round(self.kalan, 1) if self.kalan is not None else None,
            "hata": self.hata, "boyut": self.boyut, "donusumOlacak": self.donusum_olacak,
            "kirpik": bool(self.aralik), "oto": self.oto,
            "t": time.monotonic(),  # arayüz eski bir haberi yenisinin üstüne yazmasın
        }


class Api:
    def __init__(self):
        self.pencere = None
        self._isler = {}
        self._sayac = itertools.count(1)
        self.ayar = ayarlari_oku()
        s.OUT = self.ayar["klasor"]
        self._sira = Sira(self.ayar["ayni_anda"])
        self._js_kilit = threading.Lock()
        self._gecmis_kilit = threading.Lock()
        self._muzik_kilit = threading.Lock()  # şarkıya ad verilirken aynı adlı eskisi de taşınabilir: kayıtlar karışmasın
        self._tasinan = {}  # eski yol → yeni yol (açık duran Geçmiş ekranı eski yolu bilir)
        self._kapat_onay = False
        self._etkinlik = None  # otomatik müzik açıkken Mac'in Hasbik'i uyutmaması için
        self._oturum_durum = "kapali"
        if self.ayar.get("oturum"):
            self._oturum_durum = "yukleniyor"
            threading.Thread(target=self._oturumu_yukle, daemon=True).start()

    def _oturumu_yukle(self):
        """Seçili tarayıcıdan YouTube oturumunu okur (bellekte). Durum: tamam | giris_yok | izin | sifre | yok | kapali."""
        self._oturum_durum = s.oturumu_yukle(self.ayar.get("oturum") or None)
        print("[oturum]", self.ayar.get("oturum") or "-", "→", self._oturum_durum, flush=True)
        return self._oturum_durum

    def oturum_sec(self, tarayici):
        """Ayarlar › YouTube hesabı: "" | "chrome" | "safari". Hemen okur, durumu döner."""
        self.ayar_kaydet({"oturum": tarayici})
        return self._oturumu_yukle()

    def izin_iste(self, tarayici):
        """Tarayıcının klasörünü Mac'in kendi klasör penceresinde, doğru yer açık halde gösterir; kullanıcı "İzin ver"e
        basınca Mac yalnız o klasörü Hasbik'e açar (Tam Disk Erişimi gerekmez). Sonra oturumu yeniden okur.
        Döner: oturum durumu | "vazgecti" | "yanlis_klasor" | "izin_olmadi"."""
        klasor = os.path.expanduser(s.TARAYICI_KLASORU.get(tarayici, ""))
        if not MAC or not klasor:
            return "izin_olmadi"
        secilen, bitti = [], threading.Event()

        def goster():
            try:
                import AppKit
                from Foundation import NSURL
                panel = AppKit.NSOpenPanel.openPanel()
                panel.setCanChooseDirectories_(True)
                panel.setCanChooseFiles_(False)
                panel.setAllowsMultipleSelection_(False)
                panel.setDirectoryURL_(NSURL.fileURLWithPath_(klasor))
                panel.setMessage_('Doğru klasör açık, bir şey seçmeden "İzin ver"e bas. '
                                  "Hasbik yalnız bu klasöre bakar, YouTube hesabını bulmak için.")
                panel.setPrompt_("İzin ver")
                self._izin_paneli = panel  # pencere açıkken silinmesin

                def kapandi(cevap):
                    if cevap == AppKit.NSModalResponseOK and panel.URL():
                        secilen.append(str(panel.URL().path()))
                    self._izin_paneli = None
                    bitti.set()
                panel.beginSheetModalForWindow_completionHandler_(self.pencere.native, kapandi)
            except Exception as e:
                print("[izin] pencere açılamadı:", type(e).__name__, e, flush=True)
                bitti.set()
        from PyObjCTools import AppHelper
        AppHelper.callAfter(goster)
        bitti.wait()
        if not secilen:
            return "vazgecti"
        if os.path.realpath(secilen[0]) != os.path.realpath(klasor):
            return "yanlis_klasor"
        durum = self._oturumu_yukle()
        print("[izin]", tarayici, "klasör seçildi →", durum, flush=True)
        return "izin_olmadi" if durum == "izin" else durum

    def disk_izni_ac(self):
        """Klasör penceresi yetmezse: Sistem Ayarları › Gizlilik ve Güvenlik › Dosyalar ve Klasörler."""
        if MAC:
            sistem.ac("x-apple.systempreferences:com.apple.preference.security?Privacy_FilesAndFolders")

    def _js(self, kod):
        if self.pencere and not self._kapat_onay:  # kapanırken pencere yok; evaluate_js sonsuza dek bekler
            with self._js_kilit:
                self.pencere.evaluate_js(kod)

    def yapistir(self):
        return sistem.pano_oku().strip()

    def pano_linki(self):
        """Panoda video linki varsa ilkini döndürür (uygulama açılınca / pencereye dönünce önermek için)."""
        linkler = linkleri_bul(self.yapistir()[:5000])
        return linkler[0] if linkler else ""

    # ---------- kapanış ve bildirim ----------

    def _aktif_isler(self):
        return [i for i in list(self._isler.values()) if i.durum in AKTIF]

    def _duraklatilanlari_temizle(self):
        for is_ in list(self._isler.values()):
            if is_.durum == "duraklatildi":
                s.yarim_dosyalari_sil(is_.klasor or s.OUT, is_.video_id, kapak=is_.secim == s.SES_SECENEGI)

    def kapaniyor(self):
        """Pencere kapatılırken (kırmızı düğme ya da Cmd+Q). Video iniyorsa kapanmayı durdurup sorar."""
        duran = sum(1 for i in list(self._isler.values()) if i.durum == "duraklatildi")
        if self._kapat_onay or not (self._aktif_isler() or duran):
            return True
        adet = len(self._aktif_isler()) + duran
        # Bu olay ana thread'de; evaluate_js ana thread'i beklediği için ayrı thread'den çağır
        threading.Thread(target=self._js, args=(f"kapatmaUyarisi({adet})",), daemon=True).start()
        return False

    def kapat(self):
        """Kullanıcı "Yine de kapat" dedi: inenleri iptal et, yarım dosyaları sil, kapat."""
        self._kapat_onay = True
        isler = self._aktif_isler()
        for is_ in isler:
            is_.iptal = True
        bitis = time.monotonic() + 4  # ffmpeg'in de durması için kısa bekleme
        while time.monotonic() < bitis and any(i.durum in AKTIF and i.durum != "sirada" for i in isler):
            time.sleep(0.2)
        for is_ in isler:
            s.yarim_dosyalari_sil(is_.klasor or s.OUT, is_.video_id, kapak=is_.secim == s.SES_SECENEGI)
        self._duraklatilanlari_temizle()
        self.pencere.destroy()
        # Takılı kalmış indirme thread'leri programı açık tutmasın
        threading.Timer(1.0, os._exit, (0,)).start()

    def bildirim_hazirla(self):
        """Hasbik'in kendi bildirim merkezini kurar (ana thread'de, açılışta). Süreç paket kimliğiyle çalışıyorsa
        (Contents/MacOS/hasbik-python) bildirim "Hasbik" adıyla ve Pıtır simgesiyle çıkar; tıklayınca indirilen
        dosya Finder'da gösterilir. Kimlik yoksa (geliştirme/test) None döner ve eski yönteme düşülür."""
        if hasattr(self, "_bildirim_merkezi"):
            return self._bildirim_merkezi
        self._bildirim_merkezi = None
        if not MAC:
            return None
        try:
            from Foundation import NSBundle, NSObject
            if not NSBundle.mainBundle().bundleIdentifier():
                return None
            import objc
            import UserNotifications as UN

            class BildirimTemsilcisi(NSObject, protocols=[objc.protocolNamed("UNUserNotificationCenterDelegate")]):
                def userNotificationCenter_willPresentNotification_withCompletionHandler_(self, merkez, bildirim, tamam):
                    tamam(UN.UNNotificationPresentationOptionBanner | UN.UNNotificationPresentationOptionSound)

                def userNotificationCenter_didReceiveNotificationResponse_withCompletionHandler_(self, merkez, cevap, tamam):
                    bilgi = cevap.notification().request().content().userInfo() or {}
                    yol = str(bilgi.get("yol") or "")
                    if yol and os.path.isfile(yol):
                        sistem.goster(yol)  # dosyayı Finder'da seçili göster
                    elif yol and os.path.isdir(yol):
                        sistem.ac(yol)      # birden çok dosya: klasörü aç
                    tamam()

            merkez = UN.UNUserNotificationCenter.currentNotificationCenter()
            self._bildirim_temsilcisi = BildirimTemsilcisi.alloc().init()
            merkez.setDelegate_(self._bildirim_temsilcisi)
            merkez.requestAuthorizationWithOptions_completionHandler_(
                UN.UNAuthorizationOptionAlert | UN.UNAuthorizationOptionSound,
                self._bildirim_izni_geldi)
            self._bildirim_merkezi = merkez
        except Exception as e:
            print("[bildirim] kendi bildirimi kurulamadı:", e, flush=True)
        return self._bildirim_merkezi

    def dikkat_cek(self, adet):
        """Sen başka bir programdayken indirme bitince: Dock simgesi zıplar ve üstünde biten sayısı (rozet) belirir.
        Rozet, Hasbik'e dönünce rozeti_temizle() ile kalkar. Windows'ta görev çubuğu düğmesi yanıp söner."""
        if WINDOWS:
            hwnd = sistem.win_hwnd(self.pencere)
            if hwnd:
                sistem.win_dikkat_cek(hwnd)
            return
        if not MAC:
            return

        def yap():
            import AppKit
            uygulama = AppKit.NSApplication.sharedApplication()
            uygulama.dockTile().setBadgeLabel_(str(adet) if adet else None)
            uygulama.requestUserAttention_(AppKit.NSInformationalRequest)
        from PyObjCTools import AppHelper
        AppHelper.callAfter(yap)

    def rozeti_temizle(self):
        if not MAC:
            return  # Windows'ta yanıp sönme pencereye dönünce kendiliğinden durur

        def yap():
            import AppKit
            AppKit.NSApplication.sharedApplication().dockTile().setBadgeLabel_(None)
        from PyObjCTools import AppHelper
        AppHelper.callAfter(yap)

    def _bildirim_izni_geldi(self, izin, hata):
        # Mac, kendi adıyla bildirimi yalnızca Apple geliştirici imzalı uygulamalara veriyor (ad-hoc imza yetmiyor,
        # 2026-11-30'da denendi). İzin yoksa bildirimler eski yolla (osascript) gönderilir, kaybolmaz.
        self._bildirim_izni = bool(izin)
        print("[bildirim] kendi adıyla bildirim izni:", self._bildirim_izni, hata or "", flush=True)

    def bildirim(self, baslik, mesaj):
        """İndirmeler bitince (uygulama arka plandayken) macOS bildirimi. Tıklayınca inen dosya/klasör açılır."""
        bitenler = [y for y in getattr(self, "_son_bitenler", []) if y and os.path.exists(y)]
        self._son_bitenler = []
        if len(bitenler) == 1:
            yol = bitenler[0]
        elif bitenler:
            klasorler = {os.path.dirname(y) for y in bitenler}
            yol = klasorler.pop() if len(klasorler) == 1 else s.OUT
        else:
            yol = ""
        if WINDOWS:
            try:
                sistem.win_bildirim(baslik, mesaj)
            except Exception as e:
                print("[bildirim]", e, flush=True)
            return
        if not MAC:
            return
        merkez = getattr(self, "_bildirim_merkezi", None)
        if merkez is not None and getattr(self, "_bildirim_izni", False):
            try:
                import uuid
                import UserNotifications as UN
                icerik = UN.UNMutableNotificationContent.alloc().init()
                icerik.setTitle_(baslik)
                icerik.setBody_(mesaj)
                icerik.setSound_(UN.UNNotificationSound.defaultSound())
                icerik.setUserInfo_({"yol": yol})
                istek = UN.UNNotificationRequest.requestWithIdentifier_content_trigger_(str(uuid.uuid4()), icerik, None)
                merkez.addNotificationRequest_withCompletionHandler_(istek, None)
                return
            except Exception as e:
                print("[bildirim] gönderilemedi, eski yönteme geçiliyor:", e, flush=True)

        def q(x):
            return '"' + str(x).replace("\\", "\\\\").replace('"', '\\"') + '"'
        subprocess.run(["osascript", "-e",
                        f'display notification {q(mesaj)} with title {q(baslik)} sound name "Glass"'])

    # ---------- link bilgisi ----------

    def bilgi_al(self, metin, tam_liste=False):
        """tam_liste: "Tümünü indir" düğmesi gibi açık isteklerde "tam_album" ayarı kapalı olsa da albümün hepsi gelir."""
        linkler = linkleri_bul(metin)
        if not linkler:
            return {"hata": "Bu bir video linkine benzemiyor.",
                    "detay": "Tarayıcının adres çubuğundan linki kopyalayıp tekrar dene."}
        if len(linkler) > 1:
            if not self.ayar["tam_album"]:
                with ThreadPoolExecutor(4) as havuz:
                    linkler = list(dict.fromkeys(havuz.map(self._albumun_ilk_sarkisi, linkler)))
            return {"tur": "coklu", "adet": len(linkler), "secenekler": self._genel_secenekler(),
                    "videolar": [{"url": l, "baslik": "", "kapak": ""} for l in linkler]}
        url = linkler[0]
        if s.SPOTIFY_PODCAST.match(url):
            return self._spotify_podcast(url)
        if re.match(r"https?://(?:open|play)\.spotify\.com/", url, re.I):
            return {"hata": "Spotify'dan indiremiyorum.",
                    "detay": "Spotify şarkıları kilitli geliyor, sadece Spotify'ın içinde dinlenebiliyor. "
                             "Şarkı YouTube'da varsa onun linkini yapıştır. Podcast bölümlerini ise indirebilirim."}
        if s.INSTAGRAM_GONDERI.match(url):
            gonderi = self._gonderi(url)
            if gonderi:
                return gonderi
        try:
            with s.YDL({"quiet": True, "noplaylist": True, "skip_download": True,
                                   "extract_flat": "in_playlist", "ffmpeg_location": s.FFMPEG_YERI}) as ydl:
                info = ydl.extract_info(url, download=False)
        except Exception as e:
            ozet = hata_ozeti(e)
            if ozet.startswith("İnternete ulaşamadım"):
                return {"hata": "İnternete ulaşamadım.", "detay": "Bağlantını kontrol edip tekrar dene.", "tekrar": True}
            return {"hata": "Bu linkten video alamadım.", "detay": ozet, "tekrar": True}

        if info.get("_type") == "playlist":
            videolar = []
            for e in info.get("entries") or []:
                if not e:
                    continue
                link = e.get("webpage_url") or e.get("url")
                if link and link.startswith("http"):
                    videolar.append({"url": link, "baslik": e.get("title") or "", "kapak": kapak_sec(e)})
            if not videolar:
                return {"hata": "Bu sayfada video bulamadım.",
                        "detay": "Bir videonun ya da çalma listesinin linkini yapıştır."}
            if not tam_liste and not self.ayar["tam_album"] and album_linki_mi(url, info.get("title")):
                ilk = self.bilgi_al(videolar[0]["url"])
                if ilk.get("tur") == "video" and len(videolar) > 1:
                    ilk["albumden"] = len(videolar)
                return ilk
            return {
                "tur": "liste", "baslik": info.get("title") or "Çalma listesi",
                "kanal": info.get("uploader") or info.get("channel") or "",
                "kapak": kapak_sec(info) or videolar[0]["kapak"], "adet": len(videolar),
                "videolar": videolar, "secenekler": self._genel_secenekler(),
            }

        secenekler = []
        for sec in s.cozunurluk_secenekleri(info):
            if sec["etiket"] == s.SES_SECENEGI:
                secenekler.append({"deger": s.SES_SECENEGI, "buyuk": "♪", "kucuk": "Sadece ses", "kalite": "M4A"})
                continue
            if not sec["sinif"]:
                secenekler.append({"deger": {"h": None}, "buyuk": "En iyi", "kucuk": "", "kalite": "En iyi"})
                continue
            ad = f"{sec['sinif']}p" + ("60" if sec["fps"] == 60 else "")
            ek = s.EKLER.get(sec["sinif"], "").strip(" ()")
            kucuk = f"{sec['sinif']}p" + (" · 60 fps" if sec["fps"] == 60 else "")
            secenekler.append({"deger": {"h": sec["h"], "fps": sec["fps"]},
                               "buyuk": ek or f"{sec['sinif']}p", "kucuk": kucuk if ek else ("60 fps" if sec["fps"] == 60 else ""),
                               "kalite": ad})
        m = re.search(r"[?&]list=([\w-]+)", url)
        liste_url = (f"https://www.youtube.com/playlist?list={m.group(1)}"
                     if m and "youtu" in url and not m.group(1).startswith("RD") else "")
        for sec in secenekler:
            sec["boyut"] = s.tahmini_boyut(info, sec["deger"])
        return {
            "tur": "video",
            "baslik": info.get("title") or "Video",
            "kanal": info.get("uploader") or info.get("channel") or "",
            "kapak": info.get("thumbnail") or "",
            "sure": info.get("duration_string") or "",
            "sureSn": info.get("duration") or 0,
            "secenekler": secenekler,
            "videolar": [{"url": info.get("webpage_url") or url, "baslik": info.get("title") or "",
                          "kapak": info.get("thumbnail") or ""}],
            "listeUrl": liste_url,
        }

    @staticmethod
    def _albumun_ilk_sarkisi(link):
        """Birden çok link yapıştırılınca: albüm linkinin yerine ilk şarkısı; başka link (ya da okunamayan albüm) aynen."""
        if not album_linki_mi(link) or re.search(r"[?&]v=[\w-]{11}", link):  # albümün içinden kopyalanan şarkı: o şarkı
            return link
        try:
            with s.YDL({"quiet": True, "skip_download": True, "extract_flat": "in_playlist",
                        "playlist_items": "1", "ffmpeg_location": s.FFMPEG_YERI}) as ydl:
                info = ydl.extract_info(link, download=False)
            return next(e["url"] for e in info.get("entries") or [] if e and e.get("url"))
        except Exception as e:
            print("[album]", type(e).__name__, e, flush=True)
            return link

    @staticmethod
    def _gonderi(url):
        """Fotoğraflı ya da kaydırmalı Instagram gönderisi: kalite sorulmadan hepsi iner (Instagram tek kalite verir).
        Tek videolu gönderi (Reels gibi) None döner ve her zamanki video yolundan gider."""
        try:
            g = s.gonderi_bilgisi(url)
        except Exception as e:
            print("[instagram] gönderi okunamadı:", e, flush=True)
            return None
        ogeler = g["ogeler"]
        if not ogeler or (len(ogeler) == 1 and ogeler[0]["tur"] == "video"):
            return None
        tek = len(ogeler) == 1
        ad = f"{g['kanal']} - {g['baslik']}" if g["kanal"] else g["baslik"]
        videolar = []
        for o in ogeler:
            foto = o["tur"] == "foto"
            videolar.append({
                "url": url, "baslik": g["baslik"] if tek else f"{o['sira']}/{len(ogeler)} · {g['baslik']}",
                "kapak": o["kapak"],
                "deger": ({"foto": o["adres"], "sira": o["sira"], "ad": ad, "id": o["id"]} if foto
                          else {"h": None, "genel": True, "parca": o["sira"], "ad": ad, "id": o["id"]}),
                "kalite": "Fotoğraf" if foto else "En iyi"})
        fotolar = sum(o["tur"] == "foto" for o in ogeler)
        return {"tur": "gonderi", "baslik": g["baslik"], "kanal": g["kanal"], "klasor": "" if tek else ad,
                "fotolar": fotolar, "videoSayisi": len(ogeler) - fotolar, "videolar": videolar}

    @staticmethod
    def _spotify_podcast(url):
        """Spotify podcast bölümü: sahibinin herkese açık RSS'indeki mp3 iner (Spotify'ın kilitli dosyası değil)."""
        try:
            p = s.spotify_podcast(url)
        except s.PodcastBulunamadi as e:
            return {"hata": "Bu podcast'i indiremiyorum.", "detay": str(e)}
        except Exception as e:
            ozet = hata_ozeti(e)
            return {"hata": "Podcast'e ulaşamadım.", "detay": ozet, "tekrar": True}
        ad = f"{p['program']} - {p['bolum']}" if p["program"] else p["bolum"]
        return {"tur": "gonderi", "baslik": p["bolum"], "kanal": p["program"], "klasor": "",
                "ipucu": ("🎙️ Podcast'in en yeni bölümü iniyor: " if p["enYeni"] else "🎙️ Podcast bölümü iniyor: ")
                         + p["bolum"] + (". Başka bölüm için Spotify'da bölüme sağ tıklayıp bağlantısını kopyala."
                                         if p["enYeni"] else ""),
                "videolar": [{"url": url, "baslik": p["bolum"], "kapak": p["kapak"],
                              "deger": {"dosya": p["adres"], "ad": ad, "kapak": p["kapakBuyuk"],
                                        "etiket": {"title": p["bolum"], "artist": p["program"], "album": p["program"],
                                                   "album_artist": p["program"], "date": p["tarih"], "genre": "Podcast"}},
                              "kalite": "Podcast"}]}

    @staticmethod
    def _genel_secenekler():
        sec = []
        for h in s.GENEL_KALITELER:
            ek = s.EKLER.get(h, "").strip(" ()")
            sec.append({"deger": {"h": h, "genel": True}, "buyuk": ek or f"{h}p",
                        "kucuk": f"{h}p" if ek else "", "kalite": f"{h}p"})
        sec.append({"deger": s.SES_SECENEGI, "buyuk": "♪", "kucuk": "Sadece ses", "kalite": "M4A"})
        return sec

    # ---------- indirme sırası ----------

    def ekle(self, istek):
        """istek: {videolar: [{url, baslik, kapak}], deger, kalite, liste: <çalma listesi adı ya da "">,
        aralik: [başlangıç_sn, bitiş_sn] (isteğe bağlı kırpma), oto: otomatik müzikten mi geldi}"""
        videolar = istek.get("videolar") or []
        if not self._aktif_isler():  # yeni bir indirme turu: önceki turun bitenleri bildirime karışmasın
            self._son_bitenler = []
        if istek.get("deger") == "ses":  # geçmişten "tekrar indir": müzik
            istek["deger"] = s.SES_SECENEGI
        # Aynı link + aynı kalite + aynı kırpma zaten iniyorsa ikinci kez ekleme (aynı dosyaya yazıp çakışıyordu)
        aktifler = {(i.url, json.dumps(i.secim, sort_keys=True), i.aralik) for i in list(self._isler.values())
                    if i.durum in AKTIF or i.durum == "duraklatildi"}
        aralik = tuple(istek["aralik"]) if istek.get("aralik") else None

        def anahtar(v):  # Instagram gönderisinde her öğenin kendi seçimi var (fotoğraf / n. video)
            return (v["url"], json.dumps(v.get("deger") or istek["deger"], sort_keys=True), aralik)
        cift = [v for v in videolar if anahtar(v) in aktifler]
        videolar = [v for v in videolar if anahtar(v) not in aktifler]
        if cift and not videolar:
            return {"zatenIniyor": len(cift)}
        liste = re.sub(r"^Album - ", "", istek.get("liste") or "")  # yt-dlp albüm adının başına ekliyor
        klasorsuz = (liste != (istek.get("liste") or "") and istek.get("deger") == s.SES_SECENEGI
                     and not self.ayar["album_klasoru"])  # yalnız albüm; çalma listesi hep kendi klasörüne iner
        klasor = os.path.join(s.OUT, dosya_adi_temizle(liste)) if liste and not klasorsuz else None
        def sira(i, v):  # gönderi öğesi kendi sırasını taşır (bir kısmı zaten iniyorsa numaralar kaymasın)
            d = v.get("deger")
            return (d.get("sira") or d.get("parca") or i) if isinstance(d, dict) else i
        hane = len(str(max([len(videolar)] + [sira(i, v) for i, v in enumerate(videolar, 1)])))
        yeni = []
        for i, v in enumerate(videolar, 1):
            is_ = Is(next(self._sayac), v["url"], v.get("deger") or istek["deger"], v.get("kalite") or istek.get("kalite", ""),
                     v.get("baslik", ""), v.get("kapak", ""), klasor,
                     f"{sira(i, v):0{hane}d} - " if klasor else "", istek.get("aralik"),
                     sira=(i, len(videolar)) if liste else None, oto=bool(istek.get("oto")),
                     album=liste if klasorsuz else "")
            self._isler[is_.no] = is_
            yeni.append(is_.ozet())
            threading.Thread(target=self._calistir, args=(is_,), daemon=True).start()
        return yeni

    def iptal(self, no):
        is_ = self._isler.get(no)
        if not is_:
            return
        if is_.durum == "duraklatildi":  # zaten durmuş: yarım parçaları silip iptal say
            is_.durum = "iptal"
            s.yarim_dosyalari_sil(is_.klasor or s.OUT, is_.video_id, kapak=is_.secim == s.SES_SECENEGI)
            self._bildir(is_, zorla=True)
        elif is_.durum in AKTIF:
            is_.iptal = True
            if is_.durum == "sirada":
                is_.durum = "iptal"
                self._bildir(is_, zorla=True)

    def duraklat(self, no):
        """İndirmeyi durdurur; inen kısım kalır. Mac için hazırlama (dönüştürme) sırasında duraklatılamaz."""
        is_ = self._isler.get(no)
        if not is_ or is_.aralik or is_.durum not in ("sirada", "basliyor", "indiriliyor") \
                or (isinstance(is_.secim, dict) and ("foto" in is_.secim or "dosya" in is_.secim)):
            return  # kırpılan parçalar duraklatılamaz (ffmpeg kaldığı yerden sürdüremez)
        is_.durdur = True
        if is_.durum == "sirada":
            is_.durum = "duraklatildi"
            self._bildir(is_, zorla=True)

    def devam(self, no):
        """Duraklatılan indirmeyi sıraya geri koyar; yt-dlp yarım parçadan devam eder."""
        is_ = self._isler.get(no)
        if not is_ or is_.durum != "duraklatildi":
            return
        is_.durdur, is_.durum = False, "sirada"
        self._bildir(is_, zorla=True)
        threading.Thread(target=self._calistir, args=(is_,), daemon=True).start()

    def tekrar(self, no):
        is_ = self._isler.get(no)
        if not is_ or is_.durum in AKTIF:
            return None
        yeni = Is(next(self._sayac), is_.url, is_.secim, is_.kalite, is_.baslik, is_.kapak, is_.klasor, is_.on_ek,
                  is_.aralik, sira=is_.sira, oto=is_.oto, album=is_.album)
        self._isler[yeni.no] = yeni
        del self._isler[no]
        threading.Thread(target=self._calistir, args=(yeni,), daemon=True).start()
        return yeni.ozet()

    def bitenleri_temizle(self):
        for no in [no for no, i in list(self._isler.items()) if i.durum not in AKTIF and i.durum != "duraklatildi"]:
            del self._isler[no]

    def _bildir(self, is_, zorla=False):
        simdi = time.monotonic()
        if not zorla and simdi - is_._son_bildirim < 0.3:
            return
        is_._son_bildirim = simdi
        self._js(f"isGuncelle({json.dumps(is_.ozet())})")

    def _calistir(self, is_):
        if not self._sira.gir(vazgec=lambda: is_.iptal or is_.durdur):
            if is_.iptal:
                is_.durum = "iptal"
                self._bildir(is_, zorla=True)
            return  # duraklatıldıysa durumu duraklat() zaten ayarladı
        try:
            self._indir(is_)
        finally:
            self._sira.cik()

    def _indir(self, is_):
        is_.durum = "basliyor"
        self._bildir(is_, zorla=True)
        if isinstance(is_.secim, dict) and (is_.secim.get("foto") or is_.secim.get("dosya")):
            return self._foto_indir(is_)
        parcalar = {}  # format_id -> [inen, toplam]
        hiz_ort = [0.0]

        def kanca(d):
            bilgi = d.get("info_dict") or {}
            if not is_.video_id:
                is_.video_id = bilgi.get("id")
                is_.baslik = is_.baslik or bilgi.get("title") or ""
                is_.kapak = is_.kapak or bilgi.get("thumbnail") or ""
                istenen = bilgi.get("requested_formats") or [bilgi]
                is_.donusum_olacak = is_.secim != s.SES_SECENEGI and any(
                    s.donusum_gerekir_mi(f.get("vcodec")) for f in istenen)
            if d.get("status") not in ("downloading", "finished"):
                return
            fid = bilgi.get("format_id") or d.get("filename")
            toplam = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            inen = d.get("downloaded_bytes") or 0
            parcalar[fid] = [toplam if d["status"] == "finished" else inen, toplam]
            # henüz başlamamış parçaların (ör. ses) boyutunu da hesaba kat
            bekleyen = sum(f.get("filesize") or f.get("filesize_approx") or 0
                           for f in bilgi.get("requested_formats") or []
                           if f.get("format_id") not in parcalar)
            hepsi = sum(p[1] for p in parcalar.values()) + bekleyen
            indi = sum(p[0] for p in parcalar.values())
            hiz = d.get("speed")
            if hiz:
                hiz_ort[0] = hiz if not hiz_ort[0] else hiz_ort[0] * 0.8 + hiz * 0.2
            is_.durum = "indiriliyor"
            is_.yuzde = min(indi / hepsi * 100, 100) if hepsi else 0
            is_.hiz = hiz_ort[0]
            is_.kalan = (hepsi - indi) / hiz_ort[0] if hepsi and hiz_ort[0] else None
            self._bildir(is_)

        def adim(ad):
            is_.durum = ad
            is_.yuzde, is_.kalan, is_.hiz = (0, None, 0) if ad == "donusum" else (100, None, 0)
            self._bildir(is_, zorla=True)

        def donusum_ilerle(yuzde, kalan):
            if is_.aralik:  # kırpmada indirme ve Mac için hazırlama tek adım
                is_.durum = "indiriliyor"
            is_.yuzde, is_.kalan = yuzde, kalan
            self._bildir(is_)

        def bilgi_geldi(bilgi):
            is_.bilgi = {k: bilgi.get(k) for k in ("title", "artist", "artists", "track", "album", "uploader", "channel")}
            is_.video_id = is_.video_id or bilgi.get("id")
            is_.baslik = is_.baslik or bilgi.get("title") or ""
            is_.kapak = is_.kapak or bilgi.get("thumbnail") or ""
            self._bildir(is_, zorla=True)

        try:
            dosyalar = s.indir(is_.url, is_.secim, None, hooks=[kanca], adim=adim, bilgi_geldi=bilgi_geldi,
                               klasor=is_.klasor, on_ek=is_.on_ek,
                               iptal=lambda: is_.iptal, donusum_ilerle=donusum_ilerle,
                               aralik=is_.aralik, duraklat=lambda: is_.durdur,
                               parca=is_.secim.get("parca") if isinstance(is_.secim, dict) else None,
                               ad=gonderi_dosya_adi(is_, on_ek=False) if isinstance(is_.secim, dict) and is_.secim.get("parca") else None)
        except s.Duraklatildi:
            is_.durum, is_.hiz, is_.kalan = "duraklatildi", 0, None
            self._bildir(is_, zorla=True)
            return
        except s.IptalEdildi:
            is_.durum = "iptal"
            s.yarim_dosyalari_sil(is_.klasor or s.OUT, is_.video_id, kapak=is_.secim == s.SES_SECENEGI)
            self._bildir(is_, zorla=True)
            return
        except Exception as e:
            if is_.iptal:
                is_.durum = "iptal"
                s.yarim_dosyalari_sil(is_.klasor or s.OUT, is_.video_id, kapak=is_.secim == s.SES_SECENEGI)
            else:
                is_.durum, is_.hata = "hata", hata_ozeti(e)
            self._bildir(is_, zorla=True)
            return
        if not dosyalar:
            is_.durum, is_.hata = "hata", "Dosya oluşmadı."
            self._bildir(is_, zorla=True)
            return
        is_.dosya = dosyalar[-1]
        if is_.secim == s.SES_SECENEGI and getattr(is_, "bilgi", None):
            # Müzik: "Sanatçı - Şarkı.m4a" ya da ayara göre "Şarkı.m4a"; düzgün etiketler (YouTube Music'te albüm de)
            is_.bilgi["album"] = is_.bilgi.get("album") or is_.album
            sanatci, sarki, _ = s.muzik_bilgisi(is_.bilgi)
            is_.baslik = f"{sanatci} - {sarki}" if sanatci else sarki
        elif is_.secim != s.SES_SECENEGI:
            gercek = s.dosya_kalitesi(is_.dosya)  # "en fazla 1080p" yerine inenin kendisi: "1080p", "720p60"
            if gercek:
                is_.kalite = gercek + (is_.kalite[is_.kalite.index(" · "):] if " · " in is_.kalite else "")
        with self._muzik_kilit if is_.secim == s.SES_SECENEGI else contextlib.nullcontext():
            if is_.secim == s.SES_SECENEGI:
                if getattr(is_, "bilgi", None):
                    is_.dosya = s.muzik_adi_ver(is_.dosya, is_.bilgi, is_.on_ek, sade=self.ayar["sarki_adi"] == "sade",
                                                sira=is_.sira, tasindi=self._sarki_tasindi)
                is_.kalite = muzik_kalitesi(is_.kalite, is_.dosya)
            is_.boyut = os.path.getsize(is_.dosya) if os.path.exists(is_.dosya) else 0
            is_.durum, is_.yuzde, is_.kalan = "bitti", 100, None
            self._gecmise_ekle(is_)
            self._son_bitenler = getattr(self, "_son_bitenler", []) + [is_.dosya]  # bildirime tıklayınca açılacak
        self._bildir(is_, zorla=True)
        if is_.oto:
            zamanlayici = threading.Timer(OTO_KALDIR_SN, self._oto_kaldir, (is_.no,))
            zamanlayici.daemon = True
            zamanlayici.start()

    # ---------- otomatik müzik: link kopyala, gerisi kendiliğinden ----------

    def _oto_kaldir(self, no):
        if self._isler.pop(no, None):
            self._js(f"isKaldir({no})")

    def oto_izle(self):
        """Otomatik müzik açıkken panoyu izler. Pano yalnız yeni bir şey kopyalanınca okunur; YouTube Music linki
        değilse hiçbir şey yapılmaz. Ayar açılmadan önce kopyalanmış olan link inmez."""
        if not (MAC or WINDOWS):
            return
        son = None
        while not self._kapat_onay:
            time.sleep(0.6)
            acik = bool(self.ayar.get("oto_muzik"))
            self._uyanik_tut(acik)
            if not acik:
                son = None
                continue
            try:
                with _havuz():
                    sayac = sistem.pano_sayaci()
                    if son is None or sayac == son:
                        son = sayac
                        continue
                    son = sayac
                    if sistem.pano_gizli_mi():
                        continue
                    for _ in range(4):  # başka program panoyu o an kilitlemiş olabilir (Windows): link kaybolmasın
                        metin = sistem.pano_oku().strip()
                        if metin:
                            break
                        time.sleep(0.15)
                bulunan = oto_muzik_linki(metin)
                if bulunan and bulunan[0] == "sarki":
                    self._oto_sarki(bulunan[1], linkleri_bul(metin)[0])
                elif bulunan:
                    threading.Thread(target=self._oto_liste, args=(bulunan[1],), daemon=True).start()
            except Exception as e:
                print("[oto]", type(e).__name__, e, flush=True)

    def _oto_sarki(self, kimlikler, link):
        yeni = [k for k in kimlikler if not self._sarki_inmis_mi(k)]
        isler = self.ekle({"videolar": [{"url": f"https://www.youtube.com/watch?v={k}"} for k in yeni],
                           "deger": s.SES_SECENEGI, "kalite": "M4A", "oto": True}) if yeni else {"zatenVar": len(kimlikler)}
        self._js(f"otoEklendi({json.dumps(isler)}, {json.dumps(link)})")
        return isler

    def _oto_liste(self, link):
        """Çalma listesi / albüm linki. Albüm ve kısa liste sormadan iner (amcanın isteği: art arda birçok albüm
        kopyalıyor, her biri için düğmeye basmak istemiyor). OTO_SOR_SINIRI'ndan uzun çalma listesi, yanlışlıkla
        yüzlerce şarkı inmesin diye önce sorulur. Şarkılarının hepsi zaten inmişse (aynı albüm iki kez) inmez.
        "tam_album" ayarı kapalıysa albümün yalnız ilk şarkısı iner."""
        bilgi = self.bilgi_al(link, tam_liste=True)
        if (bilgi.get("tur") == "liste" and not self.ayar["tam_album"] and album_linki_mi(link, bilgi.get("baslik"))):
            m = re.search(r"[?&]v=([\w-]{11})", bilgi["videolar"][0]["url"])
            if m:
                isler = self._oto_sarki([m.group(1)], link)
                if isinstance(isler, list) and bilgi["adet"] > 1:
                    self._js(f"albumIpucu({bilgi['adet']})")
                return
        if bilgi.get("tur") == "liste":
            bilgi["sor"] = not album_linki_mi(link, bilgi.get("baslik")) and bilgi.get("adet", 0) > OTO_SOR_SINIRI
            gecmis = self._gecmis_oku()
            kimlikler = [re.search(r"[?&]v=([\w-]{11})", v.get("url") or "") for v in bilgi.get("videolar") or []]
            if kimlikler and all(k and self._sarki_inmis_mi(k.group(1), gecmis) for k in kimlikler):
                bilgi["zatenVar"] = len(kimlikler)
        self._js(f"otoListe({json.dumps(bilgi)}, {json.dumps(link)})")

    def _sarki_inmis_mi(self, kimlik, gecmis=None):
        return any(kimlik in (g.get("url") or "") and (g.get("kalite") or "").startswith("M4A")
                   and "✂" not in g["kalite"] and os.path.exists(g.get("dosya") or "")
                   for g in (self._gecmis_oku() if gecmis is None else gecmis))

    def _uyanik_tut(self, ac):
        """Mac, arka plandaki programları yavaşlatır (App Nap); otomatik müzik açıkken Hasbik uyanık kalsın.
        Mac'in kendisinin uykuya geçmesini engellemez."""
        if not MAC or ac == bool(self._etkinlik):
            return
        import Foundation
        surec = Foundation.NSProcessInfo.processInfo()
        if ac:
            self._etkinlik = surec.beginActivityWithOptions_reason_(
                Foundation.NSActivityUserInitiatedAllowingIdleSystemSleep, "Kopyalanan YouTube Music linkleri bekleniyor")
        else:
            surec.endActivity_(self._etkinlik)
            self._etkinlik = None

    def _foto_indir(self, is_):
        """Doğrudan inen tek dosya: Instagram fotoğrafı ya da podcast mp3. Resim adresi eskidiyse gönderi yeniden okunur."""
        sec = is_.secim
        klasor = is_.klasor or s.OUT
        os.makedirs(klasor, exist_ok=True)
        if sec.get("dosya"):  # podcast bölümü: "Program - Bölüm.mp3"
            ad = dosya_adi_temizle(sec.get("ad") or "Podcast")
            adres, varsayilan, basliklar = sec["dosya"], "mp3", None
        else:
            ad = gonderi_dosya_adi(is_)
            adres, varsayilan, basliklar = sec["foto"], "jpg", s.INSTAGRAM_BASLIK

        def ilerle(indi, toplam, hiz):
            is_.durum, is_.hiz = "indiriliyor", hiz
            is_.yuzde = min(indi / toplam * 100, 100) if toplam else 50
            is_.kalan = (toplam - indi) / hiz if toplam and hiz else None
            self._bildir(is_)

        try:
            try:
                is_.dosya = s.dosya_indir(adres, os.path.join(klasor, ad), iptal=lambda: is_.iptal, ilerle=ilerle,
                                          varsayilan=varsayilan, basliklar=basliklar)
            except s.IptalEdildi:
                raise
            except Exception as e:  # Instagram'ın resim adresleri bir süre sonra geçersizleşir (geçmişten tekrar indir)
                if sec.get("dosya"):  # podcast adresi kalıcı: yeniden okunacak bir şey yok
                    raise
                print("[instagram] resim adresi eskimiş olabilir, gönderi yeniden okunuyor:", e, flush=True)
                g = s.gonderi_bilgisi(is_.url)
                oge = next((o for o in g["ogeler"] if o["sira"] == sec.get("sira")), None)
                if not oge:
                    raise Exception("Bu fotoğraf gönderiden kaldırılmış.")
                is_.dosya = s.dosya_indir(oge["adres"], os.path.join(klasor, ad), iptal=lambda: is_.iptal, ilerle=ilerle,
                                          varsayilan=varsayilan, basliklar=basliklar)
        except s.IptalEdildi:
            is_.durum = "iptal"
            self._bildir(is_, zorla=True)
            return
        except Exception as e:
            is_.durum, is_.hata = ("iptal", "") if is_.iptal else ("hata", hata_ozeti(e))
            self._bildir(is_, zorla=True)
            return
        if sec.get("dosya") and not is_.iptal:  # podcast: kapak ve bölüm bilgisi dosyanın içine
            is_.durum, is_.yuzde, is_.kalan, is_.hiz = "birlestir", 100, None, 0
            self._bildir(is_, zorla=True)
            s.ses_etiketle(is_.dosya, sec.get("etiket"), sec.get("kapak"))
        is_.boyut = os.path.getsize(is_.dosya)
        is_.durum, is_.yuzde, is_.kalan, is_.hiz = "bitti", 100, None, 0
        self._gecmise_ekle(is_)
        self._son_bitenler = getattr(self, "_son_bitenler", []) + [is_.dosya]
        self._bildir(is_, zorla=True)

    def goster(self, no):
        is_ = self._isler.get(no)
        if is_ and is_.dosya and os.path.exists(is_.dosya):
            sistem.goster(is_.dosya)

    def paylas(self, hedef, kutu):
        """Mac'in paylaş menüsünü (WhatsApp, Telegram, Mail, AirDrop, Mesajlar…) düğmenin yanında açar.
        hedef: iş numarası ya da (geçmişten) dosya yolu; kutu: düğmenin {x, y, w, h} konumu (CSS piksel)."""
        if isinstance(hedef, int):
            is_ = self._isler.get(hedef)
            yol = is_.dosya if is_ else None
        else:
            yol = self._guncel_yol(hedef)
        if not yol or not os.path.exists(yol) or not MAC:
            return False

        def goster():
            import AppKit
            from Foundation import NSURL, NSMakeRect
            gorunum = self.pencere.native.contentView()
            ters = gorunum.isFlipped()  # pywebview'in görünümü ters (y yukarıdan aşağı); değilse çevir
            y = kutu["y"] if ters else gorunum.frame().size.height - kutu["y"] - kutu["h"]
            alan = NSMakeRect(kutu["x"], y, kutu["w"], kutu["h"])
            self._secici = AppKit.NSSharingServicePicker.alloc().initWithItems_([NSURL.fileURLWithPath_(yol)])
            self._temsilci = paylasim_temsilcisi(
                self.pencere.native, yol,
                ipucu=lambda m: threading.Thread(target=self._js, args=(f"ipucuGoster({json.dumps(m)})",), daemon=True).start())
            # referansı self'te tut, yoksa temsilci silinir
            self._secici.setDelegate_(self._temsilci)
            # menü düğmenin altında açılsın
            kenar = AppKit.NSMaxYEdge if ters else AppKit.NSMinYEdge
            self._secici.showRelativeToRect_ofView_preferredEdge_(alan, gorunum, kenar)

        from PyObjCTools import AppHelper
        AppHelper.callAfter(goster)  # arayüz işleri ana thread'de olmalı
        return True

    # ---------- ayarlar ----------

    def ayarlar(self):
        return dict(self.ayar, varsayilanKlasor=VARSAYILAN_AYARLAR["klasor"], klasorAd=klasor_adi(self.ayar["klasor"]),
                    oturumDurum=self._oturum_durum)

    def ayar_kaydet(self, yeni):
        """Arayüzden gelen ayarları doğrulayıp kaydeder ve hemen uygular."""
        for k in VARSAYILAN_AYARLAR:
            if k in yeni:
                self.ayar[k] = yeni[k]
        self.ayar["ayni_anda"] = max(1, min(5, int(self.ayar.get("ayni_anda") or 3)))
        if self.ayar["kalite"] not in ("sor", "en_iyi", 2160, 1440, 1080, 720, 480):
            self.ayar["kalite"] = "sor"
        if self.ayar["mod"] not in ("video", "muzik"):
            self.ayar["mod"] = "video"
        if self.ayar.get("oturum") not in ("", "chrome", "safari"):
            self.ayar["oturum"] = ""
        if self.ayar.get("sarki_adi") not in ("sanatci", "sade"):
            self.ayar["sarki_adi"] = "sanatci"
        self.ayar["oto_muzik"] = bool(self.ayar.get("oto_muzik"))
        self.ayar["tam_album"] = bool(self.ayar.get("tam_album"))
        self.ayar["album_klasoru"] = bool(self.ayar.get("album_klasoru"))
        self.ayar["tanitim"] = bool(self.ayar.get("tanitim"))
        s.OUT = self.ayar["klasor"]
        self._sira.sinir_degistir(self.ayar["ayni_anda"])
        os.makedirs(guncelleme.DESTEK, exist_ok=True)
        with open(AYARLAR, "w", encoding="utf-8") as f:
            json.dump(self.ayar, f, ensure_ascii=False, indent=1)
        return self.ayarlar()

    # ---------- tarayıcıdan gönderme ----------

    def tarayiciya_ekle(self, tarayici="chrome"):
        """Yer imi düğmesini kurma sayfasını tarayıcıda açar. Düğme oradan tarayıcının kendi yer imleri
        çubuğuna sürüklenir (uygulamanın içinden dışarı javascript: linki sürüklenemiyor, WebKit izin vermiyor)."""
        sayfa = os.path.join(DIR, "yer-imi.html")
        if not os.path.exists(sayfa):
            return False
        if not MAC:  # Windows'ta videoindirici:// adresi henüz kayıtlı değil
            sistem.ac(sayfa)
            return "tarayıcın"
        chrome = "/Applications/Google Chrome.app"
        if tarayici == "chrome" and os.path.isdir(chrome):
            subprocess.run(["open", "-a", chrome, sayfa])
            return "Chrome"
        if tarayici == "safari":
            subprocess.run(["open", "-a", "Safari", sayfa])
            return "Safari"
        subprocess.run(["open", sayfa])
        return "tarayıcın"

    def panoya_yaz(self, metin):
        return sistem.pano_yaz(metin)

    def klasor_sec(self):
        """Mac'in klasör seçme penceresi; seçilen klasörü döndürür (vazgeçilirse boş)."""
        sonuc = self.pencere.create_file_dialog(webview.FileDialog.FOLDER, directory=s.OUT)
        return sonuc[0] if sonuc else ""

    def klasoru_ac(self):
        os.makedirs(s.OUT, exist_ok=True)
        sistem.ac(s.OUT)

    # ---------- geçmiş ----------

    def _gecmis_oku(self):
        try:
            with open(GECMIS, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return []

    def _gecmise_ekle(self, is_):
        with self._gecmis_kilit:
            liste = self._gecmis_oku()
            liste.insert(0, {"baslik": is_.baslik or os.path.basename(is_.dosya), "kapak": is_.kapak,
                             "kalite": is_.kalite, "dosya": is_.dosya, "url": is_.url, "boyut": is_.boyut,
                             **({"secim": is_.secim} if isinstance(is_.secim, dict)
                                and (is_.secim.get("foto") or is_.secim.get("parca") or is_.secim.get("dosya")) else {}),
                             "tarih": datetime.now().isoformat(timespec="minutes")})
            os.makedirs(guncelleme.DESTEK, exist_ok=True)
            with open(GECMIS, "w", encoding="utf-8") as f:
                json.dump(liste[:GECMIS_SINIRI], f, ensure_ascii=False, indent=1)

    def _sarki_tasindi(self, eski, yeni):
        """Aynı adlı ikinci şarkı gelince ilki "… 1" oldu: listedeki, bildirimdeki ve geçmişteki yolu da değişsin."""
        self._tasinan[eski] = yeni
        for i in list(self._isler.values()):
            if i.dosya == eski:
                i.dosya = yeni
        self._son_bitenler = [yeni if y == eski else y for y in getattr(self, "_son_bitenler", [])]
        with self._gecmis_kilit:
            liste = self._gecmis_oku()
            if any(g.get("dosya") == eski for g in liste):
                for g in liste:
                    if g.get("dosya") == eski:
                        g["dosya"] = yeni
                with open(GECMIS, "w", encoding="utf-8") as f:
                    json.dump(liste, f, ensure_ascii=False, indent=1)

    def _guncel_yol(self, yol):
        return yol if not yol or os.path.exists(yol) else self._tasinan.get(yol, yol)

    def gecmis(self):
        liste = self._gecmis_oku()
        for g in liste:
            g["var"] = bool(g.get("dosya")) and os.path.exists(g["dosya"])
            if g["var"] and (g.get("kalite") or "").startswith("M4A"):  # eski kayıtlarda kbps yok: dosyadan oku
                g["kalite"] = muzik_kalitesi(g["kalite"], g["dosya"])
        return liste

    def gecmis_goster(self, dosya):
        dosya = self._guncel_yol(dosya)
        if dosya and os.path.exists(dosya):
            sistem.goster(dosya)

    def gecmis_temizle(self):
        with self._gecmis_kilit:
            if os.path.exists(GECMIS):
                os.remove(GECMIS)

    # ---------- Safari'den gelen linkler (videoindirici://indir?url=...) ----------

    def url_dinle(self):
        """Mac "videoindirici://" adresini açınca (tarayıcıdaki yer imi düğmesi) linki bize iletir.
        Uygulama kapalıyken gelen link de kaybolmaz: sayfa hazır olunca işlenir."""
        if not MAC:
            return
        import struct
        import objc
        from Foundation import NSObject, NSAppleEventManager
        gurl = struct.unpack(">I", b"GURL")[0]       # kInternetEventClass / kAEGetURL
        dogrudan = struct.unpack(">I", b"----")[0]   # keyDirectObject
        api_ = self

        class LinkAlici(NSObject):
            @objc.typedSelector(b"v@:@@")
            def linkGeldi_cevap_(self, olay, cevap):
                adres = olay.paramDescriptorForKeyword_(dogrudan).stringValue()
                api_._disaridan(str(adres or ""))

        self._link_alici = LinkAlici.alloc().init()
        NSAppleEventManager.sharedAppleEventManager().setEventHandler_andSelector_forEventClass_andEventID_(
            self._link_alici, b"linkGeldi:cevap:", gurl, gurl)

    def _disaridan(self, adres):
        from urllib.parse import urlparse, parse_qs
        link = (parse_qs(urlparse(adres).query).get("url") or [""])[0].strip()
        print(f"[disaridan] gelen: {adres[:200]!r} -> link: {link[:200]!r}", flush=True)
        if not link.startswith(("http://", "https://")):
            return
        try:
            if MAC:
                import AppKit
                AppKit.NSApplication.sharedApplication().activateIgnoringOtherApps_(True)  # pencereyi öne getir
        except Exception:
            pass
        # Bu olay ana thread'de geliyor; evaluate_js ana thread'i beklediği için ayrı thread'den gönder
        threading.Thread(target=self._js, args=(f"disaridanLink({json.dumps(link)})",), daemon=True).start()

    # ---------- Türkçe Mac menüsü ----------

    def menuyu_kur(self):
        """pywebview'in İngilizce menüsünü Türkçeleştirir ve Mac'te beklenen öğeleri ekler:
        Hasbik Hakkında, Ayarlar… ⌘,  · Dosya: Yeni İndirme ⌘N, Kapat ⌘W · Düzen: Geri Al ⌘Z …
        · Pencere: Küçült ⌘M. Ana thread'de çağrılmalı."""
        if getattr(self, "_menu_kuruldu", False) or not MAC:
            return
        self._menu_kuruldu = True
        import objc
        import AppKit
        from Foundation import NSObject
        api_ = self

        class MenuHedefi(NSObject):
            @objc.typedSelector(b"v@:@")
            def ayarlar_(self, gonderen):
                threading.Thread(target=api_._js, args=("menudenAyarlar()",), daemon=True).start()

            @objc.typedSelector(b"v@:@")
            def yeni_(self, gonderen):
                threading.Thread(target=api_._js, args=("menudenYeni()",), daemon=True).start()

        self._menu_hedefi = MenuHedefi.alloc().init()
        uygulama = AppKit.NSApplication.sharedApplication()
        ana = uygulama.mainMenu()
        if ana is None or ana.numberOfItems() == 0:
            return
        adlar = {"orderFrontStandardAboutPanel:": "Hasbik Hakkında", "hide:": "Hasbik'i Gizle",
                 "hideOtherApplications:": "Diğerlerini Gizle", "unhideAllApplications:": "Tümünü Göster",
                 "terminate:": "Hasbik'ten Çık", "cut:": "Kes", "copy:": "Kopyala", "paste:": "Yapıştır",
                 "selectAll:": "Tümünü Seç", "toggleFullScreen:": "Tam Ekrana Geç"}
        bolum_adlari = {"Edit": "Düzen", "View": "Görüntü", "Window": "Pencere"}

        def turkcele(menu):
            for oge in menu.itemArray():
                ad = adlar.get(str(oge.action() or ""))
                if ad:
                    oge.setTitle_(ad)
                if oge.submenu() is not None:
                    if str(oge.title()) == "Services" or oge.submenu() == uygulama.servicesMenu():
                        oge.setTitle_("Servisler")
                    alt = oge.submenu()
                    if str(alt.title()) in bolum_adlari:
                        alt.setTitle_(bolum_adlari[str(alt.title())])
                    turkcele(alt)

        def oge(baslik, eylem, tus, hedef=None, maske=AppKit.NSEventModifierFlagCommand):
            m = AppKit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(baslik, eylem, tus)
            m.setKeyEquivalentModifierMask_(maske)
            if hasattr(m, "setAllowsAutomaticKeyEquivalentLocalization_"):
                m.setAllowsAutomaticKeyEquivalentLocalization_(False)  # Türkçe klavyede ⌘, "⌘ö" olmasın
            if hedef is not None:
                m.setTarget_(hedef)
            return m

        turkcele(ana)
        # Hasbik menüsü: Hakkında'nın altına Ayarlar… ⌘,
        uyg_menu = ana.itemAtIndex_(0).submenu()
        uyg_menu.insertItem_atIndex_(AppKit.NSMenuItem.separatorItem(), 1)
        uyg_menu.insertItem_atIndex_(oge("Ayarlar…", "ayarlar:", ",", self._menu_hedefi), 2)
        # Dosya menüsü
        dosya = AppKit.NSMenu.alloc().initWithTitle_("Dosya")
        dosya.addItem_(oge("Yeni İndirme", "yeni:", "n", self._menu_hedefi))
        dosya.addItem_(AppKit.NSMenuItem.separatorItem())
        dosya.addItem_(oge("Kapat", "performClose:", "w"))
        dosya_ogesi = AppKit.NSMenuItem.alloc().init()
        dosya_ogesi.setSubmenu_(dosya)
        ana.insertItem_atIndex_(dosya_ogesi, 1)
        # Düzen menüsüne Geri Al / Yinele
        for i in range(ana.numberOfItems()):
            alt = ana.itemAtIndex_(i).submenu()
            if alt is not None and str(alt.title()) == "Düzen":
                alt.insertItem_atIndex_(oge("Geri Al", "undo:", "z"), 0)
                alt.insertItem_atIndex_(oge("Yinele", "redo:", "z", maske=AppKit.NSEventModifierFlagCommand | AppKit.NSEventModifierFlagShift), 1)
                alt.insertItem_atIndex_(AppKit.NSMenuItem.separatorItem(), 2)
        # Pencere menüsü
        pencere = AppKit.NSMenu.alloc().initWithTitle_("Pencere")
        pencere.addItem_(oge("Küçült", "performMiniaturize:", "m"))
        pencere.addItem_(oge("Büyüt", "performZoom:", "", maske=0))
        pencere_ogesi = AppKit.NSMenuItem.alloc().init()
        pencere_ogesi.setSubmenu_(pencere)
        ana.addItem_(pencere_ogesi)
        uygulama.setWindowsMenu_(pencere)

    # ---------- maskotun gözleri fareyi izler ----------

    def goz_takibi(self):
        """Farenin ekrandaki yerini (pencerenin dışında da) saniyede ~30 kez okuyup,
        değiştiyse arayüzdeki bakis(x, y)'ye pencereye göre CSS pikseli olarak gönderir."""
        if MAC:
            import AppKit
        elif not WINDOWS:
            return
        son, hwnd = None, None
        while not self._kapat_onay:
            time.sleep(1 / 30)
            pencere = self.pencere.native if self.pencere else None
            if pencere is None:
                continue
            try:
                if MAC:
                    fare = AppKit.NSEvent.mouseLocation()  # ekran koordinatı, y aşağıdan yukarı
                    icerik = pencere.contentRectForFrameRect_(pencere.frame())
                    x = round(fare.x - icerik.origin.x)
                    y = round(icerik.origin.y + icerik.size.height - fare.y)
                else:
                    hwnd = hwnd or sistem.win_hwnd(self.pencere)
                    konum = sistem.win_fare(hwnd) if hwnd else None
                    if konum is None:
                        continue
                    x, y = konum
            except Exception:
                continue
            if son and abs(son[0] - x) < 2 and abs(son[1] - y) < 2:
                continue
            son = (x, y)
            self._js(f"window.bakis && bakis({x}, {y})")

    # ---------- güncelleme ----------

    def surum(self):
        return SURUM

    def guncelleme_kontrol(self):
        self.yeni = guncelleme.yeni_surum()
        return self.yeni

    def guncelle(self):
        if WINDOWS:  # Windows'ta kendini değiştirme henüz yok: indirme sayfasını aç
            sistem.ac(f"https://github.com/{guncelleme.REPO}/releases/latest")
            return
        threading.Thread(target=self._guncelle, daemon=True).start()

    def _guncelle(self):
        hata = guncelleme.uygulamayi_guncelle(self.yeni["url"]) if getattr(self, "yeni", None) else "Güncelleme bulunamadı."
        if hata:
            self._js(f"guncellemeHatasi({json.dumps(hata)})")
        else:
            self.pencere.destroy()  # kapanınca betik yeni sürümü yerine koyup açar


if __name__ == "__main__":
    if WINDOWS:
        sistem.win_kimlik_ver()
        if sys.stdout is None or guncelleme.paket_mi():  # pythonw'nin konsolu yok: günlük %APPDATA%\Hasbik\hasbik.log
            os.makedirs(guncelleme.DESTEK, exist_ok=True)
            sys.stdout = sys.stderr = open(os.path.join(guncelleme.DESTEK, "hasbik.log"), "a", encoding="utf-8", buffering=1)
            print("----", datetime.now().isoformat(timespec="seconds"), "Hasbik", SURUM, flush=True)
    api = Api()
    with open(os.path.join(DIR, "arayuz.html"), encoding="utf-8") as f:
        html = f.read()
    api.pencere = webview.create_window(
        "Hasbik", html=html, js_api=api,
        width=460, height=720, min_size=(420, 640), resizable=True, background_color="#BDE7FF",
    )
    api.url_dinle()  # webview.start'tan önce: uygulamayı açan link de yakalansın
    api.pencere.events.closing += api.kapaniyor
    api.pencere.events.loaded += lambda: threading.Thread(target=api.goz_takibi, daemon=True).start()

    def _menu():
        if MAC:
            from PyObjCTools import AppHelper
            AppHelper.callAfter(api.menuyu_kur)
            AppHelper.callAfter(api.bildirim_hazirla)
        elif WINDOWS:
            sistem.win_simge_ver(api.pencere, os.path.join(DIR, "hasbik.ico"))
    api.pencere.events.loaded += _menu
    api.pencere.events.loaded += lambda: threading.Thread(target=api.oto_izle, daemon=True).start()
    threading.Thread(target=guncelleme.ytdlp_guncelle, daemon=True).start()
    webview.start()

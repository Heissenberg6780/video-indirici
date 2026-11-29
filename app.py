"""Video İndirici: şirin arayüzlü masaüstü uygulaması (pywebview)."""
import itertools
import json
import os
import re
import subprocess
import threading
import time
from datetime import datetime

import guncelleme

guncelleme.guncel_ytdlp_yukle()  # yt_dlp'den önce: indirilmiş yeni yt-dlp varsa onu kullan

import webview
import yt_dlp

import secimli_indir as s
from surum import SURUM

DIR = os.path.dirname(os.path.abspath(__file__))
GECMIS = os.path.join(guncelleme.DESTEK, "gecmis.json")
AYNI_ANDA = 3          # aynı anda en fazla kaç video insin (gerisi sırada bekler)
GECMIS_SINIRI = 300
AKTIF = ("sirada", "basliyor", "indiriliyor", "birlestir", "donusum")


def linkleri_bul(metin):
    """Yapıştırılan metindeki tüm linkler (yan yana yapışmış olsalar bile)."""
    metin = re.sub(r"(?=https?://)", " ", metin or "")
    linkler = []
    for l in re.findall(r"https?://[^\s\"'<>]+", metin):
        if l not in linkler:
            linkler.append(l)
    return linkler


def dosya_adi_temizle(ad):
    return re.sub(r'[/\\:*?"<>|]', "-", ad).strip(" .")[:80] or "Çalma listesi"


def kapak_sec(bilgi):
    if bilgi.get("thumbnail"):
        return bilgi["thumbnail"]
    kapaklar = bilgi.get("thumbnails") or []
    return kapaklar[-1].get("url", "") if kapaklar else ""


def hata_ozeti(e):
    m = str(e).replace("ERROR: ", "")
    m = re.sub(r"\[[\w:]+\] [\w-]+: ", "", m)
    return m.split("\n")[0][:200]


class Is:
    """Sıradaki / inen tek bir video."""

    def __init__(self, no, url, secim, kalite, baslik="", kapak="", klasor=None, on_ek=""):
        self.no, self.url, self.secim, self.kalite = no, url, secim, kalite
        self.baslik, self.kapak, self.kanal = baslik, kapak, ""
        self.klasor, self.on_ek = klasor, on_ek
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
        }


class Api:
    def __init__(self):
        self.pencere = None
        self._isler = {}
        self._sayac = itertools.count(1)
        self._sira = threading.Semaphore(AYNI_ANDA)
        self._js_kilit = threading.Lock()
        self._gecmis_kilit = threading.Lock()
        self._kapat_onay = False

    def _js(self, kod):
        if self.pencere and not self._kapat_onay:  # kapanırken pencere yok; evaluate_js sonsuza dek bekler
            with self._js_kilit:
                self.pencere.evaluate_js(kod)

    def yapistir(self):
        return subprocess.run(["pbpaste"], capture_output=True, text=True).stdout.strip()

    def pano_linki(self):
        """Panoda video linki varsa ilkini döndürür (uygulama açılınca / pencereye dönünce önermek için)."""
        linkler = linkleri_bul(self.yapistir()[:5000])
        return linkler[0] if linkler else ""

    # ---------- kapanış ve bildirim ----------

    def _aktif_isler(self):
        return [i for i in self._isler.values() if i.durum in AKTIF]

    def kapaniyor(self):
        """Pencere kapatılırken (kırmızı düğme ya da Cmd+Q). Video iniyorsa kapanmayı durdurup sorar."""
        if self._kapat_onay or not self._aktif_isler():
            return True
        adet = len(self._aktif_isler())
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
            s.yarim_dosyalari_sil(is_.klasor or s.OUT, is_.video_id)
        self.pencere.destroy()
        # Takılı kalmış indirme thread'leri programı açık tutmasın
        threading.Timer(1.0, os._exit, (0,)).start()

    def bildirim(self, baslik, mesaj):
        """macOS bildirimi (uygulama arka plandayken indirme bitince)."""
        def q(x):
            return '"' + str(x).replace("\\", "\\\\").replace('"', '\\"') + '"'
        subprocess.run(["osascript", "-e",
                        f'display notification {q(mesaj)} with title {q(baslik)} sound name "Glass"'])

    # ---------- link bilgisi ----------

    def bilgi_al(self, metin):
        linkler = linkleri_bul(metin)
        if not linkler:
            return {"hata": "Bu bir link gibi görünmüyor. http ile başlayan bir link yapıştır."}
        if len(linkler) > 1:
            return {"tur": "coklu", "adet": len(linkler), "secenekler": self._genel_secenekler(),
                    "videolar": [{"url": l, "baslik": "", "kapak": ""} for l in linkler]}
        url = linkler[0]
        try:
            with yt_dlp.YoutubeDL({"quiet": True, "noplaylist": True, "skip_download": True,
                                   "extract_flat": "in_playlist", "ffmpeg_location": s.FFMPEG}) as ydl:
                info = ydl.extract_info(url, download=False)
        except Exception as e:
            return {"hata": "Bu linkte indirilebilir bir video bulamadım.", "detay": hata_ozeti(e)}

        if info.get("_type") == "playlist":
            videolar = []
            for e in info.get("entries") or []:
                if not e:
                    continue
                link = e.get("webpage_url") or e.get("url")
                if link and link.startswith("http"):
                    videolar.append({"url": link, "baslik": e.get("title") or "", "kapak": kapak_sec(e)})
            if not videolar:
                return {"hata": "Bu çalma listesinde video bulamadım."}
            return {
                "tur": "liste", "baslik": info.get("title") or "Çalma listesi",
                "kanal": info.get("uploader") or info.get("channel") or "",
                "kapak": kapak_sec(info) or videolar[0]["kapak"], "adet": len(videolar),
                "videolar": videolar, "secenekler": self._genel_secenekler(),
            }

        secenekler = []
        for sec in s.cozunurluk_secenekleri(info):
            if sec["etiket"] == s.SES_SECENEGI:
                secenekler.append({"deger": s.SES_SECENEGI, "buyuk": "♪", "kucuk": "Sadece ses", "kalite": "MP3"})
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
            "secenekler": secenekler,
            "videolar": [{"url": info.get("webpage_url") or url, "baslik": info.get("title") or "",
                          "kapak": info.get("thumbnail") or ""}],
            "listeUrl": liste_url,
        }

    @staticmethod
    def _genel_secenekler():
        sec = []
        for h in s.GENEL_KALITELER:
            ek = s.EKLER.get(h, "").strip(" ()")
            sec.append({"deger": {"h": h, "genel": True}, "buyuk": ek or f"{h}p",
                        "kucuk": f"{h}p" if ek else "", "kalite": f"{h}p"})
        sec.append({"deger": s.SES_SECENEGI, "buyuk": "♪", "kucuk": "Sadece ses", "kalite": "MP3"})
        return sec

    # ---------- indirme sırası ----------

    def ekle(self, istek):
        """istek: {videolar: [{url, baslik, kapak}], deger, kalite, liste: <çalma listesi adı ya da "">}"""
        videolar = istek.get("videolar") or []
        klasor = os.path.join(s.OUT, dosya_adi_temizle(istek["liste"])) if istek.get("liste") else None
        hane = len(str(len(videolar)))
        yeni = []
        for i, v in enumerate(videolar, 1):
            is_ = Is(next(self._sayac), v["url"], istek["deger"], istek.get("kalite", ""),
                     v.get("baslik", ""), v.get("kapak", ""), klasor,
                     f"{i:0{hane}d} - " if klasor else "")
            self._isler[is_.no] = is_
            yeni.append(is_.ozet())
            threading.Thread(target=self._calistir, args=(is_,), daemon=True).start()
        return yeni

    def iptal(self, no):
        is_ = self._isler.get(no)
        if is_ and is_.durum in AKTIF:
            is_.iptal = True
            if is_.durum == "sirada":
                is_.durum = "iptal"
                self._bildir(is_, zorla=True)

    def tekrar(self, no):
        is_ = self._isler.get(no)
        if not is_ or is_.durum in AKTIF:
            return None
        yeni = Is(next(self._sayac), is_.url, is_.secim, is_.kalite, is_.baslik, is_.kapak, is_.klasor, is_.on_ek)
        self._isler[yeni.no] = yeni
        del self._isler[no]
        threading.Thread(target=self._calistir, args=(yeni,), daemon=True).start()
        return yeni.ozet()

    def bitenleri_temizle(self):
        for no in [no for no, i in self._isler.items() if i.durum not in AKTIF]:
            del self._isler[no]

    def _bildir(self, is_, zorla=False):
        simdi = time.monotonic()
        if not zorla and simdi - is_._son_bildirim < 0.3:
            return
        is_._son_bildirim = simdi
        self._js(f"isGuncelle({json.dumps(is_.ozet())})")

    def _calistir(self, is_):
        with self._sira:
            if is_.iptal:
                is_.durum = "iptal"
                self._bildir(is_, zorla=True)
                return
            is_.durum = "basliyor"
            self._bildir(is_, zorla=True)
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
                is_.yuzde, is_.kalan = yuzde, kalan
                self._bildir(is_)

            try:
                dosyalar = s.indir(is_.url, is_.secim, None, hooks=[kanca], adim=adim,
                                   klasor=is_.klasor, on_ek=is_.on_ek,
                                   iptal=lambda: is_.iptal, donusum_ilerle=donusum_ilerle)
            except s.IptalEdildi:
                is_.durum = "iptal"
                s.yarim_dosyalari_sil(is_.klasor or s.OUT, is_.video_id)
                self._bildir(is_, zorla=True)
                return
            except Exception as e:
                if is_.iptal:
                    is_.durum = "iptal"
                    s.yarim_dosyalari_sil(is_.klasor or s.OUT, is_.video_id)
                else:
                    is_.durum, is_.hata = "hata", hata_ozeti(e)
                self._bildir(is_, zorla=True)
                return
            if not dosyalar:
                is_.durum, is_.hata = "hata", "Dosya oluşmadı."
                self._bildir(is_, zorla=True)
                return
            is_.dosya = dosyalar[-1]
            is_.boyut = os.path.getsize(is_.dosya) if os.path.exists(is_.dosya) else 0
            is_.durum, is_.yuzde, is_.kalan = "bitti", 100, None
            self._gecmise_ekle(is_)
            self._bildir(is_, zorla=True)

    def goster(self, no):
        is_ = self._isler.get(no)
        if is_ and is_.dosya and os.path.exists(is_.dosya):
            subprocess.run(["open", "-R", is_.dosya])

    def klasoru_ac(self):
        os.makedirs(s.OUT, exist_ok=True)
        subprocess.run(["open", s.OUT])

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
                             "tarih": datetime.now().isoformat(timespec="minutes")})
            os.makedirs(guncelleme.DESTEK, exist_ok=True)
            with open(GECMIS, "w", encoding="utf-8") as f:
                json.dump(liste[:GECMIS_SINIRI], f, ensure_ascii=False, indent=1)

    def gecmis(self):
        liste = self._gecmis_oku()
        for g in liste:
            g["var"] = bool(g.get("dosya")) and os.path.exists(g["dosya"])
        return liste

    def gecmis_goster(self, dosya):
        if dosya and os.path.exists(dosya):
            subprocess.run(["open", "-R", dosya])

    def gecmis_temizle(self):
        with self._gecmis_kilit:
            if os.path.exists(GECMIS):
                os.remove(GECMIS)

    # ---------- güncelleme ----------

    def surum(self):
        return SURUM

    def guncelleme_kontrol(self):
        self.yeni = guncelleme.yeni_surum()
        return self.yeni

    def guncelle(self):
        threading.Thread(target=self._guncelle, daemon=True).start()

    def _guncelle(self):
        hata = guncelleme.uygulamayi_guncelle(self.yeni["url"]) if getattr(self, "yeni", None) else "Güncelleme bulunamadı."
        if hata:
            self._js(f"guncellemeHatasi({json.dumps(hata)})")
        else:
            self.pencere.destroy()  # kapanınca betik yeni sürümü yerine koyup açar


if __name__ == "__main__":
    api = Api()
    with open(os.path.join(DIR, "arayuz.html"), encoding="utf-8") as f:
        html = f.read()
    api.pencere = webview.create_window(
        "Video İndirici", html=html, js_api=api,
        width=460, height=720, resizable=False, background_color="#BDE7FF",
    )
    api.pencere.events.closing += api.kapaniyor
    threading.Thread(target=guncelleme.ytdlp_guncelle, daemon=True).start()
    webview.start()

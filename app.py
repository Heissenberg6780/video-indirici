"""Video İndirici: şirin arayüzlü masaüstü uygulaması (pywebview)."""
import json
import os
import subprocess
import threading

import guncelleme

guncelleme.guncel_ytdlp_yukle()  # yt_dlp'den önce: indirilmiş yeni yt-dlp varsa onu kullan

import webview
import yt_dlp

import secimli_indir as s
from surum import SURUM

DIR = os.path.dirname(os.path.abspath(__file__))


class Api:
    def __init__(self):
        self.pencere = None
        self.url = None

    def _js(self, kod):
        if self.pencere:
            self.pencere.evaluate_js(kod)

    def yapistir(self):
        return subprocess.run(["pbpaste"], capture_output=True, text=True).stdout.strip()

    def bilgi_al(self, url):
        url = (url or "").strip()
        if not url.startswith(("http://", "https://")):
            return {"hata": "Bu bir link gibi görünmüyor. http ile başlayan bir link yapıştır."}
        try:
            with yt_dlp.YoutubeDL({"quiet": True, "noplaylist": True, "skip_download": True,
                                   "ffmpeg_location": s.FFMPEG}) as ydl:
                info = ydl.extract_info(url, download=False)
        except Exception as e:
            return {"hata": "Bu linkte indirilebilir bir video bulamadım.", "detay": str(e)[:240]}
        if info.get("_type") == "playlist":
            info = (info.get("entries") or [None])[0] or info
        self.url = info.get("webpage_url") or url
        secenekler = []
        for etiket, yukseklik in s.cozunurluk_secenekleri(info):
            deger = yukseklik or etiket  # indirmede gerçek yükseklik kullanılır (ör. 1080p sinema videosu = 800)
            if etiket == s.SES_SECENEGI:
                secenekler.append({"deger": etiket, "buyuk": "♪", "kucuk": "Sadece ses"})
            elif "(" in etiket:
                secenekler.append({"deger": deger, "buyuk": etiket.split("(")[1].rstrip(")"),
                                   "kucuk": etiket.split(" ")[0]})
            else:
                secenekler.append({"deger": deger, "buyuk": etiket, "kucuk": ""})
        return {
            "baslik": info.get("title") or "Video",
            "kanal": info.get("uploader") or info.get("channel") or "",
            "kapak": info.get("thumbnail") or "",
            "sure": info.get("duration_string") or "",
            "secenekler": secenekler,
        }

    def indir(self, secim):
        threading.Thread(target=self._indir, args=(secim,), daemon=True).start()

    def _indir(self, secim):
        parca = {"no": 0, "son": None}

        def kanca(d):
            if d.get("status") == "downloading":
                if d.get("filename") != parca["son"]:
                    parca["son"] = d.get("filename")
                    parca["no"] += 1
                toplam = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                yuzde = (d.get("downloaded_bytes", 0) / toplam * 100) if toplam else 0
                hiz = d.get("speed") or 0
                kalan = d.get("eta")
                self._js(f"ilerleme({yuzde:.1f}, {hiz:.0f}, {kalan if kalan is not None else 'null'}, {parca['no']})")

        def adim(ad):
            self._js(f"asama('{ad}')")

        try:
            dosyalar = s.indir(self.url, secim, None, hooks=[kanca], adim=adim)
        except Exception as e:
            msg = str(e).replace("\\", "/").replace("'", "’").replace("\n", " ")[:240]
            self._js(f"hataGoster('İndirme yarıda kaldı.', '{msg}')")
            return
        if not dosyalar:
            self._js("hataGoster('Dosya oluşmadı.', '')")
            return
        self.son_dosya = dosyalar[-1]
        ad = os.path.basename(self.son_dosya).replace("'", "’")
        self._js(f"bitti('{ad}')")

    def finderda_goster(self):
        if getattr(self, "son_dosya", None):
            subprocess.run(["open", "-R", self.son_dosya])

    def klasoru_ac(self):
        os.makedirs(s.OUT, exist_ok=True)
        subprocess.run(["open", s.OUT])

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
    threading.Thread(target=guncelleme.ytdlp_guncelle, daemon=True).start()
    webview.start()

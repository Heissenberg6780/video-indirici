---
name: video-indirici-arayuz
description: Hasbik (eski adı Video İndirici) uygulamasının görsel dili ve arayüz kuralları. arayuz.html'de yeni ekran, panel, düğme, liste satırı, ikon, animasyon ya da maskot (Pıtır) değişikliği yapmadan ÖNCE yükle; ayrıca arayüz metni yazarken, görsel tasarım kararı verirken ve arayüzü ekran görüntüsüyle test ederken kullan.
---

# Hasbik · Arayüz Kuralları

(Uygulamanın adı 2026-11-30'da "Video İndirici"den **Hasbik**'e değişti; metinlerde Hasbik kullan, Türkçe özel harfli ad önerme.)

Uygulama, şirin bir **3D çizgi film / gündüz gökyüzü** dünyası: yumuşak bulutlar, yeşil tepeler, parlak "şeker" düğmeler ve maskot **Pıtır**. Kullanıcı Türkçe konuşuyor ve Mac'e yeni alıştı; arayüz bir oyuncak kadar kolay olmalı. Yeni her parça bu dünyaya ait görünmeli; "standart web sitesi" görünümü (düz gri düğmeler, ince çizgili tablolar, kurumsal mavi) istemiyoruz.

Bu dosya `kaynak/arayuz.html`'deki gerçek koddan çıkarıldı. Kodla bu dosya çelişirse kod doğrudur; dosyayı güncelle.

## Teknik çerçeve (değişmez)

- **Tek dosya:** `arayuz.html` içinde satır içi CSS + JS + SVG. Framework, Tailwind, shadcn, React, derleme adımı **yok**.
- **İnternetsiz çalışmalı:** CDN'den font, ikon, kütüphane yükleme. Gerekirse kütüphaneyi dosyanın içine göm (küçük ve lisansı uygun olanları: Lucide ikonları ISC, canvas-confetti ISC, lottie-web MIT).
- **Pencere:** pywebview (WebKit), 460×720 açılır, boyutlanabilir (en az 420×640). Düzen esnek: `.kart` ve `.panel` dikey flex; listeler (`.liste`, `.ayar-liste`, `.secenekler`) `flex: 1 1 auto; min-height` ile kalan alanı doldurup kendi içinde kayar. Sabit `max-height` ya da piksel yükseklik kullanma; kart en fazla 560px genişler.
- **Python ile konuşma:** JS → `window.pywebview.api.<fonksiyon>()`; Python → `evaluate_js("fonksiyon(...)")`. Python'dan gelen metinleri `json.dumps` ile geçir, elle tırnak kaçırma yapma.
- **Durumlar:** `body[data-durum]` = `bos`, `araniyor`, `secim`, `indirmeler`, `gecmis`, `ayarlar`, `hata`. Her panel `<section class="panel" id="p-<durum>">`. Yeni ekran = yeni durum + yeni panel + CSS'teki görünürlük listesine ekleme.
- **Karanlık mod yok.** Kullanıcı 2026-11-30'da istemedi. Gökyüzü hep gündüz.

## Renkler

CSS değişkenleri (`:root`), yenilerini buraya ekle; bileşende rastgele hex kullanma:

| Değişken | Değer | Kullanım |
|---|---|---|
| `--gok-ust` / `--gok-alt` | `#8FD3FF` / `#E3F6FF` | Arka plan gradyanı (ortada `#BDE7FF`) |
| `--kart` | `rgba(255,255,255,.78)` | Buzlu cam kart |
| `--yazi` | `#24405E` | Ana yazı (koyu lacivert, asla saf siyah değil) |
| `--yazi-soluk` | `#6A86A3` | İkincil yazı |
| `--turuncu` / `--turuncu-koyu` | `#FF9A2E` / `#D9690B` | Ana eylem (Hadi bakalım!, + Yeni video) |
| `--pembe` `--mor` `--sari` `--yesil` | `#FF7FB0` `#9B7BFF` `#FFD23F` `#4CD58B` | Vurgu, kalite düğmeleri, başarı |

Anlam renkleri: **yeşil** = bitti/başarı, **mor** = "Mac için hazırlanıyor" (dönüştürme), **turuncu** = indiriliyor/ana eylem, **pembe-kırmızı `#D9506F`** = hata. Hata rengi yumuşak tutulur; kırmızı alarm ekranı yok.

## Yazı

- Font: `ui-rounded, "SF Pro Rounded", system-ui` (yuvarlak Mac fontu). Başka font ekleme.
- Ağırlıklar kalın: başlık/düğme 800–900, gövde 700. İnce (300–400) yazı kullanma.
- Ölçek: ana başlık 30px (beyaz + mavi gölge `0 3px 0 #3E9AD8`), balon başlık 17px/800, normal 13–15px, küçük bilgi 11–12.5px.

## Bileşenler (önce var olanı kullan)

- **`.kart`**: buzlu cam, `border-radius: 30px`, içte üst beyaz çizgi + alt mavi gölge, dışta yumuşak mavi gölge. Ekranın ana kabı; iç içe kart koyma.
- **`.btn` (şeker düğme)**: gradyan `--r1 → --r2`, altında `0 5px 0 var(--golge)` "kalınlık", üstte parlama (`::after`), basınca `translateY(4px)` ile içeri göçer. Renk varyantları: varsayılan turuncu, `.mavi`, `.yesil`, `.beyaz`; boyut: `.kucuk`, `.genis`. Yeni renk gerekirse aynı üç değişkenle (`--r1 --r2 --golge`) tanımla.
- **`.secenek`**: kalite karoları, 3 sütun, ilk üçü `renk0/1/2` (sarı, pembe, mor), ses `.ses` (yeşil). İçinde `<b>` büyük ad, `<small>` ayrıntı, `<i>` tahmini boyut. Belirirken `patla` animasyonu, sırayla `animationDelay: i*0.05s`.
- **`.satir`**: indirme/geçmiş listesi satırı: küçük kapak (62×40), ad, ince ilerleme rayı (`.mini-ray`/`.mini-dolgu`, şeritli), alt bilgi, sağda yuvarlak `.satir-btn` (32px). Satır durumu `data-durum` ile renklenir.
- **`.ust-dugme`**: sol/sağ üst köşe hap düğmeler (Geçmiş, İndirmeler + `.rozet` sayaç).
- **`.tost`**: alttan kayan kısa bilgi, `ipucuGoster(metin)` ile; 7 sn'de kaybolur.
- **`.perde`**: onay penceresi (ör. kapatma uyarısı). Tarayıcı `alert/confirm` **asla** kullanma; pywebview'de pencereyi kilitler.
- **`.mod-anahtar`**: giriş ekranındaki Video/Müzik anahtarı (kayan şeker; Müzik'te yeşil). `body.muzik` ile: "Müziği indir!" yeşil düğme, Pıtır'da pembe `#kulaklik`, boşta hafif sallanma, seçince `notaSac()`. Seçim `ayar.mod` olarak kaydedilir.
- **`.perde.tanitim`**: ilk açılış turu (adım başına renkli yuvarlak Lucide ikonu, başlık, Pıtır'ın sesiyle kısa metin, isteğe bağlı eylem düğmeleri, nokta göstergesi, Atla/Geri + İleri). Yeni bir özellik eklenince turdaki "küçük sırlar" listesine eklemeyi düşün.
- **`.alt-dugme`**: sol alttaki "Ayarlar" hapı (üst köşeler başlıkla çakıştığı için oraya yeni düğme koyma).
- **Ayarlar parçaları:** `.ayar` (beyaz kutu), `.cip` (seçilebilir hap; seçili olan `aria-pressed="true"` → turuncu), `.anahtar` (checkbox'tan yapılmış yeşil aç/kapa düğmesi), `.kaydedildi` (kısa "Kaydedildi ✓").
- **`.kirp`**: iki tutamaçlı kırpma çubuğu (üst üste iki `input[type=range]`, sadece tutamaçlar tıklanır; seçili aralık `.kirp-secili`).
- **`#oto-perde`** (`.perde`): otomatik müzikte kopyalanan çalma listesi için "Hepsini indir / Vazgeç" sorusu. `body.oto`: giriş ekranının alt yazısı "Otomatik müzik açık" olur. `.satir.gidiyor`: biten otomatik şarkı sağa kayıp kaybolur (`isKaldir(no)`).
- **`.birak`**: sürükle-bırak sırasında `body.surukle` ile çıkan kesik çizgili perde.
- **Satır düğmeleri:** sırayla `.paylas` (bitti), `.durdur` (duraklat/devam, sarı), `.ana` (iptal ✕ / klasör / tekrar).

## Hareket

- İmza eğri: **`cubic-bezier(.2,1.4,.4,1)`** (hafif yaylanan "boing"). Panel girişi `belir` (.35–.45s), karo girişi `patla` (.5s, eğri `.2,1.6,.4,1`).
- Basma hissi: `transform .08s`. Hover'da sadece `filter: brightness(1.06)`.
- Kutlama: `konfeti()` + `body.kutlama` (maskot zıplar). Sadece gerçekten bir iş bitince.
- Hareket abartılmaz: aynı anda ekranda tek bir "gösteri" olsun.

## Maskot: Pıtır

- **Özgün karakter.** Film/çizgi film karakterlerini (Sid, Scrat, Buz Devri, Yukarı Bak…), logolarını ya da tanınır görsel öğelerini kopyalama; kullanıcı istese bile. Yeni maskot adayları için: https://claude.ai/artifact/XEuYmhNQnZp7w11kWVvWNF (Mışıl, Pofuduk, Kartopu; seçim bekleniyor).
- SVG `viewBox="0 0 200 200"`, `.maskot-alan` içinde (normalde 230×220, liste ekranlarında 130×124'e küçülür).
- **Değiştirirken bu id/class'ları koru**, çünkü CSS ve JS bunlara bağlı: `#govde` (nefes/zıplama), `#golge`, `#anten-top`, `#sag-kol` (el sallama), `#gozbebekleri` (fareyi izler; `bakis(x,y)` bu grubu en fazla 6×5 birim kaydırır), `.goz-kapak` (göz kırpma), `#yanaklar`, `.agiz` + `#agiz-gulus` / `#agiz-o` / `#agiz-kahkaha` / `#agiz-uzgun`, `#ter`.
- Ruh hali duruma bağlı: boşta gülümser · ararken "o" ağız + etrafa bakar · inerken "o" ağız + zıplar (`body.mesgul`) · bitince kahkaha + kutlama · hatada üzgün, ter damlası, sallanır.
- Kısa hareketler `kisaSure(sinif, ms)` ile body sınıfı: `salla` (el sallama; açılışta ve boşta ara sıra), `ziplat`, `anten-don`, `heyecan` (link gelince, "o" ağız), `kikir` (Pıtır'a tıklayınca, kahkaha + `yildizSac()`), `uykulu` (1 dk fare oynamazsa; yarı kapalı göz + `#zzz`; fare oynayınca uyanır). Boşta aynı anda tek hareket.
- Çizim tarzı: radyal gradyanlarla yumuşak 3D, beyaz parlama lekeleri, koyu lacivert (`#163A5C`) çizgiler; sert siyah kontur yok.

## Metin (Türkçe, sıcak, kısa)

- Pıtır'ın sesiyle, samimi ve sevinçli: "Hadi bakalım!", "Videoya bakıyorum…", "Yaşasın, video hazır! 🎉", "Eyvah, bir şeyler ters gitti."
- Teknik terim yok: "format/codec/bitrate" yerine "kalite", "Mac için hazırlanıyor", "~275 MB". Hata mesajı ne olduğunu ve ne yapılacağını söyler, özür dilemez.
- Süre ve boyut yuvarlanır ("~15 sn kaldı", "~2,6 GB"); ondalıkta virgül.
- Emoji ölçülü: başlıkta en fazla bir tane. **Düğme ikonları Lucide** (gömülü, `IKON` tablosu + `ikon(ad, boyut)`; HTML'de `<span data-ikon="history" data-boyut="15"></span>` açılışta SVG'ye çevrilir). Gerekli ikon tabloda yoksa lucide-static'ten aynı sürümü (1.84.0) ekle; emoji düğme ikonu kullanma.

## Erişilebilirlik ve sağlamlık

- Her düğme gerçek `<button>`; ikon-düğmelere `title` (ve gerekirse `aria-label`). Durum mesajlarına `role="status"`.
- Uzun başlık taşmaz: tek satırda `text-overflow: ellipsis`, `title` ile tamamı.
- Liste boşsa tasarlanmış bir boş durum yazısı göster ("Henüz bir şey indirmedin").

## Test (her arayüz değişikliğinden sonra)

1. Pencereyi bir test betiğinden aç (`sys.path.insert(0, "kaynak")`, `import app`; `webview.create_window(..., width=460, height=720)`), **öne getir** (`AppKit.NSApplication.sharedApplication().activateIgnoringOtherApps_(True)`; arkada kalan pencerede WebKit animasyonları donar ve ekran boş/yarım görünür), ekranı `evaluate_js` ile sür (`$('link').value='...'; $('ara').click()`). JS hatalarını yakalamak için `<script>`'in başına `window.onerror` ile bir dizi ekle.
2. Pencereyi `Quartz.CGWindowListCopyWindowInfo` ile PID'den bul, `screencapture -x -o -l <pencere_no>` ile çek ve **resme bak**.
3. Testte `secimli_indir.OUT` ve `app.GECMIS` geçici klasöre çevrilir; kullanıcının İndirilenler'i kirletilmez. Panoya dokunacaksan önce yedekle, sonra geri koy.
4. Ekran görüntüsünde kişisel bilgi (sohbet listesi vb.) çıkarsa işin bitince dosyayı sil.

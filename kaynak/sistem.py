"""İşletim sistemine özel küçük işler tek yerde: Mac (darwin) ve Windows (win32).

Uygulamanın geri kalanı "dosyayı klasörde göster", "panoyu oku", "dikkat çek" gibi işleri buradan çağırır;
Mac'e özel PyObjC kodları (menü, paylaş, Dock rozeti…) app.py'de `MAC` kontrolüyle ayrılmıştır.
"""
import os
import subprocess
import sys

MAC = sys.platform == "darwin"
WINDOWS = sys.platform == "win32"

if WINDOWS:
    import ctypes
    from ctypes import wintypes

    # Pencereli (konsolsuz) uygulamada her alt süreç (ffmpeg, deno…) kendi siyah konsol penceresini açmasın
    _CREATE_NO_WINDOW = 0x08000000
    _asil_popen_init = subprocess.Popen.__init__

    def _sessiz_popen_init(self, *a, **k):
        if not k.get("creationflags"):
            k["creationflags"] = _CREATE_NO_WINDOW
        _asil_popen_init(self, *a, **k)

    subprocess.Popen.__init__ = _sessiz_popen_init


def destek_klasoru(ad):
    """Ayarların, geçmişin ve güncellemelerin durduğu klasör."""
    if MAC:
        return os.path.expanduser(f"~/Library/Application Support/{ad}")
    if WINDOWS:
        return os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~\\AppData\\Roaming"), ad)
    return os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"), ad)


def indirilenler():
    """Kullanıcının İndirilenler klasörü (Windows'ta taşınmış olabilir: kayıt defterinden okunur)."""
    if WINDOWS:
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Explorer\Shell Folders") as k:
                yol = winreg.QueryValueEx(k, "{374DE290-123F-4565-9164-39C4925E467B}")[0]
                if yol and os.path.isdir(yol):
                    return yol
        except OSError:
            pass
    return os.path.join(os.path.expanduser("~"), "Downloads")


def goster(yol):
    """Dosyayı klasöründe seçili göster (Mac: Finder, Windows: Dosya Gezgini)."""
    if not yol or not os.path.exists(yol):
        return
    if MAC:
        subprocess.Popen(["open", "-R", yol])
    elif WINDOWS:
        subprocess.Popen(f'explorer /select,"{os.path.normpath(yol)}"')
    else:
        ac(os.path.dirname(yol))


def ac(yol):
    """Dosya, klasör ya da web adresini varsayılan programla aç."""
    if MAC:
        subprocess.Popen(["open", yol])
    elif WINDOWS:
        os.startfile(yol)
    else:
        subprocess.Popen(["xdg-open", yol])


# ---------- pano ----------

def pano_oku():
    try:
        if MAC:
            return subprocess.run(["pbpaste"], capture_output=True, text=True, timeout=3).stdout
        if WINDOWS:
            return _win_pano_oku()
    except Exception as e:
        print("[pano] okunamadı:", e, flush=True)
    return ""


def pano_sayaci():
    """Her kopyalamada değişen sayı. Panonun içini okumaz: "yeni bir şey kopyalandı mı?" sorusunun ucuz cevabı."""
    if MAC:
        import AppKit
        return AppKit.NSPasteboard.generalPasteboard().changeCount()
    if WINDOWS:
        return _u32.GetClipboardSequenceNumber()
    return None


def pano_gizli_mi():
    """Parola programları kopyaladıklarını "gizli" diye işaretler: onlara hiç bakılmaz."""
    if not MAC:
        return False
    import AppKit
    turler = AppKit.NSPasteboard.generalPasteboard().types() or []
    return any(t in turler for t in ("org.nspasteboard.ConcealedType", "org.nspasteboard.TransientType"))


def pano_yaz(metin):
    try:
        if MAC:
            subprocess.run(["pbcopy"], input=metin, text=True, timeout=3)
            return True
        if WINDOWS:
            return _win_pano_yaz(metin)
    except Exception as e:
        print("[pano] yazılamadı:", e, flush=True)
    return False


if WINDOWS:
    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _u32 = ctypes.WinDLL("user32", use_last_error=True)
    _k32.GlobalLock.restype = ctypes.c_void_p
    _k32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    _k32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    _k32.GlobalAlloc.restype = wintypes.HGLOBAL
    _k32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    _u32.OpenClipboard.argtypes = [wintypes.HWND]
    _u32.GetClipboardData.restype = wintypes.HANDLE
    _u32.GetClipboardData.argtypes = [wintypes.UINT]
    _u32.SetClipboardData.restype = wintypes.HANDLE
    _u32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    _u32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    _u32.ScreenToClient.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
    _u32.FlashWindowEx.argtypes = [ctypes.c_void_p]
    try:
        _u32.GetDpiForWindow.argtypes = [wintypes.HWND]
    except AttributeError:
        pass
    _CF_UNICODETEXT = 13

    def _win_pano_oku():
        if not _u32.OpenClipboard(None):
            return ""
        try:
            veri = _u32.GetClipboardData(_CF_UNICODETEXT)
            if not veri:
                return ""
            p = _k32.GlobalLock(veri)
            try:
                return ctypes.wstring_at(p) if p else ""
            finally:
                _k32.GlobalUnlock(veri)
        finally:
            _u32.CloseClipboard()

    def _win_pano_yaz(metin):
        veri = (metin + "\0").encode("utf-16-le")
        h = _k32.GlobalAlloc(0x0002, len(veri))  # GMEM_MOVEABLE
        p = _k32.GlobalLock(h)
        ctypes.memmove(p, veri, len(veri))
        _k32.GlobalUnlock(h)
        if not _u32.OpenClipboard(None):
            return False
        try:
            _u32.EmptyClipboard()
            return bool(_u32.SetClipboardData(_CF_UNICODETEXT, h))
        finally:
            _u32.CloseClipboard()


# ---------- Windows penceresi ----------

def win_hwnd(pencere):
    """pywebview penceresinin Windows tutamacı (WinForms Form.Handle)."""
    try:
        return int(pencere.native.Handle.ToInt64())
    except Exception:
        return None


def win_fare(hwnd):
    """Farenin pencereye göre yeri, CSS pikseli olarak (ekranın her yerinde; Pıtır'ın gözleri için)."""
    nokta = wintypes.POINT()
    if not _u32.GetCursorPos(ctypes.byref(nokta)) or not _u32.ScreenToClient(hwnd, ctypes.byref(nokta)):
        return None
    try:
        olcek = _u32.GetDpiForWindow(hwnd) / 96 or 1
    except Exception:
        olcek = 1
    return round(nokta.x / olcek), round(nokta.y / olcek)


def win_dikkat_cek(hwnd):
    """Görev çubuğundaki Hasbik düğmesi, kullanıcı pencereye dönene kadar turuncu yanıp söner (Dock zıplamasının karşılığı)."""
    class FLASHWINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("hwnd", wintypes.HWND), ("dwFlags", wintypes.DWORD),
                    ("uCount", wintypes.UINT), ("dwTimeout", wintypes.DWORD)]
    bilgi = FLASHWINFO(ctypes.sizeof(FLASHWINFO), hwnd, 0x00000002 | 0x0000000C, 0, 0)  # FLASHW_TRAY | FLASHW_TIMERNOFG
    _u32.FlashWindowEx(ctypes.byref(bilgi))


def win_kimlik_ver():
    """Görev çubuğunda Python değil Hasbik olarak gruplansın (simgesi ve adıyla)."""
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Hasbik.Hasbik")
    except Exception:
        pass


def win_simge_ver(pencere, ico_yolu):
    """Pencerenin ve görev çubuğunun simgesini Pıtır yap (yoksa Python simgesi görünür)."""
    if not os.path.exists(ico_yolu):
        return
    try:
        import clr  # pythonnet: pywebview Windows'ta WinForms ile çalışıyor
        clr.AddReference("System.Drawing")
        from System.Drawing import Icon
        form = pencere.native
        simge = Icon(ico_yolu)
        form.Invoke(__import__("System").Action(lambda: setattr(form, "Icon", simge)))
    except Exception as e:
        print("[simge]", e, flush=True)


def win_bildirim(baslik, mesaj):
    """Windows bildirimi (sağ alttan). Kayıtlı bir uygulama kimliğimiz olmadığı için PowerShell adıyla görünür."""
    def x(s):
        return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                .replace('"', "&quot;").replace("'", "&apos;"))
    betik = (
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null;"
        "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] > $null;"
        "$x = New-Object Windows.Data.Xml.Dom.XmlDocument;"
        f"$x.LoadXml('<toast><visual><binding template=\"ToastGeneric\"><text>{x(baslik)}</text><text>{x(mesaj)}</text></binding></visual></toast>');"
        "$id = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe';"
        "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($id).Show("
        "[Windows.UI.Notifications.ToastNotification]::new($x))"
    )
    subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", betik])

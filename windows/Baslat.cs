// Hasbik.exe: çift tıklanınca paketin içindeki Python ile Hasbik'i başlatan küçük program.
// Derleme (Windows'ta hazır gelen .NET Framework derleyicisiyle, bkz. paketle.ps1):
//   csc /target:winexe /win32icon:hasbik.ico /out:Hasbik.exe /r:System.Windows.Forms.dll Baslat.cs
using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

[assembly: System.Reflection.AssemblyTitle("Hasbik")]
[assembly: System.Reflection.AssemblyProduct("Hasbik")]

class Baslat
{
    [STAThread]
    static void Main(string[] args)
    {
        string kok = AppDomain.CurrentDomain.BaseDirectory;
        string python = Path.Combine(Path.Combine(kok, "python"), "pythonw.exe");
        string uygulama = Path.Combine(Path.Combine(kok, "app"), "app.py");
        if (!File.Exists(python) || !File.Exists(uygulama))
        {
            MessageBox.Show(
                "Hasbik'in dosyaları bulunamadı.\n\n" +
                "Zip'in içinden çalıştırıyor olabilirsin: önce zip dosyasına sağ tıklayıp " +
                "\"Tümünü ayıkla\" de, sonra çıkan Hasbik klasöründeki Hasbik'e çift tıkla.",
                "Hasbik", MessageBoxButtons.OK, MessageBoxIcon.Information);
            return;
        }
        var bilgi = new ProcessStartInfo(python, "\"" + uygulama + "\"");
        bilgi.WorkingDirectory = Path.Combine(kok, "app");
        bilgi.UseShellExecute = false;
        Process.Start(bilgi);
    }
}

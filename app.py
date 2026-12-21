"""Hasbik'in kapısı: Hasbik.app bu dosyayı arar, asıl uygulama kaynak/app.py'dedir.

Neden burada: Hasbik.app'in içindeki başlatıcı proje klasöründe "app.py" çalıştırır. Onu değiştirmek
uygulamanın imzasını, dolayısıyla macOS'un verdiği Tam Disk Erişimi iznini düşürür. Bu dosyayı taşıma/silme.
"""
import os
import runpy
import sys

if __name__ == "__main__":
    KAYNAK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "kaynak")
    sys.path[0] = KAYNAK
    runpy.run_path(os.path.join(KAYNAK, "app.py"), run_name="__main__")

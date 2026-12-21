#!/bin/bash
# Çift tıklayınca uygulamayı paketler (paketle.sh'yi çalıştırır, çıktıyı paketle.log'a da yazar).
cd "$(dirname "$0")"
bash ./paketle.sh 2>&1 | tee paketle.log
echo; echo "Bu pencereyi kapatabilirsin."

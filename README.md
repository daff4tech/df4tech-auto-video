# DF4TECH Auto Video — MP4 → ESP32-C3 + ST7735 (160×128)

Satu MP4 masuk → 140 frame MJPEG @ 20 FPS (7 detik) → disimpan di flash internal → diputar tanpa PC/WiFi/microSD.

## Jalur A — PC/Laptop (disarankan, otomatis penuh, LittleFS)
Butuh: Python 3.9+, FFmpeg, `pip install pillow pyserial platformio`.
```
python run.py video.mp4          # taruh file di input/ atau beri path
```
Otomatis: analisis → crop/letterbox → 140 frame → JPEG (kualitas dicari otomatis agar muat) → kontainer `.dfv`
→ validasi → tes → kompilasi → upload firmware + LittleFS → baca statistik via serial → `reports/`.
Tanpa board terhubung: tetap konversi + validasi + tes, lalu laporan "hardware tidak diuji".
Mengganti video di board yang sudah berisi LittleFS: tambahkan `--replace-video` (tanpa itu upload ditolak).

## Jalur B — Android (Termux + ArduinoDroid)
1. Termux: `pkg install python ffmpeg python-pillow`, salin proyek, jalankan `python run.py video.mp4 --target arduinodroid --no-build --skip-tests`.
2. Hasil: `output/arduinodroid/DF4TechVideo/` (sketch + `video_data.h` berisi video). **Jangan buka `video_data.h` di editor** (±2 MB).
3. ArduinoDroid: install library **Adafruit GFX**, **Adafruit ST7735 and ST7789**, **TJpg_Decoder**; board ESP32-C3 + skema partisi
   "Default 4MB with spiffs (1.2MB APP)"; compile & upload sketch tersebut.
Video disimpan sebagai array `const` di flash program (dibaca langsung dari flash, tidak disalin ke RAM), jadi tidak perlu upload LittleFS.
Batasnya: video harus muat ±640 KB, sehingga kualitas JPEG otomatis lebih rendah daripada jalur A.

## Format kontainer DF4V
Header 36 byte little-endian (magic `DF4V`, versi, ukuran kanvas & frame, fps, jumlah frame, durasi ms, ukuran frame maks, ukuran file, CRC32),
lalu 140 × `[u32 panjang][JPEG baseline]`. Dibaca berurutan, hanya 1 frame dalam RAM.

## Konfigurasi
Semua di `config.json` (pin, rotasi, `init_tab` jika warna/offset layar salah: BLACKTAB/GREENTAB/REDTAB, kecepatan SPI, fit_mode, kualitas JPEG, dll.).
`firmware/include/config.h` dibuat otomatis — jangan diedit.

## Perangkat keras
- TFT 3.3V saja. Pin: SCK=6, MOSI=7, RST=9, DC=10, CS=4. **GPIO9 adalah pin strapping BOOT**: jangan ditahan LOW saat reset/power-on.
- Backlight (BL/LED) sambungkan ke 3.3V jika modul punya pin itu.
- Layar terbalik/bergeser → ubah `rotation` atau `init_tab`.

## Tes
`python -m unittest discover -s tests -t . -v` — video sintetis nyata dari FFmpeg, kontainer yang sengaja dirusak, parser firmware dikompilasi dengan g++.
Validator desktop: `python -m converter.validator output/littlefs/video.dfv --preview p.png --gif p.gif`.

## Status verifikasi (jujur)
Terverifikasi: konversi, kontainer, validasi, tes, parser firmware di host.
**Belum terverifikasi**: kompilasi firmware (PlatformIO/ArduinoDroid tidak ada di lingkungan pembuatan), upload, dan FPS di board.
Angka performa baru ada setelah board menjalankannya: firmware mencetak blok `DF4_STATS` di serial dan `run.py` menyimpannya ke laporan.

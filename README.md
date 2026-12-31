# DF4TECH Auto Video

**Turn one MP4 into a self-playing video on an ESP32-C3 + ST7735 display — no PC, no Wi-Fi, no microSD card.**

![Preview](output/littlefs/preview.gif)

![Platform](https://img.shields.io/badge/platform-ESP32--C3-blue)
![Display](https://img.shields.io/badge/display-ST7735%20160%C3%97128-orange)
![Playback](https://img.shields.io/badge/playback-140%20frames%20%40%2020%20FPS-green)
![Python](https://img.shields.io/badge/converter-Python%203.9%2B-yellow)

DF4TECH Auto Video takes a short MP4, extracts exactly **140 frames at 20 FPS (7 seconds)**,
encodes each frame as a baseline JPEG sized for a 160×128 TFT, packs them into a compact
custom container (`.dfv`), and stores the result in the ESP32-C3's internal flash.
On power-up the board plays the video in a loop, standalone.

Two delivery paths are supported:

| Path | Toolchain | Storage | Best for |
|---|---|---|---|
| **A — PlatformIO (recommended)** | PC/laptop, Python + PlatformIO | LittleFS partition | Fully automatic: convert → validate → test → build → upload → serial stats |
| **B — ArduinoDroid / Arduino IDE** | Android (Termux + ArduinoDroid) or Arduino IDE | Video embedded as a `const` array in program flash | One single upload from a phone, no LittleFS plugin needed |

---

## How it works

```
MP4 ──► analyze ──► crop / letterbox to 160×128 ──► 140 frames @ 20 FPS
    ──► JPEG encode (quality auto-fitted to flash budget)
    ──► DF4V container ──► validate (CRC32, frame table)
    ──► firmware build + upload ──► loop playback on ST7735
```

1. **Analyze** — FFmpeg probes the source (duration, resolution, frame rate).
2. **Fit** — frames are letterboxed (default) or center-cropped to the 160×128 canvas.
   Videos shorter than 7 s hold the last frame; longer ones are trimmed.
3. **Encode** — JPEG quality is searched automatically (90 → 25) until the container fits
   the target flash budget, so you always get the best quality that fits.
4. **Pack** — frames are written into the DF4V container (spec below).
5. **Validate** — the container is re-read and checked (magic, CRC32, frame lengths)
   before anything is flashed.
6. **Play** — the firmware streams one JPEG at a time from flash, decodes it with
   TJpg_Decoder, and pushes it to the ST7735 over SPI at 27 MHz. Only one frame is
   held in RAM at any moment.

## Hardware

| Part | Notes |
|---|---|
| ESP32-C3 Super Mini | 4 MB flash |
| ST7735 TFT, 1.8″, 160×128 | 3.3 V only |
| Wiring | see table below |

| ST7735 pin | ESP32-C3 GPIO |
|---|---|
| SCK | 6 |
| MOSI (SDA) | 7 |
| RST | 9 |
| DC | 10 |
| CS | 4 |
| BL / LED | 3.3 V (if your module exposes it) |
| VCC | 3.3 V |
| GND | GND |

> ⚠️ **GPIO9 is the BOOT strapping pin.** Do not hold it LOW during reset/power-on,
> or the board will enter download mode instead of playing the video.
>
> If the image is shifted or colors look wrong, change `init_tab`
> (`BLACKTAB` / `GREENTAB` / `REDTAB`) or `rotation` in `config.json`.

## Quick start — Path A (PC/laptop, PlatformIO + LittleFS)

Requirements: Python 3.9+, FFmpeg on PATH.

```bash
pip install pillow pyserial platformio
python run.py video.mp4
```

Put the MP4 in `input/` or pass its path. The pipeline runs end to end:
analyze → convert → validate → run tests → compile firmware → upload firmware +
LittleFS image → read playback statistics over serial (115200 baud) → write a report
to `reports/`.

Useful flags:

| Flag | Effect |
|---|---|
| `--target {pio,arduinodroid}` | Delivery path (default `pio`) |
| `--no-build` | Convert and validate only, skip firmware compilation |
| `--no-upload` | Convert, validate, and build — do not flash |
| `--replace-video` | Allow overwriting an existing LittleFS partition on the device (required when swapping the video on an already-flashed board; without it the upload is refused to protect the existing filesystem) |
| `--quality N` | Force a JPEG quality (disables auto-fit) |
| `--preview` | Also write a contact-sheet PNG + animated GIF |
| `--port PORT` | Serial port (default: auto-detect) |
| `--skip-tests` | Skip the test suite |
| `--config PATH` | Use an alternate config file |

With no board connected, conversion, validation, and tests still run and the report
honestly states that hardware was not tested.

## Quick start — Path B (Android: Termux + ArduinoDroid)

1. In Termux: `pkg install python ffmpeg python-pillow`, copy this project over, then run:
   ```bash
   python run.py video.mp4 --target arduinodroid --no-build --skip-tests
   ```
2. The result lands in `output/arduinodroid/DF4TechVideo/` — an Arduino sketch plus
   `video_data.h` containing the video. **Do not open `video_data.h` in an editor**
   (it is ~2 MB of byte arrays).
3. In ArduinoDroid (or Arduino IDE), install the libraries **Adafruit GFX**,
   **Adafruit ST7735 and ST7789**, and **TJpg_Decoder**. Select an ESP32-C3 board with
   the partition scheme **"Default 4MB with spiffs (1.2MB APP)"**, then compile and
   upload the sketch.

The video lives in program flash as a `const` array and is read in place — never copied
to RAM — so a single upload is all it takes, no LittleFS step. The trade-off is a
smaller budget (~640 KB), so JPEG quality is fitted lower than on Path A.

A ready-to-flash sample is already included in `output/arduinodroid/DF4TechVideo/`,
and the matching container + previews are in `output/littlefs/`.

## Configuration

Everything lives in [`config.json`](config.json):

- **hardware** — MCU, pin map, display driver/size/rotation/`init_tab`, SPI clock, flash size
- **video** — max duration, FPS, start offset, `fit_mode` (`letterbox`/`crop`), crop focus, short-video policy
- **jpeg** — quality range for auto-fit, subsampling, optimization
- **storage** — LittleFS partition settings and embedded-mode budgets
- **playback** — late-frame dropping, loop pause, startup delay, stats printing
- **toolchain** — PlatformIO environments, serial port/baud, monitor timeout

`firmware/include/config.h` is generated from `config.json` — do not edit it by hand.

## The DF4V container format

A minimal, stream-friendly format designed for a microcontroller with little RAM:

- **36-byte little-endian header**: magic `DF4V`, format version, canvas size, frame size,
  FPS, frame count, duration (ms), max frame size, total file size, CRC32
- **Frame table**: `frame_count × [u32 length][baseline JPEG]`, read sequentially —
  the player only ever holds one frame in RAM

Validate any container on the desktop:

```bash
python -m converter.validator output/littlefs/video.dfv --preview preview.png --gif preview.gif
```

## Project structure

```
├── run.py                  # One-command pipeline entry point
├── config.json             # All hardware / video / storage settings
├── converter/              # Analyzer, encoder, container writer, validator, codegen
├── tools/                  # Port detection, flash manager, device monitor
├── firmware/               # PlatformIO firmware (src/main.cpp, partitions.csv)
│   └── data/video.dfv      # Sample container for LittleFS upload
├── output/
│   ├── arduinodroid/       # Ready-to-flash Arduino sketch + embedded video
│   └── littlefs/           # Sample container, preview.png, preview.gif
├── reports/                # Conversion/build reports (Markdown + JSON)
└── tests/                  # Python tests + host-compiled firmware parser test
```

## Tests

```bash
python -m unittest discover -s tests -t . -v
```

The suite generates a real synthetic video with FFmpeg, round-trips it through the
converter and container, feeds deliberately corrupted containers to the validator,
and compiles the firmware's DF4V parser on the host with g++ to verify it against
the same files the board will read.

## Verification status

Honest status, so you know exactly what has and has not been proven:

- ✅ **Verified**: MP4 analysis, frame extraction/fitting, JPEG auto-fit, DF4V container
  writing, CRC validation, the full test suite, and the firmware container parser on host.
- ⚠️ **Not yet verified on physical hardware**: firmware compilation in
  PlatformIO/ArduinoDroid in the original build environment, flashing, and the actual
  playback FPS on a real ESP32-C3 + ST7735.

Once a board runs it, the firmware prints a `DF4_STATS` block over serial
(frames played, average FPS, decode time) and `run.py` saves it into `reports/` —
that is where real performance numbers will come from.

## Troubleshooting

| Symptom | Likely cause / fix |
|---|---|
| Board enters download mode on power-up | GPIO9 (RST) held LOW at reset — check wiring/pull-ups |
| Image shifted or colors inverted | Wrong `init_tab` for your panel — try `GREENTAB` / `REDTAB` |
| Image rotated wrong | Adjust `rotation` in `config.json` and regenerate |
| Upload refused when swapping video | Add `--replace-video` (protects existing LittleFS by default) |
| Video looks soft on Path B | Expected: embedded budget is ~640 KB; use Path A for higher quality |
| `ffmpeg` not found | Install FFmpeg and make sure it is on PATH |

## Contributing

Issues and pull requests are welcome. If you test on real hardware, please include
your board/panel variant and the `DF4_STATS` serial output — measured numbers from
real devices are exactly what this project needs most.

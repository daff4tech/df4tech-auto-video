"""Generate firmware/include/config.h from config.json and export video payloads."""
from pathlib import Path

_TAB = {"BLACKTAB": "INITR_BLACKTAB", "GREENTAB": "INITR_GREENTAB", "REDTAB": "INITR_REDTAB",
        "GREENTAB2": "INITR_GREENTAB2", "GREENTAB3": "INITR_GREENTAB3"}


def config_h(cfg, mode):
    p = cfg["hardware"]["pins"]
    d = cfg["hardware"]["display"]
    pb = cfg["playback"]
    return f"""// GENERATED from config.json by converter/codegen.py - edit config.json, not this file.
#pragma once
#define PIN_TFT_SCK   {p['sck']}
#define PIN_TFT_MOSI  {p['mosi']}
#define PIN_TFT_RST   {p['rst']}
#define PIN_TFT_DC    {p['dc']}
#define PIN_TFT_CS    {p['cs']}
#define TFT_INIT_TAB  {_TAB[d['init_tab']]}
#define TFT_ROTATION  {d['rotation']}
#define TFT_SPI_HZ    {d['spi_hz']}UL
#define VIDEO_PATH    "/{cfg['storage']['video_filename']}"
#define SERIAL_BAUD   {cfg['toolchain']['serial_baud']}
#define STARTUP_MS    {pb['startup_ms']}
#define PLAY_DROP_LATE {1 if pb['drop_late_frames'] else 0}
#define PLAY_LOOP_PAUSE_MS {pb['loop_pause_ms']}
#define STATS_EVERY_LOOP {1 if pb['stats_every_loop'] else 0}
// storage mode at generation time: {mode}
"""


def write_config_h(cfg, mode, path):
    Path(path).write_text(config_h(cfg, mode), encoding="utf-8")


def write_video_data_h(container_bytes, path):
    """C array; ESP32-C3 flash is memory-mapped, so const data is read in place (no RAM copy)."""
    n = len(container_bytes)
    with open(path, "w", encoding="ascii") as f:
        f.write("// GENERATED - do not edit. Do not open in a small editor: it is large.\n")
        f.write("#pragma once\n#include <stdint.h>\n")
        f.write(f"const uint32_t video_data_len = {n}u;\n")
        f.write("const uint8_t video_data[] PROGMEM = {\n")
        for i in range(0, n, 32):
            f.write(",".join(str(b) for b in container_bytes[i:i + 32]))
            f.write(",\n" if i + 32 < n else "\n")
        f.write("};\n")

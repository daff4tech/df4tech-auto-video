#define VIDEO_EMBEDDED 1
// DF4TECH auto video player - ESP32-C3 Super Mini + ST7735 160x128
// Streams a DF4V (sequential MJPEG) container from internal flash. Never buffers more than one frame.
#include <Arduino.h>
#include <SPI.h>
#include <Adafruit_GFX.h>
#include <Adafruit_ST7735.h>
#include <TJpg_Decoder.h>

#include "config.h"
#include "video_format.h"

#ifdef VIDEO_EMBEDDED
#include "video_data.h"   // const uint8_t video_data[]; const uint32_t video_data_len;
#else
#include <LittleFS.h>
#endif

static Adafruit_ST7735 tft(&SPI, PIN_TFT_CS, PIN_TFT_DC, PIN_TFT_RST);

// ------------------------------------------------------------------ state
static df4::Header gHdr;
static bool gReady = false;
static bool gFsMounted = false;
static df4::FrameBuffer gBuf;       // LittleFS mode only
static int16_t gX = 0, gY = 0;
static uint32_t gTftUs = 0;         // time spent inside the TFT callback
static char gLastMsg[48] = "";
static uint32_t gLoopNo = 0;

#ifdef VIDEO_EMBEDDED
static uint32_t gPos = 0;
#else
static File gFile;
#endif

// ------------------------------------------------------------------ UI
static void showMessage(const char* l1, const char* l2, uint16_t color) {
  char key[48];
  snprintf(key, sizeof key, "%s|%s", l1, l2);
  Serial.printf("[DF4] %s %s\n", l1, l2);
  if (strcmp(key, gLastMsg) == 0) return;  // do not redraw an unchanged message
  strncpy(gLastMsg, key, sizeof gLastMsg - 1);
  tft.fillScreen(ST77XX_BLACK);
  tft.setTextWrap(true);
  tft.setTextColor(color);
  tft.setTextSize(1);
  tft.setCursor(4, 10);
  tft.println(l1);
  tft.setTextColor(ST77XX_WHITE);
  tft.setCursor(4, 30);
  tft.println(l2);
}

static bool tftOutput(int16_t x, int16_t y, uint16_t w, uint16_t h, uint16_t* bitmap) {
  if (y >= tft.height()) return false;
  uint32_t t = micros();
  tft.drawRGBBitmap(x, y, bitmap, w, h);
  gTftUs += micros() - t;
  return true;
}

// ------------------------------------------------------------------ source abstraction
// plain integers, not an enum: the Arduino preprocessor emits function prototypes
// before any type defined in this file, so no custom types in signatures.
#define FR_OK  0
#define FR_END 1
#define FR_BAD 2

static bool srcRewind() {
#ifdef VIDEO_EMBEDDED
  gPos = df4::HEADER_SIZE;
  return true;
#else
  return gFile.seek(df4::HEADER_SIZE);
#endif
}

// Returns next frame record. skip=true only advances. data/len are valid on FR_OK && !skip.
static uint8_t srcFrame(const uint8_t** data, uint32_t* len, bool skip) {
#ifdef VIDEO_EMBEDDED
  if (gPos == video_data_len) return FR_END;
  if (video_data_len - gPos < 4) return FR_BAD;
  uint32_t n = df4::rd32(video_data + gPos);
  if (!df4::validFrameLen(n, gHdr, video_data_len - gPos - 4)) return FR_BAD;
  *data = video_data + gPos + 4;
  *len = n;
  gPos += 4 + n;
  return FR_OK;
#else
  uint32_t pos = gFile.position(), size = gFile.size();
  if (pos == size) return FR_END;
  uint8_t lb[4];
  if (size - pos < 4 || gFile.read(lb, 4) != 4) return FR_BAD;
  uint32_t n = df4::rd32(lb);
  if (!df4::validFrameLen(n, gHdr, size - pos - 4)) return FR_BAD;
  *len = n;
  if (skip) return gFile.seek(pos + 4 + n) ? FR_OK : FR_BAD;
  if (gFile.read(gBuf.p, n) != (int)n) return FR_BAD;
  *data = gBuf.p;
  return FR_OK;
#endif
}

// ------------------------------------------------------------------ init
static bool openVideo() {
  uint8_t hb[df4::HEADER_SIZE];
  uint32_t actual;
#ifdef VIDEO_EMBEDDED
  if (video_data_len < df4::HEADER_SIZE) { showMessage("VIDEO ERROR", "embedded data too short", ST77XX_RED); return false; }
  memcpy(hb, video_data, sizeof hb);
  actual = video_data_len;
#else
  if (!gFsMounted) {
    if (!LittleFS.begin(false)) {  // false: NEVER format automatically
      showMessage("FILESYSTEM ERROR", "LittleFS mount failed (upload FS image)", ST77XX_RED);
      return false;
    }
    gFsMounted = true;
  }
  if (gFile) gFile.close();
  gFile = LittleFS.open(VIDEO_PATH, "r");
  if (!gFile) { showMessage("NO VIDEO FILE", VIDEO_PATH, ST77XX_RED); return false; }
  if (gFile.read(hb, sizeof hb) != (int)sizeof hb) { showMessage("VIDEO ERROR", "cannot read header", ST77XX_RED); gFile.close(); return false; }
  actual = gFile.size();
#endif
  df4::Err e = df4::parseHeader(hb, sizeof hb, actual, gHdr);
  if (e != df4::OK) { showMessage("VIDEO HEADER ERROR", df4::errName(e), ST77XX_RED); return false; }
  if (gHdr.canvasW != tft.width() || gHdr.canvasH != tft.height()) {
    char m[40];
    snprintf(m, sizeof m, "video %ux%u, TFT %dx%d", gHdr.canvasW, gHdr.canvasH, tft.width(), tft.height());
    showMessage("SIZE MISMATCH", m, ST77XX_RED);
    return false;
  }
#ifndef VIDEO_EMBEDDED
  if (!gBuf.p && !gBuf.init(gHdr.maxFrameSize, malloc)) {
    char m[40];
    snprintf(m, sizeof m, "need %lu bytes", (unsigned long)gHdr.maxFrameSize);
    showMessage("OUT OF MEMORY", m, ST77XX_RED);
    return false;
  }
  if (gBuf.cap < gHdr.maxFrameSize) { showMessage("VIDEO CHANGED", "reboot required", ST77XX_RED); return false; }
#endif
  df4::placement(gHdr, &gX, &gY);
  return srcRewind();
}

void setup() {
  Serial.begin(SERIAL_BAUD);
  SPI.begin(PIN_TFT_SCK, -1, PIN_TFT_MOSI, PIN_TFT_CS);  // custom pins, before the library's begin()
  tft.initR(TFT_INIT_TAB);
  tft.setSPISpeed(TFT_SPI_HZ);
  tft.setRotation(TFT_ROTATION);
  tft.fillScreen(ST77XX_BLACK);
  TJpgDec.setJpgScale(1);
  TJpgDec.setSwapBytes(false);
  TJpgDec.setCallback(tftOutput);
  showMessage("DF4TECH VIDEO", "starting...", ST77XX_WHITE);
  uint32_t t = millis();
  while (!Serial && millis() - t < STARTUP_MS) delay(10);
  Serial.printf("[DF4] boot, heap free=%u maxblock=%u\n", ESP.getFreeHeap(), ESP.getMaxAllocHeap());
}

// ------------------------------------------------------------------ playback
static void waitUntil(uint32_t due) {
  while ((int32_t)(due - micros()) > 2000) delay(1);
  while ((int32_t)(due - micros()) > 0) { /* short busy wait for sub-ms accuracy */ }
}

static void playOnce() {
  const uint32_t interval = 1000000UL / gHdr.fps;
  uint32_t shown = 0, late = 0, dropped = 0, corrupt = 0;
  uint64_t readUs = 0, decodeUs = 0, tftUs = 0, workUs = 0;
  uint32_t maxWork = 0, maxGap = 0;
  uint32_t minHeap = ESP.getFreeHeap();
  bool fatal = false;

  tft.fillScreen(ST77XX_BLACK);  // clears letterbox bars (they are never redrawn)
  if (!srcRewind()) { gReady = false; return; }

  uint32_t t0 = micros(), lastPresent = t0;
  uint32_t i = 0;
  while (i < gHdr.frameCount) {
    waitUntil(t0 + i * interval);
    uint32_t tw = micros();
    const uint8_t* d = nullptr;
    uint32_t n = 0;
    uint8_t st = srcFrame(&d, &n, false);
    uint32_t tr = micros();
    if (st != FR_OK) { corrupt++; fatal = true; showMessage("CORRUPT VIDEO", "bad frame record", ST77XX_RED); break; }
    readUs += tr - tw;

    if (!df4::looksLikeJpeg(d, n)) {
      corrupt++;
    } else {
      gTftUs = 0;
      uint32_t td = micros();
      JRESULT jr = TJpgDec.drawJpg(gX, gY, d, n);
      uint32_t te = micros();
      if (jr != JDR_OK) corrupt++;
      else { shown++; decodeUs += (te - td) - gTftUs; tftUs += gTftUs; }
    }
    uint32_t end = micros();
    uint32_t work = end - tw;
    workUs += work;
    if (work > maxWork) maxWork = work;
    uint32_t gap = end - lastPresent;
    if (i > 0 && gap > maxGap) maxGap = gap;
    lastPresent = end;
    uint32_t fh = ESP.getFreeHeap();
    if (fh < minHeap) minHeap = fh;
    i++;

    if ((int32_t)(end - (t0 + i * interval)) > 0) {  // finished after next frame's due time
      late++;
#if PLAY_DROP_LATE
      while (i < gHdr.frameCount && (int32_t)(micros() - (t0 + (i + 1) * interval)) >= 0) {
        const uint8_t* dd; uint32_t nn;
        if (srcFrame(&dd, &nn, true) != FR_OK) { fatal = true; break; }
        dropped++; i++;
      }
      if (fatal) { corrupt++; break; }
#endif
    }
  }
  uint32_t elapsed = micros() - t0;

  if (!fatal) {  // container must end exactly after the last frame
    const uint8_t* dd; uint32_t nn;
    if (srcFrame(&dd, &nn, true) != FR_END) { corrupt++; Serial.println("[DF4] warning: data after last frame"); }
  }
  gLoopNo++;
  if (gLoopNo == 1 || STATS_EVERY_LOOP) {
    uint32_t done = shown ? shown : 1;
    Serial.println("DF4_STATS_BEGIN");
    Serial.printf("DF4_STATS loop=%u frames_expected=%u frames_shown=%u late=%u dropped=%u corrupt=%u\n",
                  (unsigned)gLoopNo, gHdr.frameCount, shown, late, dropped, corrupt);
    Serial.printf("DF4_STATS elapsed_ms=%u target_ms=%u avg_fps_x100=%u min_fps_x100=%u\n", elapsed / 1000,
                  gHdr.durationMs, (unsigned)((uint64_t)shown * 100000000ULL / (elapsed ? elapsed : 1)),
                  maxGap ? (unsigned)(100000000ULL / maxGap) : 0);
    Serial.printf("DF4_STATS avg_read_us=%u avg_decode_us=%u avg_tft_us=%u avg_work_us=%u max_work_us=%u max_gap_us=%u\n",
                  (unsigned)(readUs / done), (unsigned)(decodeUs / done), (unsigned)(tftUs / done),
                  (unsigned)(workUs / done), maxWork, maxGap);
    Serial.printf("DF4_STATS heap_free=%u heap_min_in_loop=%u heap_min_ever=%u heap_max_block=%u\n",
                  ESP.getFreeHeap(), minHeap, ESP.getMinFreeHeap(), ESP.getMaxAllocHeap());
    Serial.println("DF4_STATS_END");
  }
  if (fatal) { delay(3000); gReady = false; }
  else if (PLAY_LOOP_PAUSE_MS) delay(PLAY_LOOP_PAUSE_MS);
}

void loop() {
  if (!gReady) {
    gReady = openVideo();
    if (!gReady) { delay(3000); return; }  // keep showing the error, retry (never formats anything)
    Serial.printf("[DF4] video ok: %ux%u in %ux%u canvas, %u frames @ %u fps, max frame %lu B\n", gHdr.frameW,
                  gHdr.frameH, gHdr.canvasW, gHdr.canvasH, gHdr.frameCount, gHdr.fps, (unsigned long)gHdr.maxFrameSize);
    gLastMsg[0] = 0;
  }
  playOnce();
}

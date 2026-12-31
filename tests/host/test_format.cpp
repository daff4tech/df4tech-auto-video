// Host-side test of the exact parser used by the firmware (include/video_format.h).
// usage: test_format <container.dfv> ; prints one result line per check; exit 0 if all pass.
#include <cstdio>
#include <cstdlib>
#include <vector>
#include "../../firmware/include/video_format.h"

static int fails = 0;
#define CHECK(c, msg) do { if (!(c)) { printf("FAIL: %s\n", msg); fails++; } else printf("ok: %s\n", msg); } while (0)

static void* failAlloc(size_t) { return nullptr; }
static void noFree(void*) {}

int main(int argc, char** argv) {
  if (argc < 2) return 2;
  FILE* f = fopen(argv[1], "rb");
  if (!f) { printf("cannot open\n"); return 2; }
  std::vector<uint8_t> d;
  uint8_t tmp[4096]; size_t n;
  while ((n = fread(tmp, 1, sizeof tmp, f)) > 0) d.insert(d.end(), tmp, tmp + n);
  fclose(f);

  df4::Header h;
  df4::Err e = df4::parseHeader(d.data(), d.size(), (uint32_t)d.size(), h);
  printf("header: %s\n", df4::errName(e));
  CHECK(e == df4::OK, "valid header parses");
  if (e == df4::OK) {
    uint32_t pos = df4::HEADER_SIZE, frames = 0; bool bad = false;
    while (pos < d.size() && frames < h.frameCount) {
      if (d.size() - pos < 4) { bad = true; break; }
      uint32_t len = df4::rd32(&d[pos]);
      if (!df4::validFrameLen(len, h, (uint32_t)d.size() - pos - 4)) { bad = true; break; }
      if (!df4::looksLikeJpeg(&d[pos + 4], len)) { bad = true; break; }
      pos += 4 + len; frames++;
    }
    CHECK(!bad && frames == h.frameCount && pos == d.size(), "all frame records walk cleanly to end of file");
    int16_t x, y; df4::placement(h, &x, &y);
    CHECK(x >= 0 && y >= 0 && x + h.frameW <= h.canvasW && y + h.frameH <= h.canvasH, "placement inside canvas");
    printf("info: %ux%u frame in %ux%u canvas, %u frames, %u fps, max frame %u\n", h.frameW, h.frameH,
           h.canvasW, h.canvasH, h.frameCount, h.fps, h.maxFrameSize);

    std::vector<uint8_t> c = d; c[20] ^= 0x55;  // flip a header byte -> CRC must catch it
    CHECK(df4::parseHeader(c.data(), c.size(), (uint32_t)c.size(), h) == df4::BAD_CRC, "corrupted header byte -> BAD_CRC");
    c = d; c[0] = 'X';
    CHECK(df4::parseHeader(c.data(), c.size(), (uint32_t)c.size(), h) == df4::BAD_MAGIC, "bad magic rejected");
    CHECK(df4::parseHeader(d.data(), 10, 10, h) == df4::TOO_SHORT, "truncated header rejected");
    CHECK(df4::parseHeader(d.data(), d.size(), (uint32_t)d.size() - 7, h) == df4::SIZE_MISMATCH, "truncated file -> SIZE_MISMATCH");
    df4::parseHeader(d.data(), d.size(), (uint32_t)d.size(), h);
    CHECK(!df4::validFrameLen(h.maxFrameSize + 1, h, 1u << 30), "oversize frame length rejected");
    CHECK(!df4::validFrameLen(0, h, 100), "zero frame length rejected");
    CHECK(!df4::validFrameLen(500, h, 100), "length beyond remaining bytes rejected");
  }

  df4::FrameBuffer fb;
  CHECK(!fb.init(4096, failAlloc) && fb.p == nullptr && fb.cap == 0, "allocation failure is reported, no dangling state");
  CHECK(fb.init(4096, malloc) && fb.cap == 4096, "allocation success");
  CHECK(!fb.init(4096, malloc), "second init refused (no re-allocation / fragmentation)");
  fb.release(free);
  (void)noFree;
  CHECK(df4::crc32((const uint8_t*)"123456789", 9) == 0xCBF43926u, "CRC32 matches the standard check value");
  printf(fails ? "RESULT FAIL\n" : "RESULT PASS\n");
  return fails ? 1 : 0;
}

// DF4V container parsing - pure C++ (no Arduino dependencies) so it is unit-tested on the host.
#pragma once
#include <stddef.h>
#include <stdint.h>

namespace df4 {

static const uint16_t VERSION = 1;
static const uint16_t HEADER_SIZE = 36;
static const uint32_t MAX_SANE_FRAME = 256u * 1024u;

struct Header {
  uint16_t version, canvasW, canvasH, frameW, frameH, fps, frameCount;
  uint32_t durationMs, maxFrameSize, totalSize;
};

enum Err : uint8_t {
  OK = 0, TOO_SHORT, BAD_MAGIC, BAD_CRC, BAD_VERSION, BAD_HEADER_SIZE,
  BAD_DIMENSIONS, BAD_FPS, BAD_COUNT, BAD_MAX_FRAME, SIZE_MISMATCH
};

inline const char* errName(Err e) {
  switch (e) {
    case OK: return "OK";
    case TOO_SHORT: return "file too short";
    case BAD_MAGIC: return "bad magic";
    case BAD_CRC: return "header CRC mismatch";
    case BAD_VERSION: return "unsupported version";
    case BAD_HEADER_SIZE: return "bad header size";
    case BAD_DIMENSIONS: return "bad dimensions";
    case BAD_FPS: return "bad fps";
    case BAD_COUNT: return "bad frame count";
    case BAD_MAX_FRAME: return "bad max frame size";
    case SIZE_MISMATCH: return "file size != header size";
  }
  return "?";
}

inline uint16_t rd16(const uint8_t* p) { return (uint16_t)(p[0] | (p[1] << 8)); }
inline uint32_t rd32(const uint8_t* p) {
  return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

// Standard CRC-32 (zlib / IEEE 802.3), bitwise: header only, so speed is irrelevant.
inline uint32_t crc32(const uint8_t* d, size_t n) {
  uint32_t c = 0xFFFFFFFFu;
  for (size_t i = 0; i < n; i++) {
    c ^= d[i];
    for (int k = 0; k < 8; k++) c = (c >> 1) ^ (0xEDB88320u & (0u - (c & 1u)));
  }
  return ~c;
}

inline Err parseHeader(const uint8_t* b, size_t n, uint32_t actualSize, Header& h) {
  if (n < HEADER_SIZE) return TOO_SHORT;
  if (!(b[0] == 'D' && b[1] == 'F' && b[2] == '4' && b[3] == 'V')) return BAD_MAGIC;
  if (crc32(b, 32) != rd32(b + 32)) return BAD_CRC;
  h.version = rd16(b + 4);
  if (h.version != VERSION) return BAD_VERSION;
  if (rd16(b + 6) != HEADER_SIZE) return BAD_HEADER_SIZE;
  h.canvasW = rd16(b + 8);  h.canvasH = rd16(b + 10);
  h.frameW = rd16(b + 12);  h.frameH = rd16(b + 14);
  h.fps = rd16(b + 16);     h.frameCount = rd16(b + 18);
  h.durationMs = rd32(b + 20);
  h.maxFrameSize = rd32(b + 24);
  h.totalSize = rd32(b + 28);
  if (!h.canvasW || !h.canvasH || !h.frameW || !h.frameH || h.frameW > h.canvasW || h.frameH > h.canvasH)
    return BAD_DIMENSIONS;
  if (h.fps < 1 || h.fps > 120) return BAD_FPS;
  if (h.frameCount == 0) return BAD_COUNT;
  if (h.maxFrameSize == 0 || h.maxFrameSize > MAX_SANE_FRAME) return BAD_MAX_FRAME;
  if (h.totalSize != actualSize) return SIZE_MISMATCH;
  if ((uint64_t)h.totalSize < (uint64_t)HEADER_SIZE + (uint64_t)h.frameCount * 5u) return BAD_COUNT;
  return OK;
}

// A frame record length is plausible only if it fits the header's limit and the remaining bytes.
inline bool validFrameLen(uint32_t len, const Header& h, uint32_t remaining) {
  return len >= 4 && len <= h.maxFrameSize && len <= remaining;
}

inline bool looksLikeJpeg(const uint8_t* d, uint32_t len) {
  return len >= 4 && d[0] == 0xFF && d[1] == 0xD8 && d[len - 2] == 0xFF && d[len - 1] == 0xD9;
}

typedef void* (*AllocFn)(size_t);
typedef void (*FreeFn)(void*);

// One-time frame buffer (allocated once at start, never again -> no fragmentation).
struct FrameBuffer {
  uint8_t* p = nullptr;
  uint32_t cap = 0;
  bool init(uint32_t n, AllocFn a) {
    if (p || n == 0) return false;
    p = (uint8_t*)a(n);
    cap = p ? n : 0;
    return p != nullptr;
  }
  void release(FreeFn f) { if (p) f(p); p = nullptr; cap = 0; }
};

inline void placement(const Header& h, int16_t* x, int16_t* y) {
  *x = (int16_t)((h.canvasW - h.frameW) / 2);
  *y = (int16_t)((h.canvasH - h.frameH) / 2);
}

}  // namespace df4

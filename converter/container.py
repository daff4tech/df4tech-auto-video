"""DF4V container: header + sequential [u32 length][JPEG] records.

Header (little-endian, 36 bytes):
  0  char[4] magic "DF4V"
  4  u16 version (1)
  6  u16 header_size (36)
  8  u16 canvas_w      10 u16 canvas_h   (display area)
 12  u16 frame_w       14 u16 frame_h    (JPEG size; centred on canvas)
 16  u16 fps           18 u16 frame_count
 20  u32 duration_ms   24 u32 max_frame_size
 28  u32 total_file_size
 32  u32 crc32 of bytes 0..31
"""
import struct
import zlib
from dataclasses import dataclass

MAGIC = b"DF4V"
VERSION = 1
HEADER_SIZE = 36
_BODY = struct.Struct("<4s8H3I")
assert _BODY.size == 32


class ContainerError(Exception):
    pass


@dataclass
class Header:
    canvas_w: int
    canvas_h: int
    frame_w: int
    frame_h: int
    fps: int
    frame_count: int
    duration_ms: int
    max_frame_size: int
    total_size: int
    version: int = VERSION


def container_size(frame_sizes):
    return HEADER_SIZE + sum(4 + n for n in frame_sizes)


def build(frames, canvas, frame_wh, fps):
    if not frames:
        raise ContainerError("no frames to pack")
    if any(len(f) == 0 for f in frames):
        raise ContainerError("empty JPEG frame")
    sizes = [len(f) for f in frames]
    h = Header(canvas[0], canvas[1], frame_wh[0], frame_wh[1], fps, len(frames),
               int(round(len(frames) * 1000 / fps)), max(sizes), container_size(sizes))
    return pack_header(h) + b"".join(struct.pack("<I", len(f)) + f for f in frames)


def pack_header(h):
    body = _BODY.pack(MAGIC, h.version, HEADER_SIZE, h.canvas_w, h.canvas_h, h.frame_w,
                      h.frame_h, h.fps, h.frame_count, h.duration_ms, h.max_frame_size, h.total_size)
    return body + struct.pack("<I", zlib.crc32(body) & 0xFFFFFFFF)


def parse_header(data):
    if len(data) < HEADER_SIZE:
        raise ContainerError(f"file too short for header ({len(data)} bytes)")
    body = data[:32]
    (crc,) = struct.unpack("<I", data[32:36])
    magic, ver, hsize, cw, ch, fw, fh, fps, cnt, dur, mx, total = _BODY.unpack(body)
    if magic != MAGIC:
        raise ContainerError(f"bad magic {magic!r}")
    if zlib.crc32(body) & 0xFFFFFFFF != crc:
        raise ContainerError("header checksum mismatch")
    if ver != VERSION:
        raise ContainerError(f"unsupported version {ver}")
    if hsize != HEADER_SIZE:
        raise ContainerError(f"unexpected header size {hsize}")
    return Header(cw, ch, fw, fh, fps, cnt, dur, mx, total, ver)


def iter_frames(data, h):
    """Yield (index, payload). Raises ContainerError on any boundary violation."""
    pos = HEADER_SIZE
    for i in range(h.frame_count):
        if pos + 4 > len(data):
            raise ContainerError(f"frame {i}: truncated length field at offset {pos}")
        (n,) = struct.unpack_from("<I", data, pos)
        if n == 0 or n > h.max_frame_size:
            raise ContainerError(f"frame {i}: invalid length {n} (max {h.max_frame_size})")
        if pos + 4 + n > len(data):
            raise ContainerError(f"frame {i}: payload exceeds file end (offset {pos}, len {n})")
        yield i, data[pos + 4:pos + 4 + n]
        pos += 4 + n
    if pos != len(data):
        raise ContainerError(f"{len(data) - pos} unexpected trailing bytes after last frame")

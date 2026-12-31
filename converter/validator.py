"""Independent container validator (does not trust the encoder)."""
import io
import statistics
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image

from . import container as ct


@dataclass
class Report:
    ok: bool
    errors: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    header: dict = field(default_factory=dict)
    stats: dict = field(default_factory=dict)


def _has_marker(jpg, marker):
    i = 2
    n = len(jpg)
    while i + 4 <= n:
        if jpg[i] != 0xFF:
            return False
        m = jpg[i + 1]
        if m == marker:
            return True
        if m == 0xDA:  # start of scan; headers over
            return False
        i += 2 + ((jpg[i + 2] << 8) | jpg[i + 3])
    return False


def validate_bytes(data, expect_frames=None, expect_fps=None, expect_canvas=None):
    rep = Report(ok=False)
    try:
        h = ct.parse_header(data)
    except ct.ContainerError as e:
        rep.errors.append(f"header: {e}")
        return rep
    rep.header = h.__dict__.copy()
    if h.total_size != len(data):
        rep.errors.append(f"header total_size {h.total_size} != actual size {len(data)}")
    if expect_frames is not None and h.frame_count != expect_frames:
        rep.errors.append(f"frame_count {h.frame_count} != expected {expect_frames}")
    if expect_fps is not None and h.fps != expect_fps:
        rep.errors.append(f"fps {h.fps} != expected {expect_fps}")
    if expect_canvas is not None and (h.canvas_w, h.canvas_h) != tuple(expect_canvas):
        rep.errors.append(f"canvas {(h.canvas_w, h.canvas_h)} != expected {tuple(expect_canvas)}")
    if h.frame_w > h.canvas_w or h.frame_h > h.canvas_h:
        rep.errors.append("frame larger than canvas")
    if abs(h.duration_ms - h.frame_count * 1000 / h.fps) > 1:
        rep.errors.append("duration_ms inconsistent with frame_count/fps")
    sizes = []
    try:
        for i, jpg in ct.iter_frames(data, h):
            sizes.append(len(jpg))
            if jpg[:2] != b"\xff\xd8" or jpg[-2:] != b"\xff\xd9":
                rep.errors.append(f"frame {i}: missing JPEG SOI/EOI marker")
                continue
            if _has_marker(jpg, 0xC2):
                rep.errors.append(f"frame {i}: progressive JPEG (not supported by TJpgDec)")
                continue
            try:
                im = Image.open(io.BytesIO(jpg))
                im.verify()
                im = Image.open(io.BytesIO(jpg))
                im.load()
            except Exception as e:  # noqa: BLE001 - any decoder failure is a validation error
                rep.errors.append(f"frame {i}: JPEG decode failed: {e}")
                continue
            if im.format != "JPEG" or im.size != (h.frame_w, h.frame_h):
                rep.errors.append(f"frame {i}: size/format {im.format} {im.size} != header "
                                  f"{(h.frame_w, h.frame_h)}")
    except ct.ContainerError as e:
        rep.errors.append(f"container: {e}")
    if sizes:
        if max(sizes) != h.max_frame_size:
            rep.errors.append(f"max_frame_size {h.max_frame_size} != actual {max(sizes)}")
        rep.stats = {"frames_checked": len(sizes), "min_frame": min(sizes), "max_frame": max(sizes),
                     "mean_frame": round(statistics.mean(sizes), 1), "total_bytes": len(data)}
    rep.ok = not rep.errors
    return rep


def validate_file(path, **kw):
    p = Path(path)
    if not p.is_file():
        r = Report(ok=False)
        r.errors.append(f"file not found: {p}")
        return r
    return validate_bytes(p.read_bytes(), **kw)


def decode_frames(data):
    """Desktop playback helper: yield (index, PIL image composited on canvas)."""
    h = ct.parse_header(data)
    x, y = (h.canvas_w - h.frame_w) // 2, (h.canvas_h - h.frame_h) // 2
    for i, jpg in ct.iter_frames(data, h):
        canvas = Image.new("RGB", (h.canvas_w, h.canvas_h), (0, 0, 0))
        canvas.paste(Image.open(io.BytesIO(jpg)).convert("RGB"), (x, y))
        yield i, canvas


def export_preview(path, png_path, gif_path=None, cols=10, step=7):
    data = Path(path).read_bytes()
    h = ct.parse_header(data)
    imgs = [im for _, im in decode_frames(data)]
    pick = imgs[::step]
    rows = (len(pick) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * h.canvas_w, rows * h.canvas_h), (40, 40, 40))
    for k, im in enumerate(pick):
        sheet.paste(im, ((k % cols) * h.canvas_w, (k // cols) * h.canvas_h))
    sheet.save(png_path)
    if gif_path:
        imgs[0].save(gif_path, save_all=True, append_images=imgs[1:],
                     duration=int(1000 / h.fps), loop=0)
    return png_path


if __name__ == "__main__":
    import argparse
    import json
    import sys
    ap = argparse.ArgumentParser(description="Validate a DF4V video container")
    ap.add_argument("file")
    ap.add_argument("--preview", help="write contact-sheet PNG")
    ap.add_argument("--gif", help="write animated GIF (desktop playback)")
    a = ap.parse_args()
    r = validate_file(a.file)
    print(json.dumps(r.__dict__, indent=2))
    if r.ok and a.preview:
        export_preview(a.file, a.preview, a.gif)
    sys.exit(0 if r.ok else 1)

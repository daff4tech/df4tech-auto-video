"""MP4 -> raw RGB frames (FFmpeg) -> optimised baseline JPEG (Pillow)."""
import io
import subprocess
from dataclasses import dataclass, field

from PIL import Image

from . import config as cfgmod
from .analyzer import require_tool


class EncoderError(Exception):
    pass


class StorageError(Exception):
    """The video cannot fit in the available storage, even at minimum quality."""


@dataclass
class Layout:
    frame_w: int
    frame_h: int
    vf: list
    mode: str
    notes: list = field(default_factory=list)


def compute_layout(info, cfg):
    cw, ch = cfg["hardware"]["display"]["width"], cfg["hardware"]["display"]["height"]
    mode = cfg["video"]["fit_mode"]
    sw, sh = info.display_size
    vf = []
    if abs(info.sar - 1.0) > 0.001:
        vf.append("scale=trunc(iw*sar):ih,setsar=1")
    notes = []
    if mode == "stretch":
        fw, fh = cw, ch
        vf.append(f"scale={fw}:{fh}:flags=lanczos")
        notes.append("stretch mode: aspect ratio NOT preserved")
    elif mode == "crop":
        fw, fh = cw, ch
        fx, fy = cfg["video"]["crop_focus_x"], cfg["video"]["crop_focus_y"]
        vf.append(f"scale={fw}:{fh}:force_original_aspect_ratio=increase:flags=lanczos")
        vf.append(f"crop={fw}:{fh}:(iw-{fw})*{fx}:(ih-{fh})*{fy}")
        scale = max(cw / sw, ch / sh)
        lost = 1 - min(1.0, (cw / scale) / sw) * min(1.0, (ch / scale) / sh)
        notes.append(f"crop mode: about {lost * 100:.0f}% of the source picture is cut off")
    else:
        scale = min(cw / sw, ch / sh)
        fw = max(1, min(cw, int(round(sw * scale))))
        fh = max(1, min(ch, int(round(sh * scale))))
        vf.append(f"scale={fw}:{fh}:flags=lanczos")
        if (fw, fh) != (cw, ch):
            notes.append(f"letterbox: video area {fw}x{fh} centred on {cw}x{ch} "
                         "(only that area is stored and decoded)")
    return Layout(fw, fh, vf, mode, notes)


def extract_frames(info, layout, cfg):
    """Return (list of raw RGB24 frames, notes). Exactly target frames or raises."""
    ffmpeg = require_tool("ffmpeg")
    v = cfg["video"]
    target = cfgmod.frame_target(cfg)
    fps = v["fps"]
    start = float(v["start_offset_s"])
    if start >= info.duration:
        raise EncoderError(f"start_offset_s ({start}) is beyond the end of the video ({info.duration:.2f}s)")
    vf = [f"fps={fps}"] + layout.vf
    cmd = [ffmpeg, "-v", "error", "-ss", f"{start}", "-i", info.path, "-an", "-sn",
           "-t", f"{v['max_duration_s']}", "-vf", ",".join(vf), "-frames:v", str(target),
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode != 0:
        raise EncoderError(f"ffmpeg failed: {r.stderr.decode(errors='replace')[:600]}")
    fsz = layout.frame_w * layout.frame_h * 3
    if len(r.stdout) == 0 or len(r.stdout) % fsz != 0:
        raise EncoderError(f"ffmpeg returned {len(r.stdout)} bytes, not a multiple of frame size {fsz}")
    frames = [r.stdout[i:i + fsz] for i in range(0, len(r.stdout), fsz)]
    notes = []
    avail = info.duration - start
    if avail > v["max_duration_s"] + 1.0 / fps:
        notes.append(f"source is {avail:.2f}s; only the first {v['max_duration_s']}s were used "
                     f"({avail - v['max_duration_s']:.2f}s intentionally dropped)")
    got = len(frames)
    if got < target:
        if v["short_video_policy"] == "reject":
            raise EncoderError(f"video yields only {got} frames, {target} required (policy=reject)")
        notes.append(f"source yields only {got} of {target} frames; last frame held for "
                     f"{target - got} frames (policy=hold_last)")
        frames += [frames[-1]] * (target - got)
    if len(frames) != target:
        raise EncoderError(f"internal error: {len(frames)} frames, expected {target}")
    return frames, notes


_SUB = {"4:4:4": 0, "4:2:2": 1, "4:2:0": 2}


def encode_frame(raw, w, h, quality, jcfg):
    im = Image.frombytes("RGB", (w, h), raw)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=int(quality), optimize=bool(jcfg["optimize"]),
            progressive=False, subsampling=_SUB[jcfg["subsampling"]])
    return buf.getvalue()


def encode_all(raws, w, h, quality, jcfg):
    return [encode_frame(r, w, h, quality, jcfg) for r in raws]


@dataclass
class FitResult:
    frames: list
    quality: int
    total_bytes: int
    trials: dict


def fit_quality(raws, w, h, jcfg, budget_bytes, size_fn, forced_quality=None):
    """Highest quality in [min,max] whose container size (size_fn(frame_sizes)) <= budget."""
    trials = {}

    def run(q):
        if q not in trials:
            fr = encode_all(raws, w, h, q, jcfg)
            trials[q] = (fr, size_fn([len(f) for f in fr]))
        return trials[q]

    lo, hi = jcfg["min_quality"], jcfg["max_quality"]
    if forced_quality is not None:
        lo = hi = int(forced_quality)
    fr, sz = run(hi)
    if sz <= budget_bytes:
        best = hi
    else:
        fr0, sz0 = run(lo)
        if sz0 > budget_bytes:
            raise StorageError(
                f"video does not fit: {sz0} bytes at minimum JPEG quality {lo}, "
                f"but only {budget_bytes} bytes are available. Options: lower resolution/fps/"
                f"duration in config.json, use letterbox instead of crop, or use a larger "
                f"partition (littlefs mode)."
            )
        best = lo
        a, b = lo, hi  # invariant: a fits, b does not
        while b - a > 1:
            m = (a + b) // 2
            if run(m)[1] <= budget_bytes:
                a = m
            else:
                b = m
        best = a
    frames, total = trials[best]
    return FitResult(frames, best, total, {q: t[1] for q, t in sorted(trials.items())})

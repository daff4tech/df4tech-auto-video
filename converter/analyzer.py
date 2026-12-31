"""Inspect an input video with ffprobe."""
import json
import shutil
import subprocess
from dataclasses import dataclass, asdict
from pathlib import Path


class AnalyzerError(Exception):
    pass


def require_tool(name):
    p = shutil.which(name)
    if not p:
        raise AnalyzerError(
            f"'{name}' not found in PATH. Install FFmpeg "
            "(Windows: winget install ffmpeg | macOS: brew install ffmpeg | "
            "Linux: apt install ffmpeg | Termux: pkg install ffmpeg)."
        )
    return p


def _fraction(s):
    try:
        a, b = s.split("/")
        a, b = float(a), float(b)
        return a / b if b else 0.0
    except Exception:
        return 0.0


@dataclass
class VideoInfo:
    path: str
    format_name: str
    codec: str
    width: int
    height: int
    sar: float
    rotation: int
    fps: float
    duration: float
    nb_frames: int
    size_bytes: int
    has_audio: bool

    @property
    def display_size(self):
        """Size in square pixels after applying SAR and rotation."""
        w = self.width * self.sar
        h = float(self.height)
        if abs(self.rotation) % 180 == 90:
            w, h = h, w
        return w, h

    @property
    def aspect(self):
        w, h = self.display_size
        return w / h

    def to_dict(self):
        d = asdict(self)
        d["display_size"] = list(self.display_size)
        d["aspect_ratio"] = round(self.aspect, 4)
        return d


def analyze(path):
    path = Path(path)
    if not path.is_file():
        raise AnalyzerError(f"video file not found: {path}")
    if path.stat().st_size == 0:
        raise AnalyzerError(f"video file is empty: {path}")
    ffprobe = require_tool("ffprobe")
    r = subprocess.run(
        [ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
        capture_output=True, text=True,
    )
    if r.returncode != 0:
        raise AnalyzerError(f"ffprobe could not read '{path.name}': {r.stderr.strip()[:400]}")
    try:
        j = json.loads(r.stdout)
    except json.JSONDecodeError:
        raise AnalyzerError("ffprobe returned invalid JSON")
    streams = j.get("streams", [])
    vs = next((s for s in streams if s.get("codec_type") == "video"
               and s.get("disposition", {}).get("attached_pic", 0) == 0), None)
    if vs is None:
        raise AnalyzerError(f"'{path.name}' contains no video stream")
    fmt = j.get("format", {})
    try:
        duration = float(fmt.get("duration") or vs.get("duration") or 0)
    except ValueError:
        duration = 0.0
    if duration <= 0:
        raise AnalyzerError("could not determine video duration")
    w, h = int(vs.get("width", 0)), int(vs.get("height", 0))
    if w <= 0 or h <= 0:
        raise AnalyzerError("invalid video resolution")
    sar = 1.0
    sar_s = vs.get("sample_aspect_ratio", "1:1")
    if sar_s and sar_s not in ("0:1", "N/A"):
        try:
            a, b = sar_s.split(":")
            if float(b) > 0 and float(a) > 0:
                sar = float(a) / float(b)
        except ValueError:
            pass
    rot = 0
    try:
        rot = int((vs.get("tags") or {}).get("rotate", 0))
    except ValueError:
        pass
    for sd in vs.get("side_data_list", []) or []:
        if "rotation" in sd:
            rot = int(round(float(sd["rotation"])))
    fps = _fraction(vs.get("avg_frame_rate", "0/1")) or _fraction(vs.get("r_frame_rate", "0/1"))
    try:
        nb = int(vs.get("nb_frames", 0))
    except ValueError:
        nb = 0
    return VideoInfo(
        path=str(path), format_name=fmt.get("format_name", "?"), codec=vs.get("codec_name", "?"),
        width=w, height=h, sar=sar, rotation=rot, fps=round(fps, 3), duration=duration,
        nb_frames=nb, size_bytes=path.stat().st_size,
        has_audio=any(s.get("codec_type") == "audio" for s in streams),
    )

import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def make_video(path, seconds, w=320, h=180, fps=30, extra=()):
    """Create a real MP4 with FFmpeg's testsrc (no mocks)."""
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=size={w}x{h}:rate={fps}",
           "-t", str(seconds), "-c:v", "libx264", "-pix_fmt", "yuv420p", *extra, str(path)]
    subprocess.run(cmd, check=True)
    return Path(path)


def tmpdir():
    d = Path(tempfile.mkdtemp(prefix="df4test_"))
    return d


def cleanup(d):
    shutil.rmtree(d, ignore_errors=True)

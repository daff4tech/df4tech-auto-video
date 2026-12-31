"""Loading and validation of config.json (single source of truth)."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class ConfigError(Exception):
    pass


def load(path=None):
    p = Path(path) if path else ROOT / "config.json"
    try:
        cfg = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError(f"config file not found: {p}")
    except json.JSONDecodeError as e:
        raise ConfigError(f"config file is not valid JSON ({p}): {e}")
    validate(cfg)
    return cfg


def frame_target(cfg):
    v = cfg["video"]
    return int(round(v["fps"] * v["max_duration_s"]))


def validate(cfg):
    try:
        d = cfg["hardware"]["display"]
        v = cfg["video"]
        j = cfg["jpeg"]
        s = cfg["storage"]
        pins = cfg["hardware"]["pins"]
    except KeyError as e:
        raise ConfigError(f"missing config section: {e}")
    for k in ("sck", "mosi", "rst", "dc", "cs"):
        if not isinstance(pins.get(k), int) or pins[k] < 0 or pins[k] > 21:
            raise ConfigError(f"pins.{k} must be an ESP32-C3 GPIO number (0..21)")
    if len({pins[k] for k in ("sck", "mosi", "rst", "dc", "cs")}) != 5:
        raise ConfigError("two TFT signals share the same GPIO")
    if d["width"] <= 0 or d["height"] <= 0 or d["width"] > 65535 or d["height"] > 65535:
        raise ConfigError("invalid display size")
    if d["rotation"] not in (0, 1, 2, 3):
        raise ConfigError("display.rotation must be 0..3")
    if d["init_tab"] not in ("BLACKTAB", "GREENTAB", "REDTAB", "GREENTAB2", "GREENTAB3"):
        raise ConfigError("display.init_tab must be BLACKTAB/GREENTAB/REDTAB/...")
    if not 1 <= v["fps"] <= 60:
        raise ConfigError("video.fps must be 1..60")
    if v["max_duration_s"] <= 0 or frame_target(cfg) < 1 or frame_target(cfg) > 65535:
        raise ConfigError("video.max_duration_s * fps must be 1..65535 frames")
    if v["fit_mode"] not in ("letterbox", "crop", "stretch"):
        raise ConfigError("video.fit_mode must be letterbox|crop|stretch")
    if v["short_video_policy"] not in ("hold_last", "reject"):
        raise ConfigError("video.short_video_policy must be hold_last|reject")
    if not 1 <= j["min_quality"] <= j["max_quality"] <= 95:
        raise ConfigError("jpeg quality range must satisfy 1 <= min <= max <= 95")
    if j["subsampling"] not in ("4:4:4", "4:2:2", "4:2:0"):
        raise ConfigError("jpeg.subsampling must be 4:4:4|4:2:2|4:2:0")
    if s["mode"] not in ("littlefs", "embedded"):
        raise ConfigError("storage.mode must be littlefs|embedded")
    if "/" in s["video_filename"] or not s["video_filename"]:
        raise ConfigError("storage.video_filename must be a plain file name")

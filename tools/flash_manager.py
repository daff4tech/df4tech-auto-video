"""Partition/flash planning, PlatformIO build, upload (non-destructive guards)."""
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

BOOT_AREA_END = 0x9000      # bootloader @0x0, partition table @0x8000 (size 0x1000)
APP_ALIGN = 0x10000


class FlashError(Exception):
    pass


@dataclass
class Partition:
    name: str
    ptype: str
    subtype: str
    offset: int
    size: int


def _num(s):
    s = s.strip()
    if not s:
        return None
    m = re.fullmatch(r"(0x[0-9a-fA-F]+|\d+)([kKmM]?)", s)
    if not m:
        raise FlashError(f"bad number in partition table: '{s}'")
    v = int(m.group(1), 0)
    return v * {"": 1, "k": 1024, "m": 1024 * 1024}[m.group(2).lower()]


def parse_partitions(csv_path):
    p = Path(csv_path)
    if not p.is_file():
        raise FlashError(f"partition table not found: {p}")
    parts, cursor = [], BOOT_AREA_END
    for ln in p.read_text().splitlines():
        ln = ln.split("#")[0].strip()
        if not ln:
            continue
        f = [x.strip() for x in ln.split(",")]
        if len(f) < 5:
            raise FlashError(f"bad partition line: '{ln}'")
        off, size = _num(f[3]), _num(f[4])
        if size is None:
            raise FlashError(f"partition '{f[0]}' has no size")
        if off is None:
            align = APP_ALIGN if f[1] == "app" else 4096
            off = (cursor + align - 1) // align * align
        parts.append(Partition(f[0], f[1], f[2], off, size))
        cursor = off + size
    return parts


def validate_layout(parts, flash_size):
    errs = []
    srt = sorted(parts, key=lambda x: x.offset)
    for a, b in zip(srt, srt[1:]):
        if a.offset + a.size > b.offset:
            errs.append(f"partitions '{a.name}' and '{b.name}' overlap")
    for x in srt:
        if x.offset < BOOT_AREA_END:
            errs.append(f"partition '{x.name}' overlaps bootloader/partition table area")
        if x.offset + x.size > flash_size:
            errs.append(f"partition '{x.name}' ends at 0x{x.offset + x.size:X}, beyond flash size 0x{flash_size:X}")
        if x.ptype == "app" and x.offset % APP_ALIGN:
            errs.append(f"app partition '{x.name}' not 64 KiB aligned")
    if not any(x.ptype == "app" for x in parts):
        errs.append("no app partition")
    return errs


@dataclass
class StoragePlan:
    mode: str
    budget_bytes: int          # max container size that is safe to store
    details: dict
    errors: list

    def size_fn(self, cfg):
        """Return function frame_sizes -> storage cost of the container (conservative)."""
        from converter import container as ct
        if self.mode == "littlefs":
            blk = cfg["storage"]["fs_block_size"]
            return lambda sizes: littlefs_file_cost(ct.container_size(sizes), blk)
        return lambda sizes: ct.container_size(sizes)


def littlefs_file_cost(size, block=4096):
    """Conservative on-flash cost: LittleFS CTZ lists keep ~8 bytes of pointers per block."""
    payload = block - 8
    return -(-size // payload) * block


def plan_storage(cfg, flash_size, root):
    st = cfg["storage"]
    margin = st["safety_margin_bytes"]
    if st["mode"] == "embedded":
        e = st["embedded"]
        budget = e["app_partition_bytes"] - e["firmware_base_bytes"] - margin
        d = {"app_partition_bytes": e["app_partition_bytes"], "firmware_base_bytes_estimate":
             e["firmware_base_bytes"], "safety_margin": margin, "flash_size": flash_size}
        errs = [] if budget > 0 else ["no room for video in the app partition"]
        return StoragePlan("embedded", max(budget, 0), d, errs)
    parts = parse_partitions(Path(root) / st["partition_csv"])
    errs = validate_layout(parts, flash_size)
    fs = next((x for x in parts if x.name == st["fs_partition_name"]), None)
    if fs is None:
        errs.append(f"filesystem partition '{st['fs_partition_name']}' not found")
        return StoragePlan("littlefs", 0, {}, errs)
    blk = st["fs_block_size"]
    avail = fs.size - st["fs_reserve_blocks"] * blk - margin
    blocks = max(0, avail // blk)
    budget = blocks * blk   # cost-space budget (size_fn already returns block-rounded cost)
    d = {"flash_size": flash_size, "fs_partition": fs.__dict__, "fs_usable_bytes_after_reserve": avail,
         "partitions": [x.__dict__ for x in parts]}
    return StoragePlan("littlefs", budget, d, errs)


# ---------------------------------------------------------------- tools
def esptool_cmd():
    exe = shutil.which("esptool.py") or shutil.which("esptool")
    if exe:
        return [exe]
    try:
        import esptool  # noqa: F401
        return [sys.executable, "-m", "esptool"]
    except ImportError:
        pass
    cand = Path.home() / ".platformio/packages/tool-esptoolpy/esptool.py"
    if cand.is_file():
        return [sys.executable, str(cand)]
    return None


def pio_cmd():
    exe = shutil.which("pio") or shutil.which("platformio")
    if exe:
        return [exe]
    try:
        import platformio  # noqa: F401
        return [sys.executable, "-m", "platformio"]
    except ImportError:
        return None


@dataclass
class CmdResult:
    ok: bool
    returncode: int
    seconds: float
    tail: str
    skipped: bool = False
    reason: str = ""


def _run(cmd, cwd=None, timeout=1800):
    t = time.time()
    try:
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return CmdResult(False, -1, time.time() - t, f"timeout after {timeout}s")
    except OSError as e:
        return CmdResult(False, -1, time.time() - t, str(e))
    out = (r.stdout + "\n" + r.stderr).strip()
    return CmdResult(r.returncode == 0, r.returncode, time.time() - t, out[-3000:])


def _skip(reason):
    return CmdResult(False, -1, 0.0, "", True, reason)


def detect_flash_size(port):
    """Ask the real chip. Returns bytes or None."""
    et = esptool_cmd()
    if not et or not port:
        return None
    r = _run(et + ["--port", port, "flash_id"], timeout=60)
    m = re.search(r"Detected flash size:\s*(\d+)\s*(MB|KB)", r.tail)
    if not (r.ok and m):
        return None
    return int(m.group(1)) * (1024 * 1024 if m.group(2) == "MB" else 1024)


def fs_partition_state(port, part):
    """Read first 4 KiB of the FS partition: 'blank' | 'littlefs' | 'other' | 'unknown'."""
    et = esptool_cmd()
    if not et:
        return "unknown"
    tmp = Path(sys.argv[0]).resolve().parent / "output" / ".fs_probe.bin"
    tmp.parent.mkdir(exist_ok=True)
    r = _run(et + ["--port", port, "read_flash", hex(part.offset), "4096", str(tmp)], timeout=60)
    if not r.ok or not tmp.exists():
        return "unknown"
    data = tmp.read_bytes()
    tmp.unlink(missing_ok=True)
    if data and all(b == 0xFF for b in data):
        return "blank"
    if b"littlefs" in data[:512]:
        return "littlefs"
    return "other"


def build(firmware_dir, env):
    pio = pio_cmd()
    if not pio:
        return _skip("PlatformIO not installed (pip install platformio)")
    return _run(pio + ["run", "-d", str(firmware_dir), "-e", env])


def firmware_bin_size(firmware_dir, env):
    p = Path(firmware_dir) / ".pio" / "build" / env / "firmware.bin"
    return p.stat().st_size if p.is_file() else None


def upload_firmware(firmware_dir, env, port):
    pio = pio_cmd()
    if not pio:
        return _skip("PlatformIO not installed")
    return _run(pio + ["run", "-d", str(firmware_dir), "-e", env, "-t", "upload", "--upload-port", port])


def upload_fs(firmware_dir, env, port):
    pio = pio_cmd()
    if not pio:
        return _skip("PlatformIO not installed")
    return _run(pio + ["run", "-d", str(firmware_dir), "-e", env, "-t", "uploadfs", "--upload-port", port])

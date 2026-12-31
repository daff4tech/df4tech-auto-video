"""Serial verification: reset the board and capture the firmware's DF4_STATS report."""
import json
import re
import time


class MonitorError(Exception):
    pass


def parse_stats(lines):
    """Parse 'DF4_STATS key=value ...' lines (last block wins) into a dict of numbers."""
    stats, in_block, seen_end = {}, False, False
    for ln in lines:
        ln = ln.strip()
        if ln.startswith("DF4_STATS_BEGIN"):
            stats, in_block, seen_end = {}, True, False
        elif ln.startswith("DF4_STATS_END"):
            in_block, seen_end = False, True
        elif in_block and ln.startswith("DF4_STATS "):
            for k, v in re.findall(r"(\w+)=(-?[\d.]+)", ln):
                stats[k] = float(v) if "." in v else int(v)
    return stats if seen_end else {}


def capture(port, baud=115200, timeout_s=60, reset=True):
    """Return (ok, stats, raw_lines, message). Never raises for 'no hardware' conditions."""
    try:
        import serial
    except ImportError:
        return False, {}, [], "pyserial not installed (pip install pyserial) - serial verification skipped"
    try:
        s = serial.Serial(port, baud, timeout=0.5)
    except Exception as e:  # noqa: BLE001
        return False, {}, [], f"cannot open {port}: {e}"
    lines = []
    try:
        if reset:  # USB-Serial/JTAG and auto-reset bridges: pulse RTS
            s.dtr = False
            s.rts = True
            time.sleep(0.1)
            s.rts = False
        t_end = time.time() + timeout_s
        buf = b""
        while time.time() < t_end:
            chunk = s.read(512)
            if chunk:
                buf += chunk
                while b"\n" in buf:
                    ln, buf = buf.split(b"\n", 1)
                    lines.append(ln.decode(errors="replace").rstrip("\r"))
                    if lines[-1].startswith("DF4_STATS_END"):
                        stats = parse_stats(lines)
                        return bool(stats), stats, lines, "stats captured" if stats else "stats block malformed"
        return False, parse_stats(lines), lines, f"no complete DF4_STATS block within {timeout_s}s"
    finally:
        s.close()


if __name__ == "__main__":
    import sys
    from . import port_detector
    port, msg = port_detector.detect(sys.argv[1] if len(sys.argv) > 1 else "auto")
    print(msg)
    if port:
        ok, stats, lines, m = capture(port)
        print("\n".join(lines[-40:]))
        print(m)
        print(json.dumps(stats, indent=2))

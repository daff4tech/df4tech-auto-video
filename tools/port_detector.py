"""Find a connected ESP32-C3 serial port."""
import glob
import sys

ESPRESSIF_VID = 0x303A  # native USB of ESP32-C3 (USB-Serial/JTAG)
BRIDGES = {0x10C4: "CP210x", 0x1A86: "CH340/CH9102", 0x0403: "FTDI"}


def list_ports():
    """Return list of dicts: device, description, vid, pid, score (higher = more likely)."""
    out = []
    try:
        from serial.tools import list_ports as lp  # pyserial
    except ImportError:
        lp = None
    if lp:
        for p in lp.comports():
            score = 0
            if p.vid == ESPRESSIF_VID:
                score = 3
            elif p.vid in BRIDGES:
                score = 2
            elif p.vid is not None:
                score = 1
            out.append({"device": p.device, "description": p.description, "vid": p.vid,
                        "pid": p.pid, "score": score})
    else:  # fallback without pyserial (POSIX only)
        pats = ["/dev/ttyACM*", "/dev/ttyUSB*", "/dev/cu.usbmodem*", "/dev/cu.usbserial*",
                "/dev/cu.wchusbserial*"]
        for pat in pats:
            for d in sorted(glob.glob(pat)):
                out.append({"device": d, "description": "n/a (pyserial missing)", "vid": None,
                            "pid": None, "score": 1})
    return sorted(out, key=lambda d: -d["score"])


def detect(preferred="auto"):
    """Return (port or None, message)."""
    if preferred and preferred != "auto":
        return preferred, f"using configured port {preferred}"
    ports = [p for p in list_ports() if p["score"] > 0]
    if not ports:
        return None, "no serial port found (is the ESP32-C3 connected with a DATA USB cable?)"
    best = ports[0]
    extra = f" ({len(ports)} candidates, picked highest-scoring)" if len(ports) > 1 else ""
    return best["device"], f"{best['device']} - {best['description']}{extra}"


if __name__ == "__main__":
    for p in list_ports():
        print(p)
    print(detect())
    sys.exit(0)

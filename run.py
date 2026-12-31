#!/usr/bin/env python3
"""DF4TECH auto video: one command from MP4 to ESP32-C3 playback.

  python run.py video.mp4                   # PlatformIO/LittleFS target (default)
  python run.py video.mp4 --target arduinodroid   # embedded sketch for ArduinoDroid/Arduino IDE
"""
import argparse
import json
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from converter import analyzer, codegen, encoder, pipeline, validator  # noqa: E402
from converter import config as cfgmod  # noqa: E402
from tools import device_monitor, flash_manager, port_detector  # noqa: E402


def step(n, msg):
    print(f"\n[{n}] {msg}")


def write_reports(rep, target):
    (ROOT / "reports").mkdir(exist_ok=True)
    jp = ROOT / "reports" / f"report_{target}.json"
    jp.write_text(json.dumps(rep, indent=2, default=str), encoding="utf-8")
    c, h = rep.get("conversion") or {}, rep["hardware"]
    L = [f"# DF4TECH video report ({target})", "", f"Generated: {rep['generated']}", ""]
    L += ["## Conversion", ""]
    if c:
        i = c["input"]
        L += [f"- Input: `{Path(i['path']).name}` {i['width']}x{i['height']} {i['codec']} "
              f"{i['fps']} fps, {i['duration']:.2f}s, aspect {i['aspect_ratio']}",
              f"- Output frames: {c['layout']['frame_w']}x{c['layout']['frame_h']} ({c['layout']['mode']}) "
              f"on {rep['display']} canvas, {rep['frames']} frames @ {rep['fps']} fps",
              f"- JPEG quality chosen: {c['jpeg_quality']}",
              f"- Container: {c['container_bytes']} bytes; storage cost {c['storage_cost_bytes']} of budget "
              f"{c['storage_budget_bytes']} ({c['storage_used_pct']}%)",
              f"- Container validation: {'PASS' if c['validation']['ok'] else 'FAIL'} "
              f"{c['validation']['stats']}"]
        L += [f"- Note: {n}" for n in c["notes"]]
    else:
        L += [f"- FAILED: {rep.get('error')}"]
    L += ["", "## Hardware", ""] + [f"- {k}: {v}" for k, v in h.items()]
    L += ["", "## Measured playback performance", ""]
    if rep.get("device_stats"):
        s = rep["device_stats"]
        L += [f"- {k}: {v}" for k, v in s.items()]
        L += ["", "avg_fps_x100 / min_fps_x100 are FPS*100. Values are measured on the device (first loop)."]
    else:
        L += ["- NOT MEASURED: no on-device run was captured. No performance figures are claimed."]
    (ROOT / "reports" / f"report_{target}.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    return jp


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("video", nargs="?", help="MP4 path or file name inside input/ (default: newest in input/)")
    ap.add_argument("--target", choices=["pio", "arduinodroid"], default="pio")
    ap.add_argument("--config", default=None)
    ap.add_argument("--port", default=None, help="serial port (default: auto-detect)")
    ap.add_argument("--no-build", action="store_true", help="skip firmware compilation")
    ap.add_argument("--no-upload", action="store_true", help="convert/validate/build only")
    ap.add_argument("--replace-video", action="store_true",
                    help="allow overwriting an existing LittleFS partition on the device")
    ap.add_argument("--quality", type=int, default=None, help="force JPEG quality (disables auto fit)")
    ap.add_argument("--skip-tests", action="store_true")
    ap.add_argument("--preview", action="store_true", help="also write contact sheet PNG + GIF")
    a = ap.parse_args()

    rep = {"generated": time.strftime("%Y-%m-%d %H:%M:%S"), "hardware": {}, "conversion": None}
    target = a.target
    try:
        cfg = cfgmod.load(a.config)
    except cfgmod.ConfigError as e:
        print(f"CONFIG ERROR: {e}")
        return 2
    cfg["storage"]["mode"] = "embedded" if target == "arduinodroid" else "littlefs"
    mode = cfg["storage"]["mode"]
    d = cfg["hardware"]["display"]
    rep.update(display=f"{d['width']}x{d['height']}", fps=cfg["video"]["fps"], frames=cfgmod.frame_target(cfg))
    out_dir = ROOT / "output" / ("arduinodroid" if mode == "embedded" else "littlefs")
    fw = ROOT / "firmware"
    env = cfg["toolchain"]["pio_env_embedded" if mode == "embedded" else "pio_env_littlefs"]
    exit_code = 0

    try:
        step(1, "Locate MP4")
        video = pipeline.discover_video(a.video, ROOT)
        print(f"  {video}")

        step(2, "Detect device")
        port, msg = port_detector.detect(a.port or cfg["toolchain"]["port"])
        print(f"  {msg}")
        flash_size = cfg["hardware"]["flash_size_bytes"]
        detected = None
        if port and mode == "littlefs":
            detected = flash_manager.detect_flash_size(port)
            if detected:
                print(f"  flash detected on chip: {detected // 1024} KiB")
                flash_size = detected
            else:
                print(f"  could not read flash size from chip; using config ({flash_size // 1024} KiB)")
        rep["hardware"]["serial_port"] = port or "none"
        rep["hardware"]["flash_size_source"] = "chip" if detected else "config.json"
        rep["hardware"]["flash_size_bytes"] = flash_size

        step(3, "Plan storage")
        plan = flash_manager.plan_storage(cfg, flash_size, ROOT)
        if plan.errors:
            raise pipeline.PipelineError("storage plan invalid: " + "; ".join(plan.errors))
        print(f"  mode={plan.mode} budget={plan.budget_bytes} bytes")

        step(4, "Convert MP4 -> DF4V (analysis, extraction, JPEG fit, packing, validation)")
        conv = pipeline.convert(video, cfg, plan, out_dir / cfg["storage"]["video_filename"],
                                a.quality)
        rep["conversion"] = conv
        for n in conv["notes"]:
            print(f"  note: {n}")
        print(f"  quality={conv['jpeg_quality']} size={conv['container_bytes']} bytes "
              f"({conv['storage_used_pct']}% of budget) validation=PASS")
        if a.preview:
            validator.export_preview(conv["container_file"], out_dir / "preview.png", out_dir / "preview.gif")
            print(f"  preview: {out_dir / 'preview.png'}, {out_dir / 'preview.gif'}")

        step(5, "Generate firmware inputs")
        codegen.write_config_h(cfg, mode, fw / "include" / "config.h")
        blob = Path(conv["container_file"]).read_bytes()
        if mode == "littlefs":
            data = fw / "data"
            data.mkdir(exist_ok=True)
            for old in data.glob("*"):
                if old.is_file():
                    old.unlink()
            shutil.copy(conv["container_file"], data / cfg["storage"]["video_filename"])
            print(f"  firmware/data/{cfg['storage']['video_filename']} ready for LittleFS image")
        else:
            codegen.write_video_data_h(blob, fw / "include" / "video_data.h")
            sk = out_dir / "DF4TechVideo"
            sk.mkdir(parents=True, exist_ok=True)
            for f in ("config.h", "video_format.h", "video_data.h"):
                shutil.copy(fw / "include" / f, sk / f)
            src = (fw / "src" / "main.cpp").read_text(encoding="utf-8")
            (sk / "DF4TechVideo.ino").write_text("#define VIDEO_EMBEDDED 1\n" + src, encoding="utf-8")
            print(f"  Arduino sketch folder: {sk}")
            rep["hardware"]["arduino_sketch"] = str(sk)

        if not a.skip_tests:
            step(6, "Run test-suite")
            import subprocess
            r = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-t", ".", "-v"],
                               cwd=ROOT, capture_output=True, text=True)
            tail = (r.stderr or r.stdout).strip().splitlines()[-4:]
            print("  " + "\n  ".join(tail))
            rep["tests"] = {"returncode": r.returncode, "tail": tail}
            if r.returncode != 0:
                print("  TESTS FAILED - see output above; not uploading.")
                a.no_upload = True
                exit_code = 1

        if not a.no_build:
            step(7, f"Compile firmware (PlatformIO env '{env}')")
            b = flash_manager.build(fw, env)
            if b.skipped:
                print(f"  SKIPPED: {b.reason}")
                rep["hardware"]["firmware_build"] = f"skipped: {b.reason}"
            elif b.ok:
                sz = flash_manager.firmware_bin_size(fw, env)
                print(f"  build OK ({b.seconds:.0f}s), firmware.bin = {sz} bytes")
                rep["hardware"]["firmware_build"] = f"OK, firmware.bin {sz} bytes"
                if mode == "embedded" and sz and sz > cfg["storage"]["embedded"]["app_partition_bytes"]:
                    print("  ERROR: firmware+video larger than app partition!")
                    rep["hardware"]["firmware_build"] += " but EXCEEDS app partition"
                    a.no_upload, exit_code = True, 1
            else:
                print("  BUILD FAILED:\n" + b.tail[-1500:])
                rep["hardware"]["firmware_build"] = "FAILED"
                a.no_upload, exit_code = True, 1
        else:
            rep["hardware"]["firmware_build"] = "not requested"

        step(8, "Upload")
        if a.no_upload or a.target == "arduinodroid":
            why = ("ArduinoDroid target: compile/upload the generated sketch in ArduinoDroid"
                   if a.target == "arduinodroid" else "disabled or blocked by earlier failure")
            print(f"  not uploaded ({why})")
            rep["hardware"]["upload"] = f"not performed ({why})"
        elif not port:
            print("  no device found; skipping upload (offline validation completed)")
            rep["hardware"]["upload"] = "not performed: no device"
        elif rep["hardware"]["firmware_build"].startswith("skipped"):
            rep["hardware"]["upload"] = "not performed: PlatformIO missing"
            print("  PlatformIO missing; cannot upload")
        else:
            ok_fs = True
            if mode == "littlefs":
                part = next(p for p in flash_manager.parse_partitions(ROOT / cfg["storage"]["partition_csv"])
                            if p.name == cfg["storage"]["fs_partition_name"])
                state = flash_manager.fs_partition_state(port, part)
                print(f"  filesystem partition state: {state}")
                if state in ("littlefs", "other") and not a.replace_video:
                    print("  REFUSING to overwrite existing filesystem data. Re-run with --replace-video "
                          "to replace it (this erases everything in the LittleFS partition).")
                    rep["hardware"]["upload"] = "refused: existing filesystem, --replace-video not given"
                    ok_fs = False
                elif state == "unknown":
                    print("  could not read the partition; treating as occupied.")
                    if not a.replace_video:
                        print("  re-run with --replace-video if you accept replacing it.")
                        rep["hardware"]["upload"] = "refused: partition state unknown"
                        ok_fs = False
            if ok_fs:
                u1 = flash_manager.upload_firmware(fw, env, port)
                print(f"  firmware upload: {'OK' if u1.ok else 'FAILED'}")
                if not u1.ok:
                    print(u1.tail[-1200:])
                ok2 = True
                if mode == "littlefs" and u1.ok:
                    u2 = flash_manager.upload_fs(fw, env, port)
                    ok2 = u2.ok
                    print(f"  LittleFS upload: {'OK' if u2.ok else 'FAILED'}")
                    if not u2.ok:
                        print(u2.tail[-1200:])
                rep["hardware"]["upload"] = ("OK (pio reported success)" if u1.ok and ok2
                                             else "FAILED")
                if not (u1.ok and ok2):
                    exit_code = 1
                else:
                    step(9, "Serial verification")
                    time.sleep(2)
                    okm, stats, lines, m = device_monitor.capture(
                        port, cfg["toolchain"]["serial_baud"], cfg["toolchain"]["monitor_timeout_s"])
                    print(f"  {m}")
                    rep["hardware"]["serial_verification"] = m
                    if okm:
                        rep["device_stats"] = stats
                        print("  measured:", json.dumps(stats))
                    rep["serial_tail"] = lines[-30:]
    except (analyzer.AnalyzerError, encoder.EncoderError, encoder.StorageError, pipeline.PipelineError,
            flash_manager.FlashError) as e:
        print(f"\nERROR ({type(e).__name__}): {e}")
        rep["error"] = f"{type(e).__name__}: {e}"
        exit_code = 1
    except KeyboardInterrupt:
        print("\ninterrupted")
        return 130

    jp = write_reports(rep, target)
    print(f"\nReport: {jp.with_suffix('.md')}")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())

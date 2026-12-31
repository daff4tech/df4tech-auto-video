# DF4TECH video report (arduinodroid)

Generated: 2026-12-18 11:58:48

## Conversion

- Input: `videoplayback_3.mp4` 3840x2160 h264 59.981 fps, 7.77s, aspect 1.7778
- Output frames: 160x90 (letterbox) on 160x128 canvas, 140 frames @ 20 fps
- JPEG quality chosen: 80
- Container: 637612 bytes; storage cost 637612 of budget 645184 (98.8%)
- Container validation: PASS {'frames_checked': 140, 'min_frame': 374, 'max_frame': 7073, 'mean_frame': 4550.1, 'total_bytes': 637612}
- Note: letterbox: video area 160x90 centred on 160x128 (only that area is stored and decoded)
- Note: source is 7.77s; only the first 7.0s were used (0.77s intentionally dropped)

## Hardware

- serial_port: none
- flash_size_source: config.json
- flash_size_bytes: 4194304
- arduino_sketch: /home/claude/DF4TECH-AUTO-VIDEO/output/arduinodroid/DF4TechVideo
- firmware_build: not requested
- upload: not performed (ArduinoDroid target: compile/upload the generated sketch in ArduinoDroid)

## Measured playback performance

- NOT MEASURED: no on-device run was captured. No performance figures are claimed.

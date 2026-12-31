import copy
import io
import struct
import unittest
from pathlib import Path

from converter import analyzer, container, encoder, pipeline, validator
from converter import config as cfgmod
from tools import flash_manager
from tests.helpers import ROOT, cleanup, make_video, tmpdir


def cfg():
    return copy.deepcopy(cfgmod.load())


def plan(c, budget=None):
    p = flash_manager.plan_storage(c, c["hardware"]["flash_size_bytes"], ROOT)
    if budget is not None:
        p.budget_bytes = budget
    return p


class InputValidation(unittest.TestCase):
    def setUp(self):
        self.d = tmpdir()

    def tearDown(self):
        cleanup(self.d)

    def test_missing_file(self):
        with self.assertRaises(analyzer.AnalyzerError):
            analyzer.analyze(self.d / "nope.mp4")

    def test_empty_file(self):
        p = self.d / "e.mp4"
        p.write_bytes(b"")
        with self.assertRaises(analyzer.AnalyzerError):
            analyzer.analyze(p)

    def test_garbage_file(self):
        p = self.d / "g.mp4"
        p.write_bytes(b"this is not a video" * 100)
        with self.assertRaises(analyzer.AnalyzerError):
            analyzer.analyze(p)

    def test_discover_missing(self):
        with self.assertRaises(pipeline.PipelineError):
            pipeline.discover_video("definitely_missing.mp4", self.d)
        with self.assertRaises(pipeline.PipelineError):
            pipeline.discover_video(None, self.d)  # empty input/ dir

    def test_analyze_real_video(self):
        v = make_video(self.d / "a.mp4", 2, 320, 180, 30)
        i = analyzer.analyze(v)
        self.assertEqual((i.width, i.height, i.codec), (320, 180, "h264"))
        self.assertAlmostEqual(i.fps, 30, delta=0.5)
        self.assertAlmostEqual(i.duration, 2.0, delta=0.2)
        self.assertAlmostEqual(i.aspect, 16 / 9, places=2)


class Conversion(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = tmpdir()
        cls.long = make_video(cls.d / "long.mp4", 9, 320, 180, 30)     # > 7 s, 16:9
        cls.short = make_video(cls.d / "short.mp4", 3, 320, 180, 25)   # < 7 s
        cls.tall = make_video(cls.d / "tall.mp4", 8, 180, 320, 30)     # portrait

    @classmethod
    def tearDownClass(cls):
        cleanup(cls.d)

    def run_convert(self, video, c=None, budget=None):
        c = c or cfg()
        out = self.d / "out" / "v.dfv"
        return pipeline.convert(video, c, plan(c, budget), out, log=lambda *_: None), out

    def test_long_video_is_cut_to_exactly_7s_140_frames(self):
        r, out = self.run_convert(self.long)
        h = container.parse_header(out.read_bytes())
        self.assertEqual((h.frame_count, h.fps, h.duration_ms), (140, 20, 7000))
        self.assertTrue(any("intentionally dropped" in n for n in r["notes"]))
        self.assertTrue(r["validation"]["ok"])

    def test_short_video_hold_last_is_reported(self):
        r, out = self.run_convert(self.short)
        self.assertEqual(container.parse_header(out.read_bytes()).frame_count, 140)
        self.assertTrue(any("held" in n for n in r["notes"]))

    def test_short_video_reject_policy(self):
        c = cfg()
        c["video"]["short_video_policy"] = "reject"
        with self.assertRaises(encoder.EncoderError):
            self.run_convert(self.short, c)

    def test_letterbox_preserves_aspect_ratio(self):
        r, out = self.run_convert(self.long)
        h = container.parse_header(out.read_bytes())
        self.assertEqual((h.canvas_w, h.canvas_h), (160, 128))
        self.assertEqual((h.frame_w, h.frame_h), (160, 90))
        r2, out2 = self.run_convert(self.tall)   # portrait -> pillarbox
        h2 = container.parse_header(out2.read_bytes())
        self.assertEqual(h2.frame_h, 128)
        self.assertAlmostEqual(h2.frame_w / h2.frame_h, 180 / 320, delta=0.02)

    def test_crop_fills_canvas(self):
        c = cfg()
        c["video"]["fit_mode"] = "crop"
        r, out = self.run_convert(self.long, c)
        h = container.parse_header(out.read_bytes())
        self.assertEqual((h.frame_w, h.frame_h), (160, 128))

    def test_oversize_is_reported_not_truncated(self):
        with self.assertRaises(encoder.StorageError) as cm:
            self.run_convert(self.long, budget=20_000)
        self.assertIn("does not fit", str(cm.exception))

    def test_quality_is_reduced_to_fit(self):
        r_full, _ = self.run_convert(self.long)
        tight = int(r_full["storage_cost_bytes"] * 0.6)
        r, _ = self.run_convert(self.long, budget=tight)
        self.assertLess(r["jpeg_quality"], r_full["jpeg_quality"])
        self.assertLessEqual(r["storage_cost_bytes"], tight)


class ContainerAndValidator(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = tmpdir()
        v = make_video(cls.d / "v.mp4", 8, 320, 180, 30)
        c = cfg()
        out = cls.d / "v.dfv"
        pipeline.convert(v, c, plan(c), out, log=lambda *_: None)
        cls.data = out.read_bytes()
        cls.path = out

    @classmethod
    def tearDownClass(cls):
        cleanup(cls.d)

    def test_valid_file_passes(self):
        r = validator.validate_bytes(self.data, expect_frames=140, expect_fps=20, expect_canvas=(160, 128))
        self.assertTrue(r.ok, r.errors)

    def test_header_bit_flip(self):
        b = bytearray(self.data)
        b[20] ^= 1
        self.assertFalse(validator.validate_bytes(bytes(b)).ok)

    def test_bad_magic(self):
        self.assertFalse(validator.validate_bytes(b"XXXX" + self.data[4:]).ok)

    def test_truncated_file(self):
        r = validator.validate_bytes(self.data[:-100])
        self.assertFalse(r.ok)

    def test_trailing_garbage(self):
        self.assertFalse(validator.validate_bytes(self.data + b"\0\0\0").ok)

    def test_frame_length_corruption(self):
        b = bytearray(self.data)
        struct.pack_into("<I", b, container.HEADER_SIZE, 0x7FFFFFFF)
        r = validator.validate_bytes(bytes(b))
        self.assertFalse(r.ok)
        self.assertTrue(any("invalid length" in e for e in r.errors), r.errors)

    def test_jpeg_payload_corruption_detected(self):
        h = container.parse_header(self.data)
        b = bytearray(self.data)
        # destroy the JPEG start marker of frame 0
        b[container.HEADER_SIZE + 4] = 0
        r = validator.validate_bytes(bytes(b))
        self.assertFalse(r.ok)
        self.assertTrue(any("frame 0" in e for e in r.errors))

    def test_missing_file(self):
        self.assertFalse(validator.validate_file(self.d / "none.dfv").ok)

    def test_jpegs_are_baseline(self):
        h = container.parse_header(self.data)
        for _, jpg in container.iter_frames(self.data, h):
            self.assertFalse(validator._has_marker(jpg, 0xC2))
            self.assertTrue(validator._has_marker(jpg, 0xC0))
            break

    def test_desktop_playback_decodes_all_frames(self):
        n = sum(1 for _ in validator.decode_frames(self.data))
        self.assertEqual(n, 140)


class Storage(unittest.TestCase):
    def test_partition_layout_valid_and_capacity(self):
        c = cfg()
        p = flash_manager.plan_storage(c, 4 * 1024 * 1024, ROOT)
        self.assertEqual(p.errors, [])
        fs = p.details["fs_partition"]
        self.assertEqual(fs["size"], 0x2B0000)
        self.assertLess(p.budget_bytes, fs["size"])

    def test_flash_too_small_detected(self):
        c = cfg()
        p = flash_manager.plan_storage(c, 2 * 1024 * 1024, ROOT)
        self.assertTrue(any("beyond flash size" in e for e in p.errors))

    def test_overlap_detected(self):
        parts = [flash_manager.Partition("a", "app", "factory", 0x10000, 0x20000),
                 flash_manager.Partition("b", "data", "spiffs", 0x20000, 0x1000)]
        self.assertTrue(any("overlap" in e for e in flash_manager.validate_layout(parts, 1 << 22)))

    def test_littlefs_cost_is_conservative(self):
        self.assertGreaterEqual(flash_manager.littlefs_file_cost(100_000), 100_000)
        self.assertEqual(flash_manager.littlefs_file_cost(1) % 4096, 0)

    def test_config_validation(self):
        c = cfg()
        c["hardware"]["pins"]["dc"] = c["hardware"]["pins"]["cs"]
        with self.assertRaises(cfgmod.ConfigError):
            cfgmod.validate(c)


if __name__ == "__main__":
    unittest.main()
